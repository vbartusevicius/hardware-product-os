"""Check that every chip has its supply capacitor beside it, and every converter its coil.

DRC and SPICE pass with a capacitor on the far side of the board, but the track between them is an inductor: a
converter's input then rings above its rating. Pin names come from the part records. Distances are straight lines
between pad centres, so the copper is at least that long.
"""

from __future__ import annotations

import math
import re
from collections import defaultdict
from typing import NamedTuple

from board_audit import FAIL, GROUND, NOT_CHECKED, WARN, Finding, _some
from jlc_cpl_audit import FootprintInfo

CHIP = re.compile(r"^(U|IC|PS)\d")
CAPACITOR, COIL = re.compile(r"^C\d"), re.compile(r"^L\d")
SUPPLY_PIN = re.compile(r"^([ADP]?V(DD|CC)[A-Z0-9]*\+?|P?VIN\d?|IN|V\+|VS\+?|VBAT|VM|3V3|5V)$", re.I)
COMMENT = re.compile(r"(^|\s)#.*")
RULE_START = re.compile(r"\bpart[\"']?\s*:")
RULE = re.compile(r"\{([^{}]*\bpart[\"']?\s*:[^{}]*)\}")
FIELD = re.compile(r"""(\w+)["']?\s*:\s*("[^"]*"|'[^']*'|[^\s,]+)""")
SWITCH_PIN = re.compile(r"^(SW|LX|PH|VSW)\d?$", re.I)


class Limit(NamedTuple):
    """In mm, pad centre to pad centre. Datasheets ask for "as close as possible"; a large part needs about 5."""

    warn: float
    fail: float


# A track over a plane has at least 0.3 nH/mm. A converter switches its whole current in a few ns.
CONVERTER = Limit(6.0, 12.0)
OTHER_CHIP = Limit(10.0, 20.0)
SWITCH_NODE = Limit(10.0, 20.0)
ROUNDING = 0.05  # mm


def _pin_name(fp: FootprintInfo, part: dict, pad: str) -> str:
    """The pin's name in the part record, without its other names: `VDD/VDDA` is `VDD`."""
    pin = part.get("pad_to_pin", {}).get(fp.lib_id.split(":")[-1], {}).get(pad, pad)
    return part["pins"].get(pin, "").split("/")[0] if pin else ""


def distances(fps: dict[str, FootprintInfo], records: dict[str, dict]) -> list[Finding]:
    """`records`: the part record of every chip that has one, by reference."""
    capacitors: dict[str, list[tuple[float, float, str]]] = defaultdict(list)
    coils: dict[str, list[tuple[float, float, str]]] = defaultdict(list)
    for ref, fp in fps.items():
        grounded = any(GROUND.match(pad.net) for pad in fp.pads)
        for pad in fp.pads:
            if COIL.match(ref):
                coils[pad.net].append((*fp.pad_world_xy(pad), ref))
            elif CAPACITOR.match(ref) and grounded and pad.net and not GROUND.match(pad.net):
                capacitors[pad.net].append((*fp.pad_world_xy(pad), ref))

    found: dict[tuple[str, str], set[str]] = defaultdict(set)
    for ref in sorted(filter(CHIP.match, records.keys() & fps.keys())):
        fp = fps[ref]
        pins = [(pad, _pin_name(fp, records[ref], pad.number)) for pad in fp.pads if pad.net and not GROUND.match(pad.net)]
        switches = [pad for pad, name in pins if SWITCH_PIN.match(name) and pad.net in coils]
        supplies = [pad for pad, name in pins if SUPPLY_PIN.match(name) and pad.net in capacitors]
        for check, pads, partners, limit in (
            ("capacitor_far", supplies, capacitors, CONVERTER if switches else OTHER_CHIP),
            ("coil_far", switches, coils, SWITCH_NODE),
        ):
            nearest: dict[str, tuple[float, str]] = {}  # several pads of one net share a capacitor
            for pad in pads:
                at = fp.pad_world_xy(pad)
                best = min((math.dist(at, (x, y)), other) for x, y, other in partners[pad.net])
                nearest[pad.net] = min(best, nearest.get(pad.net, best))
            for net, (distance, other) in nearest.items():
                if distance > limit.warn:
                    severity = FAIL if distance > limit.fail else WARN
                    found[severity, check].add(f"{ref} {net}: nearest is {other}, {distance:.0f} mm (limit {limit.fail:.0f} mm)")
    return [Finding(severity, check, _some(texts)) for (severity, check), texts in found.items()]


def _edges(fp: FootprintInfo, net: str) -> list[tuple[float, float, float, float]]:
    """Middle and half size of each pad on this net; a part turned by other than 90 degrees counts as unturned."""
    turned = round(fp.rot / 90) % 2 == 1
    return [(*fp.pad_world_xy(p), *((p.sy / 2, p.sx / 2) if turned else (p.sx / 2, p.sy / 2))) for p in fp.pads if p.net == net]


def _gap(a: FootprintInfo, b: FootprintInfo, net: str) -> float:
    return min(math.hypot(max(abs(ax - bx) - aw - bw, 0), max(abs(ay - by) - ah - bh, 0))
               for ax, ay, aw, ah in _edges(a, net) for bx, by, bw, bh in _edges(b, net))


class Rule(NamedTuple):
    part: str
    to: str
    limit: float
    net: str  # empty: every net the two parts share, except ground


def _rules(plan: str) -> tuple[list[Rule], int]:
    """The `placement.close` rules, and how many more there are that cannot be read here."""
    text = "\n".join(COMMENT.sub("", line) for line in plan.splitlines())
    rules = []
    for body in RULE.findall(text):
        fields = {key: value.strip("\"'") for key, value in FIELD.findall(body)}
        try:
            rules.append(Rule(fields["part"], fields["to"], float(fields["max"]), fields.get("net", "")))
        except (KeyError, ValueError):
            continue
    return rules, len(RULE_START.findall(text)) - len(rules)


def planned_distances(fps: dict[str, FootprintInfo], plan: str) -> list[Finding]:
    """`placement.close` of the layout plan, on every net the two parts share. The placer only tries to keep it."""
    missed = set()
    rules, unread = _rules(plan)
    for part, to, limit, only in rules:
        if unknown := {part, to} - fps.keys():
            missed.add(f"{part} to {to}: {', '.join(sorted(unknown))} is not on the board")
            continue
        shared = {p.net for p in fps[part].pads} & {p.net for p in fps[to].pads}
        nets = sorted(n for n in shared if (n == only if only else n and not GROUND.match(n)))
        if not nets:
            missed.add(f"{part} to {to}: they do not share {f'the net {only}' if only else 'a net'}")
        for net in nets:
            if (gap := _gap(fps[part], fps[to], net)) > limit + ROUNDING:
                missed.add(f"{part} to {to} on {net}: {gap:.1f} mm (plan {limit:g} mm)")
    out = [Finding(FAIL, "planned_distance_missed", _some(missed))] if missed else []
    if unread:
        out.append(Finding(NOT_CHECKED, "planned_distance", f"{unread} rule(s) of placement.close cannot be read; "
                                                            "write each as { part: C1, to: U1, max: 3.0 }"))
    return out
