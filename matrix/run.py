"""Run every case with the real installers, build backends and tools.

For each case and installer, in a fresh environment:
  1. install the case editable; record what Python imports;
  2. "editable": run every tool, with nothing else (the problem);
  3. "outside": pep660-static installed in a separate environment, never in this one: ask it for the
     folders (`pep660-static path`) and hand them to each tool as `pep660-static run` does; record any
     change to the environment or the project (there must be none);
  4. "inside": install pep660-static into the environment; run ty before any Python start ("cold"),
     after an install that compiles bytecode ("compiled", the uv step that starts Python), then every
     tool, then ty again ("warm"); record what Python imports (it must not change).
And once per case that can be built normally: "normal", the library installed from a built wheel,
not editable, with the same tools. A tool's answer with a normal install is the target.

Usage (from this folder):  uv run python run.py [--only ID ...] [--jobs N] [--wheel PATH]
Writes results/raw.json; `score.py` judges it.
"""

import argparse
import json
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from cases import FIXTURES, Fixture, Frontend
from env import (HERE, RESULTS, UV, Env, Handover, Json, Work, clean_env, done, imports, install_editable, install_normal,
                 listing, make_env, prepare, run_everywhere, sh, tool_versions, ty_only, write_case)

NORMAL_FRONTENDS = ("pip", "uv", "uv-sync", "uv-system", "setup-develop", "pip-vcs")


def changes(before: dict[str, int], after: dict[str, int]) -> list[str]:
    """What changed, leaving out the matrix's own traces: the ruff probe folder it adds and removes in tests/."""
    def own(k: str) -> bool:
        return k == "tests" or k.startswith("tests/ruff_probe")

    return sorted({k for k in before.keys() | after.keys() if before.get(k) != after.get(k) and not own(k)})[:40]


def editable_cell(fx: Fixture, frontend: Frontend, wheel: Path, tool: Path) -> Json:
    t0 = time.time()
    work = write_case(fx, "m")
    row: Json = {"case": fx.id, "frontend": frontend, "vantages": list(fx.vantages)}
    try:
        env = make_env(work.root, frontend, fx.python)
        prepare(fx, frontend, work.repo, env, work.root)
        p = install_editable(fx, frontend, work, env)
        row["install"] = None if p is None else {"code": p.code, "err": (p.err or p.out)[-1500:]}
        row["imports"] = imports(fx, env, work)

        row["editable"] = run_everywhere(fx, env, work, Handover())

        site_before, repo_before = listing(env.site), listing(work.repo)
        q = sh([str(tool), "path", "--python", env.target], work.root,
               clean_env(PEP660_STATIC_CACHE=str(work.root / "cache")))
        row["outside_path"] = {"code": q.code, "out": q.out[-2000:], "err": q.err[-1500:]}
        row["outside"] = run_everywhere(fx, env, work, Handover([x for x in q.out.splitlines() if x.strip()]))
        row["outside_changed"] = {"site-packages": changes(site_before, listing(env.site)),
                                  "project": changes(repo_before, listing(work.repo))}
        row["imports_outside"] = imports(fx, env, work)

        pip = [UV, "pip", "install", "-q", "--python", str(env.python),
               *([] if env.is_venv else ["--system", "--break-system-packages"])]
        row["self_install"] = sh([*pip, str(wheel)], work.root).code
        row["inside_cold"] = ty_only(fx, env, work)
        sh([*pip, "--reinstall-package", "pep660-static", "--compile-bytecode", str(wheel)], work.root)
        row["inside_compiled"] = ty_only(fx, env, work)
        row["inside"] = run_everywhere(fx, env, work, Handover())
        row["inside_warm"] = ty_only(fx, env, work)
        row["imports_inside"] = imports(fx, env, work)
    except Exception as e:  # recorded, not hidden
        row["error"] = repr(e)
    row["seconds"] = round(time.time() - t0, 1)
    done(work)
    return row


def normal_cell(fx: Fixture) -> Json:
    t0 = time.time()
    work = write_case(fx, "n")
    row: Json = {"case": fx.id}
    try:
        env = make_env(work.root, "uv", fx.python)
        prepare(fx, "uv", work.repo, env, work.root)
        p = install_normal(fx, work, env)
        row["install"] = {"code": p.code, "err": (p.err or p.out)[-1500:]}
        if p.code != 0:
            raise RuntimeError("normal install failed")
        row["normal"] = run_everywhere(fx, env, work, Handover())
    except Exception as e:
        row["error"] = repr(e)
    row["seconds"] = round(time.time() - t0, 1)
    done(work)
    return row


def has_normal(fx: Fixture) -> bool:
    """Cases made only of hand-written start-up files, or installing nothing, have no normal install."""
    return not fx.site_files and any(f in NORMAL_FRONTENDS for f in fx.frontends)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", nargs="*", default=[], help="case ids containing any of these")
    ap.add_argument("--jobs", type=int, default=6)
    ap.add_argument("--wheel", type=Path, help="pep660-static wheel (default: built from this repository)")
    a = ap.parse_args()
    scratch = Path(tempfile.mkdtemp(prefix="matrix-tool-"))
    wheel = a.wheel.resolve() if a.wheel else None
    if wheel is None:
        sh([UV, "build", "--wheel", "-q", "--out-dir", str(scratch / "dist"), str(HERE.parent)], HERE)
        wheel = next((scratch / "dist").glob("*.whl"))
    tool_env = scratch / "tool"  # pep660-static used from outside: its own environment
    sh([UV, "venv", "-q", "--python", "3.12", str(tool_env)], scratch)
    sh([UV, "pip", "install", "-q", "--python", str(tool_env / "bin" / "python"), str(wheel)], scratch)
    tool = tool_env / "bin" / "pep660-static"

    chosen = [fx for fx in FIXTURES if not a.only or any(s in fx.id for s in a.only)]
    cells = [(fx, fe) for fx in chosen for fe in fx.frontends]
    normals = [fx for fx in chosen if has_normal(fx)]
    print(f"{len(cells)} editable cells, {len(normals)} normal installs", file=sys.stderr)
    with ThreadPoolExecutor(a.jobs) as ex:
        rows = list(ex.map(lambda c: editable_cell(c[0], c[1], wheel, tool), cells))
        normal_rows = list(ex.map(normal_cell, normals))
    for r in [*rows, *normal_rows]:
        if "error" in r:
            print(f"{r['case']:32} {r.get('frontend', 'normal'):13} {r['error'][:160]}", file=sys.stderr)

    RESULTS.mkdir(exist_ok=True)
    out = RESULTS / "raw.json"
    old: Json = json.loads(out.read_text()) if a.only and out.exists() else {"cells": [], "normal": []}
    keep = {fx.id for fx in chosen}
    meta = {"generated": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "platform": sys.platform, "wheel": wheel.name,
            "tools": tool_versions()}
    out.write_text(json.dumps({
        "meta": meta,
        "cells": [r for r in old["cells"] if r["case"] not in keep] + rows,
        "normal": [r for r in old["normal"] if r["case"] not in keep] + normal_rows,
    }, indent=1))
    print(f"wrote {out}", file=sys.stderr)


if __name__ == "__main__":
    main()
