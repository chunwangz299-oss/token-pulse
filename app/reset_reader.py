"""Read-only Codex reset availability, through the installed app-server.

The only requests are the documented handshake and account/rateLimits/read.
No chat turn, background listener, redemption, private file access or raw logs.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import queue
import re
import subprocess
import threading
import time


_KEY = os.urandom(32)
_TIMEOUT = 12.0
_MAX_TIME = 253402300799


def _unknown():
    return dict(checked=int(time.time()), available=None, expires=None,
                valid=False, windows=[], plan="", account="")


def _seconds(value):
    return value if type(value) is int and 0 < value <= _MAX_TIME else None


def _clean(raw):
    out = _unknown()
    if not isinstance(raw, dict):
        return out
    limits = raw.get("rateLimitsByLimitId")
    bucket = limits.get("codex") if isinstance(limits, dict) else None
    if not isinstance(bucket, dict):
        bucket = raw.get("rateLimits")
    if isinstance(bucket, dict) and bucket.get("limitId") in (None, "codex"):
        plan = bucket.get("planType")
        if isinstance(plan, str) and re.fullmatch(r"[a-zA-Z0-9_-]{1,48}", plan):
            out["plan"] = plan.lower()
        for field in ("primary", "secondary"):
            w = bucket.get(field)
            if not isinstance(w, dict):
                continue
            duration = w.get("windowDurationMins")
            reset, used = _seconds(w.get("resetsAt")), w.get("usedPercent")
            if (type(duration) is int and 0 < duration <= 525600 and reset
                    and type(used) in (int, float) and 0 <= used <= 100):
                out["windows"].append(dict(minutes=duration, reset=reset, used=float(used)))
    credits = raw.get("rateLimitResetCredits")
    if isinstance(credits, dict):
        count = credits.get("availableCount")
        if type(count) is int and 0 <= count <= 2147483647:
            out["available"] = count
            rows = credits.get("credits")
            # Detail rows may be capped or null. Only the service count is authoritative.
            if count > 0 and isinstance(rows, list):
                deadlines = [_seconds(item.get("expiresAt")) for item in rows
                             if isinstance(item, dict) and item.get("status") == "available"]
                out["expires"] = min((t for t in deadlines if t and t > out["checked"]), default=None)
    out["valid"] = bool(out["windows"] or out["available"] is not None)
    account = raw.get("accountId")
    if out["valid"] and isinstance(account, str) and account:
        # Local comparison only. The label changes when this process ends.
        out["account"] = hashlib.blake2s(account.encode(), key=_KEY, digest_size=12).hexdigest()
        # Local pseudonym for the near-midnight cache. Not passed to the UI.
        out["boundaryKey"] = hashlib.blake2s(b"TokenPulse/boundary/v4/" + account.encode(), digest_size=16).hexdigest()
    return out


def _codex_path():
    root = os.environ.get("LOCALAPPDATA")
    if root:
        candidate = Path(root) / "Programs" / "OpenAI" / "Codex" / "bin" / "codex.exe"
        if candidate.is_absolute() and candidate.is_file():
            return str(candidate)
    # Explicit directories prevent the working directory from shadowing the CLI.
    file = "codex.exe" if os.name == "nt" else "codex"
    for folder in os.get_exec_path():
        directory = Path(folder.strip('"'))
        if directory.is_absolute() and directory.resolve() != Path.cwd():
            candidate = directory / file
            if candidate.is_file() and os.access(candidate, os.X_OK):
                return str(candidate)
    raise FileNotFoundError("Codex CLI")


def _kill_on_close(proc):
    """Keep this child tree attached to our process lifetime on Windows."""
    if os.name != "nt":
        return None
    import ctypes as c
    from ctypes import wintypes as w

    class _BasicLimits(c.Structure):
        _fields_ = [("process_time", c.c_longlong), ("job_time", c.c_longlong),
                    ("flags", w.DWORD), ("min_ws", c.c_size_t), ("max_ws", c.c_size_t),
                    ("active", w.DWORD), ("affinity", c.c_size_t),
                    ("priority", w.DWORD), ("scheduling", w.DWORD)]

    class _ExtendedLimits(c.Structure):
        _fields_ = [("basic", _BasicLimits), ("io", c.c_ulonglong * 6),
                    ("memory", c.c_size_t * 4)]

    kernel = c.WinDLL("kernel32", use_last_error=True)
    kernel.CreateJobObjectW.restype = w.HANDLE
    kernel.CreateJobObjectW.argtypes = [c.c_void_p, w.LPCWSTR]
    kernel.SetInformationJobObject.argtypes = [w.HANDLE, c.c_int, c.c_void_p, w.DWORD]
    kernel.AssignProcessToJobObject.argtypes = [w.HANDLE, w.HANDLE]
    kernel.CloseHandle.argtypes = [w.HANDLE]
    job = kernel.CreateJobObjectW(None, None)
    if not job:
        return None
    info = _ExtendedLimits()
    info.basic.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    if (kernel.SetInformationJobObject(job, 9, c.byref(info), c.sizeof(info))
            and kernel.AssignProcessToJobObject(job, int(proc._handle))):
        return lambda: kernel.CloseHandle(job)
    kernel.CloseHandle(job)
    return None


def _query(executable, timeout):
    # The signed-in CLI manages authentication itself; don't forward API keys.
    env = {key:value for key,value in os.environ.items()
           if key.upper() not in ("OPENAI_API_KEY", "CODEX_API_KEY", "OPENAI_ADMIN_KEY")}
    deadline = time.monotonic() + timeout
    proc = subprocess.Popen([executable, "app-server", "--stdio"],
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                            shell=False, env=env)
    cleanup = None
    lines = queue.SimpleQueue()

    def receive():
        try:
            for _ in range(128):
                line = proc.stdout.readline(1 << 20)
                if not line or not line.endswith(b"\n"):
                    return
                message = json.loads(line)
                if isinstance(message, dict) and message.get("id") in (1, 2) and "method" not in message:
                    lines.put(message)
                    if message.get("id") == 2:
                        return
        except (ValueError, OSError, RecursionError):
            pass
        finally:
            lines.put(None)

    def send(message):
        proc.stdin.write(json.dumps(message, separators=(",", ":")).encode("ascii") + b"\n")
        proc.stdin.flush()

    def wait_response(request_id):
        response = lines.get(timeout=max(0.0, deadline-time.monotonic()))
        if (not response or response.get("id") != request_id or "error" in response
                or not isinstance(response.get("result"), dict)):
            raise ValueError("No valid app-server response")
        return response["result"]

    receiver = threading.Thread(target=receive, daemon=True)
    try:
        cleanup = _kill_on_close(proc)
        receiver.start()
        send({"method":"initialize", "id":1, "params":{
            "clientInfo":{"name":"token_pulse", "title":"Token Pulse", "version":"4.1.0"}}})
        wait_response(1)
        send({"method":"initialized", "params":{}})
        send({"method":"account/rateLimits/read", "id":2, "params":None})
        return _clean(wait_response(2))
    finally:
        try:
            proc.stdin.close()
        except OSError:
            pass
        try:
            proc.wait(timeout=.6)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=2)
        finally:
            if cleanup:
                cleanup()
            if receiver.ident is not None:
                receiver.join(timeout=.5)
            if not receiver.is_alive():
                proc.stdout.close()


def read():
    """One bounded blocking read. A missing count remains unknown, never assumed zero."""
    try:
        return _query(_codex_path(), _TIMEOUT)
    except (OSError, ValueError, TypeError, OverflowError, RuntimeError,
            subprocess.SubprocessError, queue.Empty):
        return _unknown()
