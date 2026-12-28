"""docs/ci.md: the workflows for a data repository.

The tests take them out of the page. They check when each one runs, which jobs
hold the password and what passes from job to job, and run the scripts of the
jobs that need no database, in the shell that GitHub gives them.
"""

from __future__ import annotations

import os
import re
import shlex
import subprocess
from pathlib import Path

import pytest
import yaml

from graphstage.__main__ import _parser
from tests.support.guides import GSE, REPO_ROOT, blocks_of
from tests.support.repos import GRAPH

pytestmark = pytest.mark.compiler

WORKFLOWS = {
    Path(block.text.splitlines()[0]).name: yaml.safe_load(block.text)
    for block in blocks_of("docs/ci.md")
    if block.language == "yaml" and block.path is not None
}
JOBS = {
    (file, name): job
    for file, workflow in WORKFLOWS.items()
    for name, job in workflow["jobs"].items()
}
WITH_THE_PASSWORD = {("load.yml", "load"), ("apply.yml", "ledger"), ("apply.yml", "apply")}
RULES = f"""\
from graphstage import EdgeRule, FieldIdentity, NodeManifest
{GRAPH}

class Regions(NodeManifest):
    label = "Region"
    identity = FieldIdentity("id")
    edges = [EdgeRule("near", "NEAR")]

    def matches(self, ctx):
        return ctx.path.startswith("regions/")
"""


def uses(job: dict, action: str) -> bool:
    return any(
        step.get("uses", "").startswith(f"actions/{action}@")
        for step in job["steps"]
    )


def inputs(job: dict, action: str) -> dict:
    """What a job gives to an action that it uses once."""
    (step,) = [
        step
        for step in job["steps"]
        if step.get("uses", "").startswith(f"actions/{action}@")
    ]

    return step["with"]


def scripts(file: str, job: str) -> list[dict]:
    return [
        step
        for step in WORKFLOWS[file]["jobs"][job]["steps"]
        if "run" in step and "pip install" not in step["run"]
    ]


def test_the_page_holds_the_workflows_of_its_table():
    page = (REPO_ROOT / "docs" / "ci.md").read_text(encoding="utf-8")

    assert set(re.findall(r"^\| \[`(\w+\.yml)`\]", page, flags=re.M)) == set(WORKFLOWS)


def test_each_workflow_runs_when_the_page_says():
    """YAML reads the key `on` as a truth value."""
    pushed = {"branches": ["main"]}

    assert WORKFLOWS["check.yml"][True] == "pull_request"
    assert WORKFLOWS["load.yml"][True].keys() == {"push", "workflow_dispatch"}
    assert WORKFLOWS["load.yml"][True]["push"] == pushed
    assert WORKFLOWS["apply.yml"][True] == {"push": pushed}


def test_each_job_fetches_the_commits_that_it_compares():
    """`HEAD^1` is in no clone of depth 1, and the ledger can be at any commit
    of `main`."""
    whole = {"ref": "main", "fetch-depth": 0, "persist-credentials": False}

    assert inputs(JOBS["check.yml", "plan"], "checkout") == {"fetch-depth": 2, "persist-credentials": False}
    assert inputs(JOBS["load.yml", "load"], "checkout") == whole
    assert inputs(JOBS["apply.yml", "plan"], "checkout") == whole


def test_the_three_jobs_pass_the_commit_and_the_plan_on():
    ledger, plan, apply = (
        JOBS["apply.yml", name]
        for name in ("ledger", "plan", "apply")
    )
    (reading,), (planning,), (applying,) = (
        scripts("apply.yml", name)
        for name in ("ledger", "plan", "apply")
    )
    kept = inputs(plan, "upload-artifact")

    assert (plan["needs"], apply["needs"]) == ("ledger", "plan")
    assert reading["id"] == "ledger"
    assert 'echo "commit=$commit" >> "$GITHUB_OUTPUT"' in reading["run"]
    assert ledger["outputs"] == {"commit": "${{ steps.ledger.outputs.commit }}"}
    assert planning["env"] == {"LEDGER": "${{ needs.ledger.outputs.commit }}"}
    assert kept == {"name": "plan", "path": "plan.json"}
    assert inputs(apply, "download-artifact") == {"name": kept["name"]}
    assert applying["run"] == f"gse apply {kept['path']}"


def test_every_gse_command_of_a_job_parses():
    commands = [
        shlex.split(command.replace("$OPTIONS", "--allow-rewind --max-deletes 500"))
        for file, name in JOBS
        for step in scripts(file, name)
        for command in re.findall(r"^\s*(?:commit=\$\()?gse ([^|)\n]*?)(?: 2>&1.*)?\)?$", step["run"], flags=re.M)
    ]

    assert sorted(command[0] for command in commands) == ["apply", "check", "ledger", "load", "plan", "plan"]

    for command in commands:
        _parser().parse_args(command)


def test_a_load_by_hand_takes_options_and_no_other_branch(capsys):
    """Its manifests would run beside the password."""
    (loading,) = scripts("load.yml", "load")
    (command,) = re.findall(r"^gse (load.*)$", loading["run"], flags=re.M)

    assert loading["env"]["OPTIONS"] == "${{ inputs.options }}"
    assert _parser().parse_args(command.replace("$OPTIONS", "--allow-rewind").split()).ref == "HEAD"

    for options in ("origin/lakes --allow-rewind", "--allow-rewind origin/lakes"):
        with pytest.raises(SystemExit):
            _parser().parse_args(command.replace("$OPTIONS", options).split())

        assert "unrecognized arguments: origin/lakes" in capsys.readouterr().err


def test_only_a_job_in_the_environment_gets_the_password():
    assert {
        name
        for name, job in JOBS.items()
        if "secrets." in yaml.safe_dump(job)
    } == WITH_THE_PASSWORD
    assert {
        name
        for name, job in JOBS.items()
        if job.get("environment") == "graph"
    } == WITH_THE_PASSWORD


def test_the_three_jobs_keep_the_password_away_from_the_files_of_the_repository():
    assert {
        name
        for (file, name), job in JOBS.items()
        if file == "apply.yml" and uses(job, "checkout")
    } == {"plan"}


def test_every_job_is_limited_and_uses_one_version_of_python():
    versions = {
        step["with"]["python-version"]
        for job in JOBS.values()
        for step in job["steps"]
        if "python-version" in step.get("with", {})
    }

    assert len(versions) == 1

    for job in JOBS.values():
        assert uses(job, "setup-python")
        assert job["timeout-minutes"] <= 30

    for workflow in WORKFLOWS.values():
        assert workflow["permissions"] == {"contents": "read"}


def test_every_job_that_runs_manifests_installs_the_same_packages():
    installed = {
        name: re.findall(r"PyYAML==\S+", yaml.safe_dump(job))
        for name, job in JOBS.items()
        if uses(job, "checkout")
    }

    assert installed.keys() == {("check.yml", "plan"), ("load.yml", "load"), ("apply.yml", "plan")}
    (pin,) = installed["check.yml", "plan"]

    for pins in installed.values():
        assert pins == [pin]


def test_the_two_loads_wait_for_each_other():
    assert WORKFLOWS["load.yml"]["concurrency"] == WORKFLOWS["apply.yml"]["concurrency"] == {"group": "graph"}


# --- the scripts --------------------------------------------------------------


@pytest.fixture
def shell(tmp_path):
    """Runs scripts of a job in a data repository, with `gse` on the path."""
    programs, repo = tmp_path / "bin", tmp_path / "repo"
    programs.mkdir()
    repo.mkdir()
    gse = programs / "gse"
    gse.write_text(f'#!/bin/sh\nexec {shlex.join(GSE)} "$@"\n', encoding="utf-8")
    gse.chmod(0o755)
    env = {
        **os.environ,
        "PATH": f"{programs}{os.pathsep}{os.environ['PATH']}",
        "PYTHONPATH": str(REPO_ROOT),
        "GITHUB_STEP_SUMMARY": str(tmp_path / "summary.md"),
        "GIT_CONFIG_GLOBAL": os.devnull,
        **{
            f"GIT_{who}_{what}": value
            for who in ("AUTHOR", "COMMITTER")
            for what, value in (("NAME", "Ana Brook"), ("EMAIL", "ana@example.org"))
        },
    }

    def run(
        script: str,
        *options: str,
        **variables: str,
    ) -> subprocess.CompletedProcess:
        return subprocess.run(
            ["bash", "--noprofile", "--norc", "-e", *options, "-c", script],
            cwd=repo,
            env={**env, **variables},
            capture_output=True,
            text=True,
        )

    run.repo = repo
    run.summary = tmp_path / "summary.md"
    begun = run(
        "git init -q -b main; mkdir manifests regions; "
        'printf "%s" "$RULES" > manifests/graph.py; '
        "echo 'id: region-harbor' > regions/harbor.yaml; git add -A; git commit -q -m one",
        RULES=RULES,
    )
    assert begun.returncode == 0, begun.stderr

    return run


@pytest.mark.parametrize(
    ("near", "status", "line"),
    [
        ("region-harbor", 0, "  + (region-lakes)-[NEAR]->(region-harbor)"),
        ("region-habor", 2, "  x DANGLING_REF regions/lakes.yaml: near: no record has the key or the path region-habor"),
    ],
    ids=["good", "with an error"],
)
def test_the_check_plans_what_the_merge_changes(shell, near, status, line):
    """`main` goes on after the branch began, and its own change is no part of
    the plan."""
    merged = shell(
        f"git switch -q -c lakes; printf 'id: region-lakes\\nnear: {near}\\n' > regions/lakes.yaml; "
        "git add -A; git commit -q -m two; git switch -q main; "
        "echo 'id: region-moor' > regions/moor.yaml; git add -A; git commit -q -m three; "
        "git merge -q --no-ff --no-edit lakes"
    )
    assert merged.returncode == 0, merged.stderr
    plan, summary = scripts("check.yml", "plan")

    assert WORKFLOWS["check.yml"]["jobs"]["plan"]["defaults"] == {"run": {"shell": "bash"}}
    assert shell(plan["run"], "-o", "pipefail").returncode == status
    assert summary["if"] == "always()"
    assert shell(summary["run"], "-o", "pipefail").returncode == 0

    shown = shell.summary.read_text(encoding="utf-8")
    assert shown.startswith("```\nPlan: ")
    assert shown.endswith("```\n")
    assert line in shown
    assert "region-moor" not in shown


def test_the_plan_for_the_graph_goes_forward_alone(shell):
    first = shell("git rev-parse HEAD").stdout.strip()
    second = shell("echo 'id: region-moor' > regions/moor.yaml; git add -A; git commit -q -m two; git rev-parse HEAD")
    (script,) = scripts("apply.yml", "plan")

    forward = shell(script["run"], LEDGER=first)
    assert forward.returncode == 0, forward.stderr
    assert "+ (region-moor :Region)" in forward.stdout
    assert (shell.repo / "plan.json").exists()

    (shell.repo / "plan.json").unlink()
    assert shell("git reset -q --hard HEAD~1").returncode == 0
    back = shell(script["run"], LEDGER=second.stdout.strip())
    assert back.returncode == 1
    assert back.stdout == f"::error::main does not contain {second.stdout.strip()}, which the graph is at\n"
    assert not (shell.repo / "plan.json").exists()
