"""The database side: settings, the ledger and apply (SPEC §7).

The ledger is one node, `(:_StagingMeta {applied_ref})`. It also carries
`singleton: true`, which a uniqueness constraint holds to one node. An apply
is one transaction:

1. Write-lock the ledger node, read `applied_ref`, and move it to the plan's
   `to_ref` if it equals the plan's `from_ref`. A plan compiled from another
   commit is refused, and of two applies that start together the second
   waits for the first and then finds the ledger moved.
2. Run the plan's statements in phase order.
3. Commit, which moves the graph and the ledger together.

`apply_plan` and `cold_start` take a `stopped` function, call it between
statements, and roll back when it returns true. The command line uses it for
Ctrl-C.

Data of other origin in the same database: a property the compiler did not
write survives every update, because SetProps is `SET n += $set`. A
relationship the compiler did not write stops the delete of its node, because
DeleteNode is a plain DELETE.

Settings come from the environment and `.env` (LOCAL_NEO4J_URI, _USER,
_PASSWORD). Inside a container "localhost" is the container itself, so a
local host in the URI is replaced with Docker's alias for the host machine.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from dotenv import load_dotenv

from .errors import ApplyError, ApplyInterrupted
from .ops import DeleteNode
from .plan import Plan, build_init_plan, describe_op
from .text import visible

LOCAL_HOSTS = {"localhost", "127.0.0.1", "0.0.0.0"}
DOCKER_HOST_ALIAS = "host.docker.internal"
BOLT_SCHEMES = ("neo4j", "neo4j+s", "neo4j+ssc", "bolt", "bolt+s", "bolt+ssc")


@dataclass(frozen=True)
class Neo4jSettings:
    uri: str
    user: str
    password: str
    rewritten: bool  # True when the host was swapped for Docker's alias


def in_container() -> bool:
    return os.environ.get("IN_CONTAINER") == "1" or Path("/.dockerenv").exists()


def resolve_settings(
    env_file: str | os.PathLike | None = None,
) -> Neo4jSettings:
    """Read Neo4j settings from the environment, falling back to `env_file`
    (or ./.env). Real environment variables win over the file.

    Raises ValueError for an address that is no Bolt URI with a host. The
    driver would read `bolt://:7687` as the local machine, which is where a
    template with an unset host name ends up."""
    load_dotenv(env_file or Path.cwd() / ".env")
    uri = os.environ.get("LOCAL_NEO4J_URI", "neo4j://127.0.0.1:7687")
    user = os.environ.get("LOCAL_NEO4J_USER", "neo4j")
    password = os.environ.get("LOCAL_NEO4J_PASSWORD", "")

    rewritten = False
    parts = urlsplit(uri)

    if parts.scheme not in BOLT_SCHEMES or not parts.hostname:
        schemes = ", ".join(
            f"{scheme}://"
            for scheme in BOLT_SCHEMES
        )

        raise ValueError(f"LOCAL_NEO4J_URI is {uri!r}; it must name a host after one of {schemes}")

    if in_container() and parts.hostname in LOCAL_HOSTS:
        netloc = f"{DOCKER_HOST_ALIAS}:{parts.port or 7687}"
        uri = urlunsplit((parts.scheme, netloc, parts.path, parts.query, parts.fragment))
        rewritten = True

    return Neo4jSettings(uri=uri, user=user, password=password, rewritten=rewritten)


_MISSING_REF = (
    "the ledger records no commit; set applied_ref to the commit the graph matches "
    "or rebuild the graph"
)
ROLLED_BACK = "the transaction was rolled back, so the graph and the ledger are unchanged"


def _run_statements(tx, plan: Plan, stopped=None) -> None:
    """Run the plan's statements in phase order. A statement the database
    refuses raises ApplyError naming the op it came from. `stopped` is asked
    before each statement and once more after the last."""
    from neo4j.exceptions import Neo4jError

    from .emit import emit_op
    from .order import order_state_ops

    ordered = order_state_ops(plan.changeset)
    deletes = [
        op
        for op in ordered
        if isinstance(op, DeleteNode)
    ]

    for op in ordered:
        if deletes and op is deletes[0]:
            _stop_if_asked(stopped)
            _refuse_unmanaged_relationships(tx, deletes)

        for statement in emit_op(op):
            _stop_if_asked(stopped)

            try:
                """
                consume() makes the server run the statement now, so a
                refusal is raised here, against this op.
                """
                tx.run(statement.cypher, statement.params).consume()
            except Neo4jError as exc:
                raise ApplyError(
                    f"the database refused `{describe_op(op)}`: {exc.message or exc}; {ROLLED_BACK}"
                ) from exc

    _stop_if_asked(stopped)


def _stop_if_asked(stopped) -> None:
    """Raise ApplyInterrupted if the caller's `stopped` function says to.

    The calls sit between statements. The connection is idle there, so the
    rollback that follows the exception is an ordinary one."""
    if stopped is not None and stopped():
        raise ApplyInterrupted(f"interrupted before the commit; {ROLLED_BACK}")


def _refuse_unmanaged_relationships(tx, deletes: list[DeleteNode]) -> None:
    """Raise ApplyError if a node the plan is about to delete still has a
    relationship.

    Node deletes are the last phase, so the plan's own edges on these nodes
    are gone and anything left was written by someone else. Neo4j would
    refuse the delete at commit and name the node by an internal id; this
    names it by key."""
    rows = tx.run(
        "UNWIND $keys AS key MATCH (n:_Staged {_key: key})-[r]-() "
        "RETURN key, collect(DISTINCT type(r)) AS types ORDER BY key",
        {"keys": [op.key for op in deletes]},
    )
    held = [
        f"`{describe_op(DeleteNode(row['key']))}` still has "
        + ", ".join(
            visible(name)
            for name in sorted(row["types"])
        )
        for row in rows
    ]

    if not held:
        return

    more = f" (and {len(held) - 5} more)" if len(held) > 5 else ""

    raise ApplyError(
        "the plan deletes a node that has relationships the plan does not manage: "
        f"{'; '.join(held[:5])}{more}; {ROLLED_BACK}"
    )


def _commit(tx) -> None:
    """Commit, turning a refusal at commit time into ApplyError. Neo4j checks
    some constraints only then."""
    from neo4j.exceptions import Neo4jError

    try:
        tx.commit()
    except Neo4jError as exc:
        raise ApplyError(
            f"the database refused the plan at commit: {exc.message or exc}; {ROLLED_BACK}"
        ) from exc


def _locked_ledger(tx) -> list[str | None]:
    """Write-lock every ledger node for the rest of the transaction and
    return the ref each one records.

    The write comes before the read. Neo4j reads committed data without
    taking a lock, so a transaction that compared `applied_ref` first and
    then waited for the lock would act on the value from before its wait,
    and two applies from one ref would both go through."""
    rows = tx.run(
        "MATCH (m:_StagingMeta) SET m._lock = true "
        "WITH m RETURN m.applied_ref AS applied_ref"
    )

    return [row["applied_ref"] for row in rows]


"""
What `gse apply --init` asks of the database. Managed nodes are unique by
`_key`, which the ordering contract assumes (SPEC §5). Every ledger node
carries `singleton: true`, so the second constraint allows one ledger: of two
cold starts that begin together, the second waits at its CREATE and fails.
"""
CONSTRAINTS = (
    "CREATE CONSTRAINT graphstage_staged_key IF NOT EXISTS "
    "FOR (n:_Staged) REQUIRE n._key IS UNIQUE",
    "CREATE CONSTRAINT graphstage_one_ledger IF NOT EXISTS "
    "FOR (m:_StagingMeta) REQUIRE m.singleton IS UNIQUE",
)


def init_ledger(
    driver,
    repo,
    ref,
    database: str | None = None,
    *,
    stopped=None,
) -> Plan:
    """`gse apply --init <ref>`: compile the commit's whole graph and start a
    database from it. Returns the plan it applied."""
    plan = build_init_plan(repo, ref)  # raises CompileFailed on a broken tree
    cold_start(driver, plan, database, stopped=stopped)

    return plan


def cold_start(
    driver,
    plan: Plan,
    database: str | None = None,
    *,
    stopped=None,
) -> None:
    """Start a database from a cold-start plan, as `build_init_plan` makes.

    Creates the two constraints, then in one transaction: refuses if the
    database already has a ledger or managed nodes, creates the
    (:_StagingMeta) singleton stamped with applied_ref = plan.to_ref, and
    replays the plan.

    `stopped`, if given, is called between statements. When it returns true
    the transaction is rolled back and ApplyInterrupted raised. The
    constraints stay."""
    from neo4j.exceptions import ConstraintError

    from .errors import LedgerError, PlanUnappliable
    from .ops import compile_errors

    errors = tuple(compile_errors(plan.changeset))

    if errors:
        raise PlanUnappliable(errors)

    if plan.from_ref is not None:
        raise LedgerError("a cold start takes a plan with no from_ref; apply this one with apply_plan")

    with driver.session(database=database) as session:
        # Schema operations cannot share a transaction with data operations.
        for constraint in CONSTRAINTS:
            session.run(constraint).consume()

        with session.begin_transaction() as tx:
            ledger = tx.run(
                "MATCH (m:_StagingMeta) RETURN count(m) AS n, count(m.applied_ref) AS refs"
            ).single()

            if ledger["n"] == 1 and not ledger["refs"]:
                raise LedgerError(_MISSING_REF)

            if ledger["n"]:
                raise LedgerError(
                    "a (:_StagingMeta) ledger already exists; refusing to re-init "
                    "(wipe the database first if a cold start is really what you want)"
                )

            managed = tx.run("MATCH (n:_Staged) RETURN count(n) AS n").single()["n"]

            if managed:
                """
                A cold start creates and updates. It deletes nothing, so
                every leftover node the commit does not produce would stay
                in a graph the ledger calls complete.
                """
                raise LedgerError(
                    f"this database has no ledger and {managed} managed (:_Staged) node(s) "
                    "left from an earlier graph; remove them before a cold start "
                    "(MATCH (n:_Staged) DETACH DELETE n)"
                )

            try:
                tx.run(
                    "CREATE (m:_StagingMeta {singleton: true, applied_ref: $ref})",
                    {"ref": plan.to_ref},
                ).consume()
            except ConstraintError as exc:
                raise LedgerError(
                    "another `gse apply --init` created the ledger while this one was "
                    "starting; nothing was written by this one"
                ) from exc

            _run_statements(tx, plan, stopped)
            _commit(tx)


def apply_plan(
    driver,
    plan: Plan,
    database: str | None = None,
    *,
    stopped=None,
) -> None:
    """One transaction, per SPEC §7:

    1. Compare-and-swap the ledger from plan.from_ref to plan.to_ref. A
       ledger at another ref is StalePlanError; a missing ledger, a missing
       applied_ref or multiple ledgers raise LedgerError.
       Neither failure advances the ledger.
    2. Execute the plan's statements in phase order.
    3. Commit — graph and ledger move together, or neither moves.

    Refuses a plan containing CompileError ops (PlanUnappliable) before
    opening a session at all.

    `stopped`, if given, is called between statements. When it returns true
    the transaction is rolled back and ApplyInterrupted raised."""
    from .errors import LedgerError, PlanUnappliable, StalePlanError
    from .ops import compile_errors

    errors = tuple(compile_errors(plan.changeset))

    if errors:
        raise PlanUnappliable(errors)

    if plan.from_ref is None:
        raise LedgerError("cold-start plans go through init_ledger / `gse apply --init`")

    with driver.session(database=database) as session:
        with session.begin_transaction() as tx:
            recorded = _locked_ledger(tx)

            if not recorded:
                raise LedgerError(
                    "this database has no ledger; run `gse apply --init <ref>` first"
                )

            if len(recorded) > 1:
                raise LedgerError(
                    f"this database has {len(recorded)} (:_StagingMeta) ledger nodes, at "
                    f"{', '.join(sorted(str(ref)[:7] for ref in recorded))}; "
                    "delete all but the one the graph matches, then apply again"
                )

            if recorded[0] is None:
                raise LedgerError(_MISSING_REF)

            if recorded[0] != plan.from_ref:
                raise StalePlanError(
                    f"the ledger is at {str(recorded[0])[:7]} and this plan starts from "
                    f"{plan.from_ref[:7]}, so the graph has moved since the plan was "
                    f"compiled; re-plan from {recorded[0]}"
                )

            tx.run(
                "MATCH (m:_StagingMeta) SET m.applied_ref = $to_ref REMOVE m._lock",
                {"to_ref": plan.to_ref},
            ).consume()
            _run_statements(tx, plan, stopped)
            _commit(tx)
