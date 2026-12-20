"""Shared pieces of the integration tests: tools, environments, installs, what Python imports, and
running the type checkers.

Every installer and checker version comes from tools.toml. They are installed into .tools/ and run from
there, never from the environment under test, the way globally installed tools are.
"""

import json
import os
import re
import shutil
import subprocess
import tempfile
import tomllib
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from cases import SETUPTOOLS_LEGACY, Fixture, Frontend

HERE = Path(__file__).resolve().parent
TOOLS = HERE / ".tools"
RESULTS = HERE / "results"
CONFIG: dict[str, Any] = tomllib.loads((HERE / "tools.toml").read_text())
INSTALLERS = TOOLS / "installers" / "bin"
UV = str(INSTALLERS / "uv")
PIP = f"pip=={CONFIG['installers']['pip']}"
CHECKERS = ("ty", "pyright", "basedpyright", "mypy", "ruff")

Json = dict[str, Any]


def clean_env(**extra: str) -> dict[str, str]:
    drop = {"VIRTUAL_ENV", "CONDA_PREFIX", "PYTHONPATH", "PYTHONHOME", "UV_PROJECT_ENVIRONMENT", "MYPYPATH"}
    env = {k: v for k, v in os.environ.items() if k not in drop}
    env.update(extra)
    return env


@dataclass
class Proc:
    cmd: list[str]
    code: int
    out: str
    err: str


def sh(cmd: list[str], cwd: Path, env: dict[str, str] | None = None, timeout: int = 900) -> Proc:
    p = subprocess.run(
        cmd, cwd=cwd, env=env or clean_env(), capture_output=True, text=True, timeout=timeout, check=False
    )
    return Proc(cmd, p.returncode, p.stdout, p.stderr)


# ---------------------------------------------------------------------------- tools


def checker_sets() -> dict[str, dict[str, str]]:
    sets: dict[str, dict[str, str]] = CONFIG["checkers"]
    return sets


def _bin(folder: Path) -> Path:
    """A venv's scripts folder."""
    return folder / ("Scripts" if os.name == "nt" else "bin")


def checker_bin(name: str) -> Path:
    return _bin(TOOLS / f"checkers-{name}")


def _venv(folder: Path, packages: list[str]) -> None:
    """A venv holding exactly `packages`, rebuilt when the list changes."""
    stamp = folder / "pinned.txt"
    python = _bin(folder) / ("python.exe" if os.name == "nt" else "python")
    if (
        stamp.is_file()
        and stamp.read_text() == "\n".join(packages)
        and python.exists()
        and subprocess.run([str(python), "-c", ""], capture_output=True, check=False).returncode == 0
    ):  # restored from a cache: still usable
        return
    uv = shutil.which("uv")
    if uv is None:
        raise SystemExit("uv is needed to install the tools (https://docs.astral.sh/uv/)")
    shutil.rmtree(folder, ignore_errors=True)
    subprocess.run([uv, "venv", "-q", "--python", "3.13", str(folder)], check=True)
    subprocess.run([uv, "pip", "install", "-q", "--python", str(python), *packages], check=True)
    stamp.write_text("\n".join(packages))


def ensure_tools(sets: list[str]) -> None:
    """Install the tools, then run pyright once per version: it downloads its own package on first use,
    which must not happen in several checks at once."""
    os.environ.setdefault("PYRIGHT_PYTHON_CACHE_DIR", str(TOOLS / "pyright-cache"))
    _venv(TOOLS / "installers", [f"{k}=={v}" for k, v in CONFIG["installers"].items()])
    for name in sets:
        ensure_checkers(name)


def ensure_checkers(name: str) -> Path:
    """One checker set of tools.toml, installed once and kept in .tools/; returns its scripts folder."""
    os.environ.setdefault("PYRIGHT_PYTHON_CACHE_DIR", str(TOOLS / "pyright-cache"))
    _venv(checker_bin(name).parent, [f"{k}=={v}" for k, v in checker_sets()[name].items()])
    subprocess.run([str(checker_bin(name) / "pyright"), "--version"], check=True, capture_output=True)
    return checker_bin(name)


def tool_versions(sets: list[str]) -> Json:
    return {"installers": CONFIG["installers"], **{name: checker_sets()[name] for name in sets}}


# ---------------------------------------------------------------------------- the project on disk


@dataclass
class Work:
    root: Path
    repo: Path  # the project, as installed
    consumer: Path  # a separate app using the same environment


def write_case(fx: Fixture, prefix: str) -> Work:
    root = Path(tempfile.mkdtemp(prefix=f"{prefix}-{fx.id.replace('@', '-')}-", dir=os.environ.get("INTEGRATION_WORK")))
    repo = root / fx.repo_dirname
    if fx.repo_link:  # the project is reached through a link to its real folder
        real = root / "disk" / fx.repo_dirname
        real.mkdir(parents=True)
        repo.symlink_to(real, target_is_directory=True)
    for rel, text in fx.files.items():
        f = repo / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text)
    (repo / "tests").mkdir(exist_ok=True)
    (repo / "tests" / "test_check.py").write_text(check_file(fx))
    subprocess.run(["git", "init", "-q", str(repo)], check=True)  # real projects are git repositories
    consumer = root / "consumer"
    (consumer / "tests").mkdir(parents=True)
    (consumer / "tests" / "test_check.py").write_text(check_file(fx))
    for name, text in fx.consumer_files.items():
        (consumer / name).parent.mkdir(parents=True, exist_ok=True)
        (consumer / name).write_text(text)
    return Work(root, repo, consumer)


def done(work: Work) -> None:
    if not os.environ.get("INTEGRATION_KEEP"):
        shutil.rmtree(work.root, ignore_errors=True)


def listing(folder: Path) -> dict[str, int]:
    """Every file and folder with its modification time (bytecode caches left out)."""
    out: dict[str, int] = {}
    for p in folder.rglob("*"):
        if "__pycache__" in p.parts:
            continue
        try:
            out[str(p.relative_to(folder))] = p.lstat().st_mtime_ns
        except OSError:
            pass
    return out


# ---------------------------------------------------------------------------- environment and installs


@dataclass
class Env:
    python: Path
    site: Path
    is_venv: bool
    root: Path  # venv folder or base Python prefix

    @property
    def target(self) -> str:
        """How tools are pointed at it: the venv folder, or the base interpreter."""
        return str(self.root if self.is_venv else self.python)


def make_env(work: Path, frontend: Frontend, version: str) -> Env:
    if frontend == "uv-system":  # a base Python of its own, not a venv
        inst = work / "base-python"
        sh([UV, "python", "install", version, "--install-dir", str(inst), "--no-bin"], work)
        found = sorted(inst.glob("cpython-*/bin/python3"))
        if not found:
            raise RuntimeError(f"no base python in {inst}")
        py = found[0]
        root = py.parent.parent
        is_venv = False
    else:
        root = work / "venv"
        sh([UV, "venv", "-q", "--python", version, str(root)], work)
        py = root / "bin" / "python"
        is_venv = True
    site = sh([str(py), "-I", "-c", "import sysconfig; print(sysconfig.get_paths()['purelib'])"], work).out.strip()
    return Env(py, Path(site), is_venv, root)


def _pip(env: Env, *args: str) -> list[str]:
    return [
        UV,
        "pip",
        "install",
        "-q",
        "--python",
        str(env.python),
        *([] if env.is_venv else ["--system", "--break-system-packages"]),
        *args,
    ]


def prepare(fx: Fixture, frontend: Frontend, repo: Path, env: Env, work: Path) -> None:
    """Build tools and regular (not editable) installs the case needs first."""
    pre = list(fx.preinstall) + ([SETUPTOOLS_LEGACY] if frontend == "setup-develop" else [])
    if pre:
        sh(_pip(env, *pre), work)
    if fx.regular_targets:
        p = sh(_pip(env, *[str(repo / t) for t in fx.regular_targets]), work)
        if p.code != 0:
            raise RuntimeError(f"regular install failed: {(p.err or p.out)[-1500:]}")


def install_editable(fx: Fixture, frontend: Frontend, work: Work, env: Env) -> Proc | None:
    """Install the case editable with the real installer and build backend."""
    repo = work.repo
    cs = [a for k, v in fx.config_settings.items() for a in ("--config-settings", f"{k}={v}")]
    targets = [str(repo / t) for t in fx.install_targets]
    editables = [a for t in targets for a in ("-e", t)]
    nbi = ["--no-build-isolation"] if fx.no_build_isolation else []
    path = f"{env.python.parent}{os.pathsep}{INSTALLERS}{os.pathsep}{os.environ['PATH']}"
    active = clean_env(PATH=path)
    p: Proc | None
    if frontend == "none":
        p = None
    elif frontend in ("pip", "pip-vcs"):
        sh([UV, "pip", "install", "-q", "--python", str(env.python), PIP], work.root)
        if frontend == "pip-vcs":  # pip -e git+...: pip checks the project out into <venv>/src/<name>
            git = ["git", "-c", "user.name=case", "-c", "user.email=case@example.invalid"]
            sh(["git", "add", "-A"], repo)
            sh([*git, "commit", "-q", "-m", "case"], repo)
            editables = ["-e", f"git+file://{repo}#egg={fx.dist_name}"]
        p = sh([str(env.python), "-m", "pip", "install", "--no-input", "-q", *nbi, *cs, *editables], work.root, active)
    elif frontend in ("uv", "uv-system"):
        p = sh(_pip(env, *nbi, *cs, *editables), work.root, active)
    elif frontend == "uv-sync":
        p = sh(
            [UV, "sync", "--project", str(repo), "--python", fx.python, *fx.sync_args],
            work.root,
            clean_env(UV_PROJECT_ENVIRONMENT=str(env.root)),
        )
    elif frontend == "poetry":
        # poetry installs a project's own code with a path line of its own, whatever its build backend;
        # the backend's editable install (and its import hook) comes with an editable path dependency
        app = work.root / "poetry-app"
        app.mkdir()
        (app / "pyproject.toml").write_text(
            '[project]\nname = "poetry-app"\nversion = "0"\nrequires-python = ">=3.11"\n'
            "[tool.poetry]\npackage-mode = false\n"
        )
        p = sh(
            [str(INSTALLERS / "poetry"), "add", "--no-interaction", "--editable", str(repo)],
            app,
            clean_env(PATH=path, VIRTUAL_ENV=str(env.root), POETRY_VIRTUALENVS_CREATE="false"),
        )
    elif frontend == "pdm":  # `pdm install`: the project itself, editable, into the chosen interpreter
        pdm = str(INSTALLERS / "pdm")
        quiet = clean_env(PATH=path, PDM_CHECK_UPDATE="false")
        sh([pdm, "use", "-f", "-q", str(env.python)], repo, quiet)
        p = sh([pdm, "install"], repo, quiet)
    elif frontend == "setup-develop":
        p = None
        for t in targets:
            p = sh([str(env.python), "setup.py", "-q", "develop"], Path(t), active)
            if p.code != 0:
                break
    else:
        raise ValueError(frontend)
    for name, text in fx.site_files.items():  # hand-written start-up files
        (env.site / name).write_text(text.replace("{repo}", str(repo)))
    if frontend == "pip-vcs":
        work.repo = env.root / "src" / fx.dist_name
    return p


def normal_targets(fx: Fixture, repo: Path) -> list[Path]:
    """What a normal (not editable) install builds: the targets, or a virtual uv workspace's members."""
    out: list[Path] = []
    for t in fx.install_targets:
        root = repo / t
        data = tomllib.loads((root / "pyproject.toml").read_text()) if (root / "pyproject.toml").is_file() else {}
        members = data.get("tool", {}).get("uv", {}).get("workspace", {}).get("members", [])
        if "project" not in data and members:
            out += sorted(m for pattern in members for m in root.glob(pattern) if (m / "pyproject.toml").is_file())
        else:
            out.append(root)
    return out


def install_normal(fx: Fixture, work: Work, env: Env) -> Proc:
    cs = [a for k, v in fx.config_settings.items() if k != "editable_mode" for a in ("--config-settings", f"{k}={v}")]
    nbi = ["--no-build-isolation"] if fx.no_build_isolation else []
    return sh(
        _pip(env, *nbi, *cs, *map(str, normal_targets(fx, work.repo))),
        work.root,
        clean_env(PATH=f"{env.python.parent}{os.pathsep}{os.environ['PATH']}"),
    )


# ---------------------------------------------------------------------------- what Python imports

ORACLE = r"""
import importlib, json, os, sys
out = {}
for h in json.loads(sys.argv[1]):
    try:
        m = importlib.import_module(h)
        out[h] = {"file": m.__file__, "real": os.path.realpath(m.__file__), "has_f": hasattr(m, "f")}
    except Exception as e:
        out[h] = {"error": repr(e)}
print(json.dumps(out))
"""


def imports(fx: Fixture, env: Env, work: Work) -> Json:
    """Where Python imports each probe from: isolated (-I, as any program), and from the app's folder."""
    p = sh([str(env.python), "-I", "-c", ORACLE, json.dumps([m.target() for m in fx.modules])], work.root)
    out: Json = {"holders": json.loads(p.out) if p.code == 0 else {}, "error": p.err[-1500:] if p.code else ""}
    local: Json = {}
    for m in fx.modules:
        if m.local:
            q = sh([str(env.python), "-c", f"import {m.target()}; print({m.target()}.__file__)"], work.consumer)
            local[m.target()] = q.out.strip() if q.code == 0 else "error"
    out["local"] = local
    return out


# ---------------------------------------------------------------------------- the checkers


def check_file(fx: Fixture) -> str:
    """One import per probe, then a call with the wrong type: a checker that resolves the import reports it."""
    lines: list[str] = []
    for i, m in enumerate(fx.modules):
        if m.bare:
            lines += [f"import {m.target()} as f_{i}", f"print(f_{i})"]
        else:
            lines += [f"from {m.target()} import f as f_{i}", f'f_{i}("not an int")']
    return "\n".join(lines) + "\n"


@dataclass
class Diag:
    line: int
    code: str
    msg: str


def parse_ty(out: str, fname: str) -> list[Diag]:
    return [
        Diag(int(m.group(2)), m.group(3), m.group(4))
        for m in re.finditer(r"^(.*?):(\d+):\d+: \w+\[([\w-]+)\] (.*)$", out, re.MULTILINE)
        if m.group(1).endswith(fname)
    ]


def parse_pyright(out: str, fname: str) -> list[Diag]:
    try:
        data: Json = json.loads(out)
    except json.JSONDecodeError:
        return [Diag(0, "crash", out[-500:])]
    return [
        Diag(d["range"]["start"]["line"] + 1, d.get("rule", d["severity"]), d["message"][:300])
        for d in data.get("generalDiagnostics", [])
        if d["file"].endswith(fname)
    ]


def parse_mypy(out: str, fname: str) -> list[Diag]:
    return [
        Diag(int(m.group(2)), m.group(4), m.group(3)[:300])
        for m in re.finditer(r"^(.*?):(\d+): (?:error|note): (.*?)(?:\s+\[([\w-]+)\])?$", out, re.MULTILINE)
        if m.group(1).endswith(fname) and m.group(4)
    ]


UNRESOLVED = {
    "unresolved-import",
    "reportMissingImports",
    "import-not-found",
    "reportAttributeAccessIssue",
    "missing-module-member",
    "attr-defined",
}
SKIPPED = {"import-untyped"}
ARG_ERROR = {"invalid-argument-type", "reportArgumentType", "arg-type"}


def classify(diags: list[Diag], n: int) -> list[str]:
    """Per probe: ok (resolved and checked), unresolved, skipped (mypy: no py.typed), silent, crash."""
    res: list[str] = []
    for i in range(n):
        il, cl = 2 * i + 1, 2 * i + 2
        on_import = {d.code for d in diags if d.line == il}
        on_call = {d.code for d in diags if d.line == cl}
        if on_import & SKIPPED:
            res.append("skipped")
        elif on_import & UNRESOLVED:
            res.append("unresolved")
        elif on_call & ARG_ERROR:
            res.append("ok")
        elif any(d.code == "crash" for d in diags):
            res.append("crash")
        else:
            res.append("silent")
    return res


@dataclass
class Handover:
    """Folders handed to the checkers the way `pep660-static run` does (empty: nothing handed over), and
    pep660-static itself, which ruff is run through (`pep660-static run -- ruff check`)."""

    folders: list[str] = field(default_factory=list)
    tool: Path | None = None


def run_checkers(fx: Fixture, env: Env, folder: Path, hand: Handover, project: bool, bin: Path) -> Json:
    """Every checker of `bin` on `folder`/tests/test_check.py; `project`: the folder is the installed project."""
    rel, fname, n, py = "tests/test_check.py", "test_check.py", len(fx.modules), str(env.python)
    res: Json = {}
    raw: Json = {}
    extra = [a for d in hand.folders for a in ("--extra-search-path", d)]
    penv = (
        clean_env(PYTHONPATH=os.pathsep.join(hand.folders), PYTHONDONTWRITEBYTECODE="1")
        if hand.folders
        else clean_env()
    )

    p = sh([str(bin / "ty"), "check", "--output-format", "concise", *extra, "--python", env.target, rel], folder)
    d = parse_ty(p.out, fname)
    res["ty"], raw["ty"] = classify(d, n), [asdict(x) for x in d] or (p.out + p.err)[-500:]

    for tool in ("pyright", "basedpyright"):
        p = sh([str(bin / tool), "--outputjson", "--pythonpath", py, rel], folder, penv)
        d = parse_pyright(p.out, fname)
        res[tool], raw[tool] = classify(d, n), [asdict(x) for x in d]

    mypy = [
        str(bin / "mypy"),
        "--no-incremental",
        "--cache-dir",
        os.devnull,
        "--python-executable",
        py,
        "--no-error-summary",
    ]
    p = sh([*mypy, "--show-error-codes", rel], folder, penv)
    d = parse_mypy(p.out, fname)
    res["mypy"], raw["mypy"] = classify(d, n), [asdict(x) for x in d] or p.out[-500:]
    if project:  # mypy on the project's own source folders, as people run it (`mypy src`)
        roots = sorted({str(Path(m.path).parent) if m.path != "." else "." for m in fx.modules})
        text = (q := sh([*mypy, *roots], folder, penv)).out + q.err
        res["mypy_src"] = [
            "found_twice"
            if "found twice" in text
            else "duplicate_module"
            if "Duplicate module" in text
            else "in_pythonpath"
            if "PYTHONPATH" in text
            else "crash"
            if q.code == 2
            else "ok"
        ]
        raw["mypy_src"] = text[-800:]

    # ruff: does it count each module as the project's own code (import sorting puts it last)
    probe_dir = folder / "tests" / "ruff_probe"
    probe_dir.mkdir(parents=True, exist_ok=True)
    for i, m in enumerate(fx.modules):
        (probe_dir / f"probe_{i}.py").write_text(
            f"import os\n\nimport aaa_third\n\nimport {m.name}\n\nprint(os, aaa_third, {m.name})\n"
        )
    via = [str(hand.tool), "run", "--python", env.target, "--"] if hand.tool else []
    p = sh(
        [
            *via,
            str(bin / "ruff"),
            "check",
            "--no-cache",
            "--select",
            "I001",
            "--output-format",
            "json",
            "tests/ruff_probe",
        ],
        folder,
    )
    try:
        flagged = {Path(x["filename"]).stem for x in json.loads(p.out)}
        res["ruff"] = ["third_party" if f"probe_{i}" in flagged else "ok" for i in range(n)]
    except json.JSONDecodeError:
        res["ruff"] = ["crash"] * n
    shutil.rmtree(probe_dir)
    return {"status": res, "diagnostics": raw}


def run_everywhere(fx: Fixture, env: Env, work: Work, hand: Handover, sets: list[str]) -> Json:
    """Every checker set, from the project itself and from a separate app."""
    return {
        s: {
            v: run_checkers(
                fx, env, work.repo if v == "project" else work.consumer, hand, v == "project", checker_bin(s)
            )
            for v in fx.vantages
        }
        for s in sets
    }


def ty_only(fx: Fixture, env: Env, work: Work, sets: list[str]) -> Json:
    out: Json = {}
    for s in sets:
        out[s] = {}
        for v in fx.vantages:
            folder = work.repo if v == "project" else work.consumer
            p = sh(
                [
                    str(checker_bin(s) / "ty"),
                    "check",
                    "--output-format",
                    "concise",
                    "--python",
                    env.target,
                    "tests/test_check.py",
                ],
                folder,
            )
            out[s][v] = {"status": {"ty": classify(parse_ty(p.out, "test_check.py"), len(fx.modules))}}
    return out
