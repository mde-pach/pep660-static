"""Every command of the README, run as written, on a project that type checkers cannot see without
pep660-static: a setuptools project whose package `mypkg` lives in a folder named `lib/`, installed in
editable mode (setuptools then installs an import hook).

The README installs from GitHub; the tests install this checkout instead (PEP660_STATIC_SOURCE gives
another source). The installers and checkers of tools.toml are installed on first use.
"""

import os
import re
import shlex
import subprocess
import sys
from pathlib import Path

import pytest
from env import INSTALLERS, checker_bin, checker_sets, ensure_tools

ROOT = Path(__file__).resolve().parents[2]
README = (ROOT / "README.md").read_text()
URL = "git+https://github.com/mde-pach/pep660-static"
SOURCE = os.environ.get("PEP660_STATIC_SOURCE", str(ROOT))
NEWEST = next(iter(checker_sets()))

pytestmark = pytest.mark.skipif(
    sys.platform == "win32", reason="the README's commands are written for a POSIX shell, run on Linux and macOS"
)

PYPROJECT = """\
[build-system]
requires = ["setuptools>=64"]
build-backend = "setuptools.build_meta"

[project]
name = "mypkg"
version = "0.1.0"
requires-python = ">=3.11"

[tool.setuptools]
packages = ["mypkg"]
package-dir = {mypkg = "lib"}

[tool.setuptools.package-data]
mypkg = ["py.typed"]

[tool.ruff.lint]
extend-select = ["I"]
"""

# Sorted as it should be: mypkg is the project's own package, in a group of its own.
SORTED = "import os\n\nimport pip\n\nfrom mypkg import f\n\nprint(os, pip, f)\n"


def blocks() -> dict[str, list[list[str]]]:
    """README shell blocks, by the last line of text before them ("uv:", "pip:", ...): their commands."""
    out: dict[str, list[list[str]]] = {}
    label, body, inside = "", list[str](), False
    for line in README.splitlines():
        if not inside and line == "```sh":
            inside, body = True, []
        elif inside and line == "```":
            out.setdefault(label, []).append(body)
            inside = False
        elif inside:
            if text := line.split("  #")[0].strip():
                body.append(text)
        elif line.strip() and not line.startswith(("```", "|", "!", "[")):
            label = line
    return out


BLOCKS = blocks()


def command(line: str) -> list[str]:
    return shlex.split(line.replace(URL, SOURCE))


@pytest.fixture(scope="module")
def tools() -> dict[str, str]:
    """PATH with the installers and the newest type checkers, as a user would have them."""
    ensure_tools([NEWEST])
    path = os.pathsep.join([str(INSTALLERS), str(checker_bin(NEWEST)), os.environ["PATH"]])
    # a user's shell: no active environment, and none of the CI's uv settings (UV_LOCKED for its own project)
    drop = {"VIRTUAL_ENV", "PYTHONPATH", "UV_LOCKED", "UV_FROZEN"}
    return {k: v for k, v in os.environ.items() if k not in drop} | {"PATH": path}


def run(cmd: list[str], cwd: Path, env: dict[str, str], ok: bool = True) -> subprocess.CompletedProcess[str]:
    p = subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True, timeout=900, check=False)
    if ok:
        assert p.returncode == 0, f"{shlex.join(cmd)} failed:\n{p.stdout}\n{p.stderr}"
    return p


APP = 'from mypkg import f\n\nf("not an int")\n'


def library(tmp: Path) -> Path:
    repo = tmp / "proj"
    (repo / "lib").mkdir(parents=True)
    (repo / "pyproject.toml").write_text(PYPROJECT)
    (repo / "lib" / "__init__.py").write_text("def f(x: int) -> int:\n    return x\n")
    (repo / "lib" / "py.typed").write_text("")
    return repo


def project(tmp: Path) -> Path:
    """The library as the project itself, with app.py using it."""
    repo = library(tmp)
    (repo / "app.py").write_text(APP)
    return repo


def checkers(repo: Path, env: dict[str, str]) -> dict[str, str]:
    """Each type checker on app.py, pointed at the project's .venv: its output."""
    py = str(repo / ".venv" / "bin" / "python")
    out = {}
    for name, cmd in {
        "ty": ["ty", "check", "--python", str(repo / ".venv"), "app.py"],
        "pyright": ["pyright", "--pythonpath", py, "app.py"],
        "basedpyright": ["basedpyright", "--pythonpath", py, "app.py"],
        "mypy": ["mypy", "--no-incremental", "--python-executable", py, "app.py"],
    }.items():
        p = run(cmd, repo, env, ok=False)
        out[name] = p.stdout + p.stderr
    return out


MISSING = re.compile(r"unresolved-import|reportMissingImports|import-not-found|could not be resolved")
WRONG_TYPE = re.compile(r"invalid-argument-type|reportArgumentType|arg-type")


def assert_resolved(outputs: dict[str, str]) -> None:
    """Every checker found mypkg and checked the call against it (the wrong argument is reported)."""
    for name, text in outputs.items():
        assert not MISSING.search(text), f"{name} cannot find mypkg:\n{text}"
        assert WRONG_TYPE.search(text), f"{name} did not check the call:\n{text}"


def test_the_problem_shown_at_the_top(tmp_path: Path, tools: dict[str, str]) -> None:
    repo = project(tmp_path)
    run(["uv", "venv", "-q", ".venv"], repo, tools)
    env = tools | {
        "VIRTUAL_ENV": str(repo / ".venv"),
        "PATH": os.pathsep.join([str(repo / ".venv" / "bin"), tools["PATH"]]),
    }
    run(["uv", "pip", "install", "-q", "pip"], repo, env)
    [block] = BLOCKS["Make packages installed in editable mode visible to type checkers."]
    commands = [line[2:] for line in block if line.startswith("$ ")]
    for line in commands[:-1]:  # pip install -e . ; python -c "import mypkg"
        run(shlex.split(line), repo, env)
    shown = next(line for line in block if not line.startswith("$ "))
    assert shown in run(shlex.split(commands[-1]), repo, env, ok=False).stdout  # ty check, newest version


POETRY = {"POETRY_VIRTUALENVS_IN_PROJECT": "true"}


def editable(tmp: Path, manager: str, env: dict[str, str]) -> tuple[Path, dict[str, str]]:
    """The library installed editable as each tool does it: the project folder (with .venv and app.py),
    and the environment variables with that .venv active."""
    if manager == "poetry":  # poetry's own install of a project ignores the build backend: a path dependency
        repo = tmp / "app"
        repo.mkdir()
        (repo / "pyproject.toml").write_text(
            '[project]\nname = "app"\nversion = "0"\nrequires-python = ">=3.11"\n[tool.poetry]\npackage-mode = false\n'
        )
        (repo / "app.py").write_text(APP)
        run(["poetry", "add", "--no-interaction", "--editable", str(library(tmp))], repo, env | POETRY)
    else:
        repo = project(tmp)
    venv = repo / ".venv"
    active = env | {"VIRTUAL_ENV": str(venv), "PATH": os.pathsep.join([str(venv / "bin"), env["PATH"]])}
    if manager == "uv":
        run(["uv", "sync", "-q"], repo, env)
    elif manager == "pip":
        run(["uv", "venv", "-q", str(venv)], repo, env)
        run(["uv", "pip", "install", "-q", "--python", str(venv / "bin" / "python"), "pip"], repo, env)
        run(["pip", "install", "-q", "-e", "."], repo, active)
    elif manager == "pdm":
        run(["uv", "venv", "-q", str(venv)], repo, env)
        run(["pdm", "use", "-f", str(venv / "bin" / "python")], repo, env)
        run(["pdm", "install"], repo, env)
    return repo, active


@pytest.mark.parametrize("manager", ["uv", "pip", "poetry", "pdm"])
def test_installation(manager: str, tmp_path: Path, tools: dict[str, str]) -> None:
    repo, env = editable(tmp_path, manager, tools)
    assert MISSING.search(checkers(repo, env)["ty"])  # the problem, before
    [block] = BLOCKS[f"{manager}:"]
    for line in block:  # pip runs in the activated environment; the others find .venv themselves
        run(command(line), repo, env if manager == "pip" else tools | POETRY)
    assert_resolved(checkers(repo, env))
    status = run([str(repo / ".venv" / "bin" / "python"), "-m", "pep660_static", "status"], repo, env).stdout
    assert "mypkg" in status


def files(folder: Path) -> dict[str, int]:
    """Every file with its modification time; bytecode and the caches mypy and ruff write themselves left out."""
    return {
        str(p.relative_to(folder)): p.lstat().st_mtime_ns
        for p in folder.rglob("*")
        if not {"__pycache__", ".mypy_cache", ".ruff_cache"} & set(p.parts)
    }


@pytest.mark.parametrize("installer", ["uv tool install", "pipx install"])
def test_usage_without_installing_it(installer: str, tmp_path: Path, tools: dict[str, str]) -> None:
    repo, _ = editable(tmp_path, "pip", tools)
    (repo / "probe.py").write_text(SORTED)
    (repo / "extra.toml").write_text('[lint.isort]\nknown-first-party = ["six"]\n')
    assert "I001" in run(["ruff", "check", "probe.py"], repo, tools, ok=False).stdout  # alone, ruff disagrees
    before = files(repo)
    bin_dir = tmp_path / "bin"
    env = tools | {
        "UV_TOOL_DIR": str(tmp_path / "uv-tools"),
        "UV_TOOL_BIN_DIR": str(bin_dir),
        "PIPX_HOME": str(tmp_path / "pipx"),
        "PIPX_BIN_DIR": str(bin_dir),
        "PEP660_STATIC_CACHE": str(tmp_path / "cache"),
        "PATH": os.pathsep.join([str(bin_dir), tools["PATH"]]),
    }
    [install] = next(
        b
        for b in BLOCKS["Install it once as a tool, then run type checkers through it from your project:"]
        if b[0].startswith(installer)
    )
    run(command(install), tmp_path, env)
    usage = BLOCKS["Install it once as a tool, then run type checkers through it from your project:"]
    runs = next(b for b in usage if b[0].startswith("pep660-static run"))
    for line in runs:
        p = run(shlex.split(line), repo, env, ok=False)
        text = p.stdout + p.stderr
        if line.endswith("ruff check"):
            assert p.returncode == 0, f"{line}:\n{text}"  # SORTED.py is left as it is
            continue
        assert not MISSING.search(text), f"{line}:\n{text}"
        assert WRONG_TYPE.search(text), f"{line}:\n{text}"
    assert run(["pep660-static", "path"], repo, env).stdout.strip()
    [by_hand] = BLOCKS["stays third-party. To pass that setting yourself:"]
    assert run(["bash", "-c", by_hand[0]], repo, env).returncode == 0
    [with_options] = BLOCKS[
        "such as `--config extra.toml`, give that command after `--` so they are taken into account:"
    ]
    assert (
        run(shlex.split(with_options[0]), repo, env).stdout.strip() == 'lint.isort.known-first-party = ["six", "mypkg"]'
    )
    assert files(repo) == before  # nothing written into the project or its .venv


def test_commands(tmp_path: Path, tools: dict[str, str]) -> None:
    repo, env = editable(tmp_path, "pip", tools)
    run(["pip", "install", "-q", SOURCE], repo, env)
    [block] = BLOCKS["In the project's environment:"]
    site = next((repo / ".venv" / "lib").glob("python3*/site-packages"))
    for line in block:
        out = run(shlex.split(line), repo, env).stdout
        if line.endswith("status"):
            assert "mypkg" in out
        if line.endswith("refresh"):
            assert (site / "_pep660_static").exists()
        if line.endswith("clean"):
            assert not (site / "_pep660_static").exists()
