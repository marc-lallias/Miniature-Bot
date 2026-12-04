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
| `Technical/scripts/palette.py` | Peintures possédées + nuancier (SVG + HTML) |
| `Technical/scripts/add_owned` | Ajoute une peinture possédée + photos |
| `Technical/config/owned_paints.yaml` | Peintures possédées (source de vérité) |
| `Technical/config/nuancier.yaml` | Réglages du nuancier |
| `Technical/config/paints_db.yaml` | Marque + nom → type + hex *approximatif* |
| `Technical/config/brands.yaml` | Marques et alias (y compris erreurs ASR) |
| `Technical/config/techniques.yaml` | Techniques FR/EN + alias |
| `Technical/data/<id>.json` | Format intermédiaire (source de vérité du rendu) |
| `Technical/transcripts/<id>.txt` | Transcription lisible, horodatée |

## Règle de rédaction : Aérographe / Pinceau + hex partout

Chaque fiche vidéo doit toujours dire **comment** chaque étape est appliquée, et montrer la **couleur** de chaque peinture, même quand elle n'est citée que dans le texte.

1. **`tool` obligatoire sur chaque étape** (`steps[]` et `pieces[].steps[]`).
   - Valeurs : `Aérographe`, `Pinceau`, `Brossage à sec`, `Éponge`, `Coton-tige`, `Pinceau (stippling)`… ; plusieurs outils séparés par ` + ` (`Pinceau + Éponge`).
   - Étape sans application de peinture (montage, bilan, références) : `Sans objet (raison)`.
   - Quand la vidéo ne le dit pas : mettre la valeur la plus plausible suivie de **`(non précisé)`** (ex. `Pinceau (non précisé)`), jamais de supposition silencieuse. Une vidéo sans transcription (description seule) est marquée ainsi.
   - `tool_detail` (optionnel) : réglages ou précisions (`aiguille 0,4 mm, 25 PSI`, `ou bombe si pas d'aérographe`).
   - Rendu : une ligne en tête de chaque étape (`🎯 **Aérographe**`, `🖌️ **Pinceau**`, `➖ **Sans objet**`).
2. **Colonne « Application »** dans chaque tableau de peintures : déduite automatiquement des `tool` des étapes où la peinture apparaît (pour une pièce : d'abord ses propres étapes). On peut la forcer avec `"application": "…"` sur la peinture (utile pour une peinture hors étapes, ou un outil partagé par plusieurs peintures dans une même étape).
3. **Hex visible partout** : le rendu (`render.py`, `annotate_paints`) ajoute automatiquement, derrière tout nom de peinture connu (liste de la vidéo + `paints_db.yaml`), une pastille de couleur et le code hex : ``Sepia ▮ `#1D1612` ``. Il saute les wikilinks, liens, balises HTML, code inline et les noms déjà annotés ou répétés à moins de 90 caractères ; les noms très courts ou génériques (`Black`, `Steel`, `Bronze`…) exigent la casse exacte. Les listes « Peintures : » des étapes affichent toujours pastille + hex.
   - Donc : **toujours donner un `hex`** à chaque peinture (même approximatif, `hex_approximate: true` dans `paints_db.yaml`), y compris pour les peintures non nommées, avec un hex indicatif.
   - Ne pas écrire à la main les pastilles dans le JSON : elles sont ajoutées au rendu.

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
    {"brand": "Citadel", "type": "Acrylique", "name": "Karak Stone", "code": null, "hex": "#BB9D73", "mention_context": "…", "application": "Pinceau (optionnel)"}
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
          "tool": "Aérographe",
          "tool_detail": "aiguille 0,4 mm, 25 PSI",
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

## Peintures possédées (`Paints/Owned/`)

Le dossier s'appelle `Owned` (comme `By-Hex` / `By-Type`, sans accent dans les noms de dossiers pour éviter tout souci Git entre macOS, iOS et Windows). Les titres et le contenu restent en français.

- **Source de vérité :** `Technical/config/owned_paints.yaml` (marque, nom, type, code, hex, `hex_source`, photos, notes). Éditable à la main, puis `Technical/scripts/ingest --render-only`.
- **Une fiche par peinture :** `Paints/Owned/<Marque> - <Nom>.md` (frontmatter `brand`, `name`, `type`, `hex`, `owned: true`, `photo`), photo embarquée, lien vers `Paints/By-Hex/<HEX>` et vers les vidéos où la peinture apparaît. Les remarques écrites **sous** « Mes notes » sont conservées à chaque régénération.
- **Liste :** [[Paints/Owned/Index|Peintures possédées]], avec une section « Photos à identifier » pour les photos pas encore rattachées.
- **Photos :** `Paints/Owned/attachments/<marque>-<nom>.jpg` (noms ASCII). Le script redresse l'image (EXIF), la réduit à 1600 px max, la ré-encode en JPEG (qualité 82) et **supprime les métadonnées** (GPS compris). Les originaux ne vont pas dans le dépôt.
- **Hex :** pris dans `paints_db.yaml` (`db`) si la peinture y est, sinon dans la fiche vidéo (`video`), sinon `--hex` (`manuel`), sinon `--hex-from-photo` (`photo`, médiane du centre de l'image : **peu fiable**, lumière et étiquette faussent la couleur). Sans hex, la peinture est listée mais pas placée sur la roue.
- Les tableaux de peintures des fiches vidéo, `Paints/By-Hex/`, `Paints/By-Type/` et `Paints/Index` affichent ✅ (lien vers la fiche) pour les peintures possédées.

```bash
# Une peinture + sa photo (plusieurs photos possibles)
Technical/scripts/add_owned --brand Citadel --name "Abaddon Black" ~/Downloads/IMG_1234.jpg
# Peinture absente de paints_db : préciser type et hex si connus
Technical/scripts/add_owned --brand Kimera --name "The Red" --type Acrylique --hex D02020 photo.jpg
# Photo d'étagère, sans peinture précise → « Photos à identifier »
Technical/scripts/add_owned etagere.jpg
# Retirer (les photos restent dans attachments/)
Technical/scripts/add_owned --remove --brand Citadel --name "Abaddon Black"
Technical/scripts/add_owned --list
```

Le nom est cherché dans `paints_db.yaml` (alias compris, ex. « abandon black ») ; s'il n'y est pas, le script propose des noms proches. Formats acceptés : JPEG, PNG, WebP, HEIC (avec `pillow-heif`). Chaque appel régénère tout le coffre.

## Peintures à acheter (`Paints/Wishlist/`)

Le dossier s'appelle `Wishlist` (sans accent, comme `Owned` / `By-Hex`). Les titres et le contenu restent en français.

- **Source de vérité :** `Technical/config/wishlist_paints.yaml` (marque, nom, type, code, hex, `hex_source`, photos, notes, `source`, `video_url`, `video_thumbnail`). Éditable à la main, puis `Technical/scripts/ingest --render-only`. Les alias `note`, `added_at` et `source_url` sont acceptés à la lecture.
- **Une fiche par peinture :** `Paints/Wishlist/<Marque> - <Nom>.md`, photo embarquée, swatch / lien `Paints/By-Hex/<HEX>`, notes, et lien YouTube cliquable. Les remarques écrites **sous** « Mes notes » sont conservées à chaque régénération.
- **Liste :** [[Paints/Wishlist/Index|Peintures à acheter]], avec la roue « À acheter » en tête de page.
- **Photos :** `Paints/Wishlist/attachments/<marque>-<nom>.jpg` — même traitement que les peintures possédées (1600 px max, JPEG, sans EXIF/GPS).
- **Vidéo optionnelle :** `--video-url` (ou `source_url`). Une vraie miniature (`maxresdefault` / `sddefault` / `hqdefault`) est enregistrée dans `attachments/yt-<id>.jpg` et embarquée sur la fiche. Le placeholder gris YouTube 120×90 (typique d'une vidéo privée) n'est **pas** embarqué : seul le lien, marqué « (vidéo privée) », est affiché. Aucune fiche n'est créée dans `Videos/` pour ces liens.
- Les tableaux de peintures, `Paints/By-Hex/`, `Paints/By-Type/` et `Paints/Index` affichent 🛒 (lien vers la fiche) pour les peintures à acheter.

```bash
# Une peinture + sa photo
Technical/scripts/add_wishlist --brand "Kaleido Colorworks" --name "Zirconium Black" photo.jpg
# Notes + lien YouTube (miniature téléchargée si elle est réelle)
Technical/scripts/add_wishlist --brand "AK Interactive" --name "Radiant Flesh" \
    --notes "Pourquoi l'acheter" --video-url 'https://youtu.be/VIDEO_ID'
# Peinture absente de paints_db : préciser type et hex si connus
Technical/scripts/add_wishlist --brand Kimera --name "The Red" --type Acrylique --hex D02020 --notes "…"
# Photo d'étagère, sans peinture précise → « Photos à identifier »
Technical/scripts/add_wishlist etagere.jpg
# Retirer (les photos restent dans attachments/)
Technical/scripts/add_wishlist --remove --brand Citadel --name "Abaddon Black"
Technical/scripts/add_wishlist --list
```

Chaque appel régénère tout le coffre (sauf `--no-render`).

## Nuancier circulaire

Généré à chaque `ingest`, `ingest --render-only`, `add_owned` et `add_wishlist` :

| Fichier | Rôle |
| --- | --- |
| `Paints/Nuancier.md` | Note Obsidian : statuts (Possédées, Pas possédées, À acheter, Vues en vidéo, Toutes) et, pour Possédées / Pas possédées, roues séparées Aérographe / Huile / Acrylique / Émail. Aucun plugin. |
| `Paints/attachments/nuancier-{toutes,possedees,pas-possedees,a-acheter,vues}.svg` | Roues d'ensemble par statut. |
| `Paints/attachments/nuancier-{statut}-{categorie}.svg` | Roues de combinaison (ex. `nuancier-pas-possedees-huile.svg`), uniquement si le groupe n'est pas vide. |
| `Paints/Nuancier.html` | Version interactive autonome : deux rangées de filtres combinables (statut × catégorie), sans CDN, hors ligne. |
| `Technical/config/nuancier.yaml` | Nom du coffre pour les liens `obsidian://`, types exclus (Medium, Vernis). |

Lecture de la roue : les couleurs sont rangées par teinte autour du cercle, dans le sens horaire à partir du rouge en haut (rouge → orange → jaune → vert → bleu → violet). Quand un anneau est plein, les cases sont réparties régulièrement dans cet ordre, l'angle n'est donc plus exact (beaucoup de bruns prennent de la place), les anneaux vont des neutres (gris, noirs, blancs, métaux, au centre) au foncé, au moyen, puis au clair (extérieur). Chaque case affiche son hex ; ● = possédée. Les anneaux se dédoublent automatiquement quand il y a trop de couleurs pour garder les hex lisibles.

« Toutes » = `paints_db.yaml` + peintures citées dans les vidéos + peintures possédées + peintures à acheter. « Vues » = citée dans au moins une fiche vidéo. « Possédées » = dans `owned_paints.yaml`. « Pas possédées » = absente de cette liste. « À acheter » = dans `wishlist_paints.yaml`. Une peinture peut appartenir à plusieurs filtres de statut.

Catégories (déduites automatiquement, surcharge possible via `wheel_group` dans `paints_db.yaml`) : **Aérographe** (Vallejo Model Air / Game Air / Metal Color, Tamiya, Kaleido Colorworks, gammes Air / XF / X), **Huile** (`type: Huile`), **Acrylique** (acryliques au pinceau, Contrast, lavis acryliques, métalliques au pinceau, primers), **Émail** (émaux / effets, ex. AK Winter Streaking Grime).

Pourquoi deux formats : Obsidian **n'ouvre pas** les `.html` et retire `<script>` du HTML des notes ([doc HTML](https://help.obsidian.md/html), [formats acceptés](https://help.obsidian.md/file-formats)). Le `.svg` est un format d'image natif, donc la note marche partout sans plugin. Le `.html` reste invisible dans Obsidian (sauf si « Détecter toutes les extensions » est activé) et ne gêne rien.

Le HTML : deux rangées de filtres combinables, Statut (Toutes, Possédées, Pas possédées, À acheter, Vues en vidéo) et Catégorie (Tous, Aérographe, Huile, Acrylique, Émail s'il y en a), avec le nombre de peintures à jour sur chaque bouton. Clic ou toucher sur une couleur → fiche (nom, marque, type, catégorie, hex, photo, statut possédée / pas possédée / à acheter, vidéos avec liens YouTube et `obsidian://open?vault=…`). La recherche (nom, marque, hex, catégorie) et Échap pour fermer ont besoin de JavaScript, comme les filtres combinés ; sans JS, la roue « Toutes » reste visible. Si ton coffre ne s'appelle pas `Miniature-Bot` dans Obsidian, change `vault_name` dans `Technical/config/nuancier.yaml` puis `--render-only`.

Note : dans les tableaux, les `|` des liens `[[cible|alias]]` sont échappés en `\|`, comme l'exige Obsidian.
