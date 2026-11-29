"""Vault locations. Persist under named folders (never dist/build/out/coverage/target or tool caches)."""

from __future__ import annotations

from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent
TECHNICAL_DIR = SCRIPTS_DIR.parent
VAULT_ROOT = TECHNICAL_DIR.parent

CONFIG_DIR = TECHNICAL_DIR / "config"
DATA_DIR = TECHNICAL_DIR / "data"
TRANSCRIPTS_DIR = TECHNICAL_DIR / "transcripts"
FIXTURES_DIR = TECHNICAL_DIR / "fixtures"

PAINTS_DB_PATH = CONFIG_DIR / "paints_db.yaml"
TECHNIQUES_PATH = CONFIG_DIR / "techniques.yaml"
BRANDS_PATH = CONFIG_DIR / "brands.yaml"

VIDEOS_DIR = VAULT_ROOT / "Videos"
ATTACHMENTS_DIR = VIDEOS_DIR / "attachments"
PAINTS_DIR = VAULT_ROOT / "Paints"
PAINTS_HEX_DIR = PAINTS_DIR / "By-Hex"
PAINTS_TYPE_DIR = PAINTS_DIR / "By-Type"
TECHNIQUES_DIR = VAULT_ROOT / "Techniques"
CHANNELS_DIR = VAULT_ROOT / "Channels"


def ensure_dirs() -> None:
    for d in (
        CONFIG_DIR,
        DATA_DIR,
        TRANSCRIPTS_DIR,
        FIXTURES_DIR,
        VIDEOS_DIR,
        ATTACHMENTS_DIR,
        PAINTS_DIR,
        PAINTS_HEX_DIR,
        PAINTS_TYPE_DIR,
        TECHNIQUES_DIR,
        CHANNELS_DIR,
    ):
        d.mkdir(parents=True, exist_ok=True)
