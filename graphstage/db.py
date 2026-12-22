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

A statement that the database refuses inside the transaction raises
ApplyError, whether it is an op of the plan or a statement of the apply's
own, and so does a refused commit. A commit that brings the session no new
bookmark raises the driver's IncompleteCommit, as a connection lost during
the commit does: the server has not confirmed it. A plan from a commit to
itself is exempt from that check. An error of the database at commit that
is no refusal, such as DatabaseUnavailable, raises IncompleteCommit as well.

`apply_plan` and `cold_start` take a `stopped` function, call it between
statements, and roll back when it returns true. The command line uses it for
Ctrl-C.

Data of other origin in the same database: a property the compiler did not
write survives each update that does not name it, because SetProps is
`SET n += $set`. A relationship the compiler did not write stops the delete
of its node, because DeleteNode is a plain DELETE. Managed edges carry no
mark, so a relationship between two managed nodes with the type and direction
of a planned edge is taken for that edge: CreateEdge finds it, and DeleteEdge
deletes it.

Settings come from the environment and `.env` (LOCAL_NEO4J_URI, _USER,
_PASSWORD). Inside a container "localhost" is the container itself, so a
local host in the URI is replaced with Docker's alias for the host machine.
"""

from __future__ import annotations

import os
import sys
import time
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from dotenv import load_dotenv

from .errors import (
    ApplyError,
    ApplyInterrupted,
    EmitError,
    LedgerError,
    PlanUnappliable,
    StalePlanError,
)
from .ops import (
    DeleteEdge,
    DeleteNode,
    changeset_problem,
    compile_errors,
    op_problem,
    state_ops,
)
from .plan import Plan, build_init_plan, describe_op, is_commit_id, shown_ref
from .text import shown, visible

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
    (or ./.env). Real environment variables win over the file. Settings read
    from a file are put into the environment, so they win over the file of a
    later call.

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


ROLLED_BACK = "the transaction was rolled back, so the graph and the ledger are unchanged"


def _refusal(what: str, exc) -> ApplyError:
    """The ApplyError for a statement or a commit that the database refused.
    It carries the database's status code and the driver's answer to whether
    the apply can succeed when it is run again. `exc` is the driver's
    Neo4jError, and the caller raises the result from it."""
    return ApplyError(
        f"the database refused {what}: {exc.message or exc}; {ROLLED_BACK}",
        code=exc.code,
        retryable=exc.is_retryable(),
    )


@contextmanager
def _own_statement(step: str):
    """A statement inside the transaction that belongs to the apply and to no
    op of the plan. A refusal by the database is raised as ApplyError, which
    names the step."""
    from neo4j.exceptions import Neo4jError

    try:
        yield
    except Neo4jError as exc:
        raise _refusal(step, exc) from exc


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

            with _own_statement("the look for relationships that the plan does not manage"):
                _refuse_unmanaged_relationships(tx, plan)

        for statement in emit_op(op):
            _stop_if_asked(stopped)

            try:
                """
                consume() makes the server run the statement now, so a
                refusal is raised here, against this op.
                """
                tx.run(statement.cypher, statement.params).consume()
            except Neo4jError as exc:
                raise _refusal(f"`{describe_op(op)}`", exc) from exc

    _stop_if_asked(stopped)


def _stop_if_asked(stopped) -> None:
    """Raise ApplyInterrupted if the caller's `stopped` function says to.

    The calls sit between statements. The connection is idle there, so the
    rollback that follows the exception is an ordinary one."""
    if stopped is not None and stopped():
        raise ApplyInterrupted(f"interrupted before the commit; {ROLLED_BACK}")


def _refuse_unmanaged_relationships(
    runner,
    plan: Plan,
    rolled_back: bool = False,
) -> None:
    """Raise ApplyError if a node the plan deletes has a relationship the plan
    does not delete. Neo4j would refuse the delete at commit and name the node
    by an internal id; this names it by key.

    `runner` is the open transaction, just before its node deletes, when the
    plan's own edges are gone. With `rolled_back` it is the session after a
    refused commit. Those edges are back then, and are left out.

    A relationship that another session deletes while the query runs comes
    back with a null type, and is left out as well."""
    keys = [
        op.key
        for op in plan.changeset
        if isinstance(op, DeleteNode)
    ]
    restored = {
        (op.src_key, op.type, op.dst_key)
        for op in plan.changeset
        if rolled_back and isinstance(op, DeleteEdge)
    }
    rows = runner.run(
        "UNWIND $keys AS key MATCH (n:_Staged {_key: key})-[r]-() WITH DISTINCT key, r "
        "RETURN key, startNode(r)._key AS src, type(r) AS type, endNode(r)._key AS dst, "
        "count(*) AS found ORDER BY key",
        {"keys": keys},
    )
    unmanaged: dict[str, set[str]] = {}
    doubled: dict[str, set[str]] = {}

    for row in rows:
        if row["type"] is None:
            continue

        if (row["src"], row["type"], row["dst"]) not in restored:
            unmanaged.setdefault(row["key"], set()).add(row["type"])
        elif row["found"] > 1:
            doubled.setdefault(row["key"], set()).add(row["type"])

    # DeleteEdge deletes every copy it finds, so a copy is in the way only if it came later.
    held = [
        f"`{describe_op(DeleteNode(key))}` still has "
        + ", ".join(
            visible(name)
            for name in sorted(names)
        )
        for key, names in (unmanaged or doubled).items()
    ]

    if not held:
        return

    more = f" (and {len(held) - 5} more)" if len(held) > 5 else ""

    raise ApplyError(
        "the plan deletes a node that has relationships the plan does not manage: "
        f"{'; '.join(held[:5])}{more}; {ROLLED_BACK}"
    )


@contextmanager
def _transaction(session):
    """The transaction of an apply, rolled back when the block is left with
    an error that the database and the driver did not raise: a ledger at
    another commit, an interruption, a relationship the plan does not manage.
    The session holds the connection then, and the write lock on the ledger
    goes with the rollback.

    An error of the database or the driver leaves the transaction to the
    driver. When the database refuses a statement, the driver resets the
    connection, which rolls the transaction back, and its session gives the
    connection back to the pool. Releases 6.4.0, 6.4.1, 5.28.7 and 5.28.8 of
    the driver read from that connection as they close the transaction
    (https://github.com/neo4j/neo4j-python-driver/issues/1388). Another
    thread of the caller may hold the connection by then, and either thread
    can wait for good. After an error that leaves the session its connection,
    the session rolls the transaction back as it closes.

    Python closes the generator, where it would resume it, when an
    interruption keeps the `with` statement from handling the error of its
    block. The transaction is left to the driver then as well."""
    from neo4j.exceptions import DriverError, Neo4jError

    tx = session.begin_transaction()
    handled = sys.exception()

    try:
        yield tx
    except GeneratorExit:
        raise
    except BaseException as exc:
        refused = _follows_an_error_of(exc, (Neo4jError, DriverError), handled)

        if not refused and not tx.closed():
            with suppress(Neo4jError, DriverError):
                tx.rollback()

        raise


def _follows_an_error_of(
    exc: BaseException,
    kinds: tuple,
    handled: BaseException | None = None,
) -> bool:
    """Whether an exception, or one that it was raised from or while
    handling, is of one of the kinds. The walk ends at `handled`: the error
    that the caller of the apply was handling when it called."""
    seen = {id(handled)}
    chain = [exc]

    while chain:
        error = chain.pop()

        if error is None or id(error) in seen:
            continue

        if isinstance(error, kinds):
            return True

        seen.add(id(error))
        chain += [error.__cause__, error.__context__]

    return False


def _commit(tx, session, plan: Plan) -> None:
    """Commit, turning a refusal at commit time into ApplyError. Neo4j checks
    some constraints only then.

    One of them is that a deleted node has no relationships. Another writer
    can add one after `_refuse_unmanaged_relationships` has looked, so a
    refused commit looks again.

    Any other error of the database at commit raises the driver's
    IncompleteCommit, because the commit may have been carried out. A server
    that is shutting down when COMMIT arrives carries it out and answers
    DatabaseUnavailable.

    A commit that the driver reports as done, and that brought the session no
    new bookmark, raises IncompleteCommit as well. Neo4j answers every commit
    that changed the database with a bookmark of its own. A server that
    closes the connection between its answer to the last statement and the
    arrival of COMMIT, as `CALL dbms.killConnection` and a shutdown make
    Neo4j 5.2 and later do, rolls the transaction back. Neo4j 5.2 to 5.5 and
    5.11 and later still send an answer that the driver takes for one to
    COMMIT, such as IGNORED on 5.3 and a success message for no request of
    the driver on 5.11 and later. Neither carries a bookmark, and the
    driver's commit returns.

    A plan from a commit to itself is exempt, because a commit that changed
    nothing brings no new bookmark on Neo4j 5."""
    from neo4j.exceptions import ConstraintError, DriverError, IncompleteCommit, Neo4jError

    known = session.last_bookmarks().raw_values
    settle = (
        "apply it again, and if that is refused with the ledger at "
        f"{plan.to_ref[:7]}, the plan was applied"
    )

    try:
        tx.commit()
    except Neo4jError as exc:
        if not _refused(exc):
            raise IncompleteCommit(
                f"the database answered the commit with {exc.code}: {exc.message or exc}, so "
                f"the plan may or may not have been applied; {settle}"
            ) from exc

        if isinstance(exc, ConstraintError):
            with suppress(Neo4jError, DriverError):
                _refuse_unmanaged_relationships(session, plan, rolled_back=True)

        raise _refusal("the plan at commit", exc) from exc

    if plan.from_ref != plan.to_ref and session.last_bookmarks().raw_values == known:
        raise IncompleteCommit(
            "the commit returned without a new bookmark, as it does when the server has closed "
            "the connection before the commit arrived, so the plan may or may not have been "
            f"applied; {settle}"
        )


def _refused(exc) -> bool:
    """Whether an error of the database at commit is a refusal, after which
    the database has rolled the transaction back: an error that the driver
    files under ClientError, or a temporary error of the transaction, such as
    a deadlock. The driver files a transaction that was ended under
    ClientError, and a cluster's NotALeader under TransientError: a commit
    that a leader had passed on to the cluster before it stepped down can
    still be stored."""
    from neo4j.exceptions import ClientError

    code = exc.code or ""

    return isinstance(exc, ClientError) or code.startswith("Neo.TransientError.Transaction.")


def _locked_ledger(tx) -> list[str | None]:
    """Write-lock every ledger node for the rest of the transaction and
    return the ref each one records.

    The write comes before the read. Neo4j reads committed data without
    taking a lock, so a transaction that compared `applied_ref` first and
    then waited for the lock would act on the value from before its wait,
    and two applies from one ref would both go through.

    The wait for the lock is where a server with a time limit on locks or
    transactions refuses an apply that started behind another."""
    with _own_statement("the lock on the ledger"):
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
ONE_LEDGER = "graphstage_one_ledger"
UNIQUE = {
    "graphstage_staged_key": ("_Staged", "_key"),
    ONE_LEDGER: ("_StagingMeta", "singleton"),
}
CONSTRAINTS = {
    name: f"FOR (n:{label}) REQUIRE n.{key} IS UNIQUE"
    for name, (label, key) in UNIQUE.items()
}


def _change_schema(session, statement: str) -> None:
    """Run one schema statement in a transaction of its own, because Neo4j does
    not mix schema and data changes. Two sessions that change the schema at
    the same time can deadlock, and the one that Neo4j ends tries again.

    `execute_write` would try again by itself. After a refused statement it
    reads from a connection that it has given back, though, and with releases
    6.4.0, 6.4.1, 5.28.7 and 5.28.8 of the driver that can leave another
    thread waiting for good
    (https://github.com/neo4j/neo4j-python-driver/issues/1388)."""
    from neo4j.exceptions import Neo4jError

    for wait in (0.1, 0.2, 0.4, 0.8, 1.6, None):
        try:
            session.run(statement).consume()

            return
        except Neo4jError as exc:
            if wait is None or not exc.is_retryable():
                raise

        time.sleep(wait)


def _index_in_the_way(session, name: str) -> str | None:
    """The index that stands under the name of a constraint without one.

    "leftover" is what an interrupted `_create_constraint` leaves: a RANGE
    index on the nodes of the constraint's label, over its one property.
    "other" is any other index. None means that no index of the name is
    left, or that a constraint owns it, as after another load has created
    the constraint in the meantime."""
    label, key = UNIQUE[name]
    found = session.run(
        "SHOW INDEXES YIELD name, type, entityType, labelsOrTypes, properties, owningConstraint "
        "WHERE name = $name",
        {"name": name},
    ).single()

    if found is None or found["owningConstraint"] is not None:
        return None

    shape = (found["type"], found["entityType"], found["labelsOrTypes"], found["properties"])

    return "leftover" if shape == ("RANGE", "NODE", [label], [key]) else "other"


def _other_constraint(session, name: str) -> str | None:
    """The constraint that the database holds under the name of one of
    `CONSTRAINTS`, if it is another one: the statement that creates it, as
    SHOW CONSTRAINTS gives it.

    The name promises that no two nodes of the label hold the same value of
    the property. Neo4j holds values unique through an index that the
    constraint owns, so a constraint on the nodes of the label, over the one
    property, with an index of its own is the right one, whatever the
    server's version calls its type.

    None also means that no constraint has the name, or that the database
    does not let this user read its constraints. Neo4j creates no second
    constraint where one of another name already holds the property unique."""
    from neo4j.exceptions import Neo4jError

    label, key = UNIQUE[name]

    try:
        found = session.run(
            "SHOW CONSTRAINTS YIELD name, entityType, labelsOrTypes, properties, ownedIndex, "
            "createStatement WHERE name = $name",
            {"name": name},
        ).single()
    except Neo4jError:
        return None

    if found is None:
        return None

    shape = (found["entityType"], found["labelsOrTypes"], found["properties"])

    if shape == ("NODE", [label], [key]) and found["ownedIndex"] is not None:
        return None

    return found["createStatement"]


def _create_constraint(session, name: str) -> None:
    """Create one constraint.

    Neo4j first builds an index of the same name. If the client or the server
    goes away before the constraint is there, the index can stay behind, and
    Neo4j refuses the constraint until somebody drops it. That index is
    dropped here. Any other index of the name stays, and so does one that
    the database does not let this user read. The refusal is then raised:
    the driver's ClientError, whose message names the index.

    `IF NOT EXISTS` goes by the name, so Neo4j leaves another constraint of
    the name in place and reports no error. The constraint is read back, and
    another one raises LedgerError."""
    from neo4j.exceptions import ClientError, Neo4jError

    create = f"CREATE CONSTRAINT {name} IF NOT EXISTS {CONSTRAINTS[name]}"

    try:
        _change_schema(session, create)
    except ClientError as exc:
        if exc.code != "Neo.ClientError.Schema.IndexWithNameAlreadyExists":
            raise

        try:
            standing = _index_in_the_way(session, name)
        except Neo4jError as unread:
            raise exc from unread

        if standing == "other":
            raise

        if standing == "leftover":
            # Refused once another session has created the constraint, which then holds the index.
            with suppress(Neo4jError):
                _change_schema(session, f"DROP INDEX {name} IF EXISTS")

        _change_schema(session, create)

    other = _other_constraint(session, name)

    if other is not None:
        label, key = UNIQUE[name]

        raise LedgerError(
            f"this database has another constraint under the name {name}: {other}; graphstage "
            f"needs the name for the uniqueness of {key} on the nodes labelled {label}, so drop "
            f"that constraint with `DROP CONSTRAINT {name}`, and create it again under another "
            "name if something uses it"
        )


def _ledgers(runner) -> list[dict]:
    """The properties of every ledger node. By its name, the server would warn
    of a property it has never stored."""
    rows = runner.run("MATCH (m:_StagingMeta) RETURN properties(m) AS ledger")

    return [row["ledger"] for row in rows]


def _constrain_an_older_ledger(session, plan: Plan) -> bool:
    """Create the one-ledger constraint if an earlier version started this
    database: its ledger has no `singleton`. A ledger at another commit is
    left as it is, since the apply refuses it unless an apply that is still
    running moves it to the plan's `from_ref`.

    Returns whether the constraint was created, so that the apply is to set
    `singleton`. The database refuses the constraint to a user who may not
    change its schema, and while another index has its name, and it keeps
    another constraint that has the name. The plan can be applied without
    the constraint. The ledger then stays without `singleton`, and the next
    apply tries again."""
    from neo4j.exceptions import Neo4jError

    ledgers = _ledgers(session)

    if (
        len(ledgers) != 1
        or ledgers[0].get("applied_ref") != plan.from_ref
        or ledgers[0].get("singleton") is True
    ):
        return False

    try:
        _create_constraint(session, ONE_LEDGER)
    except (Neo4jError, LedgerError):
        return False

    return True


def _stuck_ledger(applied_ref) -> LedgerError:
    """The error for a ledger that is at no full commit id. No plan of `gse`
    starts from it, so the message gives the two repairs."""
    state = (
        f"is at {shown(applied_ref)}, which is not a full commit id"
        if applied_ref
        else "has no applied_ref"
    )

    return LedgerError(
        f"the (:_StagingMeta) ledger {state}, so no plan can start from it; set applied_ref "
        "to the full id of the commit that the graph matches, as `git log -1 --format=%H <ref>` "
        "prints it, or delete the graph and its ledger and load it again with "
        "`gse apply --init <ref>`"
    )


def _commits_of(recorded: list) -> str:
    """The commits that the ledger nodes are at, as a message names them."""
    return ", ".join(
        sorted(
            str(ref)[:7]
            for ref in recorded
        )
    )


def _refuse_unfit(plan: Plan) -> None:
    """Raise for a plan that no database may take: one that holds an error, an
    op that breaks the rules of SPEC §4, two ops that do not go together under
    them, or a ref that is no full commit id.
    The ledger records the `to_ref`, and every plan that `gse` makes starts
    from a full id."""
    errors = tuple(compile_errors(plan.changeset))

    if errors:
        raise PlanUnappliable(errors)

    ops = state_ops(plan.changeset)
    problem = next(filter(None, map(op_problem, ops)), None) or changeset_problem(ops)

    if problem is not None:
        raise EmitError(problem)

    for name, value in (("from_ref", plan.from_ref), ("to_ref", plan.to_ref)):
        if name == "from_ref" and value is None:
            continue

        if not is_commit_id(value):
            raise LedgerError(
                f"the ledger holds a full commit id, and the plan's {name} is {shown_ref(value)}"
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

    An index that an interrupted cold start left under the name of a
    constraint is replaced. Another index of such a name stays, and the
    driver's ClientError for the refused constraint is raised before the
    ledger or a node is written. Another constraint of such a name stays as
    well, and raises LedgerError at the same point.

    `stopped`, if given, is called between statements. When it returns true
    the transaction is rolled back and ApplyInterrupted raised. The
    constraints stay. A refusal by the database and the driver's exceptions,
    IncompleteCommit among them, are raised as in `apply_plan`. The
    statements of a cold start's own that an ApplyError can name are the
    count of the managed nodes, the read of the ledger and the creation of
    the ledger."""
    from neo4j.exceptions import ConstraintError

    _refuse_unfit(plan)

    if plan.from_ref is not None:
        raise LedgerError("a cold start takes a plan with no from_ref; apply this one with apply_plan")

    with driver.session(database=database) as session:
        for constraint in CONSTRAINTS:
            _create_constraint(session, constraint)

        with _transaction(session) as tx:
            """
            The nodes are counted first, so that a load which commits between
            these two reads is known by its ledger.
            """
            with _own_statement("the count of the managed nodes"):
                managed = tx.run("MATCH (n:_Staged) RETURN count(n) AS n").single()["n"]

            with _own_statement("the read of the ledger"):
                recorded = [
                    ledger.get("applied_ref")
                    for ledger in _ledgers(tx)
                ]

            if len(recorded) == 1 and not is_commit_id(recorded[0]):
                raise _stuck_ledger(recorded[0])

            if recorded:
                raise LedgerError(
                    f"a (:_StagingMeta) ledger already exists, at {_commits_of(recorded)}; "
                    "refusing to re-init (wipe the database first if a cold start is really "
                    "what you want)"
                )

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

            with _own_statement("the creation of the ledger"):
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
            _commit(tx, session, plan)


def apply_plan(
    driver,
    plan: Plan,
    database: str | None = None,
    *,
    stopped=None,
) -> None:
    """One transaction, per SPEC §7:

    1. Compare-and-swap the ledger from plan.from_ref to plan.to_ref. A
       ledger at another commit is StalePlanError; no ledger, more than one,
       or one at no full commit id is LedgerError. Nothing is written in any
       of these cases.
    2. Execute the plan's statements in phase order.
    3. Commit — graph and ledger move together, or neither moves.

    Refuses a plan that holds CompileError ops (PlanUnappliable), an op that
    breaks the rules of SPEC §4 or two ops that do not go together under them
    (EmitError), or a ref that is no full commit id (LedgerError), before
    opening a session.

    A statement that the database refuses inside the transaction raises
    ApplyError, and so does a refused commit. The error names the op of a
    refused plan statement, or the step of a statement of the apply's own:
    the lock on the ledger, the move of the ledger, or the look for
    relationships that the plan does not manage. Its `code` is the
    database's status code, its `retryable` says whether the same apply can
    succeed when it is run again, and its `__cause__` is the driver's
    exception.

    A connection lost during the commit raises the driver's IncompleteCommit,
    since the plan may or may not have been applied. So does a commit that
    the driver reports as done and that brought the session no new bookmark,
    unless the plan leads from a commit to itself. An error of the database
    at commit that is no refusal, such as DatabaseUnavailable from a server
    that is shutting down, raises it as well, with that error as its
    `__cause__`. Applying the plan again is safe: the ledger refuses a plan
    that was applied. A connection that cannot be made, or is lost earlier,
    raises the driver's DriverError, or a ValueError for an address that it
    cannot resolve. What the database refuses before the transaction opens,
    such as a wrong password, raises the driver's Neo4jError. The graph and
    the ledger are unchanged then.

    `stopped`, if given, is called between statements. When it returns true
    the transaction is rolled back and ApplyInterrupted raised."""
    _refuse_unfit(plan)

    if plan.from_ref is None:
        raise LedgerError("cold-start plans go through init_ledger / `gse apply --init`")

    with driver.session(database=database) as session:
        one_ledger = _constrain_an_older_ledger(session, plan)

        with _transaction(session) as tx:
            recorded = _locked_ledger(tx)

            if not recorded:
                raise LedgerError(
                    "this database has no ledger; run `gse apply --init <ref>` first"
                )

            if len(recorded) > 1:
                raise LedgerError(
                    f"this database has {len(recorded)} (:_StagingMeta) ledger nodes, at "
                    f"{_commits_of(recorded)}; "
                    "delete all but the one the graph matches, then apply again"
                )

            if recorded[0] != plan.from_ref:
                if not is_commit_id(recorded[0]):
                    raise _stuck_ledger(recorded[0])

                raise StalePlanError(
                    f"the ledger is at {str(recorded[0])[:7]} and this plan starts from "
                    f"{plan.from_ref[:7]}, so the graph has moved since the plan was "
                    f"compiled; re-plan from {recorded[0]}"
                )

            moved = {"applied_ref": plan.to_ref}

            if one_ledger:
                moved["singleton"] = True

            with _own_statement("the move of the ledger"):
                tx.run(
                    "MATCH (m:_StagingMeta) SET m += $moved REMOVE m._lock",
                    {"moved": moved},
                ).consume()

            _run_statements(tx, plan, stopped)
            _commit(tx, session, plan)
