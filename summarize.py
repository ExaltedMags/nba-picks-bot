"""Extract tiered betting picks via the Gemini API (JSON schema output).

The model lists every wager and proposes a tier (play / lean / watch). Code then
applies the rules that must hold no matter what the model says
(`apply_tier_rules`): the creator's final sheet is authoritative, and the
headline bets a title promises ("My 3 Best ...") are plays.
"""

import json
import logging
import re
import time
from typing import Optional

from google import genai
from google.genai import errors, types

from config import (
    GEMINI_API_KEY,
    GEMINI_FALLBACK_MODEL,
    GEMINI_LAST_RESORT_MODEL,
    GEMINI_MODEL,
    GEMINI_MODEL_CHAIN,
)

logger = logging.getLogger(__name__)

NBA_TEAMS = [
    "Hawks", "Celtics", "Nets", "Hornets", "Bulls", "Cavaliers", "Mavericks", "Nuggets",
    "Pistons", "Warriors", "Rockets", "Pacers", "Clippers", "Lakers", "Grizzlies", "Heat",
    "Bucks", "Timberwolves", "Pelicans", "Knicks", "Thunder", "Magic", "76ers", "Suns",
    "Trail Blazers", "Kings", "Spurs", "Raptors", "Jazz", "Wizards",
]
TIERS = ("play", "lean", "watch")
MARKETS = ["moneyline", "spread", "total", "team_total", "player_prop", "parlay", "other"]

SYSTEM_PROMPT = (
    "You read an NBA betting video transcript (auto-captions, so names may be "
    "misspelled) and, when given, the creator's final picks sheet. List every "
    "wager the creator mentions and classify how committed they are to it.\n\n"
    "Tiers:\n"
    "- play: the creator commits to it: it is on the picks sheet, or they say they "
    "bet it / are on it / give it units, or it is one of the headline bets the "
    "video title promises.\n"
    "- lean: they like it but say it is not a bet, or hedge (\"I'm leaning\", "
    "\"I like it but it's juiced\", \"not brave enough\").\n"
    "- watch: mentioned without commitment: \"considering\", \"keep an eye on\", "
    "no line named, or only worth it if news breaks.\n"
    "A condition (\"if Wembanyama plays\") goes in `condition`; it does not change "
    "the tier by itself.\n\n"
    "Fields:\n"
    "- team_a / team_b: the two teams in the game, by nickname. Use \"Unknown\" only "
    "if the game cannot be identified.\n"
    "- selection: short and specific, e.g. \"Davion Mitchell Over 14.5 Points\", "
    "\"Heat ML\", \"Over 238.5\". Correct obvious caption misspellings of player "
    "names; when the sheet spells a name, use the sheet's spelling.\n"
    "- odds: American odds exactly as stated (\"-105\", \"+120\"), else null. Never guess.\n"
    "- units: number of units if stated, else null.\n"
    "- book: sportsbook if stated, else null.\n"
    "- line_note: at most 4 words about price or line when no exact odds are given, "
    "e.g. \"plus money\", \"juiced\", \"underdog\", \"expects 116+\", else null.\n"
    "- headline: true only for the bets the title promises (\"my 3 best bets\").\n"
    "- stated_bet: true when the creator says they are betting it.\n"
    "- sheet_index: for a pick on the sheet, the [n] number of that sheet line, else "
    "null. Every sheet line must appear exactly once in your output, even if the "
    "video never discusses it (then reasoning is null).\n"
    "- reasoning: the creator's actual reason in one sentence of at most 25 words. "
    "null if they gave none. Never restate the pick or write filler like \"good "
    "matchup\" alone.\n"
    "- tier_evidence: a short quote (under 12 words) of what they said that sets the tier.\n\n"
    "Do not invent picks, odds or reasoning. Each wager appears once. If and ONLY "
    "if no wager is stated anywhere, return {\"no_picks_stated\": true, \"picks\": []}."
)

_NULLABLE_STR = {"type": ["string", "null"]}
RESPONSE_SCHEMA = {
    "type": "object",
    "properties": {
        "no_picks_stated": {"type": "boolean"},
        "picks": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "team_a": {"type": "string", "enum": NBA_TEAMS + ["Unknown"]},
                    "team_b": {"type": "string", "enum": NBA_TEAMS + ["Unknown"]},
                    "market": {"type": "string", "enum": MARKETS},
                    "selection": {"type": "string"},
                    "odds": _NULLABLE_STR,
                    "units": {"type": ["number", "null"]},
                    "book": _NULLABLE_STR,
                    "line_note": _NULLABLE_STR,
                    "tier": {"type": "string", "enum": list(TIERS)},
                    "headline": {"type": "boolean"},
                    "stated_bet": {"type": "boolean"},
                    "condition": _NULLABLE_STR,
                    "reasoning": _NULLABLE_STR,
                    "sheet_index": {"type": ["integer", "null"]},
                    "tier_evidence": _NULLABLE_STR,
                },
                "required": [
                    "team_a", "team_b", "market", "selection", "odds", "units", "book",
                    "line_note", "tier", "headline", "stated_bet", "condition",
                    "reasoning", "sheet_index",
                ],
            },
        },
    },
    "required": ["no_picks_stated", "picks"],
}

MAX_TRANSCRIPT_CHARS = 80_000

# Retry transient Gemini failures (503 model-overloaded, 429 rate limit, timeouts)
# AND broken/empty content before giving up.
# Six attempts in all, so a run of 503s gets two tries on each model in the chain.
_RETRY_DELAYS = [2, 5, 10, 10, 15]

# Consecutive 503 "model overloaded" responses on one model before the
# remaining attempts move to the next model in the chain.
_OVERLOAD_SWITCH_AFTER = 2


def _next_model(chain: list, model: str) -> Optional[str]:
    """The model after `model` in the fallback chain, or None at the end."""
    index = chain.index(model)
    return chain[index + 1] if index + 1 < len(chain) else None


def _is_overloaded(exc: Exception) -> bool:
    return isinstance(exc, errors.APIError) and exc.code == 503

# Appended on retry to push the model to either extract picks or flag no-picks.
_ESCALATION = (
    "\n\n[RETRY] The previous attempt did not return usable JSON picks. Re-read "
    "the content and list EVERY wager mentioned, with its tier. If and ONLY IF no "
    'wager is stated anywhere, return {"no_picks_stated": true, "picks": []}.'
)


def _non_retryable_reason(exc: Exception) -> Optional[str]:
    """Identify API failures that cannot recover during this pipeline run."""
    if not isinstance(exc, errors.APIError):
        return None

    if exc.code == 429:
        payload = exc.details if isinstance(exc.details, dict) else {}
        error = payload.get("error", payload)
        for detail in error.get("details", []):
            for violation in detail.get("violations", []):
                quota_id = violation.get("quotaId", "").lower()
                description = violation.get("description", "").lower()
                if "perday" in quota_id or "per day" in description:
                    return "Gemini daily quota exhausted; wait for the quota reset or review API limits."
        # Short-lived rate limits remain eligible for the normal retry policy.
        return None

    if 400 <= exc.code < 500 and exc.code != 408:
        return f"Gemini request rejected (HTTP {exc.code}): {exc.message}"
    return None


# ---------------------------------------------------------------------------
# Title, parsing and tier rules
# ---------------------------------------------------------------------------

_WORD_NUMBERS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
                 "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10}
_NUM = r"\b(\d{1,2}|one|two|three|four|five|six|seven|eight|nine|ten)"
_HEADLINE_RES = [
    re.compile(_NUM + r"\s+(?:best|top|favou?rite|must|locks?)\b", re.IGNORECASE),
    re.compile(r"\b(?:top|best)\s+" + _NUM + r"\b", re.IGNORECASE),
]


def headline_count(title: str) -> Optional[int]:
    """Number of headline bets a title promises ("My 3 Best ...") or None."""
    for rx in _HEADLINE_RES:
        m = rx.search(title or "")
        if m:
            raw = m.group(1).lower()
            n = int(raw) if raw.isdigit() else _WORD_NUMBERS[raw]
            if 1 <= n <= 10:
                return n
    return None


def _clean(value) -> Optional[str]:
    text = str(value).strip() if value is not None else ""
    return text if text and text.lower() not in {"null", "none", "n/a"} else None


def _units(value) -> Optional[float]:
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


def _norm_key(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", (text or "").lower())


def _game(team_a: Optional[str], team_b: Optional[str]) -> tuple[str, str]:
    """Display name and a grouping key that is the same in either team order."""
    teams = [t for t in (team_a, team_b) if t in NBA_TEAMS]
    if len(teams) == 2 and teams[0] != teams[1]:
        return f"{teams[0]} vs {teams[1]}", "|".join(sorted(teams))
    if len(teams) == 1:
        return teams[0], teams[0]
    return "Other picks", "~other"


def _parse_picks_json(text: str) -> Optional[dict]:
    """Parse and validate the model's JSON. Return raw picks, or None if broken."""
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = cleaned.strip("`")
        if cleaned.startswith("json"):
            cleaned = cleaned[4:]
    try:
        data = json.loads(cleaned)
    except (json.JSONDecodeError, ValueError):
        return None
    if not isinstance(data, dict):
        return None

    raw_picks = data.get("picks")
    if not isinstance(raw_picks, list):
        return None

    picks = []
    for item in raw_picks:
        if not isinstance(item, dict):
            continue
        selection = _clean(item.get("selection"))
        if not selection:
            continue
        game, game_key = _game(_clean(item.get("team_a")), _clean(item.get("team_b")))
        tier = _clean(item.get("tier"))
        sheet_index = item.get("sheet_index")
        if isinstance(sheet_index, bool) or not isinstance(sheet_index, int):
            sheet_index = None
        picks.append({
            "game": game,
            "game_key": game_key,
            "selection": selection,
            "market": _clean(item.get("market")) or "other",
            "odds": _clean(item.get("odds")),
            "units": _units(item.get("units")),
            "book": _clean(item.get("book")),
            "line_note": _clean(item.get("line_note")),
            "tier": tier if tier in TIERS else "watch",
            "headline": item.get("headline") is True,
            "stated_bet": item.get("stated_bet") is True,
            "condition": _clean(item.get("condition")),
            "reasoning": _clean(item.get("reasoning")),
            "sheet_index": sheet_index,
        })

    no_picks = bool(data.get("no_picks_stated"))
    if not picks and not no_picks:
        # Neither picks nor an explicit "no picks" flag — a non-answer; retry.
        return None
    return {"picks": picks, "no_picks": no_picks and not picks}


_TIER_RANK = {"play": 0, "lean": 1, "watch": 2}
PICK_KEYS = ("game", "game_key", "selection", "market", "odds", "units", "book",
             "line_note", "tier", "origin", "condition", "reasoning")


def apply_tier_rules(picks: list[dict], sheet_plays: Optional[list[dict]] = None) -> list[dict]:
    """
    Turn the model's raw picks into the final, rule-checked list.

    - A non-empty sheet is the final word: each sheet line is a play carrying the
      sheet's units, odds, book and spelling, and a model "play" that is not on
      the sheet becomes a lean. Sheet lines the model missed are still added.
    - Without a sheet: headline bets and stated bets are plays.
    - One entry per selection and game; the stronger tier wins.

    `origin` says why a play is a play: "sheet", "sheet-only" (on the sheet but
    not discussed in the video), "best" (a headline bet) or "stated".
    """
    sheet_plays = sheet_plays or []
    sheet_keys = {_norm_key(p["selection"]): i for i, p in enumerate(sheet_plays)}
    matched: dict[int, dict] = {}
    out: list[dict] = []

    for raw in picks:
        pick = dict(raw, origin=None)
        idx = pick.get("sheet_index")
        if idx is None or not 0 <= idx < len(sheet_plays):
            idx = sheet_keys.get(_norm_key(pick["selection"]))
        if sheet_plays:
            if idx is not None and idx in matched:
                continue  # a second entry for the same sheet line
            if idx is not None:
                sheet = sheet_plays[idx]
                pick.update(
                    tier="play", origin="sheet" if pick["reasoning"] else "sheet-only",
                    selection=sheet["selection"], units=sheet["units"],
                    odds=sheet["odds"] or pick["odds"], book=sheet["book"] or pick["book"],
                    market="parlay" if sheet.get("parlay") else pick["market"],
                    sheet_index=idx,
                )
                matched[idx] = pick
            elif pick["tier"] == "play":
                pick["tier"] = "lean"
        elif pick["headline"]:
            pick.update(tier="play", origin="best")
        elif pick["tier"] == "play" or pick["stated_bet"]:
            pick.update(tier="play", origin="stated")
        out.append(pick)

    for i, sheet in enumerate(sheet_plays):
        if i not in matched:
            out.append({
                "game": "Other picks", "game_key": "~other", "selection": sheet["selection"],
                "market": "parlay" if sheet.get("parlay") else "other",
                "odds": sheet["odds"], "units": sheet["units"], "book": sheet["book"],
                "line_note": None, "tier": "play", "origin": "sheet-only",
                "condition": None, "reasoning": None, "sheet_index": i,
            })

    strongest: dict[str, dict] = {}
    for pick in out:
        key = _norm_key(pick["selection"]) + "|" + pick["game_key"]
        if key not in strongest or _TIER_RANK[pick["tier"]] < _TIER_RANK[strongest[key]["tier"]]:
            strongest[key] = pick
    final = [p for p in out if strongest[_norm_key(p["selection"]) + "|" + p["game_key"]] is p]

    # Sheet plays follow sheet order; everything else keeps the order mentioned.
    on_sheet = [p for p in final if p["origin"] in ("sheet", "sheet-only")]
    on_sheet.sort(key=lambda p: p["sheet_index"])
    rest = [p for p in final if p["origin"] not in ("sheet", "sheet-only")]
    return [{k: p.get(k) for k in PICK_KEYS} for p in on_sheet + rest]


# ---------------------------------------------------------------------------
# Gemini call
# ---------------------------------------------------------------------------


def summarize_with_gemini(
    transcript: Optional[str],
    scraped_picks: Optional[str],
    channel_name: str,
    video_title: str,
    sheet_plays: Optional[list[dict]] = None,
) -> dict:
    """
    Return a summary dict:
      {"picks": [<PICK_KEYS dict>], "no_picks": bool,
       "headline_expected": int|None, "note": str|None}
    or, when extraction is impossible, {"picks": [], "no_picks": False,
    "degraded": "<reason>"} so the caller can treat the channel as DEGRADED.

    `scraped_picks` is the sheet as text for the model; `sheet_plays` is the
    same sheet parsed into plays, which `apply_tier_rules` treats as final.
    """
    if not transcript and not scraped_picks:
        return {
            "picks": [],
            "no_picks": False,
            "degraded": "No transcript or picks sheet available — cannot summarize.",
        }

    expected = headline_count(video_title) if not sheet_plays else None
    parts: list[str] = [f"Channel: {channel_name}", f"Video title: {video_title}"]
    if expected:
        parts.append(
            f"The title promises {expected} headline bets: mark exactly {expected} "
            "picks headline=true, the ones the creator presents as those bets."
        )
    parts.append("")

    if transcript:
        truncated = transcript[:MAX_TRANSCRIPT_CHARS]
        if len(transcript) > MAX_TRANSCRIPT_CHARS:
            truncated += "\n[transcript truncated]"
        parts.append("=== VIDEO TRANSCRIPT ===")
        parts.append(truncated)

    if scraped_picks:
        parts.append("\n=== FINAL PICKS SHEET (the creator's official plays) ===")
        parts.append(scraped_picks)

    user_message = "\n".join(parts)

    # google-genai 3 defaults to v1, which has rejected system instructions
    # for these models. Keep the endpoint explicit across SDK upgrades. The retry
    # policy below owns retries so SDK retries cannot multiply quota usage.
    client = genai.Client(
        api_key=GEMINI_API_KEY,
        http_options=types.HttpOptions(
            api_version="v1beta",
            retry_options=types.HttpRetryOptions(attempts=1),
        ),
    )
    last_exc: Optional[Exception] = None
    chain = list(GEMINI_MODEL_CHAIN)
    model = chain[0]
    delays = [0] + _RETRY_DELAYS
    attempt = 0
    switched_to_fallback = False
    recount_note = ""
    recounted = False
    overloaded_count = 0

    while attempt < len(delays):
        delay = delays[attempt]
        # A fallback switch resends the same request immediately.
        if delay and not switched_to_fallback and not recount_note:
            logger.info(
                "Retrying Gemini for %s (attempt %d) after %ds", channel_name, attempt + 1, delay
            )
            time.sleep(delay)
        switched_to_fallback = False
        # Escalate the prompt on every retry so we don't just re-trigger the same
        # refusal/empty output.
        if recount_note:
            contents = user_message + recount_note
        else:
            contents = user_message if attempt == 0 else user_message + _ESCALATION
        recount_note = ""
        try:
            response = client.models.generate_content(
                model=model,
                contents=contents,
                config=types.GenerateContentConfig(
                    system_instruction=SYSTEM_PROMPT,
                    response_mime_type="application/json",
                    response_json_schema=RESPONSE_SCHEMA,
                ),
            )
            text = (response.text or "").strip()
        except Exception as exc:  # noqa: BLE001 — SDK raises many transient error types
            last_exc = exc
            logger.warning(
                "Gemini attempt %d (%s) failed for %s: %s", attempt + 1, model, channel_name, exc
            )
            reason = _non_retryable_reason(exc)
            if reason:
                next_model = _next_model(chain, model)
                if next_model:
                    # Permanent for this model only: hand the same request to
                    # the next model straight away.
                    logger.warning(
                        "Gemini model %s unusable (%s); falling back to %s",
                        model, reason, next_model,
                    )
                    model = next_model
                    overloaded_count = 0
                    switched_to_fallback = True
                    continue
                return {
                    "picks": [],
                    "no_picks": False,
                    "degraded": reason,
                    "retryable": False,
                }
            next_model = _next_model(chain, model)
            if _is_overloaded(exc) and next_model:
                overloaded_count += 1
                if overloaded_count >= _OVERLOAD_SWITCH_AFTER:
                    # This model is overloaded; spend the remaining attempts on
                    # the next one instead of hammering it (and the quota).
                    logger.warning(
                        "Gemini model %s overloaded %d times in a row; falling back to %s",
                        model, overloaded_count, next_model,
                    )
                    model = next_model
                    overloaded_count = 0
            else:
                overloaded_count = 0
            attempt += 1
            continue

        parsed = _parse_picks_json(text)
        if parsed is None:
            logger.warning(
                "Gemini attempt %d (%s) for %s produced broken/unparseable output, will retry",
                attempt + 1, model, channel_name,
            )
            attempt += 1
            continue

        found = sum(1 for p in parsed["picks"] if p["headline"])
        if expected and found != expected and not recounted and attempt + 1 < len(delays):
            # One re-ask when the headline count disagrees with the title.
            logger.warning(
                "%s: title promises %d headline bets, model marked %d; asking once more",
                channel_name, expected, found,
            )
            recounted = True
            recount_note = (
                f"\n\n[RETRY] The title promises {expected} headline bets but you marked "
                f"{found}. Mark exactly {expected} picks headline=true."
            )
            attempt += 1
            continue

        note = None
        if expected and found != expected:
            note = f"The title promises {expected} best bets; {found} could be identified."
        return {
            "picks": apply_tier_rules(parsed["picks"], sheet_plays),
            "no_picks": parsed["no_picks"] and not sheet_plays,
            "headline_expected": expected,
            "note": note,
        }

    logger.error("Gemini unusable for %s after retries: %s", channel_name, last_exc)
    return {
        "picks": [],
        "no_picks": False,
        "degraded": "AI pick extraction failed after retries.",
    }
