# Quantum LEAN site: design brief (v2)

The founder's direction, in order of arrival:
1. the product UI should feel like **lightsage.com** (clean, dark, hairline panels);
2. the latest and governing one: take **seeqc.com** as the inspiration for the site, **but make
   it functional: a working public tier**, not a brochure.

seeqc.com was rendered and measured in Chromium on 2026-12-01. Reference screenshots and computed
styles are kept outside the repository (session scratchpad, `design_refs/seeqc/`); they are a
third party's pages and are never committed.

**Copy the feel, not the content.** No logos, wordmarks, text, photos, video or illustrations
from any reference site. Every image is our own render, and the 3D model is our own chip.

## What seeqc.com does (measured)

- **Black stage.** The page is pure black (`#000`). One soft **aurora** blooms from the top of
  the hero: violet on the left through rose to a warm brown on the right, fading to black by
  about 60 % of the viewport height.
- **Hero.** One centred line, 80 px, weight 400, letter-spacing −0.02em, in a pale **lavender**
  (about `#E9C5FF`). Under it a two-line subhead, 40 px, weight 400, light grey
  `rgb(222,222,226)`. No buttons in the hero. A **gold chip** rises from the bottom edge.
- **Scroll story.** The chip is pinned to the centre of a black viewport and turns, tilts and
  comes apart as the reader scrolls (a scroll-scrubbed film). At each beat a small caption sits
  at the right: a bold 18 px title and two or three lines of 16 px text, white on black.
- **Light feature card.** A big off-white card (`#F7F7F8`, radius about 14 px) on the black page:
  an image on the left half, a label, title, short text and buttons on the right.
- **Buttons.** Violet pills (`rgb(137,82,253)`, white text, radius 999 px) that start with a
  small capsule holding an arrow.
- **Nav.** A floating, rounded, translucent-black bar inset from the page edges
  (`rgba(19,19,19,0.6)`, blur), logo at the left behind a hairline divider, links in white 18 px;
  the current link sits in an outlined pill.
- **Type.** One geometric grotesk throughout (Aeonik: commercial, so we do not use it).
  Headings 48–80 px, weight 400–500, letter-spacing −0.02em, line-height 1.0–1.2.
- **Palette.** Black, white, greys `#DEDEE2` / `#797D82`, one accent violet `#8952FD`, gold only
  inside the chip imagery.

## Our site

One page, hash-routed with plain names only: `#home` (default), `#app`, `#demo`, `#data`,
`#tiers`. Never `#/path` or `#key=value` (the host passes only plain `#name`). Do not use the
reserved names `settings`, `sidebar`, `customize`, `upgrade`, `downloads` or `comment-*`.

### Tokens

Dark is the site's own look and the default; a light theme exists and must be complete.

| Token | Dark | Light |
|---|---|---|
| `--bg` | `#000000` | `#F7F7F8` |
| `--panel` | `#0E0E11` | `#FFFFFF` |
| `--panel-2` | `#15151A` | `#F0F0F3` |
| `--line` | `rgba(255,255,255,0.10)` | `rgba(10,10,20,0.12)` |
| `--ink` | `#F4F4F6` | `#0B0B10` |
| `--ink-2` | `#DEDEE2` | `#3A3A44` |
| `--muted` | `#8A8E96` | `#6A6E78` |
| `--accent` (violet) | `#8952FD` | `#6D3BE0` |
| `--accent-ink` | `#FFFFFF` | `#FFFFFF` |
| `--lav` (hero heading) | `#E9C5FF` | `#5B2BC8` |
| `--gold` | `#D9B45A` | `#8A6A12` |
| `--ok` | `#3DD68C` | `#12804A` |
| `--bad` | `#FF6B6B` | `#C42B2B` |
| `--warn` | `#F5B544` | `#9A6500` |

The hero and the scroll story stay a **dark stage in both themes** (a black scene with its own
fixed colours, like a film), so the 3D chip always sits on black. Everything else follows the
theme. Follow the Artifact theme contract: dark values on bare `:root` with `color-scheme: dark`,
light values under `@media (prefers-color-scheme: light)` guarded by
`:root:not([data-theme="dark"])` and again under `:root[data-theme="light"]`; `body` has an
explicit token background. Check contrast in both themes: body text at least 4.5:1.

**Fonts** (Google Fonts only, with full fallback stacks):
- display: `Outfit` 300/400/500 (hero, section heads, big numbers), letter-spacing −0.02em;
- text and UI: `Instrument Sans` 400/500/600;
- code, data labels, Lean: `JetBrains Mono` 400/500.

**Shape.** Buttons are pills (radius 999 px). The primary is the violet pill with the capsule
arrow; the secondary is an outlined pill. Cards have radius 14 px and a hairline border. No
drop shadows on dark; a very soft one on light.

### 1. Nav

A floating translucent bar, inset 16–24 px from the edges, radius 16 px, backdrop blur.
- Left: the wordmark `quantum lean` (Outfit 500, lower case) with a small three-dot trit mark
  (three dots: hollow, half, solid for −1, 0, +1), then a hairline divider.
- Links: Home · App · Demo · Data · Tiers. The current one sits in an outlined pill.
- Right: a theme toggle (auto / light / dark) and the primary pill **Run the chip**.
- At phone width the links collapse behind a menu button; the bar never overflows.

### 2. Hero (dark stage)

- The aurora (CSS radial gradients only: `#6B4FA8` → `#8E5A86` → `#5A3A32` → black).
- One line in lavender, Outfit 400, `clamp(40px, 6.2vw, 84px)`: **Quantum ternary computing for
  Lean**.
- Subhead, two lines, `clamp(20px, 2.8vw, 40px)`, in `--ink-2`: **Physics proposes. Lean proves.**
  (the second line may read: "A fluxon chip finds the plan. An exact checker decides it.")
- Unlike the reference, the hero has buttons, because the site is a product: **Run the chip**
  (primary, goes to `#app`) and **Watch the guided demo** (outlined, goes to `#demo`).
- Under the buttons, one quiet mono line with live numbers read from the catalog (for example
  "223 real instances · 4 industries · runs in your browser").
- The chip rises from the bottom edge: the live 3D model (below), with
  `assets/qfx1/assembled_chip.jpg` or `assets/hero_board.jpg` as the still fallback.

### 3. Scroll story (dark stage): "How it works"

A pinned stage about 5 viewports long. In the centre, **our QFX-1 model in real time**
(`design/assets/qfx1/qfx1_assembly.glb`, 8.8 MB, 47 named nodes, no textures, no compression;
three.js 0.147.0 from cdn.jsdelivr.net with `examples/js/loaders/GLTFLoader.js`). The scroll
position drives the camera and an **exploded view**: board layers (`F.Cu_*`, `In1..In4.Cu_*`,
`B.Cu_*`, `diel1..5`, `F.Mask`, `F.Silk`, `vias_*`) fan apart along the board normal, then the
camera closes on the die (`die_substrate`, `die_base_Nb`, `die_grAl_rails`, `die_Al_bottom`,
`die_junctions_AlOx`, `die_Al_top`, `wirebonds_*`). Use warm key lighting so copper and gold read
as gold on black. Captions sit at the right (below the stage on phones), one per beat:

1. **A trit per loop.** Each superconducting loop holds −1, 0 or +1 flux quanta.
2. **Compile.** A Lean goal "there is a plan whose check is true" becomes an integer energy over
   trits.
3. **Search by phase slips.** The chip model lowers the energy with thermal and tunnelling slips.
4. **Check exactly.** Integer arithmetic accepts or rejects the answer. A wrong answer is never
   accepted.
5. **Keep the theorem.** The witness is written as a Lean theorem you keep.

Rules for the 3D stage:
- load the model lazily (when the hero is near the viewport), show the still image until it is
  ready, and keep the still if WebGL, the CDN script or the model is unavailable;
- cap the pixel ratio at 2, pause rendering when the stage is off screen;
- with `prefers-reduced-motion`, do not scrub: show the assembled chip and list the five beats as
  a plain column;
- the model is QFX-1, which **has been fabricated**. The 3D view is still drawn from CAD, so say
  so in a small caption ("QFX-1 has been fabricated. This 3D view is drawn from our own CAD, not
  a photo."). Show no measured numbers until there are published measurements. The chip in the
  live demos is simulated and has more loops than QFX-1: label it as simulated.

### 4. Light feature card: "Run it on real data"

An off-white card on the black page (in the light theme: a white card on the grey page). Left
half: a live mini-run (a small telecom instance solving, with the trit graph recolouring and the
energy falling), or a still of the app. Right half: a mono label "PUBLIC TIER", the title "Run the
chip in your browser", two sentences, and two pills: **Open the app**, **Bring your own problem**.

### 5. Four industries

Four cards (Telecom · Energy · Finance · Math), each with the dataset's real name, its instance
count, trit range and one more stat, all read from `stats.json` / the catalog, and an outlined
pill "Open →" that deep-links into the app with that domain selected.

### 6. "The chip is never trusted"

A calm section with three short columns taken from the pitch: the chip is wrong (the checker
rejects it and the engine tries again) · the chip is right (the checker accepts it; the Lean
theorem is generated) · you keep the answer (it stays valid with no chip, no cloud and no us).
State the Lean status exactly as `SPEC.md` gives it.

### 7. Tiers (`#tiers`)

Three columns in the pitch's words; no prices, no dates, no customer or partner names.
- **Public · live.** The fluxon engine and chip models in your browser, the four templates, the
  real datasets, your own problems up to the stated limits, the Lean theorem to keep.
- **Cloud + templates · not available yet.** Industry templates and bigger searches. A
  "Register interest" pill.
- **Fluxon hardware · not available yet.** QFX-1 and its successors as a backend. Same button.

### 8. Footer

Small links (repository, datasets, spec), and the honest small print: "Simulated fluxon chip.
No speedup over classical solvers is claimed. Lean theorems are generated; they are not yet
kernel-checked."

## The app (`#app`): the public tier

Keep the lightsage-like product feel inside the new palette: `--panel` cards with hairlines,
mono 12 px labels in `--muted`, tight tables, one white-on-dark primary action per card (inside
the app the primary button is a solid `--ink` pill with `--bg` text; violet is kept for links,
focus rings and the active tab).

- **Top of the app:** breadcrumb in mono (for example "Telecom / UJIIndoorLoc / building 0"),
  the instance title, and at the right a "Physics: tunnelling ▾" pill and **Run chip**.
- **Domain tabs** with small line icons: Telecom · Energy · Finance · Math · **Your problem**.
  Tabs scroll inside their own container at phone width.
- **Cards:** the real-data view; Compile (Δ/h/J/K counts); Run (energy-trace canvas, slips,
  tunnelled %, try log); Check (the chip's answer beside the classical reference, constraint
  rows with ✓ / ✗, status pills, the gap to the optimum); Lean (code block, copy and save
  buttons, and the badge "not yet kernel-checked").
- **Your problem:** four small builders (one per template) with a worked example prefilled from a
  real instance, plus "paste instance JSON". Show validation errors next to the field. Show the
  public-tier limits beside the Run button, and what happens above them.
- **Device drawer:** trapped flux, flux noise, read-out error, reads, spare loops, seed, sweeps.
- **Demo banner** ("Demo · step 2 of 6 · Energy") with Back / Run again / Next / Exit.

## Shared rules

- Follow the Artifact page contract in `SPEC.md` §7 (page format, allowed script hosts, pinned
  versions, the page still works if a CDN script fails).
- At 400 px: no horizontal scroll, side gutters of at least 16 px written as
  `max(16px, env(safe-area-inset-left, 0px))` and the same for the right, tabs and tables scroll
  inside their own containers.
- Every number is computed or loaded; nothing is typed.
- Motion is slow and sparse: the aurora drifts very slightly, sections fade up once, the chip
  follows the scroll. Respect `prefers-reduced-motion` everywhere.
- Text from data files, pasted input or other viewers is never inserted as markup.
