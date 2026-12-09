# pep660-static

[![CI](https://github.com/mde-pach/pep660-static/actions/workflows/ci.yml/badge.svg)](https://github.com/mde-pach/pep660-static/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/python-3.11%20to%203.15-blue)
![OS](https://img.shields.io/badge/os-linux%20%7C%20macos-blue)
![License](https://img.shields.io/badge/license-MIT-blue)

![ty](https://img.shields.io/badge/ty-0.0.1a30%20to%201.3.0-green)
![pyright](https://img.shields.io/badge/pyright-1.1.408%20to%201.1.414-green)
![basedpyright](https://img.shields.io/badge/basedpyright-1.35.0%20to%201.40.2-green)
![mypy](https://img.shields.io/badge/mypy-1.19.1%20to%202.4.1-green)

Make packages installed in editable mode visible to type checkers.

```sh
$ pip install -e .
$ python -c "import mypkg"
$ ty check
error[import-not-found]: Cannot resolve imported module `mypkg`
```

Since [PEP 660](https://peps.python.org/pep-0660/), build backends such as setuptools often install a
project in editable mode as an *import hook*: code that runs when Python starts and tells it where
your sources are. Type checkers never run code, so they report your package as missing.

pep660-static reads those hooks without running them and shows type checkers your package as if it
were installed normally. What Python imports does not change.

## Installation

Add it to the environment where your project, or one of its dependencies, is installed in editable
mode.

uv:

```sh
uv add --dev git+https://github.com/mde-pach/pep660-static
uv sync --compile-bytecode
```

pip:

```sh
pip install git+https://github.com/mde-pach/pep660-static
python -c ""
```

poetry:

```sh
poetry add --group dev git+https://github.com/mde-pach/pep660-static
poetry run python -c ""
```

pdm:

```sh
pdm add -d "git+https://github.com/mde-pach/pep660-static"
pdm run python -c ""
```

The last line starts Python once, which builds what type checkers read. From then on, every Python
start keeps it up to date.

## Usage without installing it in your project

Install it once as a tool, then run type checkers through it from your project:

```sh
uv tool install git+https://github.com/mde-pach/pep660-static
```

```sh
pipx install git+https://github.com/mde-pach/pep660-static
```

```sh
pep660-static run -- ty check
pep660-static run -- pyright
pep660-static run -- basedpyright
pep660-static run -- mypy app.py
```

It finds the project's environment like type checkers do (`--python`, `VIRTUAL_ENV`, `.venv`, then
`python` on `PATH`) and writes nothing into the project or its environment. `pep660-static path`
prints the folders to give any other tool.

## Commands

In the project's environment:

```sh
python -m pep660_static status     # editable packages found
python -m pep660_static refresh    # rebuild now
python -m pep660_static clean      # remove generated files, before uninstalling
```

## Supported

| | |
|---|---|
| Installers | pip, uv, `uv sync`, poetry, pdm, `setup.py develop` |
| Build backends | setuptools, hatchling, pdm-backend, poetry-core, flit-core, uv_build, maturin, meson-python, scikit-build-core |
| Python | 3.11 to 3.15 |
| Systems | Linux, macOS (Windows: untested) |

CI installs 74 real projects covering these installers and backends, and checks each one with three
versions of every type checker, from the oldest to the newest in the badges. It also runs the
commands of this README as written.

ruff decides what is your own code from your project's folders, not from installs: set
`known-first-party` for packages outside the root or `src/`. mypy only checks installed packages that
ship a `py.typed` file, editable or not.

## License

MIT
