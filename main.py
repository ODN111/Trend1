from __future__ import annotations

import sys


def enable_windows_dpi_awareness():
    """Use per-monitor DPI awareness when Windows supports it."""
    if sys.platform != "win32":
        return
    try:
        import ctypes
        # PER_MONITOR_AWARE_V2 = -4. Best for moving app between laptop/external monitors.
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
        return
    except Exception:
        pass
    try:
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        pass


enable_windows_dpi_awareness()


if __name__ == "__main__":
    try:
        from pro_ui import launch
    except ModuleNotFoundError as exc:
        if exc.name == "PySide6":
            raise SystemExit(
                "PySide6 is required for MARK 2 PRO v10. Run BUILD_WINDOWS.bat "
                "or install dependencies with: python -m pip install -r requirements.txt"
            ) from exc
        raise
    raise SystemExit(launch())
