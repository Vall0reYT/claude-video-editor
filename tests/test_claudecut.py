"""Tests de bout en bout : génèrent des médias synthétiques avec FFmpeg puis rendent."""

import json
import os
import shutil
import subprocess

import pytest

from claudecut import analyze
from claudecut.render import render
from claudecut.timeline import load
from claudecut.utils import ClaudeCutError, parse_time, probe

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="FFmpeg requis")


def ff(*args):
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", *args], check=True)


@pytest.fixture(scope="module")
def media(tmp_path_factory):
    d = tmp_path_factory.mktemp("media")
    ff("-f", "lavfi", "-i", "testsrc2=s=640x360:r=25:d=6", "-f", "lavfi", "-i", "sine=f=440:d=6",
       "-shortest", "-c:v", "libx264", "-c:a", "aac", str(d / "a.mp4"))
    ff("-f", "lavfi", "-i", "testsrc=s=360x640:r=30:d=5", "-c:v", "libx264", str(d / "b.mp4"))
    ff("-f", "lavfi", "-i", "sine=f=330:d=20", str(d / "music.mp3"))
    ff("-f", "lavfi", "-i", "color=c=red:s=200x100", "-frames:v", "1", str(d / "logo.png"))
    ff("-f", "lavfi", "-i", "testsrc=s=320x240:r=25:d=8", "-f", "lavfi", "-i",
       "aevalsrc='if(between(t,0,2)+between(t,4,8),0.4*sin(2*PI*300*t),0)':d=8",
       "-c:v", "libx264", "-c:a", "aac", str(d / "talk.mp4"))
    return d


def write_tl(d, data, name="tl.json"):
    p = d / name
    p.write_text(json.dumps(data))
    return str(p)


def test_parse_time():
    assert parse_time(5) == 5.0
    assert parse_time("01:30") == 90.0
    assert parse_time("00:01:02.5") == 62.5


def test_full_render(media):
    tl_path = write_tl(media, {
        "output": {"path": "out/full.mp4", "width": 640, "height": 360, "fps": 25},
        "clips": [
            {"color": "black", "duration": 1},
            {"source": "a.mp4", "in": 1, "out": 4, "effects": ["cinematic", {"type": "zoom"}],
             "transition": {"type": "fade", "duration": 0.5}},
            {"source": "b.mp4", "out": 4, "speed": 2, "effects": ["grayscale"],
             "transition": "wipeleft"},
        ],
        "overlays": [
            {"type": "text", "text": "Titre : l'été, 100% \"test\"", "start": 0, "end": 2, "slide": True},
            {"type": "image", "source": "logo.png", "start": 1, "width": 120, "fade": 0.2},
            {"type": "video", "source": "a.mp4", "start": 2, "end": 3, "width": 200, "audio": True},
        ],
        "audio": [{"source": "music.mp3", "volume": 0.3, "fade_out": 1, "duck": True}],
        "captions": [{"text": "Bonjour", "start": 0.5, "end": 1.5}],
        "master": {"normalize": True},
    })
    tl = load(tl_path)
    # 1 + 3 + 2 - 0.5 - 0.5
    assert tl["duration"] == pytest.approx(5.0)
    out = render(tl)
    info = probe(out)
    assert info["width"] == 640 and info["height"] == 360
    assert info["has_audio"]
    assert info["duration"] == pytest.approx(5.0, abs=0.15)


def test_preview_scale(media):
    tl = load(write_tl(media, {"output": {"path": "out/p.mp4", "width": 1280, "height": 720},
                               "clips": [{"source": "a.mp4", "out": 2}]}))
    out = render(tl, out_path=str(media / "out/p_prev.mp4"), preview=True)
    assert probe(out)["width"] == 640


def test_validation_errors(media):
    with pytest.raises(ClaudeCutError, match="dépasse"):
        load(write_tl(media, {"clips": [{"source": "a.mp4", "out": 60}]}))
    with pytest.raises(ClaudeCutError, match="Transition inconnue"):
        load(write_tl(media, {"clips": [{"source": "a.mp4"}, {"source": "a.mp4", "transition": "nope"}]}))
    with pytest.raises(ClaudeCutError, match="effet vidéo inconnu"):
        load(write_tl(media, {"clips": [{"source": "a.mp4", "effects": ["nope"]}]}))
    with pytest.raises(ClaudeCutError, match="trop longue"):
        load(write_tl(media, {"clips": [{"source": "a.mp4", "out": 1},
                                        {"source": "a.mp4", "transition": {"type": "fade", "duration": 2}}]}))


def test_analysis(media, tmp_path):
    sil = analyze.silences(str(media / "talk.mp4"))
    assert len(sil) == 1 and sil[0]["start"] == pytest.approx(2.0, abs=0.1)
    res = analyze.autocut(str(media / "talk.mp4"), str(media / "auto.json"))
    assert res["segments"] == 2
    tl = load(str(media / "auto.json"))
    assert tl["duration"] < 7.5
    sheet = analyze.contact_sheet(str(media / "a.mp4"), str(tmp_path / "s.png"), count=4, cols=2)
    assert len(sheet["timestamps"]) == 4


def test_special_paths(media, tmp_path):
    """Chemins avec « : », espaces, apostrophes (ex. C:\\ sous Windows) : textes, police,
    LUT et sous-titres ne doivent jamais apparaître tels quels dans le filtergraph."""
    d = tmp_path / "dossier: l'été [2026]"
    d.mkdir()
    shutil.copy(media / "a.mp4", d / "a.mp4")
    lut = ["LUT_3D_SIZE 2"] + [f"{r} {g} {b}" for b in (0, 1) for g in (0, 1) for r in (0, 1)]
    (d / "id.cube").write_text("\n".join(lut) + "\n")
    (d / "s.srt").write_text("1\n00:00:00,000 --> 00:00:01,500\nBonjour : test\n")
    tl = load(write_tl(d, {
        "output": {"path": "out.mp4", "width": 320, "height": 180, "fps": 25},
        "clips": [{"source": "a.mp4", "out": 2, "effects": [{"type": "lut", "file": "id.cube"}]}],
        "overlays": [{"type": "text", "text": "Titre : 50% l'été", "end": 1}],
        "subtitles": {"file": "s.srt"},
    }))
    out = render(tl)
    assert probe(out)["duration"] == pytest.approx(2.0, abs=0.15)
    sheet = analyze.contact_sheet(str(d / "a.mp4"), str(d / "sheet.png"), count=2, cols=2)
    assert os.path.exists(sheet["image"])


def test_transcribe_chunks_and_resume(media, tmp_path, monkeypatch):
    """Transcription par morceaux, sans PyAV : faux modèle qui renvoie un mot par morceau."""
    import sys
    import types

    import numpy as np

    calls = []

    class W:
        def __init__(self, s, e, w):
            self.start, self.end, self.word = s, e, w

    class Seg:
        def __init__(self, s, e, t):
            self.start, self.end, self.text = s, e, t
            self.words = [W(s, e, t)]

    class FakeModel:
        def __init__(self, *a, **k):
            pass

        def transcribe(self, audio, **k):
            assert isinstance(audio, np.ndarray) and audio.dtype == np.float32
            calls.append(len(audio) / 16000)
            return iter([Seg(0.5, 1.0, f"mot{len(calls)}")]), types.SimpleNamespace(language="fr")

    monkeypatch.setitem(sys.modules, "faster_whisper", types.SimpleNamespace(WhisperModel=FakeModel))
    prefix = str(tmp_path / "t")
    res = analyze.transcribe(str(media / "talk.mp4"), prefix, chunk_minutes=1 / 20)  # morceaux de 3 s → plancher 60 s
    assert res["language"] == "fr" and len(calls) == 1
    # Forcer de vrais morceaux : plancher contourné en appelant avec une vidéo longue simulée
    monkeypatch.setattr(analyze, "probe", lambda p: {"duration": 150.0, "has_audio": True})
    calls.clear()
    res = analyze.transcribe(str(media / "talk.mp4"), prefix, chunk_minutes=1)
    assert len(calls) == 3  # 60 + 60 + 30 s
    data = json.load(open(prefix + ".json"))
    assert [w["start"] for w in data["words"]] == [0.5, 60.5, 120.5]
    txt = open(prefix + ".txt", encoding="utf-8").read()
    assert "[00:01:00] mot2" in txt
    assert not os.path.exists(prefix + ".partial.json")
    # Reprise : un fichier partiel à 120 s ne relance que le dernier morceau
    json.dump({"source": os.path.abspath(str(media / "talk.mp4")), "model": "small", "language": "fr",
               "done": 120.0, "segments": [], "words": []}, open(prefix + ".partial.json", "w"))
    calls.clear()
    analyze.transcribe(str(media / "talk.mp4"), prefix, chunk_minutes=1)
    assert len(calls) == 1
