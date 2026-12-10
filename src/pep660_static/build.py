"""Rebuild the overlay of one site-packages folder: under a lock, in a new generation folder,
switched in one step, then the .pth line for ty and the freshness state."""

import os
import time

from . import discover, links, resolve
from ._startup import DATA, ROOT, STATE, mtime, stale
from .discover import Tree

PTH = "01_pep660_static.pth"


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
        if overlay.before:
            _write(overlay.before, os.path.join(generation, "before"), scan.watched)
        root = os.path.join(home, ROOT)
        links.switch(generation, root)
        main = os.path.join(root, "main")
        guard = os.path.join(sitedir, "00_pep660_static.pth")
        if home == sitedir:  # the folder line for ty, once the folder exists; then drop duplicates, and
            # the overlay itself if pep660-static was removed (nothing would hide it from Python any more)
            links.write(
                os.path.join(sitedir, PTH),
                f"{main}\nimport os, sys; sys.path[:] = list(dict.fromkeys(sys.path)); "
                f"os.path.exists({guard!r}) or {main!r} not in sys.path or sys.path.remove({main!r})\n",
            )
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
