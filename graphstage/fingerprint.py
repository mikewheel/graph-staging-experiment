"""The rules id of a commit: a digest by which a load knows that the rules of a
graph are still the same.

It covers everything under `manifests/`, the files of each installed package
that a manifest imports, and the versions of Python and of the YAML reader.
Nothing in the working directory of the repository is part of it.
"""

from __future__ import annotations

import ast
import hashlib
import importlib.util
import json
import sys
import types
from collections.abc import Callable, Iterable, Iterator
from functools import cache
from glob import glob
from pathlib import Path

import yaml


def rules_id(
    manifests: str,
    packages: Iterable[str],
    is_in_the_checkout: Callable[[str], bool],
) -> str:
    """The id for the git tree of `manifests/` and the names of the packages
    that its modules import, of which the standard library and graphstage are
    left out.

    Python also finds a name in the working directory of the repository, such
    as that of an import that never runs. What lies there can change while the
    commit stays the same, so it has no part in the id.

    The packages that these import in turn have no part in it. Which ones they
    are depends on what else the process has loaded, and one commit has to
    have one id in every process."""
    installed = set(packages) - sys.stdlib_module_names - {"graphstage"}
    parts = {
        "manifests": manifests,
        "packages": {
            name: digest_of_package(name, is_in_the_checkout)
            for name in installed
        },
        "python": f"{sys.version_info.major}.{sys.version_info.minor}",
        "pyyaml": yaml.__version__,
        "libyaml": yaml._yaml.get_version_string() if yaml.__with_libyaml__ else None,
    }

    return hashlib.sha256(json.dumps(parts, sort_keys=True).encode()).hexdigest()


def imported_packages(source: ast.AST) -> Iterator[str]:
    """The first part of each name that the import statements of a module
    read, also of those inside its functions, and of each name in quotes that
    it gives to `importlib.import_module` or `__import__`."""
    for node in ast.walk(source):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield alias.name.partition(".")[0]
        elif isinstance(node, ast.ImportFrom) and not node.level:
            yield node.module.partition(".")[0]
        elif isinstance(node, ast.Call):
            called = getattr(node.func, "attr", getattr(node.func, "id", None))

            if called not in ("import_module", "__import__"):
                continue

            for given in (*node.args, *(each.value for each in node.keywords)):
                name = given.value if isinstance(given, ast.Constant) else None

                if isinstance(name, str):
                    yield name.partition(".")[0]  # "" for ".walks", whose package is given beside it


def held_packages(namespace: dict) -> Iterator[str]:
    """The first part of the name of each module that a manifest module holds,
    such as one that `importlib` gave."""
    for value in namespace.values():
        name = namespace_of(value).get("__name__")

        if isinstance(name, str):
            yield name.partition(".")[0]


def namespace_of(value: object) -> dict:
    """What a module holds, and nothing for any other value. It is read past
    the module's own `__getattribute__`: a module that
    `importlib.util.LazyLoader` made would run its import."""
    if not issubclass(type(value), types.ModuleType):
        return {}

    return object.__getattribute__(value, "__dict__")


def digest_of_package(
    name: str,
    is_left_out: Callable[[str], bool] = lambda place: False,
) -> str:
    """A digest of the files of an installed package. A place that is left out
    counts as not installed."""
    return _digest(tuple(
        place
        for place in _places(name)
        if not is_left_out(place)
    ))


def installed_packages() -> list[str]:
    """The installed packages with their versions, by the names of the folders
    that pip makes for them, such as `pytz-2026.1.dist-info`."""
    return sorted({
        name
        for folder in sys.path
        for name in glob("*.*-info", root_dir=folder)
    })


def _places(name: str) -> tuple[str, ...]:
    """The folders of a package, or the file of a module that is one file.
    Empty for a module that a program made, and for one that is not
    installed."""
    try:
        spec = importlib.util.find_spec(name)
    except (ImportError, ValueError):  # A module that a program made has no spec.
        return ()

    if spec is None:
        return ()

    if spec.submodule_search_locations:
        return tuple(spec.submodule_search_locations)

    return (spec.origin,) if spec.has_location else ()


@cache
def _digest(places: tuple[str, ...]) -> str:
    """The digest of a package's files, read once in a process. It runs the
    code that it has loaded, whatever changes on disk later."""
    digest = hashlib.sha256()

    for place in map(Path, places):
        files = sorted(place.rglob("*")) if place.is_dir() else [place]

        for file in files:
            if "__pycache__" in file.parts or not file.is_file():
                continue

            content = hashlib.sha256(file.read_bytes()).hexdigest()
            digest.update(f"{file.relative_to(place.parent).as_posix()} {content}\n".encode())

    return digest.hexdigest()
