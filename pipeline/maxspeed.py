"""The speed limit of a road from its OSM tags: which class of the legend it is in,
how OSM gives it, and whether it differs at times. A road whose directions of
travel have different limits becomes two objects, one per direction.

German tagging, as the OSM wiki describes it (Key:maxspeed, DE:Key:maxspeed,
Key:maxspeed:type, Key:zone:maxspeed, Key:zone:traffic):

    maxspeed=30                        km/h, unless a unit follows (mph, knots)
    maxspeed=walk | none | signals     Schrittgeschwindigkeit, no limit, variable signs
    maxspeed=DE:urban | DE:rural | …   the implicit limit (older style, still common)
    maxspeed:type, source:maxspeed     how it is given: sign, DE:urban (50), DE:rural
                                       (100), DE:zone30, DE:living_street, DE:motorway
    zone:maxspeed=DE:30                in a Tempo-30-Zone
    zone:traffic=DE:urban              inside a built-up area (50 unless signed otherwise)
    maxspeed:forward / :backward       for one direction of travel (also :type and source:)
    maxspeed:conditional               at times or under conditions: "30 @ (22:00-06:00)"

A road with none of these is "keine Angabe", with two exceptions that the law
fixes: a living street (verkehrsberuhigter Bereich, Schrittgeschwindigkeit) and a
Fahrradstraße (bicycle_road=yes, at most 30 km/h).

Only the tags in KEYS are read, so classify.py exports just those, and the
classification of a combination of them is cached.
"""

import re
from dataclasses import dataclass
from functools import lru_cache

from . import legend

MPH = 1.609344
KNOT = 1.852
# Schrittgeschwindigkeit, for its class.
WALK_KMH = 7.0

SPEED_KEYS = (
    "maxspeed", "maxspeed:forward", "maxspeed:backward", "maxspeed:both",
    "maxspeed:conditional", "maxspeed:forward:conditional", "maxspeed:backward:conditional",
    "maxspeed:both:conditional",
    "maxspeed:type", "maxspeed:type:forward", "maxspeed:type:backward",
    "source:maxspeed", "source:maxspeed:forward", "source:maxspeed:backward",
    "zone:maxspeed", "zone:traffic",
)
ROAD_KEYS = ("highway", "oneway", "junction", "bicycle_road")
# Everything classify.py needs from a way; the name only for the popup.
KEYS = ROAD_KEYS + SPEED_KEYS + ("name",)
CLASSIFY_KEYS = ROAD_KEYS + SPEED_KEYS

ONEWAY_FORWARD = {"yes", "true", "1"}
ONEWAY_BACKWARD = {"-1", "reverse"}
# Oneway without a tag (Key:oneway): motorways and roundabouts.
IMPLIED_ONEWAY_HIGHWAYS = {"motorway"}
IMPLIED_ONEWAY_JUNCTIONS = {"roundabout", "circular"}

MAX_TEXT = 200

_NUMBER = re.compile(r"^(\d+(?:[.,]\d+)?)\s*(km/h|kmh|kph|mph|knots)?$")
_ZONE = re.compile(r"^(?:de:)?zone:?(\d+)$")
_ZONE_VALUE = re.compile(r"^de:(\d+)$")


@dataclass(frozen=True)
class Limit:
    """One direction's limit.

    cls    class id of the legend ('30', 'none', 'var', 'unk', …)
    value  as the popup shows it: '30' (km/h, rounded), 'walk', 'none', 'signals',
           '' where nothing is given, the raw text where it cannot be read
    src    how OSM gives it: 'sign', 'zone', 'urban', 'rural', 'motorway',
           'living_street', 'bicycle_road'; '' for a plain value, 'unparsed'
    cond   maxspeed:conditional as tagged ('' for none)
    cc     class of the conditional limit where it differs from cls, else ''
    """
    cls: str
    value: str = ""
    src: str = ""
    cond: str = ""
    cc: str = ""


@dataclass(frozen=True)
class Part:
    """What classify.py writes for one way: the whole way (side 's') or one
    direction of travel ('r' forward, to the right of the way's direction in
    right-hand traffic; 'l' backward). `share` counts the length in halves: 2 for
    a road both directions use, 1 for one direction of a road split in two, and for
    a oneway main road, which is mostly one carriageway of two (Richtungsfahrbahn)."""
    side: str
    category: str
    limit: Limit
    share: int


def _clip(text):
    text = " ".join(str(text).split())
    return text if len(text) <= MAX_TEXT else text[:MAX_TEXT - 1] + "…"


def parse_speed(text):
    """One value, of maxspeed or of a conditional: (kind, kmh) with kind 'kmh',
    'walk', 'none' or 'var'; (None, None) if it cannot be read."""
    t = " ".join(str(text).strip().lower().split())
    if t in ("none", "no", "unlimited"):
        return "none", None
    if t in ("walk", "de:walk", "schritt", "schrittgeschwindigkeit"):
        return "walk", None
    if t in ("signals", "variable"):
        return "var", None
    match = _NUMBER.match(t)
    if match:
        kmh = float(match.group(1).replace(",", "."))
        unit = match.group(2)
        if unit == "mph":
            kmh *= MPH
        elif unit == "knots":
            kmh *= KNOT
        if kmh > 0:
            return "kmh", kmh
    return None, None


def parse_code(text, key=None):
    """A German context code (DE:urban, DE:zone30, …): (kind, kmh, src), or None.
    'sign' gives no limit of its own: ('sign', None, 'sign')."""
    t = str(text).strip().lower()
    if t == "de:urban":
        return "kmh", 50.0, "urban"
    if t == "de:rural":
        return "kmh", 100.0, "rural"
    if t == "de:motorway":
        return "none", None, "motorway"
    if t == "de:living_street":
        return "walk", None, "living_street"
    if t == "de:bicycle_road":
        return "kmh", 30.0, "bicycle_road"
    if t in ("sign", "de:sign"):
        return "sign", None, "sign"
    match = _ZONE.match(t)
    if match:
        return "kmh", float(match.group(1)), "zone"
    # zone:maxspeed=DE:30
    if key == "zone:maxspeed":
        match = _ZONE_VALUE.match(t)
        if match:
            return "kmh", float(match.group(1)), "zone"
    return None


def _class_of(kind, kmh):
    if kind == "kmh":
        return legend.class_for_kmh(kmh)
    if kind == "walk":
        return legend.class_for_kmh(WALK_KMH)
    return kind  # 'none', 'var'


def _value_of(kind, kmh):
    if kind == "kmh":
        return str(int(round(kmh)))
    return {"walk": "walk", "none": "none", "var": "signals"}[kind]


def _type_keys(direction):
    keys = []
    if direction:
        keys += [f"maxspeed:type:{direction}", f"source:maxspeed:{direction}"]
    return keys + ["maxspeed:type", "source:maxspeed", "zone:maxspeed"]


def _type_code(tags, direction):
    """How the limit is given, from the first type tag that says so."""
    for key in _type_keys(direction):
        value = tags.get(key)
        if not value:
            continue
        # source:maxspeed=survey and the like say who saw it, not how it is given.
        for part in str(value).split(";"):
            code = parse_code(part, key)
            if code:
                return code
    return None


def _context(tags):
    """zone:traffic: inside or outside a built-up area, the weakest hint."""
    value = tags.get("zone:traffic")
    if value:
        code = parse_code(value)
        if code and code[2] in ("urban", "rural", "motorway"):
            return code
    return None


def _explicit(raw):
    """maxspeed's own value: (kind, kmh, src or None), or None if unreadable."""
    code = parse_code(raw)
    if code and code[0] != "sign":
        return code
    parts = [p for p in str(raw).split(";") if p.strip()]
    parsed = [parse_speed(p) for p in parts]
    if not parsed or any(kind is None for kind, _ in parsed):
        return None
    if len(parsed) == 1:
        return parsed[0][0], parsed[0][1], None
    # Several values (by lane, say): the lowest. Only numbers are compared.
    numbers = [kmh for kind, kmh in parsed if kind == "kmh"]
    if len(numbers) == len(parsed):
        return "kmh", min(numbers), None
    return parsed[0][0], parsed[0][1], None


def split_conditional(text):
    """'30 @ (Mo-Fr 07:00-17:00); 50 @ (wet)' -> ['30 @ (Mo-Fr 07:00-17:00)', '50 @ (wet)']:
    split at semicolons outside parentheses."""
    parts, depth, current = [], 0, []
    for ch in str(text):
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth = max(0, depth - 1)
        if ch == ";" and depth == 0:
            parts.append("".join(current))
            current = []
        else:
            current.append(ch)
    parts.append("".join(current))
    return [p.strip() for p in parts if p.strip()]


def conditional_classes(text):
    """The class of each readable value of a conditional, in order."""
    found = []
    for part in split_conditional(text):
        value = part.split("@", 1)[0]
        kind, kmh = parse_speed(value)
        if kind is None:
            code = parse_code(value)
            if code and code[0] != "sign":
                kind, kmh = code[0], code[1]
        if kind is not None:
            found.append(_class_of(kind, kmh))
    return found


def _first(tags, keys):
    for key in keys:
        value = tags.get(key)
        if value is not None and str(value).strip():
            return str(value).strip()
    return None


def resolve(tags, direction=None):
    """The limit for one direction of travel ('forward', 'backward') or, with
    None, for the road as a whole."""
    value_keys = ([f"maxspeed:{direction}"] if direction else []) + ["maxspeed", "maxspeed:both"]
    cond_keys = ([f"maxspeed:{direction}:conditional"] if direction else []) + [
        "maxspeed:conditional", "maxspeed:both:conditional"]
    raw = _first(tags, value_keys)
    typed = _type_code(tags, direction)
    context = _context(tags)

    if raw is not None:
        explicit = _explicit(raw)
        if explicit is None:
            limit = Limit("unk", _clip(raw), "unparsed")
        else:
            kind, kmh, src = explicit
            if src is None:
                if typed:
                    src = typed[2]
                elif context and context[0] == kind and (kind != "kmh" or abs(context[1] - kmh) < 1e-9):
                    src = context[2]
                else:
                    src = ""
            limit = Limit(_class_of(kind, kmh), _value_of(kind, kmh), src)
    elif typed and typed[0] != "sign":
        limit = Limit(_class_of(typed[0], typed[1]), _value_of(typed[0], typed[1]), typed[2])
    elif context:
        limit = Limit(_class_of(context[0], context[1]), _value_of(context[0], context[1]), context[2])
    elif tags.get("highway") == "living_street":
        limit = Limit(_class_of("walk", None), "walk", "living_street")
    elif str(tags.get("bicycle_road", "")).strip().lower() == "yes":
        limit = Limit(_class_of("kmh", 30.0), "30", "bicycle_road")
    else:
        limit = Limit("unk", "", typed[2] if typed else "")

    cond = _first(tags, cond_keys)
    if cond:
        differing = [c for c in conditional_classes(cond) if c != limit.cls]
        limit = Limit(limit.cls, limit.value, limit.src, _clip(cond), differing[0] if differing else "")
    return limit


def travel(tags):
    """'forward' or 'backward' for a oneway road (the direction it may be driven
    in, against the way's direction for oneway=-1), None for both."""
    oneway = str(tags.get("oneway", "")).strip().lower()
    if oneway in ONEWAY_FORWARD:
        return "forward"
    if oneway in ONEWAY_BACKWARD:
        return "backward"
    if oneway:
        return None  # no, alternating, reversible, …
    if tags.get("highway") in IMPLIED_ONEWAY_HIGHWAYS or tags.get("junction") in IMPLIED_ONEWAY_JUNCTIONS:
        return "forward"
    return None


@lru_cache(maxsize=200_000)
def _classify(items):
    tags = dict(items)
    net = legend.network_of(tags.get("highway"))
    if net is None:
        return ()
    one = travel(tags)
    if one is not None:
        limit = resolve(tags, one)
        return (Part("s", net + limit.cls, limit, 1 if net == "h" else 2),)
    forward, backward = resolve(tags, "forward"), resolve(tags, "backward")
    if forward == backward:
        return (Part("s", net + forward.cls, forward, 2),)
    return (Part("r", net + forward.cls, forward, 1), Part("l", net + backward.cls, backward, 1))


def classify_way(tags):
    """The parts of a way (none for a road not counted): see Part."""
    items = tuple((k, str(tags[k])) for k in CLASSIFY_KEYS if tags.get(k) is not None)
    return _classify(items)


SIDE_SUFFIX = {"s": "", "r": "/forward", "l": "/backward"}


def part_id(way_id, side):
    return f"way/{way_id}{SIDE_SUFFIX[side]}"
