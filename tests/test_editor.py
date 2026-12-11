"""What an editor shows, asked the way VS Code asks Pylance: a real language server (pyright's, basedpyright's)
opened on a folder, with the environment's interpreter selected. Cmd-click (go to definition) and the
Problems panel, for flat-layout packages whose folder also holds a `tests/` package.

Every case is asked twice: with the editable installs alone (`plain`, the problem: each case shows what is
wrong there, or says that nothing is) and with pep660-static (`fixed`).

The reference is Python and Pylance's own editable-install support (Python 3.13+): every name resolves to
what Python would import for that file, and Cmd-click opens the real file. pep660-static gives the package's
real folder whenever that changes no other name; otherwise stub files leading to the real files, before the
links (Cmd-click on a name opens the real file, on a module name the link), and the links alone when no
import can reach the real files (a folder on the way that is not a Python name).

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
    assert one == app == "proj_one/pkg_one/__init__.py"  # through the stub files: the folder would change `tests`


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
    assert found == "mylib/mylib/__init__.py"  # through the stub files: the folder would change `tests`


def clash(folder: str, pkg: str) -> dict[str, str]:
    """Project `folder` (package `pkg` with modules, private names, a sub-package, unannotated code, tests/
    using its own helpers) opened above, next to another project with its own tests/ and an app."""
    spec = lib(folder, pkg, {
        "utils.py": "def own_helper() -> None: ...\n",
        "test_core.py": f"from tests.utils import own_helper\nfrom {pkg} import greet\n\ngreet(1)\n",
    })
    spec[f"{folder}/{pkg}/__init__.py"] = "from .core import Greeter, greet\n"
    spec[f"{folder}/{pkg}/core.py"] = (
        "def greet(name: str) -> str:\n    return name\n\n\n"
        "def _hidden() -> int:\n    return 1\n\n\n"
        "def untyped(n):\n    return [n]\n\n\n"
        "class Greeter:\n    def say(self, name: str) -> str:\n        return name\n"
    )
    spec[f"{folder}/{pkg}/sub/__init__.py"] = ""
    spec[f"{folder}/{pkg}/sub/deep.py"] = "def deep() -> int:\n    return 1\n"
    spec["other/tests/helpers.py"] = "def other_helper() -> None: ...\n"
    spec["other/use.py"] = "from tests import helpers\nfrom tests.helpers import other_helper\n\nhelpers.other_helper()\n"
    spec["app/main.py"] = (
        f"from {pkg} import Greeter, greet\n"  # 1
        f"from {pkg}.core import _hidden, untyped\n"  # 2
        f"from {pkg}.sub.deep import deep\n"  # 3
        f"from {pkg} import core\n"  # 4: a name of the package (its __init__ imports .core)
        f"import {pkg}.sub.deep\n"  # 5: a module only
        "greet(2)\n"  # 6
        "Greeter().say(3)\n"  # 7
        "a: str = untyped(1)\n"  # 8: its type is inferred from the real code
        "b: str = _hidden()\n"  # 9
        "c: str = deep()\n"  # 10
        "d: int = core.greet('x')\n"  # 11
    )
    return spec


CLASH_FILES = ["app/main.py", "other/use.py"]


def test_opened_above_with_another_tests_opens_the_real_file(tmp_path: Path, wheel: Path, server: Path) -> None:
    spec = clash("mylib", "mylib")
    test = "mylib/tests/test_core.py"
    ws = workspace(tmp_path, wheel, spec, {"mylib": "mylib"})
    with Editor(server, ws.root, ws.plain, env()) as ed:
        plain = errors(ed.problems(*CLASH_FILES))
        assert ed.definition("app/main.py", 1, "greet") == []
    assert 'line 1: "Greeter" is unknown import symbol' in plain["app/main.py"]  # the project folder, empty
    with Editor(server, ws.root, ws.fixed, env()) as ed:
        fixed = errors(ed.problems(*CLASH_FILES, test))
        names = {w: ed.definition("app/main.py", line, w) for line, w in
                 ((1, "greet"), (1, "Greeter"), (2, "_hidden"), (2, "untyped"), (3, "deep"))}
        in_tests = ed.definition(test, 2, "greet"), ed.definition(test, 1, "own_helper")
        elsewhere = ed.definition("other/use.py", 1, "helpers"), ed.definition("other/use.py", 2, "other_helper")
        bound, (module,) = ed.definition("app/main.py", 4, "core"), ed.definition("app/main.py", 5, "deep")
    core = ["mylib/mylib/core.py"]
    assert names == {"greet": core, "Greeter": core, "_hidden": core, "untyped": core, "deep": ["mylib/mylib/sub/deep.py"]}
    assert in_tests == (core, ["mylib/tests/utils.py"])
    assert elsewhere == (["other/tests/helpers.py"], ["other/tests/helpers.py"])  # each tests/ its own
    assert bound == core
    assert module.startswith(".venv/") and ws.real(ws.root, module) == str(ws.root / "mylib/mylib/sub/deep.py")
    assert fixed == {
        "app/main.py": [
            "line 6: " + WRONG.format(2),
            "line 7: " + WRONG.format(3),
            'line 8: Type "list[int]" is not assignable to declared type "str"',
            'line 9: Type "int" is not assignable to declared type "str"',
            'line 10: Type "int" is not assignable to declared type "str"',
            'line 11: Type "str" is not assignable to declared type "int"',
        ],
        "other/use.py": [],
        test: ["line 4: " + WRONG.format(1)],
    }


def test_python_never_sees_the_stub_files(tmp_path: Path, wheel: Path) -> None:
    ws = workspace(tmp_path, wheel, clash("mylib", "mylib"), {"mylib": "mylib"})
    ask = "import sys; orig_sys_path = 0; print([p for p in sys.path if 'fwd-' in p])"  # as pyright asks
    seen = subprocess.run([str(ws.fixed), "-c", ask], cwd=ws.root, capture_output=True, text=True, env=env(), check=True)
    (stubs,) = eval(seen.stdout)
    assert ".venv" in stubs and (Path(stubs) / "mylib/core.pyi").is_file()  # in site-packages, nowhere else
    run = "import sys, mylib.core; print(mylib.core.__file__, [p for p in sys.path if 'fwd-' in p])"
    python = subprocess.run([str(ws.fixed), "-c", run], cwd=ws.root, capture_output=True, text=True, env=env(), check=True)
    assert python.stdout.split() == [str(ws.root / "mylib/mylib/core.py"), "[]"]


def test_opened_above_a_folder_that_is_not_a_python_name_keeps_the_link(
    tmp_path: Path, wheel: Path, server: Path
) -> None:
    """No relative import can go down into my-lib/: the links alone, as before (each tests/ still its own)."""
    ws = workspace(tmp_path, wheel, clash("my-lib", "mylib"), {"mylib": "my-lib"})
    with Editor(server, ws.root, ws.plain, env()) as ed:
        plain = errors(ed.problems(*CLASH_FILES))
    assert plain["app/main.py"][0] == 'line 1: Import "mylib" could not be resolved'
    with Editor(server, ws.root, ws.fixed, env()) as ed:
        fixed = errors(ed.problems(*CLASH_FILES))
        (found,) = ed.definition("app/main.py", 1, "greet")
        elsewhere = ed.definition("other/use.py", 1, "helpers")
    assert found.startswith(".venv/") and ws.real(ws.root, found) == str(ws.root / "my-lib/mylib/core.py")
    assert elsewhere == ["other/tests/helpers.py"]
    assert fixed["other/use.py"] == [] and len(fixed["app/main.py"]) == 6
