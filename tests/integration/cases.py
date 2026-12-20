"""The test cases: one tiny project per way an editable install can be laid out.

Each fixture is a tiny project written from scratch. Every top-level module it
ships has a `core` function `f(x: int) -> int`; the check file calls it with a
`str`, so a checker that resolves the import must report an argument-type error.

Backend versions are pinned in each fixture's `[build-system] requires`, so the
backend that writes the editable install is reproducible.
"""

from dataclasses import dataclass, field, replace
from typing import Literal

SETUPTOOLS = "setuptools==84.2.1"
SETUPTOOLS_LEGACY = "setuptools==63.4.3"  # last release line before PEP 660 support (64.0)
HATCHLING = "hatchling==1.33.0"
PDM_BACKEND = "pdm-backend==2.5.0"
POETRY_CORE = "poetry-core==2.5.0"
FLIT_CORE = "flit_core==4.2.0"
MATURIN = "maturin==1.16.0"
MESON_PYTHON = "meson-python==0.22.1"
SCIKIT_BUILD_CORE = "scikit-build-core==1.1.2"

CORE = "def f(x: int) -> int:\n    return x\n"
# the copy Python does NOT import in the ambiguous fixtures: a checker that picks it reports no error
OTHER = "def f(x: str) -> str:\n    return x\n"
Kind = Literal["package", "module", "namespace"]
Frontend = Literal["pip", "uv", "uv-sync", "uv-system", "none", "setup-develop", "pip-vcs", "poetry", "pdm"]
Vantage = Literal["project", "consumer"]


@dataclass(frozen=True)
class Module:
    name: str  # top-level import name
    path: str  # repository-relative location (package dir or module file)
    kind: Kind = "package"
    # dotted module holding `f`; defaults to `<name>.core` for packages, `<name>` for modules
    holder: str = ""
    # probe with a bare `import <holder>` and no use of it (instead of importing and calling `f`)
    bare: bool = False
    # lives in the folder the checkers are opened from (the consumer), not in the installed project
    local: bool = False

    def target(self) -> str:
        if self.holder:
            return self.holder
        return self.name if self.kind == "module" else f"{self.name}.core"


@dataclass(frozen=True)
class Fixture:
    id: str
    description: str
    files: dict[str, str]
    modules: tuple[Module, ...]
    frontends: tuple[Frontend, ...] = ("pip", "uv")
    config_settings: dict[str, str] = field(default_factory=dict)
    install_targets: tuple[str, ...] = (".",)
    # packages to put in the venv first, for backends that need --no-build-isolation
    preinstall: tuple[str, ...] = ()
    no_build_isolation: bool = False
    python: str = "3.12"
    # directories installed regularly (not editable) before the editable install
    regular_targets: tuple[str, ...] = ()
    # files written into site-packages after the install; "{repo}" is replaced by the repository path
    site_files: dict[str, str] = field(default_factory=dict)
    repo_dirname: str = "repo"
    repo_link: bool = False  # the project is reached through a symbolic link to its real folder
    # where the checkers are opened: the project root, and/or a separate folder using the same environment
    vantages: tuple[Vantage, ...] = ("project", "consumer")
    dist_name: str = ""  # for the pip-vcs frontend (#egg=)
    sync_args: tuple[str, ...] = ()  # extra `uv sync` arguments
    runtime_expected: bool = True  # False for stub-only distributions
    # probe modules Python must NOT be able to import (from outside the project); every other probe
    # must be imported from its declared location (`Module.path`), or from site-packages if regular
    # (`holder@frontend` limits a claim to one installer)
    unreachable: tuple[str, ...] = ()
    # probes the install itself places in site-packages (generated files of an editable install)
    site_holders: tuple[str, ...] = ()
    # files of the consumer's own project, next to its tests/test_check.py
    consumer_files: dict[str, str] = field(default_factory=dict)


def build_system(req: str, backend: str) -> str:
    return f'[build-system]\nrequires = ["{req}"]\nbuild-backend = "{backend}"\n'


ST = build_system(SETUPTOOLS, "setuptools.build_meta")


def pkg(path: str, *, init: str = "") -> dict[str, str]:
    """A regular package at `path` with an `__init__.py` and a `core.py`."""
    return {f"{path}/__init__.py": init, f"{path}/core.py": CORE}


def project(name: str, extra: str = "") -> str:
    return f'[project]\nname = "{name}"\nversion = "0.1.0"\nrequires-python = ">=3.9"\n{extra}'


def setup_py(name: str, body: str) -> str:
    return f'from setuptools import setup\n\nsetup(name="{name}", version="0.1.0", {body})\n'


def _fixtures() -> list[Fixture]:
    fx: list[Fixture] = []

    # --- the five rows of the brief -------------------------------------------------
    fx.append(
        Fixture(
            "st-lib-setuppy",
            "setuptools, setup.py package_dir={'': 'lib'}",
            {
                "pyproject.toml": ST,
                "setup.py": setup_py("pone", 'package_dir={"": "lib"}, packages=["pone"]'),
                **pkg("lib/pone"),
            },
            (Module("pone", "lib/pone"),),
        )
    )
    two_roots = Fixture(
        "st-two-roots",
        "setuptools, setup.py package_dir lib + test/lib/x_test",
        {
            "pyproject.toml": ST,
            "setup.py": setup_py(
                "ptwo", 'package_dir={"": "lib", "x_test": "test/lib/x_test"}, packages=["ptwo", "x_test"]'
            ),
            **pkg("lib/ptwo"),
            **pkg("test/lib/x_test"),
        },
        (Module("ptwo", "lib/ptwo"), Module("x_test", "test/lib/x_test")),
    )
    fx.append(two_roots)
    renamed = Fixture(
        "st-renamed",
        "setuptools, setup.py package_dir={'pthree': 'code/impl'}",
        {
            "pyproject.toml": ST,
            "setup.py": setup_py("pthree", 'package_dir={"pthree": "code/impl"}, packages=["pthree"]'),
            **pkg("code/impl"),
        },
        (Module("pthree", "code/impl"),),
    )
    fx.append(renamed)
    fx.append(
        Fixture(
            "hatch-src",
            "hatchling, src/ layout",
            {"pyproject.toml": build_system(HATCHLING, "hatchling.build") + project("pfour"), **pkg("src/pfour")},
            (Module("pfour", "src/pfour"),),
        )
    )
    fx.append(
        Fixture(
            "st-app-pyproject",
            "setuptools, pyproject package-dir {'' = 'app'}",
            {
                "pyproject.toml": ST
                + project("pfive")
                + '[tool.setuptools]\npackage-dir = {"" = "app"}\npackages = ["pfive"]\n',
                **pkg("app/pfive"),
            },
            (Module("pfive", "app/pfive"),),
        )
    )

    # --- setuptools editable modes on the hook-based layouts --------------------------
    for base in (two_roots, renamed):
        for mode in ("compat", "strict"):
            # compat mode adds one path line to the main root: a second or renamed root cannot be imported
            lost = (
                {"st-two-roots": ("x_test.core",), "st-renamed": ("pthree.core",)}[base.id] if mode == "compat" else ()
            )
            fx.append(
                Fixture(
                    f"{base.id}@{mode}",
                    f"{base.description}, editable_mode={mode}",
                    base.files,
                    base.modules,
                    config_settings={"editable_mode": mode},
                    unreachable=lost,
                )
            )

    # --- more setuptools layouts --------------------------------------------------------
    fx.append(
        Fixture(
            "st-flat",
            "setuptools, flat layout, auto-discovery",
            {"pyproject.toml": ST + project("psix"), **pkg("psix")},
            (Module("psix", "psix"),),
        )
    )
    fx.append(
        Fixture(
            "st-flat-siblings",
            "setuptools flat layout with tests/ and scripts/ beside the package: only psib is installed,"
            " so tests.helpers and scripts.tool must stay unresolved from outside the project",
            {"pyproject.toml": ST + project("psib"), **pkg("psib"), "tests/helpers.py": CORE, "scripts/tool.py": CORE},
            (
                Module("psib", "psib"),
                Module("tests", "tests", "namespace", "tests.helpers"),
                Module("scripts", "scripts", "namespace", "scripts.tool"),
                Module("tests", "tests", "namespace", "tests.helpers", bare=True),
                Module("scripts", "scripts", "namespace", "scripts", bare=True),
            ),
            unreachable=("tests.helpers", "scripts.tool", "scripts"),
        )
    )

    fx.append(
        Fixture(
            "st-flat-regular-tests",
            "setuptools flat layout whose tests/ is a regular package; the consumer has its"
            " own namespace tests/ folder: from the consumer, Python imports tests.mine from it and never sees the"
            " project's tests",
            {"pyproject.toml": ST + project("psit"), **pkg("psit"), "tests/__init__.py": "", "tests/helpers.py": CORE},
            (
                Module("psit", "psit"),
                Module("tests", "tests", holder="tests.helpers"),
                Module("tests", "tests", holder="tests.mine", local=True),
            ),
            unreachable=("tests.helpers",),
            vantages=("consumer",),
            consumer_files={"tests/mine.py": CORE},
        )
    )

    fx.append(
        Fixture(
            "st-consumer-namesake",
            "setuptools flat project psin; the consumer has its own psin/ folder (no"
            " __init__): Python makes psin a namespace package from the consumer's folder, and setuptools' finder"
            " still serves psin.core, so both psin.core and the consumer's psin.notes import",
            {"pyproject.toml": ST + project("psin"), **pkg("psin")},
            (Module("psin", "psin"), Module("psin", "psin", holder="psin.notes", local=True)),
            vantages=("consumer",),
            consumer_files={"psin/notes.py": CORE},
        )
    )

    # --- ambiguous: the same import name from two places. Python imports exactly one copy; ------
    # its `f` takes int, the other copy's takes str, so a checker that picks the wrong copy is silent.
    two = ST + project("dupe-a"), ST + project("dupe-b")
    fx.append(
        Fixture(
            "dup-two-editables-hook",
            "two editable flat projects (setuptools finders) both provide package dupe:"
            " Python asks the finders in .pth order, so a's dupe wins; b's finder still serves dupe.only_b (a child a lacks)",
            {
                "a/pyproject.toml": two[0],
                **pkg("a/dupe"),
                "b/pyproject.toml": two[1],
                "b/dupe/__init__.py": "",
                "b/dupe/core.py": OTHER,
                "b/dupe/only_b.py": CORE,
            },
            (Module("dupe", "a/dupe"), Module("dupe", "b/dupe", holder="dupe.only_b")),
            install_targets=("a", "b"),
        )
    )
    fx.append(
        Fixture(
            "dup-two-editables-path",
            "two editable src-layout projects (path lines) both provide package dupe:"
            " the first path line in .pth order wins, the other copy is unreachable",
            {
                "a/pyproject.toml": two[0],
                **pkg("a/src/dupe"),
                "b/pyproject.toml": two[1],
                "b/src/dupe/__init__.py": "",
                "b/src/dupe/core.py": OTHER,
                "b/src/dupe/only_b.py": CORE,
            },
            (Module("dupe", "a/src/dupe"), Module("dupe", "b/src/dupe", holder="dupe.only_b")),
            install_targets=("a", "b"),
            unreachable=("dupe.only_b",),
        )
    )
    fx.append(
        Fixture(
            "dup-editable-vs-regular",
            "editable flat project a and regular install b both provide dupe:"
            " site-packages is searched first, so the regular copy wins; a's setuptools finder still serves dupe.only_a",
            {
                "a/pyproject.toml": two[0],
                "a/dupe/__init__.py": "",
                "a/dupe/core.py": OTHER,
                "a/dupe/only_a.py": CORE,
                "b/pyproject.toml": two[1],
                **pkg("b/dupe"),
            },
            (Module("dupe", "b/dupe"), Module("dupe", "a/dupe", holder="dupe.only_a")),
            install_targets=("a",),
            regular_targets=("b",),
        )
    )
    fx.append(
        Fixture(
            "dup-hook-vs-path",
            "editable flat project a (finder) and editable src project b (path line) both provide"
            " dupe: path entries are searched before any finder, so b wins; a's finder still serves dupe.only_a",
            {
                "a/pyproject.toml": two[0],
                "a/dupe/__init__.py": "",
                "a/dupe/core.py": OTHER,
                "a/dupe/only_a.py": CORE,
                "b/pyproject.toml": two[1],
                **pkg("b/src/dupe"),
            },
            (Module("dupe", "b/src/dupe"), Module("dupe", "a/dupe", holder="dupe.only_a")),
            install_targets=("a", "b"),
        )
    )
    fx.append(
        Fixture(
            "st-src",
            "setuptools, src/ layout, auto-discovery",
            {"pyproject.toml": ST + project("pseven"), **pkg("src/pseven")},
            (Module("pseven", "src/pseven"),),
        )
    )
    fx.append(
        Fixture(
            "st-namespace",
            "setuptools, PEP 420 namespace acme.widgets under src/",
            {
                "pyproject.toml": ST
                + project("acme-widgets")
                + '[tool.setuptools.packages.find]\nwhere = ["src"]\nnamespaces = true\n',
                **pkg("src/acme/widgets"),
            },
            (Module("acme", "src/acme", "namespace", holder="acme.widgets.core"),),
        )
    )
    fx.append(
        Fixture(
            "st-namespace-split",
            "setuptools, namespace acme split over lib/ and plugins/",
            {
                "pyproject.toml": ST,
                "setup.py": setup_py(
                    "acme-split",
                    'package_dir={"acme.a": "lib/acme/a", "acme.b": "plugins/acme/b"}, packages=["acme.a", "acme.b"]',
                ),
                **pkg("lib/acme/a"),
                **pkg("plugins/acme/b"),
            },
            (
                Module("acme", "lib/acme", "namespace", holder="acme.a.core"),
                Module("acme", "plugins/acme", "namespace", holder="acme.b.core"),
            ),
        )
    )
    fx.append(
        Fixture(
            "st-py-modules-root",
            "setuptools, py-modules at the root",
            {"pyproject.toml": ST + project("psolo") + '[tool.setuptools]\npy-modules = ["psolo"]\n', "psolo.py": CORE},
            (Module("psolo", "psolo.py", "module"),),
        )
    )
    fx.append(
        Fixture(
            "st-py-modules-lib",
            "setuptools, py-modules under lib/",
            {
                "pyproject.toml": ST
                + project("plib")
                + '[tool.setuptools]\npy-modules = ["plib"]\npackage-dir = {"" = "lib"}\n',
                "lib/plib.py": CORE,
            },
            (Module("plib", "lib/plib.py", "module"),),
        )
    )
    fx.append(
        Fixture(
            "st-legacy-develop",
            "setuptools 63 (pre PEP 660), setup.py package_dir lib",
            {
                "pyproject.toml": build_system(SETUPTOOLS_LEGACY, "setuptools.build_meta"),
                "setup.py": setup_py("plegacy", 'package_dir={"": "lib"}, packages=["plegacy"]'),
                **pkg("lib/plegacy"),
            },
            (Module("plegacy", "lib/plegacy"),),
            python="3.11",  # setuptools 63 cannot import on 3.12
            frontends=(
                "pip",
                "setup-develop",
            ),  # pip 26.3 has no `setup.py develop` fallback; setup-develop is the legacy path
        )
    )
    fx.append(
        Fixture(
            "st-uninstalled",
            "setuptools src/ layout, never installed",
            {"pyproject.toml": ST + project("punin"), **pkg("src/punin")},
            (Module("punin", "src/punin"),),
            frontends=("none",),
        )
    )
    fx.append(
        Fixture(
            "st-renamed-system",
            "setuptools renamed package installed into a base (non-venv) Python",
            renamed.files,
            renamed.modules,
            frontends=("uv-system",),
        )
    )

    fx.append(
        Fixture(
            "st-flat-in-subdir",
            "setuptools flat layout in backend/ of a larger repository (checker opened at repo root)",
            {"backend/pyproject.toml": ST + project("psub"), **pkg("backend/psub")},
            (Module("psub", "backend/psub"),),
            install_targets=("backend",),
        )
    )
    fx.append(
        Fixture(
            "pdm-lib@editables",
            "pdm-backend, package-dir = lib, editable-backend = editables",
            {
                "pyproject.toml": build_system(PDM_BACKEND, "pdm.backend")
                + project("ppdml")
                + '[tool.pdm.build]\npackage-dir = "lib"\neditable-backend = "editables"\n',
                **pkg("lib/ppdml"),
            },
            (Module("ppdml", "lib/ppdml"),),
            unreachable=(
                "ppdml.core@uv",
                "ppdml.core@pdm",
                "ppdml.core@poetry",
            ),  # uv, pdm and poetry do not install the `editables` runtime dependency
        )
    )

    # --- hatchling ---------------------------------------------------------------------
    hb = build_system(HATCHLING, "hatchling.build")
    fx.append(
        Fixture(
            "hatch-src@exact",
            "hatchling, src/ layout, dev-mode-exact",
            {
                "pyproject.toml": hb + project("peight") + "[tool.hatch.build]\ndev-mode-exact = true\n",
                **pkg("src/peight"),
            },
            (Module("peight", "src/peight"),),
            unreachable=(
                "peight.core@uv",
                "peight.core@pdm",
                "peight.core@poetry",
            ),  # uv, pdm and poetry do not install the `editables` runtime dependency
        )
    )
    fx.append(
        Fixture(
            "hatch-renamed",
            "hatchling, wheel sources rename code/impl -> pnine",
            {
                "pyproject.toml": hb
                + project("pnine")
                + '[tool.hatch.build.targets.wheel]\npackages = ["code/impl"]\n[tool.hatch.build.targets.wheel.sources]\n"code/impl" = "pnine"\n',
                **pkg("code/impl"),
            },
            (Module("pnine", "code/impl"),),
        )
    )
    fx.append(
        Fixture(
            "hatch-lib-packages",
            "hatchling, wheel packages = ['lib/pten']",
            {
                "pyproject.toml": hb + project("pten") + '[tool.hatch.build.targets.wheel]\npackages = ["lib/pten"]\n',
                **pkg("lib/pten"),
            },
            (Module("pten", "lib/pten"),),
        )
    )

    # --- other pure-python backends ---------------------------------------------------------
    fx.append(
        Fixture(
            "pdm-lib",
            "pdm-backend, package-dir = lib",
            {
                "pyproject.toml": build_system(PDM_BACKEND, "pdm.backend")
                + project("ppdm")
                + '[tool.pdm.build]\npackage-dir = "lib"\n',
                **pkg("lib/ppdm"),
            },
            (Module("ppdm", "lib/ppdm"),),
        )
    )
    fx.append(
        Fixture(
            "pdm-src@editables",
            "pdm-backend, src/ layout, editable-backend = editables",
            {
                "pyproject.toml": build_system(PDM_BACKEND, "pdm.backend")
                + project("ppdme")
                + '[tool.pdm.build]\neditable-backend = "editables"\n',
                **pkg("src/ppdme"),
            },
            (Module("ppdme", "src/ppdme"),),
            unreachable=(
                "ppdme.core@uv",
                "ppdme.core@pdm",
                "ppdme.core@poetry",
            ),  # uv, pdm and poetry do not install the `editables` runtime dependency
        )
    )
    fx.append(
        Fixture(
            "poetry-lib",
            "poetry-core, packages include from lib",
            {
                "pyproject.toml": build_system(POETRY_CORE, "poetry.core.masonry.api")
                + project("ppoet")
                + '[tool.poetry]\npackages = [{ include = "ppoet", from = "lib" }]\n',
                **pkg("lib/ppoet"),
            },
            (Module("ppoet", "lib/ppoet"),),
        )
    )
    fx.append(
        Fixture(
            "flit-src",
            "flit-core, src/ layout",
            {
                "pyproject.toml": build_system(FLIT_CORE, "flit_core.buildapi")
                + '[project]\nname = "pflit"\nversion = "0.1.0"\ndescription = "x"\n',
                **pkg("src/pflit"),
            },
            (Module("pflit", "src/pflit"),),
        )
    )

    # --- compiled backends -------------------------------------------------------------------
    fx.append(
        Fixture(
            "maturin-mixed",
            "maturin, python-source = python, module pmat._native",
            {
                "pyproject.toml": build_system(MATURIN, "maturin")
                + project("pmat")
                + '[tool.maturin]\npython-source = "python"\nmodule-name = "pmat._native"\nfeatures = ["pyo3/extension-module"]\n',
                "Cargo.toml": '[package]\nname = "pmat"\nversion = "0.1.0"\nedition = "2021"\n\n[lib]\nname = "_native"\n'
                'crate-type = ["cdylib"]\n\n[dependencies]\npyo3 = "0.27"\n',
                "src/lib.rs": "use pyo3::prelude::*;\n\n#[pymodule]\nfn _native(_m: &Bound<'_, PyModule>) -> PyResult<()> {\n    Ok(())\n}\n",
                **pkg("python/pmat"),
            },
            (Module("pmat", "python/pmat"),),
        )
    )
    fx.append(
        Fixture(
            "meson-python",
            "meson-python, sources installed from pmeson/",
            {
                "pyproject.toml": build_system(MESON_PYTHON, "mesonpy") + project("pmeson"),
                "meson.build": "project('pmeson', version: '0.1.0')\npy = import('python').find_installation()\n"
                "py.install_sources(['pmeson/__init__.py', 'pmeson/core.py'], subdir: 'pmeson')\n",
                **pkg("pmeson"),
            },
            (Module("pmeson", "pmeson"),),
            preinstall=(MESON_PYTHON, "meson", "ninja"),
            no_build_isolation=True,
        )
    )
    fx.append(
        Fixture(
            "skbuild-src",
            "scikit-build-core, wheel.packages = src/pskb (redirect mode)",
            {
                "pyproject.toml": build_system(SCIKIT_BUILD_CORE, "scikit_build_core.build")
                + project("pskb")
                + '[tool.scikit-build]\nwheel.packages = ["src/pskb"]\n',
                "CMakeLists.txt": "cmake_minimum_required(VERSION 3.15)\nproject(${SKBUILD_PROJECT_NAME} LANGUAGES NONE)\n",
                **pkg("src/pskb"),
            },
            (Module("pskb", "src/pskb"),),
        )
    )

    # --- monorepo: uv workspace with two members ---------------------------------------------
    fx.append(
        Fixture(
            "uv-workspace",
            "uv workspace: packages/alpha (hatchling src) + packages/beta (setuptools renamed)",
            {
                "pyproject.toml": project("root", 'dependencies = ["alpha", "beta"]\n')
                + '[tool.uv]\npackage = false\n[tool.uv.workspace]\nmembers = ["packages/*"]\n'
                "[tool.uv.sources]\nalpha = { workspace = true }\nbeta = { workspace = true }\n",
                "packages/alpha/pyproject.toml": hb + project("alpha"),
                **pkg("packages/alpha/src/alpha"),
                "packages/beta/pyproject.toml": ST
                + project("beta")
                + '[tool.setuptools]\npackage-dir = {"beta" = "impl"}\npackages = ["beta"]\n',
                **pkg("packages/beta/impl"),
            },
            (Module("alpha", "packages/alpha/src/alpha"), Module("beta", "packages/beta/impl")),
            frontends=("pip", "uv-sync"),
            install_targets=("packages/alpha", "packages/beta"),
        )
    )
    fx += issue_fixtures()
    return fx


EXTEND = "__path__ = __import__('pkgutil').extend_path(__path__, __name__)\n"
DECLARE = "__import__('pkg_resources').declare_namespace(__name__)\n"
HB = build_system(HATCHLING, "hatchling.build")
ST_LEGACY = build_system(SETUPTOOLS_LEGACY, "setuptools.build_meta")
FIND_NS = '[tool.setuptools.packages.find]\nnamespaces = true\ninclude = ["{}*"]\n'


def hatch_ns_member(d: str, dist: str, ns: str, sub: str) -> dict[str, str]:
    return {
        f"{d}/pyproject.toml": HB + project(dist) + f'[tool.hatch.build.targets.wheel]\npackages = ["src/{ns}"]\n',
        f"{d}/src/{ns}/{sub}/__init__.py": "",
        f"{d}/src/{ns}/{sub}/core.py": CORE,
    }


def issue_fixtures() -> list[Fixture]:
    """Cases taken from reported issues (see notes/case-catalogue.md and data/r1_case_assignment.json)."""
    fx: list[Fixture] = []
    ns2 = (
        Module("acme", "a/src/acme", "namespace", holder="acme.a.core"),
        Module("acme", "b/src/acme", "namespace", holder="acme.b.core"),
    )

    # --- namespaces spread over several distributions ------------------------------------------
    fx.append(
        Fixture(
            "ns-pep420-editables-pth",
            "PEP 420 namespace acme over two editable hatchling src projects",
            {**hatch_ns_member("a", "acme-a", "acme", "a"), **hatch_ns_member("b", "acme-b", "acme", "b")},
            ns2,
            install_targets=("a", "b"),
        )
    )
    fx.append(
        Fixture(
            "ns-pep420-editables-hook",
            "PEP 420 namespace acme over two editable setuptools flat projects (finder each)",
            {
                "a/pyproject.toml": ST + project("acme-a") + FIND_NS.format("acme"),
                **pkg("a/acme/a"),
                "b/pyproject.toml": ST + project("acme-b") + FIND_NS.format("acme"),
                **pkg("b/acme/b"),
            },
            (
                Module("acme", "a/acme", "namespace", holder="acme.a.core"),
                Module("acme", "b/acme", "namespace", holder="acme.b.core"),
            ),
            install_targets=("a", "b"),
        )
    )
    fx.append(
        Fixture(
            "ns-pep420-editable-wheel",
            "PEP 420 namespace acme: portion a editable (hatchling src), portion b a regular install",
            {**hatch_ns_member("a", "acme-a", "acme", "a"), **hatch_ns_member("b", "acme-b", "acme", "b")},
            ns2,
            install_targets=("a",),
            regular_targets=("b",),
        )
    )
    pk = {
        "a/acme/__init__.py": EXTEND,
        **pkg("a/acme/a"),
        "b/acme/__init__.py": EXTEND,
        **pkg("b/acme/b"),
        "b/pyproject.toml": ST + project("acme-b") + '[tool.setuptools]\npackages = ["acme", "acme.b"]\n',
    }
    pk_mods = (Module("acme", "a/acme", holder="acme.a.core"), Module("acme", "b/acme", holder="acme.b.core"))
    fx.append(
        Fixture(
            "ns-pkgutil-editable-wheel",
            "pkgutil extend_path namespace acme: a editable (setuptools finder), b regular",
            {**pk, "a/pyproject.toml": ST + project("acme-a") + '[tool.setuptools]\npackages = ["acme", "acme.a"]\n'},
            pk_mods,
            install_targets=("a",),
            regular_targets=("b",),
        )
    )
    fx.append(
        Fixture(
            "ns-pkgutil-legacy-wheel",
            "pkgutil extend_path namespace acme: a legacy `setup.py develop`, b regular",
            {**pk, "a/setup.py": setup_py("acme-a", 'packages=["acme", "acme.a"]')},
            pk_mods,
            install_targets=("a",),
            regular_targets=("b",),
            frontends=("setup-develop",),
            python="3.11",
        )
    )
    fx.append(
        Fixture(
            "ns-pkg-resources-legacy-wheel",
            "pkg_resources declare_namespace acme: a legacy develop, b regular",
            {
                "a/acme/__init__.py": DECLARE,
                **pkg("a/acme/a"),
                "a/setup.py": setup_py("acme-a", 'packages=["acme", "acme.a"], namespace_packages=["acme"]'),
                "b/acme/__init__.py": DECLARE,
                **pkg("b/acme/b"),
                "b/pyproject.toml": ST_LEGACY,
                "b/setup.py": setup_py("acme-b", 'packages=["acme", "acme.b"], namespace_packages=["acme"]'),
            },
            pk_mods,
            install_targets=("a",),
            regular_targets=("b",),
            frontends=("setup-develop",),
            python="3.11",
        )
    )
    fx.append(
        Fixture(
            "ns-airflow",
            "uv workspace root ships regular airflow/ (extend_path); member contributes src/airflow/sdk",
            {
                "pyproject.toml": HB
                + project("airflow-core", 'dependencies = ["task-sdk"]\n')
                + '[tool.hatch.build.targets.wheel]\npackages = ["airflow"]\n'
                '[tool.uv.workspace]\nmembers = ["task-sdk"]\n[tool.uv.sources]\ntask-sdk = { workspace = true }\n',
                "airflow/__init__.py": EXTEND,
                **pkg("airflow/models"),
                "task-sdk/pyproject.toml": HB
                + project("task-sdk")
                + '[tool.hatch.build.targets.wheel]\npackages = ["src/airflow"]\n',
                **pkg("task-sdk/src/airflow/sdk"),
            },
            (
                Module("airflow", "airflow", holder="airflow.models.core"),
                Module("airflow", "task-sdk/src/airflow", "namespace", holder="airflow.sdk.core"),
            ),
            frontends=("uv-sync",),
        )
    )
    fx.append(
        Fixture(
            "ns-into-regular-pkg",
            "editable project adds discord/ext/mine into namespace discord.ext of a regular package",
            {
                "a/pyproject.toml": ST + project("discord-mine") + FIND_NS.format("discord"),
                **pkg("a/discord/ext/mine"),
                "b/pyproject.toml": ST + project("discord") + "[tool.setuptools.packages.find]\nnamespaces = true\n",
                "b/discord/__init__.py": "",
                **pkg("b/discord/ext/commands"),
            },
            (
                Module("discord", "a/discord", "namespace", holder="discord.ext.mine.core"),
                Module("discord", "b/discord", holder="discord.ext.commands.core"),
            ),
            install_targets=("a",),
            regular_targets=("b",),
            unreachable=("discord.ext.mine.core",),
        )
    )
    fx.append(
        Fixture(
            "st-ns-flat-finder",
            "setuptools, flat-layout PEP 420 namespace nion.utils (finder)",
            {"pyproject.toml": ST + project("nionutils") + FIND_NS.format("nion"), **pkg("nion/utils")},
            (Module("nion", "nion", "namespace", holder="nion.utils.core"),),
        )
    )
    fx.append(
        Fixture(
            "st-ns-src-parent-excluded",
            "setuptools, find_namespace_packages(where=src, include=['org.*'])",
            {
                "pyproject.toml": ST,
                "setup.py": 'from setuptools import find_namespace_packages, setup\n\nsetup(name="org-pkg", version="0.1.0", '
                'package_dir={"": "src"}, packages=find_namespace_packages(where="src", include=["org.*"]))\n',
                **pkg("src/org/pkg"),
            },
            (Module("org", "src/org", "namespace", holder="org.pkg.core"),),
        )
    )
    fx.append(
        Fixture(
            "pdm-ns-src",
            "pdm-backend, includes = ['src/namespace'], PEP 420 namespace under src",
            {
                "pyproject.toml": build_system(PDM_BACKEND, "pdm.backend")
                + project("namespace-package")
                + '[tool.pdm.build]\nincludes = ["src/namespace"]\n',
                **pkg("src/namespace/package"),
            },
            (Module("namespace", "src/namespace", "namespace", holder="namespace.package.core"),),
        )
    )

    # --- setuptools mappings that force the finder hook -------------------------------------------
    fx.append(
        Fixture(
            "st-pkgdir-rename-pyproject",
            "setuptools, pyproject package-dir {pfoo = 'src'}, package files directly in src/",
            {
                "pyproject.toml": ST
                + project("pfoo")
                + '[tool.setuptools]\npackage-dir = {pfoo = "src"}\npackages = ["pfoo"]\n',
                "src/__init__.py": "",
                "src/core.py": CORE,
            },
            (Module("pfoo", "src"),),
        )
    )
    fx.append(
        Fixture(
            "st-pkg-at-root",
            "setuptools, pyproject package-dir {testbed = '.'} (repository root is the package)",
            {
                "pyproject.toml": ST
                + project("testbed")
                + '[tool.setuptools]\npackage-dir = {testbed = "."}\npackages = ["testbed"]\n',
                "__init__.py": "",
                "core.py": CORE,
            },
            (Module("testbed", "."),),
        )
    )
    fx.append(
        Fixture(
            "st-dotted-at-root",
            "setuptools, setup.py package_dir {'org.my.x': '.'}",
            {
                "pyproject.toml": ST,
                "setup.py": setup_py("org-my-x", 'package_dir={"org.my.x": "."}, packages=["org.my.x"]'),
                "__init__.py": "",
                "core.py": CORE,
            },
            (Module("org", ".", "namespace", holder="org.my.x.core"),),
        )
    )
    fx.append(
        Fixture(
            "st-cfg-dotted-unrelated",
            "setuptools setup.cfg packages = root.package, package_dir root.package = root/package/src",
            {
                "pyproject.toml": ST,
                "setup.cfg": "[metadata]\nname = root-package\nversion = 0.1.0\n\n[options]\npackages = root.package\n"
                "package_dir =\n    root.package = root/package/src\n",
                **pkg("root/package/src"),
            },
            (Module("root", "root", "namespace", holder="root.package.core"),),
        )
    )
    fx.append(
        Fixture(
            "st-pkgdir-dotted-pymodules",
            "setuptools setup.py package_dir {'examplelib': 'src/examplelib'} + py_modules ['examplelib.system']",
            {
                "pyproject.toml": ST,
                "setup.py": setup_py(
                    "examplelib",
                    'package_dir={"examplelib": "src/examplelib"}, packages=["examplelib"], '
                    'py_modules=["examplelib.system"]',
                ),
                **pkg("src/examplelib"),
                "src/examplelib/system.py": CORE,
            },
            (Module("examplelib", "src/examplelib", holder="examplelib.system"),),
        )
    )
    fx.append(
        Fixture(
            "st-find-two-roots-pyproject",
            "setuptools, pyproject packages.find where = ['src/python', 'tests']",
            {
                "pyproject.toml": ST
                + project("pmulti")
                + '[tool.setuptools.packages.find]\nwhere = ["src/python", "tests"]\n',
                **pkg("src/python/pmulti"),
                **pkg("tests/ptests"),
            },
            (Module("pmulti", "src/python/pmulti"), Module("ptests", "tests/ptests")),
        )
    )

    # --- plain-path installs ----------------------------------------------------------------------
    fx.append(
        Fixture(
            "st-legacy-flat",
            "legacy `setup.py develop`, flat layout (the project root itself goes on sys.path)",
            {"setup.py": setup_py("plf", 'packages=["plf"]'), **pkg("plf")},
            (Module("plf", "plf"),),
            frontends=("setup-develop",),
            python="3.11",
        )
    )
    fx.append(
        Fixture(
            "handwritten-pth",
            "a hand-written .pth in site-packages pointing at libs/ (no build backend)",
            {**pkg("libs/pa"), **pkg("libs/pb")},
            (Module("pa", "libs/pa"), Module("pb", "libs/pb")),
            frontends=("none",),
            site_files={"mylibs.pth": "{repo}/libs\n"},
        )
    )
    fx.append(
        Fixture(
            "poetry-flat",
            "poetry-core, flat layout (.pth to the project root)",
            {
                "pyproject.toml": build_system(POETRY_CORE, "poetry.core.masonry.api")
                + project("ppf")
                + '[tool.poetry]\npackages = [{ include = "ppf" }]\n',
                **pkg("ppf"),
            },
            (Module("ppf", "ppf"),),
        )
    )
    fx.append(
        Fixture(
            "st-vcs-editable",
            "pip install -e git+file://...#egg= (checkout in <venv>/src/<name>), setuptools flat",
            {"pyproject.toml": ST + project("pvcs"), **pkg("pvcs")},
            (Module("pvcs", "pvcs"),),
            frontends=("pip-vcs",),
            vantages=("consumer",),
            dist_name="pvcs",
        )
    )

    # --- compiled / other backends -------------------------------------------------------------
    fx.append(
        Fixture(
            "skbuild-generated",
            "scikit-build-core redirect: src/pskg sources + a CMake-installed generated module pskg.gen",
            {
                "pyproject.toml": build_system(SCIKIT_BUILD_CORE, "scikit_build_core.build")
                + project("pskg")
                + '[tool.scikit-build]\nwheel.packages = ["src/pskg"]\n',
                "CMakeLists.txt": "cmake_minimum_required(VERSION 3.15)\nproject(${SKBUILD_PROJECT_NAME} LANGUAGES NONE)\n"
                'file(WRITE ${CMAKE_CURRENT_BINARY_DIR}/gen.py "def f(x: int) -> int:\\n    return x\\n")\n'
                "install(FILES ${CMAKE_CURRENT_BINARY_DIR}/gen.py DESTINATION pskg)\n",
                **pkg("src/pskg"),
            },
            (Module("pskg", "src/pskg"), Module("pskg", "src/pskg", holder="pskg.gen")),
            site_holders=("pskg.gen",),
        )
    )
    fx.append(
        Fixture(
            "hatch-flat@exact",
            "hatchling, flat layout, dev-mode-exact",
            {"pyproject.toml": HB + project("phfe") + "[tool.hatch.build]\ndev-mode-exact = true\n", **pkg("phfe")},
            (Module("phfe", "phfe"),),
            unreachable=(
                "phfe.core@uv",
                "phfe.core@pdm",
                "phfe.core@poetry",
            ),  # uv, pdm and poetry do not install the `editables` runtime dependency
        )
    )
    fx.append(
        Fixture(
            "uvbuild-flat",
            "uv_build, module-root = '' (flat layout)",
            {
                "pyproject.toml": build_system("uv_build==0.13.13", "uv_build")
                + project("puvb")
                + '[tool.uv.build-backend]\nmodule-root = ""\n',
                **pkg("puvb"),
            },
            (Module("puvb", "puvb"),),
        )
    )

    # --- location --------------------------------------------------------------------------------
    fx.append(
        Fixture(
            "st-flat-subdir-samename",
            "setuptools flat project bar/ whose package is bar/bar, checker opened at the parent",
            {"bar/pyproject.toml": ST + project("bar"), **pkg("bar/bar")},
            (Module("bar", "bar/bar"),),
            install_targets=("bar",),
        )
    )
    fx.append(
        Fixture(
            "st-flat-path-space",
            "setuptools flat project in a folder whose path contains a space",
            {"pyproject.toml": ST + project("pspace"), **pkg("pspace")},
            (Module("pspace", "pspace"),),
            repo_dirname="my repo",
        )
    )
    fx.append(
        Fixture(
            "st-flat-path-unicode",
            "setuptools flat project in a folder whose path has non-ASCII letters",
            {"pyproject.toml": ST + project("puni"), **pkg("puni")},
            (Module("puni", "puni"),),
            repo_dirname="projét ünï",
        )
    )
    fx.append(
        Fixture(
            "hatch-src-path-unicode",
            "hatchling src/ layout (a .pth path line) in a folder whose path has non-ASCII letters",
            {"pyproject.toml": build_system(HATCHLING, "hatchling.build") + project("phuni"), **pkg("src/phuni")},
            (Module("phuni", "src/phuni"),),
            repo_dirname="projét ünï",
        )
    )
    fx.append(
        Fixture(
            "st-flat-via-link",
            "setuptools flat project reached through a symbolic link (installed from the link path)",
            {"pyproject.toml": ST + project("plnk"), **pkg("plnk")},
            (Module("plnk", "plnk"),),
            repo_link=True,
        )
    )
    fx.append(
        Fixture(
            "hatch-src-via-link",
            "hatchling src/ layout reached through a symbolic link (installed from the link path)",
            {"pyproject.toml": build_system(HATCHLING, "hatchling.build") + project("phlnk"), **pkg("src/phlnk")},
            (Module("phlnk", "src/phlnk"),),
            repo_link=True,
        )
    )
    fx.append(
        Fixture(
            "uninstalled-python-dir",
            "never installed, package under python/ next to python/tests",
            {
                "pyproject.toml": ST + project("pmy") + '[tool.setuptools]\npackage-dir = {"" = "python"}\n',
                **pkg("python/pmy"),
                "python/tests/__init__.py": "",
            },
            (Module("pmy", "python/pmy"),),
            frontends=("none",),
        )
    )

    fx.append(
        Fixture(
            "uninstalled-subdir",
            "never installed; another_workdir/ imports src.api (its own src/), checker opened at the parent",
            {**pkg("another_workdir/src/api"), "another_workdir/src/__init__.py": "", "another_workdir/main.py": ""},
            (Module("src", "another_workdir/src", holder="src.api.core"),),
            frontends=("none",),
            vantages=("project",),
            runtime_expected=False,  # imports only work when run from inside another_workdir/
        )
    )
    fx.append(
        Fixture(
            "uninstalled-flat",
            "never installed, flat layout (pkg/ at the root, pyproject [project] only)",
            {"pyproject.toml": project("pflatu"), **pkg("pflatu")},
            (Module("pflatu", "pflatu"),),
            frontends=("none",),
            vantages=("project",),
        )
    )

    # --- workspaces / monorepos ------------------------------------------------------------------
    fx.append(
        Fixture(
            "uv-workspace-shared-ns",
            "uv virtual workspace: two members share PEP 420 namespace ai_algo under src/",
            {
                "pyproject.toml": '[tool.uv.workspace]\nmembers = ["packages/*"]\n',
                **hatch_ns_member("packages/one", "ai-algo-one", "ai_algo", "one"),
                **hatch_ns_member("packages/two", "ai-algo-two", "ai_algo", "two"),
            },
            (
                Module("ai_algo", "packages/one/src/ai_algo", "namespace", holder="ai_algo.one.core"),
                Module("ai_algo", "packages/two/src/ai_algo", "namespace", holder="ai_algo.two.core"),
            ),
            frontends=("uv-sync",),
            sync_args=("--all-packages",),
        )
    )
    fx.append(
        Fixture(
            "monorepo-no-workspace",
            "sibling projects libs/alpha (hatchling src) + libs/beta (setuptools src), one venv, no workspace",
            {
                "libs/alpha/pyproject.toml": HB + project("alpha"),
                **pkg("libs/alpha/src/alpha"),
                "libs/beta/pyproject.toml": ST + project("beta"),
                **pkg("libs/beta/src/beta"),
            },
            (Module("alpha", "libs/alpha/src/alpha"), Module("beta", "libs/beta/src/beta")),
            install_targets=("libs/alpha", "libs/beta"),
        )
    )

    # --- stub packages ---------------------------------------------------------------------------
    fx.append(
        Fixture(
            "stubs-only-editable",
            "stub-only distribution pstub-stubs installed editable (setuptools)",
            {
                "pyproject.toml": ST
                + project("pstub-stubs")
                + '[tool.setuptools]\npackages = ["pstub-stubs"]\n[tool.setuptools.package-data]\n"pstub-stubs" = ["*.pyi"]\n',
                "pstub-stubs/__init__.pyi": "",
                "pstub-stubs/core.pyi": "def f(x: int) -> int: ...\n",
            },
            (Module("pstub", "pstub-stubs"),),
            runtime_expected=False,
        )
    )
    return fx


def _with_project_installers(fx: Fixture) -> Fixture:
    """Add pdm (`pdm install`: the project itself, editable) and poetry (`poetry add --editable`: the
    project as an editable path dependency of an app) to every single-project case they can read: a
    `[project]` table at the root, nothing installed beforehand."""
    simple = fx.install_targets == (".",) and not (
        fx.regular_targets or fx.site_files or fx.config_settings or fx.no_build_isolation or fx.repo_link
    )
    if simple and "[project]" in fx.files.get("pyproject.toml", "") and {"pip", "uv"} <= set(fx.frontends):
        return replace(fx, frontends=(*fx.frontends, "poetry", "pdm"))
    return fx


FIXTURES: list[Fixture] = [_with_project_installers(fx) for fx in _fixtures()]
