"""Render the daily picks report as plain text and email-safe HTML.

The HTML uses tables + inline styles only (no <style> blocks, no external
assets) so it renders consistently in Gmail, Apple Mail and Outlook. It is
light-themed on purpose: Gmail's iPhone app darkens it well, while an email
authored dark gets re-coloured unpredictably.

Order follows importance, not the order things were said:
  1. Tonight's plays from every source, one line each.
  2. Per source: plays as cards, then leans, then the watch list, grouped by game.

Color has one meaning each: indigo = play, amber = lean, grey = watching,
green = a good price. Every tier also carries a text label, so nothing relies
on color alone.
"""

import html as _html
from typing import Optional

NO_PICKS_MESSAGE = "No betting picks were stated in this video."

F = "-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Helvetica,Arial,sans-serif"
NUM = "font-variant-numeric:tabular-nums;"

# All text pairs measure at least 4.5:1 on white (checked 2026-11-29).
C = dict(
    page="#f1f5f9", card="#ffffff", rule="#e2e8f0", ink="#0f172a", body="#334155",
    muted="#64748b", link="#4f46e5",
    play="#4338ca", play_tint="#eef2ff", play_edge="#4f46e5",
    lean="#92400e", lean_tint="#fef3c7", lean_edge="#d97706",
    watch="#475569", watch_tint="#f1f5f9", watch_edge="#94a3b8",
    good="#047857",
)

TIER_LABELS = {
    "play": ("Plays", "committed bets"),
    "lean": ("Leans", "likes it, did not bet it"),
    "watch": ("Watching", "mentioned, no commitment"),
}


def _e(text) -> str:
    return _html.escape(str(text), quote=True)


# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------


def _picks(result: dict, tier: Optional[str] = None) -> list[dict]:
    picks = (result.get("summary") or {}).get("picks") or []
    return [p for p in picks if tier is None or p.get("tier") == tier]


def count_tier(results: list[dict], tier: str) -> int:
    return sum(len(_picks(r, tier)) for r in results)


def _game_name(pick: dict) -> str:
    if pick.get("game_key") == "~other" and pick.get("market") == "parlay":
        return "Multiple games"
    return pick.get("game") or "Other picks"


def _group_by_game(picks: list[dict]) -> list[tuple[str, list[dict]]]:
    """Group picks by game key, keeping the first-seen order and name."""
    groups: dict[str, tuple[str, list[dict]]] = {}
    for pick in picks:
        key = pick.get("game_key") or pick.get("game") or "~other"
        name = _game_name(pick)
        groups.setdefault(key, (name, []))[1].append(pick)
    # "Other picks" always last.
    ordered = sorted(groups.items(), key=lambda kv: kv[0] == "~other")
    return [value for _, value in ordered]


def _odds(odds: Optional[str]) -> str:
    """Typographic minus for negative American odds."""
    if not odds:
        return ""
    return "−" + odds[1:] if odds.startswith("-") else odds


def _units(units) -> str:
    return f"{units:g}u" if isinstance(units, (int, float)) and units else ""


def _is_good_price(text: str) -> bool:
    t = (text or "").lower()
    return t.startswith("+") or "plus money" in t or "underdog" in t


def _origin(pick: dict, summary: dict) -> str:
    origin = pick.get("origin")
    if origin == "sheet":
        return "On the final sheet"
    if origin == "sheet-only":
        return "On the final sheet · not discussed in the video"
    if origin == "best":
        n = summary.get("headline_expected")
        return f"One of the {n} best bets in the title" if n else "A headline bet"
    return "Stated as a bet in the video"


def _price_text(pick: dict) -> str:
    parts = [_odds(pick.get("odds")) or pick.get("line_note") or "", _units(pick.get("units"))]
    return " · ".join(p for p in parts if p)


def build_subject(results: list[dict], date_label: str) -> str:
    plays, leans = count_tier(results, "play"), count_tier(results, "lean")
    return (f"NBA picks, {date_label}: {plays} play{'s' if plays != 1 else ''}, "
            f"{leans} lean{'s' if leans != 1 else ''}")


def _preheader(results: list[dict]) -> str:
    plays = [p["selection"] for r in results for p in _picks(r, "play")]
    if not plays:
        return "No committed plays tonight; leans and the watch list are inside."
    return " · ".join(plays[:4]) + (" and more" if len(plays) > 4 else "")


def _sheet_note(result: dict) -> tuple[str, Optional[str]]:
    """(text, link) describing where the plays came from, or ("", None)."""
    sheet = result.get("sheet") or {}
    url = sheet.get("url") or result.get("picks_url")
    if not url:
        return "", None
    if sheet.get("plays"):
        return "Plays, units and odds come from the final sheet.", url
    return "The final sheet listed no plays when this ran.", url


# ---------------------------------------------------------------------------
# Plain-text body (fallback part for clients that don't render HTML)
# ---------------------------------------------------------------------------

_DIVIDER = "─" * 30


def _text_pick(pick: dict, summary: dict, with_origin: bool) -> list[str]:
    price = _price_text(pick)
    head = f"  • {pick['selection']}" + (f"  ({price})" if price else "")
    if with_origin and pick.get("book"):
        head += f"  {pick['book']}"
    lines = [head]
    if with_origin:
        lines.append(f"      {_origin(pick, summary)}")
    if pick.get("condition"):
        lines.append(f"      Only {pick['condition']}")
    if pick.get("reasoning"):
        lines.append(f"      {pick['reasoning']}")
    return lines


def render_text(
    results: list[dict],
    skipped: Optional[list[tuple[str, str]]],
    date_str: str,
    ts_str: str,
) -> str:
    plays = [(r, p) for r in results for p in _picks(r, "play")]
    parts = [f"NBA PICKS — {date_str}", f"TONIGHT'S PLAYS ({len(plays)})"]
    if plays:
        parts[-1] += "\n" + "\n".join(
            f"  • {p['selection']}" + (f"  ({_price_text(p)})" if _price_text(p) else "")
            + f"  — {r['channel_name']}, {_game_name(p)}"
            for r, p in plays
        )
    else:
        parts[-1] += "\n  No committed plays tonight."

    for result in results:
        summary = result.get("summary") or {}
        video = result["video"]
        lines = [_DIVIDER, result["channel_name"].upper(), _DIVIDER,
                 f"Watch: {video['title']}", video["url"]]
        note, link = _sheet_note(result)
        if note:
            lines.append(f"{note} {link}")
        if summary.get("note"):
            lines.append(summary["note"])
        if summary.get("no_picks"):
            lines += ["", NO_PICKS_MESSAGE]
        for tier in ("play", "lean", "watch"):
            picks = _picks(result, tier)
            if not picks:
                continue
            name, blurb = TIER_LABELS[tier]
            lines += ["", f"{name.upper()} ({len(picks)}) — {blurb}"]
            for game, group in _group_by_game(picks):
                lines.append(game)
                for p in group:
                    lines += _text_pick(p, summary, with_origin=tier == "play")
        parts.append("\n".join(lines))

    if skipped:
        lines = [_DIVIDER, "Not included today:"]
        lines += [f"  • {name} — {reason}" for name, reason in skipped]
        parts.append("\n".join(lines))

    parts.append(f"{_DIVIDER}\nGenerated {ts_str}")
    return "\n\n".join(parts)


# ---------------------------------------------------------------------------
# HTML body
# ---------------------------------------------------------------------------


def _pill(text: str, fg: str, bg: str) -> str:
    return (f'<span style="display:inline-block;background:{bg};color:{fg};font-family:{F};'
            f'font-size:11px;font-weight:700;letter-spacing:0.06em;text-transform:uppercase;'
            f'line-height:1;padding:5px 8px;border-radius:4px;">{_e(text)}</span>')


def _tier_header(tier: str, count: int, top: int) -> str:
    name, blurb = TIER_LABELS[tier]
    return (f'<div style="padding:{top}px 0 10px;font-family:{F};">'
            f'{_pill(f"{name} · {count}", C[tier], C[tier + "_tint"])}'
            f'<span style="font-size:13px;color:{C["muted"]};padding-left:8px;">{_e(blurb)}</span></div>')


def _condition(text: Optional[str]) -> str:
    if not text:
        return ""
    return (f'<div style="font-family:{F};font-size:13px;font-weight:700;color:{C["ink"]};'
            f'line-height:1.4;padding-top:4px;">Only {_e(text)}</div>')


def _price_html(pick: dict) -> str:
    odds = _odds(pick.get("odds"))
    if odds:
        color = C["good"] if odds.startswith("+") else C["ink"]
        return f'<span style="color:{color};">{_e(odds)}</span>'
    note = pick.get("line_note")
    if note:
        color = C["good"] if _is_good_price(note) else C["muted"]
        return f'<span style="color:{color};">{_e(note)}</span>'
    return ""


def _summary_row(result: dict, pick: dict, last: bool) -> str:
    right = " · ".join(x for x in (_price_html(pick), _e(_units(pick.get("units")))) if x)
    border = "" if last else f"border-bottom:1px solid {C['rule']};"
    return (f'<tr><td style="padding:10px 0;{border}font-family:{F};vertical-align:top;">'
            f'<div style="font-size:15px;font-weight:600;color:{C["ink"]};line-height:1.35;">{_e(pick["selection"])}</div>'
            f'<div style="font-size:13px;color:{C["muted"]};line-height:1.4;padding-top:2px;">'
            f'<span style="color:{C["body"]};font-weight:600;">{_e(result["channel_name"])}</span> · {_e(_game_name(pick))}</div></td>'
            f'<td align="right" style="padding:10px 0 10px 12px;{border}font-family:{F};font-size:14px;'
            f'font-weight:600;color:{C["ink"]};white-space:nowrap;vertical-align:top;line-height:1.35;{NUM}">{right}</td></tr>')


def _play_card(pick: dict, summary: dict) -> str:
    meta = " · ".join(x for x in (_price_html(pick), _e(_units(pick.get("units"))), _e(pick.get("book") or "")) if x)
    game = f'<span style="font-weight:400;color:{C["muted"]};">{" · " if meta else ""}{_e(_game_name(pick))}</span>'
    why = (f'<div style="font-size:14px;color:{C["body"]};line-height:1.5;padding-top:8px;">'
           f'{_e(pick["reasoning"])}</div>') if pick.get("reasoning") else ""
    return (f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" '
            f'style="border:1px solid {C["rule"]};border-left:4px solid {C["play_edge"]};border-radius:8px;'
            f'margin:0 0 10px;background:{C["card"]};"><tr><td style="padding:14px 16px;font-family:{F};">'
            f'<div>{_pill("Play", C["play"], C["play_tint"])}'
            f'<span style="font-size:13px;color:{C["muted"]};padding-left:8px;">{_e(_origin(pick, summary))}</span></div>'
            f'<div style="font-size:17px;font-weight:700;color:{C["ink"]};line-height:1.3;padding-top:9px;">{_e(pick["selection"])}</div>'
            f'<div style="font-size:14px;font-weight:600;color:{C["ink"]};line-height:1.4;padding-top:3px;{NUM}">{meta}{game}</div>'
            f'{_condition(pick.get("condition"))}{why}</td></tr></table>')


def _row_group(game: str, picks: list[dict], tier: str) -> str:
    out = [f'<div style="font-family:{F};font-size:13px;font-weight:600;color:{C["muted"]};'
           f'padding:12px 0 6px;">{_e(game)}</div>']
    for p in picks:
        price = _price_html(p)
        price = f'<span style="font-weight:600;font-size:13px;"> · {price}</span>' if price else ""
        why = (f'<div style="font-size:14px;color:{C["body"]};line-height:1.5;padding-top:2px;">'
               f'{_e(p["reasoning"])}</div>') if p.get("reasoning") else ""
        out.append(
            f'<div style="font-family:{F};padding:4px 0 6px 12px;border-left:4px solid {C[tier + "_edge"]};'
            f'margin-bottom:8px;"><div style="font-size:15px;font-weight:600;color:{C["ink"]};'
            f'line-height:1.35;{NUM}">{_e(p["selection"])}{price}</div>'
            f'{_condition(p.get("condition"))}{why}</div>')
    return "".join(out)


def _channel_section(result: dict) -> str:
    video = result["video"]
    summary = result.get("summary") or {}

    notes = []
    note, link = _sheet_note(result)
    if note:
        notes.append(f'{_e(note)} <a href="{_e(link)}" style="color:{C["link"]};">Open final sheet</a>')
    if summary.get("note"):
        notes.append(_e(summary["note"]))
    notes_html = "".join(
        f'<div style="font-family:{F};font-size:13px;color:{C["muted"]};line-height:1.45;padding-top:6px;">{n}</div>'
        for n in notes)

    body = []
    if summary.get("no_picks"):
        body.append(f'<div style="font-family:{F};font-size:14px;color:{C["muted"]};'
                    f'padding-top:14px;">{_e(NO_PICKS_MESSAGE)}</div>')
    top = 18
    for tier in ("play", "lean", "watch"):
        picks = _picks(result, tier)
        if not picks:
            continue
        body.append(_tier_header(tier, len(picks), top))
        if tier == "play":
            body.extend(_play_card(p, summary) for p in picks)
        else:
            body.extend(_row_group(game, group, tier) for game, group in _group_by_game(picks))
        top = 22

    return (f'<tr><td style="padding:26px 24px 22px;border-top:1px solid {C["rule"]};">'
            f'<div style="font-family:{F};font-size:19px;font-weight:700;color:{C["ink"]};line-height:1.3;">'
            f'{_e(result["channel_name"])}</div>'
            f'<div style="font-family:{F};font-size:14px;line-height:1.45;padding-top:3px;">'
            f'<a href="{_e(video["url"])}" style="color:{C["link"]};text-decoration:underline;">'
            f'Watch “{_e(video["title"])}”</a></div>{notes_html}{"".join(body)}</td></tr>')


def render_html(
    results: list[dict],
    skipped: Optional[list[tuple[str, str]]],
    date_str: str,
    ts_str: str,
) -> str:
    plays = [(r, p) for r in results for p in _picks(r, "play")]
    if plays:
        rows = "".join(_summary_row(r, p, i == len(plays) - 1) for i, (r, p) in enumerate(plays))
        summary_html = (f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" '
                        f'style="margin-top:10px;">{rows}</table>')
        lede = "The bets the channels actually committed to. Leans and the watch list are further down."
    else:
        summary_html = ""
        lede = "No committed plays tonight. Leans and the watch list are below."

    sections = "".join(_channel_section(r) for r in results)

    skipped_html = ""
    if skipped:
        items = "".join(
            f'<div style="padding-top:2px;">• {_e(name)} — {_e(reason)}</div>' for name, reason in skipped
        )
        skipped_html = (f'<tr><td style="padding:14px 24px;border-top:1px solid {C["rule"]};font-family:{F};'
                        f'font-size:13px;color:{C["muted"]};line-height:1.5;">'
                        f'<div style="font-weight:600;">Not included today</div>{items}</td></tr>')

    preheader = (f'<div style="display:none;max-height:0;overflow:hidden;opacity:0;color:transparent;'
                 f'mso-hide:all;">{_e(_preheader(results))}{"&#8199;&#847;" * 60}</div>')

    return f"""\
<div style="margin:0;padding:0;background:{C['page']};">
{preheader}
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:{C['page']};">
<tr><td align="center" style="padding:20px 10px;">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="max-width:600px;background:{C['card']};border-radius:12px;border:1px solid {C['rule']};">
<tr><td style="padding:24px 24px 20px;border-top:4px solid {C['play_edge']};border-radius:12px 12px 0 0;">
<div style="font-family:{F};font-size:13px;color:{C['muted']};line-height:1.4;">{_e(date_str)}</div>
<div style="font-family:{F};font-size:24px;font-weight:700;color:{C['ink']};line-height:1.25;letter-spacing:-0.01em;padding-top:2px;">Tonight’s plays <span style="color:{C['play']};{NUM}">{len(plays)}</span></div>
<div style="font-family:{F};font-size:14px;color:{C['muted']};line-height:1.45;padding-top:3px;">{_e(lede)}</div>
{summary_html}
</td></tr>
{sections}
{skipped_html}
<tr><td style="padding:14px 24px 18px;border-top:1px solid {C['rule']};font-family:{F};font-size:12px;color:{C['muted']};line-height:1.5;">Generated {_e(ts_str)}</td></tr>
</table>
</td></tr>
</table>
</div>
"""


if __name__ == "__main__":
    # Preview a saved report: python render_report.py tests/fixtures/report_2026-11-25.json out.html
    import json
    import sys

    data = json.load(open(sys.argv[1], encoding="utf-8"))
    page = render_html(data["results"], data.get("skipped"), data["date_str"], data["ts_str"])
    with open(sys.argv[2], "w", encoding="utf-8") as fh:
        fh.write(f"<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\">"
                 f"<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
                 f"<title>{_e(build_subject(data['results'], data.get('date_label', '')))}</title></head>"
                 f"<body style=\"margin:0;background:{C['page']};\">{page}</body></html>")
    print(f"Wrote {sys.argv[2]}")
