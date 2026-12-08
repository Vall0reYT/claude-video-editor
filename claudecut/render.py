"""Traduction d'une timeline normalisée en une commande FFmpeg unique (filter_complex)."""

from __future__ import annotations

import os
import shlex
import tempfile

from .effects import AUDIO_EFFECTS, VIDEO_EFFECTS, build_effects
from .utils import Cancelled, ClaudeCutError, default_font, run_ffmpeg, safe_filter_path

AFMT = "aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo"


def _even(x: float) -> int:
    return max(2, int(round(x / 2)) * 2)


def _atempo_chain(speed: float) -> list[str]:
    out = []
    s = speed
    while s < 0.5:
        out.append("atempo=0.5")
        s /= 0.5
    while s > 100:
        out.append("atempo=100")
        s /= 100
    if abs(s - 1.0) > 1e-6:
        out.append(f"atempo={s:.6f}")
    return out


def _drawtext_has_align() -> bool:
    """`text_align` n'existe que depuis FFmpeg 6.1."""
    import subprocess
    global _HAS_ALIGN
    if _HAS_ALIGN is None:
        res = subprocess.run(["ffmpeg", "-hide_banner", "-h", "filter=drawtext"],
                             capture_output=True, text=True)
        _HAS_ALIGN = "text_align" in res.stdout
    return _HAS_ALIGN


_HAS_ALIGN = None


class Renderer:
    def __init__(self, tl: dict, scale: float = 1.0, workdir: str | None = None):
        self.tl = tl
        out = tl["output"]
        self.W = _even(out["width"] * scale)
        self.H = _even(out["height"] * scale)
        self.fps = out["fps"]
        self.k = min(self.W, self.H) / 1080.0  # tailles exprimées pour une référence 1080p (petit côté)
        self.bg = out.get("background", "black")
        self.total = tl["duration"]
        self.workdir = workdir or tempfile.mkdtemp(prefix="claudecut_")
        self.inputs: list[list[str]] = []
        self.graph: list[str] = []
        self._n = 0
        self.has_text_align = _drawtext_has_align()

    # -- helpers -----------------------------------------------------------
    def label(self, prefix="s") -> str:
        self._n += 1
        return f"{prefix}{self._n}"

    def add_input(self, args: list[str]) -> int:
        self.inputs.append(args)
        return len(self.inputs) - 1

    def chain(self, src: str | None, filters: list[str], prefix="s") -> str:
        out = self.label(prefix)
        src_part = f"[{src}]" if src else ""
        self.graph.append(f"{src_part}{','.join(filters)}[{out}]")
        return out

    def fit_filters(self, fit: str) -> list[str]:
        W, H = self.W, self.H
        if fit == "cover":
            return [f"scale={W}:{H}:force_original_aspect_ratio=increase", f"crop={W}:{H}"]
        if fit == "stretch":
            return [f"scale={W}:{H}"]
        return [f"scale={W}:{H}:force_original_aspect_ratio=decrease",
                f"pad={W}:{H}:(ow-iw)/2:(oh-ih)/2:color={self.bg}"]

    def ctx(self, dur, uid) -> dict:
        return {"dur": dur, "width": self.W, "height": self.H, "fps": self.fps,
                "workdir": self.workdir, "uid": uid}

    # -- clips de la séquence principale -------------------------------------
    def clip(self, i: int, c: dict) -> tuple[str, str]:
        dur = c["dur"]
        kind = c["kind"]
        if kind == "video":
            idx = self.add_input(["-ss", f"{c['in']:.3f}", "-t", f"{c['out'] - c['in']:.3f}",
                                  "-i", c["source"]])
        elif kind == "image":
            idx = self.add_input(["-loop", "1", "-framerate", f"{self.fps:g}",
                                  "-t", f"{dur:.3f}", "-i", c["source"]])
        else:  # color
            idx = self.add_input(["-f", "lavfi", "-t", f"{dur:.3f}", "-i",
                                  f"color=c={c['color']}:s={self.W}x{self.H}:r={self.fps:g}"])

        vf = ["setpts=PTS-STARTPTS"]
        if c["speed"] != 1.0:
            vf.append(f"setpts=PTS/{c['speed']}")
        src = f"{idx}:v"
        if c["fit"] == "blur":
            # Fond flouté (format vertical depuis du 16:9) : image entière au centre,
            # la même image agrandie et floutée derrière.
            W, H = self.W, self.H
            pre = self.chain(src, vf, "p")
            a, b, bg, fg, mix = (self.label("p") for _ in range(5))
            self.graph.append(f"[{pre}]split=2[{a}][{b}]")
            self.graph.append(f"[{a}]scale={W // 4}:{H // 4}:force_original_aspect_ratio=increase,"
                              f"crop={W // 4}:{H // 4},boxblur=8:2,scale={W}:{H},setsar=1[{bg}]")
            self.graph.append(f"[{b}]scale={W}:{H}:force_original_aspect_ratio=decrease,setsar=1[{fg}]")
            self.graph.append(f"[{bg}][{fg}]overlay=(W-w)/2:(H-h)/2[{mix}]")
            src, vf = mix, []
        else:
            vf += self.fit_filters(c["fit"])
        vf += [f"fps={self.fps:g}", "format=yuv420p"]
        vf += build_effects(c.get("effects"), VIDEO_EFFECTS, self.ctx(dur, f"c{i}"))
        vf += [f"trim=duration={dur:.3f}", "setpts=PTS-STARTPTS", "format=yuv420p",
               "setsar=1", "settb=AVTB"]
        v = self.chain(src, vf, "v")

        if c["_info"].get("has_audio") and not c["mute"]:
            af = ["asetpts=PTS-STARTPTS"] + _atempo_chain(c["speed"]) + [AFMT]
            if c["volume"] != 1.0:
                af.append(f"volume={c['volume']}")
            af += build_effects(c.get("audio_effects"), AUDIO_EFFECTS,
                                self.ctx(dur, f"a{i}"), "audio")
            af += ["apad", f"atrim=duration={dur:.3f}", "asetpts=PTS-STARTPTS"]
            a = self.chain(f"{idx}:a", af, "a")
        else:
            a = self.chain(None, [f"anullsrc=r=48000:cl=stereo", f"atrim=duration={dur:.3f}",
                                  AFMT], "a")
        return v, a

    def sequence(self) -> tuple[str, str]:
        clips = self.tl["clips"]
        v, a = self.clip(0, clips[0])
        acc = clips[0]["dur"]
        for i, c in enumerate(clips[1:], start=1):
            v2, a2 = self.clip(i, c)
            tr = c["transition"]
            if tr:
                d = tr["duration"]
                off = acc - d
                nv = self.label("v")
                self.graph.append(f"[{v}][{v2}]xfade=transition={tr['type']}:duration={d:.3f}"
                                  f":offset={off:.3f}[{nv}]")
                na = self.label("a")
                self.graph.append(f"[{a}][{a2}]acrossfade=d={d:.3f}:c1=tri:c2=tri[{na}]")
                acc += c["dur"] - d
            else:
                nv, na = self.label("v"), self.label("a")
                self.graph.append(f"[{v}][{v2}]concat=n=2:v=1:a=0[{nv}]")
                self.graph.append(f"[{a}][{a2}]concat=n=2:v=0:a=1[{na}]")
                acc += c["dur"]
            v, a = nv, na
        return v, a

    # -- incrustations -------------------------------------------------------
    def _xy(self, pos, text=False) -> tuple[str, str]:
        m = int(round(50 * self.k))
        if text:
            W, H, w, h = "w", "h", "tw", "th"
        else:
            W, H, w, h = "W", "H", "w", "h"
        if isinstance(pos, dict):
            def conv(val, full):
                if isinstance(val, (int, float)):
                    return f"{full}*{val}" if 0 <= val <= 1 else f"{val * self.k:.0f}"
                return str(val)
            return conv(pos.get("x", 0.5), W), conv(pos.get("y", 0.5), H)
        cx, cy = f"({W}-{w})/2", f"({H}-{h})/2"
        left, right = f"{m}", f"{W}-{w}-{m}"
        top, bottom = f"{m}", f"{H}-{h}-{m}"
        table = {
            "center": (cx, cy), "top": (cx, top), "bottom": (cx, bottom),
            "left": (left, cy), "right": (right, cy),
            "top-left": (left, top), "top-right": (right, top),
            "bottom-left": (left, bottom), "bottom-right": (right, bottom),
            "lower-third": (f"{m * 2}", f"{H}*0.74"),
        }
        return table[pos]

    @staticmethod
    def _alpha_expr(s, e, f) -> str:
        if f <= 0:
            return "1"
        return (f"if(lt(t,{s:.3f}),0,if(lt(t,{s + f:.3f}),(t-{s:.3f})/{f:.3f},"
                f"if(lt(t,{e - f:.3f}),1,if(lt(t,{e:.3f}),({e:.3f}-t)/{f:.3f},0))))")

    def text(self, v: str, o: dict, uid: str) -> str:
        s = o["start"]
        e = o["end"] if o["end"] is not None else self.total
        fade = float(o.get("fade", 0.3))
        txt_name = f"text_{uid}.txt"  # relatif : FFmpeg tourne dans self.workdir
        with open(os.path.join(self.workdir, txt_name), "w", encoding="utf-8") as fh:
            fh.write(str(o["text"]))
        font = o.get("font") or default_font()
        size = int(round(float(o.get("size", 64)) * self.k))
        color = o.get("color", "white")
        x, y = self._xy(o["position"], text=True)
        if o.get("slide") and fade > 0:
            y = f"{y}+{int(40 * self.k)}*(1-min(1,max(0,(t-{s:.3f})/{fade:.3f})))"
        parts = [
            f"textfile={txt_name}", "expansion=none", f"fontsize={size}",
            f"fontcolor={color}", f"x='{x}'", f"y='{y}'",
            f"line_spacing={int(size * 0.2)}",
            f"enable='between(t,{s:.3f},{e:.3f})'",
            f"alpha='{self._alpha_expr(s, e, fade)}'",
        ]
        align = o.get("align")
        if align is None and isinstance(o["position"], str):
            align = ("left" if "left" in o["position"] or o["position"] == "lower-third"
                     else "right" if "right" in o["position"] else "center")
        if align and self.has_text_align:
            parts.append(f"text_align={ {'left': 'L', 'right': 'R'}.get(align, 'C') }")
        if font:
            parts.insert(0, f"fontfile={safe_filter_path(font, self.workdir, 'font_' + uid)}")
        if o.get("box"):
            box_color = o.get("box_color", "black@0.55")
            parts += ["box=1", f"boxcolor={box_color}", f"boxborderw={int(size * 0.35)}"]
        if o.get("outline", 0):
            parts += [f"borderw={int(float(o['outline']) * self.k)}",
                      f"bordercolor={o.get('outline_color', 'black')}"]
        if o.get("shadow", True):
            parts += [f"shadowx={max(1, int(3 * self.k))}", f"shadowy={max(1, int(3 * self.k))}",
                      "shadowcolor=black@0.6"]
        return self.chain(v, ["drawtext=" + ":".join(parts)], "v")

    def image(self, v: str, o: dict, uid: str) -> str:
        s = o["start"]
        e = o["end"] if o["end"] is not None else self.total
        fade = float(o.get("fade", 0))
        idx = self.add_input(["-loop", "1", "-framerate", f"{self.fps:g}",
                              "-t", f"{self.total:.3f}", "-i", o["source"]])
        width = _even(float(o.get("width", 300)) * self.k)
        f = [f"scale={width}:-2", "format=rgba"]
        op = float(o.get("opacity", 1.0))
        if op < 1:
            f.append(f"colorchannelmixer=aa={op}")
        if fade > 0:
            f += [f"fade=t=in:st={s:.3f}:d={fade:.3f}:alpha=1",
                  f"fade=t=out:st={e - fade:.3f}:d={fade:.3f}:alpha=1"]
        ov = self.chain(f"{idx}:v", f, "o")
        x, y = self._xy(o["position"])
        return self._overlay(v, ov, x, y, s, e)

    def video(self, v: str, o: dict, uid: str, extra_audio: list) -> str:
        from .utils import probe
        s = o["start"]
        info = probe(o["source"])
        src_in = float(o.get("in", 0))
        avail = (info["duration"] or 0) - src_in
        e = o["end"] if o["end"] is not None else min(self.total, s + avail)
        dur = min(e - s, avail)
        e = s + dur
        idx = self.add_input(["-ss", f"{src_in:.3f}", "-t", f"{dur:.3f}", "-i", o["source"]])
        width = _even(float(o.get("width", 640)) * self.k)
        f = ["setpts=PTS-STARTPTS", f"fps={self.fps:g}", f"scale={width}:-2"]
        if o.get("chromakey"):
            ck = o["chromakey"] if isinstance(o["chromakey"], str) else "0x00FF00"
            f += [f"chromakey={ck}:{o.get('similarity', 0.15)}:{o.get('blend', 0.05)}"]
        f += ["format=yuva420p"]
        if o.get("border"):
            bw = max(2, int(float(o["border"]) * self.k))
            f += [f"pad=iw+{2 * bw}:ih+{2 * bw}:{bw}:{bw}:color={o.get('border_color', 'white')}"]
        f += [f"setpts=PTS+{s:.3f}/TB"]
        ov = self.chain(f"{idx}:v", f, "o")
        if o.get("audio") and info["has_audio"]:
            extra_audio.append({"input": idx, "start": s, "dur": dur,
                                "volume": float(o.get("volume", 1.0))})
        x, y = self._xy(o["position"])
        return self._overlay(v, ov, x, y, s, e)

    def _overlay(self, v, ov, x, y, s, e) -> str:
        out = self.label("v")
        self.graph.append(f"[{v}][{ov}]overlay=x='{x}':y='{y}':eof_action=pass:"
                          f"enable='between(t,{s:.3f},{e:.3f})'[{out}]")
        return out

    def captions(self, v: str) -> str:
        style = {"position": "bottom", "size": 46, "box": True, "fade": 0.1, "shadow": False}
        style.update(self.tl.get("captions_style") or {})
        for i, cap in enumerate(self.tl["captions"]):
            o = dict(style)
            o.update(cap)
            from .utils import parse_time
            o["start"], o["end"] = parse_time(o["start"]), parse_time(o["end"])
            v = self.text(v, o, f"cap{i}")
        return v

    def subtitles(self, v: str) -> str:
        subs = self.tl.get("subtitles")
        if not subs:
            return v
        path = safe_filter_path(subs["file"], self.workdir, "subs")
        opt = f"subtitles=filename={path}"
        if subs.get("style"):
            opt += f":force_style='{subs['style']}'"
        return self.chain(v, [opt], "v")

    # -- pistes audio ------------------------------------------------------------
    def audio_tracks(self, a: str, extra_audio: list) -> str:
        tracks = self.tl["audio"]
        if not tracks and not extra_audio:
            return a
        n_duck = sum(1 for t in tracks if t["duck"])
        sc_labels = []
        if n_duck:
            main = self.label("a")
            sc_labels = [self.label("sc") for _ in range(n_duck)]
            self.graph.append(f"[{a}]asplit={n_duck + 1}[{main}]" + "".join(f"[{l}]" for l in sc_labels))
            a = main
        mix = [a]
        for j, t in enumerate(tracks):
            pre = ["-stream_loop", "-1"] if t["loop"] else []
            idx = self.add_input(pre + ["-ss", f"{t['in']:.3f}", "-i", t["source"]])
            length = (t["end"] if t["end"] is not None else self.total) - t["start"]
            if not t["loop"]:
                length = min(length, (t["_info"]["duration"] or length) - t["in"])
            length = max(0.05, length)
            f = [f"atrim=duration={length:.3f}", "asetpts=PTS-STARTPTS", AFMT]
            if t["volume"] != 1.0:
                f.append(f"volume={t['volume']}")
            if t["fade_in"] > 0:
                f.append(f"afade=t=in:st=0:d={t['fade_in']}")
            if t["fade_out"] > 0:
                f.append(f"afade=t=out:st={max(0, length - t['fade_out']):.3f}:d={t['fade_out']}")
            f += build_effects(t.get("effects"), AUDIO_EFFECTS, self.ctx(length, f"m{j}"), "audio")
            ms = int(t["start"] * 1000)
            if ms > 0:
                f.append(f"adelay={ms}:all=1")
            f.append("apad")
            lab = self.chain(f"{idx}:a", f, "m")
            if t["duck"]:
                sc = sc_labels.pop(0)
                ducked = self.label("m")
                amt = float(t.get("duck_amount", 8))
                self.graph.append(f"[{lab}][{sc}]sidechaincompress=threshold=0.03:ratio={amt}"
                                  f":attack=40:release=450:makeup=1[{ducked}]")
                lab = ducked
            mix.append(lab)
        for ea in extra_audio:
            f = ["asetpts=PTS-STARTPTS", AFMT, f"volume={ea['volume']}",
                 f"adelay={int(ea['start'] * 1000)}:all=1", "apad"]
            mix.append(self.chain(f"{ea['input']}:a", f, "m"))
        out = self.label("a")
        self.graph.append("".join(f"[{m}]" for m in mix) +
                          f"amix=inputs={len(mix)}:duration=first:normalize=0:dropout_transition=0[{out}]")
        return out

    # -- assemblage final ------------------------------------------------------
    def build(self, out_path: str | None = None, preview: bool = False,
              range_start=None, range_end=None) -> list[str]:
        v, a = self.sequence()
        extra_audio: list = []
        for i, o in enumerate(self.tl["overlays"]):
            if o["type"] == "text":
                v = self.text(v, o, f"t{i}")
            elif o["type"] == "image":
                v = self.image(v, o, f"i{i}")
            else:
                v = self.video(v, o, f"o{i}", extra_audio)
        if self.tl["captions"]:
            v = self.captions(v)
        v = self.subtitles(v)
        master = self.tl["master"]
        mfx = build_effects(master.get("effects"), VIDEO_EFFECTS, self.ctx(self.total, "master"))
        v = self.chain(v, mfx + ["format=yuv420p"], "vout")

        a = self.audio_tracks(a, extra_audio)
        afx = build_effects(master.get("audio_effects"), AUDIO_EFFECTS,
                            self.ctx(self.total, "masteraudio"), "audio")
        if master.get("normalize", False):
            afx += ["loudnorm=I=-16:TP=-1.5:LRA=11"]
        a = self.chain(a, afx + [AFMT, f"atrim=duration={self.total:.3f}"], "aout")

        out = self.tl["output"]
        path = os.path.abspath(out_path or out["path"])
        ext = os.path.splitext(path)[1].lower()
        args = []
        for inp in self.inputs:
            args += inp
        args += ["-filter_complex", ";".join(self.graph), "-map", f"[{v}]", "-map", f"[{a}]"]
        if ext == ".webm":
            args += ["-c:v", "libvpx-vp9", "-b:v", "0", "-crf", str(out.get("crf", 32)),
                     "-row-mt", "1", "-deadline", "realtime" if preview else "good",
                     "-c:a", "libopus", "-b:a", "160k"]
        else:
            preset = "ultrafast" if preview else out.get("preset", "veryfast")
            crf = 30 if preview else out.get("crf", 20)
            args += ["-c:v", "libx264", "-preset", str(preset), "-crf", str(crf),
                     "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", str(out.get("audio_bitrate", "192k"))]
            if ext in (".mp4", ".mov", ".m4v"):
                args += ["-movflags", "+faststart"]
        args += ["-r", f"{self.fps:g}", "-ar", "48000"]
        if range_start is not None:
            args += ["-ss", f"{float(range_start):.3f}"]
        if range_end is not None:
            args += ["-to", f"{float(range_end):.3f}"]
        else:
            args += ["-t", f"{self.total:.3f}"]
        args.append(path)
        return args


def render(tl: dict, out_path: str | None = None, preview: bool = False, scale: float | None = None,
           range_start=None, range_end=None, dry_run: bool = False, verbose: bool = False,
           progress=None) -> str:
    scale = scale if scale is not None else (0.5 if preview else 1.0)
    r = Renderer(tl, scale=scale)
    args = r.build(out_path, preview=preview, range_start=range_start, range_end=range_end)
    path = args[-1]
    if dry_run:
        return (f"cd {shlex.quote(r.workdir)} && ffmpeg -y "
                + " ".join(shlex.quote(a) for a in args))
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    try:
        span = (float(range_end) if range_end is not None else tl["duration"]) - (
            float(range_start) if range_start is not None else 0.0)
        run_ffmpeg(args, verbose=verbose, cwd=r.workdir, progress=progress, total=span)
    except Cancelled:
        raise
    except ClaudeCutError as e:
        raise ClaudeCutError(f"{e}\n\nAstuce : `claudecut render <timeline> --dry-run` affiche la "
                             "commande FFmpeg complète pour diagnostiquer.") from None
    return path
