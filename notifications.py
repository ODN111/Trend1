from __future__ import annotations

import json
import os
import sys
import threading
from pathlib import Path
from typing import Dict, Set

APP_DIR = Path(os.getenv("APPDATA", Path.home())) / "TechnoInvestSMC"
STATE_FILE = APP_DIR / "notification_state_v5.json"


class NotificationState:
    def __init__(self, path: Path = STATE_FILE):
        self.path = path
        self._lock = threading.RLock()
        self.seen: Set[str] = set()
        self._load()

    def _load(self):
        try:
            if self.path.exists():
                data = json.loads(self.path.read_text(encoding="utf-8"))
                self.seen = set(data.get("seen", []))
        except Exception:
            self.seen = set()

    def is_new(self, key: str) -> bool:
        with self._lock:
            return key not in self.seen

    def mark(self, key: str):
        with self._lock:
            self.seen.add(key)
            # Cap state size so it cannot grow forever.
            if len(self.seen) > 2000:
                self.seen = set(list(self.seen)[-1500:])
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                self.path.write_text(json.dumps({"seen": list(self.seen)}, ensure_ascii=False), encoding="utf-8")
            except Exception:
                pass


class DesktopNotifier:
    def __init__(self, app_name: str = "TechnoInvest Smart Money"):
        self.app_name = app_name

    def send(self, title: str, message: str, *, sound: bool = True) -> bool:
        ok = False
        if sys.platform == "win32":
            try:
                from winotify import Notification, audio
                toast = Notification(app_id=self.app_name, title=title, msg=message, duration="short")
                if sound:
                    try:
                        toast.set_audio(audio.Default, loop=False)
                    except Exception:
                        pass
                toast.show()
                ok = True
            except Exception:
                ok = False
            if sound and not ok:
                try:
                    import winsound
                    winsound.MessageBeep(winsound.MB_ICONASTERISK)
                except Exception:
                    pass
        return ok


def parse_symbols(value, fallback=None):
    if isinstance(value, (list, tuple, set)):
        return [str(x).strip().upper() for x in value if str(x).strip()]
    text = str(value or "")
    items = [x.strip().upper() for x in text.split(",") if x.strip()]
    return items or list(fallback or [])
