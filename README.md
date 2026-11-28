# NBA Picks Bot

Automated daily NBA picks report emailed at 11:00 PM Philippine Time.

Fetches the latest picks videos, extracts transcripts, scrapes pinned comment
pick sheets, summarizes via Gemini, and sends a consolidated report.

Sources:

| Source | Channel | Content |
|---|---|---|
| EV | Guy Boston Sports (`@GuyBostonSports`) | NBA picks (video + guybostonsports.com sheet) |
| DAFT | Daft Previews (`@daftpreviews`) | NBA best bets / player props (video only) |

Every source is **additive**: it's included when a fresh video exists and
silently dropped otherwise (e.g. an off-day). The email is sent
whenever at least one source has clean content (see Guardrails).

## What the email shows

Every pick gets one of three tiers, and the email is ordered by them:

| Tier | Meaning |
|---|---|
| **Play** | Committed: on the creator's final sheet, one of the N bets the title promises ("My 3 Best ..."), or stated as a bet |
| **Lean** | Liked, but not bet |
| **Watching** | Mentioned without commitment, or no line named |

The top of the email lists tonight's plays from every source; each source then
shows plays as cards, then leans and the watch list grouped by game. When Guy
Boston's final sheet is available it is authoritative: every line on it is a
play with the sheet's units, odds and book. The sheet is read from the site's
WordPress API, with Jina Reader as the fallback.

Design notes and the approved mockup: `docs/email-improvement-plan.md`,
`docs/email-sample.html`. Preview the renderer on saved data with
`python render_report.py tests/fixtures/report_2026-11-25.json preview.html`.

---

## Setup Checklist

### 1. Get YouTube Data API Key
1. Go to [Google Cloud Console](https://console.cloud.google.com/)
2. Create/select a project → enable **YouTube Data API v3**
3. Credentials → **API Key** → copy it

### 2. Get Gemini API Key
1. Go to [Google AI Studio](https://aistudio.google.com/)
2. **Get API Key** → Create API Key → copy it

### 3. Set up Gmail delivery
1. Use a Gmail account as the sender (`GMAIL_SENDER`)
2. Enable 2-Step Verification, then create an **App Password** → use it as `GMAIL_APP_PASSWORD`
3. Set `REPORT_RECIPIENT` to the address that should receive the report

### 4. Find Channel IDs
YouTube channel IDs are not always in the URL. To find them:
- Go to the channel page → view page source (Ctrl+U) → search for `"channelId"` or `"externalId"` (a `UC…` string)
- For `@GuyBostonSports`: visit `https://www.youtube.com/@GuyBostonSports`
- Both channel IDs are wired in as defaults; only set `EV_CHANNEL_ID` /
  `DAFT_CHANNEL_ID` if you need to override them.

### 5. Add GitHub Secrets
Push this repo to GitHub, then go to **Settings → Secrets and variables → Actions** and add:

| Secret | Value |
|---|---|
| `YOUTUBE_API_KEY` | From step 1 |
| `GEMINI_API_KEY` | From step 2 |
| `SUPADATA_API_KEY` | Transcript API key |
| `GMAIL_SENDER` | Gmail address that sends the report |
| `GMAIL_APP_PASSWORD` | Gmail app password |
| `REPORT_RECIPIENT` | Email address to receive the report |
| `EV_CHANNEL_ID` | Optional — overrides the built-in Guy Boston Sports channel ID |
| `DAFT_CHANNEL_ID` | Optional — overrides the built-in Daft Previews channel ID |
| `HTTP_PROXY_URL` | Optional proxy URL for scraping |

### 6. Test the workflow
Go to **Actions** tab → **NBA Picks Daily Report** → **Run workflow**
Check **dry_run** to validate the full pipeline without sending email. A dry
run uploads the rendered email as the `email-preview` artifact. Before the
day's videos are up, set **max_video_age_hours** (e.g. `48`) to use older ones.

---

## Local Testing

```bash
pip install -r requirements.txt

export YOUTUBE_API_KEY=...
export GEMINI_API_KEY=...
export SUPADATA_API_KEY=...
export GMAIL_SENDER=...
export GMAIL_APP_PASSWORD=...
export REPORT_RECIPIENT=...
# export EV_CHANNEL_ID=...     # optional
# export DAFT_CHANNEL_ID=...   # optional

python main.py
# To build the report without sending email:
python main.py --dry-run
# ...and also write the HTML email to a file:
python main.py --dry-run --preview preview.html

# Run the offline regression suite:
python -m unittest discover -s tests -v
```

---

## Project Structure

```
nba-picks-bot/
├── .github/workflows/nba_picks.yml   # GitHub Actions cron
├── main.py                            # Orchestrator
├── fetch_video.py                     # YouTube Data API: latest video per channel
├── get_transcript.py                  # Supadata transcript extraction + cleaning
├── get_pinned_comment.py              # YouTube API: pinned comment URL extraction
├── scrape_picks.py                    # Final picks sheet: WordPress API, Jina fallback, parser
├── summarize.py                       # Gemini call (JSON schema) + tier rules
├── render_report.py                   # Email rendering: HTML + plain-text bodies
├── send_email.py                      # Gmail SMTP delivery (multipart: HTML + text)
├── config.py                          # Channel IDs, team names, filter logic
└── requirements.txt
```

---

## Schedule

Runs daily at **3:00 PM UTC = 11:00 PM Philippine Time (PHT)**.

- **Primary trigger:** a cron-job.org job calls the workflow's
  `workflow_dispatch` endpoint at 23:00 Asia/Manila. It fires within seconds of
  the set time.
- **Backup trigger:** the GitHub Actions `schedule` (`23 15 * * *`). GitHub runs
  schedules on a best-effort basis and they have arrived hours late, so the
  backup skips itself when a run since 14:55 UTC already succeeded or is still
  in progress. It only does real work if the primary trigger failed.

---

## Reliability / Guardrails

The email is sent whenever **at least one source has clean content** — you get
the good picks even if another channel didn't post, but you never see broken or
stale content.

- Each source is classified **OK** (clean summary), **EMPTY** (no fresh video),
  or **DEGRADED** (a video existed but couldn't be turned into a usable
  summary — e.g. the AI fell back to a raw transcript excerpt, or no
  transcript/picks sheet could be retrieved).
- A **DEGRADED** source triggers a full pipeline re-run (up to 3 attempts with
  backoff), except for permanent Gemini request errors or exhausted daily
  quota. Those stop immediately and include the actionable cause in the logs.
- Gemini uses API `v1beta` explicitly because the model's system instruction
  is rejected by `v1`. Transient rate limits, server errors, and invalid model
  output are still retried.
- After retries, each source is handled uniformly:
  - **OK** → shown in the report.
  - **EMPTY** / **DEGRADED** → omitted and listed transparently under
    "Not included today", so you always know what was checked.
- The email is only **skipped** when *no* source is OK:
  - all **EMPTY** (true off-day) → exit 0 (clean no-op, no email).
  - at least one **DEGRADED** and none OK → exit non-zero, so the GitHub Actions
    run goes **red** and you're alerted. Enable Actions failure notifications.

### Freshness (no stale videos)

A video only counts as "today's" if it was published within
`MAX_VIDEO_AGE_HOURS` (default **23h**, env-configurable). If today's video
isn't up yet, the channel is treated as **EMPTY** rather than silently falling
back to the previous day's video and mislabeling it as today's. The 23h default
is tuned to the 15:00 UTC run — adjust it if you change the cron time.
