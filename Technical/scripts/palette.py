"""Peintures possédées, à acheter, et nuancier circulaire (SVG statiques pour Obsidian, HTML interactif).

Tout est régénéré par ``rebuild_all()`` (ingest, ingest --render-only, add_owned, add_wishlist).

Sources :
- ``Technical/config/paints_db.yaml``      catalogue (marque, nom, type, hex approximatif)
- ``Technical/data/*.json``                 peintures citées dans les vidéos (« vues »)
- ``Technical/config/owned_paints.yaml``    peintures possédées (source de vérité)
- ``Technical/config/wishlist_paints.yaml`` peintures à acheter (source de vérité)
- ``Technical/config/nuancier.yaml``        réglages (nom du coffre pour obsidian://)
"""

from __future__ import annotations

import html
import json
import math
import re
from pathlib import Path
from typing import Any
from urllib.parse import quote

import yaml

from extract import PaintDB, load_paint_db, normalize
from paths import (
    CONFIG_DIR,
    OWNED_ATTACHMENTS_DIR,
    OWNED_DIR,
    OWNED_PAINTS_PATH,
    PAINTS_ATTACHMENTS_DIR,
    PAINTS_DIR,
    VAULT_ROOT,
    WISHLIST_ATTACHMENTS_DIR,
    WISHLIST_DIR,
    WISHLIST_PAINTS_PATH,
)

NUANCIER_CFG_PATH = CONFIG_DIR / "nuancier.yaml"
NUANCIER_MD = PAINTS_DIR / "Nuancier.md"
NUANCIER_HTML = PAINTS_DIR / "Nuancier.html"
OWNED_INDEX = OWNED_DIR / "Index.md"
WISHLIST_INDEX = WISHLIST_DIR / "Index.md"

GENERATED_START = "<!-- BEGIN GENERATED -->"
GENERATED_END = "<!-- END GENERATED -->"
USER_TAIL_DEFAULT = "\n\n## Mes notes\n\n"

HEX_SOURCE_LABELS = {
    "db": "base de données (approximatif)",
    "manuel": "saisi à la main",
    "photo": "échantillonné sur la photo (peu fiable)",
    "video": "fiche vidéo (approximatif)",
    None: "inconnu",
}

FILTERS = [
    ("toutes", "Toutes"),
    ("possedees", "Possédées"),
    ("pas-possedees", "Pas possédées"),
    ("a-acheter", "À acheter"),
    ("vues", "Vues en vidéo"),
]

# Categories on the color wheel (application), distinct from paint `type`.
WHEEL_GROUPS = [
    ("aerographe", "Aérographe"),
    ("huile", "Huile"),
    ("acrylique", "Acrylique"),
    ("email", "Émail"),
]
WHEEL_GROUP_LABEL = dict(WHEEL_GROUPS)
# Always shown; "email" is added only when at least one paint classifies there.
CORE_WHEEL_GROUPS = ("aerographe", "huile", "acrylique")
# Statuses that get a category breakdown in Nuancier.md (owned vs not owned).
SPLIT_FILTERS = ("possedees", "pas-possedees")

WHEEL_GROUP_ALIASES = {
    "aerographe": "aerographe",
    "aerograph": "aerographe",
    "aero": "aerographe",
    "airbrush": "aerographe",
    "air": "aerographe",
    "huile": "huile",
    "oil": "huile",
    "acrylique": "acrylique",
    "acrylic": "acrylique",
    "email": "email",
    "enamel": "email",
    "autres": "email",
    "autre": "email",
    "other": "email",
    "others": "email",
}

AIRBRUSH_BRANDS = {
    "vallejo model air",
    "vallejo game air",
    "vallejo metal color",
    "tamiya",
    "kaleido colorworks",
}
AIRBRUSH_RANGES = {
    "model air",
    "game air",
    "metal color",
    "metal colors",
    "metal n color",
    "air",
    "xf",
    "x",
}


def normalize_wheel_group(value: Any) -> str | None:
    if value is None:
        return None
    return WHEEL_GROUP_ALIASES.get(normalize(str(value)))


def infer_wheel_group(
    brand: str | None,
    typ: str | None,
    range_: str | None,
    *,
    explicit: Any = None,
    airbrush: Any = None,
    application: Any = None,
    category: Any = None,
) -> str:
    """Classify a paint for the nuancier: aerographe | huile | acrylique | email.

    An explicit ``wheel_group`` / ``application`` / ``category`` wins, then
    ``airbrush: true``, then smart defaults from type, brand and line so new
    catalogue entries classify without a manual field.
    """
    for cand in (explicit, application, category):
        hit = normalize_wheel_group(cand)
        if hit:
            return hit
    if airbrush is True or (isinstance(airbrush, str) and normalize(airbrush) in {"true", "yes", "1"}):
        return "aerographe"

    typ_n = normalize(typ or "")
    if typ_n in {"huile", "oil"}:
        return "huile"
    if typ_n in {"email", "enamel"}:
        return "email"

    rng_n = normalize(range_ or "")
    if typ_n == "wash" and rng_n and ("enamel" in rng_n or "email" in rng_n):
        return "email"

    if normalize(brand or "") in AIRBRUSH_BRANDS:
        return "aerographe"
    if rng_n in AIRBRUSH_RANGES or rng_n.endswith(" air"):
        return "aerographe"
    return "acrylique"


def active_wheel_groups(items: list[dict[str, Any]]) -> list[str]:
    """Core groups, plus Émail when at least one paint would otherwise vanish."""
    groups = list(CORE_WHEEL_GROUPS)
    if any(it.get("wheel_group") == "email" for it in items):
        groups.append("email")
    return groups


EMPTY_FILTER = {
    "toutes": "Aucune peinture",
    "possedees": "Aucune peinture possédée pour l'instant",
    "pas-possedees": "Aucune peinture non possédée pour l'instant",
    "a-acheter": "Aucune peinture à acheter pour l'instant",
    "vues": "Aucune peinture vue en vidéo",
}

# --------------------------------------------------------------------------- config


def load_nuancier_cfg() -> dict[str, Any]:
    cfg = {"vault_name": "Miniature-Bot", "obsidian_links": True, "exclude_types": ["Medium", "Vernis"]}
    if NUANCIER_CFG_PATH.exists():
        cfg.update(yaml.safe_load(NUANCIER_CFG_PATH.read_text(encoding="utf-8")) or {})
    return cfg


def load_owned() -> dict[str, Any]:
    if not OWNED_PAINTS_PATH.exists():
        return {"paints": [], "unsorted_photos": []}
    data = yaml.safe_load(OWNED_PAINTS_PATH.read_text(encoding="utf-8")) or {}
    data.setdefault("paints", [])
    data.setdefault("unsorted_photos", [])
    data["paints"] = [p for p in (data["paints"] or []) if p and p.get("name")]
    data["unsorted_photos"] = list(data["unsorted_photos"] or [])
    return data


OWNED_HEADER_RE = re.compile(r"\A((?:#[^\n]*\n|\s*\n)*)")


def save_owned(data: dict[str, Any]) -> None:
    """Rewrite owned_paints.yaml, keeping the leading comment block."""
    header = ""
    if OWNED_PAINTS_PATH.exists():
        m = OWNED_HEADER_RE.match(OWNED_PAINTS_PATH.read_text(encoding="utf-8"))
        header = m.group(1) if m else ""
    body = yaml.safe_dump(
        {"paints": data.get("paints") or []}, allow_unicode=True, sort_keys=False, width=1000
    )
    tail = yaml.safe_dump(
        {"unsorted_photos": data.get("unsorted_photos") or []}, allow_unicode=True, sort_keys=False, width=1000
    )
    text = header + body + "\n# Photos importées mais pas encore rattachées à une peinture précise.\n" + tail
    OWNED_PAINTS_PATH.write_text(text, encoding="utf-8")


def _normalize_wishlist_entry(p: dict[str, Any]) -> dict[str, Any]:
    """Accept aliases used in docs or manual edits (note, added_at, source_url)."""
    if p.get("note") and not p.get("notes"):
        p["notes"] = p["note"]
    if p.get("added_at") and not p.get("added"):
        p["added"] = p["added_at"]
    if p.get("source_url") and not p.get("video_url"):
        p["video_url"] = p["source_url"]
    return p


def load_wishlist() -> dict[str, Any]:
    if not WISHLIST_PAINTS_PATH.exists():
        return {"paints": [], "unsorted_photos": []}
    data = yaml.safe_load(WISHLIST_PAINTS_PATH.read_text(encoding="utf-8")) or {}
    data.setdefault("paints", [])
    data.setdefault("unsorted_photos", [])
    data["paints"] = [_normalize_wishlist_entry(p) for p in (data["paints"] or []) if p and p.get("name")]
    data["unsorted_photos"] = list(data["unsorted_photos"] or [])
    return data


WISHLIST_HEADER_RE = re.compile(r"\A((?:#[^\n]*\n|\s*\n)*)")


def save_wishlist(data: dict[str, Any]) -> None:
    """Rewrite wishlist_paints.yaml, keeping the leading comment block."""
    header = ""
    if WISHLIST_PAINTS_PATH.exists():
        m = WISHLIST_HEADER_RE.match(WISHLIST_PAINTS_PATH.read_text(encoding="utf-8"))
        header = m.group(1) if m else ""
    body = yaml.safe_dump(
        {"paints": data.get("paints") or []}, allow_unicode=True, sort_keys=False, width=1000
    )
    tail = yaml.safe_dump(
        {"unsorted_photos": data.get("unsorted_photos") or []}, allow_unicode=True, sort_keys=False, width=1000
    )
    text = header + body + "\n# Photos importées mais pas encore rattachées à une peinture précise.\n" + tail
    WISHLIST_PAINTS_PATH.write_text(text, encoding="utf-8")


# --------------------------------------------------------------------------- helpers


def norm_hex(value: Any) -> str | None:
    if value is None:
        return None
    h = str(value).strip().upper().lstrip("#")
    if re.fullmatch(r"[0-9A-F]{6}", h):
        return h
    if re.fullmatch(r"[0-9A-F]{3}", h):
        return "".join(c * 2 for c in h)
    return None


_DB: PaintDB | None = None


def db() -> PaintDB:
    global _DB
    if _DB is None:
        _DB = load_paint_db()
    return _DB


def lookup_db(brand: str | None, name: str):
    d = db()
    hit = d.lookup(brand, name)
    if hit:
        return hit
    n = normalize(name)
    b = normalize(brand) if brand else None
    for p in d.paints:
        if n in (normalize(a) for a in p.aliases):
            if not b or b in normalize(p.brand) or normalize(p.brand) in b:
                return p
    return None


def paint_key(brand: str | None, name: str | None) -> str:
    """Canonical key shared by videos, owned list and paints_db."""
    name = name or ""
    entry = lookup_db(brand, name) if name else None
    if entry:
        return f"{normalize(entry.brand)}|{normalize(entry.name)}"
    return f"{normalize(brand or '?')}|{normalize(name)}"


def slug_ascii(text: str) -> str:
    t = normalize(text).replace("'", "").replace(".", "-").replace("#", "")
    t = re.sub(r"[^a-z0-9]+", "-", t).strip("-")
    return t or "peinture"


_UNSAFE = re.compile(r'[\\/:*?"<>|#\[\]^]+')


def owned_stem(brand: str | None, name: str) -> str:
    raw = f"{brand} - {name}" if brand else name
    stem = re.sub(r"\s+", " ", _UNSAFE.sub(" ", raw)).strip(" .")
    return stem[:120] or "Peinture"


def vault_rel(path: Path) -> str:
    return path.resolve().relative_to(VAULT_ROOT.resolve()).as_posix()


def table_cell(text: Any) -> str:
    """Escape pipes inside wikilinks so Obsidian tables keep their columns."""
    s = str(text if text is not None else "—")
    s = re.sub(
        r"\[\[([^\]]*)\]\]",
        lambda m: "[[" + m.group(1).replace("\\|", "|").replace("|", "\\|") + "]]",
        s,
    )
    return s.replace("\n", " ")


def table_row(cells: list[Any]) -> str:
    return "| " + " | ".join(table_cell(c) for c in cells) + " |"


def swatch_html(hexv: str | None, size: str = "1em") -> str:
    if not hexv:
        return "—"
    return (
        f'<span style="display:inline-block;width:{size};height:{size};background:#{hexv};'
        f'border:1px solid #555;vertical-align:middle;border-radius:2px;" title="#{hexv}"></span>'
    )


# --------------------------------------------------------------------------- colour math


def _lin(c: float) -> float:
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def oklch(hexv: str) -> tuple[float, float, float]:
    r, g, b = (_lin(int(hexv[i : i + 2], 16) / 255) for i in (0, 2, 4))
    l_ = (0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b) ** (1 / 3)
    m_ = (0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b) ** (1 / 3)
    s_ = (0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b) ** (1 / 3)
    L = 0.2104542553 * l_ + 0.7936177850 * m_ - 0.0040720468 * s_
    a = 1.9779984951 * l_ - 2.4285922050 * m_ + 0.4505937099 * s_
    bb = 0.0259040371 * l_ + 0.7827717662 * m_ - 0.8086757660 * s_
    C = math.hypot(a, bb)
    h = math.degrees(math.atan2(bb, a)) % 360
    return L, C, h


def text_on(hexv: str) -> str:
    L, _, _ = oklch(hexv)
    return "#111111" if L > 0.66 else "#FFFFFF"


# --------------------------------------------------------------------------- catalogue


def _video_paints(doc: dict[str, Any]) -> list[dict[str, Any]]:
    out = list(doc.get("paints") or [])
    for piece in doc.get("pieces") or []:
        out.extend(piece.get("paints") or [])
    return out


class Context:
    """Everything the renderers need about paints, owned status and videos."""

    def __init__(self, docs: list[dict[str, Any]]):
        self.cfg = load_nuancier_cfg()
        self.owned_data = load_owned()
        self.wishlist_data = load_wishlist()
        self.items: dict[str, dict[str, Any]] = {}
        excluded = set(self.cfg.get("exclude_types") or [])

        for e in db().paints:
            key = f"{normalize(e.brand)}|{normalize(e.name)}"
            self.items[key] = {
                "key": key, "brand": e.brand, "name": e.name, "type": e.type, "code": e.code,
                "range": e.range, "hex": norm_hex(e.hex), "hex_source": "db" if e.hex else None,
                "in_db": True, "owned": None, "wishlist": None, "videos": [],
                "wheel_group_explicit": e.wheel_group, "airbrush_flag": e.airbrush,
            }

        for doc in docs:
            for p in _video_paints(doc):
                if not p.get("name"):
                    continue
                key = paint_key(p.get("brand"), p.get("name"))
                it = self.items.get(key)
                if it is None:
                    it = self.items[key] = {
                        "key": key, "brand": p.get("brand"), "name": p.get("name"),
                        "type": p.get("type") or "Acrylique", "code": p.get("code"), "range": None,
                        "hex": norm_hex(p.get("hex")), "hex_source": "video" if norm_hex(p.get("hex")) else None,
                        "in_db": False, "owned": None, "wishlist": None, "videos": [],
                        "wheel_group_explicit": None, "airbrush_flag": False,
                    }
                if not it["hex"] and norm_hex(p.get("hex")):
                    it["hex"], it["hex_source"] = norm_hex(p.get("hex")), "video"
                if all(v["video_id"] != doc["video_id"] for v in it["videos"]):
                    it["videos"].append(doc)

        for o in self.owned_data["paints"]:
            key = paint_key(o.get("brand"), o.get("name"))
            it = self.items.get(key)
            ohex = norm_hex(o.get("hex"))
            if it is None:
                it = self.items[key] = {
                    "key": key, "brand": o.get("brand"), "name": o.get("name"),
                    "type": o.get("type") or "Acrylique", "code": o.get("code"), "range": None,
                    "hex": ohex, "hex_source": (o.get("hex_source") or "manuel") if ohex else None,
                    "in_db": False, "owned": None, "wishlist": None, "videos": [],
                        "wheel_group_explicit": None, "airbrush_flag": False,
                }
            elif ohex and (o.get("hex_source") == "manuel" or not it["hex"]):
                it["hex"], it["hex_source"] = ohex, o.get("hex_source") or "manuel"
            if o.get("type") and not it.get("in_db"):
                it["type"] = o["type"]
            if o.get("code") and not it.get("code"):
                it["code"] = o["code"]
            it["owned"] = o

        for w in self.wishlist_data["paints"]:
            key = paint_key(w.get("brand"), w.get("name"))
            it = self.items.get(key)
            whex = norm_hex(w.get("hex"))
            if it is None:
                it = self.items[key] = {
                    "key": key, "brand": w.get("brand"), "name": w.get("name"),
                    "type": w.get("type") or "Acrylique", "code": w.get("code"), "range": None,
                    "hex": whex, "hex_source": (w.get("hex_source") or "manuel") if whex else None,
                    "in_db": False, "owned": None, "wishlist": None, "videos": [],
                        "wheel_group_explicit": None, "airbrush_flag": False,
                }
            elif whex and (w.get("hex_source") == "manuel" or not it["hex"]):
                it["hex"], it["hex_source"] = whex, w.get("hex_source") or "manuel"
            if w.get("type") and not it.get("in_db"):
                it["type"] = w["type"]
            if w.get("code") and not it.get("code"):
                it["code"] = w["code"]
            it["wishlist"] = w

        used_ids: set[str] = set()
        used_stems: set[str] = set()
        used_wish_stems: set[str] = set()
        for it in sorted(self.items.values(), key=lambda i: i["key"]):
            base = slug_ascii(f"{it.get('brand') or ''} {it['name']}")
            sid, n = base, 2
            while sid in used_ids:
                sid, n = f"{base}-{n}", n + 1
            used_ids.add(sid)
            it["id"] = sid
            it["excluded"] = it.get("type") in excluded
            if it["owned"] is not None:
                stem, n = owned_stem(it.get("brand"), it["name"]), 2
                while stem.lower() in used_stems:
                    stem, n = f"{owned_stem(it.get('brand'), it['name'])} ({n})", n + 1
                used_stems.add(stem.lower())
                it["owned_stem"] = stem
            if it["wishlist"] is not None:
                stem, n = owned_stem(it.get("brand"), it["name"]), 2
                while stem.lower() in used_wish_stems:
                    stem, n = f"{owned_stem(it.get('brand'), it['name'])} ({n})", n + 1
                used_wish_stems.add(stem.lower())
                it["wishlist_stem"] = stem
            it["wheel_group"] = infer_wheel_group(
                it.get("brand"), it.get("type"), it.get("range"),
                explicit=it.get("wheel_group_explicit"),
                airbrush=it.get("airbrush_flag"),
            )

    # -- views
    def wheel_items(self, flt: str, group: str | None = None) -> list[dict[str, Any]]:
        out = []
        for it in self.items.values():
            if it["excluded"]:
                continue
            if flt == "possedees" and it["owned"] is None:
                continue
            if flt == "pas-possedees" and it["owned"] is not None:
                continue
            if flt == "vues" and not it["videos"]:
                continue
            if flt == "a-acheter" and it["wishlist"] is None:
                continue
            if group and group not in (None, "", "tous") and it.get("wheel_group") != group:
                continue
            out.append(it)
        return sorted(out, key=lambda i: (normalize(i.get("brand") or "~"), normalize(i["name"])))

    def owned_items(self) -> list[dict[str, Any]]:
        return sorted(
            (i for i in self.items.values() if i["owned"] is not None),
            key=lambda i: (normalize(i.get("brand") or "~"), normalize(i["name"])),
        )

    def owned_link(self, brand: str | None, name: str | None, label: str = "✅") -> str:
        if not name:
            return ""
        it = self.items.get(paint_key(brand, name))
        if it and it["owned"] is not None:
            return f"[[Paints/Owned/{it['owned_stem']}|{label}]]"
        return ""

    def owned_usages(self) -> list[dict[str, Any]]:
        """Pseudo-usages so By-Hex / By-Type notes also list owned paints."""
        return [
            {"brand": i.get("brand"), "name": i["name"], "type": i.get("type") or "Acrylique",
             "hex": i.get("hex"), "code": i.get("code"), "video": None}
            for i in self.owned_items()
        ]

    def wishlist_items(self) -> list[dict[str, Any]]:
        return sorted(
            (i for i in self.items.values() if i["wishlist"] is not None),
            key=lambda i: (normalize(i.get("brand") or "~"), normalize(i["name"])),
        )

    def wishlist_link(self, brand: str | None, name: str | None, label: str = "🛒") -> str:
        if not name:
            return ""
        it = self.items.get(paint_key(brand, name))
        if it and it["wishlist"] is not None:
            return f"[[Paints/Wishlist/{it['wishlist_stem']}|{label}]]"
        return ""

    def wishlist_usages(self) -> list[dict[str, Any]]:
        """Pseudo-usages so By-Hex / By-Type notes also list wishlist paints."""
        return [
            {"brand": i.get("brand"), "name": i["name"], "type": i.get("type") or "Acrylique",
             "hex": i.get("hex"), "code": i.get("code"), "video": None}
            for i in self.wishlist_items()
        ]


# --------------------------------------------------------------------------- wheel layout


RING_T = 96      # ring thickness
RING_GAP = 6
R0 = 66          # radius of the centre disc
MIN_ARC = 17.0   # px of arc per segment at the label's inner end
NEUTRAL_C = 0.035
HUE_OFFSET = 29  # OKLCH hue of red → top of the wheel


def _spread(targets: list[float], w: float) -> list[float]:
    """Place segments of width w (deg) near their target angles without overlap."""
    n = len(targets)
    if n == 0:
        return []
    order = sorted(range(n), key=lambda i: targets[i])
    t = [targets[i] for i in order]
    if n * w >= 360 - 1e-6:
        w = 360 / n
        off = math.degrees(math.atan2(
            sum(math.sin(math.radians(t[i] - i * w)) for i in range(n)),
            sum(math.cos(math.radians(t[i] - i * w)) for i in range(n)),
        ))
        pos = [(off + i * w) % 360 for i in range(n)]
    else:
        pos = list(t)
        for _ in range(3000):
            moved = False
            for i in range(n):
                j = i + 1
                if j < n:
                    gap = pos[j] - pos[i]
                else:
                    if n == 1:
                        break
                    j, gap = 0, pos[0] + 360 - pos[i]
                if gap < w - 1e-6:
                    d = (w - gap) / 2
                    pos[i] -= d
                    pos[j] += d
                    moved = True
            if not moved:
                break
        pos = [p % 360 for p in pos]
    out = [0.0] * n
    for k, i in enumerate(order):
        out[i] = pos[k]
    return out


def layout_rings(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Return rings (inside → out): neutrals, then chromatic dark / mid / light."""
    placed = [i for i in items if i.get("hex")]
    neutrals, bands = [], {"foncé": [], "moyen": [], "clair": []}
    for it in placed:
        L, C, h = oklch(it["hex"])
        it["_L"], it["_C"], it["_h"] = L, C, h
        if C < NEUTRAL_C:
            neutrals.append(it)
        elif L < 0.5:
            bands["foncé"].append(it)
        elif L < 0.7:
            bands["moyen"].append(it)
        else:
            bands["clair"].append(it)

    def chunks(group: list[dict[str, Any]], rin: float) -> list[dict[str, Any]]:
        """Take the next ring's worth of items so every hex label keeps >= MIN_ARC px."""
        cap = max(6, int(2 * math.pi * (rin + 14) / MIN_ARC))
        if len(group) <= cap:
            return group
        k = math.ceil(len(group) / cap)
        return group[: math.ceil(len(group) / k)]

    rings: list[dict[str, Any]] = []
    rin = R0 + 8

    def add_ring(kind: str, sub: list[dict[str, Any]], neutral: bool) -> None:
        nonlocal rin
        n = len(sub)
        w = min(360 / n, 24)
        if neutral:
            start = 0 if n * w >= 360 - 1e-6 else -(n * w) / 2 + w / 2
            entries = [(it, start + i * w, w) for i, it in enumerate(sub)]
        else:
            angles = _spread([(it["_h"] - HUE_OFFSET) % 360 for it in sub], w)
            entries = list(zip(sub, angles, [w] * n))
        rings.append({"kind": kind, "items": entries, "rin": rin, "rout": rin + RING_T})
        rin += RING_T + RING_GAP

    rest = sorted(neutrals, key=lambda i: i["_L"])
    while rest:
        sub = chunks(rest, rin)
        rest = rest[len(sub):]
        add_ring("neutres", sub, True)
    for name in ("foncé", "moyen", "clair"):
        rest = sorted(bands[name], key=lambda i: i["_L"])
        while rest:
            sub = chunks(rest, rin)
            rest = rest[len(sub):]
            add_ring(name, sub, False)
    return rings


def _pt(cx: float, cy: float, r: float, deg: float) -> tuple[float, float]:
    a = math.radians(deg)
    return cx + r * math.sin(a), cy - r * math.cos(a)


def _wedge(cx, cy, rin, rout, a0, a1) -> str:
    if a1 - a0 >= 359.99:
        # full ring: two half arcs
        p = []
        for r, sweep in ((rout, 1), (rin, 0)):
            x0, y0 = _pt(cx, cy, r, 0)
            x1, y1 = _pt(cx, cy, r, 180)
            p.append(f"M{x0:.2f},{y0:.2f}A{r},{r} 0 1 {sweep} {x1:.2f},{y1:.2f}A{r},{r} 0 1 {sweep} {x0:.2f},{y0:.2f}Z")
        return "".join(p)
    large = 1 if (a1 - a0) > 180 else 0
    x0, y0 = _pt(cx, cy, rout, a0)
    x1, y1 = _pt(cx, cy, rout, a1)
    x2, y2 = _pt(cx, cy, rin, a1)
    x3, y3 = _pt(cx, cy, rin, a0)
    return (
        f"M{x0:.2f},{y0:.2f}A{rout},{rout} 0 {large} 1 {x1:.2f},{y1:.2f}"
        f"L{x2:.2f},{y2:.2f}A{rin},{rin} 0 {large} 0 {x3:.2f},{y3:.2f}Z"
    )


def _esc(s: Any) -> str:
    return html.escape(str(s if s is not None else ""), quote=True)


def paint_label(it: dict[str, Any]) -> str:
    return " ".join(x for x in (it.get("brand") or "", it["name"]) if x).strip()


def wheel_svg(items: list[dict[str, Any]], title: str, empty_msg: str, interactive: bool = False,
              mark_owned: bool = True) -> str:
    rings = layout_rings(items)
    rmax = rings[-1]["rout"] if rings else R0 + 8 + RING_T
    pad, head = 24, 92
    size = max(2 * (rmax + pad), 780)
    cx, cy = size / 2, head + rmax + pad
    height = cy + rmax + pad + 34
    font = "ui-monospace,SFMono-Regular,Menlo,Consolas,'DejaVu Sans Mono',monospace"
    sans = "-apple-system,'Segoe UI',Roboto,'DejaVu Sans',Arial,sans-serif"
    out = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {size:.0f} {height:.0f}" '
        f'width="{size:.0f}" height="{height:.0f}" role="img" aria-label="{_esc(title)}">',
        f"<title>{_esc(title)}</title>",
        f'<rect x="0" y="0" width="{size:.0f}" height="{height:.0f}" rx="28" fill="#17171c"/>',
        f'<text x="{cx:.1f}" y="44" fill="#f2f2f2" font-family="{sans}" font-size="28" '
        f'font-weight="700" text-anchor="middle">{_esc(title)}</text>',
        f'<text x="{cx:.1f}" y="74" fill="#a8a8b3" font-family="{sans}" font-size="15" text-anchor="middle">'
        f"rangé par teinte (sens horaire depuis le rouge) · anneaux : neutres au centre → foncé → moyen → clair"
        f"{' · ● = possédée' if mark_owned else ''}</text>",
        f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{rmax + 10:.1f}" fill="#0f0f13"/>',
    ]
    for ring in rings:
        rm0 = (ring["rin"] + ring["rout"]) / 2
        out.append(
            f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{rm0:.1f}" fill="none" stroke="#1d1d24" '
            f'stroke-width="{RING_T:.0f}"/>'
        )
    for ring in rings:
        rin, rout = ring["rin"], ring["rout"]
        rm = (rin + rout) / 2
        min_w = min(w for _, _, w in ring["items"])
        arc_px = 2 * math.pi * (rin + 14) * min_w / 360
        fs = max(7.0, min(15.0, arc_px * 0.62, (RING_T - 14) / (7 * 0.62)))
        for it, ang, w in ring["items"]:
            a0, a1 = ang - w / 2, ang + w / 2
            hexv = it["hex"]
            seg = []
            tip = f"{paint_label(it)} — #{hexv}"
            if it["owned"] is not None:
                tip += " — possédée"
            if it["videos"]:
                tip += f" — vue dans {len(it['videos'])} vidéo(s)"
            seg.append(f"<title>{_esc(tip)}</title>")
            seg.append(
                f'<path d="{_wedge(cx, cy, rin, rout, a0, a1)}" fill="#{hexv}" stroke="#0f0f13" stroke-width="1.4"/>'
            )
            rot = ang - 90 if ang % 360 <= 180 else ang + 90
            if w >= 359.99:
                tx, ty, rot = cx, cy - rm, 0
            else:
                tx, ty = _pt(cx, cy, rm, ang)
            seg.append(
                f'<text x="{tx:.2f}" y="{ty:.2f}" transform="rotate({rot:.2f} {tx:.2f} {ty:.2f})" '
                f'fill="{text_on(hexv)}" font-family="{font}" font-size="{fs:.1f}" font-weight="600" '
                f'text-anchor="middle" dominant-baseline="central">#{hexv}</text>'
            )
            if mark_owned and it["owned"] is not None:
                ox, oy = _pt(cx, cy, rout - 7, ang)
                seg.append(
                    f'<circle cx="{ox:.2f}" cy="{oy:.2f}" r="4.2" fill="{text_on(hexv)}" stroke="#{hexv}" stroke-width="1"/>'
                )
            body = "".join(seg)
            if interactive:
                out.append(f'<a href="#p-{it["id"]}" class="seg" data-id="{it["id"]}">{body}</a>')
            else:
                out.append(f"<g>{body}</g>")
    n = len([i for i in items if i.get("hex")])
    if n:
        out.append(
            f'<text x="{cx:.1f}" y="{cy - 6:.1f}" fill="#f2f2f2" font-family="{sans}" font-size="30" '
            f'font-weight="700" text-anchor="middle">{n}</text>'
            f'<text x="{cx:.1f}" y="{cy + 20:.1f}" fill="#a8a8b3" font-family="{sans}" font-size="14" '
            f'text-anchor="middle">{"placée" if n == 1 else "placées"}</text>'
        )
    else:
        out.append(
            f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{R0 + 8 + RING_T:.1f}" fill="none" stroke="#3a3a44" '
            f'stroke-width="2" stroke-dasharray="8 8"/>'
            f'<text x="{cx:.1f}" y="{cy + 6:.1f}" fill="#c9c9d3" font-family="{sans}" font-size="17" '
            f'text-anchor="middle">{_esc(empty_msg)}</text>'
        )
    missing = len(items) - n
    foot = "Hex approximatifs (référence communautaire)"
    if missing:
        foot = f"{missing} sans hex (non placée(s)) · " + foot
    out.append(
        f'<text x="{cx:.1f}" y="{height - 22:.1f}" fill="#8a8a96" font-family="{sans}" font-size="13" '
        f'text-anchor="middle">{_esc(foot)}</text>'
    )
    out.append("</svg>")
    return "\n".join(out)


# --------------------------------------------------------------------------- notes


def _video_link(doc: dict[str, Any]) -> str:
    from render import video_wikilink

    return video_wikilink(doc)


def _hex_cell(it: dict[str, Any], hex_notes: set[str]) -> str:
    h = it.get("hex")
    if not h:
        return "—"
    if h in hex_notes:
        return f"[[Paints/By-Hex/{h}|#{h}]]"
    return f"`#{h}`"


def _type_cell(it: dict[str, Any], type_notes: set[str]) -> str:
    from render import TYPE_TITLES

    t = it.get("type") or "—"
    if t in type_notes:
        return f"[[Paints/By-Type/{t}|{TYPE_TITLES.get(t, t)}]]"
    return TYPE_TITLES.get(t, t)


def _write_with_user_tail(path: Path, head: str, generated: str) -> None:
    tail = USER_TAIL_DEFAULT
    if path.exists():
        cur = path.read_text(encoding="utf-8")
        if GENERATED_END in cur:
            tail = cur.split(GENERATED_END, 1)[1]
    text = f"{head.rstrip()}\n\n{GENERATED_START}\n{generated.rstrip()}\n{GENERATED_END}{tail}"
    path.write_text(text if text.endswith("\n") else text + "\n", encoding="utf-8")


def _has_user_text(path: Path) -> bool:
    cur = path.read_text(encoding="utf-8")
    if GENERATED_END not in cur:
        return True
    return cur.split(GENERATED_END, 1)[1].strip() not in ("", "## Mes notes")


def _photo_paths(o: dict[str, Any]) -> list[str]:
    ph = o.get("photos") or ([] if not o.get("photo") else [o["photo"]])
    return [p for p in ph if (VAULT_ROOT / p).is_file()]


def write_owned_notes(ctx: Context, hex_notes: set[str], type_notes: set[str]) -> None:
    from render import frontmatter

    OWNED_DIR.mkdir(parents=True, exist_ok=True)
    OWNED_ATTACHMENTS_DIR.mkdir(parents=True, exist_ok=True)
    wanted = {OWNED_INDEX}
    for it in ctx.owned_items():
        o = it["owned"]
        path = OWNED_DIR / f"{it['owned_stem']}.md"
        wanted.add(path)
        photos = _photo_paths(o)
        fm = {
            "title": paint_label(it),
            "brand": it.get("brand"),
            "name": it["name"],
            "type": it.get("type"),
            "code": it.get("code"),
            "hex": f"#{it['hex']}" if it.get("hex") else None,
            "hex_source": it.get("hex_source"),
            "owned": True,
            "photo": f"[[{photos[0]}]]" if photos else None,
            "cover": f"[[{photos[0]}]]" if photos else None,
            "videos": len(it["videos"]),
            "added": str(o.get("added") or ""),
            "generated": True,
            "tags": ["paint", "owned"],
        }
        head = "\n".join([
            frontmatter(fm), "", f"# {it['name']}" + (f" — {it['brand']}" if it.get("brand") else ""), "",
            "← [[Paints/Owned/Index|Peintures possédées]] · [[Paints/Nuancier|Nuancier]] · [[Paints/Index|Peintures]]",
        ])
        g = []
        for p in photos:
            g += [f"![[{p}|360]]", ""]
        if not photos:
            g += ["_Pas encore de photo._", ""]
        g += [f"- **Marque :** {it.get('brand') or '—'}", f"- **Nom :** {it['name']}",
              f"- **Type :** {_type_cell(it, type_notes)}"]
        if it.get("code"):
            g.append(f"- **Référence :** `{it['code']}`")
        if it.get("hex"):
            g.append(f"- **Hex :** {swatch_html(it['hex'])} {_hex_cell(it, hex_notes)} "
                     f"_(source : {HEX_SOURCE_LABELS.get(it.get('hex_source'), it.get('hex_source'))})_")
        else:
            g.append("- **Hex :** inconnu (ajoute `hex:` dans `Technical/config/owned_paints.yaml`)")
        if o.get("notes"):
            g.append(f"- **Notes :** {o['notes']}")
        g += ["", "## Vue dans les vidéos", ""]
        if it["videos"]:
            g += [f"- {_video_link(d)}" for d in it["videos"]]
        else:
            g.append("_Pas encore vue dans une vidéo du coffre._")
        _write_with_user_tail(path, head, "\n".join(g))
    for path in OWNED_DIR.glob("*.md"):
        if path not in wanted:
            if _has_user_text(path):
                print(f"⚠ {path.name} n'est plus dans owned_paints.yaml mais contient des notes perso : conservé.")
            else:
                path.unlink()

    # Index
    items = ctx.owned_items()
    head = "\n".join([
        frontmatter({"title": "Peintures possédées", "tags": ["index", "paints", "owned"]}), "",
        "# Peintures possédées", "",
        "← [[Home|Accueil]] · [[Paints/Index|Peintures]] · [[Paints/Nuancier|Nuancier]]",
    ])
    g = [
        f"**{len(items)}** peinture(s) possédée(s). Chaque peinture a sa fiche dans ce dossier, "
        "avec sa photo (dossier `attachments/`), son hex et les vidéos où elle apparaît.",
        "",
    ]
    if items:
        g += [table_row(["Photo", "Swatch", "Marque", "Nom", "Type", "Hex", "Vidéos"]),
              "| --- | --- | --- | --- | --- | --- | --- |"]
        for it in items:
            photos = _photo_paths(it["owned"])
            img = f"![[{photos[0]}|80]]" if photos else "—"
            g.append(table_row([
                img, swatch_html(it.get("hex")), it.get("brand") or "—",
                f"[[Paints/Owned/{it['owned_stem']}|{it['name']}]]", _type_cell(it, type_notes),
                _hex_cell(it, hex_notes), len(it["videos"]) or "—",
            ]))
        g.append("")
    else:
        g += ["_Aucune peinture possédée pour l'instant. Envoie une photo du pot avec sa marque et son nom._", ""]
    unsorted = [p for p in ctx.owned_data["unsorted_photos"] if (VAULT_ROOT / p).is_file()]
    if unsorted:
        g += ["## Photos à identifier", "", "Photos importées, pas encore rattachées à une peinture.", ""]
        g += [f"![[{p}|240]]" for p in unsorted]
        g.append("")
    g += [
        "## Comment ça marche", "",
        "- La liste fait foi dans `Technical/config/owned_paints.yaml` (éditable à la main).",
        "- Les photos sont redimensionnées (1600 px max, JPEG) et copiées dans `Paints/Owned/attachments/`.",
        "- Les fiches de ce dossier sont régénérées automatiquement : écris tes remarques "
        "**sous** « Mes notes » dans une fiche, elles sont conservées.",
        "- Le hex vient de la base `paints_db.yaml` quand la peinture y est (approximatif). "
        "Une valeur prise sur la photo est marquée « photo » : peu fiable (lumière, étiquette).",
    ]
    _write_with_user_tail(OWNED_INDEX, head, "\n".join(g))


def _wishlist_video_md(w: dict[str, Any]) -> list[str]:
    url = (w.get("video_url") or w.get("source_url") or "").strip()
    if not url:
        return []
    thumb = w.get("video_thumbnail")
    has_thumb = bool(thumb and (VAULT_ROOT / thumb).is_file())
    label = f"[Vidéo YouTube]({url})"
    if not has_thumb:
        label += " (vidéo privée)"
    lines = [f"- **Vidéo :** {label}", ""]
    if has_thumb:
        lines += [f"![[{thumb}|320]]", ""]
    return lines


def write_wishlist_notes(ctx: Context, hex_notes: set[str], type_notes: set[str]) -> None:
    from render import frontmatter

    WISHLIST_DIR.mkdir(parents=True, exist_ok=True)
    WISHLIST_ATTACHMENTS_DIR.mkdir(parents=True, exist_ok=True)
    wanted = {WISHLIST_INDEX}
    for it in ctx.wishlist_items():
        w = it["wishlist"]
        path = WISHLIST_DIR / f"{it['wishlist_stem']}.md"
        wanted.add(path)
        photos = _photo_paths(w)
        fm = {
            "title": paint_label(it),
            "brand": it.get("brand"),
            "name": it["name"],
            "type": it.get("type"),
            "code": it.get("code"),
            "hex": f"#{it['hex']}" if it.get("hex") else None,
            "hex_source": it.get("hex_source"),
            "wishlist": True,
            "photo": f"[[{photos[0]}]]" if photos else None,
            "cover": f"[[{photos[0]}]]" if photos else (f"[[{w['video_thumbnail']}]]" if w.get("video_thumbnail") and (VAULT_ROOT / w["video_thumbnail"]).is_file() else None),
            "video_url": w.get("video_url") or w.get("source_url") or None,
            "videos": len(it["videos"]),
            "added": str(w.get("added") or w.get("added_at") or ""),
            "generated": True,
            "tags": ["paint", "wishlist"],
        }
        head = "\n".join([
            frontmatter(fm), "", f"# {it['name']}" + (f" — {it['brand']}" if it.get("brand") else ""), "",
            "← [[Paints/Wishlist/Index|Peintures à acheter]] · [[Paints/Nuancier|Nuancier]] · [[Paints/Index|Peintures]]",
        ])
        g = []
        for ph in photos:
            g += [f"![[{ph}|360]]", ""]
        if not photos:
            g += ["_Pas encore de photo du pot._", ""]
        g += [f"- **Marque :** {it.get('brand') or '—'}", f"- **Nom :** {it['name']}",
              f"- **Type :** {_type_cell(it, type_notes)}"]
        if it.get("code"):
            g.append(f"- **Référence :** `{it['code']}`")
        if it.get("hex"):
            g.append(f"- **Hex :** {swatch_html(it['hex'])} {_hex_cell(it, hex_notes)} "
                     f"_(source : {HEX_SOURCE_LABELS.get(it.get('hex_source'), it.get('hex_source'))})_")
        else:
            g.append("- **Hex :** inconnu (ajoute `hex:` dans `Technical/config/wishlist_paints.yaml`)")
        if w.get("source"):
            g.append(f"- **Source :** {w['source']}")
        notes = w.get("notes") or w.get("note")
        if notes:
            g.append(f"- **Notes :** {notes}")
        g += [""] + _wishlist_video_md(w)
        g += ["## Vue dans les vidéos du coffre", ""]
        if it["videos"]:
            g += [f"- {_video_link(d)}" for d in it["videos"]]
        else:
            g.append("_Pas encore vue dans une vidéo indexée du coffre._")
        _write_with_user_tail(path, head, "\n".join(g))
    for path in WISHLIST_DIR.glob("*.md"):
        if path not in wanted:
            if _has_user_text(path):
                print(f"⚠ {path.name} n'est plus dans wishlist_paints.yaml mais contient des notes perso : conservé.")
            else:
                path.unlink()

    items = ctx.wishlist_items()
    head = "\n".join([
        frontmatter({"title": "Peintures à acheter", "tags": ["index", "paints", "wishlist"]}), "",
        "# Peintures à acheter", "",
        "← [[Home|Accueil]] · [[Paints/Index|Peintures]] · [[Paints/Nuancier|Nuancier]] · [[Paints/Owned/Index|Possédées]]",
    ])
    g = [
        f"**{len(items)}** peinture(s) à acheter. Chaque peinture a sa fiche dans ce dossier, "
        "avec sa photo (dossier `attachments/`), son hex, tes notes et le lien vidéo le cas échéant.",
        "",
        "[[Paints/Nuancier#À acheter|Nuancier — À acheter]]",
        "",
        "![[Paints/attachments/nuancier-a-acheter.svg]]",
        "",
    ]
    if items:
        g += [table_row(["Photo", "Swatch", "Marque", "Nom", "Type", "Hex", "Notes", "Vidéo"]),
              "| --- | --- | --- | --- | --- | --- | --- | --- |"]
        for it in items:
            w = it["wishlist"]
            photos = _photo_paths(w)
            img = f"![[{photos[0]}|80]]" if photos else "—"
            notes = (w.get("notes") or w.get("note") or "").replace("|", "—").strip() or "—"
            url = (w.get("video_url") or w.get("source_url") or "").strip()
            thumb = w.get("video_thumbnail")
            has_thumb = bool(thumb and (VAULT_ROOT / thumb).is_file())
            if url and has_thumb:
                video_cell = f"[YouTube]({url})"
            elif url:
                video_cell = f"[YouTube]({url}) (vidéo privée)"
            else:
                video_cell = "—"
            g.append(table_row([
                img, swatch_html(it.get("hex")), it.get("brand") or "—",
                f"[[Paints/Wishlist/{it['wishlist_stem']}|{it['name']}]]", _type_cell(it, type_notes),
                _hex_cell(it, hex_notes), notes, video_cell,
            ]))
        g.append("")
    else:
        g += ["_Aucune peinture à acheter pour l'instant._", ""]
    unsorted = [ph for ph in ctx.wishlist_data["unsorted_photos"] if (VAULT_ROOT / ph).is_file()]
    if unsorted:
        g += ["## Photos à identifier", "", "Photos importées, pas encore rattachées à une peinture.", ""]
        g += [f"![[{ph}|240]]" for ph in unsorted]
        g.append("")
    g += [
        "## Comment ça marche", "",
        "- La liste fait foi dans `Technical/config/wishlist_paints.yaml` (éditable à la main).",
        "- Les photos sont redimensionnées (1600 px max, JPEG) et copiées dans `Paints/Wishlist/attachments/`.",
        "- Les fiches de ce dossier sont régénérées automatiquement : écris tes remarques "
        "**sous** « Mes notes » dans une fiche, elles sont conservées.",
        "- Un lien YouTube (`video_url`) s'affiche sur la fiche. Si une vraie miniature peut être "
        "téléchargée, elle est embarquée ; le placeholder gris 120×90 de YouTube (vidéo privée) est ignoré.",
        "- Le hex vient de la base `paints_db.yaml` quand la peinture y est (approximatif).",
        "- La roue ci-dessus et le filtre « À acheter » du [[Paints/Nuancier|nuancier]] sont régénérés "
        "à chaque `ingest --render-only` ou `add_wishlist`.",
    ]
    _write_with_user_tail(WISHLIST_INDEX, head, "\n".join(g))


def _paint_table(ctx: Context, items: list[dict[str, Any]], hex_notes, type_notes) -> list[str]:
    if not items:
        return ["_Aucune peinture._", ""]
    rows = [table_row(["Swatch", "Hex", "Marque", "Nom", "Type", "Possédée", "À acheter", "Vidéos"]),
            "| --- | --- | --- | --- | --- | --- | --- | --- |"]

    def sort_key(i):
        if not i.get("hex"):
            return (9, 0, 0)
        L, C, h = oklch(i["hex"])
        return (0, 0, L) if C < NEUTRAL_C else (1, (h - HUE_OFFSET) % 360, L)

    for it in sorted(items, key=sort_key):
        owned = f"[[Paints/Owned/{it['owned_stem']}|✅]]" if it["owned"] is not None else ""
        wish = f"[[Paints/Wishlist/{it['wishlist_stem']}|🛒]]" if it["wishlist"] is not None else ""
        vids = ", ".join(_video_link(d) for d in it["videos"]) or "—"
        rows.append(table_row([swatch_html(it.get("hex")), _hex_cell(it, hex_notes), it.get("brand") or "—",
                               it["name"], _type_cell(it, type_notes), owned, wish, vids]))
    rows.append("")
    return rows


def _combo_empty_msg(flt: str, group: str) -> str:
    return (
        f"Aucune peinture dans cette combinaison "
        f"({dict(FILTERS)[flt]} + {WHEEL_GROUP_LABEL[group]})"
    )


def _counts_line(items: list[dict[str, Any]], groups: list[str]) -> str:
    n = len(items)
    noun = "peinture" if n == 1 else "peintures"
    bits = [
        f"{WHEEL_GROUP_LABEL[g]} {sum(1 for i in items if i.get('wheel_group') == g)}"
        for g in groups
    ]
    return f"{n} {noun} — " + " · ".join(bits) + "."


def _append_table(
    lines: list[str],
    items: list[dict[str, Any]],
    ctx: "Context",
    hex_notes: set[str],
    type_notes: set[str],
    collapse: bool,
) -> None:
    if not items:
        return
    table = _paint_table(ctx, items, hex_notes, type_notes)
    if collapse:
        lines += [f"> [!note]- Liste des {len(items)} peintures (clique pour déplier)"]
        lines += [("> " + r) if r else ">" for r in table[:-1]]
        lines.append("")
    else:
        lines += table


def write_nuancier(ctx: Context, hex_notes: set[str], type_notes: set[str]) -> None:
    from render import frontmatter

    PAINTS_ATTACHMENTS_DIR.mkdir(parents=True, exist_ok=True)
    all_items = ctx.wheel_items("toutes")
    groups = active_wheel_groups(all_items)
    views = {f: ctx.wheel_items(f) for f, _ in FILTERS}
    keep: set[str] = set()

    def emit(filename: str, items: list[dict[str, Any]], title: str, empty_msg: str, mark_owned: bool) -> None:
        svg = wheel_svg(items, title, empty_msg, mark_owned=mark_owned)
        (PAINTS_ATTACHMENTS_DIR / filename).write_text(svg + "\n", encoding="utf-8")
        keep.add(filename)

    for f, label in FILTERS:
        mark = f not in ("possedees", "a-acheter")
        emit(
            f"nuancier-{f}.svg",
            views[f],
            f"Nuancier — {label} ({len(views[f])})",
            EMPTY_FILTER[f],
            mark,
        )
        if f not in SPLIT_FILTERS:
            continue
        for g in groups:
            sub = ctx.wheel_items(f, g)
            if not sub:
                continue
            gl = WHEEL_GROUP_LABEL[g]
            emit(
                f"nuancier-{f}-{g}.svg",
                sub,
                f"Nuancier — {label} · {gl} ({len(sub)})",
                _combo_empty_msg(f, g),
                mark,
            )

    for path in PAINTS_ATTACHMENTS_DIR.glob("nuancier-*.svg"):
        if path.name not in keep:
            path.unlink()

    md_filters = [
        ("possedees", "Possédées"),
        ("pas-possedees", "Pas possédées"),
        ("a-acheter", "À acheter"),
        ("vues", "Vues en vidéo"),
        ("toutes", "Toutes"),
    ]
    status_nav = " · ".join(f"[[#{label}|{label}]]" for _, label in md_filters)
    cat_nav = []
    for f, label in FILTERS:
        if f not in SPLIT_FILTERS or not views[f]:
            continue
        for g in groups:
            heading = f"{WHEEL_GROUP_LABEL[g]} ({label.lower()})"
            cat_nav.append(f"[[#{heading}|{WHEEL_GROUP_LABEL[g]} · {label}]]")
    cat_nav_line = ("Catégories : " + " · ".join(cat_nav)) if cat_nav else ""

    email_note = " et **Émail**" if "email" in groups else ""

    lines = [
        frontmatter({"title": "Nuancier", "generated": True, "tags": ["paints", "nuancier"]}), "",
        "# Nuancier", "",
        "← [[Home|Accueil]] · [[Paints/Index|Peintures]] · [[Paints/Owned/Index|Peintures possédées]] · "
        "[[Paints/Wishlist/Index|Peintures à acheter]]", "",
        "Roue des couleurs rangées par teinte (sens horaire depuis le rouge, en haut). Les anneaux vont "
        "des neutres (centre) au foncé, au moyen, puis au clair (extérieur). Chaque case affiche son hex ; "
        "● = peinture possédée. Les tableaux sous chaque roue donnent le détail (pratique sur téléphone).",
        "",
        "Deux axes de lecture : le **statut** (Toutes, Possédées, Pas possédées, À acheter, Vues en vidéo) "
        "et la **catégorie** (**Aérographe**, **Huile**, **Acrylique**"
        f"{email_note}). Les émaux et effets (s'il y en a) vont dans Émail, rien n'est écarté. "
        "Les sections Possédées et Pas possédées sont découpées par catégorie ; "
        "une mention remplace la roue quand un groupe est vide.",
        "",
        f"Statut : {status_nav}",
        "",
    ]
    if cat_nav_line:
        lines += [cat_nav_line, ""]
    lines += [
        "> [!tip] Version interactive (clic sur une couleur → nom, marque, catégorie, vidéos)",
        "> Ouvre le fichier `Paints/Nuancier.html` du coffre dans un navigateur : "
        "sur ordinateur, double-clic depuis le Finder / l'Explorateur. "
        "Il marche hors ligne, sans rien installer. "
        "Les filtres Statut et Catégorie se combinent (ex. Pas possédées + Huile).",
        "",
    ]

    for f, label in md_filters:
        items = views[f]
        lines += [f"## {label}", "", _counts_line(items, groups), ""]
        if f in SPLIT_FILTERS:
            if not items:
                lines += [EMPTY_FILTER[f] + ".", ""]
                continue
            for g in groups:
                sub = ctx.wheel_items(f, g)
                gl = WHEEL_GROUP_LABEL[g]
                lines += [f"### {gl} ({label.lower()})", ""]
                if not sub:
                    lines += [f"Aucune peinture dans cette combinaison ({label} + {gl}).", ""]
                    continue
                lines += [f"![[Paints/attachments/nuancier-{f}-{g}.svg]]", ""]
                _append_table(lines, sub, ctx, hex_notes, type_notes, collapse=len(sub) > 16)
        elif not items:
            lines += [EMPTY_FILTER[f] + ".", ""]
        else:
            lines += [f"![[Paints/attachments/nuancier-{f}.svg]]", ""]
            _append_table(
                lines, items, ctx, hex_notes, type_notes,
                collapse=(f == "toutes") or len(items) > 16,
            )

    lines += [
        "---", "",
        "_Régénéré automatiquement (`ingest --render-only`, `add_owned`, `add_wishlist`). Les hex sont des approximations._", "",
    ]
    NUANCIER_MD.write_text("\n".join(lines), encoding="utf-8")
    NUANCIER_HTML.write_text(render_html(ctx, views, groups), encoding="utf-8")


# --------------------------------------------------------------------------- HTML


def _obsidian_url(ctx: Context, vault_path: str) -> str | None:
    if not ctx.cfg.get("obsidian_links", True):
        return None
    vault = quote(str(ctx.cfg.get("vault_name") or "Miniature-Bot"), safe="")
    return f"obsidian://open?vault={vault}&file={quote(vault_path, safe='')}"


def _rel_from_paints(vault_path: str) -> str:
    p = Path(vault_path)
    if p.parts and p.parts[0] == "Paints":
        rel = Path(*p.parts[1:]).as_posix()
    else:
        rel = "../" + p.as_posix()
    return "/".join(quote(s, safe="-_.()") if s != ".." else s for s in rel.split("/"))


def render_html(ctx: Context, views: dict[str, list[dict[str, Any]]],
                groups: list[str] | None = None) -> str:
    from render import TYPE_TITLES, display_title, video_note_path

    all_items = views["toutes"]
    groups = groups or active_wheel_groups(all_items)
    cards, data = [], []
    for it in all_items:
        vids = []
        for d in it["videos"]:
            note = vault_rel(video_note_path(d))[:-3]
            vids.append({
                "title": display_title(d), "channel": d.get("channel"),
                "url": d.get("url") or f"https://www.youtube.com/watch?v={d['video_id']}",
                "obsidian": _obsidian_url(ctx, note),
                "thumb": _rel_from_paints(f"Videos/attachments/{d['video_id']}.jpg")
                if (VAULT_ROOT / "Videos/attachments" / f"{d['video_id']}.jpg").is_file() else None,
            })
        photos = []
        if it["owned"] is not None:
            photos.extend(_photo_paths(it["owned"]))
        if it["wishlist"] is not None:
            for ph in _photo_paths(it["wishlist"]):
                if ph not in photos:
                    photos.append(ph)
        group = it.get("wheel_group") or "acrylique"
        glabel = WHEEL_GROUP_LABEL.get(group, group)
        data.append({
            "id": it["id"], "brand": it.get("brand"), "name": it["name"], "hex": it.get("hex"),
            "type": it.get("type"), "group": group, "owned": it["owned"] is not None,
            "wishlist": it["wishlist"] is not None, "seen": bool(it["videos"]),
        })
        h = it.get("hex")
        c = [f'<section class="card" id="p-{it["id"]}" aria-label="{_esc(paint_label(it))}">',
             '<a class="close" href="#_" aria-label="Fermer">×</a>',
             f'<div class="big" style="background:#{h or "333"};color:{text_on(h) if h else "#fff"}">'
             f'{("#" + h) if h else "hex inconnu"}</div>',
             f'<h3>{_esc(it["name"])}</h3>',
             f'<p class="meta">{_esc(it.get("brand") or "Marque non précisée")} · '
             f'{_esc(TYPE_TITLES.get(it.get("type"), it.get("type") or "—"))}'
             f'{(" · " + _esc(it.get("range"))) if it.get("range") else ""}'
             f'{(" · réf. " + _esc(it.get("code"))) if it.get("code") else ""}</p>',
             '<p class="badges">'
             + f'<span class="b cat cat-{_esc(group)}">{_esc(glabel)}</span>'
             + ('<span class="b own">✔ Possédée</span>' if it["owned"] is not None else '<span class="b">Pas possédée</span>')
             + ('<span class="b wish">🛒 À acheter</span>' if it["wishlist"] is not None else "")
             + (f'<span class="b seen">▶ Vue dans {len(it["videos"])} vidéo(s)</span>' if it["videos"] else "")
             + "</p>"]
        if h:
            c.append(f'<p class="src">Hex : {HEX_SOURCE_LABELS.get(it.get("hex_source"), "")}</p>')
        for pth in photos:
            c.append(f'<img class="photo" src="{_rel_from_paints(pth)}" alt="Photo {_esc(it["name"])}" loading="lazy">')
        if it["wishlist"] is not None:
            w = it["wishlist"]
            note = (w.get("notes") or w.get("note") or "").strip()
            if note:
                c.append(f'<p class="src">Note : {_esc(note)}</p>')
            if w.get("source"):
                c.append(f'<p class="src">Source : {_esc(w["source"])}</p>')
            url = (w.get("video_url") or w.get("source_url") or "").strip()
            thumb = w.get("video_thumbnail")
            has_thumb = bool(thumb and (VAULT_ROOT / thumb).is_file())
            if has_thumb:
                img = f'<img class="photo" src="{_rel_from_paints(thumb)}" alt="Miniature YouTube" loading="lazy">'
                if url:
                    c.append(f'<a href="{_esc(url)}" target="_blank" rel="noopener">{img}</a>')
                else:
                    c.append(img)
            if url:
                priv = "" if has_thumb else " (vidéo privée)"
                c.append(f'<p class="links"><a href="{_esc(url)}" target="_blank" rel="noopener">Vidéo YouTube</a>{priv}</p>')
        links = []
        if it["owned"] is not None:
            u = _obsidian_url(ctx, f"Paints/Owned/{it['owned_stem']}")
            if u:
                links.append(f'<a href="{_esc(u)}">Fiche dans Obsidian</a>')
        if it["wishlist"] is not None:
            u = _obsidian_url(ctx, f"Paints/Wishlist/{it['wishlist_stem']}")
            if u:
                links.append(f'<a href="{_esc(u)}">Fiche à acheter dans Obsidian</a>')
        if h and h in ctx._hex_notes:
            u = _obsidian_url(ctx, f"Paints/By-Hex/{h}")
            if u:
                links.append(f'<a href="{_esc(u)}">#{h} dans Obsidian</a>')
        if links:
            c.append('<p class="links">' + " · ".join(links) + "</p>")
        if vids:
            c.append("<h4>Vidéos</h4><ul class=\"vids\">")
            for v in vids:
                thumb = f'<img src="{v["thumb"]}" alt="" loading="lazy">' if v["thumb"] else ""
                obs = f' · <a href="{_esc(v["obsidian"])}">fiche Obsidian</a>' if v["obsidian"] else ""
                c.append(f'<li>{thumb}<div><a href="{_esc(v["url"])}" target="_blank" rel="noopener">'
                         f'{_esc(v["title"])}</a><br><small>{_esc(v["channel"] or "")} · '
                         f'<a href="{_esc(v["url"])}" target="_blank" rel="noopener">YouTube</a>{obs}</small></div></li>')
            c.append("</ul>")
        else:
            c.append('<p class="none">Pas encore vue dans une vidéo du coffre.</p>')
        c.append("</section>")
        cards.append("".join(c))

    def chips_html(items):
        out = []
        for it in sorted(items, key=lambda i: (normalize(i.get("brand") or "~"), normalize(i["name"]))):
            h = it.get("hex")
            group = it.get("wheel_group") or "acrylique"
            glabel = WHEEL_GROUP_LABEL.get(group, group)
            q = normalize(paint_label(it) + " " + (h or "") + " " + group + " " + glabel + " " + (it.get("type") or ""))
            out.append(
                f'<a class="chip" href="#p-{it["id"]}" data-q="{_esc(q)}" '
                f'data-owned="{1 if it["owned"] is not None else 0}" '
                f'data-wishlist="{1 if it["wishlist"] is not None else 0}" '
                f'data-seen="{1 if it["videos"] else 0}" data-cat="{_esc(group)}">'
                f'<span class="sw" style="background:#{h or "333"}"></span><code>{("#" + h) if h else "—"}</code>'
                f'<span class="nm">{_esc(it["name"])}<small>{_esc(it.get("brand") or "")} · {_esc(glabel)}</small></span>'
                f'{"<i title=Possédée>●</i>" if it["owned"] is not None else ""}</a>'
            )
        return "".join(out)

    store = []
    for f, label in FILTERS:
        mark = f not in ("possedees", "a-acheter")
        for g_key, g_items, title, empty_msg in (
            [("tous", views[f], f"{label} ({len(views[f])})", EMPTY_FILTER[f])]
            + [
                (g, ctx.wheel_items(f, g),
                 f"{label} · {WHEEL_GROUP_LABEL[g]} ({len(ctx.wheel_items(f, g))})",
                 _combo_empty_msg(f, g))
                for g in groups
            ]
        ):
            if not g_items:
                continue
            svg = wheel_svg(g_items, title, empty_msg, interactive=True, mark_owned=mark)
            store.append(f'<div data-key="{f}|{g_key}">{svg}</div>')

    initial_svg = wheel_svg(
        all_items, f"Toutes ({len(all_items)})", EMPTY_FILTER["toutes"],
        interactive=True, mark_owned=True,
    )

    def btn_row(kind: str, options: list[tuple[str, str]]) -> str:
        bits = [f'<div class="row" role="group" aria-label="{_esc(kind)}">',
                f'<span class="row-label">{_esc(kind)}</span>']
        for key, label in options:
            attr = "data-status" if kind == "Statut" else "data-cat"
            on = " on" if key in ("toutes", "tous") else ""
            bits.append(
                f'<button type="button" class="fb{on}" {attr}="{_esc(key)}">'
                f'{_esc(label)} <em>0</em></button>'
            )
        bits.append("</div>")
        return "".join(bits)

    status_opts = list(FILTERS)
    cat_opts = [("tous", "Tous")] + [(g, WHEEL_GROUP_LABEL[g]) for g in groups]

    css = """
:root{color-scheme:dark}*{box-sizing:border-box}
body{margin:0;background:#0f0f13;color:#eee;font:15px/1.45 -apple-system,'Segoe UI',Roboto,Arial,sans-serif}
header{padding:16px 16px 4px;max-width:1100px;margin:auto}h1{margin:0 0 4px;font-size:22px}
header p{margin:0;color:#a8a8b3;font-size:13px}
nav{position:sticky;top:0;z-index:5;background:#0f0f13ee;padding:10px 16px 12px;border-bottom:1px solid #26262e;display:flex;flex-direction:column;gap:8px}
.row{display:flex;gap:8px;flex-wrap:wrap;justify-content:center;align-items:center}
.row-label{font-size:11px;color:#8a8a96;text-transform:uppercase;letter-spacing:.04em;min-width:6.2em}
nav button.fb{cursor:pointer;padding:8px 14px;border-radius:999px;border:1px solid #3a3a44;color:#ddd;background:transparent;font:inherit}
nav button.fb.on{background:#e8e8ef;color:#111;border-color:#e8e8ef;font-weight:600}
nav button.fb em{font-style:normal;opacity:.7;margin-left:.3em;font-size:12px}
nav button.fb.on em{opacity:.55}
nav input[type=search]{flex:1 1 180px;max-width:280px;padding:8px 12px;border-radius:999px;border:1px solid #3a3a44;background:#17171c;color:#eee}
main{max-width:1100px;margin:auto;padding:12px}
.wheel svg{display:block;width:100%;height:auto;max-width:900px;margin:auto}
.seg{cursor:pointer}.seg:hover path,.seg:focus path{stroke:#fff;stroke-width:3}
.seg.dim{opacity:.12}
#empty{display:none;text-align:center;color:#c9c9d3;padding:48px 16px;border:1px dashed #3a3a44;border-radius:16px;margin:16px 0}
#empty.show{display:block}
h2{font-size:17px;margin:18px 4px 8px}
.chips{display:grid;grid-template-columns:repeat(auto-fill,minmax(230px,1fr));gap:6px}
.chip{display:flex;align-items:center;gap:8px;padding:6px 8px;border-radius:10px;background:#17171c;color:#eee;text-decoration:none;border:1px solid #23232b;min-width:0}
.chip:hover{border-color:#555}.chip.hide{display:none}
.sw{width:26px;height:26px;border-radius:6px;flex:none;border:1px solid #444}
.chip code{font-size:12px;color:#cfcfd8}.nm{flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.nm small{display:block;color:#8a8a96;font-size:11px}.chip i{color:#7ee07e;font-style:normal}
.card{display:none;position:fixed;z-index:10;right:16px;top:70px;width:380px;max-height:calc(100vh - 90px);overflow:auto;background:#1b1b22;border:1px solid #33333d;border-radius:16px;padding:16px;box-shadow:0 10px 40px #000a}
.card:target{display:block}
.close{position:absolute;right:10px;top:6px;font-size:28px;color:#aaa;text-decoration:none}
.big{height:90px;border-radius:10px;display:flex;align-items:center;justify-content:center;font:700 22px ui-monospace,Menlo,monospace;margin-right:26px}
.card h3{margin:12px 0 2px;font-size:19px}.meta,.src{margin:0;color:#a8a8b3;font-size:13px}
.badges{margin:8px 0}.b{display:inline-block;padding:2px 8px;border-radius:999px;background:#2a2a33;font-size:12px;margin:0 6px 4px 0}
.b.own{background:#1f4d2a;color:#b9f5c4}.b.wish{background:#4d3a1f;color:#f5d9a8}.b.seen{background:#1f3550;color:#bcd9ff}
.b.cat-aerographe{background:#153a4d;color:#9ee7ff}.b.cat-huile{background:#5a3a14;color:#f5d9a8}
.b.cat-acrylique{background:#2a3350;color:#c8d4ff}.b.cat-email{background:#3a2a50;color:#e2d4ff}
.photo{width:100%;border-radius:10px;margin-top:8px}
.links a,.vids a{color:#9cc8ff}.card h4{margin:14px 0 6px}
.vids{list-style:none;padding:0;margin:0}.vids li{display:flex;gap:8px;margin-bottom:8px}
.vids img{width:96px;border-radius:6px;flex:none}.none{color:#8a8a96}
noscript p{max-width:1100px;margin:8px auto;padding:0 16px;color:#f5d9a8;font-size:13px}
#svg-store{display:none}
@media (max-width:700px){.card{left:8px;right:8px;top:auto;bottom:8px;width:auto;max-height:72vh}
.chips{grid-template-columns:minmax(0,1fr)}.row-label{min-width:100%;text-align:center}}
"""
    js = """
(function(){
  var q=document.getElementById('q');
  var wheel=document.getElementById('wheel');
  var empty=document.getElementById('empty');
  var heading=document.getElementById('heading');
  var store=document.getElementById('svg-store');
  var chips=[].slice.call(document.querySelectorAll('.chip'));
  var statusBtns=[].slice.call(document.querySelectorAll('[data-status]'));
  var catBtns=[].slice.call(document.querySelectorAll('[data-cat]'));
  var status='toutes', cat='tous';
  var statusLabel={};
  statusBtns.forEach(function(b){statusLabel[b.getAttribute('data-status')]=b.childNodes[0].textContent.trim();});
  var catLabel={};
  catBtns.forEach(function(b){catLabel[b.getAttribute('data-cat')]=b.childNodes[0].textContent.trim();});
  function norm(s){return (s||'').normalize('NFD').replace(/[\\u0300-\\u036f]/g,'').toLowerCase();}
  function matchStatus(c,st){
    if(st==='toutes')return true;
    if(st==='possedees')return c.dataset.owned==='1';
    if(st==='pas-possedees')return c.dataset.owned==='0';
    if(st==='a-acheter')return c.dataset.wishlist==='1';
    if(st==='vues')return c.dataset.seen==='1';
    return true;
  }
  function matchCat(c,g){return g==='tous'||c.dataset.cat===g;}
  function count(st,g){return chips.filter(function(c){return matchStatus(c,st)&&matchCat(c,g);}).length;}
  function updateCounts(){
    statusBtns.forEach(function(b){
      var n=count(b.getAttribute('data-status'),cat);
      var em=b.querySelector('em'); if(em)em.textContent=n;
    });
    catBtns.forEach(function(b){
      var n=count(status,b.getAttribute('data-cat'));
      var em=b.querySelector('em'); if(em)em.textContent=n;
    });
  }
  function emptyMsg(){
    var sl=statusLabel[status]||status, cl=catLabel[cat]||cat;
    if(status==='possedees'&&count(status,'tous')===0) return "Aucune peinture possédée pour l'instant.";
    if(count(status,cat)===0) return "Aucune peinture dans cette combinaison ("+sl+" + "+cl+").";
    return "";
  }
  function apply(){
    var v=q?norm(q.value.trim().replace('#','')):'';
    var okIds={};
    chips.forEach(function(c){
      var vis=matchStatus(c,status)&&matchCat(c,cat);
      var qok=!v||(c.dataset.q||'').indexOf(v)>=0;
      var show=vis&&qok;
      c.classList.toggle('hide',!show);
      if(show) okIds[c.getAttribute('href').slice(3)]=1;
    });
    var key=status+'|'+cat;
    var src=store?store.querySelector('[data-key="'+key+'"]'):null;
    var n=count(status,cat);
    var title=(statusLabel[status]||status)+(cat==='tous'?'':' · '+(catLabel[cat]||cat))+' — '+n+' peinture'+(n>1?'s':'');
    if(heading) heading.textContent=title;
    updateCounts();
    if(!src){
      if(wheel) wheel.innerHTML='';
      if(empty){empty.textContent=emptyMsg(); empty.classList.add('show');}
      return;
    }
    if(empty) empty.classList.remove('show');
    if(wheel && wheel.getAttribute('data-key')!==key){
      wheel.innerHTML=src.innerHTML;
      wheel.setAttribute('data-key',key);
    }
    document.querySelectorAll('#wheel .seg').forEach(function(s){
      s.classList.toggle('dim',!!v&&!okIds[s.dataset.id]);
    });
  }
  statusBtns.forEach(function(b){
    b.addEventListener('click',function(){
      status=b.getAttribute('data-status');
      statusBtns.forEach(function(x){x.classList.toggle('on',x===b);});
      apply();
    });
  });
  catBtns.forEach(function(b){
    b.addEventListener('click',function(){
      cat=b.getAttribute('data-cat');
      catBtns.forEach(function(x){x.classList.toggle('on',x===b);});
      apply();
    });
  });
  if(q) q.addEventListener('input',apply);
  document.addEventListener('keydown',function(e){if(e.key==='Escape'&&location.hash.indexOf('#p-')===0){location.hash='_';}});
  apply();
})();
"""

    n_owned = len(views["possedees"])
    n_not = len(views["pas-possedees"])
    n_seen = len(views["vues"])
    n_wish = len(views["a-acheter"])
    group_bits = " · ".join(
        f"{WHEEL_GROUP_LABEL[g]} {sum(1 for i in all_items if i.get('wheel_group')==g)}"
        for g in groups
    )
    return "\n".join([
        "<!DOCTYPE html>", '<html lang="fr"><head><meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width,initial-scale=1">',
        "<title>Nuancier — Miniature-Bot</title>", f"<style>{css}</style></head><body>",
        "<header><h1>Nuancier circulaire</h1>",
        f"<p>{len(all_items)} peintures · {n_owned} possédée(s) · {n_not} pas possédée(s) · "
        f"{n_wish} à acheter · {n_seen} vue(s) en vidéo · {group_bits}. "
        "Combine un statut et une catégorie, puis touche ou clique une couleur pour le détail. "
        "Hex approximatifs.</p></header>",
        "<nav>",
        btn_row("Statut", status_opts),
        btn_row("Catégorie", cat_opts),
        '<div class="row"><input id="q" type="search" placeholder="Chercher nom, marque, hex, catégorie…" aria-label="Chercher"></div>',
        "</nav>",
        "<noscript><p>Active JavaScript pour combiner les filtres Statut et Catégorie. "
        "La roue ci-dessous montre toutes les peintures.</p></noscript>",
        "<main>",
        f'<div id="wheel" class="wheel" data-key="toutes|tous">{initial_svg}</div>',
        '<p id="empty"></p>',
        f'<h2 id="heading">Toutes — {len(all_items)} peintures</h2>',
        f'<div class="chips">{chips_html(all_items) or "<p class=none>Rien à afficher.</p>"}</div>',
        "</main>",
        *cards,
        f'<div id="svg-store">{"".join(store)}</div>',
        f'<script type="application/json" id="nuancier-data">{json.dumps(data, ensure_ascii=False).replace("</", "<\\/")}</script>',
        f"<script>{js}</script>", "</body></html>", "",
    ])


def write_outputs(ctx: Context, hex_notes: set[str], type_notes: set[str]) -> None:
    ctx._hex_notes = hex_notes
    write_owned_notes(ctx, hex_notes, type_notes)
    write_nuancier(ctx, hex_notes, type_notes)
    write_wishlist_notes(ctx, hex_notes, type_notes)
