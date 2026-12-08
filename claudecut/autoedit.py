"""Montage automatique HORS LIGNE (aucune IA payante, aucun internet).

Il combine trois signaux pour noter chaque passage de la vidéo :
  1. le volume sonore seconde par seconde (cris, rires, explosions → pics) ;
  2. les mots de réaction dans la transcription (« oh non », « c'est une dinguerie »...) ;
  3. la ponctuation / les répétitions (« non non non ! », « allez allez »).

Puis il fabrique un « montage » (voir montage.py) :
  - bestof : les meilleurs moments jusqu'à la durée visée, avec intro et outro ;
  - derush : toute la vidéo sans les blancs (quand personne ne parle) ;
  - shorts : N extraits verticaux de 20-50 s avec gros sous-titres.
"""

from __future__ import annotations

import re
import statistics
import unicodedata

from .montage import new_montage

# Mots / expressions de réaction (français). Poids : 2 = fort, 1 = moyen.
KEYWORDS = {
    2: [
        "putain", "merde", "oh non", "non non", "au secours", "mon dieu", "pas possible",
        "arnaque", "dinguerie", "truc de fou", "truc de malade", "incroyable", "je suis mort",
        "on est mort", "j'ai eu peur", "ca fait peur", "wow", "waouh", "let's go", "lets go",
        "gg", "bravo", "c'est horrible", "catastrophe", "j'adore", "magnifique", "trop bien",
        "a l'aide", "attention", "hahaha", "haha", "mdr", "ptdr", "je vous jure", "la vie de",
        "c'est quoi ce", "qu'est-ce que c'est", "tarés", "psychopathe", "enfin", "victoire",
        "on l'a eu", "je l'ai eu", "il m'a eu", "one shot", "one-shot", "je vais mourir",
        "abruti", "durette", "folie", "malade",
    ],
    1: [
        "oh", "ah", "eh", "frere", "allez", "vas-y", "attends", "serieux", "bordel", "zut",
        "flute", "mince", "dommage", "rate", "fail", "echec", "mort", "meurs", "troll",
        "peur", "fou", "bizarre", "nickel", "parfait", "genial", "cool", "pourquoi",
    ],
}
OUTRO_WORDS = ["follow", "abonne", "a lundi", "a demain", "au revoir", "a bientot", "ciao",
               "bon week-end", "bonne soiree", "bonne journee", "prochain live", "merci d'avoir"]
INTRO_WORDS = ["bonjour", "salut tout le monde", "salut a tous", "hello", "bienvenue"]


def _norm(s: str) -> str:
    s = s.lower().replace("’", "'")
    s = unicodedata.normalize("NFD", s)
    return "".join(ch for ch in s if unicodedata.category(ch) != "Mn")


_KW = [(w, _norm(k)) for w, lst in KEYWORDS.items() for k in lst]


def keyword_score(text: str) -> float:
    t = " " + re.sub(r"[^\w' -]", " ", _norm(text)) + " "
    score = 0.0
    for w, k in _KW:
        if f" {k} " in t or (len(k) > 4 and k in t):
            score += w
    score += 0.5 * min(3, text.count("!")) + 0.3 * min(2, text.count("?"))
    words = re.findall(r"\w+", _norm(text))
    rep = sum(1 for a, b in zip(words, words[1:]) if a == b and len(a) > 1)
    score += min(2, rep)
    return score


def _robust(rms):
    vals = [x for x in rms if x > -80]
    if len(vals) < 5:
        return -30.0, 6.0
    med = statistics.median(vals)
    mad = statistics.median([abs(x - med) for x in vals]) or 3.0
    return med, mad * 1.4826


def _window_stats(rms, a, b, med, sd):
    i0, i1 = max(0, int(a)), min(len(rms), int(b) + 1)
    seg = rms[i0:i1] or [-90.0]
    peak = max(seg)
    mean = sum(seg) / len(seg)
    return (peak - med) / sd, (mean - med) / sd


def score_segments(segments, rms):
    med, sd = _robust(rms)
    out = []
    for s in segments:
        pz, mz = _window_stats(rms, s["start"] - 0.5, s["end"] + 0.5, med, sd)
        kw = keyword_score(s["text"])
        sc = 1.0 * max(0.0, pz) + 0.6 * max(0.0, mz) + 1.2 * kw
        if s["end"] - s["start"] > 12:  # longs monologues : moins « punchy »
            sc *= 0.8
        out.append({**s, "score": round(sc, 3), "kw": kw})
    return out


def _loudness_candidates(rms, duration):
    """Sans transcription : fenêtres autour des pics de volume."""
    med, sd = _robust(rms)
    sm = [sum(rms[max(0, i - 1):i + 2]) / len(rms[max(0, i - 1):i + 2]) for i in range(len(rms))]
    cands = []
    for i in range(1, len(sm) - 1):
        if sm[i] >= sm[i - 1] and sm[i] >= sm[i + 1]:
            z = (sm[i] - med) / sd
            if z > 1.0:
                cands.append({"start": max(0.0, i - 7.0), "end": min(duration, i + 5.0),
                              "text": "", "score": z, "kw": 0})
    return cands


def _context_window(segs, idx, pre=5.0, post=1.2, max_len=30.0):
    """Étend un passage fort avec un peu de contexte (les phrases juste avant)."""
    s = segs[idx]
    start, end = s["start"], s["end"]
    j = idx
    while j > 0 and start - segs[j - 1]["start"] <= pre and segs[j - 1]["end"] >= start - 2.5:
        j -= 1
        start = segs[j]["start"]
    k = idx
    while (k + 1 < len(segs) and segs[k + 1]["start"] - end < 0.8
           and segs[k + 1]["end"] - start < max_len * 0.8):
        k += 1
        end = segs[k]["end"]
    return max(0.0, start - 0.25), end + post


def _merge(windows, gap=2.0, max_len=45.0):
    windows = sorted(windows)
    out = []
    for a, b in windows:
        if out and a - out[-1][1] <= gap and b - out[-1][0] <= max_len:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return out


def _short_text(t: str, n=42):
    """Phrase « punchline » : le morceau de phrase le plus réactif, court, en majuscules."""
    parts = [p.strip(" .,;-") for p in re.split(r"[,.;!?/]|\s-\s", t or "")]
    parts = [p for p in parts if 3 <= len(p) <= n and len(p.split()) >= 2]
    if not parts:
        return ""
    best = max(parts, key=lambda p: (keyword_score(p), -abs(len(p) - 22)))
    if keyword_score(best) <= 0:
        return ""
    return best.upper() + (" !" if not best.endswith(("?", "!")) else "")


def _clean_title(name: str) -> str:
    t = re.sub(r"\[.*?\]|\(.*?\)", " ", name)
    t = "".join(ch for ch in t if ch.isalnum() or ch in " '-:!?#,.éèêàâùûôîçÉÈÀÇ")
    t = re.sub(r"\s*[_]+\s*", " ", t)
    t = re.sub(r"\s+", " ", t).strip(" -_.")
    return t[:60]


def bestof(analysis: dict, source: str, target: float = 600, style: str = "dynamique",
           captions: bool = False, fmt: str = "16:9", title: str | None = None) -> dict:
    duration = analysis["duration"]
    rms = analysis.get("rms") or []
    segs = analysis.get("segments") or []
    if segs:
        scored = score_segments(segs, rms)
    else:
        scored = _loudness_candidates(rms, duration)
    if not scored:
        raise ValueError("Rien à analyser (ni parole ni son détectés).")

    order = sorted(range(len(scored)), key=lambda i: -scored[i]["score"])
    windows, total, reasons = [], 0.0, {}
    # Intro : première phrase d'accueil dans les 15 premières minutes.
    if segs:
        for i, s in enumerate(scored):
            if s["start"] > 900:
                break
            if any(w in _norm(s["text"]) for w in INTRO_WORDS):
                a, b = _context_window(scored, i, pre=0, post=0.6, max_len=10)
                windows.append((a, min(b, a + 10)))
                break
        # Outro : dernière phrase de fin de live.
        for i in range(len(scored) - 1, max(-1, len(scored) - 80), -1):
            if any(w in _norm(scored[i]["text"]) for w in OUTRO_WORDS):
                end = min(duration, scored[-1]["end"] + 1.0)
                windows.append((max(0.0, min(scored[i]["start"] - 4.0, end - 6.0)) if end - scored[i]["start"] < 20
                                else end - 20.0, end))
                break
    total = sum(b - a for a, b in windows)

    for i in order:
        if total >= target:
            break
        if scored[i]["score"] <= 0.3:
            break
        if segs:
            a, b = _context_window(scored, i)
        else:
            a, b = scored[i]["start"], scored[i]["end"]
        if any(not (b <= x or a >= y) for x, y in windows):
            continue
        windows.append((a, b))
        reasons[(a, b)] = scored[i]
        total += b - a

    merged = _merge(windows)
    # Repères pour zoom / texte : les passages les mieux notés.
    best = sorted(reasons.items(), key=lambda kv: -kv[1]["score"])
    top = {k for k, _ in best[: max(1, len(best) // 4)]}
    clips, used_txt = [], set()
    for a, b in merged:
        inside = [(k, v) for k, v in reasons.items() if k[0] >= a - 0.01 and k[1] <= b + 0.01]
        hot = any(k in top for k, _ in inside)
        txt = ""
        if hot and style == "dynamique":
            ranked = sorted(inside, key=lambda kv: -kv[1]["score"])
            for _, s in ranked:
                txt = _short_text(s.get("text", ""))
                if txt and txt not in used_txt:
                    used_txt.add(txt)
                    break
                txt = ""
        clips.append({"in": round(a, 2), "out": round(b, 2),
                      "zoom": hot and style == "dynamique",
                      "transition": None if style == "dynamique" else "fade",
                      "text": txt, "chapter": ""})
    if clips and style == "dynamique" and len(clips) > 2:
        clips[-1]["transition"] = "fadeblack"  # respiration avant l'outro

    src_name = title if title is not None else _clean_title(
        __import__("os").path.splitext(__import__("os").path.basename(source))[0])
    return new_montage(kind="bestof", source=source, format=fmt, title=src_name,
                       captions=captions, outro="Merci d'avoir regardé !",
                       outro_sub="Abonne-toi pour la suite", clips=clips,
                       fps=analysis.get("fps") or 30,
                       resolution=min(1080, analysis.get("height") or 1080))


def derush(analysis: dict, source: str, style: str = "dynamique", captions: bool = False,
           fmt: str = "16:9") -> dict:
    """Garde toute la parole, retire les blancs. Avec transcription : coupe dès que
    personne ne parle ; sinon : coupe les passages silencieux (volume)."""
    duration = analysis["duration"]
    segs = analysis.get("segments") or []
    pad = 0.2 if style == "dynamique" else 0.45
    gap = 0.6 if style == "dynamique" else 1.4
    if segs:
        wins = [(max(0.0, s["start"] - pad), min(duration, s["end"] + pad)) for s in segs]
    else:
        rms = analysis.get("rms") or []
        med, sd = _robust(rms)
        thr = max(-55.0, med - 2.5 * sd)
        wins, cur = [], None
        for i, x in enumerate(rms):
            if x > thr:
                cur = [i, i + 1] if cur is None else [cur[0], i + 1]
            elif cur:
                wins.append((max(0.0, cur[0] - pad), min(duration, cur[1] + pad)))
                cur = None
        if cur:
            wins.append((max(0.0, cur[0] - pad), min(duration, cur[1] + pad)))
    merged = _merge(wins, gap=gap, max_len=10 ** 9)
    clips = [{"in": round(a, 2), "out": round(b, 2), "zoom": False, "transition": None,
              "text": "", "chapter": ""} for a, b in merged if b - a >= 0.4]
    # Jump cuts plus vivants : un zoom un plan sur deux (style YouTube).
    if style == "dynamique":
        for i, c in enumerate(clips):
            c["zoom"] = (i % 2 == 1) and (c["out"] - c["in"] < 20)
    return new_montage(kind="derush", source=source, format=fmt, captions=captions, clips=clips,
                       fps=analysis.get("fps") or 30,
                       resolution=min(1080, analysis.get("height") or 1080))


def shorts(analysis: dict, source: str, count: int = 3, min_len: float = 20,
           max_len: float = 50) -> list[dict]:
    duration = analysis["duration"]
    rms = analysis.get("rms") or []
    segs = analysis.get("segments") or []
    scored = score_segments(segs, rms) if segs else _loudness_candidates(rms, duration)
    order = sorted(range(len(scored)), key=lambda i: -scored[i]["score"])
    used, out = [], []
    for i in order:
        if len(out) >= count:
            break
        if segs:
            a, b = _context_window(scored, i, pre=12, post=1.5, max_len=max_len)
        else:
            a, b = scored[i]["start"] - 8, scored[i]["end"] + 6
        if b - a < min_len:
            extra = (min_len - (b - a)) / 2
            a, b = a - extra, b + extra
        a, b = max(0.0, a), min(duration, min(b, a + max_len))
        if any(not (b <= x - 30 or a >= y + 30) for x, y in used):
            continue
        used.append((a, b))
        hook = _short_text(scored[i].get("text", ""), 34)
        out.append(new_montage(kind="short", source=source, format="9:16", captions=True,
                               captions_style="shorts", vertical_mode="blur",
                               fps=analysis.get("fps") or 30, resolution=1080,
                               clips=[{"in": round(a, 2), "out": round(b, 2), "zoom": False,
                                       "transition": None, "text": "", "chapter": hook}]))
    return out
