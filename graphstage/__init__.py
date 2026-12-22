"""graphstage compiles the git history of a repository of data files into
plans that keep a graph database in step with it.

Each YAML or JSON file is a node. Manifests, Python classes committed under
`manifests/`, give the files their labels, keys and edges. The change between
two commits compiles to a list of ops, and a plan applies them to Neo4j in
one transaction.

`compile_delta` is checked against `materialize`, which builds the graph of a
commit from nothing. For every pair of commits whose changeset holds no
error::

    apply_changeset(prev, compile_delta(prev, repo, old, new, delta)) == materialize(repo, new)
"""

from __future__ import annotations

from .compile import apply_changeset, compile_delta, diff_snapshots, materialize
from .emit import Statement, emit, emit_op
from .errors import (
    ApplyError,
    ApplyInterrupted,
    CompileFailed,
    DataFileError,
    EmitError,
    GraphStageError,
    LedgerError,
    ManifestLoadError,
    MissingIdentityFieldError,
    MissingObjectError,
    PlanFormatError,
    PlanUnappliable,
    StalePlanError,
    StateMismatchError,
    UnknownRefError,
)
from .gitio import GitDelta, TreeView, git_delta, resolve_commit
from .loader import LoadedManifest, load_manifests
from .manifest import (
    DEFAULT_IDENTITY,
    EdgeRule,
    FieldIdentity,
    FileContext,
    IdentityStrategy,
    NodeManifest,
    PathIdentity,
    canon,
)
from .model import Edge, Key, NodeRecord, Scalar, Snapshot, Value, same_scalar
from .ops import (
    AddLabel,
    AnnotationOp,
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
    StateOp,
    compile_errors,
    compile_warnings,
    op_from_dict,
    op_to_dict,
    pending_edges,
    state_ops,
)
from .order import order_state_ops, phase_of
from .plan import (
    Plan,
    build_init_plan,
    build_plan,
    describe_annotation,
    describe_op,
    plan_from_json,
    plan_to_json,
    render_cold_start,
    render_plan,
)

__version__ = "0.2.1"

__all__ = [
    "AddLabel", "AnnotationOp", "ApplyError", "ApplyInterrupted", "Changeset",
    "CompileError", "CompileFailed", "CompileWarning", "CreateEdge", "CreateNode",
    "DEFAULT_IDENTITY", "DataFileError", "DeleteEdge", "DeleteNode", "Edge",
    "EdgeRule", "EmitError", "FieldIdentity", "FileContext", "GitDelta",
    "GraphStageError", "IdentityStrategy", "Key", "LedgerError",
    "LoadedManifest", "ManifestLoadError", "MissingIdentityFieldError",
    "MissingObjectError", "NodeManifest", "NodeRecord", "Op", "PathIdentity",
    "PendingEdge", "Plan", "PlanFormatError", "PlanUnappliable", "RemoveLabel",
    "Scalar", "SetProps", "Snapshot", "StalePlanError", "StateMismatchError",
    "StateOp", "Statement", "TreeView", "UnknownRefError", "Value",
    "apply_changeset", "build_init_plan", "build_plan", "canon",
    "compile_delta", "compile_errors", "compile_warnings",
    "describe_annotation", "describe_op", "diff_snapshots", "emit", "emit_op",
    "git_delta", "load_manifests", "materialize", "op_from_dict", "op_to_dict",
    "order_state_ops", "pending_edges", "phase_of", "plan_from_json",
    "plan_to_json", "render_cold_start", "render_plan", "resolve_commit",
    "same_scalar", "state_ops",
]
