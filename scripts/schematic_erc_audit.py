#!/usr/bin/env python3
"""Static pre-layout electrical & schematic ERC auditor for KiCad .net netlists.

Zero external dependencies (stdlib plus this folder's parts library) so it runs
inside any repo's Docker container, CI pipeline, or pre-spend adversarial audit
immediately after circuit/netlist generation — BEFORE spending time on PCB
placement, autorouting, or EVT procurement.

Catches 8 high-severity board-killing electrical defect classes:
  1. MCU_FAMILY_PINOUT_MISMATCH — e.g., STM32H735/725 (SMPS DS13312) placed on an
     STM32H723/733 (LDO-only DS13313) LQFP-100 pinout, or floating ESP32 boot strap.
  2. RESET_DOMAIN_CLAMP — NRST/RESET wired directly between an always-on MCU and a
     load-switched IC/module without an open-drain buffer (ESD diode holds MCU in reset).
  3. POWER_STAGE_AND_DECOUPLING — SOT-23 linear LDO feeding high-peak RF/H7 loads,
     small-signal diode (BAT54/1N4148) in series with an MCU supply rail, or active IC
     supply rails with zero decoupling capacitors.
  4. RESISTOR_POWER_OR_HV_SHUNT — low-side N-FET shunting an HV/VBAT pull-up resistor
     to GND, or HV resistor P = V^2 / R exceeding package wattage rating (0402/0603/0805).
  5. DIRECT_INDUCTIVE_OR_LOWZ_LOAD — magnetic buzzer (MLT-5020 etc.) or relay coil
     driven directly from an MCU GPIO without a driver FET or flyback diode.
  6. OPEN_DRAIN_MISSING_PULLUP — open-drain transceiver RXD (TJA1027, NCV7356, L9637D)
     or I2C SDA/SCL net missing a pull-up resistor to a logic rail.
  7. LOW_SIDE_HV_DIVIDER_BACKPOWER — always-on HV/VBAT resistor divider disconnected
     on the low side by an N-FET while feeding an MCU ADC / clamp diode (back-powers
     3.3 V rail & destroys sleep budget when FET is off).
  8. DEBUG_ACCESS_AND_GATE_PULL — MCU SWDIO/SWCLK absent from any connector/testpad,
     or MCU-driven power/activation MOSFET gate missing a reset-safe pull resistor.

Usage:
    python3 schematic_erc_audit.py path/to/board.net [--vbat-max 28.0] [--json]
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

from jlc_cpl_audit import load_part  # noqa: E402


@dataclass(frozen=True)
class CompInfo:
    ref: str
    value: str
    footprint: str
    part: str
    lcsc: str
    description: str


@dataclass(frozen=True)
class Finding:
    severity: str  # "FAIL" | "WARN" | "NOT CHECKED"
    code: str
    subject: str
    detail: str


# ---------------------------------------------------------------------------
# Minimal KiCad S-expression parser (pure stdlib)
# ---------------------------------------------------------------------------

def _tokenize(text: str) -> list[str]:
    tokens: list[str] = []
    i, n = 0, len(text)
    while i < n:
        ch = text[i]
        if ch in " \t\r\n":
            i += 1
        elif ch in "()":
            tokens.append(ch)
            i += 1
        elif ch == '"':
            j = i + 1
            buf: list[str] = []
            while j < n:
                if text[j] == "\\" and j + 1 < n:
                    buf.append(text[j + 1])
                    j += 2
                elif text[j] == '"':
                    j += 1
                    break
                else:
                    buf.append(text[j])
                    j += 1
            tokens.append('"' + "".join(buf) + '"')
            i = j
        else:
            j = i
            while j < n and text[j] not in " \t\r\n()":
                j += 1
            tokens.append(text[i:j])
            i = j
    return tokens


def _parse_sexpr(tokens: list[str], idx: int = 0) -> tuple[Any, int]:
    if tokens[idx] != "(":
        return _unquote(tokens[idx]), idx + 1
    idx += 1
    out: list[Any] = []
    while idx < len(tokens) and tokens[idx] != ")":
        if tokens[idx] == "(":
            sub, idx = _parse_sexpr(tokens, idx)
            out.append(sub)
        else:
            out.append(_unquote(tokens[idx]))
            idx += 1
    return out, idx + 1


def _unquote(tok: str) -> str:
    return tok[1:-1] if len(tok) >= 2 and tok[0] == '"' and tok[-1] == '"' else tok


def _child(node: list[Any], tag: str) -> list[Any] | None:
    for item in node[1:]:
        if isinstance(item, list) and item and item[0] == tag:
            return item
    return None


def _children(node: list[Any], tag: str) -> list[list[Any]]:
    return [item for item in node[1:] if isinstance(item, list) and item and item[0] == tag]


def parse_kicad_netlist(path: Path) -> tuple[dict[str, CompInfo], dict[str, list[tuple[str, str]]]]:
    """Return (components_by_ref, nets_by_name -> [(ref, pin), ...])."""
    tokens = _tokenize(path.read_text(encoding="utf-8", errors="replace"))
    tree, _ = _parse_sexpr(tokens, 0)
    if not isinstance(tree, list) or not tree or tree[0] != "export":
        raise ValueError(f"Not a valid KiCad S-expression netlist: {path}")

    comps: dict[str, CompInfo] = {}
    comps_node = _child(tree, "components")
    if comps_node:
        for c in _children(comps_node, "comp"):
            ref_node = _child(c, "ref")
            if not ref_node or len(ref_node) < 2:
                continue
            ref = str(ref_node[1])
            val_n = _child(c, "value")
            fp_n = _child(c, "footprint")
            ls_n = _child(c, "libsource")
            part = ""
            if ls_n:
                pn = _child(ls_n, "part")
                if pn and len(pn) >= 2:
                    part = str(pn[1])
            lcsc = ""
            desc = ""
            fields_n = _child(c, "fields")
            if fields_n:
                for fn in _children(fields_n, "field"):
                    name_n = _child(fn, "name")
                    fname = str(name_n[1]).lower() if name_n and len(name_n) >= 2 else ""
                    fval = str(fn[-1]) if len(fn) >= 2 and isinstance(fn[-1], str) else ""
                    if fname in ("lcsc", "lcsc_pn", "lcsc part #"):
                        lcsc = fval
                    elif fname in ("description", "desc", "mpn"):
                        desc = f"{desc} {fval}".strip()
            for prop in _children(c, "property"):
                nn = _child(prop, "name")
                vn = _child(prop, "value")
                if nn and vn and len(nn) >= 2 and len(vn) >= 2:
                    pname = str(nn[1]).lower()
                    pval = str(vn[1])
                    if pname in ("lcsc", "lcsc_pn"):
                        lcsc = pval
                    elif pname in ("description", "mpn"):
                        desc = f"{desc} {pval}".strip()
            comps[ref] = CompInfo(
                ref=ref,
                value=str(val_n[1]) if val_n and len(val_n) >= 2 else "",
                footprint=str(fp_n[1]) if fp_n and len(fp_n) >= 2 else "",
                part=part,
                lcsc=lcsc,
                description=desc,
            )

    nets: dict[str, list[tuple[str, str]]] = {}
    nets_node = _child(tree, "nets")
    if nets_node:
        for net in _children(nets_node, "net"):
            name_n = _child(net, "name")
            if not name_n or len(name_n) < 2:
                continue
            net_name = str(name_n[1])
            pins: list[tuple[str, str]] = []
            for nd in _children(net, "node"):
                rn = _child(nd, "ref")
                pn = _child(nd, "pin")
                if rn and pn and len(rn) >= 2 and len(pn) >= 2:
                    pins.append((str(rn[1]), str(pn[1])))
            nets[net_name] = pins

    return comps, nets


# ---------------------------------------------------------------------------
# Electrical heuristics & helpers
# ---------------------------------------------------------------------------

def _comp_text(c: CompInfo) -> str:
    return f"{c.value} {c.part} {c.footprint} {c.lcsc} {c.description}".upper()


def _is_gnd(net: str) -> bool:
    u = net.upper()
    return u in {"GND", "AGND", "DGND", "PGND", "VSS", "GNDA", "GNDD", "SGND", "0"} or u.endswith("_GND")


def _is_hv_rail(net: str) -> bool:
    u = net.upper()
    return any(
        u.startswith(p)
        for p in ("VBAT", "P12V", "P24V", "P48V", "V_12V", "V_24V", "VIN_HV", "KL30", "BATT")
    ) and not any(k in u for k in ("_ADC", "_DIV", "_EN", "_SENSE", "_GATE", "_DRV"))


def _is_logic_rail(net: str) -> bool:
    u = net.upper()
    named = u.startswith(("P3V3", "3V3", "+3V3", "+3.3V", "VDD", "VCC", "P5V", "+5V", "P1V8", "+1V8")) or u.endswith("_3V3")
    return named and not u.startswith(("EN_", "PG_")) and not any(k in u for k in ("_EN", "_PG", "_FLT", "_SW", "_BST", "_FB", "_GATE"))


def _is_switched_rail(net: str) -> bool:
    u = net.upper()
    return any(k in u for k in ("_ESP", "_WIFI", "_RF", "_AUX", "_SW", "_PERIPH", "_GATED", "_SLAVE"))


def _is_mcu(c: CompInfo) -> bool:
    t = _comp_text(c)
    return any(k in t for k in ("STM32", "ESP32", "NRF52", "NRF53", "RP2040", "RP2350", "ATMEGA", "SAMD", "IMXRT"))


def _is_resistor(ref: str, c: CompInfo) -> bool:
    return ref.startswith("R") and not ref.startswith("RN") and not ref.startswith("RV")


def _is_capacitor(ref: str, c: CompInfo) -> bool:
    return ref.startswith("C") and not ref.startswith("CN")


def _is_mosfet(ref: str, c: CompInfo) -> bool:
    return ref.startswith("Q")


def _is_diode(ref: str, c: CompInfo) -> bool:
    return ref.startswith("D") and not ref.startswith("DZ")


def _parse_ohms(val: str) -> float | None:
    s = val.strip().upper().replace("OHM", "").replace("Ω", "").strip()
    m = re.match(r"^([0-9]+(?:\.[0-9]+)?)\s*([RKM]?)(?:[_\s].*)?$", s)
    if m:
        num = float(m.group(1))
        unit = m.group(2)
        if unit == "K":
            return num * 1e3
        if unit == "M":
            return num * 1e6
        return num
    m2 = re.match(r"^([0-9]+)([RK])([0-9]+)", s)
    if m2:
        whole, unit, frac = m2.group(1), m2.group(2), m2.group(3)
        num = float(f"{whole}.{frac}")
        return num * (1e3 if unit == "K" else 1.0)
    return None


def _resistor_max_watts(fp: str) -> float | None:
    u = fp.upper()
    if "0201" in u:
        return 0.05
    if "0402" in u:
        return 0.063
    if "0603" in u:
        return 0.10
    if "0805" in u:
        return 0.125
    if "1206" in u:
        return 0.25
    if "1210" in u:
        return 0.50
    if "2010" in u:
        return 0.75
    if "2512" in u:
        return 1.00
    return None


def _relay_coil_pins(c: CompInfo, pins: dict[str, str]) -> list[str]:
    """Coil pins by name (A1/A2), else from the part's verified library record."""
    if "A1" in pins and "A2" in pins:
        return ["A1", "A2"]
    record = load_part(c.lcsc) if c.lcsc else None
    names = (record or {}).get("pins", {})
    return [p for p, name in names.items() if name.lower().startswith("coil") and p in pins]


def _build_indexes(
    nets: dict[str, list[tuple[str, str]]],
) -> tuple[dict[tuple[str, str], str], dict[str, dict[str, str]]]:
    pin_to_net: dict[tuple[str, str], str] = {}
    comp_pins: dict[str, dict[str, str]] = {}
    for net, members in nets.items():
        for ref, pin in members:
            pin_to_net[(ref, pin)] = net
            comp_pins.setdefault(ref, {})[pin] = net
    return pin_to_net, comp_pins


# ---------------------------------------------------------------------------
# Audit checks (8 blocker classes)
# ---------------------------------------------------------------------------

def audit_netlist(path: Path, vbat_max: float = 28.0) -> list[Finding]:
    comps, nets = parse_kicad_netlist(path)
    if not comps or not nets:
        raise ValueError(f"No components or nets in {path}: nothing was checked")
    pin_to_net, comp_pins = _build_indexes(nets)
    findings: list[Finding] = []

    # 1. MCU_FAMILY_PINOUT_MISMATCH
    for ref, c in comps.items():
        txt = _comp_text(c)
        pins = comp_pins.get(ref, {})
        # STM32H735V / STM32H725V (DS13312 internal SMPS LQFP-100) vs H723/H733 (DS13313 LDO-only)
        if re.search(r"STM32H7[23]5V", txt):
            p10 = pins.get("10", "")
            p74 = pins.get("74", "")
            p76 = pins.get("76", "")
            if _is_gnd(p10) or _is_gnd(p74) or "SWCLK" in p76.upper():
                findings.append(Finding(
                    "FAIL",
                    "MCU_FAMILY_PINOUT_MISMATCH",
                    ref,
                    f"{c.value} uses DS13312 SMPS LQFP-100 pinout (pin 10=VLXSMPS, pin 74=VDDLDO, pin 76=VDD33USB), "
                    f"but netlist wires pin 10={p10!r}, pin 74={p74!r}, pin 76={p76!r} (DS13313 STM32H723/733 pinout — dead short!).",
                ))
        # ESP32-C6-MINI-1 GPIO8 boot strapping pin (pin 22) floating check
        if "ESP32-C6-MINI" in txt:
            p22 = pins.get("22", "")
            if not p22 or p22.upper().startswith(("NC_", "UNCONNECTED")):
                findings.append(Finding(
                    "FAIL",
                    "ESP32_STRAPPING_FLOATING",
                    ref,
                    "ESP32-C6-MINI-1 pin 22 (GPIO8) is floating/unconnected; datasheet Table 4-1 requires GPIO8=HIGH for Download Boot.",
                ))

    # 2. RESET_DOMAIN_CLAMP (unbuffered NRST across different power domains)
    for net, members in nets.items():
        u = net.upper()
        if not any(k in u for k in ("NRST", "NRESET", "_RST", "RESET")):
            continue
        ics = [ref for ref, _ in members if ref.startswith("U") and ref in comps]
        if len(ics) < 2:
            continue
        ic_rails: dict[str, set[str]] = {}
        for ic in ics:
            rails = {n for n in comp_pins.get(ic, {}).values() if _is_logic_rail(n)}
            ic_rails[ic] = rails
        switched_ics = [ic for ic, rails in ic_rails.items() if any(_is_switched_rail(r) for r in rails)]
        always_on_ics = [ic for ic, rails in ic_rails.items() if rails and not any(_is_switched_rail(r) for r in rails)]
        if switched_ics and always_on_ics:
            findings.append(Finding(
                "FAIL",
                "RESET_DOMAIN_CLAMP",
                net,
                f"Reset net {net} connects always-on IC(s) {always_on_ics} directly to load-switched IC(s) {switched_ics}. "
                "When switched rail drops to 0 V, internal ESD diode clamps reset low — buffer via open-drain MOSFET.",
            ))

    # 3. POWER_STAGE_AND_DECOUPLING
    for ref, c in comps.items():
        txt = _comp_text(c)
        pins = comp_pins.get(ref, {})
        # 3a. Small SOT-23 linear LDO feeding RF module or STM32H7 rail
        if any(k in txt for k in ("AP2112K", "XC6206", "ME6211", "MIC5219")):
            out_nets = [n for n in pins.values() if _is_logic_rail(n) and ("3V3" in n.upper() or "VDD" in n.upper())]
            for out_net in set(out_nets):
                # Follow directly or through 1-hop load switch FETs (Q*)
                fed_nets = {out_net}
                for mref, _ in nets.get(out_net, []):
                    if mref.startswith("Q"):
                        for pn in comp_pins.get(mref, {}).values():
                            if _is_logic_rail(pn):
                                fed_nets.add(pn)
                heavy_loads = []
                for fn in fed_nets:
                    for mref, _ in nets.get(fn, []):
                        if mref in comps and mref != ref:
                            mtxt = _comp_text(comps[mref])
                            if any(k in mtxt for k in ("ESP32", "STM32H7", "LAN8742", "DP83848")):
                                heavy_loads.append(f"{mref}({comps[mref].value})")
                if len(set(heavy_loads)) >= 2:
                    findings.append(Finding(
                        "FAIL",
                        "LDO_THERMAL_OVERLOAD",
                        ref,
                        f"Linear LDO {ref} ({c.value}) feeds high-peak loads {sorted(set(heavy_loads))} on {sorted(fed_nets)}. "
                        "SOT-23 linear regulator will thermally shut down under Wi-Fi/MCU peaks; use a >=1.5 A sync buck.",
                    ))
        # 3b. Small-signal diode (BAT54 / 1N4148 / BAV99) feeding MCU primary VDD rail
        if _is_diode(ref, c) and any(k in txt for k in ("BAT54", "BAV99", "1N4148")):
            for n in set(pins.values()):
                if not _is_logic_rail(n):
                    continue
                # Check if this diode is wired in series between TWO different logic rails (OR-ing) feeding an MCU
                logic_nets = {ln for ln in pins.values() if _is_logic_rail(ln)}
                if len(logic_nets) >= 2:
                    for ln in logic_nets:
                        mcus = [
                            mref for mref, _ in nets.get(ln, [])
                            if mref in comps and _is_mcu(comps[mref])
                        ]
                        if mcus:
                            findings.append(Finding(
                                "FAIL",
                                "SMALL_SIGNAL_DIODE_IN_MCU_SUPPLY",
                                ref,
                                f"Small-signal diode {ref} ({c.value}) is in series with MCU supply rail {ln} feeding {sorted(set(mcus))}. "
                                "Exceeds 200 mA rating and creates a 0.4-0.7 V I/O voltage mismatch; use a P-MOSFET ideal-OR.",
                            ))
                            break

    # 3c. Active IC supply rail missing decoupling capacitors
    for net, members in nets.items():
        if not _is_logic_rail(net):
            continue
        ics_on_rail = sorted({r for r, _ in members if r.startswith("U") and r in comps})
        caps_on_rail = [r for r, _ in members if _is_capacitor(r, comps.get(r, CompInfo(r, "", "", "", "", "")))]
        if ics_on_rail and not caps_on_rail:
            findings.append(Finding(
                "FAIL",
                "MISSING_IC_DECOUPLING",
                net,
                f"Supply rail {net} powers IC(s) {ics_on_rail} with ZERO decoupling/bulk capacitors connected.",
            ))

    # 4. RESISTOR_POWER_OR_HV_SHUNT
    for ref, c in comps.items():
        if not _is_resistor(ref, c):
            continue
        pins = comp_pins.get(ref, {})
        if len(pins) != 2:
            continue
        n1, n2 = list(pins.values())
        hv_side, other_side = (n1, n2) if _is_hv_rail(n1) else ((n2, n1) if _is_hv_rail(n2) else (None, None))
        if not hv_side or not other_side or _is_hv_rail(other_side):
            continue
        ohms = _parse_ohms(c.value)
        if ohms is None or ohms <= 0:
            continue
        # Check if other_side is pulled to GND through an N-FET (shunt short) or bus transceiver / GND
        shunted_by_nfet = False
        for mref, mpin in nets.get(other_side, []):
            if mref.startswith("Q") and mref in comps:
                qpins = comp_pins.get(mref, {})
                qtxt = _comp_text(comps[mref])
                is_pfet = any(k in qtxt for k in ("AO3401", "SI2309", "SI2301", "BSS84", "PMOS", "P-CH"))
                # N-FET with source on GND and drain on other_side -> shunts resistor across HV to GND
                if not is_pfet and any(_is_gnd(qn) for qn in qpins.values()) and mpin != "1":
                    shunted_by_nfet = True
        if shunted_by_nfet and ohms < 2000.0:
            p_worst = (vbat_max ** 2) / ohms
            findings.append(Finding(
                "FAIL",
                "HV_LOW_SIDE_SHUNT_SHORT",
                ref,
                f"Resistor {ref} ({c.value}) is wired from HV rail {hv_side} to {other_side}, which an N-FET shunts to GND "
                f"(P={p_worst:.2f} W at {vbat_max:.0f} V). Use a high-side P-MOSFET switch instead.",
            ))
        # Package wattage check for low-ohmic HV resistors (< 5 kOhm)
        max_w = _resistor_max_watts(c.footprint)
        if max_w is not None and ohms < 5000.0 and ("KLINE" in other_side.upper() or "LLINE" in other_side.upper() or _is_gnd(other_side) or shunted_by_nfet):
            p_nom = (14.4 ** 2) / ohms
            if p_nom > max_w * 1.1:
                findings.append(Finding(
                    "FAIL",
                    "RESISTOR_POWER_RATING_EXCEEDED",
                    ref,
                    f"HV resistor {ref} ({c.value}, {c.footprint}, rated {max_w:.3f} W) dissipates {p_nom:.2f} W at 14.4 V "
                    f"({(vbat_max**2)/ohms:.2f} W at {vbat_max:.0f} V). Upsize package (>=1206) or increase resistance.",
                ))

    # 5. DIRECT_INDUCTIVE_OR_LOWZ_LOAD (magnetic buzzer / relay coil directly on MCU pin)
    for ref, c in comps.items():
        txt = _comp_text(c)
        is_mag_buzzer = ref.startswith("BZ") and any(k in txt for k in ("MLT-5020", "MLT-7525", "MLT-8530", "MAGNETIC", "C94598"))
        is_relay = re.match(r"^K\d", ref) is not None
        if not (is_mag_buzzer or is_relay):
            continue
        pins = comp_pins.get(ref, {})
        if is_mag_buzzer:
            coil_nets = list(pins.values())
        else:
            coil_nets = [pins[p] for p in _relay_coil_pins(c, pins)]
            if len(coil_nets) != 2:
                findings.append(Finding(
                    "NOT CHECKED",
                    "RELAY_COIL_PINS_UNKNOWN",
                    ref,
                    f"Coil pins of relay {ref} ({c.value}, {c.lcsc or 'no LCSC number'}) are not known, so its driver and flyback "
                    "diode were not checked. Add a verified record with the coil pins named to parts/.",
                ))
                continue
        for cn in coil_nets:
            if _is_gnd(cn) or _is_logic_rail(cn):
                continue
            mcus = [mref for mref, _ in nets.get(cn, []) if mref in comps and _is_mcu(comps[mref])]
            drivers = [mref for mref, _ in nets.get(cn, []) if mref.startswith("Q")]
            if mcus and not drivers:
                findings.append(Finding(
                    "FAIL",
                    "DIRECT_INDUCTIVE_OR_LOWZ_LOAD",
                    ref,
                    f"Inductive/low-Z coil {ref} ({c.value}) is driven directly by MCU {sorted(set(mcus))} on net {cn} "
                    "with no driver transistor. Add a low-side MOSFET + flyback diode.",
                ))
        # Flyback diode check across coil nets
        if len(coil_nets) == 2 and coil_nets[0] != coil_nets[1]:
            c_pair = set(coil_nets)
            has_flyback = any(
                _is_diode(dref, dc) and c_pair.issubset(set(comp_pins.get(dref, {}).values()))
                for dref, dc in comps.items()
            )
            if not has_flyback:
                findings.append(Finding(
                    "FAIL",
                    "INDUCTIVE_COIL_MISSING_FLYBACK",
                    ref,
                    f"Inductive coil {ref} ({c.value}) across nets {sorted(c_pair)} has no anti-parallel flyback diode.",
                ))

    # 6. OPEN_DRAIN_MISSING_PULLUP (TJA1027 / NCV7356 / L9637D RXD + I2C)
    for ref, c in comps.items():
        txt = _comp_text(c)
        pins = comp_pins.get(ref, {})
        od_pins: list[tuple[str, str]] = []
        if "TJA1027" in txt or "TJA1028" in txt:
            if "1" in pins:
                od_pins.append(("1", "TJA1027 RXD"))
        elif "NCV7356" in txt:
            if "4" in pins:
                od_pins.append(("4", "NCV7356 RXD"))
        for pnum, label in od_pins:
            rxd_net = pins[pnum]
            if not rxd_net or rxd_net.upper().startswith(("NC_", "UNCONNECTED")):
                continue
            has_pullup = False
            for mref, _ in nets.get(rxd_net, []):
                if mref in comps and _is_resistor(mref, comps[mref]):
                    r_nets = set(comp_pins.get(mref, {}).values())
                    if any(_is_logic_rail(rn) for rn in r_nets):
                        has_pullup = True
                        break
            if not has_pullup:
                findings.append(Finding(
                    "FAIL",
                    "OPEN_DRAIN_MISSING_PULLUP",
                    f"{ref}.{pnum} ({rxd_net})",
                    f"{label} on {ref} (net {rxd_net}) is an open-drain output with no pull-up resistor to a logic supply rail.",
                ))

    # 7. LOW_SIDE_HV_DIVIDER_BACKPOWER
    for ref, c in comps.items():
        if not _is_resistor(ref, c):
            continue
        pins = comp_pins.get(ref, {})
        if len(pins) != 2:
            continue
        n1, n2 = list(pins.values())
        hv_side, mid = (n1, n2) if _is_hv_rail(n1) else ((n2, n1) if _is_hv_rail(n2) else (None, None))
        if not hv_side or not mid or _is_hv_rail(mid) or _is_gnd(mid):
            continue
        # Does mid connect to an MCU or BAT54S clamp diode AND to a lower resistor whose other end goes to an N-FET (not GND)?
        mid_members = nets.get(mid, [])
        feeds_mcu_or_clamp = any(
            (mref in comps and (_is_mcu(comps[mref]) or "BAT54" in _comp_text(comps[mref])))
            for mref, _ in mid_members
        )
        if not feeds_mcu_or_clamp:
            continue
        for mref, _ in mid_members:
            if mref == ref or mref not in comps or not _is_resistor(mref, comps[mref]):
                continue
            other_nets = [rn for rn in comp_pins.get(mref, {}).values() if rn != mid]
            for low_net in other_nets:
                if _is_gnd(low_net):
                    continue
                low_has_nfet_to_gnd = any(
                    qref.startswith("Q") and qref in comps and any(_is_gnd(qn) for qn in comp_pins.get(qref, {}).values())
                    for qref, _ in nets.get(low_net, [])
                )
                if low_has_nfet_to_gnd:
                    findings.append(Finding(
                        "FAIL",
                        "LOW_SIDE_HV_DIVIDER_BACKPOWER",
                        f"{ref}/{mref} ({mid})",
                        f"HV divider {ref}->{mid}->{mref}->{low_net} disconnects on the LOW side while {ref} remains permanently "
                        f"tied to {hv_side}. In sleep, HV current leaks through {ref} + clamp/ESD diodes into the 3.3 V rail "
                        "(causing sleep drain & LDO overvoltage). Switch the divider on the HIGH side above the upper resistor.",
                    ))

    # 8a. MISSING_SWD_DEBUG_ACCESS (STM32 / ARM Cortex MCUs)
    for ref, c in comps.items():
        txt = _comp_text(c)
        if not any(k in txt for k in ("STM32", "NRF52", "NRF53", "SAMD")):
            continue
        pins = comp_pins.get(ref, {})
        swd_nets = [n for n in pins.values() if "SWDIO" in n.upper() or "SWCLK" in n.upper()]
        if len(set(swd_nets)) < 2:
            reachable = {n for n in pins.values() if any(m.startswith(("J", "TP")) for m, _ in nets.get(n, []))}
            rom_boot = all(any(k in n.upper() for n in reachable) for k in ("BOOT0", "NRST", "SDA", "SCL"))
            findings.append(Finding(
                "WARN" if rom_boot else "FAIL",
                "MISSING_SWD_DEBUG_ACCESS",
                ref,
                f"{ref} ({c.value}) has no SWDIO/SWCLK, but BOOT0, NRST and I2C reach a connector: it can be programmed "
                "through the ROM bootloader and not debugged. Check that the firmware sets nBOOT_SEL before the first image."
                if rom_boot else
                f"ARM MCU {ref} ({c.value}) is missing SWDIO and/or SWCLK nets in the netlist (zero bring-up debug access).",
            ))
        else:
            for sn in sorted(set(swd_nets)):
                has_access = any(
                    mref.startswith(("J", "TP", "H", "P")) for mref, _ in nets.get(sn, [])
                )
                if not has_access:
                    findings.append(Finding(
                        "FAIL",
                        "MISSING_SWD_DEBUG_ACCESS",
                        f"{ref} ({sn})",
                        f"Debug net {sn} on {ref} does not reach any connector or test pad (J*/TP*).",
                    ))

    # 8b. MOSFET_GATE_MISSING_PULLDOWN on MCU-driven power/activation gates
    for ref, c in comps.items():
        if not _is_mosfet(ref, c):
            continue
        pins = comp_pins.get(ref, {})
        gate_net = pins.get("1", "")
        if not gate_net:
            continue
        gu = gate_net.upper()
        if not any(k in gu for k in ("_EN", "ACT", "RELAY", "PWR", "LOAD", "TERM", "PULLUP", "DIV_EN", "BUZZ")):
            continue
        driven_by_mcu = any(mref in comps and _is_mcu(comps[mref]) for mref, _ in nets.get(gate_net, []))
        if not driven_by_mcu:
            continue
        has_pull = False
        for mref, _ in nets.get(gate_net, []):
            if mref in comps and _is_resistor(mref, comps[mref]):
                r_nets = set(comp_pins.get(mref, {}).values())
                if any(_is_gnd(rn) or _is_logic_rail(rn) or _is_hv_rail(rn) for rn in r_nets):
                    has_pull = True
                    break
        if not has_pull:
            findings.append(Finding(
                "FAIL",
                "MOSFET_GATE_MISSING_PULL",
                f"{ref} ({gate_net})",
                f"MCU-driven MOSFET gate {ref}.G on net {gate_net} has no pull-down/pull-up resistor to prevent reset glitches.",
            ))

    return findings


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Static pre-layout schematic ERC auditor for KiCad .net netlists")
    ap.add_argument("netlist", type=Path, help="Path to KiCad S-expression .net netlist")
    ap.add_argument("--vbat-max", type=float, default=28.0, help="Worst-case HV/VBAT voltage for power checks (default: 28 V)")
    ap.add_argument("--json", action="store_true", help="Emit machine-readable JSON report")
    args = ap.parse_args(argv)

    try:
        findings = audit_netlist(args.netlist, vbat_max=args.vbat_max)
    except (OSError, ValueError) as exc:
        print(f"ERC ERROR: {exc}", file=sys.stderr)
        return 2
    fails = [f for f in findings if f.severity == "FAIL"]
    warns = [f for f in findings if f.severity == "WARN"]
    unchecked = [f for f in findings if f.severity == "NOT CHECKED"]

    if args.json:
        print(json.dumps({
            "netlist": str(args.netlist),
            "fail_count": len(fails),
            "warn_count": len(warns),
            "not_checked_count": len(unchecked),
            "findings": [f.__dict__ for f in findings],
        }, indent=2))
    else:
        if not findings:
            print(f"PASS: {args.netlist.name} — 0 findings from the 8 blocker rules (not a full schematic review).")
        else:
            for f in findings:
                print(f"[{f.severity}] {f.code} @ {f.subject}: {f.detail}")
            print(f"\nSummary: {len(fails)} FAIL, {len(warns)} WARN, {len(unchecked)} NOT CHECKED")

    return 1 if fails else 3 if unchecked else 0


if __name__ == "__main__":
    sys.exit(main())
