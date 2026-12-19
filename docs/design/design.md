# AXIS Design System (design.md)

AXIS (Analytical eXposure Intelligence System) is a working tool for procurement and supply chain analysts. It should read like a terminal or a control room: calm, dense, precise and trustworthy. Nothing on screen is decorative. Every element is a number, a source or an action.

---

## 1. Principles

1. **Data first, decoration last.** No illustrations, mascots, gradients, glows, glassmorphism or emoji.
2. **Dense but orderly.** Analysts live in Excel and SAP. Prefer tables, compact cards and small multiples over big hero numbers.
3. **Evidence everywhere.** Every figure carries a source, an "as of" date and, where relevant, a confidence level.
4. **Motion only when it means something.** Motion orients (camera moves, panel entry, active-nav slide) or signals change (new data highlight). It never entertains.
5. **Plain, specific language.** "Import share", "Concentration (HHI)", "Shortfall range, 3 months". No "Oops!", no exclamation marks.
6. **Fast is a feature.** Interactions respond in under 100 ms; the UI never blocks on network.

---

## 2. Colour

### 2.1 Brand palette (given)

| Token | Hex | RGB | Role |
|---|---|---|---|
| `navy-950` | `#010736` | 1, 7, 54 | App background (dark), deepest surface |
| `navy-900` | `#0D1C42` | 13, 28, 66 | Panels, sidebar, cards on dark |
| `navy-700` | `#22396F` | 34, 57, 111 | Accent: active states, selection, links, primary buttons |
| `cream-100` | `#FCF1D0` | 252, 241, 208 | Primary text on dark; light-mode background |

AXIS is **dark-first**: navy surfaces with cream text. Cream is used as text and as a light-mode canvas, never as a large accent block on dark screens.

### 2.2 Derived neutrals (from the palette)

| Token | Value | Use |
|---|---|---|
| `navy-850` | `#122452` | Hover on navy-900 surfaces, table row hover |
| `navy-800` | `#1A2D5C` | Borders between panels, input backgrounds |
| `navy-600` | `#3A5590` | Accent hover, focus ring base |
| `navy-400` | `#7A8DB8` | Secondary text, axis labels, icons |
| `cream-200` | `#E9DFC2` | Body text where cream-100 is too bright |
| `cream-300` | `#BDB49C` | Muted text, timestamps, captions |
| `line` | `rgba(252,241,208,0.08)` | Hairline dividers on dark |
| `line-strong` | `rgba(252,241,208,0.16)` | Table header rules, focused borders |

### 2.3 Semantic colours (status only)

Used sparingly and never as decoration. Desaturated so they sit comfortably on navy.

| Token | Hex | Meaning |
|---|---|---|
| `critical` | `#E5484D` | Critical severity, failed source |
| `warning` | `#E3A33B` | Watch / elevated severity, stale data |
| `ok` | `#4CA77A` | Normal, fresh data, completed |
| `info` | `#6E9BE0` | Neutral information, selected-but-not-active |

Rules:
- Red appears only for genuinely critical items. If more than ~10% of a screen is red, the thresholds are wrong.
- Never rely on colour alone: pair status colour with a label or icon (`Critical`, `Watch`).

### 2.4 Data-visualisation scales

- **Sequential (exposure share, choropleth):** `#0D1C42 → #22396F → #3A5590 → #7A8DB8 → #CFC6A8 → #FCF1D0` (low → high). High exposure reads as "lit up" in cream.
- **Categorical (up to 6 series):** `#7A8DB8`, `#FCF1D0`, `#E3A33B`, `#4CA77A`, `#B08FD8`, `#6E9BE0`. Beyond 6 series, group into "Other".
- **Scenario fan:** central line `cream-100` 2 px; band from optimistic to pessimistic in `navy-600` at 35% opacity.

### 2.5 Light mode

Canvas `#FCF1D0` at low intensity is too warm for long sessions, so light mode uses:
- Background `#FBF8EF` (cream-100 mixed with white), surfaces `#FFFFFF`, text `#010736`, secondary text `#22396F`, borders `rgba(1,7,54,0.10)`, accent `#22396F`.
- Dark mode is the default and the reference for screenshots and demos.

### 2.6 Contrast (WCAG AA minimum)

- `cream-100` on `navy-950` and `navy-900`: well above 7:1 (AAA).
- `navy-400` on `navy-950`: use only for secondary text at 13 px+, check each pairing with a contrast tool.
- Accent `navy-700` on `navy-950` is low contrast: use it for fills and indicators with cream text on top, never as text colour on dark backgrounds. Links on dark use `info` or underlined cream.

---

## 3. Typography

| Role | Font | Size / line height | Weight |
|---|---|---|---|
| Page title | Inter | 20 / 28 | 600 |
| Section title | Inter | 15 / 22 | 600 |
| Body | Inter | 13 / 20 | 400 |
| Table cell | Inter | 13 / 18 | 400 |
| Caption, timestamps | Inter | 11.5 / 16 | 400 |
| Key figure (KPI) | Inter | 24 / 28 | 600 |
| Codes (HS 151110, ISO3) | IBM Plex Mono | 12.5 / 18 | 500 |

- Use `font-variant-numeric: tabular-nums` on every number so columns align and figures don't jitter when they update.
- Sentence case everywhere. No all-caps except 11 px column headers with `letter-spacing: 0.04em`.
- Numbers: thousands separators, units in the column header (`Value, USD m`), percentages to one decimal (`38.4%`), dates as `19 Dec 2026` and timestamps as `14:05 IST`.

---

## 4. Spacing, layout and shape

- **Spacing scale:** 4, 8, 12, 16, 24, 32, 48 px. Default gap inside panels 12 px; between panels 8 px (dense) or 16 px (comfortable).
- **Radius:** 6 px for cards and inputs, 4 px for chips and badges, 0 for table cells. No pill-shaped buttons.
- **Borders over shadows.** Panels are separated by 1 px `line` borders. One shadow only, for floating layers (menus, popovers): `0 8px 24px rgba(1,7,54,0.45)`.
- **Density modes:** Comfortable (row height 40 px) and Compact (32 px), switchable in settings; Compact is default for tables.

### 4.1 App shell

```
┌──────────────────────────────────────────────────────────────────┐
│ Top bar: AXIS · global search (⌘K) · data freshness · user       │ 48 px
├──────┬───────────────────────────────────────────┬───────────────┤
│ Nav  │ Main view                                 │ Detail panel  │
│ rail │  Map (top, 55%)                           │ (selected     │
│ 56 / │  ──────────────────────────────           │  event or     │
│ 220px│  Event / exposure table (bottom, 45%)     │  commodity)   │
│      │                                           │ 400 px        │
└──────┴───────────────────────────────────────────┴───────────────┘
```

- Nav rail: 56 px collapsed (icons + tooltips), 220 px expanded. Remembers its state.
- Map and table are **linked**: hover or select a row and the map highlights it, and vice versa.
- Detail panel slides in from the right, can be pinned, and closes with `Esc`.
- Minimum supported width 1280 px for the full layout; below 1024 px the detail panel becomes a full-height sheet. Mobile shows a read-only summary, not the full tool.

---

## 5. Motion

### 5.1 Tokens

| Token | Duration | Easing | Use |
|---|---|---|---|
| `instant` | 0 ms | – | Hover colour changes |
| `fast` | 120 ms | `cubic-bezier(0.2, 0, 0, 1)` | Buttons, toggles, tooltips |
| `base` | 200 ms | `cubic-bezier(0.2, 0, 0, 1)` | Panel slide, tab switch, nav indicator |
| `slow` | 320 ms | `cubic-bezier(0.2, 0, 0, 1)` | Large layout changes |
| `map-fly` | 800 ms | MapLibre default ease, `curve: 1.2` | Camera moves |

- Animate **only `transform` and `opacity`**. Never animate width, height, top/left or box-shadow.
- No bounce, spring overshoot, parallax or looping animation. The only repeating effect allowed is a 2-second, low-opacity highlight on newly arrived rows.
- Honour `prefers-reduced-motion`: all durations drop to 0 and map moves become `jumpTo`.

### 5.2 Smooth navigation (nav rail and menu bar)

The nav must feel instant and continuous. Implement all of the following:

1. **Sliding active indicator.** One shared highlight element moves between nav items instead of each item toggling its own background. With Framer Motion:
   ```tsx
   {items.map(item => (
     <Link key={item.href} href={item.href} prefetch className="relative flex h-9 items-center gap-3 px-3">
       {pathname.startsWith(item.href) && (
         <motion.span
           layoutId="nav-active"
           className="absolute inset-0 rounded-md bg-navy-700"
           transition={{ type: "tween", duration: 0.2, ease: [0.2, 0, 0, 1] }}
         />
       )}
       <item.icon className="relative z-10 size-4" />
       <span className="relative z-10">{item.label}</span>
     </Link>
   ))}
   ```
   A thin 2 px cream bar on the left edge of the active item uses the same `layoutId` technique.
2. **Prefetch on hover and focus.** Next.js `<Link prefetch>` plus TanStack Query `prefetchQuery` on `onMouseEnter`, so the next page's data is usually ready before the click.
3. **Persistent shell.** The nav, top bar and map live in the root `layout.tsx` and never unmount on route change. Only the main content and detail panel swap.
4. **Route transitions.** Content swaps with a 120 ms opacity cross-fade (no slide). Where supported, use the View Transitions API (`document.startViewTransition`) for the content region only.
5. **Instant feedback.** The indicator moves on `pointerdown`, not after the route resolves. Show skeletons in the incoming view if data isn't cached.
6. **In-page anchors (spec pages, replay case pages, settings).** A sticky sub-nav with scroll-spy:
   - `html { scroll-behavior: smooth; }` and `scroll-margin-top: 64px` on section headings so they don't hide under the top bar.
   - An `IntersectionObserver` marks the section in view; the sub-nav indicator slides to it using the same `layoutId` pattern.
   - Clicking an anchor scrolls smoothly and updates the URL hash with `history.replaceState` (no page jump, no history spam).
7. **Keyboard.** `⌘K` opens the command palette; `G` then `D` / `E` / `S` jumps to Dashboard / Events / Simulator; arrow keys move through nav items; visible focus ring `2px solid #6E9BE0` with 2 px offset.

### 5.3 Map motion

- Selecting an event or country calls `map.flyTo({ center, zoom, duration: 800, curve: 1.2, essential: true })`.
- If the target is already on screen, use `easeTo` (shorter, no zoom-out arc).
- New events fade in over 200 ms and get a single 2-second outline highlight. No pulsing.
- Trade arcs (deck.gl `ArcLayer`) are static, 1–4 px wide proportional to import share, `navy-400` at 60% opacity, with the selected country's arcs in `cream-100`.

---

## 6. Map style

- **Basemap:** custom dark vector style built from OpenFreeMap / OpenMapTiles. Water `#010736`, land `#0D1C42`, country borders `rgba(252,241,208,0.12)` at 0.5 px, no terrain, no roads below zoom 6, labels in `cream-300` at 11 px for countries only.
- **Choropleth:** countries filled with the sequential scale (§2.4) by share of India's imports for the selected commodity. Always show a legend with the scale, units and data year.
- **Events:** circles sized by severity (6 / 9 / 12 px radius), filled with the severity colour at 85% opacity, 1 px `navy-950` outline. Clusters show a count in a `navy-700` circle.
- **Performance:** markers are GPU layers (`circle` / `symbol` or deck.gl), never DOM markers. Country shapes simplified (Natural Earth 1:50m via mapshaper, < 1 MB). Map loads with `next/dynamic` and `ssr: false`.

---

## 7. Components

Built on **shadcn/ui** (Radix primitives + Tailwind), restyled with the tokens above.

| Component | Rules |
|---|---|
| Button | Primary: `navy-700` fill, cream text. Secondary: transparent with `line-strong` border. Ghost for toolbars. 32 px tall (28 in compact). Label is a verb: "Run scenario", "Export CSV". |
| Table | Sticky header, 11 px uppercase headers, right-aligned numbers, sortable columns, row hover `navy-850`, selected row 2 px `navy-700` left border. Virtualise beyond 200 rows (TanStack Virtual). |
| KPI tile | Label (caption), value (24 px tabular), change vs previous period, source + as-of line. Max 4 per row. |
| Severity badge | 4 px radius, label + colour dot: `● Critical`, `● Watch`, `● Info`. |
| Evidence line | Under every figure: `Source: CEPII BACI · as of 2024 · confidence High`. Clickable to open the evidence panel. |
| Detail panel | Header (name, type, severity), KPI row, "Why this matters" (2–3 lines), exposure table, fallback countries, sources list. |
| Command palette | `⌘K`, searches commodities, HS codes, countries, events and pages. |
| Toast | Bottom-right, cream text on `navy-900`, 4 s, for confirmations only ("Watchlist saved"). Errors stay until dismissed. |
| Empty state | One sentence + one action: "No events touch your watchlist in the last 7 days. Edit watchlist". No illustration. |
| Skeleton | `navy-850` blocks matching final layout, a subtle 1.2 s opacity shimmer (disabled under reduced motion). |

Icons: Lucide, 16 px, 1.5 px stroke, `navy-400` by default, `cream-100` when active.

---

## 8. Charts (ECharts)

- Shared ECharts theme generated from these tokens: transparent background, `navy-400` axes and labels at 11 px, gridlines `line`, tooltips `navy-900` with `line-strong` border and tabular numbers.
- No 3D, no pie charts beyond 4 slices (prefer a sorted bar), no dual y-axes.
- Every chart has a title stating the finding ("Indonesia supplies 54% of palm oil imports"), axis units and a source line.
- Animations: initial draw 300 ms, updates 200 ms; disabled under reduced motion.

---

## 9. Data states and trust signals

- **Freshness indicator** in the top bar: `● Events 12 min ago · Trade data 2024`. Turns amber if events are older than 12 h, red if older than 24 h.
- **Confidence** shown as High / Medium / Low text, never as a fake-precise percentage.
- **Inferred vs observed:** observed values solid; inferred or estimated values in italics with an `Estimated` tag and a tooltip explaining the assumption.
- **Loading:** skeletons, never full-page spinners. **Errors:** say what failed and what still works ("GDELT feed unavailable. Disaster feeds are current.").

---

## 10. Writing style

- Labels are nouns, buttons are verbs, headings state findings.
- Prefer exact numbers with units over adjectives: "38.4% of HS 1511 imports" not "high exposure".
- Always state the caveat where it matters: "Historical exports, not confirmed spare capacity."

---

## 11. Performance budget

| Metric | Target |
|---|---|
| First contentful paint | < 1.5 s on a mid-range laptop |
| Interaction response | < 100 ms |
| Long tasks | none over 50 ms during interaction |
| Map frame rate | 60 fps while panning with all layers on |
| JS on first load | < 250 KB gzipped excluding the map chunk |

Techniques: server components for static content, map and charts loaded dynamically, TanStack Query caching with prefetch, debounced simulator sliders (UI moves instantly, recompute after 250 ms idle), heavy maths on the server or in a Web Worker.

---

## 12. Implementation: Tailwind tokens

```ts
// tailwind.config.ts (excerpt)
export default {
  darkMode: "class",
  theme: {
    extend: {
      colors: {
        navy: { 950: "#010736", 900: "#0D1C42", 850: "#122452", 800: "#1A2D5C",
                700: "#22396F", 600: "#3A5590", 400: "#7A8DB8" },
        cream: { 100: "#FCF1D0", 200: "#E9DFC2", 300: "#BDB49C" },
        critical: "#E5484D", warning: "#E3A33B", ok: "#4CA77A", info: "#6E9BE0",
      },
      fontFamily: { sans: ["Inter", "system-ui"], mono: ["IBM Plex Mono", "monospace"] },
      borderRadius: { DEFAULT: "6px", sm: "4px" },
      transitionTimingFunction: { axis: "cubic-bezier(0.2, 0, 0, 1)" },
      transitionDuration: { fast: "120ms", base: "200ms", slow: "320ms" },
    },
  },
};
```

```css
/* globals.css (excerpt) */
:root { color-scheme: dark; }
body { background: #010736; color: #FCF1D0; font-feature-settings: "tnum" 1, "cv11" 1; }
html { scroll-behavior: smooth; }
h2[id], h3[id] { scroll-margin-top: 64px; }
@media (prefers-reduced-motion: reduce) {
  html { scroll-behavior: auto; }
  *, *::before, *::after { animation-duration: 0ms !important; transition-duration: 0ms !important; }
}
```

**Libraries:** Next.js, Tailwind, shadcn/ui, Framer Motion (nav indicator and panels only), TanStack Query + Virtual, MapLibre GL + deck.gl, ECharts, Lucide icons.

---

## 13. Review checklist (before merging any screen)

- [ ] Every number has a source and as-of date.
- [ ] Only palette and semantic tokens used, no raw hex in components.
- [ ] Numbers are tabular and right-aligned in tables.
- [ ] Animations use only transform/opacity and respect reduced motion.
- [ ] Nav indicator slides; route change keeps the shell and map mounted.
- [ ] Keyboard: reachable, visible focus, `Esc` closes panels.
- [ ] Contrast checked for any new colour pairing.
- [ ] Empty, loading and error states designed.
