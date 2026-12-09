# pep660-static

[![CI](https://github.com/mde-pach/pep660-static/actions/workflows/ci.yml/badge.svg)](https://github.com/mde-pach/pep660-static/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/python-3.11%20to%203.15-blue)
![OS](https://img.shields.io/badge/os-linux%20%7C%20macos-blue)
![ty](https://img.shields.io/badge/ty-1.3.0-green)
![pyright](https://img.shields.io/badge/pyright-1.1.414-green)
![basedpyright](https://img.shields.io/badge/basedpyright-1.40.2-green)
![mypy](https://img.shields.io/badge/mypy-2.4.1-green)

Make packages installed in editable mode visible to type checkers.

```
$ pip install -e .
$ python -c "import mypkg"     # works
$ ty check
error[unresolved-import]: Cannot resolve imported module `mypkg`
```

Since [PEP 660](https://peps.python.org/pep-0660/), build backends such as setuptools often install a
project in editable mode as an *import hook*: code that runs when Python starts and tells it where
your sources are. Type checkers never run code, so they report your package as missing.

pep660-static reads those hooks without running them and shows type checkers your package as if it
were installed normally. What Python imports does not change.

## Installation

Add it to the environment where your project is installed in editable mode:

```sh
uv add --dev git+https://github.com/mde-pach/pep660-static
```

```sh
pip install git+https://github.com/mde-pach/pep660-static
```

```sh
poetry add --group dev git+https://github.com/mde-pach/pep660-static
```

```sh
pdm add -d "git+https://github.com/mde-pach/pep660-static"
```

There is nothing else to do: pyright, basedpyright and mypy find your package from then on.

ty does not start Python, so it needs Python to have started once after an install. With uv, use
`uv sync --compile-bytecode`. Otherwise run `python -c ""` once.

## Usage without installing it in your project

Install it once as a tool, and run type checkers through it:

```sh
uv tool install git+https://github.com/mde-pach/pep660-static     # or: pipx install ...

pep660-static run -- ty check
pep660-static run -- pyright
pep660-static run -- mypy src
```

It finds the project's environment like the type checkers do (`--python`, `VIRTUAL_ENV`, `.venv`,
then `python` on `PATH`) and writes nothing into the project or its environment.

`pep660-static path` prints the folders to give any other tool (ty: `--extra-search-path`;
pyright, basedpyright and mypy: `PYTHONPATH`).

## Commands

```sh
pep660-static status     # editable packages found
pep660-static refresh    # rebuild now
pep660-static clean      # remove generated files, before uninstalling
```

## Supported

| | |
|---|---|
| Installers | pip, uv, `uv sync`, `setup.py develop` |
| Build backends | setuptools, hatchling, pdm-backend, poetry-core, flit-core, uv_build, maturin, meson-python, scikit-build-core |
| Python | 3.11 to 3.15 |
| Systems | Linux, macOS (Windows: untested) |

Each of the 74 cases of the [test matrix](matrix/) is installed for real and checked with every type
checker in CI.

ruff decides what is your own code from your project's folders, not from installs: set
`known-first-party` for packages outside the root or `src/`. mypy only checks installed packages that ship a `py.typed` file, editable or not.
