"""Test helpers: editable-install hook files written by hand (as the build backends write them, with
working finders so Python's own behaviour is the oracle), a probe of what Python imports, and a
simulation of what static tools resolve (first regular package wins, PEP 420 merge, PEP 561 stubs)."""

import json
import os
import shutil
import subprocess
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from importlib.machinery import EXTENSION_SUFFIXES
from pathlib import Path

from pep660_static import build, links, outside

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"


def files(root: Path, spec: dict[str, str]) -> Path:
    """Create files under `root`: {"pkg/__init__.py": "", "pkg/data/": ""} (a trailing / makes a folder)."""
    for rel, text in spec.items():
        path = root / rel
        if rel.endswith("/"):
            path.mkdir(parents=True, exist_ok=True)
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
    return root


def dist(sp: Path, name: str, pth: str | None = None, lines: Sequence[str] = (), metadata: str = "",
         top_level: list[str] | None = None) -> Path:
    """A .dist-info for `name`; with `pth`, a .pth file of `lines` that its RECORD lists."""
    info = sp / f"{name}-0.1.0.dist-info"
    info.mkdir(parents=True)
    (info / "METADATA").write_text(f"Metadata-Version: 2.5\nName: {name}\nVersion: 0.1.0\n{metadata}\n")
    if top_level is not None:
        (info / "top_level.txt").write_text("".join(t + "\n" for t in top_level))
    record = f"{info.name}/METADATA,,\n"
    if pth:
        (sp / pth).write_text("".join(line + "\n" for line in lines), encoding="utf-8")
        record += f"{pth},,\n"
    (info / "RECORD").write_text(record)
    return info


SETUPTOOLS = '''\
import sys
from importlib.machinery import ModuleSpec, PathFinder
from importlib.machinery import all_suffixes as module_suffixes
from importlib.util import spec_from_file_location
from itertools import chain
from pathlib import Path

MAPPING: dict[str, str] = {mapping!r}
NAMESPACES: dict[str, list[str]] = {namespaces!r}
PATH_PLACEHOLDER = {placeholder!r}


class _EditableFinder:
    @classmethod
    def find_spec(cls, fullname, path=None, target=None):
        if fullname in MAPPING:
            return cls._find_spec(fullname, Path(MAPPING[fullname]))
        parent, _, child = fullname.rpartition(".")
        if parent and parent in MAPPING:
            return PathFinder.find_spec(fullname, path=[MAPPING[parent]])
        return None

    @classmethod
    def _find_spec(cls, fullname, candidate_path):
        init = candidate_path / "__init__.py"
        candidates = (candidate_path.with_suffix(x) for x in module_suffixes())
        for candidate in chain([init], candidates):
            if candidate.exists():
                return spec_from_file_location(fullname, candidate)
        return None


class _EditableNamespaceFinder:
    @classmethod
    def _path_hook(cls, path):
        if path == PATH_PLACEHOLDER:
            return cls
        raise ImportError

    @classmethod
    def _paths(cls, fullname):
        paths = NAMESPACES[fullname]
        if not paths and fullname in MAPPING:
            paths = [MAPPING[fullname]]
        return [*paths, PATH_PLACEHOLDER]

    @classmethod
    def find_spec(cls, fullname, target=None):
        if fullname in NAMESPACES:
            spec = ModuleSpec(fullname, None, is_package=True)
            spec.submodule_search_locations = cls._paths(fullname)
            return spec
        return None


def install():
    if not any(finder == _EditableFinder for finder in sys.meta_path):
        sys.meta_path.append(_EditableFinder)
    if not NAMESPACES:
        return
    if not any(hook == _EditableNamespaceFinder._path_hook for hook in sys.path_hooks):
        sys.path_hooks.append(_EditableNamespaceFinder._path_hook)
    if PATH_PLACEHOLDER not in sys.path:
        sys.path.append(PATH_PLACEHOLDER)
'''


def setuptools(sp: Path, name: str, mapping: dict[str, str], namespaces: dict[str, list[str]] | None = None) -> None:
    """setuptools PEP 660 lenient mode: __editable__.<name>-0.1.0.pth + __editable___<name>_0_1_0_finder.py."""
    module = f"__editable___{name}_0_1_0_finder"
    placeholder = f"__editable__.{name}-0.1.0.finder.__path_hook__"
    text = SETUPTOOLS.format(mapping=mapping, namespaces=namespaces or {}, placeholder=placeholder)
    (sp / f"{module}.py").write_text(text, encoding="utf-8")
    dist(sp, name, f"__editable__.{name}-0.1.0.pth", [f"import {module}; {module}.install()"])


EDITABLES_RUNTIME = '''\
import importlib.util
import sys


class RedirectingFinder:
    _redirections = {}

    @classmethod
    def map_module(cls, name, path):
        cls._redirections[name] = path

    @classmethod
    def find_spec(cls, fullname, path=None, target=None):
        redir = cls._redirections.get(fullname)
        return None if redir is None else importlib.util.spec_from_file_location(fullname, redir)

    @classmethod
    def install(cls):
        if cls not in sys.meta_path:
            sys.meta_path.append(cls)
'''


def editables(sp: Path, name: str, mapping: dict[str, str], runtime: bool = True) -> None:
    """editables (hatchling, pdm): _editable_impl_<name>.pth + module; `runtime` installs `editables`."""
    if runtime:
        files(sp, {"editables/__init__.py": "", "editables/redirector.py": EDITABLES_RUNTIME})
    body = "".join(f"F.map_module({k!r}, {v!r})\n" for k, v in mapping.items())
    module = f"_editable_impl_{name}"
    text = f"from editables.redirector import RedirectingFinder as F\nF.install()\n{body}"
    (sp / f"{module}.py").write_text(text, encoding="utf-8")
    dist(sp, name, f"{module}.pth", [f"import {module}"])


SKBUILD = '''\
import importlib.util
import os
import sys

DIR = os.path.abspath(os.path.dirname(__file__))
MARKER = "SKBUILD_EDITABLE"


class ScikitBuildRedirectingFinder:
    def __init__(self, known_source_files, known_wheel_files, path):
        self.source, self.wheel, self.path = known_source_files, known_wheel_files, path

    def find_spec(self, fullname, path=None, target=None):
        if fullname in self.wheel:
            redir = os.path.join(DIR, self.wheel[fullname])
        elif fullname in self.source:
            redir = self.source[fullname]
        else:
            return None
        extra = {{}}
        if fullname in self.path:
            extra["submodule_search_locations"] = [os.path.join(DIR, p) for p in self.path[fullname]]
        return importlib.util.spec_from_file_location(fullname, redir, **extra)


def install(known_source_files, known_wheel_files, path, rebuild=False, verbose=False, build_options=None):
    finder = ScikitBuildRedirectingFinder(known_source_files, known_wheel_files, path)
    {register}


install({source!r}, {wheel!r}, {packages!r}, False, False, [])
'''


def skbuild(sp: Path, name: str, source: dict[str, str], wheel: dict[str, str], packages: dict[str, list[str]],
            folder_line: str | None = None, front: bool = True) -> None:
    """scikit-build-core redirect mode: _editable_skbc_<name>.pth (+ optional folder line) and module."""
    module = f"_{name}_editable"
    register = "sys.meta_path.insert(0, finder)" if front else "sys.meta_path.append(finder)"
    text = SKBUILD.format(source=source, wheel=wheel, packages=packages, register=register)
    (sp / f"{module}.py").write_text(text, encoding="utf-8")
    lines = [f"import {module}"] + ([folder_line] if folder_line else [])
    dist(sp, name, f"_editable_skbc_{name}.pth", lines)


MESON = '''\
import importlib.machinery
import importlib.util
import json
import os
import sys


class MesonpyMetaFinder:
    def __init__(self, name, top_level_modules, build_path, build_cmd, verbose):
        self._top = top_level_modules
        self._plan = os.path.join(build_path, "meson-info", "intro-install_plan.json")

    def _tree(self):
        tree = {{}}
        with open(self._plan) as f:
            plan = json.load(f)
        for section in plan.values():
            for source, info in section.items():
                for prefix in ("{{py_purelib}}/", "{{py_platlib}}/"):
                    if info["destination"].startswith(prefix):
                        *folders, leaf = info["destination"][len(prefix):].split("/")
                        node = tree
                        for folder in folders:
                            node = node.setdefault(folder, {{}})
                        node[leaf] = source
        return tree

    def find_spec(self, fullname, path=None, target=None):
        if fullname.split(".")[0] not in self._top or not os.path.exists(self._plan):
            return None
        node = self._tree()
        *parents, last = fullname.split(".")
        for part in parents:
            node = node.get(part)
            if not isinstance(node, dict):
                return None
        sub = node.get(last)
        if isinstance(sub, dict):
            init = sub.get("__init__.py")
            if init:
                return importlib.util.spec_from_file_location(fullname, init, submodule_search_locations=[])
            spec = importlib.machinery.ModuleSpec(fullname, None, is_package=True)
            spec.submodule_search_locations = []
            return spec
        if isinstance(sub, str) and os.path.isfile(os.path.join(sub, "__init__.py")):
            return importlib.util.spec_from_file_location(fullname, os.path.join(sub, "__init__.py"))
        for key, value in node.items():
            for suffix in importlib.machinery.all_suffixes():
                if key == last + suffix:
                    return importlib.util.spec_from_file_location(fullname, value)
        return None


sys.meta_path.insert(0, MesonpyMetaFinder({name!r}, {tops!r}, {build!r}, ["ninja"], False))
'''


def meson(sp: Path, name: str, tops: set[str], build: Path) -> None:
    """meson-python: <name>-editable.pth + _<name>_editable_loader.py; the map is the build's install plan."""
    module = f"_{name}_editable_loader"
    (sp / f"{module}.py").write_text(MESON.format(name=name, tops=tops, build=str(build)), encoding="utf-8")
    dist(sp, name, f"{name}-editable.pth", [f"import {module}"])


def meson_plan(build: Path, plan: dict[str, dict[str, dict[str, str]]]) -> None:
    files(build, {"meson-info/intro-install_plan.json": json.dumps(plan)})


# ---- what Python imports --------------------------------------------------------------------------

PROBE = r"""
import importlib.util, json, sys
sp, src, names = sys.argv[1], sys.argv[2], json.loads(sys.argv[3])
if src:
    sys.path.insert(0, src)
before = set(sys.modules)
import site
site.addsitedir(sp)
mods = {}
for name in names:
    try:
        spec = importlib.util.find_spec(name)
    except Exception:
        spec = None
    if spec is None:
        mods[name] = None
    else:
        origin = spec.origin if spec.has_location else None
        locations = spec.submodule_search_locations
        mods[name] = [origin, None if locations is None else list(locations)]
print(json.dumps({"mods": mods, "path": sys.path, "hooks": len(sys.path_hooks),
                  "new": sorted(set(sys.modules) - before)}))
"""

Origin = list[str | list[str] | None] | None


@dataclass
class Probe:
    mods: dict[str, Origin]
    path: list[str]
    new_modules: list[str]
    stderr: str


def env(**extra: str) -> dict[str, str]:
    out = {k: v for k, v in os.environ.items() if not k.startswith(("PEP660_STATIC_DEBUG", "PEP660_STATIC_DISABLE"))}
    out.update(extra)
    return out


def probe(sp: Path, names: list[str], startup: bool = True, debug: bool = True, **extra: str) -> Probe:
    """What Python imports for `names` after processing `sp` like a site-packages folder (site.addsitedir,
    the start-up path of a non-venv Python). `startup`: with pep660-static's start-up line."""
    pth = sp / "00_pep660_static.pth"
    if startup:
        shutil.copy(SRC / "00_pep660_static.pth", pth)
    elif pth.exists():
        pth.unlink()
    e = env(PEP660_STATIC_DEBUG="1", **extra) if debug else env(**extra)
    cmd = [sys.executable, "-B", "-I", "-S", "-c", PROBE, str(sp), str(SRC) if startup else "", json.dumps(names)]
    run = subprocess.run(cmd, capture_output=True, text=True, env=e, check=True)
    data = json.loads(run.stdout)
    return Probe(data["mods"], data["path"], data["new"], run.stderr)


# ---- what static tools see ------------------------------------------------------------------------

TOOL_SUFFIXES = (".pyi", ".py", *EXTENSION_SUFFIXES)


def _exact(folder: str, name: str) -> bool:
    """Some entry of `folder` starts with `name` in this exact case (a package, module or stub)."""
    try:
        return any(n == name or n.startswith(name + ".") for n in os.listdir(folder))
    except OSError:
        return False


def _locate(paths: list[str], parts: list[str]) -> tuple[str | None, list[str]] | None:
    """(file or None for a namespace, folders) of a dotted name: first regular package or module wins."""
    search: list[str] = paths
    found: tuple[str | None, list[str]] | None = None
    for part in parts:
        portions: list[str] = []
        found = None
        for entry in search:
            base = os.path.join(entry, part)
            if not _exact(entry, part):  # Python and type checkers match names with their case
                continue
            init = next((base + "/__init__" + s for s in TOOL_SUFFIXES if os.path.isfile(base + "/__init__" + s)), None)
            if os.path.isdir(base) and init:
                found = (init, [base])
                break
            module = next((base + s for s in TOOL_SUFFIXES if os.path.isfile(base + s)), None)
            if module:
                found = (module, [])
                break
            if os.path.isdir(base):
                portions.append(base)
        if found is None:
            if not portions:
                return None
            found = (None, portions)
        search = found[1]
    return found


def tool_find(paths: list[str], name: str) -> tuple[str | None, list[str]] | None:
    """PEP 561 order: a `<top>-stubs` package first; if partial, missing modules come from the real one."""
    top, *rest = name.split(".")
    stubs = next((os.path.join(e, top + "-stubs") for e in paths if os.path.isdir(os.path.join(e, top + "-stubs"))), None)
    if stubs:
        found = _locate(paths, [top + "-stubs", *rest])
        if found is not None:
            return found
        typed = os.path.join(stubs, "py.typed")
        if not (os.path.isfile(typed) and "partial" in Path(typed).read_text()):
            return None
    return _locate(paths, name.split("."))


def ty_paths(sp: Path) -> list[str]:
    """ty's search path: site-packages, then the folder lines of its .pth files (import lines ignored)."""
    out = [str(sp)]
    for pth in sorted(p for p in os.listdir(sp) if p.endswith(".pth")):
        for line in (sp / pth).read_text(encoding="utf-8").splitlines():
            if line.strip() and not line.startswith(("#", "import ", "import\t")):
                folder = os.path.abspath(os.path.join(sp, line.rstrip()))
                if os.path.isdir(folder) and folder not in out:
                    out.append(folder)
    return out


def same(python: Origin, tool: tuple[str | None, list[str]] | None) -> bool:
    if python is None and tool is not None and tool[0] and tool[0].endswith(".pyi") and "_pep660_static" in tool[0]:
        return os.path.getsize(tool[0]) == 0  # an empty stub for a module Python cannot reach: nothing useful
    if python is None or tool is None:
        return python is None and tool is None
    origin = python[0]
    if origin is None or tool[0] is None:
        return origin is None and tool[0] is None  # both namespace packages
    assert isinstance(origin, str)
    return os.path.samefile(origin, tool[0])


def snapshot(root: Path, *skip: Path) -> dict[str, int]:
    out = {}
    for folder, dirs, names in os.walk(root):
        if Path(folder) in skip:
            dirs.clear()
            continue
        for n in dirs + names:
            if Path(folder, n) not in skip:
                out[os.path.join(folder, n)] = os.lstat(os.path.join(folder, n)).st_mtime_ns
    return out


def check(tmp: Path, names: list[str], stderr_ok: bool = False, broken: bool = True) -> dict[str, str]:
    """The core assertion of every case: Python's imports are unchanged with pep660-static, nothing is
    written outside site-packages, and both tool views resolve each name to what Python imports.
    `broken`: without pep660-static, a tool view gets one of the names wrong (the problem the case shows);
    False for cases tools already get right on their own, which pep660-static must leave right.
    Returns the main overlay's top-level entries (name -> "link" or "folder")."""
    sp = tmp / "sp"
    before = snapshot(tmp, sp, tmp / "cache")
    baseline = probe(sp, names, startup=False)
    alone = [(view, name) for view in (baseline.path, ty_paths(sp)) for name in names
             if not same(baseline.mods[name], tool_find(view, name))]
    assert bool(alone) is broken, ("without pep660-static, tools get these wrong:", alone)
    # second way first, before the first way writes into site-packages: built into a cache folder,
    # given to tools before site-packages (ty --extra-search-path, PYTHONPATH)
    site_before = snapshot(sp)
    build.refresh(str(sp), home=str(tmp / "cache"))
    assert snapshot(sp) == site_before, "second way wrote into site-packages"
    extra = [str(p) for v in ("before", "main") if (p := tmp / "cache/_pep660_static" / v).is_dir()]
    extra += real_folders(tmp / "cache")
    for view in (extra + baseline.path, extra + ty_paths(sp)):
        for name in names:
            assert same(baseline.mods[name], tool_find(view, name)), ("outside", name, view)
    first = probe(sp, names)  # builds the overlay at start-up
    steady = probe(sp, names)  # now also with 01_pep660_static.pth
    assert first.mods == baseline.mods and steady.mods == baseline.mods
    if not stderr_ok:
        assert baseline.stderr == first.stderr == steady.stderr == ""
    assert first.stderr == steady.stderr == baseline.stderr
    assert snapshot(tmp, sp, tmp / "cache") == before, "wrote outside site-packages"
    assert len(steady.path) == len(set(steady.path)), "duplicate sys.path entries"
    for view in (steady.path, ty_paths(sp)):  # pyright/mypy (sys.path), ty (.pth folder lines)
        for name in names:
            assert same(baseline.mods[name], tool_find(view, name)), (name, baseline.mods[name], tool_find(view, name), view)
    return overlay(sp)


def real_folders(home: Path) -> list[str]:
    """The real folders given to tools as they are (build.FOLDERS of the current generation)."""
    try:
        return (home / "_pep660_static" / build.FOLDERS).read_text(encoding="utf-8").splitlines()
    except OSError:
        return []


def overlay(sp: Path, view: str = "main") -> dict[str, str]:
    """Top-level names tools get from pep660-static: "link" or "folder" in the overlay, "real" for a name its
    real folder shows (main view only)."""
    folder = sp / "_pep660_static" / view
    out: dict[str, str] = {}
    if folder.is_dir():
        out = {p.name: "link" if _is_link(p) or not p.is_dir() else "folder" for p in folder.iterdir()}
    if view == "main":
        for real in real_folders(sp):
            out |= {n: "real" for n in os.listdir(real) if n != "__pycache__" and not n.startswith(".")}
    return out


def _is_link(path: Path) -> bool:
    """A symbolic link, or a junction (the Windows fallback when symbolic links are refused)."""
    return path.is_symlink() or getattr(os.lstat(path), "st_reparse_tag", 0) == links.MOUNT_POINT


def venv_python(venv: Path) -> Path:
    """The interpreter of a venv on this system (bin/python3, or Scripts/python.exe on Windows)."""
    return Path(outside.interpreter(str(venv)))


def venv_site(venv: Path) -> Path:
    """The site-packages folder of a venv on this system."""
    return next(p for p in [venv / "Lib" / "site-packages", *venv.glob("lib/*/site-packages")] if p.is_dir())
