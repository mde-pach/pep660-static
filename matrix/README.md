# Test matrix

Every way an editable install can be laid out, installed for real, checked with the real tools.

- `cases.py`: 74 small projects, one per layout or situation (build backend, folder layout,
  namespace packages, a name installed twice, paths with spaces or accents, projects behind a link…).
  Each declares where Python must import each module from.
- `run.py`: for each case and installer (pip, uv, `uv sync`, a base Python, `setup.py develop`,
  `pip install -e git+…`), in a fresh environment, runs ty, pyright, basedpyright, mypy and ruff from
  the project and from a separate app:
  - **editable**: the editable install alone (the problem);
  - **outside**: pep660-static used from outside (`pep660-static path`, handed over as
    `pep660-static run` does), checking that nothing in the environment or project changes;
  - **inside**: pep660-static installed in the environment; ty is also run before any Python start
    and after `--compile-bytecode`;
  - **normal**: the library installed normally from a wheel, the reference for each tool.
  It also records where Python imports each module, before and after.
- `score.py`: turns the runs into checks. An answer passes when it matches what Python imports, or
  when the same tool gives it with a normal install (the tool's own behaviour). Writes
  `results/summary.md`.

The tools are pinned in `pyproject.toml` and run from this folder's environment, as globally installed
tools would be.

```sh
cd matrix
uv sync
uv run python run.py              # all cases, about an hour; --only <id> for some, --jobs N
uv run python score.py
```

`MATRIX_KEEP=1` keeps each case's folder for inspection; `MATRIX_WORK=<dir>` puts them there.
Build backends are downloaded from PyPI at the pinned versions in `cases.py`; nothing is installed
outside the temporary environments.
