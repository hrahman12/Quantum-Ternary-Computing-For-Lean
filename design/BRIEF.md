# Quantum LEAN web: design brief

The user asked for the front page to feel like **ghost.ai** and the product UI to feel like
**lightsage.com**. Both were rendered and measured in Chromium on 2026-11-30 (reference
screenshots and computed styles are kept outside the repo, in the session scratchpad
`design_refs/`; they are third-party pages and are not committed).

**Copy the feel, not the content.** No logos, wordmarks, text, photos or illustrations from
either site. Every image comes from our own renders and figures.

## Part 1 · Front page (`#/`): ghost.ai feel

Measured on ghost.ai:
- body `Archivo` 16/24, ink `rgb(0,5,10)` on paper `rgb(245,245,245)`;
- section headline `Archivo` 400, 64.8 px, letter-spacing −3.56 px (≈ −0.055em), line-height ≈ 1.02;
- lead paragraph `Archivo` 300, 42 px, letter-spacing −1.1 px;
- buttons `Archivo Narrow` 20 px, UPPERCASE, background electric blue `rgb(0,125,255)` with ice text
  `rgb(214,234,255)`, border-radius 0;
- film grain via an SVG `feTurbulence` noise tile as a CSS variable (light and dark variants).

Our version:
1. **Announcement bar.** A full-width bar in signal orange (`#F25C1F`), one line of uppercase
   Archivo Narrow 14 px, centred, with a close ×. Text: "QUANTUM TERNARY COMPUTING FOR LEAN ·
   RUN THE CHIP ON REAL DATA".
2. **Nav** (transparent over the hero, sticky on paper after it).
   - Left: uppercase links DATA · ENGINE · LEAN.
   - Centre: a wordmark "quantum lean" set in lowercase Archivo 600, tight.
   - Right: "LAUNCH APP" in signal orange, plus a square icon button.
3. **Hero: a full-viewport dark scene.**
   - The background is deep navy, `#05080D` → `#0B1420`.
   - Centre: our 3D render (`assets/hero_cell.png`, the glowing junction cell, or
     `assets/hero_board.png`) floating above a glowing **planet-horizon arc**: a big ellipse of
     pale ice light at the bottom (radial gradient, `#DCE6F2` → transparent) with a soft blue rim.
   - Top: the letters **T R I T** in thin Archivo, about 110 px, spread across the full width with
     a chromatic glow (ice text plus cyan/orange text-shadow fringes), partly behind the object.
   - Bottom-left, on the arc, in ink: a large tight headline, "The ternary computer for Lean",
     Archivo 400, clamp(40px, 6vw, 64px), letter-spacing −0.055em.
   - Under it, a row of **outlined blue chips** (1 px blue border, transparent fill, Archivo
     Narrow UPPERCASE 15 px, a small line icon each): EXACT CHECKER · −1 0 +1 TRITS · LEAN KERNEL ·
     REAL DATA.
   - Bottom-right: a big number set like a price, for example "3^30", with a caption like
     "plans searched / checked in ms". Beside it, a CTA block: a thin orange-outlined label on top
     ("Lean 4 · decide") over a **big square electric-blue button**, "RUN THE CHIP".
   - Phones: stack everything; the letters shrink and stay one line.
4. **Statement + carousel** (paper, grain).
   - Left: the headline "Proofs you own." with a light 21–24 px paragraph and a square blue
     button "OPEN THE APP →".
   - Right: a square-cornered image carousel of our renders: board, die close-up, nano cell,
     cross-sections. It has dot indicators, an "01 / 04" counter in Archivo Narrow, and square
     prev/next arrow buttons (1 px border).
5. **Blueprint / exploded section.**
   - Behind: faint blue line art of the chip (draw it: thin `#7FA8D8` strokes at 35% opacity,
     simple SVG rectangles, rails and junction ladders; no copying). In front: one of our renders.
   - Label tags pair a filled orange cell (UPPERCASE) with an outlined value cell: "LOOPS | 30
     rf-SQUID trits", "BATH | 15 mK", "PLASMA | 10 GHz", "KERNEL | decide". Values are read from
     the data and engine constants, not typed.
6. **Four-domain strip.** A row of four square-cornered tiles (Telecom · Energy · Finance · Math)
   on paper. Each shows the real dataset name, its size and one live stat from `stats.json`, plus
   an outlined chip "OPEN →" that deep-links into the app.
7. **Full-bleed blue band.** Electric blue to deep blue with soft cloud-like radial blobs
   (gradients only) and a right-aligned statement: "The chip is never trusted." plus a short
   paragraph on the kernel check.
8. **Footer.** Paper; small uppercase links; honest small print ("Simulated fluxon chip. No
   speedup over classical solvers is claimed.").

Motion: a slow parallax of the hero object (CSS transform on scroll; respect
`prefers-reduced-motion`), the grain is static, and sections fade up gently on entry.

## Part 2 · The app (`#/app`): lightsage feel

Measured on lightsage.com:
- `Instrument Sans` 400/500/600, hero h1 88 px weight 500, letter-spacing −3.08 px, line-height 1;
- section labels `ui-monospace` 12 px, letter-spacing 0.24 px, zinc-400 `rgb(161,161,170)`;
- nav/text zinc-100 `rgb(244,244,245)`;
- dark panels near-black (`#0B0C0E` page, `#111214` panels) with 1 px hairline borders
  `rgba(255,255,255,0.08)` and radius 8–12 px;
- secondary buttons translucent white `rgba(255,255,255,0.1)`, radius 8 px; primary buttons solid
  white with black text.

Our app shell:
- **Top bar.** Wordmark on the left, then a ⌘K-style search field ("Search instances…", which
  filters the instance list), then a small "Demo" pill and a theme toggle on the right.
- **Domain tabs** run across the top of the main panel, each with a line icon: Telecom · Energy ·
  Finance · Math · Chip lab. The active tab gets a bright underline.
- **Left icon rail**, icons with tiny labels: Data · Compile · Run · Check · Lean.
- **Breadcrumb**, mono-ish small zinc-500: "Telecom / UJIIndoorLoc / building 1 · floor 2". Then a
  title (Instrument Sans 600, 28–32 px) and, on the right, a select pill ("Physics: tunnelling ▾")
  and a solid white primary button, "Run chip".
- **Panels** (hairline cards):
  - the real-data view (graph, load curves, betas or goal);
  - the BEG compile card, with Δ/h/J/K counts in a small table;
  - the live run card, with an energy-trace canvas, slips, tunnelled %, and try rows like a log;
  - the check card.
- **Check card.** A two-column comparison in the style of their head-to-head table. The engine's
  answer and the reference optimum (CP-SAT) sit side by side, with rows of constraints marked ✓
  (green `#22C55E`) and ✗ (red `#EF4444`). Status pills: "Valid" green and "Over budget" red, small
  rounded, tinted backgrounds. A big green delta stat sits in the middle (e.g. "+0 over optimum").
- **Lean card.** A monospace code block (`ui-monospace`, 13 px) on `#0E0F11` with a copy button
  and a small badge "kernel: decide".
- Device and physics controls sit in a collapsible right drawer as compact segmented controls.
- **Guided demo.** A top banner ("Demo · step 2 of 6 · Energy") with Back/Next, driving the app
  through the six demos. Every number is live.
- Light theme: the same structure on zinc-50 `#FAFAFA` with zinc-900 text and black primary
  buttons. Dark is the default for the app; the front page is light with its dark hero.

## Shared rules

- Fonts come from Google Fonts only (`Archivo`, `Archivo Narrow`, `Instrument Sans`), with full
  fallback stacks.
- Colours are tokens on `:root`, with dark overrides in both the media query and
  `[data-theme="dark"]` blocks (the artifact contract).
- At 400 px: no horizontal scroll, ≥ 16 px gutters, tabs scroll inside their own container.
- No external scripts. Images are our PNGs from `design/assets/`, served beside the page.
- Every number is computed or loaded; nothing is typed.
