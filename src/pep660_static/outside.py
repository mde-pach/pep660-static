"""Second way: installed anywhere, pointed at a project's environment. Builds the same overlay into a
per-user cache, writing nothing into the project or the environment, and hands it to the tools."""

import hashlib
import json
import os
import shutil
import subprocess
import sys

from . import build
from ._startup import ROOT, stale

# Run with -S -E -s: none of the target's start-up code runs. Without `site`, a venv's prefix is not
# set: find its pyvenv.cfg as site.venv() would and ask sysconfig for that prefix's folders.
INFO = """
import importlib.machinery, json, os, sys, sysconfig
exe = os.path.dirname(os.path.abspath(sys.executable))
venv = [d for d in (exe, os.path.dirname(exe)) if os.path.isfile(os.path.join(d, "pyvenv.cfg"))]
prefix = {"base": venv[0], "platbase": venv[0]} if venv else {}
sitedirs = [sysconfig.get_path(k, vars=prefix) for k in ("purelib", "platlib")]
print(json.dumps({"sitedirs": list(dict.fromkeys(sitedirs)), "suffixes": importlib.machinery.all_suffixes(),
                  "stdlib": sorted(set(sys.stdlib_module_names) | set(sys.builtin_module_names))}))
"""


def interpreter(path: str) -> str:
    """An interpreter, or the one inside a venv folder."""
    if os.path.isdir(path):
        for rel in ("bin/python3", "bin/python", "Scripts/python.exe"):
            if os.path.isfile(found := os.path.join(path, rel)):
                return found
        raise SystemExit(f"pep660-static: no Python interpreter in {path}")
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
    raise SystemExit("pep660-static: no Python environment found; pass --python")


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


def folders(python: str) -> list[str]:
    """Refresh if needed; the folders to give tools, in search order (they go before site-packages)."""
    cmd = [python, "-S", "-E", "-s", "-c", INFO]
    info = json.loads(subprocess.run(cmd, capture_output=True, text=True, check=True).stdout)
    out = []
    for sitedir in info["sitedirs"]:
        if not os.path.isdir(sitedir):
            continue
        if os.path.isfile(os.path.join(sitedir, "00_pep660_static.pth")):
            home = sitedir  # installed the first way: its own start-up keeps that result fresh
            if stale(sitedir):  # no Python start since the last change: start it once, as the first way expects
                subprocess.run([python, "-c", ""], capture_output=True, check=False)
        else:
            home = os.path.join(cache_root(), hashlib.sha256(sitedir.encode()).hexdigest()[:16])
            build.refresh(sitedir, home=home, suffixes=tuple(info["suffixes"]), stdlib=frozenset(info["stdlib"]))
        out += [p for view in ("before", "main") if os.path.isdir(p := os.path.join(home, ROOT, view))]
    return out


def command(argv: list[str], python: str) -> tuple[list[str], dict[str, str]]:
    """The tool's command line and environment, with the folders added the way that tool accepts."""
    dirs, env = folders(python), dict(os.environ)
    tool = os.path.basename(argv[0]).lower().removesuffix(".exe")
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


def run(argv: list[str], python: str) -> int:
    cmd, env = command(argv, python)
    return subprocess.run(cmd, env=env).returncode
