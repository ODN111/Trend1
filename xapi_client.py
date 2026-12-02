"""Thread-safe X Open Hub xAPI 2.5 client for Mark 2 Pro 10.4.4.

The client exposes market-data methods plus the documented tradeTransaction flow.
It deliberately keeps credentials only in memory; persistence is handled nowhere here.
"""
from __future__ import annotations

import json
import errno
import os
import platform
import re
import socket
import ssl
import threading
import time
from typing import Any, Dict, List, Optional

import websocket

try:
    import certifi
except Exception:
    certifi = None

try:
    import truststore
except Exception:
    truststore = None

from models import Candle

PERIODS = {
    "M1": 1, "M5": 5, "M15": 15, "M30": 30,
    "H1": 60, "H4": 240, "D1": 1440, "W1": 10080, "MN1": 43200,
}
PERIOD_NAMES = {v: k for k, v in PERIODS.items()}

BUY = 0
SELL = 1
BUY_LIMIT = 2
SELL_LIMIT = 3
BUY_STOP = 4
SELL_STOP = 5
TRADE_OPEN = 0
TRADE_CLOSE = 2
TRADE_MODIFY = 3
TRADE_DELETE = 4


def build_tls_context():
    """Create a strict TLS context suitable for Windows desktop/VPS builds.

    Priority:
      1) Explicit CA file from TECHNOINVEST_CA_FILE (for managed/private PKI).
      2) Windows CryptoAPI via truststore (best on Windows/VPS; can build chains
         using the native trust store and fetch missing intermediates).
      3) Python system trust + certifi as a portable fallback.

    Certificate verification and hostname checking are NEVER disabled.
    A fresh context is created per connection to avoid sharing state between
    concurrent sockets.
    """
    custom_ca = os.environ.get("TECHNOINVEST_CA_FILE", "").strip()
    if custom_ca:
        if not os.path.isfile(custom_ca):
            raise XApiError(f"TECHNOINVEST_CA_FILE not found: {custom_ca}")
        ctx = ssl.create_default_context(purpose=ssl.Purpose.SERVER_AUTH)
        ctx.load_verify_locations(cafile=custom_ca)
        ctx.check_hostname = True
        ctx.verify_mode = ssl.CERT_REQUIRED
        return ctx, f"custom-ca:{custom_ca}"

    if platform.system() == "Windows" and truststore is not None:
        try:
            ctx = truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            ctx.check_hostname = True
            ctx.verify_mode = ssl.CERT_REQUIRED
            return ctx, "windows-cryptoapi"
        except Exception:
            # Fall through to Python/OpenSSL trust if native context creation fails.
            pass

    ctx = ssl.create_default_context(purpose=ssl.Purpose.SERVER_AUTH)
    # Supplement the platform/default trust with Mozilla roots when available.
    # load_default_certs() is already part of create_default_context().
    if certifi is not None:
        try:
            ctx.load_verify_locations(cafile=certifi.where())
        except Exception:
            pass
    ctx.check_hostname = True
    ctx.verify_mode = ssl.CERT_REQUIRED
    return ctx, "python-system+certifi"


class XApiError(RuntimeError):
    pass


class XApiTransientError(XApiError):
    """Temporary transport/server outage that is safe to retry later.

    This exception never means that a trade command may be replayed.  It only
    lets the terminal move connection recovery out of a blocking error dialog
    and into its supervised reconnect loop.
    """

    def __init__(self, message: str, *, status_code: int | None = None):
        super().__init__(message)
        self.status_code = status_code


TRANSIENT_HTTP_STATUSES = frozenset({408, 425, 429, 500, 502, 503, 504, 520, 521, 522, 523, 524})
_TRANSIENT_TEXT_MARKERS = (
    "service temporarily unavailable",
    "temporarily unavailable",
    "connection reset",
    "connection refused",
    "remote host closed",
    "connection is already closed",
    "connection closed",
    "timed out",
    "timeout",
    "temporary failure in name resolution",
    "try again",
    "bad gateway",
    "gateway timeout",
    "service unavailable",
    "server unavailable",
    "server is unavailable",
    "market closed",
    "market is closed",
    "trading session is closed",
    "trading session closed",
    "market unavailable",
    "temporarily disabled",
    "socket is not connected",
)
_CERTIFICATE_MARKERS = ("certificate_verify_failed", "certificate verify failed", "hostname mismatch")
_TRANSIENT_ERRNOS = {
    errno.ECONNABORTED,
    errno.ECONNREFUSED,
    errno.ECONNRESET,
    errno.EHOSTUNREACH,
    errno.ENETDOWN,
    errno.ENETUNREACH,
    errno.EPIPE,
    errno.ETIMEDOUT,
    getattr(socket, "EAI_AGAIN", -3),
}
_TRANSIENT_WINERRORS = {10051, 10053, 10054, 10060, 10061, 11001, 11002, 11004}


def _exception_chain(error: BaseException):
    current: BaseException | None = error
    seen: set[int] = set()
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        yield current
        current = current.__cause__ or current.__context__


def transient_http_status(error: BaseException) -> int | None:
    for current in _exception_chain(error):
        for name in ("status_code", "status"):
            value = getattr(current, name, None)
            try:
                code = int(value)
            except (TypeError, ValueError):
                continue
            if 100 <= code <= 599:
                return code
        match = re.search(r"(?:handshake\s+status|http(?:/\S+)?)[^0-9]{0,12}(\d{3})", str(current), re.I)
        if match:
            return int(match.group(1))
    return None


def is_transient_xapi_error(error: BaseException) -> bool:
    if isinstance(error, XApiTransientError):
        return True
    # TLS trust/identity failures require operator intervention and must never
    # enter an endless availability retry, even if a wrapped message also uses
    # generic words such as "timeout".
    for current in _exception_chain(error):
        if any(marker in str(current).lower() for marker in _CERTIFICATE_MARKERS):
            return False
    code = transient_http_status(error)
    if code in TRANSIENT_HTTP_STATUSES:
        return True
    for current in _exception_chain(error):
        text = str(current).lower()
        if isinstance(current, (TimeoutError, ConnectionError)):
            return True
        if isinstance(current, socket.gaierror):
            return True
        if isinstance(current, OSError):
            if (getattr(current, "errno", None) in _TRANSIENT_ERRNOS
                    or getattr(current, "winerror", None) in _TRANSIENT_WINERRORS):
                return True
            if any(marker in text for marker in _TRANSIENT_TEXT_MARKERS):
                return True
        module = current.__class__.__module__.lower()
        name = current.__class__.__name__.lower()
        if "websocket" in module and any(word in name for word in ("timeout", "closed", "badstatus")):
            return code is None or code in TRANSIENT_HTTP_STATUSES
        if any(marker in text for marker in _TRANSIENT_TEXT_MARKERS):
            return True
    return False


_PERMANENT_TEXT_MARKERS = (
    "certificate_verify_failed",
    "certificate verify failed",
    "hostname mismatch",
    "no in-memory credentials",
    "invalid credentials",
    "wrong password",
    "incorrect password",
    "access denied",
    "account disabled",
    "user disabled",
)


def is_permanent_xapi_error(error: BaseException) -> bool:
    """Return True only for failures that require operator intervention.

    Availability failures are deliberately *not* considered permanent.  Once a
    session has been authenticated, unknown broker/gateway failures remain in the
    supervised reconnect loop instead of disarming AUTO.  This keeps long weekend
    and overnight outages fail-closed but unattended.
    """
    for current in _exception_chain(error):
        text = str(current).lower()
        if any(marker in text for marker in _PERMANENT_TEXT_MARKERS):
            return True
    return False


def transient_xapi_summary(error: BaseException) -> str:
    """Return a bounded user-facing message without nginx HTML/headers."""
    text = " ".join(str(current).lower() for current in _exception_chain(error))
    if "market closed" in text or "trading session" in text:
        return "xAPI ожидает открытия торговой сессии"
    code = transient_http_status(error)
    if code:
        return f"xAPI временно недоступен (HTTP {code})"
    return "Связь с xAPI временно недоступна"


class XApiClient:
    def __init__(self, url: str, timeout: int = 12):
        self.url = url
        self.timeout = timeout
        self.ws = None
        self.stream_session_id = None
        self.tls_backend = "not-connected"
        self._last_send = 0.0
        self._lock = threading.RLock()
        # Credentials are cached only in RAM so an authenticated xAPI session can
        # be transparently restored after the broker drops/recreates the command
        # socket. They are never persisted by this client.
        self._auth_user_id: Optional[str] = None
        self._auth_password: Optional[str] = None
        self._auth_app_name: str = "Mark 2 Pro 10.4.4"
        self._authenticated = False

    def connect(self):
        with self._lock:
            if self.ws is None:
                ctx, tls_backend = build_tls_context()
                try:
                    self.ws = websocket.create_connection(
                        self.url,
                        timeout=self.timeout,
                        enable_multithread=True,
                        sslopt={
                            "context": ctx,
                            "cert_reqs": ssl.CERT_REQUIRED,
                            "check_hostname": True,
                        },
                    )
                    self.tls_backend = tls_backend
                    self._authenticated = False
                except Exception as exc:
                    text = str(exc)
                    if "CERTIFICATE_VERIFY_FAILED" in text or "certificate verify failed" in text.lower():
                        raise XApiError(
                            "TLS certificate verification failed. "
                            "On a Windows VPS this usually means an incomplete/outdated Windows trust store, "
                            "a missing intermediate certificate, or HTTPS/SSL inspection by the hosting network. "
                            "Run CHECK_SSL_VPS.bat from the program folder. "
                            f"TLS backend: {tls_backend}. Original error: {text}"
                        ) from exc
                    if is_transient_xapi_error(exc):
                        raise XApiTransientError(
                            transient_xapi_summary(exc),
                            status_code=transient_http_status(exc),
                        ) from exc
                    raise

    def close(self):
        with self._lock:
            if self.ws:
                try:
                    self.ws.close()
                finally:
                    self.ws = None
                    self.stream_session_id = None
                    self._authenticated = False

    def __enter__(self):
        self.connect()
        return self

    def __exit__(self, *_):
        self.close()

    def _throttle(self):
        # Official xAPI docs ask clients to keep roughly 200 ms between requests.
        wait = 0.205 - (time.monotonic() - self._last_send)
        if wait > 0:
            time.sleep(wait)

    _NO_AUTO_RETRY = {"login", "logout", "tradeTransaction"}

    def _dispose_socket_locked(self):
        try:
            if self.ws:
                self.ws.close()
        except Exception:
            pass
        self.ws = None
        self.stream_session_id = None
        self._authenticated = False

    def _wire_request_locked(self, command: str, arguments: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """Send one command on the current socket. Caller holds _lock."""
        self._throttle()
        payload: Dict[str, Any] = {"command": command}
        if arguments is not None:
            payload["arguments"] = arguments
        self.ws.send(json.dumps(payload, separators=(",", ":")))
        self._last_send = time.monotonic()
        raw = self.ws.recv()
        if not raw:
            raise XApiError(f"Empty response: {command}")
        if isinstance(raw, (bytes, bytearray)):
            raw = raw.decode("utf-8")
        return json.loads(raw.strip())

    def _login_cached_locked(self):
        """Restore broker authentication on a freshly connected command socket."""
        if not self._auth_user_id or self._auth_password is None:
            raise XApiError("xAPI session is not authenticated and no in-memory credentials are available")
        d = self._wire_request_locked("login", {
            "userId": self._auth_user_id,
            "password": self._auth_password,
            "appName": self._auth_app_name,
        })
        if not d.get("status", False):
            self._authenticated = False
            raise XApiError(f"{d.get('errorCode','ERROR')}: {d.get('errorDescr','Login failed')}")
        self.stream_session_id = d.get("streamSessionId")
        self._authenticated = True
        return self.stream_session_id

    def request(self, command: str, arguments: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        with self._lock:
            self.connect()

            # A socket may have been recreated after a timeout/remote close. The old
            # implementation reconnected transport but did not restore login, so the
            # very next chart request failed with BE103: Not logged. Re-authenticate
            # before ordinary commands whenever we know the socket is fresh.
            if command not in ("login", "logout") and not self._authenticated and self._auth_user_id:
                self._login_cached_locked()

            try:
                data = self._wire_request_locked(command, arguments)
            except Exception:
                # A read/status command is safe to repeat after a transport failure.
                # tradeTransaction is deliberately excluded because the socket may
                # have failed after the broker accepted the order but before our recv.
                self._dispose_socket_locked()
                if command not in self._NO_AUTO_RETRY and self._auth_user_id:
                    self.connect()
                    self._login_cached_locked()
                    try:
                        retry = self._wire_request_locked(command, arguments)
                    except Exception:
                        self._dispose_socket_locked()
                        raise
                    if retry.get("status", False):
                        return retry
                    raise XApiError(f"{retry.get('errorCode','ERROR')}: {retry.get('errorDescr','Unknown API error')}")
                raise

            if data.get("status", False):
                return data

            code = str(data.get("errorCode", "ERROR"))
            descr = str(data.get("errorDescr", "Unknown API error"))

            # BE103 means the server explicitly rejected the command because the
            # authenticated session was lost. This is safe to recover for read-only
            # / status commands: reconnect, login once, then replay exactly once.
            if code.upper() == "BE103" and command not in self._NO_AUTO_RETRY and self._auth_user_id:
                self._dispose_socket_locked()
                self.connect()
                self._login_cached_locked()
                try:
                    retry = self._wire_request_locked(command, arguments)
                except Exception:
                    self._dispose_socket_locked()
                    raise
                if retry.get("status", False):
                    return retry
                raise XApiError(f"{retry.get('errorCode','ERROR')}: {retry.get('errorDescr','Unknown API error')}")

            if code.upper() == "BE103":
                self._authenticated = False
            raise XApiError(f"{code}: {descr}")

    def login(self, user_id: str, password: str, app_name: str = "Mark 2 Pro 10.4.4"):
        # Cache only in process memory so session recovery can happen without asking
        # the user for credentials again. Nothing is written to settings or disk.
        self._auth_user_id = str(user_id)
        self._auth_password = password
        self._auth_app_name = app_name
        d = self.request("login", {"userId": self._auth_user_id, "password": password, "appName": app_name})
        self.stream_session_id = d.get("streamSessionId")
        self._authenticated = True
        return self.stream_session_id

    def logout(self):
        try:
            self.request("logout")
        except Exception:
            pass
        finally:
            self._authenticated = False
            self.stream_session_id = None
            self._auth_user_id = None
            self._auth_password = None

    def ping(self):
        return self.request("ping")

    def get_all_symbols(self) -> List[Dict[str, Any]]:
        return self.request("getAllSymbols").get("returnData", [])

    def get_symbol(self, symbol: str) -> Dict[str, Any]:
        return self.request("getSymbol", {"symbol": symbol}).get("returnData", {})

    def get_calendar(self) -> List[Dict[str, Any]]:
        return self.request("getCalendar").get("returnData", [])

    def get_current_user_data(self) -> Dict[str, Any]:
        return self.request("getCurrentUserData").get("returnData", {})

    def get_margin_level(self) -> Dict[str, Any]:
        return self.request("getMarginLevel").get("returnData", {})

    def get_margin_trade(self, symbol: str, volume: float) -> float:
        rd = self.request("getMarginTrade", {"symbol": symbol, "volume": float(volume)}).get("returnData", {})
        return float(rd.get("margin", 0.0) or 0.0)

    def get_profit_calculation(self, symbol: str, cmd: int, volume: float,
                               open_price: float, close_price: float) -> float:
        rd = self.request("getProfitCalculation", {
            "symbol": symbol,
            "cmd": int(cmd),
            "volume": float(volume),
            "openPrice": float(open_price),
            "closePrice": float(close_price),
        }).get("returnData", {})
        return float(rd.get("profit", 0.0) or 0.0)

    def get_trades(self, opened_only: bool = True) -> List[Dict[str, Any]]:
        return self.request("getTrades", {"openedOnly": bool(opened_only)}).get("returnData", [])

    def get_trades_history(self, start_ms: int = 0, end_ms: int = 0) -> List[Dict[str, Any]]:
        """Return broker trade records closed in the requested period.

        xAPI defines start=0 as the recent default interval and end=0 as current time.
        The method is used for report reconciliation, not for signal generation.
        """
        return self.request("getTradesHistory", {"start": int(start_ms), "end": int(end_ms)}).get("returnData", [])

    def get_trade_records(self, orders: List[int]) -> List[Dict[str, Any]]:
        return self.request("getTradeRecords", {"orders": [int(x) for x in orders]}).get("returnData", [])

    def get_trading_hours(self, symbols: List[str]) -> List[Dict[str, Any]]:
        return self.request("getTradingHours", {"symbols": list(symbols)}).get("returnData", [])

    def get_server_time(self) -> Dict[str, Any]:
        return self.request("getServerTime").get("returnData", {})

    def get_chart_last(self, symbol: str, period: int, start_ms: int) -> List[Candle]:
        rd = self.request(
            "getChartLastRequest",
            {"info": {"period": int(period), "start": int(start_ms), "symbol": symbol}},
        ).get("returnData", {})
        digits = int(rd.get("digits", 0))
        scale = 10 ** digits
        out: List[Candle] = []
        for r in rd.get("rateInfos", []):
            o = float(r["open"])
            out.append(Candle(
                int(r["ctm"]),
                o / scale,
                (o + float(r["high"])) / scale,
                (o + float(r["low"])) / scale,
                (o + float(r["close"])) / scale,
                float(r.get("vol", 0)),
            ))
        unique = {c.time_ms: c for c in out}
        return [unique[k] for k in sorted(unique)]

    def trade_transaction(self, *, symbol: str, cmd: int, volume: float, price: float,
                          sl: float = 0.0, tp: float = 0.0, custom_comment: str = "",
                          order: int = 0, trade_type: int = TRADE_OPEN,
                          expiration: int = 0, offset: int = 0) -> int:
        info = {
            "cmd": int(cmd),
            "customComment": str(custom_comment)[:64],
            "expiration": int(expiration),
            "offset": int(offset),
            "order": int(order),
            "price": float(price),
            "sl": float(sl),
            "symbol": str(symbol),
            "tp": float(tp),
            "type": int(trade_type),
            "volume": float(volume),
        }
        rd = self.request("tradeTransaction", {"tradeTransInfo": info}).get("returnData", {})
        if "order" not in rd:
            raise XApiError("tradeTransaction returned no order number")
        return int(rd["order"])


    def modify_position(self, position: int, symbol: str, cmd: int, volume: float, price: float,
                        sl: float, tp: float, custom_comment: str = "") -> int:
        """Modify an existing position/order using documented tradeTransaction type=MODIFY."""
        return self.trade_transaction(
            symbol=symbol, cmd=int(cmd), volume=float(volume), price=float(price), sl=float(sl), tp=float(tp),
            custom_comment=custom_comment, order=int(position), trade_type=TRADE_MODIFY,
        )

    def close_position(self, position: int, symbol: str, cmd: int, volume: float, price: float,
                       custom_comment: str = "") -> int:
        """Close an existing position using documented tradeTransaction type=CLOSE.

        Broker-side behavior must be verified on DEMO for the broker's white-label account model.
        """
        return self.trade_transaction(
            symbol=symbol, cmd=int(cmd), volume=float(volume), price=float(price), sl=0.0, tp=0.0,
            custom_comment=custom_comment, order=int(position), trade_type=TRADE_CLOSE,
        )

    def trade_transaction_status(self, order: int) -> Dict[str, Any]:
        return self.request("tradeTransactionStatus", {"order": int(order)}).get("returnData", {})

    def wait_trade_status(self, order: int, timeout_sec: float = 8.0) -> Dict[str, Any]:
        end = time.monotonic() + max(1.0, float(timeout_sec))
        last: Dict[str, Any] = {}
        while time.monotonic() < end:
            last = self.trade_transaction_status(order)
            status = int(last.get("requestStatus", 1) or 1)
            if status in (0, 3, 4):
                return last
            time.sleep(0.05)  # request() itself enforces the documented throttle.
        return last


def ms_days_ago(days: int) -> int:
    return int((time.time() - max(0, int(days)) * 86400) * 1000)
