"""Which database graphstage writes to: the settings, and the addresses that
are refused. No test here needs a database."""

from __future__ import annotations

import subprocess
import sys

import pytest

from graphstage import __main__ as cli
from graphstage import db, settings
from graphstage.db import connect, resolve_settings
from graphstage.staged import Cleared

pytestmark = pytest.mark.compiler

NAMES = ("NEO4J_URI", "NEO4J_USERNAME", "NEO4J_PASSWORD", "NEO4J_DATABASE")


@pytest.fixture()
def environment(monkeypatch, tmp_path):
    """An environment without a setting, outside a container, in a folder
    without a `.env`."""
    for name in (*NAMES, "IN_CONTAINER"):
        monkeypatch.setenv(name, "")  # so that a value read from a file is undone as well
        monkeypatch.delenv(name)

    monkeypatch.setattr(settings, "in_container", lambda: False)
    monkeypatch.chdir(tmp_path)

    return monkeypatch


def values(found: settings.Neo4jSettings) -> tuple:
    """The four settings, in the order of `NAMES`."""
    return found.uri, found.user, found.password, found.database


IN_THE_FILE = ("bolt://reserves.example:7700", "ranger", "otter", "refuges")
IN_THE_ENVIRONMENT = ("bolt://tracks.example:7701", "warden", "heron", "tracks")


def write_settings(folder) -> None:
    (folder / ".env").write_text("".join(
        f"{name}={value}\n"
        for name, value in zip(NAMES, IN_THE_FILE)
    ))


def test_without_a_setting_the_database_is_the_local_one(environment):
    found = resolve_settings()

    assert values(found) == ("neo4j://127.0.0.1:7687", "neo4j", "", None)
    assert found.rewritten is False


def test_each_setting_is_read_from_the_file(environment, tmp_path):
    write_settings(tmp_path)

    assert values(resolve_settings()) == IN_THE_FILE


@pytest.mark.parametrize("place", range(len(NAMES)), ids=NAMES)
def test_the_environment_wins_over_the_file(
    environment,
    tmp_path,
    place,
):
    write_settings(tmp_path)
    environment.setenv(NAMES[place], IN_THE_ENVIRONMENT[place])
    expected = list(IN_THE_FILE)
    expected[place] = IN_THE_ENVIRONMENT[place]

    assert values(resolve_settings()) == tuple(expected)


def test_an_empty_name_is_the_default_database_of_the_server(
    environment,
    tmp_path,
):
    (tmp_path / ".env").write_text("NEO4J_DATABASE=\n")

    assert resolve_settings().database is None

    write_settings(tmp_path)
    environment.setenv("NEO4J_DATABASE", "")

    assert resolve_settings().database is None


@pytest.mark.parametrize(
    "setting, option, database, shown",
    [
        (None, None, None, "the default database"),
        ("", None, None, "the default database"),
        ("refuges", None, "refuges", "database refuges"),
        (None, "tracks", "tracks", "database tracks"),
        ("refuges", "tracks", "tracks", "database tracks"),
        ("refuges", "", None, "the default database"),
    ],
)
def test_the_option_wins_over_the_setting_and_the_command_says_where_it_writes(
    environment,
    capsys,
    setting,
    option,
    database,
    shown,
):
    pytest.importorskip("neo4j")
    cleared = []

    def clear(driver, name, **options):
        cleared.append(name)

        return Cleared(0, 0)

    environment.setattr(db, "clear_graph", clear)

    if setting is not None:
        environment.setenv("NEO4J_DATABASE", setting)

    assert cli.main(["clear", *([] if option is None else ["--database", option])]) == 0
    assert cleared == [database]
    assert capsys.readouterr().err == f"target: neo4j://127.0.0.1:7687, {shown}, user neo4j\n"


def test_a_file_can_be_named(environment, tmp_path):
    (tmp_path / "reserves.env").write_text("NEO4J_URI=bolt://reserves.example\n")

    assert resolve_settings(tmp_path / "reserves.env").uri == "bolt://reserves.example:7687"


def test_a_named_file_that_is_not_there_is_an_error(environment, tmp_path):
    """The settings would be those of the local database."""
    with pytest.raises(FileNotFoundError, match="there is no such file with settings: .*reserve.env"):
        resolve_settings(tmp_path / "reserve.env")


@pytest.mark.parametrize(
    "written, uri",
    [
        ("bolt://reserves.example", "bolt://reserves.example:7687"),
        ("neo4j+s://reserves.example:7700/", "neo4j+s://reserves.example:7700"),
        ("bolt://[::1]", "bolt://[::1]:7687"),
    ],
)
def test_the_address_is_given_as_scheme_host_and_port(
    environment,
    written,
    uri,
):
    environment.setenv("NEO4J_URI", written)

    assert resolve_settings().uri == uri


@pytest.mark.parametrize(
    "address",
    [
        "bolt://ranger:s3cret@reserves.example:7687",
        "bolt://ranger:s3cret",
        "bolt://reserves.example:7687?password=s3cret",
        "bolt://reserves.example:7687#s3cret",
        "bolt://reserves.example:7687/s3cret",
        "bolt://reserves.example:",
        "bolt://reserves.example:0",
        "bolt://reserves.example:70000",
        "bolt://:7687",
        "bolt://[::1",
        f"bolt://{'a' * 64}.example:7687",
        "bolt://reserves..example:7687",
        "reserves.example:7687",
        "http://reserves.example:7474",
        "",
    ],
)
def test_an_address_that_cannot_be_used_is_refused_without_being_shown(
    environment,
    address,
):
    environment.setenv("NEO4J_URI", address)

    with pytest.raises(ValueError, match="NEO4J_URI must hold a scheme, a host and a port") as refused:
        resolve_settings()

    assert "s3cret" not in str(refused.value)
    assert "reserves" not in str(refused.value)
    assert refused.value.__cause__ is None


def test_the_settings_print_without_the_password(environment):
    environment.setenv("NEO4J_PASSWORD", "s3cret")

    assert "s3cret" not in repr(resolve_settings())


@pytest.mark.parametrize("host", ["localhost", "127.0.0.1", "0.0.0.0", "[::1]"])
def test_a_local_host_is_the_host_machine_inside_a_container(
    environment,
    host,
):
    environment.setattr(settings, "in_container", lambda: True)
    environment.setenv("NEO4J_URI", f"bolt://{host}:7700")
    found = resolve_settings()

    assert (found.uri, found.rewritten) == ("bolt://host.docker.internal:7700", True)

    environment.setenv("NEO4J_URI", "bolt://reserves.example:7700")

    assert resolve_settings().rewritten is False


def test_a_driver_for_these_settings_connects_when_it_is_used(environment):
    exceptions = pytest.importorskip("neo4j.exceptions")
    environment.setenv("NEO4J_URI", "bolt://127.0.0.1:1")

    with connect(resolve_settings()) as driver, pytest.raises(exceptions.ServiceUnavailable):
        driver.verify_connectivity()


def test_the_log_of_the_driver_is_silent_in_a_program_without_logging():
    """Python prints a warning to stderr when its logger has no handler."""
    pytest.importorskip("neo4j")
    code = (
        "import logging\n"
        "from graphstage.settings import Neo4jSettings, connect\n"
        "connect(Neo4jSettings('bolt://127.0.0.1:1', 'neo4j', '', False)).close()\n"
        "logging.getLogger('neo4j.notifications').warning('a label that is not in the database')\n"
    )
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)

    assert (result.returncode, result.stderr) == (0, "")


def test_the_module_loads_without_the_driver():
    """`gse plan` runs where the driver is not installed."""
    code = "import sys; sys.modules['neo4j'] = None; import graphstage.db"
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)

    assert result.returncode == 0, result.stderr
