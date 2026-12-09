"""Used from outside: installed elsewhere, pointed at an environment where pep660-static is not
installed. Every case is also checked this way by support.check (folders before site-packages);
here: finding the environment, writing nothing there, the commands, the real tools."""

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from conftest import install, venv
from support import ROOT, SRC, env, files, setuptools, snapshot, venv_python, venv_site

from pep660_static import outside

TOOLS = ROOT / "tests/integration/.tools/checkers-newest/bin"  # installed by the integration tests


def cli(*args: str, cwd: Path | None = None, **extra: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run([sys.executable, "-m", "pep660_static", *args], capture_output=True, text=True, cwd=cwd,
                          env=env(PYTHONPATH=str(SRC), **extra))  # fmt: skip


@pytest.fixture
def target(tmp_path: Path) -> Path:
    """A project and its venv (pep660-static not installed): a setuptools editable install, a regular
    package in site-packages with an editable copy adding a child (6.3), a flat layout with tests/."""
    sp = venv(tmp_path / "proj/.venv")
    repo = files(tmp_path / "lib", {
        "setup.py": "", "psix/__init__.py": "VALUE = 1\n", "psix/py.typed": "", "tests/__init__.py": "",
        "tests/helpers.py": "", "dupe/__init__.py": "", "dupe/base.py": "BASE = 1\n", "dupe/extra.py": "EXTRA = 1\n",
    })  # fmt: skip
    files(sp, {"dupe/__init__.py": "", "dupe/base.py": "BASE = 1\n", "dupe/py.typed": "", "dupe-1.dist-info/RECORD": ""})
    setuptools(sp, "psix", {"psix": f"{repo}/psix", "dupe": f"{repo}/dupe"})
    files(tmp_path / "proj", {"pyproject.toml": "[project]\nname = 'app'\nversion = '0'\n", "app.py": APP})
    return tmp_path / "proj"


APP = """\
import psix
import dupe.base
import dupe.extra
import tests.helpers

reveal_type(psix.VALUE)
reveal_type(dupe.base.BASE)
reveal_type(dupe.extra.EXTRA)
"""


def test_path_writes_nothing_into_project_or_environment(target: Path, tmp_path: Path) -> None:
    before = snapshot(tmp_path, tmp_path / "cache")
    first = cli("path", "--python", str(target / ".venv"), PEP660_STATIC_CACHE=str(tmp_path / "cache"))
    assert first.returncode == 0 and first.stderr == "", first.stderr
    folders = first.stdout.split()
    assert [Path(f).name for f in folders] == ["before", "main"]
    assert all(f.startswith(str(tmp_path / "cache")) for f in folders)
    assert sorted(os.listdir(folders[1])) == ["dupe-stubs", "psix"]
    assert snapshot(tmp_path, tmp_path / "cache") == before
    gen = os.readlink(Path(folders[0]).parent)
    again = cli("path", PEP660_STATIC_CACHE=str(tmp_path / "cache"), VIRTUAL_ENV="", cwd=target)  # finds .venv
    assert again.stdout == first.stdout and os.readlink(Path(folders[0]).parent) == gen  # fresh: no rebuild
    files(tmp_path / "lib", {"psix2/__init__.py": ""})
    setuptools(venv_site(target / ".venv"), "psix2", {"psix2": f"{tmp_path}/lib/psix2"})
    cli("path", "--python", str(target / ".venv"), PEP660_STATIC_CACHE=str(tmp_path / "cache"))
    assert "psix2" in os.listdir(folders[1])  # rebuilt because something changed


def test_find_python(target: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    python = str(venv_python(target / ".venv"))
    assert outside.find_python(str(target / ".venv")) == python
    assert outside.find_python(python) == python
    monkeypatch.setenv("VIRTUAL_ENV", str(target / ".venv"))
    assert outside.find_python() == python
    monkeypatch.delenv("VIRTUAL_ENV")
    deep = files(target, {"a/b/": ""}) / "a/b"
    monkeypatch.chdir(deep)
    assert outside.find_python() == python
    monkeypatch.chdir(tmp_path)
    assert outside.find_python() in {shutil.which("python3"), shutil.which("python")}


def test_base_python_target(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PEP660_STATIC_CACHE", str(tmp_path / "cache"))
    base = getattr(sys, "_base_executable", sys.executable)
    assert outside.folders(base) == [] or all(str(tmp_path) in f for f in outside.folders(base))


def test_uses_the_result_of_a_first_way_install(target: Path, tmp_path: Path, wheel: Path) -> None:
    install(venv_python(target / ".venv"), wheel)
    subprocess.run([str(venv_python(target / ".venv")), "-c", ""], check=True, env=env())
    folders = cli("path", "--python", str(target / ".venv"), PEP660_STATIC_CACHE=str(tmp_path / "cache")).stdout.split()
    assert folders and all(os.path.join("site-packages", "_pep660_static") in f for f in folders) and not (tmp_path / "cache").exists()


def test_a_first_way_install_never_started_is_built_by_starting_it(target: Path, tmp_path: Path, wheel: Path) -> None:
    install(venv_python(target / ".venv"), wheel)  # no Python start since: nothing built yet
    folders = cli("path", "--python", str(target / ".venv"), PEP660_STATIC_CACHE=str(tmp_path / "cache")).stdout.split()
    assert folders and all(os.path.join("site-packages", "_pep660_static") in f for f in folders) and not (tmp_path / "cache").exists()
    assert any(os.listdir(f) for f in folders)


def test_hook_imports_checked_against_the_target(target: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PEP660_STATIC_CACHE", str(tmp_path / "cache"))
    sp = venv_site(target / ".venv")
    finder = sp / "__editable___psix_0_1_0_finder.py"
    finder.write_text("import pytest\n" + finder.read_text())  # installed where the tests run, not in the target
    assert "pytest" in sys.modules
    main = outside.folders(outside.find_python(str(target / ".venv")))[-1]
    assert os.listdir(main) == []


def test_command_lines(target: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PEP660_STATIC_CACHE", str(tmp_path / "cache"))
    monkeypatch.setenv("PYTHONPATH", "/keep")
    py = str(venv_python(target / ".venv"))
    before, main = outside.folders(py)
    cmd, _ = outside.command(["ty", "check", "app.py"], py)
    assert cmd == ["ty", "check", "--extra-search-path", before, "--extra-search-path", main, "--python", py, "app.py"]
    cmd, e = outside.command(["pyright", "app.py"], py)
    assert cmd == ["pyright", "app.py", "--pythonpath", py] and e["PYTHONPATH"] == os.pathsep.join([before, main, "/keep"])
    cmd, e = outside.command(["mypy", "--python-executable", py, "app.py"], py)
    assert cmd == ["mypy", "--python-executable", py, "app.py"] and e["PYTHONPATH"].startswith(before)


# ---- the real tools (the newest set of tests/integration/tools.toml; skipped without them) -------

tools = pytest.mark.skipif(not TOOLS.is_dir(), reason="run the integration tests once to install the tools")


@tools
@pytest.mark.parametrize("tool", ["ty", "pyright", "basedpyright", "mypy"])
def test_real_tool(tool: str, target: Path, tmp_path: Path) -> None:
    args = {"ty": ["check", "app.py"], "mypy": ["--no-incremental", "--cache-dir", str(tmp_path / "mypy"), "app.py"]}
    cmd = [str(TOOLS / tool), *args.get(tool, ["app.py"])]
    extra = {"PEP660_STATIC_CACHE": str(tmp_path / "cache"), "PYRIGHT_PYTHON_CACHE_DIR": str(tmp_path / "pyright-cache"),
             "NO_COLOR": "1"}  # fmt: skip
    plain = subprocess.run(cmd, cwd=target, capture_output=True, text=True, env=env(VIRTUAL_ENV=str(target / ".venv"), **extra))
    assert "psix" in plain.stdout  # without pep660-static: psix cannot be resolved
    # pyright runs the environment's interpreter in isolated mode, which writes the bytecode of its .pth
    # hooks into site-packages, with or without pep660-static (the tool's own doing): not compared
    pycache = venv_site(target / ".venv") / "__pycache__"
    pycache.mkdir(exist_ok=True)
    before = snapshot(tmp_path, tmp_path / "cache", tmp_path / "mypy", pycache)
    run = cli("run", "--python", str(target / ".venv"), "--", *cmd, cwd=target, **extra)
    out = run.stdout + run.stderr
    assert snapshot(tmp_path, tmp_path / "cache", tmp_path / "mypy", pycache) == before
    unresolved = [line for line in out.splitlines() if any(n in line for n in ("psix", "dupe")) and "error" in line.lower()]
    assert not unresolved, out
    assert "tests" in out  # the library's tests/ is not installed: still unresolved
    assert "Unknown" not in out and "Any" not in out, out  # the revealed types are known
