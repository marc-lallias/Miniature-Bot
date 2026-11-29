#!/usr/bin/env python3
"""Ingest one or more YouTube URLs into the Obsidian miniature-painting vault.

Usage (from the vault root, after creating the venv):

    Technical/venv/bin/python Technical/scripts/ingest_youtube.py URL [URL...]
    Technical/venv/bin/python Technical/scripts/ingest_youtube.py --render-only
    Technical/venv/bin/python Technical/scripts/ingest_youtube.py --reextract VIDEO_ID

The pipeline is: fetch metadata + transcript → write Technical/data/<id>.json
(and the raw transcript) → render Markdown notes + indexes from every JSON file.

If a JSON already has manual_edits: true, a later ingest will refresh metadata
(title, thumbnail, transcript file if newly available) but will not overwrite
paints/steps/comments/pieces/techniques unless --force-extract is passed.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from pathlib import Path

# Allow running as a script from any cwd.
sys.path.insert(0, str(Path(__file__).resolve().parent))

from extract import extract_from_snippets, load_brands, load_paint_db, load_techniques  # noqa: E402
from paths import DATA_DIR, VAULT_ROOT, ensure_dirs  # noqa: E402
from render import rebuild_all  # noqa: E402
from youtube_io import (  # noqa: E402
    fetch_oembed,
    fetch_transcript,
    load_segments,
    parse_video_id,
    resolve_and_download_thumbnail,
    save_transcript_files,
)


def json_path(video_id: str) -> Path:
    return DATA_DIR / f"{video_id}.json"


def load_existing(video_id: str) -> dict | None:
    path = json_path(video_id)
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def save_json(doc: dict) -> Path:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    path = json_path(doc["video_id"])
    # Don't persist helper keys
    clean = {k: v for k, v in doc.items() if not k.startswith("_")}
    path.write_text(json.dumps(clean, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


def empty_extraction() -> dict:
    return {
        "paints": [],
        "steps": [],
        "painter_comments": [],
        "techniques": [],
        "tags": [],
        "pieces": [],
    }


def merge_metadata(existing: dict | None, incoming: dict, force_extract: bool) -> dict:
    if not existing:
        return incoming
    doc = dict(existing)
    # Always refresh identity / media fields.
    for key in (
        "title",
        "channel",
        "url",
        "thumbnail_url",
        "thumbnail_local",
        "transcript_file",
        "language",
        "is_generated",
        "status",
        "status_reason",
        "transcript_status",
        "short_title",
        "summary",
    ):
        if incoming.get(key) not in (None, "", []):
            doc[key] = incoming[key]
        elif key in incoming and incoming[key] is not None:
            doc[key] = incoming[key]
    if incoming.get("status") == "inaccessible":
        doc["status"] = incoming["status"]
        doc["status_reason"] = incoming.get("status_reason")
        doc["transcript_status"] = incoming.get("transcript_status") or "missing"
    if existing.get("manual_edits") and not force_extract:
        # Keep hand-edited extraction fields, but fill title if it was missing.
        if not doc.get("title") and incoming.get("title"):
            doc["title"] = incoming["title"]
        return doc
    for key in ("paints", "steps", "painter_comments", "techniques", "tags", "pieces"):
        doc[key] = incoming.get(key, doc.get(key))
    if incoming.get("extraction_source"):
        doc["extraction_source"] = incoming["extraction_source"]
    return doc


def ingest_one(
    token: str,
    *,
    download_thumbs: bool,
    force_extract: bool,
    db,
    brands,
    techniques,
) -> dict:
    video_id = parse_video_id(token)
    if not video_id:
        # Still produce a stub so the run never "crashes" on a bad token.
        slug = "".join(ch if ch.isalnum() or ch in "-_" else "-" for ch in token)[:40] or "invalid"
        doc = {
            "video_id": slug[:11] if len(slug) >= 11 else slug.ljust(11, "x"),
            "title": token,
            "channel": None,
            "url": token,
            "date_added": str(date.today()),
            "status": "inaccessible",
            "transcript_status": "missing",
            "status_reason": f"Identifiant YouTube invalide: {token!r}",
            "thumbnail_url": None,
            "thumbnail_local": None,
            "transcript_file": None,
            "extraction_source": "none",
            "manual_edits": False,
            **empty_extraction(),
        }
        # Use a stable non-11-char name? Keep a readable file.
        # Store under a sanitized id file: invalid tokens get their own json.
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        path = DATA_DIR / f"{doc['video_id']}.json"
        # If the padded id could collide, prefix.
        doc["video_id"] = doc["video_id"]
        save_json(doc)
        print(f"✗ {token} — identifiant invalide (fiche minimale écrite)")
        return doc

    existing = load_existing(video_id)
    meta = fetch_oembed(video_id)
    title = meta.title or (existing or {}).get("title") or video_id
    channel = meta.channel or (existing or {}).get("channel")
    thumb_url, thumb_local = resolve_and_download_thumbnail(video_id, download=download_thumbs)

    transcript, tr_error = fetch_transcript(video_id)
    transcript_file = save_transcript_files(video_id, title, channel, transcript, error=tr_error)

    if transcript is not None:
        transcript_status = "ok"
        status = "ok"
        status_reason = None
        extracted = extract_from_snippets(
            transcript.snippets, channel=channel, db=db, brands=brands, techniques=techniques
        )
        extraction_source = "heuristic"
        language = transcript.language_code
        is_generated = transcript.is_generated
    else:
        transcript_status = "blocked" if tr_error and any(
            k in tr_error for k in ("IpBlocked", "RequestBlocked", "PoTokenRequired")
        ) else "missing"
        # The video itself may still be public (oEmbed succeeded).
        if meta.oembed_error and not meta.title:
            status = "inaccessible"
            status_reason = " ; ".join(filter(None, [meta.oembed_error, tr_error]))
        elif tr_error:
            # Public video, but no captions (disabled, private captions, or IP block).
            status = "inaccessible"
            status_reason = tr_error
        else:
            status = "inaccessible"
            status_reason = "Pas de sous-titres"
        extracted = empty_extraction()
        extraction_source = "none"
        language = None
        is_generated = None

    incoming = {
        "video_id": video_id,
        "title": title,
        "channel": channel,
        "url": meta.url,
        "date_added": (existing or {}).get("date_added") or str(date.today()),
        "status": status,
        "transcript_status": transcript_status,
        "status_reason": status_reason,
        "language": language,
        "is_generated": is_generated,
        "thumbnail_url": thumb_url,
        "thumbnail_local": thumb_local or (existing or {}).get("thumbnail_local"),
        "transcript_file": transcript_file,
        "extraction_source": extraction_source,
        "manual_edits": (existing or {}).get("manual_edits", False),
        "short_title": (existing or {}).get("short_title") or None,
        "summary": (existing or {}).get("summary") or None,
        **extracted,
    }
    doc = merge_metadata(existing, incoming, force_extract=force_extract)
    if existing and existing.get("manual_edits") and not force_extract:
        print(f"• {video_id} — JSON manuel conservé (métadonnées mises à jour)")
    elif transcript is not None:
        print(
            f"✓ {video_id} — « {title} » [{channel}] "
            f"sous-titres {language} ({'auto' if is_generated else 'manuel'}), "
            f"{len(doc.get('paints') or [])} peinture(s), "
            f"{len(doc.get('techniques') or [])} technique(s)"
        )
    else:
        print(f"✗ {video_id} — {title}: {status_reason}")
    save_json(doc)
    return doc


def reextract_from_saved(video_id: str, force: bool, db, brands, techniques) -> dict | None:
    existing = load_existing(video_id)
    if not existing:
        print(f"✗ pas de JSON pour {video_id}")
        return None
    if existing.get("manual_edits") and not force:
        print(f"• {video_id} — manual_edits=true, passer --force-extract pour écraser")
        return existing
    snippets = load_segments(video_id)
    if not snippets:
        print(f"✗ {video_id} — pas de transcription sauvegardée")
        return existing
    extracted = extract_from_snippets(
        snippets, channel=existing.get("channel"), db=db, brands=brands, techniques=techniques
    )
    existing.update(extracted)
    existing["extraction_source"] = "heuristic"
    existing["transcript_status"] = "ok"
    existing["status"] = "ok"
    existing["status_reason"] = None
    save_json(existing)
    print(f"✓ {video_id} — ré-extraction heuristique ({len(extracted['paints'])} peintures)")
    return existing


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="Ingère des vidéos YouTube dans le coffre Obsidian de peinture de figurines."
    )
    p.add_argument("urls", nargs="*", help="URL YouTube ou identifiant vidéo")
    p.add_argument("--render-only", action="store_true", help="Régénère uniquement les notes et index depuis les JSON")
    p.add_argument("--reextract", metavar="VIDEO_ID", help="Relance l'extracteur heuristique depuis la transcription déjà sauvée")
    p.add_argument("--force-extract", action="store_true", help="Écrase les champs d'un JSON même s'il a manual_edits")
    p.add_argument("--no-download-thumbs", action="store_true", help="N'enregistre pas la miniature dans Videos/attachments/")
    p.add_argument("--reindex", action="store_true", help="Alias de --render-only")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    ensure_dirs()
    print(f"Coffre : {VAULT_ROOT}")

    if args.render_only or args.reindex:
        n = rebuild_all()
        print(f"Notes et index régénérés ({n} JSON).")
        return 0

    db = load_paint_db()
    brands = load_brands()
    techniques = load_techniques()

    if args.reextract:
        reextract_from_saved(args.reextract, force=args.force_extract, db=db, brands=brands, techniques=techniques)
        n = rebuild_all()
        print(f"Notes et index régénérés ({n} JSON).")
        return 0

    if not args.urls:
        build_parser().print_help()
        print("\nAstuce : --render-only pour reconstruire les fiches après une édition manuelle du JSON.")
        return 2

    for token in args.urls:
        try:
            ingest_one(
                token,
                download_thumbs=not args.no_download_thumbs,
                force_extract=args.force_extract,
                db=db,
                brands=brands,
                techniques=techniques,
            )
        except Exception as exc:  # noqa: BLE001
            print(f"✗ erreur inattendue sur {token!r}: {type(exc).__name__}: {exc}")

    n = rebuild_all()
    print(f"Notes et index régénérés ({n} JSON).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
