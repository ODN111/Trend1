from __future__ import annotations

import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import app
import multi_account
from headless_controller import StateVar, WidgetState
from multi_account import MultiAccountManager
from settings import _coerce
from xapi_client import XApiTransientError, is_transient_xapi_error, transient_xapi_summary


class MarketClosedClassificationTests(unittest.TestCase):
    def test_market_closed_is_transient(self):
        err = RuntimeError("Trading session is closed: market closed")
        self.assertTrue(is_transient_xapi_error(err))
        self.assertEqual(transient_xapi_summary(err), "xAPI ожидает открытия торговой сессии")

    def test_always_on_defaults_are_enabled(self):
        s = _coerce({})
        self.assertTrue(s["xapi_always_on"])
        self.assertGreaterEqual(s["xapi_heartbeat_sec"], 30)
        self.assertGreaterEqual(s["xapi_reconnect_max_sec"], 30)


class MainSupervisorTests(unittest.TestCase):
    def test_unknown_post_auth_recovery_failure_waits_instead_of_disarming(self):
        class Client:
            def get_current_user_data(self):
                raise RuntimeError("broker maintenance window")

        controller = object.__new__(app.App)
        controller.client = Client()
        controller._pending_connection = None
        controller.forensic_audit = object()
        controller.s = {"audit_reconcile_history_days": 90, "audit_order_grace_sec": 20}
        action, payload = controller._reconnect_attempt_worker()
        self.assertEqual(action, "connection_reconnect_wait")
        self.assertIn("maintenance", payload["message"])

    def test_wait_handler_preserves_auto_arm(self):
        controller = object.__new__(app.App)
        controller._reconnect_inflight = True
        controller._connection_degraded = True
        controller._connection_last_error = ""
        controller._connection_last_status = None
        controller.autotrade_armed = True
        controller.status_lbl = WidgetState()
        controller._schedule_reconnect = lambda: None
        controller._handle_connection_reconnect_wait({"message": "market maintenance"})
        self.assertTrue(controller.autotrade_armed)
        self.assertTrue(controller._connection_degraded)
        self.assertEqual(controller.status_lbl.cget("text"), "  XAPI WAITING / RECONNECTING  ")

    def test_primary_heartbeat_market_close_enters_supervised_recovery(self):
        class Client:
            def get_current_user_data(self):
                raise RuntimeError("market closed for weekend")

        controller = object.__new__(app.App)
        controller._heartbeat_job = None
        controller._closing = False
        controller.connected = True
        controller.client = Client()
        controller._connection_degraded = False
        controller.multi_accounts = None
        captured = []
        controller._thread = lambda fn, *a, **k: captured.append(fn())
        controller._schedule_heartbeat = lambda: None
        controller._heartbeat_tick()
        self.assertEqual(captured[0][0], "connection_degraded")
        self.assertIn("торговой сессии", captured[0][1]["message"])

    def test_primary_heartbeat_tls_failure_requires_operator(self):
        class Client:
            def get_current_user_data(self):
                raise RuntimeError("certificate verify failed")

        controller = object.__new__(app.App)
        controller._heartbeat_job = None
        controller._closing = False
        controller.connected = True
        controller.client = Client()
        controller._connection_degraded = False
        controller.multi_accounts = None
        captured = []
        controller._thread = lambda fn, *a, **k: captured.append(fn())
        controller._schedule_heartbeat = lambda: None
        controller._heartbeat_tick()
        self.assertEqual(captured[0][0], "connection_reconnect_failed")

    def test_main_reconnect_has_no_attempt_limit_and_saturates_at_max_delay(self):
        controller = object.__new__(app.App)
        controller._closing = False
        controller._reconnect_job = None
        controller._reconnect_inflight = False
        controller.client = object()
        controller._pending_connection = None
        controller._reconnect_attempt = 100
        controller._reconnect_next_at = 0.0
        controller.s = {"xapi_always_on": True, "xapi_reconnect_max_sec": 300}
        scheduled = []
        controller.after = lambda ms, fn: scheduled.append((ms, fn)) or "job"
        controller._schedule_reconnect()
        self.assertEqual(scheduled[0][0], 300000)
        self.assertEqual(controller._reconnect_attempt, 101)
        self.assertEqual(controller._reconnect_job, "job")


class RecoveringClient:
    def __init__(self, url):
        self.url = url
        self.first_login = True
        self.closed = False

    def login(self, user, password, app_name=""):
        if self.first_login:
            self.first_login = False
            raise XApiTransientError("xAPI temporarily unavailable", status_code=503)
        return "sid"

    def get_current_user_data(self):
        return {"currency": "USD"}

    def get_margin_level(self):
        return {"equity": 10000.0, "margin_free": 9000.0}

    def get_all_symbols(self):
        return [{"symbol": "EURUSD"}]

    def close(self):
        self.closed = True


class MultiAccountAlwaysOnTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.events = []
        self.manager = MultiAccountManager(event_callback=self.events.append)
        self.profile = {
            "slot": 1, "label": "A2", "mode": "demo", "url": "wss://example/demo",
            "enabled_strategies": ["SMART_MONEY"], "symbols": ["EURUSD"],
            "risk_multiplier": 1.0, "execution_ceiling": "DEMO", "enabled": True,
        }

    def test_initial_weekend_failure_creates_managed_degraded_account(self):
        with mock.patch.object(multi_account, "XApiClient", RecoveringClient), \
             mock.patch.object(multi_account, "APP_DIR", Path(self.tmp.name)):
            snap = self.manager.connect(1, self.profile, "1001", "pw")
        self.assertTrue(snap["connected"])
        self.assertTrue(snap["degraded"])
        self.manager.arm(1)
        self.assertTrue(self.manager.get(1).armed)
        self.assertFalse(self.manager.get(1).execution_allowed())

    def test_secondary_recovers_and_preserves_arm_after_reconciliation(self):
        with mock.patch.object(multi_account, "XApiClient", RecoveringClient), \
             mock.patch.object(multi_account, "APP_DIR", Path(self.tmp.name)):
            self.manager.connect(1, self.profile, "1001", "pw")
        ctx = self.manager.get(1)
        self.manager.arm(1)
        ctx.next_retry_at = 0.0
        ctx.forensic_audit.reconcile = lambda client, history_days=90: {"matched": 1, "issues": 0}
        # The first login failed before transport/auth; health probe now succeeds in this fake.
        self.manager.health_check()
        self.assertFalse(ctx.degraded)
        self.assertTrue(ctx.armed)
        self.assertTrue(ctx.execution_allowed())
        self.assertEqual(ctx.last_reconcile["issues"], 0)

    def test_reconciliation_failure_keeps_secondary_degraded(self):
        class HealthyClient(RecoveringClient):
            def login(self, user, password, app_name=""):
                return "sid"
        with mock.patch.object(multi_account, "XApiClient", HealthyClient), \
             mock.patch.object(multi_account, "APP_DIR", Path(self.tmp.name)):
            self.manager.connect(1, self.profile, "1001", "pw")
        ctx = self.manager.get(1)
        ctx.degraded = True
        ctx.next_retry_at = 0.0
        ctx.forensic_audit.reconcile = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("history unavailable"))
        self.manager.health_check()
        self.assertTrue(ctx.degraded)
        self.assertIn("history unavailable", ctx.last_error)
        self.assertGreater(ctx.next_retry_at, time.monotonic())

    def test_secondary_reconnect_has_no_attempt_limit(self):
        with mock.patch.object(multi_account, "XApiClient", RecoveringClient), \
             mock.patch.object(multi_account, "APP_DIR", Path(self.tmp.name)):
            self.manager.connect(1, self.profile, "1001", "pw")
        ctx = self.manager.get(1)
        ctx.reconnect_attempt = 100
        before = time.monotonic()
        self.manager._schedule_secondary_retry(ctx)
        delay = ctx.next_retry_at - before
        self.assertGreaterEqual(delay, 299.0)
        self.assertLessEqual(delay, 301.0)
        self.assertEqual(ctx.reconnect_attempt, 101)


if __name__ == "__main__":
    unittest.main()
