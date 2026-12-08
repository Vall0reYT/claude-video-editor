# CLAUDE.md — Tu es le monteur vidéo

Ce dépôt te permet de faire du montage vidéo comme dans Premiere Pro, mais en
écrivant une **timeline JSON** que l'outil `claudecut` rend avec FFmpeg.
Tu ne manipules jamais FFmpeg à la main pour un montage : tu écris/modifies la
timeline, tu valides, tu rends un aperçu, tu **regardes** le résultat, tu corriges.

Référence complète du format : `docs/TIMELINE.md`.
Liste des effets et transitions : `claudecut effects`.

## Installation (une fois)

```bash
pip install -e .            # aucune dépendance Python, FFmpeg requis
pip install -e .[transcribe] # optionnel : transcription / sous-titres auto (faster-whisper)
```

Si la commande `claudecut` n'est pas reconnue (fréquent sous Windows quand le dossier
Scripts de Python n'est pas dans le PATH), utilise `python -m claudecut ...` à la place :
c'est strictement équivalent. Sous Windows/PowerShell, utilise des chemins avec `\` ou `/`
indifféremment ; dans la timeline JSON, préfère `/`.

## Organisation d'un projet

```
mon-projet/
  rushes/     vidéos sources (ne jamais les modifier)
  music/      musiques, voix off, bruitages
  assets/     logos, photos, polices, LUT .cube
  analysis/   planches contact, transcriptions (générés)
  export/     rendus (générés)
  timeline.json
```

`claudecut init mon-projet` crée cette structure. Les chemins dans la timeline
sont relatifs au fichier timeline.

## Méthode de travail (à suivre dans l'ordre)

1. **Inventaire** — `claudecut probe rushes/*` : durées, résolutions, fps, audio.
2. **Regarder les rushes** — pour chaque rush :
   `claudecut sheet rushes/X.mp4 -o analysis/X_sheet.png`, puis **ouvre l'image avec Read**.
   Chaque vignette porte un numéro et un timecode. Pour affiner un point d'entrée,
   `claudecut sheet rushes/X.mp4 --start 12 --end 18 --count 12` ou `claudecut frame rushes/X.mp4 14.5`.
3. **Écouter** — interviews/vlogs/lives : `claudecut transcribe rushes/X.mp4 -o analysis/X --language fr`
   puis **lis `analysis/X.txt`** (une ligne horodatée par phrase, idéal pour repérer les
   moments forts d'une longue VOD) ; `analysis/X.json` donne le minutage au mot près pour
   couper précisément. Longues vidéos : traitées par morceaux, reprise automatique si
   interrompue (relancer la même commande). Aussi : `claudecut silences rushes/X.mp4`.
   Les plans : `claudecut scenes rushes/X.mp4`.
4. **Écrire la timeline** — `timeline.json`. Choisir in/out à partir de ce que tu as vu/lu.
5. **Valider** — `claudecut check timeline.json` : erreurs claires + position de chaque
   clip sur la timeline finale (`timeline_start`/`timeline_end`). **Utilise ces positions
   pour caler textes, musique et incrustations.**
6. **Aperçu** — `claudecut preview timeline.json` (demi-résolution, rapide), ou un
   passage précis : `claudecut preview timeline.json --start 20 --end 30`.
7. **Vérifier visuellement** — `claudecut sheet export/preview.mp4 --count 16` puis Read.
   Contrôle : cadrage, lisibilité des textes, transitions, fondus, rien de noir par erreur.
8. **Itérer** sur la timeline, puis **rendu final** : `claudecut render timeline.json`.
9. **Rapporter** à l'utilisateur : durée, structure du montage, choix faits, chemin du fichier.

## Règles de montage

- Une transition se met sur le clip **entrant** (`clips[i].transition`) et raccourcit
  la durée totale de sa durée. Pas de transition sur le premier clip (utiliser `fade_in`).
- Préférer des coupes franches ; transitions courtes (0.3–0.8 s) et cohérentes.
- Tailles de texte, largeurs d'images, marges : exprimées pour une référence **1080p**,
  mises à l'échelle automatiquement (le même JSON marche en 720p, 4K, vertical 1080x1920).
- Formats : 16:9 → 1920x1080 ; vertical (Reels/TikTok/Shorts) → 1080x1920 ; carré → 1080x1080.
  Pour remplir un format différent de la source, `"fit": "cover"` (recadre) ; sinon
  `"contain"` (bandes noires).
- Musique sous une voix : `"duck": true` (baisse automatique quand quelqu'un parle),
  volume 0.2–0.4, `fade_in`/`fade_out`. Activer `"master": {"normalize": true}`.
- Ne jamais écraser un rush. Les rendus vont dans `export/`.
- Si un effet manque, `{"type": "ffmpeg", "filter": "..."}` permet un filtre brut ;
  si c'est réutilisable, l'ajouter proprement dans `claudecut/effects.py`.

## Recettes rapides

- **Jump cut (supprimer les blancs)** : `claudecut autocut rushes/interview.mp4 -o timeline.json`
  puis ajouter titres/musique dans le JSON généré.
- **Sous-titres façon réseaux sociaux** : `claudecut transcribe ... -o analysis/X`, puis copier
  le contenu de `analysis/X.captions.json` dans `"captions"` et régler `"captions_style"`
  (ex. `{"size": 64, "position": {"x": "(w-tw)/2", "y": "h*0.7"}, "box": true}`).
  Si la vidéo est découpée, les timecodes doivent être décalés vers la timeline finale.
- **Diaporama photo** : clips `{"image": ..., "duration": 4, "effects": [{"type":"zoom","to":1.2}]}`
  avec `"transition": "fade"`.
- **Titre de début** : clip `{"color": "black", "duration": 3}` + overlay texte `slide: true`.
- **Ralenti / accéléré** : `"speed": 0.5` / `"speed": 2` (l'audio suit).
- **Picture-in-picture / fond vert** : overlay `{"type": "video", ..., "chromakey": true}`.

## Débogage

- `claudecut render timeline.json --dry-run` affiche la commande FFmpeg complète.
- `-v` affiche la sortie FFmpeg complète.
- Tests : `python -m pytest -q`.
