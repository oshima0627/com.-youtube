# -*- coding: utf-8 -*-
"""ショートと横型に重ねる情報を、透過PNGとして作る（案B グラスモーフィズム）。

9:16 に収めた 16:9 の映像は、画面の約68%がぼかしの死角になる
（1920px のうち映像は 608px）。そこに**元動画に無い情報**を置く。

置くのは文脈の説明に限る。企画のルール、直前に何が起きたか、といった
「切り抜きから入った人が知らない前提」を補う。**笑いを足す書き込みや、
元の意図と違う印象を与える文言は入れない。** 出演者の名誉を害する編集に
あたりうるため。

ffmpeg の drawtext は Windows でフォントパスのエスケープが壊れやすく、
日本語の折り返しも自前になる。Pillow で作った PNG を overlay するほうが
字形と改行を完全に制御できる。
"""

import math
import os
import re
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from . import config

WINDOWS_FONT = "C:/Windows/Fonts/YuGothB.ttc"
LINUX_FONT = "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc"


def _font_path():
    """CLIPPER_FONT_PATH > Windows の游ゴシック > Linux の Noto Sans CJK。"""
    env = os.environ.get("CLIPPER_FONT_PATH")
    if env:
        return env
    if Path(WINDOWS_FONT).exists():
        return WINDOWS_FONT
    return LINUX_FONT


FONT_PATH = _font_path()

INK = (18, 18, 20)
PAPER = (255, 255, 255)
ACCENT = (230, 30, 45)
SUB = (196, 196, 202)


def font(size):
    return ImageFont.truetype(FONT_PATH, size, index=0)


# 行頭に来てはいけない文字（行頭禁則）。句読点・閉じ括弧・小書き仮名・長音符。
FORBID_LINE_START = "。、，．！？!?」』）］｝〉》ぁぃぅぇぉっゃゅょゎァィゥェォッャュョヮーゝゞ・:;"
# 行末に来てはいけない文字（行末禁則）。開き括弧。
FORBID_LINE_END = "「『（［｛〈《"

SENTENCE_END = "。！？!?"
COMMA = "、，,"
CLOSING = "」』）"
OPENING = "「『（"

# この語で終わる位置は文節の切れ目になりやすい。長いものから照合する。
# テ形の「て」を入れてある。無いと「たまらな／くなる」のように語中で割れた。
PARTICLES = ("という", "について", "によって", "からは", "までは", "ながら",
             "から", "まで", "より", "って", "ので", "けど", "ため", "たり",
             "では", "には", "とは", "でも", "ても",
             "は", "が", "を", "に", "へ", "と", "で", "も", "や", "の", "て")

# 1行の最短の目安。これを割る位置では折らない。
# 緩いと、点数の高い切れ目（閉じ括弧のあとなど）が行頭近くにあるときに
# そこで採用され、極端に短い行と余分な行数が生まれる。実際に
# 「「喋れない」／と言われて本当に声が／出なくなる」と3行に割れた。
MIN_LINE_RATIO = 0.62
MARGIN = 64
TEXT_MAX_WIDTH = 1080 - MARGIN * 2      # 本番の折り返し幅。テストもこれを使う
ORPHAN_MAX = 2             # 最終行がこの文字数以下なら詰め直す

# 数値と単位はひとかたまり。「231万5000円」を「231万」／「5000円」に割ると、
# 行をまたいだ数字が別の額に読める。しかも _script() から見ると「万」と「5」は
# 文字種が違うので、**むしろ切れ目として優先されていた**（実測で発生）。
_NUM = r"[0-9A-Za-z][0-9A-Za-z.,]*"
_UNIT = (r"パーセント|ポイント|項目|時間|キロ|メートル|トン|ドル|"
         r"[%％万億兆円年月日人名件回倍割歳個台本社校票席分秒]")
_NUM_TOKEN_RE = re.compile(rf"(?:{_NUM}(?:{_UNIT})*)+")


@lru_cache(maxsize=256)
def _number_interiors(text):
    """数値＋単位の途中にあたる位置。そこでは折らない。"""
    inside = set()
    for m in _NUM_TOKEN_RE.finditer(text):
        inside.update(range(m.start() + 1, m.end()))
    return frozenset(inside)


def _break_score(text, i):
    """text[:i] と text[i:] に割るときの良さ。大きいほど良く、0 は禁止。"""
    if i <= 0 or i >= len(text):
        return 0
    prev, nxt = text[i - 1], text[i]
    if nxt in FORBID_LINE_START:
        return 0
    if prev in FORBID_LINE_END:
        return 0
    if i in _number_interiors(text):
        return 0
    if prev in SENTENCE_END:
        return 100
    if prev in COMMA:
        return 80
    if prev in CLOSING:
        return 60
    if nxt in OPENING:
        return 50
    for p in PARTICLES:
        if text[:i].endswith(p):
            return 20 + len(p)
    # 文字種が変わる位置（漢字↔かな、かな↔カタカナ など）は語の境目のことが多い。
    # 助詞が見つからないときの次善手。これが無いと、どこでも1点になった結果
    # 幅いっぱいの位置が選ばれ、語の途中で割れる
    if _script(prev) != _script(nxt):
        return 10
    return 1                # どこでも割れるが最後の手段


def _script(ch):
    """文字種をざっくり分類する。語の境目の推定に使う。"""
    o = ord(ch)
    if 0x3040 <= o <= 0x309F:
        return "hiragana"
    if 0x30A0 <= o <= 0x30FF:
        return "katakana"
    if 0x4E00 <= o <= 0x9FFF:
        return "kanji"
    if ch.isascii() and ch.isalnum():
        return "latin"
    return "other"


def _fits(draw, s, f, max_width):
    return draw.textlength(s, font=f) <= max_width


def _wrap_one(draw, text, f, max_width):
    """1文を折り返す。切れ目の良さを優先し、語の途中で割らない。"""
    lines, rest = [], text
    while rest:
        if _fits(draw, rest, f, max_width):
            lines.append(rest)
            break

        hi = 1
        while hi < len(rest) and _fits(draw, rest[:hi + 1], f, max_width):
            hi += 1
        # 切り上げる。切り捨てると下限が緩み、短すぎる行を許してしまう
        lo = max(1, math.ceil(hi * MIN_LINE_RATIO))

        best_i, best_s = hi, -1
        for i in range(hi, lo - 1, -1):
            s = _break_score(rest, i)
            if s > best_s:
                best_s, best_i = s, i
            if best_s >= 60:            # 句読点・閉じ括弧なら十分good
                break
        lines.append(rest[:best_i])
        rest = rest[best_i:]
    return lines


def _split_sentences(text):
    """句点で区切る。**句点では必ず改行する**ため、文ごとに分けて折り返す。"""
    out, cur = [], ""
    for ch in text:
        cur += ch
        if ch in SENTENCE_END:
            out.append(cur)
            cur = ""
    if cur:
        out.append(cur)
    return out


def _wrap_legacy(draw, text, f, max_width):
    """日本語を読みやすい位置で折り返す。

    句点で改行し、やむを得ず折るときは文節の切れ目（読点・括弧・助詞のあと）を
    選ぶ。行頭に句読点や小書き仮名が来ないよう禁則処理もかける。
    最終行が1〜2文字だけ残る場合は、幅を詰めて割り直す。
    """
    if not text:
        return []
    lines = []
    for para in text.split("\n"):
        if not para:
            lines.append("")
            continue
        for sentence in _split_sentences(para):
            got = _wrap_one(draw, sentence, f, max_width)
            # 泣き別れ（最終行に1〜2文字だけ残る）を避ける
            if len(got) > 1 and len(got[-1]) <= ORPHAN_MAX:
                tighter = _wrap_one(draw, sentence, f, max_width * 0.88)
                if not (len(tighter) > 1 and len(tighter[-1]) <= ORPHAN_MAX):
                    got = tighter
            lines.extend(got)
    return lines


def _draw_block(d, lines, f, cx, y, fill, line_gap, stroke=6):
    """縁取り付きで中央揃えに描く。ぼかし背景の上でも読めるようにする。"""
    for line in lines:
        w = d.textlength(line, font=f)
        d.text((cx - w / 2, y), line, font=f, fill=fill,
               stroke_width=stroke, stroke_fill=INK)
        y += f.size + line_gap
    return y


# ── 案B シネマティック・グラスモーフィズム型（2026-12-26〜） ─────────────
#
# 大島さんの決定（2026-12-26 12:01 JST）で、全6チャンネルの動画デザインを
# 案B に刷新した。参照は /workspace/youtube-video-uiux/plan-B.html の
# コムドット欄「暖色ガラス×シャンパン。表情を最大限見せ、文脈は最小限に」。
#
# - 半透明の暖色フロストガラス（ffmpeg 側でカードの下の映像をぼかす）＋
#   細い明るい縁＋柔らかい影。差し色はシャンパンゴールド #F2C879
# - 極細の進捗バー。横型は上部ガラスバーの中に 1.5px 相当の線と点、
#   ショートは上部セーフゾーンに極細の分割バー
# - ショートは Shorts の UI（上の見出し、右のボタン列、下のチャンネル・説明欄）に
#   被らない安全帯にだけ置く。元動画の焼き込み字幕は 16:9 映像の下寄りにあるので、
#   自前のカードは映像の外（上の帯・下の帯）に置いて階層を分ける
#
# カードの位置は「フロスト用マスク」に白で描き、render.py がその形で
# ぼかした映像を切り抜いて下に敷く。マスクは overlay_layers() が返す。

from PIL import ImageFilter

DESIGN = "plan-b"

GOLD = (242, 200, 121, 255)
GOLD_SOFT = (242, 200, 121, 150)
PAPER = (255, 255, 255, 255)
PAPER_SOFT = (255, 255, 255, 224)
GLASS_FILL = (40, 29, 23, 118)        # 暖色ガラス。plan-B の rgba(18,20,28,.42) を暖色寄りに
GLASS_FILL_STRONG = (36, 26, 21, 196)  # 下に別のカードがあるとき（末尾の呼びかけ）
GLASS_BORDER = (255, 240, 222, 64)    # 細い明るい縁
GLASS_SHADOW = (0, 0, 0, 92)
CHANNEL_LABEL = "コムドット切り抜き"

# ショート 1080x1920 の安全帯。
# plan-B の点線（356x632 の画面で left14 / right66 / top50 / bottom110）を
# 1080x1920 に直すと left42 / right200 / top152 / bottom334。
# 依頼の目安（右 140〜160px、下 340〜380px）のうち厳しいほうを採る。
SHORT_SAFE_LEFT = 56
SHORT_SAFE_RIGHT = 1080 - 200        # 880。右ボタン列を避ける
SHORT_SAFE_TOP = 160
SHORT_SAFE_BOTTOM = 1920 - 380       # 1540。下のチャンネル名・説明欄を避ける
SHORT_PROGRESS_Y = 172
SHORT_PROGRESS_H = 6
SHORT_SEGMENTS = 3

# 横型 1920x1080
WIDE_BAR = (40, 28, 1880, 132)       # 上部ガラスバー
WIDE_HOOK_MAX_BOTTOM = 300          # これより下は顔が来やすい。長い文は文字を小さくして収める
WIDE_CHAPTERS = ("導入", "場面 2", "場面 3", "余韻")
WIDE_LINE_X0, WIDE_LINE_X1 = 1236, 1812
WIDE_LINE_Y = 70
WIDE_LINE_H = 3                      # 1.5px（1060幅のモック）を 1920 幅に直した太さ
WIDE_BANNER_SECONDS = 7


def font_medium(size):
    """補足や見出しラベル用。Bold より一段軽い Regular。"""
    path = FONT_PATH.replace("NotoSansCJK-Bold", "NotoSansCJK-Regular")
    if not Path(path).exists():
        return font(size)
    return ImageFont.truetype(path, size, index=0)


def mask_path(dest):
    dest = Path(dest)
    return dest.with_name(dest.stem + ".mask.png")


def chrome_path(dest):
    dest = Path(dest)
    return dest.with_name(dest.stem + ".chrome.png")


def _glass(img, mask, box, radius, fill=GLASS_FILL, shadow=True):
    """暖色フロストガラスのカードを描き、同じ形をマスクにも描く。"""
    box = [int(round(v)) for v in box]
    if shadow:
        sh = Image.new("RGBA", img.size, (0, 0, 0, 0))
        x0, y0, x1, y1 = box
        ImageDraw.Draw(sh).rounded_rectangle([x0, y0 + 10, x1, y1 + 14],
                                             radius=radius, fill=GLASS_SHADOW)
        img = Image.alpha_composite(img, sh.filter(ImageFilter.GaussianBlur(18)))
    panel = Image.new("RGBA", img.size, (0, 0, 0, 0))
    pd = ImageDraw.Draw(panel)
    pd.rounded_rectangle(box, radius=radius, fill=fill,
                         outline=GLASS_BORDER, width=2)
    # 上辺の内側にうっすら光を入れて、ガラスの厚みを出す
    pd.line([(box[0] + radius, box[1] + 2), (box[2] - radius, box[1] + 2)],
            fill=(255, 255, 255, 46), width=2)
    img = Image.alpha_composite(img, panel)
    if mask is not None:
        ImageDraw.Draw(mask).rounded_rectangle(box, radius=radius, fill=255)
    return img


def _fit_lines(d, text, max_w, size, min_size, max_lines):
    """収まるまで文字を小さくして折り返す。明示の改行は残す。"""
    while True:
        f = font(size)
        lines = []
        for part in str(text).split("\n"):
            lines.extend(wrap(d, part, f, max_w) if part else [""])
        widest = max((d.textlength(x, font=f) for x in lines), default=0)
        if (len(lines) <= max_lines and widest <= max_w) or size <= min_size:
            return f, lines
        size -= 2


def _text(d, xy, text, f, fill, anchor=None, shadow=True):
    if shadow:
        d.text((xy[0] + 2, xy[1] + 3), text, font=f, fill=(0, 0, 0, 110), anchor=anchor)
    d.text(xy, text, font=f, fill=fill, anchor=anchor)


def _tracked(d, xy, text, f, fill, tracking=0.12):
    """字間を広げて描く（ラベル用）。描いた幅を返す。"""
    x, y = xy
    for ch in text:
        _text(d, (x, y), ch, f, fill, shadow=False)
        x += d.textlength(ch, font=f) + f.size * tracking
    return x - xy[0]


def _dot(d, cx, cy, r, fill):
    d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=fill)


def short_video_band(width=1080, height=1920):
    video_h = int(width * 9 / 16)
    top = (height - video_h) // 2
    return top, top + video_h


# ── ショート ─────────────────────────────────────────────────────────

def build(hook, footer, dest, width=1080, height=1920, handle="@com.-meibamen"):
    """ショートの案B オーバーレイ（透過PNG）と、フロスト用マスクを書き出す。

    映像は中央に width*9/16 の高さで全面幅に乗る。hook は映像の上の帯、
    footer は映像の下の帯に、ガラスのカードとして置く。映像そのものには
    重ねないので、表情にも元動画の焼き込み字幕にも被らない。
    """
    dest = Path(dest)
    img = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    mask = Image.new("L", (width, height), 0)
    top_zone, bottom_zone = short_video_band(width, height)
    left, right = SHORT_SAFE_LEFT, SHORT_SAFE_RIGHT
    d = ImageDraw.Draw(img)

    if hook or footer:
        # 進捗バーの下地（進んだ分は render が金色で描く）
        n, gap = SHORT_SEGMENTS, 10
        seg = (right - left - gap * (n - 1)) / n
        y0 = SHORT_PROGRESS_Y
        for i in range(n):
            x = left + i * (seg + gap)
            d.rounded_rectangle([x, y0, x + seg, y0 + SHORT_PROGRESS_H],
                                radius=SHORT_PROGRESS_H / 2, fill=(255, 255, 255, 92))

        # ハンドルの小さなガラス札
        if handle:
            fh = font_medium(30)
            label = CHANNEL_LABEL
            tw = d.textlength(label, font=fh)
            bx0, by0 = left, 196
            bx1, by1 = bx0 + tw + 30 + 44, by0 + 54
            img = _glass(img, mask, [bx0, by0, bx1, by1], 27)
            d = ImageDraw.Draw(img)
            _dot(d, bx0 + 26, (by0 + by1) / 2, 7, GOLD)
            _text(d, (bx0 + 44, (by0 + by1) / 2), label, fh, PAPER_SOFT, anchor="lm")

    if hook:
        pad_x, pad_top, pad_bot = 36, 26, 32
        max_w = right - left - pad_x * 2
        cy1 = top_zone - 28
        avail = cy1 - 270                      # ハンドル札の下から映像の手前まで
        size = 76
        while True:
            f, lines = _fit_lines(d, hook, max_w, size, size, 3)
            gap = int(f.size * 0.24)
            label_h = 44
            body_h = len(lines) * f.size + (len(lines) - 1) * gap
            card_h = pad_top + label_h + body_h + pad_bot
            if card_h <= avail or size <= 44:
                break
            size -= 2
        cy0 = cy1 - card_h
        img = _glass(img, mask, [left, cy0, right, cy1], 30)
        d = ImageDraw.Draw(img)
        fl = font(26)
        _tracked(d, (left + pad_x, cy0 + pad_top), "0秒フック", fl, GOLD, 0.14)
        y = cy0 + pad_top + label_h
        for line in lines:
            _text(d, (left + pad_x, y), line, f, PAPER)
            y += f.size + gap

    if footer:
        pad_x, pad_top, pad_bot = 36, 24, 30
        max_w = right - left - pad_x * 2
        cy0 = bottom_zone + 28
        avail = SHORT_SAFE_BOTTOM - cy0        # 下の Shorts UI 帯の手前まで
        size = 46
        while True:
            f, lines = _fit_lines(d, footer, max_w, size, size, 4)
            gap = int(f.size * 0.3)
            label_h = 44
            body_h = len(lines) * f.size + (len(lines) - 1) * gap
            card_h = pad_top + label_h + body_h + pad_bot
            if card_h <= avail and len(lines) <= 4:
                break
            if size <= 24:
                # それでも収まらない長文は、安全帯に入る行数で打ち切る
                while lines and card_h > avail:
                    lines = lines[:-1]
                    body_h = len(lines) * f.size + (len(lines) - 1) * gap
                    card_h = pad_top + label_h + body_h + pad_bot
                break
            size -= 2
        cy1 = cy0 + card_h
        img = _glass(img, mask, [left, cy0, right, cy1], 28)
        d = ImageDraw.Draw(img)
        fl = font(26)
        _tracked(d, (left + pad_x, cy0 + pad_top), "これまでの流れ", fl, GOLD, 0.1)
        y = cy0 + pad_top + label_h
        for line in lines:
            _text(d, (left + pad_x, y), line, f, PAPER_SOFT)
            y += f.size + gap

    dest.parent.mkdir(parents=True, exist_ok=True)
    img.save(dest)
    mask.save(mask_path(dest))
    return dest


def build_for_clip(video_id, clip, dest=None):
    dest = dest or (config.work_dir(video_id) / f"{clip['clip_id']}_overlay.png")
    return build(clip.get("hook"), clip.get("footer"), dest)


# ── 横型 ────────────────────────────────────────────────────────────
#
# 16:9 は全面が映像。上部ガラスバー（チャンネル名＋極細チャプター進捗）は
# 全編に出し、冒頭のフックカードだけ冒頭の数秒で消す。**下部には置かない。**
# コムドットの本編は画面下に字幕を焼き込んでおり、必ずぶつかる。

def build_wide_chrome(dest, width=1920, height=1080, label=CHANNEL_LABEL):
    """横型の全編に出す上部ガラスバー。進捗の線と点の下地、章の名前を描く。

    進んだ分の金の線と光る点は render_wide が時刻に合わせて描く。
    """
    dest = Path(dest)
    img = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    mask = Image.new("L", (width, height), 0)
    img = _glass(img, mask, WIDE_BAR, 24)
    d = ImageDraw.Draw(img)
    cy = (WIDE_BAR[1] + WIDE_BAR[3]) / 2
    _dot(d, WIDE_BAR[0] + 40, cy, 8, GOLD)
    _text(d, (WIDE_BAR[0] + 62, cy), label, font(30), PAPER, anchor="lm")

    # 線の下地
    d.rectangle([WIDE_LINE_X0, WIDE_LINE_Y - WIDE_LINE_H / 2,
                 WIDE_LINE_X1, WIDE_LINE_Y + WIDE_LINE_H / 2],
                fill=(255, 255, 255, 90))
    n = len(WIDE_CHAPTERS)
    fl = font_medium(24)
    for i, name in enumerate(WIDE_CHAPTERS):
        cx = WIDE_LINE_X0 + (WIDE_LINE_X1 - WIDE_LINE_X0) * i / (n - 1)
        _dot(d, cx, WIDE_LINE_Y, 8, (255, 255, 255, 150))
        d.ellipse([cx - 8, WIDE_LINE_Y - 8, cx + 8, WIDE_LINE_Y + 8],
                  outline=(255, 255, 255, 210), width=2)
        _text(d, (cx, WIDE_LINE_Y + 18), name, fl, (255, 255, 255, 215), anchor="ma",
              shadow=False)
    dest.parent.mkdir(parents=True, exist_ok=True)
    img.save(dest)
    mask.save(mask_path(dest))
    return dest


def build_wide(hook, footer, dest, width=1920, height=1080,
               handle="@com.-meibamen"):
    """横型の冒頭に重ねるフックカード（左上のガラス）。上部バーは chrome 側。

    カードの下端は WIDE_HOOK_MAX_BOTTOM までに収める。コムドットの映像は
    顔が画面の上寄りに来ることが多く、カードが下がると表情に被るため。
    """
    dest = Path(dest)
    img = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    mask = Image.new("L", (width, height), 0)
    if hook:
        d = ImageDraw.Draw(img)
        x0 = WIDE_BAR[0]
        y0 = WIDE_BAR[3] + 18
        max_w = 1040
        size = 46
        while True:
            pad_x, pad_top, pad_bot = 30, 14, 18
            f, lines = _fit_lines(d, hook, max_w, size, size, 2)
            gap = 8
            fs = font_medium(max(24, size - 18))
            sub_lines = wrap(d, footer, fs, max_w)[:2] if footer else []
            label_h = 34
            body_h = len(lines) * f.size + (len(lines) - 1) * gap
            sub_h = (len(sub_lines) * fs.size + (len(sub_lines) - 1) * 6 + 10) if sub_lines else 0
            y1 = y0 + pad_top + label_h + body_h + sub_h + pad_bot
            if y1 <= WIDE_HOOK_MAX_BOTTOM or size <= 30:
                break
            size -= 2
        widest = max([d.textlength(x, font=f) for x in lines]
                     + [d.textlength(x, font=fs) for x in sub_lines] + [360])
        x1 = min(x0 + widest + pad_x * 2, x0 + max_w + pad_x * 2)
        img = _glass(img, mask, [x0, y0, x1, y1], 22)
        d = ImageDraw.Draw(img)
        _tracked(d, (x0 + pad_x, y0 + pad_top), "0秒フック ／ この場面の前提",
                 font(23), GOLD, 0.12)
        y = y0 + pad_top + label_h
        for line in lines:
            _text(d, (x0 + pad_x, y), line, f, PAPER)
            y += f.size + gap
        if sub_lines:
            y += 10
            for line in sub_lines:
                _text(d, (x0 + pad_x, y), line, fs, PAPER_SOFT)
                y += fs.size + 6

    dest.parent.mkdir(parents=True, exist_ok=True)
    img.save(dest)
    mask.save(mask_path(dest))
    build_wide_chrome(chrome_path(dest), width, height)
    return dest


def build_wide_for_clip(video_id, clip, dest=None):
    dest = dest or (config.work_dir(video_id) / f"{clip['clip_id']}_wide_overlay.png")
    return build_wide(clip.get("hook"), clip.get("footer"), dest)


# ── 視聴者への呼びかけ（2026-10-15〜） ───────────────────────────────
#
# コメント・高評価・登録を促す短い一言を、決まった秒数だけ重ねる。
# ファン同士の口調で控えめに出す。**報酬を約束する文言は入れない**（YouTube の
# 偽エンゲージメント規約）。メンバーと元動画の焼き込み字幕を隠さないよう、
# 横型は上部バーの下の右側の小さなガラス札、ショートは映像の下の帯に置く。

def build_prompt_wide(text, dest, width=1920, height=1080):
    """横型の右上に置く小さな呼びかけ札。冒頭のフックカードとは時間をずらして使う。"""
    dest = Path(dest)
    img = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    mask = Image.new("L", (width, height), 0)
    d = ImageDraw.Draw(img)
    f, lines = _fit_lines(d, text, 760, 38, 28, 2)
    pad_x, pad_y = 30, 18
    tw = max(d.textlength(x, font=f) for x in lines)
    x1 = WIDE_BAR[2]
    x0 = x1 - tw - pad_x * 2 - 22
    y0 = WIDE_BAR[3] + 22
    y1 = y0 + len(lines) * f.size + (len(lines) - 1) * 8 + pad_y * 2
    img = _glass(img, mask, [x0, y0, x1, y1], 22)
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([x0 + 16, y0 + 16, x0 + 21, y1 - 16], radius=2, fill=GOLD)
    y = y0 + pad_y
    for line in lines:
        _text(d, (x0 + pad_x + 14, y), line, f, PAPER)
        y += f.size + 8
    dest.parent.mkdir(parents=True, exist_ok=True)
    img.save(dest)
    mask.save(mask_path(dest))
    return dest


def build_prompt_short(text, dest, width=1080, height=1920):
    """ショートの最後に出す一言。映像の下の帯の footer カードを覆って置く。"""
    dest = Path(dest)
    img = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    mask = Image.new("L", (width, height), 0)
    d = ImageDraw.Draw(img)
    _, bottom_zone = short_video_band(width, height)
    left, right = SHORT_SAFE_LEFT, SHORT_SAFE_RIGHT
    pad_x = 36
    f, lines = _fit_lines(d, text, right - left - pad_x * 2, 58, 40, 3)
    gap = 16
    block_h = len(lines) * f.size + (len(lines) - 1) * gap
    cy0 = bottom_zone + 28
    cy1 = min(SHORT_SAFE_BOTTOM, cy0 + max(block_h + 72, 200))
    # 下の footer が透けると読めなくなるので、濃いめのガラスで覆う
    img = _glass(img, mask, [left, cy0, right, cy1], 28, fill=GLASS_FILL_STRONG)
    d = ImageDraw.Draw(img)
    y = cy0 + ((cy1 - cy0) - block_h) / 2
    for line in lines:
        w = d.textlength(line, font=f)
        _text(d, ((left + right) / 2 - w / 2, y), line, f, PAPER)
        y += f.size + gap
    d.rounded_rectangle([(left + right) / 2 - 40, cy1 - 16, (left + right) / 2 + 40, cy1 - 11],
                        radius=2, fill=GOLD)
    dest.parent.mkdir(parents=True, exist_ok=True)
    img.save(dest)
    mask.save(mask_path(dest))
    return dest


def build_progress_dot(dest, size=30):
    """横型の進捗線の先端に置く、光るシャンパンゴールドの丸。"""
    dest = Path(dest)
    s = 4
    img = Image.new("RGBA", (size * s, size * s), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    c = size * s / 2
    d.ellipse([c - 14 * s, c - 14 * s, c + 14 * s, c + 14 * s], fill=(242, 200, 121, 70))
    d.ellipse([c - 8 * s, c - 8 * s, c + 8 * s, c + 8 * s], fill=(255, 255, 255, 255))
    d.ellipse([c - 6 * s, c - 6 * s, c + 6 * s, c + 6 * s], fill=GOLD)
    img = img.resize((size, size), Image.LANCZOS)
    dest.parent.mkdir(parents=True, exist_ok=True)
    img.save(dest)
    return dest


def overlay_layers(png):
    """render 用。overlay PNG に付属するマスクと chrome を返す。

    戻り値: (mask or None, chrome or None, chrome_mask or None)
    """
    if not png:
        return None, None, None
    png = Path(png)
    m = mask_path(png)
    c = chrome_path(png)
    cm = mask_path(c)
    return (m if m.exists() else None,
            c if c.exists() else None,
            cm if cm.exists() else None)


def wrap(draw, text, f, max_width):
    """日本語を文節の境目で折り返す（2026-12-27）。

    以前は切れ目の点数がどこでも最低1点だったため、良い切れ目が無いと
    「見方分／かれる」のように語の途中で割れていた。clipper/jp_wrap.py が
    文節（budoux / janome / 文字種ルール）の境目でだけ折る。句点と明示の
    改行では従来どおり必ず改行する。
    """
    from clipper.jp_wrap import wrap_phrases
    if not text:
        return []
    return wrap_phrases(text, lambda s: draw.textlength(s, font=f), max_width, split_sentences=True)
