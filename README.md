# 🎬 claudecut — un banc de montage vidéo pour Claude

Faites monter vos vidéos par Claude comme dans Premiere Pro : **coupes, transitions,
effets visuels, étalonnage, titres animés, logos, picture-in-picture, musique avec
ducking, sous-titres automatiques, formats verticaux**…

Le principe : Claude écrit une **timeline JSON** (l'équivalent du projet Premiere),
`claudecut` la rend en vidéo avec FFmpeg. Claude peut aussi **regarder** les rushes
(planches contact horodatées) et **écouter** (transcription, détection de silences)
pour choisir ses points de coupe, puis vérifier visuellement son propre montage.

```
rushes ──► claudecut sheet / transcribe / silences ──► Claude lit et choisit
                                                           │
                         timeline.json  ◄──────────────────┘
                              │
             claudecut check → preview → sheet (vérif) → render ──► export/final.mp4
```

## Installation

Prérequis : **Python 3.9+** et **FFmpeg** (`sudo apt install ffmpeg` / `brew install ffmpeg`
/ `winget install ffmpeg`).

```bash
git clone https://github.com/<vous>/claude-video-editor.git
cd claude-video-editor
pip install -e .
# Optionnel, pour la transcription et les sous-titres automatiques :
pip install -e .[transcribe]
```

## L'application de montage (interface + IA gratuite hors ligne)

Double-cliquez sur **`Lancer-Monteur.bat`** (Windows), ou lancez `claudecut app`.
Le monteur s'ouvre dans votre navigateur ; tout reste sur votre PC.

1. **Créez un projet** et ajoutez la vidéo (glisser-déposer, ou chemin du fichier
   pour les très gros lives : il est utilisé sans copie).
2. **Analysez** : volume sonore seconde par seconde (rapide), et en option la
   transcription de la parole (plus lent, nécessite `pip install faster-whisper`).
3. **Montage automatique**, sans IA payante ni internet :
   - *Best-of* : les moments les plus forts (pics de volume, mots de réaction,
     « non non non ! »…) jusqu'à la durée visée, avec intro, outro, zooms et textes ;
   - *Derush* : toute la vidéo sans les blancs (jump cuts) ;
   - *Shorts* : 3 extraits verticaux avec fond flouté, accroche et gros sous-titres.
4. **Retouchez** : lecteur avec sismographe du live (extraits retenus en jaune),
   entrée/sortie au clavier (`I`, `O`, `A` pour ajouter, `J`/`L` ±5 s, flèches ±1 s),
   réordonner, zoom, transition, vitesse, texte gag, chapitre, musique avec ducking,
   recherche dans ce qui a été dit, « Lire le montage » sans attendre de rendu.
5. **Exportez** : aperçu rapide ou vidéo finale, avec barre de progression.

## Utilisation avec Claude (Claude Code)

1. Ouvrez le dépôt avec Claude Code (`claude` dans le dossier).
2. Créez un projet : `claudecut init projets/mon-film` et déposez vos vidéos dans
   `projets/mon-film/rushes/`, vos musiques dans `music/`, logos dans `assets/`.
3. Demandez simplement, par exemple :
   > « Monte une vidéo de 60 secondes à partir des rushes de projets/mon-film,
   > avec un titre d'intro, des transitions douces, un look ciné, la musique en fond
   > et des sous-titres. Fais aussi une version verticale pour Instagram. »

Claude suit les instructions de [`CLAUDE.md`](CLAUDE.md) (et le skill
`.claude/skills/montage-video`) : il analyse les rushes, écrit la timeline, fait un
aperçu, le regarde, corrige, puis exporte.

## Exemple de timeline

```json
{
  "output": { "path": "export/final.mp4", "width": 1920, "height": 1080, "fps": 30 },
  "clips": [
    { "color": "black", "duration": 2.5 },
    { "source": "rushes/plage.mp4", "in": 12.4, "out": 18,
      "effects": ["cinematic", { "type": "zoom", "to": 1.15 }],
      "transition": { "type": "fade", "duration": 0.8 } },
    { "source": "rushes/drone.mp4", "in": 3, "out": 11, "speed": 2,
      "transition": "slideleft" },
    { "image": "assets/photo.jpg", "duration": 3,
      "effects": [{ "type": "zoom", "to": 1.3 }, "fade_out"], "transition": "dissolve" }
  ],
  "overlays": [
    { "type": "text", "text": "Été 2026", "start": 0.3, "end": 2.4, "size": 110, "slide": true },
    { "type": "image", "source": "assets/logo.png", "position": "top-right", "width": 200, "opacity": 0.8 }
  ],
  "audio": [
    { "source": "music/theme.mp3", "volume": 0.35, "fade_in": 1, "fade_out": 2, "loop": true, "duck": true }
  ],
  "master": { "normalize": true }
}
```

Référence complète : [`docs/TIMELINE.md`](docs/TIMELINE.md).

## Commandes

| Commande | Rôle |
|---|---|
| `claudecut init <dossier>` | Crée un projet (rushes/, music/, assets/, export/, timeline.json) |
| `claudecut probe <fichiers>` | Durée, résolution, fps, audio |
| `claudecut sheet <vidéo>` | Planche contact horodatée (pour que Claude « voie ») |
| `claudecut frame <vidéo> <t>` | Une image à un instant précis |
| `claudecut scenes <vidéo>` | Détection des changements de plan |
| `claudecut silences <vidéo>` | Détection des silences |
| `claudecut transcribe <vidéo>` | Transcription horodatée → .srt + captions (faster-whisper) |
| `claudecut autocut <vidéo>` | Jump cut automatique (supprime les blancs) → timeline |
| `claudecut waveform <audio>` | Image de la forme d'onde |
| `claudecut check <timeline>` | Valide et affiche la position de chaque clip |
| `claudecut preview <timeline>` | Rendu rapide demi-résolution (`--start/--end` pour un passage) |
| `claudecut render <timeline>` | Rendu final (`--dry-run` pour voir la commande FFmpeg) |
| `claudecut effects` | Liste des effets et transitions |
| `claudecut app` | Ouvre l'application de montage dans le navigateur |

## Ce qui est disponible

- **Montage** : in/out, vitesse (ralenti/accéléré avec audio), images fixes, fonds de couleur,
  recadrage auto (`contain`/`cover`), n'importe quelle résolution (16:9, 9:16, 1:1, 4K).
- **Transitions** : ~45 (fondu, fondu au noir/blanc, dissolve, wipes, slides, cercle,
  zoom, pixelisation, flou…).
- **Effets vidéo** : étalonnage, N&B, sépia, température, looks `cinematic`/`vintage`,
  LUT .cube, flou, netteté, vignette, grain, pixelisation, miroir, rotation, crop,
  zoom Ken Burns, tremblement, stabilisation, fondus, inversion, chroma key, letterbox,
  + n'importe quel filtre FFmpeg brut.
- **Incrustations** : textes animés (fondu, glissement, contour, fond), logos,
  picture-in-picture, fond vert.
- **Audio** : musiques multiples, boucle, fondus, ducking automatique sous la voix,
  nettoyage voix, débruitage, normalisation loudness -16 LUFS.
- **Sous-titres** : liste simple dans la timeline, fichier .srt/.ass, ou génération
  automatique par transcription.

## Essayer la démo

```bash
scripts/make_demo_media.sh            # génère des rushes synthétiques
cd examples/demo
claudecut render timeline.json        # → export/demo.mp4 (16:9)
claudecut render reel_vertical.json   # → export/reel.mp4  (9:16)
claudecut sheet export/demo.mp4       # planche contact du résultat
```

## Développement

```bash
pip install -e .[dev]
python -m pytest -q
```

Ajouter un effet : une fonction dans `claudecut/effects.py`, enregistrée dans
`VIDEO_EFFECTS` ou `AUDIO_EFFECTS`. Aucune autre modification nécessaire.

Licence MIT.
