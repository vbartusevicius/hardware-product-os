---
name: design-ui-ux
description: End-to-end hardware product UI/UX research, cognitive-load audit, intuitive layout redesign, and brand/color-palette system builder. Audits companion apps, embedded MCU consoles, and simulators; researches domain benchmarks online; spins up an interactive visual-direction studio for side-by-side comparison; applies the chosen system; visually verifies rendered dark/light screens; and persists the design system SSOT.
argument-hint: "[scope: audit | directions | apply | full] [--surfaces companion,embedded,simulator]"
triggers:
  - user
---

Orchestrate a full commercial-grade UI/UX, cognitive-load, intuitive-layout, and brand/palette design workflow for `$ARGUMENTS` (default: `directions` — audit + research + interactive comparison studio before modifying production UI files).

> **Stage-Gate Awareness:** Read `product/state.yaml` first. If physical hardware units built == `0` and an EVT/DVT procurement or bench blocker is open, note it briefly without blocking an explicit user request to upgrade product UI/UX.

---

## Phase 1: Surface Discovery, Forensic Audit & Online Domain Research

1. Inventory all UI surfaces in the repository (e.g., companion web UI, embedded MCU `webui/` + its asset-packer & flash size budget, bench/HIL simulator UI, mobile/desktop frontend, and existing UI/UX docs).
2. Read `product/state.yaml`, any existing UI guidelines (`software/docs/ui-ux-guidelines.md`, `docs/design/**`), and compliance/trademark notes (`docs/compliance/legal-risk-register.md`) so branding respects unbranded EVT or trademark rules.
3. Spawn **`hardware-product-os:ui-ux-brand-designer`** (strictly read-only) with the surface map and requested scope (`$ARGUMENTS`). Instruct it to:
   - Perform a forensic `file:line` audit covering **visual craft**, **cognitive load** (badge soup, raw internal enums, duplicated legends, dead-end tables, low-contrast links, light scrollbars in dark mode), **intuitive layout & ergonomics**, and **embedded flash/offline constraints**.
   - Research 3–5 best-in-class commercial hardware/instrument UIs in this product's exact domain via live web search.
   - Deliver **3–4 genuinely distinct commercial visual & brand directions** (surface chemistry, corner radii, control tactility, dual-accent/semantic color separation, Dark + Light theme pairing, and matching physical enclosure CMF ideas).

*(If scope is `audit`, stop after presenting the structured audit and recommendations.)*

---

## Phase 2: Interactive Visual Direction Studio (Side-by-Side Comparison)

Before modifying production source files, let the user **see and compare** all proposed directions live:

1. Generate a self-contained comparison sandbox in `/tmp/<repo-name>-ui-studio/index.html` (never dirty the target repo!) containing:
   - **4-Up Side-by-Side Compare Grid:** All proposed commercial directions rendered simultaneously with realistic product widgets (primary topology/status view, live chart/telemetry, safety/precondition checklist, tactile switches, color token swatches, and "Best for" summary).
   - **Interactive Fullscreen Mode:** Instant switching between **`0 · Current Baseline`** (faithfully reproducing the repo's current look) and Directions **1–4** (plus any user-requested hybrid Dark + Light pair) across key product tabs.
   - **Live Fault / Safety-State Toggle:** A single top-bar toggle simulating a critical hardware/safety condition (e.g., low voltage, sensor fault, interlock lock) so the user can verify semantic status separation (Brand Accent vs. Warning vs. Fault) across every direction.
2. Serve `/tmp/<repo-name>-ui-studio/` on an unused local port and open it via `browser_preview`.
3. Ask the user which direction — or hybrid **Dark + Light theme pair** — feels most like their brand (and whether they want to adjust accent colors or enclosure CMF pairing). **Do NOT edit production UI files until the user confirms their direction** (unless scope is `apply`).

---

## Phase 3: Apply Chosen Design System Across All Surfaces

Once the user selects a direction (or hybrid pair), implement it cleanly with zero regressions:

1. **Unified Semantic Token Sheet (Dark + Light):**
   - Define 5-step neutral surface ladders (`--bg`, `--surface`, `--surface-2`, `--surface-3`, `--well`), translucent hairlines & tactile edge highlights/bevels, 3-tier ink hierarchy, strictly separated Brand/Action & Data/Selection accents, and calibrated semantic status colors (`--ok`, `--warn`, `--bad`) hue-shifted away from the brand accent.
   - Set `color-scheme: dark` / `color-scheme: light` and thin theme-matched custom scrollbars (`scrollbar-width: thin` + `::-webkit-scrollbar-*`) so dark mode never renders jarring light-grey OS scrollbars.
   - Ensure global `a:not(.btn)` link contrast works in both dark and light themes.
2. **Offline-Safe Typography, Inline SVGs & Tactile Controls:**
   - Use offline-safe sans + `tabular-nums` monospace stacks (zero external font/icon CDNs).
   - Replace raw Unicode control symbols with crisp `1.5–1.75 px` inline SVG icons.
   - Replace raw checkboxes/selects/color inputs with tactile toggle switches, custom-chevron selects, recessed segmented controls, and compact color swatches.
3. **Cognitive-Load & Layout Upgrades:**
   - Adopt an Inverted-L instrument shell (collapsible left nav rail + non-clipping top context/safety bar with `flex-shrink: 0` on critical status badges).
   - Eliminate badge soup & raw `SCREAMING_SNAKE_CASE` enums; move provenance/compliance metadata into a single quiet bottom footer (`.prov-footer`) or hover tooltips; make routine access badges neutral.
   - Upgrade SVGs/canvases to consume CSS theme variables (zero hardcoded light hexes in dark mode), unify legends into a single interactive HUD, apply smart `1-2-2.5-5` engineering auto-scaling & adaptive physical multi-Y-axes, add inline de-overlapped hover pills, and support click-to-expand hero lanes / click-to-solo traces (`Esc` to restore).
4. **Cross-Surface Alignment:**
   - Roll the shared token language into the companion web UI, the embedded MCU offline console (repacking generated assets via the repo's packer script and verifying its gzip/flash budget), and any bench/HIL simulator UI.

---

## Phase 4: Visual QA, Asset Refresh & Design System Documentation

1. Visually inspect the live rendered UI in **both Dark and Light modes** (via Playwright or browser preview) across primary views and inspect screenshots for:
   - Clipped top-bar badges on long titles, overlapping chart axis ticks, broken SVG colors in dark mode, unreadable links, or light-grey scrollbars.
   - Fix any visual defects immediately before finishing.
2. If the repo maintains UI screenshots in `docs/assets/`, re-render updated captures if requested or outdated.
3. Persist the complete **Brand, Color Token, Enclosure CMF & Instrument UX Specification** into the repo's UI/UX SSOT document (update existing `software/docs/ui-ux-guidelines.md`, or create `docs/design/ui-ux-brand-system.md` if none exists) so future sessions preserve every design decision.

---

## Phase 5: Docker-First Verification

1. Run JS syntax checks (`node --check` where available) and the repo's Docker verification suites via `${CLAUDE_PLUGIN_ROOT}/scripts/drun.py` (software/UI pytest + linter, embedded asset repack + firmware host/sanitized build).
2. Clean up temporary `/tmp/<repo-name>-ui-studio/` servers/previews before closing.
3. Report: chosen direction & token summary, files updated across all surfaces, verification test counts, and the path to the persisted design-system SSOT document.
