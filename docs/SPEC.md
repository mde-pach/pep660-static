# pep660-static: specification

Build a Python package, distribution name `pep660-static`, import name `pep660_static`, that makes
**editable installs visible to static tools** (ty, pyright, basedpyright, mypy) **without changing
what Python imports at run time**.

This document gives every case the package must handle, what Python does in that case, what the tools
must end up seeing, and the mechanism known to work. The code structure is yours to design: aim for
the clearest split and the least code that covers every case below.

---

## 1. The problem

An editable install puts a small file in `site-packages` instead of the package. Two kinds exist:

- **Path lines**: a `.pth` file whose line is a folder, e.g. `/repo/src`. Python adds the folder to
  `sys.path`. Static tools read these too, so these mostly already work.
- **Import hooks**: a `.pth` file whose line starts with `import`, which runs a module in
  site-packages that installs a finder on `sys.meta_path`. That finder maps import names to files
  anywhere (`pthree` -> `/repo/code/impl`). Static tools never run code, so they report these
  modules as missing.

The package must make tools see, for every editable install, **exactly what they would see if the
same library were built as a wheel and installed normally**. No more (never a project's `tests/`,
`scripts/` or loose files that the install doesn't provide), no less.

## 2. How each tool finds packages (facts, verified)

| Tool | How it builds its search path |
|---|---|
| pyright, basedpyright | Runs the environment's Python and reads its `sys.path`. Searches entries in order; for a name, the first entry holding a regular package (`__init__.py`) wins; it does not merge `pkgutil.extend_path` packages; it never resolves symbolic links (paths shown are the link paths). |
| mypy | Runs the environment's Python to read its `sys.path` (site-packages part). Checks an installed package only if it ships `py.typed`, otherwise skips it. |
| ty | **Never runs Python.** Reads `site-packages`, and the folder lines of its `.pth` files (ignores `import` lines). |
| all checkers | PEP 561: a stub package `<name>-stubs` is read before `<name>`; with `partial\n` in its `py.typed`, modules missing from the stubs are taken from the real package. |

Consequences: tools that run Python can be given a folder through `sys.path`; ty only through a
folder line in a `.pth` file. Python itself cannot import a name containing `-`.

## 3. How Python processes start-up files (facts, verified)

- `site` processes the `.pth` files of each site-packages folder in **file-name order**. Folder lines
  are appended to `sys.path` if the folder exists; lines starting with `import` are executed with
  `exec`, with the variable `sitedir` in scope.
- Python 3.11: an `import` line runs in a scope that a comprehension inside the line cannot see.
  A generated line must not define variables used inside a comprehension.
- Python 3.11 to 3.14, in a virtual environment: the `.pth` files are processed **twice** per start.
  Start-up work must run once per site-packages folder per process.
- Python 3.15+ (PEP 829): `<name>.start` files hold `module:callable` entry points, called **with no
  arguments**, after every `.pth` folder line was added. 3.15 reports every `.pth` folder line whose
  folder does not exist, at every start.
- Python 3.18+: `import` lines in `.pth` files are ignored.
- 3.15 adds all `.pth` folders before start-up code runs; earlier versions add them file by file.
  The final `sys.path` must be the same on every version.

## 4. Requirements

1. **Python's imports never change.** Same modules, same `__file__`, same `__path__` before and after
   installing the package, in every case below.
2. **Never run code from another package.** Hook files are read as data (`ast`, JSON). A hook whose
   unconditional top-level imports are not installed fails at start-up, so Python imports none of its
   names: show none of them.
3. **Never write into the user's projects.** Everything generated lives in site-packages.
4. **Start-up never fails and prints nothing.** Any error is swallowed; the previous state stays.
   `PEP660_STATIC_DEBUG=1` prints errors; `PEP660_STATIC_DISABLE=1` skips rebuilding. If the package
   is removed but its start-up file is left behind, start-up stays silent.
5. **Start-up is cheap.** When nothing changed, the cost is about one `stat` per watched path and
   imports of nothing beyond `os` and `sys`.
6. **Always fresh.** After any install, uninstall, or change to a watched source folder, the next
   Python start rebuilds. Installers that run inside a Python process (pip) change site-packages after
   that process's start-up: check again at process exit. A file added inside a linked package folder
   shows without a rebuild.
7. **Safe under concurrency.** Several Pythons starting at once: one rebuilds, the others carry on
   with the previous result; a tool never sees a half-built result.
8. **Every system, no special rights.** macOS, Linux, Windows without Developer Mode or admin.
9. **Python 3.11 to 3.18.** Ship both a `.pth` start-up line and a `.start` entry point.
10. A small command line: `python -m pep660_static [status|refresh|clean] [--site DIR]`. `clean`
    removes everything generated (pip does not remove files generated after install).
11. Strict typing: `mypy --strict` clean on source and tests. Python 3.11 syntax. **Never** use
    `from __future__ import annotations`.
12. Tests covering every case in section 6 and every requirement above.

## 5. The core mechanism (known to work)

1. **Discover**: read every editable install's files in site-packages as data and produce the list of
   (import name -> real file or folder) that Python would import.
2. **Overlay**: build a folder inside site-packages laid out like a normal install, made of **links**
   to the real files: a package that comes from exactly one folder is one folder link (so new files
   show at once); a package assembled from several places is a real folder of links. A single module is
   one file link.
3. **Expose**:
   - to tools that run Python: a start-up hook inserts the overlay folder into `sys.path` right after
     the site-packages folder;
   - to ty: a generated `.pth` file whose folder line is the overlay folder, sorted before every other
     `.pth` file. It is written only once the folder exists (3.15 warns otherwise). Before 3.18 Python
     also adds that folder itself; the duplicate must be removed (a final line
     `import sys; sys.path[:] = list(dict.fromkeys(sys.path))` works, needs nothing installed, and
     is safe if the package is removed).
4. **Hide from Python**: put a path hook first in `sys.path_hooks` that returns, for the overlay folder
   and anything inside it, a path-entry finder that finds nothing; pre-seed
   `sys.path_importer_cache` for those folders. The folders stay listed in `sys.path` for tools.
5. **Freshness state**: record the modification time of everything the result was read from
   (site-packages itself, every hook and `.pth` file, every folder whose listing was copied, the
   originals of hard links and copies). Read the times **after** the package's own writes. Compare at
   each start.
6. **Atomic switch**: build each result in a new generation folder, then switch a link to it in one
   step; delete older generations without ever following links.
7. **Start-up**: `00_pep660_static.pth` with a single import line that first checks the package can be
   found (`importlib.util.find_spec`) and then calls the start-up function with `sitedir`. A
   `00_pep660_static.start` entry point for 3.15+: it gets no arguments, so it finds its site-packages
   as the `sys.path` entry holding the `.start` file **and** pep660-static's own `.dist-info` (never a
   source folder that merely contains the shipped `.start` file, e.g. pep660-static's own `src/` in an
   editable install of itself).

### Links on every system

| Need | First choice | Fallback (Windows without rights) |
|---|---|---|
| Show a folder | symbolic link | directory junction (`_winapi.CreateJunction`, absolute target) |
| Show a file | symbolic link | hard link (same drive), else a copy; watch the original so an editor that replaces the file triggers a rebuild |
| Switch generation | create a temporary link, `os.replace` over the old one | remove the old link, then rename (Windows cannot replace a folder) |
| Lock | `fcntl.flock` | `msvcrt.locking` |
| Replace a generated file | `os.replace` | retry for about a second on `PermissionError` (file open in another process, Windows) |
| Remove | unlink links/junctions, never traverse them | a junction can look like a normal folder: check `st_reparse_tag == IO_REPARSE_TAG_MOUNT_POINT` |

After one refusal of a symbolic link, don't try again in that process. An environment variable
(`PEP660_STATIC_LINKS=fallback`) simulates refusal, so the fallback chain is tested on macOS and Linux;
off Windows, a junction is simulated with a folder symlink.

## 6. The cases

For each: what is in site-packages, what Python does, what tools must see.

### 6.1 Formats to read

Write these files by hand in tests, exactly as shown (they are what the real build backends produce).

**setuptools (PEP 660, default "lenient" mode)**: `__editable__.psix-0.1.0.pth` with
`import __editable___psix_0_1_0_finder; __editable___psix_0_1_0_finder.install()` and the module
`__editable___psix_0_1_0_finder.py` containing the class `_EditableFinder` and two literal
assignments:
```python
MAPPING: dict[str, str] = {'psix': '/repo/psix', 'pthree': '/repo/code/impl', 'solo': '/repo/solo'}
NAMESPACES: dict[str, list[str]] = {'acme': ['/repo/lib/acme', '/repo/plugins/acme']}
```
- Keys may be dotted (`'org.my.x': '/repo'`): the overlay needs the intermediate levels `org/my/`.
- A single module may be mapped **without its suffix** (`'/repo/solo'` means `/repo/solo.py`).
- A mapped path that doesn't exist is ignored.
- The finder answers the exact names in `MAPPING` **and any `name.child`** by looking under
  `MAPPING[name]` (matters for 6.3). It is appended to `sys.meta_path`, so it is asked after the
  regular path search.
- setuptools "compat" mode writes a plain path line; "strict" mode writes a link tree in the build
  folder plus a path line. Both are path lines (6.1 path lines).

**editables (hatchling, pdm "editables" mode, hatch `dev-mode-exact`)**: `_editable_impl_peight.pth`
with `import _editable_impl_peight` and:
```python
from editables.redirector import RedirectingFinder as F
F.install()
F.map_module('peight', '/repo/src/peight/__init__.py')
F.map_module('solo', '/repo/src/solo.py')
```
A path to `__init__.py` means the package folder. This finder answers exact names only.

**scikit-build-core (redirect mode)**: `_editable_skbc_pskg.pth` (import line, may also hold a
folder line) and a module containing the text `SKBUILD_EDITABLE` and a call
```python
install({'pskg': '/repo/src/pskg/__init__.py', 'pskg.core': '/repo/src/pskg/core.py'},
        {'pskg.gen': 'pskg/gen.py'},
        {'pskg': ['/repo/src/pskg', 'pskg']}, ...)
```
Argument 1: source files (absolute). Argument 2: files built into the wheel (compiled modules,
generated files), **relative to site-packages**. Argument 3: package folders (absolute or relative to
site-packages). One package is assembled from both places: `pskg/` must show the source files plus
`site-packages/pskg/gen.py`. Compiled modules keep their full suffix
(`_native.cpython-312-darwin.so`), renamed to the import name when it differs.

**meson-python**: `pmeson-editable.pth` with `import _pmeson_editable_loader; _pmeson_editable_loader.init()`
and a module calling `MesonpyMetaFinder('pmeson', {'pmeson'}, '/repo/build/cp312', ['ninja'], False)`.
The real map is `<build>/meson-info/intro-install_plan.json`: `{section: {source path:
{"destination": "{py_purelib}/pmeson/core.py"}}}`; only destinations under `{py_purelib}` or
`{py_platlib}` count; the section `install_subdirs` maps folders. Watch the plan file. Before the first
build the plan does not exist: show nothing.

**maturin (mixed project)**: a path line to `python/`; the compiled module is built into that folder.
Nothing special beyond path lines.

**Path lines**: any `.pth` folder line installed by a distribution (listed in its `.dist-info/RECORD`).
Tools already read path lines, so a package shown only through its own path line needs nothing,
**except** where it takes part in a merge or a duplicate (6.2, 6.3). The names a path line provides
are the distribution's declared import names (`Import-Name` / `Import-Namespace` in METADATA, else
`top_level.txt`, else the normalized distribution name), or, for a dedicated source folder (one with no
`pyproject.toml`/`setup.py`/`setup.cfg`), every importable child. **A path line to a project root**
(flat layouts: poetry, uv_build, setuptools compat, legacy develop) exposes the root's `tests/` and
`scripts/` to tools; Python can import them too, since the root is on `sys.path`, so that is the same
as Python. Don't treat it as a gap.

A hand-written `.pth` with a folder line not owned by any distribution: leave it alone.

**Legacy `setup.py develop`**: `psix.egg-link` (first line: the project folder) plus a line in
`easy-install.pth`; names from `<project>/*.egg-info/top_level.txt`.

**Redirect comments (provisional standard, python/cpython#157524)**: `# import redirect name -> path`
lines in any `.pth`; relative paths are relative to site-packages; they win over anything inferred for
the same name. Optionally also write them for every name found, in a generated `.pth`, for future
tools.

**Stub-only distributions**: a top-level name may end in `-stubs` (`pstub-stubs`).

**Unknown hooks**: a hook module whose name contains "editable" but matches no format is reported as a
problem (`status`), never guessed. Other start-up hooks (coverage, etc.) are ignored.

### 6.2 Namespaces and merged packages

| Case | Python | Tools must see |
|---|---|---|
| PEP 420 namespace `acme` split over two editable projects (two finders, or two path lines, or one each) | merges the portions | one `acme/` with both portions |
| setuptools `NAMESPACES` entry with several folders | merges them | one folder merging them |
| PEP 420 portion editable, other portion a regular install in site-packages | merges | both |
| `pkgutil.extend_path` or `pkg_resources.declare_namespace` in `__init__.py`: `acme` editable + `acme` regular in site-packages | merges every `<path entry>/acme` folder, in `sys.path` order (site-packages first, then `.pth` folders in file-name order) | one merged `acme/` (tools stop at the first `__init__`, so the overlay must provide the merge, and must come first) |
| A regular package that extends its path, with a portion in another project (the airflow case: workspace root ships `airflow/` with `extend_path`, a member adds `src/airflow/sdk`) | merges | merged |
| Plain PEP 420 namespace folders with no `__init__` on several path lines | merges | tools already merge these: nothing to do |
| An editable project adding `discord/ext/mine` into the namespace `discord.ext` of a regular package | imports it if `discord.ext` is a namespace | visible |
| The same sub-package found in two merged folders | merges recursively | merged recursively |

### 6.3 The same name installed more than once

| Case | Python | Tools must see |
|---|---|---|
| A regular `dupe` in site-packages + an editable copy (any kind) | site-packages is searched first: `dupe` and its children come from the regular copy. **Except**: a setuptools finder still answers `dupe.child` for children the regular copy lacks | the regular copy, plus only the children the setuptools copy adds. With editables/path-line copies: the regular copy only |
| A portion added *under* a regular site-packages package by a path line or namespace mapping | never reached | hidden |
| A hook keyed on the exact child name (`dupe.child`) under a regular site-packages package | reached | visible |
| Two editable copies through setuptools finders | the finders are asked in `.pth` file-name order: the first wins; the second still serves the children the first lacks | the winner plus the children the other adds |
| Two editable copies through path lines | the first path line in `.pth` order wins | the winner only; names only the losing copy has must not resolve |
| A path-line copy + a finder copy | path entries are searched before meta-path finders: the path copy wins; if the path copy is only a namespace (no `__init__`), finders keyed on the top name are never asked | the path copy |

Known working mechanism for these:
- When the winner is in site-packages itself and the result must be found *before* site-packages: a
  second overlay view inserted **before** site-packages by the start-up hook (tools that run Python).
  For ty, which can't get that view, write a PEP 561 partial stub package `<name>-stubs` in the main
  overlay: `py.typed` containing `partial`, the winner's `__init__` linked as `__init__.pyi`, and only
  the added children (`.py` linked as `.pyi`). Skip it if a real `<name>-stubs` is installed.
- Names only a losing copy has, which Python never imports: empty `.pyi` stubs in the overlay, so tools
  find nothing useful there. (Check whether you need this at all, given pyright stops at the first
  regular package; keep it only if a case requires it.)

### 6.4 Paths and layouts

Each must work: a project path containing spaces; non-ASCII letters; a project reached through a
symbolic link (installed from the link path); a flat project inside a subfolder of a larger repo;
`package_dir` renames (`{'pthree': 'code/impl'}`, `{'pfoo': 'src'}`, `{'testbed': '.'}`, dotted
`{'org.my.x': '.'}`); `py_modules` at the root or under `lib/`; two roots (`lib/` + `test/lib/`);
a uv workspace (several members); an install into a base (non-venv) Python; `pip install -e
git+...` (checkout in `<venv>/src/<name>`).

### 6.5 What tools must never see

A flat-layout setuptools project `/repo` with `psib/`, `tests/`, `scripts/`: only `psib` is
installed. Tools must not resolve `import tests.helpers` from another project (Python fails), and an
app's own `tests/` namespace folder must not be shadowed by the library's `tests/` regular package.
**Never put a project folder itself on any search path**; link only what is installed.

## 7. Out of scope (decided)

- ruff's first-party detection: the user sets `known-first-party`. Generate no tool configuration.
- mypy skipping packages without `py.typed`: the user ships `py.typed`. Add no marker.
- Any answer a tool also gives with a normal install: tool behaviour, not a gap.
- ty before any Python start: nothing has built the overlay yet. Documented, not fixed in code: `uv
  sync --compile-bytecode` (or `UV_COMPILE_BYTECODE=1`) starts Python during install; pip starts
  Python itself; others: run `python -c ""` once.
- Rejected: running hooks to see what they do (requirement 2); showing project folders (6.5);
  generating config files in projects (requirement 3).

## 8. Layout in site-packages (suggested, not required)

```
00_pep660_static.pth      shipped: start-up line (Python up to 3.17)
00_pep660_static.start    shipped: PEP 829 entry point (3.15+)
01_pep660_static.pth      generated: the overlay folder line for ty + the dedupe line
_pep660_static            link to the current generation (views inside)
_pep660_static.d/         state file, lock, generations
```
Ship the two `00_` files at the root of the wheel (e.g. hatchling `force-include`).

## 9. Deliverables

- The package, with its tests (pytest), passing on Python 3.11, 3.12, 3.13, 3.14 and 3.15, with
  symbolic links and with `PEP660_STATIC_LINKS=fallback`. Tests that need a real environment create a
  venv, install the package's own wheel and write hook files by hand; **install nothing from the
  network except pytest, mypy and the build backend of this package**.
- `mypy --strict` clean.
- A short `DESIGN.md`: module split, why each module exists, and a table mapping every case of
  section 6 and every requirement of section 4 to the code and test that handle it; line count per
  module.

---

## 10. Second way to use it: from outside the environment (added requirement)

The package must work in **two ways**, sharing the same reading and link-building code:

1. **Installed in the environment** (sections 1 to 9): fixes that environment for every tool, kept
   fresh by Python's own start-up.
2. **Installed anywhere else** (`uv tool install`, pipx, `pip install --user`, a tool folder of a
   product that runs checkers for the user) and pointed at a project's environment. In this way it
   **writes nothing into the project and nothing into the target environment**, and runs no start-up
   code there.

Requirements for the second way:

- **Find the target environment** the way the tools do: an explicit `--python <interpreter or venv>`,
  else `VIRTUAL_ENV`, else a `.venv` in the current folder or a parent, else `python3`/`python` on
  `PATH`. A base Python (no venv) is a valid target.
- **Find its site-packages without running its start-up code**: run the target interpreter with `-S`
  (or read `pyvenv.cfg` and the folder layout). Reading the editable installs stays data-only. Any check
  that depends on "what is installed" (a hook whose imports are missing, section 4 requirement 2) must
  use the target environment's paths, never the running interpreter's.
- **Write the result in a per-user cache**, keyed by the target site-packages path:
  `$XDG_CACHE_HOME` or `~/.cache` on Linux, `~/Library/Caches` on macOS, `%LOCALAPPDATA%` on Windows.
  Same freshness state, lock and atomic switch as in the first way. Every call checks freshness first
  and rebuilds only if something changed (cheap when nothing did).
- If the target environment already has pep660-static installed (first way), use its result instead of
  building a second one.
- **Hand the result to tools without changing any file in the project**:
  - `pep660-static path [--python X]`: refresh if needed, print the folder(s) to give tools.
  - `pep660-static run [--python X] -- <tool> <args>`: refresh if needed, then run the tool with the
    folder added in the way that tool accepts.
  - For ty, `--extra-search-path <folder>` is known to work. For pyright, basedpyright and mypy, find
    out by testing the real tools which command-line flags or environment variables give them an extra
    folder without a config file in the project. Record what works and what doesn't in DESIGN.md; a
    tool with no way is reported, not faked.
- **Search order**: in this way, the folder may be searched *before* site-packages (ty's extra paths
  are). Every case of section 6 must still give the same answer as Python, especially 6.3 (a regular
  copy in site-packages that wins must still win). Write down any case where the order changes the
  answer.
- Tests for the second way: a target venv where pep660-static is **not** installed, with hand-written
  hook files as in section 6; assert nothing in the project folder or the target venv changed
  (compare full listings and modification times before and after). For the tool tests of this
  section only, you may install ty, pyright, basedpyright and mypy from PyPI into a separate tools venv
  inside this folder; mark those tests so they can be skipped.
- DESIGN.md: add both ways to the case/requirement table, and a section "Using it from outside" with
  the exact command per tool.
