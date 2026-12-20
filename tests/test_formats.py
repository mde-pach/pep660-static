"""Section 6.1: every editable-install format, read as data."""

import os
import subprocess
import sys
from pathlib import Path

from support import SRC, check, dist, editables, env, files, meson, meson_plan, overlay, probe, setuptools, skbuild

from pep660_static import discover


def test_setuptools_lenient(tmp_path: Path) -> None:
    repo = files(
        tmp_path / "repo",
        {
            "psix/__init__.py": "",
            "psix/mod.py": "",
            "psix/sub/__init__.py": "",
            "code/impl/__init__.py": "",
            "code/impl/inner.py": "",
            "solo.py": "",
            "lib/acme/a.py": "",
            "plugins/acme/b.py": "",
            "x/__init__.py": "",
            "x/m.py": "",
            "tests/__init__.py": "",
            "tests/helpers.py": "",
        },
    )
    sp = tmp_path / "sp"
    sp.mkdir()
    r = str(repo)
    setuptools(
        sp,
        "psix",
        {
            "psix": f"{r}/psix",
            "pthree": f"{r}/code/impl",
            "solo": f"{r}/solo",
            "org.my.x": f"{r}/x",
            "ghost": f"{r}/none",
        },
        {"acme": [f"{r}/lib/acme", f"{r}/plugins/acme"], "org": [], "org.my": []},
    )
    names = [
        "psix",
        "psix.mod",
        "psix.sub",
        "pthree",
        "pthree.inner",
        "solo",
        "acme",
        "acme.a",
        "acme.b",
        "org",
        "org.my",
        "org.my.x",
        "org.my.x.m",
        "ghost",
        "tests",
        "tests.helpers",
    ]
    shown = check(tmp_path, names)
    assert shown == {"psix": "link", "pthree": "link", "solo.py": "link", "acme": "folder", "org": "folder"}
    # a mapped path created later shows at the next start
    files(repo, {"none/__init__.py": ""})
    assert probe(sp, ["ghost"]).stderr == ""
    assert "ghost" in overlay(sp)


def test_setuptools_compat_and_strict_are_path_lines(tmp_path: Path) -> None:
    repo = files(tmp_path / "repo", {"pyproject.toml": "", "psix/__init__.py": "", "tests/__init__.py": ""})
    strict = files(tmp_path / "repo/build/__editable__.pstrict", {"pstrict/__init__.py": ""})
    sp = tmp_path / "sp"
    sp.mkdir()
    dist(sp, "psix", "__editable__.psix-0.1.0.pth", [str(repo)], top_level=["psix"])
    dist(sp, "pstrict", "__editable__.pstrict-0.1.0.pth", [str(strict)])
    # tools already read path lines: nothing to add; the root's tests/ is importable by Python too
    assert check(tmp_path, ["psix", "pstrict", "tests"]) == {}


def test_editables(tmp_path: Path) -> None:
    repo = files(tmp_path / "repo", {"src/peight/__init__.py": "", "src/peight/core.py": "", "src/solo.py": ""})
    sp = tmp_path / "sp"
    sp.mkdir()
    editables(sp, "peight", {"peight": f"{repo}/src/peight/__init__.py", "solo": f"{repo}/src/solo.py"})
    assert check(tmp_path, ["peight", "peight.core", "solo"]) == {"peight": "link", "solo.py": "link"}


def test_editables_without_its_runtime_shows_nothing(tmp_path: Path) -> None:
    repo = files(tmp_path / "repo", {"src/peight/__init__.py": ""})
    sp = tmp_path / "sp"
    sp.mkdir()
    editables(sp, "peight", {"peight": f"{repo}/src/peight/__init__.py"}, runtime=False)
    assert check(tmp_path, ["peight"], stderr_ok=True) == {}


def test_scikit_build_core(tmp_path: Path) -> None:
    repo = files(tmp_path / "repo", {"src/pskg/__init__.py": "", "src/pskg/core.py": "", "src/pskg/extra.py": ""})
    sp = files(tmp_path / "sp", {"pskg/gen.py": "", "pskg/_impl.cpython-312-darwin.so": ""})
    native = f"pskg/_native{SO}"
    files(sp, {native: ""})
    src = f"{repo}/src/pskg"
    skbuild(
        sp,
        "pskg",
        {"pskg": f"{src}/__init__.py", "pskg.core": f"{src}/core.py"},
        {"pskg.gen": "pskg/gen.py", "pskg._native": native, "pskg.fast": f"pskg/_slow{SO}"},
        {"pskg": [src, "pskg"]},
        folder_line=f"{repo}/gen-folder",
    )
    files(sp, {f"pskg/_slow{SO}": ""})
    files(repo, {"gen-folder/pskg_helper.py": ""})
    shown = check(tmp_path, ["pskg", "pskg.core", "pskg.gen", "pskg.extra", "pskg._native", "pskg.fast", "pskg_helper"])
    assert shown == {"pskg": "folder"}
    entries = sorted(os.listdir(sp / "_pep660_static/main/pskg"))
    assert entries == sorted(
        [
            "__init__.py",
            "core.py",
            "extra.py",
            "gen.py",
            f"_native{SO}",
            f"fast{SO}",
            f"_slow{SO}",
            "_impl.cpython-312-darwin.so",
        ]
    )


SO = next(s for s in __import__("importlib.machinery").machinery.EXTENSION_SUFFIXES if s.count(".") > 1)


def test_meson_python(tmp_path: Path) -> None:
    repo = files(
        tmp_path / "repo",
        {
            "src/pmeson/__init__.py": "",
            "src/pmeson/core.py": "",
            "src/pmeson/py.typed": "",
            "src/pmeson/data/__init__.py": "",
            "src/pmeson/data/x.py": "",
        },
    )
    build = tmp_path / "repo/build/cp312"
    files(build, {f"_fast{SO}": ""})
    sp = tmp_path / "sp"
    sp.mkdir()
    meson(sp, "pmeson", {"pmeson"}, build)
    names = ["pmeson", "pmeson.core", "pmeson._fast", "pmeson.data", "pmeson.data.x"]
    assert check(tmp_path, names) == {}  # before the first build there is no plan: nothing shown
    src = f"{repo}/src/pmeson"
    meson_plan(
        build,
        {
            "sources": {
                f"{src}/__init__.py": {"destination": "{py_purelib}/pmeson/__init__.py"},
                f"{src}/core.py": {"destination": "{py_purelib}/pmeson/core.py"},
                f"{src}/py.typed": {"destination": "{py_purelib}/pmeson/py.typed"},
                f"{src}/core.py ": {"destination": "{datadir}/elsewhere.py"},
            },
            "targets": {f"{build}/_fast{SO}": {"destination": f"{{py_platlib}}/pmeson/_fast{SO}"}},
            "install_subdirs": {f"{src}/data": {"destination": "{py_purelib}/pmeson/data"}},
        },
    )
    assert check(tmp_path, names) == {"pmeson": "folder"}
    assert sorted(os.listdir(sp / "_pep660_static/main/pmeson")) == [
        "__init__.py",
        f"_fast{SO}",
        "core.py",
        "data",
        "py.typed",
    ]


def test_maturin_path_line(tmp_path: Path) -> None:
    repo = files(
        tmp_path / "repo", {"pyproject.toml": "", "python/pmat/__init__.py": "", f"python/pmat/_native{SO}": ""}
    )
    sp = tmp_path / "sp"
    sp.mkdir()
    dist(sp, "pmat", "pmat.pth", [f"{repo}/python"])
    assert check(tmp_path, ["pmat", "pmat._native"]) == {}


def test_path_line_names(tmp_path: Path) -> None:
    """Names a path line provides: declared Import-Name, top_level.txt, normalized name, dedicated folder."""
    root = files(tmp_path / "a", {"pyproject.toml": "", "pa/__init__.py": "", "other/__init__.py": ""})
    top = files(tmp_path / "b", {"setup.py": "", "pb/__init__.py": ""})
    plain = files(tmp_path / "c", {"setup.cfg": "", "my_dist/__init__.py": ""})
    src = files(
        tmp_path / "d/src", {"pd/__init__.py": "", "pd2.py": "", "pd-stubs/__init__.pyi": "", "not-a-name/": ""}
    )
    sp = tmp_path / "sp"
    sp.mkdir()
    a = dist(sp, "pa", "pa.pth", [str(root)], metadata="Import-Name: pa\nImport-Namespace: org.ns; private")
    b = dist(sp, "pb", "pb.pth", [str(top)], top_level=["pb"])
    c = dist(sp, "My.Dist", "c.pth", [str(plain)])
    d = dist(sp, "pd", "d.pth", [str(src)])
    s = discover.scan(str(sp))
    assert s.names == {"pa", "org", "pb", "my_dist", "pd", "pd2", "pd-stubs"}
    assert {a.name, b.name, c.name, d.name} <= set(os.listdir(sp))


def test_hand_written_pth_is_left_alone(tmp_path: Path) -> None:
    folder = files(tmp_path / "mine", {"mymod/__init__.py": ""})
    sp = tmp_path / "sp"
    sp.mkdir()
    (sp / "custom.pth").write_text(f"{folder}\n")
    assert discover.scan(str(sp)).names == set()
    assert check(tmp_path, ["mymod"]) == {}


def test_legacy_develop_egg_link(tmp_path: Path) -> None:
    repo = files(tmp_path / "repo", {"setup.py": "", "psix/__init__.py": "", "psix.egg-info/top_level.txt": "psix\n"})
    sp = tmp_path / "sp"
    sp.mkdir()
    (sp / "psix.egg-link").write_text(f"{repo}\n.\n")
    (sp / "easy-install.pth").write_text(f"{repo}\n")
    assert discover.scan(str(sp)).names == {"psix"}
    assert check(tmp_path, ["psix"]) == {}


def test_redirect_comments_win(tmp_path: Path) -> None:
    repo = files(
        tmp_path / "repo", {"real/predir/__init__.py": "", "real/predir/m.py": "", "wrong/predir/__init__.py": ""}
    )
    sp = tmp_path / "sp"
    sp.mkdir()
    setuptools(sp, "predir", {"predir": f"{repo}/real/predir"})
    (sp / "zz_redirect.pth").write_text(f"# import redirect predir -> {repo}/real/predir\n")
    assert check(tmp_path, ["predir", "predir.m"]) == {"predir": "link"}
    # relative to site-packages, and winning over what is inferred
    (sp / "zz_redirect.pth").write_text(f"# import redirect predir -> {os.path.relpath(repo / 'wrong/predir', sp)}\n")
    s = discover.scan(str(sp))
    assert s.finders[0].modules == {"predir": os.path.join(sp, os.path.relpath(repo / "wrong/predir", sp))}


def test_stub_only_distribution(tmp_path: Path) -> None:
    repo = files(tmp_path / "repo", {"pstub-stubs/__init__.pyi": "", "pstub-stubs/py.typed": ""})
    sp = tmp_path / "sp"
    sp.mkdir()
    setuptools(sp, "pstub_stubs", {"pstub-stubs": f"{repo}/pstub-stubs"})
    assert check(tmp_path, []) == {"pstub-stubs": "link"}


def test_unknown_hooks(tmp_path: Path) -> None:
    sp = tmp_path / "sp"
    sp.mkdir()
    (sp / "_weird_editable.py").write_text("import sys\nsys.meta_path.append(object())\n")
    (sp / "weird.pth").write_text("import _weird_editable\n")
    (sp / "_coverage_hook.py").write_text("import os\n")
    (sp / "coverage.pth").write_text("import _coverage_hook\n")
    s = discover.scan(str(sp))
    assert len(s.problems) == 1 and "_weird_editable" in s.problems[0] and not s.finders
    status = subprocess.run(
        [sys.executable, "-m", "pep660_static", "status", "--site", str(sp)],
        capture_output=True,
        text=True,
        env=env(PYTHONPATH=str(SRC)),
        check=False,
    )
    assert status.returncode == 2 and "_weird_editable" in status.stdout


def test_hook_with_missing_import_shows_nothing(tmp_path: Path) -> None:
    repo = files(tmp_path / "repo", {"psix/__init__.py": ""})
    sp = tmp_path / "sp"
    sp.mkdir()
    setuptools(sp, "psix", {"psix": f"{repo}/psix"})
    finder = sp / "__editable___psix_0_1_0_finder.py"
    finder.write_text("import not_installed_anywhere\n" + finder.read_text())
    assert check(tmp_path, ["psix"], stderr_ok=True) == {}


def test_hooks_are_read_never_run(tmp_path: Path) -> None:
    marker = tmp_path / "ran"
    sp = tmp_path / "sp"
    sp.mkdir()
    setuptools(sp, "psix", {"psix": str(tmp_path)})
    finder = sp / "__editable___psix_0_1_0_finder.py"
    finder.write_text(f"open({str(marker)!r}, 'w').close()\n" + finder.read_text())
    discover.scan(str(sp))
    assert not marker.exists()


def test_scikit_build_core_finder_appended_would_lose_to_generated_folder(tmp_path: Path) -> None:
    """Why the scikit-build-core finder goes first in sys.meta_path: the wheel-built files make
    site-packages/pskg a namespace folder, which the path search finds before any appended finder."""
    repo = files(tmp_path / "repo", {"src/pskg/__init__.py": "", "src/pskg/core.py": ""})
    sp = files(tmp_path / "sp", {"pskg/gen.py": ""})
    src = f"{repo}/src/pskg"
    skbuild(
        sp,
        "pskg",
        {"pskg": f"{src}/__init__.py", "pskg.core": f"{src}/core.py"},
        {"pskg.gen": "pskg/gen.py"},
        {"pskg": [src, "pskg"]},
        front=False,
    )
    assert check(tmp_path, ["pskg", "pskg.core", "pskg.gen"]) == {"pskg": "folder"}  # a namespace, no __init__
    assert probe(sp, ["pskg"], startup=False).mods["pskg"] == [None, [str(sp / "pskg")]]
