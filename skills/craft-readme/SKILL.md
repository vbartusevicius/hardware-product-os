---
name: craft-readme
description: End-to-end product README mini-landing-page builder and cognitive-load auditor. Runs scripts/readme_audit.py, spawns the read-only readme-architect to benchmark top GitHub READMEs and design a zero-cognitive-load landing page, generates/integrates crisp visuals (dark/light SVG, Mermaid, screenshots/renders), previews dark + light GitHub rendering in the browser, and verifies links, anchors, and factual claims.
argument-hint: "[scope: audit | blueprint | apply | full] [--audience end-user,maker,developer] [--benchmark-online]"
triggers:
  - user
---

Orchestrate an end-to-end **Product README Mini-Landing-Page** audit, architecture, visual upgrade, and verification workflow for `$ARGUMENTS` (default: `full` — audit + blueprint + user alignment if ambiguous + craft README & visuals + live Dark/Light GitHub preview QA + final quantitative verification).

> **Evidence & Honesty First:** Every command, file path, spec, and metric written into `README.md` MUST be verified against the repository's real files (`product/state.yaml`, `product/economics.yaml`, `bench/results/`, `docs/compliance/`, `compose.yaml`, `package.json`, source code). Never fabricate metrics, screenshots, or certifications.

---

## Phase 1: Quantitative Audit & Repository Discovery

1. Run the plugin's zero-dependency README cognitive-load & integrity auditor on the target repository:
   ```bash
   python3 "${CLAUDE_PLUGIN_ROOT}/scripts/readme_audit.py" .
   ```
   *(If no `README.md` exists yet, note that this is a greenfield README build and inventory the repo's docs, code, and assets directly.)*
2. Gather ground-truth product context:
   - Read current `README.md` (if present), `LICENSE`, `CONTRIBUTING.md`, `ARCHITECTURE.md`, `docs/` index, and build/run entry points (`compose.yaml`, `Makefile`, `package.json`, `pyproject.toml`, `Cargo.toml`, `scripts/`).
   - If this is a hardware product repo, also read `product/state.yaml`, `product/economics.yaml`, any UI/UX brand SSOT (`docs/design/**`, `software/docs/ui-ux-guidelines.md`), `bench/results/` index, and `docs/compliance/legal-risk-register.md` (to honor trademark/unbranded EVT rules and verified-vs-target claim boundaries).
   - Inspect visual assets discovered by `readme_audit.py` (read key images/renders/screenshots to verify they are crisp, current, and worth showcasing).

---

## Phase 2: Read-Only Landing-Page Strategy & Benchmarking

Spawn **`hardware-product-os:readme-architect`** (strictly read-only), front-loading:
- The `scripts/readme_audit.py` output and unused visual-asset list
- The target scope & audience from `$ARGUMENTS`
- The repo's real commands, architecture, brand/color tokens (if any), and hardware maturity stage

Instruct `readme-architect` to:
1. Perform the **5-Second Above-the-Fold Test**, **Cognitive-Load Audit**, and **Try-It Friction Audit**.
2. If `--benchmark-online` is set (or the current README needs a major structural elevation), benchmark 2–3 category-peer standout READMEs (drawing on `matiassingers/awesome-readme` archetypes such as `Bonevane/Bridge`, `GyulyVGC/sniffnet`, `PostHog/posthog`, `ai/size-limit`, `httpie/cli`, `brenocq/implot3d`).
3. Return a crisp **Mini-Landing-Page Blueprint**: 3 tagline candidates, section-by-section wireframe with word budgets, visual asset plan (existing + dark/light SVGs + Mermaid diagram), `<details>` progressive-disclosure plan, and verified-claims checklist.

*(If scope is `audit` or `blueprint`, stop here and present the structured audit + blueprint for the user to review before editing.)*

---

## Phase 3: Craft Visual Assets & Write the Mini-Landing-Page `README.md`

Execute the approved blueprint with precision and restraint:

1. **Visual Assets First (Zero Broken Images, Dark + Light Native):**
   - Promote the highest-signal existing repo visuals (product photos, 3D enclosure/PCB renders, crisp UI screenshots, demo GIFs) using clean relative paths.
   - For a hardware repo, show finished boards only as raytraced pictures with realistic parts (`board photo`; see "Pictures of boards" in `${CLAUDE_PLUGIN_ROOT}/rules/eda-guardrails.md`). Replace board outlines and layer views, and pictures older than the released layout.
   - If the repo lacks a clean hero masthead/banner, create a crisp, lightweight **dual-theme SVG header pair** (e.g., `docs/assets/readme-banner-dark.svg` + `docs/assets/readme-banner-light.svg` aligned with the repo's brand palette if one exists) and embed it via GitHub's native `<picture>` pattern:
     ```html
     <p align="center">
       <picture>
         <source media="(prefers-color-scheme: dark)" srcset="docs/assets/readme-banner-dark.svg">
         <source media="(prefers-color-scheme: light)" srcset="docs/assets/readme-banner-light.svg">
         <img alt="Product Name — tagline" src="docs/assets/readme-banner-light.svg" width="840">
       </picture>
     </p>
     ```
   - Add at most **one** high-clarity **Mermaid architecture/flow diagram** (or clean SVG diagram) so readers grasp *how it works* in 10 seconds without reading 300 words.
   - Ensure every non-badge image has meaningful `alt` text and crisp sizing (`width="48%"` pairs or balanced HTML tables).

2. **Author `README.md` Following the Cognitive Funnel:**
   - **Above the fold:** Centered masthead (`<picture>` logo/banner) + crisp 1-sentence value proposition + compact 4–6 link quick-nav bar (`Quickstart · Features · How It Works · Docs · Releases`) + <= 5 high-signal badges + immediate Hero Visual Proof.
   - **Problem -> Solution:** Compact 3-card HTML table or crisp 3-bullet contrast showing *why this exists* in plain user terms.
   - **Key Capabilities & Visual Tour:** 5–8 scannable outcome bullets with bold lead-ins + crisp visual showcase (screenshots, renders, or before/after examples).
   - **60-Second Try It / Quickstart:** Lowest-friction path first (live demo / simulator / release download / 1-command Docker or CLI quickstart with real expected output). Every command MUST be verified against the repo.
   - **How It Works:** Diagram + 3–5 numbered steps.
   - **Progressive Disclosure:** Move secondary install methods, full configuration/pinout/BOM tables, advanced workflows, and troubleshooting into clean `<details><summary><strong>...</strong></summary>` blocks or link out to `docs/*.md` (offloading bulky reference sections only if appropriate without deleting unique project info).
   - **Hardware Honesty (if `product/state.yaml` exists):** Add a concise status callout (`> [!NOTE]` / `> [!IMPORTANT]`) clearly stating current stage (e.g., EVT/DVT/Production) and separating **Verified / Measured** vs **Simulated / Target** specs.
   - **Repo Map, Contributing & License:** Compact 5–8 row folder table + warm, low-friction links to Issues, Discussions, Contributing, and License.
   - **Copy Hygiene:** Keep prose paragraphs <= 3–4 lines (~50–65 words), avoid hype adjectives, avoid emoji clutter (use restraint — clean typography or cohesive icons over emoji walls), and ensure every heading level steps cleanly (`H1 -> H2 -> H3`).

---

## Phase 4: Live GitHub Dark + Light Visual Preview QA

Before declaring done, **see the rendered README as a real GitHub visitor sees it**:

1. Generate a self-contained temporary preview in `/tmp/<repo-name>-readme-preview/index.html` (never commit temp files into the repo!) that renders the actual `README.md` side-by-side or toggleable in **GitHub Light (`#ffffff`)** and **GitHub Dark (`#0d1117`)** themes — accurately honoring `<picture media="(prefers-color-scheme: dark)">`, `<details>`, Markdown tables, GitHub alerts (`[!NOTE]`, `[!TIP]`, `[!IMPORTANT]`, `[!WARNING]`), and Mermaid diagrams — serving local repo assets cleanly.
2. Inspect the rendered Dark and Light views (via Playwright or `browser_preview` + screenshot) and verify:
   - Above-the-fold framing at `1280x800`: masthead, tagline, quick-nav, and hero visual land cleanly with zero horizontal overflow or giant dead whitespace.
   - Dark-mode legibility: SVGs, logos, diagrams, and transparent PNGs remain crisp on `#0d1117` (no invisible black text on dark background, no ugly white rectangles).
   - Table balance, card alignment, and `<details>` fold readability.
   - Fix any visual or layout defects immediately.
3. Clean up the temporary preview server/directory once verified (or leave `browser_preview` open if the user wants to inspect interactively).

---

## Phase 5: Automated Integrity Verification & Summary

1. Re-run `scripts/readme_audit.py` on the updated repository:
   ```bash
   python3 "${CLAUDE_PLUGIN_ROOT}/scripts/readme_audit.py" .
   ```
   Confirm **0 `FAIL` findings** (zero broken local links, zero broken local images, zero broken `#anchors`, zero unqualified unverified hardware claims) and a strong landing-page score (target **Grade A, >= 90/100**).
2. Report concisely:
   - Before vs. After `readme_audit.py` score, word count, and read time
   - Key cognitive-load reductions and funnel upgrades made
   - Visual assets promoted or generated (with paths)
   - Any open follow-up suggestions (e.g., recording a 10-second demo GIF or adding real bench photos once EVT arrives)
