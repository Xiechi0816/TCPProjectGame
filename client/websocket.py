import base64
import hashlib
import struct

GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
OP_CONTINUATION = 0x0
OP_TEXT = 0x1
OP_BINARY = 0x2
OP_CLOSE = 0x8
OP_PING = 0x9
OP_PONG = 0xA
MAX_FRAME = 64 * 1024


class WebSocketError(Exception):
    def __init__(self, code, reason):
        super().__init__(reason)
        self.code = code
        self.reason = reason


class WebSocketClosed(Exception):
    pass


def accept_key(key):
    digest = hashlib.sha1((key + GUID).encode("ascii")).digest()
    return base64.b64encode(digest).decode("ascii")


def read_exact(stream, size):
    data = b""
    while len(data) < size:
        chunk = stream.read(size - len(data))
        if not chunk:
            raise WebSocketClosed()
        data += chunk
    return data


def read_frame(stream):
    first, second = read_exact(stream, 2)
    fin = first & 0x80 != 0
    if first & 0x70:
        raise WebSocketError(1002, "reserved bits set")
    opcode = first & 0x0F
    masked = second & 0x80 != 0
    length = second & 0x7F
    if length == 126:
        length = struct.unpack("!H", read_exact(stream, 2))[0]
    elif length == 127:
        length = struct.unpack("!Q", read_exact(stream, 8))[0]
    if not masked:
        raise WebSocketError(1002, "client frames must be masked")
    if opcode >= 0x8 and (length > 125 or not fin):
        raise WebSocketError(1002, "bad control frame")
    if length > MAX_FRAME:
        raise WebSocketError(1009, "frame too large")
    mask = read_exact(stream, 4)
    payload = bytearray(read_exact(stream, length))
    for i in range(length):
        payload[i] ^= mask[i % 4]
    return fin, opcode, bytes(payload)


def build_frame(opcode, payload=b""):
    header = bytearray([0x80 | opcode])
    length = len(payload)
    if length < 126:
        header.append(length)
    elif length < 65536:
        header.append(126)
        header += struct.pack("!H", length)
    else:
        header.append(127)
        header += struct.pack("!Q", length)
    return bytes(header) + payload


class Connection:
    def __init__(self, rfile, write):
        self.rfile = rfile
        self.write = write

    def send_text(self, text):
        self.write(build_frame(OP_TEXT, text.encode("utf-8") if isinstance(text, str) else text))

    def send_ping(self):
        self.write(build_frame(OP_PING))

    def send_close(self, code=1000, reason=""):
        try:
            self.write(build_frame(OP_CLOSE, struct.pack("!H", code) + reason.encode("utf-8")[:120]))
        except (OSError, ValueError):  # ValueError: 連線已被關閉
            pass

    def receive(self):
        parts = []
        message_opcode = None
        while True:
            fin, opcode, payload = read_frame(self.rfile)
            if opcode == OP_PING:
                self.write(build_frame(OP_PONG, payload))
                continue
            if opcode == OP_PONG:
                continue
            if opcode == OP_CLOSE:
                code = struct.unpack("!H", payload[:2])[0] if len(payload) >= 2 else 1000
                self.send_close(code if code in (1000, 1001) else 1000)
                raise WebSocketClosed()
            if opcode == OP_CONTINUATION:
                if message_opcode is None:
                    raise WebSocketError(1002, "unexpected continuation")
            elif opcode in (OP_TEXT, OP_BINARY):
                if message_opcode is not None:
                    raise WebSocketError(1002, "expected continuation")
                message_opcode = opcode
            else:
                raise WebSocketError(1002, "unknown opcode")
            parts.append(payload)
            if sum(len(part) for part in parts) > MAX_FRAME:
                raise WebSocketError(1009, "message too large")
            if fin:
                data = b"".join(parts)
                if message_opcode == OP_BINARY:
                    raise WebSocketError(1003, "binary messages are not supported")
                return data
