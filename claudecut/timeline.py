"""Chargement, normalisation et validation d'une timeline JSON.

Format (résumé — voir docs/TIMELINE.md pour la référence complète) :

{
  "output":   {"path": "export/final.mp4", "width": 1920, "height": 1080, "fps": 30},
  "clips":    [ ... séquence principale, mise bout à bout ... ],
  "overlays": [ ... textes, images, vidéos incrustées, positionnés dans le temps ... ],
  "audio":    [ ... musiques / voix off / bruitages ... ],
  "captions": [ ... sous-titres simples {text, start, end} ... ],
  "subtitles": {"file": "subs.srt"},
  "master":   {"normalize": true, "effects": [], "audio_effects": []}
}
"""

from __future__ import annotations

import json
import os

from .effects import AUDIO_EFFECTS, VIDEO_EFFECTS, resolve_transition
from .utils import ClaudeCutError, media_kind, parse_time, probe

DEFAULT_OUTPUT = {
    "path": "export/output.mp4",
    "width": 1920,
    "height": 1080,
    "fps": 30,
    "crf": 20,
    "preset": "veryfast",
    "audio_bitrate": "192k",
    "background": "black",
}

POSITIONS = {
    "center", "top", "bottom", "left", "right",
    "top-left", "top-right", "bottom-left", "bottom-right",
    "lower-third",
}


def load(path: str) -> dict:
    """Charge une timeline et résout les chemins relatifs par rapport à son dossier."""
    if not os.path.exists(path):
        raise ClaudeCutError(f"Timeline introuvable : {path}")
    with open(path, encoding="utf-8") as fh:
        try:
            data = json.load(fh)
        except json.JSONDecodeError as e:
            raise ClaudeCutError(f"JSON invalide dans {path} : {e}") from e
    base = os.path.dirname(os.path.abspath(path))
    return normalize(data, base)


def _abs(base, p):
    if p is None:
        return None
    p = os.path.expanduser(str(p))
    return p if os.path.isabs(p) else os.path.normpath(os.path.join(base, p))


def normalize(data: dict, base: str) -> dict:
    if not isinstance(data, dict):
        raise ClaudeCutError("La timeline doit être un objet JSON.")
    tl = {}
    out = dict(DEFAULT_OUTPUT)
    out.update(data.get("output", {}))
    out["path"] = _abs(base, out["path"])
    for k in ("width", "height"):
        out[k] = int(out[k]) // 2 * 2
    out["fps"] = float(out["fps"])
    tl["output"] = out
    tl["base_dir"] = base

    clips = data.get("clips") or []
    if not clips:
        raise ClaudeCutError("La timeline doit contenir au moins un clip dans 'clips'.")
    tl["clips"] = [_norm_clip(c, i, base) for i, c in enumerate(clips)]
    tl["overlays"] = [_norm_overlay(o, i, base) for i, o in enumerate(data.get("overlays") or [])]
    tl["audio"] = [_norm_audio(a, i, base) for i, a in enumerate(data.get("audio") or [])]
    tl["captions"] = list(data.get("captions") or [])
    tl["captions_style"] = dict(data.get("captions_style") or {})
    subs = data.get("subtitles")
    if isinstance(subs, str):
        subs = {"file": subs}
    if subs:
        subs = dict(subs)
        subs["file"] = _abs(base, subs.get("file"))
    tl["subtitles"] = subs
    master = dict(data.get("master") or {})
    master["effects"] = _resolve_effect_files(master.get("effects"), base)
    master["audio_effects"] = _resolve_effect_files(master.get("audio_effects"), base)
    tl["master"] = master
    _compute_positions(tl)
    return tl


def _norm_clip(c, i, base) -> dict:
    if isinstance(c, str):
        c = {"source": c}
    c = dict(c)
    where = f"clips[{i}]"
    if "image" in c:
        c["kind"], c["source"] = "image", c.pop("image")
    elif "color" in c:
        c["kind"] = "color"
    elif "source" in c:
        c["kind"] = media_kind(c["source"])
        if c["kind"] == "audio":
            raise ClaudeCutError(f"{where} : un fichier audio ne peut pas être un clip vidéo ; "
                                 "mettez-le dans 'audio'.")
    else:
        raise ClaudeCutError(f"{where} : il faut 'source', 'image' ou 'color'.")

    if c["kind"] != "color":
        c["source"] = _abs(base, c["source"])
        if not os.path.exists(c["source"]):
            raise ClaudeCutError(f"{where} : fichier introuvable {c['source']}")

    c["speed"] = float(c.get("speed", 1.0))
    if c["speed"] <= 0:
        raise ClaudeCutError(f"{where} : 'speed' doit être > 0.")

    if c["kind"] == "video":
        info = probe(c["source"])
        c["_info"] = info
        src_dur = info["duration"] or 0
        c["in"] = parse_time(c.get("in", 0)) or 0.0
        out = c.get("out")
        if out is None and c.get("duration") is not None:
            out = c["in"] + parse_time(c["duration"]) * c["speed"]
        c["out"] = parse_time(out) if out is not None else src_dur
        if c["out"] > src_dur + 0.05:
            raise ClaudeCutError(
                f"{where} : out={c['out']:.2f}s dépasse la durée du fichier ({src_dur:.2f}s)."
            )
        c["out"] = min(c["out"], src_dur)
        if c["out"] - c["in"] <= 0.04:
            raise ClaudeCutError(f"{where} : in ({c['in']}) doit être avant out ({c['out']}).")
        c["dur"] = (c["out"] - c["in"]) / c["speed"]
    else:
        if c.get("duration") is None:
            raise ClaudeCutError(f"{where} : une image ou un fond de couleur a besoin de 'duration'.")
        c["dur"] = parse_time(c["duration"])
        c["_info"] = {"has_audio": False}

    c.setdefault("fit", "contain")
    if c["fit"] not in ("contain", "cover", "stretch", "blur"):
        raise ClaudeCutError(f"{where} : fit doit être contain, cover, stretch ou blur.")
    c["volume"] = float(c.get("volume", 1.0))
    c["mute"] = bool(c.get("mute", False))

    c["effects"] = _resolve_effect_files(c.get("effects"), base)
    c["audio_effects"] = _resolve_effect_files(c.get("audio_effects"), base)
    for e in c.get("effects") or []:
        name = e if isinstance(e, str) else e.get("type")
        if name not in VIDEO_EFFECTS:
            raise ClaudeCutError(f"{where} : effet vidéo inconnu '{name}'. "
                                 f"Voir `claudecut effects`.")
    for e in c.get("audio_effects") or []:
        name = e if isinstance(e, str) else e.get("type")
        if name not in AUDIO_EFFECTS:
            raise ClaudeCutError(f"{where} : effet audio inconnu '{name}'.")

    tr = c.get("transition")
    if isinstance(tr, str):
        tr = {"type": tr}
    if tr:
        if i == 0:
            raise ClaudeCutError("clips[0] : le premier clip ne peut pas avoir de transition "
                                 "(utilisez l'effet fade_in).")
        tr = dict(tr)
        tr["type"] = resolve_transition(tr.get("type", "fade"))
        tr["duration"] = float(tr.get("duration", 0.5))
    c["transition"] = tr
    return c


def _resolve_effect_files(effects, base):
    """Rend absolus les chemins « file » des effets (ex. LUT .cube)."""
    out = []
    for e in effects or []:
        if isinstance(e, dict) and e.get("file"):
            e = dict(e, file=_abs(base, e["file"]))
        out.append(e)
    return out


def _norm_overlay(o, i, base) -> dict:
    o = dict(o)
    where = f"overlays[{i}]"
    t = o.get("type", "text")
    if t not in ("text", "image", "video"):
        raise ClaudeCutError(f"{where} : type doit être text, image ou video.")
    o["type"] = t
    if t == "text" and not str(o.get("text", "")).strip():
        raise ClaudeCutError(f"{where} : 'text' vide.")
    if t in ("image", "video"):
        o["source"] = _abs(base, o.get("source"))
        if not o["source"] or not os.path.exists(o["source"]):
            raise ClaudeCutError(f"{where} : fichier introuvable {o.get('source')}")
    if o.get("font"):
        o["font"] = _abs(base, o["font"])
    o["start"] = parse_time(o.get("start", 0)) or 0.0
    o["end"] = parse_time(o.get("end")) if o.get("end") is not None else None
    pos = o.get("position", "center" if t == "text" else "top-right")
    if isinstance(pos, str) and pos not in POSITIONS:
        raise ClaudeCutError(f"{where} : position '{pos}' inconnue. "
                             f"Valeurs : {', '.join(sorted(POSITIONS))} ou {{\"x\":..,\"y\":..}}.")
    o["position"] = pos
    return o


def _norm_audio(a, i, base) -> dict:
    if isinstance(a, str):
        a = {"source": a}
    a = dict(a)
    where = f"audio[{i}]"
    a["source"] = _abs(base, a.get("source"))
    if not a["source"] or not os.path.exists(a["source"]):
        raise ClaudeCutError(f"{where} : fichier introuvable {a.get('source')}")
    info = probe(a["source"])
    if not info["has_audio"]:
        raise ClaudeCutError(f"{where} : le fichier n'a pas de piste audio.")
    a["_info"] = info
    a["start"] = parse_time(a.get("start", 0)) or 0.0
    a["in"] = parse_time(a.get("in", 0)) or 0.0
    a["end"] = parse_time(a.get("end")) if a.get("end") is not None else None
    a["volume"] = float(a.get("volume", 1.0))
    a["fade_in"] = float(a.get("fade_in", 0))
    a["fade_out"] = float(a.get("fade_out", 0))
    a["loop"] = bool(a.get("loop", False))
    a["duck"] = bool(a.get("duck", False))
    a["effects"] = _resolve_effect_files(a.get("effects"), base)
    return a


def _compute_positions(tl):
    """Calcule où chaque clip commence/finit sur la timeline finale."""
    t = 0.0
    prev = None
    for i, c in enumerate(tl["clips"]):
        tr = c["transition"]
        if tr:
            max_d = min(prev["dur"], c["dur"]) - 0.05
            if tr["duration"] > max_d:
                raise ClaudeCutError(
                    f"clips[{i}] : transition de {tr['duration']}s trop longue "
                    f"(max {max_d:.2f}s vu la durée des clips voisins)."
                )
            t -= tr["duration"]
        c["timeline_start"] = t
        t += c["dur"]
        c["timeline_end"] = t
        prev = c
    tl["duration"] = t


def summary(tl) -> dict:
    """Résumé lisible : positions des clips sur la timeline, durée totale."""
    rows = []
    for i, c in enumerate(tl["clips"]):
        rows.append({
            "index": i,
            "kind": c["kind"],
            "source": os.path.relpath(c["source"], tl["base_dir"]) if c.get("source") else c.get("color"),
            "in": c.get("in"),
            "out": c.get("out"),
            "duration": round(c["dur"], 3),
            "timeline_start": round(c["timeline_start"], 3),
            "timeline_end": round(c["timeline_end"], 3),
            "transition": c["transition"]["type"] if c["transition"] else None,
        })
    return {
        "output": tl["output"]["path"],
        "resolution": f'{tl["output"]["width"]}x{tl["output"]["height"]}@{tl["output"]["fps"]:g}',
        "duration": round(tl["duration"], 3),
        "clips": rows,
        "overlays": len(tl["overlays"]),
        "audio_tracks": len(tl["audio"]),
        "captions": len(tl["captions"]),
    }
