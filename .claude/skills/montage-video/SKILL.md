---
name: montage-video
description: Monter une vidéo (coupes, transitions, effets, titres, musique, sous-titres) avec l'outil claudecut de ce dépôt. À utiliser dès que l'utilisateur demande de monter, couper, assembler, sous-titrer ou exporter une vidéo.
---

# Montage vidéo avec claudecut

Lis `CLAUDE.md` à la racine du dépôt et suis sa « Méthode de travail ».
Format complet de la timeline : `docs/TIMELINE.md`. Exemples : `examples/`.

Points essentiels :

1. Toujours **regarder** les rushes avant de choisir des points in/out :
   `claudecut sheet <rush> -o analysis/<nom>_sheet.png` puis ouvrir l'image avec Read.
2. Pour la parole : `claudecut transcribe` (ou `claudecut silences`) pour couper au bon mot.
3. Écrire `timeline.json`, puis `claudecut check timeline.json` et utiliser les
   `timeline_start` affichés pour placer textes et musique.
4. `claudecut preview` → `claudecut sheet export/preview.mp4 --count 16` → Read → corriger.
5. `claudecut render timeline.json` pour l'export final, puis faire une dernière planche
   contact du fichier final avant de le présenter.

Si l'utilisateur ne précise pas : 1920x1080 à 30 i/s, coupes franches,
transitions `fade` de 0.5 s entre séquences, musique à 0.3 avec `duck: true`,
`master.normalize: true`. Format vertical (1080x1920, `fit: cover`) pour TikTok/Reels/Shorts.
