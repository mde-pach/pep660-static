"""Judge results/raw.json: one check per (case, installer, place, tool, probe), each with its expected outcome.

What a tool should answer comes from what Python does (imports run with `-I`, as any program):

    the probe is...                     ty, pyright, basedpyright, mypy                 ruff
    editable code                       resolved and checked                            the project's own code from
                                                                                        inside it*, third-party from an app
    a regular install                   resolved; mypy skips it (no py.typed)           third-party
    a folder added by hand              resolved; mypy skips it                         either
    a stub-only distribution            resolved and checked                            either
    not importable by Python            from an app: unresolved (accepting it is wrong)  third-party
                                        in the project: as with the editable install
                                        alone, or rejected (tools add the project folder)
                                        beside the package in its folder (`neighbours`),
                                        with pep660-static: either (the folder is shown
                                        as it is, so the package has its real path)

    * either, when a regular install also provides that name.

An answer also passes when the same tool gives it with the library installed normally ("normal"):
that is the tool's own behaviour, not something editable installs cause.

ruff never reads the environment: run directly, it gets editable code right only where a normal install
does too; through `pep660-static run` (the outside column) it must always be right.

Columns: editable (nothing done: the problem), outside (pep660-static used from outside the
environment), inside (installed in the environment; ty after one Python start), inside_cold (ty
before any Python start), inside_compiled (ty after an install that compiles bytecode).
Plus, per cell: Python imports the same files with pep660-static used either way, and using it from
outside changes nothing in the environment or the project.

Every case also shows its problem: some answer is wrong with the editable install alone, except in the cells
of ALONE_OK, measured to be right already (pep660-static must keep them so). Otherwise a case could pass with
or without pep660-static and prove nothing.

Usage:  python tests/integration/score.py     Writes results/summary.md and results/checks.json;
exits 1 if a check other than the editable install alone (and ty before any Python start) fails.
"""

import json
from collections import Counter, defaultdict
from typing import Any

from cases import FIXTURES, Fixture
from env import RESULTS

Json = dict[str, Any]
CHECKERS = ("ty", "pyright", "basedpyright", "mypy")
NOT_OK = {"unresolved", "skipped"}
# installers with which the editable install alone already gets every answer right (measured)
ALONE_OK: dict[str, set[str]] = {
    "handwritten-pth": {"none"},  # a folder line: what tools read anyway
    "st-uninstalled": {"none"}, "uninstalled-flat": {"none"}, "uninstalled-python-dir": {"none"},
    "uninstalled-subdir": {"none"},  # nothing installed: nothing to fix
    "hatch-renamed": {"pdm", "pip", "poetry", "uv"},
    "ns-into-regular-pkg": {"pip", "uv"},
    "st-renamed@compat": {"pip", "uv"},  # compat mode: folder lines
    "hatch-flat@exact": {"pdm", "poetry", "uv"}, "hatch-src@exact": {"pdm", "poetry", "uv"},
    "pdm-lib@editables": {"pdm", "poetry", "uv"}, "pdm-src@editables": {"pdm", "poetry", "uv"},
    "st-legacy-develop": {"pip"},
}
COLUMNS = ("editable", "outside", "inside", "inside_cold", "inside_compiled")
NAMES = {"problem": "Each case shows its problem alone (or is measured right alone)",
         "python": "Python's own imports (the reference)", "editable": "Editable install alone (the problem)",
         "outside": "pep660-static used from outside", "inside": "pep660-static installed in the environment",
         "inside_cold": "  ty before any Python start (nothing built yet: expected to fail)", "inside_compiled": "  ty after `uv sync --compile-bytecode`",
         "unchanged": "Python's imports and your files unchanged"}


def is_regular(fx: Fixture, i: int) -> bool:
    path = fx.modules[i].path
    return any(path == t or path.startswith(t.rstrip("/") + "/") for t in fx.regular_targets)


def where(row: Json, fx: Fixture, i: int) -> str:
    holder = fx.modules[i].target()
    local = row["imports"]["local"]
    if holder in local:
        return "local" if local[holder] != "error" else "absent"
    h = row["imports"]["holders"].get(holder, {})
    if not fx.runtime_expected and row["frontend"] != "none":
        return "stub_only"  # stubs never import at run time: they exist for the tools
    if "error" in h or not h.get("has_f"):
        return "absent"
    if is_regular(fx, i):
        return "regular"
    return "path" if row["frontend"] == "none" else "editable"


def expected(row: Json, fx: Fixture, vantage: str, tool: str, i: int, alone: str | None, col: str) -> set[str] | None:
    """Accepted answers; None: not judged."""
    top, w = fx.modules[i].name, where(row, fx, i)
    if tool == "ruff":  # the ruff probe imports the bare top-level name: judge it by that name
        tops = [where(row, fx, j) for j, m in enumerate(fx.modules) if m.name == top]
        w = next((x for x in ("editable", "stub_only", "regular", "path") if x in tops), w)
        shared = any(m.name == top and is_regular(fx, j) for j, m in enumerate(fx.modules))
        if top == "tests":  # both places hold their own tests/ folder (the probe file is there)
            return {"ok"}
        if vantage == "consumer" and top in {n.split("/")[0] for n in fx.consumer_files}:
            return {"ok"}
        if shared:
            return {"ok", "third_party"}
        if vantage == "consumer":
            return {"third_party"} if w != "stub_only" else {"ok", "third_party"}
        if w == "editable":
            return {"ok"}
        if w == "regular":
            return {"third_party"}
        if w in ("path", "stub_only"):
            return {"ok", "third_party"}
        return None if alone is None else {alone, "ok"}  # the project's own code, even if Python cannot import it
    if fx.modules[i].target() in fx.neighbours and col != "editable":
        return {"ok", "silent", *NOT_OK}  # resolved (checked, or a bare import), or not
    if w == "local":
        return {"ok"} if vantage == "consumer" else None
    if w in ("editable", "stub_only"):
        return {"ok"}
    if w in ("regular", "path"):
        return {"skipped"} if tool == "mypy" else {"ok"}
    if vantage == "consumer":
        return NOT_OK
    return None if alone is None else {alone, *NOT_OK}


def answer(fx: Fixture, tool: str, vals: list[str], i: int) -> str:
    got = vals[i]
    if tool == "mypy" and got == "silent":  # mypy reports a missing module once per file
        earlier = [vals[j] for j in range(i) if fx.modules[j].target() == fx.modules[i].target()]
        got = next((v for v in earlier if v in NOT_OK), got)
    return got


def judge(row: Json, fx: Fixture, vantage: str, col: str, status: Json, alone: Json | None, normal: Json | None) -> list[Json]:
    out: list[Json] = []
    for tool in (*CHECKERS, "ruff"):
        vals = status.get(tool)
        if not vals:
            continue
        for i in range(len(vals)):
            got = answer(fx, tool, vals, i)
            base = alone.get(tool, [None] * len(vals))[i] if alone else None
            want = expected(row, fx, vantage, tool, i, base, col)
            if want is None:
                continue
            nvals = (normal or {}).get(tool) or []
            # ruff through `pep660-static run` is given the answer: it must be right, whatever a normal install gives
            strict = col == "editable" or (tool == "ruff" and col == "outside")
            as_normal = not strict and i < len(nvals) and answer(fx, tool, nvals, i) == got
            c = {"column": col, "vantage": vantage, "tool": tool, "probe": fx.modules[i].target(),
                 "where": where(row, fx, i), "want": sorted(want), "got": got, "pass": got in want or as_normal}
            if got not in want and as_normal:
                c["why"] = "same as a normal install"
            out.append(c)
    if "mypy_src" in status and alone and "mypy_src" in alone:
        want_src = sorted({"ok", *alone["mypy_src"]})
        out.append({"column": col, "vantage": vantage, "tool": "mypy_src", "probe": "(project folders)", "where": "-",
                    "want": want_src, "got": status["mypy_src"][0], "pass": status["mypy_src"][0] in want_src})
    return out


def python_checks(row: Json, fx: Fixture) -> list[Json]:
    """What the case says Python does, checked against Python."""
    if row.get("install") and row["install"]["code"] != 0:
        return []
    out: list[Json] = []
    for m in fx.modules:
        if m.local:
            got_file = row["imports"]["local"].get(m.target(), "error")
            rel = m.path.strip("/")
            ok = f"/{rel}/" in got_file
            want, got = f"consumer/{rel}", f"consumer/{rel}" if ok else got_file
        else:
            h = row["imports"]["holders"].get(m.target(), {})
            got_file = h.get("real", "")
            if m.target() in fx.unreachable or f"{m.target()}@{row['frontend']}" in fx.unreachable:
                want, got = "unreachable", "unreachable" if "error" in h else f"imported from {got_file}"
            elif not fx.runtime_expected or row["frontend"] == "none":
                continue
            elif m.target() in fx.site_holders or any(m.path == t or m.path.startswith(t.rstrip("/") + "/") for t in fx.regular_targets):
                want, got = "site-packages", "site-packages" if "site-packages" in got_file else (got_file or h.get("error", "?"))
            else:
                rel = m.path.strip("/")
                ok = "error" not in h and (rel in ("", ".") or f"/{rel}/" in got_file or got_file.endswith(f"/{rel}"))
                want, got = f".../{rel}", f".../{rel}" if ok else (got_file or h.get("error", "?"))
        out.append({"column": "python", "vantage": "-", "tool": "python", "probe": m.target(), "where": "-",
                    "want": [want], "got": got, "pass": got == want})
    return out


def same_imports(a: Json, b: Json) -> bool:
    def files(x: Json) -> tuple[dict[str, Any], Any]:
        return {k: v.get("file") for k, v in x["holders"].items()}, x["local"]

    return files(a) == files(b)


def unchanged_checks(row: Json) -> list[Json]:
    out = []
    for key, what in (("imports_outside", "imports, pep660-static used from outside"),
                      ("imports_inside", "imports, pep660-static installed")):
        if key in row:
            ok = same_imports(row["imports"], row[key])
            out.append({"column": "unchanged", "vantage": "-", "tool": "python", "probe": what, "where": "-",
                        "want": ["same files"], "got": "same files" if ok else "changed", "pass": ok})
    for place, changed in row.get("outside_changed", {}).items():
        out.append({"column": "unchanged", "vantage": "-", "tool": "files", "probe": f"{place}, used from outside",
                    "where": "-", "want": ["nothing changed"], "got": "nothing changed" if not changed else ", ".join(changed[:5]),
                    "pass": not changed})
    return out


def problem_checks(checks: list[Json]) -> list[Json]:
    """Per editable install: something is wrong with it alone, unless ALONE_OK says it is measured right."""
    broken: dict[tuple[str, str], bool] = {}
    for c in checks:
        if c["column"] == "editable":
            key = (c["case"], c["frontend"])
            broken[key] = broken.get(key, False) or not c["pass"]
    out = []
    for (case, frontend), wrong in sorted(broken.items()):
        want = frontend not in ALONE_OK.get(case, set())
        out.append({"case": case, "frontend": frontend, "set": "-", "column": "problem", "vantage": "-",
                    "tool": "all", "probe": "editable install alone", "where": "-",
                    "want": ["some answer wrong" if want else "every answer right"],
                    "got": "some answer wrong" if wrong else "every answer right", "pass": wrong == want})
    return out


def main() -> int:
    raw = json.loads((RESULTS / "raw.json").read_text())
    sets: list[str] = raw["meta"]["sets"]
    fixtures = {f.id: f for f in FIXTURES}
    normals = {r["case"]: r["normal"] for r in raw["normal"] if "error" not in r}
    checks: list[Json] = []
    for row in raw["cells"]:
        cell = {"case": row["case"], "frontend": row["frontend"]}
        if "error" in row:
            checks.append({**cell, "set": "-", "column": "harness", "vantage": "-", "tool": "harness", "probe": "-",
                           "where": "-", "want": ["no error"], "got": row["error"][:200], "pass": False})
            continue
        fx = fixtures[row["case"]]
        checks += [{**cell, "set": "-", **c} for c in python_checks(row, fx) + unchanged_checks(row)]
        for s in sets:
            for v in row["vantages"]:
                alone = row["editable"][s][v]["status"]
                normal = normals.get(row["case"], {}).get(s, {}).get(v, {}).get("status")
                inside = dict(row["inside"][s][v]["status"])
                inside["ty"] = row["inside_warm"][s][v]["status"]["ty"]  # ty after one Python start
                for col, status in (("editable", alone), ("outside", row["outside"][s][v]["status"]), ("inside", inside),
                                    ("inside_cold", row["inside_cold"][s][v]["status"]),
                                    ("inside_compiled", row["inside_compiled"][s][v]["status"])):
                    checks += [{**cell, "set": s, **c} for c in judge(row, fx, v, col, status, alone, normal)]
    checks += problem_checks(checks)
    (RESULTS / "checks.json").write_text(json.dumps(checks, indent=1))

    meta = raw["meta"]
    lines = ["# Integration results", "",
             f"{meta['generated']}, {meta['platform']}, shard {meta['shard']}, {meta['wheel']}.", "",
             f"{len({r['case'] for r in raw['cells']})} cases, {len(raw['cells'])} editable installs, "
             f"{len(normals)} normal installs as reference.", ""]
    rows = [("-", "problem"), ("-", "python"), *((s, col) for s in sets for col in COLUMNS)]
    rows += [("-", "unchanged"), ("-", "harness")]
    lines += ["| Checkers | | Checks | Passed | Failed | Failed by tool |", "|---|---|---:|---:|---:|---|"]
    for s, col in rows:
        cs = [c for c in checks if c["column"] == col and c["set"] == s]
        if not cs:
            continue
        failed = [c for c in cs if not c["pass"]]
        by_tool = ", ".join(f"{t} {n}" for t, n in sorted(Counter(c["tool"] for c in failed).items())) or "-"
        versions = ", ".join(f"{k} {v}" for k, v in meta["versions"][s].items()) if s != "-" else ""
        lines.append(f"| {versions} | {NAMES.get(col, col)} | {len(cs)} | {len(cs) - len(failed)} | {len(failed)} | {by_tool} |")
    failing: dict[tuple[str, str, str], list[str]] = defaultdict(list)
    for c in checks:
        if not c["pass"] and c["column"] not in ("editable", "inside_cold"):
            failing[(c["set"], c["column"], c["case"])].append(
                f"{c['frontend']}/{c['vantage']} {c['tool']} {c['probe']}: want {'|'.join(c['want'])}, got {c['got']}")
    lines += ["", "## Failing checks" if failing else "No failing check."]
    for (s, col, case), items in sorted(failing.items()):
        lines.append(f"- **{s} {col}**, {case}: " + "; ".join(items[:6]) + (" …" if len(items) > 6 else ""))
    (RESULTS / "summary.md").write_text("\n".join(lines) + "\n")
    print("\n".join(lines))
    return 1 if failing else 0


if __name__ == "__main__":
    raise SystemExit(main())
