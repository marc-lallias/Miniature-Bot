"""Render Obsidian Markdown notes from Technical/data/*.json (idempotent)."""

from __future__ import annotations

import json
import re
from collections import defaultdict
from datetime import date
from pathlib import Path
from typing import Any

from extract import load_techniques
from paths import (
    DATA_DIR,
    PAINTS_DIR,
    PAINTS_HEX_DIR,
    PAINTS_TYPE_DIR,
    TECHNIQUES_DIR,
    VIDEOS_DIR,
    ensure_dirs,
)

GENERATED_START = "<!-- BEGIN GENERATED -->"
GENERATED_END = "<!-- END GENERATED -->"

TYPE_TITLES = {
    "Acrylique": "Acrylique",
    "Email": "Émail / Enamel",
    "Huile": "Huile",
    "Encre": "Encre / Ink",
    "Contrast": "Contrast / Speedpaint",
    "Wash": "Wash / Lavis",
    "Metallique": "Métallique",
    "Dry": "Dry (brossage à sec)",
    "Primer": "Primer / Sous-couche",
    "Medium": "Medium / Diluant",
    "Vernis": "Vernis",
    "Technical": "Technical",
}

TYPE_SLUGS = {k: k for k in TYPE_TITLES}


def load_all_json() -> list[dict[str, Any]]:
    docs = []
    if not DATA_DIR.exists():
        return docs
    for path in sorted(DATA_DIR.glob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            print(f"⚠ JSON invalide ignoré: {path.name}: {exc}")
            continue
        data["_json_path"] = str(path)
        docs.append(data)
    return docs


def yaml_scalar(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return str(value)
    text = str(value)
    if text == "":
        return '""'
    if re.search(r'[:#\[\]\{\},\n&*?!<>=\'"%@`|-]', text) or text.strip() != text:
        return json.dumps(text, ensure_ascii=False)
    return text


def frontmatter(fields: dict[str, Any]) -> str:
    lines = ["---"]
    for key, value in fields.items():
        if isinstance(value, list):
            if not value:
                lines.append(f"{key}: []")
            else:
                lines.append(f"{key}:")
                for item in value:
                    lines.append(f"  - {yaml_scalar(item)}")
        else:
            lines.append(f"{key}: {yaml_scalar(value)}")
    lines.append("---")
    return "\n".join(lines)


def normalize_hex(value: str | None) -> str | None:
    if not value:
        return None
    h = str(value).strip().upper().lstrip("#")
    if re.fullmatch(r"[0-9A-F]{6}", h):
        return h
    if re.fullmatch(r"[0-9A-F]{3}", h):
        return "".join(ch * 2 for ch in h)
    return None


def swatch(hexv: str | None) -> str:
    h = normalize_hex(hexv)
    if not h:
        return "—"
    return (
        f'<span style="display:inline-block;width:1em;height:1em;'
        f"background:#{h};border:1px solid #555;vertical-align:middle;"
        f'border-radius:2px;margin-right:.3em;" title="#{h}"></span>'
        f"`#{h}`"
    )


def hex_link(hexv: str | None) -> str:
    h = normalize_hex(hexv)
    if not h:
        return "—"
    return f"[[Paints/By-Hex/{h}|#{h}]]"


def type_link(typ: str | None) -> str:
    if not typ:
        return "—"
    slug = TYPE_SLUGS.get(typ, typ)
    title = TYPE_TITLES.get(typ, typ)
    return f"[[Paints/By-Type/{slug}|{title}]]"


def technique_link(tech: Any) -> str:
    if isinstance(tech, dict):
        slug = tech.get("slug") or slugify(tech.get("name") or "")
        label = tech.get("name_fr") or tech.get("name") or slug
    else:
        slug = slugify(str(tech))
        label = str(tech)
    return f"[[Techniques/{slug}|{label}]]"


def slugify(text: str) -> str:
    text = (text or "").strip().lower()
    text = text.replace(" ", "-")
    text = re.sub(r"[^a-z0-9àâäéèêëïîôùûüç_-]+", "", text)
    text = re.sub(r"-{2,}", "-", text).strip("-")
    return text or "untitled"


def video_note_path(doc: dict[str, Any]) -> Path:
    vid = doc["video_id"]
    return VIDEOS_DIR / f"{vid}.md"


def video_wikilink(doc: dict[str, Any]) -> str:
    title = doc.get("title") or doc["video_id"]
    return f"[[Videos/{doc['video_id']}|{title}]]"


def paint_table(paints: list[dict[str, Any]]) -> str:
    if not paints:
        return "_Aucune peinture identifiée._\n"
    lines = [
        "| Swatch | Marque | Nom | Type | Hex | Fiche |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for p in paints:
        name = p.get("name") or "—"
        brand = p.get("brand") or "—"
        typ = type_link(p.get("type"))
        lines.append(
            f"| {swatch(p.get('hex'))} | {brand} | {name} | {typ} | {hex_link(p.get('hex'))} | {hex_link(p.get('hex'))} |"
        )
    return "\n".join(lines) + "\n"


def _paint_label(paints) -> str:
    if not paints:
        return ""
    if paints and isinstance(paints[0], dict):
        return ", ".join(
            " ".join(filter(None, [p.get("brand"), p.get("name"), f"({p['mix']})" if p.get("mix") else ""]))
            for p in paints
        )
    return ", ".join(str(p) for p in paints)


def detailed_steps_table(steps: list[dict[str, Any]]) -> str:
    """Render steps. Rich steps become readable subsections (not a wide 8-col table)."""
    if not steps:
        return "_Pas d'étapes détaillées._\n"
    rich = any(
        s.get("title") or s.get("dilution") or s.get("tools") or s.get("duration") or s.get("tips") or s.get("paints")
        for s in steps
    )
    if not rich:
        lines = ["| # | Temps | Étape |", "| --- | --- | --- |"]
        for s in steps:
            lines.append(
                f"| {s.get('order', '')} | {s.get('timestamp') or '—'} | {s.get('text') or s.get('title') or ''} |"
            )
        return "\n".join(lines) + "\n"

    blocks: list[str] = []
    for s in steps:
        ts = s.get("timestamp") or ""
        if s.get("timestamp_end"):
            ts = f"{ts}–{s['timestamp_end']}" if ts else s["timestamp_end"]
        title = s.get("title") or f"Étape {s.get('order', '')}"
        head = f"**{s.get('order', '')}. {title}**"
        if ts:
            head += f" — _{ts}_"
        lines = [head, ""]
        if s.get("text"):
            lines += [s["text"].rstrip(), ""]
        paints = _paint_label(s.get("paints") or [])
        tools = s.get("tools") or []
        tools_txt = ", ".join(tools) if isinstance(tools, list) else str(tools)
        meta = []
        if paints:
            meta.append(f"- **Peintures :** {paints}")
        if s.get("dilution"):
            meta.append(f"- **Dilution / médium :** {s['dilution']}")
        if tools_txt:
            meta.append(f"- **Outils :** {tools_txt}")
        if s.get("duration"):
            meta.append(f"- **Durée / attente :** {s['duration']}")
        if meta:
            lines += meta + [""]
        tips = s.get("tips") or []
        if tips:
            lines.append("- **Astuces / précautions :**")
            for tip in tips:
                lines.append(f"  - {tip}")
            lines.append("")
        blocks.append("\n".join(lines).rstrip())
    return "\n\n".join(blocks) + "\n"


def render_video_note(doc: dict[str, Any]) -> str:
    vid = doc["video_id"]
    title = doc.get("title") or vid
    status = doc.get("status") or "ok"
    tags = doc.get("tags") or []
    fm = frontmatter({
        "title": title,
        "channel": doc.get("channel"),
        "url": doc.get("url") or f"https://www.youtube.com/watch?v={vid}",
        "video_id": vid,
        "date_added": doc.get("date_added") or str(date.today()),
        "status": status,
        "transcript_status": doc.get("transcript_status") or ("ok" if status == "ok" else "missing"),
        "status_reason": doc.get("status_reason"),
        "tags": tags,
    })

    thumb_remote = doc.get("thumbnail_url") or f"https://img.youtube.com/vi/{vid}/hqdefault.jpg"
    parts = [
        fm,
        "",
        f"# {title}",
        "",
        f"![{title}]({thumb_remote})",
        "",
    ]
    if doc.get("thumbnail_local"):
        # relative from Videos/ to Videos/attachments/
        local_name = Path(doc["thumbnail_local"]).name
        parts += [f"Copie locale hors-ligne : [[attachments/{local_name}]]", ""]

    channel = doc.get("channel") or "—"
    parts += [
        f"- **Chaîne :** {channel}",
        f"- **Lien :** [{doc.get('url') or f'https://www.youtube.com/watch?v={vid}'}]({doc.get('url') or f'https://www.youtube.com/watch?v={vid}'})",
        f"- **Statut :** `{status}`",
    ]
    if doc.get("status_reason"):
        parts.append(f"- **Détail :** {doc['status_reason']}")
    if doc.get("language"):
        if doc.get("is_generated") is True:
            kind = "auto-générés"
        elif doc.get("is_generated") is False:
            kind = "manuels"
        else:
            kind = "fournis par l'utilisateur"
        parts.append(f"- **Sous-titres :** {doc['language']} ({kind})")
    if doc.get("transcript_file"):
        parts.append(f"- **Transcription :** `{doc['transcript_file']}`")
    if doc.get("extraction_source"):
        parts.append(f"- **Source de l'extraction :** `{doc['extraction_source']}`")
    parts.append("")

    if status != "ok" and not doc.get("paints") and not doc.get("pieces") and not doc.get("overview"):
        parts += [
            "> Cette fiche est minimale : la vidéo est inaccessible, privée, réservée aux membres, "
            "sans sous-titres, ou les sous-titres n'ont pas pu être téléchargés.",
            "",
        ]
        if doc.get("chapters"):
            parts += ["## Chapitres (description YouTube)", ""]
            for ch in doc["chapters"]:
                parts.append(f"- **{ch.get('time', '')}** — {ch.get('title', '')}")
            parts.append("")
        return "\n".join(parts).rstrip() + "\n"

    if doc.get("overview"):
        parts += ["## Vue d'ensemble", "", doc["overview"].rstrip(), ""]

    if doc.get("chapters"):
        parts += ["## Chapitres", ""]
        for ch in doc["chapters"]:
            parts.append(f"- **{ch.get('time', '')}** — {ch.get('title', '')}")
        parts.append("")

    techniques = doc.get("techniques") or []
    if techniques:
        parts += ["## Techniques", ""]
        parts.append(", ".join(technique_link(t) for t in techniques))
        parts.append("")

    pieces = doc.get("pieces") or []
    paints = doc.get("paints") or []
    if pieces:
        if doc.get("steps"):
            parts += ["## Étapes communes", "", detailed_steps_table(doc["steps"])]
        parts += ["## Peintures (toutes les pièces)", "", paint_table(paints)]
        for piece in pieces:
            name = piece.get("name") or piece.get("id") or "Pièce"
            parts += [f"## {name}", ""]
            if piece.get("description"):
                parts += [piece["description"].rstrip(), ""]
            if piece.get("paints"):
                parts += ["### Peintures utilisées", "", paint_table(piece["paints"])]
            if piece.get("tools"):
                parts += ["### Outils", "", "- " + "\n- ".join(piece["tools"]), ""]
            parts += ["### Plan étape par étape", "", detailed_steps_table(piece.get("steps") or [])]
    else:
        parts += ["## Peintures", "", paint_table(paints)]
        steps = doc.get("steps") or []
        if steps:
            parts += ["## Étapes", "", detailed_steps_table(steps)]

    comments = doc.get("painter_comments") or []
    if comments:
        parts += ["## Commentaires du peintre", ""]
        for c in comments:
            ts = f"**{c['timestamp']}** — " if c.get("timestamp") else ""
            who = f" _(pièce : {c['piece']})_" if c.get("piece") else ""
            parts.append(f"- {ts}{c.get('text', '')}{who}")
        parts.append("")

    if doc.get("tools"):
        parts += ["## Outils communs", ""]
        parts += ["- " + "\n- ".join(doc["tools"]), ""]

    if tags:
        parts += ["## Tags", "", " ".join(f"#{t}" for t in tags), ""]

    if doc.get("notes"):
        parts += ["## Notes", "", doc["notes"].rstrip(), ""]

    return "\n".join(parts).rstrip() + "\n"


def write_video_notes(docs: list[dict[str, Any]]) -> None:
    VIDEOS_DIR.mkdir(parents=True, exist_ok=True)
    wanted = set()
    for doc in docs:
        path = video_note_path(doc)
        path.write_text(render_video_note(doc), encoding="utf-8")
        wanted.add(path)
    # Idempotent cleanup: remove leftover generated video notes whose JSON disappeared.
    # We only delete files that look like 11-char id notes.
    for path in VIDEOS_DIR.glob("*.md"):
        if path.name == "Index.md":
            continue
        if re.fullmatch(r"[A-Za-z0-9_-]{11}\.md", path.name) and path not in wanted:
            path.unlink()


def render_videos_index(docs: list[dict[str, Any]]) -> str:
    lines = [
        frontmatter({"title": "Index des vidéos", "tags": ["index", "videos"]}),
        "",
        "# Index des vidéos",
        "",
        "Fiche régénérée automatiquement à partir de `Technical/data/*.json`.",
        "",
        "| Vidéo | Chaîne | Statut | Peintures | Techniques |",
        "| --- | --- | --- | --- | --- |",
    ]
    for doc in sorted(docs, key=lambda d: (d.get("date_added") or "", d.get("title") or ""), reverse=True):
        paints = ", ".join(
            f"{p.get('brand') or ''} {p.get('name') or ''}".strip()
            for p in (doc.get("paints") or [])[:8]
        ) or "—"
        techs = ", ".join(
            (t.get("name_fr") or t.get("name") or t.get("slug") if isinstance(t, dict) else str(t))
            for t in (doc.get("techniques") or [])
        ) or "—"
        lines.append(
            f"| {video_wikilink(doc)} | {doc.get('channel') or '—'} | `{doc.get('status') or '?'}` | {paints} | {techs} |"
        )
    lines.append("")
    return "\n".join(lines)


def collect_paint_usage(docs: list[dict[str, Any]]) -> tuple[dict, dict]:
    """hex -> list of usage dicts; type -> list of usage dicts."""
    by_hex: dict[str, list[dict[str, Any]]] = defaultdict(list)
    by_type: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for doc in docs:
        paints = list(doc.get("paints") or [])
        for piece in doc.get("pieces") or []:
            paints.extend(piece.get("paints") or [])
        # dedup per video
        seen = set()
        for p in paints:
            key = (normalize_key(p.get("brand")), normalize_key(p.get("name")), normalize_hex(p.get("hex")))
            if key in seen:
                continue
            seen.add(key)
            usage = {
                "brand": p.get("brand"),
                "name": p.get("name"),
                "type": p.get("type") or "Acrylique",
                "hex": normalize_hex(p.get("hex")),
                "code": p.get("code"),
                "video": doc,
            }
            if usage["hex"]:
                by_hex[usage["hex"]].append(usage)
            by_type[usage["type"]].append(usage)
    return by_hex, by_type


def normalize_key(value: str | None) -> str:
    return re.sub(r"\s+", " ", (value or "").strip().lower())


def render_hex_note(hexv: str, usages: list[dict[str, Any]]) -> str:
    paints: dict[tuple[str, str], dict] = {}
    for u in usages:
        key = (u.get("brand") or "?", u.get("name") or "?")
        paints.setdefault(key, {**u, "videos": []})
        link = video_wikilink(u["video"])
        if link not in paints[key]["videos"]:
            paints[key]["videos"].append(link)
    lines = [
        frontmatter({"title": f"#{hexv}", "hex": hexv, "generated": True, "tags": ["paint", "hex"]}),
        "",
        f"# #{hexv}",
        "",
        f'<div style="width:100%;height:80px;background:#{hexv};border-radius:8px;border:1px solid #333;"></div>',
        "",
        "Valeur **approximative** (référence communautaire, pas une mesure officielle).",
        "",
        "## Peintures de cette teinte",
        "",
        "| Marque | Nom | Type | Vidéos |",
        "| --- | --- | --- | --- |",
    ]
    for (_b, _n), p in sorted(paints.items()):
        lines.append(
            f"| {p.get('brand') or '—'} | {p.get('name') or '—'} | {type_link(p.get('type'))} | {', '.join(p['videos'])} |"
        )
    lines.append("")
    return "\n".join(lines)


def render_type_note(typ: str, usages: list[dict[str, Any]]) -> str:
    title = TYPE_TITLES.get(typ, typ)
    paints: dict[tuple[str, str], dict] = {}
    for u in usages:
        key = (u.get("brand") or "?", u.get("name") or "?")
        paints.setdefault(key, {**u, "videos": []})
        link = video_wikilink(u["video"])
        if link not in paints[key]["videos"]:
            paints[key]["videos"].append(link)
    lines = [
        frontmatter({"title": title, "type": typ, "generated": True, "tags": ["paint", "type"]}),
        "",
        f"# {title}",
        "",
        "Index régénéré automatiquement à partir des JSON des vidéos.",
        "",
        "| Swatch | Marque | Nom | Hex | Vidéos |",
        "| --- | --- | --- | --- | --- |",
    ]
    for (_b, _n), p in sorted(paints.items()):
        lines.append(
            f"| {swatch(p.get('hex'))} | {p.get('brand') or '—'} | {p.get('name') or '—'} | {hex_link(p.get('hex'))} | {', '.join(p['videos'])} |"
        )
    lines.append("")
    return "\n".join(lines)


def render_paints_index(by_hex: dict, by_type: dict) -> str:
    lines = [
        frontmatter({"title": "Index des peintures", "tags": ["index", "paints"]}),
        "",
        "# Index des peintures",
        "",
        "Régénéré automatiquement depuis `Technical/data/*.json`.",
        "",
        "## Par type",
        "",
    ]
    for typ in sorted(by_type, key=lambda t: TYPE_TITLES.get(t, t)):
        lines.append(f"- {type_link(typ)} — {len(by_type[typ])} mention(s)")
    lines += ["", "## Par hex", ""]
    for hexv in sorted(by_hex):
        n = len({(u.get("brand"), u.get("name")) for u in by_hex[hexv]})
        lines.append(f"- {hex_link(hexv)} {swatch(hexv)} — {n} peinture(s)")
    lines.append("")
    return "\n".join(lines)


def write_paint_indexes(docs: list[dict[str, Any]]) -> None:
    PAINTS_HEX_DIR.mkdir(parents=True, exist_ok=True)
    PAINTS_TYPE_DIR.mkdir(parents=True, exist_ok=True)
    by_hex, by_type = collect_paint_usage(docs)

    wanted_hex = set()
    for hexv, usages in by_hex.items():
        path = PAINTS_HEX_DIR / f"{hexv}.md"
        path.write_text(render_hex_note(hexv, usages), encoding="utf-8")
        wanted_hex.add(path)
    for path in PAINTS_HEX_DIR.glob("*.md"):
        if path not in wanted_hex:
            path.unlink()

    wanted_type = set()
    for typ, usages in by_type.items():
        path = PAINTS_TYPE_DIR / f"{typ}.md"
        path.write_text(render_type_note(typ, usages), encoding="utf-8")
        wanted_type.add(path)
    for path in PAINTS_TYPE_DIR.glob("*.md"):
        if path not in wanted_type:
            path.unlink()

    (PAINTS_DIR / "Index.md").write_text(render_paints_index(by_hex, by_type), encoding="utf-8")


def upsert_generated_section(path: Path, header: str, generated_body: str, stub: str | None = None) -> None:
    """Preserve any user text outside the GENERATED markers."""
    block = f"{GENERATED_START}\n{generated_body.rstrip()}\n{GENERATED_END}\n"
    if path.exists():
        current = path.read_text(encoding="utf-8")
        if GENERATED_START in current and GENERATED_END in current:
            new = re.sub(
                re.escape(GENERATED_START) + r".*?" + re.escape(GENERATED_END),
                block.rstrip(),
                current,
                count=1,
                flags=re.S,
            )
            path.write_text(new if new.endswith("\n") else new + "\n", encoding="utf-8")
            return
        # File exists but has no markers: append the generated block.
        path.write_text(current.rstrip() + "\n\n" + block, encoding="utf-8")
        return
    body = (stub or header).rstrip() + "\n\n" + block
    path.write_text(body if body.endswith("\n") else body + "\n", encoding="utf-8")


def write_technique_notes(docs: list[dict[str, Any]]) -> None:
    TECHNIQUES_DIR.mkdir(parents=True, exist_ok=True)
    catalog = {t["slug"]: t for t in load_techniques()}
    usage: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for doc in docs:
        for t in doc.get("techniques") or []:
            if isinstance(t, dict):
                slug = t.get("slug") or slugify(t.get("name") or "")
            else:
                slug = slugify(str(t))
            if slug:
                usage[slug].append(doc)
                if slug not in catalog:
                    catalog[slug] = {"slug": slug, "name": str(t), "name_fr": str(t), "description": ""}

    # Always seed catalog techniques, even if unused yet.
    for slug, meta in catalog.items():
        title = meta.get("name_fr") or meta.get("name") or slug
        aliases = meta.get("aliases") or []
        stub = "\n".join([
            frontmatter({
                "title": title,
                "slug": slug,
                "aliases": aliases,
                "tags": ["technique"],
            }),
            "",
            f"# {title}",
            "",
            (meta.get("description") or "").strip() or "_Pas encore de description._",
            "",
        ])
        videos = usage.get(slug) or []
        gen_lines = ["## Vidéos qui utilisent cette technique", ""]
        if videos:
            # unique preserve order
            seen = set()
            for doc in videos:
                if doc["video_id"] in seen:
                    continue
                seen.add(doc["video_id"])
                gen_lines.append(f"- {video_wikilink(doc)}")
        else:
            gen_lines.append("_Aucune vidéo indexée pour le moment._")
        gen_lines.append("")
        upsert_generated_section(TECHNIQUES_DIR / f"{slug}.md", f"# {title}", "\n".join(gen_lines), stub=stub)


def rebuild_all() -> int:
    ensure_dirs()
    docs = load_all_json()
    write_video_notes(docs)
    (VIDEOS_DIR / "Index.md").write_text(render_videos_index(docs), encoding="utf-8")
    write_paint_indexes(docs)
    write_technique_notes(docs)
    return len(docs)
