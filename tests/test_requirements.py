"""Section 4: the requirements not already covered by every case (support.check covers 1, 2 and 3)."""

import json
import os
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest
from support import SRC, env, files, overlay, probe, setuptools, tool_find, ty_paths

from pep660_static import _startup, build, forward, links
from pep660_static.__main__ import main


def installed(tmp: Path) -> Path:
    """A site-packages folder with one setuptools editable install, overlay built and settled."""
    repo = files(tmp / "repo", {"psix/__init__.py": "", "psix/m.py": ""})
    sp = tmp / "sp"
    sp.mkdir()
    setuptools(sp, "psix", {"psix": f"{repo}/psix"})
    probe(sp, [])
    assert probe(sp, []).stderr == "" and not _startup.stale(str(sp))
    return sp


def generation(sp: Path) -> str:
    return os.readlink(sp / "_pep660_static")


# ---- 4: start-up never fails and prints nothing -------------------------------------------------


def test_errors_are_swallowed_and_previous_state_kept(tmp_path: Path) -> None:
    sp = installed(tmp_path)
    old = generation(sp)
    files(tmp_path / "repo", {"new/__init__.py": ""})
    setuptools(sp, "pnew", {"pnew": f"{tmp_path}/repo/new"})
    # the rebuild fails: a start-up file read before ours breaks its planning step (the same on every system)
    (sp / "000_break.pth").write_text("import pep660_static.resolve; pep660_static.resolve.plan = None\n")
    quiet = probe(sp, ["psix", "pnew"], debug=False)
    assert quiet.stderr == "" and generation(sp) == old
    assert quiet.path.index(str(sp / "_pep660_static/main")) == quiet.path.index(str(sp)) + 1
    assert "Traceback" in probe(sp, [], debug=True).stderr


def test_disable_skips_rebuilding(tmp_path: Path) -> None:
    sp = installed(tmp_path)
    old = generation(sp)
    setuptools(sp, "pnew", {"pnew": f"{tmp_path}/repo/psix"})
    probe(sp, [], PEP660_STATIC_DISABLE="1")
    assert generation(sp) == old and _startup.stale(str(sp))
    probe(sp, [])
    assert generation(sp) != old and "pnew" in overlay(sp)


def test_package_removed_but_startup_files_left(tmp_path: Path) -> None:
    sp = installed(tmp_path)
    script = "import site, sys; site.addsitedir(sys.argv[1]); print(*sys.path, sep='\\n')"
    run = subprocess.run([sys.executable, "-B", "-I", "-S", "-c", script, str(sp)], capture_output=True, text=True, env=env())
    assert run.returncode == 0 and run.stderr == ""  # 00 line: package not found, silent
    assert str(sp / "_pep660_static/main") in run.stdout.splitlines()
    (sp / "00_pep660_static.pth").unlink()  # pip removed the package; the generated 01 file stays
    run = subprocess.run([sys.executable, "-B", "-I", "-S", "-c", script, str(sp)], capture_output=True, text=True, env=env())
    assert run.stderr == "" and str(sp / "_pep660_static/main") not in run.stdout.splitlines()  # not importable by Python
    repo = str(tmp_path / "repo")  # the real folder shown to ty: taken back from Python too
    assert repo not in run.stdout.splitlines() and repo + os.sep not in run.stdout.splitlines()


REAL = """
import importlib, json, site, sys
sys.path.insert(0, sys.argv[2])
site.addsitedir(sys.argv[1])
def where(name):
    try:
        return importlib.import_module(name).__file__
    except ImportError:
        return None
out = {"before": where("helper")}
sys.path.insert(0, sys.argv[3])  # as pytest adds its rootdir, after Python already searched every entry
importlib.invalidate_caches()
out["after"] = where("helper")
print(json.dumps(out))
"""


def test_real_folder_stays_importable_where_python_has_it_for_its_own_reasons(tmp_path: Path) -> None:
    """Only the start-up's own spelling of the folder is hidden: a script's folder, PYTHONPATH or a folder
    added at run time keep working, before and after the start-up."""
    sp = installed(tmp_path)
    repo = tmp_path / "repo"
    files(repo, {"helper.py": ""})
    probe(sp, [])  # rebuild: helper.py is a new name in the package's folder
    assert overlay(sp)["psix"] == "real"
    cmd = [sys.executable, "-B", "-S", "-c", REAL, str(sp), str(SRC), str(repo)]
    run = subprocess.run([*cmd[:2], "-I", *cmd[2:]], capture_output=True, text=True, env=env(), check=True)
    assert json.loads(run.stdout) == {"before": None, "after": str(repo / "helper.py")}
    run = subprocess.run(cmd, capture_output=True, text=True, env=env(PYTHONPATH=str(repo)), check=True)
    assert json.loads(run.stdout) == {"before": str(repo / "helper.py"), "after": str(repo / "helper.py")}


def test_neighbour_added_later_brings_the_link_back(tmp_path: Path) -> None:
    """The folder is watched: a new entry with the name of a standard module makes it unfit, at the next start."""
    sp = installed(tmp_path)
    assert overlay(sp) == {"psix": "real"}
    files(tmp_path / "repo", {"json.py": ""})
    assert _startup.stale(str(sp))
    probe(sp, [])
    assert overlay(sp) == {"psix": "link"}


# ---- 5: start-up is cheap ------------------------------------------------------------------------


def test_fresh_start_imports_nothing_beyond_os_and_sys(tmp_path: Path) -> None:
    sp = installed(tmp_path)
    script = ("import os, sys; sys.path.insert(0, sys.argv[2]); before = set(sys.modules); import pep660_static._startup as s;"
              "s.startup(sys.argv[1]); print(sorted(set(sys.modules) - before))")
    run = subprocess.run([sys.executable, "-B", "-I", "-S", "-c", script, str(sp), str(SRC)], capture_output=True, text=True, env=env())
    assert eval(run.stdout) == ["atexit", "pep660_static", "pep660_static._startup"]
    assert not _startup.stale(str(sp))


# ---- 6: always fresh -----------------------------------------------------------------------------


def test_new_install_and_source_folder_change_rebuild(tmp_path: Path) -> None:
    sp = installed(tmp_path)
    files(tmp_path / "repo", {"other/__init__.py": ""})
    setuptools(sp, "pother", {"pother": f"{tmp_path}/repo/other"})
    assert probe(sp, ["pother"]).stderr == "" and "pother" in overlay(sp)
    # a merged folder's listing is watched
    one = files(tmp_path / "one", {"acme/a.py": ""})
    two = files(tmp_path / "two", {"acme/b.py": ""})
    setuptools(sp, "pacme", {}, {"acme": [f"{one}/acme", f"{two}/acme"]})
    probe(sp, [])
    files(two, {"acme/c.py": ""})
    assert _startup.stale(str(sp))
    probe(sp, [])
    assert (sp / "_pep660_static/main/acme/c.py").exists()
    # uninstall
    (sp / "__editable__.pother-0.1.0.pth").unlink()
    probe(sp, [])
    assert "pother" not in overlay(sp)


def test_file_added_in_linked_package_shows_without_rebuild(tmp_path: Path) -> None:
    sp = installed(tmp_path)
    old = generation(sp)
    files(tmp_path / "repo", {"psix/added.py": ""})
    assert not _startup.stale(str(sp)) and generation(sp) == old
    assert tool_find(ty_paths(sp), "psix.added") is not None


def test_installer_inside_python_is_seen_at_exit(tmp_path: Path) -> None:
    sp = installed(tmp_path)
    files(tmp_path / "repo", {"late/__init__.py": ""})
    script = textwrap.dedent(f"""
        import sys; sys.path.insert(0, {str(SRC)!r})
        import site; site.addsitedir({str(sp)!r})
        sys.path.insert(0, {str(Path(__file__).parent)!r})
        import support, pathlib
        support.setuptools(pathlib.Path({str(sp)!r}), "plate", {{"plate": {str(tmp_path / "repo/late")!r}}})
    """)
    run = subprocess.run([sys.executable, "-B", "-I", "-S", "-c", script], capture_output=True, text=True,
                         env=env(PEP660_STATIC_DEBUG="1"))
    assert run.returncode == 0 and run.stderr == ""
    assert "plate" in overlay(sp)  # rebuilt at exit, before any other start


def test_editor_replacing_a_file_is_seen(tmp_path: Path) -> None:
    one = files(tmp_path / "one", {"acme/a.py": "x = 1\n"})
    two = files(tmp_path / "two", {"acme/b.py": ""})
    sp = tmp_path / "sp"
    sp.mkdir()
    setuptools(sp, "pacme", {}, {"acme": [f"{one}/acme", f"{two}/acme"]})
    probe(sp, [])
    probe(sp, [])
    tmp = one / "acme/a.py.new"
    tmp.write_text("x = 2\n")
    os.replace(tmp, one / "acme/a.py")  # a new file, not the hard link's original inode
    probe(sp, [])
    assert (sp / "_pep660_static/main/acme/a.py").read_text() == "x = 2\n"


# ---- 7: safe under concurrency -------------------------------------------------------------------


def test_concurrent_starts(tmp_path: Path) -> None:
    sp = installed(tmp_path)
    setuptools(sp, "pnew", {"pnew": f"{tmp_path}/repo/psix"})
    script = "import sys; sys.path.insert(0, sys.argv[2]); import site; site.addsitedir(sys.argv[1])"
    cmd = [sys.executable, "-B", "-I", "-S", "-c", script, str(sp), str(SRC)]
    procs = [subprocess.Popen(cmd, stderr=subprocess.PIPE, text=True, env=env(PEP660_STATIC_DEBUG="1")) for _ in range(8)]
    for p in procs:
        _, err = p.communicate()
        assert p.returncode == 0 and err == ""
    assert "pnew" in overlay(sp) and not _startup.stale(str(sp))
    assert len([n for n in os.listdir(sp / "_pep660_static.d") if n.startswith("gen-")]) == 1


def test_locked_rebuild_keeps_previous_result(tmp_path: Path) -> None:
    sp = installed(tmp_path)
    old = generation(sp)
    setuptools(sp, "pnew", {"pnew": f"{tmp_path}/repo/psix"})
    with links.lock(str(sp / "_pep660_static.d/lock")) as locked:
        assert locked
        result = probe(sp, ["psix"])
        assert result.stderr == "" and generation(sp) == old and _startup.stale(str(sp))
        assert str(sp / "_pep660_static/main") in result.path
        assert not build.refresh(str(sp))


# ---- 8: links on every system --------------------------------------------------------------------


def test_link_fallback_chain(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(links, "_symlinks", False)
    src = files(tmp_path / "src", {"f.py": "x", "d/g.py": ""})
    assert links.link(str(src / "f.py"), str(tmp_path / "f.py"))  # hard link: watch the original
    assert os.path.samefile(src / "f.py", tmp_path / "f.py")
    assert not links.link(str(src / "d"), str(tmp_path / "d"))  # junction (simulated)
    monkeypatch.setattr(os, "link", lambda *a: (_ for _ in ()).throw(OSError("cross-device")))
    assert links.link(str(src / "f.py"), str(tmp_path / "copy.py"))  # copy
    assert (tmp_path / "copy.py").read_text() == "x"
    gen1, gen2 = files(tmp_path / "g1", {"a": ""}), files(tmp_path / "g2", {"b": ""})
    links.switch(str(gen1), str(tmp_path / "current"))
    links.switch(str(gen2), str(tmp_path / "current"))
    assert os.listdir(tmp_path / "current") == ["b"]
    links.remove(str(tmp_path / "current"))
    links.remove(str(tmp_path / "d"))
    assert (src / "d/g.py").exists() and (gen2 / "b").exists()  # never followed


def test_symlink_refused_once_is_not_retried(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(links, "_symlinks", True)
    calls: list[str] = []

    def refuse(src: str, dst: str, target_is_directory: bool = False) -> None:
        calls.append(dst)
        raise OSError("privilege not held")

    monkeypatch.setattr(os, "symlink", refuse)
    monkeypatch.setattr(links, "_junction", lambda src, dst: os.mkdir(dst))
    f = files(tmp_path / "src", {"f.py": ""}) / "f.py"
    links.link(str(f), str(tmp_path / "a.py"))
    links.link(str(f), str(tmp_path / "b.py"))
    assert len(calls) == 1 and not links._symlinks


def test_replace_retries_while_file_is_held(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    real, tries = os.replace, []

    def busy(src: str, dst: str) -> None:
        tries.append(src)
        if len(tries) < 3:
            raise PermissionError("in use")
        real(src, dst)

    monkeypatch.setattr(os, "replace", busy)
    links.write(str(tmp_path / "f.pth"), "x\n")
    assert len(tries) == 3 and (tmp_path / "f.pth").read_text() == "x\n"


# ---- 9: the .start entry point finds the right folder ---------------------------------------------


def test_start_entry_point_needs_the_dist_info(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    src = files(tmp_path / "src", {"00_pep660_static.start": "", "pep660_static/__init__.py": ""})
    sp = files(tmp_path / "sp", {"00_pep660_static.start": "", "pep660_static-0.1.0.dist-info/RECORD": ""})
    seen: list[str] = []
    monkeypatch.setattr(_startup, "startup", seen.append)
    monkeypatch.setattr(sys, "path", [str(src), "", str(sp)])
    _startup.start()
    assert seen == [str(sp)]


# ---- 10: command line ----------------------------------------------------------------------------


def test_command_line(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    sp = installed(tmp_path)
    assert main(["status", "--site", str(sp)]) == 0
    assert "state: fresh" in capsys.readouterr().out
    assert main(["refresh", "--site", str(sp)]) == 0
    assert f"folder: {tmp_path / 'repo'}" in capsys.readouterr().out
    assert main(["clean", "--site", str(sp)]) == 0
    generated = {"01_pep660_static.pth", "_pep660_static", "_pep660_static.d"}
    assert not generated & set(os.listdir(sp))
    run = subprocess.run([sys.executable, "-m", "pep660_static", "--site", str(sp)], capture_output=True, text=True,
                         env=env(PYTHONPATH=str(SRC)))
    assert run.returncode == 0 and "state: stale" in run.stdout


# ---- an editor opened above a project: pyright's own question gets the real folder (see _startup.above) ----


def opened_above(tmp: Path) -> tuple[Path, str]:
    """A folder holding a flat-layout project (its package next to a tests/ package) and an app; the overlay
    built. Returns that folder and the overlay root."""
    root = files(tmp / "ws", {"mylib/setup.py": "", "mylib/mylib/__init__.py": "", "mylib/tests/__init__.py": "",
                              "app/main.py": ""})
    sp = tmp / "sp"
    sp.mkdir()
    setuptools(sp, "mylib", {"mylib": f"{root}/mylib/mylib"})
    build.refresh(str(sp))
    return root, str(sp / "_pep660_static")


def test_real_folder_for_an_editor_opened_above_the_project_only(tmp_path: Path) -> None:
    root, home = opened_above(tmp_path)
    assert overlay(tmp_path / "sp") == {"mylib": "link"}  # every other tool, any folder: the link
    assert _startup.above(home, str(root)) == [str(root / "mylib")]
    assert _startup.above(home, str(tmp_path)) == [str(root / "mylib")]  # higher up too
    for where in ("mylib", "mylib/tests", "app"):  # on the project: found there already; elsewhere: never
        assert _startup.above(home, str(root / where)) == []


@pytest.mark.parametrize("where", ["app/tests/helpers.py", "tests/x.py", "app/tests.py", "a/b/c/tests.pyi", "setup.py",
                                   "app/setup/__init__.py"])
def test_no_real_folder_when_one_of_its_names_is_found_in_the_editor_folder(tmp_path: Path, where: str) -> None:
    root, home = opened_above(tmp_path)
    files(root, {where: ""})  # added after the build: decided when pyright asks, nothing to rebuild
    assert _startup.above(home, str(root)) == []


@pytest.mark.parametrize("where", ["env/lib/tests/x.py", ".cache/tests/x.py", "node_modules/tests/x.py",
                                   "app/__pycache__/tests.py", "app/tests_more/x.py", "app/tests.txt"])
def test_names_in_environments_hidden_folders_or_non_modules_do_not_count(tmp_path: Path, where: str) -> None:
    root, home = opened_above(tmp_path)
    files(root, {where: "", "env/pyvenv.cfg": ""})
    assert _startup.above(home, str(root)) == [str(root / "mylib")]


def test_too_large_an_editor_folder_keeps_the_link(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root, home = opened_above(tmp_path)
    monkeypatch.setattr(_startup, "SCAN_LIMIT", 1)  # the folder itself, then app/: one too many
    assert _startup.above(home, str(root)) == []


def test_stub_files_when_one_of_its_names_is_found_in_the_editor_folder(tmp_path: Path) -> None:
    root, home = opened_above(tmp_path)
    files(root, {"app/tests/helpers.py": ""})
    assert _startup.editor_view(home, str(root)) == ([], [(str(root / "mylib"), ["mylib"])])
    assert _startup.editor_view(home, str(root / "app")) == ([], [])  # elsewhere: never


def landing(stub: Path, line: str) -> Path:
    """Where the relative import `from <dots><names> import ...` of `stub` goes."""
    route = line.split()[1]
    dots = len(route) - len(route.lstrip("."))
    return stub.parents[dots - 1].joinpath(*route[dots:].split("."))


def test_stub_files_import_everything_from_the_real_files(tmp_path: Path) -> None:
    real = files(tmp_path / "ws/mylib", {
        "mylib/__init__.py": "from .core import greet\n",
        "mylib/core.py": textwrap.dedent("""\
            import os
            from typing import Any as _Any
            def greet() -> None: ...
            def _private() -> None: ...
            _CONST = 1
            if os.name == "nt":
                def windows() -> None: ...
            """),
        "mylib/listed.py": "__all__ = ['shown']\ndef shown() -> None: ...\ndef unlisted() -> None: ...\n",
        "mylib/sub/deep.py": "",
        "mylib/py.typed": "",
        "mylib/not-a-module/x.py": "",
    })
    sp = tmp_path / "venv/site-packages"
    sp.mkdir(parents=True)
    (folder,) = forward.stubs(str(sp), [(str(real), ["mylib"])])
    stubs = Path(folder)
    assert stubs.is_relative_to(sp)
    made = sorted(str(p.relative_to(stubs)) for p in stubs.rglob("*") if p.is_file())
    assert made == ["mylib/__init__.pyi", "mylib/core.pyi", "mylib/listed.pyi", "mylib/py.typed", "mylib/sub/deep.pyi"]
    core = (stubs / "mylib/core.pyi").read_text().splitlines()
    assert [line.split(" import ")[1] for line in core] == ["*", "_Any as _Any, _private as _private, _CONST as _CONST"]
    assert (stubs / "mylib/listed.pyi").read_text().splitlines()[1].split(" import ")[1] == "__all__ as __all__, unlisted as unlisted"
    for stub, module in (("mylib/core.pyi", "mylib/core"), ("mylib/__init__.pyi", "mylib"), ("mylib/sub/deep.pyi", "mylib/sub/deep")):
        first = (stubs / stub).read_text().splitlines()[0]
        assert landing(stubs / stub, first) == real / module, stub
    assert forward.stubs(str(sp), [(str(real), ["mylib"])]) == [folder]  # unchanged: the same folder
    files(real, {"mylib/core.py": "def _other() -> None: ...\n"})
    (again,) = forward.stubs(str(sp), [(str(real), ["mylib"])])
    assert again != folder and Path(folder).is_dir()  # kept a week: a language server may still read it


def test_no_stub_files_when_a_folder_on_the_way_is_not_a_python_name(tmp_path: Path) -> None:
    real = files(tmp_path / "ws/my-lib", {"mylib/__init__.py": ""})
    sp = tmp_path / "venv/site-packages"
    sp.mkdir(parents=True)
    assert forward.stubs(str(sp), [(str(real), ["mylib"])]) == []  # `from ..my-lib.mylib` is no Python


def test_stub_files_nobody_asked_for_are_removed_after_a_week(tmp_path: Path) -> None:
    real = files(tmp_path / "ws/mylib", {"mylib/__init__.py": ""})
    sp = tmp_path / "sp"
    sp.mkdir()
    (old,) = forward.stubs(str(sp), [(str(real), ["mylib"])])
    os.utime(old, (0, 0))
    files(real, {"mylib/__init__.py": "def _changed() -> None: ...\n"})  # public names need no new stubs
    (new,) = forward.stubs(str(sp), [(str(real), ["mylib"])])
    assert not os.path.exists(old) and os.path.isdir(new)


SYS_PATH = "import json, sys; print(json.dumps(sys.path))"


def test_only_pyright_question_gets_the_real_folder_and_python_never_imports_from_it(
    tmp_path: Path, wheel: Path
) -> None:
    from conftest import install, venv
    from support import venv_python

    root = files(tmp_path / "ws", {"mylib/setup.py": "", "mylib/mylib/__init__.py": "", "mylib/tests/__init__.py": ""})
    sp = venv(root / ".venv")
    python = str(venv_python(root / ".venv"))
    install(Path(python), wheel)
    setuptools(sp, "mylib", {"mylib": f"{root}/mylib/mylib"})
    subprocess.run([python, "-c", ""], check=True, env=env())

    def ask(code: str, cwd: Path) -> subprocess.CompletedProcess[str]:
        return subprocess.run([python, "-c", code], cwd=cwd, capture_output=True, text=True, env=env(), check=False)

    shown, main = str(root / "mylib") + os.sep, str(sp / "_pep660_static/main")
    asked = json.loads(ask(f"orig_sys_path = 0; {SYS_PATH}", root).stdout)  # pyright's one-liner names it
    assert asked.index(shown) == asked.index(main) - 1  # before the link: pyright keeps the first
    assert shown not in json.loads(ask(SYS_PATH, root).stdout)  # any other Python start
    assert shown not in json.loads(ask(f"orig_sys_path = 0; {SYS_PATH}", root / "mylib").stdout)
    run = ask("orig_sys_path = 0; import tests", root)
    assert "ModuleNotFoundError" in run.stderr  # even that process: the folder is for pyright's eyes only
