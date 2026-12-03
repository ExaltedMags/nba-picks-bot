"""Fetch YouTube transcripts via Supadata API."""

import logging
import re
import time
from typing import Optional

from supadata import Supadata

from config import SUPADATA_API_KEY, SUPADATA_API_KEY_2

logger = logging.getLogger(__name__)

# Captions for a freshly uploaded video may not be ready yet, and Supadata can
# return transient errors — retry a few times before giving up.
_RETRY_DELAYS = [5, 15, 30]


def _is_limit_exceeded(exc: Exception) -> bool:
    msg = str(exc).lower()
    # When the quota is exhausted Supadata's error body includes an
    # `upgrade_url` field the SDK's SupadataError doesn't accept, so the SDK
    # itself raises a TypeError and the real "limit-exceeded" text is lost.
    return "limit-exceeded" in msg or "upgrade_url" in msg


def _fetch_transcript(client: Supadata, video_id: str, fallback_key: Optional[str] = None):
    last_exc: Optional[Exception] = None
    for attempt, delay in enumerate([0] + _RETRY_DELAYS):
        if delay:
            logger.info("Retrying transcript for %s (attempt %d) after %ds", video_id, attempt + 1, delay)
            time.sleep(delay)
        try:
            result = client.youtube.transcript(video_id=video_id, lang="en")
        except Exception as exc:  # noqa: BLE001 — SDK raises several error types
            last_exc = exc
            logger.warning("Transcript attempt %d failed for %s: %s", attempt + 1, video_id, exc)
            if _is_limit_exceeded(exc) and fallback_key:
                logger.info("Primary key limit exceeded — switching to backup key for %s", video_id)
                fallback_client = Supadata(api_key=fallback_key)
                return _fetch_transcript(fallback_client, video_id, fallback_key=None)
            if _is_limit_exceeded(exc):
                # Quota is gone and there's no backup key: retrying is pointless.
                logger.error("Supadata quota exhausted and no backup key available — top up or replace SUPADATA_API_KEY")
                break
            continue
        if result and result.content:
            return result
        logger.warning("Empty transcript for %s (attempt %d)", video_id, attempt + 1)
    if last_exc:
        logger.warning("Transcript unavailable for %s after retries: %s", video_id, last_exc)
    return None


def get_transcript(video_id: str) -> Optional[str]:
    """Return clean plaintext transcript using Supadata (bypasses YouTube IP blocks)."""
    if not SUPADATA_API_KEY:
        logger.warning("SUPADATA_API_KEY not set — skipping transcript")
        return None

    client = Supadata(api_key=SUPADATA_API_KEY)
    result = _fetch_transcript(client, video_id, fallback_key=SUPADATA_API_KEY_2 or None)
    if not result or not result.content:
        return None

    if isinstance(result.content, str):
        cleaned = result.content.strip()
    else:
        lines: list[str] = []
        prev = ""
        for chunk in result.content:
            text = re.sub(r"\s+", " ", chunk.text).strip()
            if text and text != prev:
                lines.append(text)
                prev = text
        cleaned = " ".join(lines)

    logger.info("Transcript fetched for %s (%d chars)", video_id, len(cleaned))
    return cleaned if cleaned else None
