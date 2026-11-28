"""Fetch a creator's final picks sheet (a WordPress post) and parse its plays.

Primary source is the site's own WordPress REST API, which returns the post body
as HTML with no third party in between. Jina Reader is the fallback; it has
returned HTTP 500 for guybostonsports.com.
"""

import logging
import re
import time
from typing import Optional
from urllib.parse import urlsplit

import requests
from bs4 import BeautifulSoup

logger = logging.getLogger(__name__)

_JINA_PREFIX = "https://r.jina.ai/"
_TIMEOUT = 30
_RETRY_DELAYS = [5, 15, 30]
_PICKS_KEYWORDS = {"pick", "bet", "prediction", "best bet", "best bets", "plays", "play"}

# Headings that mark the end of the article body — everything from here down is
# comment forms, related posts, navigation, etc. and must never be returned.
_NOISE_HEADINGS = (
    "related",
    "post navigation",
    "leave a reply",
    "leave a comment",
    "cancel reply",
    "comments",
    "you may also like",
    "more from",
    "recent posts",
    "subscribe",
    "newsletter",
)

# A real picks sheet carries at least one of these: odds (+150/-110), units,
# over/under totals, spreads, prop/ML language, or pick/bet wording.
_BET_SIGNAL = re.compile(
    r"([+-]\d{2,4}\b|\b\d+(?:\.\d+)?\s*units?\b|\bo/?\s*\d|\bu/?\s*\d|\bover\b|\bunder\b"
    r"|\bspread\b|\btotal\b|\bml\b|\bmoneyline\b|\bparlay\b|\bprop\b|\bpick\b|\bbet\b)",
    re.IGNORECASE,
)


def _has_bet_signal(text: str) -> bool:
    return _BET_SIGNAL.search(text) is not None


def scrape_picks_page(url: str) -> Optional[str]:
    """Return plaintext picks content fetched via Jina Reader (no proxy needed)."""
    jina_url = f"{_JINA_PREFIX}{url}"
    headers = {"Accept": "text/plain", "X-Return-Format": "markdown"}

    resp = None
    for attempt, delay in enumerate([0] + _RETRY_DELAYS):
        if delay:
            logger.info("Scrape attempt %d for %s, waiting %ds", attempt + 1, url, delay)
            time.sleep(delay)
        try:
            resp = requests.get(jina_url, headers=headers, timeout=_TIMEOUT)
            if resp.status_code == 429 or resp.status_code >= 500:
                logger.warning("Got %d from Jina for %s, will retry", resp.status_code, url)
                continue
            resp.raise_for_status()
            break
        except requests.RequestException as exc:
            logger.error("Failed to fetch %s via Jina: %s", url, exc)
            return None
    else:
        logger.error("All retries exhausted for %s", url)
        return None

    text = resp.text.strip()
    if not text:
        logger.warning("Empty content from Jina for %s", url)
        return None

    blocks = _extract_picks_blocks(text)
    if not blocks:
        logger.warning("No picks content found at %s", url)
        return None

    result = "\n\n".join(blocks)

    # Backstop: only return content that actually carries a betting signal, so
    # stray boilerplate (comment forms, nav) never surfaces as a "picks sheet".
    if not _has_bet_signal(result):
        logger.warning("Scraped content for %s lacks any betting signal, discarding", url)
        return None

    logger.info("Scraped %d chars from %s via Jina", len(result), url)
    return result


def _clean_section(text: str) -> str:
    """Strip images, bare URLs, link-only lines, and nav/footer noise."""
    lines = []
    for line in text.split("\n"):
        stripped = line.strip()
        # Skip standalone image or linked-image lines
        if re.match(r"^!?\[.*?\]\(.*?\)$", stripped):
            continue
        # Skip bare URLs
        if re.match(r"^https?://\S+$", stripped):
            continue
        # Skip nav/footer lines
        if re.match(r"^(Post navigation|Copyright ©|← |→ )", stripped):
            continue
        # Replace inline images: ![Image N: alt](url) → alt, ![alt](url) → alt
        line = re.sub(r"!\[(?:Image \d+: )?([^\]]*)\]\([^)]+\)", r"\1", line)
        # Replace linked images: [![alt](src)](href) → alt
        line = re.sub(r"\[!\[(?:Image \d+: )?([^\]]*)\]\([^)]+\)\]\([^)]+\)", r"\1", line)
        # Drop lines that are empty after cleanup
        if not line.strip():
            continue
        lines.append(line)
    return "\n".join(lines)


def _heading_text(line: str) -> Optional[str]:
    """Return the text of a markdown heading line, or None if not a heading."""
    m = re.match(r"^#{1,6}\s+(.+)$", line)
    return m.group(1).strip() if m else None


def _label_text(line: str) -> Optional[str]:
    """
    Return the text of a 'label' line that introduces picks.

    Matches markdown headings (## Picks) and standalone bold labels rendered by
    the article (e.g. **Trey's Plays:**), which is how this site marks its plays.
    """
    heading = _heading_text(line)
    if heading is not None:
        return heading
    bold = re.match(r"^\*{1,3}(.+?)\*{1,3}:?\s*$", line.strip())
    if bold:
        return bold.group(1).strip()
    return None


def _is_noise(text: str) -> bool:
    t = text.lower()
    return any(noise in t for noise in _NOISE_HEADINGS)


def _extract_picks_blocks(text: str) -> list[str]:
    lines = text.split("\n")

    # 1. Truncate the document at the first noise section (comments / related /
    #    navigation) so that junk like "Leave a Reply" can never be captured.
    end = len(lines)
    for idx, line in enumerate(lines):
        heading = _heading_text(line)
        if heading and _is_noise(heading):
            end = idx
            break
    body = lines[:end]

    blocks: list[str] = []

    # 2. Capture each picks section, anchored on a heading OR a bold label that
    #    contains a picks keyword, up to the next heading.
    i = 0
    while i < len(body):
        label = _label_text(body[i])
        if label and not _is_noise(label) and any(kw in label.lower() for kw in _PICKS_KEYWORDS):
            section_lines = [body[i]]
            j = i + 1
            while j < len(body) and _heading_text(body[j]) is None:
                section_lines.append(body[j])
                j += 1
            section = _clean_section("\n".join(section_lines)).strip()
            if section:
                blocks.append(section)
            i = j
            continue
        i += 1

    # 3. Fallback: markdown table rows (some articles post picks as a table).
    if not blocks:
        table_lines = [l for l in body if l.strip().startswith("|") and "|" in l.strip()[1:]]
        if table_lines:
            blocks.append("\n".join(table_lines))

    # 4. Last resort: any body line that mentions a pick keyword.
    if not blocks:
        cleaned = _clean_section("\n".join(body))
        keep = [l for l in cleaned.split("\n") if any(kw in l.lower() for kw in _PICKS_KEYWORDS)]
        if keep:
            blocks.append("\n".join(keep))

    return blocks


# ---------------------------------------------------------------------------
# Structured sheet: WordPress REST first, Jina text second
# ---------------------------------------------------------------------------

_WP_TIMEOUT = 30
_WP_RETRY_DELAYS = [5, 15]

# Result marks the creator adds after games settle (win / loss / push).
_RESULT_MARKS = re.compile("[\u2705\u274c\U0001f17f\ufe0f]")
# "Davion Mitchell Over 14.5 Points (0.6. units, -105 Fanatics)"
# Anything after the "(units, odds book)" part is commentary, e.g. "Reason(s) why
# I played this: <link>", and is dropped.
_SHEET_LINE = re.compile(
    r"^(?:(?P<parlay>SGP|Parlay)\s*:\s*)?(?P<sel>.+?)\s*"
    r"\((?P<detail>[^()]*\bu(?:nits?)?\b[^()]*)\)(?P<tail>.*)$",
    re.IGNORECASE,
)
_UNITS = re.compile(r"(\d*\.?\d+)\.?\s*u(?:nits?)?\b", re.IGNORECASE)
_ODDS = re.compile(r"(?<![\w.])([+\-\u2212\u2013]\d{3,4})\b\s*(?P<book>[A-Za-z][\w .'&-]*)?")
_BET_WORDS = re.compile(r"\b(?:over|under|ml|moneyline|spread)\b|(?<![\w/])[+-]\d+(?:\.\d+)?\b", re.IGNORECASE)


def parse_sheet_line(line: str) -> Optional[dict]:
    """Parse one sheet line into {selection, units, odds, book, parlay}, or None."""
    text = _RESULT_MARKS.sub("", line).strip(" \t*-\u2022")
    if not text or text.startswith("#") or "=" in text:
        return None
    m = _SHEET_LINE.match(text)
    if m:
        selection, detail, parlay = m.group("sel").strip(), m.group("detail"), bool(m.group("parlay"))
    elif _BET_WORDS.search(text):
        selection, detail, parlay = text, "", text.lower().startswith(("sgp", "parlay"))
        selection = re.sub(r"^(SGP|Parlay)\s*:\s*", "", selection, flags=re.IGNORECASE)
    else:
        return None

    units = odds = book = None
    if (u := _UNITS.search(detail)):
        units = float(u.group(1))
    if (o := _ODDS.search(detail)):
        odds = o.group(1).replace("\u2212", "-").replace("\u2013", "-")
        book = (o.group("book") or "").strip() or None
    if parlay:
        legs = [leg.strip() for leg in selection.split(",") if leg.strip()]
        selection = "Parlay: " + " + ".join(legs)
    if not m and not _BET_WORDS.search(selection):
        return None
    return {"selection": selection, "units": units, "odds": odds, "book": book, "parlay": parlay}


def parse_sheet_html(html: str) -> list[dict]:
    """Return the plays listed in a WordPress post body (each <li> that parses)."""
    soup = BeautifulSoup(html, "html.parser")
    plays = []
    for li in soup.find_all("li"):
        play = parse_sheet_line(li.get_text(" ", strip=True))
        if play:
            plays.append(play)
    return plays


def parse_sheet_text(text: str) -> list[dict]:
    """Parse plays from Jina's markdown. Stricter: a line needs a units/odds detail."""
    plays = []
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped.startswith(("*", "-", "\u2022")) or "(" not in stripped:
            continue
        play = parse_sheet_line(stripped)
        if play and (play["units"] is not None or play["odds"]):
            plays.append(play)
    return plays


def _wp_api_url(url: str) -> Optional[str]:
    parts = urlsplit(url)
    slug = parts.path.rstrip("/").rsplit("/", 1)[-1]
    if not parts.netloc or not slug:
        return None
    return f"{parts.scheme or 'https'}://{parts.netloc}/wp-json/wp/v2/posts?slug={slug}&_fields=title,content"


def _fetch_wp_html(url: str) -> Optional[str]:
    api = _wp_api_url(url)
    if not api:
        return None
    for attempt, delay in enumerate([0] + _WP_RETRY_DELAYS):
        if delay:
            time.sleep(delay)
        try:
            resp = requests.get(api, timeout=_WP_TIMEOUT, headers={"Accept": "application/json"})
        except requests.RequestException as exc:
            logger.warning("WordPress API attempt %d failed for %s: %s", attempt + 1, url, exc)
            continue
        if resp.status_code == 429 or resp.status_code >= 500:
            logger.warning("WordPress API returned %d for %s", resp.status_code, url)
            continue
        if resp.status_code != 200:
            logger.warning("WordPress API returned %d for %s; not retrying", resp.status_code, url)
            return None
        try:
            posts = resp.json()
        except ValueError:
            logger.warning("WordPress API returned non-JSON for %s", url)
            return None
        if not isinstance(posts, list) or not posts:
            logger.info("WordPress API has no post for %s", url)
            return None
        return ((posts[0].get("content") or {}).get("rendered")) or None
    return None


def sheet_as_text(plays: list[dict]) -> str:
    """Render parsed plays as the text block the model reads."""
    lines = []
    for i, p in enumerate(plays):
        detail = ", ".join(x for x in (
            f"{p['units']:g} units" if p["units"] is not None else "", p["odds"] or "", p["book"] or ""
        ) if x)
        lines.append(f"[{i}] {p['selection']}" + (f" ({detail})" if detail else ""))
    return "\n".join(lines)


def fetch_picks_sheet(url: str) -> dict:
    """
    Return {"url", "plays": [...], "text": str|None, "source": "wordpress"|"jina"|None}.

    `plays` is empty when the sheet is unreachable or not posted yet; `text` is
    what the model reads (numbered plays, or Jina's raw extract as a last resort).
    """
    sheet = {"url": url, "plays": [], "text": None, "source": None}

    html = _fetch_wp_html(url)
    if html:
        plays = parse_sheet_html(html)
        sheet["source"] = "wordpress"
        if plays:
            sheet.update(plays=plays, text=sheet_as_text(plays))
            logger.info("Sheet: %d plays from WordPress API for %s", len(plays), url)
            return sheet
        logger.info("Sheet reached via WordPress API but lists no plays yet: %s", url)
        return sheet

    raw = scrape_picks_page(url)
    if raw:
        plays = parse_sheet_text(raw)
        sheet.update(source="jina", plays=plays, text=sheet_as_text(plays) if plays else raw)
        logger.info("Sheet: %d plays parsed from Jina for %s", len(plays), url)
    return sheet
