import json
import unittest
from unittest.mock import patch

from xapi_client import XApiClient, XApiError


class FakeWS:
    def __init__(self, responses):
        self.responses = list(responses)
        self.sent = []
        self.closed = False

    def send(self, payload):
        self.sent.append(json.loads(payload))

    def recv(self):
        if not self.responses:
            raise RuntimeError("no fake response")
        return json.dumps(self.responses.pop(0))

    def close(self):
        self.closed = True


def ok(**extra):
    d = {"status": True}
    d.update(extra)
    return d


class XApiSessionRecoveryTests(unittest.TestCase):
    def make_client(self, sockets):
        c = XApiClient("wss://example.invalid", timeout=1)
        c._throttle = lambda: None
        it = iter(sockets)

        def fake_connect():
            if c.ws is None:
                c.ws = next(it)
                c._authenticated = False
        c.connect = fake_connect
        return c

    def test_fresh_socket_after_login_is_reauthenticated_before_chart(self):
        first = FakeWS([ok(streamSessionId="S1")])
        second = FakeWS([
            ok(streamSessionId="S2"),
            ok(returnData={"digits": 2, "rateInfos": []}),
        ])
        c = self.make_client([first, second])
        c.login("123", "secret")
        c._dispose_socket_locked()  # emulate remote/socket loss noticed by client
        rows = c.get_chart_last("EURUSD", 15, 0)
        self.assertEqual(rows, [])
        self.assertEqual([x["command"] for x in second.sent], ["login", "getChartLastRequest"])
        self.assertTrue(c._authenticated)

    def test_be103_on_chart_reconnects_relogs_and_retries_once(self):
        first = FakeWS([
            ok(streamSessionId="S1"),
            {"status": False, "errorCode": "BE103", "errorDescr": "Not logged"},
        ])
        second = FakeWS([
            ok(streamSessionId="S2"),
            ok(returnData={"digits": 2, "rateInfos": []}),
        ])
        c = self.make_client([first, second])
        c.login("123", "secret")
        rows = c.get_chart_last("EURUSD", 15, 0)
        self.assertEqual(rows, [])
        self.assertEqual([x["command"] for x in first.sent], ["login", "getChartLastRequest"])
        self.assertEqual([x["command"] for x in second.sent], ["login", "getChartLastRequest"])


    def test_transport_loss_on_chart_reconnects_and_retries_but_not_trade(self):
        class BrokenWS(FakeWS):
            def recv(self):
                if len(self.sent) >= 2:
                    raise OSError("remote host closed")
                return super().recv()

        first = BrokenWS([ok(streamSessionId="S1")])
        second = FakeWS([
            ok(streamSessionId="S2"),
            ok(returnData={"digits": 2, "rateInfos": []}),
        ])
        c = self.make_client([first, second])
        c.login("123", "secret")
        rows = c.get_chart_last("EURUSD", 15, 0)
        self.assertEqual(rows, [])
        self.assertEqual([x["command"] for x in second.sent], ["login", "getChartLastRequest"])

    def test_trade_transaction_is_never_replayed_after_be103(self):
        first = FakeWS([
            ok(streamSessionId="S1"),
            {"status": False, "errorCode": "BE103", "errorDescr": "Not logged"},
        ])
        c = self.make_client([first])
        c.login("123", "secret")
        with self.assertRaises(XApiError):
            c.trade_transaction(symbol="EURUSD", cmd=0, volume=0.01, price=1.1)
        commands = [x["command"] for x in first.sent]
        self.assertEqual(commands.count("tradeTransaction"), 1)


if __name__ == "__main__":
    unittest.main()
