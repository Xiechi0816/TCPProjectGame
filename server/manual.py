import re
import unicodedata

CHINESE_DIGITS = {"零": "0", "一": "1", "二": "2", "兩": "2", "三": "3", "四": "4", "五": "5", "六": "6", "七": "7", "八": "8", "九": "9"}
TOPICS = ("wires", "button", "portlock")
MAX_QUERY_LENGTH = 100


def normalize(text):
    text = unicodedata.normalize("NFKC", text or "").upper().strip()
    return "".join(CHINESE_DIGITS.get(char, char) for char in text)


def find_protocol(manual, text):
    for name in sorted(manual.ports, key=len, reverse=True):
        if re.search(r"(?<![A-Z0-9]){}(?![A-Z0-9])".format(re.escape(name)), text):
            return name
    return None


def find_topic(manual, text):
    best = None
    for topic in TOPICS:
        for word in manual.synonyms[topic]:
            word = normalize(word)
            position = text.find(word)
            if position < 0:
                continue
            score = (len(word), -position)
            if best is None or score > best[0]:
                best = (score, topic)
    return best[1] if best else None


def suggestions(manual):
    return [
        {"label": "目錄", "query": "目錄"},
        {"label": manual.wires["title"], "query": "剪線"},
        {"label": manual.button["title"], "query": "按鈕"},
        {"label": manual.portlock["title"], "query": "連接埠鎖"},
    ]


def query(manual, text, context=None):
    raw = (text or "")[:MAX_QUERY_LENGTH]
    norm = normalize(raw)
    if context not in TOPICS:
        context = None
    if not norm:
        return {"kind": "not_found", "message": "請輸入想查的內容，例如「剪線」「SSH」「按鈕」。", "suggestions": suggestions(manual)}
    index_words = [normalize(word) for word in manual.synonyms["index"]]
    if any(word == norm or norm.startswith(word) and len(norm) <= len(word) + 2 for word in index_words):
        return manual.index_page()
    protocol = find_protocol(manual, norm)
    if protocol:
        return manual.portlock_page(protocol)
    topic = find_topic(manual, norm) or context
    numbers = [int(match) for match in re.findall(r"\d+", norm)]
    if topic is None:
        if numbers and context is None and any(n in manual.wire_counts for n in numbers):
            return {
                "kind": "clarify",
                "question": "你查的數字 {} 是線的條數嗎？".format(numbers[0]),
                "choices": [str(n) for n in manual.wire_counts],
                "context": "wires",
            }
        return {
            "kind": "not_found",
            "message": "手冊裡找不到「{}」。你是想查下面哪一項？".format(raw.strip()),
            "suggestions": suggestions(manual),
        }
    if topic == "wires":
        counts = [n for n in numbers if n in manual.wire_counts]
        if counts:
            return manual.wire_page(counts[0])
        if numbers:
            return {
                "kind": "clarify",
                "question": "線路模組只有 {} 到 {} 條線，實際有幾條？".format(manual.wire_counts[0], manual.wire_counts[-1]),
                "choices": [str(n) for n in manual.wire_counts],
                "context": "wires",
            }
        return {
            "kind": "clarify",
            "question": "有幾條線？",
            "choices": [str(n) for n in manual.wire_counts],
            "context": "wires",
        }
    if topic == "button":
        return manual.button_page()
    return manual.portlock_page()
