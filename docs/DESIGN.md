# pep660-static: design

## Module split

| Module | Lines | Job |
|---|---:|---|
| `_startup.py` | 127 | Runs at every Python start: freshness check (one `stat` per watched path), lazy rebuild, puts the overlay views on `sys.path`, hides them from Python (path hook + `sys.path_importer_cache`), re-checks at exit, `.start` entry point. Imports only `os`, `sys` (and the built-in `atexit`). |
| `discover.py` | 248 | Reads a site-packages folder as data: `.pth` files in Python's order, import hooks (setuptools, editables, scikit-build-core, meson-python) parsed with `ast`/JSON into `Finder` records, redirect comments, dist-owned path lines and their names, egg-links, unknown-hook problems, the start-up import check. |
| `resolve.py` | 226 | Simulates Python's import search over what `discover` found (path entries, `pkgutil.extend_path`, setuptools namespace placeholders, front/back meta-path finders), the same search as static tools do it, and turns every name where they disagree into the overlay tree (`main`, `before`, partial `<name>-stubs`). |
| `links.py` | 117 | File-system primitives with fallbacks: symlink -> junction / hard link -> copy, one-step generation switch, removal that never follows links or junctions, lock, replace with retry. |
| `build.py` | 71 | One rebuild: lock, re-check, scan, plan, write a generation, switch, write `01_pep660_static.pth` (first way only), delete old generations, write the state. `clean`. |
| `outside.py` | 107 | Second way: find the target interpreter, read its site-packages with `-S`, build into a per-user cache keyed by site-packages, hand the folders to each tool. If the target has pep660-static installed but has not started since a change, starts it once. |
| `__main__.py` | 53 | Command line: `status`, `refresh`, `clean` (`--site`), `path`, `run` (`--python`). |
| `__init__.py` | 1 | Docstring. |
| `src/00_pep660_static.pth`, `src/00_pep660_static.start` | 1 + 1 | Shipped start-up line (3.11-3.17) and PEP 829 entry point (3.15+), put at the wheel root by hatchling `force-include`. |

Why this split: `_startup` must stay import-free, so everything else is lazy. `discover` knows build-backend
formats and nothing about import semantics; `resolve` knows import semantics and nothing about formats
(a `Finder` is the only contract between them). `links` holds every platform difference. `build` is
the only module that writes, and both ways call it (`home` = site-packages or a cache folder), so
reading and link building are shared. `outside` contains only what the second way adds.

## How it works

1. `discover.scan` lists `.pth` files sorted by name. Folder lines become the path entries; `import`
   lines are parsed, the modules they import from site-packages are parsed with `ast` (never run).
   A hook whose unconditional top-level imports are not importable in the *target* (stdlib names and
   extension suffixes of the target Python, its site-packages and folder lines) is skipped, as is the
   rest of that `.pth` file, as Python does. A hook whose text contains `meta_path.insert` is a front
   finder, else it is appended after the path search.
2. `resolve.plan`: for each top-level name editable installs provide, compute Python's result and the
   static tools' result (no finders, no `extend_path`, no placeholders). Equal: nothing to add. Different:
   the Python result is written as a tree: one link for a single folder, a real folder of links when
   merged (first folder wins for data files, Python's search decides each child module).
   If site-packages itself holds a regular package or module of that name (tools would take it before
   anything after site-packages), the tree goes into the `before` view and a partial stub package
   `<name>-stubs` goes into `main` (unless a real one is installed): `py.typed` = `partial`, the winning
   `__init__` as `__init__.pyi`, added children as `.pyi` links, and an empty stub for each module of the
   site-packages copy that Python cannot reach (only happens when a front finder replaces it).
3. `build.refresh` writes `_pep660_static.d/gen-<time>-<pid>/{main,before}`, switches the link
   `_pep660_static`, writes `01_pep660_static.pth` (`<sp>/_pep660_static/main` + the dedupe line, which
   also drops the overlay from `sys.path` once `00_pep660_static.pth` is gone), deletes older
   generations, then records the modification times of everything read (site-packages, every `.pth`
   and hook file, every folder whose listing was copied or decides a name, mapped paths that do not exist
   yet, the meson plan, `__init__` files checked for `extend_path`, originals of hard links and copies).
4. `_startup.startup(sitedir)` (00 `.pth` line, or `start()` on 3.15+, once per folder per process):
   rebuild if stale, then `sys.path = [..., before, sitedir, main, ...]` with duplicates removed, path
   hook first in `sys.path_hooks` returning a finder that finds nothing for anything under
   `_pep660_static`, importer cache pre-seeded; `atexit` re-check for in-process installers.

## Case and requirement table

"check" = `tests/support.check`, run by every case test: Python's imports (`__file__`/origin and
`__path__`) are identical without and with pep660-static (req 1), nothing outside site-packages
changes (req 3), no stderr (req 4), no duplicate `sys.path` entries, and each listed name resolves
identically for Python, for the tool view through `sys.path` (pyright/basedpyright/mypy), for ty's view
(site-packages + `.pth` folder lines), and for both views of the **second way** (cache folders before
site-packages), after asserting the second way left site-packages unchanged. Tool resolution is
simulated by `support.tool_find` (first regular package wins, PEP 420 merge, PEP 561 stubs, partial).

| Case / requirement | Code | Tests (both ways unless noted) |
|---|---|---|
| 6.1 setuptools lenient: MAPPING, NAMESPACES, dotted keys, suffix-less modules, missing paths, `name.child` | `discover._finder`, `resolve.View.ask` (nested), `find` (placeholders) | `test_formats::test_setuptools_lenient` |
| 6.1 setuptools compat / strict (path lines) | `discover.scan` folder lines | `test_formats::test_setuptools_compat_and_strict_are_path_lines` |
| 6.1 editables, and its runtime missing | `_finder` (`map_module`), `_hook` import check | `test_editables`, `test_editables_without_its_runtime_shows_nothing` |
| 6.1 scikit-build-core: source + wheel files, package dirs, compiled suffix rename, folder line in its `.pth` | `_finder` (`SKBUILD_EDITABLE`), `View.ask` (key keeps full suffix) | `test_scikit_build_core`, `test_scikit_build_core_finder_appended_would_lose_to_generated_folder` |
| 6.1 meson-python: plan, purelib/platlib only, `install_subdirs`, no plan yet, plan watched | `_finder`, `_meson_tree` | `test_meson_python` |
| 6.1 maturin | folder lines | `test_maturin_path_line` |
| 6.1 path-line names: Import-Name/Namespace, top_level.txt, normalized name, dedicated folder; hand-written `.pth` left alone | `_owned_pth`, `_path_line_names` | `test_path_line_names`, `test_hand_written_pth_is_left_alone` |
| 6.1 legacy develop (egg-link) | `scan` egg-links | `test_legacy_develop_egg_link` |
| 6.1 redirect comments (relative to site-packages, win) | `REDIRECT`, front `Finder` first | `test_redirect_comments_win` |
| 6.1 stub-only distribution | `View.ask` (`-stubs` folders), `module_name` | `test_stub_only_distribution` |
| 6.1 unknown hooks reported, others ignored | `_hook`, `status` | `test_unknown_hooks` |
| 6.2 PEP 420 split: two finders / two path lines / one each | `find` portions + placeholders | `test_cases::test_pep420_namespace_split_over_two_finders`, `..._two_path_lines_needs_nothing`, `..._one_path_line_one_finder` |
| 6.2 NAMESPACES with several folders | placeholders | `test_setuptools_lenient`, `test_same_subpackage_in_two_merged_folders` |
| 6.2 PEP 420 portion editable + regular portion | `find`, `node` merge | `test_pep420_portion_editable_and_regular_install` |
| 6.2 `extend_path` editable + regular in site-packages | `View.package` (`_extends`), `before` + stubs | `test_extend_path_editable_and_regular`, `test_extend_path_in_a_finder_installed_package` |
| 6.2 airflow workspace | `package` | `test_airflow_workspace` |
| 6.2 plain PEP 420 on path lines: nothing to do | equality check in `plan` | `..._two_path_lines_needs_nothing` |
| 6.2 `discord.ext.mine` | `touched`, `extra_children` | `test_portion_in_namespace_of_a_regular_package`, `test_exact_child_key_under_a_regular_subpackage` |
| 6.2 same sub-package in two merged folders | recursive `node` | `test_same_subpackage_in_two_merged_folders` |
| 6.3 regular in site-packages + setuptools copy adding children; real `-stubs` kept | `plan` (`before`, `stub`) | `test_regular_wins_over_setuptools_copy_which_adds_children`, `test_real_stubs_package_is_not_replaced` |
| 6.3 regular + editables / path-line copy | equality | `test_regular_wins_over_editables_and_path_line_copies` |
| 6.3 portion under a regular package hidden | placeholder only in searches that hold it | `test_portion_under_regular_package_is_hidden` |
| 6.3 hook keyed on exact child | `ask` exact names | `test_hook_keyed_on_exact_child_is_visible` |
| 6.3 two setuptools copies | finder order, nested children | `test_two_setuptools_copies` |
| 6.3 two path-line copies | first regular wins | `test_two_path_line_copies` |
| 6.3 path copy + finder copy; namespace path copy | path search before back finders | `test_path_line_copy_and_finder_copy`, `test_path_copy_wins_but_setuptools_copy_adds_children`, `test_path_line_namespace_copy_hides_finder_copy` |
| 6.3 front finder beats site-packages (empty stubs) | `stub` | `test_scikit_build_core_front_finder_beats_site_packages` |
| 6.4 spaces, non-ASCII, symlinked project, flat in subfolder, `package_dir` renames, `py_modules`, two roots, uv workspace, `pip -e git` | generic | `test_spaces_and_non_ascii`, `test_project_reached_through_symlink`, `test_package_dir_renames_and_py_modules`, `test_uv_workspace_members`, `test_pip_install_e_git_checkout` |
| 6.4 base (non-venv) Python | `site.addsitedir` path, as used by every case probe; second way `outside.folders` on a base interpreter | all case tests; `test_outside::test_base_python_target` |
| 6.5 never show project folders / `tests/` | only installed names linked | `test_flat_layout_exposes_only_the_package` |
| R1 imports unchanged | `_startup._hook`, `_HIDDEN` | every case (check) |
| R2 never run code; failing hooks show nothing | `discover` (ast/JSON), `_importable` | `test_hooks_are_read_never_run`, `test_hook_with_missing_import_shows_nothing`, `test_outside::test_hook_imports_checked_against_the_target` |
| R3 never write into projects | `build` writes only under site-packages / cache | every case (check), `test_outside::test_path_writes_nothing_into_project_or_environment` |
| R4 silent start-up, DEBUG, DISABLE, package removed | `_startup._report`, `_refresh`; 00 line `find_spec`; 01 dedupe line | `test_errors_are_swallowed_and_previous_state_kept`, `test_disable_skips_rebuilding`, `test_package_removed_but_startup_files_left`, `test_venv::test_uninstall_leaves_python_unchanged_and_silent` |
| R5 cheap start-up | `_startup.stale` | `test_fresh_start_imports_nothing_beyond_os_and_sys` |
| R6 always fresh, at exit, linked folder without rebuild, editor replacing a hard-linked file | state file, `atexit`, watched originals | `test_new_install_and_source_folder_change_rebuild`, `test_installer_inside_python_is_seen_at_exit`, `test_file_added_in_linked_package_shows_without_rebuild`, `test_editor_replacing_a_file_is_seen`, `test_path_writes_nothing...` (second way rebuild) |
| R7 concurrency | `links.lock`, `links.switch` | `test_concurrent_starts`, `test_locked_rebuild_keeps_previous_result` |
| R8 every system | `links` | whole suite with `PEP660_STATIC_LINKS=fallback`; `test_link_fallback_chain`, `test_symlink_refused_once_is_not_retried`, `test_replace_retries_while_file_is_held` |
| R9 3.11-3.18, `.pth` + `.start`, twice-processed `.pth` | `00_*` files, `start()`, `_seen` | `test_venv::test_installed_wheel`, `test_start_file_alone_on_315`, `test_start_entry_point_needs_the_dist_info` |
| R10 command line | `__main__` | `test_command_line`, `test_unknown_hooks` |
| R11 strict typing | all | `mypy --strict` on `src` and `tests` |
| §10 find the environment | `outside.find_python`, `interpreter` | `test_find_python` |
| §10 site-packages without start-up code | `outside.INFO` (`-S -E -s`, pyvenv.cfg) | `test_path_writes_nothing...` |
| §10 per-user cache, freshness, reuse of a first-way install | `outside.folders`, `cache_root` | `test_path_writes_nothing...`, `test_uses_the_result_of_a_first_way_install` |
| §10 `path`, `run`, per-tool hand-over | `outside.command`, `run` | `test_command_lines`, `test_real_tool[ty, pyright, basedpyright, mypy]` (marked: skipped without the matrix's tools, `uv sync` in matrix/) |
| §10 search order | folders before site-packages | every case (check, second-way views) |

## Using it from outside

Install anywhere (`uv tool install pep660-static`, pipx, ...). The target is `--python <interpreter or
venv>`, else `VIRTUAL_ENV`, else `.venv` in the current folder or a parent, else `python3`/`python`.

```
pep660-static path [--python X]                 # prints the folders (before, main) to give tools
pep660-static run [--python X] -- ty check ...  # ty check --extra-search-path F... --python X ...
pep660-static run [--python X] -- pyright ...   # PYTHONPATH=F... pyright ... --pythonpath X
pep660-static run [--python X] -- basedpyright ...  # same as pyright
pep660-static run [--python X] -- mypy ...      # PYTHONPATH=F... mypy ... --python-executable X
```

Found by running the real tools (ty 1.3.0, pyright 1.1.414, basedpyright 1.40.2, mypy 2.4.1):

| Tool | Works | Does not work |
|---|---|---|
| ty | `--extra-search-path <folder>` (repeatable), searched before site-packages | - |
| pyright, basedpyright | `PYTHONPATH` in the tool's environment (the folders appear in the interpreter's `sys.path` it reads) | no command-line flag for extra paths (`extraPaths` is config-only); `-t/--typeshedpath` replaces the bundled typeshed |
| mypy | `PYTHONPATH` (treated like installed packages: `py.typed` still required, as with a normal install); `MYPYPATH` also works but treats the folders as source (checks packages without `py.typed`: more than a normal install), so not used | - |

Also verified: a shadow venv in the cache whose `.pth` lists the folders in first-way order works for
all four tools (`--python`/`--pythonpath`/`--python-executable`), but needs a venv per target; not used.
`run` sets `PYTHONDONTWRITEBYTECODE=1`; pyright still writes `__pycache__` of the environment's `.pth`
hooks into site-packages when it runs the interpreter, with or without pep660-static (tool behaviour).

**Search order.** In the second way the folders come before site-packages. Every case of section 6 was
checked in that order (both tool views): no case changes its answer. The `main` view only holds names
that site-packages does not hold as a regular package or module; names where a site-packages copy wins
are in `before` as the full merged package (same answer whichever comes first), and their partial
`-stubs` package points at the same files.

## Spec corrections

1. **The scikit-build-core finder must go first in `sys.meta_path`** (6.3 "site-packages is searched
   first ... any kind"). The wheel-built files make `site-packages/pskg/` a PEP 420 folder; an appended
   finder would never be asked for `pskg` (Python returns the namespace,
   `test_scikit_build_core_finder_appended_would_lose_to_generated_folder`). The hand-written
   scikit-build-core hook (and the meson-python one) therefore insert at position 0. Which position a hook
   uses is not guessed: pep660-static reads it from the hook's text (`meta_path.insert` = front), so either
   form is modelled as Python runs it. Consequence: a regular `dupe` in site-packages loses to such a finder, and its
   modules the finder's copy lacks are unreachable: those get empty `.pyi` stubs, which is the only case
   that needs the "losing copy" stubs of 6.3 (they are kept for that case only).
2. **Path-line copy + setuptools finder copy** (6.3, last row): Python takes the path copy, but the
   setuptools finder still answers `dupe.child` for children the path copy lacks (its `parent in MAPPING`
   branch), so tools see the path copy plus those children
   (`test_path_copy_wins_but_setuptools_copy_adds_children`). With editables copies (exact names only)
   the answer is the path copy alone, as the spec says.
3. **`discord.ext.mine`** (6.2): a setuptools finder keyed on the exact name answers it after the path
   search whether `discord.ext` is a namespace or a regular package
   (`test_exact_child_key_under_a_regular_subpackage`).
4. **Dotted setuptools keys** (6.1) are importable only because setuptools also writes the parents as
   empty `NAMESPACES` entries (`{'org': [], 'org.my': []}`); without them Python cannot import `org`,
   so nothing is shown. Tests write them, as setuptools does.
5. **§10, `-S` alone does not give a venv's site-packages**: without `site`, `sys.prefix` is the base
   prefix. The target is run with `-S -E -s` and its `pyvenv.cfg` is located as `site.venv()` would.
6. **Section 4 requirement 5** with section 5 item 7: the mandated `importlib.util.find_spec` check in the
   `.pth` line imports `importlib.util`; the start-up function itself imports only `os`, `sys` and the
   built-in `atexit` (needed for the exit-time check of requirement 6).

## Limits

- **3.15+: a left-behind `.start` file** (package files deleted, `.start` kept) makes Python print
  "Error resolving entry point" itself; the package cannot prevent that. The `.pth` line is guarded.
- **3.18+ after uninstall**: the generated `01_pep660_static.pth` folder line stays and its dedupe line no
  longer runs, so the overlay stays on `sys.path` (Python could import from it) until
  `python -m pep660_static clean` is run before uninstalling.
- **Windows** (junctions, `msvcrt`, `_winapi`, `PermissionError` retries, reparse tags) is implemented but
  only exercised through the simulated fallback on macOS.
- **Base Python install of the wheel**: not done (it would modify a shared interpreter); the non-venv
  start-up path is what every case test runs (`site.addsitedir`), and the second way is tested on a base
  interpreter.
- `pkg_resources.declare_namespace` is treated like `extend_path` from the `__init__` text, not run
  (no `pkg_resources` installed in tests).
- Redirect comments are read; writing them for every name (optional) is not done.
- Tool views in the case tests are a simulation of the tools' rules (section 2); the real tools are run
  for the second way only (`test_real_tool`).
