import argparse
import logging
import random
import socket
import sys
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
for _path in (ROOT, ROOT / "server"):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

import manual as manual_lookup
from my_utils import (DEFAULT_PORT, ProtocolError, accept_connections_forever, create_srv_socket,
                      make_message, recv_message, send_message)
from room import Member, Room, check_name, check_role, check_settings, error
from rules import Manual

DEFAULT_MANUAL = ROOT / "data" / "manual.json"
MAX_ROOMS = 100
ROOM_TYPES = ("SET_ROLE", "SETTINGS", "KICK", "CHAT", "START", "RESET", "QUERY", "ACTION")
log = logging.getLogger("defuse")


def lan_address():
    probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        probe.connect(("10.255.255.255", 1))
        return probe.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        probe.close()


class DefuseServer:
    def __init__(self, manual, max_rooms=MAX_ROOMS, rng=None):
        self.manual = manual
        self.max_rooms = max_rooms
        self.rng = rng or random.Random()
        self.rooms = {}
        self.rooms_lock = threading.Lock()

    def lookup(self, text, context=None):
        return manual_lookup.query(self.manual, text, context)

    def new_room(self, settings):
        with self.rooms_lock:
            if len(self.rooms) >= self.max_rooms:
                raise error("SERVER_BUSY", "伺服器房間已滿，請稍後再試")
            while True:
                code = "{:04d}".format(self.rng.randrange(10000))
                if code not in self.rooms:
                    break
            room = Room(self, code, settings)
            self.rooms[code] = room
            return room

    def find_room(self, code):
        with self.rooms_lock:
            room = self.rooms.get(code) if isinstance(code, str) else None
        if room is None:
            raise error("ROOM_NOT_FOUND", "找不到房間 {}".format(code))
        return room

    def close_room(self, room):
        with self.rooms_lock:
            if self.rooms.get(room.code) is room:
                del self.rooms[room.code]
                log.info("房間 %s 已關閉", room.code)

    def room_count(self):
        with self.rooms_lock:
            return len(self.rooms)

    def serve_forever(self, listener, stop_event=None):
        accept_connections_forever(listener, self.handle_conversation, stop_event)

    def handle_conversation(self, sock, address):
        member = Member(sock, address)
        try:
            while member.alive:
                try:
                    message = recv_message(sock)
                except EOFError:
                    break
                except ProtocolError as exc:
                    member.send(make_message("ERROR", None, {"code": exc.code, "message": exc.message}))
                    if exc.fatal:
                        break
                    continue
                if message["type"] == "LEAVE":
                    who = member.name or "{}:{}".format(*address)
                    log.info("[收] %s | LEAVE（主動離開）", who)
                    break
                if message["type"] != "PING":
                    who = "{}({})".format(member.name, member.role) if member.name else "{}:{}".format(*address)
                    room_tag = "房間 {} | ".format(member.room.code) if member.room else ""
                    log.info("[收] %s%s | %s | %s", room_tag, who, message["type"], message.get("payload", {}))
                try:
                    self.dispatch(member, message)
                except ProtocolError as exc:
                    room_code = member.room.code if member.room else message.get("room")
                    log.info("[錯誤] %s | %s: %s", member.name or address[0], exc.code, exc.message)
                    member.send(make_message("ERROR", room_code, {"code": exc.code, "message": exc.message}))
        except OSError:
            pass
        finally:
            member.alive = False
            room = member.room
            if room is not None:
                log.info("[斷線] 房間 %s | %s 離開連線", room.code, member.name or address[0])
                room.remove(member)
            try:
                sock.close()
            except OSError:
                pass

    def dispatch(self, member, message):
        kind = message["type"]
        payload = message["payload"] if isinstance(message["payload"], dict) else None
        if payload is None:
            raise error("BAD_REQUEST", "payload 必須是物件")
        if kind == "PING":
            member.send(make_message("PONG", message.get("room"), {"echo": payload.get("echo")} if "echo" in payload else {}))
            return
        if kind in ("CREATE_ROOM", "JOIN"):
            if member.room is not None:
                raise error("INVALID_STATE", "你已經在房間 {} 裡".format(member.room.code))
            name = check_name(payload.get("name"))
            role = check_role(payload.get("role"))
            if kind == "CREATE_ROOM":
                settings = check_settings(payload)
                room = self.new_room(settings)
                log.info("%s 建立房間 %s", name, room.code)
            else:
                room = self.find_room(message.get("room"))
            try:
                room.add(member, name, role)
            except ProtocolError:
                if kind == "CREATE_ROOM":
                    self.close_room(room)
                raise
            return
        if kind == "ROOM_INFO":
            room = self.find_room(message.get("room"))
            member.send(make_message("ROOM_INFO", room.code, room.summary()))
            return
        if kind not in ROOM_TYPES:
            raise error("BAD_REQUEST", "不認得的訊息類型 {}".format(kind))
        room = member.room
        if room is None:
            raise error("BAD_REQUEST", "請先建立或加入房間")
        if kind == "SET_ROLE":
            room.set_role(member, check_role(payload.get("role")))
        elif kind == "SETTINGS":
            room.change_settings(member, payload)
        elif kind == "KICK":
            name = payload.get("name")
            if not isinstance(name, str):
                raise error("BAD_REQUEST", "KICK 需要 name 字串")
            room.kick(member, name)
        elif kind == "CHAT":
            text = payload.get("text")
            if not isinstance(text, str):
                raise error("BAD_REQUEST", "CHAT 需要 text 字串")
            room.chat(member, text)
        elif kind == "START":
            room.start(member)
        elif kind == "RESET":
            room.reset(member)
        elif kind == "QUERY":
            text = payload.get("text")
            if not isinstance(text, str):
                raise error("BAD_REQUEST", "QUERY 需要 text 字串")
            room.query(member, text, payload.get("context"))
        else:
            room.action(member, payload)


def main():
    parser = argparse.ArgumentParser(description="拆彈連線伺服器")
    parser.add_argument("host", nargs="?", default="0.0.0.0")
    parser.add_argument("-p", "--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--manual", default=str(DEFAULT_MANUAL))
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", datefmt="%H:%M:%S")
    server = DefuseServer(Manual.load(args.manual))
    listener = create_srv_socket((args.host, args.port))
    try:
        server.serve_forever(listener)
    except KeyboardInterrupt:
        pass
    finally:
        listener.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
