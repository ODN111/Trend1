"""Crash diagnostics for the MARK 2 PRO presentation layer.

The trading controller deliberately does not depend on this module.  It is
used only by the Qt shell so a windowed Windows build can report failures that
would otherwise disappear together with the process.
"""

from __future__ import annotations

import faulthandler
import os
import sys
import threading
import traceback
from datetime import datetime
from pathlib import Path
from typing import TextIO


APP_DIR = Path(os.environ.get("APPDATA") or Path.home()) / "TechnoInvestSMC"
CRASH_LOG = APP_DIR / "MARK2_PRO_v10_crash.log"
_fatal_stream: TextIO | None = None


def _timestamp() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def write_event(context: str, detail: str = "") -> Path:
    """Append a password-free lifecycle event to the persistent log."""
    try:
        APP_DIR.mkdir(parents=True, exist_ok=True)
        suffix = f" | {detail}" if detail else ""
        with CRASH_LOG.open("a", encoding="utf-8") as stream:
            stream.write(f"[{_timestamp()}] {context}{suffix}\n")
    except Exception:
        pass
    return CRASH_LOG


def write_crash(context: str, error: BaseException) -> Path:
    """Append a Python exception without ever raising a secondary failure."""
    try:
        APP_DIR.mkdir(parents=True, exist_ok=True)
        rendered = "".join(traceback.format_exception(type(error), error, error.__traceback__))
        with CRASH_LOG.open("a", encoding="utf-8") as stream:
            stream.write(f"\n[{_timestamp()}] ERROR {context}\n{rendered.rstrip()}\n")
    except Exception:
        pass
    return CRASH_LOG


def install_exception_hooks() -> Path:
    """Install Python, worker-thread and native fault diagnostics."""
    global _fatal_stream

    try:
        APP_DIR.mkdir(parents=True, exist_ok=True)
        if _fatal_stream is None:
            _fatal_stream = CRASH_LOG.open("a", encoding="utf-8")
            faulthandler.enable(file=_fatal_stream, all_threads=True)
    except Exception:
        _fatal_stream = None

    def report_main(exc_type, exc_value, exc_tb):
        del exc_type, exc_tb
        write_crash("unhandled-main-thread", exc_value)

    def report_thread(args: threading.ExceptHookArgs):
        write_crash(f"unhandled-worker:{args.thread.name}", args.exc_value)

    sys.excepthook = report_main
    if hasattr(threading, "excepthook"):
        threading.excepthook = report_thread
    write_event("MARK 2 PRO runtime started")
    return CRASH_LOG
