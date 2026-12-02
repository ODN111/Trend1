from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


TEN_MINUTE_SIMULATION = r"""
import headless_controller as hc
from models import MTFAnalysis

clock = [1000.0]
hc.time.monotonic = lambda: clock[0]
controller = hc.HeadlessController()

class FakeClient:
    def __init__(self):
        self.heartbeats = 0
        self.closed = False
    def get_current_user_data(self):
        self.heartbeats += 1
        return {"currency": "USD"}
    def close(self):
        self.closed = True

client = FakeClient()
candles = list(controller.chart.candles)
signals = list(controller.chart.signals)
analysis = MTFAnalysis(
    biases={"D1": "BULLISH", "H4": "BULLISH", "M15": "BULLISH"},
    consensus="BULLISH",
    alignment=88,
    regime="TREND",
    volatility_ratio=1.0,
    execution_tf="M15",
    context_text="D1:BULLISH • H4:BULLISH • M15:BULLISH",
)
controller._fetch_symbol = lambda symbol, *_args: (
    symbol, candles, analysis, signals, {}
)

def synchronous_thread(fn, *args, busy=True):
    if busy:
        controller._set_busy(True)
    try:
        controller.q.put(("ok", fn(*args), busy))
    except Exception as exc:
        controller.q.put(("err", exc, busy))

controller._thread = synchronous_thread
scan_cycles = [0]
def fake_scan_worker(**_kwargs):
    scan_cycles[0] += 1
    return "scan", []
controller._scan_worker = fake_scan_worker
controller._connected((
    client,
    [{"symbol": "EURUSD"}],
    [],
    {"equity": 10000, "margin_free": 9000},
    {"currency": "USD"},
))
controller.auto_chart_var.set(True)
controller._auto_chart_changed()
controller.monitor_var.set(True)
controller._monitor_changed()

for step in range(15001):
    clock[0] = 1000.0 + step * 0.04
    controller.run_pending(clock[0])

assert controller.connected
assert not controller._closing
assert client.heartbeats >= 2
assert scan_cycles[0] >= 10
assert len(controller.chart.candles) > 0
controller._on_close()
assert client.closed
"""


WEEKEND_OUTAGE_SIMULATION = r"""
import headless_controller as hc
from xapi_client import XApiTransientError

clock = [2000.0]
hc.time.monotonic = lambda: clock[0]
hc.time.time = lambda: clock[0]
controller = hc.HeadlessController()

class FakeClient:
    def __init__(self):
        self.account_probes = 0
        self.margin_probes = 0
        self.trade_commands = 0
        self.closed = False
    def get_current_user_data(self):
        self.account_probes += 1
        if self.account_probes <= 3:
            raise XApiTransientError("xAPI temporarily unavailable", status_code=503)
        return {"currency": "USD"}
    def get_margin_level(self):
        self.margin_probes += 1
        return {"equity": 10000, "margin_free": 9000}
    def trade_transaction(self, **_kwargs):
        self.trade_commands += 1
        raise AssertionError("recovery must not send a trade command")
    def close(self):
        self.closed = True

class FakeAudit:
    def __init__(self):
        self.reconciliations = 0
    def reconcile(self, _client, **_kwargs):
        self.reconciliations += 1
        return {"matched": 2, "issues": 0}

client = FakeClient()
audit = FakeAudit()
controller.client = client
controller.forensic_audit = audit
controller.connected = True
controller.connected_mode = "demo"
controller.mode.set("demo")
controller.monitor_var.set(True)
controller.autotrade_armed = True
controller._scan_worker = lambda **_kwargs: ("scan", [])
controller._refresh_forensic_tables = lambda: None
hc.legacy.messagebox.showerror = lambda *_args, **_kwargs: (_ for _ in ()).throw(
    AssertionError("temporary xAPI failure must not open a modal error")
)

def synchronous_thread(fn, *args, busy=True):
    if busy:
        controller._set_busy(True)
    controller._run_worker(fn, args, busy)

controller._thread = synchronous_thread

def initial_503():
    raise XApiTransientError("xAPI temporarily unavailable", status_code=503)

controller._run_worker(initial_503, (), False)
for step in range(2201):
    clock[0] = 2000.0 + step * 0.05
    controller.run_pending(clock[0])

assert controller.connected
assert not controller._connection_degraded
assert controller.autotrade_armed
assert client.account_probes == 4
assert client.margin_probes == 1
assert audit.reconciliations == 1
assert client.trade_commands == 0
controller._on_close()
assert client.closed
"""


class Mark2ProHeadlessRuntimeTests(unittest.TestCase):
    def test_ten_minute_connected_runtime_simulation(self):
        with tempfile.TemporaryDirectory() as directory:
            env = os.environ.copy()
            env["APPDATA"] = directory
            result = subprocess.run(
                [sys.executable, "-c", textwrap.dedent(TEN_MINUTE_SIMULATION)],
                cwd=ROOT,
                env=env,
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_weekend_503_outage_recovers_without_modal_or_trade_replay(self):
        with tempfile.TemporaryDirectory() as directory:
            env = os.environ.copy()
            env["APPDATA"] = directory
            result = subprocess.run(
                [sys.executable, "-c", textwrap.dedent(WEEKEND_OUTAGE_SIMULATION)],
                cwd=ROOT,
                env=env,
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
