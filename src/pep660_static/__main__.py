"""pep660-static: make editable installs visible to static tools.

In the environment:  python -m pep660_static [status|refresh|clean] [--site DIR]
From outside it:     pep660-static path [--python X] [--for ruff]
                     pep660-static run [--python X] -- <tool> <args>
"""

import argparse
import os
import shutil
import sys
import sysconfig

from . import build, discover, outside
from ._startup import ROOT, stale


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="pep660-static", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)  # fmt: skip
    parser.add_argument("command", nargs="?", default="status", choices=["status", "refresh", "clean", "path", "run"])
    parser.add_argument("--site", default=sysconfig.get_path("purelib"), help="site-packages folder")
    parser.add_argument("--python", help="target interpreter or venv (path, run)")
    parser.add_argument("--for", dest="tool", choices=["ruff"], help="path: print ruff's --config value instead")
    argv = sys.argv[1:] if argv is None else argv
    at = argv.index("--") if "--" in argv else len(argv)
    args, tool = parser.parse_args(argv[:at]), argv[at + 1 :]
    if args.command == "path" and args.tool == "ruff":  # ruff check --config "$(pep660-static path --for ruff)"
        print(outside.ruff_config([shutil.which("ruff") or "ruff", "check"], outside.find_python(args.python)))
        return 0
    if args.command == "path":
        print("\n".join(outside.folders(outside.find_python(args.python))))
        return 0
    if args.command == "run":
        if not tool:
            parser.error("run needs a tool: pep660-static run [--python X] -- <tool> <args>")
        return outside.run(tool, outside.find_python(args.python))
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
    problems = discover.scan(site).problems
    for problem in problems:
        print(f"problem: {problem}")
    return 2 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
