"""Tests du moteur de montage automatique, du modèle de montage et du serveur local."""

import json
import shutil
import subprocess
import threading
import time
import urllib.request

import pytest

from claudecut import autoedit, montage
from claudecut.timeline import normalize as tl_normalize
from claudecut.utils import probe

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="FFmpeg requis")


def ff(*args):
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", *args], check=True)


@pytest.fixture(scope="module")
def vod(tmp_path_factory):
    """60 s : parole calme, puis cris forts entre 30 et 36 s, puis silence."""
    d = tmp_path_factory.mktemp("vod")
    ff("-f", "lavfi", "-i", "testsrc2=s=640x360:r=25:d=60", "-f", "lavfi", "-i",
       "aevalsrc='if(lt(t,28),0.05*sin(2*PI*220*t),if(lt(t,36),0.8*sin(2*PI*600*t),"
       "if(lt(t,50),0.05*sin(2*PI*220*t),0)))':d=60",
       "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", str(d / "vod.mp4"))
    return d / "vod.mp4"


SEGMENTS = [
    {"start": 1.0, "end": 4.0, "text": "Bonjour tout le monde, bienvenue sur le live"},
    {"start": 6.0, "end": 10.0, "text": "On va farmer un peu de bois aujourd'hui"},
    {"start": 12.0, "end": 16.0, "text": "Je pose ça ici et on continue"},
    {"start": 30.0, "end": 33.0, "text": "Oh non non non ! C'est une dinguerie !"},
    {"start": 33.5, "end": 35.5, "text": "Je suis mort, c'est pas possible !"},
    {"start": 40.0, "end": 44.0, "text": "Bon on rentre à la base tranquillement"},
    {"start": 46.0, "end": 49.0, "text": "Merci d'avoir regardé, abonnez-vous, à lundi"},
]


def words_from(segs):
    out = []
    for s in segs:
        ws = s["text"].split()
        step = (s["end"] - s["start"]) / len(ws)
        out += [{"start": s["start"] + i * step, "end": s["start"] + (i + 1) * step, "word": w}
                for i, w in enumerate(ws)]
    return out


def test_keyword_score():
    assert autoedit.keyword_score("Oh non c'est une dinguerie !") > autoedit.keyword_score(
        "On pose les fondations de la maison")
    assert autoedit._short_text("bon, oh non c'est une arnaque, voilà") == "OH NON C'EST UNE ARNAQUE !"


def test_loudness_and_bestof(vod, tmp_path):
    from claudecut.analyze import loudness
    an = loudness(str(vod))
    rms = an["rms"]
    assert len(rms) in (59, 60, 61)
    assert max(rms[30:36]) > max(rms[0:25]) + 10  # les cris ressortent
    analysis = {"duration": 60.0, "rms": rms, "segments": SEGMENTS}
    m = autoedit.bestof(analysis, str(vod), target=15, title="Test")
    spans = [(c["in"], c["out"]) for c in m["clips"]]
    assert any(a <= 31 and b >= 34 for a, b in spans), spans      # le moment fort
    assert spans[0][0] < 2                                         # l'intro « bonjour »
    assert spans[-1][1] >= 48                                      # l'outro
    assert any(c["zoom"] for c in m["clips"])
    # sans transcription : uniquement le volume
    m2 = autoedit.bestof({"duration": 60.0, "rms": rms}, str(vod), target=10)
    assert any(c["in"] <= 33 <= c["out"] for c in m2["clips"])


def test_derush_and_shorts(vod):
    analysis = {"duration": 60.0, "rms": [-20.0] * 60, "segments": SEGMENTS}
    d = autoedit.derush(analysis, str(vod))
    total = sum(c["out"] - c["in"] for c in d["clips"])
    assert 20 < total < 35 and len(d["clips"]) >= 4
    s = autoedit.shorts(analysis, str(vod), count=2, min_len=10, max_len=20)
    assert s and s[0]["format"] == "9:16" and s[0]["captions"]
    c = s[0]["clips"][0]
    assert c["in"] <= 31 and c["out"] >= 33 and 10 <= c["out"] - c["in"] <= 20


def test_compile_and_render(vod, tmp_path):
    from claudecut.render import render
    m = montage.new_montage(source=str(vod), title="Mon titre", subtitle="Sous-titre",
                            outro="Merci !", captions=True, resolution=360, fps=25,
                            clips=[{"in": 1, "out": 4}, {"in": 30, "out": 36, "zoom": True,
                                                         "text": "OH NON !", "chapter": "Le drame",
                                                         "transition": "fade"},
                                   {"in": 46, "out": 49, "speed": 1.5}])
    raw = montage.compile_timeline(m, str(tmp_path / "out.mp4"), str(tmp_path),
                                   words=words_from(SEGMENTS))
    assert raw["subtitles"] and raw["output"]["width"] == 640
    tl = tl_normalize(raw, str(tmp_path))
    expected = 2.5 + 3 - 0.5 + 6 - 0.4 + 2
    assert tl["duration"] == pytest.approx(expected, abs=0.05)
    assert montage.duration(m) == pytest.approx(expected, abs=0.05)
    seen = []
    out = render(tl, progress=lambda f: seen.append(f))
    assert probe(out)["duration"] == pytest.approx(expected, abs=0.2)
    assert seen and seen[-1] == 1.0

    # Vertical avec fond flouté
    mv = montage.new_montage(source=str(vod), format="9:16", resolution=360, fps=25,
                             clips=[{"in": 30, "out": 33, "chapter": "ACCROCHE"}])
    tlv = tl_normalize(montage.compile_timeline(mv, str(tmp_path / "v.mp4"), str(tmp_path)),
                       str(tmp_path))
    info = probe(render(tlv))
    assert (info["width"], info["height"]) == (360, 640)


# --------------------------------------------------------------------------- serveur

@pytest.fixture()
def server(tmp_path):
    from claudecut.app.server import make_server
    srv = make_server(str(tmp_path / "projets"), port=0)
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


def call(base, path, method="GET", data=None, raw=None, headers=None):
    body = raw if raw is not None else (json.dumps(data).encode() if data is not None else None)
    req = urllib.request.Request(base + path, data=body, method=method, headers=headers or {})
    with urllib.request.urlopen(req) as r:
        ct = r.headers.get("Content-Type", "")
        payload = r.read()
        return (json.loads(payload) if "json" in ct else payload), r.status, r.headers


def wait(base, job):
    for _ in range(600):
        j, _, _ = call(base, f"/api/jobs/{job['id']}")
        if j["status"] != "running":
            return j
        time.sleep(0.2)
    raise TimeoutError


def test_server_flow(server, vod):
    page, st, _ = call(server, "/")
    assert st == 200 and b"Monteur" in page
    p, _, _ = call(server, "/api/projects", "POST", {"name": "Mon live #1"})
    slug = p["slug"]
    # upload de la vidéo (flux brut)
    meta, _, _ = call(server, f"/api/projects/{slug}/upload?filename=mon%20live.mp4", "POST",
                      raw=open(vod, "rb").read())
    assert meta["info"]["duration"] == pytest.approx(60, abs=0.5)
    # lecture partielle (seek du lecteur)
    chunk, st, h = call(server, f"/api/projects/{slug}/media", headers={"Range": "bytes=0-99"})
    assert st == 206 and len(chunk) == 100 and h["Content-Range"].startswith("bytes 0-99/")
    j = wait(server, call(server, f"/api/projects/{slug}/analyze", "POST", {"transcribe": False})[0])
    assert j["status"] == "done", j
    j = wait(server, call(server, f"/api/projects/{slug}/auto", "POST",
                          {"mode": "bestof", "target": 12})[0])
    assert j["status"] == "done", j
    m, _, _ = call(server, f"/api/projects/{slug}/montages/best-of")
    assert m["clips"]
    m["clips"] = m["clips"][:1]
    m["clips"][0]["text"] = "Édité à la main"
    call(server, f"/api/projects/{slug}/montages/best-of", "PUT", m)
    j = wait(server, call(server, f"/api/projects/{slug}/montages/best-of/render", "POST",
                          {"preview": True})[0])
    assert j["status"] == "done", j
    vid, st, _ = call(server, f"/api/projects/{slug}/export/{j['result']['file']}")
    assert st == 200 and len(vid) > 1000
    thumb, st, h = call(server, f"/api/projects/{slug}/thumb?t=5")
    assert h["Content-Type"] == "image/jpeg"
    with pytest.raises(urllib.error.HTTPError):
        call(server, "/api/projects/..%2F..%2Fetc")
