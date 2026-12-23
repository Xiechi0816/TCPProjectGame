import argparse
import logging
import os
import sys
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parent
for _path in (ROOT, ROOT / "server", ROOT / "client"):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

from defuse_server import DEFAULT_MANUAL, DefuseServer, lan_address
from my_utils import DEFAULT_PORT, create_srv_socket
from rules import Manual
from web_gateway import DEFAULT_WEB_PORT, create_gateway

def main():
    parser = argparse.ArgumentParser(description="一鍵啟動:拆彈伺服器(TCP 1060)+網頁閘道")
    parser.add_argument("--game-port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--web-port", type=int, default=int(os.environ.get("PORT", DEFAULT_WEB_PORT)))
    parser.add_argument("--game-bind", default=os.environ.get("GAME_BIND", "0.0.0.0"))
    parser.add_argument("--manual", default=str(DEFAULT_MANUAL))
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", datefmt="%H:%M:%S")
    log = logging.getLogger("start")
    server = DefuseServer(Manual.load(args.manual))
    listener = create_srv_socket((args.game_bind, args.game_port))
    stop = threading.Event()
    threading.Thread(target=server.serve_forever, args=(listener, stop), daemon=True).start()
    httpd = create_gateway("0.0.0.0", args.web_port, ("127.0.0.1", args.game_port))
    log.info("拆彈伺服器 TCP %d 已啟動", args.game_port)
    log.info("本機開啟:http://localhost:%d/", args.web_port)
    log.info("同網路裝置:http://%s:%d/", lan_address(), args.web_port)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        log.info("關閉中")
    finally:
        stop.set()
        httpd.server_close()
        listener.close()
    return 0

if __name__ == "__main__":
    sys.exit(main())
