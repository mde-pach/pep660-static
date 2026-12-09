# pep660-static

[![CI](https://github.com/mde-pach/pep660-static/actions/workflows/ci.yml/badge.svg)](https://github.com/mde-pach/pep660-static/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/python-3.11%20%7C%203.12%20%7C%203.13%20%7C%203.14%20%7C%203.15-blue)
![OS](https://img.shields.io/badge/os-linux%20%7C%20macos%20%7C%20windows%20(untested)-lightgrey)
![Tools](https://img.shields.io/badge/tools-ty%20%7C%20pyright%20%7C%20basedpyright%20%7C%20mypy-green)

Fixes type checkers reporting **unresolved imports for packages installed in editable mode**
(`pip install -e .`, `uv sync`), when Python itself imports them fine:

```
ty            error[unresolved-import]: Cannot resolve imported module `mypkg`
pyright       error: Import "mypkg" could not be resolved (reportMissingImports)
mypy          error: Cannot find implementation or library stub for module named "mypkg"  [import-not-found]
```

**Why:** for many layouts (packages in `lib/`, renamed packages, flat layouts, hatch/pdm exact mode,
scikit-build-core, meson-python, split namespaces) the editable install is a small program Python
runs at start-up. Type checkers never run it, so they never find your code.

**What it does:** reads those install files as data and shows the tools a folder of links laid out
like a normal install. Tools then see exactly what they would see with the library installed from a
wheel. What Python imports never changes, and nothing is written into your project.

## Use

Not on PyPI yet: install from a clone of this repository.

**In the project's environment**, once:

```sh
uv pip install pep660-static
```

ty never starts Python, so it needs one Python start after each install: use
`uv sync --compile-bytecode` (pip does it already).

**From outside**, without touching the project or its environment:

```sh
uv tool install pep660-static
pep660-static run -- ty check          # also: pyright, basedpyright, mypy
pep660-static path                     # the folders, to hand to any other tool
```

`status` shows what was found; `clean` removes what was generated (`python -m pep660_static clean`).

## Not covered

ruff's first-party detection (set `known-first-party`) and mypy skipping packages without `py.typed`
(ship `py.typed`): these are your settings, not an editable-install problem.

## More

[How it works](docs/DESIGN.md) · [Every case handled](docs/SPEC.md) ·
[Test matrix](matrix/): 74 real layouts × pip, uv, `uv sync`, `setup.py develop` × 5 tools, checked
against Python and a normal install, in CI.
