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
- compile_delta: THE SYSTEM UNDER TEST — keyed reconciliation of the delta
  files, plus the derived views (SPEC §1.2): every untouched file's desired
  edge set recomputed against the effective view and diffed against prev.
- apply_changeset / diff_snapshots: the pure fold and the keyed differ.
"""

from __future__ import annotations

from dataclasses import dataclass

import pygit2

from .errors import (
    CompileFailed,
    DataFileError,
    ManifestLoadError,
    MissingIdentityFieldError,
    PlanUnappliable,
)
from .gitio import GitDelta, TreeView, is_data_path
from .loader import LoadedManifest, load_manifests
from .manifest import DEFAULT_IDENTITY, PATH_REF_RE, FileContext, canon
from .model import Edge, Key, NodeRecord, Snapshot
from .ops import (
    AddLabel,
    Changeset,
    CompileError,
    CompileWarning,
    CreateEdge,
    CreateNode,
    DeleteEdge,
    DeleteNode,
    Op,
    PendingEdge,
    RemoveLabel,
    SetProps,
)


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
            proposals.append((lm, strategy.key(ctx)))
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
    key = keys.pop() if keys else DEFAULT_IDENTITY.key(ctx)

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
                ctx = FileContext(path, self.tree.read(path), tree=self.tree)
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
        rel = canon(field_name)
        if not rel:
            continue  # canon() cannot name an edge for this field; the prop stays inert
        target_facts = resolver.facts_at(value)
        if target_facts is not None and target_facts.key in nodes_view:
            edges.add((facts.key, rel, target_facts.key))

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
        ctx = FileContext(path, tree.read(path), tree=tree)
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


# --- the pure fold ------------------------------------------------------------


def apply_changeset(prev: Snapshot, cs: Changeset) -> Snapshot:
    """Pure fold of state ops in phase order; annotations are no-ops. The
    local train's engine, and the left-hand side of the headline invariant.

    Refuses a changeset containing CompileError ops (PlanUnappliable). Every
    op is checked against its existence precondition — a violated one is a
    compiler bug, and this fold is where the oracle grows teeth, so it raises
    instead of shrugging."""
    from .order import order_state_ops  # local: order.py is a leaf over ops only

    errors = tuple(op for op in cs if isinstance(op, CompileError))
    if errors:
        raise PlanUnappliable(errors)

    nodes: dict[Key, NodeRecord] = dict(prev.nodes)
    edges: set[Edge] = set(prev.edges)

    for op in order_state_ops(cs):
        match op:
            case CreateNode(key=key, labels=labels, props=props):
                if key in nodes:
                    raise ValueError(f"CreateNode: key already exists: {key!r}")
                nodes[key] = NodeRecord(labels, dict(props))
            case SetProps(key=key, set=set_, unset=unset):
                if key not in nodes:
                    raise ValueError(f"SetProps: no such node: {key!r}")
                record = nodes[key]
                props = dict(record.props) | dict(set_)
                for name in unset:
                    if name not in props:
                        raise ValueError(f"SetProps: unset of absent prop {name!r} on {key!r}")
                    del props[name]
                nodes[key] = NodeRecord(record.labels, props)
            case AddLabel(key=key, label=label):
                record = nodes.get(key)
                if record is None or label in record.labels:
                    raise ValueError(f"AddLabel: invalid {label!r} on {key!r}")
                nodes[key] = NodeRecord(record.labels | {label}, record.props)
            case RemoveLabel(key=key, label=label):
                record = nodes.get(key)
                if record is None or label not in record.labels:
                    raise ValueError(f"RemoveLabel: invalid {label!r} on {key!r}")
                nodes[key] = NodeRecord(record.labels - {label}, record.props)
            case CreateEdge(src_key=src, type=rel, dst_key=dst):
                if src not in nodes or dst not in nodes:
                    raise ValueError(f"CreateEdge: missing endpoint: ({src!r})-[{rel}]->({dst!r})")
                if (src, rel, dst) in edges:
                    raise ValueError(f"CreateEdge: duplicate edge ({src!r})-[{rel}]->({dst!r})")
                edges.add((src, rel, dst))
            case DeleteEdge(src_key=src, type=rel, dst_key=dst):
                if (src, rel, dst) not in edges:
                    raise ValueError(f"DeleteEdge: no such edge ({src!r})-[{rel}]->({dst!r})")
                edges.remove((src, rel, dst))
            case DeleteNode(key=key):
                if key not in nodes:
                    raise ValueError(f"DeleteNode: no such node: {key!r}")
                del nodes[key]
                dangling = sorted(e for e in edges if e[0] == key or e[2] == key)
                if dangling:
                    raise ValueError(f"DeleteNode: {key!r} leaves dangling edges: {dangling}")

    return Snapshot(nodes=nodes, edges=frozenset(edges))


# --- the keyed differ ---------------------------------------------------------


def diff_snapshots(prev: Snapshot, new: Snapshot) -> list[Op]:
    """The keyed differ (v1's two-snapshot diff, alive and well) — and the
    constructive proof of IR completeness (SPEC §4): create B-only nodes, fix
    overlap labels/props, create B-only edges, delete A-only edges, delete
    A-only nodes. Emitted in that phase-friendly order, every loop sorted."""
    ops: list[Op] = []
    for key in sorted(new.nodes.keys() - prev.nodes.keys()):
        record = new.nodes[key]
        ops.append(CreateNode(key, record.labels, record.props))
    for key in sorted(new.nodes.keys() & prev.nodes.keys()):
        old, cur = prev.nodes[key], new.nodes[key]
        set_ = {k: v for k, v in cur.props.items() if k not in old.props or old.props[k] != v}
        unset = tuple(sorted(old.props.keys() - cur.props.keys()))
        if set_ or unset:
            ops.append(SetProps(key, set_, unset))
        for label in sorted(cur.labels - old.labels):
            ops.append(AddLabel(key, label))
        for label in sorted(old.labels - cur.labels):
            ops.append(RemoveLabel(key, label))
    for edge in sorted(new.edges - prev.edges):
        ops.append(CreateEdge(*edge))
    for edge in sorted(prev.edges - new.edges):
        ops.append(DeleteEdge(*edge))
    for key in sorted(prev.nodes.keys() - new.nodes.keys()):
        ops.append(DeleteNode(key))
    return ops


# --- the incremental compiler -------------------------------------------------


def compile_delta(
    prev: Snapshot, repo: pygit2.Repository, old_ref, new_ref, delta: GitDelta
) -> Changeset:
    """THE SYSTEM UNDER TEST. Touches only delta files plus the derived views
    (SPEC §1.2). Mode selection per SPEC §3.3: any path under manifests/ in
    the delta (or a cold compile with no old ref) routes to full-refresh
    mode; everything else compiles incrementally, with manifests loaded ONCE,
    from new_ref — guaranteed identical at both refs in incremental mode.

    Errors are reported in-band as CompileError ops. An erroring changeset
    carries NO state ops: there is no partial plan to mis-apply."""
    if not delta:
        return []
    if old_ref is None or any(path.startswith("manifests/") for _, path in delta):
        return _compile_full_refresh(prev, repo, old_ref, new_ref)
    return _compile_incremental(prev, repo, old_ref, new_ref, delta)


def _compile_full_refresh(prev: Snapshot, repo, old_ref, new_ref) -> Changeset:
    """SPEC §3.3: run the oracle at new_ref and let the keyed differ emit the
    minimal delta. v0 refreshes the whole tree. If the refresh implies
    re-identification of existing nodes (an identity strategy changed on a
    manifest present at both refs — F2), v0 refuses loudly; the xfail oracle
    test documents the target semantics."""
    if old_ref is not None:
        try:
            new_manifests = load_manifests(repo, new_ref)
        except ManifestLoadError as exc:
            return [CompileError("MANIFEST_LOAD_ERROR", exc.path, exc.detail)]
        try:
            old_manifests = load_manifests(repo, old_ref)
        except ManifestLoadError:
            old_manifests = ()  # the old rules never loaded; the new tree governs

        old_by_qualname = {lm.qualname: lm for lm in old_manifests}
        errors: list[CompileError] = []
        for lm in new_manifests:
            old_lm = old_by_qualname.get(lm.qualname)
            if old_lm is None or old_lm.manifest.identity == lm.manifest.identity:
                continue
            old_desc = old_lm.manifest.identity.describe() if old_lm.manifest.identity else "no proposal"
            new_desc = lm.manifest.identity.describe() if lm.manifest.identity else "no proposal"
            errors.append(
                CompileError(
                    "REIDENTIFICATION_UNSUPPORTED",
                    f"manifests/{lm.dataset}.py",
                    f"{lm.qualname} identity changed: {old_desc} -> {new_desc}. Mass "
                    "re-identification of existing nodes is not supported in v0; the "
                    "oracle-defined semantics are roadmap (SPEC §3.3, §12).",
                )
            )
        if errors:
            return list(_sorted_errors(errors))

    try:
        new_snap = materialize(repo, new_ref)
    except CompileFailed as exc:
        return list(exc.errors)
    return diff_snapshots(prev, new_snap)


def _compile_incremental(
    prev: Snapshot, repo, old_ref, new_ref, delta: GitDelta
) -> Changeset:
    old_tree = TreeView(repo, old_ref)
    new_tree = TreeView(repo, new_ref)
    try:
        manifests = load_manifests(repo, new_tree)
    except ManifestLoadError as exc:
        return [CompileError("MANIFEST_LOAD_ERROR", exc.path, exc.detail)]

    resolver = _EdgeResolver(manifests, new_tree)
    errors: list[CompileError] = list(resolver.rule_target_errors())
    warnings: list[CompileWarning] = []
    pending_out: list[PendingEdge] = []

    # --- keyed reconciliation of the delta files (OLD-KEY RESOLUTION, §3) ----
    # For every M or D entry the OLD key comes from identity resolution on
    # the file's OLD content; for A and M the NEW key comes from new content.
    # Reconciling per KEY (not per path) is what makes B1 compile to nothing
    # under FieldIdentity: the D and the A meet on the same key.
    old_side: dict[Key, FileFacts] = {}  # keys whose old contribution is withdrawn
    new_claimants: dict[Key, list[FileFacts]] = {}

    for status, path in sorted(delta):
        if not is_data_path(path):
            continue
        old_facts = new_facts = None
        if status in ("M", "D"):
            old_text = old_tree.read(path)
            if old_text is None:
                raise ValueError(f"delta lists {status} {path!r} but old tree has no such file")
            try:
                old_facts = _facts_for(manifests, FileContext(path, old_text, tree=old_tree))
            except _FactProblem as problem:
                errors.append(problem.op)
            if old_facts is not None:
                if old_facts.key not in prev.nodes:
                    raise ValueError(
                        f"ledger drift: old content of {path!r} resolves to key "
                        f"{old_facts.key!r}, which is absent from the previous state"
                    )
                old_side[old_facts.key] = old_facts
        if status in ("A", "M"):
            try:
                new_facts = _facts_for(manifests, FileContext(path, new_tree.read(path), tree=new_tree))
            except _FactProblem as problem:
                errors.append(problem.op)
            if new_facts is not None:
                new_claimants.setdefault(new_facts.key, []).append(new_facts)
        if old_facts is not None and new_facts is not None and old_facts.key != new_facts.key:
            warnings.append(
                CompileWarning(
                    "REIDENTIFICATION",
                    path,
                    f"identity key edited in place: {old_facts.key!r} -> {new_facts.key!r}; "
                    f"the node keyed {old_facts.key!r} is destroyed and {new_facts.key!r} "
                    "created (fixture B2's sharp edge, loudly)",
                )
            )

    # --- duplicate keys (B4): the silent dict merge, made loud ---------------
    new_side: dict[Key, FileFacts] = {}
    for key in sorted(new_claimants):
        candidates = sorted(new_claimants[key], key=lambda f: f.path)
        if len(candidates) > 1:
            detail = "; ".join(f"{f.path} (via {f.identity_used()})" for f in candidates)
            errors.append(CompileError("DUPLICATE_KEY", key, f"two files, one key: {detail}"))
        elif key in prev.nodes and key not in old_side:
            # Collides with a file NOT in this delta. Finding the other
            # claimant costs one tree scan — error path only.
            claimant = candidates[0]
            others = []
            for other_path in new_tree.data_paths():
                if other_path == claimant.path:
                    continue
                other = resolver.facts_at(other_path)
                if other is not None and other.key == key:
                    others.append(f"{other.path} (via {other.identity_used()})")
            detail = "; ".join([f"{claimant.path} (via {claimant.identity_used()})", *others])
            errors.append(CompileError("DUPLICATE_KEY", key, f"two files, one key: {detail}"))
        else:
            new_side[key] = candidates[0]

    arriving = set(new_side)
    deleted = set(old_side) - arriving

    ops: list[Op] = []

    # --- node ops for arriving keys ------------------------------------------
    # Old PROPS come from prev state — the ledger is authoritative — never
    # from re-parsing the old blob.
    for key in sorted(arriving):
        facts = new_side[key]
        if key in prev.nodes:
            old_record = prev.nodes[key]
            set_ = {
                k: v
                for k, v in facts.props.items()
                if k not in old_record.props or old_record.props[k] != v
            }
            unset = tuple(sorted(old_record.props.keys() - facts.props.keys()))
            if set_ or unset:
                ops.append(SetProps(key, set_, unset))
            for label in sorted(facts.labels - old_record.labels):
                ops.append(AddLabel(key, label))
            for label in sorted(old_record.labels - facts.labels):
                ops.append(RemoveLabel(key, label))
        else:
            ops.append(CreateNode(key, facts.labels, facts.props))

    # --- deletions, expanded by policy (E1 cascade, E2 block) ----------------
    for key in sorted(deleted):
        facts = old_side[key]
        policy = (
            "block"
            if any(lm.manifest.on_delete == "block" for lm in facts.matched)
            else "cascade"
        )
        # Dependent edges: incoming edges that would survive this changeset's
        # other work (their src is neither deleted nor recompiled here).
        dependents = sorted(
            e for e in prev.edges if e[2] == key and e[0] not in deleted and e[0] not in arriving
        )
        if policy == "block" and dependents:
            listing = ", ".join(f"({s})-[{t}]->({d})" for s, t, d in dependents)
            errors.append(
                CompileError(
                    "BLOCKED_DELETE",
                    key,
                    f"{facts.path}: on_delete=block refuses the delete; dependent edges: {listing}",
                )
            )
            continue
        for edge in dependents:  # cascade: explicit, in the plan (SPEC §4)
            ops.append(DeleteEdge(*edge))
        for edge in sorted(e for e in prev.edges if e[0] == key):
            ops.append(DeleteEdge(*edge))  # a node's own edges follow the node
        ops.append(DeleteNode(key))

    # --- edge reconciliation for arriving keys (§1.1) ------------------------
    # The view a reference resolves against: prev state minus everything
    # withdrawn, plus this changeset's creates and updates.
    effective: dict[Key, NodeRecord] = dict(prev.nodes)
    for key in old_side:
        effective.pop(key, None)
    for key, facts in new_side.items():
        effective[key] = NodeRecord(facts.labels, facts.props)

    for key in sorted(arriving):
        desired, node_pending, edge_errors = _resolve_edges(new_side[key], effective, resolver)
        errors.extend(edge_errors)
        pending_out.extend(node_pending)
        previous = {e for e in prev.edges if e[0] == key}
        for edge in sorted(desired - previous):
            ops.append(CreateEdge(*edge))
        for edge in sorted(previous - desired):
            ops.append(DeleteEdge(*edge))

    # --- the derived views (§1.2): untouched nodes vs a changed world --------
    # A node whose file is NOT in the delta can still gain edges (its deferred
    # target arrives — A3, C3), lose edges (its target vanished, re-keyed, or
    # lost the gating label), or trip a fail-policy now that its target is
    # gone. Approximating "which rules govern this node" from state alone is
    # not sound — labels are not injective to manifests, and an edge's
    # existence in prev says nothing once this very changeset withdraws it —
    # so each untouched file is re-evaluated against the new tree
    # (resolver.facts_at is cached; manifests are identical at both refs) and
    # its full desired outgoing edge set is diffed against prev, exactly like
    # an arriving node. Cost is O(state) per compile — the price §1.2
    # declares; persisted incremental indexes are the roadmap optimization.
    delta_paths = {path for _, path in delta}
    for path in new_tree.data_paths():
        if path in delta_paths:
            continue
        facts = resolver.facts_at(path)
        if facts is None:
            continue
        src_key = facts.key
        if src_key in new_side or src_key in old_side:
            continue  # reconciled above (or being vacated)
        if src_key not in prev.nodes:
            raise ValueError(
                f"ledger drift: untouched file {path!r} resolves to key {src_key!r}, "
                "which is absent from the previous state"
            )
        desired, node_pending, edge_errors = _resolve_edges(facts, effective, resolver)
        previous = {e for e in prev.edges if e[0] == src_key}
        if desired == previous:
            continue  # the common case: nothing this delta did concerns this node
        errors.extend(edge_errors)
        pending_out.extend(node_pending)
        for edge in sorted(desired - previous):
            ops.append(CreateEdge(*edge))
        for edge in sorted(previous - desired):
            if edge[2] not in deleted:
                # Edges into deleted keys belong to the delete expansion
                # (cascade emitted them; block already refused).
                ops.append(DeleteEdge(*edge))

    # --- assembly -------------------------------------------------------------
    if errors:
        # No partial plans: an unappliable changeset carries only its report.
        return [*_sorted_errors(errors), *warnings, *pending_out]

    seen_edge_ops: set[Op] = set()
    deduped: list[Op] = []
    for op in ops:
        if isinstance(op, (CreateEdge, DeleteEdge)):
            if op in seen_edge_ops:
                continue
            seen_edge_ops.add(op)
        deduped.append(op)
    return [*deduped, *warnings, *pending_out]
