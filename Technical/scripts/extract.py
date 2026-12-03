"""Deterministic heuristic extractor: transcript -> structured fields.

The note generator never reads the transcript directly; it renders from
Technical/data/<videoid>.json. This module can be re-run, or the JSON can
be filled/corrected by hand then re-rendered.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from paths import BRANDS_PATH, PAINTS_DB_PATH, TECHNIQUES_PATH
from youtube_io import format_timestamp

# Words that end a free-form paint-name capture after a brand mention.
STOPWORDS = {
    "and", "or", "then", "than", "the", "a", "an", "of", "to", "for", "on", "in",
    "with", "from", "into", "onto", "my", "your", "our", "their", "this", "that",
    "these", "those", "i", "we", "you", "it", "is", "are", "was", "were", "be",
    "as", "at", "by", "but", "so", "if", "when", "just", "also", "very", "really",
    "here", "there", "some", "any", "all", "one", "two", "few", "lot", "bit",
    "using", "used", "use", "like", "kind", "sort", "type", "because", "about",
    "over", "after", "before", "next", "first", "second", "again",
    "je", "tu", "il", "elle", "on", "nous", "vous", "ils", "elles", "et", "ou",
    "de", "des", "du", "le", "la", "les", "un", "une", "au", "aux", "en", "dans",
    "sur", "sous", "avec", "sans", "pour", "par", "puis", "ensuite", "donc",
    "car", "mais", "alors", "cette", "cet", "ces", "mon", "ma", "mes",
    "glue", "cement", "colle", "clippers", "clipper", "cutters", "knife",
    "pinceau", "brush", "brushes", "primer", "primers",  # primer kept as type hint only
}

GENERIC_NAMES = {
    "black", "white", "red", "blue", "yellow", "gold", "silver", "green",
    "orange", "brown", "grey", "gray", "bone", "flesh", "metal", "ink",
    "wash", "medium", "primer", "bronze", "brass", "copper",
}

# Context that means the brand mention is not a paint (glue, tools…).
NEGATIVE_CONTEXT = re.compile(
    r"\b(glue|cement|colle|clipper|clippers|hobby knife|cutter|cutters|"
    r"plastic cement|plastic glue|pince|pinces)\b",
    re.I,
)

STEP_HINTS = re.compile(
    r"\b(first|then|next|after that|after this|once (?:i|we|you)|"
    r"i start|i then|i apply|we start|we then|start(?:ing)? (?:by|with)|"
    r"step \d|chapter \d|"
    r"basecoat|base coat|highlight|layer|wash|shade|drybrush|dry brush|"
    r"glaze|prime|primer|undercoat|pin wash|filter|"
    r"d'abord|tout d'abord|ensuite|puis|après ça|apres ca|je commence|"
    r"sous-couche|liseré|lisere|lavis)\b",
    re.I,
)

COMMENT_HINTS = re.compile(
    r"\b(i (?:like|love|recommend|prefer|always|never|usually)|"
    r"my favourite|my favorite|the key|pro tip|tip is|don't|do not|"
    r"important|remember|personally|i think|we recommend|we prefer|"
    r"the finest|biggest mistake|less is more|you want to|"
    r"j'aime|je conseille|je préfère|je prefere|astuce|attention|"
    r"le secret|surtout pas|mon conseil)\b",
    re.I,
)

TOPIC_TAGS = [
    (re.compile(r"\b(warhammer 40[\s,]?000|warhammer 40k|40k)\b", re.I), "40k"),
    (re.compile(r"\bage of sigmar\b", re.I), "age-of-sigmar"),
    (re.compile(r"\bhorus heresy\b", re.I), "horus-heresy"),
    (re.compile(r"\bwarhammer\b", re.I), "warhammer"),
    (re.compile(r"\b(space marine|space Marines|fellblade|fell blade)\b", re.I), "space-marines"),
    (re.compile(r"\b(death ?guard)\b", re.I), "death-guard"),
    (re.compile(r"\b(skaven|verminlord)\b", re.I), "skaven"),
    (re.compile(r"\b(orc|orcs|ork|orks)\b", re.I), "orks"),
    (re.compile(r"\b(terrain|basing)\b", re.I), "terrain"),
    (re.compile(r"\b(vehicle|tank|véhicule|vehicule)\b", re.I), "vehicule"),
    (re.compile(r"\b(beginner|débutant|debutant)\b", re.I), "debutant"),
]


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFKD", text or "")
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    text = text.lower()
    text = text.replace("’", "'").replace("`", "'")
    text = re.sub(r"[^a-z0-9+.#']+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def _word_re(phrase: str) -> re.Pattern:
    parts = [re.escape(p) for p in normalize(phrase).split() if p]
    if not parts:
        return re.compile(r"$^")
    return re.compile(r"\b" + r"\s+".join(parts) + r"\b")


@dataclass
class PaintEntry:
    brand: str
    name: str
    type: str
    hex: str | None
    code: str | None = None
    range: str | None = None
    aliases: list[str] = field(default_factory=list)
    patterns: list[re.Pattern] = field(default_factory=list)
    wheel_group: str | None = None  # optional override: aerographe | huile | acrylique | email
    airbrush: bool = False


@dataclass
class PaintDB:
    paints: list[PaintEntry]
    by_key: dict[tuple[str, str], PaintEntry]

    def lookup(self, brand: str | None, name: str) -> PaintEntry | None:
        name_n = normalize(name)
        brand_n = normalize(brand) if brand else None
        if brand_n:
            hit = self.by_key.get((brand_n, name_n))
            if hit:
                return hit
        for p in self.paints:
            if normalize(p.name) == name_n:
                if not brand_n or brand_n in normalize(p.brand) or normalize(p.brand) in brand_n:
                    return p
        return None


def load_yaml(path: Path) -> Any:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def load_paint_db(path: Path | None = None) -> PaintDB:
    data = load_yaml(path or PAINTS_DB_PATH)
    entries: list[PaintEntry] = []
    by_key: dict[tuple[str, str], PaintEntry] = {}
    for raw in data.get("paints") or []:
        hexv = raw.get("hex")
        if hexv:
            hexv = str(hexv).upper().lstrip("#")
        entry = PaintEntry(
            brand=raw["brand"],
            name=raw["name"],
            type=raw.get("type") or "Acrylique",
            hex=hexv,
            code=raw.get("code"),
            range=raw.get("range"),
            aliases=list(raw.get("aliases") or []),
            wheel_group=raw.get("wheel_group") or raw.get("application") or raw.get("category"),
            airbrush=bool(raw.get("airbrush")),
        )
        phrases = [entry.name, *entry.aliases]
        entry.patterns = [_word_re(ph) for ph in phrases if normalize(ph)]
        entries.append(entry)
        by_key[(normalize(entry.brand), normalize(entry.name))] = entry
    # Longest names first so "Vallejo Model Color" style phrases win.
    entries.sort(key=lambda e: len(e.name), reverse=True)
    return PaintDB(paints=entries, by_key=by_key)


def load_brands(path: Path | None = None) -> list[tuple[str, str, re.Pattern]]:
    """Return (canonical_id, alias, pattern) longest alias first."""
    data = load_yaml(path or BRANDS_PATH)
    rows: list[tuple[str, str, re.Pattern]] = []
    for brand in data.get("brands") or []:
        for alias in brand.get("aliases") or [brand["id"]]:
            rows.append((brand["id"], alias, _word_re(alias)))
    rows.sort(key=lambda r: len(normalize(r[1])), reverse=True)
    return rows


def load_techniques(path: Path | None = None) -> list[dict[str, Any]]:
    data = load_yaml(path or TECHNIQUES_PATH)
    techs = []
    for t in data.get("techniques") or []:
        phrases = [t.get("name"), t.get("name_fr"), t.get("slug"), *(t.get("aliases") or [])]
        patterns = [_word_re(p) for p in phrases if p and normalize(str(p))]
        techs.append({**t, "patterns": patterns})
    techs.sort(key=lambda t: max((len(normalize(a)) for a in (t.get("aliases") or [t["slug"]])), default=0), reverse=True)
    return techs


def snippets_to_full_text(snippets: list[dict[str, Any]]) -> str:
    return " ".join((s.get("text") or "").replace("\n", " ") for s in snippets)


def context_window(text: str, start: int, end: int, radius: int = 110) -> str:
    a = max(0, start - radius)
    b = min(len(text), end + radius)
    chunk = text[a:b].replace("\n", " ").strip()
    if a > 0:
        chunk = "…" + chunk
    if b < len(text):
        chunk = chunk + "…"
    return re.sub(r"\s+", " ", chunk)


def infer_type(name: str, context: str, db_type: str | None = None) -> str:
    if db_type:
        return db_type
    blob = f"{name} {context}".lower()
    if re.search(r"\b(oil|oils|huile|huiles|abt\s*502|abteilung)\b", blob):
        return "Huile"
    if re.search(r"\b(enamel|email|émail|emai)\b", blob):
        return "Email"
    if re.search(r"\b(ink|inks|encre|encres)\b", blob):
        return "Encre"
    if re.search(r"\b(contrast|speedpaint|speed paint|xpress)\b", blob):
        return "Contrast"
    if re.search(r"\b(wash|washes|shade|lavis)\b", blob):
        return "Wash"
    if re.search(r"\b(metal|metallic|metallique|métallique|gold|silver|bronze|brass|copper|steel)\b", blob):
        return "Metallique"
    if re.search(r"\b(primer|primers|sous-couche|appr[eê]t)\b", blob):
        return "Primer"
    if re.search(r"\b(varnish|vernis)\b", blob):
        return "Vernis"
    if re.search(r"\b(medium|thinner|white spirit|mineral spirit)\b", blob):
        return "Medium"
    return "Acrylique"


def _paint_dict(entry: PaintEntry | None, brand: str, name: str, typ: str, context: str) -> dict[str, Any]:
    hexv = entry.hex if entry else None
    return {
        "brand": (entry.brand if entry else brand) or None,
        "type": typ,
        "name": entry.name if entry else name,
        "code": entry.code if entry else None,
        "hex": f"#{hexv}" if hexv else None,
        "mention_context": context,
    }


def extract_paints(text: str, db: PaintDB, brands: list[tuple[str, str, re.Pattern]]) -> list[dict[str, Any]]:
    norm_text = normalize(text)
    found: dict[tuple[str, str], dict[str, Any]] = {}

    def add(brand: str, name: str, typ: str, context: str, entry: PaintEntry | None = None) -> None:
        key = (normalize(brand or "") or "?", normalize(name))
        if not name or key in found:
            return
        found[key] = _paint_dict(entry, brand, name, typ, context)

    # 1) Known paints from the database (skip very generic names unless brand is nearby).
    for entry in db.paints:
        generic = normalize(entry.name) in GENERIC_NAMES
        for pat in entry.patterns:
            for m in pat.finditer(norm_text):
                ctx = context_window(norm_text, m.start(), m.end())
                if NEGATIVE_CONTEXT.search(ctx):
                    continue
                if generic:
                    if normalize(entry.brand) not in ctx and not any(
                        normalize(a) in ctx for _, a, _ in brands if normalize(a) and _word_re(a).search(ctx)
                    ):
                        continue
                typ = infer_type(entry.name, ctx, entry.type)
                add(entry.brand, entry.name, typ, ctx, entry)
                break  # one mention is enough

    # 2) "Brand + following words" for paints not (yet) in the DB.
    for brand_id, alias, pat in brands:
        for m in pat.finditer(norm_text):
            ctx = context_window(norm_text, m.start(), m.end(), radius=80)
            if NEGATIVE_CONTEXT.search(ctx):
                continue
            after = norm_text[m.end(): m.end() + 80].strip()
            tokens = after.split()
            name_tokens: list[str] = []
            for tok in tokens:
                tok = tok.strip(".,:;!?")
                if not tok or tok in STOPWORDS or re.fullmatch(r"\d+", tok):
                    break
                # Vallejo-style code 70.950
                if re.fullmatch(r"\d{2}\.\d{2,3}", tok):
                    name_tokens.append(tok)
                    break
                name_tokens.append(tok)
                if len(name_tokens) >= 5:
                    break
            if not name_tokens:
                continue
            entry = None
            name = ""
            # Prefer the longest prefix that matches the database for this brand.
            for i in range(len(name_tokens), 0, -1):
                candidate = " ".join(name_tokens[:i])
                entry = db.lookup(brand_id, candidate)
                if entry:
                    name = entry.name
                    break
            if entry is None:
                # Skip leftover line names ("model color …") already consumed by a longer brand.
                name = " ".join(name_tokens)
                if name.startswith(("model color", "model colour", "game color", "game colour",
                                    "model air", "metal color", "xpress", "3rd gen", "third generation")):
                    continue
                if len(name) < 3 or name in GENERIC_NAMES:
                    continue
                # Don't keep a free-form name if a DB paint already covers these words.
                already = any(
                    normalize(p["name"]) in name or name in normalize(p["name"])
                    for p in found.values()
                    if p.get("name")
                )
                if already:
                    continue
            typ = infer_type(name, ctx, entry.type if entry else None)
            add(brand_id, entry.name if entry else name.title(), typ, ctx, entry)

    # 3) Bare Vallejo-style numeric codes.
    for m in re.finditer(r"\b(\d{2}\.\d{2,3})\b", norm_text):
        code = m.group(1)
        ctx = context_window(norm_text, m.start(), m.end())
        entry = next((p for p in db.paints if p.code == code), None)
        if entry:
            add(entry.brand, entry.name, entry.type, ctx, entry)

    return list(found.values())


def extract_techniques(text: str, techniques: list[dict[str, Any]]) -> list[dict[str, str]]:
    norm = normalize(text)
    hits = []
    seen = set()
    for t in techniques:
        for pat in t["patterns"]:
            if pat.search(norm):
                if t["slug"] not in seen:
                    seen.add(t["slug"])
                    hits.append({
                        "slug": t["slug"],
                        "name": t.get("name") or t["slug"],
                        "name_fr": t.get("name_fr") or t.get("name") or t["slug"],
                    })
                break
    return hits


def _sentences_with_times(snippets: list[dict[str, Any]]) -> list[tuple[str, float]]:
    """Rebuild loose sentences from caption snippets, keeping the start time."""
    if not snippets:
        return []
    sentences: list[tuple[str, float]] = []
    buf: list[str] = []
    start = float(snippets[0].get("start") or 0)
    for snip in snippets:
        piece = (snip.get("text") or "").replace("\n", " ").strip()
        if not piece:
            continue
        if not buf:
            start = float(snip.get("start") or 0)
        buf.append(piece)
        joined = " ".join(buf)
        if re.search(r"[.!?]$", piece) or len(joined) > 220:
            sentences.append((re.sub(r"\s+", " ", joined).strip(), start))
            buf = []
    if buf:
        sentences.append((re.sub(r"\s+", " ", " ".join(buf)).strip(), start))
    return sentences


def extract_steps(snippets: list[dict[str, Any]]) -> list[dict[str, Any]]:
    steps = []
    seen = set()
    for text, start in _sentences_with_times(snippets):
        if len(text) < 40:
            continue
        if not STEP_HINTS.search(text):
            continue
        key = normalize(text)[:80]
        if key in seen:
            continue
        seen.add(key)
        steps.append({
            "order": len(steps) + 1,
            "text": text,
            "timestamp": format_timestamp(start),
            "paints": [],
            "dilution": None,
            "tools": [],
            "duration": None,
            "tips": [],
        })
        if len(steps) >= 25:
            break
    return steps


def extract_comments(snippets: list[dict[str, Any]]) -> list[dict[str, Any]]:
    comments = []
    seen = set()
    for text, start in _sentences_with_times(snippets):
        if len(text) < 30:
            continue
        if not COMMENT_HINTS.search(text):
            continue
        key = normalize(text)[:80]
        if key in seen:
            continue
        seen.add(key)
        comments.append({"text": text, "timestamp": format_timestamp(start)})
        if len(comments) >= 20:
            break
    return comments


def extract_tags(text: str, paints: list[dict], techniques: list[dict], channel: str | None) -> list[str]:
    tags: list[str] = []
    seen: set[str] = set()

    def add(tag: str) -> None:
        tag = tag.strip().lower().replace(" ", "-")
        tag = re.sub(r"[^a-z0-9àâäéèêëïîôùûüç_-]+", "", tag)
        if tag and tag not in seen:
            seen.add(tag)
            tags.append(tag)

    for rx, tag in TOPIC_TAGS:
        if rx.search(text):
            add(tag)
    for p in paints:
        if p.get("brand"):
            add(p["brand"])
        if p.get("type"):
            add(p["type"])
    for t in techniques:
        add(t.get("slug") or t.get("name") or "")
    if channel:
        add(channel)
    return tags


def extract_from_snippets(
    snippets: list[dict[str, Any]],
    *,
    channel: str | None = None,
    db: PaintDB | None = None,
    brands=None,
    techniques=None,
) -> dict[str, Any]:
    db = db or load_paint_db()
    brands = brands if brands is not None else load_brands()
    techniques = techniques if techniques is not None else load_techniques()
    text = snippets_to_full_text(snippets)
    paints = extract_paints(text, db, brands)
    techs = extract_techniques(text, techniques)
    steps = extract_steps(snippets)
    comments = extract_comments(snippets)
    tags = extract_tags(text, paints, techs, channel)
    return {
        "paints": paints,
        "steps": steps,
        "painter_comments": comments,
        "techniques": techs,
        "tags": tags,
        "pieces": [],
    }
