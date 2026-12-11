"""Stub files that lead pyright to the real files of a project whose folder it cannot be given.

An editor opened above a project whose folder holds the package and a regular package such as tests/ cannot
get that folder: pyright keeps one answer per name, so that tests/ would be every file's `tests`. The links of
the overlay keep each `tests` right, but pyright shows the files through them (it never resolves a link).

For pyright's own question only, a stub file per module of the package is put before the links: it imports
everything from the real module with a relative import that climbs out of site-packages to it. Names, members
and inferred types then come from the real files, and go to definition on a name lands on the real file.
Pyright still finds the links behind the stubs: a module added while the editor runs is found there (shown
through the link until pyright asks again, when the language server restarts), and so is the source of a
stub, which go to definition on a module name opens.

Written under the data folder, in a folder named after what it is made from, at pyright's question; never
seen by Python. Folders nobody asked for again for a week are removed.
"""

import ast
import hashlib
import os
import time

from . import links
from ._startup import DATA

KEEP = 7 * 24 * 3600  # seconds a folder of stubs nobody asked for again is kept
SOURCES = (".pyi", ".py")
NATIVE = (".so", ".pyd")
PREFIX = "fwd-"


def stubs(sitedir: str, forwarded: list[tuple[str, list[str]]]) -> list[str]:
    """Folders of stub files to put before the links, one per project in `forwarded` (its folder and its
    overlay keys) whose modules a relative import from site-packages can reach."""
    data = os.path.join(sitedir, DATA)
    out = []
    for folder, keys in forwarded:
        stamp = [folder, *keys]
        name = PREFIX + hashlib.sha256(folder.encode()).hexdigest()[:12]
        version = "0" * 16  # same length as the real name: the depth of the stubs is what the imports count
        plan = _plan(folder, keys, os.path.join(data, name, version), stamp)
        if plan is None:
            continue  # a folder on the way is not a Python name: the links alone
        root = os.path.join(data, name, hashlib.sha256("\n".join(stamp).encode()).hexdigest()[:16])
        if not os.path.isdir(root):
            _make(root, plan)
        else:
            os.utime(root)
        out.append(root)
    _prune(data, out)
    return out


def _make(root: str, plan: dict[str, str]) -> None:
    tmp = f"{root}.{os.getpid()}.tmp"
    os.makedirs(tmp, exist_ok=True)
    for rel, text in plan.items():
        path = os.path.join(tmp, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
    try:
        os.rename(tmp, root)
    except OSError:  # another process made the same folder
        links.remove(tmp)


def _prune(data: str, used: list[str]) -> None:
    now = time.time()
    for name in os.listdir(data) if os.path.isdir(data) else []:
        project = os.path.join(data, name)
        if not name.startswith(PREFIX) or not os.path.isdir(project):
            continue
        for version in os.listdir(project):
            path = os.path.join(project, version)
            try:
                if path not in used and now - os.stat(path).st_mtime > KEEP:
                    links.remove(path)
            except OSError:
                pass
        try:
            os.rmdir(project)  # only once empty
        except OSError:
            pass


def _plan(folder: str, keys: list[str], root: str, stamp: list[str]) -> dict[str, str] | None:
    """The stub files (path below `root` -> text) for the modules of `keys` in `folder`; None when one cannot
    be reached by a relative import from `root`. What they are made from is added to `stamp`."""
    out: dict[str, str] = {}
    for module in _modules(folder, keys):  # path below folder, without suffix
        target = os.path.join(folder, module)
        package = os.path.basename(module) == "__init__"
        dots = _route(os.path.dirname(os.path.join(root, module)), os.path.dirname(target) if package else target)
        if dots is None:
            return None
        source = next((target + s for s in SOURCES if os.path.isfile(target + s)), None)
        hidden = _not_starred(source) if source else []
        stamp.append(f"{module}\0{' '.join(hidden)}")
        text = f"from {dots} import *\n"
        if hidden:
            text += f"from {dots} import {', '.join(f'{n} as {n}' for n in hidden)}\n"
        out[module + ".pyi"] = text
    for key in keys:
        typed = os.path.join(folder, key, "py.typed")
        if os.path.isfile(typed):
            with open(typed, encoding="utf-8", errors="replace") as f:
                text = f.read()
            out[os.path.join(key, "py.typed")] = text
            stamp.append(f"{key}\0py.typed\0{text}")
    return out


def _modules(folder: str, keys: list[str]) -> list[str]:
    """Every module of the overlay keys `keys` in `folder`, as its path below `folder` without suffix."""
    found: dict[str, None] = {}
    for key in keys:
        path = os.path.join(folder, key)
        if not os.path.isdir(path):
            found[key.split(".")[0]] = None
            continue
        for here, subs, files in os.walk(path):
            subs[:] = sorted(s for s in subs if s.isidentifier())
            for f in sorted(files):
                stem = f.split(".")[0]
                if f.endswith((*SOURCES, *NATIVE)) and stem.isidentifier():
                    found[os.path.relpath(os.path.join(here, stem), folder)] = None
    return list(found)


def _route(start: str, target: str) -> str | None:
    """The relative import from a module in folder `start` to the module or package at `target` (no
    suffix), climbing to their common folder; None when a name on the way down is not an identifier."""
    try:
        common = os.path.commonpath([start, target])
    except ValueError:  # another drive
        return None
    up = os.path.relpath(start, common).split(os.sep) if start != common else []
    down = os.path.relpath(target, common).split(os.sep)
    if not all(part.isidentifier() for part in down):
        return None
    return "." * (len(up) + 1) + ".".join(down)


def _not_starred(path: str) -> list[str]:
    """Top-level names of the module at `path` that `from it import *` leaves out: private ones, and those
    outside its __all__ (names that exist only conditionally included)."""
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            tree = ast.parse(f.read())
    except (OSError, SyntaxError, ValueError):
        return []
    names: list[str] = []
    exported: list[str] | None = None

    def visit(body: list[ast.stmt]) -> None:
        nonlocal exported
        for node in body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                names.append(node.name)
            elif isinstance(node, (ast.Assign, ast.AnnAssign, ast.AugAssign)):
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                names.extend(n.id for t in targets for n in ast.walk(t) if isinstance(n, ast.Name))
                declares_all = any(isinstance(t, ast.Name) and t.id == "__all__" for t in targets)
                if isinstance(node, ast.Assign) and declares_all and isinstance(node.value, (ast.List, ast.Tuple)):
                    items = node.value.elts
                    exported = [e.value for e in items if isinstance(e, ast.Constant) and isinstance(e.value, str)]
            elif isinstance(node, (ast.Import, ast.ImportFrom)):
                names.extend((a.asname or a.name).split(".")[0] for a in node.names if a.name != "*")
            elif isinstance(node, (ast.If, ast.Try, ast.With, ast.AsyncWith)):
                for part in ("body", "orelse", "finalbody"):
                    visit(getattr(node, part, []))
                for handler in getattr(node, "handlers", []):
                    visit(handler.body)

    visit(tree.body)
    starred = set(exported) if exported is not None else {n for n in names if not n.startswith("_")}
    return [n for n in dict.fromkeys(names) if n not in starred and n.isidentifier()]
