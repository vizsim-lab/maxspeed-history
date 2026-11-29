"""The speed classes and road networks the map draws and counts.

site/legend.json is the single source of truth, read here and by the page: which
classes there are, their order, colours and upper bounds, and which highway values
make up each network. A category is a network id followed by a class id (`h30`,
`n50`, `nunk`): one legend row of the page is a class, and each class is counted per
network, so the page can show main roads, side roads or both.

Statistics count by category. So does a category run (versions.py: cf, ct, pc, nc):
a road that changes network keeps its speed but starts a new run, which areas.py
does not count as a change of speed.
"""

import json
from functools import lru_cache
from pathlib import Path

LEGEND_PATH = Path(__file__).resolve().parent.parent / "site" / "legend.json"


@lru_cache(maxsize=None)
def load(path=LEGEND_PATH):
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    classes = data["classes"]
    ids = [c["id"] for c in classes]
    if len(set(ids)) != len(ids):
        raise ValueError(f"{path}: class ids are not unique")
    bounded = [c for c in classes if "max" in c]
    limits = [c["max"] for c in bounded if c["max"] is not None]
    if limits != sorted(limits) or len(set(limits)) != len(limits):
        raise ValueError(f"{path}: class bounds must rise")
    for special in ("none", "var", "unk"):
        if special not in ids:
            raise ValueError(f"{path}: class {special!r} missing")
    highways = [h for n in data["networks"] for h in n["highways"]]
    if len(set(highways)) != len(highways):
        raise ValueError(f"{path}: a highway value is in two networks")
    return data


def classes():
    return load()["classes"]


def networks():
    return load()["networks"]


def class_ids():
    return [c["id"] for c in classes()]


def network_ids():
    return [n["id"] for n in networks()]


def highways():
    """Every highway value counted, in the order of the networks."""
    return [h for n in networks() for h in n["highways"]]


@lru_cache(maxsize=None)
def _network_of():
    return {h: n["id"] for n in networks() for h in n["highways"]}


def network_of(highway):
    """'h', 'n', ... for a highway value, None for a road not counted."""
    return _network_of().get(highway)


def class_for_kmh(kmh):
    """The class of a numeric limit: the first whose upper bound it does not exceed."""
    for c in classes():
        if "max" not in c:
            continue
        if c["max"] is None or kmh <= c["max"] + 1e-9:
            return c["id"]
    raise ValueError(f"no class for {kmh} km/h")


def categories():
    """Every category, network by network, each in class order."""
    return [f"{n}{c}" for n in network_ids() for c in class_ids()]


def split(category):
    """'h30' -> ('h', '30')."""
    for n in network_ids():
        if category.startswith(n) and category[len(n):] in class_ids():
            return n, category[len(n):]
    raise ValueError(f"unknown category {category!r}")


def class_of(category):
    return split(category)[1]


def legend_groups():
    """One group per category, the unit the statistics count by, in the order of
    categories(): [{id, categories: [id], color, net, cls}]."""
    color = {c["id"]: c["color"] for c in classes()}
    groups = []
    for category in categories():
        net, cls = split(category)
        groups.append({"id": category, "categories": [category], "color": color[cls], "net": net, "cls": cls})
    return groups


def drawn_categories():
    return set(categories())
