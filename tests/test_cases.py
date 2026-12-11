"""Sections 6.2 to 6.5: namespaces and merges, the same name installed twice, paths and layouts, and what
tools must never see. Each case checks (support.check) that Python's imports do not change and that both
tool views, in both ways of use, resolve each name exactly as Python does."""

import os
import subprocess
import sys
from pathlib import Path

import pytest
from support import (
    check,
    dist,
    editables,
    env,
    files,
    overlay,
    probe,
    setuptools,
    skbuild,
    tool_find,
    ty_paths,
)

EXTEND = "from pkgutil import extend_path\n__path__ = extend_path(__path__, __name__)\n"


def site(tmp: Path) -> Path:
    sp = tmp / "sp"
    sp.mkdir()
    return sp


# ---- 6.2 namespaces and merged packages ----------------------------------------------------------


def test_pep420_namespace_split_over_two_finders(tmp_path: Path) -> None:
    one = files(tmp_path / "one", {"acme/a/__init__.py": ""})
    two = files(tmp_path / "two", {"acme/b/__init__.py": ""})
    sp = site(tmp_path)
    setuptools(sp, "pone", {"acme.a": f"{one}/acme/a"}, {"acme": [f"{one}/acme"]})
    setuptools(sp, "ptwo", {"acme.b": f"{two}/acme/b"}, {"acme": [f"{two}/acme"]})
    assert check(tmp_path, ["acme", "acme.a", "acme.b"]) == {"acme": "folder"}


def test_pep420_namespace_split_over_two_path_lines_needs_nothing(tmp_path: Path) -> None:
    one = files(tmp_path / "one/src", {"acme/a/__init__.py": ""})
    two = files(tmp_path / "two/src", {"acme/b/__init__.py": ""})
    sp = site(tmp_path)
    dist(sp, "pone", "pone.pth", [str(one)])
    dist(sp, "ptwo", "ptwo.pth", [str(two)])
    assert check(tmp_path, ["acme", "acme.a", "acme.b"], broken=False) == {}


def test_pep420_namespace_one_path_line_one_finder(tmp_path: Path) -> None:
    one = files(tmp_path / "one/src", {"acme/a/__init__.py": ""})
    two = files(tmp_path / "two", {"acme/b/__init__.py": ""})
    sp = site(tmp_path)
    dist(sp, "pone", "pone.pth", [str(one)])
    setuptools(sp, "ptwo", {"acme.b": f"{two}/acme/b"}, {"acme": [f"{two}/acme"]})
    assert check(tmp_path, ["acme", "acme.a", "acme.b"]) == {"acme": "folder"}


def test_pep420_portion_editable_and_regular_install(tmp_path: Path) -> None:
    files(tmp_path / "sp", {"acme/regular/__init__.py": "", "acme_dist-1.dist-info/RECORD": ""})
    one = files(tmp_path / "one", {"acme/mine/__init__.py": ""})
    setuptools(tmp_path / "sp", "pone", {"acme.mine": f"{one}/acme/mine"}, {"acme": [f"{one}/acme"]})
    assert check(tmp_path, ["acme", "acme.regular", "acme.mine"]) == {"acme": "folder"}


def test_extend_path_editable_and_regular(tmp_path: Path) -> None:
    sp = files(tmp_path / "sp", {"acme/__init__.py": EXTEND, "acme/regular.py": ""})
    one = files(tmp_path / "one/src", {"acme/__init__.py": EXTEND, "acme/mine.py": "", "acme/regular.py": ""})
    dist(sp, "pone", "pone.pth", [str(one)])
    shown = check(tmp_path, ["acme", "acme.regular", "acme.mine"])
    assert shown == {"acme-stubs": "folder"} and overlay(sp, "before") == {"acme": "folder"}
    stub = sorted(os.listdir(sp / "_pep660_static/main/acme-stubs"))
    assert stub == ["__init__.pyi", "mine.pyi", "py.typed"]


def test_extend_path_in_a_finder_installed_package(tmp_path: Path) -> None:
    one = files(tmp_path / "one", {"acme/__init__.py": EXTEND, "acme/mine.py": ""})
    two = files(tmp_path / "two/src", {"acme/other.py": ""})
    sp = site(tmp_path)
    setuptools(sp, "pone", {"acme": f"{one}/acme"})
    dist(sp, "ptwo", "ptwo.pth", [str(two)])  # a namespace portion on a path line: found first by Python
    check(tmp_path, ["acme", "acme.mine", "acme.other"])


def test_airflow_workspace(tmp_path: Path) -> None:
    root = files(tmp_path / "ws", {"pyproject.toml": "", "airflow/__init__.py": EXTEND, "airflow/models.py": ""})
    member = files(tmp_path / "ws/task-sdk/src", {"airflow/sdk/__init__.py": "", "airflow/sdk/api.py": ""})
    sp = site(tmp_path)
    dist(sp, "apache_airflow", "_airflow.pth", [str(root)], top_level=["airflow"])
    dist(sp, "apache_airflow_task_sdk", "_sdk.pth", [str(member)])
    shown = check(tmp_path, ["airflow", "airflow.models", "airflow.sdk", "airflow.sdk.api"])
    assert shown == {"airflow": "folder"}


def test_portion_in_namespace_of_a_regular_package(tmp_path: Path) -> None:
    files(tmp_path / "sp", {"discord/__init__.py": "", "discord/ext/commands/__init__.py": ""})
    repo = files(tmp_path / "repo", {"src/discord/ext/mine/__init__.py": ""})
    setuptools(tmp_path / "sp", "mine", {"discord.ext.mine": f"{repo}/src/discord/ext/mine"})
    check(tmp_path, ["discord", "discord.ext", "discord.ext.commands", "discord.ext.mine"])
    assert overlay(tmp_path / "sp", "before") == {"discord": "folder"}


def test_same_subpackage_in_two_merged_folders(tmp_path: Path) -> None:
    one = files(tmp_path / "one", {"acme/shared/a.py": "", "acme/shared/deep/x.py": ""})
    two = files(tmp_path / "two", {"acme/shared/b.py": "", "acme/shared/deep/y.py": ""})
    sp = site(tmp_path)
    setuptools(sp, "pone", {}, {"acme": [f"{one}/acme", f"{two}/acme"]})
    names = ["acme", "acme.shared", "acme.shared.a", "acme.shared.b", "acme.shared.deep",
             "acme.shared.deep.x", "acme.shared.deep.y"]
    check(tmp_path, names)


# ---- 6.3 the same name installed more than once --------------------------------------------------


def dupe_in_site(tmp: Path) -> Path:
    return files(tmp / "sp", {"dupe/__init__.py": "", "dupe/base.py": "", "dupe-1.0.dist-info/RECORD": ""})


def test_regular_wins_over_setuptools_copy_which_adds_children(tmp_path: Path) -> None:
    sp = dupe_in_site(tmp_path)
    repo = files(tmp_path / "repo", {"dupe/__init__.py": "", "dupe/base.py": "", "dupe/extra.py": "", "dupe/sub/__init__.py": "", "dupe/sub/m.py": ""})
    setuptools(sp, "dupe", {"dupe": f"{repo}/dupe"})
    shown = check(tmp_path, ["dupe", "dupe.base", "dupe.extra", "dupe.sub", "dupe.sub.m"])
    assert shown == {"dupe-stubs": "folder"} and overlay(sp, "before") == {"dupe": "folder"}
    stub = sp / "_pep660_static/main/dupe-stubs"
    assert sorted(os.listdir(stub)) == ["__init__.pyi", "extra.pyi", "py.typed", "sub"]
    assert (stub / "py.typed").read_text() == "partial\n"
    assert sorted(os.listdir(stub / "sub")) == ["__init__.pyi", "m.pyi"]


def test_real_stubs_package_is_not_replaced(tmp_path: Path) -> None:
    sp = dupe_in_site(tmp_path)
    files(sp, {"dupe-stubs/__init__.pyi": ""})
    repo = files(tmp_path / "repo", {"dupe/__init__.py": "", "dupe/extra.py": ""})
    setuptools(sp, "pdupe", {"dupe": f"{repo}/dupe"})
    probe_names: list[str] = []  # tools take the real stubs here, as with a normal install
    assert check(tmp_path, probe_names, broken=False) == {} and overlay(sp, "before") == {"dupe": "folder"}


def test_regular_wins_over_editables_and_path_line_copies(tmp_path: Path) -> None:
    sp = dupe_in_site(tmp_path)
    one = files(tmp_path / "one", {"dupe/__init__.py": "", "dupe/extra.py": ""})
    two = files(tmp_path / "two/src", {"dupe/__init__.py": "", "dupe/other.py": ""})
    editables(sp, "pone", {"dupe": f"{one}/dupe/__init__.py"})
    dist(sp, "ptwo", "ptwo.pth", [str(two)])
    assert check(tmp_path, ["dupe", "dupe.base", "dupe.extra", "dupe.other"], broken=False) == {}


def test_portion_under_regular_package_is_hidden(tmp_path: Path) -> None:
    sp = dupe_in_site(tmp_path)
    one = files(tmp_path / "one/src", {"dupe/hidden/__init__.py": ""})
    two = files(tmp_path / "two", {"dupe/ns/x.py": ""})
    dist(sp, "pone", "pone.pth", [str(one)])
    setuptools(sp, "ptwo", {}, {"dupe.ns": [f"{two}/dupe/ns"]})
    assert check(tmp_path, ["dupe", "dupe.hidden", "dupe.ns", "dupe.ns.x"], broken=False) == {}


def test_hook_keyed_on_exact_child_is_visible(tmp_path: Path) -> None:
    sp = dupe_in_site(tmp_path)
    repo = files(tmp_path / "repo", {"child/__init__.py": "", "child/m.py": ""})
    setuptools(sp, "pchild", {"dupe.child": f"{repo}/child"})
    check(tmp_path, ["dupe", "dupe.base", "dupe.child", "dupe.child.m"])
    assert overlay(sp, "before") == {"dupe": "folder"}


def test_two_setuptools_copies(tmp_path: Path) -> None:
    one = files(tmp_path / "one", {"dupe/__init__.py": "", "dupe/a.py": ""})
    two = files(tmp_path / "two", {"dupe/__init__.py": "", "dupe/a.py": "", "dupe/b.py": ""})
    sp = site(tmp_path)
    setuptools(sp, "pa", {"dupe": f"{one}/dupe"})
    setuptools(sp, "pb", {"dupe": f"{two}/dupe"})
    assert check(tmp_path, ["dupe", "dupe.a", "dupe.b"]) == {"dupe": "folder"}
    shown = sp / "_pep660_static/main/dupe"
    assert os.path.samefile(shown / "a.py", one / "dupe/a.py") and os.path.samefile(shown / "b.py", two / "dupe/b.py")


def test_two_path_line_copies(tmp_path: Path) -> None:
    one = files(tmp_path / "one/src", {"dupe/__init__.py": "", "dupe/a.py": ""})
    two = files(tmp_path / "two/src", {"dupe/__init__.py": "", "dupe/b.py": ""})
    sp = site(tmp_path)
    dist(sp, "pa", "a.pth", [str(one)])
    dist(sp, "pb", "b.pth", [str(two)])
    assert check(tmp_path, ["dupe", "dupe.a", "dupe.b"], broken=False) == {}  # dupe.b must not resolve: it does not


def test_path_line_copy_and_finder_copy(tmp_path: Path) -> None:
    one = files(tmp_path / "one/src", {"dupe/__init__.py": "", "dupe/a.py": ""})
    two = files(tmp_path / "two", {"dupe/__init__.py": "", "dupe/a.py": "", "dupe/b.py": "", "solo/__init__.py": ""})
    sp = site(tmp_path)
    dist(sp, "pa", "a.pth", [str(one)])
    editables(sp, "pb", {"dupe": f"{two}/dupe/__init__.py"})
    assert check(tmp_path, ["dupe", "dupe.a", "dupe.b"], broken=False) == {}
    setuptools(sp, "pc", {"dupe": f"{two}/dupe"})  # setuptools still answers the children the path copy lacks
    check(tmp_path, ["dupe", "dupe.a", "dupe.b"])


def test_path_line_namespace_copy_hides_finder_copy(tmp_path: Path) -> None:
    one = files(tmp_path / "one/src", {"dupe/a.py": ""})
    two = files(tmp_path / "two", {"dupe/__init__.py": "", "dupe/b.py": ""})
    sp = site(tmp_path)
    dist(sp, "pa", "a.pth", [str(one)])
    editables(sp, "pb", {"dupe": f"{two}/dupe/__init__.py"})
    assert check(tmp_path, ["dupe", "dupe.a", "dupe.b"], broken=False) == {}


def test_scikit_build_core_front_finder_beats_site_packages(tmp_path: Path) -> None:
    sp = dupe_in_site(tmp_path)
    repo = files(tmp_path / "repo", {"dupe/__init__.py": "", "dupe/own.py": ""})
    skbuild(sp, "pdupe", {"dupe": f"{repo}/dupe/__init__.py"}, {}, {"dupe": [f"{repo}/dupe"]})
    check(tmp_path, ["dupe", "dupe.base", "dupe.own"])
    assert overlay(sp, "before") == {"dupe": "link"}


# ---- 6.4 paths and layouts ----------------------------------------------------------------------


def test_spaces_and_non_ascii(tmp_path: Path) -> None:
    repo = files(tmp_path / "my repo/projét", {"src/café/__init__.py": "", "src/café/thé.py": ""})
    sp = site(tmp_path)
    setuptools(sp, "cafe", {"café": f"{repo}/src/café"})
    assert check(tmp_path, ["café", "café.thé"]) == {"café": "real"}


def test_project_reached_through_symlink(tmp_path: Path) -> None:
    real = files(tmp_path / "real", {"psym/__init__.py": "", "psym/m.py": ""})
    (tmp_path / "linked").symlink_to(real, target_is_directory=True)
    sp = site(tmp_path)
    setuptools(sp, "psym", {"psym": f"{tmp_path}/linked/psym"})
    assert check(tmp_path, ["psym", "psym.m"]) == {"psym": "real"}


def test_package_dir_renames_and_py_modules(tmp_path: Path) -> None:
    big = files(tmp_path / "big/sub/flat", {"pflat/__init__.py": "", "tests/__init__.py": ""})
    impl = files(tmp_path / "three", {"code/impl/__init__.py": ""})
    pfoo = files(tmp_path / "foo", {"src/__init__.py": "", "src/m.py": ""})
    testbed = files(tmp_path / "testbed", {"__init__.py": "", "core.py": "", "setup.py": ""})
    orgx = files(tmp_path / "orgx", {"__init__.py": "", "y.py": ""})
    mods = files(tmp_path / "mods", {"root_mod.py": "", "lib/lib_mod.py": ""})
    roots = files(tmp_path / "roots", {"lib/pone/__init__.py": "", "test/lib/ptwo/__init__.py": ""})
    sp = site(tmp_path)
    setuptools(sp, "pflat", {"pflat": f"{big}/pflat"})
    setuptools(sp, "pthree", {"pthree": f"{impl}/code/impl"})
    setuptools(sp, "pfoo", {"pfoo": f"{pfoo}/src"})
    setuptools(sp, "testbed", {"testbed": f"{testbed}"})
    setuptools(sp, "orgx", {"org.my.x": f"{orgx}"}, {"org": [], "org.my": []})
    setuptools(sp, "mods", {"root_mod": f"{mods}/root_mod.py", "lib_mod": f"{mods}/lib/lib_mod"})
    setuptools(sp, "roots", {"pone": f"{roots}/lib/pone", "ptwo": f"{roots}/test/lib/ptwo"})
    names = ["pflat", "tests", "pthree", "pfoo", "pfoo.m", "testbed", "testbed.core", "org.my.x", "org.my.x.y",
             "root_mod", "lib_mod", "pone", "ptwo"]
    shown = check(tmp_path, names)
    # under their own names: their folders as they are; renamed, or the project's root itself: links
    # under their own names: their folders as they are; renamed, the project's root itself, or beside a package
    # with an __init__ (big/sub/flat/tests): links
    assert {k: shown[k] for k in ("pflat", "pone", "ptwo", "root_mod.py", "pthree", "pfoo", "testbed")} == {
        "pflat": "link", "pone": "real", "ptwo": "real", "root_mod.py": "real",
        "pthree": "link", "pfoo": "link", "testbed": "link"}
    assert "tests" not in shown


def test_uv_workspace_members(tmp_path: Path) -> None:
    ws = files(tmp_path / "ws", {"pyproject.toml": "", "packages/a/pyproject.toml": "", "packages/a/src/wa/__init__.py": "",
                                 "packages/b/pyproject.toml": "", "packages/b/src/wb/__init__.py": ""})
    sp = site(tmp_path)
    dist(sp, "wa", "_wa.pth", [f"{ws}/packages/a/src"])
    dist(sp, "wb", "_wb.pth", [f"{ws}/packages/b/src"])
    setuptools(sp, "wc", {"wc": f"{ws}/packages/b/src/wb"})
    assert check(tmp_path, ["wa", "wb", "wc"]) == {"wc": "link"}


def test_pip_install_e_git_checkout(tmp_path: Path) -> None:
    sp = site(tmp_path)
    repo = files(tmp_path / "src/pgit", {"pgit/__init__.py": ""})  # <venv>/src/<name>
    setuptools(sp, "pgit", {"pgit": f"{repo}/pgit"})
    assert check(tmp_path, ["pgit"]) == {"pgit": "real"}


# ---- 6.5 what tools must never see ---------------------------------------------------------------


def test_flat_layout_exposes_only_the_package(tmp_path: Path) -> None:
    repo = files(tmp_path / "repo", {"setup.py": "", "psib/__init__.py": "", "tests/__init__.py": "",
                                     "tests/helpers.py": "", "scripts/run.py": "", "loose.py": ""})
    app = files(tmp_path / "app", {"tests/test_app.py": ""})  # the app's own tests/ namespace folder
    sp = site(tmp_path)
    setuptools(sp, "psib", {"psib": f"{repo}/psib"})
    (sp / "app.pth").write_text(f"{app}\n")
    names = ["psib", "tests", "tests.helpers", "tests.test_app", "scripts", "loose"]
    assert check(tmp_path, names) == {"psib": "link"}


def test_flat_layout_shows_its_real_folder(tmp_path: Path) -> None:
    """The package's folder holds it under its own name: tools get that folder as it is, so an editor inside the
    project sees each file once, at its real path. The folder's other entries come with it, for tools only; a
    project's own folder of the same name keeps its modules (folders without __init__ merge)."""
    repo = files(tmp_path / "repo", {"setup.py": "", "psib/__init__.py": "", "psib/m.py": "", "tests/test_m.py": "",
                                     "docs/conf.py": "", "psib.egg-info/PKG-INFO": "Name: psib\nVersion: 9.9\n",
                                     "psib/__pycache__/m.cpython-312.pyc": "",  # Python already ran it
                                     "psib/data/x.py": ""})  # a namespace subfolder, listed by setuptools
    app = files(tmp_path / "app", {"tests/helpers.py": ""})  # where a tool is opened: first in its search
    sp = site(tmp_path)
    setuptools(sp, "psib", {"psib": f"{repo}/psib"}, {"psib.data": [f"{repo}/psib/data"]})
    shown = check(tmp_path, ["psib", "psib.m", "psib.data.x"])
    assert shown["psib"] == "real" and shown["tests"] == shown["docs"] == "real"
    for view in (probe(sp, []).path, ty_paths(sp)):
        found = tool_find(view, "psib.m")
        assert found is not None and found[0] == str(repo / "psib" / "m.py")  # the real path, no link in between
        assert tool_find(view, "tests.test_m") is not None  # agreed: tools see the neighbours
        found = tool_find([str(app), *view], "tests.helpers")
        assert found is not None and found[0] == str(app / "tests" / "helpers.py")  # the app's own, still
    python = probe(sp, ["tests", "docs", "setup"])
    assert python.mods == {"tests": None, "docs": None, "setup": None}  # Python still cannot import them
    script = "import site, sys; site.addsitedir(sys.argv[1]); import importlib.metadata as m; print(m.version('psib'))"
    cmd = [sys.executable, "-B", "-I", "-S", "-c", script, str(sp)]
    run = subprocess.run(cmd, capture_output=True, text=True, env=env(), check=True)
    assert run.stdout.strip() == "0.1.0"  # the installed metadata, ahead of the project's own .egg-info


def test_neighbour_package_keeps_the_link(tmp_path: Path) -> None:
    """A neighbour with an __init__ would win over the project's own folder of that name without one (its tests/):
    a tool opened there would resolve tests.helpers into the library and report it missing. The link stays."""
    repo = files(tmp_path / "repo", {"psib/__init__.py": "", "tests/__init__.py": "", "tests/test_m.py": ""})
    app = files(tmp_path / "app", {"tests/helpers.py": ""})
    sp = site(tmp_path)
    setuptools(sp, "psib", {"psib": f"{repo}/psib"})
    assert check(tmp_path, ["psib"]) == {"psib": "link"}
    for view in (probe(sp, []).path, ty_paths(sp)):
        found = tool_find([str(app), *view], "tests.helpers")
        assert found is not None and found[0] == str(app / "tests" / "helpers.py")


@pytest.mark.parametrize("neighbour", ["json.py", "venv/", "installed/", "other/__init__.py", "tests/__init__.pyi"])
def test_real_folder_only_when_it_adds_no_name_found_elsewhere(tmp_path: Path, neighbour: str) -> None:
    """A neighbour with the name of a standard module, of something in site-packages or of another editable
    install would change what that name resolves to for some tool: the package keeps its link."""
    repo = files(tmp_path / "repo", {"psib/__init__.py": "", neighbour: ""})
    other = files(tmp_path / "elsewhere", {"other/__init__.py": ""})
    sp = files(tmp_path / "sp", {"installed/__init__.py": ""})
    setuptools(sp, "psib", {"psib": f"{repo}/psib"})
    setuptools(sp, "other", {"other": f"{other}/other"})
    shown = check(tmp_path, ["psib", "other", "installed"])
    assert shown["psib"] == "link" and shown["other"] == "real"


def test_exact_child_key_under_a_regular_subpackage(tmp_path: Path) -> None:
    """A setuptools finder keyed on the exact name `discord.ext.mine` answers it after the path search,
    even when `discord.ext` is a regular package."""
    files(tmp_path / "sp", {"discord/__init__.py": "", "discord/ext/__init__.py": ""})
    repo = files(tmp_path / "repo", {"src/discord/ext/mine/__init__.py": ""})
    setuptools(tmp_path / "sp", "mine", {"discord.ext.mine": f"{repo}/src/discord/ext/mine"})
    check(tmp_path, ["discord.ext", "discord.ext.mine"])
    assert probe(tmp_path / "sp", ["discord.ext.mine"], startup=False).mods["discord.ext.mine"] is not None


def test_path_copy_wins_but_setuptools_copy_adds_children(tmp_path: Path) -> None:
    """The path copy of `dupe` wins, but Python also imports `dupe.b` from the setuptools copy (its finder
    answers children of mapped names), so tools must see both."""
    one = files(tmp_path / "one/src", {"dupe/__init__.py": "", "dupe/a.py": ""})
    two = files(tmp_path / "two", {"dupe/__init__.py": "", "dupe/b.py": ""})
    sp = site(tmp_path)
    dist(sp, "pa", "a.pth", [str(one)])
    setuptools(sp, "pb", {"dupe": f"{two}/dupe"})
    assert check(tmp_path, ["dupe", "dupe.a", "dupe.b"]) == {"dupe": "folder"}
    found = probe(sp, ["dupe", "dupe.b"], startup=False).mods
    assert found["dupe"] is not None and str(one) in str(found["dupe"][0]) and found["dupe.b"] is not None and str(two) in str(found["dupe.b"][0])


def test_names_match_with_their_case(tmp_path: Path) -> None:
    """site-packages holds `Pcase`, the editable install maps `pcase`: Python's import compares names with
    their case even where the file system does not (Windows, macOS), so `pcase` comes from the editable."""
    repo = files(tmp_path / "repo", {"pcase/__init__.py": ""})
    sp = site(tmp_path)
    files(sp, {"Pcase/__init__.py": ""})
    setuptools(sp, "pcase", {"pcase": f"{repo}/pcase"})
    assert check(tmp_path, ["pcase", "Pcase"]) == {"pcase": "real"}
