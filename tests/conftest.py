import os
import shutil
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest
from support import ROOT, env, venv_site

UV = os.environ.get("UV") or shutil.which("uv") or "uv"


@pytest.fixture(autouse=True)
def own_cache(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Outside mode keeps what it builds and learns in a per-user cache: never the real one in tests."""
    monkeypatch.setenv("PEP660_STATIC_CACHE", str(tmp_path / "cache"))


def venv(path: Path) -> Path:
    """A venv of the Python running the tests; returns its site-packages."""
    subprocess.run([UV, "venv", "-q", "--python", sys.executable, str(path)], check=True, env=env())
    return venv_site(path)


@pytest.fixture(scope="session")
def wheel(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Path]:
    out = tmp_path_factory.mktemp("dist")
    subprocess.run([UV, "build", "-q", "--wheel", "--out-dir", str(out), str(ROOT)], check=True, env=env())
    yield next(out.glob("*.whl"))


def install(python: Path, wheel: Path) -> None:
    cmd = [UV, "pip", "install", "-q", "--offline", "--no-deps", "--reinstall", "--python", str(python), str(wheel)]
    subprocess.run(cmd, check=True, env=env())
