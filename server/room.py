import collections
import logging
import threading
import time

import bomb as bomb_module
from my_utils import ProtocolError, make_message, send_message
from rules import MODULE_NAMES, display_time

ROLE_LIMITS = {"defuser": 1, "expert": 4, "spectator": 50}
ROLE_NAMES = {"defuser": "拆彈手", "expert": "專家", "spectator": "觀眾"}
TIME_CHOICES = (120, 180, 300)
DIFFICULTIES = {
    "low": {"modules": 1, "time": 300},
    "medium": {"modules": 2, "time": 180},
    "high": {"modules": 3, "time": 120},
}
DEFAULT_SETTINGS = {"modules": 2, "time": 180, "difficulty": "medium"}
STRIKE_LIMIT = 3
SPEEDUP = 1.25
QUERY_LIMIT = 5
NAME_LIMIT = 12
CHAT_MAX_LENGTH = 200
CHAT_LIMIT = 5
CHAT_WINDOW = 3.0
CHAT_HISTORY = 100


def error(code, message):
    return ProtocolError(code, message, fatal=False)


class Member:
    def __init__(self, sock, address):
        self.sock = sock
        self.address = address
        self.name = None
        self.role = None
        self.room = None
        self.send_lock = threading.Lock()
        self.query_times = collections.deque()
        self.chat_times = collections.deque()
        self.alive = True

    def send(self, message):
        if not self.alive:
            return
        msg_type = message.get("type")
        if msg_type and msg_type != "PONG":
            who = "{}({})".format(self.name, self.role) if self.name else "{}:{}".format(*self.address)
            room_tag = "房間 {} | ".format(message.get("room")) if message.get("room") else ""
            payload = message.get("payload") or {}
            summary = ""
            if msg_type == "CHAT":
                summary = " | {}: {}".format(payload.get("name", ""), payload.get("text", ""))
            elif msg_type == "MANUAL":
                summary = " | {} {}".format(payload.get("kind", ""), payload.get("title") or payload.get("question") or "")
            elif msg_type in ("ACTION_RESULT", "ACTION_LOG"):
                summary = " | ok={} {}".format(payload.get("ok"), payload.get("message", ""))
            elif msg_type == "GAME_OVER":
                summary = " | {} ({})".format(payload.get("result", ""), payload.get("reason", ""))
            elif msg_type == "ERROR":
                summary = " | {} {}".format(payload.get("code", ""), payload.get("message", ""))
            logging.getLogger("defuse").info("[送] %s-> %s | %s%s", room_tag, who, msg_type, summary)
        try:
            with self.send_lock:
                send_message(self.sock, message)
        except OSError:
            self.alive = False


def check_name(name):
    if not isinstance(name, str) or not name.strip():
        raise error("BAD_NAME", "暱稱不可空白")
    name = name.strip()
    if len(name) > NAME_LIMIT:
        raise error("BAD_NAME", "暱稱最多 {} 個字".format(NAME_LIMIT))
    return name


def check_role(role):
    if role not in ROLE_LIMITS:
        raise error("BAD_ROLE", "角色必須是 defuser、expert 或 spectator")
    return role


def check_settings(payload, current=None):
    settings = dict(current or DEFAULT_SETTINGS)
    if payload.get("difficulty") is not None:
        difficulty = payload["difficulty"]
        if not isinstance(difficulty, str) or difficulty not in DIFFICULTIES:
            raise error("BAD_REQUEST", "難度必須是 low、medium 或 high")
        settings["difficulty"] = difficulty
        settings.update(DIFFICULTIES[difficulty])
    if "modules" in payload and payload["modules"] is not None:
        modules = payload["modules"]
        if not isinstance(modules, int) or isinstance(modules, bool) or not 1 <= modules <= 3:
            raise error("BAD_REQUEST", "模組數必須是 1 到 3")
        settings["modules"] = modules
    if "time" in payload and payload["time"] is not None:
        seconds = payload["time"]
        if seconds not in TIME_CHOICES or isinstance(seconds, bool):
            raise error("BAD_REQUEST", "倒數時間必須是 120、180 或 300 秒")
        settings["time"] = seconds
    return settings


class Room:
    def __init__(self, server, code, settings):
        self.server = server
        self.manual = server.manual
        self.code = code
        self.settings = settings
        self.cond = threading.Condition()
        self.outbox = threading.Lock()
        self.members = []
        self.owner = None
        self.state = "LOBBY"
        self.game_id = 0
        self.bomb = None
        self.answers = []
        self.solved = []
        self.cut = []
        self.holding = {}
        self.strikes = 0
        self.rate = 1.0
        self.total = 0.0
        self.base_remaining = 0.0
        self.base_time = 0.0
        self.stats = {}
        self.last_result = None
        self.chat_log = collections.deque(maxlen=CHAT_HISTORY)
        self.chat_seq = 0
        self.closed = False

    def run(self, work):
        with self.cond:
            if self.closed:
                raise error("ROOM_NOT_FOUND", "房間已關閉")
            outgoing = work() or []
            self.outbox.acquire()
        try:
            for member, message in outgoing:
                member.send(message)
        finally:
            self.outbox.release()

    def msg(self, msg_type, payload):
        return make_message(msg_type, self.code, payload)

    def by_role(self, *roles):
        return [member for member in self.members if member.role in roles]

    def to_all(self, message):
        return [(member, message) for member in self.members]

    def to(self, members, message):
        return [(member, message) for member in members]

    def lobby_payload(self):
        return {
            "code": self.code,
            "state": self.state,
            "owner": self.owner.name if self.owner else None,
            "settings": dict(self.settings),
            "members": [{"name": member.name, "role": member.role} for member in self.members],
            "limits": dict(ROLE_LIMITS),
        }

    def remaining(self, now=None):
        if self.state != "ARMED":
            return max(0.0, self.base_remaining)
        now = time.monotonic() if now is None else now
        return max(0.0, self.base_remaining - (now - self.base_time) * self.rate)

    def state_payload(self):
        return {
            "state": self.state,
            "remaining_ms": int(self.remaining() * 1000),
            "total_ms": int(self.total * 1000),
            "rate": self.rate,
            "strikes": self.strikes,
            "strike_limit": STRIKE_LIMIT,
            "solved": list(self.solved),
            "cut": [list(items) for items in self.cut],
        }

    def summary(self):
        with self.cond:
            counts = {role: len(self.by_role(role)) for role in ROLE_LIMITS}
            return {"code": self.code, "state": self.state, "counts": counts, "limits": dict(ROLE_LIMITS)}

    def require_member(self, member):
        if member not in self.members:
            raise error("BAD_REQUEST", "你已經不在這個房間")

    def require_lobby(self, what):
        if self.state != "LOBBY":
            raise error("INVALID_STATE", "只有在大廳才能{}".format(what))

    def kick(self, member, name):
        def work():
            self.require_owner(member)
            self.require_lobby("移除成員")
            target = next((other for other in self.members if other.name == name), None)
            if target is None:
                raise error("BAD_REQUEST", "找不到成員 {}".format(name))
            if target is member:
                raise error("BAD_REQUEST", "不能移除自己")
            self.members.remove(target)
            target.room = None
            out = [(target, self.msg("KICKED", {"message": "你已被房主移出房間 {}".format(self.code)}))]
            return out + self.to_all(self.msg("LOBBY", self.lobby_payload()))
        self.run(work)

    def post_chat(self, member, text):
        self.chat_seq += 1
        payload = {"seq": self.chat_seq, "ts": int(time.time() * 1000), "name": member.name,
                   "role": member.role, "text": text}
        self.chat_log.append(payload)
        return self.to_all(self.msg("CHAT", payload))

    def chat(self, member, text):
        text = text.strip()
        if not text:
            raise error("BAD_REQUEST", "訊息不可空白")
        if len(text) > CHAT_MAX_LENGTH:
            raise error("BAD_REQUEST", "訊息最多 {} 個字".format(CHAT_MAX_LENGTH))

        def work():
            self.require_member(member)
            if self.state == "ARMED" and member.role == "spectator":
                raise error("FORBIDDEN_ROLE", "遊戲進行中觀眾只能看聊天，避免洩漏炸彈內容")
            now = time.monotonic()
            while member.chat_times and now - member.chat_times[0] >= CHAT_WINDOW:
                member.chat_times.popleft()
            if len(member.chat_times) >= CHAT_LIMIT:
                raise error("RATE_LIMITED", "訊息傳太快了，請等一下再傳")
            member.chat_times.append(now)
            return self.post_chat(member, text)
        self.run(work)

    def check_capacity(self, role, exclude=None):
        taken = sum(1 for member in self.members if member.role == role and member is not exclude)
        if taken >= ROLE_LIMITS[role]:
            raise error("ROLE_TAKEN", "{}已滿（最多 {} 人）".format(ROLE_NAMES[role], ROLE_LIMITS[role]))

    def add(self, member, name, role):
        def work():
            if any(other.name == name for other in self.members):
                raise error("NAME_TAKEN", "暱稱「{}」已經有人用了".format(name))
            self.check_capacity(role)
            if role == "defuser" and self.state == "ARMED":
                raise error("INVALID_STATE", "遊戲進行中不能加入拆彈手")
            member.name = name
            member.role = role
            member.room = self
            self.members.append(member)
            if self.owner is None:
                self.owner = member
            out = [(member, self.msg("JOIN_OK", {"name": name, "role": role, "code": self.code, "owner": self.owner.name}))]
            out += [(member, self.msg("CHAT", item)) for item in self.chat_log]
            out += self.to_all(self.msg("LOBBY", self.lobby_payload()))
            if self.state == "ARMED":
                if role == "spectator":
                    out.append((member, self.msg("BOMB", bomb_module.public_view(self.bomb))))
                    for index, started in self.holding.items():
                        out.append((member, self.msg("BUTTON_HELD", {"module": index, "strip": self.bomb["modules"][index]["strip"]})))
                out.append((member, self.msg("STATE", self.state_payload())))
            elif self.state == "OVER" and self.last_result is not None:
                # 結算期間加入的人也要看到結果,否則畫面不知道該停在哪裡
                if role != "expert":
                    out.append((member, self.msg("BOMB", bomb_module.public_view(self.bomb))))
                out.append((member, self.msg("STATE", self.state_payload())))
                out.append((member, self.msg("GAME_OVER", self.last_result)))
            return out
        self.run(work)

    def set_role(self, member, role):
        def work():
            self.require_member(member)
            if self.state == "ARMED":
                raise error("INVALID_STATE", "遊戲進行中不能換角色")
            if member.role != role:
                self.check_capacity(role, exclude=member)
                member.role = role
            return [(member, self.msg("ROLE_OK", {"role": role}))] + self.to_all(self.msg("LOBBY", self.lobby_payload()))
        self.run(work)

    def change_settings(self, member, payload):
        def work():
            self.require_owner(member)
            if self.state == "ARMED":
                raise error("INVALID_STATE", "遊戲進行中不能改設定")
            self.settings = check_settings(payload, self.settings)
            return self.to_all(self.msg("LOBBY", self.lobby_payload()))
        self.run(work)

    def require_owner(self, member):
        if member is not self.owner:
            raise error("NOT_OWNER", "只有房主可以這麼做")

    def start(self, member):
        def work():
            self.require_owner(member)
            if self.state != "LOBBY":
                raise error("INVALID_STATE", "只有在大廳才能開始")
            if not self.by_role("defuser"):
                raise error("NEED_DEFUSER", "需要 1 位拆彈手")
            if not self.by_role("expert"):
                raise error("NEED_EXPERT", "至少需要 1 位專家")
            self.bomb = bomb_module.generate(self.manual, self.settings["modules"], self.server.rng)
            self.answers = [self.manual.solve(self.bomb, module) for module in self.bomb["modules"]]
            count = len(self.bomb["modules"])
            self.solved = [False] * count
            self.cut = [[] for _ in range(count)]
            self.holding = {}
            self.strikes = 0
            self.rate = 1.0
            self.total = float(self.settings["time"])
            self.base_remaining = self.total
            self.base_time = time.monotonic()
            self.stats = {"queries": 0, "clarify": 0, "not_found": 0, "query_ms": []}
            self.state = "ARMED"
            self.game_id += 1
            threading.Thread(target=self.timer, args=(self.game_id,), daemon=True).start()
            public = bomb_module.public_view(self.bomb)
            out = self.to_all(self.msg("LOBBY", self.lobby_payload()))
            out += self.to(self.by_role("defuser", "spectator"), self.msg("BOMB", public))
            out += self.to_all(self.msg("STATE", self.state_payload()))
            return out
        self.run(work)

    def reset(self, member):
        def work():
            self.require_owner(member)
            if self.state != "OVER":
                raise error("INVALID_STATE", "遊戲結束後才能再玩一局")
            self.state = "LOBBY"
            self.bomb = None
            self.last_result = None
            self.holding = {}
            return self.to_all(self.msg("LOBBY", self.lobby_payload()))
        self.run(work)

    def timer(self, game_id):
        def work():
            if self.state != "ARMED" or self.game_id != game_id:
                return None
            return self.finish("exploded", "時間到")
        with self.cond:
            while self.state == "ARMED" and self.game_id == game_id:
                left = self.remaining()
                if left <= 0:
                    break
                self.cond.wait(min(left / self.rate, 1.0))
        try:
            self.run(work)
        except ProtocolError:
            pass

    def finish(self, result, reason):
        self.base_remaining = self.remaining()
        self.state = "OVER"
        self.holding = {}
        self.cond.notify_all()
        query_ms = self.stats.get("query_ms", [])
        payload = {
            "result": result,
            "reason": reason,
            "remaining_ms": int(self.base_remaining * 1000),
            "strikes": self.strikes,
            "queries": self.stats.get("queries", 0),
            "clarify": self.stats.get("clarify", 0),
            "not_found": self.stats.get("not_found", 0),
            "avg_query_ms": round(sum(query_ms) / len(query_ms), 3) if query_ms else 0,
            "max_query_ms": round(max(query_ms), 3) if query_ms else 0,
            "answers": [self.manual.answer_text(self.bomb, module) for module in self.bomb["modules"]] if self.bomb else [],
        }
        self.last_result = payload
        return self.to_all(self.msg("STATE", self.state_payload())) + self.to_all(self.msg("GAME_OVER", payload))

    def strike(self, now):
        self.base_remaining = self.remaining(now)
        self.base_time = now
        self.rate *= SPEEDUP
        self.strikes += 1
        self.cond.notify_all()

    def query(self, member, text, context):
        if member.role != "expert":
            raise error("FORBIDDEN_ROLE", "只有專家可以查手冊")
        now = time.monotonic()
        with self.cond:
            while member.query_times and now - member.query_times[0] >= 1.0:
                member.query_times.popleft()
            if len(member.query_times) >= QUERY_LIMIT:
                raise error("RATE_LIMITED", "查詢太快了，每秒最多 {} 次".format(QUERY_LIMIT))
            member.query_times.append(now)
        started = time.perf_counter()
        result = self.server.lookup(text, context)
        elapsed = (time.perf_counter() - started) * 1000
        result["elapsed_ms"] = round(elapsed, 3)

        def work():
            if self.state == "ARMED":
                self.stats["queries"] += 1
                self.stats["query_ms"].append(elapsed)
                if result["kind"] == "clarify":
                    self.stats["clarify"] += 1
                if result["kind"] == "not_found":
                    self.stats["not_found"] += 1
            log = {"name": member.name, "query": text, "kind": result["kind"], "title": result.get("title") or result.get("question") or result.get("message", "")}
            return [(member, self.msg("MANUAL", result))] + self.to(self.by_role("spectator"), self.msg("QUERY_LOG", log))
        self.run(work)

    def action(self, member, payload):
        now = time.monotonic()

        def work():
            if member.role != "defuser":
                raise error("FORBIDDEN_ROLE", "只有拆彈手可以操作炸彈")
            if self.state != "ARMED":
                raise error("INVALID_STATE", "目前沒有進行中的炸彈")
            index = payload.get("module")
            if not isinstance(index, int) or isinstance(index, bool) or not 0 <= index < len(self.bomb["modules"]):
                raise error("BAD_REQUEST", "模組編號不正確")
            if self.solved[index]:
                raise error("ALREADY_SOLVED", "這個模組已經解除了")
            module = self.bomb["modules"][index]
            op = payload.get("op")
            answer = self.answers[index]
            name = MODULE_NAMES[module["type"]]
            if module["type"] == "wires" and op == "cut":
                wire = payload.get("wire")
                if not isinstance(wire, int) or isinstance(wire, bool) or not 1 <= wire <= len(module["colors"]):
                    raise error("BAD_REQUEST", "線的編號不正確")
                if wire in self.cut[index]:
                    raise error("ALREADY_CUT", "這條線已經剪過了")
                self.cut[index].append(wire)
                ok = wire == answer["wire"]
                detail = "剪第 {} 條（{}線）".format(wire, module["colors"][wire - 1])
                return self.resolve(member, index, ok, name, detail, now)
            if module["type"] == "button" and op == "press":
                if index in self.holding:
                    raise error("INVALID_STATE", "按鈕已經按住了")
                self.holding[index] = now
                held = self.msg("BUTTON_HELD", {"module": index, "strip": module["strip"]})
                return self.to(self.by_role("defuser", "spectator"), held)
            if module["type"] == "button" and op == "release":
                if index not in self.holding:
                    raise error("INVALID_STATE", "按鈕沒有被按住")
                duration = now - self.holding.pop(index)
                ok, detail = self.judge_button(answer, duration, now)
                out = self.to(self.by_role("defuser", "spectator"), self.msg("BUTTON_RELEASED", {"module": index}))
                return out + self.resolve(member, index, ok, name, detail, now)
            if module["type"] == "portlock" and op == "submit":
                code = payload.get("code")
                if not isinstance(code, str) or len(code) != 4 or not code.isdigit() or not code.isascii():
                    raise error("BAD_REQUEST", "密碼必須是 4 位數字")
                ok = code == answer["code"]
                return self.resolve(member, index, ok, name, "輸入密碼 {}".format(code), now)
            raise error("BAD_REQUEST", "這個模組不支援操作 {}".format(op))
        self.run(work)

    def judge_button(self, answer, duration, now):
        tap = duration < self.manual.button["tap_seconds"]
        if answer["press"] == "tap":
            if tap:
                return True, "按一下就放開"
            return False, "按住了 {:.1f} 秒，應該按一下就放開".format(duration)
        if tap:
            return False, "按一下就放開，應該要按住"
        tolerance = self.manual.button["tolerance"] * self.rate
        shown = [display_time(self.remaining(now) + delta) for delta in (-tolerance, 0.0, tolerance)]
        ok = any(answer["digit"] in text for text in shown)
        return ok, "按住後在倒數 {} 時放開".format(shown[1])

    def resolve(self, member, index, ok, name, detail, now):
        if ok:
            self.solved[index] = True
            message = "{}：{}，正確，模組解除".format(name, detail)
        else:
            self.strike(now)
            message = "{}：{}，錯誤！失誤 {} 次".format(name, detail, self.strikes)
        out = [(member, self.msg("ACTION_RESULT", {"module": index, "ok": ok, "message": message, "strikes": self.strikes}))]
        out += self.to(self.by_role("expert", "spectator"), self.msg("ACTION_LOG", {"ok": ok, "message": message}))
        if all(self.solved):
            return out + self.finish("defused", "全部模組解除")
        if self.strikes >= STRIKE_LIMIT:
            return out + self.finish("exploded", "失誤 {} 次".format(STRIKE_LIMIT))
        return out + self.to_all(self.msg("STATE", self.state_payload()))

    def remove(self, member):
        def work():
            if member not in self.members:
                return None
            self.members.remove(member)
            member.room = None
            out = []
            if not self.members:
                self.closed = True
                self.state = "OVER" if self.state == "ARMED" else self.state
                self.cond.notify_all()
                return None
            if self.owner is member:
                self.owner = self.members[0]
            if member.role == "defuser" and self.state == "ARMED":
                out += self.finish("aborted", "拆彈手 {} 離線".format(member.name))
            out += self.to_all(self.msg("LOBBY", self.lobby_payload()))
            return out
        try:
            self.run(work)
        except ProtocolError:
            pass
        with self.cond:
            empty = self.closed
        if empty:
            self.server.close_room(self)
