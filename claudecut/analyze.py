"""Outils d'analyse : permettent à Claude de « voir » et « entendre » les rushes
avant de monter (planches contact, détection de plans, silences, transcription)."""

from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile

from .utils import Cancelled, ClaudeCutError, default_font, fmt_time, probe, run_ffmpeg, safe_filter_path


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


def _load_audio_chunk(path: str, start: float, dur: float):
    """Décode un morceau d'audio en 16 kHz mono float32 via FFmpeg (sans PyAV,
    dont certaines versions sont incompatibles avec faster-whisper)."""
    import numpy as np
    cmd = ["ffmpeg", "-nostdin", "-loglevel", "error", "-ss", f"{start:.3f}", "-t", f"{dur:.3f}",
           "-i", path, "-vn", "-ac", "1", "-ar", "16000", "-f", "s16le", "-"]
    res = subprocess.run(cmd, capture_output=True)
    if res.returncode != 0:
        raise ClaudeCutError(f"Extraction audio impossible : {res.stderr.decode(errors='ignore')[-300:]}")
    return np.frombuffer(res.stdout, np.int16).astype(np.float32) / 32768.0


def _progress(done: float, total: float, t0: float) -> None:
    import sys
    import time
    pct = min(100.0, 100.0 * done / total) if total else 100.0
    el = time.time() - t0
    eta = (el / done * (total - done)) if done > 0 else 0
    bar = "█" * int(pct / 4) + "░" * (25 - int(pct / 4))
    sys.stderr.write(f"\r  {bar} {pct:5.1f} %  {fmt_time(done)[:8]} / {fmt_time(total)[:8]}"
                     f"  — reste ~{int(eta // 60)} min   ")
    sys.stderr.flush()


def transcribe(path: str, out_prefix: str, model: str = "small", language: str | None = None,
               max_chars: int = 42, chunk_minutes: float = 20, on_progress=None) -> dict:
    """Transcription avec horodatage (nécessite `pip install faster-whisper`).
    Écrit <prefix>.srt, <prefix>.json (segments + mots) et <prefix>.captions.json
    (liste directement utilisable dans le champ "captions" d'une timeline).

    Les longues vidéos sont traitées par morceaux de `chunk_minutes` ; la progression
    est sauvegardée dans <prefix>.partial.json : si la transcription est interrompue,
    relancer la même commande reprend là où elle s'était arrêtée."""
    import sys
    import time
    try:
        from faster_whisper import WhisperModel
    except ImportError:
        raise ClaudeCutError("Transcription indisponible : `pip install faster-whisper` "
                             "(ou `pip install -e .[transcribe]`).") from None
    info = probe(path)
    if not info["has_audio"]:
        raise ClaudeCutError("Ce fichier n'a pas d'audio.")
    total = info["duration"] or 0
    chunk = max(60.0, chunk_minutes * 60)
    os.makedirs(os.path.dirname(os.path.abspath(out_prefix)) or ".", exist_ok=True)

    partial_path = out_prefix + ".partial.json"
    state = {"source": os.path.abspath(path), "model": model, "language": language,
             "done": 0.0, "segments": [], "words": []}
    if os.path.exists(partial_path):
        with open(partial_path, encoding="utf-8") as fh:
            prev = json.load(fh)
        if prev.get("source") == state["source"] and prev.get("model") == model:
            state = prev
            print(f"Reprise de la transcription à {fmt_time(state['done'])[:8]}.", file=sys.stderr)

    print(f"Chargement du modèle « {model} » (téléchargé au premier lancement)...", file=sys.stderr)
    wm = WhisperModel(model, device="auto", compute_type="auto")
    t0 = time.time()
    done0 = state["done"]
    pos = state["done"]
    while pos < total - 0.5:
        dur = min(chunk, total - pos)
        audio = _load_audio_chunk(path, pos, dur)
        segs, meta = wm.transcribe(audio, language=state["language"], word_timestamps=True,
                                   vad_filter=True)
        if not state["language"]:
            state["language"] = meta.language
        for s in segs:
            state["segments"].append({"start": round(pos + s.start, 3), "end": round(pos + s.end, 3),
                                      "text": s.text.strip()})
            for w in s.words or []:
                state["words"].append({"start": round(pos + w.start, 3), "end": round(pos + w.end, 3),
                                       "word": w.word.strip()})
            _progress(pos + s.end - done0, total - done0, t0)
            if on_progress and on_progress(min(1.0, (pos + s.end) / total)) is False:
                raise Cancelled("Transcription annulée (reprise possible).")
        pos += dur
        state["done"] = pos
        with open(partial_path, "w", encoding="utf-8") as fh:
            json.dump(state, fh, ensure_ascii=False)
        _progress(pos - done0, total - done0, t0)
    sys.stderr.write("\n")

    segments, words = state["segments"], state["words"]
    lang = state["language"]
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
        json.dump({"language": lang, "segments": segments, "words": words},
                  fh, indent=2, ensure_ascii=False)
    with open(out_prefix + ".captions.json", "w", encoding="utf-8") as fh:
        json.dump(captions, fh, indent=2, ensure_ascii=False)
    # Version texte lisible (une ligne par phrase, horodatée) : c'est le fichier que
    # Claude lit pour repérer les moments forts d'une longue vidéo.
    with open(out_prefix + ".txt", "w", encoding="utf-8") as fh:
        for sg in segments:
            fh.write(f"[{fmt_time(sg['start'])[:8]}] {sg['text']}\n")
    if os.path.exists(partial_path):
        os.remove(partial_path)
    return {"language": lang, "segments": len(segments), "captions": len(captions),
            "files": [out_prefix + ".txt", out_prefix + ".srt", out_prefix + ".json",
                      out_prefix + ".captions.json"]}


def loudness(path: str, out_json: str | None = None, progress=None) -> dict:
    """Volume sonore seconde par seconde (dB RMS). Sert à repérer les moments forts
    (cris, rires, explosions) sans aucune IA. Renvoie {"step": 1.0, "rms": [...]}."""
    info = probe(path)
    if not info["has_audio"]:
        raise ClaudeCutError("Ce fichier n'a pas d'audio.")
    tmp = tempfile.mkdtemp(prefix="claudecut_loud_")
    run_ffmpeg(["-i", os.path.abspath(path), "-vn", "-af",
                "aresample=8000,asetnsamples=n=8000:p=0,astats=metadata=1:reset=1,"
                "ametadata=print:key=lavfi.astats.Overall.RMS_level:file=loud.txt",
                "-f", "null", "-"], cwd=tmp, progress=progress, total=info["duration"])
    rms = []
    with open(os.path.join(tmp, "loud.txt"), encoding="utf-8", errors="ignore") as fh:
        for line in fh:
            if "RMS_level=" in line:
                v = line.split("=", 1)[1].strip()
                try:
                    x = float(v)
                except ValueError:
                    x = -90.0
                rms.append(max(-90.0, x) if x == x else -90.0)  # NaN / -inf → -90
    res = {"step": 1.0, "rms": [round(x, 1) for x in rms], "duration": info["duration"]}
    if out_json:
        with open(out_json, "w", encoding="utf-8") as fh:
            json.dump(res, fh)
    return res
