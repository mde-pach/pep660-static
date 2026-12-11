"""Used from outside: installed elsewhere, pointed at an environment where pep660-static is not
installed. Every case is also checked this way by support.check (folders before site-packages);
here: finding the environment, writing nothing there, the commands, the real tools."""

import hashlib
import os
import shutil
import subprocess
import sys
import time
from contextlib import AbstractContextManager
from pathlib import Path

import pytest
from conftest import UV, install, venv
from support import (
    ROOT,
    SRC,
    env,
    files,
    real_folders,
    setuptools,
    snapshot,
    venv_python,
    venv_site,
)

from pep660_static import __main__, links, outside
from pep660_static._startup import DATA

TOOLS = ROOT / "tests/integration/.tools/checkers-newest/bin"  # installed by the integration tests


def cli(*args: str, cwd: Path | None = None, **extra: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run([sys.executable, "-m", "pep660_static", *args], capture_output=True, text=True, cwd=cwd,
                          env=env(PYTHONPATH=str(SRC), **extra))


@pytest.fixture
def target(tmp_path: Path) -> Path:
    """A project and its venv (pep660-static not installed): a setuptools editable install, a regular
    package in site-packages with an editable copy adding a child (6.3), a flat layout with tests/."""
    sp = venv(tmp_path / "proj/.venv")
    repo = files(tmp_path / "lib", {
        "setup.py": "", "psix/__init__.py": "VALUE = 1\n", "psix/py.typed": "", "tests/__init__.py": "",
        "tests/helpers.py": "", "dupe/__init__.py": "", "dupe/base.py": "BASE = 1\n", "dupe/extra.py": "EXTRA = 1\n",
    })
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
    shown = outside.folders(base)  # the overlay in our cache; real folders are the projects' own
    real = [f for home in (tmp_path / "cache").iterdir() if home.is_dir() for f in real_folders(home)]
    assert all(str(tmp_path) in f or f in real for f in shown)


def test_installed_in_the_environment_too_builds_its_own_copy(target: Path, tmp_path: Path, wheel: Path) -> None:
    """pep660-static also installed in the environment, never started there: path neither starts that Python
    nor uses that copy (kept up to date only by those starts, maybe by another version): it builds its own."""
    install(venv_python(target / ".venv"), wheel)
    before = snapshot(target / ".venv")
    out = cli("path", "--python", str(target / ".venv"), PEP660_STATIC_CACHE=str(tmp_path / "cache"))
    folders = out.stdout.split()
    assert out.returncode == 0 and folders and all(f.startswith(str(tmp_path / "cache")) for f in folders), out.stderr
    assert snapshot(target / ".venv") == before  # its start-up never ran: nothing built there


def test_interpreter_answers_are_kept(target: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The target's Python runs once; again only when the interpreter, its venv or the question changes."""
    monkeypatch.setenv("PEP660_STATIC_CACHE", str(tmp_path / "cache"))
    python = str(venv_python(target / ".venv"))
    first = outside._info(python)
    asked = []

    def run(*args: object, **kwargs: object) -> object:
        asked.append(args)
        raise RuntimeError("asked")

    with monkeypatch.context() as m:
        m.setattr(subprocess, "run", run)
        assert outside._info(python) == first and outside.folders(python) and not asked  # no Python started
        cfg = target / ".venv" / "pyvenv.cfg"
        os.utime(cfg, ns=(cfg.stat().st_atime_ns, cfg.stat().st_mtime_ns + 10**9))  # the venv was made again
        with pytest.raises(RuntimeError):
            outside._info(python)
    assert outside._info(python) == first  # asked again, kept again
    monkeypatch.setattr(outside, "INFO", outside.INFO + "\n# another question\n")
    with monkeypatch.context() as m:
        m.setattr(subprocess, "run", run)
        with pytest.raises(RuntimeError):
            outside._info(python)
    with pytest.raises(outside.NoEnvironment):  # a failure is not kept
        outside._info(str(tmp_path / "missing"))
    with pytest.raises(outside.NoEnvironment):
        outside._info(str(tmp_path / "missing"))


def test_hook_imports_checked_against_the_target(target: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PEP660_STATIC_CACHE", str(tmp_path / "cache"))
    sp = venv_site(target / ".venv")
    finder = sp / "__editable___psix_0_1_0_finder.py"
    finder.write_text("import pytest\n" + finder.read_text())  # installed where the tests run, not in the target
    assert "pytest" in sys.modules
    assert outside.folders(outside.find_python(str(target / ".venv"))) == []  # the finder cannot be read: nothing


def test_path_prints_nothing_when_nothing_is_added(tmp_path: Path) -> None:
    venv(tmp_path / "proj/.venv")  # no editable install
    out = cli("path", "--python", str(tmp_path / "proj/.venv"), PEP660_STATIC_CACHE=str(tmp_path / "cache"))
    assert (out.returncode, out.stdout, out.stderr) == (0, "", "")


def no_python(tmp_path: Path) -> dict[str, str]:
    """A place with no environment: no VIRTUAL_ENV, no .venv above, no python on PATH."""
    return {"VIRTUAL_ENV": "", "PATH": str(files(tmp_path / "empty-bin", {"x": ""}).parent / "empty-bin"),
            "PEP660_STATIC_CACHE": str(tmp_path / "cache")}


@pytest.mark.parametrize("args", [["path"], ["path", "--for", "ruff"]])
def test_path_without_environment_prints_nothing(args: list[str], tmp_path: Path) -> None:
    here = files(tmp_path / "work", {"a.py": ""})
    out = cli(*args, cwd=here, **no_python(tmp_path))  # discovery finds nothing: the tool runs as without us
    assert (out.returncode, out.stdout) == (0, "") and "no Python environment found" in out.stderr
    out = cli(*args, cwd=here, **no_python(tmp_path) | {"VIRTUAL_ENV": str(tmp_path / "work")})  # no interpreter in it
    assert (out.returncode, out.stdout) == (0, "") and "no Python interpreter" in out.stderr
    broken = files(tmp_path / "broken/.venv", {"bin/python3": "", "Scripts/python.exe": ""}).parent  # not runnable
    out = cli(*args, cwd=broken, **no_python(tmp_path))
    assert (out.returncode, out.stdout) == (0, "") and "does not run" in out.stderr
    for named in (str(tmp_path / "missing"), str(tmp_path / "work"), str(broken / ".venv")):  # named: an error
        out = cli(*args, "--python", named, cwd=here, **no_python(tmp_path))
        assert (out.returncode, out.stdout) == (1, ""), out.stderr


def test_run_without_environment_runs_the_tool_unchanged(tmp_path: Path) -> None:
    tool = [sys.executable, "-c", "import os, sys; print(os.environ.get('PYTHONPATH')); sys.exit(3)"]
    out = cli("run", "--", *tool, cwd=tmp_path, **no_python(tmp_path))
    assert (out.returncode, out.stdout.strip()) == (3, str(SRC)) and "no Python environment found" in out.stderr
    out = cli("run", "--python", str(tmp_path / "missing"), "--", *tool, cwd=tmp_path, **no_python(tmp_path))
    assert (out.returncode, out.stdout) == (1, "")  # named and missing: the tool does not run
    out = cli("run", "--", str(tmp_path / "no-such-tool"), cwd=tmp_path, **no_python(tmp_path))
    assert out.returncode == 127 and "cannot run" in out.stderr


def test_find_ruff_prefers_the_environment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    python = str(venv_python(tmp_path / ".venv")) if venv(tmp_path / ".venv") else ""
    own = os.path.join(os.path.dirname(python), "ruff.exe" if sys.platform == "win32" else "ruff")
    elsewhere = files(tmp_path / "other", {"ruff": "", "ruff.exe": ""}) / ("ruff.exe" if sys.platform == "win32" else "ruff")
    elsewhere.chmod(0o755)
    monkeypatch.setenv("PATH", str(elsewhere.parent))
    assert os.path.normcase(outside.find_ruff(python)) == os.path.normcase(str(elsewhere))  # none in the env: PATH
    Path(own).write_text("")
    assert outside.find_ruff(python) == own  # the env's: what `uv run ruff` runs


def test_ruff_settings_unreadable(tmp_path: Path) -> None:
    say = [sys.executable, "-c", "import sys; print(sys.argv[1:])"]  # runs, exits 0, prints no settings
    fail = [sys.executable, "-c", "raise SystemExit(2)"]
    for argv in (say, fail, [str(tmp_path / "no-ruff")]):
        with pytest.raises(outside.NoRuffSettings):
            outside.ruff_settings(argv)
    target = venv(tmp_path / "proj/.venv").parent  # an environment, but no ruff anywhere
    out = cli("path", "--for", "ruff", cwd=target.parent, **no_python(tmp_path) | {"VIRTUAL_ENV": str(target)})
    assert (out.returncode, out.stdout) == (0, "") and "ruff" in out.stderr  # nothing that would replace the setting
    out = cli("path", "--for", "ruff", "--", str(tmp_path / "no-ruff"), "check", cwd=target.parent, **no_python(tmp_path))
    assert (out.returncode, out.stdout) == (1, "")  # a command given: an error
    assert cli("path", "--", "ruff", "check").returncode == 2  # a command only with --for ruff
    assert cli("path", "--for", "ruff", "--", "ruff", "format").returncode == 2  # and only ruff check


def held(home: str) -> AbstractContextManager[bool]:
    """The rebuild lock of an overlay home, as another process rebuilding it would hold it."""
    os.makedirs(os.path.join(home, DATA), exist_ok=True)
    return links.lock(os.path.join(home, DATA, "lock"))


def cache_home(python: str, cache: Path) -> str:
    sitedir = outside._info(python)["sitedirs"][0]
    return os.path.join(cache, hashlib.sha256(sitedir.encode()).hexdigest()[:16])


def test_path_waits_for_a_rebuild_by_another_process(target: Path, tmp_path: Path) -> None:
    """Two tools starting together on a fresh cache: the second waits for the first's result, never answers
    "nothing to add" from an overlay not built yet."""
    python = str(venv_python(target / ".venv"))
    with held(cache_home(python, tmp_path / "cache")) as locked:
        assert locked
        cmd = [sys.executable, "-m", "pep660_static", "path", "--python", python]
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                env=env(PYTHONPATH=str(SRC), PEP660_STATIC_CACHE=str(tmp_path / "cache")))
        time.sleep(2)
        assert proc.poll() is None  # waiting
    out, err = proc.communicate(timeout=60)
    assert proc.returncode == 0 and [Path(f).name for f in out.split()] == ["before", "main"], err


def test_path_fails_when_the_rebuild_by_another_process_does_not_end(
    target: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("PEP660_STATIC_CACHE", str(tmp_path / "cache"))
    monkeypatch.setattr(outside, "WAIT", 0.5)
    python = str(venv_python(target / ".venv"))
    with held(cache_home(python, tmp_path / "cache")):
        with pytest.raises(outside.Busy):
            outside.folders(python)
        assert __main__.main(["path", "--python", python]) == 1
        assert __main__.main(["run", "--python", python, "--", sys.executable, "-c", ""]) == 1
    out = capsys.readouterr()
    assert out.out == "" and "still rebuilding" in out.err
    assert outside.folders(python)  # released: built


def old_python() -> str:
    """A Python older than 3.10 (no sys.stdlib_module_names), found by uv; CI installs it."""
    found = subprocess.run([UV, "python", "find", "3.8"], capture_output=True, text=True, check=False, env=env())
    if found.returncode:
        if os.environ.get("CI"):
            pytest.fail("CI installs Python 3.8 for this test")
        pytest.skip("no Python 3.8: uv python install 3.8")
    return found.stdout.strip()


def test_target_older_than_python_3_10(tmp_path: Path) -> None:
    """Only the target runs a small script: an environment on Python 3.8 is served like any other."""
    subprocess.run([UV, "venv", "-q", "--python", old_python(), str(tmp_path / "old/.venv")], check=True, env=env())
    sp = venv_site(tmp_path / "old/.venv")
    assert "python3.8" in str(sp) or sys.platform == "win32"
    repo = files(tmp_path / "lib", {"setup.py": "", "psix/__init__.py": "VALUE = 1\n", "psix/py.typed": ""})
    setuptools(sp, "psix", {"psix": f"{repo}/psix"})
    out = cli("path", "--python", str(tmp_path / "old/.venv"), PEP660_STATIC_CACHE=str(tmp_path / "cache"))
    assert out.returncode == 0, out.stderr
    assert out.stdout.split()[-1] == str(repo) and "psix" in os.listdir(repo)
    stdlib = outside._info(str(venv_python(tmp_path / "old/.venv")))["stdlib"]
    assert {"os", "asyncio", "sys", "distutils", "imp"} <= set(stdlib)  # read from its own library folders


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
             "NO_COLOR": "1"}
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


# ---- ruff: it never reads the environment, so it is given the project's editable names ----------

SORTED = """\
import os

import pmine
import pytest

from mylib import f

print(os, pytest, pmine, f)
"""


@pytest.fixture
def ruff_project(tmp_path: Path) -> Path:
    """A project whose package `mylib` is in lib/ (not a ruff source root), installed editable, plus an editable
    dependency `pmine` worked on outside the project and an editable checkout inside the project's .venv."""
    proj = files(tmp_path / "proj", {"pyproject.toml": "[project]\nname = 'mylib'\nversion = '0'\n",
                                     "lib/__init__.py": "def f() -> None: ...\n", "app.py": SORTED})
    sp = venv(proj / ".venv")
    dep = files(tmp_path / "elsewhere", {"pmine/__init__.py": ""})
    vcs = files(proj / ".venv/src/pvcs", {"pvcs/__init__.py": ""})
    setuptools(sp, "mylib", {"mylib": f"{proj}/lib"})
    setuptools(sp, "pmine", {"pmine": f"{dep}/pmine"})
    setuptools(sp, "pvcs", {"pvcs": f"{vcs}/pvcs"})
    return proj


def test_own_names_are_the_editable_packages_inside_the_project(ruff_project: Path) -> None:
    python = outside.find_python(str(ruff_project / ".venv"))
    assert outside.own_names(python, str(ruff_project)) == {"mylib"}  # pmine: elsewhere; pvcs: in .venv


def ruff(cmd: list[str], cwd: Path) -> str:
    """The file after ruff's import sorting fix (I001)."""
    subprocess.run([*cmd, "--no-cache", "--select", "I001", "--fix", "app.py"], cwd=cwd, capture_output=True, env=env())
    return (cwd / "app.py").read_text()


@tools
def test_ruff_sorts_as_with_the_setting_written_by_hand(ruff_project: Path) -> None:
    plain = ruff([str(TOOLS / "ruff"), "check"], ruff_project)
    assert plain != SORTED  # alone, ruff calls mylib third-party and merges it into pytest's group
    (ruff_project / "app.py").write_text(SORTED)
    by_hand = ruff([str(TOOLS / "ruff"), "check", "--config", 'lint.isort.known-first-party = ["mylib"]'], ruff_project)
    (ruff_project / "app.py").write_text(SORTED)
    through = ruff([sys.executable, "-m", "pep660_static", "run", "--python", str(ruff_project / ".venv"), "--",
                    str(TOOLS / "ruff"), "check"], ruff_project)
    assert through == by_hand == SORTED  # pmine, edited elsewhere, stays with the third-party packages


@tools
def test_ruff_keeps_the_project_settings(ruff_project: Path) -> None:
    pyproject = ruff_project / "pyproject.toml"
    pyproject.write_text(pyproject.read_text() + '[tool.ruff.lint.isort]\nknown-first-party = ["other*"]\n'
                         'known-third-party = ["pmine"]\n')
    cmd = [str(TOOLS / "ruff"), "check", str(ruff_project / "app.py")]
    python = outside.find_python(str(ruff_project / ".venv"))
    old = os.getcwd()
    try:
        os.chdir(ruff_project / "lib")  # ruff's project root is the folder of its configuration file
        config = outside.ruff_config(cmd, python)
    finally:
        os.chdir(old)
    assert config == 'lint.isort.known-first-party = ["other*", "mylib"]'
    out = cli("path", "--for", "ruff", "--python", str(ruff_project / ".venv"), cwd=ruff_project,
              PATH=f"{TOOLS}{os.pathsep}{os.environ['PATH']}")
    assert out.stdout.strip() == config, out.stderr


@tools
def test_ruff_nothing_to_add_prints_nothing(ruff_project: Path) -> None:
    pyproject = ruff_project / "pyproject.toml"
    pyproject.write_text(pyproject.read_text() + '[tool.ruff.lint.isort]\nknown-first-party = ["mylib"]\n')
    env_path = {"PATH": f"{TOOLS}{os.pathsep}{os.environ['PATH']}"}
    out = cli("path", "--for", "ruff", "--python", str(ruff_project / ".venv"), cwd=ruff_project, **env_path)
    assert (out.returncode, out.stdout, out.stderr) == (0, "", "")
    by_hand = ruff([str(TOOLS / "ruff"), "check"], ruff_project)
    (ruff_project / "app.py").write_text(SORTED)
    assert ruff([str(TOOLS / "ruff"), "check", "--config", out.stdout], ruff_project) == by_hand == SORTED  # --config ""
    python = outside.find_python(str(ruff_project / ".venv"))
    assert outside.command([str(TOOLS / "ruff"), "check"], python)[0] == [str(TOOLS / "ruff"), "check"]


@tools
def test_ruff_read_is_the_command_given(ruff_project: Path) -> None:
    out = cli("path", "--for", "ruff", "--python", str(ruff_project / ".venv"), "--", str(TOOLS / "ruff"), "check",
              cwd=ruff_project, PATH=os.path.dirname(sys.executable))  # no ruff on PATH
    assert (out.returncode, out.stdout.strip()) == (0, 'lint.isort.known-first-party = ["mylib"]'), out.stderr


def known(cmd: list[str], cwd: Path) -> dict[str, str]:
    """The sections ruff gives names, as it resolves them for this command."""
    out = subprocess.run([*cmd, "--show-settings"], cwd=cwd, capture_output=True, text=True, check=True, env=env())
    return {m.group(1): m.group(2) for line in out.stdout.splitlines() if (m := outside.KNOWN.match(line))}


@tools
def test_ruff_keeps_settings_given_on_the_command_line(ruff_project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A caller adding its own configuration file (Forge's layer) or its own value of the same setting: the
    value pep660-static gives keeps them, through path given the command, and through run."""
    (ruff_project / "layer.toml").write_text('[lint.isort]\nknown-first-party = ["six"]\n')
    ruff_cmd = [str(TOOLS / "ruff"), "check", "--config", "layer.toml"]
    venv_arg = ["--python", str(ruff_project / ".venv")]
    out = cli("path", "--for", "ruff", *venv_arg, "--", *ruff_cmd, cwd=ruff_project)
    assert out.stdout.strip() == 'lint.isort.known-first-party = ["six", "mylib"]', out.stderr
    final = {"six": "FirstParty", "mylib": "FirstParty"}
    assert known([*ruff_cmd, "--config", out.stdout.strip()], ruff_project) == final
    bare = cli("path", "--for", "ruff", *venv_arg, cwd=ruff_project, PATH=f"{TOOLS}{os.pathsep}{os.environ['PATH']}")
    assert known([*ruff_cmd, "--config", bare.stdout.strip()], ruff_project) == {"mylib": "FirstParty"}  # the gap
    python = outside.find_python(str(ruff_project / ".venv"))
    monkeypatch.chdir(ruff_project)  # where run is started
    assert known(outside.command(ruff_cmd, python)[0], ruff_project) == final
    inline = [str(TOOLS / "ruff"), "check", "--config", 'lint.isort.known-first-party = ["six"]']
    assert known(outside.command(inline, python)[0], ruff_project) == final  # ruff keeps the first override: ours


def test_ruff_format_and_other_tools_unchanged(ruff_project: Path) -> None:
    python = outside.find_python(str(ruff_project / ".venv"))
    assert outside.command(["ruff", "format", "app.py"], python)[0] == ["ruff", "format", "app.py"]


def test_pyright_run_from_above_the_project_gets_its_real_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = files(tmp_path / "ws", {"lib/setup.py": "", "lib/mlib/__init__.py": "", "lib/tests/__init__.py": "",
                                 "app/x.py": ""})
    setuptools(venv(ws / "app/.venv"), "mlib", {"mlib": f"{ws}/lib/mlib"})
    python = outside.find_python(str(ws / "app/.venv"))
    lib = str(ws / "lib")  # mlib next to a tests/ package: a link, except for pyright run from above it
    assert lib not in outside.folders(python)
    dirs = outside.folders(python, str(ws))
    main = next(d for d in dirs if d.endswith(os.path.join("_pep660_static", "main")))
    assert dirs.index(lib) == dirs.index(main) - 1  # before the link: pyright keeps the first
    assert lib not in outside.folders(python, str(ws / "app"))  # run from elsewhere: never
    monkeypatch.chdir(ws)
    for tool, given in (("pyright", True), ("basedpyright", True), ("mypy", False), ("ty", False)):
        cmd, e = outside.command([tool, "x.py"], python)
        assert (lib in e.get("PYTHONPATH", "").split(os.pathsep) or lib in cmd) is given, tool
