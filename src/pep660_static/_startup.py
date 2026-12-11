"""Runs at every Python start: check freshness, rebuild if stale, expose the overlay, hide it from Python.

Imports nothing beyond os and sys (plus the built-in atexit) unless a rebuild is needed.
"""

import os
import sys

TYPE_CHECKING = False
if TYPE_CHECKING:
    from importlib.machinery import ModuleSpec
    from types import ModuleType

ROOT = "_pep660_static"  # link to the current generation; holds the views "main" and "before"
DATA = "_pep660_static.d"  # state file, lock, generations
STATE = os.path.join(DATA, "state")

_seen: list[str] = []  # site-packages folders already handled in this process
_roots: list[str] = []  # overlay roots hidden from Python
# real folders given to tools as they are, spelled with a final separator: Python keeps one finder per sys.path
# string, so this spelling is hidden while the same folder stays importable wherever it is on sys.path for
# its own reasons (a script's folder, PYTHONPATH, pytest's rootdir), even when added later
_shown: set[str] = set()


def mtime(path: str) -> int:
    try:
        return os.stat(path).st_mtime_ns
    except OSError:
        return -1


def stale(sitedir: str) -> bool:
    """True unless every path recorded in the state file still has its recorded modification time."""
    try:
        with open(os.path.join(sitedir, STATE), encoding="utf-8") as f:
            lines = f.read().splitlines()
    except OSError:
        return True
    for line in lines:
        recorded, _, path = line.partition(" ")
        if mtime(path) != int(recorded):
            return True
    return not lines


class _Hidden:
    """Path-entry finder for the overlay folders: finds nothing, so Python never imports from them."""

    def find_spec(self, fullname: str, target: "ModuleType | None" = None) -> "ModuleSpec | None":
        return None

    def invalidate_caches(self) -> None:
        pass


_HIDDEN = _Hidden()


def _hook(path: str) -> _Hidden:
    if path in _shown:
        return _HIDDEN
    for root in _roots:
        if path == root or path.startswith(root + os.sep):
            return _HIDDEN
    raise ImportError(path)


def _report() -> None:
    if os.environ.get("PEP660_STATIC_DEBUG") == "1":
        import traceback

        traceback.print_exc()


def _refresh(sitedir: str) -> None:
    try:
        if os.environ.get("PEP660_STATIC_DISABLE") != "1" and stale(sitedir):
            from pep660_static import build

            build.refresh(sitedir)
    except Exception:
        _report()


def _expose(sitedir: str) -> None:
    """Put `before` right before and `main` right after the site-packages folder; hide both from Python."""
    root = os.path.join(sitedir, ROOT)
    main, before = os.path.join(root, "main"), os.path.join(root, "before")
    if not os.path.isdir(main):
        return
    if not _roots:
        sys.path_hooks.insert(0, _hook)
    _roots.append(root)
    views = [before, sitedir, main] if os.path.isdir(before) else [sitedir, main]
    path = [p for p in sys.path if p not in (main, before)]
    at = path.index(sitedir) if sitedir in path else len(path)
    sys.path[:] = path[:at] + views + path[at + 1 :]
    for view in (main, before):
        sys.path_importer_cache[view] = _HIDDEN
    try:
        with open(os.path.join(root, "folders"), encoding="utf-8") as f:
            folders = f.read().splitlines()
    except OSError:
        folders = []
    for folder in folders:  # wherever they are, they change no other name (see resolve)
        shown = folder.rstrip(os.sep) + os.sep
        _shown.add(shown)
        sys.path_importer_cache[shown] = _HIDDEN
        if shown not in sys.path:
            sys.path.append(shown)


def _at_exit() -> None:
    for sitedir in _seen:  # installers running in this process changed site-packages after start-up
        _refresh(sitedir)


def startup(sitedir: str) -> None:
    """Called by 00_pep660_static.pth with `sitedir`, and by `start` on 3.15+. Never raises, prints nothing."""
    if sitedir in _seen:
        return
    _seen.append(sitedir)
    _refresh(sitedir)
    try:
        _expose(sitedir)
        if len(_seen) == 1:
            import atexit

            atexit.register(_at_exit)
    except Exception:
        _report()


def start() -> None:
    """PEP 829 entry point (3.15+), called with no arguments: handle each sys.path entry that holds
    both the .start file and pep660-static's own .dist-info (never a source folder holding the file)."""
    for entry in list(sys.path):
        try:
            if entry and os.path.isfile(os.path.join(entry, "00_pep660_static.start")):
                if any(n.startswith("pep660_static-") and n.endswith(".dist-info") for n in os.listdir(entry)):
                    startup(entry)
        except Exception:
            _report()
