"""What an editor shows, asked the way VS Code asks Pylance: a real language server (pyright's, basedpyright's)
opened on a folder, with the environment's interpreter selected. Cmd-click (go to definition) and the
Problems panel, for flat-layout packages whose folder also holds a `tests/` package.

Every case is asked twice: with the editable installs alone (`plain`, the problem: each case shows what is
wrong there, or says that nothing is) and with pep660-static (`fixed`).

The reference is Python and Pylance's own editable-install support (Python 3.13+): every name resolves to
what Python would import for that file, and Cmd-click opens the real file. pep660-static gives the real
file whenever showing the package's folder changes no other name; otherwise a link to the same file.

Skipped without the tools of the integration tests (tests/integration/.tools)."""

import os
import subprocess
from dataclasses import dataclass
from pathlib import Path

import pytest
from conftest import install, venv
from lsp import Editor
from support import env, files, setuptools, venv_python

TOOLS = Path(__file__).resolve().parent / "integration/.tools/checkers-newest/bin"
SERVERS = ["pyright-langserver", "basedpyright-langserver"]
pytestmark = pytest.mark.skipif(
    not (TOOLS / SERVERS[0]).exists(), reason="run the integration tests once to install the tools"
)

WRONG = 'Argument of type "Literal[{}]" cannot be assigned to parameter "name" of type "str"'


def lib(name: str, pkg: str, tests: dict[str, str]) -> dict[str, str]:
    """A flat-layout project `name` with package `pkg` (greet_<pkg>(name: str)) and a tests/ package."""
    out = {f"{name}/pyproject.toml": "[project]\nname = 'x'\nversion = '0'\n"}
    out[f"{name}/{pkg}/__init__.py"] = f"def greet_{pkg}(name: str) -> str:\n    return name\n"
    out[f"{name}/tests/__init__.py"] = ""
    out.update({f"{name}/tests/{k}": v for k, v in tests.items()})
    return out


@dataclass
class Workspace:
    root: Path  # the folder a case opens the editor on, or above
    plain: Path  # interpreter of .venv-plain: the editable installs alone
    fixed: Path  # interpreter of .venv: the same, plus pep660-static

    def real(self, opened: Path, found: str) -> str:
        return os.path.realpath(opened / found)


@pytest.fixture(params=SERVERS)
def server(request: pytest.FixtureRequest) -> Path:
    return TOOLS / str(request.param)


def workspace(tmp_path: Path, wheel: Path, spec: dict[str, str], packages: dict[str, str]) -> Workspace:
    """The opened folder, with `packages` (name: project folder) installed editable in two environments."""
    root = files(tmp_path / "ws", spec)
    pythons = []
    for name, ours in ((".venv-plain", False), (".venv", True)):
        sp = venv(root / name)
        python = venv_python(root / name)
        if ours:
            install(python, wheel)
        for pkg, folder in packages.items():
            setuptools(sp, pkg, {pkg: str(root / folder / pkg)})
        subprocess.run([str(python), "-c", ""], check=True, env=env())  # the first start builds
        pythons.append(python)
    return Workspace(root, *pythons)


def errors(problems: dict[str, list[str]]) -> dict[str, list[str]]:
    return {f: [p.split(" in function")[0] for p in ps] for f, ps in problems.items()}


@pytest.fixture
def one_lib(tmp_path: Path, wheel: Path) -> Workspace:
    spec = lib("mylib", "mylib", {"test_core.py": "from mylib import greet_mylib\n\ngreet_mylib(1)\n"})
    spec["app/main.py"] = "from mylib import greet_mylib\n\ngreet_mylib(2)\n"
    spec["docs/conf.py"] = ""  # names that are not the library's: no clash
    return workspace(tmp_path, wheel, spec, {"mylib": "mylib"})


UNKNOWN = '"greet_mylib" is unknown import symbol'
Seen = tuple[list[str], list[str], dict[str, list[str]]]  # Cmd-click in the project, in the app; errors
PLAIN_ABOVE: dict[str, Seen] = {  # without pep660-static, opened above the project, as pyright shows it
    # the project folder found as an empty namespace package `mylib`, in the opened folder, before anything
    "mylib": ([], [], {"mylib/tests/test_core.py": [f"line 1: {UNKNOWN}"], "app/main.py": [f"line 1: {UNKNOWN}"]}),
    # inside the project, pyright's own fallback (the folders above the file); nothing from elsewhere
    "mylib-project": (["mylib-project/mylib/__init__.py"], [], {
        "mylib-project/tests/test_core.py": ["line 3: " + WRONG.format(1)],
        "app/main.py": ['line 1: Import "mylib" could not be resolved'],
    }),
}


@pytest.mark.parametrize("folder", list(PLAIN_ABOVE))
def test_opened_above_one_project_opens_the_real_file(tmp_path: Path, wheel: Path, server: Path, folder: str) -> None:
    spec = lib(folder, "mylib", {"test_core.py": "from mylib import greet_mylib\n\ngreet_mylib(1)\n"})
    spec["app/main.py"] = "from mylib import greet_mylib\n\ngreet_mylib(2)\n"
    spec["docs/conf.py"] = ""  # names that are not the library's: no clash
    ws = workspace(tmp_path, wheel, spec, {"mylib": folder})
    test = f"{folder}/tests/test_core.py"
    seen: dict[Path, Seen] = {}
    for python in (ws.plain, ws.fixed):
        with Editor(server, ws.root, python, env()) as ed:
            in_project, in_app = ed.definition(test, 1, "greet_mylib"), ed.definition("app/main.py", 1, "greet_mylib")
            seen[python] = (in_project, in_app, errors(ed.problems(test, "app/main.py")))
    assert seen[ws.plain] == PLAIN_ABOVE[folder]
    real = f"{folder}/mylib/__init__.py"
    fixed_errors = {test: ["line 3: " + WRONG.format(1)], "app/main.py": ["line 3: " + WRONG.format(2)]}
    assert seen[ws.fixed] == ([real], [real], fixed_errors)


def test_opened_on_the_project_opens_the_real_file(one_lib: Workspace, server: Path) -> None:
    """Nothing wrong here without pep660-static (pyright looks in the opened folder first): it must stay so."""
    ws = one_lib
    for python in (ws.plain, ws.fixed):
        with Editor(server, ws.root / "mylib", python, env()) as ed:
            assert ed.definition("tests/test_core.py", 1, "greet_mylib") == ["mylib/__init__.py"], python


def test_opened_on_another_project_resolves_through_the_link(one_lib: Workspace, server: Path) -> None:
    ws = one_lib
    with Editor(server, ws.root / "app", ws.plain, env()) as ed:
        assert ed.definition("main.py", 1, "greet_mylib") == []
    with Editor(server, ws.root / "app", ws.fixed, env()) as ed:
        (found,) = ed.definition("main.py", 1, "greet_mylib")
    assert ".venv" in found and ws.real(ws.root / "app", found) == str(ws.root / "mylib/mylib/__init__.py")


def test_python_never_sees_the_library_folder(one_lib: Workspace) -> None:
    for python in (one_lib.plain, one_lib.fixed):
        run = subprocess.run(
            [str(python), "-c", "import tests"], cwd=one_lib.root, capture_output=True, text=True, env=env(), check=False
        )
        assert "ModuleNotFoundError" in run.stderr  # the library's tests/ is not installed: Python cannot import it


SHARED = {
    **lib("proj_one", "pkg_one", {
        "utils_one.py": "def only_in_one() -> None: ...\n",
        "test_one.py": "from tests.utils_one import only_in_one\nfrom pkg_one import greet_pkg_one\n",
    }),
    **lib("proj_two", "pkg_two", {
        "utils_two.py": "def only_in_two() -> None: ...\n",
        "test_two.py": "from tests.utils_two import only_in_two\nfrom pkg_two import greet_pkg_two\n",
    }),
    "app/tests/helpers.py": "def only_in_app() -> None: ...\n",  # the app's own tests/, no __init__.py
    "app/main.py": "from tests.helpers import only_in_app\nfrom pkg_one import greet_pkg_one\n\ngreet_pkg_one(3)\n",
    "app/bare.py": "import tests\n\nprint(tests)\n",
}
SHARED_FILES = ["proj_one/tests/test_one.py", "proj_two/tests/test_two.py", "app/main.py", "app/bare.py"]


def test_opened_above_projects_sharing_tests_keeps_each_tests_its_own(tmp_path: Path, wheel: Path, server: Path) -> None:
    ws = workspace(tmp_path, wheel, SHARED, {"pkg_one": "proj_one", "pkg_two": "proj_two"})
    with Editor(server, ws.root, ws.plain, env()) as ed:
        plain = errors(ed.problems(*SHARED_FILES))
        assert ed.definition("app/main.py", 2, "greet_pkg_one") == []
    assert plain["app/main.py"][0].startswith('line 2: Import "pkg_one" could not be resolved')
    with Editor(server, ws.root, ws.fixed, env()) as ed:
        fixed = errors(ed.problems(*SHARED_FILES))
        bare = ed.definition("app/bare.py", 1, "tests")
        (one,) = ed.definition("proj_one/tests/test_one.py", 2, "greet_pkg_one")
        (app,) = ed.definition("app/main.py", 2, "greet_pkg_one")
    assert fixed == {
        "proj_one/tests/test_one.py": [],
        "proj_two/tests/test_two.py": [],
        "app/bare.py": [],
        "app/main.py": ["line 4: " + WRONG.format(3)],
    }
    assert not any(p.startswith(("proj_one", "proj_two")) for p in bare)  # the app's own tests, as Python
    for found in (one, app):  # the link: the real folder would change what `tests` is elsewhere
        assert found.startswith(".venv/") and ws.real(ws.root, found) == str(ws.root / "proj_one/pkg_one/__init__.py")


def test_opened_above_a_root_tests_folder_keeps_it(tmp_path: Path, wheel: Path, server: Path) -> None:
    spec = lib("mylib", "mylib", {"test_core.py": "from mylib import greet_mylib\n"})
    spec["tests/helpers.py"] = "def root_helper() -> None: ...\n"
    spec["scripts/run.py"] = "from tests.helpers import root_helper\nfrom mylib import greet_mylib\n\ngreet_mylib(4)\n"
    ws = workspace(tmp_path, wheel, spec, {"mylib": "mylib"})
    with Editor(server, ws.root, ws.plain, env()) as ed:
        plain = errors(ed.problems("scripts/run.py"))["scripts/run.py"]
    assert plain == [f"line 2: {UNKNOWN}"]  # the project folder mylib/, an empty namespace package
    with Editor(server, ws.root, ws.fixed, env()) as ed:
        fixed = errors(ed.problems("scripts/run.py", "mylib/tests/test_core.py"))
        (found,) = ed.definition("mylib/tests/test_core.py", 1, "greet_mylib")
    assert fixed == {"scripts/run.py": ["line 4: " + WRONG.format(4)], "mylib/tests/test_core.py": []}
    assert found.startswith(".venv/") and ws.real(ws.root, found) == str(ws.root / "mylib/mylib/__init__.py")
