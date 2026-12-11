#!/usr/bin/env python3
"""Quantitative README.md cognitive-load, landing-page, and integrity auditor.

Pure stdlib (zero third-party dependencies). Inspects any repository's README.md
against proven mini-landing-page criteria distilled from top GitHub READMEs:
- Above-the-fold clarity (H1, hero visual proof, badge discipline, quick nav)
- Cognitive-load hygiene (walls of text, progressive disclosure, visual rhythm)
- Frictionless try-it / quickstart path
- Dark/light theme craft (<picture prefers-color-scheme>) and alt text
- Structural integrity (broken local links/images, broken #anchors, heading skips)
- Hardware-product honesty (flags unverified certification/readiness claims when
  product/state.yaml reports physical_units_built == 0)
- Repo visual-asset discovery (surfaces unused screenshots/renders/diagrams)
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import urllib.parse
from pathlib import Path

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".svg"}
SKIP_DIRS = {
    ".git",
    ".venv",
    "venv",
    "node_modules",
    "__pycache__",
    ".pytest_cache",
    "dist",
    "build",
    "target",
    ".pio",
    ".mypy_cache",
}
BADGE_HOST_RE = re.compile(
    r"(img\.shields\.io|badgen\.net|badge\.fury\.io|codecov\.io|coveralls\.io|"
    r"actions/workflows/[^\"'\s)]+/badge\.svg|/badges?/|shields\.io)",
    re.IGNORECASE,
)
QUICKSTART_HEADING_RE = re.compile(
    r"\b(quick\s*start|getting\s*started|try\s*it|install|installation|setup|usage|demo|run\s+locally|deploy)\b",
    re.IGNORECASE,
)
ARCH_HEADING_RE = re.compile(
    r"\b(how\s+it\s+works|architecture|design|overview|pipeline|system|components|under\s+the\s+hood)\b",
    re.IGNORECASE,
)
COMMUNITY_HEADING_RE = re.compile(
    r"\b(contribut|license|community|support|faq|roadmap|acknowledg|sponsor)\b",
    re.IGNORECASE,
)
UNVERIFIED_HW_CLAIM_RE = re.compile(
    r"\b(CE\s+certified|FCC\s+certified|UL\s+listed|IP6[78]\s+certified|production[- ]ready|guaranteed\s+to\s+work)\b",
    re.IGNORECASE,
)
QUALIFIER_RE = re.compile(
    r"\b(target|planned|roadmap|goal|not\s+yet|pending|pre-|simulated|aims?\s+for|intended|unverified|draft)\b",
    re.IGNORECASE,
)


def _github_slug(heading_text: str) -> str:
    """Compute a GitHub-flavored Markdown anchor slug for a heading."""
    text = re.sub(r"<[^>]+>", "", heading_text)
    text = re.sub(r"!\[([^\]]*)\]\([^)]+\)", r"\1", text)
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
    text = text.replace("`", "").strip().lower()
    # Keep unicode word chars, spaces, and hyphens; drop other punctuation/emojis
    cleaned = "".join(ch for ch in text if ch.isalnum() or ch in (" ", "-", "_"))
    return re.sub(r" ", "-", cleaned.strip())


def _find_readme(repo_dir: Path, explicit: str | None) -> Path | None:
    if explicit:
        p = Path(explicit)
        if not p.is_absolute():
            p = repo_dir / p
        return p if p.is_file() else None
    for candidate in ("README.md", "readme.md", "Readme.md", "README.MD"):
        p = repo_dir / candidate
        if p.is_file():
            return p
    return None


def _parse_product_state(repo_dir: Path) -> dict[str, object]:
    state_path = repo_dir / "product" / "state.yaml"
    if not state_path.is_file():
        return {"is_hardware_repo": False}
    text = state_path.read_text(encoding="utf-8", errors="replace")
    info: dict[str, object] = {"is_hardware_repo": True}
    for key in ("product_name", "stage", "physical_units_built", "units_sold"):
        m = re.search(rf"^{key}:\s*(.+)$", text, flags=re.MULTILINE)
        if m:
            raw = m.group(1).split("#", 1)[0].strip().strip("\"'")
            if key in ("physical_units_built", "units_sold"):
                try:
                    info[key] = int(raw)
                except ValueError:
                    info[key] = raw
            else:
                info[key] = raw
    return info


def _is_external(target: str) -> bool:
    t = target.strip().lower()
    return (
        t.startswith("http://")
        or t.startswith("https://")
        or t.startswith("mailto:")
        or t.startswith("tel:")
        or t.startswith("data:")
        or t.startswith("javascript:")
    )


def _strip_code_fences(lines: list[str]) -> tuple[list[tuple[int, str]], int, int]:
    """Return non-fenced (1-based line_no, text) pairs plus code/mermaid block counts."""
    outside: list[tuple[int, str]] = []
    in_fence = False
    fence_char = ""
    code_blocks = 0
    mermaid_blocks = 0
    for idx, line in enumerate(lines, start=1):
        stripped = line.lstrip()
        m = re.match(r"^(`{3,}|~{3,})(.*)$", stripped)
        if m:
            marker = m.group(1)[0]
            info_str = m.group(2).strip().lower()
            if not in_fence:
                in_fence = True
                fence_char = marker
                code_blocks += 1
                if info_str.startswith("mermaid"):
                    mermaid_blocks += 1
            elif marker == fence_char:
                in_fence = False
                fence_char = ""
            continue
        if not in_fence:
            outside.append((idx, line))
    return outside, code_blocks, mermaid_blocks


def _discover_repo_visuals(repo_dir: Path, referenced_paths: set[Path]) -> list[str]:
    priority_roots = ("assets", "docs", "images", "img", "screenshots", "renders", "media", ".github")
    found: list[tuple[int, str]] = []
    for path in repo_dir.rglob("*"):
        if not path.is_file():
            continue
        if SKIP_DIRS & set(path.parts):
            continue
        if path.suffix.lower() not in IMAGE_EXTS:
            continue
        resolved = path.resolve()
        if resolved in referenced_paths:
            continue
        rel = path.relative_to(repo_dir).as_posix()
        top = path.relative_to(repo_dir).parts[0] if path.relative_to(repo_dir).parts else ""
        rank = 0 if top in priority_roots else 1
        found.append((rank, rel))
    found.sort(key=lambda item: (item[0], item[1]))
    return [rel for _, rel in found[:25]]


def audit_readme(repo_dir: Path, readme_path: Path) -> dict[str, object]:
    text = readme_path.read_text(encoding="utf-8", errors="replace")
    lines = text.splitlines()
    outside_lines, code_blocks, mermaid_blocks = _strip_code_fences(lines)
    outside_text = "\n".join(line for _, line in outside_lines)
    product_state = _parse_product_state(repo_dir)

    findings: list[dict[str, object]] = []

    def add_finding(severity: str, check: str, message: str, line: int | None = None) -> None:
        item: dict[str, object] = {"severity": severity, "check": check, "message": message}
        if line is not None:
            item["line"] = line
        findings.append(item)

    # 1. Headings & anchor slugs
    headings: list[tuple[int, int, str, str]] = []  # (line, level, text, slug)
    slug_counts: dict[str, int] = {}
    valid_anchors: set[str] = set()

    for line_no, line in outside_lines:
        m = re.match(r"^(#{1,6})\s+(.+?)\s*#*\s*$", line)
        if m:
            level = len(m.group(1))
            htext = m.group(2).strip()
            base_slug = _github_slug(htext)
            count = slug_counts.get(base_slug, 0)
            slug = f"{base_slug}-{count}" if count else base_slug
            slug_counts[base_slug] = count + 1
            headings.append((line_no, level, htext, slug))
            if slug:
                valid_anchors.add(slug)
            continue
        hm = re.search(r"<h([1-6])\b[^>]*>(.*?)</h\1>", line, flags=re.IGNORECASE)
        if hm:
            level = int(hm.group(1))
            htext = re.sub(r"<[^>]+>", "", hm.group(2)).strip()
            base_slug = _github_slug(htext)
            count = slug_counts.get(base_slug, 0)
            slug = f"{base_slug}-{count}" if count else base_slug
            slug_counts[base_slug] = count + 1
            headings.append((line_no, level, htext, slug))
            if slug:
                valid_anchors.add(slug)

    # Also capture explicit HTML id="" / name="" anchors and multi-line <h1>
    has_html_h1 = bool(re.search(r"<h1\b", outside_text, flags=re.IGNORECASE))
    for id_m in re.finditer(r"""\b(?:id|name)=["']([^"']+)["']""", outside_text, flags=re.IGNORECASE):
        valid_anchors.add(id_m.group(1).strip().lower())

    h1_count = sum(1 for _, lvl, _, _ in headings if lvl == 1)
    if h1_count == 0 and has_html_h1:
        h1_count = 1
    if h1_count == 0:
        add_finding("WARN", "MISSING_H1", "No top-level H1 heading (# Title or <h1>) found.")

    prev_level = 0
    for line_no, level, htext, _ in headings:
        if prev_level > 0 and level > prev_level + 1:
            add_finding(
                "WARN",
                "HEADING_SKIP",
                f"Heading level jumps from H{prev_level} to H{level} at '{htext}'.",
                line=line_no,
            )
        prev_level = level

    # 2. Images, badges, dark/light <picture>, alt text, and broken local images
    badges_count = 0
    images_total = 0
    hero_visual_found = False
    hero_visual_above_fold = False
    referenced_local_paths: set[Path] = set()
    local_header_images: list[tuple[int, str]] = []

    picture_dark_light_count = len(
        re.findall(r"prefers-color-scheme:\s*dark", outside_text, flags=re.IGNORECASE)
    )

    def _inspect_image(line_no: int, src: str, alt: str | None, is_source_tag: bool = False) -> None:
        nonlocal badges_count, images_total, hero_visual_found, hero_visual_above_fold
        src = src.strip()
        if not src:
            return
        is_badge = bool(BADGE_HOST_RE.search(src))
        if is_badge:
            if not is_source_tag:
                badges_count += 1
            return

        if not is_source_tag:
            images_total += 1
            hero_visual_found = True
            if line_no <= 55:
                hero_visual_above_fold = True
            if alt is None or not alt.strip():
                add_finding(
                    "WARN",
                    "MISSING_ALT_TEXT",
                    f"Image '{src}' is missing descriptive alt text.",
                    line=line_no,
                )

        if not _is_external(src) and not src.startswith("#"):
            clean = urllib.parse.unquote(src.split("#", 1)[0].split("?", 1)[0])
            target = (readme_path.parent / clean).resolve()
            referenced_local_paths.add(target)
            if line_no <= 40:
                local_header_images.append((line_no, src))
            if not target.exists():
                add_finding(
                    "FAIL",
                    "BROKEN_LOCAL_IMAGE",
                    f"Referenced local image '{src}' does not exist on disk.",
                    line=line_no,
                )

    for line_no, line in outside_lines:
        # Markdown images: ![alt](src "optional title")
        for m in re.finditer(r"!\[([^\]]*)\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)", line):
            _inspect_image(line_no, m.group(2), m.group(1))
        # HTML <img ...>
        for m in re.finditer(r"<img\b([^>]+)>", line, flags=re.IGNORECASE):
            attrs = m.group(1)
            src_m = re.search(r"""\bsrc=["']([^"']+)["']""", attrs, flags=re.IGNORECASE)
            alt_m = re.search(r"""\balt=["']([^"']*)["']""", attrs, flags=re.IGNORECASE)
            if src_m:
                _inspect_image(line_no, src_m.group(1), alt_m.group(1) if alt_m else None)
        # HTML <source srcset="...">
        for m in re.finditer(r"<source\b([^>]+)>", line, flags=re.IGNORECASE):
            attrs = m.group(1)
            ss_m = re.search(r"""\bsrcset=["']([^"']+)["']""", attrs, flags=re.IGNORECASE)
            if ss_m:
                first_src = ss_m.group(1).split(",")[0].strip().split()[0]
                _inspect_image(line_no, first_src, None, is_source_tag=True)

    if mermaid_blocks > 0:
        hero_visual_found = True

    if badges_count > 6:
        add_finding(
            "WARN",
            "BADGE_SOUP",
            f"Found {badges_count} badges (recommended <= 6 high-signal badges to avoid visual noise).",
        )

    if not hero_visual_above_fold:
        if hero_visual_found:
            add_finding(
                "WARN",
                "MISSING_HERO_VISUAL",
                "Visuals exist lower in the README, but no hero image/GIF/render appears above the fold (first 55 lines).",
            )
        else:
            add_finding(
                "WARN",
                "MISSING_HERO_VISUAL",
                "No hero image, screenshot, render, GIF, or Mermaid diagram found — readers see only text.",
            )

    if local_header_images and picture_dark_light_count == 0:
        add_finding(
            "INFO",
            "MISSING_DARK_LIGHT_PICTURE",
            "Header uses a local image without <picture><source media=\"(prefers-color-scheme: dark)\"> theme adaptation.",
            line=local_header_images[0][0],
        )

    # 3. Links, local file resolution, and internal #anchor verification
    links_total = 0
    local_links_checked = 0
    anchors_checked = 0
    doc_linkouts = 0
    quick_nav_links_above_fold = 0

    def _inspect_link(line_no: int, href: str) -> None:
        nonlocal links_total, local_links_checked, anchors_checked, doc_linkouts, quick_nav_links_above_fold
        href = href.strip()
        if not href:
            return
        links_total += 1
        if line_no <= 45 and (href.startswith("#") or href.endswith(".md") or "docs" in href.lower()):
            quick_nav_links_above_fold += 1
        if href.startswith("#"):
            anchors_checked += 1
            anchor = urllib.parse.unquote(href[1:]).strip().lower()
            if anchor and anchor not in valid_anchors and anchor not in ("readme", "top"):
                add_finding(
                    "FAIL",
                    "BROKEN_ANCHOR",
                    f"Internal anchor link '#{anchor}' does not match any heading or HTML id in README.",
                    line=line_no,
                )
            return
        if _is_external(href):
            return
        clean = urllib.parse.unquote(href.split("#", 1)[0].split("?", 1)[0])
        if not clean:
            return
        local_links_checked += 1
        target = (readme_path.parent / clean).resolve()
        if clean.endswith(".md") or clean.startswith("docs/") or "/docs/" in clean:
            doc_linkouts += 1
        if not target.exists():
            add_finding(
                "FAIL",
                "BROKEN_LOCAL_LINK",
                f"Local link '{href}' does not resolve to an existing file or directory.",
                line=line_no,
            )

    for line_no, line in outside_lines:
        # Markdown links excluding images (?<!) not needed: strip images first
        no_imgs = re.sub(r"!\[[^\]]*\]\([^)]+\)", "", line)
        for m in re.finditer(r"\[[^\]]+\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)", no_imgs):
            _inspect_link(line_no, m.group(1))
        for m in re.finditer(r"""<a\b[^>]*\bhref=["']([^"']+)["']""", line, flags=re.IGNORECASE):
            _inspect_link(line_no, m.group(1))

    # 4. Cognitive-load & prose metrics (walls of text, progressive disclosure, tables)
    prose_words = len(re.findall(r"\b\w+\b", re.sub(r"<[^>]+>", " ", outside_text)))
    estimated_read_sec = round((prose_words / 220.0) * 60.0)
    details_blocks = len(re.findall(r"<details\b", outside_text, flags=re.IGNORECASE))
    md_table_rows = sum(1 for _, ln in outside_lines if re.match(r"^\s*\|.*\|\s*$", ln))
    html_tables = len(re.findall(r"<table\b", outside_text, flags=re.IGNORECASE))
    tables_count = html_tables + (1 if md_table_rows >= 3 else 0)

    # Detect walls of text: consecutive plain prose lines > 95 words
    para_lines: list[tuple[int, str]] = []

    def _flush_paragraph() -> None:
        nonlocal para_lines
        if not para_lines:
            return
        start_ln = para_lines[0][0]
        joined = " ".join(t.strip() for _, t in para_lines)
        clean_joined = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", joined)
        clean_joined = re.sub(r"<[^>]+>", " ", clean_joined)
        wcount = len(re.findall(r"\b\w+\b", clean_joined))
        if wcount > 95:
            add_finding(
                "WARN",
                "WALL_OF_TEXT",
                f"Dense prose paragraph ({wcount} words) starting at line {start_ln}; break into bullets, table, or <= 60-word chunks.",
                line=start_ln,
            )
        para_lines = []

    for line_no, line in outside_lines:
        s = line.strip()
        is_structural = (
            not s
            or s.startswith("#")
            or s.startswith(("-", "*", "+", ">", "|", "<", "---", "***", "___"))
            or bool(re.match(r"^\d+\.\s+", s))
            or bool(re.match(r"^\[[^\]]+\]:\s+", s))
        )
        if is_structural:
            _flush_paragraph()
        else:
            para_lines.append((line_no, s))
    _flush_paragraph()

    if prose_words > 1100 and details_blocks == 0 and doc_linkouts < 2:
        add_finding(
            "WARN",
            "NO_PROGRESSIVE_DISCLOSURE",
            f"Long README ({prose_words} words) has 0 <details> collapsible blocks and < 2 link-outs to docs/*.md.",
        )

    # 5. Funnel section presence checks
    has_quickstart = any(QUICKSTART_HEADING_RE.search(ht) for _, _, ht, _ in headings)
    has_architecture = any(ARCH_HEADING_RE.search(ht) for _, _, ht, _ in headings)
    has_community = any(COMMUNITY_HEADING_RE.search(ht) for _, _, ht, _ in headings)
    has_toc = any("table of contents" in ht.lower() or ht.lower() == "contents" for _, _, ht, _ in headings)
    has_quick_nav = quick_nav_links_above_fold >= 3 or has_toc

    if not has_quickstart and code_blocks == 0:
        add_finding(
            "WARN",
            "NO_QUICKSTART_OR_TRY",
            "No Quickstart / Getting Started / Try It / Install section or runnable code example detected.",
        )
    elif not has_quickstart:
        add_finding(
            "WARN",
            "NO_QUICKSTART_OR_TRY",
            "No explicit Quickstart / Getting Started / Install / Usage heading found for first-time visitors.",
        )

    if prose_words > 500 and not has_quick_nav:
        add_finding(
            "INFO",
            "MISSING_QUICK_NAV",
            "README exceeds 500 words without an above-the-fold quick-nav link strip or Table of Contents.",
        )

    # 6. Hardware-product honesty check (when physical_units_built == 0)
    if product_state.get("is_hardware_repo") and product_state.get("physical_units_built") == 0:
        for line_no, line in outside_lines:
            m = UNVERIFIED_HW_CLAIM_RE.search(line)
            if m and not QUALIFIER_RE.search(line):
                add_finding(
                    "FAIL",
                    "UNVERIFIED_HW_CLAIM",
                    f"Unqualified hardware claim '{m.group(0)}' while product/state.yaml reports physical_units_built == 0.",
                    line=line_no,
                )

    # 7. Unused repo visual assets discovery
    unused_assets = _discover_repo_visuals(repo_dir, referenced_local_paths)
    if unused_assets:
        add_finding(
            "INFO",
            "UNUSED_VISUAL_ASSETS",
            f"Found {len(unused_assets)} visual asset(s) in repo not showcased in README (e.g. {', '.join(unused_assets[:3])}).",
        )

    # 8. Deterministic 0-100 score calculation
    deductions = 0
    fail_count = sum(1 for f in findings if f["severity"] == "FAIL")
    deductions += min(45, fail_count * 15)

    counts_by_check: dict[str, int] = {}
    for f in findings:
        ck = str(f["check"])
        counts_by_check[ck] = counts_by_check.get(ck, 0) + 1

    deductions += 12 if counts_by_check.get("MISSING_HERO_VISUAL") else 0
    deductions += 12 if counts_by_check.get("NO_QUICKSTART_OR_TRY") else 0
    deductions += 8 if counts_by_check.get("BADGE_SOUP") else 0
    deductions += min(15, counts_by_check.get("WALL_OF_TEXT", 0) * 5)
    deductions += 8 if counts_by_check.get("NO_PROGRESSIVE_DISCLOSURE") else 0
    deductions += min(8, counts_by_check.get("HEADING_SKIP", 0) * 4)
    deductions += min(9, counts_by_check.get("MISSING_ALT_TEXT", 0) * 3)
    deductions += 6 if counts_by_check.get("MISSING_H1") else 0
    deductions += 3 if counts_by_check.get("MISSING_QUICK_NAV") else 0
    deductions += 2 if counts_by_check.get("MISSING_DARK_LIGHT_PICTURE") else 0

    score = max(0, min(100, 100 - deductions))
    if score >= 90:
        grade = "A"
    elif score >= 75:
        grade = "B"
    elif score >= 60:
        grade = "C"
    elif score >= 45:
        grade = "D"
    else:
        grade = "F"

    verdict = "PASS" if fail_count == 0 else "FAIL"

    return {
        "repo": str(repo_dir),
        "readme": str(readme_path.relative_to(repo_dir)) if readme_path.is_relative_to(repo_dir) else str(readme_path),
        "score": score,
        "grade": grade,
        "verdict": verdict,
        "metrics": {
            "lines": len(lines),
            "words": prose_words,
            "estimated_read_sec": estimated_read_sec,
            "headings": len(headings),
            "h1_count": h1_count,
            "code_blocks": code_blocks,
            "mermaid_blocks": mermaid_blocks,
            "tables": tables_count,
            "details_blocks": details_blocks,
            "images_total": images_total,
            "badges_count": badges_count,
            "picture_dark_light_count": picture_dark_light_count,
            "links_total": links_total,
            "local_links_checked": local_links_checked,
            "anchors_checked": anchors_checked,
            "doc_linkouts": doc_linkouts,
        },
        "sections": {
            "has_hero_visual_above_fold": hero_visual_above_fold,
            "has_quick_nav": has_quick_nav,
            "has_quickstart_or_try": has_quickstart,
            "has_architecture_or_how": has_architecture,
            "has_progressive_disclosure": details_blocks > 0 or doc_linkouts >= 2,
            "has_community_or_license": has_community,
        },
        "product_context": product_state,
        "unused_visual_assets": unused_assets,
        "findings": findings,
    }


def _format_human(report: dict[str, object]) -> str:
    m = report["metrics"]
    s = report["sections"]
    assert isinstance(m, dict) and isinstance(s, dict)
    out = [
        f"=== README Audit: {report['readme']} ===",
        f"Score: {report['score']}/100 (Grade {report['grade']}) | Verdict: {report['verdict']}",
        (
            f"Size: {m['lines']} lines, {m['words']} words (~{m['estimated_read_sec']}s read) | "
            f"Visuals: {m['images_total']} img, {m['mermaid_blocks']} mermaid, {m['picture_dark_light_count']} dark/light | "
            f"Badges: {m['badges_count']} | <details>: {m['details_blocks']}"
        ),
        (
            "Funnel: "
            f"hero_above_fold={'YES' if s['has_hero_visual_above_fold'] else 'NO'}, "
            f"quick_nav={'YES' if s['has_quick_nav'] else 'NO'}, "
            f"quickstart={'YES' if s['has_quickstart_or_try'] else 'NO'}, "
            f"how_it_works={'YES' if s['has_architecture_or_how'] else 'NO'}, "
            f"progressive_disclosure={'YES' if s['has_progressive_disclosure'] else 'NO'}"
        ),
    ]
    findings = report["findings"]
    assert isinstance(findings, list)
    if findings:
        out.append("")
        out.append("Findings:")
        for f in findings:
            loc = f" (L{f['line']})" if "line" in f else ""
            out.append(f"  [{f['severity']}] {f['check']}{loc}: {f['message']}")
    else:
        out.append("\nNo issues found.")

    unused = report["unused_visual_assets"]
    assert isinstance(unused, list)
    if unused:
        out.append("")
        out.append(f"Unused visual assets in repo ({len(unused)} shown):")
        for asset in unused[:10]:
            out.append(f"  - {asset}")
    return "\n".join(out)


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="Audit README.md as a zero-cognitive-load product mini-landing page.")
    parser.add_argument("repo_dir", nargs="?", default=".", help="Target repository directory (default: .)")
    parser.add_argument("--readme", default=None, help="Explicit path to README file")
    parser.add_argument("--json", action="store_true", help="Emit JSON output")
    parser.add_argument("--strict", action="store_true", help="Fail on any WARN or score < 75")
    args = parser.parse_args(argv)

    repo_dir = Path(args.repo_dir).resolve()
    if not repo_dir.is_dir():
        print(f"ERROR: directory not found: {repo_dir}", file=sys.stderr)
        return 2

    readme_path = _find_readme(repo_dir, args.readme)
    if readme_path is None:
        print(f"ERROR: README.md not found in {repo_dir}", file=sys.stderr)
        return 2

    report = audit_readme(repo_dir, readme_path)
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print(_format_human(report))

    findings = report["findings"]
    assert isinstance(findings, list)
    has_fail = any(f["severity"] == "FAIL" for f in findings)
    has_warn = any(f["severity"] == "WARN" for f in findings)
    score = int(report["score"])  # type: ignore[arg-type]

    if has_fail:
        return 1
    if args.strict and (has_warn or score < 75):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
