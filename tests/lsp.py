"""A minimal editor: starts a language server opened on a folder, as VS Code does with Pylance, and asks
what Cmd-click (go to definition) and the Problems panel show."""

import json
import os
import subprocess
import threading
import time
from pathlib import Path
from typing import IO, Any, Self
from urllib.parse import unquote

Json = dict[str, Any]


class Editor:
    def __init__(self, server: Path, folder: Path, python: Path, env: dict[str, str]) -> None:
        self.folder, self.python = folder.resolve(), python
        self._proc = subprocess.Popen([str(server), "--stdio"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                      stderr=subprocess.DEVNULL, env=env, cwd=self.folder)
        assert self._proc.stdin and self._proc.stdout
        self._in: IO[bytes] = self._proc.stdin
        self._replies: dict[int, Json | list[Json] | None] = {}
        self._diagnostics: dict[str, list[Json]] = {}
        self._changed = time.monotonic()
        self._lock = threading.Condition()
        self._ids = iter(range(1, 1 << 30))
        threading.Thread(target=self._read, args=(self._proc.stdout,), daemon=True).start()
        uri = self.folder.as_uri()
        capabilities = {
            "workspace": {"configuration": True},
            "textDocument": {"publishDiagnostics": {}, "declaration": {}},  # as VS Code: go to definition prefers source
        }
        folders = [{"uri": uri, "name": "w"}]
        init = {"processId": os.getpid(), "rootUri": uri, "workspaceFolders": folders, "capabilities": capabilities}
        self._request("initialize", init)
        self._send({"jsonrpc": "2.0", "method": "initialized", "params": {}})
        self._send({"jsonrpc": "2.0", "method": "workspace/didChangeConfiguration", "params": {"settings": {}}})

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_: object) -> None:
        self._proc.kill()
        self._proc.wait()

    def _send(self, msg: Json) -> None:
        body = json.dumps(msg).encode()
        self._in.write(b"Content-Length: %d\r\n\r\n" % len(body) + body)
        self._in.flush()

    def _settings(self, section: str | None) -> Json:
        analysis = {"typeCheckingMode": "basic", "diagnosticMode": "openFilesOnly"}
        if section in ("python", "basedpyright", "pyright"):
            return {"pythonPath": str(self.python), "analysis": analysis}
        return analysis if section and section.endswith(".analysis") else {}

    def _read(self, out: IO[bytes]) -> None:
        while True:
            headers: dict[str, str] = {}
            while (line := out.readline().decode()) not in ("\r\n", ""):
                key, _, value = line.partition(":")
                headers[key.lower()] = value.strip()
            if not headers:
                return
            msg: Json = json.loads(out.read(int(headers["content-length"])))
            if "id" in msg and "method" in msg:  # a request from the server
                items = msg["params"].get("items", []) if msg["method"] == "workspace/configuration" else None
                result = [self._settings(i.get("section")) for i in items] if items is not None else None
                self._send({"jsonrpc": "2.0", "id": msg["id"], "result": result})
            elif "id" in msg:
                with self._lock:
                    self._replies[msg["id"]] = msg.get("result")
                    self._lock.notify_all()
            elif msg.get("method") == "textDocument/publishDiagnostics":
                with self._lock:
                    self._diagnostics[msg["params"]["uri"]] = msg["params"]["diagnostics"]
                    self._changed = time.monotonic()

    def _request(self, method: str, params: Json) -> Json | list[Json] | None:
        i = next(self._ids)
        self._send({"jsonrpc": "2.0", "id": i, "method": method, "params": params})
        with self._lock:
            assert self._lock.wait_for(lambda: i in self._replies, timeout=120), method
            return self._replies.pop(i)

    def open(self, rel: str) -> str:
        path = self.folder / rel
        text = path.read_text(encoding="utf-8")
        doc = {"uri": path.as_uri(), "languageId": "python", "version": 1, "text": text}
        self._send({"jsonrpc": "2.0", "method": "textDocument/didOpen", "params": {"textDocument": doc}})
        return text

    def definition(self, rel: str, line: int, word: str) -> list[str]:
        """Where Cmd-click on `word` (its last occurrence on 1-based `line`) lands: paths relative to the
        opened folder when inside it."""
        text = self.open(rel)
        pos = {"line": line - 1, "character": text.splitlines()[line - 1].rindex(word)}
        doc = {"uri": (self.folder / rel).as_uri()}
        found = self._request("textDocument/definition", {"textDocument": doc, "position": pos})
        locations = found if isinstance(found, list) else [found] if found else []
        return [self._rel(loc.get("targetUri") or loc["uri"]) for loc in locations]

    def problems(self, *rels: str) -> dict[str, list[str]]:
        """The errors of each file once the server has settled: 'line N: message'."""
        for rel in rels:
            self.open(rel)
        uris = [(self.folder / r).as_uri() for r in rels]
        deadline = time.monotonic() + 120
        while time.monotonic() < deadline:  # every file reported, then 3 s without news
            with self._lock:
                if all(u in self._diagnostics for u in uris) and time.monotonic() - self._changed > 3:
                    break
            time.sleep(0.2)
        with self._lock:
            got = {r: self._diagnostics.get(u, []) for r, u in zip(rels, uris, strict=True)}
        return {r: [f"line {d['range']['start']['line'] + 1}: {d['message'].splitlines()[0]}" for d in ds
                    if d.get("severity", 1) == 1] for r, ds in got.items()}

    def _rel(self, uri: str) -> str:
        path = Path(unquote(uri.removeprefix("file://")))
        return str(path.relative_to(self.folder)) if path.is_relative_to(self.folder) else str(path)
