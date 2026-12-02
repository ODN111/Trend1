from __future__ import annotations

import errno
import json
import queue
import socket
import unittest
from unittest.mock import patch

import app
from headless_controller import StateVar, WidgetState
from xapi_client import (
    XApiClient,
    XApiTransientError,
    is_transient_xapi_error,
    transient_http_status,
    transient_xapi_summary,
)


class FakeWS:
    def __init__(self, responses):
        self.responses = list(responses)
        self.sent = []
        self.closed = False

    def send(self, payload):
        self.sent.append(json.loads(payload))

    def recv(self):
        response = self.responses.pop(0)
        if isinstance(response, BaseException):
            raise response
        return json.dumps(response)

    def close(self):
        self.closed = True


class WeekendReconnectTests(unittest.TestCase):
    def test_handshake_503_is_transient_and_html_is_not_exposed(self):
        error = RuntimeError(
            "Handshake status 503 Service Temporarily Unavailable +++ headers +++ <html>nginx</html>"
        )
        self.assertTrue(is_transient_xapi_error(error))
        self.assertEqual(transient_http_status(error), 503)
        self.assertEqual(transient_xapi_summary(error), "xAPI временно недоступен (HTTP 503)")

    def test_certificate_failure_is_not_misclassified_as_temporary(self):
        error = RuntimeError("CERTIFICATE_VERIFY_FAILED: certificate verify failed; timeout")
        self.assertFalse(is_transient_xapi_error(error))

    def test_network_unreachable_is_temporary(self):
        self.assertTrue(is_transient_xapi_error(OSError(errno.ENETUNREACH, "Network is unreachable")))
        self.assertTrue(is_transient_xapi_error(socket.gaierror(-2, "Name or service not known")))

    def test_connect_wraps_handshake_503_for_supervisor(self):
        client = XApiClient("wss://example.invalid", timeout=1)
        error = RuntimeError("Handshake status 503 Service Temporarily Unavailable nginx")
        with patch("xapi_client.build_tls_context", return_value=(object(), "qa")), patch(
            "xapi_client.websocket.create_connection", side_effect=error
        ):
            with self.assertRaises(XApiTransientError) as caught:
                client.connect()
        self.assertEqual(caught.exception.status_code, 503)
        self.assertNotIn("nginx", str(caught.exception).lower())

    def test_ambiguous_trade_transport_failure_is_never_replayed(self):
        socket = FakeWS([
            {"status": True, "streamSessionId": "S1"},
            OSError(errno.ECONNRESET, "Connection reset by peer"),
        ])
        client = XApiClient("wss://example.invalid", timeout=1)
        client.ws = socket
        client._throttle = lambda: None
        client.login("123", "secret")
        with self.assertRaises(OSError):
            client.trade_transaction(symbol="EURUSD", cmd=0, volume=0.01, price=1.1)
        commands = [payload["command"] for payload in socket.sent]
        self.assertEqual(commands.count("tradeTransaction"), 1)

    def test_worker_routes_temporary_outage_without_modal_error(self):
        controller = object.__new__(app.App)
        controller.q = queue.Queue()

        def fail():
            raise RuntimeError("Handshake status 503 Service Temporarily Unavailable")

        controller._run_worker(fail, (), False)
        kind, action_payload, busy = controller.q.get_nowait()
        action, payload = action_payload
        self.assertEqual((kind, action, busy), ("ok", "connection_degraded", False))
        self.assertEqual(payload["status_code"], 503)

    def test_reconnect_backoff_is_bounded(self):
        controller = object.__new__(app.App)
        controller._closing = False
        controller._reconnect_job = None
        controller._reconnect_inflight = False
        controller._reconnect_attempt = 0
        controller._reconnect_next_at = 0.0
        controller.client = object()
        controller._pending_connection = None
        scheduled = []
        controller.after = lambda delay, callback: scheduled.append((delay, callback)) or f"job-{len(scheduled)}"
        for _ in range(12):
            controller._reconnect_job = None
            controller._schedule_reconnect()
        delays = [row[0] for row in scheduled]
        self.assertEqual(delays[:4], [5000, 10000, 20000, 40000])
        self.assertEqual(delays[-1], 300000)
        self.assertLessEqual(max(delays), 300000)

    def test_degraded_state_pauses_and_schedules_without_dialog(self):
        controller = object.__new__(app.App)
        controller._connection_degraded = False
        controller._connection_degraded_since = 0.0
        controller._connection_last_error = ""
        controller._connection_last_status = None
        controller._reconnect_inflight = True
        controller._heartbeat_job = None
        controller.status_lbl = WidgetState()
        events = []
        schedules = []
        controller._emit_event = events.append
        controller._schedule_reconnect = lambda **kwargs: schedules.append(kwargs)
        controller._handle_connection_degraded({"message": "xAPI временно недоступен (HTTP 503)", "status_code": 503})
        self.assertTrue(controller._connection_degraded)
        self.assertFalse(controller._reconnect_inflight)
        self.assertEqual(controller.status_lbl.cget("text"), "  XAPI WAITING / RECONNECTING  ")
        self.assertEqual(events[0]["decision"], "PAUSE_NEW_ORDERS")
        self.assertEqual(len(schedules), 1)

    def test_recovery_probes_account_and_reconciles_before_resume(self):
        calls = []

        class Client:
            def get_current_user_data(self):
                calls.append("user")
                return {"currency": "USD"}

            def get_margin_level(self):
                calls.append("margin")
                return {"equity": 1000, "margin_free": 900}

        class Audit:
            def reconcile(self, _client, **_kwargs):
                calls.append("reconcile")
                return {"matched": 2, "issues": 0}

        controller = object.__new__(app.App)
        controller.client = Client()
        controller._pending_connection = None
        controller.forensic_audit = Audit()
        controller.s = {"audit_reconcile_history_days": 90, "audit_order_grace_sec": 20}
        action, payload = controller._reconnect_attempt_worker()
        self.assertEqual(action, "connection_recovered")
        self.assertEqual(calls, ["user", "margin", "reconcile"])
        self.assertEqual(payload[2]["issues"], 0)

    def test_persistent_503_retries_until_account_probe_succeeds(self):
        calls = []

        class Client:
            def __init__(self):
                self.attempt = 0

            def get_current_user_data(self):
                self.attempt += 1
                calls.append(f"user-{self.attempt}")
                if self.attempt < 4:
                    raise XApiTransientError("xAPI временно недоступен (HTTP 503)", status_code=503)
                return {"currency": "USD"}

            def get_margin_level(self):
                calls.append("margin")
                return {"equity": 1000, "margin_free": 900}

        class Audit:
            def reconcile(self, _client, **_kwargs):
                calls.append("reconcile")
                return {"matched": 1, "issues": 0}

        controller = object.__new__(app.App)
        controller.client = Client()
        controller._pending_connection = None
        controller.forensic_audit = Audit()
        controller.s = {"audit_reconcile_history_days": 90, "audit_order_grace_sec": 20}

        for _ in range(3):
            with self.assertRaises(XApiTransientError):
                controller._reconnect_attempt_worker()
        action, payload = controller._reconnect_attempt_worker()
        self.assertEqual(action, "connection_recovered")
        self.assertEqual(calls, ["user-1", "user-2", "user-3", "user-4", "margin", "reconcile"])
        self.assertEqual(payload[2]["issues"], 0)

    def test_successful_recovery_preserves_auto_arm_and_resumes_monitoring(self):
        controller = object.__new__(app.App)
        controller._connection_degraded = True
        controller._connection_degraded_since = 100.0
        controller._connection_last_error = "HTTP 503"
        controller._connection_last_status = 503
        controller._reconnect_attempt = 4
        controller._reconnect_job = None
        controller._reconnect_inflight = True
        controller._reconnect_next_at = 0.0
        controller._closing = False
        controller.autotrade_armed = True
        controller.connected = True
        controller.mode = StateVar("demo")
        controller.status_lbl = WidgetState()
        controller.account_lbl = WidgetState()
        controller.s = {}
        controller.monitor_var = StateVar(True)
        controller.auto_chart_var = StateVar(False)
        controller._heartbeat_job = None
        controller._pending_connection = None
        events = []
        monitor = []
        controller._emit_event = events.append
        controller._refresh_forensic_tables = lambda: None
        controller._schedule_heartbeat = lambda: None
        controller._schedule_monitor = lambda immediate=False: monitor.append(immediate)
        with patch("app.time.time", return_value=160.0):
            controller._handle_connection_recovered((
                {"currency": "USD"},
                {"equity": 1000, "margin_free": 900},
                {"matched": 1, "issues": 0},
            ))
        self.assertTrue(controller.autotrade_armed)
        self.assertFalse(controller._connection_degraded)
        self.assertEqual(monitor, [True])
        self.assertEqual(events[0]["decision"], "RESUME_MONITORING")

    def test_qt_status_is_non_blocking_and_names_paused_orders(self):
        source = (app.ROOT / "pro_ui.py").read_text(encoding="utf-8")
        self.assertIn("● RECONNECTING", source)
        self.assertIn("NEW ORDERS BLOCKED UNTIL RECONCILIATION", source)
        self.assertIn("XAPI ВРЕМЕННО НЕДОСТУПЕН", source)


if __name__ == "__main__":
    unittest.main()
