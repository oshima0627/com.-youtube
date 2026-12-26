# -*- coding: utf-8 -*-
"""切り出した区間を投稿用の動画に書き出す。

ショートは 16:9 の素材を 9:16 に収める必要がある。中央を切り抜くと画面端の
人物が落ちるため、背景にぼかした全体像を敷き、前景に原寸を重ねる方式を採る。

2026-12-26 から見た目は案B（シネマティック・グラスモーフィズム型）。
overlay.py が書くカードの形（*.mask.png）で、ぼかした映像を切り抜いて敷き、
その上にガラスの色と文字を重ねる。進捗バーは時刻に合わせてここで描く。
"""

import re
import subprocess
from pathlib import Path

from . import config, overlay, transcript

SHORT_FILTER = (
    "[0:v]scale={w}:{h}:force_original_aspect_ratio=increase,"
    "crop={w}:{h},boxblur=30:2,eq=brightness=-0.04:saturation=1.04[bg];"
    "[0:v]scale={w}:-2[fg];"
    "[bg][fg]overlay=(W-w)/2:(H-h)/2[v]"
)

SUB_STYLE_SHORT = (
    "FontName=Yu Gothic UI,FontSize=17,Bold=1,PrimaryColour=&H00FFFFFF,"
    "OutlineColour=&H00202020,BorderStyle=1,Outline=3,Shadow=1,"
    "Alignment=2,MarginV=90"
)
SUB_STYLE_WIDE = (
    "FontName=Yu Gothic UI,FontSize=20,Bold=1,PrimaryColour=&H00FFFFFF,"
    "OutlineColour=&H00202020,BorderStyle=1,Outline=3,Shadow=1,"
    "Alignment=2,MarginV=40"
)

GOLD_FFMPEG = "0xF2C879"
FROST_SIGMA = 16          # plan-B の backdrop-filter: blur(18px) に相当


def _srt_time(seconds):
    if seconds < 0:
        seconds = 0
    ms = int(round(seconds * 1000))
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def write_srt(segments, start, end, dest: Path):
    """区間内の字幕を、区間先頭を 0 とした SRT にする。

    自動字幕は同じ文が連続して出ることがあるため、直前と同一のものは落とす。
    """
    lines, n, prev = [], 0, None
    for s in transcript.slice_segments(segments, start, end):
        text = s["text"].strip()
        if not text or text == prev or text.startswith("["):
            prev = text
            continue
        prev = text
        n += 1
        lines += [
            str(n),
            f"{_srt_time(s['start'] - start)} --> {_srt_time(min(s['end'], end) - start)}",
            text,
            "",
        ]
    dest.write_text("\n".join(lines), encoding="utf-8")
    return dest


def _ffmpeg(args, cwd):
    r = subprocess.run(["ffmpeg", "-y", *args], capture_output=True,
                       encoding="utf-8", errors="replace", cwd=cwd)
    if r.returncode != 0:
        raise RuntimeError(f"ffmpeg が失敗しました:\n{r.stderr.strip()[-2500:]}")


def probe_duration(src: Path):
    r = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "csv=p=0", str(src)],
        capture_output=True, encoding="utf-8", errors="replace")
    try:
        return float(r.stdout.strip())
    except ValueError:
        return None


def _enable(window):
    if not window:
        return ""
    t0, t1 = window
    if t1 is None:
        return f":enable='gte(t,{t0:.2f})'"
    return f":enable='between(t,{t0:.2f},{t1:.2f})'"


class _Graph:
    """filter_complex を組み立てる。入力番号とラベルを管理する。"""

    def __init__(self, cwd):
        self.cwd = Path(cwd)
        self.inputs = []
        self.parts = []
        self.n = 0
        self.k = 0

    def add_input(self, path):
        self.inputs += ["-i", self._rel(path)]
        self.n += 1
        return self.n - 1

    def _rel(self, path):
        path = Path(path)
        try:
            return str(path.resolve().relative_to(self.cwd.resolve()))
        except ValueError:
            return str(path.resolve())

    def label(self, prefix="g"):
        self.k += 1
        return f"[{prefix}{self.k}]"

    def frost_base(self, last, count):
        """カードの下に敷くぼかし映像を、カードの枚数ぶんに分けて作る。"""
        a, b = self.label("s"), self.label("s")
        self.parts.append(f"{last}split=2{a}{b}")
        blur = self.label("blur")
        self.parts.append(f"{b}gblur=sigma={FROST_SIGMA}:steps=2{blur}")
        self.blur_outs = [self.label("b") for _ in range(max(1, count))]
        if count > 1:
            self.parts.append(f"{blur}split={count}{''.join(self.blur_outs)}")
        else:
            self.blur_outs = [blur]
        return a

    def next_blur(self):
        return self.blur_outs.pop(0)

    def glass(self, last, blur, png, mask, window=None):
        """mask の形にぼかし映像を切り抜き、その上に png（ガラス＋文字）を重ねる。"""
        idx = self.add_input(png)
        if mask:
            m = self.add_input(mask)
            b = self.next_blur()
            fr = self.label("fr")
            self.parts.append(
                f"{b}[{m}:v]alphamerge,format=yuva420p{fr}")
            g = self.label("g")
            self.parts.append(f"{last}{fr}overlay=0:0:format=auto{_enable(window)}{g}")
            last = g
        o = self.label("o")
        self.parts.append(f"{last}[{idx}:v]overlay=0:0:format=auto{_enable(window)}{o}")
        return o


def _short_progress_filters(duration):
    """ショート上部の極細分割バー。進んだ分をシャンパンゴールドで塗る。"""
    if not duration or duration <= 0:
        return []
    left, right = overlay.SHORT_SAFE_LEFT, overlay.SHORT_SAFE_RIGHT
    n, gap = overlay.SHORT_SEGMENTS, 10
    seg = (right - left - gap * (n - 1)) / n
    y, h = overlay.SHORT_PROGRESS_Y, overlay.SHORT_PROGRESS_H
    out = []
    for i in range(n):
        x = left + i * (seg + gap)
        # 区間 i の進み具合（0〜1）
        p = f"min(1,max(0,t/{duration:.3f}*{n}-{i}))"
        out.append(
            f"drawbox=x={x:.1f}:y={y}:w='{seg:.1f}*({p})':h={h}:"
            f"color={GOLD_FFMPEG}@0.95:t=fill:enable='gt({p},0.001)'")
    return out


def _wide_progress_filters(duration):
    """横型の上部バーの極細線。進んだ分を金色にし、先端に光る点を置く。"""
    if not duration or duration <= 0:
        return []
    x0, x1 = overlay.WIDE_LINE_X0, overlay.WIDE_LINE_X1
    y, h = overlay.WIDE_LINE_Y, overlay.WIDE_LINE_H
    span = x1 - x0
    p = f"min(1,max(0,t/{duration:.3f}))"
    return [
        f"drawbox=x={x0}:y={y - h / 2}:w='{span}*({p})':h={h}:"
        f"color={GOLD_FFMPEG}:t=fill:enable='gt({p},0.001)'",
    ]


def _wide_dot_overlay(graph, last, duration, dot_png):
    if not duration or duration <= 0:
        return last
    idx = graph.add_input(dot_png)
    x0, x1 = overlay.WIDE_LINE_X0, overlay.WIDE_LINE_X1
    y = overlay.WIDE_LINE_Y
    span = x1 - x0
    p = f"min(1,max(0,t/{duration:.3f}))"
    o = graph.label("dot")
    graph.parts.append(
        f"{last}[{idx}:v]overlay=x='{x0}+{span}*({p})-15':y={y - 15}:format=auto{o}")
    return o


def _apply_filters(graph, last, filters):
    for f in filters:
        o = graph.label("d")
        graph.parts.append(f"{last}{f}{o}")
        last = o
    return last


def render_short(src: Path, dest: Path, srt: Path = None, overlay: Path = None,
                 duration=None, prompts=None):
    """9:16。背景はぼかした全体像、前景に原寸を中央配置する。

    srt は既定で焼き込まない。コムドットの本編は字幕が既に焼き込まれており、
    重ねると二重字幕になる。素材側に字幕が無い場合だけ srt を渡す。

    overlay に透過PNGを渡すと、上下の帯に案Bのガラスカードを載せる。
    同じ場所の *.mask.png があれば、カードの下の映像をぼかしてフロストガラスにする。
    """
    src, dest = Path(src), Path(dest)
    fmt = config.settings()["formats"]["short"]
    g = _Graph(src.parent)
    g.add_input(src)
    g.parts.append(SHORT_FILTER.format(w=fmt["width"], h=fmt["height"]))
    last = "[v]"
    if srt:
        g.parts.append(f"{last}subtitles={Path(srt).name}:force_style='{SUB_STYLE_SHORT}'[s]")
        last = "[s]"

    layers = []
    if overlay:
        mask, _, _ = globals()["overlay"].overlay_layers(overlay)
        layers.append((overlay, mask, None))
    for png, t0, t1 in prompts or ():
        mask, _, _ = globals()["overlay"].overlay_layers(png)
        layers.append((png, mask, (t0, t1)))

    if any(m for _, m, _ in layers):
        last = g.frost_base(last, sum(1 for _, m, _ in layers if m))
    for png, mask, window in layers:
        last = g.glass(last, None, png, mask, window)

    total = duration or probe_duration(src)
    if overlay:
        last = _apply_filters(g, last, _short_progress_filters(total))

    trim = ["-t", str(duration)] if duration else []
    vf = ";".join(g.parts)
    _ffmpeg([*g.inputs, "-filter_complex", vf, "-map", last, "-map", "0:a",
             *trim,
             "-c:v", "libx264", "-preset", "medium", "-crf", "20",
             "-c:a", "aac", "-b:a", "192k", str(dest.resolve())], cwd=src.parent)
    return dest


SCENE_THRESHOLD = 0.4      # これ以上の変化を場面転換とみなす
TAIL_RATIO = 0.25          # 末尾のこの範囲に転換があれば切り詰める


def find_scene_cuts(src: Path, threshold=SCENE_THRESHOLD):
    """場面転換の時刻を返す。素材の先頭を0秒とする。"""
    r = subprocess.run(
        ["ffmpeg", "-hide_banner", "-nostats", "-loglevel", "error",
         "-i", str(src), "-vf",
         f"select='gt(scene,{threshold})',metadata=print:file=-",
         "-an", "-f", "null", "-"],
        capture_output=True, encoding="utf-8", errors="replace")
    cuts = []
    for line in r.stdout.splitlines():
        m = re.search(r"pts_time:([\d.]+)", line)
        if m:
            cuts.append(float(m.group(1)))
    return sorted(cuts)


def tail_scene_cuts(src: Path, duration, tail_ratio=TAIL_RATIO,
                    threshold=SCENE_THRESHOLD):
    """末尾にある場面転換の時刻を返す。**自動では切らない。**

    区間の終わりが別のカットに食い込むと、話が終わっていないのに関係ない
    映像で終わる切り抜きになる。実際に2本がそうなっていた。

    ただし**画素の変化だけでは「カメラの切り替え」と「話題の変わり目」を
    区別できない。** 正解が分かっている4本で閾値を振って測った結果:

        0.4 / 0.5   実際の問題2件を検出、誤検出1件
        0.6         1件のみ検出、誤検出0件
        0.7 以上    検出0件

    どの値でも分離しない。コムドットは同じ場面内でカメラを頻繁に切り替える。
    切り詰めは中身を捨てる操作なので、誤検出の害のほうが大きい。
    ここは検出結果を出すだけにして、採否は文脈を持つ側が決める。
    """
    tail_start = duration * (1 - tail_ratio)
    return [c for c in find_scene_cuts(src, threshold) if tail_start <= c < duration]


class TooLong(RuntimeError):
    """15分の壁を超えたもの。チャンネルが未確認なので投稿できない。"""


def assert_within_limit(seconds):
    """15分を超えていないか。設定値ではなくここで機械的に止める。

    電話番号確認ができないチャンネルは15分超の動画を投稿できない。
    書き出してからアップロードで弾かれると、時間もクォータも無駄になる。
    """
    limit = config.settings()["formats"]["wide"]["hard_limit_seconds"]
    if seconds >= limit:
        raise TooLong(
            f"{seconds:.0f}秒は上限 {limit}秒 以上です。"
            "このチャンネルは電話番号確認ができておらず、15分を超える動画を"
            "投稿できません（docs/youtube-api-setup.md）")
    return seconds


# 冒頭の何秒だけ帯を出すか。出しっぱなしにすると本編を隠し続ける
WIDE_BANNER_SECONDS = overlay.WIDE_BANNER_SECONDS


def render_wide(src: Path, dest: Path, srt: Path = None, overlay: Path = None,
                banner_seconds=WIDE_BANNER_SECONDS, prompts=None):
    """16:9。素材のまま出し、上部ガラスバーは全編、フックカードは冒頭だけ重ねる。

    フックカードを出しっぱなしにしない。16:9 は全面が映像で死角が無いため、
    ずっと出すと本編を隠し続けることになる。上部バーは極細の進捗だけを持ち、
    画面の上端に収まるので全編出しても邪魔になりにくい。
    """
    src, dest = Path(src), Path(dest)
    fmt = config.settings()["formats"]["wide"]
    g = _Graph(src.parent)
    g.add_input(src)
    g.parts.append(
        f"[0:v]scale={fmt['width']}:{fmt['height']}:force_original_aspect_ratio=decrease,"
        f"pad={fmt['width']}:{fmt['height']}:(ow-iw)/2:(oh-ih)/2[v]")
    last = "[v]"
    if srt:
        g.parts.append(f"{last}subtitles={Path(srt).name}:force_style='{SUB_STYLE_WIDE}'[s]")
        last = "[s]"

    ov = globals()["overlay"]
    layers = []   # (png, mask, window)
    chrome = chrome_mask = None
    if overlay:
        mask, chrome, chrome_mask = ov.overlay_layers(overlay)
        if chrome is None:
            # 古い overlay でも案Bの上部バーを出す
            chrome = src.parent / ".planb_wide_chrome.png"
            ov.build_wide_chrome(chrome)
            chrome_mask = ov.mask_path(chrome)
        layers.append((chrome, chrome_mask, None))
        layers.append((overlay, mask, (0, banner_seconds)))
    else:
        chrome = src.parent / ".planb_wide_chrome.png"
        ov.build_wide_chrome(chrome)
        layers.append((chrome, ov.mask_path(chrome), None))
    for png, t0, t1 in prompts or ():
        mask, _, _ = ov.overlay_layers(png)
        layers.append((png, mask, (t0, t1)))

    if any(m for _, m, _ in layers):
        last = g.frost_base(last, sum(1 for _, m, _ in layers if m))
    for png, mask, window in layers:
        last = g.glass(last, None, png, mask, window)

    total = probe_duration(src)
    last = _apply_filters(g, last, _wide_progress_filters(total))
    dot = src.parent / ".planb_progress_dot.png"
    ov.build_progress_dot(dot)
    last = _wide_dot_overlay(g, last, total, dot)

    vf = ";".join(g.parts)
    _ffmpeg([*g.inputs, "-filter_complex", vf, "-map", last, "-map", "0:a",
             "-c:v", "libx264", "-preset", "medium", "-crf", "20",
             "-c:a", "aac", "-b:a", "192k", str(dest.resolve())], cwd=src.parent)
    return dest
