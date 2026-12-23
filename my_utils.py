#!/usr/bin/env python3
import argparse
import socket
import time
import json  # ★
import struct  # ★
import threading  # ★

DEFAULT_PORT = 1060  # ★
HEADER = struct.Struct("!I")  # ★
MAX_MESSAGE_SIZE = 64 * 1024  # ★
BODY_TIMEOUT = 5.0  # ★

aphorisms = {
    b'Beautiful is better than?': b'Ugly.',
    b'Explicit is better than?': b'Implicit.',
    b'Simple is better than?': b'Complex.',
}


class ProtocolError(Exception):  # ★
    def __init__(self, code, message, fatal=True):  # ★
        super().__init__(message)  # ★
        self.code = code  # ★
        self.message = message  # ★
        self.fatal = fatal  # ★


def get_answer(aphorism):
    time.sleep(0.0)
    return aphorisms.get(aphorism, b'Error: unknown aphorism.')


def build_parser(description, default_host="127.0.0.1", default_port=DEFAULT_PORT):  # ★
    parser = argparse.ArgumentParser(description=description)  # ★
    parser.add_argument("host", nargs="?", default=default_host, help="IP or hostname")  # ★
    parser.add_argument("-p", metavar="port", type=int, default=default_port, help="TCP port (default {})".format(default_port))  # ★
    return parser  # ★


def parse_command_line(description, default_host="127.0.0.1"):  # ★
    args = build_parser(description, default_host).parse_args()  # ★
    return (args.host, args.p)


def create_srv_socket(address, backlog=128):  # ★
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    listener.bind(address)
    listener.listen(backlog)  # ★
    print('Listening at {}'.format(address))
    return listener


def create_client_socket(address, timeout=5.0):  # ★
    sock = socket.create_connection(address, timeout=timeout)  # ★
    sock.settimeout(None)  # ★
    sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)  # ★
    return sock  # ★


def accept_connections_forever(listener, handler=None, stop_event=None, poll_interval=0.5):  # ★
    if handler is None:  # ★
        handler = handle_conversation  # ★
    listener.settimeout(poll_interval)  # ★
    while stop_event is None or not stop_event.is_set():  # ★
        try:  # ★
            sock, address = listener.accept()
        except socket.timeout:  # ★
            continue  # ★
        except OSError:  # ★
            if stop_event is not None and stop_event.is_set():  # ★
                break  # ★
            raise  # ★
        print('Accepted connection from {}'.format(address))
        sock.settimeout(None)  # ★
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)  # ★
        threading.Thread(target=handler, args=(sock, address), daemon=True).start()  # ★


def handle_conversation(sock, address):
    try:
        while True:
            handle_request(sock)
    except EOFError:
        print('Client socket to {} has closed'.format(address))
    except Exception as e:
        print('Client {} error: {}'.format(address, e))
    finally:
        sock.close()


def handle_request(sock):
    aphorism = recv_until(sock, b'?')
    answer = get_answer(aphorism)
    sock.sendall(answer)


def recv_until(sock, suffix):
    message = sock.recv(4096)
    if not message:
        raise EOFError('socket closed')
    while not message.endswith(suffix):
        data = sock.recv(4096)
        if not data:
            raise IOError('received {!r} then socket closed'.format(message))
        message += data
    return message


def make_message(msg_type, room=None, payload=None):  # ★
    return {"type": msg_type, "room": room, "payload": payload if payload is not None else {}}  # ★


def encode_message(message):  # ★
    data = json.dumps(message, ensure_ascii=False, separators=(",", ":")).encode("utf-8")  # ★
    if len(data) > MAX_MESSAGE_SIZE:  # ★
        raise ProtocolError("MESSAGE_TOO_LARGE", "訊息超過 {} bytes 上限".format(MAX_MESSAGE_SIZE))  # ★
    return HEADER.pack(len(data)) + data  # ★


def send_message(sock, message):  # ★
    sock.sendall(encode_message(message))  # ★


def _recv_exact(sock, size):  # ★
    buffer = bytearray()  # ★
    while len(buffer) < size:  # ★
        chunk = sock.recv(min(size - len(buffer), 65536))  # ★
        if not chunk:  # ★
            if not buffer:  # ★
                raise EOFError("connection closed")  # ★
            raise ProtocolError("INCOMPLETE_MESSAGE", "連線在訊息傳完前中斷")  # ★
        buffer.extend(chunk)  # ★
    return bytes(buffer)  # ★


def decode_message(body):  # ★
    try:  # ★
        message = json.loads(body.decode("utf-8"))  # ★
    except (UnicodeDecodeError, ValueError):  # ★
        raise ProtocolError("INVALID_JSON", "訊息不是合法的 UTF-8 JSON", fatal=False)  # ★
    if not isinstance(message, dict) or not isinstance(message.get("type"), str):  # ★
        raise ProtocolError("BAD_REQUEST", "訊息缺少 type 欄位", fatal=False)  # ★
    payload = message.get("payload")  # ★
    if payload is None:  # ★
        payload = {}  # ★
    if not isinstance(payload, dict):  # ★
        raise ProtocolError("BAD_REQUEST", "payload 必須是 JSON 物件", fatal=False)  # ★
    message["payload"] = payload  # ★
    message.setdefault("room", None)  # ★
    return message  # ★


def recv_message(sock, body_timeout=BODY_TIMEOUT):  # ★
    header = _recv_exact(sock, HEADER.size)  # ★
    (length,) = HEADER.unpack(header)  # ★
    if length == 0:  # ★
        raise ProtocolError("BAD_REQUEST", "訊息長度不可為 0")  # ★
    if length > MAX_MESSAGE_SIZE:  # ★
        raise ProtocolError("MESSAGE_TOO_LARGE", "訊息長度 {} 超過上限 {}".format(length, MAX_MESSAGE_SIZE))  # ★
    previous = sock.gettimeout()  # ★
    sock.settimeout(body_timeout)  # ★
    try:  # ★
        body = _recv_exact(sock, length)  # ★
    except (socket.timeout, EOFError):  # ★
        raise ProtocolError("INCOMPLETE_MESSAGE", "訊息內容沒有在 {} 秒內完整送達".format(body_timeout))  # ★
    finally:  # ★
        try:  # ★
            sock.settimeout(previous)  # ★
        except OSError:  # ★
            pass  # ★
    return decode_message(body)  # ★
