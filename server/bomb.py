import random
import string

MODULE_TYPES = ("wires", "button", "portlock")
CONSONANTS = "".join(char for char in string.ascii_uppercase if char not in "AEIOU")


def make_serial(rng):
    letters = "".join(rng.choice(string.ascii_uppercase) for _ in range(3))
    return "{}{}{}{}".format(letters, rng.randint(0, 9), rng.choice(CONSONANTS + "AEIOU"), rng.randint(0, 9))


def make_module(manual, kind, rng):
    if kind == "wires":
        count = rng.choice(manual.wire_counts)
        return {"type": "wires", "colors": [rng.choice(manual.colors) for _ in range(count)]}
    if kind == "button":
        return {
            "type": "button",
            "color": rng.choice(manual.button["colors"]),
            "label": rng.choice(manual.button["labels"]),
            "strip": rng.choice(manual.button["strips"]),
        }
    if kind == "portlock":
        return {"type": "portlock", "protocol": rng.choice(list(manual.ports))}
    raise ValueError(kind)


def generate(manual, module_count, rng=None):
    rng = rng or random.Random()
    labels = rng.sample(manual.indicators, rng.randint(2, len(manual.indicators)))
    labels.sort(key=manual.indicators.index)
    kinds = rng.sample(MODULE_TYPES, module_count)
    return {
        "serial": make_serial(rng),
        "batteries": rng.randint(0, 3),
        "indicators": [{"label": label, "lit": rng.random() < 0.5} for label in labels],
        "modules": [make_module(manual, kind, rng) for kind in kinds],
    }


def public_view(bomb):
    modules = []
    for module in bomb["modules"]:
        modules.append({key: value for key, value in module.items() if key != "strip"})
    return {
        "serial": bomb["serial"],
        "batteries": bomb["batteries"],
        "indicators": [dict(item) for item in bomb["indicators"]],
        "modules": modules,
    }
