import json
from pathlib import Path

VOWELS = set("AEIOU")
MODULE_NAMES = {"wires": "線路模組", "button": "封包按鈕", "portlock": "連接埠鎖"}
NUMBER_WORDS = {1: "一", 2: "二", 3: "三", 4: "四", 5: "五"}


class Manual:
    def __init__(self, data):
        self.data = data
        self.title = data["title"]
        self.colors = list(data["colors"])
        self.indicators = list(data["indicators"])
        self.ports = dict(data["ports"])
        self.synonyms = {key: list(words) for key, words in data["synonyms"].items()}
        self.wires = data["wires"]
        self.wire_counts = sorted(int(n) for n in self.wires["pages"])
        self.button = data["button"]
        self.portlock = data["portlock"]

    @classmethod
    def load(cls, path):
        with open(Path(path), encoding="utf-8") as handle:
            return cls(json.load(handle))

    def wire_rules(self, count):
        return self.wires["pages"][str(count)]

    def wire_page(self, count):
        lines = []
        for number, rule in enumerate(self.wire_rules(count), 1):
            lines.append("{}. {} → {}".format(number, conditions_text(rule["if"]), cut_text(rule["then"])))
        return {
            "kind": "page",
            "page_id": "wires-{}".format(count),
            "title": "{}・{}條線".format(self.wires["title"], NUMBER_WORDS[count]),
            "intro": self.wires["intro"],
            "lines": lines,
        }

    def button_page(self):
        lines = ["第一部分：按一下還是按住"]
        for number, rule in enumerate(self.button["rules"], 1):
            action = "按一下就放開" if rule["then"]["press"] == "tap" else "按住不放，看第二部分"
            lines.append("{}. {} → {}".format(number, conditions_text(rule["if"]), action))
        lines.append("第二部分：按住後，按鈕旁會亮起燈條，依燈條顏色決定放開時機")
        for entry in self.button["hold"]:
            if entry["strip"] is None:
                lines.append("其他顏色 → 倒數的任一位數出現 {} 時放開".format(entry["digit"]))
            else:
                lines.append("{}色燈條 → 倒數的任一位數出現 {} 時放開".format(entry["strip"], entry["digit"]))
        return {
            "kind": "page",
            "page_id": "button",
            "title": self.button["title"],
            "intro": self.button["intro"],
            "lines": lines,
        }

    def portlock_page(self, highlight=None):
        lines = []
        for number, rule in enumerate(self.portlock["rules"], 1):
            lines.append("{}. {} → 密碼 = {}".format(number, conditions_text(rule["if"]), code_text(rule["then"]["code"])))
        page = {
            "kind": "page",
            "page_id": "portlock",
            "title": self.portlock["title"],
            "intro": self.portlock["intro"],
            "lines": lines,
            "table": [{"protocol": name, "port": port} for name, port in self.ports.items()],
        }
        if highlight:
            page["highlight"] = highlight
            page["title"] = "{}・{} = {}".format(self.portlock["title"], highlight, self.ports[highlight])
        return page

    def index_page(self):
        entries = [{"label": "{}（{} 到 {} 條線）".format(self.wires["title"], self.wire_counts[0], self.wire_counts[-1]), "query": "剪線"}]
        for count in self.wire_counts:
            entries.append({"label": "{}・{}條線".format(self.wires["title"], NUMBER_WORDS[count]), "query": "{}條線".format(NUMBER_WORDS[count])})
        entries.append({"label": self.button["title"], "query": "按鈕"})
        entries.append({"label": "{}與埠號對照表".format(self.portlock["title"]), "query": "連接埠鎖"})
        return {"kind": "index", "title": self.title, "lines": list(self.data["general"]), "entries": entries}

    def solve(self, bomb, module):
        kind = module["type"]
        if kind == "wires":
            index, then = first_match(self.wire_rules(len(module["colors"])), bomb, module)
            return {"rule": index, "wire": resolve_cut(then, module["colors"])}
        if kind == "button":
            index, then = first_match(self.button["rules"], bomb, module)
            answer = {"rule": index, "press": then["press"]}
            if then["press"] == "hold":
                answer["digit"] = self.hold_digit(module["strip"])
            return answer
        if kind == "portlock":
            index, then = first_match(self.portlock["rules"], bomb, module)
            port = self.ports[module["protocol"]]
            return {"rule": index, "code": compute_code(then["code"], port, bomb)}
        raise ValueError("unknown module {}".format(kind))

    def hold_digit(self, strip):
        for entry in self.button["hold"]:
            if entry["strip"] is None or entry["strip"] == strip:
                return entry["digit"]
        raise ValueError("no hold rule")

    def answer_text(self, bomb, module):
        answer = self.solve(bomb, module)
        name = MODULE_NAMES[module["type"]]
        if module["type"] == "wires":
            return "{}：剪第 {} 條（{}線）".format(name, answer["wire"], module["colors"][answer["wire"] - 1])
        if module["type"] == "button":
            if answer["press"] == "tap":
                return "{}：按一下就放開".format(name)
            return "{}：按住，{}色燈條，倒數出現 {} 時放開".format(name, module["strip"], answer["digit"])
        return "{}：{} = {}，密碼 {}".format(name, module["protocol"], self.ports[module["protocol"]], answer["code"])


def first_match(rules, bomb, module):
    for index, rule in enumerate(rules):
        if all(condition_holds(condition, bomb, module) for condition in rule["if"]):
            return index, rule["then"]
    raise ValueError("no rule matched")


def condition_holds(condition, bomb, module):
    if "count" in condition:
        count = module["colors"].count(condition["count"])
        if condition["op"] == "==":
            return count == condition["n"]
        if condition["op"] == ">":
            return count > condition["n"]
        raise ValueError(condition)
    if "last" in condition:
        return module["colors"][-1] == condition["last"]
    if "serial" in condition:
        odd = int(bomb["serial"][-1]) % 2 == 1
        return odd if condition["serial"] == "odd" else not odd
    if "lit" in condition:
        return any(item["label"] == condition["lit"] and item["lit"] for item in bomb["indicators"])
    if "batteries" in condition:
        if condition["batteries"] == ">=":
            return bomb["batteries"] >= condition["n"]
        raise ValueError(condition)
    if "label" in condition:
        return module["label"] == condition["label"]
    if "color" in condition:
        return module["color"] == condition["color"]
    if "vowel" in condition:
        return any(char in VOWELS for char in bomb["serial"]) == condition["vowel"]
    raise ValueError(condition)


def condition_text(condition):
    if "count" in condition:
        if condition["op"] == "==" and condition["n"] == 0:
            return "沒有{}線".format(condition["count"])
        if condition["op"] == "==":
            return "剛好 {} 條{}線".format(condition["n"], condition["count"])
        return "{}線超過 {} 條".format(condition["count"], condition["n"])
    if "last" in condition:
        return "最後一條是{}線".format(condition["last"])
    if "serial" in condition:
        return "序號末碼是{}".format("奇數" if condition["serial"] == "odd" else "偶數")
    if "lit" in condition:
        return "{} 指示燈亮著".format(condition["lit"])
    if "batteries" in condition:
        return "電池至少 {} 顆".format(condition["n"])
    if "label" in condition:
        return "標籤是「{}」".format(condition["label"])
    if "color" in condition:
        return "按鈕是{}色".format(condition["color"])
    if "vowel" in condition:
        return "序號含有母音（A、E、I、O、U）"
    raise ValueError(condition)


def conditions_text(conditions):
    if not conditions:
        return "以上都不符合"
    return "，而且".join(condition_text(condition) for condition in conditions)


def cut_text(then):
    if then["cut"] == "nth":
        return "剪第 {} 條".format(then["n"])
    if then["cut"] == "last":
        return "剪最後一條"
    if then["cut"] == "last_of":
        return "剪最後一條{}線".format(then["color"])
    raise ValueError(then)


def resolve_cut(then, colors):
    if then["cut"] == "nth":
        return then["n"]
    if then["cut"] == "last":
        return len(colors)
    if then["cut"] == "last_of":
        return max(index for index, color in enumerate(colors, 1) if color == then["color"])
    raise ValueError(then)


def code_text(kind):
    if kind == "add_batteries":
        return "埠號 + 電池數 × 100"
    if kind == "double":
        return "埠號 × 2"
    if kind == "reverse":
        return "埠號的數字倒過來寫"
    raise ValueError(kind)


def compute_code(kind, port, bomb):
    if kind == "add_batteries":
        value = str(port + bomb["batteries"] * 100)
    elif kind == "double":
        value = str(port * 2)
    elif kind == "reverse":
        value = str(port)[::-1]
    else:
        raise ValueError(kind)
    return value.zfill(4)[-4:]


def display_time(seconds):
    whole = max(0, int(seconds))
    return "{}:{:02d}".format(whole // 60, whole % 60)
