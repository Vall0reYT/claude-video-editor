"""Modèle de montage simple (ce que l'interface et l'IA manipulent) → timeline claudecut.

Un « montage » est une liste d'extraits d'UNE vidéo source, avec pour chacun :
zoom, transition, texte gag, titre de chapitre. Les positions des textes, l'intro,
l'outro et les sous-titres sont calculés automatiquement à la compilation, donc
réordonner ou supprimer des extraits ne casse jamais rien.
"""

from __future__ import annotations

import copy
import os

from .utils import ClaudeCutError

FORMATS = {"16:9": (16, 9), "9:16": (9, 16), "1:1": (1, 1), "4:5": (4, 5)}

DEFAULT_MONTAGE = {
    "version": 1,
    "kind": "bestof",            # bestof | derush | short | manuel
    "source": None,
    "format": "16:9",
    "resolution": 1080,          # petit côté de l'image de sortie
    "fps": 30,
    "vertical_mode": "blur",     # pour 9:16 depuis du 16:9 : blur (fond flouté) | cover (recadré)
    "title": "",
    "subtitle": "",
    "outro": "",
    "outro_sub": "",
    "captions": False,
    "captions_style": "classique",  # classique | shorts
    "music": {"file": None, "volume": 0.25, "duck": True},
    "clips": [],
}

DEFAULT_CLIP = {"in": 0.0, "out": 0.0, "zoom": False, "transition": None, "text": "",
                "chapter": "", "speed": 1.0, "volume": 1.0}

ZOOM_EFFECT = {"type": "crop", "x": 0.08, "y": 0.08, "w": 0.84, "h": 0.84}


def new_montage(**kw) -> dict:
    m = copy.deepcopy(DEFAULT_MONTAGE)
    m.update(kw)
    return m


def normalize(m: dict) -> dict:
    out = copy.deepcopy(DEFAULT_MONTAGE)
    out.update({k: v for k, v in m.items() if k != "clips"})
    out["music"] = {**DEFAULT_MONTAGE["music"], **(m.get("music") or {})}
    out["clips"] = []
    for c in m.get("clips") or []:
        cc = dict(DEFAULT_CLIP)
        cc.update(c)
        cc["in"], cc["out"] = float(cc["in"]), float(cc["out"])
        if cc["out"] - cc["in"] >= 0.2:
            out["clips"].append(cc)
    return out


def duration(m: dict) -> float:
    m = normalize(m)
    total = 2.5 if m["title"] else 0.0
    for i, c in enumerate(m["clips"]):
        d = (c["out"] - c["in"]) / float(c.get("speed") or 1)
        tr = _transition(m, i, c)
        total += d - (tr[1] if tr else 0)
    return round(total, 2)


def _transition(m, i, c):
    """(type, durée) de la transition d'entrée du clip i, ou None."""
    if i == 0:
        return ("fadeblack", 0.5) if m["title"] else None
    t = c.get("transition")
    if not t or t == "cut":
        return None
    return (t, 0.4 if t not in ("fadeblack", "fadewhite") else 0.6)


def _out_size(m):
    a, b = FORMATS.get(m["format"], (16, 9))
    short = int(m.get("resolution") or 1080)
    if a >= b:
        h = short
        w = int(round(short * a / b / 2)) * 2
    else:
        w = short
        h = int(round(short * b / a / 2)) * 2
    return w, h


def _captions_from_words(words, clips_pos, max_chars):
    """Recalcule les sous-titres sur la timeline finale à partir des mots horodatés
    de la source. clips_pos : [(src_in, src_out, timeline_start, speed)]."""
    caps = []
    for src_in, src_out, tstart, speed in clips_pos:
        cur = None
        for w in words:
            if w["end"] <= src_in or w["start"] >= src_out:
                continue
            s = tstart + (max(w["start"], src_in) - src_in) / speed
            e = tstart + (min(w["end"], src_out) - src_in) / speed
            word = w["word"].strip()
            if not word:
                continue
            if cur and (len(cur["text"]) + len(word) + 1 > max_chars or s - cur["end"] > 0.5):
                caps.append(cur)
                cur = None
            if cur is None:
                cur = {"text": word, "start": s, "end": e}
            else:
                cur["text"] += " " + word
                cur["end"] = e
        if cur:
            caps.append(cur)
    for i, c in enumerate(caps):  # tenir un peu plus longtemps, sans chevaucher le suivant
        nxt = caps[i + 1]["start"] if i + 1 < len(caps) else c["end"] + 0.4
        c["end"] = max(c["end"], min(nxt, c["end"] + 0.4))
    return caps


def _srt_time(t: float) -> str:
    ms = int(round(max(0.0, t) * 1000))
    h, ms = divmod(ms, 3600000)
    mi, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{mi:02d}:{s:02d},{ms:03d}"


def compile_timeline(m: dict, out_path: str, workdir: str, words=None) -> dict:
    """Transforme un montage en timeline claudecut (dict prêt pour timeline.normalize)."""
    m = normalize(m)
    if not m["clips"]:
        raise ClaudeCutError("Le montage ne contient aucun extrait.")
    if not m["source"] or not os.path.exists(m["source"]):
        raise ClaudeCutError(f"Vidéo source introuvable : {m['source']}")
    w, h = _out_size(m)
    vertical = h > w
    fit = "contain"
    if vertical:
        fit = "blur" if m.get("vertical_mode", "blur") == "blur" else "cover"
    k = 1.0  # tailles de texte exprimées pour 1080 de petit côté (mise à l'échelle par claudecut)

    clips, ov, pos = [], [], 0.0
    if m["title"]:
        clips.append({"color": "black", "duration": 2.5})
        ov.append({"type": "text", "text": m["title"], "start": 0.15, "end": 2.6,
                   "size": 104 if not vertical else 96, "outline": 5, "fade": 0.3, "slide": True})
        if m["subtitle"]:
            ov.append({"type": "text", "text": m["subtitle"], "start": 0.8, "end": 2.6,
                       "position": {"x": "(w-tw)/2", "y": "h*0.70"}, "size": 50,
                       "color": "orange", "fade": 0.3})
        pos = 2.5

    clips_pos = []
    n = len(m["clips"])
    for i, c in enumerate(m["clips"]):
        speed = float(c.get("speed") or 1.0)
        d = (c["out"] - c["in"]) / speed
        clip = {"source": m["source"], "in": round(c["in"], 3), "out": round(c["out"], 3),
                "fit": fit}
        if speed != 1.0:
            clip["speed"] = speed
        if float(c.get("volume", 1.0)) != 1.0:
            clip["volume"] = float(c["volume"])
        fx = []
        if c.get("zoom"):
            fx.append(dict(ZOOM_EFFECT))
        if i == n - 1:
            fx.append({"type": "fade_out", "duration": min(1.2, d / 3)})
        if fx:
            clip["effects"] = fx
        tr = _transition(m, i, c)
        if tr and (i > 0 or m["title"]):
            dur_tr = min(tr[1], d / 3)
            clip["transition"] = {"type": tr[0], "duration": round(dur_tr, 3)}
            pos -= dur_tr
        clips.append(clip)
        clips_pos.append((c["in"], c["out"], pos, speed))
        if c.get("chapter"):
            if vertical:  # accroche de Short : grosse, centrée en haut
                ov.append({"type": "text", "text": c["chapter"], "start": round(pos + 0.1, 3),
                           "end": round(pos + min(4.5, d - 0.2), 3),
                           "position": {"x": "(w-tw)/2", "y": "h*0.12"}, "size": 64,
                           "box": True, "box_color": "black@0.7", "fade": 0.15, "slide": True,
                           "shadow": False})
            else:
                ov.append({"type": "text", "text": c["chapter"], "start": round(pos + 0.2, 3),
                           "end": round(pos + min(4.0, d - 0.2), 3), "position": "top-left",
                           "size": 50 * k, "box": True, "box_color": "black@0.6", "fade": 0.2,
                           "shadow": False})
        if c.get("text"):
            s = max(pos + 0.2, pos + d - 2.8)
            y = "h*0.80" if not (vertical or m["captions"]) else "h*0.22"
            ov.append({"type": "text", "text": c["text"], "start": round(s, 3),
                       "end": round(pos + d - 0.1, 3),
                       "position": {"x": "(w-tw)/2", "y": y}, "size": 76 * k,
                       "color": "yellow", "outline": 5, "fade": 0.15, "slide": True})
        pos += d
    total = pos

    if m["outro"]:
        s = max(0.0, total - 6.0)
        txt = m["outro"] + (("\n" + m["outro_sub"]) if m["outro_sub"] else "")
        ov.append({"type": "text", "text": txt, "start": round(s, 3), "end": round(total - 0.4, 3),
                   "position": "center", "size": 66, "box": True, "box_color": "black@0.55",
                   "fade": 0.4})

    tl = {
        "output": {"path": out_path, "width": w, "height": h, "fps": m.get("fps") or 30, "crf": 20},
        "clips": clips,
        "overlays": ov,
        "master": {"normalize": True, "audio_effects": [{"type": "fade_out", "duration": 1.2}]},
    }

    if m["captions"] and words:
        shorts = m["captions_style"] == "shorts" or vertical
        caps = _captions_from_words(words, clips_pos, 18 if shorts else 42)
        if caps:
            srt = os.path.join(workdir, "captions.srt")
            with open(srt, "w", encoding="utf-8") as fh:
                for j, cp in enumerate(caps, 1):
                    fh.write(f"{j}\n{_srt_time(cp['start'])} --> {_srt_time(cp['end'])}\n"
                             f"{cp['text'].upper() if shorts else cp['text']}\n\n")
            # Tailles libass relatives à une hauteur de référence de 288 px.
            style = ("FontName=Arial,Bold=1,FontSize=17,Outline=2,Shadow=0,Alignment=2,"
                     "MarginV=55,PrimaryColour=&H00FFFFFF") if shorts else (
                     "FontName=Arial,FontSize=15,Outline=1.5,Shadow=0,Alignment=2,MarginV=18,"
                     "BorderStyle=3,BackColour=&H80000000")
            tl["subtitles"] = {"file": srt, "style": style}

    mus = m.get("music") or {}
    if mus.get("file") and os.path.exists(mus["file"]):
        tl["audio"] = [{"source": mus["file"], "volume": float(mus.get("volume", 0.25)),
                        "fade_in": 1.0, "fade_out": 2.0, "loop": True,
                        "duck": bool(mus.get("duck", True))}]
    return tl
