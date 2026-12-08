"""Application de montage locale : serveur HTTP (bibliothèque standard uniquement)
+ interface web (static/). Tout reste sur la machine : rien n'est envoyé en ligne.

Lancement : `claudecut app` (ouvre le navigateur sur http://127.0.0.1:8765).
"""

from __future__ import annotations

import json
import mimetypes
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import traceback
import uuid
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlparse

from .. import __version__, analyze, autoedit, montage
from ..render import render
from ..timeline import normalize as tl_normalize
from ..utils import Cancelled, ClaudeCutError, probe

STATIC = os.path.join(os.path.dirname(__file__), "static")
VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v", ".flv", ".ts"}
AUDIO_EXTS = {".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg", ".opus"}


def slugify(name: str) -> str:
    s = re.sub(r"[^\w\- ]+", "", name, flags=re.UNICODE).strip().replace(" ", "-")
    return re.sub(r"-+", "-", s)[:60] or "projet"


def safe_filename(name: str) -> str:
    base, ext = os.path.splitext(os.path.basename(name))
    base = re.sub(r"[^\w\-]+", "_", base, flags=re.UNICODE).strip("_")[:60] or "fichier"
    return base + ext.lower()


# ---------------------------------------------------------------------------
# Projets
# ---------------------------------------------------------------------------

class Store:
    def __init__(self, root: str):
        self.root = os.path.abspath(root)
        os.makedirs(self.root, exist_ok=True)

    def path(self, slug: str, *parts) -> str:
        if not re.fullmatch(r"[\w\-]+", slug, flags=re.UNICODE):
            raise ClaudeCutError("Nom de projet invalide.")
        return os.path.join(self.root, slug, *parts)

    def list(self):
        out = []
        for d in sorted(os.listdir(self.root)):
            p = os.path.join(self.root, d, "project.json")
            if os.path.exists(p):
                try:
                    with open(p, encoding="utf-8") as fh:
                        meta = json.load(fh)
                    out.append({"slug": d, "name": meta.get("name", d),
                                "source": bool(meta.get("source")),
                                "updated": os.path.getmtime(p)})
                except (OSError, ValueError):
                    pass
        return sorted(out, key=lambda x: -x["updated"])

    def create(self, name: str) -> str:
        slug = slugify(name)
        base, i = slug, 2
        while os.path.exists(self.path(slug)):
            slug, i = f"{base}-{i}", i + 1
        for sub in ("rushes", "music", "analysis", "montages", "export"):
            os.makedirs(self.path(slug, sub), exist_ok=True)
        self.save_meta(slug, {"name": name, "source": None, "info": None,
                              "created": time.time()})
        return slug

    def meta(self, slug):
        p = self.path(slug, "project.json")
        if not os.path.exists(p):
            raise ClaudeCutError("Projet introuvable.")
        with open(p, encoding="utf-8") as fh:
            return json.load(fh)

    def save_meta(self, slug, meta):
        with open(self.path(slug, "project.json"), "w", encoding="utf-8") as fh:
            json.dump(meta, fh, indent=2, ensure_ascii=False)

    def set_source(self, slug, path):
        info = probe(path)
        if not info["has_video"]:
            raise ClaudeCutError("Ce fichier ne contient pas de vidéo.")
        meta = self.meta(slug)
        meta["source"] = os.path.abspath(path)
        meta["info"] = info
        self.save_meta(slug, meta)
        return meta

    def analysis(self, slug) -> dict:
        meta = self.meta(slug)
        info = meta.get("info") or {}
        an = {"duration": info.get("duration") or 0, "fps": info.get("fps") or 30,
              "height": info.get("height"), "width": info.get("width"),
              "rms": None, "segments": None, "words": None}
        lp = self.path(slug, "analysis", "loudness.json")
        if os.path.exists(lp):
            with open(lp, encoding="utf-8") as fh:
                an["rms"] = json.load(fh)["rms"]
        tp = self.path(slug, "analysis", "transcript.json")
        if os.path.exists(tp):
            with open(tp, encoding="utf-8") as fh:
                tr = json.load(fh)
            an["segments"], an["words"] = tr.get("segments"), tr.get("words")
        return an

    def montages(self, slug):
        d = self.path(slug, "montages")
        out = []
        for f in sorted(os.listdir(d)) if os.path.isdir(d) else []:
            if f.endswith(".json"):
                name = f[:-5]
                exp = [e for e in (f"{name}.mp4", f"{name}_apercu.mp4")
                       if os.path.exists(self.path(slug, "export", e))]
                out.append({"name": name, "exports": exp})
        return out


# ---------------------------------------------------------------------------
# Tâches en arrière-plan (analyse, montage auto, rendu)
# ---------------------------------------------------------------------------

class Jobs:
    def __init__(self):
        self.jobs: dict[str, dict] = {}
        self.lock = threading.Lock()

    def start(self, kind, project, fn):
        jid = uuid.uuid4().hex[:10]
        job = {"id": jid, "kind": kind, "project": project, "status": "running",
               "progress": 0.0, "message": "Démarrage…", "result": None, "error": None,
               "cancel": False, "started": time.time()}
        with self.lock:
            self.jobs[jid] = job

        def update(progress=None, message=None):
            if progress is not None:
                job["progress"] = round(max(0.0, min(1.0, progress)), 4)
            if message is not None:
                job["message"] = message
            return not job["cancel"]

        def run():
            try:
                job["result"] = fn(update)
                job["status"] = "done"
                job["progress"] = 1.0
                job["message"] = "Terminé"
            except Cancelled as e:
                job["status"], job["error"] = "cancelled", str(e)
            except ClaudeCutError as e:
                job["status"], job["error"] = "error", str(e)
            except Exception as e:  # erreur inattendue : on garde la trace pour le débogage
                traceback.print_exc()
                job["status"], job["error"] = "error", f"{type(e).__name__}: {e}"

        threading.Thread(target=run, daemon=True).start()
        return job

    def public(self, job):
        return {k: v for k, v in job.items() if k != "cancel"}

    def running_for(self, project):
        return [self.public(j) for j in self.jobs.values()
                if j["project"] == project and j["status"] == "running"]


# ---------------------------------------------------------------------------
# Actions longues
# ---------------------------------------------------------------------------

def job_analyze(store: Store, slug: str, transcribe: bool, model: str, language: str | None):
    def fn(update):
        meta = store.meta(slug)
        src = meta.get("source")
        if not src:
            raise ClaudeCutError("Ajoutez d'abord une vidéo au projet.")
        share = 0.12 if transcribe else 1.0
        update(0, "Analyse du volume sonore…")
        analyze.loudness(src, store.path(slug, "analysis", "loudness.json"),
                         progress=lambda f: update(f * share, f"Analyse du volume… {int(f * 100)} %"))
        if transcribe:
            update(share, "Chargement du modèle de transcription (1er lancement : téléchargement)…")
            prefix = store.path(slug, "analysis", "transcript")
            try:
                analyze.transcribe(src, prefix, model=model, language=language or None,
                                   on_progress=lambda f: update(
                                       share + f * (1 - share),
                                       f"Transcription de la parole… {int(f * 100)} %"))
            except ClaudeCutError as e:
                if "faster-whisper" in str(e):
                    raise ClaudeCutError(
                        "La transcription nécessite faster-whisper : dans un terminal, lancez "
                        "`pip install faster-whisper` puis relancez l'application. "
                        "(L'analyse du volume, elle, est faite : vous pouvez déjà monter.)")
                raise
        return {"transcribed": transcribe}
    return fn


def job_auto(store: Store, slug: str, mode: str, target: float, style: str, captions: bool,
             fmt: str, title: str | None):
    def fn(update):
        meta = store.meta(slug)
        an = store.analysis(slug)
        if an["rms"] is None:
            raise ClaudeCutError("Lancez d'abord l'analyse de la vidéo.")
        update(0.3, "Recherche des meilleurs moments…")
        if mode == "derush":
            ms = {"derush": autoedit.derush(an, meta["source"], style=style, captions=captions,
                                            fmt=fmt)}
        elif mode == "shorts":
            ms = {f"short-{i + 1}": m for i, m in enumerate(autoedit.shorts(an, meta["source"]))}
        else:
            ms = {"best-of": autoedit.bestof(an, meta["source"], target=target, style=style,
                                             captions=captions, fmt=fmt,
                                             title=title if title else meta.get("name"))}
        if not ms or not any(m["clips"] for m in ms.values()):
            raise ClaudeCutError("Aucun passage intéressant trouvé.")
        for name, m in ms.items():
            with open(store.path(slug, "montages", f"{name}.json"), "w", encoding="utf-8") as fh:
                json.dump(m, fh, indent=2, ensure_ascii=False)
        return {"montages": list(ms)}
    return fn


def job_render(store: Store, slug: str, name: str, preview: bool):
    def fn(update):
        p = store.path(slug, "montages", f"{name}.json")
        with open(p, encoding="utf-8") as fh:
            m = json.load(fh)
        an = store.analysis(slug)
        out = store.path(slug, "export", f"{name}{'_apercu' if preview else ''}.mp4")
        workdir = store.path(slug, "analysis")
        update(0, "Préparation…")
        raw = montage.compile_timeline(m, out, workdir, words=an.get("words"))
        tl = tl_normalize(raw, store.path(slug))
        total = tl["duration"]
        update(0, f"Rendu {'de l’aperçu' if preview else 'final'}… 0 %")
        t0 = time.time()

        def prog(f):
            el = time.time() - t0
            eta = el / f * (1 - f) if f > 0.02 else None
            msg = f"Rendu… {int(f * 100)} %"
            if eta:
                msg += f" — reste ~{int(eta // 60)} min {int(eta % 60):02d} s"
            return update(f, msg)

        render(tl, out_path=out, preview=preview, progress=prog)
        return {"file": os.path.basename(out), "duration": total}
    return fn


# ---------------------------------------------------------------------------
# HTTP
# ---------------------------------------------------------------------------

class Handler(BaseHTTPRequestHandler):
    server_version = f"claudecut/{__version__}"
    store: Store = None
    jobs: Jobs = None

    def log_message(self, fmt, *args):  # console silencieuse (sauf erreurs)
        if args and str(args[1] if len(args) > 1 else "").startswith(("4", "5")):
            sys.stderr.write("[app] " + fmt % args + "\n")

    # -- réponses -------------------------------------------------------------
    def send_json(self, obj, status=200):
        data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def error(self, msg, status=400):
        self.send_json({"error": msg}, status)

    def body_json(self):
        n = int(self.headers.get("Content-Length") or 0)
        if not n:
            return {}
        return json.loads(self.rfile.read(n).decode("utf-8"))

    def send_file(self, path, download=False):
        if not os.path.isfile(path):
            return self.error("Fichier introuvable.", 404)
        size = os.path.getsize(path)
        ctype = mimetypes.guess_type(path)[0] or "application/octet-stream"
        rng = self.headers.get("Range")
        start, end = 0, size - 1
        if rng:
            m = re.match(r"bytes=(\d*)-(\d*)", rng)
            if m:
                if m.group(1):
                    start = int(m.group(1))
                    if m.group(2):
                        end = min(int(m.group(2)), size - 1)
                elif m.group(2):
                    start = max(0, size - int(m.group(2)))
            if start >= size:
                self.send_response(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE)
                self.send_header("Content-Range", f"bytes */{size}")
                self.end_headers()
                return
            self.send_response(206)
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        else:
            self.send_response(200)
        length = end - start + 1
        self.send_header("Content-Type", ctype)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(length))
        if download:
            self.send_header("Content-Disposition",
                             f'attachment; filename="{os.path.basename(path)}"')
        self.end_headers()
        try:
            with open(path, "rb") as fh:
                fh.seek(start)
                left = length
                while left > 0:
                    chunk = fh.read(min(1 << 20, left))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    left -= len(chunk)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass  # le navigateur a interrompu (seek dans la vidéo) : normal

    # -- routage --------------------------------------------------------------
    def do_GET(self):
        self.route("GET")

    def do_POST(self):
        self.route("POST")

    def do_PUT(self):
        self.route("PUT")

    def do_DELETE(self):
        self.route("DELETE")

    def route(self, method):
        url = urlparse(self.path)
        path = unquote(url.path)
        q = {k: v[0] for k, v in parse_qs(url.query).items()}
        try:
            if method == "GET" and (path == "/" or path.startswith("/static/")):
                rel = "index.html" if path == "/" else path[len("/static/"):]
                full = os.path.normpath(os.path.join(STATIC, rel))
                if not full.startswith(STATIC):
                    return self.error("Interdit", 403)
                return self.send_file(full)
            for pattern, meth, fn in ROUTES:
                if meth != method:
                    continue
                m = re.fullmatch(pattern, path)
                if m:
                    return fn(self, q, *m.groups())
            self.error("Introuvable", 404)
        except ClaudeCutError as e:
            self.error(str(e), 400)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass
        except Exception as e:
            traceback.print_exc()
            self.error(f"Erreur interne : {type(e).__name__}: {e}", 500)


# -- points d'API -------------------------------------------------------------

def api_info(h, q):
    try:
        import faster_whisper  # noqa: F401
        whisper = True
    except ImportError:
        whisper = False
    h.send_json({"version": __version__, "transcription": whisper, "root": h.store.root,
                 "platform": sys.platform})


def api_projects(h, q):
    h.send_json(h.store.list())


def api_create(h, q):
    name = (h.body_json().get("name") or "").strip() or "Nouveau projet"
    h.send_json({"slug": h.store.create(name)})


def api_project(h, q, slug):
    meta = h.store.meta(slug)
    ap = h.store.path(slug, "analysis")
    meta.update({
        "slug": slug,
        "analysis": {"loudness": os.path.exists(os.path.join(ap, "loudness.json")),
                     "transcript": os.path.exists(os.path.join(ap, "transcript.json"))},
        "montages": h.store.montages(slug),
        "jobs": h.jobs.running_for(slug),
    })
    h.send_json(meta)


def api_delete_project(h, q, slug):
    shutil.rmtree(h.store.path(slug))
    h.send_json({"ok": True})


def api_import(h, q, slug):
    path = (h.body_json().get("path") or "").strip().strip('"')
    if not path or not os.path.isfile(path):
        raise ClaudeCutError(f"Fichier introuvable : {path}")
    h.send_json(h.store.set_source(slug, path))


def api_upload(h, q, slug):
    kind = q.get("kind", "video")
    name = safe_filename(q.get("filename", "video.mp4"))
    ext = os.path.splitext(name)[1]
    if kind == "music" and ext not in AUDIO_EXTS:
        raise ClaudeCutError("Format audio non pris en charge.")
    if kind == "video" and ext not in VIDEO_EXTS:
        raise ClaudeCutError("Format vidéo non pris en charge.")
    dest = h.store.path(slug, "music" if kind == "music" else "rushes", name)
    n = int(h.headers.get("Content-Length") or 0)
    with open(dest + ".part", "wb") as fh:
        left = n
        while left > 0:
            chunk = h.rfile.read(min(4 << 20, left))
            if not chunk:
                break
            fh.write(chunk)
            left -= len(chunk)
    if left > 0:
        os.remove(dest + ".part")
        raise ClaudeCutError("Envoi interrompu.")
    os.replace(dest + ".part", dest)
    if kind == "music":
        return h.send_json({"path": dest, "name": name})
    h.send_json(h.store.set_source(slug, dest))


def api_media(h, q, slug):
    meta = h.store.meta(slug)
    h.send_file(meta.get("source") or "")


def api_export_file(h, q, slug, fname):
    p = h.store.path(slug, "export", os.path.basename(fname))
    h.send_file(p, download=q.get("download") == "1")


def api_thumb(h, q, slug):
    meta = h.store.meta(slug)
    t = max(0.0, float(q.get("t", 0)))
    d = h.store.path(slug, "analysis", "thumbs")
    os.makedirs(d, exist_ok=True)
    p = os.path.join(d, f"{t:.1f}.jpg")
    if not os.path.exists(p):
        subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-ss", f"{t:.2f}", "-i",
                        meta["source"], "-frames:v", "1", "-vf", "scale=240:-2", "-q:v", "5", p],
                       capture_output=True)
    h.send_file(p)


def api_transcript(h, q, slug):
    an = h.store.analysis(slug)
    h.send_json({"segments": an.get("segments") or [], "has_words": bool(an.get("words"))})


def api_loudness(h, q, slug):
    an = h.store.analysis(slug)
    h.send_json({"rms": an.get("rms") or []})


def api_analyze(h, q, slug):
    b = h.body_json()
    job = h.jobs.start("analyze", slug, job_analyze(
        h.store, slug, bool(b.get("transcribe")), b.get("model") or "small",
        b.get("language") or "fr"))
    h.send_json(h.jobs.public(job))


def api_auto(h, q, slug):
    b = h.body_json()
    job = h.jobs.start("auto", slug, job_auto(
        h.store, slug, b.get("mode", "bestof"), float(b.get("target", 600)),
        b.get("style", "dynamique"), bool(b.get("captions")), b.get("format", "16:9"),
        b.get("title")))
    h.send_json(h.jobs.public(job))


def api_get_montage(h, q, slug, name):
    p = h.store.path(slug, "montages", f"{os.path.basename(name)}.json")
    if not os.path.exists(p):
        raise ClaudeCutError("Montage introuvable.")
    with open(p, encoding="utf-8") as fh:
        m = json.load(fh)
    h.send_json(montage.normalize(m))


def api_put_montage(h, q, slug, name):
    name = slugify(name)
    m = montage.normalize(h.body_json())
    if not m.get("source"):
        m["source"] = h.store.meta(slug).get("source")
    with open(h.store.path(slug, "montages", f"{name}.json"), "w", encoding="utf-8") as fh:
        json.dump(m, fh, indent=2, ensure_ascii=False)
    h.send_json({"ok": True, "name": name, "duration": montage.duration(m)})


def api_delete_montage(h, q, slug, name):
    p = h.store.path(slug, "montages", f"{os.path.basename(name)}.json")
    if os.path.exists(p):
        os.remove(p)
    h.send_json({"ok": True})


def api_render(h, q, slug, name):
    b = h.body_json()
    job = h.jobs.start("render", slug, job_render(h.store, slug, name, bool(b.get("preview"))))
    h.send_json(h.jobs.public(job))


def api_job(h, q, jid):
    job = h.jobs.jobs.get(jid)
    if not job:
        return h.error("Tâche inconnue", 404)
    h.send_json(h.jobs.public(job))


def api_cancel(h, q, jid):
    job = h.jobs.jobs.get(jid)
    if job:
        job["cancel"] = True
    h.send_json({"ok": True})


def api_open_folder(h, q, slug):
    d = h.store.path(slug, "export")
    if sys.platform.startswith("win"):
        os.startfile(d)  # noqa: S606 - ouvre l'explorateur Windows
    elif sys.platform == "darwin":
        subprocess.Popen(["open", d])
    else:
        subprocess.Popen(["xdg-open", d], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    h.send_json({"ok": True, "path": d})


P = r"/api/projects/([\w\-]+)"
ROUTES = [
    (r"/api/info", "GET", api_info),
    (r"/api/projects", "GET", api_projects),
    (r"/api/projects", "POST", api_create),
    (P, "GET", api_project),
    (P, "DELETE", api_delete_project),
    (P + r"/import", "POST", api_import),
    (P + r"/upload", "POST", api_upload),
    (P + r"/media", "GET", api_media),
    (P + r"/export/(.+)", "GET", api_export_file),
    (P + r"/thumb", "GET", api_thumb),
    (P + r"/transcript", "GET", api_transcript),
    (P + r"/loudness", "GET", api_loudness),
    (P + r"/analyze", "POST", api_analyze),
    (P + r"/auto", "POST", api_auto),
    (P + r"/montages/([\w\-]+)", "GET", api_get_montage),
    (P + r"/montages/([\w\-]+)", "PUT", api_put_montage),
    (P + r"/montages/([\w\-]+)", "DELETE", api_delete_montage),
    (P + r"/montages/([\w\-]+)/render", "POST", api_render),
    (P + r"/open", "POST", api_open_folder),
    (r"/api/jobs/(\w+)", "GET", api_job),
    (r"/api/jobs/(\w+)/cancel", "POST", api_cancel),
]


def make_server(root: str, host: str = "127.0.0.1", port: int = 8765):
    handler = type("H", (Handler,), {"store": Store(root), "jobs": Jobs()})
    return ThreadingHTTPServer((host, port), handler)


def serve(root: str = "projets", port: int = 8765, open_browser: bool = True):
    srv = None
    for p in range(port, port + 20):
        try:
            srv = make_server(root, port=p)
            port = p
            break
        except OSError:
            continue
    if srv is None:
        raise ClaudeCutError("Impossible d'ouvrir un port local (8765-8784 occupés).")
    url = f"http://127.0.0.1:{port}/"
    print(f"🎬 Monteur claudecut prêt : {url}")
    print(f"   Projets : {os.path.abspath(root)}")
    print("   (laissez cette fenêtre ouverte ; Ctrl+C pour arrêter)")
    if open_browser:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nArrêt du monteur.")
    finally:
        srv.server_close()
