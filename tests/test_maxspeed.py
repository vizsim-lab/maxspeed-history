"""The speed limit of a road from its tags (pipeline/maxspeed.py)."""

import pytest

from pipeline import legend
from pipeline.maxspeed import Limit, classify_way, conditional_classes, parse_speed, part_id, resolve, travel


def one(tags):
    parts = classify_way(tags)
    assert len(parts) == 1, parts
    return parts[0]


@pytest.mark.parametrize("raw, expected", [
    ("30", ("kmh", 30.0)),
    ("30 km/h", ("kmh", 30.0)),
    ("30km/h", ("kmh", 30.0)),
    ("7,5", ("kmh", 7.5)),
    ("20 mph", ("kmh", pytest.approx(32.19, abs=0.01))),
    ("none", ("none", None)),
    ("walk", ("walk", None)),
    ("signals", ("var", None)),
    ("fifty", (None, None)),
    ("0", (None, None)),
])
def test_parse_speed(raw, expected):
    assert parse_speed(raw) == expected


@pytest.mark.parametrize("tags, cls, value, src", [
    ({"maxspeed": "30"}, "30", "30", ""),
    ({"maxspeed": "30", "maxspeed:type": "sign"}, "30", "30", "sign"),
    ({"maxspeed": "30", "source:maxspeed": "DE:zone30"}, "30", "30", "zone"),
    ({"maxspeed": "30", "source:maxspeed": "DE:zone:30"}, "30", "30", "zone"),
    ({"maxspeed": "30", "zone:maxspeed": "DE:30"}, "30", "30", "zone"),
    ({"maxspeed": "20", "maxspeed:type": "DE:zone20"}, "20", "20", "zone"),
    ({"maxspeed": "50", "source:maxspeed": "DE:urban"}, "50", "50", "urban"),
    ({"maxspeed": "100", "maxspeed:type": "DE:rural"}, "100", "100", "rural"),
    # the implicit limit as the value (older style)
    ({"maxspeed": "DE:urban"}, "50", "50", "urban"),
    ({"maxspeed": "DE:zone30"}, "30", "30", "zone"),
    ({"maxspeed": "DE:living_street"}, "10", "walk", "living_street"),
    # only the type: the limit it implies
    ({"source:maxspeed": "DE:urban"}, "50", "50", "urban"),
    ({"maxspeed:type": "DE:rural"}, "100", "100", "rural"),
    ({"zone:maxspeed": "DE:30"}, "30", "30", "zone"),
    ({"source:maxspeed": "DE:motorway"}, "none", "none", "motorway"),
    # inside a built-up area: 50 unless signed otherwise
    ({"zone:traffic": "DE:urban"}, "50", "50", "urban"),
    ({"maxspeed": "50", "zone:traffic": "DE:urban"}, "50", "50", "urban"),
    ({"maxspeed": "30", "zone:traffic": "DE:urban"}, "30", "30", ""),
    # who saw it is not how it is given
    ({"maxspeed": "30", "source:maxspeed": "survey"}, "30", "30", ""),
    ({"maxspeed": "30", "source:maxspeed": "survey;DE:zone30"}, "30", "30", "zone"),
    ({"maxspeed": "none"}, "none", "none", ""),
    ({"maxspeed": "walk"}, "10", "walk", ""),
    ({"maxspeed": "signals"}, "var", "signals", ""),
    ({"maxspeed": "5"}, "10", "5", ""),
    ({"maxspeed": "15"}, "20", "15", ""),
    ({"maxspeed": "25"}, "30", "25", ""),
    ({"maxspeed": "90"}, "100", "90", ""),
    ({"maxspeed": "130"}, "130", "130", ""),
    ({"maxspeed": "30;50"}, "30", "30", ""),
    # cannot be read: keine Angabe, with the text for the popup
    ({"maxspeed": "fixme"}, "unk", "fixme", "unparsed"),
    ({}, "unk", "", ""),
    ({"maxspeed:type": "sign"}, "unk", "", "sign"),
])
def test_resolve(tags, cls, value, src):
    limit = resolve({"highway": "residential", **tags})
    assert (limit.cls, limit.value, limit.src) == (cls, value, src)


def test_laws_fix_some_limits():
    assert resolve({"highway": "living_street"}) == Limit("10", "walk", "living_street")
    assert resolve({"highway": "residential", "bicycle_road": "yes"}) == Limit("30", "30", "bicycle_road")
    # A value on the road wins.
    assert resolve({"highway": "residential", "bicycle_road": "yes", "maxspeed": "20"}).value == "20"


def test_conditional():
    limit = resolve({"highway": "primary", "maxspeed": "50", "maxspeed:conditional": "30 @ (22:00-06:00)"})
    assert (limit.cls, limit.cond, limit.cc) == ("50", "30 @ (22:00-06:00)", "30")
    # The other way round: 30, faster by day.
    limit = resolve({"highway": "primary", "maxspeed": "30", "maxspeed:conditional": "50 @ (06:00-22:00)"})
    assert (limit.cls, limit.cc) == ("30", "50")
    # The same class at times draws nothing extra, but stays in the popup.
    limit = resolve({"highway": "primary", "maxspeed": "50", "maxspeed:conditional": "50 @ wet"})
    assert (limit.cond, limit.cc) == ("50 @ wet", "")
    assert conditional_classes("30 @ (Mo-Fr 07:00-17:00; Sa 08:00-12:00); none @ (22:00-06:00)") == ["30", "none"]


def test_oneway_reads_its_own_direction():
    assert travel({"oneway": "yes"}) == "forward"
    assert travel({"oneway": "-1"}) == "backward"
    assert travel({"highway": "motorway"}) == "forward"
    assert travel({"junction": "roundabout"}) == "forward"
    assert travel({"highway": "motorway", "oneway": "no"}) is None
    part = one({"highway": "residential", "oneway": "-1", "maxspeed:backward": "30", "maxspeed:forward": "50"})
    assert (part.side, part.category, part.share) == ("s", "n30", 2)
    # One carriageway of a main road counts half.
    part = one({"highway": "primary", "oneway": "yes", "maxspeed": "50"})
    assert (part.side, part.category, part.share) == ("s", "h50", 1)


def test_directions_split_where_they_differ():
    parts = classify_way({"highway": "secondary", "maxspeed:forward": "30", "maxspeed:backward": "50"})
    assert [(p.side, p.category, p.share) for p in parts] == [("r", "h30", 1), ("l", "h50", 1)]
    # One direction given, the other from the road as a whole.
    parts = classify_way({"highway": "secondary", "maxspeed": "50", "maxspeed:forward": "30"})
    assert [(p.side, p.category) for p in parts] == [("r", "h30"), ("l", "h50")]
    # The same either way: one object.
    part = one({"highway": "secondary", "maxspeed:forward": "50", "maxspeed:backward": "50"})
    assert (part.side, part.category, part.share) == ("s", "h50", 2)
    # A conditional for one direction splits too.
    parts = classify_way({"highway": "primary", "maxspeed": "50",
                          "maxspeed:forward:conditional": "30 @ (22:00-06:00)"})
    assert [(p.side, p.limit.cc) for p in parts] == [("r", "30"), ("l", "")]


def test_only_roads_count():
    assert classify_way({"highway": "footway", "maxspeed": "30"}) == ()
    assert classify_way({"highway": "service", "maxspeed": "30"}) == ()
    assert classify_way({"maxspeed": "30"}) == ()
    assert one({"highway": "motorway_link", "maxspeed": "80"}).category == "h80"
    assert one({"highway": "living_street"}).category == "n10"


def test_every_category_is_in_the_legend():
    for net in legend.network_ids():
        for cls in legend.class_ids():
            assert legend.split(net + cls) == (net, cls)
    assert legend.class_for_kmh(50) == "50"
    assert legend.class_for_kmh(51) == "60"
    assert legend.class_for_kmh(300) == "130"


def test_part_ids():
    assert part_id(7, "s") == "way/7"
    assert part_id(7, "r") == "way/7/forward"
    assert part_id(7, "l") == "way/7/backward"
