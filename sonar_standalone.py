"""
SteelSeries Sonar Standalone Host (GG-free & Account-free)
=========================================================
Runs SteelSeriesSonar.exe directly without SteelSeriesGGEZ.exe,
SteelSeriesGG.exe, SteelSeriesEngine.exe, SteelSeriesPrism.exe,
Moments, 3DAT, or any SteelSeries account.

UI Modes:
  - Web UI (default): ultra-lightweight local web panel (~240 MB total RAM)
  - Original UI (on-demand): opens SteelSeriesGGClient.exe directly against
    our minimal local HTTPS+WSS stub (only Sonar enabled; Electron is purged
    completely when you close the window)
"""

import argparse
import asyncio
import base64
import hashlib
import json
import os
import shutil
import ssl
import struct
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

try:
    import websockets
except ImportError:
    print("[!] Missing Python package 'websockets'. Install with: pip install websockets")
    sys.exit(1)

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
UI_HTML_PATH = os.path.join(SCRIPT_DIR, "sonar_ui.html")
CERT_DIR = os.path.join(SCRIPT_DIR, "certs")
CERT_FILE = os.path.join(CERT_DIR, "gg_cert.pem")
KEY_FILE = os.path.join(CERT_DIR, "gg_key.pem")
CORE_PROPS_FILE = os.path.join(CERT_DIR, "coreProps.json")
CLIENT_PROFILE_DIR = os.path.join(CERT_DIR, "ggclient-profile")

DEFAULT_SONAR_EXE = r"C:\Program Files\SteelSeries\GG\apps\sonar\SteelSeriesSonar.exe"
DEFAULT_CLIENT_EXE = r"C:\Program Files\SteelSeries\GG\SteelSeriesGGClient.exe"
DEFAULT_SONAR_DATA = os.path.join(
    os.environ.get("ProgramData", r"C:\ProgramData"), "SteelSeries", "GG", "apps", "sonar"
)
DEFAULT_UI_PORT = 47319
DEFAULT_GG_VERSION = "126.0.0"
GG_AUTH_TOKEN = "sonar-standalone-local-token"
WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


def find_openssl():
    path = shutil.which("openssl")
    if path:
        return path
    for c in (
        r"C:\Program Files\Git\usr\bin\openssl.exe",
        r"C:\Program Files\Git\mingw64\bin\openssl.exe",
        r"C:\Program Files (x86)\Git\usr\bin\openssl.exe",
    ):
        if os.path.isfile(c):
            return c
    return None


def ensure_tls_cert():
    os.makedirs(CERT_DIR, exist_ok=True)
    if os.path.isfile(CERT_FILE) and os.path.isfile(KEY_FILE):
        with open(CERT_FILE, "r", encoding="utf-8") as f:
            return f.read()

    openssl = find_openssl()
    if not openssl:
        raise RuntimeError(
            "OpenSSL not found. Install Git for Windows or OpenSSL so the local TLS cert can be generated."
        )

    res = subprocess.run(
        [
            openssl,
            "req",
            "-x509",
            "-newkey",
            "rsa:2048",
            "-nodes",
            "-keyout",
            KEY_FILE,
            "-out",
            CERT_FILE,
            "-days",
            "3650",
            "-subj",
            "/CN=localhost/O=SteelSeries ApS",
            "-addext",
            "subjectAltName=DNS:localhost,IP:127.0.0.1",
        ],
        capture_output=True,
        text=True,
    )
    if res.returncode != 0:
        raise RuntimeError(f"OpenSSL failed: {res.stderr.strip()}")

    with open(CERT_FILE, "r", encoding="utf-8") as f:
        return f.read()


def get_process_ram_mb(pid):
    if not pid:
        return 0.0
    try:
        out = subprocess.check_output(
            [
                "powershell",
                "-NoProfile",
                "-Command",
                f"$p = Get-Process -Id {int(pid)} -ErrorAction SilentlyContinue; "
                f"if ($p) {{ [math]::Round($p.WorkingSet64 / 1MB, 1) }} else {{ 0 }}",
            ],
            text=True,
            timeout=5,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        ).strip()
        return float(out.replace(",", "."))
    except Exception:
        return 0.0


def get_process_tree_ram_mb(name):
    try:
        out = subprocess.check_output(
            [
                "powershell",
                "-NoProfile",
                "-Command",
                f"$ps = Get-Process -Name '{name}' -ErrorAction SilentlyContinue; "
                f"if ($ps) {{ [math]::Round((($ps | Measure-Object WorkingSet64 -Sum).Sum) / 1MB, 1) }} else {{ 0 }}",
            ],
            text=True,
            timeout=5,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        ).strip()
        return float(out.replace(",", "."))
    except Exception:
        return 0.0


def open_app_window(url):
    for edge in (
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    ):
        if os.path.isfile(edge):
            try:
                subprocess.Popen(
                    [edge, f"--app={url}", "--window-size=1120,760"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                return
            except Exception:
                pass
    webbrowser.open(url)


def is_host_already_running(ui_port):
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{ui_port}/api/status", timeout=2.0) as r:
            return r.status == 200
    except Exception:
        return False


def stop_processes_by_name(names):
    ps_list = ",".join(f"'{n}'" for n in names)
    subprocess.run(
        [
            "powershell",
            "-NoProfile",
            "-Command",
            f"Get-Process -Name {ps_list} -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue",
        ],
        capture_output=True,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )


def stop_ggclient_profile():
    subprocess.run(
        [
            "powershell",
            "-NoProfile",
            "-Command",
            "Get-CimInstance Win32_Process -Filter \"Name='SteelSeriesGGClient.exe'\" -ErrorAction SilentlyContinue "
            "| Where-Object { $_.CommandLine -like '*ggclient-profile*' } "
            "| ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }",
        ],
        capture_output=True,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )


def stop_conflicting_gg():
    names = [
        "SteelSeriesGGClient",
        "SteelSeriesGG",
        "SteelSeriesGGEZ",
        "SteelSeriesEngine",
        "SteelSeriesPrism",
        "SteelSeriesSonar",
        "SteelSeriesCaptureSvc",
    ]
    stop_processes_by_name(names)
    time.sleep(1.5)
    # Warn if elevated GG/Sonar processes could not be stopped
    check = subprocess.run(
        [
            "powershell",
            "-NoProfile",
            "-Command",
            "Get-Process -Name 'SteelSeriesGGEZ','SteelSeriesSonar' -ErrorAction SilentlyContinue | Select-Object -ExpandProperty ProcessName",
        ],
        capture_output=True,
        text=True,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    leftover = [x.strip() for x in (check.stdout or "").splitlines() if x.strip()]
    if leftover:
        print(
            f"[!] Warning: could not stop {', '.join(sorted(set(leftover)))} "
            "(likely running as Administrator). Close SteelSeries GG or run this launcher as Administrator.",
            flush=True,
        )


def ws_send_text(sock, text):
    payload = text.encode("utf-8")
    n = len(payload)
    header = bytearray([0x81])
    if n < 126:
        header.append(n)
    elif n < 65536:
        header.append(126)
        header.extend(struct.pack("!H", n))
    else:
        header.append(127)
        header.extend(struct.pack("!Q", n))
    sock.sendall(bytes(header) + payload)


def ws_recv_frame(sock):
    hdr = sock.recv(2)
    if len(hdr) < 2:
        return None, b""
    opcode = hdr[0] & 0x0F
    masked = (hdr[1] & 0x80) != 0
    length = hdr[1] & 0x7F
    if length == 126:
        ext = sock.recv(2)
        if len(ext) < 2:
            return None, b""
        length = struct.unpack("!H", ext)[0]
    elif length == 127:
        ext = sock.recv(8)
        if len(ext) < 8:
            return None, b""
        length = struct.unpack("!Q", ext)[0]
    mask = b""
    if masked:
        while len(mask) < 4:
            chunk = sock.recv(4 - len(mask))
            if not chunk:
                return None, b""
            mask += chunk
    data = bytearray()
    while len(data) < length:
        chunk = sock.recv(min(65536, length - len(data)))
        if not chunk:
            return None, b""
        data.extend(chunk)
    if masked:
        for i in range(len(data)):
            data[i] ^= mask[i & 3]
    return opcode, bytes(data)


class SonarStandaloneHost:
    def __init__(
        self,
        sonar_exe,
        client_exe,
        sonar_data,
        ui_port,
        gg_version,
        locale_code="en",
        quiet=False,
    ):
        self.sonar_exe = sonar_exe
        self.client_exe = client_exe
        self.sonar_data = sonar_data
        self.ui_port = ui_port
        self.gg_version = gg_version
        self.locale_code = locale_code
        self.quiet = quiet

        self.sonar_url = None
        self.sonar_ready = threading.Event()
        self.sonar_proc = None
        self.sonar_pid = None
        self.client_proc = None
        self.shutdown_event = threading.Event()
        self.started_at = time.time()
        self.last_status = {}
        self.telemetry_blocked = 0
        self.already_running_conflict = False
        self._ram_cache = {"ts": 0.0, "sonar": 0.0, "host": 0.0, "client": 0.0}
        self._client_ws = set()
        self._client_ws_lock = threading.Lock()
        self.lock = threading.Lock()

        self.gg_server = None
        self.ui_server = None
        self.gg_port = None
        self.ws_port = None
        self.cert_text = None
        self.debug_client = False

    def log(self, msg):
        if not self.quiet:
            ts = time.strftime("%H:%M:%S")
            print(f"[{ts}] {msg}", flush=True)

    def _build_sub_apps_payload(self):
        with self.lock:
            s_url = self.sonar_url or ""
            s_ready = self.sonar_ready.is_set() and bool(s_url)

        def disabled(name):
            return {
                "name": name,
                "isEnabled": False,
                "isWindowsSupported": True,
                "toggleViaSettings": False,
                "autoStart": False,
                "isBrowserViewSupported": False,
                "isReady": False,
                "isRunning": False,
                "exitCode": 0,
                "metadata": {
                    "encryptedWebServerAddress": "",
                    "webServerAddress": "",
                    "offlineFrontendAddress": "",
                    "onlineFrontendAddress": "",
                },
                "secretMetadata": None,
            }

        return {
            "subApps": {
                "sonar": {
                    "name": "sonar",
                    "isEnabled": True,
                    "isWindowsSupported": True,
                    "toggleViaSettings": True,
                    "autoStart": True,
                    "isBrowserViewSupported": False,
                    "isReady": s_ready,
                    "isRunning": s_ready,
                    "exitCode": 0,
                    "metadata": {
                        "encryptedWebServerAddress": "",
                        "webServerAddress": s_url,
                        "offlineFrontendAddress": "",
                        "onlineFrontendAddress": "",
                    },
                    "secretMetadata": None,
                },
                "engine": disabled("engine"),
                "moments": disabled("moments"),
                "threeDAT": disabled("threeDAT"),
                "performanceCoach": {
                    "name": "performanceCoach",
                    "isEnabled": False,
                    "isWindowsSupported": True,
                    "toggleViaSettings": False,
                    "autoStart": False,
                    "isBrowserViewSupported": False,
                    "isReady": False,
                    "isRunning": False,
                    "exitCode": 0,
                    "metadata": None,
                    "secretMetadata": None,
                },
                "oldGG": {
                    "name": "oldGG",
                    "isEnabled": True,
                    "isWindowsSupported": True,
                    "toggleViaSettings": False,
                    "autoStart": True,
                    "isBrowserViewSupported": False,
                    "isReady": True,
                    "isRunning": True,
                    "exitCode": 0,
                    "metadata": {
                        "encryptedWebServerAddress": f"127.0.0.1:{self.gg_port}",
                        "webServerAddress": f"127.0.0.1:{self.ui_port}",
                        "offlineFrontendAddress": "",
                        "onlineFrontendAddress": "",
                    },
                    "secretMetadata": {
                        "encryptedWebServerAddressCertText": self.cert_text,
                    },
                },
            }
        }

    def _gg_response_for_path(self, path, body):
        if path == "/analytics/track":
            self.telemetry_blocked += 1
            return {}
        if path.startswith("/subApps/register"):
            try:
                payload = json.loads(body) if body else {}
                addr = (payload.get("metadata") or {}).get("webServerAddress")
                if addr:
                    with self.lock:
                        self.sonar_url = addr.rstrip("/")
                    self.log(f"[+] Sonar registered at {self.sonar_url}")
            except Exception as e:
                self.log(f"[!] Failed to parse /subApps/register: {e}")
            return {}
        if path.startswith("/subApps/ready"):
            self.sonar_ready.set()
            self.log("[+] Sonar ready (standalone mode, GG & account bypassed)")
            self._broadcast_client_event({"event": "EVENT_SUB_APP_READY", "data": {"name": "sonar"}})
            return {}
        if path == "/subApps":
            return self._build_sub_apps_payload()
        if path == "/subApps/status":
            s_ready = self.sonar_ready.is_set()
            return {"subApps": {"sonar": {"isRunning": s_ready, "isReady": s_ready}}}
        if path == "/user":
            return {"user": {"id": 0, "email": "", "loggedIn": False}}
        if path == "/locale":
            return {"locale": {"locale": self.locale_code}}
        if path == "/healthCheck":
            return {"healthCheck": {"status": True, "db_read": True}}
        if path == "/v1/loadouts/status":
            return {"isEnabled": False}
        if path == "/v1/loadouts":
            return {"loadouts": []}
        if path == "/v1/loadouts/active":
            return {}
        if path == "/settings":
            return {
                "locale": self.locale_code,
                "enableAutomaticGameScanning": False,
                "shouldAutoStart": False,
                "overlayEnabled": False,
                "personalizationEnabled": False,
                "betaUpdatesEnabled": False,
                "loadoutsEligible": False,
            }
        if path == "/activepromos":
            return {"activePromos": []}
        if path == "/snoozableAlerts":
            return {"alerts": []}
        if path == "/overlays":
            return {"overlays": []}
        if path == "/keyboardShortcuts":
            return {"keyboardShortcuts": []}
        if path == "/features":
            return {}
        return {}

    def _broadcast_client_event(self, payload):
        raw = json.dumps(payload)
        dead = []
        with self._client_ws_lock:
            sockets = list(self._client_ws)
        for sock in sockets:
            try:
                ws_send_text(sock, raw)
            except Exception:
                dead.append(sock)
        if dead:
            with self._client_ws_lock:
                for sock in dead:
                    self._client_ws.discard(sock)

    def _write_core_props(self):
        os.makedirs(CERT_DIR, exist_ok=True)
        with open(CORE_PROPS_FILE, "w", encoding="utf-8") as f:
            json.dump(
                {
                    "encryptedAddress": f"127.0.0.1:{self.gg_port}",
                    "ggEncryptedAddress": f"127.0.0.1:{self.gg_port}",
                    "address": f"127.0.0.1:{self.ui_port}",
                },
                f,
            )

    def start_gg_stub(self):
        host = self

        class GGStubHandler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, fmt, *args):
                pass

            def _upgrade_ws(self):
                key = self.headers.get("Sec-WebSocket-Key")
                if not key:
                    self.send_response(400)
                    self.end_headers()
                    return
                accept = base64.b64encode(
                    hashlib.sha1((key + WS_GUID).encode("ascii")).digest()
                ).decode("ascii")
                self.send_response(101, "Switching Protocols")
                self.send_header("Upgrade", "websocket")
                self.send_header("Connection", "Upgrade")
                self.send_header("Sec-WebSocket-Accept", accept)
                self.end_headers()

                sock = self.connection
                sock.settimeout(None)
                with host._client_ws_lock:
                    host._client_ws.add(sock)
                if host.debug_client:
                    host.log("[WS-CLIENT] /sock connected")
                try:
                    # Request auth token so main/index.js completes handshake cleanly
                    ws_send_text(
                        sock,
                        json.dumps({"event": "EVENT_SOCKET_AUTHENTICATION_REQUESTED", "data": {}}),
                    )
                    if host.sonar_ready.is_set():
                        ws_send_text(
                            sock,
                            json.dumps({"event": "EVENT_SUB_APP_READY", "data": {"name": "sonar"}}),
                        )
                    while not host.shutdown_event.is_set():
                        op, data = ws_recv_frame(sock)
                        if op is None or op == 0x8:
                            break
                        if op == 0x9:  # ping -> pong
                            try:
                                sock.sendall(bytes([0x8A, len(data)]) + data)
                            except Exception:
                                break
                except Exception:
                    pass
                finally:
                    with host._client_ws_lock:
                        host._client_ws.discard(sock)
                    if host.debug_client:
                        host.log("[WS-CLIENT] /sock disconnected")

            def _handle(self):
                path = self.path.split("?", 1)[0]
                upgrade = (self.headers.get("Upgrade") or "").lower()
                if path in ("/sock", "/ws") and upgrade == "websocket":
                    self._upgrade_ws()
                    return

                ln = int(self.headers.get("Content-Length", 0))
                body = self.rfile.read(ln).decode("utf-8", errors="replace") if ln else ""
                if host.debug_client and path not in ("/healthCheck", "/analytics/track"):
                    host.log(f"[GG-STUB] {self.command} {self.path}")

                if self.command == "OPTIONS":
                    try:
                        self.send_response(204)
                        self.send_header("Access-Control-Allow-Origin", "*")
                        self.send_header("Access-Control-Allow-Methods", "GET,POST,PUT,DELETE,PATCH,OPTIONS")
                        self.send_header("Access-Control-Allow-Headers", "*")
                        self.end_headers()
                    except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError):
                        pass
                    return

                resp_obj = host._gg_response_for_path(path, body)
                resp = json.dumps(resp_obj).encode("utf-8")
                try:
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(resp)))
                    self.send_header("Access-Control-Allow-Origin", "*")
                    self.end_headers()
                    self.wfile.write(resp)
                except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError):
                    pass

            do_GET = do_POST = do_PUT = do_DELETE = do_PATCH = do_OPTIONS = _handle

        self.gg_server = ThreadingHTTPServer(("127.0.0.1", 0), GGStubHandler)
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(certfile=CERT_FILE, keyfile=KEY_FILE)
        self.gg_server.socket = ctx.wrap_socket(self.gg_server.socket, server_side=True)
        self.gg_port = self.gg_server.server_address[1]
        self._write_core_props()
        threading.Thread(target=self.gg_server.serve_forever, daemon=True).start()
        self.log(f"[*] Local GG stub (HTTPS+WSS /sock) on 127.0.0.1:{self.gg_port}")

    def start_ws_stub(self):
        host = self
        ready = threading.Event()
        port_holder = []

        async def ws_handler(ws):
            try:
                async for raw in ws:
                    try:
                        msg = json.loads(raw)
                        if msg.get("event") == "EVENT_SONAR_STATUS":
                            with host.lock:
                                host.last_status = msg.get("data") or {}
                        host._broadcast_client_event(msg)
                    except Exception:
                        pass
            except Exception:
                pass

        async def runner():
            ws_ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            ws_ctx.load_cert_chain(certfile=CERT_FILE, keyfile=KEY_FILE)
            async with websockets.serve(ws_handler, "127.0.0.1", 0, ssl=ws_ctx) as server:
                port_holder.append(server.sockets[0].getsockname()[1])
                ready.set()
                while not host.shutdown_event.is_set():
                    await asyncio.sleep(0.25)

        threading.Thread(target=lambda: asyncio.run(runner()), daemon=True).start()
        if not ready.wait(timeout=5):
            raise RuntimeError("Failed to start local WSS stub server.")
        self.ws_port = port_holder[0]
        self.log(f"[*] Local Sonar WS stub on 127.0.0.1:{self.ws_port}")

    def start_sonar(self):
        if not os.path.isfile(self.sonar_exe):
            raise FileNotFoundError(f"SteelSeriesSonar.exe not found at: {self.sonar_exe}")
        if not os.path.isdir(self.sonar_data):
            raise FileNotFoundError(f"Sonar data directory not found at: {self.sonar_data}")

        self.sonar_ready.clear()
        self.already_running_conflict = False
        with self.lock:
            self.sonar_url = None

        env = os.environ.copy()
        env["GG_SERVER_ADDRESS"] = f"https://127.0.0.1:{self.gg_port}"
        env["GG_API_AUTH_TOKEN"] = GG_AUTH_TOKEN
        env["GG_CERT_TEXT"] = self.cert_text
        env["GG_VERSION"] = self.gg_version
        env["GG_WS_ENDPOINT"] = f"wss://127.0.0.1:{self.ws_port}/ws"
        env["APP_DATA_PATH"] = self.sonar_data

        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        self.log("[*] Starting SteelSeriesSonar.exe...")
        self.sonar_proc = subprocess.Popen(
            [self.sonar_exe],
            cwd=os.path.dirname(self.sonar_exe),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=creationflags,
        )
        self.sonar_pid = self.sonar_proc.pid

        def pump_logs():
            for line in self.sonar_proc.stdout:
                if "active:" in line:
                    continue
                if "Another instance of SteelSeriesSonar.exe is already running" in line:
                    self.already_running_conflict = True
                if any(k in line for k in ("[EROR]", "[FATL]", "Sonar start complete", "byebye")):
                    self.log(f"[SONAR] {line.rstrip()}")

        threading.Thread(target=pump_logs, daemon=True).start()
        if not self.sonar_ready.wait(timeout=20):
            raise RuntimeError("Timed out waiting for SteelSeriesSonar.exe to become ready.")

    def stop_sonar(self):
        proc = self.sonar_proc
        if proc and proc.poll() is None:
            self.log("[*] Stopping SteelSeriesSonar.exe...")
            proc.terminate()
            try:
                proc.wait(timeout=6)
            except Exception:
                proc.kill()
        self.sonar_proc = None
        self.sonar_pid = None

    def restart_sonar(self):
        self.stop_sonar()
        time.sleep(0.8)
        self.start_sonar()

    def is_original_ui_running(self):
        return self.client_proc is not None and self.client_proc.poll() is None

    def launch_original_ui(self):
        if not os.path.isfile(self.client_exe):
            return False, f"SteelSeriesGGClient.exe not found at {self.client_exe}"
        if self.is_original_ui_running():
            return True, "already_running"

        self._write_core_props()
        os.makedirs(CLIENT_PROFILE_DIR, exist_ok=True)
        env = os.environ.copy()
        env["GG_API_AUTH_TOKEN"] = GG_AUTH_TOKEN
        env["CORE_PROPS"] = CORE_PROPS_FILE

        args = [
            self.client_exe,
            CORE_PROPS_FILE,
            "",
            f"--user-data-dir={CLIENT_PROFILE_DIR}",
        ]
        self.log("[*] Launching original SteelSeries Sonar UI (on-demand Electron)...")
        self.client_proc = subprocess.Popen(
            args,
            cwd=os.path.dirname(self.client_exe),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
        )

        def watch_client():
            proc = self.client_proc
            try:
                for line in proc.stdout:
                    if self.debug_client and line.strip():
                        self.log(f"[CLIENT] {line.rstrip()}")
            except Exception:
                pass
            if proc:
                proc.wait()
            # Ensure no leftover helper Electron processes from our profile linger
            stop_ggclient_profile()
            self._ram_cache["ts"] = 0.0
            self.log("[+] Original UI closed — Electron purged from memory")

        threading.Thread(target=watch_client, daemon=True).start()
        return True, "launched"

    def close_original_ui(self):
        if self.client_proc and self.client_proc.poll() is None:
            self.client_proc.terminate()
            try:
                self.client_proc.wait(timeout=3)
            except Exception:
                self.client_proc.kill()
        stop_ggclient_profile()
        self.client_proc = None
        self._ram_cache["ts"] = 0.0

    def start_ui_server(self):
        host = self

        class UIHandler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, fmt, *args):
                pass

            def _safe_write(self, status, content_type, data, no_store=True):
                try:
                    self.send_response(status)
                    self.send_header("Content-Type", content_type)
                    self.send_header("Content-Length", str(len(data)))
                    if no_store:
                        self.send_header("Cache-Control", "no-store")
                    self.end_headers()
                    self.wfile.write(data)
                except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError):
                    pass

            def _send_json(self, obj, code=200):
                raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
                self._safe_write(code, "application/json; charset=utf-8", raw)

            def _serve_ui(self):
                if not os.path.isfile(UI_HTML_PATH):
                    self._send_json({"error": "sonar_ui.html not found"}, 404)
                    return
                with open(UI_HTML_PATH, "rb") as f:
                    data = f.read()
                self._safe_write(200, "text/html; charset=utf-8", data)

            def _proxy_sonar(self, method):
                with host.lock:
                    base = host.sonar_url
                if not base:
                    self._send_json({"error": "Sonar is not ready yet"}, 503)
                    return

                sub_path = self.path[len("/sonar") :]
                if not sub_path.startswith("/"):
                    sub_path = "/" + sub_path
                target_url = base + sub_path

                ln = int(self.headers.get("Content-Length", 0))
                req_body = self.rfile.read(ln) if ln else None
                headers = {}
                ct = self.headers.get("Content-Type")
                if ct:
                    headers["Content-Type"] = ct
                elif req_body is not None:
                    headers["Content-Type"] = "application/json"

                req = urllib.request.Request(target_url, data=req_body, method=method, headers=headers)
                try:
                    with urllib.request.urlopen(req, timeout=10) as r:
                        resp_body = r.read()
                        resp_ct = r.headers.get("Content-Type", "application/json; charset=utf-8")
                        self._safe_write(r.status, resp_ct, resp_body)
                except urllib.error.HTTPError as e:
                    err_body = e.read() or b"{}"
                    self._safe_write(e.code, "application/json; charset=utf-8", err_body, no_store=False)
                except Exception as e:
                    self._send_json({"error": str(e)}, 502)

            def do_GET(self):
                path = self.path.split("?", 1)[0]
                if path in ("/", "/index.html"):
                    self._serve_ui()
                elif path == "/api/status":
                    alive = host.sonar_proc is not None and host.sonar_proc.poll() is None
                    orig_on = host.is_original_ui_running()
                    now = time.time()
                    if now - host._ram_cache["ts"] > 3.0:
                        host._ram_cache["sonar"] = get_process_ram_mb(host.sonar_pid) if alive else 0.0
                        host._ram_cache["host"] = get_process_ram_mb(os.getpid())
                        host._ram_cache["client"] = (
                            get_process_tree_ram_mb("SteelSeriesGGClient") if orig_on else 0.0
                        )
                        host._ram_cache["ts"] = now
                    sonar_ram = host._ram_cache["sonar"] if alive else 0.0
                    host_ram = host._ram_cache["host"]
                    client_ram = host._ram_cache["client"] if orig_on else 0.0
                    self._send_json(
                        {
                            "alive": alive,
                            "ready": host.sonar_ready.is_set(),
                            "sonarPid": host.sonar_pid if alive else None,
                            "hostPid": os.getpid(),
                            "sonarUrl": host.sonar_url,
                            "sonarRamMB": sonar_ram,
                            "hostRamMB": host_ram,
                            "originalUiRunning": orig_on,
                            "originalUiRamMB": client_ram,
                            "totalRamMB": round(sonar_ram + host_ram + client_ram, 1),
                            "uptimeSec": int(time.time() - host.started_at),
                            "telemetryBlocked": host.telemetry_blocked,
                            "accountLinked": False,
                            "sonarStatus": host.last_status,
                        }
                    )
                elif path.startswith("/sonar/"):
                    self._proxy_sonar("GET")
                else:
                    # Also respond to any plain-HTTP GG API queries from GGClient
                    self._send_json(host._gg_response_for_path(path, ""))

            def do_POST(self):
                path = self.path.split("?", 1)[0]
                if path == "/api/restart":
                    threading.Thread(target=host.restart_sonar, daemon=True).start()
                    self._send_json({"ok": True})
                elif path == "/api/open-original-ui":
                    ok, msg = host.launch_original_ui()
                    self._send_json({"ok": ok, "status": msg}, 200 if ok else 500)
                elif path == "/api/close-original-ui":
                    host.close_original_ui()
                    self._send_json({"ok": True})
                elif path == "/api/quit":
                    self._send_json({"ok": True})
                    threading.Thread(target=host.shutdown, daemon=True).start()
                elif path.startswith("/sonar/"):
                    self._proxy_sonar("POST")
                else:
                    ln = int(self.headers.get("Content-Length", 0))
                    body = self.rfile.read(ln).decode("utf-8", errors="replace") if ln else ""
                    self._send_json(host._gg_response_for_path(path, body))

            def do_PUT(self):
                if self.path.startswith("/sonar/"):
                    self._proxy_sonar("PUT")
                else:
                    self._send_json({"ok": True})

            def do_DELETE(self):
                if self.path.startswith("/sonar/"):
                    self._proxy_sonar("DELETE")
                else:
                    self._send_json({"ok": True})

        self.ui_server = ThreadingHTTPServer(("127.0.0.1", self.ui_port), UIHandler)
        threading.Thread(target=self.ui_server.serve_forever, daemon=True).start()
        self.log(f"[+] Control UI available at http://127.0.0.1:{self.ui_port}")

    def shutdown(self):
        if self.shutdown_event.is_set():
            return
        self.shutdown_event.set()
        self.log("[*] Shutting down standalone Sonar host...")
        self.close_original_ui()
        self.stop_sonar()
        if self.gg_server:
            threading.Thread(target=self.gg_server.shutdown, daemon=True).start()
        if self.ui_server:
            threading.Thread(target=self.ui_server.shutdown, daemon=True).start()

    def run(self, ui_mode="web"):
        self.cert_text = ensure_tls_cert()
        self.start_gg_stub()
        self.start_ws_stub()
        self.start_ui_server()
        self.start_sonar()

        if ui_mode == "web":
            open_app_window(f"http://127.0.0.1:{self.ui_port}")
        elif ui_mode == "original":
            self.launch_original_ui()

        try:
            while not self.shutdown_event.is_set():
                if self.sonar_proc and self.sonar_proc.poll() is not None:
                    code = self.sonar_proc.poll()
                    if self.already_running_conflict:
                        self.log(
                            "[!] Another SteelSeriesSonar.exe is already running (likely SteelSeries GG). Exiting to avoid conflict."
                        )
                        break
                    self.log(f"[!] SteelSeriesSonar.exe exited unexpectedly (code={code}). Restarting in 2s...")
                    time.sleep(2)
                    if not self.shutdown_event.is_set():
                        try:
                            self.start_sonar()
                        except Exception as e:
                            self.log(f"[!] Restart failed: {e}")
                            if self.already_running_conflict:
                                self.log("[!] Conflict detected with another Sonar instance. Exiting.")
                                break
                            time.sleep(5)
                time.sleep(1)
        except KeyboardInterrupt:
            pass
        finally:
            self.shutdown()


def trigger_running_host_ui(ui_port, ui_mode):
    if ui_mode == "web":
        open_app_window(f"http://127.0.0.1:{ui_port}")
    elif ui_mode == "original":
        req = urllib.request.Request(f"http://127.0.0.1:{ui_port}/api/open-original-ui", method="POST")
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status == 200
    return True


def main():
    parser = argparse.ArgumentParser(description="SteelSeries Sonar Standalone Host (no GG, no account)")
    parser.add_argument("--sonar-exe", default=DEFAULT_SONAR_EXE)
    parser.add_argument("--client-exe", default=DEFAULT_CLIENT_EXE)
    parser.add_argument("--sonar-data", default=DEFAULT_SONAR_DATA)
    parser.add_argument("--ui-port", type=int, default=DEFAULT_UI_PORT)
    parser.add_argument("--gg-version", default=DEFAULT_GG_VERSION)
    parser.add_argument(
        "--ui",
        choices=["web", "original", "none"],
        default="web",
        help="UI mode to open: web (lightweight), original (SteelSeriesGGClient), or none (headless)",
    )
    parser.add_argument("--no-ui", action="store_true", help="Alias for --ui none")
    parser.add_argument("--open-only", action="store_true", help="Open UI if host is already running")
    parser.add_argument("--kill-gg", action="store_true", help="Stop any running SteelSeries GG processes first")
    parser.add_argument("--debug-client", action="store_true", help="Log GGClient stub requests")
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args()

    ui_mode = "none" if args.no_ui else args.ui

    if is_host_already_running(args.ui_port):
        trigger_running_host_ui(args.ui_port, ui_mode)
        return

    if args.open_only:
        print("[!] Standalone Sonar host is not running yet.")
        sys.exit(1)

    if args.kill_gg:
        stop_conflicting_gg()

    host = SonarStandaloneHost(
        sonar_exe=args.sonar_exe,
        client_exe=args.client_exe,
        sonar_data=args.sonar_data,
        ui_port=args.ui_port,
        gg_version=args.gg_version,
        quiet=args.quiet,
    )
    host.debug_client = args.debug_client
    host.run(ui_mode=ui_mode)


if __name__ == "__main__":
    main()
