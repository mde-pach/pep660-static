"""Read every editable install of a site-packages folder as data (`ast`, JSON), never running it.

The result is what Python's start-up would set up: the .pth folder lines in order, the meta-path
finders the import hooks install (as data), and the top-level names editable installs provide.
"""

import ast
import csv
import glob
import json
import os
import re
import sys
from dataclasses import dataclass, field
from importlib.machinery import all_suffixes
from typing import Any, TypeAlias

# A file or folder (a path), a virtual folder (a dict of entries), or generated file content (bytes).
Tree: TypeAlias = str | bytes | dict[str, "Tree"]

OURS = ("00_pep660_static.pth", "01_pep660_static.pth")
SUFFIXES = tuple(all_suffixes())  # the running Python's; a target environment passes its own
STDLIB = frozenset(sys.stdlib_module_names) | frozenset(sys.builtin_module_names)
PROJECT_FILES = ("pyproject.toml", "setup.py", "setup.cfg")
REDIRECT = re.compile(r"#\s*import\s+redirect\s+(\S+)\s*->\s*(.+?)\s*$")


@dataclass(eq=False)
class Finder:
    """A meta-path finder installed by an import hook, described as data."""

    front: bool  # inserted at the front of sys.meta_path (else appended after the path search)
    modules: dict[str, Tree]  # import name -> module file, package folder or __init__, virtual folder
    paths: dict[str, list[Tree]] = field(default_factory=dict)  # package -> __path__ when given apart
    namespaces: dict[str, list[str]] = field(default_factory=dict)  # setuptools NAMESPACES
    nested: bool = False  # setuptools: also answers `name.child` by looking under modules[name]


@dataclass
class Scan:
    sitedir: str
    suffixes: tuple[str, ...] = SUFFIXES  # module suffixes of the Python that reads `sitedir`
    stdlib: frozenset[str] = STDLIB
    folders: list[str] = field(default_factory=list)  # .pth folder lines, in sys.path order
    finders: list[Finder] = field(default_factory=list)  # in sys.meta_path order of installation
    names: set[str] = field(default_factory=set)  # top-level names that editable installs provide
    problems: list[str] = field(default_factory=list)
    watched: set[str] = field(default_factory=set)  # every path the result was read from


def module_name(filename: str, entry: Tree, suffixes: tuple[str, ...]) -> str | None:
    """The import name a folder entry provides; None for data files and __init__."""
    if filename == "__pycache__":
        return None
    if isinstance(entry, dict) or (isinstance(entry, str) and os.path.isdir(entry)):
        stubs = filename.endswith("-stubs") and filename[:-6].isidentifier()
        return filename if filename.isidentifier() or stubs else None
    for suffix in suffixes:
        if filename.endswith(suffix) and (stem := filename[: -len(suffix)]).isidentifier():
            return None if stem == "__init__" else stem
    return None


def _read(path: str) -> str:
    with open(path, encoding="utf-8", errors="replace") as f:
        return f.read()


def scan(sitedir: str, suffixes: tuple[str, ...] = SUFFIXES, stdlib: frozenset[str] = STDLIB) -> Scan:
    s = Scan(os.path.abspath(sitedir), suffixes, stdlib)
    s.watched.add(s.sitedir)
    entries = sorted(os.listdir(s.sitedir))
    owned = _owned_pth(s.sitedir, entries)
    redirects: dict[str, Tree] = {}
    for name in entries:
        if not name.endswith(".pth") or name.startswith(".") or name in OURS:
            continue
        path = os.path.join(s.sitedir, name)
        s.watched.add(path)
        for line in _read(path).splitlines():
            if line.startswith("#"):
                if m := REDIRECT.match(line):
                    redirects[m[1]] = os.path.join(s.sitedir, m[2])
            elif line.startswith(("import ", "import\t")):
                if not _import_line(s, line):
                    break  # Python reports the error and ignores the rest of the file
            elif line.strip():
                folder = os.path.abspath(os.path.join(s.sitedir, line.rstrip()))
                if os.path.isdir(folder) and folder not in s.folders and folder != s.sitedir:
                    s.folders.append(folder)
                    s.watched.add(folder)
                    if name in owned:
                        s.names |= _path_line_names(s, folder, owned[name])
    for name in entries:
        if name.endswith(".egg-link"):  # legacy `setup.py develop`; its path line is in easy-install.pth
            s.watched.add(os.path.join(s.sitedir, name))
            project = _read(os.path.join(s.sitedir, name)).splitlines()[0].strip()
            for top_level in glob.glob(os.path.join(glob.escape(project), "*.egg-info", "top_level.txt")):
                s.watched.add(top_level)
                s.names |= set(_read(top_level).split())
    if redirects:  # redirect comments win over anything inferred for the same name
        s.finders.insert(0, Finder(front=True, modules=redirects))
        s.names |= {n.split(".")[0] for n in redirects}
    return s


def _owned_pth(sitedir: str, entries: list[str]) -> dict[str, str]:
    """.pth file name -> the .dist-info folder whose RECORD lists it."""
    owned = {}
    for d in entries:
        if d.endswith(".dist-info") and os.path.isfile(record := os.path.join(sitedir, d, "RECORD")):
            for row in csv.reader(_read(record).splitlines()):
                if row and row[0].endswith(".pth") and "/" not in row[0]:
                    owned[row[0]] = os.path.join(sitedir, d)
    return owned


def _path_line_names(s: Scan, folder: str, distinfo: str) -> set[str]:
    if not any(os.path.exists(os.path.join(folder, f)) for f in PROJECT_FILES):  # dedicated source folder
        return {m for n in os.listdir(folder) if (m := module_name(n, os.path.join(folder, n), s.suffixes))}
    headers = _read(os.path.join(distinfo, "METADATA")).split("\n\n")[0].splitlines()
    declared = {
        value.split(";")[0].strip().split(".")[0]
        for key, _, value in (h.partition(":") for h in headers)
        if key.strip().lower() in ("import-name", "import-namespace")
    }
    if declared:
        return declared
    top_level = os.path.join(distinfo, "top_level.txt")
    if os.path.isfile(top_level):
        return set(_read(top_level).split())
    return {re.sub(r"[-_.]+", "_", os.path.basename(distinfo).split("-")[0]).lower()}


def _importable(s: Scan, top: str) -> bool:
    if top in s.stdlib:
        return True
    for entry in (s.sitedir, *s.folders):
        base = os.path.join(entry, top)
        if os.path.isdir(base) or any(os.path.isfile(base + suffix) for suffix in s.suffixes):
            return True
    return False


def _imports(body: list[ast.stmt]) -> list[str]:
    """Top-level names imported by the unconditional import statements of `body`."""
    names = []
    for stmt in body:
        if isinstance(stmt, ast.Import):
            names += [a.name.split(".")[0] for a in stmt.names]
        elif isinstance(stmt, ast.ImportFrom) and stmt.module and not stmt.level:
            names.append(stmt.module.split(".")[0])
    return names


def _import_line(s: Scan, line: str) -> bool:
    """Read the hook modules an `import` line runs. False when the line fails at start-up."""
    try:
        statements = ast.parse(line).body
    except SyntaxError:
        return False
    for top in _imports(statements):
        hook = os.path.join(s.sitedir, top + ".py")
        if os.path.isfile(hook):
            if not _hook(s, top, hook):
                return False
        elif not _importable(s, top):
            return False
    return True


def _hook(s: Scan, name: str, path: str) -> bool:
    s.watched.add(path)
    text = _read(path)
    try:
        module = ast.parse(text)
        if not all(_importable(s, top) for top in _imports(module.body)):
            return False  # start-up fails: Python imports none of its names
        finder = _finder(s, text, module)
    except (SyntaxError, ValueError, TypeError, AttributeError, KeyError, OSError) as e:
        s.problems.append(f"{path}: cannot read ({e!r})")
        return True
    if finder:
        s.finders.append(finder)
        s.names |= {n.split(".")[0] for n in (*finder.modules, *finder.namespaces)}
    elif "editable" in name.lower():
        s.problems.append(f"{path}: editable hook of unknown format, not shown")
    return True


def _name(node: ast.expr) -> str:
    return node.attr if isinstance(node, ast.Attribute) else node.id if isinstance(node, ast.Name) else ""


def _finder(s: Scan, text: str, module: ast.Module) -> Finder | None:
    front = "meta_path.insert" in text
    lit = ast.literal_eval
    assigned: dict[str, Any] = {}
    for stmt in module.body:
        if isinstance(stmt, ast.Assign | ast.AnnAssign) and stmt.value is not None:
            for target in stmt.targets if isinstance(stmt, ast.Assign) else [stmt.target]:
                if isinstance(target, ast.Name) and target.id in ("MAPPING", "NAMESPACES"):
                    assigned[target.id] = lit(stmt.value)
    if "MAPPING" in assigned:  # setuptools
        return Finder(front, assigned["MAPPING"], namespaces=assigned.get("NAMESPACES", {}), nested=True)
    calls = [c for c in ast.walk(module) if isinstance(c, ast.Call)]
    if "SKBUILD_EDITABLE" in text:  # scikit-build-core: install(source files, wheel files, packages, ...)
        for c in calls:
            if _name(c.func) == "install" and len(c.args) >= 3:
                source, wheel, packages = (lit(a) for a in c.args[:3])
                modules = {**source, **{k: os.path.join(s.sitedir, v) for k, v in wheel.items()}}
                paths: dict[str, list[Tree]] = {k: [os.path.join(s.sitedir, p) for p in v] for k, v in packages.items()}
                return Finder(front, modules, paths)
    mapped = {lit(c.args[0]): lit(c.args[1]) for c in calls if _name(c.func) == "map_module" and len(c.args) == 2}
    if mapped:  # editables
        return Finder(front, mapped)
    for c in calls:  # meson-python: MesonpyMetaFinder(name, top-level names, build folder, command, verbose)
        if _name(c.func) == "MesonpyMetaFinder" and len(c.args) >= 3:
            plan = os.path.join(lit(c.args[2]), "meson-info", "intro-install_plan.json")
            s.watched.add(plan)
            tree = _meson_tree(plan)
            tops = lit(c.args[1])
            names = {k: module_name(k, v, s.suffixes) for k, v in tree.items()}
            return Finder(front, {n: tree[k] for k, n in names.items() if n is not None and n in tops})
    return None


def _meson_tree(plan: str) -> dict[str, Tree]:
    """The wheel layout of a meson build, as a virtual folder of source paths. Empty before the first build."""
    try:
        sections: dict[str, dict[str, dict[str, Any]]] = json.loads(_read(plan))
    except OSError:
        return {}
    tree: dict[str, Tree] = {}
    for section in sections.values():
        for source, info in section.items():
            for prefix in ("{py_purelib}/", "{py_platlib}/"):
                if str(info.get("destination", "")).startswith(prefix):
                    *folders, leaf = info["destination"][len(prefix) :].split("/")
                    node = tree
                    for folder in folders:
                        sub = node.setdefault(folder, {})
                        if not isinstance(sub, dict):
                            break
                        node = sub
                    else:
                        node[leaf] = source
    return tree
