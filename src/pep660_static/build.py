"""Rebuild the overlay of one site-packages folder: under a lock, in a new generation folder,
switched in one step, then the .pth lines for ty and the freshness state."""

import os
import time

from . import discover, links, resolve
from ._startup import DATA, ROOT, STATE, mtime, stale
from .discover import Tree

PTH = "01_pep660_static.pth"
FOLDERS = "folders"  # in a generation: the real folders given to tools as they are, one per line


def pth(main: str, folders: list[str], guard: str) -> str:
    """01_pep660_static.pth: folder lines for ty, which reads them without running anything. Python reads them
    too: the import line after them takes back each real folder that was not already on sys.path (the start-up
    adds it in a spelling Python is kept away from), then drops duplicates, and the overlay itself if
    pep660-static was removed (nothing would hide it from Python any more)."""
    lines = [main]
    fix = ["sys.path[:] = list(dict.fromkeys(sys.path))"]
    if folders:
        had = ", ".join(f"{f!r} in sys.path" for f in folders)
        lines.append(f"import site, sys; site._pep660_static_had = [{had}]")
        lines += folders
        fix = [f"h = getattr(site, '_pep660_static_had', None) or {[False] * len(folders)!r}"]
        fix += [f"h[{i}] or {f!r} not in sys.path or sys.path.remove({f!r})" for i, f in enumerate(folders)]
        fix += ["sys.path[:] = list(dict.fromkeys(sys.path))"]
    fix.append(f"os.path.exists({guard!r}) or {main!r} not in sys.path or sys.path.remove({main!r})")
    return "\n".join([*lines, "import os, site, sys; " + "; ".join(fix)]) + "\n"


def _write(tree: Tree, dest: str, watched: set[str]) -> None:
    if isinstance(tree, bytes):
        with open(dest, "wb") as f:
            f.write(tree)
    elif isinstance(tree, str):
        if links.link(tree, dest):
            watched.add(tree)  # a hard link or copy: an editor replacing the original needs a rebuild
    else:
        os.mkdir(dest)
        for name, sub in tree.items():
            _write(sub, os.path.join(dest, name), watched)


def refresh(sitedir: str, force: bool = False, home: str | None = None,
            suffixes: tuple[str, ...] = discover.SUFFIXES, stdlib: frozenset[str] = discover.STDLIB,
            wait: float = 0.0) -> bool:  # fmt: skip
    """Rebuild the overlay of `sitedir` if stale (or `force`), in `home` (default: `sitedir` itself; else a
    cache folder, and no .pth file). False when another process is still rebuilding after `wait` seconds: keep
    the previous result. With a wait, a rebuild by another process that ends in time is used as it is."""
    sitedir = os.path.abspath(sitedir)
    home = os.path.abspath(home or sitedir)
    data = os.path.join(home, DATA)
    os.makedirs(data, exist_ok=True)
    with links.lock(os.path.join(data, "lock"), wait) as locked:
        if not locked:
            return False
        if not force and not stale(home):
            return True  # another process just rebuilt
        scan = discover.scan(sitedir, suffixes, stdlib)
        overlay = resolve.plan(scan)
        generation = os.path.join(data, f"gen-{time.time_ns()}-{os.getpid()}")
        os.mkdir(generation)
        _write(overlay.main, os.path.join(generation, "main"), scan.watched)
        links.write(os.path.join(generation, FOLDERS), "".join(f + "\n" for f in overlay.folders))
        if overlay.before:
            _write(overlay.before, os.path.join(generation, "before"), scan.watched)
        root = os.path.join(home, ROOT)
        links.switch(generation, root)
        main = os.path.join(root, "main")
        guard = os.path.join(sitedir, "00_pep660_static.pth")
        if home == sitedir:  # once the folders exist
            links.write(os.path.join(sitedir, PTH), pth(main, overlay.folders, guard))
        for name in os.listdir(data):
            if name.startswith("gen-") and os.path.join(data, name) != generation:
                links.remove(os.path.join(data, name))
        times = "".join(f"{mtime(p)} {p}\n" for p in sorted(scan.watched))  # read after our own writes
        links.write(os.path.join(home, STATE), times)
    return True


def clean(sitedir: str) -> None:
    """Remove everything generated (pip removes only what the wheel installed)."""
    os.environ["PEP660_STATIC_DISABLE"] = "1"  # the exit hook of this process must not build it again
    for name in (PTH, ROOT, DATA):
        path = os.path.join(sitedir, name)
        if os.path.lexists(path):
            links.remove(path)
