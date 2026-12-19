"""graphstage — compile git history of YAML data files, interpreted by Python
strategy manifests, into reviewable, oracle-verified openCypher migration
plans. Terraform's plan/apply discipline; git as the state file; the full
rebuild as the oracle.

The thesis (SPEC v2): identity is a declared policy, labels are derived
adjectives, edges are views over data — and every incremental shortcut is
proven against a from-scratch rebuild after every commit:

    apply_changeset(state_{n-1}, compile_delta(...)) == materialize(repo, ref_n)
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
from .model import Edge, Key, NodeRecord, Scalar, Snapshot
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
    describe_op,
    plan_from_json,
    plan_to_json,
    render_cold_start,
    render_plan,
)

__version__ = "0.1.0"

__all__ = [
    "AddLabel", "AnnotationOp", "ApplyError", "ApplyInterrupted", "Changeset",
    "CompileError", "CompileFailed", "CompileWarning", "CreateEdge", "CreateNode",
    "DEFAULT_IDENTITY", "DataFileError", "DeleteEdge", "DeleteNode", "Edge",
    "EdgeRule", "EmitError", "FieldIdentity", "FileContext", "GitDelta",
    "GraphStageError", "IdentityStrategy", "Key", "LedgerError",
    "LoadedManifest", "ManifestLoadError", "MissingIdentityFieldError",
    "MissingObjectError", "NodeManifest", "NodeRecord", "Op", "PathIdentity",
    "PendingEdge", "Plan",
    "PlanFormatError", "PlanUnappliable", "RemoveLabel", "Scalar", "SetProps",
    "Snapshot", "StalePlanError", "StateOp", "Statement", "TreeView",
    "UnknownRefError", "apply_changeset", "build_init_plan", "build_plan",
    "canon", "compile_delta", "compile_errors", "compile_warnings",
    "describe_op", "diff_snapshots", "emit", "emit_op", "git_delta",
    "load_manifests", "materialize", "op_from_dict", "op_to_dict",
    "order_state_ops", "pending_edges", "phase_of", "plan_from_json",
    "plan_to_json", "render_cold_start", "render_plan", "resolve_commit",
    "state_ops",
]
