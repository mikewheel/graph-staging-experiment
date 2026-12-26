"""Check Python files against the project's layout rules, and fix what can be
fixed without judgement.

    python tools/check_layout.py [--fix] [PATH...]

With no path it checks every tracked Python file and the code cells of every
tracked notebook. The exit status is 1 when findings remain.

The rules:

- comments       A comment that runs over several lines is a triple-quoted
                 string. A one-line `#` comment is fine.
- blank-line     A compound statement (if, for, while, try, with, match) and
                 a raise stand apart from their neighbours like paragraphs,
                 and a block's closing return stands apart from what
                 precedes it. A string statement stays with the statement
                 after it, as its comment.
- signature      A signature that does not fit on one line of 79 columns has
                 one parameter per line.
- comprehension  A comprehension has its element and each `for` and `if`
                 clause on a line of its own, unless it is one `for` clause
                 of at most 40 columns.

`--fix` inserts the blank lines and spreads signatures and comprehensions
over lines. Comment runs are reported with their line numbers, as is a
signature or comprehension that holds a lambda default or a string of
several lines. A notebook keeps its outputs, and a cell of IPython magics is
skipped.
"""

from __future__ import annotations

import ast
import io
import json
import subprocess
import sys
import tokenize
from dataclasses import dataclass
from pathlib import Path

SIGNATURE_COLUMNS = 79
SHORT_COMPREHENSION = 40
INDENT = "    "

PARAGRAPHS = (
    ast.If,
    ast.For,
    ast.AsyncFor,
    ast.While,
    ast.Try,
    ast.TryStar,
    ast.With,
    ast.AsyncWith,
    ast.Match,
)
COMPREHENSIONS = (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)
OPENERS = {"(": ")", "[": "]", "{": "}"}
Position = tuple[int, int]  # line from 1, column from 0, both in characters


@dataclass(frozen=True)
class Finding:
    path: str
    line: int
    rule: str
    message: str

    def __str__(self) -> str:
        return f"{self.path}:{self.line}: {self.rule}: {self.message}"


class Source:
    """One file: its lines, its tree, its tokens, and where its comments are."""

    def __init__(
        self,
        path: str,
        text: str,
    ):
        self.path = path
        self.text = text
        self.lines = text.splitlines()
        self.tree = ast.parse(text)
        self.tokens = list(tokenize.generate_tokens(io.StringIO(text).readline))
        self.comment_lines: set[int] = set()  # lines holding only a comment
        self.logical_ends: list[int] = []  # the line each logical line ends on
        self._scan_tokens()

    def _scan_tokens(self) -> None:
        code_lines: set[int] = set()
        comments: set[int] = set()

        for token in self.tokens:
            if token.type == tokenize.COMMENT:
                comments.add(token.start[0])
                continue

            if token.type == tokenize.NEWLINE:
                self.logical_ends.append(token.start[0])
                continue

            if token.type in (tokenize.NL, tokenize.INDENT, tokenize.DEDENT, tokenize.ENDMARKER):
                continue

            code_lines.update(range(token.start[0], token.end[0] + 1))

        self.comment_lines = comments - code_lines

    def is_blank(self, line: int) -> bool:
        return not self.lines[line - 1].strip()

    def first_line(self, node: ast.stmt) -> int:
        """Where a statement starts, counting its decorators and the comment
        lines directly above it."""
        line = node.lineno

        for decorator in getattr(node, "decorator_list", ()):
            line = min(line, decorator.lineno)

        while line - 1 >= 1 and (line - 1) in self.comment_lines:
            line -= 1

        return line

    def position(
        self,
        line: int,
        byte_column: int,
    ) -> Position:
        """A position of the syntax tree, which counts columns in UTF-8
        bytes, as the tokenizer counts it."""
        before = self.lines[line - 1].encode("utf-8")[:byte_column]

        return line, len(before.decode("utf-8"))

    def span(self, node: ast.AST) -> tuple[Position, Position]:
        """Where a node starts and where it ends."""
        start = self.position(node.lineno, node.col_offset)
        end = self.position(node.end_lineno, node.end_col_offset)

        return start, end

    def between(
        self,
        start: Position,
        end: Position,
    ) -> str:
        """The text from one position up to another."""
        (first, column), (last, end_column) = start, end

        if first == last:
            return self.lines[first - 1][column:end_column]

        middle = self.lines[first:last - 1]

        return "\n".join([self.lines[first - 1][column:], *middle, self.lines[last - 1][:end_column]])

    def indent_of(self, line: int) -> str:
        text = self.lines[line - 1]

        return text[: len(text) - len(text.lstrip())]


def comment_findings(source: Source) -> list[Finding]:
    findings = []
    run: list[int] = []

    def close() -> None:
        if len(run) > 1 and not _is_preamble(source, run):
            findings.append(
                Finding(
                    source.path,
                    run[0],
                    "comments",
                    f"{len(run)} comment lines in a row; use a triple-quoted string or one line",
                )
            )

        run.clear()

    for line in sorted(source.comment_lines):
        if run and line != run[-1] + 1:
            close()

        run.append(line)

    close()

    return findings


def _is_preamble(
    source: Source,
    run: list[int],
) -> bool:
    """A shebang line with the comment under it."""
    return run[0] == 1 and source.lines[0].startswith("#!")


def _bodies(tree: ast.AST):
    """Every statement list in the tree."""
    for node in ast.walk(tree):
        for name in ("body", "orelse", "finalbody"):
            block = getattr(node, name, None)

            if isinstance(block, list) and block and isinstance(block[0], ast.stmt):
                yield block

        for handler in getattr(node, "handlers", ()):
            yield handler.body

        for case in getattr(node, "cases", ()):
            yield case.body


def _is_string(node: ast.stmt) -> bool:
    """Whether a statement is a string on its own: a docstring or a comment."""
    return (
        isinstance(node, ast.Expr)
        and isinstance(node.value, ast.Constant)
        and isinstance(node.value.value, str)
    )


def blank_line_findings(source: Source) -> list[Finding]:
    """Pairs of neighbouring statements that need a blank line between them."""
    findings = []

    for block in _bodies(source.tree):
        for index in range(1, len(block)):
            before, after = block[index - 1], block[index]
            reason = _why_apart(block, index)

            if reason is None:
                continue

            start = source.first_line(after)
            gap = range(before.end_lineno + 1, start)

            if any(source.is_blank(line) for line in gap):
                continue

            if before.end_lineno >= start:
                continue  # two statements on one line

            findings.append(Finding(source.path, start, "blank-line", reason))

    return findings


def _why_apart(
    block: list[ast.stmt],
    index: int,
) -> str | None:
    """Why the statement at `index` stands apart from the one before it.

    A string statement is a comment on the statement after it. The two stay
    together, and the blank line that statement needs goes above the string."""
    before = block[index - 1]

    if _is_string(before):
        return None

    if isinstance(before, PARAGRAPHS):
        return f"blank line after the `{_keyword(before)}` block"

    subject = index

    while _is_string(block[subject]) and subject + 1 < len(block):
        subject += 1

    after = block[subject]

    if isinstance(after, PARAGRAPHS):
        return f"blank line before `{_keyword(after)}`"

    if isinstance(after, ast.Raise):
        return "blank line before `raise`"

    if isinstance(after, ast.Return) and subject == len(block) - 1:
        return "blank line before the closing `return`"

    return None


def _keyword(node: ast.stmt) -> str:
    return {
        ast.If: "if",
        ast.For: "for",
        ast.AsyncFor: "async for",
        ast.While: "while",
        ast.Try: "try",
        ast.TryStar: "try",
        ast.With: "with",
        ast.AsyncWith: "async with",
        ast.Match: "match",
    }[type(node)]


def signature_findings(source: Source) -> list[Finding]:
    findings = []

    for node in ast.walk(source.tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue

        first = node.lineno
        parameters = _parameters(node)

        if not parameters:
            continue

        header_end = _header_end(source, node)

        if header_end == first:
            if len(source.lines[first - 1]) > SIGNATURE_COLUMNS:
                findings.append(
                    Finding(
                        source.path,
                        first,
                        "signature",
                        f"`{node.name}` is over {SIGNATURE_COLUMNS} columns; one parameter per line",
                    )
                )

            continue

        lines = [
            parameter.lineno
            for parameter in parameters
        ]

        if lines[0] == first or len(set(lines)) != len(lines):
            findings.append(
                Finding(source.path, first, "signature", f"`{node.name}`: one parameter per line")
            )

    return findings


def _parameters(node: ast.FunctionDef | ast.AsyncFunctionDef) -> list[ast.arg]:
    arguments = node.args
    parameters = [*arguments.posonlyargs, *arguments.args]

    if arguments.vararg:
        parameters.append(arguments.vararg)

    parameters.extend(arguments.kwonlyargs)

    if arguments.kwarg:
        parameters.append(arguments.kwarg)

    return parameters


def _header_end(
    source: Source,
    node: ast.FunctionDef | ast.AsyncFunctionDef,
) -> int:
    """The line that holds the colon ending a def's header."""
    return next(
        line
        for line in source.logical_ends
        if line >= node.lineno
    )


def comprehension_findings(source: Source) -> list[Finding]:
    return [
        Finding(
            source.path,
            node.lineno,
            "comprehension",
            "element, `for` and `if` each on a line of their own",
        )
        for node in ast.walk(source.tree)
        if isinstance(node, COMPREHENSIONS) and _is_crowded(source, node)
    ]


def _is_crowded(
    source: Source,
    node: ast.AST,
) -> bool:
    """Whether a comprehension puts two of its parts on one line without
    being short enough to stay on one."""
    element = node.key if isinstance(node, ast.DictComp) else node.elt
    conditions = [
        condition
        for generator in node.generators
        for condition in generator.ifs
    ]

    if node.lineno == node.end_lineno:
        (_, start), (_, end) = source.span(node)
        short = len(node.generators) == 1 and not conditions and end - start <= SHORT_COMPREHENSION

        return not short

    starts = [element.lineno]
    ends = [(node.value if isinstance(node, ast.DictComp) else element).end_lineno]

    for generator in node.generators:
        starts.append(generator.target.lineno)
        ends.append(generator.iter.end_lineno)

        for condition in generator.ifs:
            starts.append(condition.lineno)
            ends.append(condition.end_lineno)

    shares_a_line = any(
        starts[index] <= ends[index - 1]
        for index in range(1, len(starts))
    )

    return shares_a_line or element.lineno == node.lineno


def check(
    path: str,
    text: str,
) -> list[Finding]:
    source = Source(path, text)
    findings = [
        *comment_findings(source),
        *blank_line_findings(source),
        *signature_findings(source),
        *comprehension_findings(source),
    ]

    return sorted(findings, key=lambda finding: (finding.line, finding.rule))


# --- fixes --------------------------------------------------------------------


def fixed(
    text: str,
    path: str = "<text>",
) -> str:
    """The text with every fix applied that needs no judgement."""
    new_text = with_spread_signatures(text, path)
    new_text = with_spread_comprehensions(new_text, path)
    new_text = with_blank_lines(new_text, path)

    if not _same_code(text, new_text):
        raise RuntimeError(f"{path}: the fix would change the code, which is a bug in this tool")

    return new_text


def with_blank_lines(
    text: str,
    path: str = "<text>",
) -> str:
    """The text with every missing blank line inserted."""
    while True:
        source = Source(path, text)
        wanted = sorted(
            {
                finding.line
                for finding in blank_line_findings(source)
            },
            reverse=True,
        )

        if not wanted:
            return text

        lines = text.splitlines(keepends=True)

        for line in wanted:
            lines.insert(line - 1, "\n")

        text = "".join(lines)


def with_spread_signatures(
    text: str,
    path: str = "<text>",
) -> str:
    """The text with each reported signature spread over lines, one parameter
    per line."""
    return _rewritten(text, path, signature_findings, _spread_signature)


def with_spread_comprehensions(
    text: str,
    path: str = "<text>",
) -> str:
    """The text with each reported comprehension spread over lines. An outer
    comprehension is spread before the ones inside it."""
    return _rewritten(text, path, comprehension_findings, _spread_comprehension)


def _rewritten(
    text: str,
    path: str,
    findings,
    spread,
) -> str:
    """Apply `spread` to one reported line at a time, reading the file again
    after each change, until no reported line can be changed. A change that
    would alter the syntax tree is dropped.

    Lines are handled from the top. A change adds lines below its own first
    line and none above it, so the numbers of the lines already left alone
    stay right."""
    left_alone: set[int] = set()

    while True:
        source = Source(path, text)
        lines = sorted(
            {
                finding.line
                for finding in findings(source)
                if finding.line not in left_alone
            }
        )

        if not lines:
            return text

        change = spread(source, lines[0])
        new_text = _replaced(source, *change) if change else text

        if new_text == text or not _same_code(text, new_text):
            left_alone.add(lines[0])
            continue

        text = new_text


def _same_code(
    text: str,
    new_text: str,
) -> bool:
    """Whether two texts parse to the same syntax tree."""
    try:
        return ast.dump(ast.parse(new_text)) == ast.dump(ast.parse(text))
    except SyntaxError:
        return False


def _replaced(
    source: Source,
    start: Position,
    end: Position,
    replacement: str,
) -> str:
    """The source text with the span from `start` up to `end` replaced."""
    lines = source.text.splitlines(keepends=True)
    head = "".join(lines[: start[0] - 1]) + lines[start[0] - 1][: start[1]]
    tail = lines[end[0] - 1][end[1]:] + "".join(lines[end[0]:])

    return head + replacement + tail


def _spread_signature(
    source: Source,
    line: int,
):
    """The replacement for the parameter list of the def on `line`: where it
    starts, where it ends, and its new text. None when it is left alone."""
    node = next(
        node
        for node in ast.walk(source.tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.lineno == line
    )
    opener, closer, tokens = _parameter_list(source, node)

    if any(
        token.type == tokenize.NAME and token.string == "lambda"
        for token in tokens
    ):
        return None

    pieces = _pieces(source, opener, closer, tokens, _is_comma)

    if pieces is None:
        return None

    indent = source.indent_of(opener[0])
    parameters = [
        _indented(f"{piece},", indent + INDENT)
        for piece in pieces
        if piece
    ]

    return opener, closer, "\n".join(["(", *parameters, indent])


def _spread_comprehension(
    source: Source,
    line: int,
):
    """The replacement for the outermost crowded comprehension that starts
    on `line`. None when it is left alone."""
    crowded = [
        node
        for node in ast.walk(source.tree)
        if isinstance(node, COMPREHENSIONS) and node.lineno == line and _is_crowded(source, node)
    ]
    node = min(crowded, key=lambda node: (node.col_offset, -node.end_col_offset))
    start, end = source.span(node)
    index = _token_at(source, start)
    inside = _bracketed(source, index) if source.tokens[index].start == start else None

    if inside is None or inside[1] != (end[0], end[1] - 1):
        return None

    opener, closer, tokens = inside
    pieces = _pieces(source, opener, closer, tokens, _starts_a_clause)

    if pieces is None:
        return None

    indent = source.indent_of(opener[0])
    clauses = [
        _indented(piece, indent + INDENT)
        for piece in pieces
    ]
    open_text = source.lines[opener[0] - 1][opener[1]]

    return opener, closer, "\n".join([open_text, *clauses, indent])


def _indented(
    piece: str,
    prefix: str,
) -> str:
    return "\n".join(
        prefix + line if line else line
        for line in piece.split("\n")
    )


def _bracketed(
    source: Source,
    index: int,
):
    """The bracket at token `index`, its closing bracket, and the tokens
    between the two. None when that token opens no bracket."""
    closing_index = _closing(source, index)

    if closing_index is None:
        return None

    opening, closing = source.tokens[index], source.tokens[closing_index]

    return opening.start, closing.start, source.tokens[index + 1:closing_index]


def _closing(
    source: Source,
    index: int,
) -> int | None:
    """The index of the token that closes the bracket at token `index`."""
    opening = source.tokens[index]

    if opening.type != tokenize.OP or opening.string not in OPENERS:
        return None

    depth = 0

    for closing_index in range(index, len(source.tokens)):
        token = source.tokens[closing_index]

        if token.type != tokenize.OP:
            continue

        if token.string in OPENERS:
            depth += 1
        elif token.string in OPENERS.values():
            depth -= 1

            if depth == 0:
                return closing_index

    return None


def _token_at(
    source: Source,
    start: Position,
) -> int:
    """The index of the first token at or after a position. A dedent sits
    at the position of the token after it, and is passed over."""
    return next(
        index
        for index, token in enumerate(source.tokens)
        if token.start >= start and token.type != tokenize.DEDENT
    )


def _parameter_list(
    source: Source,
    node: ast.FunctionDef | ast.AsyncFunctionDef,
):
    """The brackets around a def's parameters and the tokens between them."""
    index = _token_at(source, source.position(node.lineno, node.col_offset))

    while source.tokens[index].string != "def":
        index += 1

    index += 2  # past `def` and the name

    if source.tokens[index].string == "[":
        index = _closing(source, index) + 1  # type parameters, as in `def first[T](...)`

    return _bracketed(source, index)


def _is_comma(
    tokens: list[tokenize.TokenInfo],
    index: int,
) -> bool:
    return tokens[index].type == tokenize.OP and tokens[index].string == ","


def _starts_a_clause(
    tokens: list[tokenize.TokenInfo],
    index: int,
) -> bool:
    """Whether a token opens a `for` or an `if` clause of a comprehension.
    An `if` before the first `for` belongs to the element."""
    token = tokens[index]

    if token.type != tokenize.NAME or token.string not in ("for", "if", "async"):
        return False

    if token.string == "for" and index and tokens[index - 1].string == "async":
        return False

    if token.string == "if":
        return any(
            earlier.type == tokenize.NAME and earlier.string == "for"
            for earlier in _top_level(tokens[:index])
        )

    return True


def _top_level(tokens: list[tokenize.TokenInfo]) -> list[tokenize.TokenInfo]:
    """The tokens that sit inside no bracket of their own."""
    depth = 0
    found = []

    for token in tokens:
        if token.type == tokenize.OP and token.string in OPENERS:
            depth += 1
        elif token.type == tokenize.OP and token.string in OPENERS.values():
            depth -= 1
        elif depth == 0:
            found.append(token)

    return found


SEVERAL_LINES_UNSAFE = {"STRING", "FSTRING_MIDDLE", "TSTRING_MIDDLE"}


def _pieces(
    source: Source,
    opener: Position,
    closer: Position,
    tokens: list[tokenize.TokenInfo],
    divides,
) -> list[str] | None:
    """The text between two brackets, cut where `divides` says a new piece
    starts. A clause keyword opens its piece, and a comma is dropped.

    None when a string of several lines sits between the brackets, since
    moving its lines would change it, or when a comment follows a comma on
    its line."""
    top = {
        id(token)
        for token in _top_level(tokens)
    }
    cuts: list[tuple[Position, Position]] = []  # where one piece ends, where the next starts

    for index, token in enumerate(tokens):
        several_lines = token.start[0] != token.end[0]

        if several_lines and tokenize.tok_name[token.type] in SEVERAL_LINES_UNSAFE:
            return None

        if id(token) not in top or not divides(tokens, index):
            continue

        cuts.append((token.start, token.end if divides is _is_comma else token.start))

    pieces = []
    start = (opener[0], opener[1] + 1)

    for piece_end, next_start in [*cuts, (closer, closer)]:
        pieces.append(_placed(source, start, piece_end))
        start = next_start

    if divides is _is_comma and any(
        piece.startswith("#")
        for piece in pieces
    ):
        return None

    return [
        piece
        for piece in pieces
        if piece
    ]


def _placed(
    source: Source,
    start: Position,
    end: Position,
) -> str:
    """The text of one piece with its own indentation taken out, so that it
    can be put at another.

    Later lines keep their distance from the column the piece starts at when
    they are aligned under it, and from the indentation of the line it
    starts on when they hang from that line."""
    raw = source.between(start, end)
    leading = len(raw) - len(raw.lstrip())
    first_line, column = start

    for character in raw[:leading]:
        if character == "\n":
            first_line += 1
            column = 0
        else:
            column += 1

    lines = raw.strip().split("\n")
    depths = [
        len(line) - len(line.lstrip())
        for line in lines[1:]
        if line.strip()
    ]
    hangs = bool(depths) and min(depths) < column
    base = len(source.indent_of(first_line)) if hangs else column
    rest = [
        line[min(base, len(line) - len(line.lstrip())):].rstrip()
        for line in lines[1:]
    ]

    return "\n".join([lines[0].rstrip(), *rest])


# --- notebooks ----------------------------------------------------------------


def check_notebook(
    path: str,
    text: str,
) -> list[Finding]:
    """The findings in a notebook's code cells, each named with its cell."""
    findings = []

    for name, cell in _code_cells(path, json.loads(text)):
        try:
            findings.extend(check(name, _source_of(cell)))
        except SyntaxError:
            continue  # IPython magics

    return findings


def fixed_notebook(
    text: str,
    path: str = "<notebook>",
) -> str:
    """The notebook with `fixed` applied to each code cell."""
    notebook = json.loads(text)
    changed = False

    for name, cell in _code_cells(path, notebook):
        source = _source_of(cell)

        try:
            new_source = fixed(source, name)
        except SyntaxError:
            continue  # IPython magics

        if new_source == source:
            continue

        kept_as_lines = isinstance(cell["source"], list)
        cell["source"] = new_source.splitlines(keepends=True) if kept_as_lines else new_source
        changed = True

    if not changed:
        return text

    return json.dumps(notebook, indent=1, ensure_ascii=False) + "\n"


def _code_cells(
    path: str,
    notebook: dict,
) -> list[tuple[str, dict]]:
    """Each code cell with the name findings give it. Cells count from 1."""
    return [
        (f"{path}[cell {number}]", cell)
        for number, cell in enumerate(notebook["cells"], start=1)
        if cell["cell_type"] == "code"
    ]


def _source_of(cell: dict) -> str:
    source = cell["source"]

    return source if isinstance(source, str) else "".join(source)


# --- command line -------------------------------------------------------------

SUFFIXES = (".py", ".ipynb")


def source_files(arguments: list[str]) -> list[Path]:
    """The files to check: the arguments, with folders searched, or every
    tracked Python file and notebook when there are none. A tracked file that
    was deleted is left out."""
    if not arguments:
        listed = subprocess.run(
            ["git", "ls-files", *(f"*{suffix}" for suffix in SUFFIXES)],
            capture_output=True,
            text=True,
            check=True,
        )

        return [
            Path(name)
            for name in listed.stdout.splitlines()
            if Path(name).is_file()
        ]

    files: list[Path] = []

    for argument in arguments:
        path = Path(argument)

        if path.is_dir():
            files.extend(
                sorted(
                    found
                    for found in path.rglob("*")
                    if found.suffix in SUFFIXES
                )
            )
        else:
            files.append(path)

    return files


def main(argv: list[str]) -> int:
    fix = "--fix" in argv
    files = source_files(
        [
            argument
            for argument in argv
            if argument != "--fix"
        ]
    )
    total = 0

    for path in files:
        is_notebook = path.suffix == ".ipynb"

        try:
            text = path.read_text(encoding="utf-8")

            if fix:
                new_text = (fixed_notebook if is_notebook else fixed)(text, str(path))

                if new_text != text:
                    path.write_text(new_text, encoding="utf-8")
                    text = new_text

            findings = (check_notebook if is_notebook else check)(str(path), text)
        except (SyntaxError, ValueError) as exc:
            print(f"{path}: not checked: {exc}")
            total += 1

            continue

        total += len(findings)

        for finding in findings:
            print(finding)

    print(f"{total} finding(s) in {len(files)} file(s)", file=sys.stderr)

    return 1 if total else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
