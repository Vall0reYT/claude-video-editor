"""Catalogue des effets vidéo/audio et des transitions.

Chaque effet est une fonction `(params, ctx) -> list[str]` qui renvoie des
filtres FFmpeg à enchaîner. `ctx` contient : dur, width, height, fps, workdir.
Pour ajouter un effet : écrire la fonction, l'enregistrer dans VIDEO_EFFECTS
ou AUDIO_EFFECTS avec une description, c'est tout.
"""

from __future__ import annotations

from .utils import ClaudeCutError, safe_filter_path


def _f(x, default):
    return float(x if x is not None else default)


# --------------------------------------------------------------------------
# Effets vidéo
# --------------------------------------------------------------------------

def fx_color(p, ctx):
    """Étalonnage de base : brightness (-1..1), contrast (0..3), saturation (0..3), gamma."""
    return [
        "eq=brightness={b}:contrast={c}:saturation={s}:gamma={g}".format(
            b=_f(p.get("brightness"), 0), c=_f(p.get("contrast"), 1),
            s=_f(p.get("saturation"), 1), g=_f(p.get("gamma"), 1),
        )
    ]


def fx_brightness(p, ctx):
    return [f"eq=brightness={_f(p.get('value'), 0.1)}"]


def fx_contrast(p, ctx):
    return [f"eq=contrast={_f(p.get('value'), 1.2)}"]


def fx_saturation(p, ctx):
    return [f"eq=saturation={_f(p.get('value'), 1.3)}"]


def fx_grayscale(p, ctx):
    return ["hue=s=0"]


def fx_sepia(p, ctx):
    return ["colorchannelmixer=.393:.769:.189:0:.349:.686:.168:0:.272:.534:.131"]


def fx_temperature(p, ctx):
    """Température de couleur en Kelvin (ex. 3500 = chaud, 8000 = froid)."""
    return [f"colortemperature=temperature={int(_f(p.get('value'), 5500))}"]


def fx_cinematic(p, ctx):
    """Look « ciné » : contraste léger, saturation réduite, teinte sarcelle/orange, vignette."""
    return [
        "eq=contrast=1.08:saturation=0.85",
        "colorbalance=rs=-0.05:bs=0.08:rh=0.08:bh=-0.06",
        "vignette=PI/5",
    ]


def fx_vintage(p, ctx):
    return ["curves=preset=vintage", "noise=alls=12:allf=t", "vignette=PI/4"]


def fx_lut(p, ctx):
    """Applique un LUT 3D (.cube) : {"type":"lut","file":"luts/film.cube"}."""
    if not p.get("file"):
        raise ClaudeCutError("L'effet 'lut' nécessite 'file'.")
    path = safe_filter_path(p["file"], ctx["workdir"], f"lut{ctx['uid']}")
    return [f"lut3d=file={path}"]


def fx_blur(p, ctx):
    return [f"gblur=sigma={_f(p.get('amount'), 8)}"]


def fx_sharpen(p, ctx):
    return [f"unsharp=5:5:{_f(p.get('amount'), 1.0)}:5:5:0"]


def fx_vignette(p, ctx):
    return [f"vignette=angle={_f(p.get('angle'), 0.6)}"]


def fx_grain(p, ctx):
    return [f"noise=alls={int(_f(p.get('amount'), 15))}:allf=t"]


def fx_pixelate(p, ctx):
    size = max(2, int(_f(p.get("size"), 16)))
    w, h = ctx["width"], ctx["height"]
    return [f"scale={max(2, w // size)}:{max(2, h // size)}:flags=neighbor",
            f"scale={w}:{h}:flags=neighbor"]


def fx_mirror(p, ctx):
    return ["hflip"]


def fx_flip(p, ctx):
    return ["vflip"]


def fx_rotate(p, ctx):
    """Rotation en degrés (90/180/270 sans perte, sinon rotation libre avec fond noir)."""
    deg = int(_f(p.get("degrees"), 90)) % 360
    w, h = ctx["width"], ctx["height"]
    if deg == 90:
        return ["transpose=1", f"scale={w}:{h}:force_original_aspect_ratio=decrease",
                f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2"]
    if deg == 270:
        return ["transpose=2", f"scale={w}:{h}:force_original_aspect_ratio=decrease",
                f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2"]
    if deg == 180:
        return ["hflip", "vflip"]
    return [f"rotate={deg}*PI/180:fillcolor=black"]


def fx_crop(p, ctx):
    """Recadrage en fraction de l'image puis remise à l'échelle :
    {"type":"crop","x":0.1,"y":0.1,"w":0.8,"h":0.8}."""
    x, y = _f(p.get("x"), 0), _f(p.get("y"), 0)
    w, h = _f(p.get("w"), 1), _f(p.get("h"), 1)
    return [f"crop=iw*{w}:ih*{h}:iw*{x}:ih*{y}", f"scale={ctx['width']}:{ctx['height']}"]


def fx_zoom(p, ctx):
    """Zoom progressif (effet Ken Burns) : {"type":"zoom","from":1.0,"to":1.3,
    "focus":"center|top|bottom|left|right"}."""
    z0, z1 = _f(p.get("from"), 1.0), _f(p.get("to"), 1.25)
    dur = max(ctx["dur"], 0.01)
    w, h = ctx["width"], ctx["height"]
    focus = p.get("focus", "center")
    fx = {"left": "0", "right": "(iw-iw/zoom)"}.get(focus, "(iw-iw/zoom)/2")
    fy = {"top": "0", "bottom": "(ih-ih/zoom)"}.get(focus, "(ih-ih/zoom)/2")
    frames = max(1, int(round(dur * ctx["fps"])))
    # On sur-échantillonne pour éviter le tremblement de zoompan.
    return [
        f"scale={w * 2}:{h * 2}",
        f"zoompan=z='{z0}+({z1}-{z0})*on/{frames}':x='{fx}':y='{fy}':d=1:s={w}x{h}:fps={ctx['fps']}",
    ]


def fx_shake(p, ctx):
    """Tremblement de caméra artificiel."""
    a = _f(p.get("amount"), 12)
    w, h = ctx["width"], ctx["height"]
    return [
        f"scale={int(w * 1.1) // 2 * 2}:{int(h * 1.1) // 2 * 2}",
        f"crop={w}:{h}:'(iw-{w})/2+{a}*sin(t*37)':'(ih-{h})/2+{a}*cos(t*29)'",
    ]


def fx_stabilize(p, ctx):
    return ["deshake"]


def fx_fade_in(p, ctx):
    d = _f(p.get("duration"), 0.5)
    color = p.get("color", "black")
    return [f"fade=t=in:st=0:d={d}:color={color}"]


def fx_fade_out(p, ctx):
    d = _f(p.get("duration"), 0.5)
    color = p.get("color", "black")
    return [f"fade=t=out:st={max(0.0, ctx['dur'] - d):.3f}:d={d}:color={color}"]


def fx_reverse(p, ctx):
    return ["reverse"]


def fx_chromakey(p, ctx):
    """Fond vert → noir (pour une incrustation, utilisez plutôt un overlay 'video'
    avec "chromakey")."""
    color = p.get("color", "0x00FF00")
    return [f"chromakey={color}:{_f(p.get('similarity'), 0.15)}:{_f(p.get('blend'), 0.05)}"]


def fx_letterbox(p, ctx):
    """Bandes noires cinéma (ratio 2.39:1 par défaut)."""
    ratio = _f(p.get("ratio"), 2.39)
    w, h = ctx["width"], ctx["height"]
    bar = max(0, int((h - w / ratio) / 2))
    return [f"drawbox=x=0:y=0:w=iw:h={bar}:color=black:t=fill",
            f"drawbox=x=0:y=ih-{bar}:w=iw:h={bar}:color=black:t=fill"]


def fx_ffmpeg(p, ctx):
    """Échappatoire : filtre FFmpeg brut, ex. {"type":"ffmpeg","filter":"negate"}."""
    if not p.get("filter"):
        raise ClaudeCutError("L'effet 'ffmpeg' nécessite 'filter'.")
    return [p["filter"]]


VIDEO_EFFECTS = {
    "color": (fx_color, "Étalonnage: brightness, contrast, saturation, gamma"),
    "brightness": (fx_brightness, "Luminosité: value (-1..1)"),
    "contrast": (fx_contrast, "Contraste: value (0..3)"),
    "saturation": (fx_saturation, "Saturation: value (0..3)"),
    "grayscale": (fx_grayscale, "Noir et blanc"),
    "sepia": (fx_sepia, "Ton sépia"),
    "temperature": (fx_temperature, "Température couleur: value en Kelvin"),
    "cinematic": (fx_cinematic, "Look ciné (contraste, teal/orange, vignette)"),
    "vintage": (fx_vintage, "Look vintage (courbes, grain, vignette)"),
    "lut": (fx_lut, "LUT 3D: file (.cube)"),
    "blur": (fx_blur, "Flou gaussien: amount"),
    "sharpen": (fx_sharpen, "Netteté: amount"),
    "vignette": (fx_vignette, "Vignettage: angle (0..1.5)"),
    "grain": (fx_grain, "Grain film: amount"),
    "pixelate": (fx_pixelate, "Pixelisation: size"),
    "mirror": (fx_mirror, "Miroir horizontal"),
    "flip": (fx_flip, "Retournement vertical"),
    "rotate": (fx_rotate, "Rotation: degrees"),
    "crop": (fx_crop, "Recadrage: x, y, w, h (fractions 0..1)"),
    "zoom": (fx_zoom, "Zoom progressif Ken Burns: from, to, focus"),
    "shake": (fx_shake, "Tremblement caméra: amount"),
    "stabilize": (fx_stabilize, "Stabilisation (deshake)"),
    "fade_in": (fx_fade_in, "Fondu d'ouverture: duration, color"),
    "fade_out": (fx_fade_out, "Fondu de fermeture: duration, color"),
    "reverse": (fx_reverse, "Lecture inversée (clips courts)"),
    "chromakey": (fx_chromakey, "Clé chroma: color, similarity, blend"),
    "letterbox": (fx_letterbox, "Bandes cinéma: ratio"),
    "ffmpeg": (fx_ffmpeg, "Filtre FFmpeg brut: filter"),
}


# --------------------------------------------------------------------------
# Effets audio
# --------------------------------------------------------------------------

def afx_fade_in(p, ctx):
    return [f"afade=t=in:st=0:d={_f(p.get('duration'), 0.5)}"]


def afx_fade_out(p, ctx):
    d = _f(p.get("duration"), 0.5)
    return [f"afade=t=out:st={max(0.0, ctx['dur'] - d):.3f}:d={d}"]


def afx_volume(p, ctx):
    return [f"volume={_f(p.get('value'), 1.0)}"]


def afx_denoise(p, ctx):
    return [f"afftdn=nr={_f(p.get('amount'), 12)}"]


def afx_highpass(p, ctx):
    return [f"highpass=f={int(_f(p.get('freq'), 80))}"]


def afx_lowpass(p, ctx):
    return [f"lowpass=f={int(_f(p.get('freq'), 8000))}"]


def afx_voice(p, ctx):
    """Chaîne « voix propre » : passe-haut, débruitage, compression légère."""
    return ["highpass=f=80", "afftdn=nr=10",
            "acompressor=threshold=0.125:ratio=3:attack=10:release=200:makeup=2"]


def afx_echo(p, ctx):
    return [f"aecho=0.8:0.85:{int(_f(p.get('delay'), 250))}:{_f(p.get('decay'), 0.35)}"]


def afx_ffmpeg(p, ctx):
    if not p.get("filter"):
        raise ClaudeCutError("L'effet audio 'ffmpeg' nécessite 'filter'.")
    return [p["filter"]]


AUDIO_EFFECTS = {
    "fade_in": (afx_fade_in, "Fondu audio entrant: duration"),
    "fade_out": (afx_fade_out, "Fondu audio sortant: duration"),
    "volume": (afx_volume, "Volume: value (1 = inchangé)"),
    "denoise": (afx_denoise, "Réduction de bruit: amount (dB)"),
    "highpass": (afx_highpass, "Passe-haut: freq"),
    "lowpass": (afx_lowpass, "Passe-bas: freq"),
    "voice": (afx_voice, "Nettoyage voix (passe-haut + débruitage + compresseur)"),
    "echo": (afx_echo, "Écho: delay (ms), decay"),
    "ffmpeg": (afx_ffmpeg, "Filtre audio FFmpeg brut: filter"),
}


# --------------------------------------------------------------------------
# Transitions (filtre xfade de FFmpeg)
# --------------------------------------------------------------------------

TRANSITIONS = [
    "fade", "fadeblack", "fadewhite", "dissolve", "distance",
    "wipeleft", "wiperight", "wipeup", "wipedown",
    "slideleft", "slideright", "slideup", "slidedown",
    "smoothleft", "smoothright", "smoothup", "smoothdown",
    "circlecrop", "circleopen", "circleclose", "rectcrop",
    "vertopen", "vertclose", "horzopen", "horzclose",
    "diagtl", "diagtr", "diagbl", "diagbr",
    "hlslice", "hrslice", "vuslice", "vdslice",
    "radial", "pixelize", "hblur", "squeezeh", "squeezev", "zoomin",
    "fadegrays", "coverleft", "coverright", "revealleft", "revealright",
]

TRANSITION_ALIASES = {
    "crossfade": "fade",
    "cross_dissolve": "dissolve",
    "dip_to_black": "fadeblack",
    "dip_to_white": "fadewhite",
    "zoom": "zoomin",
    "blur": "hblur",
    "push_left": "slideleft",
    "push_right": "slideright",
}


def resolve_transition(name: str) -> str:
    name = TRANSITION_ALIASES.get(name, name)
    if name not in TRANSITIONS:
        raise ClaudeCutError(
            f"Transition inconnue '{name}'. Disponibles : {', '.join(TRANSITIONS)}"
        )
    return name


def build_effects(effects, table, ctx, kind="vidéo") -> list[str]:
    out = []
    for i, eff in enumerate(effects or []):
        if isinstance(eff, str):
            eff = {"type": eff}
        name = eff.get("type")
        if name not in table:
            raise ClaudeCutError(
                f"Effet {kind} inconnu '{name}'. Disponibles : {', '.join(sorted(table))}"
            )
        ctx = dict(ctx, uid=f"{ctx.get('uid', 0)}_{i}")
        out.extend(table[name][0](eff, ctx))
    return out
