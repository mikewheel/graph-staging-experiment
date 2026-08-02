"""The compilers and the state fold. (SPEC §3 — signatures are normative.)

Layout of this module:

- FileFacts + _facts_for: what ONE data file contributes — matched manifests,
  stacked labels, unanimous key, props. Pure function of (manifests,
  FileContext); every compile mode goes through it.
- _EdgeResolver + _resolve_edges: SPEC §1.1 — declared rules resolve keys
  (label-gated), auto-hydration resolves path-like strings (existence-gated
  against the tree, target key via identity resolution on the target's own
  FileContext).
- materialize: THE ORACLE and the full-refresh/cold-start compiler. Full walk.
- compile_delta: THE SYSTEM UNDER TEST — touches only delta files plus the
  derived views (SPEC §1.2). (Lands at M2.)
- apply_changeset / diff_snapshots: the pure fold and the keyed differ.
  (Land at M2/M3.)
"""

from __future__ import annotations

from dataclasses import dataclass

import pygit2

from .errors import (
    CompileFailed,
    DataFileError,
    ManifestLoadError,
    MissingIdentityFieldError,
)
from .gitio import GitDelta, TreeView
from .loader import LoadedManifest, load_manifests
from .manifest import DEFAULT_IDENTITY, PATH_REF_RE, FileContext, canon
from .model import Edge, Key, NodeRecord, Snapshot
from .ops import Changeset, CompileError, Op, PendingEdge


# --- per-file evaluation ------------------------------------------------------


@dataclass(frozen=True)
class FileFacts:
    """Everything one data file contributes to the graph: derived by pure
    evaluation of the manifests over one FileContext. `matched` keeps the
    manifests themselves, because edge rules and delete policy live there."""

    path: str
    key: Key
    labels: frozenset[str]
    props: dict
    matched: tuple[LoadedManifest, ...]

    def identity_used(self) -> str:
        """How this file got its key, for error messages."""
        described = sorted(
            {
                lm.manifest.identity.describe()
                for lm in self.matched
                if lm.manifest.identity is not None
            }
        )
        return " = ".join(described) if described else DEFAULT_IDENTITY.describe()


class _FactProblem(Exception):
    """A per-file compile problem, carrying its CompileError op. Raised where
    discovered, collected where there's a changeset (or CompileFailed) to
    put it in."""

    def __init__(self, op: CompileError):
        super().__init__(f"{op.code}: {op.subject}")
        self.op = op


def _facts_for(manifests: tuple[LoadedManifest, ...], ctx: FileContext) -> FileFacts | None:
    """Evaluate every manifest against one file. None = matches nothing
    (silently ignored, SPEC §1.3). Raises _FactProblem for PARSE_ERROR,
    MISSING_IDENTITY_FIELD, IDENTITY_CONFLICT."""
    try:
        matched = tuple(lm for lm in manifests if lm.manifest.matches(ctx))
        if not matched:
            return None
        props = ctx.data()
    except DataFileError as exc:
        raise _FactProblem(CompileError("PARSE_ERROR", exc.path, exc.detail)) from exc

    # The unanimity rule: every proposal must agree; zero proposals fall to
    # the repo default. There is no precedence ordering anywhere.
    proposals: list[tuple[LoadedManifest, str]] = []
    for lm in matched:
        strategy = lm.manifest.identity
        if strategy is None:
            continue
        try:
            proposals.append((lm, strategy.key_for(ctx)))
        except MissingIdentityFieldError as exc:
            raise _FactProblem(
                CompileError(
                    "MISSING_IDENTITY_FIELD",
                    ctx.path,
                    f"{lm.qualname} proposes {strategy.describe()}, "
                    f"but field {exc.field!r} is absent from the file",
                )
            ) from exc

    keys = {key for _, key in proposals}
    if len(keys) > 1:
        detail = "; ".join(
            f"{lm.qualname} proposes {lm.manifest.identity.describe()} -> {key!r}"
            for lm, key in proposals  # discovery order: deterministic
        )
        raise _FactProblem(
            CompileError("IDENTITY_CONFLICT", ctx.path, f"identity proposals disagree: {detail}")
        )
    key = keys.pop() if keys else DEFAULT_IDENTITY.key_for(ctx)

    labels = frozenset(lm.manifest.label for lm in matched)
    return FileFacts(path=ctx.path, key=key, labels=labels, props=props, matched=matched)


# --- edge resolution (SPEC §1.1) ----------------------------------------------


class _EdgeResolver:
    """Resolution context for one target tree: manifests, the dataset->labels
    map for declared-rule gating, and cached identity resolution of
    auto-hydration target files."""

    def __init__(self, manifests: tuple[LoadedManifest, ...], tree: TreeView):
        self.manifests = manifests
        self.tree = tree
        self.dataset_labels: dict[str, frozenset[str]] = {}
        for lm in manifests:
            self.dataset_labels.setdefault(lm.dataset, frozenset())
            self.dataset_labels[lm.dataset] |= {lm.manifest.label}
        self._facts_cache: dict[str, FileFacts | None] = {}

    def facts_at(self, path: str) -> FileFacts | None:
        """FileFacts for a file OF THIS TREE, or None if it isn't a node
        here. One file read; pure. Used to key auto-hydration targets."""
        if path not in self._facts_cache:
            if not self.tree.has_data_file(path):
                self._facts_cache[path] = None
            else:
                ctx = FileContext(path, self.tree.read(path))
                try:
                    self._facts_cache[path] = _facts_for(self.manifests, ctx)
                except _FactProblem:
                    # A broken target cannot be a node; the reference stays
                    # inert. (materialize walks every file anyway, so the
                    # break itself is reported against the file.)
                    self._facts_cache[path] = None
        return self._facts_cache[path]

    def rule_target_errors(self) -> list[CompileError]:
        """Every EdgeRule.target must name a known dataset (a module under
        manifests/). A dangling target is a bug in the RULES."""
        errors = []
        for lm in self.manifests:
            for rule in lm.manifest.edges:
                if rule.target not in self.dataset_labels:
                    errors.append(
                        CompileError(
                            "MANIFEST_LOAD_ERROR",
                            f"manifests/{lm.dataset}.py",
                            f"{lm.qualname}: EdgeRule(field={rule.field!r}) targets "
                            f"unknown dataset {rule.target!r} — no manifests/{rule.target}.py",
                        )
                    )
        return errors


def _resolve_edges(
    facts: FileFacts,
    nodes_view: dict[Key, NodeRecord],
    resolver: _EdgeResolver,
) -> tuple[set[Edge], list[PendingEdge], list[CompileError]]:
    """The full outgoing edge set one node's props imply, against a view of
    the nodes that exist (prev state ∪ this changeset's creates)."""
    edges: set[Edge] = set()
    pending: list[PendingEdge] = []
    errors: list[CompileError] = []

    # Declared rules: the field value is a KEY, gated on the target dataset's
    # label — global keys must not cross-stitch types.
    declared_fields: set[str] = set()
    for lm in facts.matched:
        for rule in lm.manifest.edges:
            declared_fields.add(rule.field)
            if rule.field not in facts.props:
                continue
            target_key = str(facts.props[rule.field])
            target_labels = resolver.dataset_labels.get(rule.target, frozenset())
            target = nodes_view.get(target_key)
            if target is not None and (target_labels & target.labels):
                edges.add((facts.key, rule.type, target_key))
            elif rule.on_missing == "defer":
                pending.append(PendingEdge(facts.key, rule.type, target_key))
            else:
                errors.append(
                    CompileError(
                        "DANGLING_REF",
                        facts.key,
                        f"{facts.path}: field {rule.field!r} = {target_key!r} resolves to "
                        f"no {'/'.join(sorted(target_labels))} node "
                        f"(rule {rule.type} -> {rule.target}, on_missing=fail)",
                    )
                )

    # Auto-hydration: the field value is a PATH-LIKE string. Resolves iff the
    # path is a data file in the target tree AND that file is a node; the
    # edge target key comes from identity resolution on THAT file.
    # Unresolved -> inert prop, no obligation.
    for field_name in sorted(facts.props):
        if field_name in declared_fields:
            continue
        value = facts.props[field_name]
        if not isinstance(value, str) or not PATH_REF_RE.match(value):
            continue
        target_facts = resolver.facts_at(value)
        if target_facts is not None and target_facts.key in nodes_view:
            edges.add((facts.key, canon(field_name), target_facts.key))

    return edges, pending, errors


def _sorted_errors(errors: list[CompileError]) -> list[CompileError]:
    return sorted(errors, key=lambda e: (e.code, e.subject, e.detail))


# --- materialize: the oracle --------------------------------------------------


def materialize(repo: pygit2.Repository, ref) -> Snapshot:
    """THE ORACLE and the full-refresh/cold-start compiler. Full walk of the
    tree: load manifests at ref; for each data file, evaluate predicates
    (labels), resolve identity (unanimity), collect props; then resolve all
    edges (SPEC §1.1). Pure: (repo, ref) fully determine the output.

    Raises CompileFailed (carrying sorted CompileError ops) for a tree that
    cannot compile: parse errors, identity conflicts, duplicate keys across
    files, dangling refs under on_missing=fail, manifest load errors."""
    tree = TreeView(repo, ref)
    try:
        manifests = load_manifests(repo, tree)
    except ManifestLoadError as exc:
        raise CompileFailed(
            (CompileError("MANIFEST_LOAD_ERROR", exc.path, exc.detail),)
        ) from exc

    resolver = _EdgeResolver(manifests, tree)
    errors: list[CompileError] = list(resolver.rule_target_errors())

    claimants: dict[Key, list[FileFacts]] = {}
    for path in tree.data_paths():
        ctx = FileContext(path, tree.read(path))
        try:
            facts = _facts_for(manifests, ctx)
        except _FactProblem as problem:
            errors.append(problem.op)
            continue
        if facts is not None:
            claimants.setdefault(facts.key, []).append(facts)

    # One global namespace: same key from DIFFERENT files is a silent merge
    # in this very dict — so it is a loud error instead (SPEC §0.1, B4).
    facts_by_key: dict[Key, FileFacts] = {}
    for key in sorted(claimants):
        candidates = claimants[key]
        if len(candidates) > 1:
            detail = "; ".join(
                f"{f.path} (via {f.identity_used()})" for f in sorted(candidates, key=lambda f: f.path)
            )
            errors.append(CompileError("DUPLICATE_KEY", key, f"two files, one key: {detail}"))
        else:
            facts_by_key[key] = candidates[0]

    if errors:
        raise CompileFailed(tuple(_sorted_errors(errors)))

    nodes = {key: NodeRecord(f.labels, f.props) for key, f in facts_by_key.items()}
    all_edges: set[Edge] = set()
    for key in sorted(facts_by_key):
        edges, _pending, edge_errors = _resolve_edges(facts_by_key[key], nodes, resolver)
        all_edges |= edges
        errors.extend(edge_errors)
        # pending obligations are a derived view, not graph truth: dropped.

    if errors:
        raise CompileFailed(tuple(_sorted_errors(errors)))
    return Snapshot(nodes=nodes, edges=frozenset(all_edges))


# --- the incremental compiler and the fold (M2+) ------------------------------


def compile_delta(
    prev: Snapshot, repo: pygit2.Repository, old_ref, new_ref, delta: GitDelta
) -> Changeset:
    raise NotImplementedError("milestone M2")


def apply_changeset(prev: Snapshot, cs: Changeset) -> Snapshot:
    raise NotImplementedError("milestone M2")


def diff_snapshots(prev: Snapshot, new: Snapshot) -> list[Op]:
    raise NotImplementedError("milestone M3")
