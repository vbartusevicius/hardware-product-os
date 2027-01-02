#!/usr/bin/env python3
"""One consolidated parts order for hand-soldering several projects: a file to upload per shop.

Reads live LCSC prices and stock. Never submits anything. Python 3.9+ standard library only.

Usage:
    python3 scripts/hand_solder_order.py --sets 1 --choices choices.csv --usd-eur 0.94 \
        --out order/ /path/to/repo1 /path/to/repo2 ...
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import re
import sys
import time
import urllib.request
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from portfolio_procure import LCSC_RE, ProjectScan, build_consolidated_boms, eu_landed_cost_eur, scan_project

LCSC_DETAIL_URL = "https://wmsc.lcsc.com/ftps/wm/product/detail?productCode="
LCSC = "LCSC"
CHOICE_COLUMNS = {"Part", "Shop", "Order number", "Pieces per part", "Unit EUR (est.)", "Reason"}
SPARES_BELOW_USD = 0.10
MIN_SPARES = 2
SPARES_SHARE = 0.10


@dataclass(frozen=True)
class Offer:
    mpn: str
    description: str
    category: str
    stock: int
    minimum: int
    multiple: int
    breaks: tuple[tuple[int, float], ...]


@dataclass(frozen=True)
class Choice:
    part: str
    shop: str
    order_number: str
    pieces_per_part: int
    unit_eur: float
    reason: str
    minimum: int = 1
    same_part: bool = False


@dataclass
class Line:
    order_number: str
    needed: int = 0
    projects: set[str] = field(default_factory=set)
    used_for: list[str] = field(default_factory=list)
    unit_eur: float = 0.0
    minimum: int = 1

    @property
    def ordered(self) -> int:
        return max(self.needed, self.minimum)


Lookup = Callable[[str], "Offer | None"]


def fetch_offer(code: str) -> Offer | None:
    """Return the live offer, or None when LCSC does not sell the part."""
    request = urllib.request.Request(LCSC_DETAIL_URL + code, headers={"User-Agent": "Mozilla/5.0"})
    for attempt in range(3):
        try:
            with urllib.request.urlopen(request, timeout=20) as response:
                result = json.load(response).get("result")
            break
        except (OSError, ValueError) as error:
            if attempt == 2:
                raise RuntimeError(f"LCSC did not answer for {code}: {error}") from error
            time.sleep(1 + attempt)
    if not result or not result.get("productPriceList"):
        return None
    return Offer(
        mpn=result.get("productModel") or "",
        description=result.get("productIntroEn") or "",
        category=(result.get("parentCatalogList") or [{}])[0].get("catalogNameEn") or "Unknown",
        stock=result.get("stockNumber") or 0,
        minimum=max(result.get("minBuyNumber") or 1, 1),
        multiple=max(result.get("split") or 1, 1),
        breaks=tuple(sorted((int(p["ladder"]), float(p["usdPrice"])) for p in result["productPriceList"])),
    )


def unit_price(offer: Offer, quantity: int) -> float:
    return next((usd for start, usd in reversed(offer.breaks) if start <= quantity), offer.breaks[0][1])


def with_spares(offer: Offer, needed: int) -> int:
    if offer.breaks[0][1] >= SPARES_BELOW_USD:
        return needed
    return needed + max(MIN_SPARES, math.ceil(needed * SPARES_SHARE))


def cheapest_quantity(offer: Offer, wanted: int) -> int | None:
    """Return the quantity with the lowest line total: the next price break can cost less."""
    options = {
        math.ceil(max(wanted, offer.minimum, start) / offer.multiple) * offer.multiple for start, _ in offer.breaks
    }
    in_stock = [quantity for quantity in options if quantity <= offer.stock]
    return min(in_stock, key=lambda quantity: (quantity * unit_price(offer, quantity), quantity), default=None)


def _yes(text: str, file_name: str) -> bool:
    answer = text.strip().lower()
    if answer not in ("", "yes"):
        raise ValueError(f"{file_name}: 'Same part' is {text!r}, expected yes or empty")
    return answer == "yes"


def read_choices(path: Path | None) -> list[Choice]:
    if path is None:
        return []
    with path.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        missing = CHOICE_COLUMNS - set(reader.fieldnames or [])
        if missing:
            raise ValueError(f"{path.name} has no column {', '.join(sorted(missing))}")
        choices = [
            Choice(
                part=row["Part"].strip(),
                shop=row["Shop"].strip(),
                order_number=row["Order number"].strip(),
                pieces_per_part=int(row["Pieces per part"] or 1),
                unit_eur=float(row["Unit EUR (est.)"] or 0),
                reason=row["Reason"].strip(),
                minimum=int(row.get("Minimum order") or 1),
                same_part=_yes(row.get("Same part") or "", path.name),
            )
            for row in reader
        ]
    for choice in choices:
        if not (choice.part and choice.shop and choice.order_number and choice.pieces_per_part > 0 and choice.minimum > 0):
            raise ValueError(f"{path.name}: incomplete choice {choice}")
    return choices


def assign_shops(
    lcsc_rows: list[dict[str, str]], other_rows: list[dict[str, str]], choices: list[Choice]
) -> tuple[dict[str, dict[str, Line]], list[str]]:
    """Return the lines per shop, and the parts that have no shop."""
    shops: dict[str, dict[str, Line]] = defaultdict(dict)
    without_shop: list[str] = []
    used: set[Choice] = set()

    def add(choice: Choice, quantity: int, projects: str, used_for: str) -> None:
        line = shops[choice.shop].setdefault(choice.order_number, Line(choice.order_number))
        line.needed += quantity * choice.pieces_per_part
        line.projects.update(projects.split(";"))
        line.used_for.append(used_for)
        line.unit_eur = max(line.unit_eur, choice.unit_eur)
        line.minimum = max(line.minimum, choice.minimum)

    for row in lcsc_rows:
        code = row["LCSC Part Number"]
        found = choices_for(code, choices)
        used.update(found)
        for choice in found:
            add(choice, int(row["Quantity"]), row["Projects"], row["Description"])
    for row in other_rows:
        found = choices_for(row["Part"], choices)
        used.update(found)
        if not found:
            without_shop.append(f"{row['Qty']}x {row['Part']}")
        for choice in found:
            add(choice, int(row["Qty"]), row["Projects"], row["Part"])

    unused = [c.part for c in choices if c not in used]
    if unused:
        raise ValueError("choices that match no part: " + ", ".join(unused))
    return dict(shops), without_shop


def _read(path: str) -> list[dict[str, str]]:
    with Path(path).open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def _write(path: Path, header: list[str], rows: list[list[object]]) -> None:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(header)
        writer.writerows(rows)


def write_lcsc(
    lines: dict[str, Line], lookup: Lookup, usd_eur: float, out_dir: Path
) -> tuple[float, set[str], list[str]]:
    """Write the LCSC files. Return the goods total in EUR, the customs categories and the problems."""
    with ThreadPoolExecutor(5) as pool:
        offers = dict(zip(lines, pool.map(lookup, lines)))
    upload: list[list[object]] = []
    details: list[list[object]] = []
    categories: set[str] = set()
    problems: list[str] = []
    total_usd = 0.0
    for code, line in sorted(lines.items()):
        offer = offers[code]
        if offer is None:
            problems.append(f"{code} ({line.used_for[0]}): not sold at LCSC")
            continue
        quantity = cheapest_quantity(offer, with_spares(offer, line.needed)) or cheapest_quantity(offer, line.needed)
        if quantity is None:
            problems.append(f"{code} {offer.mpn} ({line.used_for[0]}): need {line.needed}, stock {offer.stock}")
            continue
        price = unit_price(offer, quantity)
        total_usd += quantity * price
        categories.add(offer.category)
        projects = ";".join(sorted(line.projects))
        upload.append([quantity, code, offer.mpn, offer.description or line.used_for[0]])
        details.append(
            [code, offer.mpn, line.needed, quantity, offer.stock, price, round(quantity * price, 2), offer.category, projects]
        )
    _write(out_dir / "upload_lcsc.csv", ["Quantity", "LCSC Part Number", "Manufacture Part Number", "Description"], upload)
    _write(
        out_dir / "lcsc_details.csv",
        ["LCSC Part Number", "MPN", "Needed", "Ordered", "Stock", "Unit USD", "Total USD", "Customs category", "Projects"],
        details,
    )
    return total_usd * usd_eur, categories, problems


def write_other_shop(shop: str, lines: dict[str, Line], out_dir: Path) -> float:
    rows: list[list[object]] = [
        [line.order_number, line.ordered, ";".join(sorted(line.projects)), line.unit_eur or ""]
        for line in sorted(lines.values(), key=lambda item: item.order_number)
    ]
    name = re.sub(r"[^a-z0-9]+", "_", shop.lower()).strip("_")
    _write(out_dir / f"upload_{name}.csv", ["Part Number", "Quantity", "Customer Reference", "Unit EUR (est.)"], rows)
    return sum(line.ordered * line.unit_eur for line in lines.values())


def choices_for(part: str, choices: list[Choice]) -> list[Choice]:
    if LCSC_RE.match(part):
        return [c for c in choices if c.part == part] or [Choice(part, LCSC, part, 1, 0.0, "")]
    return [c for c in choices if not LCSC_RE.match(c.part) and part.startswith(c.part)]


def write_where_used(scans: list[ProjectScan], choices: list[Choice], out_dir: Path) -> None:
    """Write one row per board position, so that every ordered part can be traced to its place."""
    rows: list[list[object]] = []
    for scan in scans:
        for row in _read(scan.order_lcsc) if scan.order_lcsc else []:
            code = row["LCSC Part Number"]
            text = row["Designators"]
            off_board = text.startswith("off-board:")
            for position in [text] if off_board else text.split():
                board, separator, designator = position.partition(":")
                if not separator:
                    raise ValueError(f"{scan.name}: {code} has the position {position!r}, expected board:designator")
                for choice in choices_for(code, choices):
                    replaced = "" if choice.order_number == code else "same part, other shop" if choice.same_part else "yes"
                    rows.append(
                        [scan.name, board, designator, row["Quantity"] if off_board else 1, row["Value"], row["Footprint"], row["Manufacturer Part Number"],
                         code, choice.shop, choice.order_number, replaced, choice.reason]
                    )
        for row in _read(scan.order_elsewhere) if scan.order_elsewhere else []:
            for choice in choices_for(row["Part"], choices):
                rows.append(
                    [scan.name, "", row["Item"], row["Quantity"], "", "", row["Part"], "", choice.shop, choice.order_number, "", choice.reason]
                )
    header = ["Project", "Board", "Designator", "Quantity", "Value", "Footprint", "Original part", "Original LCSC",
              "Shop", "Ordered part", "Replaced", "Reason"]
    _write(out_dir / "where_used.csv", header, rows)
    _write(out_dir / "replacements.csv", header, [row for row in rows if row[10]])


def build_order(
    repos: list[Path], sets: int, choices: list[Choice], usd_eur: float, shipping_eur: float, out_dir: Path, lookup: Lookup
) -> dict[str, object]:
    pack = out_dir / "pack"
    scans = [scan_project(repo, pack) for repo in repos]
    merged = build_consolidated_boms(scans, sets, 0.0, pack)
    shops, without_shop = assign_shops(
        _read(str(merged["lcsc_combined_csv"])), _read(str(merged["external_consolidated_csv"])), choices
    )
    write_where_used(scans, choices, out_dir)
    goods, categories, problems = write_lcsc(shops.pop(LCSC, {}), lookup, usd_eur, out_dir)
    other_lines = [line for lines in shops.values() for line in lines.values()]
    summary: dict[str, object] = {
        "sets": sets,
        "lcsc_customs_categories": sorted(categories),
        "lcsc": eu_landed_cost_eur(
            goods, shipping_eur, category="components", region="CN_DAP", customs_lines=len(categories)
        ),
        "other_shops_eur_est": {
            shop: round(write_other_shop(shop, lines, out_dir), 2) for shop, lines in sorted(shops.items())
        },
        "other_shops_without_price": sorted(line.order_number for line in other_lines if not line.unit_eur),
        "problems": problems + [f"no shop chosen: {part}" for part in without_shop],
    }
    (out_dir / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("repos", nargs="+", type=Path)
    parser.add_argument("--sets", type=int, default=1, help="complete sets of every project (default: 1)")
    parser.add_argument("--choices", type=Path, help="CSV with replacements, and a shop for each part LCSC does not sell")
    parser.add_argument("--usd-eur", type=float, required=True, help="EUR for one USD today")
    parser.add_argument("--shipping-eur", type=float, default=20.0, help="LCSC shipping (default 20 is an estimate)")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    if args.sets < 1 or args.usd_eur <= 0:
        parser.error("--sets and --usd-eur must be positive")
    for repo in args.repos:
        if not repo.is_dir():
            parser.error(f"no such folder: {repo}")
    args.out.mkdir(parents=True, exist_ok=True)
    try:
        summary = build_order(
            [repo.resolve() for repo in args.repos],
            args.sets,
            read_choices(args.choices),
            args.usd_eur,
            args.shipping_eur,
            args.out,
            fetch_offer,
        )
    except (ValueError, RuntimeError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 2
    print(json.dumps(summary, indent=2))
    return 1 if summary["problems"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
