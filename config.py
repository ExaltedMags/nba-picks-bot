import os

# Channel IDs
# EV   = Guy Boston Sports (@GuyBostonSports)
# DAFT = Daft Previews (@daftpreviews)
# Channel IDs are public (not secrets), so both default to the real ID and only
# need an env override if a channel ever changes.
# Use `or` rather than get()'s default so an env var that is *set but empty* —
# e.g. the workflow passing ${{ secrets.EV_CHANNEL_ID }} when that secret
# isn't defined, which GitHub injects as "" — falls back to the default instead
# of overriding it with an empty string (which yields an empty playlistId → 400).
EV_CHANNEL_ID = os.environ.get("EV_CHANNEL_ID") or "UCVtnLXbX0GeiV8CfM1-m_WA"
DAFT_CHANNEL_ID = os.environ.get("DAFT_CHANNEL_ID") or "UCwvzzWorj_-_d792FUo3gmg"

# API credentials from environment
YOUTUBE_API_KEY = os.environ.get("YOUTUBE_API_KEY")
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY")
SUPADATA_API_KEY = os.environ.get("SUPADATA_API_KEY")
SUPADATA_API_KEY_2 = os.environ.get("SUPADATA_API_KEY_2")

# Email delivery
GMAIL_SENDER = os.environ.get("GMAIL_SENDER")
GMAIL_APP_PASSWORD = os.environ.get("GMAIL_APP_PASSWORD")
REPORT_RECIPIENT = os.environ.get("REPORT_RECIPIENT")

# HTTP proxy URL for scraping — paste full URL from your proxy provider dashboard
# Format: http://username:password@host:port
# e.g. Webshare: copy the proxy URL directly from https://proxy.webshare.io/proxy/list
HTTP_PROXY_URL = os.environ.get("HTTP_PROXY_URL")

# Gemini models (all free tier as of 2026-12-08, per the Gemini API pricing page;
# gemini-3.8-flash is listed as free only through 2026-12-31).
# gemini-2.5-flash silently reroutes to the weaker gemini-3.5-flash-lite from
# 2026-12-01. summarize.py walks this chain in order: a model is left behind
# when it is rejected (4xx), its daily quota is exhausted, or it returns 503
# "overloaded" twice in a row.
GEMINI_MODEL = "gemini-4-hydrogen"
GEMINI_FALLBACK_MODEL = "gemini-3.8-flash"
GEMINI_LAST_RESORT_MODEL = "gemini-3.5-flash-lite"
GEMINI_MODEL_CHAIN = [GEMINI_MODEL, GEMINI_FALLBACK_MODEL, GEMINI_LAST_RESORT_MODEL]

# Freshness window: a video only counts as "today's" if it was published within
# this many hours of the run. This prevents grabbing a previous day's video and
# presenting it as today's. Tuned for the daily 15:00 UTC run (today's
# picks post in the ~16h before the run; the prior day's are ~24h+ old, so 23h
# accepts today's and rejects yesterday's). Adjust if you change the cron time.
# `or` so a set-but-empty value (a blank workflow input) still means 23.
MAX_VIDEO_AGE_HOURS = int(os.environ.get("MAX_VIDEO_AGE_HOURS") or "23")

# Timezone
PHT = "Asia/Manila"

# Sports to exclude from the NBA filter (matched on whole words, so "NBA" never
# matches inside "WNBA").
EXCLUDE_SPORTS = ["WNBA", "NFL", "MLB", "CFB", "NCAAB", "NCAAF", "Soccer", "NHL", "Tennis", "UFC"]

# Domains that indicate a valid picks article link in Ev's pinned comment
EV_PICKS_DOMAINS = ["guybostonsports.com"]
