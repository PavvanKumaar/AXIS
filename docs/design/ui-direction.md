# AXIS UI direction: Figma review

Dec 19, 2026 · source: Figma file `H7zRUBqOt7gtUq3q8DpvY1` (Page 1, 10 screens), reviewed with the Taste Skill dashboard pass.

[design.md](design.md) is the design system: tokens, type, motion, components. This doc doesn't replace it. It maps the Figma screens to PRD features and build phases, records where the Figma departs from design.md, and lists what to fix before building. Where the three disagree, the [PRD](../product/AXIS-PRD.md) wins on scope and design.md wins on visual rules.

## Screens in the Figma file

| # | Frame | PRD feature | Build phase |
| --- | --- | --- | --- |
| 1 | Landing Page | public entry | Front end (wk 5) |
| 2 | Sign In (centered auth card) | F1 | API and auth (wk 4) |
| 3 | Onboarding & Watchlist Setup | F2 | Front end (wk 5) |
| 4 | Overview (Home): "What needs my attention today" | F4, F5, F8 | Front end + demo (wk 5–6) |
| 5 | Live Events | F4 | Front end (wk 5) |
| 6 | Commodity Exposure (HS 151110) | F3, F7, F8 | Front end (wk 5) |
| 7 | Scenario Simulator | F6, F7 | Demo (wk 6) |
| 8 | Replay Cases | F10 | Polish (wk 8) |
| 9 | Methods & Data | F8, F11 | Polish (wk 7–10) |
| 10 | Settings | F9 digest prefs, density mode | Polish (wk 9) |

## What the Figma gets right (keep)

These match design.md and the workspace patterns the taste pass suggested:

- **App shell** (design.md §4.1): 48px top bar with search, freshness pill and user; 220px nav; the detail panel on the right.
- **Inspector beside the selection** (Overview): an event row or marker opens the detail panel with severity, potential exposure, why it matters, affected HS6, fallback suppliers and **Simulate cut**.
- **Map with a linked list**: every marker has a matching row in the table.
- **Edits beside their effect** (Simulator): the inputs sit above the optimistic/central/pessimistic band and the fallback table they change.
- **Evidence lines** under every tile and chart, and chart titles that state the finding ("Indonesia supplies 54.2% of India's crude palm oil imports"; the figure is from sample data). Keep the pattern, but the build words it as share of import spending with the HS6 and data year: "Indonesia supplies 54.2% of India's import spending on HS 151110 (data year 2024)".
- **Caveat text** on fallback tables: "Historical exports, not confirmed spare capacity."

## Open decision: which theme is the default

design.md §2.1 makes AXIS **dark-first** (navy canvas, cream text) and says screenshots and demos use dark. All 10 Figma screens use the **light mode** from §2.5 instead: a `#FBF8EF` canvas, white cards and navy text, with only the top bar, nav and map in dark navy. Both themes are specified, so the build supports both. What's missing is a decision on which one is the default and goes in the demo. Settle it before the front-end phase (wk 5). The data phases don't depend on it.

## What to fix (most important first)

1. **Remove made-up figures and claims.** The landing page shows results that don't exist yet: "0.91 P / 0.88 R", "11–18 days early warning", "Tested on 3 historical shocks" (it lists Belarus potash 2021, while the PRD cases are Indonesia palm oil 2022, Red Sea 2023-24 and Taiwan quake 2024), "1,240 HS6 tracked", "15-minute GDELT", and DGCI&S and ReliefWeb as sources. In the build every figure comes from the API, the replay and scorecard claims appear only after F10 and F11 ship, and demo data is labelled **Sample**.
2. **Amber "Watch" text fails contrast in light mode.** The Figma amber (`#ca9847`) is 2.6:1 on white and 2.3:1 on cream, and design.md `warning` (`#E3A33B`) is only made for navy. AA needs 4.5:1 for text. Add a light-mode text variant (about `#8a5a12`, roughly 5.5:1 on white) and keep the bright amber for dots and fills. The Figma's grey captions (about 3.5:1) should use design.md's light secondary text `#22396F`.
3. **Make the simulator controls real.** "Supply cut % 45%" and "Duration 3 months" are shown as plain values. Build them as a slider plus number input (cut 0–100%, step 5) and a 1–12 month stepper, debounced as design.md §11 describes, with state kept in the URL (§7 of architecture.md). Add the replacement assumption control (optimistic / central / pessimistic, defaults 75 / 50 / 25%, editable), label the result "Conditional estimate", show the assumptions line (uniform months, unchanged prices) and drop any probability. The fan shows assumption cases, not confidence intervals (design.md §7.1).
4. **Cut what's out of scope.** "Export PDF brief" isn't in the PRD, so leave it out. "Save scenario" and the comparison table come after the demo unless they turn out cheap. Replay and Methods stay in the nav but show "Available in week 8" until they ship.
5. **Landing page: less template.** Drop the three numbered cards with `01 · DATA SOURCES` eyebrows (uppercase mono belongs on 11px table headers only, design.md §3). Use one "how it works" strip tied to the live map: source → match → shortfall. Remove the stray grey circle at the section break (a Figma artifact). End the page after the demo case instead of leaving the lower half empty.
6. **Mono only for codes.** Use IBM Plex Mono for HS6, ISO3, event IDs and routes like `/exposure/151110`, and nothing else.
7. **Real map.** The polygons are placeholders; build the map as design.md §6 specifies.
8. **States the Figma doesn't show.** design.md §9 sets the rules but the Figma has no frames for: the Render cold-start warm-up, an empty watchlist, no matching events, stale or failed sources, unknown coverage (a failed feed shown as "Unknown", never 0), the data-year label, and the 1024px sheet layout. Add those frames, or design them in code at the front-end phase.
9. **Fix copy and labels to match design.md §7.1.**
   - Evidence lines: `Source: CEPII BACI V202601 · data year 2024`, with the year read from the release. No hard-coded "as of 2024".
   - Overview and inspector: "Potential exposure", not "value at risk" or "impact". Show the excluded minor-source share. Use HS6 (HS 151110), not HS 1511.
   - Commodity Exposure: continuous HHI beside the band, both endpoint shares on the trend, a "Recent months" strip (Comtrade monthly value, coverage % of World, release date, "not part of shares"), and tonnes hidden below 90% quantity coverage.
   - Fallback tables: columns for export value, already supplies India, distance (approx.) and status (including Unknown); blocked candidates set aside; keep the spare-capacity caveat and add the pharma and chip caveat.
   - Replay Cases: a "Retrospective, built from data available today" badge, a timeline with announced / effective / lifted dates, and a coverage boundary panel on the Red Sea case.
   - Methods & Data: the static caveats (indirect dependencies and routes unknown, pharma and chip HS6 breadth, Taiwan reported as "Other Asia, nes" (490)) and a note that thresholds are AXIS defaults.

## Tokens

Use design.md §12 as written. The Figma colours match its light mode (§2.5) except for the contrast fixes above. The Figma file has no variables, so design.md is the single source of tokens.
