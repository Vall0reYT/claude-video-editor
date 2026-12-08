"""Interface en ligne de commande : `claudecut <commande> ...`."""

from __future__ import annotations

import argparse
import json
import os
import sys
import time

from . import __version__
from .utils import ClaudeCutError, parse_time, require_ffmpeg

TEMPLATE = {
    "output": {"path": "export/final.mp4", "width": 1920, "height": 1080, "fps": 30},
    "clips": [
        {"color": "black", "duration": 2.5},
        {"source": "rushes/MON_RUSH.mp4", "in": 0, "out": 5,
         "effects": [{"type": "cinematic"}], "transition": {"type": "fade", "duration": 0.6}},
    ],
    "overlays": [
        {"type": "text", "text": "Mon titre", "start": 0.3, "end": 2.3, "position": "center",
         "size": 90, "fade": 0.4, "slide": True},
    ],
    "audio": [
        {"source": "music/MA_MUSIQUE.mp3", "volume": 0.35, "fade_in": 1, "fade_out": 2,
         "loop": True, "duck": True},
    ],
    "master": {"normalize": True},
}


def _print(obj):
    print(json.dumps(obj, indent=2, ensure_ascii=False))


def cmd_init(a):
    d = a.dir
    for sub in ("rushes", "music", "assets", "export", "analysis"):
        os.makedirs(os.path.join(d, sub), exist_ok=True)
    p = os.path.join(d, "timeline.json")
    if os.path.exists(p) and not a.force:
        raise ClaudeCutError(f"{p} existe déjà (utilisez --force pour l'écraser).")
    with open(p, "w", encoding="utf-8") as fh:
        json.dump(TEMPLATE, fh, indent=2, ensure_ascii=False)
    print(f"Projet créé dans {d}/ : rushes/, music/, assets/, export/, analysis/, timeline.json")


def cmd_probe(a):
    from .utils import probe
    _print([probe(p) for p in a.files] if len(a.files) > 1 else probe(a.files[0]))


def cmd_check(a):
    from .timeline import load, summary
    _print(summary(load(a.timeline)))


def cmd_render(a, preview=False):
    from .render import render
    from .timeline import load
    tl = load(a.timeline)
    out = a.output
    if preview and not out:
        out = os.path.join(os.path.dirname(tl["output"]["path"]), "preview.mp4")
    rs = parse_time(a.start) if a.start is not None else None
    re_ = parse_time(a.end) if a.end is not None else None
    t0 = time.time()
    res = render(tl, out_path=out, preview=preview, scale=a.scale, range_start=rs, range_end=re_,
                 dry_run=a.dry_run, verbose=a.verbose)
    if a.dry_run:
        print(res)
    else:
        print(f"✔ Rendu terminé en {time.time() - t0:.1f}s → {res} "
              f"(durée timeline {tl['duration']:.2f}s)")


def cmd_sheet(a):
    from .analyze import contact_sheet
    out = a.output or os.path.splitext(a.video)[0] + "_sheet.png"
    _print(contact_sheet(a.video, out, count=a.count, cols=a.cols, width=a.width,
                         start=parse_time(a.start) or 0.0,
                         end=parse_time(a.end) if a.end else None))


def cmd_frame(a):
    from .analyze import frame
    out = a.output or os.path.splitext(a.video)[0] + f"_{parse_time(a.time):.2f}.png"
    print(frame(a.video, parse_time(a.time), out, width=a.width))


def cmd_scenes(a):
    from .analyze import scenes
    _print({"cuts": scenes(a.video, a.threshold)})


def cmd_silences(a):
    from .analyze import silences
    _print(silences(a.video, a.noise, a.min))


def cmd_waveform(a):
    from .analyze import waveform
    print(waveform(a.file, a.output or os.path.splitext(a.file)[0] + "_wave.png"))


def cmd_autocut(a):
    from .analyze import autocut
    _print(autocut(a.video, a.output, a.noise, a.min, a.padding))


def cmd_transcribe(a):
    from .analyze import transcribe
    prefix = a.output or os.path.splitext(a.file)[0]
    _print(transcribe(a.file, prefix, model=a.model, language=a.language, chunk_minutes=a.chunk))


def cmd_effects(a):
    from .effects import AUDIO_EFFECTS, TRANSITION_ALIASES, TRANSITIONS, VIDEO_EFFECTS
    print("EFFETS VIDÉO (clips[].effects, master.effects)")
    for k, (_, d) in VIDEO_EFFECTS.items():
        print(f"  {k:<12} {d}")
    print("\nEFFETS AUDIO (clips[].audio_effects, audio[].effects, master.audio_effects)")
    for k, (_, d) in AUDIO_EFFECTS.items():
        print(f"  {k:<12} {d}")
    print("\nTRANSITIONS (clips[].transition.type)")
    print("  " + ", ".join(TRANSITIONS))
    print("  alias : " + ", ".join(f"{k}→{v}" for k, v in TRANSITION_ALIASES.items()))


def cmd_app(a):
    from .app.server import serve
    serve(root=a.dir, port=a.port, open_browser=not a.no_browser)


def build_parser():
    p = argparse.ArgumentParser(prog="claudecut",
                                description="Montage vidéo piloté par timeline JSON (FFmpeg).")
    p.add_argument("--version", action="version", version=__version__)
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("init", help="Créer un dossier projet avec une timeline modèle")
    s.add_argument("dir", nargs="?", default=".")
    s.add_argument("--force", action="store_true")
    s.set_defaults(fn=cmd_init)

    s = sub.add_parser("probe", help="Infos d'un ou plusieurs médias (durée, résolution, fps, audio)")
    s.add_argument("files", nargs="+")
    s.set_defaults(fn=cmd_probe)

    s = sub.add_parser("check", help="Valider une timeline et afficher la position de chaque clip")
    s.add_argument("timeline")
    s.set_defaults(fn=cmd_check)

    for name, prev in (("render", False), ("preview", True)):
        s = sub.add_parser(name, help="Rendu final" if not prev else "Rendu rapide basse résolution")
        s.add_argument("timeline")
        s.add_argument("-o", "--output")
        s.add_argument("--scale", type=float, default=None,
                       help="Facteur de résolution (preview : 0.5 par défaut)")
        s.add_argument("--start", help="Ne rendre qu'à partir de cet instant")
        s.add_argument("--end", help="Ne rendre que jusqu'à cet instant")
        s.add_argument("--dry-run", action="store_true", help="Afficher la commande FFmpeg")
        s.add_argument("-v", "--verbose", action="store_true")
        s.set_defaults(fn=lambda a, prev=prev: cmd_render(a, preview=prev))

    s = sub.add_parser("sheet", help="Planche contact horodatée d'une vidéo (pour la « voir »)")
    s.add_argument("video")
    s.add_argument("-o", "--output")
    s.add_argument("--count", type=int, default=12)
    s.add_argument("--cols", type=int, default=4)
    s.add_argument("--width", type=int, default=400)
    s.add_argument("--start")
    s.add_argument("--end")
    s.set_defaults(fn=cmd_sheet)

    s = sub.add_parser("frame", help="Extraire une image à un instant donné")
    s.add_argument("video")
    s.add_argument("time")
    s.add_argument("-o", "--output")
    s.add_argument("--width", type=int, default=960)
    s.set_defaults(fn=cmd_frame)

    s = sub.add_parser("scenes", help="Détecter les changements de plan")
    s.add_argument("video")
    s.add_argument("--threshold", type=float, default=0.3)
    s.set_defaults(fn=cmd_scenes)

    s = sub.add_parser("silences", help="Détecter les silences")
    s.add_argument("video")
    s.add_argument("--noise", type=float, default=-30, help="Seuil en dB (défaut -30)")
    s.add_argument("--min", type=float, default=0.5, help="Durée minimale (s)")
    s.set_defaults(fn=cmd_silences)

    s = sub.add_parser("waveform", help="Image de la forme d'onde audio")
    s.add_argument("file")
    s.add_argument("-o", "--output")
    s.set_defaults(fn=cmd_waveform)

    s = sub.add_parser("autocut", help="Supprimer les silences → timeline jump-cut")
    s.add_argument("video")
    s.add_argument("-o", "--output", default="autocut.json")
    s.add_argument("--noise", type=float, default=-30)
    s.add_argument("--min", type=float, default=0.6)
    s.add_argument("--padding", type=float, default=0.15)
    s.set_defaults(fn=cmd_autocut)

    s = sub.add_parser("transcribe", help="Transcrire (faster-whisper) → .srt + captions")
    s.add_argument("file")
    s.add_argument("-o", "--output", help="Préfixe des fichiers de sortie")
    s.add_argument("--model", default="small")
    s.add_argument("--language", default=None, help="ex. fr (sinon détection automatique)")
    s.add_argument("--chunk", type=float, default=20, help="Taille des morceaux en minutes")
    s.set_defaults(fn=cmd_transcribe)

    s = sub.add_parser("app", help="Ouvrir l'application de montage (interface web locale)")
    s.add_argument("--dir", default="projets", help="Dossier des projets (défaut : projets)")
    s.add_argument("--port", type=int, default=8765)
    s.add_argument("--no-browser", action="store_true", help="Ne pas ouvrir le navigateur")
    s.set_defaults(fn=cmd_app)

    s = sub.add_parser("effects", help="Lister effets et transitions disponibles")
    s.set_defaults(fn=cmd_effects)
    return p


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        if args.cmd not in ("effects", "init"):
            require_ffmpeg()
        args.fn(args)
    except ClaudeCutError as e:
        print(f"✖ {e}", file=sys.stderr)
        sys.exit(1)
    except KeyboardInterrupt:
        sys.exit(130)
    except BrokenPipeError:
        sys.stderr.close()


if __name__ == "__main__":
    main()
