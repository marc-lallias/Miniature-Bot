"""YouTube helpers: parse IDs, oEmbed metadata, transcripts, thumbnails.

Transcripts use youtube-transcript-api (v1+ instance API: list/fetch).
Title/channel come from the public oEmbed endpoint (no API key).
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import requests

from paths import ATTACHMENTS_DIR, TRANSCRIPTS_DIR

USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
)
REQUEST_TIMEOUT = 20
OEMBED_URL = "https://www.youtube.com/oembed"
VIDEO_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")

# Language preference: French first, then English, then anything else.
LANG_PRIORITY = ("fr", "en")


class YouTubeIOError(Exception):
    """Non-fatal fetch problem; callers should record it and continue."""


@dataclass
class TranscriptResult:
    language_code: str
    language: str
    is_generated: bool
    snippets: list[dict[str, Any]]
    available: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class VideoMeta:
    video_id: str
    url: str
    title: str | None = None
    channel: str | None = None
    thumbnail_url: str | None = None
    thumbnail_local: str | None = None
    oembed_error: str | None = None


def parse_video_id(url_or_id: str) -> str | None:
    """Extract an 11-char YouTube video id, stripping tracking params such as ?is=."""
    raw = (url_or_id or "").strip()
    if not raw:
        return None
    if VIDEO_ID_RE.match(raw):
        return raw

    if "://" not in raw and raw.startswith("youtu"):
        raw = "https://" + raw
    if "://" not in raw:
        return None

    parsed = urlparse(raw)
    host = (parsed.netloc or "").lower().lstrip("www.")
    path = parsed.path or ""
    qs = parse_qs(parsed.query)

    if "v" in qs and qs["v"]:
        cand = qs["v"][0].strip()
        if VIDEO_ID_RE.match(cand):
            return cand

    # youtu.be/<id>, /shorts/<id>, /embed/<id>, /live/<id>
    parts = [p for p in path.split("/") if p]
    if host.endswith("youtu.be") and parts:
        cand = parts[0]
        if VIDEO_ID_RE.match(cand):
            return cand
    for key in ("shorts", "embed", "live", "v"):
        if key in parts:
            i = parts.index(key)
            if i + 1 < len(parts) and VIDEO_ID_RE.match(parts[i + 1]):
                return parts[i + 1]
    return None


def canonical_url(video_id: str) -> str:
    return f"https://www.youtube.com/watch?v={video_id}"


def _session() -> requests.Session:
    s = requests.Session()
    s.headers.update({"User-Agent": USER_AGENT, "Accept-Language": "fr-FR,fr;q=0.9,en;q=0.8"})
    return s


def fetch_oembed(video_id: str) -> VideoMeta:
    meta = VideoMeta(video_id=video_id, url=canonical_url(video_id))
    try:
        r = _session().get(
            OEMBED_URL,
            params={"url": meta.url, "format": "json"},
            timeout=REQUEST_TIMEOUT,
        )
        if r.status_code == 200:
            data = r.json()
            meta.title = data.get("title")
            meta.channel = data.get("author_name")
            return meta
        meta.oembed_error = f"oEmbed HTTP {r.status_code}"
        if r.status_code in (401, 403, 404):
            meta.oembed_error += " (vidéo introuvable, privée ou réservée aux membres)"
        return meta
    except requests.RequestException as exc:
        meta.oembed_error = f"oEmbed {type(exc).__name__}: {exc}"
        return meta


def _lang_rank(code: str) -> int:
    code = (code or "").lower()
    for i, prefix in enumerate(LANG_PRIORITY):
        if code == prefix or code.startswith(prefix + "-") or code.startswith(prefix + "_"):
            return i
    return len(LANG_PRIORITY)


def pick_transcript(transcript_list) -> Any:
    """Prefer fr, then en, then any; manual over auto-generated when tied."""
    available = list(transcript_list)
    if not available:
        return None
    available.sort(key=lambda t: (_lang_rank(t.language_code), 0 if not t.is_generated else 1))
    return available[0]


def fetch_transcript(video_id: str) -> tuple[TranscriptResult | None, str | None]:
    """Return (result, error_reason). Never raises for expected YouTube failures."""
    try:
        from youtube_transcript_api import YouTubeTranscriptApi
        from youtube_transcript_api._errors import YouTubeTranscriptApiException
    except ImportError as exc:
        return None, f"youtube-transcript-api manquant: {exc}"

    try:
        api = YouTubeTranscriptApi()
        listing = api.list(video_id)
        available = [
            {
                "language_code": t.language_code,
                "language": t.language,
                "is_generated": t.is_generated,
            }
            for t in listing
        ]
        chosen = pick_transcript(listing)
        if chosen is None:
            return None, "Aucun sous-titre disponible"
        fetched = chosen.fetch()
        snippets = fetched.to_raw_data()
        return (
            TranscriptResult(
                language_code=fetched.language_code,
                language=fetched.language,
                is_generated=fetched.is_generated,
                snippets=snippets,
                available=available,
            ),
            None,
        )
    except Exception as exc:  # noqa: BLE001 — must never crash the pipeline
        # Prefer the library's typed errors (IpBlocked, RequestBlocked, etc.)
        name = type(exc).__name__
        msg = str(exc).strip() or name
        # Keep the exception class plus the first meaningful lines (incl. "caused by").
        lines = [ln.strip() for ln in msg.splitlines() if ln.strip()]
        detail = " ".join(lines[:4]) if lines else name
        return None, f"{name}: {detail}"


def format_timestamp(seconds: float) -> str:
    sec = max(0, int(seconds))
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    if h:
        return f"{h:02d}:{m:02d}:{s:02d}"
    return f"{m:02d}:{s:02d}"


def snippets_to_text(video_id: str, title: str | None, channel: str | None, result: TranscriptResult) -> str:
    kind = "auto" if result.is_generated else "manuel"
    lines = [
        f"# video_id: {video_id}",
        f"# title: {title or ''}",
        f"# channel: {channel or ''}",
        f"# language: {result.language_code} ({kind})",
        "",
    ]
    for snip in result.snippets:
        lines.append(f"[{format_timestamp(snip.get('start') or 0)}] {snip.get('text', '').replace(chr(10), ' ')}")
    return "\n".join(lines) + "\n"


def save_transcript_files(
    video_id: str,
    title: str | None,
    channel: str | None,
    result: TranscriptResult | None,
    error: str | None = None,
) -> str:
    """Write Technical/transcripts/<id>.txt and .segments.json. Return the txt relative path."""
    TRANSCRIPTS_DIR.mkdir(parents=True, exist_ok=True)
    txt_path = TRANSCRIPTS_DIR / f"{video_id}.txt"
    seg_path = TRANSCRIPTS_DIR / f"{video_id}.segments.json"
    if result is None:
        header = [
            f"# video_id: {video_id}",
            f"# title: {title or ''}",
            f"# channel: {channel or ''}",
            f"# status: unavailable",
            f"# reason: {error or 'inconnu'}",
            "",
        ]
        txt_path.write_text("\n".join(header), encoding="utf-8")
        seg_path.write_text(
            json.dumps(
                {
                    "video_id": video_id,
                    "title": title,
                    "channel": channel,
                    "status": "unavailable",
                    "reason": error,
                    "snippets": [],
                },
                ensure_ascii=False,
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
    else:
        txt_path.write_text(snippets_to_text(video_id, title, channel, result), encoding="utf-8")
        seg_path.write_text(
            json.dumps(
                {
                    "video_id": video_id,
                    "title": title,
                    "channel": channel,
                    "language_code": result.language_code,
                    "language": result.language,
                    "is_generated": result.is_generated,
                    "available": result.available,
                    "snippets": result.snippets,
                },
                ensure_ascii=False,
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
    return f"Technical/transcripts/{video_id}.txt"


def load_segments(video_id: str) -> list[dict[str, Any]]:
    path = TRANSCRIPTS_DIR / f"{video_id}.segments.json"
    if not path.exists():
        return []
    data = json.loads(path.read_text(encoding="utf-8"))
    return data.get("snippets") or []


def resolve_and_download_thumbnail(video_id: str, download: bool = True) -> tuple[str, str | None]:
    """Pick maxresdefault if it is a real image, else hqdefault.

    Returns (remote_url, local_relative_path_or_None).
    """
    session = _session()
    chosen_url = None
    chosen_bytes = None
    for quality in ("maxresdefault", "sddefault", "hqdefault"):
        url = f"https://img.youtube.com/vi/{video_id}/{quality}.jpg"
        try:
            r = session.get(url, timeout=REQUEST_TIMEOUT)
        except requests.RequestException:
            continue
        if r.status_code != 200 or not r.content:
            continue
        # YouTube serves a tiny placeholder (~1–2 KiB, often 120x90) when maxres is missing.
        if len(r.content) < 3000:
            continue
        chosen_url = url
        chosen_bytes = r.content
        break
    if not chosen_url:
        chosen_url = f"https://img.youtube.com/vi/{video_id}/hqdefault.jpg"

    local_rel = None
    if download and chosen_bytes:
        ATTACHMENTS_DIR.mkdir(parents=True, exist_ok=True)
        dest = ATTACHMENTS_DIR / f"{video_id}.jpg"
        dest.write_bytes(chosen_bytes)
        local_rel = f"Videos/attachments/{video_id}.jpg"
    elif download and not chosen_bytes:
        # last-chance fetch of hqdefault even if small
        try:
            r = session.get(chosen_url, timeout=REQUEST_TIMEOUT)
            if r.status_code == 200 and r.content:
                ATTACHMENTS_DIR.mkdir(parents=True, exist_ok=True)
                dest = ATTACHMENTS_DIR / f"{video_id}.jpg"
                dest.write_bytes(r.content)
                local_rel = f"Videos/attachments/{video_id}.jpg"
        except requests.RequestException:
            pass
    return chosen_url, local_rel
