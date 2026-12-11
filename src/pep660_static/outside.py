"""Second way: installed anywhere, pointed at a project's environment. Builds the same overlay into a
per-user cache, writing nothing into the project or the environment, and hands it to the tools."""

import fnmatch
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from typing import Any

from . import build, discover, links
from ._startup import ROOT, above

WAIT = 120.0  # seconds to wait for another process rebuilding the same overlay (it takes about a second)


class Busy(Exception):
    """Another process is still rebuilding the overlay: no answer to give yet."""

# Run with -S -E -s: none of the target's start-up code runs. Without `site`, a venv's prefix is not
# set: find its pyvenv.cfg as site.venv() would and ask sysconfig for that prefix's folders.
# Python 3.8 syntax: the target may be older than pep660-static's own Python. Before 3.10 there is no
# sys.stdlib_module_names: the names are read from the target's standard library folders.
INFO = """
import importlib.machinery, json, os, sys, sysconfig
exe = os.path.dirname(os.path.abspath(sys.executable))
venv = [d for d in (exe, os.path.dirname(exe)) if os.path.isfile(os.path.join(d, "pyvenv.cfg"))]
prefix = {"base": venv[0], "platbase": venv[0]} if venv else {}
sitedirs = [sysconfig.get_path(k, vars=prefix) for k in ("purelib", "platlib")]
stdlib = set(getattr(sys, "stdlib_module_names", ()))
if not stdlib:
    lib = sysconfig.get_path("stdlib")
    for folder in (lib, sysconfig.get_path("platstdlib"), os.path.join(lib, "lib-dynload"),
                   os.path.join(sys.base_prefix, "DLLs")):
        for name in os.listdir(folder) if os.path.isdir(folder) else ():
            top = name.split(".")[0]
            if top.isidentifier() and top not in ("site-packages", "dist-packages", "__pycache__"):
                stdlib.add(top)
print(json.dumps({"sitedirs": list(dict.fromkeys(sitedirs)), "suffixes": importlib.machinery.all_suffixes(),
                  "prefix": venv[0] if venv else sys.prefix,
                  "stdlib": sorted(stdlib | set(sys.builtin_module_names))}))
"""


class NoEnvironment(Exception):
    """No usable Python environment: none found, or the one named or found does not run."""


def interpreter(path: str) -> str:
    """An interpreter, or the one inside a venv folder."""
    if os.path.isdir(path):
        for rel in ("bin/python3", "bin/python", "Scripts/python.exe"):
            if os.path.isfile(found := os.path.join(path, *rel.split("/"))):
                return found
        raise NoEnvironment(f"no Python interpreter in {path}")
    return path


def find_python(explicit: str | None = None) -> str:
    """As the tools do: --python, else VIRTUAL_ENV, else .venv here or in a parent, else python3/python."""
    if explicit:
        return interpreter(explicit)
    if venv := os.environ.get("VIRTUAL_ENV"):
        return interpreter(venv)
    folder = os.getcwd()
    while True:
        if os.path.isdir(venv := os.path.join(folder, ".venv")):
            return interpreter(venv)
        if (parent := os.path.dirname(folder)) == folder:
            break
        folder = parent
    names = ("python", "python3") if sys.platform == "win32" else ("python3", "python")  # python3: a stub on Windows
    if found := shutil.which(names[0]) or shutil.which(names[1]):
        return found
    raise NoEnvironment("no Python environment found; pass --python")


def cache_root() -> str:
    if override := os.environ.get("PEP660_STATIC_CACHE"):
        return override
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~/AppData/Local")
    elif sys.platform == "darwin":
        base = os.path.expanduser("~/Library/Caches")
    else:
        base = os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache")
    return os.path.join(base, "pep660-static")


def _stamp(python: str) -> list[object]:
    """What changes when the interpreter's answers may: the interpreter (the venv's link or copy, and the file
    it leads to), its venv's pyvenv.cfg, and the question asked."""
    exe = os.path.dirname(os.path.abspath(python))
    out: list[object] = [hashlib.sha256(INFO.encode()).hexdigest()]
    for path, follow in ((python, False), (python, True), (os.path.join(exe, "pyvenv.cfg"), True),
                         (os.path.join(os.path.dirname(exe), "pyvenv.cfg"), True)):
        try:
            st = os.stat(path, follow_symlinks=follow)
            out.append([os.path.realpath(path) if follow else os.path.abspath(path), st.st_mtime_ns, st.st_size])
        except OSError:
            out.append(None)
    return out


def _info(python: str) -> dict[str, Any]:
    """The interpreter's answers (its site-packages folders, module file endings, prefix, standard library
    names), asked once by running it and kept in the cache until the interpreter or its venv changes."""
    saved = os.path.join(cache_root(), "interpreters", hashlib.sha256(os.path.abspath(python).encode()).hexdigest()[:16])
    stamp = _stamp(python)
    try:
        with open(saved, encoding="utf-8") as f:
            kept = json.load(f)
        if kept["stamp"] == stamp:
            info: dict[str, Any] = kept["info"]
            return info
    except (OSError, ValueError, KeyError, TypeError):
        pass
    cmd = [python, "-S", "-E", "-s", "-c", INFO]
    try:
        info = json.loads(subprocess.run(cmd, capture_output=True, text=True, check=True).stdout)
    except (OSError, ValueError, subprocess.CalledProcessError) as e:
        raise NoEnvironment(f"{python} does not run: {e}") from None
    try:
        os.makedirs(os.path.dirname(saved), exist_ok=True)
        links.write(saved, json.dumps({"stamp": stamp, "info": info}))
    except OSError:
        pass  # no cache: asked again next time
    return info


def folders(python: str, opened: str | None = None) -> list[str]:
    """Refresh if needed; the folders to give tools, in search order (they go before site-packages): the overlay,
    then the real folders shown as they are. Only folders holding something: none when the environment has no
    editable install to add. `opened`: the folder pyright is run from, which may get some real folders before
    the overlay (see _startup.above)."""
    info = _info(python)
    out = []
    for sitedir in info["sitedirs"]:
        if not os.path.isdir(sitedir):
            continue
        # always our own copy, also when pep660-static is installed in the environment: that copy is kept up
        # to date only by the environment's Python starting, and may be another version of pep660-static
        home = os.path.join(cache_root(), hashlib.sha256(sitedir.encode()).hexdigest()[:16])
        done = build.refresh(sitedir, home=home, suffixes=tuple(info["suffixes"]), stdlib=frozenset(info["stdlib"]),
                             wait=WAIT)
        if not done:
            raise Busy(f"another process is still rebuilding the overlay of {sitedir} after {WAIT:.0f} s")
        views = [p for view in ("before", "main")
                 if os.path.isdir(p := os.path.join(home, ROOT, view)) and os.listdir(p)]
        shown = above(os.path.join(home, ROOT), opened) if opened is not None else []
        at = len(views) - views[-1:].count(os.path.join(home, ROOT, "main"))  # as inside: right before main
        out += [p for p in [*views[:at], *shown, *views[at:]] if p not in out]
        try:
            with open(os.path.join(home, ROOT, build.FOLDERS), encoding="utf-8") as f:
                out += [p for p in f.read().splitlines() if p not in out]
        except OSError:
            pass
    return out


def _inside(path: str, root: str) -> bool:
    try:
        return os.path.commonpath([os.path.realpath(path), root]) == root
    except ValueError:  # another drive
        return False


def _leaves(tree: discover.Tree) -> list[str]:
    if isinstance(tree, dict):
        return [p for t in tree.values() for p in _leaves(t)]
    return [tree] if isinstance(tree, str) else []


def own_names(python: str, root: str, info: dict[str, Any] | None = None) -> set[str]:
    """Top-level import names that editable installs serve from inside the folder `root`: the project's own
    code. Editable installs of code elsewhere (a dependency being worked on) are someone else's."""
    info, root = info or _info(python), os.path.realpath(root)
    suffixes, names, prefix = tuple(info["suffixes"]), set(), os.path.realpath(info["prefix"])

    def own(path: str) -> bool:  # in the project, not in its environment (a .venv folder inside it)
        return _inside(path, root) and not _inside(path, prefix)

    for sitedir in info["sitedirs"]:
        if not os.path.isdir(sitedir):
            continue
        scan = discover.scan(sitedir, suffixes, frozenset(info["stdlib"]))
        for folder in scan.folders:
            if own(folder) and os.path.isdir(folder):
                names |= {n for f in os.listdir(folder) if (n := discover.module_name(f, os.path.join(folder, f), suffixes))}
        for finder in scan.finders:
            trees: dict[str, list[discover.Tree]] = {n: [t] for n, t in finder.modules.items()}
            for extra in (finder.paths, finder.namespaces):
                for n, ts in extra.items():
                    trees.setdefault(n, []).extend(ts)
            names |= {n.split(".")[0] for n, ts in trees.items() if any(own(p) for t in ts for p in _leaves(t))}
    return {n for n in names if not n.endswith("-stubs") and n not in info["stdlib"]}


KNOWN = re.compile(r"^\t(.+?) => Known\((\w+)\),?$")


def find_ruff(python: str) -> str:
    """The ruff of the target environment (the one `uv run ruff` runs), else the first on PATH."""
    own = os.path.join(os.path.dirname(python), "ruff.exe" if sys.platform == "win32" else "ruff")
    return own if os.path.isfile(own) else shutil.which("ruff") or "ruff"


class NoRuffSettings(Exception):
    """ruff did not run, failed, or printed settings without the lines read here."""


def ruff_settings(argv: list[str]) -> tuple[str, list[str], list[str]]:
    """What ruff resolves for this command line: its project root (the folder of its configuration file, else
    the working folder), the project's first-party patterns, and every pattern given a section."""
    root, first, known, seen = os.getcwd(), list[str](), list[str](), False
    try:
        done = subprocess.run([*argv, "--show-settings"], capture_output=True, text=True, check=False)
    except OSError as e:
        raise NoRuffSettings(f"{argv[0]} does not run: {e}") from None
    for line in done.stdout.splitlines():
        if line.startswith("Settings path: "):
            root = os.path.dirname(json.loads(line.removeprefix("Settings path: ")))
        elif line.startswith("linter.isort.known_modules = "):
            seen = True
        elif m := KNOWN.match(line):
            known.append(m.group(1))
            if m.group(2) == "FirstParty":
                first.append(m.group(1))
    if done.returncode or not seen:
        raise NoRuffSettings(f"{argv[0]} --show-settings did not give its isort settings (exit {done.returncode})")
    return root, first, known


def ruff_config(argv: list[str], python: str) -> str | None:
    """ruff never reads the environment: its setting that makes the project's editable packages first-party,
    added to the project's own (names the project already gives a section keep it). None when there is no
    name to add: the project's setting stays as it is."""
    info = _info(python)  # the environment first: a broken one is told apart from a ruff that fails
    root, first, known = ruff_settings(argv)
    ours = sorted(n for n in own_names(python, root, info) if not any(fnmatch.fnmatchcase(n, k) for k in known))
    return f"lint.isort.known-first-party = {json.dumps(first + ours)}" if ours else None


def command(argv: list[str], python: str) -> tuple[list[str], dict[str, str]]:
    """The tool's command line and environment, with the folders added the way that tool accepts."""
    env = dict(os.environ)
    tool = os.path.basename(argv[0]).lower().removesuffix(".exe")
    if tool == "ruff":  # ruff check: given the answer, as it never reads the environment
        try:
            config = ruff_config(argv, python) if argv[1:2] == ["check"] else None
        except NoRuffSettings:  # ruff itself fails on this command line: let it say why
            config = None
        if config is None:
            return argv, env
        # first: of two overrides of one setting, ruff keeps the first (and any override beats a config file)
        return [*argv[:2], "--config", config, *argv[2:]], env
    dirs = folders(python, os.getcwd() if tool in ("pyright", "basedpyright") else None)
    if tool == "ty":  # ty check --extra-search-path F ... --python P
        extra = [a for d in dirs for a in ("--extra-search-path", d)]
        extra += [] if "--python" in argv else ["--python", python]
        at = 2 if len(argv) > 1 and not argv[1].startswith("-") else 1
        return [*argv[:at], *extra, *argv[at:]], env
    # pyright, basedpyright, mypy: they run the interpreter to read sys.path, which honours PYTHONPATH;
    # that run must not write bytecode of the environment's start-up hooks into it
    env["PYTHONPATH"] = os.pathsep.join([*dirs, *filter(None, [env.get("PYTHONPATH")])])
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    flag = {"pyright": "--pythonpath", "basedpyright": "--pythonpath", "mypy": "--python-executable"}.get(tool)
    if flag and flag not in argv:
        argv = [*argv, flag, python]
    return argv, env


def run(argv: list[str], python: str | None) -> int:
    """Run the tool with the folders added; as it is when there is no environment (python None)."""
    cmd, env = command(argv, python) if python else (argv, dict(os.environ))
    try:
        return subprocess.run(cmd, env=env, check=False).returncode
    except OSError as e:
        print(f"pep660-static: cannot run {argv[0]}: {e}", file=sys.stderr)
        return 127
