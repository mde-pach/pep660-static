# Integration tests

Real installs, real type checkers. CI runs them; each can also be run by hand.

- `tools.toml`: the installer versions, and two sets of type checker versions:
  the oldest and the newest supported.
  They are installed into `.tools/` and run from there, the way globally installed tools are.
- `cases.py`: 74 small projects, one per layout or situation (build backend, folder layout, namespace
  packages, a name installed twice, paths with spaces or accents, projects behind a link…). Each says
  where Python must import each module from.
- `run.py`: installs each case editable with each installer that applies (pip, uv, `uv sync`, poetry,
  pdm, a base Python, `setup.py develop`, `pip install -e git+…`) in a fresh environment, then runs
  every checker set from the project and from a separate app:
  - **editable**: the editable install alone (the problem);
  - **outside**: pep660-static used from outside (`pep660-static path`, handed over as
    `pep660-static run` does), checking that nothing in the environment or the project changes;
  - **inside**: pep660-static installed in the environment; ty also before any Python start and after
    `--compile-bytecode`;
  - **normal**: the library installed normally from a wheel, the reference for each checker.
- `score.py`: turns the runs into checks. An answer passes when it matches what Python imports, or
  when the same checker gives it with a normal install. Writes `results/summary.md` and exits 1 on a
  failing check.
- `test_readme.py`: runs every command of the README as written.

From the repository root (needs `uv` and `git`):

```sh
python tests/integration/run.py --sets newest --only st-src   # all cases and sets without options
python tests/integration/score.py
PEP660_STATIC_INTEGRATION=1 PEP660_STATIC_SOURCE=$PWD uv run --isolated --with pytest -- pytest tests/integration
```

`--shard i/n` runs one slice of the cases. `INTEGRATION_KEEP=1` keeps each case's folder;
`INTEGRATION_WORK=<dir>` puts them there.
