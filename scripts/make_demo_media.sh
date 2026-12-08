#!/usr/bin/env bash
# Génère des médias synthétiques pour tester claudecut sans vrais rushes.
# Usage : scripts/make_demo_media.sh [dossier]   (défaut : examples/demo)
set -euo pipefail
D="${1:-examples/demo}"
mkdir -p "$D/rushes" "$D/music" "$D/assets"
FONT=$(fc-match -f '%{file}' "DejaVu Sans:bold" 2>/dev/null || true)
q() { ffmpeg -loglevel error -y "$@"; }
q -f lavfi -i testsrc2=s=1280x720:r=30:d=8 -f lavfi -i "sine=f=440:d=8" -shortest -c:v libx264 -c:a aac "$D/rushes/plan_a.mp4"
q -f lavfi -i "mandelbrot=s=1920x1080:r=25" -t 6 -c:v libx264 "$D/rushes/plan_b.mp4"
q -f lavfi -i "life=s=640x480:mold=10:r=30:ratio=0.1:death_color=#C83232:life_color=#00ff00,scale=1080:1920" -f lavfi -i "sine=f=220:d=6" -t 6 -c:v libx264 -c:a aac "$D/rushes/vertical.mp4"
q -f lavfi -i testsrc=s=1280x720:r=30:d=10 -f lavfi -i "aevalsrc='if(between(t,0,2)+between(t,3.5,6)+between(t,8,10),0.4*sin(2*PI*300*t),0)':d=10" -c:v libx264 -c:a aac "$D/rushes/interview.mp4"
q -f lavfi -i "aevalsrc='0.2*sin(2*PI*330*t)*(0.6+0.4*sin(2*PI*0.5*t))|0.2*sin(2*PI*495*t)':d=40" "$D/music/musique.mp3"
q -f lavfi -i "gradients=s=800x600:d=1" -frames:v 1 "$D/assets/photo.jpg"
if [ -n "$FONT" ]; then
  q -f lavfi -i "color=c=orange:s=300x120,drawtext=fontfile=$FONT:text=LOGO:fontsize=60:fontcolor=white:x=(w-tw)/2:y=(h-th)/2" -frames:v 1 "$D/assets/logo.png"
else
  q -f lavfi -i "color=c=orange:s=300x120" -frames:v 1 "$D/assets/logo.png"
fi
echo "Médias de démo créés dans $D/"
