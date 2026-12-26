"""graphstage compiles the git history of a repository of data files into
plans that keep a graph database in step with it.

Python classes committed under `manifests/` say which YAML and JSON files are
nodes, and which fields give their keys, properties and relationships. A
`Compiler` compiles a commit to its graph, and two commits to a plan: the list
of changes that leads from the graph of one to the graph of the other. For
every two commits that compile without an error::

    old, new = compiler.compile(a), compiler.compile(b)
    apply_ops(old.graph, compiler.plan(a, b).ops) == new.graph

`graphstage.load` brings a database to a commit and compares it with one, and
`graphstage.db` applies a plan. They are imported by name, because they need
the Neo4j driver of `pip install "graphstage[apply]"`.
"""

from __future__ import annotations

from .cache import Cache
from .compiler import Compiled, Compiler, Source
from .errors import (
    ApplyError,
    ApplyInterrupted,
    DocumentError,
    ForeignRelationships,
    GraphStageError,
    LedgerError,
    LoadRefused,
    MissingObjectError,
    OpError,
    PlanFormatError,
    PlanUnappliable,
    RulesDiffer,
    RulesError,
    StalePlanError,
    UnknownRefError,
)
from .manifest import (
    EdgeRule,
    FieldIdentity,
    File,
    Folder,
    GraphRules,
    Ignored,
    Label,
    NodeManifest,
    ParentEdge,
    Part,
    PathIdentity,
    any_of,
)
from .model import NodeRecord, Snapshot
from .node import Node
from .ops import (
    AddLabel,
    CompileError,
    CompileWarning,
    CreateEdge,
    CreateNode,
    DeleteEdge,
    DeleteNode,
    PendingEdge,
    RemoveLabel,
    SetEdgeProps,
    SetProps,
    apply_ops,
    diff,
)
from .plan import Plan, Side, read_plan, render_plan, write_plan
from .reader import read_document

__version__ = "0.3.0"

__all__ = [
    "AddLabel", "ApplyError", "ApplyInterrupted", "Cache", "CompileError", "CompileWarning", "Compiled",
    "Compiler", "CreateEdge", "CreateNode", "DeleteEdge", "DeleteNode", "DocumentError",
    "EdgeRule", "FieldIdentity", "File", "Folder", "ForeignRelationships", "GraphRules",
    "GraphStageError", "Ignored", "Label", "LedgerError", "LoadRefused", "MissingObjectError",
    "Node", "NodeManifest", "NodeRecord", "OpError", "ParentEdge", "Part", "PathIdentity",
    "PendingEdge", "Plan", "PlanFormatError", "PlanUnappliable", "RemoveLabel", "RulesDiffer",
    "RulesError", "SetEdgeProps", "SetProps", "Side", "Snapshot", "Source", "StalePlanError",
    "UnknownRefError", "any_of", "apply_ops", "diff", "read_document", "read_plan", "render_plan",
    "write_plan",
]
