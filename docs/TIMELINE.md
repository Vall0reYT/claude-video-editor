# Référence du format timeline

Un fichier timeline est un objet JSON. Les temps acceptent des secondes (`12.5`)
ou des timecodes (`"01:02.5"`, `"00:01:02.500"`). Les chemins sont relatifs au
fichier timeline.

```json
{
  "output":   { ... },
  "clips":    [ ... ],
  "overlays": [ ... ],
  "audio":    [ ... ],
  "captions": [ ... ],
  "captions_style": { ... },
  "subtitles": { ... },
  "master":   { ... }
}
```

## `output`

| Clé | Défaut | Description |
|---|---|---|
| `path` | `export/output.mp4` | Fichier de sortie (`.mp4`, `.mov`, `.mkv` → H.264/AAC ; `.webm` → VP9/Opus) |
| `width`, `height` | 1920, 1080 | Résolution (arrondie au pair) |
| `fps` | 30 | Images par seconde |
| `crf` | 20 | Qualité H.264 (18 = très bon, 23 = standard, 28 = léger) |
| `preset` | `veryfast` | Vitesse d'encodage (`medium`/`slow` = fichiers plus petits) |
| `audio_bitrate` | `192k` | Débit audio |
| `background` | `black` | Couleur des bandes quand `fit: contain` |

## `clips` — la séquence principale

Les clips sont mis bout à bout dans l'ordre. Trois sortes de clips :

```json
{ "source": "rushes/a.mp4", "in": 3.2, "out": 9 }
{ "image": "assets/photo.jpg", "duration": 4 }
{ "color": "black", "duration": 2 }
```

| Clé | Défaut | Description |
|---|---|---|
| `in` / `out` | 0 / fin | Points d'entrée et de sortie dans la source |
| `duration` | — | Alternative à `out` (durée finale, vitesse comprise). Obligatoire pour image/color |
| `speed` | 1 | 0.5 = ralenti ×2, 2 = accéléré ×2 (audio inclus) |
| `fit` | `contain` | `contain` (bandes), `cover` (recadre pour remplir), `stretch` (déforme) |
| `volume` | 1 | Volume du son du clip |
| `mute` | false | Couper le son du clip |
| `effects` | [] | Effets vidéo, appliqués dans l'ordre |
| `audio_effects` | [] | Effets audio |
| `transition` | — | Transition **depuis le clip précédent** : `"fade"` ou `{"type":"fade","duration":0.5}` |

Une transition fait se chevaucher les deux clips : la durée totale diminue de la
durée de la transition. `claudecut check` affiche la position réelle de chaque clip.

### Effets vidéo

Un effet s'écrit `"grayscale"` ou `{"type": "blur", "amount": 6}`.

| Effet | Paramètres |
|---|---|
| `color` | `brightness` (-1..1), `contrast` (0..3), `saturation` (0..3), `gamma` |
| `brightness` / `contrast` / `saturation` | `value` |
| `grayscale`, `sepia` | — |
| `temperature` | `value` (Kelvin : 3500 chaud, 8000 froid) |
| `cinematic` | look ciné (teal & orange, vignette) |
| `vintage` | courbes vintage + grain + vignette |
| `lut` | `file` (.cube) |
| `blur` | `amount` |
| `sharpen` | `amount` |
| `vignette` | `angle` (0..1.5) |
| `grain` | `amount` |
| `pixelate` | `size` |
| `mirror`, `flip` | — |
| `rotate` | `degrees` |
| `crop` | `x`, `y`, `w`, `h` (fractions 0..1), puis remise à l'échelle |
| `zoom` | `from`, `to`, `focus` (`center`/`top`/`bottom`/`left`/`right`) — effet Ken Burns |
| `shake` | `amount` |
| `stabilize` | — |
| `fade_in` / `fade_out` | `duration`, `color` |
| `reverse` | — (clips courts uniquement) |
| `chromakey` | `color`, `similarity`, `blend` |
| `letterbox` | `ratio` (2.39 par défaut) |
| `ffmpeg` | `filter` : filtre FFmpeg brut |

### Effets audio

`fade_in`, `fade_out` (`duration`), `volume` (`value`), `denoise` (`amount`),
`highpass` / `lowpass` (`freq`), `voice` (nettoyage voix), `echo` (`delay`, `decay`),
`ffmpeg` (`filter`).

### Transitions

`fade`, `fadeblack`, `fadewhite`, `dissolve`, `wipeleft/right/up/down`,
`slideleft/right/up/down`, `smoothleft/right/up/down`, `circleopen`, `circleclose`,
`circlecrop`, `rectcrop`, `radial`, `pixelize`, `hblur`, `zoomin`, `squeezeh`,
`squeezev`, `diagtl/tr/bl/br`, `hlslice`, `hrslice`, `vuslice`, `vdslice`,
`vertopen/close`, `horzopen/close`, `fadegrays`, `coverleft/right`, `revealleft/right`, `distance`.

Alias : `crossfade`, `cross_dissolve`, `dip_to_black`, `dip_to_white`, `zoom`, `blur`,
`push_left`, `push_right`.

## `overlays` — textes, logos, incrustations

Positionnés en temps **sur la timeline finale** (`start`/`end`, `end` absent = jusqu'à la fin).

`position` : `center`, `top`, `bottom`, `left`, `right`, `top-left`, `top-right`,
`bottom-left`, `bottom-right`, `lower-third`, ou `{"x": 0.1, "y": 0.8}` (fractions de
l'image) ou des expressions FFmpeg (`{"x": "(w-tw)/2", "y": "h*0.7"}`).

Toutes les tailles sont exprimées pour une vidéo 1080p et mises à l'échelle.

### Texte

```json
{ "type": "text", "text": "Mon titre\nSous-titre", "start": 0.5, "end": 3,
  "position": "center", "size": 90, "color": "white", "font": "assets/MaPolice.ttf",
  "fade": 0.4, "slide": true, "box": false, "box_color": "black@0.55",
  "outline": 3, "outline_color": "black", "shadow": true }
```

### Image (logo, watermark, sticker)

```json
{ "type": "image", "source": "assets/logo.png", "start": 0, "position": "top-right",
  "width": 220, "opacity": 0.85, "fade": 0.3 }
```

### Vidéo (picture-in-picture, fond vert)

```json
{ "type": "video", "source": "rushes/cam.mp4", "in": 2, "start": 10, "end": 20,
  "position": "bottom-right", "width": 480, "border": 4, "border_color": "white",
  "chromakey": true, "audio": false, "volume": 1 }
```

## `audio` — musique, voix off, bruitages

```json
{ "source": "music/theme.mp3", "start": 0, "in": 0, "end": null, "volume": 0.3,
  "fade_in": 1.5, "fade_out": 2, "loop": true, "duck": true, "duck_amount": 8,
  "effects": [] }
```

- `start` : position sur la timeline ; `in` : point d'entrée dans le fichier.
- `loop` : boucle la piste jusqu'à `end` ou la fin de la vidéo.
- `duck` : baisse automatiquement la piste quand le son des clips (voix) est présent.

## `captions` — sous-titres simples

```json
"captions": [ { "text": "Bonjour à tous", "start": 1.2, "end": 2.8 } ],
"captions_style": { "size": 46, "position": "bottom", "box": true, "color": "white" }
```

`claudecut transcribe` produit un fichier `.captions.json` directement utilisable.

## `subtitles` — fichier .srt / .ass incrusté

```json
"subtitles": { "file": "analysis/interview.srt", "style": "FontSize=22,Outline=2" }
```

## `master` — traitement global

```json
"master": { "normalize": true, "effects": ["cinematic"], "audio_effects": [{"type": "fade_out", "duration": 1}] }
```

- `normalize` : loudness EBU R128 à -16 LUFS (standard web/réseaux sociaux).
- `effects` / `audio_effects` : appliqués à toute la vidéo, après les incrustations.
