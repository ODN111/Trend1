from __future__ import annotations
import datetime
import os
import platform
import socket
import ssl
import sys
import traceback

HOST = "ws.xapi.pro"
PORT = 443
URL = "wss://ws.xapi.pro/demo"


def banner(title):
    print("\n" + "=" * 72)
    print(title)
    print("=" * 72)


def env(name):
    v = os.environ.get(name)
    print(f"{name}={v if v else '<not set>'}")


def test_context(name, ctx):
    print(f"\n[{name}]")
    try:
        with socket.create_connection((HOST, PORT), timeout=10) as raw:
            with ctx.wrap_socket(raw, server_hostname=HOST) as s:
                cert = s.getpeercert()
                print("TLS OK")
                print("Protocol:", s.version())
                print("Cipher:", s.cipher()[0] if s.cipher() else "?")
                print("Peer subject:", cert.get("subject", "?"))
                print("Peer issuer:", cert.get("issuer", "?"))
                return True
    except Exception as e:
        print("TLS FAILED:", repr(e))
        return False


banner("TechnoInvest Smart Money - VPS TLS diagnostic")
print("Local time:", datetime.datetime.now().astimezone().isoformat())
print("OS:", platform.platform())
print("Python:", sys.version.replace("\n", " "))
print("OpenSSL:", ssl.OPENSSL_VERSION)
print("Target:", URL)

banner("Environment / proxy variables")
for n in [
    "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY",
    "SSL_CERT_FILE", "SSL_CERT_DIR", "WEBSOCKET_CLIENT_CA_BUNDLE",
    "TECHNOINVEST_CA_FILE",
]:
    env(n)

banner("DNS / TCP")
try:
    ips = sorted({x[4][0] for x in socket.getaddrinfo(HOST, PORT, type=socket.SOCK_STREAM)})
    print("DNS OK:", ", ".join(ips))
except Exception as e:
    print("DNS FAILED:", repr(e))

try:
    with socket.create_connection((HOST, PORT), timeout=10):
        print("TCP 443 OK")
except Exception as e:
    print("TCP 443 FAILED:", repr(e))

if platform.system() == "Windows":
    banner("Windows certificate stores")
    try:
        print("ROOT certificates:", len(ssl.enum_certificates("ROOT")))
        print("CA certificates:", len(ssl.enum_certificates("CA")))
    except Exception as e:
        print("Unable to enumerate Windows stores:", repr(e))

banner("TLS verification tests")
ctx = ssl.create_default_context(purpose=ssl.Purpose.SERVER_AUTH)
ok_default = test_context("Python default/system trust", ctx)

try:
    import certifi
    ctx2 = ssl.create_default_context(purpose=ssl.Purpose.SERVER_AUTH)
    ctx2.load_verify_locations(cafile=certifi.where())
    print("certifi bundle:", certifi.where())
    ok_certifi = test_context("System trust + certifi", ctx2)
except Exception as e:
    print("certifi unavailable:", repr(e))
    ok_certifi = False

try:
    import truststore
    ctx3 = truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx3.check_hostname = True
    ctx3.verify_mode = ssl.CERT_REQUIRED
    ok_native = test_context("Native OS trust via truststore", ctx3)
except Exception as e:
    print("truststore unavailable/failed:", repr(e))
    ok_native = False

banner("WebSocket handshake")
try:
    import websocket
    from xapi_client import build_tls_context
    ctx4, backend = build_tls_context()
    print("Selected backend:", backend)
    ws = websocket.create_connection(
        URL,
        timeout=10,
        enable_multithread=True,
        sslopt={"context": ctx4, "cert_reqs": ssl.CERT_REQUIRED, "check_hostname": True},
    )
    print("WebSocket TLS/handshake OK")
    ws.close()
    ok_ws = True
except Exception as e:
    print("WebSocket FAILED:", repr(e))
    traceback.print_exc(limit=1)
    ok_ws = False

banner("Result")
if ok_ws:
    print("PASS: TLS is working for the application.")
    print("If login still fails, the remaining problem is authentication/API access, not SSL.")
else:
    print("FAIL: this VPS still cannot validate the TLS certificate chain.")
    print("Recommended order:")
    print("1) Verify Windows date/time/time-zone and install Windows Updates/root certificate updates.")
    print("2) Run: curl.exe -Iv https://ws.xapi.pro/demo")
    print("   If curl also reports a certificate problem, fix the VPS/Windows trust store or hosting SSL inspection.")
    print("3) If curl succeeds but this diagnostic fails, rebuild/run the TechnoInvest Trading Lab v8 package (TLS hotfix is integrated).")
    print("4) If the VPS provider performs HTTPS inspection, import its root CA into Windows Trusted Root")
    print("   or set TECHNOINVEST_CA_FILE to an approved PEM CA bundle. Do not disable TLS verification.")

input("\nPress Enter to close...")
