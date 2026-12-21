"""The two compilers and the functions that relate them (SPEC §3).

- `materialize` builds the graph of one commit from nothing.
- `compile_delta` compiles the change between two commits into ops, given the
  graph at the first. A diff that touches `manifests/` is compiled by
  building the target commit whole and comparing it with that graph.
- `apply_changeset` applies a changeset to a snapshot, and `diff_snapshots`
  returns the ops that turn one snapshot into another.

Both compilers are built from:

- `FileFacts` and `_facts_for`: what one data file contributes, which is its
  matching manifests, labels, key and properties.
- `_EdgeResolver` and `_resolve_edges`: reference resolution (SPEC §1.1). A
  declared rule resolves a key to a node that carries a label of the target
  dataset. A path reference resolves to the node of the file at that path.

In incremental mode `compile_delta` reconciles the files of the diff by key,
then resolves the references of every file of the target commit (SPEC §1.2),
so a file outside the diff gains or loses an edge when its target arrives or
leaves.
"""

from __future__ import annotations

import inspect
from dataclasses import dataclass
from typing import Collection, Iterable

import pygit2

from .errors import (
    CompileFailed,
    DataFileError,
    ManifestLoadError,
    MissingIdentityFieldError,
    PlanUnappliable,
    StateMismatchError,
)
from .gitio import MANIFEST_DIR, GitDelta, TreeView, is_data_path
from .loader import RAISED_BY_RULES, LoadedManifest, load_manifests
from .manifest import (
    DEFAULT_IDENTITY,
    FileContext,
    TreeQuery,
    canon,
    file_props,
    is_path_reference,
    same_answers,
    tree_queries,
)
from .model import Edge, Key, NodeRecord, Snapshot, same_scalar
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
from .text import failure, printable, shown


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


def _manifest_failure(
    lm: LoadedManifest,
    what: str,
    problem: str,
    ctx: FileContext,
) -> ManifestLoadError:
    """The error for manifest code that misbehaved on one file. It names the
    manifest module, since that is where the fix goes."""
    return ManifestLoadError(
        f"{MANIFEST_DIR}{lm.dataset}.py",
        f"{lm.qualname}.{what} {problem} (while reading {printable(ctx.path)})",
    )


def _matching(
    manifests: tuple[LoadedManifest, ...],
    ctx: FileContext,
) -> tuple[LoadedManifest, ...]:
    """The manifests whose predicate accepts this file, in discovery order."""
    matched = []

    for lm in manifests:
        try:
            accepted = lm.manifest.matches(ctx)
        except RAISED_BY_RULES as exc:
            raise _manifest_failure(lm, "matches()", f"raised {failure(exc)}", ctx) from exc

        if not isinstance(accepted, bool):
            """
            A predicate with no `return` matches nothing, and an `async def`
            one returns a coroutine, which is true for every file.
            """
            if inspect.iscoroutine(accepted):
                accepted.close()

            raise _manifest_failure(
                lm,
                "matches()",
                f"returned {shown(accepted)}, and it must return True or False",
                ctx,
            )

        if accepted:
            matched.append(lm)

    return tuple(matched)


def _facts_for(
    manifests: tuple[LoadedManifest, ...],
    ctx: FileContext,
) -> FileFacts | None:
    """Evaluate every manifest against one file. None = matches nothing
    (silently ignored, SPEC §1.3). Raises _FactProblem for PARSE_ERROR,
    MISSING_IDENTITY_FIELD, IDENTITY_CONFLICT, and ManifestLoadError when
    manifest code raises."""
    matched = _matching(manifests, ctx)

    if not matched:
        return None

    try:
        props = file_props(ctx)
    except DataFileError as exc:
        raise _FactProblem(CompileError("PARSE_ERROR", exc.path, exc.detail)) from exc

    """
    The unanimity rule: every proposal must agree, and zero proposals fall to
    the repo default. Discovery order plays no part.
    """
    proposals: list[tuple[LoadedManifest, str]] = []

    for lm in matched:
        strategy = lm.manifest.identity

        if strategy is None:
            continue

        try:
            key = strategy.key(ctx)
        except MissingIdentityFieldError as exc:
            raise _FactProblem(
                CompileError(
                    "MISSING_IDENTITY_FIELD",
                    ctx.path,
                    f"{lm.qualname} proposes {strategy.describe()}, "
                    f"but field {exc.field!r} is {exc.state} in the file",
                )
            ) from exc
        except RAISED_BY_RULES as exc:
            raise _manifest_failure(lm, "identity.key()", f"raised {failure(exc)}", ctx) from exc

        if not isinstance(key, str) or not key.strip():
            raise _manifest_failure(
                lm,
                "identity.key()",
                f"returned {shown(key)}, and a key is a string that is not blank",
                ctx,
            )

        proposals.append((lm, key))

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


@dataclass(frozen=True)
class _Evaluated:
    """One file of one tree, evaluated once: its facts (None when it is not a
    node), the problem that stopped it, and the tree queries its rules made."""

    facts: FileFacts | None
    problem: CompileError | None
    queries: tuple[TreeQuery, ...]


class _EdgeResolver:
    """Resolution context for one target tree: manifests, the dataset->labels
    map for declared-rule gating, and cached evaluation of the tree's files."""

    def __init__(self, manifests: tuple[LoadedManifest, ...], tree: TreeView):
        self.manifests = manifests
        self.tree = tree
        self.dataset_labels: dict[str, frozenset[str]] = {}

        for lm in manifests:
            self.dataset_labels.setdefault(lm.dataset, frozenset())
            self.dataset_labels[lm.dataset] |= {lm.manifest.label}

        self._cache: dict[str, _Evaluated] = {}

    def evaluate(self, path: str) -> _Evaluated:
        """One file OF THIS TREE, evaluated against the manifests. One file
        read; pure; cached."""
        if path not in self._cache:
            self._cache[path] = self._evaluate(path)

        return self._cache[path]

    def facts_at(self, path: str) -> FileFacts | None:
        """FileFacts for a file of this tree, or None if it isn't a node
        here. A broken file cannot be a node, so a reference to it stays
        inert; the break itself is reported against the file."""
        return self.evaluate(path).facts

    def _evaluate(self, path: str) -> _Evaluated:
        if not self.tree.has_data_file(path):
            return _Evaluated(None, None, ())

        ctx = FileContext(path, self.tree.read(path), tree=self.tree)

        try:
            return _Evaluated(_facts_for(self.manifests, ctx), None, tree_queries(ctx))
        except _FactProblem as problem:
            return _Evaluated(None, problem.op, tree_queries(ctx))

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
    vacated: dict[str, Key] | None = None,
    ungated: Collection[Key] = (),
) -> tuple[set[Edge], list[PendingEdge], list[CompileError]]:
    """The full outgoing edge set one node's props imply, against a view of
    the nodes that exist (prev state ∪ this changeset's creates).

    `vacated` maps the old paths of deleted nodes to their keys. `_dependents`
    passes it, with those nodes put back in the view, to ask which edges a
    node would still have if nothing had been deleted: a path that named a
    deleted node resolves to that node again. `ungated` holds the keys a
    declared rule reaches whatever their labels."""
    edges: set[Edge] = set()
    pending: list[PendingEdge] = []
    errors: list[CompileError] = []

    """
    Declared rules: the field value is a key, and it resolves to a node only
    when that node carries a label of the rule's target dataset.
    """
    declared_fields: set[str] = set()

    for lm in facts.matched:
        for rule in lm.manifest.edges:
            declared_fields.add(rule.field)

            if rule.field not in facts.props:
                continue

            target_key = str(facts.props[rule.field])
            target_labels = resolver.dataset_labels.get(rule.target, frozenset())
            target = nodes_view.get(target_key)

            reached = target is not None and (target_labels & target.labels or target_key in ungated)

            if reached:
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

    """
    Auto-hydration: the field value is a path-like string. It resolves when
    the path is a data file in the target tree and that file is a node, and
    the edge target key comes from identity resolution on that file. A value
    that does not resolve stays a plain prop and leaves no obligation.
    """
    for field_name in sorted(facts.props):
        if field_name in declared_fields:
            continue

        value = facts.props[field_name]

        if not isinstance(value, str) or not is_path_reference(value):
            continue

        rel = canon(field_name)

        if not rel:
            continue  # canon() cannot name an edge for this field; the prop stays inert

        target_key = (vacated or {}).get(value)

        if target_key is None:
            target_facts = resolver.facts_at(value)
            target_key = target_facts.key if target_facts is not None else None

        if target_key is not None and target_key in nodes_view:
            edges.add((facts.key, rel, target_key))

    # Two manifests over one file can carry the same rule. Its obligation is reported once.
    return edges, list(dict.fromkeys(pending)), list(dict.fromkeys(errors))


def _sorted_errors(errors: list[CompileError]) -> list[CompileError]:
    return sorted(errors, key=lambda e: (e.code, e.subject, e.detail))


def _duplicate_key(key: Key, claimants: Iterable[FileFacts]) -> CompileError:
    """Keys share one namespace, so two files that resolve to one key would
    merge into one node. The compile fails instead (SPEC §1)."""
    claims = [
        f"{facts.path} (via {facts.identity_used()})"
        for facts in sorted(claimants, key=lambda facts: facts.path)
    ]

    return CompileError(
        "DUPLICATE_KEY",
        key,
        f"{len(claims)} files resolve to this key: {'; '.join(claims)}",
    )


def _claimants(
    resolver: _EdgeResolver,
    data_paths: Iterable[str],
    key: Key,
) -> list[FileFacts]:
    """Every file of the resolver's tree that resolves to `key`."""
    return [
        facts
        for facts in (
            resolver.facts_at(path)
            for path in data_paths
        )
        if facts is not None and facts.key == key
    ]


# --- materialize: the oracle --------------------------------------------------


@dataclass(frozen=True)
class _TreeFacts:
    """One tree, fully evaluated: the snapshot and what produced it."""

    snapshot: Snapshot
    facts: dict[Key, FileFacts]
    pending: tuple[PendingEdge, ...]
    manifests: tuple[LoadedManifest, ...]
    resolver: _EdgeResolver


def _evaluate_tree(repo: pygit2.Repository, tree: TreeView) -> _TreeFacts:
    """Walk a whole tree. Raises CompileFailed, carrying sorted CompileError
    ops, for a tree that cannot compile."""
    try:
        return _walk_tree(repo, tree)
    except ManifestLoadError as exc:
        raise CompileFailed(
            (CompileError("MANIFEST_LOAD_ERROR", exc.path, exc.detail),)
        ) from exc


def _walk_tree(repo: pygit2.Repository, tree: TreeView) -> _TreeFacts:
    manifests = load_manifests(repo, tree)
    resolver = _EdgeResolver(manifests, tree)
    errors: list[CompileError] = list(resolver.rule_target_errors())

    claimants: dict[Key, list[FileFacts]] = {}

    for path in tree.data_paths():
        evaluated = resolver.evaluate(path)

        if evaluated.problem is not None:
            errors.append(evaluated.problem)

        if evaluated.facts is not None:
            claimants.setdefault(evaluated.facts.key, []).append(evaluated.facts)

    facts_by_key: dict[Key, FileFacts] = {}

    for key in sorted(claimants):
        candidates = claimants[key]

        if len(candidates) > 1:
            errors.append(_duplicate_key(key, candidates))
        else:
            facts_by_key[key] = candidates[0]

    if errors:
        raise CompileFailed(tuple(_sorted_errors(errors)))

    nodes = {
        key: NodeRecord(facts.labels, facts.props)
        for key, facts in facts_by_key.items()
    }
    all_edges: set[Edge] = set()
    pending: list[PendingEdge] = []

    for key in sorted(facts_by_key):
        edges, node_pending, edge_errors = _resolve_edges(facts_by_key[key], nodes, resolver)
        all_edges |= edges
        pending.extend(node_pending)
        errors.extend(edge_errors)

    if errors:
        raise CompileFailed(tuple(_sorted_errors(errors)))

    return _TreeFacts(
        snapshot=Snapshot(nodes=nodes, edges=frozenset(all_edges)),
        facts=facts_by_key,
        pending=tuple(pending),
        manifests=manifests,
        resolver=resolver,
    )


def materialize(repo: pygit2.Repository, ref) -> Snapshot:
    """Build the graph of one commit from nothing: load the manifests at
    `ref`, find the labels, key and properties of each data file, then
    resolve every reference (SPEC §1.1). The repository and the commit fully
    determine the result, which is what `compile_delta` is tested against.

    Raises CompileFailed, carrying sorted CompileError ops, for a commit that
    does not compile: a manifest or a file is at fault, or else a reference
    under on_missing="fail" has no target.

    Open obligations are derived from the properties, so the snapshot does
    not carry them."""
    return _evaluate_tree(repo, TreeView(repo, ref)).snapshot


# --- the pure fold ------------------------------------------------------------


def apply_changeset(prev: Snapshot, cs: Changeset) -> Snapshot:
    """Pure fold of state ops in phase order; annotations are no-ops. The
    local train's engine, and the left-hand side of the headline invariant.

    Refuses a changeset containing CompileError ops (PlanUnappliable). Every
    op is checked against its existence precondition — a violated one is a
    compiler bug, and this fold is where the oracle grows teeth, so it raises
    instead of shrugging."""
    from .order import order_state_ops  # local: order.py is a leaf over ops only

    errors = tuple(
        op
        for op in cs
        if isinstance(op, CompileError)
    )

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
                dangling = sorted(
                    e
                    for e in edges
                    if e[0] == key or e[2] == key
                )

                if dangling:
                    raise ValueError(f"DeleteNode: {key!r} leaves dangling edges: {dangling}")

    return Snapshot(nodes=nodes, edges=frozenset(edges))


# --- the keyed differ ---------------------------------------------------------


def diff_snapshots(prev: Snapshot, new: Snapshot) -> list[Op]:
    """The ops that turn `prev` into `new`: create the nodes only `new` has,
    update the labels and properties of the nodes both have, create the edges
    only `new` has, delete the edges only `prev` has, then delete the nodes
    only `prev` has. Every loop is sorted, so the result is the same on every
    run."""
    ops: list[Op] = []

    for key in sorted(new.nodes.keys() - prev.nodes.keys()):
        record = new.nodes[key]
        ops.append(CreateNode(key, record.labels, record.props))

    for key in sorted(new.nodes.keys() & prev.nodes.keys()):
        ops.extend(_node_update_ops(key, prev.nodes[key], new.nodes[key].labels, new.nodes[key].props))

    for edge in sorted(new.edges - prev.edges):
        ops.append(CreateEdge(*edge))

    for edge in sorted(prev.edges - new.edges):
        ops.append(DeleteEdge(*edge))

    for key in sorted(prev.nodes.keys() - new.nodes.keys()):
        ops.append(DeleteNode(key))

    return ops


def _node_update_ops(
    key: Key,
    old: NodeRecord,
    labels: frozenset[str],
    props: dict,
) -> list[Op]:
    """The ops that turn a node's previous record into its new labels and
    props. Values are compared with their types, so `true` -> `1` is a write."""
    ops: list[Op] = []
    set_ = {
        name: value
        for name, value in props.items()
        if name not in old.props or not same_scalar(old.props[name], value)
    }
    unset = tuple(sorted(old.props.keys() - props.keys()))

    if set_ or unset:
        ops.append(SetProps(key, set_, unset))

    for label in sorted(labels - old.labels):
        ops.append(AddLabel(key, label))

    for label in sorted(old.labels - labels):
        ops.append(RemoveLabel(key, label))

    return ops


def _edge_ops(desired: set[Edge], previous: set[Edge]) -> list[Op]:
    """The ops that turn one node's previous outgoing edges into the desired set."""
    return [
        *(
            CreateEdge(*edge)
            for edge in sorted(desired - previous)
        ),
        *(
            DeleteEdge(*edge)
            for edge in sorted(previous - desired)
        ),
    ]


# --- delete policy ------------------------------------------------------------


def _delete_policy(governing: tuple[LoadedManifest, ...]) -> str:
    """`block` when any manifest that governs the node says so, and when
    nothing is known to govern it: block is the framework default."""
    if not governing:
        return "block"

    blocks = any(
        lm.manifest.on_delete == "block"
        for lm in governing
    )

    return "block" if blocks else "cascade"


def _dependents(
    prev: Snapshot,
    restored: dict[Key, NodeRecord],
    vacated: dict[str, Key],
    survivors: Iterable[FileFacts],
    view: dict[Key, NodeRecord],
    resolver: _EdgeResolver,
    key_before: dict[str, Key],
    *,
    rules_changed: bool = False,
) -> dict[Key, set[Edge]]:
    """For each deleted key, the references that still hold it.

    `restored` holds the deleted nodes. Resolving a surviving file's edges
    with them put back shows which references the file still makes. Such a
    reference holds the deleted node when it continues an edge the node had:

    - its source had an edge into the node before;
    - its file's node had one under another key, the one `key_before` gives
      for the file's path, which is how a dependent that takes a key already
      in the graph arrives;
    - a node that had one is deleted in the same change, which is how a
      renamed dependent arrives.

    The edge type is left out of the comparison, since a rules change can
    rename it. After a rules change the labels are left out too for a file
    whose node had the edge: the node put back may not carry the label the
    new rules gate the reference on.

    A source that was repointed in the same change holds nothing. Neither
    does a reference first written in it, while every node that had an edge
    into the deleted one is still there. A reference to the path of a
    re-keyed file holds the old node, so re-keying a node that others point
    at is a delete with dependents."""
    if not restored:
        return {}

    sources_before: dict[Key, set[Key]] = {}

    for source, _, target in prev.edges:
        if target in restored and source != target:
            sources_before.setdefault(target, set()).add(source)

    with_deleted = {**view, **restored}
    held: dict[Key, set[Edge]] = {}

    for facts in survivors:
        was = key_before.get(facts.path, facts.key)
        had_an_edge_into = {
            target
            for target, sources in sources_before.items()
            if facts.key in sources or was in sources
        }
        still_wanted, _, _ = _resolve_edges(
            facts,
            with_deleted,
            resolver,
            vacated,
            ungated=had_an_edge_into if rules_changed else (),
        )

        for edge in still_wanted:
            target = edge[2]
            a_dependent_left = not sources_before.get(target, set()).isdisjoint(restored)

            if target in had_an_edge_into or a_dependent_left:
                held.setdefault(target, set()).add(edge)

    return held


def _blocked_delete(
    key: Key,
    path: str | None,
    dependents: Iterable[Edge],
) -> CompileError:
    listing = ", ".join(
        f"({s})-[{t}]->({d})"
        for s, t, d in sorted(dependents)
    )
    where = f"{path}: " if path else ""

    return CompileError(
        "BLOCKED_DELETE",
        key,
        f"{where}on_delete=block refuses the delete; dependent edges: {listing}",
    )


def _rekey_warning(
    path: str,
    old_key: Key,
    new_key: Key,
    edited: bool,
    *,
    destroyed: bool,
    created: bool,
) -> CompileWarning:
    """What moved a file's key, and what that does to the graph.

    The tree is the cause when the file's old content gets the new key in the
    new tree, and the file's own edit otherwise. The node under the old key is
    destroyed unless another file takes that key in the same commit. The node
    under the new key is created unless the key was already in the graph, as
    when two files exchange keys."""
    cause = (
        "identity key edited in place"
        if edited
        else "identity key changed by a rule that reads the tree"
    )
    old_node = (
        f"the node keyed {old_key!r} is destroyed"
        if destroyed
        else f"another file takes over the node keyed {old_key!r}"
    )

    if not created:
        new_node = f"this file takes over the node keyed {new_key!r}"
    elif destroyed:
        new_node = f"{new_key!r} created"
    else:
        new_node = f"{new_key!r} is created"

    return CompileWarning(
        "REIDENTIFICATION",
        path,
        f"{cause}: {old_key!r} -> {new_key!r}; {old_node} and {new_node}",
    )


def _no_rules_warning(
    manifests: tuple[LoadedManifest, ...],
) -> list[CompileWarning]:
    """A commit that declares no manifest compiles to an empty graph. That is
    what a misnamed rules folder looks like, so the plan says it."""
    if manifests:
        return []

    return [
        CompileWarning(
            "NO_MANIFESTS",
            MANIFEST_DIR.rstrip("/"),
            "this commit declares no NodeManifest, so none of its files becomes a node",
        )
    ]


# --- the incremental compiler -------------------------------------------------


def compile_delta(
    prev: Snapshot,
    repo: pygit2.Repository,
    old_ref,
    new_ref,
    delta: GitDelta,
) -> Changeset:
    """Compile the change from `old_ref` to `new_ref` into ops, given `prev`,
    the graph at `old_ref` (SPEC §3.2).

    A delta with a path under manifests/, or an `old_ref` of None, is
    compiled in full-refresh mode (SPEC §3.3). Any other delta is compiled
    incrementally with the manifests of `new_ref`, which are those of
    `old_ref` too.

    Errors are reported as CompileError ops, and a changeset with an error
    carries no state ops. They come in the two rounds `materialize` has:
    problems with a file or a manifest first, then, once those are fixed,
    references and deletes.

    A range that changes no file still compiles: it has no state ops, and
    lists the obligations open at the target commit as any other plan does."""
    rules_changed = any(
        path.startswith(MANIFEST_DIR)
        for _, path in delta
    )

    try:
        if old_ref is None or rules_changed:
            return _compile_full_refresh(prev, repo, old_ref, new_ref)

        return _compile_incremental(prev, repo, old_ref, new_ref, delta)
    except ManifestLoadError as exc:
        return [CompileError("MANIFEST_LOAD_ERROR", exc.path, exc.detail)]


def _compile_full_refresh(prev: Snapshot, repo, old_ref, new_ref) -> Changeset:
    """SPEC §3.3: build the graph of `new_ref` whole and compare it with
    `prev` by key.

    A rules change gets the checks a data change gets in incremental mode: a
    delete that on_delete="block" forbids is refused, an in-place key edit is
    warned about, and open obligations are reported. A rules change that
    gives a new key to a file that did not change is refused (commit F2 of
    the demo repository)."""
    try:
        new = _evaluate_tree(repo, TreeView(repo, new_ref))
    except CompileFailed as exc:
        return list(exc.errors)

    ops = diff_snapshots(prev, new.snapshot)
    notes = [*_no_rules_warning(new.manifests), *new.pending]

    if old_ref is None:
        return [*ops, *notes]

    old_tree = TreeView(repo, old_ref)

    try:
        old = _evaluate_tree(repo, old_tree)
    except CompileFailed:
        old = None  # prev did not come from this tree, so no node traces to a file

    old_facts = old.facts if old else {}
    errors, warnings = _rekeys_after_refresh(old, new) if old else ([], [])

    if not errors:
        errors = _blocked_deletes_after_refresh(prev, old_facts, new, old_tree)

    if errors:
        return [*_sorted_errors(errors), *warnings, *notes]

    return [*ops, *warnings, *notes]


def _rekeys_after_refresh(
    old: _TreeFacts,
    new: _TreeFacts,
) -> tuple[list[CompileError], list[CompileWarning]]:
    """Files present at both commits whose key changed, sorted by cause.

    A key moved by the change to the file or to its tree is the same
    REIDENTIFICATION warning incremental mode gives, or nothing for a renamed
    file, whose node is deleted and created again in either mode. A key
    moved by the rules change is REIDENTIFICATION_UNSUPPORTED."""
    old_tree, new_tree = old.resolver.tree, new.resolver.tree
    by_rules: list[tuple[FileFacts, FileFacts]] = []
    warnings: list[CompileWarning] = []

    for was, now in _files_at_both_commits(old, new):
        if now.key == was.key:
            continue

        if _rules_moved_the_key(was, now, old, new):
            by_rules.append((was, now))
        elif was.path == now.path:
            old_text = old_tree.read(was.path)
            by_the_tree = _key_under(new.manifests, was.path, old_text, new_tree) == now.key
            warnings.append(
                _rekey_warning(
                    was.path,
                    was.key,
                    now.key,
                    edited=not by_the_tree,
                    destroyed=was.key not in new.facts,
                    created=now.key not in old.facts,
                )
            )

    return _reidentification_errors(by_rules, old_tree, new_tree), warnings


def _files_at_both_commits(
    old: _TreeFacts,
    new: _TreeFacts,
) -> list[tuple[FileFacts, FileFacts]]:
    """Each node file of the old tree with the same file in the new tree,
    sorted by old path.

    That is the file at the same path. A file whose path holds no node in the
    new tree is followed to a new path with the same content, so a rename
    does not hide a file from the re-key check."""
    old_by_path = {
        facts.path: facts
        for facts in old.facts.values()
    }
    new_by_path = {
        facts.path: facts
        for facts in new.facts.values()
    }
    arrived: dict[str | None, list[FileFacts]] = {}

    for path in sorted(new_by_path.keys() - old_by_path.keys()):
        arrived.setdefault(new.resolver.tree.read(path), []).append(new_by_path[path])

    pairs = []

    for path, was in sorted(old_by_path.items()):
        if path in new_by_path:
            pairs.append((was, new_by_path[path]))
            continue

        same_content = arrived.get(old.resolver.tree.read(path))

        if same_content:
            pairs.append((was, same_content.pop(0)))

    return pairs


def _rules_moved_the_key(
    was: FileFacts,
    now: FileFacts,
    old: _TreeFacts,
    new: _TreeFacts,
) -> bool:
    """Whether the rules change gave a file its new key, and not the change to
    the file or to its tree.

    Each rule set is run over the other commit's version of the file. New
    rules that give the old version its old key leave the file alone, so the
    file's own change moved the key, and any other key is their doing. When
    they make no node of the old version, the old rules are asked about the
    new one: the target's key means the rules change was not needed for it.
    When neither rule set makes a node of the other's version, the identity
    strategies that keyed the old version are applied to the new one."""
    old_tree, new_tree = old.resolver.tree, new.resolver.tree
    under_new_rules = _key_under(new.manifests, was.path, old_tree.read(was.path), old_tree)

    if under_new_rules is not None:
        return under_new_rules != was.key

    new_text = new_tree.read(now.path)
    under_old_rules = _key_under(old.manifests, now.path, new_text, new_tree)

    if under_old_rules is not None:
        return under_old_rules != now.key

    ctx = FileContext(now.path, new_text, tree=new_tree)

    return _key_by_strategies(was.matched, ctx) != now.key


def _key_under(
    manifests: tuple[LoadedManifest, ...],
    path: str,
    text: str,
    tree: TreeView,
) -> Key | None:
    """The key a rule set gives one version of a file in one tree. None when
    the rules make no node of it or cannot be run over it: the rules, the
    text and the tree may come from different commits."""
    try:
        facts = _facts_for(manifests, FileContext(path, text, tree=tree))
    except (_FactProblem, ManifestLoadError):
        return None

    return facts.key if facts is not None else None


def _key_by_strategies(
    matched: tuple[LoadedManifest, ...],
    ctx: FileContext,
) -> Key | None:
    """The key the identity strategies of these manifests give a file, whether
    or not their predicates accept it. None when they give no single key."""
    keys = set()

    for lm in matched:
        strategy = lm.manifest.identity

        if strategy is None:
            continue

        try:
            keys.add(strategy.key(ctx))
        except RAISED_BY_RULES:
            return None

    if not keys:
        return DEFAULT_IDENTITY.key(ctx)

    return keys.pop() if len(keys) == 1 else None


def _reidentification_errors(
    rekeyed: list[tuple[FileFacts, FileFacts]],
    old_tree: TreeView,
    new_tree: TreeView,
) -> list[CompileError]:
    """One REIDENTIFICATION_UNSUPPORTED per responsible manifest module and
    pair of strategies, naming the first few files it would re-key."""
    groups: dict[tuple[str, str, str], list[tuple[FileFacts, FileFacts]]] = {}

    for was, now in rekeyed:
        modules = _changed_modules(was, now, old_tree, new_tree)
        group = (modules, was.identity_used(), now.identity_used())
        groups.setdefault(group, []).append((was, now))

    errors = []

    for (modules, old_strategy, new_strategy), members in sorted(groups.items()):
        shown = "; ".join(
            f"{_same_file(was, now)}: {was.key!r} -> {now.key!r}"
            for was, now in members[:3]
        )
        more = f" (and {len(members) - 3} more)" if len(members) > 3 else ""
        change = (
            f"{new_strategy} gives a new key to"
            if old_strategy == new_strategy
            else f"identity changes from {old_strategy} to {new_strategy} for"
        )
        errors.append(
            CompileError(
                "REIDENTIFICATION_UNSUPPORTED",
                modules,
                f"{change} {len(members)} existing file(s): {shown}{more}. Re-keying "
                "existing nodes through a rules change is not supported (SPEC §3.3).",
            )
        )

    return errors


def _same_file(was: FileFacts, now: FileFacts) -> str:
    """One file's path at both commits, for an error message."""
    if was.path == now.path:
        return was.path

    return f"{was.path} (now {now.path})"


def _changed_modules(
    was: FileFacts,
    now: FileFacts,
    old_tree: TreeView,
    new_tree: TreeView,
) -> str:
    """The manifest modules behind a re-key: those that claim the file at
    either commit and whose source differs between the two. Without one, all
    that claim it."""
    claiming = sorted(
        {
            f"{MANIFEST_DIR}{lm.dataset}.py"
            for lm in (*was.matched, *now.matched)
        }
    )
    changed = [
        module
        for module in claiming
        if old_tree.read(module) != new_tree.read(module)
    ]

    return ", ".join(changed or claiming)


def _claiming(
    manifests: tuple[LoadedManifest, ...],
    path: str,
    tree: TreeView,
) -> tuple[LoadedManifest, ...]:
    """The manifests that accept a file of another commit's tree. A rule that
    raises on such a file was not written for it and does not claim it. The
    others are still asked."""
    ctx = FileContext(path, tree.read(path), tree=tree)
    claimed: list[LoadedManifest] = []

    for lm in manifests:
        try:
            claimed.extend(_matching((lm,), ctx))
        except ManifestLoadError:
            continue

    return tuple(claimed)


def _blocked_deletes_after_refresh(
    prev: Snapshot,
    old_facts: dict[Key, FileFacts],
    new: _TreeFacts,
    old_tree: TreeView,
) -> list[CompileError]:
    """BLOCKED_DELETE for every node the refresh removes while a surviving
    node still refers to it and on_delete=block governs it.

    The rules at the target commit decide (SPEC §3.5): they are run over the
    node's old file, and give both its policy and the labels a reference to
    it is gated on. A file none of them claims, or none of them can read,
    keeps the policy of the rules that last claimed it. It keeps its labels
    too, and takes the ones those datasets have at the target commit, so a
    reference to a relabelled dataset still finds it."""
    restored: dict[Key, NodeRecord] = {}
    governing: dict[Key, tuple[LoadedManifest, ...]] = {}
    vacated: dict[str, Key] = {}

    for key in sorted(prev.nodes.keys() - new.snapshot.nodes.keys()):
        record = prev.nodes[key]
        was = old_facts.get(key)

        if was is None:
            restored[key], governing[key] = record, ()
            continue

        claimed = _claiming(new.manifests, was.path, old_tree)

        if claimed:
            labels = frozenset(lm.manifest.label for lm in claimed)
        else:
            labels = record.labels.union(
                *(
                    new.resolver.dataset_labels.get(lm.dataset, frozenset())
                    for lm in was.matched
                )
            )

        restored[key] = NodeRecord(labels, record.props)
        governing[key] = claimed or was.matched
        vacated[was.path] = key

    key_before = {
        facts.path: key
        for key, facts in old_facts.items()
    }
    held = _dependents(
        prev,
        restored,
        vacated,
        new.facts.values(),
        new.snapshot.nodes,
        new.resolver,
        key_before,
        rules_changed=True,
    )
    errors = []

    for key in sorted(held):
        was = old_facts.get(key)

        if _delete_policy(governing[key]) == "block":
            errors.append(_blocked_delete(key, was.path if was else None, held[key]))

    return errors


def _moved_by_the_tree(
    resolver: _EdgeResolver,
    old_tree: TreeView,
    data_paths: list[str],
    delta_paths: set[str],
) -> list[str]:
    """Files outside the delta whose rules asked the tree a question that the
    old tree answers differently.

    A predicate that calls ctx.exists() or ctx.children() ties a file's
    labels, key and node-ness to paths outside the file. Rules are pure, so a
    file whose every query has the same answer in both trees evaluates the
    same in both. The rest are compiled as if they had been modified.

    Every file of the new tree is evaluated here, in the order the rebuild
    reads them, so a rule that raises is reported against the same file by
    both."""
    moved = []

    for path in data_paths:
        queries = resolver.evaluate(path).queries

        if path not in delta_paths and queries and not same_answers(queries, old_tree):
            moved.append(path)

    return moved


def _mismatch(
    facts: FileFacts,
    old_tree: TreeView,
    found: str,
) -> StateMismatchError:
    """The error for a file whose key contradicts the previous state. `found` is
    the rest of a sentence about that state."""
    rules = ", ".join(
        lm.qualname
        for lm in facts.matched
    )

    return StateMismatchError(
        f"{facts.path!r} has the key {facts.key!r} under {rules}, and the graph built for "
        f"commit {old_tree.sha[:7]} {found}. Either a manifest gave two answers for one "
        "file, which SPEC §2.4 rules out, or that graph is of another commit"
    )


def _compile_incremental(
    prev: Snapshot,
    repo,
    old_ref,
    new_ref,
    delta: GitDelta,
) -> Changeset:
    old_tree = TreeView(repo, old_ref)
    new_tree = TreeView(repo, new_ref)
    manifests = load_manifests(repo, new_tree)

    resolver = _EdgeResolver(manifests, new_tree)
    errors: list[CompileError] = list(resolver.rule_target_errors())
    rekeyed: list[tuple[str, Key, Key, bool]] = []
    pending_out: list[PendingEdge] = []

    data_paths = new_tree.data_paths()
    delta_paths = {path for _, path in delta}
    moved = _moved_by_the_tree(resolver, old_tree, data_paths, delta_paths)
    entries = [
        *(
            (status, path)
            for status, path in sorted(delta)
            if is_data_path(path)
        ),
        *(("M", path) for path in moved),
    ]

    # --- reconciling the files of the delta by key (SPEC §3.2) ---------------

    """
    For every M or D entry the old key comes from identity resolution on the
    file's old content, and for A and M the new key comes from the new
    content. Entries are reconciled per key, which is what makes B1 compile
    to nothing under FieldIdentity: the D and the A meet on the same key.
    """
    old_side: dict[Key, FileFacts] = {}  # keys whose old contribution is withdrawn
    new_claimants: dict[Key, list[FileFacts]] = {}
    key_before: dict[str, Key] = {}  # the key each delta file's node had

    for status, path in entries:
        old_facts = new_facts = None

        # A submodule at a data path is no data file, in either tree.
        if status in ("M", "D") and old_tree.kind(path) != "submodule":
            old_text = old_tree.read(path)

            if old_text is None:
                raise StateMismatchError(
                    f"the delta lists {status} {path!r}, and commit {old_tree.sha[:7]} holds no "
                    "such file; compile_delta takes the git_delta of its own two commits"
                )

            try:
                old_facts = _facts_for(manifests, FileContext(path, old_text, tree=old_tree))
            except _FactProblem as problem:
                errors.append(problem.op)

            if old_facts is not None:
                if old_facts.key not in prev.nodes:
                    raise _mismatch(old_facts, old_tree, "lacks that node")

                old_side[old_facts.key] = old_facts
                key_before[path] = old_facts.key

        if status in ("A", "M"):
            evaluated = resolver.evaluate(path)
            new_facts = evaluated.facts

            if evaluated.problem is not None:
                errors.append(evaluated.problem)

            if new_facts is not None:
                new_claimants.setdefault(new_facts.key, []).append(new_facts)

        if old_facts is not None and new_facts is not None and old_facts.key != new_facts.key:
            by_the_tree = _key_under(manifests, path, old_text, new_tree) == new_facts.key
            rekeyed.append((path, old_facts.key, new_facts.key, not by_the_tree))

    # --- duplicate keys (B4): the silent dict merge, made loud ---------------
    new_side: dict[Key, FileFacts] = {}

    for key in sorted(new_claimants):
        candidates = new_claimants[key]
        held_outside_the_delta = key in prev.nodes and key not in old_side

        if len(candidates) > 1 or held_outside_the_delta:
            # The error names every file of the tree with this key, as the rebuild does.
            claimants = _claimants(resolver, data_paths, key)

            if len(claimants) < 2:
                raise _mismatch(
                    candidates[0],
                    old_tree,
                    "holds that node, though the compile found no file of the commit with that key",
                )

            errors.append(_duplicate_key(key, claimants))
        else:
            new_side[key] = candidates[0]

    """
    File-level problems are reported on their own, as the rebuild reports
    them. Carrying on would count a broken file's node as deleted and every
    reference to it as dangling.
    """
    if errors:
        return _sorted_errors(errors)

    arriving = set(new_side)
    deleted = set(old_side) - arriving
    warnings = [
        _rekey_warning(
            path,
            old_key,
            new_key,
            edited,
            destroyed=old_key in deleted,
            created=new_key not in prev.nodes,
        )
        for path, old_key, new_key, edited in rekeyed
    ]
    warnings.extend(_no_rules_warning(manifests))

    ops: list[Op] = []

    # --- node ops for arriving keys ------------------------------------------

    # Old props come from prev state, which the ledger makes authoritative.
    for key in sorted(arriving):
        facts = new_side[key]

        if key in prev.nodes:
            ops.extend(_node_update_ops(key, prev.nodes[key], facts.labels, facts.props))
        else:
            ops.append(CreateNode(key, facts.labels, facts.props))

    # --- edge reconciliation (§1.1, §1.2) ------------------------------------

    """
    The view a reference resolves against: prev state minus everything
    withdrawn, plus the creates and updates of this changeset.
    """
    effective: dict[Key, NodeRecord] = dict(prev.nodes)

    for key in old_side:
        effective.pop(key, None)

    for key, facts in new_side.items():
        effective[key] = NodeRecord(facts.labels, facts.props)

    outgoing: dict[Key, set[Edge]] = {}

    for edge in prev.edges:
        outgoing.setdefault(edge[0], set()).add(edge)

    """
    The delete policy needs the facts of every file of the delta, which may
    have written a reference in this change, and of the untouched files
    whose node had an edge into a deleted node.
    """
    points_at_deleted = {
        edge[0]
        for edge in prev.edges
        if edge[2] in deleted
    }
    survivors: list[FileFacts] = []

    for key in sorted(arriving):
        facts = new_side[key]
        desired, node_pending, edge_errors = _resolve_edges(facts, effective, resolver)
        errors.extend(edge_errors)
        pending_out.extend(node_pending)
        ops.extend(_edge_ops(desired, outgoing.get(key, set())))
        survivors.append(facts)

    """
    The derived views (§1.2). A node whose file is outside the delta can gain
    edges (its deferred target arrives: A3, C3), lose them (its target
    vanished, re-keyed, or lost the gating label), or trip a fail policy.
    Labels do not identify the manifests that govern a node, so each untouched
    file is evaluated against the new tree and its whole outgoing edge set is
    diffed against prev, the same as for an arriving node. Its open
    obligations are reported whether or not its edges changed, so a plan
    lists every obligation open at the target commit. That costs O(state)
    per compile.
    """
    reconciled = delta_paths | set(moved)

    for path in data_paths:
        if path in reconciled:
            continue

        facts = resolver.facts_at(path)

        if facts is None:
            continue

        src_key = facts.key

        if src_key in new_side or src_key in old_side:
            continue  # reconciled above (or being vacated)

        if src_key not in prev.nodes:
            raise _mismatch(facts, old_tree, "lacks that node")

        if src_key in points_at_deleted:
            survivors.append(facts)

        previous = outgoing.get(src_key, set())
        desired, node_pending, edge_errors = _resolve_edges(facts, effective, resolver)

        # A failing reference counts even when a second rule still yields the same edge.
        errors.extend(edge_errors)
        pending_out.extend(node_pending)
        ops.extend(_edge_ops(desired, previous))

    """
    Deletions, by policy (E1 cascade, E2 block). Every edge into a deleted
    node was dropped above by its source, because the node is gone from the
    view. What is left is the node's own outgoing edges and the node.
    """
    vacated = {
        old_side[key].path: key
        for key in deleted
    }
    restored = {
        key: prev.nodes[key]
        for key in deleted
    }
    held = _dependents(prev, restored, vacated, survivors, effective, resolver, key_before)

    for key in sorted(deleted):
        facts = old_side[key]

        if key in held and _delete_policy(facts.matched) == "block":
            errors.append(_blocked_delete(key, facts.path, held[key]))
            continue

        ops.extend(
            DeleteEdge(*edge)
            for edge in sorted(outgoing.get(key, set()))
        )
        ops.append(DeleteNode(key))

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
