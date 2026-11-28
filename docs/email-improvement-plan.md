# Plan: make the daily picks email actionable

Based on the Nov 25, 2026 report (9 printed pages, 64 cards) and the current code.

**Status (Nov 29, 2026):** built on `feat/actionable-email-redesign`. Decisions taken after this plan was written: tiers are Play / Lean / Watching; Watching uses the same full rows as Leans; the email stays light on the original palette (it renders well in the Gmail iPhone app in dark mode), and `email-sample.html` is the approved look. The model switch (step 0) shipped separately in PR #3.

## 1. What is wrong today

**The email has one level of priority, and it is the wrong one.** Every pick is a full-size card, in the order the video mentions it.

| Source | Cards shown | Actually bet / headlined | Where they sit |
| --- | --- | --- | --- |
| Guy Boston Sports | 23 | 6 plays on his final sheet | Not marked. 2 of the 6 are missing or mangled. |
| Daft Previews | 41 | 3 (title: "My 3 Best NBA Player Prop Bets") | Pages 4 and 7, with 24 other cards between them |

Root causes, each traced to code:

1. **No tier field.** The model returns free text in `units` (`summarize.py:27`) and the renderer guesses "lean" with a regex (`render_report.py:23`). So we get 20+ different badge wordings: "Considering (Lean)", "Lean (deterred by juice)", "Psycho alert alarm", "Favorite play (scared to make)".
2. **`line` is free text too** (`summarize.py:26`). It holds odds ("-105"), a number ("238.5"), a vibe ("slight plus money"), or a guess ("expects big number, 116+"). The badge cannot be scanned.
3. **The prompt asks for everything, equally** ("Extract EVERY betting pick… including casually stated leans", `summarize.py:16`). Nothing tells the model the title promises 3 best bets.
4. **The final sheet never arrived.** Jina Reader returned HTTP 500 for the article (re-checked Nov 27: still 500). The site's own WordPress API returns it cleanly — see section 3.
5. **Even when scraped, the sheet is dumped as a text block at the bottom** (`render_report.py:182`), not connected to the cards.
6. **Auto-caption errors pass straight through**: "Muel Brown Jr." (sheet says Mikel Brown Jr.), "Darius Akov", LaMelo Ball listed under Timberwolves–Thunder. The same game is named two ways across sources ("Sixers vs. Heat" / "Miami Heat vs. Philadelphia 76ers").
7. **Filler reasoning**: "He's coming into his own.", "Combination of individual pick reasonings."

What the sheet said on Nov 25, none of which the email showed as final:

```
Davion Mitchell Over 14.5 Points (0.6 units, -105 Fanatics)
Kevin Durant Over 19.5 Points (0.33 units, -128 FanDuel)
SGP: Kevin Durant Over 19.5 Points, Rockets ML (0.25 units, +118 ProphetX)
SGP: Matas Buzelis Over 14.5 Points, Bulls +9.5 (0.33 units, +106 NoVig)
Jalen Brunson Over 24.5 Points (0.5 units, -138 NoVig)
Mikel Brown Jr. Over 14.5 Points (0.4 units, -138 NoVig)
```

## 2. Target: three tiers, one meaning each

| Tier | Label in email | A pick lands here when… |
| --- | --- | --- |
| `play` | **Play** | It is on the creator's final sheet, OR it is one of the N headline bets the title promises, OR the creator says they bet it / gives units |
| `lean` | Lean | The creator likes it but says it is not a bet, or hedges ("leaning", "I like it but it's juiced") |
| `watch` | Watching | Conditional or exploratory: "considering", "if X plays", no line given |

Rules that make this hold:

- **Sheet wins.** Every sheet line becomes a `play` with the sheet's units, odds, book and spelling. If the video never discussed it, the card says "On the sheet, not discussed in the video".
- **Title sets the count.** Code reads N from titles like "My 3 Best…" and passes it to the model: "exactly N picks are the headline bets; find them". If the model returns a different count, retry once; if it still disagrees, send anyway and say so in the section header ("Title promises 3, found 2").
- **A condition is its own field**, not part of the tier. "Spurs -2.5 — only if Wembanyama plays" stays a play with a visible condition.

### New pick schema (enforced with Gemini `response_schema`, not just a prompt)

| Field | Type | Example |
| --- | --- | --- |
| `team_a`, `team_b` | enum of the 30 NBA teams | `Heat`, `76ers` |
| `market` | enum: moneyline, spread, total, team_total, player_prop, parlay | `player_prop` |
| `selection` | string | `Davion Mitchell Over 14.5 Points` |
| `odds` | string or null, American odds only | `-105` |
| `units` | number or null | `0.6` |
| `book` | string or null | `Fanatics` |
| `price_note` | enum or null: plus_money, juiced | `juiced` |
| `tier` | enum: play, lean, watch | `play` |
| `condition` | string or null | `if Wembanyama plays` |
| `reasoning` | string or null, max ~20 words, null if only filler | |
| `tier_evidence` | short verbatim quote, for logs only | `"this is my favorite play"` |
| `sheet_index` | int or null — which sheet line this matches | `0` |

Code-side cleanup after the model answers: canonical game key (sorted team pair) so both sources group identically; drop a pick with no line and no reasoning; de-duplicate same selection within a source.

## 3. Getting the sheet reliably

- Primary: `GET https://guybostonsports.com/wp-json/wp/v2/posts?slug=<slug>&_fields=title,content`. Verified Nov 27: HTTP 200, 6 KB, plays are `<li>` items under a "Plays:" label. No proxy, no third party.
- Fallback: existing Jina path.
- Parse deterministically: one regex per `<li>` → selection, units, odds, book; `SGP:` prefix → parlay legs. Strip the ✅ ❌ 🅿️ result marks he adds after games.
- If the sheet has zero plays at run time (he sometimes posts later), say "Final sheet not posted yet" with a link — never the raw URL as link text.

## 4. Email layout

Order by importance, not by video order (counts below are illustrative):

```
Subject:   NBA picks, Nov 25: 9 plays, 14 leans
Preheader: Davion Mitchell O14.5 pts · KD O19.5 pts · Kuzma O2.5 ast …

TONIGHT'S PLAYS (9)                      <- one screen, both sources
  Davion Mitchell Over 14.5 Points   −105   0.6u   GBS · sheet
  Kyle Kuzma Over 2.5 Assists        plus $   —    Daft · best bet
  …

GUY BOSTON SPORTS — 6 plays · 5 leans · 6 watching        [Watch video]
  Plays     full cards: selection, odds · units · book, condition, reasoning
  Leans     compact rows grouped by game: selection, line, one-line reason
  Watching  one dense line per game: "Heat ML, Over 238.5 (if Giannis plays)"

DAFT PREVIEWS — 3 plays · 9 leans · 26 watching           [Watch video]
  (same structure)

Not included today · Generated 23:03 PHT
```

Expected length for the Nov 25 data: roughly half the length, with everything actionable on the first screen.

## 5. Interface review of the current email (`render_report.py`)

Scope: the HTML and text email, light mode, as rendered in Gmail web (from the PDF). Stack: Python string templates, inline styles, table layout. No design docs in the repo.

| Domain | Evidence inspected | Result |
| --- | --- | --- |
| Accessibility | Card and chip markup, color pairs | 2 findings |
| Layout | Section order, grouping, sheet block | 2 findings |
| Writing | Labels, badges, link text, subject | 2 findings |
| Typography | Sizes, numerals, punctuation | 1 finding |
| Colors | 10 measured pairs | 1 finding (plus the contrast one above) |
| UI polish | Radii, borders, emoji, motion | 1 finding; no motion, correctly |

| Severity | Domain | Location | Before | After | Why |
| --- | --- | --- | --- | --- | --- |
| HIGH | Accessibility | `render_report.py:115`, `:138` | Official vs lean shown only by indigo vs amber left border; official cards often carry no label at all | Text tier label on every card ("Play", "Lean"); border becomes secondary | Meaning carried by color alone (WCAG 1.4.1); also lost in Gmail's print view |
| HIGH | Colors | `render_report.py:185`, `:194`, `:222`, `:237` | `#94a3b8` text on white = 2.56:1 at 11–12px | `#64748b` (4.76:1), already used for reasoning | Fails 4.5:1 for body text (WCAG 1.4.3) |
| HIGH | Layout | `render_report.py:176` | All picks in video order at one weight | Plays summary first, then tiers in descending weight (section 4) | Most important content must lead; today it is on pages 4 and 7 |
| MEDIUM | Writing | `summarize.py:26-27` → `render_report.py:118-124` | 20+ free-text badge wordings | 3 fixed tier labels; odds/units as plain data | One vocabulary; a badge has to mean the same thing every time |
| MEDIUM | Colors | `render_report.py:115`, `:122` | Amber (warning hue) on 38 of 41 Daft cards | Leans go neutral gray; amber only for a condition ("if Giannis plays") | One color, one meaning; a wall of warning color warns about nothing |
| MEDIUM | Layout | `render_report.py:182-198` | Sheet as a `pre-wrap` text dump, or a raw 120-character URL | Sheet data merged into cards; link text "Open final sheet" | Links describe their destination; structure over dumps |
| MEDIUM | Writing | `main.py:171` | Subject identical every day: "🎯 Daily Picks Report — date" | Counts in the subject, top plays in a hidden preheader | The inbox row should answer "anything worth opening?" |
| MEDIUM | Typography | `render_report.py:107`, `:142` | Odds and lines in proportional figures with hyphen-minus; body copy 13px | `font-variant-numeric: tabular-nums`, real minus (−105), 14–15px reasoning, 12px floor | Numbers are the data here; they should align and read cleanly on a phone |
| LOW | UI polish | `render_report.py:163`, `:166`, `:186`, `:232`, `:237` | Five emoji used as icons (🎯 📺 ▶ 📋 ⏱) | Remove; keep one in the subject at most | Decoration competing with content; renders differently per client |

Verification: rendered output read from all 9 PDF pages; contrast computed for 10 declared pairs (script, WCAG formula). **Not verified:** dark mode in Gmail/Apple Mail, Outlook desktop, 320px width, screen-reader reading order.

Verdict: `Block` — three HIGH findings; all are fixed by sections 2 and 4.

Design notes from the Emil Kowalski lens: no animation (email clients strip it, and a daily-read surface should not animate anyway); the craft here is restraint — fewer weights, one accent, numbers that line up, and the right default order so nobody has to hunt.

## 6. Build order

1. **Sheet fetch + parser** (`scrape_picks.py`): WP REST primary, Jina fallback, structured output. Fixture: the Nov 25 article JSON.
2. **Extraction** (`summarize.py`): new schema via `response_schema`, tier rules, title-count hint, sheet lines passed as authoritative, post-validation and merge.
3. **Renderer** (`render_report.py`): section 4 layout for HTML and plain text; new subject and preheader (`main.py`).
4. **Preview + tests**: `python main.py --dry-run --out preview.html`; snapshot tests on a saved fixture; unit tests for the sheet regex, tier merge, title-count parse.
5. **Dry-run for 2–3 nights** via the existing `dry_run` workflow input, compare against the videos, then switch on.

Steps 1–2 fix content quality and can ship before the redesign.

## 7. Open choices (recommendations given)

- Tier names: **Play / Lean / Watching** (recommended) vs. Final / Lean / Maybe.
- Watching tier: **dense one-liners** (recommended) vs. dropping it entirely.
- Model: `gemini-2.5-flash` (`config.py:32`) stops being served on **December 1, 2026**; requests will silently route to `gemini-3.5-flash-lite` ([Google's deprecations page](https://aistudio.google.com/docs/deprecations)). Do this as step 0: switch to `gemini-4-hydrogen` with `gemini-3.8-flash` as fallback, and confirm with one dry run that JSON-schema output works through the current SDK call.
