#!/usr/bin/env python3
"""Ajoute (ou retire) une peinture à acheter, importe ses photos, puis régénère le coffre.

Exemples (depuis la racine du coffre) :

    Technical/scripts/add_wishlist --brand Citadel --name "Abaddon Black" ~/photo.jpg
    Technical/scripts/add_wishlist --brand "Abteilung 502" --name "Blue Green" --type Huile a.jpg
    Technical/scripts/add_wishlist --brand Vallejo --name "Mon gris" --hex 8A8A8A
    Technical/scripts/add_wishlist --brand X --name Y --hex-from-photo photo.jpg
    Technical/scripts/add_wishlist --brand "AK Interactive" --name "Radiant Flesh" \\
        --video-url 'https://youtu.be/VIDEO_ID' --notes "Pourquoi l'acheter"
    Technical/scripts/add_wishlist etagere.jpg            # photo sans peinture → « Photos à identifier »
    Technical/scripts/add_wishlist --remove --brand Citadel --name "Abaddon Black"
    Technical/scripts/add_wishlist --list

La liste fait foi dans Technical/config/wishlist_paints.yaml (éditable à la main ;
relancer ensuite `Technical/scripts/ingest --render-only`).
"""

from __future__ import annotations

import argparse
import difflib
import shutil
import sys
from datetime import date
from io import BytesIO
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from extract import normalize  # noqa: E402
from palette import (  # noqa: E402
    db,
    load_wishlist,
    lookup_db,
    norm_hex,
    paint_key,
    save_wishlist,
    slug_ascii,
)
from paths import VAULT_ROOT, WISHLIST_ATTACHMENTS_DIR, ensure_dirs  # noqa: E402

MAX_SIDE = 1600
JPEG_QUALITY = 82
# YouTube's "unavailable" placeholder is a 120×90 gray JPEG.
YT_PLACEHOLDER = (120, 90)

try:
    from PIL import Image, ImageOps

    try:
        from pillow_heif import register_heif_opener

        register_heif_opener()
    except Exception:  # noqa: BLE001
        pass
except Exception:  # noqa: BLE001
    Image = None  # type: ignore[assignment]


def _free_path(stem: str, ext: str) -> Path:
    WISHLIST_ATTACHMENTS_DIR.mkdir(parents=True, exist_ok=True)
    p, n = WISHLIST_ATTACHMENTS_DIR / f"{stem}{ext}", 2
    while p.exists():
        p, n = WISHLIST_ATTACHMENTS_DIR / f"{stem}-{n}{ext}", n + 1
    return p


def import_photo(src: Path, stem: str) -> Path:
    """Copy a photo into Paints/Wishlist/attachments (resized JPEG, no EXIF/GPS)."""
    if Image is not None:
        try:
            with Image.open(src) as im:
                im = ImageOps.exif_transpose(im)
                if im.mode not in ("RGB", "L"):
                    bg = Image.new("RGB", im.size, (255, 255, 255))
                    im = im.convert("RGBA")
                    bg.paste(im, mask=im.split()[-1])
                    im = bg
                im.thumbnail((MAX_SIDE, MAX_SIDE))
                dest = _free_path(stem, ".jpg")
                im.convert("RGB").save(dest, "JPEG", quality=JPEG_QUALITY, optimize=True, progressive=True)
                return dest
        except Exception as exc:  # noqa: BLE001
            print(f"⚠ Pillow n'a pas pu lire {src.name} ({exc}) : copie telle quelle.")
    ext = src.suffix.lower() or ".jpg"
    if ext in (".heic", ".heif"):
        raise SystemExit(f"✗ {src.name} : format HEIC non lisible sans pillow-heif (pip install pillow-heif).")
    dest = _free_path(stem, ext)
    shutil.copy2(src, dest)
    return dest


def hex_from_photo(path: Path) -> str | None:
    """Median colour of the central 30 % of the photo. Rough: light and labels skew it."""
    if Image is None:
        return None
    with Image.open(path) as im:
        im = ImageOps.exif_transpose(im).convert("RGB")
        w, h = im.size
        box = (int(w * 0.35), int(h * 0.35), int(w * 0.65), int(h * 0.65))
        raw = im.crop(box).resize((40, 40)).tobytes()
    chans = [sorted(raw[i::3])[len(raw) // 6] for i in range(3)]
    return "".join(f"{c:02X}" for c in chans)


def find_entry(data: dict, brand: str | None, name: str) -> dict | None:
    key = paint_key(brand, name)
    for o in data["paints"]:
        if paint_key(o.get("brand"), o.get("name")) == key:
            return o
    return None


def suggest(brand: str | None, name: str) -> list[str]:
    pool = {f"{p.brand} — {p.name}": normalize(p.name) for p in db().paints
            if not brand or normalize(brand) in normalize(p.brand) or normalize(p.brand) in normalize(brand)}
    hits = difflib.get_close_matches(normalize(name), list(pool.values()), n=5, cutoff=0.6)
    return [k for k, v in pool.items() if v in hits][:5]


def _is_real_youtube_thumb(content: bytes) -> bool:
    """Reject YouTube's 120×90 gray 'unavailable' placeholder (and tiny error JPEGs)."""
    if not content or len(content) < 3000:
        return False
    if Image is None:
        return len(content) >= 8000
    try:
        with Image.open(BytesIO(content)) as im:
            w, h = im.size
    except Exception:  # noqa: BLE001
        return False
    if (w, h) == YT_PLACEHOLDER or (w <= 120 and h <= 90):
        return False
    return True


def download_video_thumbnail(video_id: str) -> Path | None:
    """Download maxresdefault / sddefault / hqdefault if it is a real thumbnail."""
    from youtube_io import _session

    session = _session()
    chosen = None
    for quality in ("maxresdefault", "sddefault", "hqdefault"):
        url = f"https://img.youtube.com/vi/{video_id}/{quality}.jpg"
        try:
            r = session.get(url, timeout=20)
        except Exception as exc:  # noqa: BLE001
            print(f"⚠ Miniature {quality} inaccessible ({exc}).")
            continue
        if r.status_code != 200 or not r.content:
            continue
        if not _is_real_youtube_thumb(r.content):
            print(f"ℹ {quality}.jpg ignoré (placeholder YouTube 120×90 ou image trop petite).")
            continue
        chosen = r.content
        print(f"✓ Miniature YouTube : {quality}.jpg")
        break
    if not chosen:
        return None
    WISHLIST_ATTACHMENTS_DIR.mkdir(parents=True, exist_ok=True)
    dest = WISHLIST_ATTACHMENTS_DIR / f"yt-{video_id}.jpg"
    if Image is not None:
        with Image.open(BytesIO(chosen)) as im:
            im = ImageOps.exif_transpose(im)
            if im.mode not in ("RGB", "L"):
                im = im.convert("RGB")
            im.convert("RGB").save(dest, "JPEG", quality=JPEG_QUALITY, optimize=True, progressive=True)
    else:
        dest.write_bytes(chosen)
    return dest


def attach_video(entry: dict, video_url: str) -> None:
    from youtube_io import parse_video_id

    url = (video_url or "").strip()
    if not url:
        return
    entry["video_url"] = url
    vid = parse_video_id(url)
    if not vid:
        print(f"⚠ URL vidéo non reconnue comme YouTube : {url}")
        return
    existing = entry.get("video_thumbnail")
    if existing and (VAULT_ROOT / existing).is_file():
        print(f"ℹ Miniature déjà présente : {existing}")
        return
    dest = download_video_thumbnail(vid)
    if dest:
        entry["video_thumbnail"] = dest.relative_to(VAULT_ROOT).as_posix()
        kb = dest.stat().st_size // 1024
        print(f"✓ Miniature enregistrée : {entry['video_thumbnail']} ({kb} Ko)")
    else:
        entry["video_thumbnail"] = None
        print("ℹ Pas de miniature exploitable (vidéo probablement privée) : le lien sera affiché sans image.")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Peintures à acheter : ajout, photos, lien vidéo, retrait.")
    ap.add_argument("photos", nargs="*", help="Photo(s) à importer (jpg, png, webp, heic…)")
    ap.add_argument("--brand", help="Marque (ex. Citadel, Vallejo Model Color, Kaleido Colorworks)")
    ap.add_argument("--name", help="Nom de la peinture (ex. Abaddon Black)")
    ap.add_argument("--type", help="Acrylique, Contrast, Huile, Wash, Metallique, Primer, Email, Encre…")
    ap.add_argument("--code", help="Référence fabricant (ex. KM001, AK11053, 70.950)")
    ap.add_argument("--hex", help="Hex connu (RRGGBB) : prioritaire, marqué « manuel »")
    ap.add_argument("--hex-from-photo", action="store_true", help="Hex échantillonné au centre de la photo (approximatif)")
    ap.add_argument("--notes", "--note", dest="notes", help="Remarque libre (pourquoi l'acheter, usage prévu…)")
    ap.add_argument("--source", help="Provenance textuelle (ex. « Capture vidéo Grimdark Compendium »)")
    ap.add_argument("--video-url", "--source-url", dest="video_url", help="Lien YouTube optionnel")
    ap.add_argument("--remove", action="store_true", help="Retire la peinture de la liste (photos gardées)")
    ap.add_argument("--list", action="store_true", help="Affiche la liste")
    ap.add_argument("--no-render", action="store_true", help="Ne régénère pas les notes")
    args = ap.parse_args(argv)

    ensure_dirs()
    data = load_wishlist()

    if args.list:
        for o in data["paints"]:
            print(f"- {o.get('brand') or '?'} — {o['name']}  #{o.get('hex') or '??????'} ({o.get('hex_source')})"
                  f"  photos: {len(o.get('photos') or [])}"
                  f"{'  vidéo: ' + o['video_url'] if o.get('video_url') else ''}")
        print(f"{len(data['paints'])} peinture(s) à acheter, {len(data['unsorted_photos'])} photo(s) à identifier.")
        return 0

    srcs = [Path(p).expanduser() for p in args.photos]
    for s in srcs:
        if not s.is_file():
            raise SystemExit(f"✗ Photo introuvable : {s}")

    if args.remove:
        if not args.name:
            raise SystemExit("✗ --remove demande --name (et de préférence --brand).")
        o = find_entry(data, args.brand, args.name)
        if not o:
            raise SystemExit("✗ Cette peinture n'est pas dans la liste à acheter.")
        data["paints"].remove(o)
        save_wishlist(data)
        print(f"✓ Retirée : {o.get('brand')} — {o['name']} (photos conservées dans attachments/).")
    elif not args.name:
        if not srcs:
            ap.print_help()
            return 2
        for s in srcs:
            dest = import_photo(s, f"a-identifier-{date.today().isoformat()}")
            rel = dest.relative_to(VAULT_ROOT).as_posix()
            data["unsorted_photos"].append(rel)
            print(f"✓ Photo à identifier : {rel}")
        save_wishlist(data)
    else:
        entry = lookup_db(args.brand, args.name)
        if entry is None:
            print(f"ℹ « {args.brand or ''} {args.name} » n'est pas dans paints_db.yaml.")
            sugg = suggest(args.brand, args.name)
            if sugg:
                print("  Peut-être : " + " ; ".join(sugg))
        brand = entry.brand if entry else args.brand
        name = entry.name if entry else args.name
        seen = None
        if entry is None:
            from palette import Context
            from render import load_all_json

            seen = Context(load_all_json()).items.get(paint_key(brand, name))
            if seen and seen["videos"]:
                print(f"ℹ Déjà vue dans {len(seen['videos'])} vidéo(s) : type et hex repris de la fiche vidéo.")
            else:
                seen = None
        o = find_entry(data, brand, name)
        new = o is None
        if new:
            o = {
                "brand": brand, "name": name,
                "type": args.type or (entry.type if entry else None) or (seen or {}).get("type") or "Acrylique",
                "code": args.code or (entry.code if entry else None),
                "hex": None, "hex_source": None,
                "photos": [], "notes": "", "source": "",
                "video_url": None, "video_thumbnail": None,
                "added": date.today().isoformat(),
            }
            data["paints"].append(o)
        if args.type:
            o["type"] = args.type
        if args.code:
            o["code"] = args.code
        if args.notes:
            o["notes"] = args.notes
        if args.source:
            o["source"] = args.source
        stem = slug_ascii(f"{brand or ''} {name}")
        for s in srcs:
            dest = import_photo(s, stem)
            o.setdefault("photos", []).append(dest.relative_to(VAULT_ROOT).as_posix())
            kb = dest.stat().st_size // 1024
            print(f"✓ Photo : {dest.relative_to(VAULT_ROOT).as_posix()} ({kb} Ko)")
        if args.hex:
            h = norm_hex(args.hex)
            if not h:
                raise SystemExit(f"✗ Hex invalide : {args.hex}")
            o["hex"], o["hex_source"] = h, "manuel"
        elif entry and entry.hex:
            o["hex"], o["hex_source"] = norm_hex(entry.hex), "db"
        elif seen and seen.get("hex") and not o.get("hex"):
            o["hex"], o["hex_source"] = seen["hex"], "video"
        elif args.hex_from_photo and o.get("photos"):
            h = hex_from_photo(VAULT_ROOT / o["photos"][-1])
            if h:
                o["hex"], o["hex_source"] = h, "photo"
                print(f"ℹ Hex échantillonné sur la photo : #{h} (approximatif, à vérifier).")
        if args.video_url:
            attach_video(o, args.video_url)
        if not o.get("hex"):
            print("⚠ Pas de hex : la peinture n'apparaîtra pas sur la roue (ajoute --hex RRGGBB).")
        save_wishlist(data)
        print(f"✓ {'Ajoutée' if new else 'Mise à jour'} : {brand or '?'} — {name}"
              f" (hex #{o.get('hex') or '??????'}, source {o.get('hex_source') or '—'})")

    if not args.no_render:
        from render import rebuild_all

        n = rebuild_all()
        print(f"Notes, nuancier et index régénérés ({n} JSON).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
