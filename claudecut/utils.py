"""Petits utilitaires partagés : temps, ffprobe, exécution de FFmpeg."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from functools import lru_cache

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif", ".tif", ".tiff"}
AUDIO_EXTS = {".mp3", ".wav", ".aac", ".m4a", ".flac", ".ogg", ".opus"}

DEFAULT_FONTS = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
    "/Library/Fonts/Arial Bold.ttf",
    "C:/Windows/Fonts/arialbd.ttf",
]


class ClaudeCutError(Exception):
    """Erreur lisible renvoyée à l'utilisateur (ou à Claude)."""


def parse_time(value) -> float:
    """Accepte 12, 12.5, "12.5", "01:02.5", "00:01:02.500" → secondes."""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    s = str(value).strip()
    if ":" not in s:
        return float(s)
    parts = [float(p) for p in s.split(":")]
    total = 0.0
    for p in parts:
        total = total * 60 + p
    return total


def fmt_time(seconds: float) -> str:
    seconds = max(0.0, float(seconds))
    h = int(seconds // 3600)
    m = int((seconds % 3600) // 60)
    s = seconds % 60
    return f"{h:02d}:{m:02d}:{s:06.3f}"


def require_ffmpeg() -> None:
    for tool in ("ffmpeg", "ffprobe"):
        if shutil.which(tool) is None:
            raise ClaudeCutError(
                f"'{tool}' introuvable. Installez FFmpeg (ex. `sudo apt install ffmpeg` "
                "ou `brew install ffmpeg`)."
            )


@lru_cache(maxsize=256)
def _probe_cached(path: str, mtime: float) -> dict:
    cmd = [
        "ffprobe", "-v", "error", "-print_format", "json",
        "-show_format", "-show_streams", path,
    ]
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        raise ClaudeCutError(f"ffprobe n'a pas pu lire '{path}': {res.stderr.strip()}")
    return json.loads(res.stdout)


def probe(path: str) -> dict:
    """Résumé simple d'un média : durée, taille, fps, présence d'audio."""
    if not os.path.exists(path):
        raise ClaudeCutError(f"Fichier introuvable : {path}")
    raw = _probe_cached(os.path.abspath(path), os.path.getmtime(path))
    info = {
        "path": path,
        "duration": None,
        "width": None,
        "height": None,
        "fps": None,
        "has_video": False,
        "has_audio": False,
        "video_codec": None,
        "audio_codec": None,
        "rotation": 0,
    }
    fmt = raw.get("format", {})
    if fmt.get("duration"):
        info["duration"] = float(fmt["duration"])
    for st in raw.get("streams", []):
        if st.get("codec_type") == "video" and not info["has_video"]:
            if st.get("disposition", {}).get("attached_pic"):
                continue
            info["has_video"] = True
            info["width"] = st.get("width")
            info["height"] = st.get("height")
            info["video_codec"] = st.get("codec_name")
            rate = st.get("avg_frame_rate") or st.get("r_frame_rate") or "0/1"
            try:
                num, den = rate.split("/")
                info["fps"] = round(float(num) / float(den), 3) if float(den) else None
            except (ValueError, ZeroDivisionError):
                info["fps"] = None
            for sd in st.get("side_data_list", []) or []:
                if "rotation" in sd:
                    info["rotation"] = int(sd["rotation"])
            if info["duration"] is None and st.get("duration"):
                info["duration"] = float(st["duration"])
        elif st.get("codec_type") == "audio" and not info["has_audio"]:
            info["has_audio"] = True
            info["audio_codec"] = st.get("codec_name")
    return info


def media_kind(path: str) -> str:
    ext = os.path.splitext(path)[1].lower()
    if ext in IMAGE_EXTS:
        return "image"
    if ext in AUDIO_EXTS:
        return "audio"
    return "video"


def default_font() -> str | None:
    for f in DEFAULT_FONTS:
        if os.path.exists(f):
            return f
    return None


class Cancelled(ClaudeCutError):
    """Tâche annulée par l'utilisateur."""


def run_ffmpeg(args: list[str], verbose: bool = False, cwd: str | None = None,
               progress=None, total: float | None = None) -> subprocess.CompletedProcess:
    """Lance FFmpeg. Si `progress` est fourni (fonction recevant une fraction 0..1 et
    renvoyant False pour annuler), la progression est lue via `-progress`."""
    if progress is not None and total:
        return _run_ffmpeg_progress(args, cwd, progress, total)
    cmd = ["ffmpeg", "-hide_banner", "-y"] + args
    if not verbose:
        cmd[1:1] = ["-loglevel", "error", "-stats"]
    res = subprocess.run(cmd, capture_output=not verbose, text=True, cwd=cwd)
    if res.returncode != 0:
        err = (res.stderr or "").strip().splitlines()
        tail = "\n".join(l if len(l) < 400 else l[:400] + " …" for l in err[-12:])
        raise ClaudeCutError(f"FFmpeg a échoué (code {res.returncode}) :\n{tail}")
    return res


def _run_ffmpeg_progress(args, cwd, progress, total):
    import threading
    cmd = ["ffmpeg", "-hide_banner", "-y", "-loglevel", "error", "-nostats",
           "-progress", "pipe:1"] + args
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                            cwd=cwd, encoding="utf-8", errors="replace")
    err_lines: list[str] = []
    t = threading.Thread(target=lambda: err_lines.extend(proc.stderr), daemon=True)
    t.start()
    cancelled = False
    for line in proc.stdout:
        if line.startswith("out_time=") and "N/A" not in line:
            try:
                cur = parse_time(line.split("=", 1)[1].strip())
            except ValueError:
                continue
            if progress(min(1.0, max(0.0, cur / total))) is False:
                cancelled = True
                proc.kill()
                break
    proc.wait()
    t.join(timeout=2)
    if cancelled:
        raise Cancelled("Tâche annulée.")
    if proc.returncode != 0:
        tail = "\n".join(l.rstrip()[:400] for l in err_lines[-12:])
        raise ClaudeCutError(f"FFmpeg a échoué (code {proc.returncode}) :\n{tail}")
    progress(1.0)
    return subprocess.CompletedProcess(cmd, 0, "", "".join(err_lines))


def safe_filter_path(path: str, workdir: str, name: str) -> str:
    """Copie un fichier (LUT, sous-titres, police...) dans `workdir` sous un nom simple
    et renvoie ce NOM seul. FFmpeg doit être lancé avec cwd=workdir : ainsi aucun
    chemin (ex. « C:\\... » sous Windows, dont le « : » casse les filtres) n'apparaît
    dans le filtergraph."""
    if not os.path.exists(path):
        raise ClaudeCutError(f"Fichier introuvable : {path}")
    ext = os.path.splitext(path)[1]
    fname = f"{name}{ext}"
    shutil.copyfile(path, os.path.join(workdir, fname))
    return fname
