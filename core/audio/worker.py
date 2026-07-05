"""Generic stdio worker client: drive a Python subprocess (living in its OWN venv, so its deps
can't collide with the core's) over newline-delimited JSON. Used for engines whose dependency
trees conflict with ours — Chatterbox TTS (pins numpy 1.26 / torch 2.6) and Parakeet STT (NeMo).

Protocol: the worker prints one JSON line {"ready": true, ...} once its model is loaded, then
answers each request line with one response line. Library noise goes to the worker's stderr
(DEVNULL here) so it never corrupts the JSON channel. `available()` is False (→ caller falls back)
until the worker venv + script exist, so nothing breaks when an engine isn't installed."""
from __future__ import annotations

import json
import os
import queue
import subprocess
import threading


class Worker:
    def __init__(self, venv_python: str, script: str, env_extra: dict | None = None):
        self.venv_python = venv_python
        self.script = script
        self.env_extra = env_extra or {}
        self._proc: subprocess.Popen | None = None
        self._q: "queue.Queue" = queue.Queue()
        self._lock = threading.Lock()
        self._failed = False

    def available(self) -> bool:
        return os.path.isfile(self.venv_python) and os.path.isfile(self.script)

    def _reader(self, proc, q) -> None:
        try:
            for line in proc.stdout:
                line = line.strip()
                if line:
                    q.put(line)
        except Exception:
            pass
        q.put(None)   # EOF sentinel

    def ensure(self, ready_timeout: float = 240) -> bool:
        with self._lock:
            if self._proc is not None and self._proc.poll() is None:
                return True
            if self._failed or not self.available():
                return False
            try:
                q: "queue.Queue" = queue.Queue()
                # PROJECTXY_PARENT_PID lets the worker self-terminate if the core dies (even on a
                # force-kill mid-synth), so GPU-holding workers never orphan and exhaust VRAM.
                self._proc = subprocess.Popen(
                    [self.venv_python, self.script],
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                    text=True, encoding="utf-8", bufsize=1,
                    env={**os.environ, **self.env_extra, "PROJECTXY_PARENT_PID": str(os.getpid())},
                )
                self._q = q
                threading.Thread(target=self._reader, args=(self._proc, q), daemon=True).start()
                line = q.get(timeout=ready_timeout)      # worker loads its model, then says ready
                msg = json.loads(line) if line else {}
                if not msg.get("ready"):
                    self._failed = True
                    self._kill()
                    return False
                return True
            except Exception:
                self._failed = True
                self._kill()
                return False

    def request(self, obj: dict, timeout: float = 180) -> dict | None:
        if not self.ensure():
            return None
        with self._lock:
            try:
                self._proc.stdin.write(json.dumps(obj) + "\n")
                self._proc.stdin.flush()
                line = self._q.get(timeout=timeout)
                return json.loads(line) if line else None
            except Exception:
                return None

    def _kill(self) -> None:
        if self._proc is not None:
            try:
                self._proc.terminate()
            except Exception:
                pass
        self._proc = None

    def stop(self) -> None:
        with self._lock:
            self._kill()
