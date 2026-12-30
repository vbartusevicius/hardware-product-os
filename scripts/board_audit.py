#!/usr/bin/env python3
"""Check a released board against its own netlist, stored layout, part lists and DRC report.

These checks used to live in single projects' tests. They need no KiCad: they read
the files of the release pack. `check_project.py` runs them on every released board.
"""

from __future__ import annotations

import json
import math
import re
import subprocess
from collections import defaultdict
from pathlib import Path
from typing import NamedTuple

import jlc_cpl_audit
import schematic_erc_audit
from jlc_cpl_audit import FootprintInfo

FAIL, NOT_CHECKED, WARN = "FAIL", "NOT CHECKED", "WARN"

# Espressif's names with a U (WROOM-1U, WROOM-32UE) have a socket for an external antenna instead.
RADIO = re.compile(r"ESP(32[\w-]*)?-(WROOM|MINI|WROVER)(?![\w-]*U)", re.I)
RADIO_LIBRARY = re.compile(r"^RF_Module:(?!ESP32[\w-]*\dUE?$)", re.I)
PASSIVE = re.compile(r"^(R|C|L|FB|F)\d")
POLARISED = re.compile(r"(^|:)(CP|D|LED)_|polari[sz]ed|tantal", re.I)
# Copper that nobody fits a part on.
NO_PART = re.compile(r"^(TP|MH|H|FID|MB|TOOLING|NT|JP)\d|Tag-Connect|TestPoint|MountingHole|SolderJumper|NetTie|Fiducial")
GROUND = re.compile(r"^/?(A|D|P|S)?(GND|VSS)([A-Z0-9_]*)$", re.I)
SUPPLY = re.compile(r"^/?(\+\d|V(CC|DD|BUS|BAT|IN|SYS)|P\d+V)", re.I)
# Switched off in the project's KiCad settings, these would make a clean DRC report meaningless.
ESSENTIAL_DRC = {"clearance", "shorting_items", "tracks_crossing", "hole_clearance", "copper_edge_clearance",
                 "unconnected_items", "courtyards_overlap", "track_width", "annular_width", "zones_intersect"}


class Finding(NamedTuple):
    severity: str
    check: str
    detail: str


def _some(items, limit: int = 6) -> str:
    items = sorted(items)
    return ", ".join(items[:limit]) + (f" and {len(items) - limit} more" if len(items) > limit else "")


def _pads(fp: FootprintInfo) -> dict[str, set[str]]:
    """Nets by pad number; several copper areas may share one number."""
    pads: dict[str, set[str]] = defaultdict(set)
    for pad in fp.pads:
        if pad.number:
            pads[pad.number].add(pad.net)
    return pads


def netlist_parity(fps: dict[str, FootprintInfo], net: Path) -> list[Finding]:
    """Every netlist pin has a pad on the same net, and the board has no other connected parts."""
    comps, nets = schematic_erc_audit.parse_kicad_netlist(net)
    comps = {ref: c for ref, c in comps.items() if not ref.startswith("#")}
    out = []
    if missing := set(comps) - set(fps):
        out.append(Finding(FAIL, "parts_missing", f"in the netlist but not on the board: {_some(missing)}"))
    connected = {ref for ref, fp in fps.items() if any(p.net for p in fp.pads)}
    if extra := connected - set(comps):
        out.append(Finding(FAIL, "parts_not_in_netlist", f"on the board but not in the netlist: {_some(extra)}"))
    if swapped := {f"{r} ({fps[r].lib_id}, netlist {c.footprint})" for r, c in comps.items()
                   if r in fps and c.footprint and fps[r].lib_id.split(":")[-1] != c.footprint.split(":")[-1]}:
        out.append(Finding(FAIL, "other_footprint", _some(swapped)))

    pads = {ref: _pads(fp) for ref, fp in fps.items()}
    wanted = {(ref, pin): name for name, pins in nets.items() for ref, pin in pins if ref in fps and ref in comps}
    if no_pad := {f"{ref}.{pin}" for ref, pin in wanted if pin not in pads[ref]}:
        out.append(Finding(FAIL, "pin_without_pad", f"netlist pins that have no pad: {_some(no_pad)}"))
    # A net may carry another name on the board (KiCad and SKiDL merge names differently);
    # what counts is that the same pins are joined and no others.
    on_board = {key: "/".join(sorted(pads[key[0]][key[1]])) for key in wanted if key[1] in pads[key[0]]}
    pairs = {(wanted[key], net) for key, net in on_board.items()}
    renamed = {(name, net) for name, net in pairs if name != net and net and "/" not in net.strip("/")
               and sum(1 for n, _ in pairs if n == name) == 1 and sum(1 for _, m in pairs if m == net) == 1}
    wrong = {f"{key[0]}.{key[1]} is on {net or 'no net'}, netlist says {wanted[key]}" for key, net in on_board.items()
             if net != wanted[key] and (wanted[key], net) not in renamed}
    if wrong:
        out.append(Finding(FAIL, "net_differs", _some(wrong, 4)))
    if renamed:
        out.append(Finding(WARN, "net_renamed", "same pins, other name: " + _some({f"{n} is {m} on the board" for n, m in renamed}, 4)))
    stray = {f"{ref}.{pin} ({'/'.join(sorted(n))})" for ref in comps if ref in fps for pin, n in pads[ref].items()
             if any(x and not x.startswith("unconnected-") for x in n) and (ref, pin) not in wanted}
    if stray:
        out.append(Finding(FAIL, "pad_not_in_netlist", f"connected on the board only: {_some(stray, 4)}"))
    return out


def two_pin_parts(fps: dict[str, FootprintInfo]) -> list[Finding]:
    """A resistor, capacitor, inductor or fuse must sit between two different nets."""
    uses: dict[str, int] = defaultdict(int)
    for fp in fps.values():
        for nets in _pads(fp).values():
            for net in nets:
                uses[net] += 1
    shorted, open_ = set(), set()
    for ref, fp in fps.items():
        pads = _pads(fp)
        if not PASSIVE.match(ref) or len(pads) != 2:
            continue
        a, b = pads.values()
        if a == b and a != {""}:
            shorted.add(f"{ref} ({'/'.join(sorted(a))})")
        for number, nets in pads.items():
            if any(not n or uses[n] < 2 for n in nets):
                open_.add(f"{ref}.{number}")
    out = []
    if shorted:
        out.append(Finding(FAIL, "shorted_part", f"both pads on one net: {_some(shorted)}"))
    if open_:
        out.append(Finding(FAIL, "open_part", f"pads connected to nothing: {_some(open_)}"))
    return out


def _cross(a, b, c, d) -> bool:
    def side(p, q, r):
        return (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])
    return side(a, b, c) * side(a, b, d) < 0 and side(c, d, a) * side(c, d, b) < 0


def upside_down(fps: dict[str, FootprintInfo]) -> list[Finding]:
    """A two-pin part whose wires to its nearest neighbour cross and get clearly shorter when it is turned round."""
    pins: dict[tuple[str, str], list[tuple[float, float, str]]] = defaultdict(list)
    for ref, fp in fps.items():
        for pad in fp.pads:
            pins[fp.layer, pad.net].append((*fp.pad_world_xy(pad), ref))
    found = set()
    for ref, fp in fps.items():
        if not PASSIVE.match(ref) or POLARISED.search(fp.lib_id) or len(fp.pads) != 2:
            continue
        one, two = fp.pads
        ends = {n: [t for t in pins[fp.layer, n] if t[2] != ref] for n in (one.net, two.net) if n}
        if len(ends) != 2 or not all(ends.values()):
            continue

        def nearest(at, net):
            return min(ends[net], key=lambda t: math.dist(at, t[:2]))

        def length(a, b):
            return math.dist(a, nearest(a, one.net)[:2]) + math.dist(b, nearest(b, two.net)[:2])

        p1, p2 = fp.pad_world_xy(one), fp.pad_world_xy(two)
        n1, n2 = nearest(p1, one.net), nearest(p2, two.net)
        if n1[2] == n2[2] and _cross(p1, n1, p2, n2) and length(p2, p1) < 0.8 * length(p1, p2):
            found.add(f"{ref} (at {n1[2]})")
    return [Finding(WARN, "upside_down", f"wires to the neighbour cross, turn by 180 degrees: {_some(found)}")] if found else []


def diode_shorts(fps: dict[str, FootprintInfo], values: dict[str, str]) -> list[Finding]:
    """No supply may reach ground through forward diodes alone.

    Only footprints whose pads are named K and A, or that follow KiCad's `D_*` naming (cathode on
    pad 1), can be judged; other footprint makers number the pads the other way round.
    """
    forward: dict[str, list[tuple[str, str]]] = defaultdict(list)
    for ref, fp in fps.items():
        pads = _pads(fp)
        if not re.match(r"^D\d", ref) or len(pads) != 2 or re.search(r"bidir|\dCA\b", values.get(ref, ""), re.I):
            continue
        if not {"A", "K"} <= set(pads) and not fp.lib_id.split(":")[-1].startswith("D_"):
            continue
        cathode, anode = pads.get("K") or pads.get("1"), pads.get("A") or pads.get("2")
        if cathode and anode and len(cathode) == len(anode) == 1:
            forward[next(iter(anode))].append((next(iter(cathode)), ref))
    out = []
    for supply in sorted(n for n in forward if SUPPLY.match(n)):
        todo, seen = [(supply, [])], {supply}
        while todo:
            net, path = todo.pop()
            for target, ref in forward.get(net, []):
                if GROUND.match(target):
                    out.append(Finding(FAIL, "supply_shorted_by_diode", f"{supply} conducts to {target} through {', '.join([*path, ref])}"))
                elif target and target not in seen:
                    seen.add(target)
                    todo.append((target, [*path, ref]))
    return out


def unlisted_parts(fps: dict[str, FootprintInfo], bom: Path, stem: str) -> list[Finding]:
    """Each part with wires is either assembled (BOM) or in the hand-fit list, if the release has one."""
    hand = bom.with_name(f"{stem}_hand_fit.csv")
    if not hand.is_file():
        return []
    listed = set(jlc_cpl_audit._load_bom(bom)[0]) | set(re.findall(r"[A-Za-z]+\d+[A-Za-z]?", hand.read_text(encoding="utf-8")))
    lost = {ref for ref, fp in fps.items() if any(p.net for p in fp.pads) and ref not in listed
            and not NO_PART.search(f"{ref} {fp.lib_id}")}
    return [Finding(FAIL, "part_in_no_list", f"neither in the BOM nor in {hand.name}: {_some(lost)}")] if lost else []


def stored_layout(pcb: Path, layout: Path) -> list[Finding]:
    """The release must hold the current layout and its rules, not an older copy."""
    if not layout.is_file():
        return []
    old = [p.name for p in (layout, layout.with_suffix(".kicad_dru")) if p.is_file()
           and (not pcb.with_suffix(p.suffix).is_file() or p.read_bytes() != pcb.with_suffix(p.suffix).read_bytes())]
    return [Finding(FAIL, "release_out_of_date", f"differs from hardware/layout: {_some(old)}; build the release again")] if old else []


def read_drc(report: dict, pcb: Path) -> list[Finding]:
    """Judge a KiCad DRC report (JSON) of this board."""
    out = []
    if report.get("source") and Path(report["source"]).name != pcb.name:
        return [Finding(NOT_CHECKED, "drc", f"the report belongs to {report['source']}")]
    if "error" not in report.get("included_severities", ["error"]):
        return [Finding(NOT_CHECKED, "drc", "the report leaves out errors")]
    kinds: dict[str, int] = defaultdict(int)
    for v in report["violations"]:
        if v.get("excluded") or v["severity"] == "exclusion":
            kinds["excluded"] += 1
        elif v["severity"] == "error":
            kinds[v["type"]] += 1
        elif v["type"] == "track_dangling":
            kinds["dangling"] += 1
    excluded, dangling = kinds.pop("excluded", 0), kinds.pop("dangling", 0)
    if kinds:
        out.append(Finding(FAIL, "drc", "DRC errors: " + ", ".join(f"{n} {k}" for k, n in sorted(kinds.items()))))
    if report["unconnected_items"]:
        out.append(Finding(FAIL, "unrouted", f"{len(report['unconnected_items'])} connection(s) are not routed"))
    ignored = {i["key"] if isinstance(i, dict) else i for i in report.get("ignored_checks", [])} & ESSENTIAL_DRC
    if ignored:
        out.append(Finding(FAIL, "drc_switched_off", f"the KiCad project ignores: {_some(ignored)}"))
    if excluded:
        out.append(Finding(WARN, "drc_excluded", f"{excluded} DRC finding(s) are excluded by hand; each needs a reason"))
    if dangling:
        out.append(Finding(WARN, "track_dangling", f"{dangling} track end(s) lead nowhere"))
    return out


def run_drc(pcb: Path, image: str) -> dict:
    """Run KiCad's DRC now, in the shared image. The release folder is mounted read-only."""
    command = (f"cp -r /release /tmp/r && cd /tmp/r && kicad-cli pcb drc --format json --severity-all "
               f"--output /tmp/drc.json '{pcb.name}' >&2 && cat /tmp/drc.json")
    done = subprocess.run(["docker", "run", "--rm", "-v", f"{pcb.parent}:/release:ro", image, command],
                          capture_output=True, text=True, check=False)
    if done.returncode:
        raise ValueError(f"DRC did not run: {done.stderr.strip()[-200:]}")
    return json.loads(done.stdout[done.stdout.index("{"):])


def run_3d(repo: Path, pcb: Path, plan: Path, image: str) -> dict:
    """Measure the board's 3D models now, in the shared image. The project is mounted read-only."""
    files = [p.relative_to(repo).as_posix() for p in (pcb, plan, repo / "hardware/product/package_heights.yaml")]
    command = "cd /work && python3 /audit/board_3d.py " + " ".join(f"'{f}'" for f in files)
    done = subprocess.run(["docker", "run", "--rm", "-v", f"{repo}:/work:ro", "-v", f"{Path(__file__).resolve().parent}:/audit:ro",
                           image, command], capture_output=True, text=True, check=False)
    if done.returncode:
        raise ValueError(f"3D check did not run: {done.stderr.strip()[-200:]}")
    return json.loads(done.stdout[done.stdout.index('{"parts"'):])


def judge_3d(data: dict) -> list[Finding]:
    """Models must exist and sit on their footprints, and no part may be taller than its side allows."""
    out = []
    parts = data["parts"]
    if lost := {f"{p['ref']} ({', '.join(p['missing'])})" for p in parts if p["missing"]}:
        out.append(Finding(NOT_CHECKED, "model_missing", f"3D file not found, so the enclosure cannot be checked against {_some(lost)}"))
    if moved := {f"{p['ref']} ({p['off_centre']} mm)" for p in parts if p.get("off_centre", 0) > 0.5 and p.get("outside", 0) > 0.3}:
        out.append(Finding(WARN, "model_position", f"3D model is not centred on its footprint or is of another part: {_some(moved)}"))
    if low := {f"{p['ref']} (model {p['model_height']}, stated {p['declared']} mm)" for p in parts
               if p["declared"] is not None and p.get("model_height", 0) > p["declared"] + 0.3}:
        out.append(Finding(WARN, "height_stated_too_low", _some(low)))
    no_limit = []
    for side, limit in data["limits"].items():
        here = {p["ref"]: p["declared"] if p["declared"] is not None else p.get("model_height") for p in parts if p["side"] == side}
        known = {ref: h for ref, h in here.items() if h is not None}
        if limit is None:
            if here:
                top = max(known, key=lambda r: known[r], default=None)
                no_limit.append(f"{side}_max_height ({f'tallest known part {top}, {known[top]} mm' if top else 'no height known'})")
            continue
        if tall := {f"{r} ({h} mm)" for r, h in known.items() if h > limit}:
            out.append(Finding(FAIL, "too_tall", f"{side} side allows {limit} mm: {_some(tall)}"))
        if unknown := set(here) - set(known):
            out.append(Finding(NOT_CHECKED, "height_unknown", f"{side} side: no stated height and no 3D model: {_some(unknown)}"))
    if no_limit:
        out.append(Finding(NOT_CHECKED, "height_limit", f"the layout plan does not state placement.{' or '.join(no_limit)}"))
    return out


def drc(pcb: Path, report: dict | None = None) -> list[Finding]:
    """Judge the given fresh report, or else the one stored in the release."""
    if report is not None:
        return read_drc(report, pcb)
    stored = next((p for p in (pcb.with_name("drc.json"), pcb.with_suffix(".drc.json")) if p.is_file()), None)
    if stored is None:
        return [Finding(NOT_CHECKED, "drc", "the release has no drc.json; --live runs it now")]
    return read_drc(json.loads(stored.read_text(encoding="utf-8")), pcb)


def audit(pcb: Path, bom: Path, stem: str, net: Path | None, layout: Path, report: dict | None = None) -> list[Finding]:
    fps = jlc_cpl_audit.parse_kicad_pcb_footprints(pcb)
    if not fps:
        return [Finding(NOT_CHECKED, "board", f"{pcb.name} has no parts")]
    out = netlist_parity(fps, net) if net else [Finding(NOT_CHECKED, "netlist", f"no matching {stem}.net to compare the board with")]
    return [*out, *two_pin_parts(fps), *diode_shorts(fps, {r: v[0] for r, v in jlc_cpl_audit._load_bom(bom)[0].items()}), *unlisted_parts(fps, bom, stem), *stored_layout(pcb, layout),
            *drc(pcb, report), *upside_down(fps), *antenna_ban(pcb.read_text(encoding="utf-8"))]


def _pour_ban(block: str, copper: set[str]) -> bool:
    """True if the rule areas of this footprint ban copper pours on all copper layers."""
    banned: set[str] = set()
    for zone in re.split(r"\(zone\b", block)[1:]:
        if "(copperpour not_allowed)" in zone and (layers := re.search(r"\(layers? ([^)]*)\)", zone)):
            for layer in re.findall(r"[^\s\"]+", layers[1]):
                banned |= copper if layer == "*.Cu" else {"F.Cu", "B.Cu"} if layer == "F&B.Cu" else {layer}
    return copper <= banned


def antenna_ban(text: str) -> list[Finding]:
    """A radio module's footprint bans copper under its antenna. Without the ban a pour fills it, and DRC says nothing."""
    copper = {"F.Cu", "B.Cu", *re.findall(r'\(\d+ "([^"]+\.Cu)"', text)}
    without = {name for block in jlc_cpl_audit.footprint_blocks(text)
               if RADIO.search(name := block.split('"', 2)[1]) or RADIO_LIBRARY.search(name) if not _pour_ban(block, copper)}
    known = {name for name in without if RADIO.search(name)}
    out = []
    if known:
        out.append(Finding(FAIL, "antenna_copper", f"the footprint does not ban copper under the antenna on every layer: {_some(known)}"))
    if without - known:
        out.append(Finding(WARN, "antenna_copper", f"no copper ban in the footprint, confirm that the module has no built-in antenna: {_some(without - known)}"))
    return out


# --- several boards together -------------------------------------------------

def spec_links(repo: Path, variant: str) -> list[dict[str, str]]:
    """Connector pairs from the project's spec: `refs: { main: J4, ui: J1 }`."""
    candidates = [repo / "hardware/circuits/variants" / variant / "spec.yaml", repo / "hardware/product/spec.yaml"]
    spec = next((p for p in candidates if variant and p.is_file()), candidates[1])
    if not spec.is_file():
        return []
    found = re.findall(r"^\s*(?:-\s*)?refs:\s*\{([^}]*)\}", spec.read_text(encoding="utf-8"), re.M)
    links = [dict(re.findall(r"([\w-]+)\s*:\s*[\"']?([A-Za-z]+\d+\w*)", text)) for text in found]
    return [link for link in links if len(link) == 2]


def board_links(boards: dict[str, Path], links: list[dict[str, str]]) -> dict[str, list[Finding]]:
    """Two connectors joined by a cable or header carry the same net on each pin."""
    out: dict[str, list[Finding]] = defaultdict(list)
    parsed = {name: jlc_cpl_audit.parse_kicad_pcb_footprints(boards[name]) for name in {b for x in links for b in x} & set(boards)}
    for link in links:
        (a, ref_a), (b, ref_b) = link.items()
        name = f"{a}.{ref_a} to {b}.{ref_b}"
        if a not in parsed or b not in parsed:
            for board in {a, b} & set(parsed):
                out[board].append(Finding(NOT_CHECKED, "board_link", f"{name}: the other board has no release"))
            continue
        if ref_a not in parsed[a] or ref_b not in parsed[b]:
            out[a].append(Finding(FAIL, "board_link", f"{name}: connector not found on the board"))
            continue
        # Shield and mounting pads have no number that both sides share.
        sides = [{n: nets for n, nets in _pads(parsed[x][r]).items() if n.isdigit() and nets != {""}} for x, r in link.items()]
        wrong = {f"pin {n}: {'/'.join(sorted(sides[0].get(n, {'-'})))} / {'/'.join(sorted(sides[1].get(n, {'-'})))}"
                 for n in set(sides[0]) | set(sides[1]) if sides[0].get(n) != sides[1].get(n)}
        if wrong:
            out[a].append(Finding(FAIL, "board_link", f"{name}: {_some(wrong, 4)}"))
    return out


def _panel_ref(ref: str, offset: int, board: str) -> str:
    m = re.match(r"^([A-Za-z]+)(\d+)$", ref)
    if offset == 0:
        return ref
    return f"{m[1]}{int(m[2]) + offset}" if m else f"{board.upper()}_{ref}"


def panel_matches_boards(panel: Path, panel_cpl: Path, boards: dict[str, tuple[Path, Path]]) -> list[Finding]:
    """The panel is made of the released boards: same parts, same connections, same rotations.

    Panel tools number a second board's parts from 101, a third's from 201 and so on. The
    offset is found by comparing parts, so it needs no project-specific table.
    """
    whole = jlc_cpl_audit.parse_kicad_pcb_footprints(panel)
    placed = jlc_cpl_audit._load_cpl(panel_cpl)
    out: list[Finding] = []
    explained: set[str] = set()
    for board, (pcb, cpl) in sorted(boards.items()):
        fps = {r: f for r, f in jlc_cpl_audit.parse_kicad_pcb_footprints(pcb).items() if any(p.net for p in f.pads)}
        if not fps:
            continue

        def hits(offset: int) -> int:
            return sum(1 for r, f in fps.items() if (p := whole.get(_panel_ref(r, offset, board))) and p.lib_id == f.lib_id
                       and [x.number for x in p.pads] == [x.number for x in f.pads])

        offset = max(range(0, 1000, 100), key=lambda o: (hits(o), -o))
        if hits(offset) < 0.8 * len(fps):
            continue  # this board is not in the panel
        names = {r: _panel_ref(r, offset, board) for r in fps}
        explained |= set(names.values())
        if gone := {r for r, n in names.items() if n not in whole}:
            out.append(Finding(FAIL, "panel_parts", f"{board}: not on the panel: {_some(gone)}"))

        there: dict[str, set[str]] = defaultdict(set)
        back: dict[str, set[str]] = defaultdict(set)
        for ref, fp in fps.items():
            if names[ref] in whole:
                other = _pads(whole[names[ref]])
                for number, nets in _pads(fp).items():
                    if len(nets) == 1 and len(other.get(number, ())) == 1:
                        a, b = next(iter(nets)), next(iter(other[number]))
                        if a or b:
                            there[a].add(b)
                            back[b].add(a)
        if mixed := {n or "no net" for n, s in there.items() if len(s) > 1} | {n or "no net" for n, s in back.items() if len(s) > 1}:
            out.append(Finding(FAIL, "panel_nets", f"{board}: connections differ from the board: {_some(mixed)}"))

        mine = jlc_cpl_audit._load_cpl(cpl)
        turns: dict[str, set[int]] = defaultdict(set)
        for ref, (_x, _y, layer, rot) in mine.items():
            name = _panel_ref(ref, offset, board)
            if name not in placed:
                out.append(Finding(FAIL, "panel_cpl", f"{board}: {ref} is missing from the panel's CPL"))
            elif placed[name][2] != layer:
                out.append(Finding(FAIL, "panel_cpl", f"{board}: {ref} changed sides"))
            else:
                turns[layer].add(round(placed[name][3] - rot) % 360)
        if any(len(t) > 1 for t in turns.values()):
            out.append(Finding(FAIL, "panel_cpl", f"{board}: parts are turned differently than on the board's own CPL"))
        points = [(mine[r][:2], placed[n][:2]) for r in mine if (n := _panel_ref(r, offset, board)) in placed]
        first = points[0] if points else None
        if moved := sum(1 for a, b in points if abs(math.dist(a, first[0]) - math.dist(b, first[1])) > 0.05):
            out.append(Finding(FAIL, "panel_cpl", f"{board}: {moved} part(s) moved against the others"))
    if not explained:
        return [Finding(NOT_CHECKED, "panel_boards", "none of the released boards was recognised on the panel")]
    if unknown := set(placed) - explained:
        out.append(Finding(FAIL, "panel_parts", f"on no released board: {_some(unknown)}"))
    return out
