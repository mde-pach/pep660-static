# pep660-static

[![CI](https://github.com/mde-pach/pep660-static/actions/workflows/ci.yml/badge.svg)](https://github.com/mde-pach/pep660-static/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/python-3.11%20to%203.15-blue)
![OS](https://img.shields.io/badge/os-linux%20%7C%20macos%20%7C%20windows-blue)
![License](https://img.shields.io/badge/license-MIT-blue)

![ty](https://img.shields.io/badge/ty-0.0.41%20to%201.3.0-green)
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

In your editor, go to definition and find references open your own files. When a project's package
sits next to a `tests/` folder with an `__init__.py`, and the editor is opened on a folder above it (a
monorepo, say) that also has another `tests` somewhere, giving the editor the project folder would make
it read the wrong `tests` in the other place. There, Pyright and Pylance get small stub files, kept in
the environment, that import the real ones: go to definition on a name still opens your file, while
go to definition on a module name, and a module added while the editor runs, goes through a link in the
environment to the same file (until the language server restarts). If a folder on the way to the
project is not a valid Python name (`my-lib/`), the link alone is used.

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
pep660-static run -- ruff check
```

It finds the project's environment like type checkers do (`--python`, `VIRTUAL_ENV`, `.venv`, then
`python` on `PATH`) and writes nothing into the project or its environment. `pep660-static path`
prints the folders to give any other tool, one per line.

## ruff

ruff never reads the environment, so it sorts your own package with third-party imports when the
package is not in the project root or `src/`. `pep660-static run -- ruff check` tells ruff which
packages are your own: the editable installs whose code is inside the project, added to your
`known-first-party`. An editable install of code elsewhere, such as a dependency you are working on,
stays third-party. To pass that setting yourself:

```sh
ruff check --config "$(pep660-static path --for ruff)"
```

The value keeps the list your project already has. If your ruff command adds its own options,
such as `--config extra.toml`, give that command after `--` so they are taken into account:

```sh
pep660-static path --for ruff -- ruff check --config extra.toml
```

Without a command, it asks the environment's ruff, else the first on `PATH`.

## In scripts, hooks and CI

`path` prints nothing when there is nothing to add: no editable install, no new name for ruff
(ruff accepts `--config ""` and changes nothing). When no environment is found, or ruff's settings
cannot be read, it also prints nothing and exits 0, with a note on stderr, so the tool runs as it
would without pep660-static; `run` then runs the tool unchanged. When another process is building
the same folders (two tools starting together), `path` and `run` wait for it. They exit 1 when
`--python` or the ruff command given does not work, or when that build has not ended after
two minutes.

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
| Python | 3.11 to 3.15; installed outside it, the project's environment can be 3.8 or newer |
| Systems | Linux, macOS, Windows (type checkers run on Linux and macOS) |

CI installs 74 real projects covering these installers and backends, and checks each one with the
oldest and the newest version of every type checker in the badges. It also runs the commands of this
README as written.

mypy only checks installed packages that ship a `py.typed` file, editable or not.

## License

MIT
