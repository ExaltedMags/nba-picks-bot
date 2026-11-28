## Handoff — 2026-11-28 17:10 PHT (BWTG6F4)

**Continue from `origin/main`** (`2d581b4`) for code. This branch,
`origin/handoff/BWTG6F4-20261128`, exists only to carry files: the email-redesign
drafts in `docs/` (commit `522f9c2`) and this note. Don't merge it into `main`.
Copy `docs/` across if the redesign work needs it. Left out on purpose: the old
`claude/*` and `fix/*` branches, which are all merged or abandoned.

**Next step:** nothing urgent. After tonight's 11 PM PHT run, check the
"Run picks automation" log for
`models/gemini-4-hydrogen:generateContent "HTTP/1.1 200 OK"` and
`Report emailed to`. Then:
1. Decide whether sustained `503` errors on Hydrogen should also fall back to
   `gemini-3.8-flash` (see Waiting on).
2. Optionally delete the merged remote branch `fix/gemini-model-migration`.

**In progress:** nothing in this session. The email redesign (prompt, output
schema, email layout) belongs to a separate chat. Its drafts are
`docs/email-improvement-plan.md` and `docs/email-sample.html`, copied unreviewed
from an untracked folder on BWTG6F4.

**Decisions and dead ends:**
- `gemini-2.5-flash` silently reroutes to the weaker `gemini-3.5-flash-lite`
  from 2026-12-01. PR #3 moved the bot to `gemini-4-hydrogen`, the only free
  Gemini 4 model, with `gemini-3.8-flash` as the fallback (`config.py`).
- The fallback fires only when the primary is rejected (4xx other than 408) or
  its daily quota runs out. The same request goes to the fallback once.
  Permanent errors on the fallback end the run with no retry loop. Temporary
  errors (503, 408, per-minute 429) retry on the same model (`summarize.py`).
- The API call is unchanged: `v1beta`, system instruction,
  `response_mime_type="application/json"` with no schema, SDK retries off.
  Google's Hydrogen docs only show JSON output paired with
  `response_json_schema`, but JSON without a schema works on the live API. No
  schema was added, because the output schema is owned by the redesign chat.
- `requirements.txt` doesn't pin `google-genai`. CI installs the latest
  version, which was 3.6.1 on 2026-11-27.
- Free-tier daily limits are counted per project and per model, reset at
  midnight Pacific (4 PM PHT), and are shown only in AI Studio. An unofficial
  figure for 3.8 Flash is about 20 requests a day. A normal run uses 2.

**Waiting on (your decision):** Hydrogen returns `503 high demand` often. In
the dry-run, Daft needed 4 tries; on 2026-11-27 it needed 2. If all 4 tries
fail, that channel is marked DEGRADED instead of falling back.

**Verified:**
- `python -m unittest discover -s tests -v`: 18 tests pass (BWTG6F4 and CI,
  2026-11-27).
- Live production run 46020999721 (2026-11-27 15:00 UTC): both channels got
  `200 OK` from Hydrogen and the report was emailed.

**Not verified:** behavior when Hydrogen's daily quota actually runs out on the
live API (covered only by mocked tests).

**Setup on a new device:**
- `pip install -r requirements.txt`. Tests import `httpx2`, which comes with
  google-genai.
- Secrets exist only as GitHub Actions secrets: `GEMINI_API_KEY`,
  `YOUTUBE_API_KEY`, `SUPADATA_API_KEY`, `SUPADATA_API_KEY_2`, `GMAIL_SENDER`,
  `GMAIL_APP_PASSWORD`, `REPORT_RECIPIENT`, `EV_CHANNEL_ID`, `HTTP_PROXY_URL`.
- To dry-run against the live API:
  `gh workflow run nba_picks.yml --ref <branch> -f dry_run=true`. Before
  picks videos post, raise `MAX_VIDEO_AGE_HOURS` on a throwaway branch.
- Device quirk on BWTG6F4: a Python package named `gh` comes before the GitHub
  CLI on PATH. Use `C:\Users\spxph6362\AppData\Local\Programs\gh\bin\gh.exe`
  or `pip uninstall gh`.

**Left behind:** the email-redesign chat's working copy of `docs/` on BWTG6F4
is still untracked in the main checkout. This branch holds a copy as of
2026-11-27 10:18. Any edits after that stay on the device until that chat
pushes them.
