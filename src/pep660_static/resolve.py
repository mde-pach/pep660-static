"""Python's import search, simulated over what `discover` found, and the overlay that shows its result.

The same search without finders and without `pkgutil.extend_path` is what static tools do. A name
goes into the overlay only where the two disagree, laid out like a normal install: a folder link when
the package comes from one folder, otherwise a real folder of links.
"""

import os
from collections.abc import Sequence
from dataclasses import dataclass
from typing import TypeGuard

from .discover import Finder, Scan, Tree, module_name

Search = Sequence[Tree | Finder]  # path entries: folders, virtual folders, setuptools namespace placeholders


@dataclass
class Mod:
    key: str  # its entry name in the parent folder ("core.py", "pkg")
    file: str | None  # module file or package __init__ (None: namespace package)
    dirs: Search | None  # package __path__ (None: plain module)


@dataclass
class Overlay:
    main: dict[str, Tree]  # after site-packages: for every tool
    before: dict[str, Tree]  # before site-packages: for tools that run Python, where site-packages must lose


_names: dict[str, frozenset[str]] = {}  # folder listings of the current plan()


def _has(folder: str, name: str) -> bool:
    """`name` is in `folder` with this exact case, as Python's import requires even where the file system
    ignores case (Windows, macOS)."""
    if folder not in _names:
        try:
            _names[folder] = frozenset(os.listdir(folder))
        except OSError:
            _names[folder] = frozenset()
    return name in _names[folder]


def _child(entry: Tree | Finder, name: str) -> Tree | None:
    if isinstance(entry, dict):
        return entry.get(name)
    if isinstance(entry, str) and _has(entry, name):
        return os.path.join(entry, name)
    return None


def _isdir(entry: Tree | None) -> TypeGuard[Tree]:
    return isinstance(entry, dict) or (isinstance(entry, str) and os.path.isdir(entry))


def _isfile(entry: Tree | None) -> TypeGuard[str]:
    return isinstance(entry, str) and os.path.isfile(entry)


def _extends(init: str) -> bool:
    with open(init, encoding="utf-8", errors="replace") as f:
        text = f.read()
    return "extend_path" in text or "declare_namespace" in text


class View:
    """Import resolution as Python does it (with `finders`), or as static tools do (no finders)."""

    def __init__(self, scan: Scan, python: bool) -> None:
        self.finders = scan.finders if python else []
        self.watched, self.suffixes, self.python = scan.watched, scan.suffixes, python

    def listing(self, folder: Tree) -> dict[str, Tree]:
        if isinstance(folder, dict):
            return folder
        if isinstance(folder, str) and os.path.isdir(folder):
            self.watched.add(folder)
            return {n: os.path.join(folder, n) for n in sorted(os.listdir(folder))}
        return {}

    def init(self, folder: Tree) -> str | None:
        for suffix in self.suffixes:
            if _isfile(f := _child(folder, "__init__" + suffix)):
                return f
        return None

    def find(self, name: str, search: Search, meta: bool = True) -> Mod | None:
        """The module `name` in `search` (sys.path, or the parent's __path__), then the finders."""
        finders = self.finders if meta else []
        for finder in finders:
            if finder.front and (mod := self.ask(finder, name)):
                return mod
        last = name.rpartition(".")[2]
        portions: list[Tree | Finder] = []
        for entry in search:
            if isinstance(entry, Finder):  # setuptools NAMESPACES, served through a sys.path placeholder
                if self.python and name in entry.namespaces:
                    own = entry.modules.get(name)
                    paths = entry.namespaces[name] or ([own] if isinstance(own, str) else [])
                    portions += [p for p in paths if os.path.isdir(p)] + [entry]
                continue
            sub = _child(entry, last)
            if _isdir(sub) and (init := self.init(sub)):
                return self.package(name, init, sub, search)
            for suffix in self.suffixes:
                if _isfile(file := _child(entry, last + suffix)):
                    return Mod(last + suffix, file, None)
            if _isdir(sub):
                portions.append(sub)
        if portions:
            return Mod(last, None, portions)
        for finder in finders:
            if not finder.front and (mod := self.ask(finder, name)):
                return mod
        return None

    def package(self, name: str, init: str, folder: Tree, search: Search) -> Mod:
        last = name.rpartition(".")[2]
        dirs: list[Tree | Finder] = [folder]
        if self.python and _extends(init):  # pkgutil.extend_path: every folder of that name in the search
            self.watched.add(init)
            for entry in search:
                sub = _child(entry, last) if not isinstance(entry, Finder) else None
                if sub is not None and sub != folder and _isdir(sub):
                    dirs.append(sub)
        return Mod(last, init, dirs)

    def ask(self, finder: Finder, name: str) -> Mod | None:
        """What `finder.find_spec(name)` answers."""
        parent, _, last = name.rpartition(".")
        target = finder.modules.get(name)
        if target is None:
            if finder.nested and parent and (folder := finder.modules.get(parent)) is not None:
                return self.find(name, [folder], meta=False)
            return None
        if _isdir(target):
            init = self.init(target)
            if init or name.endswith("-stubs"):
                return Mod(last, init, finder.paths.get(name, [target]))
        if isinstance(target, str):
            base = os.path.basename(target)
            if _isfile(target) and base.startswith("__init__."):
                return Mod(last, target, finder.paths.get(name, [os.path.dirname(target)]))
            if _isfile(target):  # keep the full suffix, renamed to the import name
                return Mod(last + base[len(base.partition(".")[0]) :], target, None)
            for suffix in self.suffixes:  # setuptools maps single modules without their suffix
                if _isfile(target + suffix):
                    return Mod(last + suffix, target + suffix, None)
            if not os.path.exists(target):
                self.watched.add(target)  # ignored while missing; shown once created
        return None

    def touched(self, name: str, dirs: Search) -> bool:
        """True when a finder provides something under `name` that its __path__ alone would not."""
        prefix = name + "."
        for f in self.finders:
            if any(k.startswith(prefix) for k in (*f.modules, *f.namespaces)):
                return True
            if f.nested and name in f.modules and f.modules[name] not in dirs:
                return True
        return False

    def extra_children(self, name: str) -> set[str]:
        """Children of `name` that finders can answer."""
        prefix, out = name + ".", set()
        for f in self.finders:
            out |= {k[len(prefix) :].split(".")[0] for k in (*f.modules, *f.namespaces) if k.startswith(prefix)}
            if f.nested and name in f.modules:
                out |= {m for n, e in self.listing(f.modules[name]).items() if (m := module_name(n, e, self.suffixes))}
        return out

    def node(self, name: str, mod: Mod) -> Tree:
        """What the overlay shows for `mod`: a link to it, or a real folder of links to its parts."""
        if mod.dirs is None:
            assert mod.file is not None
            return mod.file
        dirs = mod.dirs
        only = dirs[0]
        if (
            len(dirs) == 1
            and isinstance(only, str)
            and not self.touched(name, dirs)
            and (mod.file is None or os.path.dirname(mod.file) == only)
        ):
            return only
        out: dict[str, Tree] = {os.path.basename(mod.file): mod.file} if mod.file else {}
        children: list[str] = []
        for folder in dirs:
            if isinstance(folder, Finder):
                continue
            for n, entry in self.listing(folder).items():
                m = module_name(n, entry, self.suffixes)
                if m is None:
                    if n != "__pycache__":
                        out.setdefault(n, entry)  # data files, py.typed, .pyi stubs: first folder wins
                elif m not in children:
                    children.append(m)
        for m in children + sorted(self.extra_children(name) - set(children)):
            if (mod_ := self.find(f"{name}.{m}", dirs)) is not None:
                out[mod_.key] = self.node(f"{name}.{m}", mod_)
        if len(dirs) == 1 and isinstance(only, str) and out == self.listing(only):
            return only  # nothing added after all: one folder link
        return out

    def stub(self, node: Tree, base: Tree) -> dict[str, Tree]:
        """A partial stub package for `node`: its __init__ and what it adds to `base`, .py linked as .pyi;
        an empty stub for each module of `base` that Python cannot reach (a front finder replaced it)."""
        new, old = self.listing(node) if _isdir(node) else {"__init__.py": node}, self.listing(base)
        out: dict[str, Tree] = {}
        for k, v in new.items():
            if k == "__init__.py" or (k.endswith(".py") and old.get(k) != v):
                out[k + "i"] = v
            elif _isdir(v) and old.get(k) != v and (sub := self.stub(v, old.get(k, b""))):
                out[k] = sub
        names = {module_name(k, v, self.suffixes) for k, v in new.items()}
        for k, v in old.items():
            if (m := module_name(k, v, self.suffixes)) and m not in names:
                out[m + ".pyi" if _isfile(v) else m] = b"" if _isfile(v) else {"__init__.pyi": b""}
        return out


def plan(scan: Scan) -> Overlay:
    _names.clear()  # folders may have changed since the last plan
    python, tools = View(scan, True), View(scan, False)
    tool_search: Search = [scan.sitedir, *scan.folders]
    python_search: Search = [*tool_search, *(f for f in scan.finders if f.namespaces)]
    overlay = Overlay({}, {})
    for name in sorted(scan.names):
        mod = python.find(name, python_search)
        if mod is None:
            continue
        node = python.node(name, mod)
        seen = tools.find(name, tool_search)
        if seen is not None and seen.key == mod.key and tools.node(name, seen) == node:
            continue  # tools already see what Python imports
        in_site = tools.find(name, [scan.sitedir])
        if in_site is None or in_site.file is None:
            overlay.main[mod.key] = node  # tools reach the overlay before anything but site-packages
        else:  # site-packages holds a regular package or module that tools would take first
            overlay.before[mod.key] = node
            if not any(_child(e, name + "-stubs") for e in tool_search):
                stub = python.stub(node, tools.node(name, in_site))
                overlay.main[name + "-stubs"] = {"py.typed": b"partial\n", **stub}
    return overlay
