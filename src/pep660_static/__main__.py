"""pep660-static: make editable installs visible to static tools.

In the environment:  python -m pep660_static [status|refresh|clean] [--site DIR]
From outside it:     pep660-static path [--python X] [--for ruff [-- <ruff check command>]]
                     pep660-static run [--python X] -- <tool> <args>

path prints what to add, made for "$(pep660-static path)" in scripts, hooks and CI:
  path             one folder per line, to put before site-packages; nothing when no editable
                   install adds anything
  path --for ruff  a value for ruff check --config; nothing when no name is to be added (ruff
                   accepts --config "" and changes nothing). The value keeps the project's own list,
                   as the ruff command given after -- resolves it (default: ruff check, with the
                   environment's ruff, else the first on PATH): give the options your run will have.
Nothing is printed, exit 0, when no environment is found (or, with --for ruff, when ruff's
settings cannot be read): the tool then runs as it would without pep660-static. A note says
why on stderr. Exit 1 when --python or the ruff command given does not work, or when
another process is still rebuilding the same overlay after two minutes (path and run wait
for it: an answer read before it ends would be wrong).
run does the same: with no environment found, the tool runs unchanged.
"""

import argparse
import os
import sys
import sysconfig

from . import build, discover, outside
from ._startup import ABOVE, ROOT, stale


def _outside(args: argparse.Namespace, tool: list[str]) -> int:
    try:
        python = outside.find_python(args.python)
        if args.command == "run":
            return outside.run(tool, python)
        if args.tool == "ruff":
            config = outside.ruff_config(tool or [outside.find_ruff(python), "check"], python)
            lines = [config] if config else []
        else:
            lines = outside.folders(python)
    except outside.Busy as e:
        print(f"pep660-static: {e}", file=sys.stderr)
        return 1
    except (outside.NoEnvironment, outside.NoRuffSettings) as e:
        named = args.python if isinstance(e, outside.NoEnvironment) else tool
        print(f"pep660-static: {e}", file=sys.stderr)
        if named:
            return 1
        return outside.run(tool, None) if args.command == "run" else 0
    if lines:
        print("\n".join(lines))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="pep660-static", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", nargs="?", default="status", choices=["status", "refresh", "clean", "path", "run"])
    parser.add_argument("--site", default=sysconfig.get_path("purelib"), help="site-packages folder")
    parser.add_argument("--python", help="target interpreter or venv (path, run)")
    parser.add_argument("--for", dest="tool", choices=["ruff"], help="path: print ruff's --config value instead")
    argv = sys.argv[1:] if argv is None else argv
    at = argv.index("--") if "--" in argv else len(argv)
    args, tool = parser.parse_args(argv[:at]), argv[at + 1 :]
    if args.command == "path" and tool and (args.tool != "ruff" or tool[1:2] != ["check"]):
        parser.error("path takes a command only with --for ruff: path --for ruff -- ruff check <options>")
    if args.command == "run" and not tool:
        parser.error("run needs a tool: pep660-static run [--python X] -- <tool> <args>")
    if args.command in ("path", "run"):
        return _outside(args, tool)
    site = os.path.abspath(args.site)
    if args.command == "clean":
        build.clean(site)
        print(f"removed generated files from {site}")
        return 0
    if args.command == "refresh" and not build.refresh(site, force=True):
        print("another process is rebuilding; try again")
        return 1
    print(f"site-packages: {site}\nstate: {'stale' if stale(site) else 'fresh'}")
    for view in ("before", "main"):
        folder = os.path.join(site, ROOT, view)
        if os.path.isdir(folder):
            print(f"{view}: {', '.join(sorted(os.listdir(folder))) or '(empty)'}")
    try:
        with open(os.path.join(site, ROOT, build.FOLDERS), encoding="utf-8") as f:
            for folder in f.read().splitlines():
                print(f"folder: {folder}")
    except OSError:
        pass
    try:
        with open(os.path.join(site, ROOT, ABOVE), encoding="utf-8") as f:
            for line in f.read().splitlines():
                print(f"folder for an editor opened above it: {line.rpartition(chr(9))[0]}")
    except OSError:
        pass
    problems = discover.scan(site).problems
    for problem in problems:
        print(f"problem: {problem}")
    return 2 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
