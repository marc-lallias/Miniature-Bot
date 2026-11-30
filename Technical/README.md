# Pipeline du coffre — peinture de figurines

Coffre Obsidian en Markdown, synchronisable hors-ligne, prévu pour un dépôt Git.
Ce dossier `Technical/` contient les scripts, la configuration et les données intermédiaires.

## Une commande

Depuis la racine du coffre, après création de l'environnement Python :

```bash
Technical/scripts/ingest 'https://www.youtube.com/watch?v=VIDEO_ID'
```

Plusieurs URL d'un coup (les paramètres de tracking du type `?is=` sont ignorés) :

```bash
Technical/scripts/ingest \
  'https://youtu.be/VlNb85f05yw' \
  'https://youtu.be/DEU38NDR-0E' \
  'https://youtu.be/jJA9_8FKu_E'
```

Après une correction manuelle d'un JSON :

```bash
Technical/scripts/ingest --render-only
```

## Première installation

```bash
cd /chemin/vers/miniature-vault
python3 -m venv Technical/venv
Technical/venv/bin/pip install -r Technical/requirements.txt
```

Le virtualenv est volontairement placé dans `Technical/venv` (pas un dossier cache ni `dist`/`build`/`target`) pour qu'il survive aux nettoyages, mais il n'est **pas** versionné (voir `.gitignore`).

Équivalent sans le wrapper :

```bash
Technical/venv/bin/python Technical/scripts/ingest_youtube.py URL [URL...]
```

## Comment ça marche

1. **Identifiant** — URL `watch`, `youtu.be`, `shorts`, `embed`, ou l'id à 11 caractères. Les `?is=` et autres paramètres sont ignorés.
2. **Métadonnées** — titre et chaîne via oEmbed public : `https://www.youtube.com/oembed?url=...&format=json` (pas de clé API).
3. **Miniature** — `https://img.youtube.com/vi/<id>/maxresdefault.jpg`, repli sur `hqdefault` si YouTube renvoie le placeholder. Une copie locale va dans `Videos/attachments/<id>.jpg` (`--no-download-thumbs` pour skip). Le rendu embarque cette copie dans la fiche (voir plus bas) ; l'URL distante n'est utilisée que s'il n'y a pas de fichier local.
4. **Sous-titres** — `youtube-transcript-api` 1.x (`YouTubeTranscriptApi().list` / `.fetch`). Langue : **fr** d'abord (y compris `fr-FR`), puis **en**, puis n'importe laquelle ; une piste manuelle est préférée à l'auto-générée à priorité égale. La transcription brute est écrite dans `Technical/transcripts/<id>.txt` et `.segments.json`.
5. **Extraction** — heuristique déterministe (marques, base `paints_db`, techniques, étapes, commentaires) → `Technical/data/<id>.json`.
6. **Rendu** — les notes Obsidian (`Videos/`, `Paints/`, `Techniques/`) sont **toujours** générées depuis les JSON, jamais directement depuis la transcription. C'est voulu : on peut corriger le JSON à la main et relancer `--render-only`.

Les vidéos inaccessibles, privées, réservées aux membres, sans sous-titres, ou dont le fetch est bloqué **ne font pas planter** le script : une fiche minimale (miniature + lien + `status: inaccessible` + motif) est tout de même créée.

## Corriger une fiche à la main

1. Lire `Technical/transcripts/<id>.txt`.
2. Éditer `Technical/data/<id>.json` (peintures, étapes, pièces, commentaires, techniques).
3. Mettre `"manual_edits": true` pour qu'un ingest ultérieur ne réécrase pas ton travail (il mettra juste à jour titre / miniature / statut).
4. Relancer `Technical/scripts/ingest --render-only`.

Le JSON accepte un plan très détaillé via `pieces[]` (plusieurs figurines ou schémas dans la même vidéo), avec pour chaque étape : peintures, dilution, outils, durées, astuces. Voir le schéma plus bas.

## Fichiers

| Chemin | Rôle |
| --- | --- |
| `Technical/scripts/ingest` | Wrapper une-commande |
| `Technical/scripts/ingest_youtube.py` | CLI (ingest, `--render-only`, `--reextract`, `--force-extract`) |
| `Technical/scripts/youtube_io.py` | oEmbed, sous-titres, miniatures |
| `Technical/scripts/extract.py` | Extracteur heuristique déterministe |
| `Technical/scripts/render.py` | Notes + index idempotents |
| `Technical/config/paints_db.yaml` | Marque + nom → type + hex *approximatif* |
| `Technical/config/brands.yaml` | Marques et alias (y compris erreurs ASR) |
| `Technical/config/techniques.yaml` | Techniques FR/EN + alias |
| `Technical/data/<id>.json` | Format intermédiaire (source de vérité du rendu) |
| `Technical/transcripts/<id>.txt` | Transcription lisible, horodatée |

## Schéma JSON (aperçu)

```json
{
  "video_id": "xxxxxxxxxxx",
  "title": "…",
  "channel": "…",
  "url": "https://www.youtube.com/watch?v=xxxxxxxxxxx",
  "date_added": "2026-11-29",
  "status": "ok",
  "transcript_status": "ok",
  "status_reason": null,
  "manual_edits": false,
  "extraction_source": "heuristic",
  "paints": [
    {"brand": "Citadel", "type": "Acrylique", "name": "Karak Stone", "code": null, "hex": "#BB9D73", "mention_context": "…"}
  ],
  "steps": [],
  "pieces": [
    {
      "id": "blue",
      "name": "Pièce bleue",
      "description": "…",
      "paints": [],
      "tools": [],
      "steps": [
        {
          "order": 1,
          "title": "…",
          "text": "…",
          "timestamp": "03:12",
          "timestamp_end": "05:00",
          "paints": [{"brand": "…", "name": "…", "mix": "…"}],
          "dilution": "1:1 au white spirit",
          "tools": ["pinceau plat"],
          "duration": "attendre 10 min",
          "tips": ["moins c'est plus"]
        }
      ]
    }
  ],
  "painter_comments": [{"text": "…", "timestamp": "01:06", "piece": null}],
  "techniques": [{"slug": "filtre", "name": "Filter", "name_fr": "Filtre"}],
  "tags": ["huile", "vehicule"],
  "chapters": [{"time": "00:00", "title": "Intro"}]
}
```

`status` vaut `ok` ou `inaccessible`. `transcript_status` précise `ok`, `missing` ou `blocked` (blocage IP / poToken).

Les index `Paints/By-Hex/`, `Paints/By-Type/`, `Paints/Index.md` et `Videos/Index.md` sont reconstruits à chaque rendu, de façon **idempotente**, à partir de tous les JSON.

## YouTube bloque souvent les IP de datacenter

`youtube-transcript-api` peut lever `IpBlocked`, `RequestBlocked` ou `PoTokenRequired` depuis une IP de cloud. Le pipeline enregistre l'erreur exacte, écrit une fiche minimale, et continue.

Pistes de contournement (à activer toi-même, rien n'est câblé ici de risqué) :

- Relancer depuis une IP résidentielle. Dans Grok Bot : *Settings → Computer → Route traffic through this computer*, puis récupérer les sous-titres depuis le navigateur du bureau (les requêtes Python du coffre passent quand même par le cloud).
- Fournir un fichier cookies YouTube de session (voir la [doc officielle de youtube-transcript-api](https://github.com/jdepoix/youtube-transcript-api#working-around-ip-bans-requestblocked-or-ipblocked-exception) : cookies / proxy). Placer un `Technical/config/cookies.txt` éventuellement — ce fichier est dans `.gitignore`.
- Un proxy résidentiel, si tu en as déjà un (à configurer dans la lib, pas dans ce dépôt).
- Coller ou déposer une transcription dans `Technical/transcripts/<id>.txt` + `.segments.json`, puis `ingest --reextract <id>` ou, mieux, remplir le JSON à la main et `--render-only`.

Ne commite jamais de cookies ou de jetons.

## Titres de fiches et page d'accueil

Chaque JSON peut (et devrait) porter :

- `short_title` — titre français condensé (titre de la vidéo + ce qui est enseigné), utilisé comme **nom de fichier** et titre affiché. Ex. `Os, cornes et défenses - Cult of Paint` ou `Huiles - 3 techniques de fondu (bleu vs vert)`.
- `summary` — un ou deux phrases en français sur le contenu enseigné, affiché sur [[Home]] et les pages `Channels/`.

Sans `short_title`, le rendu se rabat sur le titre YouTube nettoyé. L'identifiant reste dans le frontmatter (`video_id`) et en `aliases`, pour que les anciens `[[jJA9_8FKu_E]]` continuent de fonctionner. Les caractères `/ : * ? " < > | # [ ]` sont retirés du nom de fichier (sûreté Obsidian/Git).

Le rendu régénère aussi :

- `Home.md` — liste des chaînes YouTube
- `Channels/<Chaîne>.md` — toutes les vidéos de la chaîne, avec titre et résumé

Après une édition de `short_title` / `summary`, relancer `Technical/scripts/ingest --render-only`.

## Ouvrir l'accueil au démarrage d'Obsidian

Le coffre inclut le plugin communautaire [Homepage](https://github.com/mirnovov/obsidian-homepage) (licence MIT, fichiers vendored dans `.obsidian/plugins/homepage/`, version 4.6.0, Obsidian ≥ 1.13) configuré pour ouvrir `Home.md` au lancement.

À la **première ouverture** du dossier dans Obsidian :

1. Faire confiance au coffre si Obsidian le demande.
2. Réglages → **Plugins communautaires** : désactiver le mode restreint / autoriser les plugins communautaires.
3. Vérifier que **Homepage** est activé (déjà listé dans `.obsidian/community-plugins.json`).
4. Au prochain démarrage, `Home.md` doit s'afficher. On peut aussi lancer la commande « Open homepage ».

Sans le plugin, `Home.md` reste la page à ouvrir ; son nom la place près du haut de la liste de fichiers.

## Miniatures de vidéos

Le rendu embarque la copie locale `Videos/attachments/<id>.jpg` juste sous le titre de chaque fiche, en image cliquable vers YouTube (`<img width="640">` + lien). Le chemin est relatif au fichier, pour qu'il s'affiche en vue lecture Obsidian, en aperçu au survol, hors-ligne, et sur GitHub. S'il n'y a pas de fichier local, l'image YouTube distante sert de repli.

Les propriétés `cover` et `thumbnail` du frontmatter pointent vers `[[Videos/attachments/<id>.jpg]]`, pour les vues en cartes d'Obsidian Bases. `Videos/Galerie.base` est une galerie cartes (16:9, `contain`) filtrée sur les fiches de `Videos/`.

[[Home]] montre une miniature à ~320 px (image HTML, chemin depuis la racine du coffre, visible aussi sur GitHub) au-dessus du titre et du résumé. Les pages `Channels/` utilisent un embed Obsidian `![[Videos/attachments/<id>.jpg|320]]`, plus fiable depuis un sous-dossier.
