"""Outils d'analyse : permettent à Claude de « voir » et « entendre » les rushes
avant de monter (planches contact, détection de plans, silences, transcription)."""

from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile

from .utils import ClaudeCutError, default_font, fmt_time, probe, run_ffmpeg, safe_filter_path


def _ffmpeg_stderr(args: list[str]) -> str:
    res = subprocess.run(["ffmpeg", "-hide_banner", "-nostats"] + args,
                         capture_output=True, text=True)
    if res.returncode != 0:
        raise ClaudeCutError(res.stderr.strip().splitlines()[-1] if res.stderr else "ffmpeg error")
    return res.stderr


def frame(path: str, t: float, out: str, width: int = 960) -> str:
    """Extrait une image à l'instant t (secondes)."""
    os.makedirs(os.path.dirname(os.path.abspath(out)) or ".", exist_ok=True)
    run_ffmpeg(["-ss", f"{t:.3f}", "-i", path, "-frames:v", "1",
                "-vf", f"scale={width}:-2", out])
    return out


def contact_sheet(path: str, out: str, count: int = 12, cols: int = 4, width: int = 400,
                  start: float = 0.0, end: float | None = None) -> dict:
    """Planche contact : `count` images régulièrement espacées, horodatées.
    Renvoie les timestamps utilisés (pour que Claude puisse s'y référer)."""
    path, out = os.path.abspath(path), os.path.abspath(out)
    info = probe(path)
    dur = info["duration"] or 0
    end = min(end, dur) if end else dur
    if end <= start:
        raise ClaudeCutError("Intervalle vide pour la planche contact.")
    span = end - start
    times = [start + span * (i + 0.5) / count for i in range(count)]
    tmp = tempfile.mkdtemp(prefix="claudecut_sheet_")
    font = default_font()
    for i, t in enumerate(times):
        label = f"label_{i}.txt"  # relatif : FFmpeg tourne dans tmp
        with open(os.path.join(tmp, label), "w", encoding="utf-8") as fh:
            fh.write(f"#{i}  {fmt_time(t)}")
        vf = f"scale={width}:-2"
        dt = [f"textfile={label}", "expansion=none", "fontsize=20", "fontcolor=white",
              "box=1", "boxcolor=black@0.6", "boxborderw=6", "x=8", "y=8"]
        if font:
            dt.insert(0, f"fontfile={safe_filter_path(font, tmp, 'font')}")
        vf += ",drawtext=" + ":".join(dt)
        run_ffmpeg(["-ss", f"{t:.3f}", "-i", path, "-frames:v", "1", "-vf", vf,
                    f"f_{i:03d}.png"], cwd=tmp)
    rows = (count + cols - 1) // cols
    os.makedirs(os.path.dirname(os.path.abspath(out)) or ".", exist_ok=True)
    run_ffmpeg(["-framerate", "1", "-i", "f_%03d.png",
                "-vf", f"tile={cols}x{rows}:padding=4:margin=4", "-frames:v", "1", out], cwd=tmp)
    return {"image": out, "timestamps": [round(t, 3) for t in times], "duration": dur}


def scenes(path: str, threshold: float = 0.3) -> list[float]:
    """Détecte les changements de plan ; renvoie les instants de coupe (s)."""
    err = _ffmpeg_stderr(["-i", path, "-an", "-vf",
                          f"scale=320:-2,select='gt(scene,{threshold})',showinfo",
                          "-f", "null", "-"])
    return [round(float(m), 3) for m in re.findall(r"pts_time:([\d.]+)", err)]


def silences(path: str, noise_db: float = -30, min_dur: float = 0.5) -> list[dict]:
    """Détecte les silences ; renvoie [{start, end, duration}]."""
    info = probe(path)
    if not info["has_audio"]:
        raise ClaudeCutError("Ce fichier n'a pas d'audio.")
    err = _ffmpeg_stderr(["-i", path, "-vn", "-af",
                          f"silencedetect=noise={noise_db}dB:d={min_dur}", "-f", "null", "-"])
    out, cur = [], None
    for line in err.splitlines():
        m = re.search(r"silence_start: (-?[\d.]+)", line)
        if m:
            cur = max(0.0, float(m.group(1)))
        m = re.search(r"silence_end: ([\d.]+)", line)
        if m and cur is not None:
            end = float(m.group(1))
            out.append({"start": round(cur, 3), "end": round(end, 3), "duration": round(end - cur, 3)})
            cur = None
    if cur is not None and info["duration"]:
        out.append({"start": round(cur, 3), "end": round(info["duration"], 3),
                    "duration": round(info["duration"] - cur, 3)})
    return out


def waveform(path: str, out: str, width: int = 1600, height: int = 240) -> str:
    run_ffmpeg(["-i", path, "-filter_complex",
                f"aformat=channel_layouts=mono,showwavespic=s={width}x{height}:colors=0x4FC3F7",
                "-frames:v", "1", out])
    return out


def autocut(path: str, out_json: str, noise_db: float = -30, min_silence: float = 0.6,
            padding: float = 0.15, min_clip: float = 0.4) -> dict:
    """Montage « jump cut » : supprime les silences et écrit une timeline prête à rendre."""
    info = probe(path)
    dur = info["duration"]
    sil = silences(path, noise_db, min_silence)
    keep, t = [], 0.0
    for s in sil:
        a, b = t, s["start"] + padding
        if b - a >= min_clip:
            keep.append((max(0.0, a), min(dur, b)))
        t = max(t, s["end"] - padding)
    if dur - t >= min_clip:
        keep.append((t, dur))
    if not keep:
        raise ClaudeCutError("Aucun passage non silencieux trouvé (essayez --noise -40).")
    base = os.path.dirname(os.path.abspath(out_json))
    rel = os.path.relpath(os.path.abspath(path), base)
    w, h = info["width"] or 1920, info["height"] or 1080
    tl = {
        "output": {"path": "export/autocut.mp4", "width": w, "height": h,
                   "fps": round(info["fps"] or 30)},
        "clips": [{"source": rel, "in": round(a, 3), "out": round(b, 3)} for a, b in keep],
        "master": {"normalize": True},
    }
    os.makedirs(base, exist_ok=True)
    with open(out_json, "w", encoding="utf-8") as fh:
        json.dump(tl, fh, indent=2, ensure_ascii=False)
    kept = sum(b - a for a, b in keep)
    return {"timeline": out_json, "segments": len(keep), "original": round(dur, 2),
            "result": round(kept, 2), "removed": round(dur - kept, 2)}


def _srt_time(t: float) -> str:
    ms = int(round(t * 1000))
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def transcribe(path: str, out_prefix: str, model: str = "small", language: str | None = None,
               max_chars: int = 42) -> dict:
    """Transcription avec horodatage (nécessite `pip install faster-whisper`).
    Écrit <prefix>.srt, <prefix>.json (segments + mots) et <prefix>.captions.json
    (liste directement utilisable dans le champ "captions" d'une timeline)."""
    try:
        from faster_whisper import WhisperModel
    except ImportError:
        raise ClaudeCutError("Transcription indisponible : `pip install faster-whisper` "
                             "(ou `pip install -e .[transcribe]`).") from None
    wm = WhisperModel(model, device="auto", compute_type="auto")
    segs, meta = wm.transcribe(path, language=language, word_timestamps=True, vad_filter=True)
    segments, words = [], []
    for s in segs:
        segments.append({"start": round(s.start, 3), "end": round(s.end, 3), "text": s.text.strip()})
        for w in s.words or []:
            words.append({"start": round(w.start, 3), "end": round(w.end, 3), "word": w.word.strip()})
    # Sous-titres courts (style réseaux sociaux) à partir des mots.
    captions, cur = [], None
    for w in words:
        if cur and (len(cur["text"]) + len(w["word"]) + 1 > max_chars or w["start"] - cur["end"] > 0.6):
            captions.append(cur)
            cur = None
        if cur is None:
            cur = {"text": w["word"], "start": w["start"], "end": w["end"]}
        else:
            cur["text"] += " " + w["word"]
            cur["end"] = w["end"]
    if cur:
        captions.append(cur)
    os.makedirs(os.path.dirname(os.path.abspath(out_prefix)) or ".", exist_ok=True)
    with open(out_prefix + ".srt", "w", encoding="utf-8") as fh:
        for i, c in enumerate(captions, 1):
            fh.write(f"{i}\n{_srt_time(c['start'])} --> {_srt_time(c['end'])}\n{c['text']}\n\n")
    with open(out_prefix + ".json", "w", encoding="utf-8") as fh:
        json.dump({"language": meta.language, "segments": segments, "words": words},
                  fh, indent=2, ensure_ascii=False)
    with open(out_prefix + ".captions.json", "w", encoding="utf-8") as fh:
        json.dump(captions, fh, indent=2, ensure_ascii=False)
    return {"language": meta.language, "segments": len(segments), "captions": len(captions),
            "files": [out_prefix + ".srt", out_prefix + ".json", out_prefix + ".captions.json"]}
