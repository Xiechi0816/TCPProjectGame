import argparse
import json
import logging
import mimetypes
import os
import socket
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

ROOT = Path(__file__).resolve().parent.parent
for _path in (ROOT, ROOT / "client"):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

import qr
import websocket
from my_utils import DEFAULT_PORT, HEADER, MAX_MESSAGE_SIZE, create_client_socket

STATIC = ROOT / "client" / "static"
DEFAULT_WEB_PORT = 8080
MAX_QR_TEXT = 200
PING_INTERVAL = 5.0
PING_TIMEOUT = 20.0
log = logging.getLogger("gateway")
mimetypes.add_type("text/javascript", ".js")
mimetypes.add_type("image/svg+xml", ".svg")


def lan_address():
    probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        probe.connect(("10.255.255.255", 1))
        return probe.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        probe.close()


def recv_raw(sock):
    def exact(size):
        data = b""
        while len(data) < size:
            chunk = sock.recv(size - len(data))
            if not chunk:
                raise EOFError()
            data += chunk
        return data
    (length,) = HEADER.unpack(exact(HEADER.size))
    if length == 0 or length > MAX_MESSAGE_SIZE:
        raise EOFError()
    return exact(length)


def error_text(code, message):
    return json.dumps({"type": "ERROR", "room": None, "payload": {"code": code, "message": message}}, ensure_ascii=False)


class GatewayHandler(BaseHTTPRequestHandler):
    server_version = "DefuseGateway/1.0"
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        if self.path.startswith("/healthz"):
            return
        log.info("%s %s", self.address_string(), fmt % args)

    def send_body(self, status, body, content_type, cache=False):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "public, max-age=300" if cache else "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def send_json(self, status, data):
        self.send_body(status, json.dumps(data, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        parts = urlsplit(self.path)
        path = parts.path
        if path == "/ws":
            return self.handle_websocket()
        if path == "/healthz":
            return self.send_body(200, b"ok", "text/plain; charset=utf-8")
        if path == "/api/info":
            return self.send_json(200, self.server.info())
        if path == "/api/qr":
            text = parse_qs(parts.query).get("text", [""])[0]
            if not text or len(text) > MAX_QR_TEXT:
                return self.send_json(400, {"error": "text 長度必須是 1 到 {}".format(MAX_QR_TEXT)})
            svg = qr.to_svg(qr.make_qr(text)).encode("utf-8")
            return self.send_body(200, svg, "image/svg+xml", cache=True)
        if path == "/":
            path = "/index.html"
        target = (STATIC / path.lstrip("/")).resolve()
        if STATIC.resolve() not in target.parents or not target.is_file():
            return self.send_body(404, "找不到 {}".format(path).encode("utf-8"), "text/plain; charset=utf-8")
        content_type = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        if content_type.startswith("text/") or content_type.endswith("javascript"):
            content_type += "; charset=utf-8"
        self.send_body(200, target.read_bytes(), content_type)

    def handle_websocket(self):
        key = self.headers.get("Sec-WebSocket-Key")
        upgrade = self.headers.get("Upgrade", "").lower()
        if upgrade != "websocket" or not key or self.headers.get("Sec-WebSocket-Version") != "13":
            return self.send_body(400, b"WebSocket upgrade required", "text/plain; charset=utf-8")
        self.send_response(101, "Switching Protocols")
        self.send_header("Upgrade", "websocket")
        self.send_header("Connection", "Upgrade")
        self.send_header("Sec-WebSocket-Accept", websocket.accept_key(key))
        self.end_headers()
        self.close_connection = True
        write_lock = threading.Lock()

        def write(data):
            with write_lock:
                self.wfile.write(data)
                self.wfile.flush()

        # 瀏覽器會自動回 pong;超過時間沒收到任何資料(例如網路突然中斷、收不到 FIN)就視為斷線
        self.connection.settimeout(self.server.ping_timeout)
        ws = websocket.Connection(self.rfile, write)
        try:
            game = create_client_socket(self.server.game_addr)
        except OSError:
            ws.send_text(error_text("SERVER_UNAVAILABLE", "連不上拆彈伺服器"))
            ws.send_close(1011, "game server unavailable")
            return
        log.info("WebSocket %s 已接上遊戲伺服器", self.address_string())
        threading.Thread(target=self.pump_to_browser, args=(game, ws), daemon=True).start()
        done = threading.Event()
        threading.Thread(target=self.keep_alive, args=(ws, done), daemon=True).start()
        try:
            while True:
                data = ws.receive()
                game.sendall(HEADER.pack(len(data)) + data)
        except websocket.WebSocketError as exc:
            ws.send_close(exc.code, exc.reason)
        except (websocket.WebSocketClosed, OSError):
            pass
        finally:
            done.set()
            try:
                game.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            game.close()

    def keep_alive(self, ws, done):
        while not done.wait(self.server.ping_interval):
            try:
                ws.send_ping()
            except (OSError, ValueError):  # ValueError: 連線已被關閉
                return

    def pump_to_browser(self, game, ws):
        try:
            while True:
                ws.send_text(recv_raw(game))
        except (EOFError, OSError, ValueError):
            pass
        ws.send_close(1000, "game connection closed")
        try:
            self.connection.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass


class Gateway(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address, game_addr):
        super().__init__(address, GatewayHandler)
        self.game_addr = game_addr
        self.ping_interval = PING_INTERVAL
        self.ping_timeout = PING_TIMEOUT

    def info(self):
        port = self.server_address[1]
        public = os.environ.get("RENDER_EXTERNAL_URL") or os.environ.get("PUBLIC_URL")
        return {
            "lan_url": "http://{}:{}/".format(lan_address(), port),
            "public_url": public.rstrip("/") + "/" if public else None,
            "game_server": "{}:{}".format(*self.game_addr),
        }


def create_gateway(host, port, game_addr):
    return Gateway((host, port), game_addr)


def main():
    parser = argparse.ArgumentParser(description="拆彈連線網頁閘道（WebSocket ↔ TCP）")
    parser.add_argument("game_host", nargs="?", default="127.0.0.1")
    parser.add_argument("-p", "--game-port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--web-port", type=int, default=int(os.environ.get("PORT", DEFAULT_WEB_PORT)))
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", datefmt="%H:%M:%S")
    httpd = create_gateway("0.0.0.0", args.web_port, (args.game_host, args.game_port))
    log.info("網頁閘道 http://localhost:%d/ → 遊戲伺服器 %s:%d", args.web_port, args.game_host, args.game_port)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
