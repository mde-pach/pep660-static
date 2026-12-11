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
ABOVE = "above"  # in a generation: "folder<TAB>its other names<TAB>its keys in main", for an editor opened above
QUESTION = "orig_sys_path"  # in the one-liner pyright (and Pylance, basedpyright) runs to read sys.path
SCAN_LIMIT = 20000  # folders looked at under an editor's folder; beyond, a name is assumed found
SKIP = ("node_modules", "__pycache__", "site-packages")
MODULE = (".py", ".pyi", ".so", ".pyd")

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
    if any(QUESTION in a for a in getattr(sys, "orig_argv", ())):  # this process only answers pyright
        _answer_editor(sitedir, root, main)


def _answer_editor(sitedir: str, root: str, main: str) -> None:
    """sys.path for pyright, which runs Python from the folder an editor has open: before the links, the real
    folders it may see, and stub files leading to the real files where it may not (see editor_view, forward)."""
    opened = os.getcwd()
    real, forwarded = editor_view(root, opened)
    for folder in real:
        shown = folder.rstrip(os.sep) + os.sep
        _shown.add(shown)
        sys.path_importer_cache[shown] = _HIDDEN
        if shown not in sys.path:
            sys.path.insert(sys.path.index(main) if main in sys.path else len(sys.path), shown)
    if forwarded:
        try:
            from pep660_static import forward

            stubs = forward.stubs(sitedir, forwarded)
        except Exception:
            _report()
            return
        for folder in stubs:
            _shown.add(folder)
            sys.path_importer_cache[folder] = _HIDDEN
            if folder not in sys.path:
                sys.path.insert(sys.path.index(main) if main in sys.path else len(sys.path), folder)


def above(root: str, opened: str) -> list[str]:
    """The real folders to give pyright, before the links, when an editor has `opened` open (see editor_view)."""
    return editor_view(root, opened)[0]


def editor_view(root: str, opened: str) -> tuple[list[str], list[tuple[str, list[str]]]]:
    """For an editor with `opened` open, the folders refused only for a package beside the editable code
    (tests/) that sit below it: those to give pyright as they are, and those to reach through forwarding
    modules, with the overlay keys they provide.

    Pyright reads sys.path by running Python from the folder an editor has open. Opened above a project whose
    folder also holds a package such as tests/, it finds the project's package through the link and shows its
    site-packages path (its own fallback, the folders above the importing file, only runs when nothing is
    found). The real folder is given when none of its other names exists anywhere in the opened folder:
    pyright keeps one answer per name, so a `tests` found there would be every file's `tests`. Otherwise
    forwarding modules lead pyright to the real files without the folder's other names."""
    try:
        with open(os.path.join(root, ABOVE), encoding="utf-8") as f:
            lines = f.read().splitlines()
    except OSError:
        return [], []
    opened = os.path.realpath(opened)
    real_folders, forwarded = [], []
    for line in lines:
        folder, names, keys = (line.split("\t") + [""])[:3]
        real = os.path.realpath(folder)
        try:
            if real == opened or os.path.commonpath([opened, real]) != opened:
                continue  # opened on the project (pyright finds it there) or elsewhere (must not see the rest)
        except ValueError:  # another drive
            continue
        if not _found_under(opened, real, set(names.split())):
            real_folders.append(folder)
        elif keys:
            forwarded.append((folder, keys.split()))
    return real_folders, forwarded


def _found_under(top: str, skip: str, names: set[str]) -> bool:
    """One of `names` is a folder or module somewhere under `top`, outside `skip`, environments and hidden
    folders. True as well when there is too much to look at."""
    count = 0
    for folder, subs, entries in os.walk(top):
        count += 1
        if count > SCAN_LIMIT:
            return True
        if "pyvenv.cfg" in entries:
            subs[:] = []
            continue
        subs[:] = [s for s in subs if not s.startswith(".") and s not in SKIP and os.path.join(folder, s) != skip]
        if names.intersection(subs) or any(e.endswith(MODULE) and e.split(".")[0] in names for e in entries):
            return True
    return False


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
