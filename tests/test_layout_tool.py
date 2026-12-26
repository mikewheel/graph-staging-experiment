"""tools/check_layout.py: what it reports, and what `--fix` rewrites."""

from __future__ import annotations

import ast
import importlib.util
import json
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]


def load_tool():
    """The tool as a module, loaded by its path because `tools/` holds scripts."""
    spec = importlib.util.spec_from_file_location(
        "check_layout",
        REPO_ROOT / "tools" / "check_layout.py",
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)

    return module


check_layout = load_tool()
check, fixed = check_layout.check, check_layout.fixed
check_notebook, fixed_notebook = check_layout.check_notebook, check_layout.fixed_notebook


def findings(code: str) -> list[tuple[int, str]]:
    return [
        (finding.line, finding.rule)
        for finding in check("example.py", textwrap.dedent(code))
    ]


def test_a_comment_over_several_lines_is_reported():
    code = """\
        # The first line of a note
        # and its second.
        x = 1  # one line is fine
        # so is this
        y = 2
    """

    assert findings(code) == [(1, "comments")]


def test_statements_that_need_a_blank_line_between_them_are_reported():
    code = """\
        def classify(value):
            kind = type(value)
            if kind is int:
                return "number"
            for name in ("a", "b"):
                print(name)
            if not value:
                raise ValueError(value)
            label = str(value)
            return label
    """

    assert findings(code) == [
        (3, "blank-line"),
        (5, "blank-line"),
        (7, "blank-line"),
        (9, "blank-line"),
        (10, "blank-line"),
    ]


def test_a_block_that_is_one_statement_after_its_docstring_needs_no_blank_line():
    code = '''\
        def first(values):
            """The first value."""
            return values[0]


        def each(values):
            """Print them."""
            for value in values:
                print(value)
    '''

    assert findings(code) == []


def test_a_string_comment_stays_with_the_statement_after_it():
    code = textwrap.dedent(
        '''\
        def check(value):
            limit = 10
            """
            A note on the test below.
            """
            if value > limit:
                return None
            """
            A note on the error.
            """
            raise ValueError(value)
        '''
    )

    assert findings(code) == [(3, "blank-line"), (8, "blank-line")]
    assert fixed(code) == textwrap.dedent(
        '''\
        def check(value):
            limit = 10

            """
            A note on the test below.
            """
            if value > limit:
                return None

            """
            A note on the error.
            """
            raise ValueError(value)
        '''
    )


def test_a_signature_that_does_not_fit_on_a_line_is_reported():
    code = """\
        def short(a, b):
            pass


        def resolve_everything_for(first_parameter: str, second_parameter: int) -> list[str]:
            pass


        def half_spread(first,
                        second):
            pass


        def spread(
            first,
            second,
        ):
            pass
    """

    assert findings(code) == [(5, "signature"), (9, "signature")]


def test_a_crowded_comprehension_is_reported():
    code = """\
        short = [value for value in values]
        filtered = [value for value in values if value]
        wide = [transform_one_value(value) for value in the_values_we_were_given]
        spread = [
            value
            for value in values
            if value
        ]
    """

    assert findings(code) == [(2, "comprehension"), (3, "comprehension")]


BEFORE = '''\
def table_for(kind: str, tables: Mapping[str, Any], path: Path, *, strict: bool = False) -> Mapping[str, Any]:
    """Return one kind's table."""
    table = tables.get(kind)
    if isinstance(table, Mapping):
        return table
    present = [f"[{name}]" for name, value in tables.items() if isinstance(value, Mapping)]
    names = ", ".join(name.strip() for name in present if name)
    by_length = {len(name): name for name in present if name}
    pairs = [(a, b) for a in present for b in present if a != b]
    caf\u00e9 = "\u00e9" + str([name for name in present if name])
    raise AgentConfigError(names, by_length, pairs, caf\u00e9)
'''

AFTER = '''\
def table_for(
    kind: str,
    tables: Mapping[str, Any],
    path: Path,
    *,
    strict: bool = False,
) -> Mapping[str, Any]:
    """Return one kind's table."""
    table = tables.get(kind)

    if isinstance(table, Mapping):
        return table

    present = [
        f"[{name}]"
        for name, value in tables.items()
        if isinstance(value, Mapping)
    ]
    names = ", ".join(
        name.strip()
        for name in present
        if name
    )
    by_length = {
        len(name): name
        for name in present
        if name
    }
    pairs = [
        (a, b)
        for a in present
        for b in present
        if a != b
    ]
    caf\u00e9 = "\u00e9" + str([
        name
        for name in present
        if name
    ])

    raise AgentConfigError(names, by_length, pairs, caf\u00e9)
'''


def test_fix_spreads_signatures_and_comprehensions_and_inserts_blank_lines():
    assert fixed(BEFORE) == AFTER
    assert check("example.py", AFTER) == []


def test_fix_changes_layout_only():
    assert ast.dump(ast.parse(fixed(BEFORE))) == ast.dump(ast.parse(BEFORE))
    assert fixed(AFTER) == AFTER


def test_fix_spreads_an_outer_comprehension_and_then_the_one_inside_it():
    before = "table = [[cell.strip() for cell in row if cell] for row in rows if row]\n"

    assert fixed(before) == textwrap.dedent(
        """\
        table = [
            [
                cell.strip()
                for cell in row
                if cell
            ]
            for row in rows
            if row
        ]
        """
    )


def test_fix_keeps_the_shape_of_a_part_that_runs_over_lines():
    before = textwrap.dedent(
        """\
        errors = [Finding(
            path,
            line,
        ) for line in lines if line]
        """
    )

    assert fixed(before) == textwrap.dedent(
        """\
        errors = [
            Finding(
                path,
                line,
            )
            for line in lines
            if line
        ]
        """
    )


def test_fix_spreads_a_comprehension_that_follows_an_indented_block():
    before = textwrap.dedent(
        """\
        if ready:
            start()
        [worker.join() for worker in workers if worker.is_alive()]
        """
    )

    assert fixed(before) == textwrap.dedent(
        """\
        if ready:
            start()

        [
            worker.join()
            for worker in workers
            if worker.is_alive()
        ]
        """
    )


def test_fix_spreads_a_signature_that_has_type_parameters():
    before = (
        "def first_of[Item, Default](values: list[Item], default: Default, *, strict: bool = False)"
        " -> Item | Default:\n"
        "    pass\n"
    )

    assert fixed(before) == textwrap.dedent(
        """\
        def first_of[Item, Default](
            values: list[Item],
            default: Default,
            *,
            strict: bool = False,
        ) -> Item | Default:
            pass
        """
    )


@pytest.mark.parametrize(
    "code",
    [
        "def choose(values, key=lambda value: (value.rank, value.name), reverse=False, default=None):\n    pass\n",
        'texts = [f"""{value}\n  kept as written""" for value in values if value]\n',
        'texts = [f"{\n  value\n= }" for value in values if value]\n',
    ],
    ids=["lambda-default", "string-of-several-lines", "text-that-indentation-would-change"],
)
def test_fix_leaves_alone_what_it_cannot_move_safely(code):
    assert fixed(code) == code
    assert check("example.py", code) != []


# --- notebooks ----------------------------------------------------------------

MARKDOWN_CELL = {
    "cell_type": "markdown",
    "metadata": {},
    "source": ["# A note\n", "for value in prose: none of it is code"],
}
CODE_CELL = {
    "cell_type": "code",
    "execution_count": 1,
    "metadata": {},
    "outputs": [{"name": "stdout", "output_type": "stream", "text": ["3\n"]}],
    "source": ["total = 0\n", "for value in (1, 2):\n", "    total += value\n", "print(total)"],
}
MAGIC_CELL = {
    "cell_type": "code",
    "execution_count": None,
    "metadata": {},
    "outputs": [],
    "source": ["%matplotlib inline\n", "if True:\n", "    x = 1\n", "y = 2"],
}


def notebook(
    *cells: dict,
    indent: int = 1,
) -> str:
    document = {"cells": list(cells), "metadata": {}, "nbformat": 4, "nbformat_minor": 5}

    return json.dumps(document, indent=indent) + "\n"


def test_a_notebook_is_checked_one_code_cell_at_a_time():
    text = notebook(MARKDOWN_CELL, CODE_CELL, MAGIC_CELL)
    found = [
        str(finding)
        for finding in check_notebook("notes.ipynb", text)
    ]

    assert found == [
        "notes.ipynb[cell 2]:2: blank-line: blank line before `for`",
        "notes.ipynb[cell 2]:4: blank-line: blank line after the `for` block",
    ]


def test_fix_rewrites_the_code_cells_of_a_notebook_and_keeps_the_rest():
    text = notebook(MARKDOWN_CELL, CODE_CELL, MAGIC_CELL)
    after = fixed_notebook(text)
    cells = json.loads(after)["cells"]

    assert cells[1]["source"] == [
        "total = 0\n",
        "\n",
        "for value in (1, 2):\n",
        "    total += value\n",
        "\n",
        "print(total)",
    ]
    assert cells[1]["outputs"] == CODE_CELL["outputs"]
    assert [cells[0], cells[2]] == [MARKDOWN_CELL, MAGIC_CELL]
    assert check_notebook("notes.ipynb", after) == []
    assert fixed_notebook(after) == after


def test_fix_keeps_the_text_of_a_notebook_that_needs_no_change():
    text = notebook(MARKDOWN_CELL, MAGIC_CELL, indent=4)

    assert fixed_notebook(text) == text


# --- the command --------------------------------------------------------------


def test_the_command_fixes_files_and_reports_what_is_left(
    tmp_path,
    capsys,
):
    tidy = tmp_path / "tidy.py"
    tidy.write_text("x = 1\nif x:\n    x = 2\n")
    noted = tmp_path / "noted.py"
    noted.write_text("# a note\n# of two lines\nx = 1\n")
    broken = tmp_path / "broken.py"
    broken.write_text("def broken(:\n")

    status = check_layout.main(["--fix", str(tmp_path)])
    printed = capsys.readouterr()

    assert status == 1
    assert tidy.read_text() == "x = 1\n\nif x:\n    x = 2\n"
    assert printed.out.splitlines() == [
        f"{broken}: not checked: invalid syntax (<unknown>, line 1)",
        f"{noted}:1: comments: 2 comment lines in a row; use a triple-quoted string or one line",
    ]
    assert printed.err == "2 finding(s) in 3 file(s)\n"


def test_the_command_exits_zero_when_nothing_is_found(
    tmp_path,
    capsys,
):
    (tmp_path / "tidy.py").write_text("x = 1\n")

    assert check_layout.main([str(tmp_path)]) == 0
    assert capsys.readouterr().out == ""


def test_without_arguments_the_command_checks_the_tracked_files_that_are_there(
    tmp_path,
    capsys,
    monkeypatch,
):
    for name in ("tidy.py", "deleted.py", "untracked.py"):
        (tmp_path / name).write_text("x = 1\n")

    monkeypatch.chdir(tmp_path)
    subprocess.run(["git", "init", "-q"], check=True)
    subprocess.run(["git", "add", "tidy.py", "deleted.py"], check=True)
    (tmp_path / "deleted.py").unlink()

    assert check_layout.main([]) == 0
    assert capsys.readouterr().err == "0 finding(s) in 1 file(s)\n"


# --- the repository -----------------------------------------------------------


def test_the_repository_follows_its_layout_rules():
    folders = ("graphstage", "tests", "tools", "scripts", "notebooks")
    sources = [
        path
        for folder in folders
        for path in sorted((REPO_ROOT / folder).rglob("*"))
        if path.suffix in check_layout.SUFFIXES and ".ipynb_checkpoints" not in path.parts
    ]
    sources.append(REPO_ROOT / "docs" / "conf.py")
    found = []

    for path in sources:
        name = str(path.relative_to(REPO_ROOT))
        text = path.read_text(encoding="utf-8")
        checker = check_notebook if path.suffix == ".ipynb" else check
        found.extend(
            str(finding)
            for finding in checker(name, text)
        )

    assert found == []
