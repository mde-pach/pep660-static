"""First way in a real venv: the package's own wheel installed, start-up through .pth (3.11-3.17) and
.start (3.15+), venvs that process .pth files twice, uninstall."""

import json
import os
import subprocess
import sys
from pathlib import Path

from conftest import UV, install, venv
from support import env, files, overlay, setuptools, venv_python

SHOW = ("import json, sys; print(json.dumps([sys.path, "
        "sum(getattr(h, '__module__', '') == 'pep660_static._startup' for h in sys.path_hooks)]))")  # fmt: skip


def start(python: Path, **extra: str) -> tuple[list[str], int, str]:
    run = subprocess.run([str(python), "-c", SHOW], capture_output=True, text=True, env=env(**extra), check=True)
    path, hooks = json.loads(run.stdout)
    return path, hooks, run.stderr


def test_installed_wheel(tmp_path: Path, wheel: Path) -> None:
    sp = venv(tmp_path / "venv")
    python = venv_python(tmp_path / "venv")
    install(python, wheel)
    assert {"00_pep660_static.pth", "00_pep660_static.start"} <= set(os.listdir(sp))
    repo = files(tmp_path / "repo", {"psix/__init__.py": ""})
    setuptools(sp, "psix", {"psix": f"{repo}/psix"})
    for _ in range(3):  # build, then settle, then steady
        path, hooks, err = start(python, PEP660_STATIC_DEBUG="1")
        assert err == "" and hooks == 1  # .pth files processed twice in a venv: start-up ran once
    main = str(sp / "_pep660_static/main")
    assert path.index(main) == path.index(str(sp)) + 1 and len(path) == len(set(path))
    assert overlay(sp) == {"psix": "real"}
    imported = subprocess.run([str(python), "-c", "import psix; print(psix.__file__)"], capture_output=True, text=True)
    assert os.path.normpath(imported.stdout.strip()) == str(repo / "psix" / "__init__.py")


def test_start_file_alone_on_315(tmp_path: Path, wheel: Path) -> None:
    sp = venv(tmp_path / "venv")
    python = venv_python(tmp_path / "venv")
    install(python, wheel)
    (sp / "00_pep660_static.pth").unlink()  # what 3.18+ amounts to: only the .start entry point runs
    repo = files(tmp_path / "repo", {"psix/__init__.py": ""})
    setuptools(sp, "psix", {"psix": f"{repo}/psix"})
    path, hooks, err = start(python, PEP660_STATIC_DEBUG="1")
    if sys.version_info >= (3, 15):
        assert err == "" and hooks == 1 and overlay(sp) == {"psix": "real"}
        path, hooks, err = start(python)  # now with 01_pep660_static.pth: same final sys.path
        main = str(sp / "_pep660_static/main")
        assert path.index(main) == path.index(str(sp)) + 1 and len(path) == len(set(path))
    else:
        assert hooks == 0 and overlay(sp) == {}


def test_uninstall_leaves_python_unchanged_and_silent(tmp_path: Path, wheel: Path) -> None:
    sp = venv(tmp_path / "venv")
    python = venv_python(tmp_path / "venv")
    install(python, wheel)
    repo = files(tmp_path / "repo", {"psix/__init__.py": ""})
    setuptools(sp, "psix", {"psix": f"{repo}/psix"})
    start(python)
    subprocess.run([UV, "pip", "uninstall", "-q", "--python", str(python), "pep660-static"], check=True, env=env())
    assert (sp / "01_pep660_static.pth").exists()  # generated after install: the installer leaves it
    path, hooks, err = start(python, PEP660_STATIC_DEBUG="1")
    assert err == "" and hooks == 0 and str(sp / "_pep660_static/main") not in path
    assert str(repo) not in path and str(repo) + os.sep not in path  # nor the real folder shown to ty


def test_clean_command_leaves_nothing_generated(tmp_path: Path, wheel: Path) -> None:
    sp = venv(tmp_path / "venv")
    python = venv_python(tmp_path / "venv")
    install(python, wheel)
    repo = files(tmp_path / "repo", {"psix/__init__.py": ""})
    setuptools(sp, "psix", {"psix": f"{repo}/psix"})
    start(python)
    assert overlay(sp) == {"psix": "real"}
    subprocess.run([str(python), "-m", "pep660_static", "clean"], check=True, capture_output=True, env=env())
    assert not {"_pep660_static", "_pep660_static.d", "01_pep660_static.pth"} & set(os.listdir(sp))
