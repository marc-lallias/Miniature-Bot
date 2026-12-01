# Miniature-Bot — coffre de peinture de figurines

Coffre [Obsidian](https://obsidian.md) en **Markdown pur**, synchronisable hors-ligne, destiné à un dépôt Git.

- Page d'accueil [[Home|Accueil]] (ouverte au démarrage d'Obsidian via le plugin Homepage)
- Une note par vidéo dans `Videos/` (titre français condensé, pas l'identifiant YouTube)
- Une page par chaîne dans `Channels/`
- Peintures indexées par couleur (`Paints/By-Hex/`) et par type (`Paints/By-Type/`), plus les listes [[Paints/Owned/Index|possédées]] et [[Paints/Wishlist/Index|à acheter]], et un [[Paints/Nuancier|nuancier circulaire]]
- Techniques liées en wikilinks Obsidian
- Un pipeline Python qui part d'URL YouTube, sauve la transcription, écrit un JSON intermédiaire, puis rend les fiches

## Une commande

```bash
python3 -m venv Technical/venv
Technical/venv/bin/pip install -r Technical/requirements.txt
Technical/scripts/ingest 'https://youtu.be/VIDEO_ID'
```

Après édition manuelle d'un `Technical/data/<id>.json` :

```bash
Technical/scripts/ingest --render-only
```

Le mode d'emploi complet est dans [`Technical/README.md`](Technical/README.md).

## Arborescence

```
Videos/                  # une note par vidéo + Index.md + attachments/
Paints/
  Index.md
  By-Hex/                # une note par couleur, ex. A1B2C3.md (sans #)
  By-Type/               # Acrylique, Huile, Contrast, Wash, Metallique…
  Owned/                 # peintures possédées
  Wishlist/              # peintures à acheter
  Nuancier.md            # roues SVG (Toutes / Possédées / Vues / À acheter)
Techniques/              # dry-brush, glacis, OSL, wet-blending…
Technical/
  README.md
  scripts/               # ingest, extract, render
  config/                # paints_db.yaml, brands.yaml, techniques.yaml
  data/                  # JSON intermédiaire (source du rendu)
  transcripts/           # transcriptions brutes
  requirements.txt
```

Les valeurs hex de `Technical/config/paints_db.yaml` sont des **approximations** communautaires.

Pour pousser ce coffre : ajouter le dépôt distant (si ce n'est pas déjà fait) et faire un `git push` avec tes identifiants GitHub.
