"""Render Obsidian Markdown notes from Technical/data/*.json (idempotent)."""

from __future__ import annotations

import html
import json
import os
import re
from collections import defaultdict
from datetime import date
from pathlib import Path
from typing import Any
from urllib.parse import quote

from extract import load_techniques
from paths import (
    ATTACHMENTS_DIR,
    CHANNELS_DIR,
    DATA_DIR,
    PAINTS_DIR,
    PAINTS_HEX_DIR,
    PAINTS_TYPE_DIR,
    TECHNIQUES_DIR,
    VAULT_ROOT,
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


# Characters that break Obsidian/Git filenames or wikilinks.
_UNSAFE_FILENAME = re.compile(r'[\\/:*?"<>|#\[\]]+')


def clean_youtube_title(title: str) -> str:
    title = re.sub(r"\s+", " ", (title or "").replace("\u00a0", " ")).strip()
    # Wikilink aliases cannot contain pipes.
    return title.replace("|", "—")


def display_title(doc: dict[str, Any]) -> str:
    """French condensed title, or a cleaned YouTube title fallback."""
    short = (doc.get("short_title") or "").strip()
    if short:
        return short.replace("|", "—")
    return clean_youtube_title(doc.get("title") or doc.get("video_id") or "Sans titre")


def safe_filename_stem(name: str, video_id: str, max_len: int = 120) -> str:
    stem = _UNSAFE_FILENAME.sub(" - ", name or "")
    stem = re.sub(r"\s+", " ", stem).strip(" .")
    if not stem:
        stem = video_id
    if len(stem) > max_len:
        stem = stem[:max_len].rstrip(" .")
    return stem


def video_note_stem(doc: dict[str, Any], used: set[str] | None = None) -> str:
    vid = doc["video_id"]
    stem = safe_filename_stem(display_title(doc), vid)
    used = used if used is not None else set()
    if stem.lower() in {u.lower() for u in used}:
        stem = safe_filename_stem(f"{display_title(doc)} ({vid})", vid)
    used.add(stem)
    return stem


def assign_note_stems(docs: list[dict[str, Any]]) -> dict[str, str]:
    """video_id -> unique filename stem (no .md), stable for a given render."""
    used: set[str] = set()
    out: dict[str, str] = {}
    for doc in docs:
        out[doc["video_id"]] = video_note_stem(doc, used)
    return out


# Filled at the start of each rebuild so wikilinks stay consistent.
_NOTE_STEMS: dict[str, str] = {}


def video_note_path(doc: dict[str, Any]) -> Path:
    stem = _NOTE_STEMS.get(doc["video_id"]) or video_note_stem(doc)
    return VIDEOS_DIR / f"{stem}.md"


def video_wikilink(doc: dict[str, Any], label: str | None = None) -> str:
    stem = _NOTE_STEMS.get(doc["video_id"]) or video_note_stem(doc)
    text = (label or display_title(doc)).replace("|", "—")
    if text == stem:
        return f"[[Videos/{stem}]]"
    return f"[[Videos/{stem}|{text}]]"


def channel_stem(name: str) -> str:
    return safe_filename_stem(name, "chaine")


def channel_wikilink(name: str) -> str:
    stem = channel_stem(name)
    if stem == name:
        return f"[[Channels/{stem}]]"
    return f"[[Channels/{stem}|{name}]]"


# Paint context (owned list, catalogue) filled at the start of each rebuild.
_CTX = None


def owned_mark(brand: str | None, name: str | None) -> str:
    if _CTX is None:
        return ""
    return _CTX.owned_link(brand, name)


def wishlist_mark(brand: str | None, name: str | None) -> str:
    if _CTX is None:
        return ""
    return _CTX.wishlist_link(brand, name)


# --------------------------------------------------------------------------- application & hex inline
#
# Règle de rédaction (Marc) : toujours préciser Aérographe / Pinceau pour chaque étape
# (champ `tool` dans le JSON) et montrer le hex de chaque peinture citée, même dans le texte.
# Le rendu ajoute automatiquement pastille + hex derrière tout nom de peinture connu.

_NOT_PAINTING_TOOLS = ("sans objet", "n/a", "aucun", "—")

# Noms trop génériques pour être détectés automatiquement depuis paints_db
# (ils restent détectés quand la peinture figure dans la liste de la vidéo).
_GENERIC_NAMES = {
    "black", "white", "grey", "gray", "red", "blue", "green", "yellow", "brown", "steel",
    "silver", "gold", "bronze", "copper", "brass", "chrome", "primer", "bone", "flesh",
}

_PROTECTED_RE = (
    r"\[\[.*?\]\]"                 # wikilinks
    r"|!\[\[.*?\]\]"               # embeds
    r"|\[[^\]\n]*\]\([^)\n]*\)"    # liens Markdown
    r"|<[^>\n]+>"                  # balises HTML (swatchs déjà posés…)
    r"|`[^`\n]*`"                  # code inline (hex déjà affichés…)
)

_DOC_CTX: dict[str, Any] = {"vocab": {}, "regex": None, "usage": {}, "doc_usage": {}}


def inline_swatch(hexv: str | None) -> str:
    h = normalize_hex(hexv)
    if not h:
        return ""
    return (
        f'<span style="display:inline-block;width:0.9em;height:0.9em;background:#{h};'
        f'border:1px solid #888;border-radius:2px;vertical-align:middle"></span> `#{h}`'
    )


def _name_key(brand: str | None, name: str | None) -> tuple[str, str]:
    return (re.sub(r"\s+", " ", (brand or "").strip().lower()), re.sub(r"\s+", " ", (name or "").strip().lower()))


def tool_labels(tool: Any) -> list[str]:
    """'Aérographe + Pinceau (non précisé)' -> ['Aérographe', 'Pinceau (non précisé)']."""
    if not tool:
        return []
    raw = tool if isinstance(tool, list) else re.split(r"\s+\+\s+|\s*/\s*", str(tool))
    out: list[str] = []
    for part in raw:
        part = str(part).strip()
        if not part or part.lower() in _NOT_PAINTING_TOOLS or part.lower().startswith("sans objet"):
            continue
        part = part[0].upper() + part[1:]
        if part.lower() not in {o.lower() for o in out}:
            out.append(part)
    return out


def tool_icon(tool: Any) -> str:
    low = " ".join(tool if isinstance(tool, list) else [str(tool or "")]).lower()
    if low.strip() in _NOT_PAINTING_TOOLS or low.startswith("sans objet"):
        return "➖"
    air = "aérographe" in low or "aerographe" in low or "airbrush" in low or "bombe" in low
    brush = any(k in low for k in ("pinceau", "brossage", "éponge", "eponge", "stipp", "tampon", "q-tip", "coton", "main", "doigt"))
    if air and brush:
        return "🎯🖌️"
    if air:
        return "🎯"
    return "🖌️"


def _collect_doc_paints(doc: dict[str, Any]) -> list[dict[str, Any]]:
    out = list(doc.get("paints") or [])
    for s in doc.get("steps") or []:
        out.extend(s.get("paints") or [])
    for piece in doc.get("pieces") or []:
        out.extend(piece.get("paints") or [])
        for s in piece.get("steps") or []:
            out.extend(s.get("paints") or [])
    return [p for p in out if isinstance(p, dict) and p.get("name")]


def _usage_from_steps(steps: list[dict[str, Any]]) -> dict[tuple[str, str], list[str]]:
    usage: dict[tuple[str, str], list[str]] = {}
    for s in steps or []:
        labels = tool_labels(s.get("tool"))
        if not labels:
            continue
        for p in s.get("paints") or []:
            if not isinstance(p, dict) or not p.get("name"):
                continue
            cur = usage.setdefault(_name_key(p.get("brand"), p.get("name")), [])
            for lab in labels:
                if lab.lower() not in {c.lower() for c in cur}:
                    cur.append(lab)
    # « Pinceau » précisé ailleurs → inutile de garder aussi « Pinceau (non précisé) »
    for cur in usage.values():
        sure = {c.lower() for c in cur if "(non précisé" not in c.lower()}
        cur[:] = [c for c in cur if "(non précisé" not in c.lower() or c.lower().split(" (")[0] not in sure]
    return usage


def set_doc_context(doc: dict[str, Any]) -> None:
    """Prépare la détection des noms de peintures (liste de la vidéo + paints_db) et l'usage par outil."""
    vocab: dict[str, str] = {}  # nom (lower) -> hex
    cased: dict[str, str] = {}  # nom exact -> nom (lower)
    for p in _collect_doc_paints(doc):
        h = normalize_hex(p.get("hex"))
        name = str(p["name"]).strip()
        if not h or len(name) < 3:
            continue
        low = name.lower()
        if low not in vocab:
            vocab[low] = h
            cased[low] = name
    try:
        import palette

        for e in palette.db().paints:
            low = e.name.strip().lower()
            h = normalize_hex(e.hex)
            if not h or low in vocab or low in _GENERIC_NAMES or len(low) < 6:
                continue
            vocab[low] = h
            cased[low] = e.name.strip()
    except Exception:  # pragma: no cover - le rendu reste possible sans le catalogue
        pass
    names = sorted(vocab, key=len, reverse=True)
    regex = None
    if names:
        alt = "|".join(re.escape(cased[n]) for n in names)
        regex = re.compile(
            rf"(?P<prot>{_PROTECTED_RE})|(?<![\w'’])(?P<name>{alt})(?![\w'’])",
            re.IGNORECASE,
        )
    doc_usage = _usage_from_steps(
        list(doc.get("steps") or []) + [s for piece in doc.get("pieces") or [] for s in piece.get("steps") or []]
    )
    _DOC_CTX.update({"vocab": vocab, "regex": regex, "doc_usage": doc_usage, "cased": cased})


_ALREADY_RE = re.compile(r'\s*<span style="display:inline-block[^>]*></span>|\s*`#[0-9A-Fa-f]{6}`')


def annotate_paints(text: str | None) -> str:
    """Ajoute pastille + hex derrière chaque nom de peinture connu (sans double annotation)."""
    if not text:
        return text or ""
    rx = _DOC_CTX.get("regex")
    if rx is None:
        return text
    vocab = _DOC_CTX["vocab"]
    cased = _DOC_CTX.get("cased", {})
    last: dict[str, int] = {}

    def repl(m: re.Match) -> str:
        if m.group("prot") is not None:
            return m.group(0)
        raw = m.group("name")
        low = raw.lower()
        if low not in vocab:
            return raw
        # noms courts (≤ 5 lettres) : casse exacte exigée (évite « buff » le verbe)
        if (len(low) <= 5 or low in _GENERIC_NAMES) and raw != cased.get(low, raw):
            return raw
        pre = m.string[max(0, m.start() - 14):m.start()].lower().rstrip(' «"\'“')
        if pre.endswith(("vidéo", "video", "série", "course", "épisode")):
            return raw  # titre de vidéo/série, pas une peinture
        if _ALREADY_RE.match(m.string, m.end()):
            return raw
        if low in last and m.start() - last[low] < 90:
            return raw
        last[low] = m.end()
        return f"{raw} {inline_swatch(vocab[low])}"

    return rx.sub(repl, text)


def application_for(p: dict[str, Any], scope_usage: dict[tuple[str, str], list[str]] | None = None) -> str:
    explicit = p.get("application")
    if explicit:
        return explicit if isinstance(explicit, str) else " · ".join(explicit)
    key = _name_key(p.get("brand"), p.get("name"))
    for usage in (scope_usage or {}, _DOC_CTX.get("doc_usage") or {}):
        if key in usage and usage[key]:
            return " · ".join(usage[key])
    # secours : même nom, autre marque
    for usage in (scope_usage or {}, _DOC_CTX.get("doc_usage") or {}):
        for (b, n), labs in usage.items():
            if n == key[1] and labs:
                return " · ".join(labs)
    return "—"


def paint_table(paints: list[dict[str, Any]], scope_steps: list[dict[str, Any]] | None = None) -> str:
    from palette import table_row

    if not paints:
        return "_Aucune peinture identifiée._\n"
    scope_usage = _usage_from_steps(scope_steps or [])
    lines = [
        "| Swatch | Marque | Nom | Type | Application | Hex | Possédée | À acheter |",
        "| --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for p in paints:
        name = p.get("name") or "—"
        brand = p.get("brand") or "—"
        typ = type_link(p.get("type"))
        lines.append(table_row([
            swatch(p.get("hex")), brand, name, typ, application_for(p, scope_usage), hex_link(p.get("hex")),
            owned_mark(p.get("brand"), p.get("name")),
            wishlist_mark(p.get("brand"), p.get("name")),
        ]))
    return "\n".join(lines) + "\n"


def _paint_label(paints) -> str:
    """Liste « Marque Nom ▮ #HEX » (pastille + hex toujours visibles)."""
    if not paints:
        return ""
    out = []
    for p in paints:
        if isinstance(p, dict):
            label = " ".join(filter(None, [p.get("brand"), p.get("name"), f"({p['mix']})" if p.get("mix") else ""]))
            sw = inline_swatch(p.get("hex"))
            out.append(f"{label} {sw}".strip() if sw else label)
        else:
            out.append(str(p))
    return ", ".join(out)


def detailed_steps_table(steps: list[dict[str, Any]]) -> str:
    """Render steps. Rich steps become readable subsections (not a wide 8-col table)."""
    if not steps:
        return "_Pas d'étapes détaillées._\n"
    rich = any(
        s.get("title") or s.get("dilution") or s.get("tools") or s.get("duration") or s.get("tips") or s.get("paints")
        or s.get("tool")
        for s in steps
    )
    if not rich:
        lines = ["| # | Temps | Application | Étape |", "| --- | --- | --- | --- |"]
        for s in steps:
            lines.append(
                f"| {s.get('order', '')} | {s.get('timestamp') or '—'} | {s.get('tool') or '—'} | "
                f"{annotate_paints(s.get('text') or s.get('title') or '')} |"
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
        tool = s.get("tool")
        if tool:
            tool_txt = tool if isinstance(tool, str) else " + ".join(tool)
            line = f"{tool_icon(tool)} **{tool_txt}**"
            if s.get("tool_detail"):
                line += f" — {annotate_paints(s['tool_detail'])}"
            lines += [line, ""]
        else:
            lines += ["🖌️ **Application : (non précisé)**", ""]
        if s.get("text"):
            lines += [annotate_paints(s["text"].rstrip()), ""]
        paints = _paint_label(s.get("paints") or [])
        tools = s.get("tools") or []
        tools_txt = ", ".join(tools) if isinstance(tools, list) else str(tools)
        meta = []
        if paints:
            meta.append(f"- **Peintures :** {paints}")
        if s.get("dilution"):
            meta.append(f"- **Dilution / médium :** {annotate_paints(s['dilution'])}")
        if tools_txt:
            meta.append(f"- **Outils :** {annotate_paints(tools_txt)}")
        if s.get("duration"):
            meta.append(f"- **Durée / attente :** {s['duration']}")
        if meta:
            lines += meta + [""]
        tips = s.get("tips") or []
        if tips:
            lines.append("- **Astuces / précautions :**")
            for tip in tips:
                lines.append(f"  - {annotate_paints(tip)}")
            lines.append("")
        blocks.append("\n".join(lines).rstrip())
    return "\n\n".join(blocks) + "\n"



def local_thumbnail_path(doc: dict[str, Any]) -> Path | None:
    """Return the vault path of a downloaded thumbnail if the file exists."""
    candidates: list[Path] = []
    vid = (doc.get("video_id") or "").strip()
    if vid:
        for ext in (".jpg", ".jpeg", ".png", ".webp"):
            candidates.append(ATTACHMENTS_DIR / f"{vid}{ext}")
    local = doc.get("thumbnail_local")
    if local:
        raw = Path(str(local))
        candidates.append(raw if raw.is_absolute() else VAULT_ROOT / raw)
    seen: set[Path] = set()
    for path in candidates:
        try:
            path = path.resolve()
        except OSError:
            continue
        if path in seen:
            continue
        seen.add(path)
        if path.is_file():
            return path
    return None


def thumbnail_wiki_target(path: Path) -> str:
    return path.resolve().relative_to(VAULT_ROOT.resolve()).as_posix()


def markdown_rel_src(path: Path, from_dir: Path) -> str:
    """File-relative POSIX path, percent-encoded per segment (GitHub + Obsidian)."""
    rel = Path(os.path.relpath(path.resolve(), start=from_dir.resolve())).as_posix()
    parts = []
    for seg in rel.split("/"):
        if seg in (".", ".."):
            parts.append(seg)
        else:
            parts.append(quote(seg, safe="-_.()"))
    return "/".join(parts)


def remote_thumbnail_url(doc: dict[str, Any]) -> str:
    vid = doc.get("video_id") or ""
    return doc.get("thumbnail_url") or f"https://img.youtube.com/vi/{vid}/hqdefault.jpg"


def cover_property(doc: dict[str, Any]) -> str | None:
    """Frontmatter value for Obsidian Bases card covers (wikilink or remote URL)."""
    local = local_thumbnail_path(doc)
    if local:
        return f"[[{thumbnail_wiki_target(local)}]]"
    url = remote_thumbnail_url(doc) if doc.get("video_id") else None
    return url or None


def render_thumbnail_embed(
    doc: dict[str, Any],
    from_dir: Path,
    width: int,
    click_url: str | None = None,
    prefer_wiki: bool = False,
) -> str:
    """Visible thumbnail for reading view, hover preview, and GitHub.

    Local files are preferred (offline). Clickable HTML <img> with a
    file-relative src works in Obsidian reading view and on GitHub.
    Wiki embeds (![[file|320]]) are used when prefer_wiki is set (e.g.
    Channel pages, whose file-relative path starts with ../ which HTML
    img tags may not resolve in Obsidian).
    """
    title = display_title(doc)
    alt = html.escape(title, quote=True)
    local = local_thumbnail_path(doc)
    if local and prefer_wiki:
        return f"![[{thumbnail_wiki_target(local)}|{width}]]"
    if local:
        src = markdown_rel_src(local, from_dir)
    else:
        src = html.escape(remote_thumbnail_url(doc), quote=True)
    img = f'<img src="{src}" alt="{alt}" width="{width}">'
    if click_url:
        href = html.escape(click_url, quote=True)
        return f'<a href="{href}">{img}</a>'
    return img


def render_video_note(doc: dict[str, Any]) -> str:
    vid = doc["video_id"]
    title = display_title(doc)
    youtube_title = doc.get("title") or vid
    status = doc.get("status") or "ok"
    tags = doc.get("tags") or []
    aliases = [vid]
    if youtube_title and youtube_title != title and youtube_title not in aliases:
        aliases.append(clean_youtube_title(youtube_title))
    fm_fields = {
        "title": title,
        "short_title": title,
        "youtube_title": youtube_title,
        "summary": (doc.get("summary") or "").strip() or None,
        "channel": doc.get("channel"),
        "url": doc.get("url") or f"https://www.youtube.com/watch?v={vid}",
        "video_id": vid,
        "aliases": aliases,
        "date_added": doc.get("date_added") or str(date.today()),
        "status": status,
        "transcript_status": doc.get("transcript_status") or ("ok" if status == "ok" else "missing"),
        "status_reason": doc.get("status_reason"),
        "tags": tags,
    }
    cover = cover_property(doc)
    if cover:
        # Bases cards use `cover`; `thumbnail` is a synonymous property some views look for.
        fm_fields["cover"] = cover
        fm_fields["thumbnail"] = cover
    fm = frontmatter(fm_fields)

    set_doc_context(doc)
    youtube_url = doc.get("url") or f"https://www.youtube.com/watch?v={vid}"
    parts = [
        fm,
        "",
        f"# {title}",
        "",
        render_thumbnail_embed(doc, VIDEOS_DIR, width=640, click_url=youtube_url),
        "",
    ]

    channel = doc.get("channel")
    channel_disp = channel_wikilink(channel) if channel else "—"
    parts += [
        f"- **Chaîne :** {channel_disp}",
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
        parts += ["## Vue d'ensemble", "", annotate_paints(doc["overview"].rstrip()), ""]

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
                parts += [annotate_paints(piece["description"].rstrip()), ""]
            if piece.get("paints"):
                parts += ["### Peintures utilisées", "", paint_table(piece["paints"], piece.get("steps") or [])]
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
            parts.append(f"- {ts}{annotate_paints(c.get('text', ''))}{who}")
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
    # Idempotent cleanup: drop leftover video notes (old video_id filenames, renamed titles).
    for path in VIDEOS_DIR.glob("*.md"):
        if path.name == "Index.md":
            continue
        if path not in wanted:
            path.unlink()


def render_videos_index(docs: list[dict[str, Any]]) -> str:
    lines = [
        frontmatter({"title": "Index des vidéos", "tags": ["index", "videos"]}),
        "",
        "# Index des vidéos",
        "",
        "← [[Home|Accueil]] · [[Videos/Galerie.base|Galerie]]",
        "",
        "Fiche régénérée automatiquement à partir de `Technical/data/*.json`.",
        "",
        "| Vidéo | Chaîne | Résumé | Statut |",
        "| --- | --- | --- | --- |",
    ]
    def _sort_key(d: dict[str, Any]):
        return (d.get("channel") or "zzz", display_title(d).lower())
    for doc in sorted(docs, key=_sort_key):
        paints = ", ".join(
            f"{p.get('brand') or ''} {p.get('name') or ''}".strip()
            for p in (doc.get("paints") or [])[:8]
        ) or "—"
        techs = ", ".join(
            (t.get("name_fr") or t.get("name") or t.get("slug") if isinstance(t, dict) else str(t))
            for t in (doc.get("techniques") or [])
        ) or "—"
        summary = (doc.get("summary") or "").replace("|", "—").strip() or "—"
        chan = doc.get("channel")
        chan_cell = channel_wikilink(chan) if chan else "—"
        from palette import table_row

        lines.append(table_row([video_wikilink(doc), chan_cell, summary, f"`{doc.get('status') or '?'}`"]))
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


def _group_usages(usages: list[dict[str, Any]]) -> dict[tuple[str, str], dict]:
    paints: dict[tuple[str, str], dict] = {}
    for u in usages:
        key = (u.get("brand") or "?", u.get("name") or "?")
        paints.setdefault(key, {**u, "videos": []})
        if u.get("video") is None:
            continue
        link = video_wikilink(u["video"])
        if link not in paints[key]["videos"]:
            paints[key]["videos"].append(link)
    return paints


def render_hex_note(hexv: str, usages: list[dict[str, Any]]) -> str:
    from palette import table_row

    paints = _group_usages(usages)
    lines = [
        frontmatter({"title": f"#{hexv}", "hex": hexv, "generated": True, "tags": ["paint", "hex"]}),
        "",
        f"# #{hexv}",
        "",
        f'<div style="width:100%;height:80px;background:#{hexv};border-radius:8px;border:1px solid #333;"></div>',
        "",
        "Valeur **approximative** (référence communautaire, pas une mesure officielle).",
        "",
        "← [[Paints/Index|Peintures]] · [[Paints/Nuancier|Nuancier]] · [[Paints/Owned/Index|Possédées]] · "
        "[[Paints/Wishlist/Index|À acheter]]",
        "",
        "## Peintures de cette teinte",
        "",
        "| Marque | Nom | Type | Possédée | À acheter | Vidéos |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for (_b, _n), p in sorted(paints.items()):
        lines.append(table_row([
            p.get("brand") or "—", p.get("name") or "—", type_link(p.get("type")),
            owned_mark(p.get("brand"), p.get("name")),
            wishlist_mark(p.get("brand"), p.get("name")),
            ", ".join(p["videos"]) or "—",
        ]))
    lines.append("")
    return "\n".join(lines)


def render_type_note(typ: str, usages: list[dict[str, Any]]) -> str:
    from palette import table_row

    title = TYPE_TITLES.get(typ, typ)
    paints = _group_usages(usages)
    lines = [
        frontmatter({"title": title, "type": typ, "generated": True, "tags": ["paint", "type"]}),
        "",
        f"# {title}",
        "",
        "Index régénéré automatiquement à partir des JSON des vidéos.",
        "",
        "| Swatch | Marque | Nom | Hex | Possédée | À acheter | Vidéos |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for (_b, _n), p in sorted(paints.items()):
        lines.append(table_row([
            swatch(p.get("hex")), p.get("brand") or "—", p.get("name") or "—", hex_link(p.get("hex")),
            owned_mark(p.get("brand"), p.get("name")),
            wishlist_mark(p.get("brand"), p.get("name")),
            ", ".join(p["videos"]) or "—",
        ]))
    lines.append("")
    return "\n".join(lines)


def render_paints_index(by_hex: dict, by_type: dict) -> str:
    lines = [
        frontmatter({"title": "Index des peintures", "tags": ["index", "paints"]}),
        "",
        "# Index des peintures",
        "",
        "← [[Home|Accueil]] · [[Videos/Index|Vidéos]]",
        "",
        "Régénéré automatiquement depuis `Technical/data/*.json`, `Technical/config/owned_paints.yaml` "
        "et `Technical/config/wishlist_paints.yaml`.",
        "",
        "- 🎨 [[Paints/Nuancier|Nuancier circulaire]] (filtres Toutes / Possédées / Vues en vidéo / À acheter)",
        f"- ✅ [[Paints/Owned/Index|Peintures possédées]] ({len(_CTX.owned_items()) if _CTX else 0})",
        f"- 🛒 [[Paints/Wishlist/Index|Peintures à acheter]] ({len(_CTX.wishlist_items()) if _CTX else 0})",
        "",
        "## Par type",
        "",
    ]
    for typ in sorted(by_type, key=lambda t: TYPE_TITLES.get(t, t)):
        lines.append(f"- {type_link(typ)} — {len(by_type[typ])} mention(s)")
    lines += ["", "## Par hex", ""]
    for hexv in sorted(by_hex):
        names = {(u.get("brand"), u.get("name")) for u in by_hex[hexv]}
        owned = any(owned_mark(b, n) for b, n in names)
        wished = any(wishlist_mark(b, n) for b, n in names)
        extra = "".join([
            " · ✅ possédée" if owned else "",
            " · 🛒 à acheter" if wished else "",
        ])
        lines.append(f"- {hex_link(hexv)} {swatch(hexv)} — {len(names)} peinture(s){extra}")
    lines.append("")
    return "\n".join(lines)


def write_paint_indexes(docs: list[dict[str, Any]]) -> None:
    PAINTS_HEX_DIR.mkdir(parents=True, exist_ok=True)
    PAINTS_TYPE_DIR.mkdir(parents=True, exist_ok=True)
    by_hex, by_type = collect_paint_usage(docs)
    if _CTX is not None:
        for u in list(_CTX.owned_usages()) + list(_CTX.wishlist_usages()):
            if u["hex"]:
                by_hex[u["hex"]].append(u)
            by_type[u["type"]].append(u)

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
    return set(by_hex), set(by_type)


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



TEST_CHANNEL = "Inaccessibles / tests"


def _is_test_or_inaccessible(doc: dict[str, Any]) -> bool:
    channel = (doc.get("channel") or "").strip()
    if not channel:
        return True
    if doc.get("status") == "inaccessible" and "test" in (doc.get("tags") or []):
        return True
    return False


def write_home_and_channels(docs: list[dict[str, Any]]) -> None:
    CHANNELS_DIR.mkdir(parents=True, exist_ok=True)
    groups: dict[str, list[dict[str, Any]]] = {}
    for doc in docs:
        if _is_test_or_inaccessible(doc):
            key = TEST_CHANNEL
        else:
            key = doc.get("channel") or TEST_CHANNEL
        groups.setdefault(key, []).append(doc)

    wanted = set()
    for name, videos in groups.items():
        stem = channel_stem(name)
        path = CHANNELS_DIR / f"{stem}.md"
        path.write_text(render_channel_page(name, videos), encoding="utf-8")
        wanted.add(path)
    for path in CHANNELS_DIR.glob("*.md"):
        if path not in wanted:
            path.unlink()

    home = VAULT_ROOT / "Home.md"
    stub = "\n".join([
        frontmatter({"title": "Accueil", "tags": ["home"]}),
        "",
        "# Accueil",
        "",
        "Coffre de tutoriels de peinture de figurines, classé par chaîne YouTube.",
        "Choisis une chaîne, puis une vidéo (titre + court résumé) pour ouvrir la fiche.",
        "",
    ])
    body = render_home_generated(groups)
    upsert_generated_section(home, "# Accueil", body, stub=stub)


def render_channel_page(name: str, videos: list[dict[str, Any]]) -> str:
    videos = sorted(videos, key=lambda d: display_title(d).lower())
    lines = [
        frontmatter({
            "title": name,
            "channel": name if name != TEST_CHANNEL else None,
            "generated": True,
            "tags": ["channel"],
        }),
        "",
        f"# {name}",
        "",
        f"← [[Home|Accueil]] · [[Videos/Index|Toutes les vidéos]]",
        "",
        (f"{len(videos)} vidéo dans le coffre." if len(videos) == 1 else f"{len(videos)} vidéos dans le coffre."),
        "",
        "## Vidéos",
        "",
    ]
    for doc in videos:
        summary = (doc.get("summary") or "").strip() or "_Pas encore de résumé._"
        lines += [
            f"### {video_wikilink(doc)}",
            "",
            render_thumbnail_embed(doc, CHANNELS_DIR, width=320, prefer_wiki=True),
            "",
            summary,
            "",
        ]
        if doc.get("status") and doc["status"] != "ok":
            lines.append(f"Statut : `{doc['status']}`")
            lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def render_home_generated(groups: dict[str, list[dict[str, Any]]]) -> str:
    real = {k: v for k, v in groups.items() if k != TEST_CHANNEL}
    tests = groups.get(TEST_CHANNEL) or []
    lines = [
        "🎨 [[Paints/Nuancier|Nuancier]] · ✅ [[Paints/Owned/Index|Peintures possédées]] · "
        "🛒 [[Paints/Wishlist/Index|Peintures à acheter]] · "
        "[[Paints/Index|Peintures]] · [[Videos/Galerie.base|Galerie]]",
        "",
        "## Chaînes YouTube",
        "",
    ]
    if not real:
        lines.append("_Aucune chaîne indexée pour le moment._")
        lines.append("")
    for name in sorted(real, key=lambda s: s.lower()):
        vids = sorted(real[name], key=lambda d: display_title(d).lower())
        lines += [
            f"### {channel_wikilink(name)}",
            "",
            (f"{len(vids)} tutoriel indexé." if len(vids) == 1 else f"{len(vids)} tutoriels indexés."),
            "",
        ]
        for doc in vids:
            summary = (doc.get("summary") or "").strip()
            lines += [
                f"#### {video_wikilink(doc)}",
                "",
                render_thumbnail_embed(doc, VAULT_ROOT, width=320),
                "",
            ]
            if summary:
                lines += [summary, ""]
        lines.append("")
    if tests:
        lines += [
            f"## {channel_wikilink(TEST_CHANNEL)}",
            "",
            "Fiches de test ou vidéos inaccessibles (privées, introuvables, ou sans métadonnées).",
            "",
        ]
        for doc in sorted(tests, key=lambda d: display_title(d).lower()):
            summary = (doc.get("summary") or "").strip()
            lines += [
                f"#### {video_wikilink(doc)}",
                "",
                render_thumbnail_embed(doc, VAULT_ROOT, width=320),
                "",
            ]
            if summary:
                lines += [summary, ""]
        lines.append("")
    lines += [
        "## Autres index",
        "",
        "- [[Videos/Index|Toutes les vidéos]]",
        "- [[Videos/Galerie.base|Galerie]]",
        "- [[Paints/Index|Peintures]]",
        "- [[Paints/Nuancier|Nuancier circulaire]]",
        "- [[Paints/Owned/Index|Peintures possédées]]",
        "- [[Paints/Wishlist/Index|Peintures à acheter]]",
        "- [[Technical/README|Mode d'emploi du pipeline]]",
        "",
    ]
    return "\n".join(lines)


def write_videos_galerie() -> None:
    """Obsidian Bases cards gallery (cover from each video note's `cover` property)."""
    content = """filters:
  and:
    - file.inFolder("Videos")
    - 'file.ext == "md"'
    - 'file.name != "Index"'
views:
  - type: cards
    name: Galerie
    order:
      - file.name
      - note.channel
      - note.summary
    image: note.cover
    imageFit: contain
    imageAspectRatio: 0.56
    cardSize: 280
  - type: table
    name: Liste
    order:
      - file.name
      - note.channel
      - note.short_title
      - note.summary
      - note.url
"""
    (VIDEOS_DIR / "Galerie.base").write_text(content, encoding="utf-8")


def rebuild_all() -> int:
    global _NOTE_STEMS, _CTX
    import palette

    ensure_dirs()
    docs = load_all_json()
    _NOTE_STEMS = assign_note_stems(docs)
    _CTX = palette.Context(docs)
    write_video_notes(docs)
    (VIDEOS_DIR / "Index.md").write_text(render_videos_index(docs), encoding="utf-8")
    write_videos_galerie()
    hex_notes, type_notes = write_paint_indexes(docs)
    write_technique_notes(docs)
    write_home_and_channels(docs)
    palette.write_outputs(_CTX, hex_notes, type_notes)
    return len(docs)
