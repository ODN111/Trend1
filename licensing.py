from __future__ import annotations

import base64
import hashlib
import json
import os
import platform
import subprocess
import sys
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

PRODUCT = "MARK_2_PRO"
LICENSE_SCHEMA = 1
# Public verification key only. The private signing key is intentionally owner-only.
PUBLIC_KEY_B64 = "iepPIcD58Qa936YSpzBzx-qg0lkdPYxvhkCThpzozeU"


class LicenseError(RuntimeError):
    pass


@dataclass(frozen=True)
class LicenseInfo:
    license_id: str
    customer: str
    hwid: str
    issued_at: str
    expires_at: str | None
    note: str = ""

    @property
    def perpetual(self) -> bool:
        return not self.expires_at


def _b64e(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def _b64d(text: str) -> bytes:
    text = "".join(str(text).split())
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _run_id_command(args: list[str]) -> str:
    try:
        result = subprocess.run(
            args,
            capture_output=True,
            text=True,
            timeout=2.5,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            check=False,
        )
        if result.returncode == 0:
            return result.stdout.strip()
    except Exception:
        pass
    return ""


def _windows_machine_guid() -> str:
    if sys.platform != "win32":
        return ""
    try:
        import winreg

        access = winreg.KEY_READ
        if hasattr(winreg, "KEY_WOW64_64KEY"):
            access |= winreg.KEY_WOW64_64KEY
        with winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE,
            r"SOFTWARE\Microsoft\Cryptography",
            0,
            access,
        ) as key:
            value, _kind = winreg.QueryValueEx(key, "MachineGuid")
            return str(value).strip()
    except Exception:
        return ""


def _windows_system_uuid() -> str:
    if sys.platform != "win32":
        return ""
    ps = _run_id_command([
        "powershell",
        "-NoProfile",
        "-NonInteractive",
        "-Command",
        "(Get-CimInstance Win32_ComputerSystemProduct).UUID",
    ])
    if ps:
        return ps.splitlines()[-1].strip()
    out = _run_id_command(["wmic", "csproduct", "get", "uuid"])
    lines = [line.strip() for line in out.splitlines() if line.strip() and "uuid" not in line.lower()]
    return lines[0] if lines else ""


def machine_hwid() -> str:
    """Return a stable machine-bound identifier suitable for offline licensing."""
    parts: list[str] = []
    guid = _windows_machine_guid()
    sys_uuid = _windows_system_uuid()
    if guid:
        parts.append(f"machineguid={guid.lower()}")
    if sys_uuid and sys_uuid.lower() not in {"ffffffff-ffff-ffff-ffff-ffffffffffff", "00000000-0000-0000-0000-000000000000"}:
        parts.append(f"systemuuid={sys_uuid.lower()}")

    # Cross-platform / diagnostic fallback. On normal Windows systems the two IDs above are used.
    if not parts:
        parts.extend([
            f"node={platform.node().strip().lower()}",
            f"machine={platform.machine().strip().lower()}",
            f"mac={uuid.getnode():012x}",
        ])
    canonical = "|".join(sorted(set(parts)))
    digest = hashlib.sha256((PRODUCT + "|" + canonical).encode("utf-8")).hexdigest().upper()
    return "-".join(digest[i:i + 4] for i in range(0, 32, 4))


def license_dir() -> Path:
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))
    else:
        base = Path(os.environ.get("XDG_DATA_HOME") or (Path.home() / ".local" / "share"))
    return base / "TechnoInvest" / "MARK2PRO"


def license_path() -> Path:
    return license_dir() / "license.json"


def parse_and_verify_token(token: str, expected_hwid: str | None = None, now: datetime | None = None) -> LicenseInfo:
    token = "".join(str(token or "").split())
    if not token or "." not in token:
        raise LicenseError("Ключ активации имеет неверный формат.")
    try:
        payload_b64, signature_b64 = token.split(".", 1)
        payload_raw = _b64d(payload_b64)
        signature = _b64d(signature_b64)
    except Exception as exc:
        raise LicenseError("Ключ активации повреждён.") from exc

    try:
        public_key = Ed25519PublicKey.from_public_bytes(_b64d(PUBLIC_KEY_B64))
        public_key.verify(signature, payload_raw)
    except (ValueError, InvalidSignature) as exc:
        raise LicenseError("Подпись ключа недействительна.") from exc

    try:
        payload: dict[str, Any] = json.loads(payload_raw.decode("utf-8"))
    except Exception as exc:
        raise LicenseError("Данные лицензии повреждены.") from exc

    if int(payload.get("schema", 0)) != LICENSE_SCHEMA:
        raise LicenseError("Версия лицензии не поддерживается.")
    if payload.get("product") != PRODUCT:
        raise LicenseError("Ключ выпущен для другого продукта.")

    hwid = str(payload.get("hwid", "")).strip().upper()
    current_hwid = (expected_hwid or machine_hwid()).strip().upper()
    if not hwid or hwid != current_hwid:
        raise LicenseError("Ключ выпущен для другого компьютера.")

    expires_at = payload.get("expires_at") or None
    if expires_at:
        try:
            expires = datetime.fromisoformat(str(expires_at).replace("Z", "+00:00"))
            if expires.tzinfo is None:
                expires = expires.replace(tzinfo=timezone.utc)
        except Exception as exc:
            raise LicenseError("В ключе указана неверная дата окончания.") from exc
        current = now or datetime.now(timezone.utc)
        if current.tzinfo is None:
            current = current.replace(tzinfo=timezone.utc)
        if current > expires.astimezone(timezone.utc):
            raise LicenseError("Срок действия лицензии истёк.")

    return LicenseInfo(
        license_id=str(payload.get("license_id", "")),
        customer=str(payload.get("customer", "Клиент")),
        hwid=hwid,
        issued_at=str(payload.get("issued_at", "")),
        expires_at=str(expires_at) if expires_at else None,
        note=str(payload.get("note", "")),
    )


def save_token(token: str) -> LicenseInfo:
    info = parse_and_verify_token(token)
    target = license_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = target.with_suffix(".tmp")
    temp.write_text(json.dumps({"token": "".join(token.split())}, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(temp, target)
    return info


def load_installed_token() -> str:
    target = license_path()
    if not target.exists():
        raise LicenseError("Лицензия не активирована.")
    try:
        obj = json.loads(target.read_text(encoding="utf-8"))
        token = str(obj.get("token", "")).strip()
    except Exception as exc:
        raise LicenseError("Файл лицензии повреждён.") from exc
    if not token:
        raise LicenseError("Файл лицензии пуст.")
    return token


def validate_installed_license() -> LicenseInfo:
    return parse_and_verify_token(load_installed_token())


def license_status() -> tuple[LicenseInfo | None, str]:
    try:
        return validate_installed_license(), ""
    except LicenseError as exc:
        return None, str(exc)
