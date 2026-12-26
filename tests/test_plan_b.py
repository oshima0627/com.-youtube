# -*- coding: utf-8 -*-
"""案B（シネマティック・グラスモーフィズム型）の配置と、描画パイプラインの確認。"""
import subprocess
from pathlib import Path

from PIL import Image

from clipper import overlay, render

LONG_HOOK = "限界酒ゆうた編の終盤、YouTubeを始めた頃の葛藤と今の本音を3人で語り合う"
LONG_FOOTER = "限界酒ゆうた編より。深夜1時から17杯で完走するまでの連続1区間"


def _mask_box(png):
    with Image.open(overlay.mask_path(png)) as m:
        return m.getbbox()


class TestShortSafeZone:
    def test_cards_stay_inside_the_safe_zone(self, tmp_path):
        for hook, footer in [("5人横並びで\n限界まで飲む企画？", "限界酒ゆうた編・2軒目。"),
                             ("見出し" * 6, "補足" * 30),
                             ("あ" * 60, "い" * 120)]:
            p = overlay.build(hook, footer, tmp_path / "o.png")
            x0, y0, x1, y1 = _mask_box(p)
            assert x0 >= overlay.SHORT_SAFE_LEFT
            assert x1 <= overlay.SHORT_SAFE_RIGHT + 1
            assert y0 >= overlay.SHORT_SAFE_TOP
            assert y1 <= overlay.SHORT_SAFE_BOTTOM + 1

    def test_end_prompt_stays_inside_the_safe_zone(self, tmp_path):
        p = overlay.build_prompt_short("この中で一番好きなメンバーは？\nコメントで教えて",
                                       tmp_path / "p.png")
        x0, y0, x1, y1 = _mask_box(p)
        _, bottom_zone = overlay.short_video_band()
        assert x0 >= overlay.SHORT_SAFE_LEFT and x1 <= overlay.SHORT_SAFE_RIGHT + 1
        assert y0 >= bottom_zone                      # 映像と焼き込み字幕に被らない
        assert y1 <= overlay.SHORT_SAFE_BOTTOM + 1

    def test_right_button_column_and_top_header_stay_clear(self, tmp_path):
        p = overlay.build("見出し", "補足", tmp_path / "o.png")
        # 右ボタン列と上の見出し部分にはカードを置かない（マスクで確かめる。影は含めない）
        with Image.open(overlay.mask_path(p)) as m:
            assert m.crop((overlay.SHORT_SAFE_RIGHT + 1, 0, 1080, 1920)).getbbox() is None
            assert m.crop((0, 0, 1080, overlay.SHORT_SAFE_TOP)).getbbox() is None

    def test_writes_a_frost_mask_next_to_the_overlay(self, tmp_path):
        p = overlay.build("見出し", "補足", tmp_path / "o.png")
        mask, chrome, _ = overlay.overlay_layers(p)
        assert mask is not None and mask.name == "o.mask.png"
        assert chrome is None


class TestWidePlanB:
    def test_hook_card_stays_above_faces_and_away_from_burned_subtitles(self, tmp_path):
        p = overlay.build_wide(LONG_HOOK, LONG_FOOTER, tmp_path / "w.png")
        x0, y0, x1, y1 = _mask_box(p)
        assert y0 >= overlay.WIDE_BAR[3]
        assert y1 <= overlay.WIDE_HOOK_MAX_BOTTOM + 60   # 極端に長い文でも顔の中心までは下りない
        with Image.open(p) as im:
            assert im.crop((0, 540, 1920, 1080)).getbbox() is None

    def test_chrome_bar_is_written_for_the_whole_video(self, tmp_path):
        p = overlay.build_wide("見出し", "補足", tmp_path / "w.png")
        _, chrome, chrome_mask = overlay.overlay_layers(p)
        assert chrome is not None and chrome_mask is not None
        with Image.open(chrome) as im:
            assert im.size == (1920, 1080)
            assert im.crop((0, overlay.WIDE_BAR[3] + 60, 1920, 1080)).getbbox() is None

    def test_prompt_sits_below_the_top_bar_on_the_right(self, tmp_path):
        p = overlay.build_prompt_wide("推しの名場面はコメントで教えて！", tmp_path / "p.png")
        x0, y0, x1, y1 = _mask_box(p)
        assert y0 >= overlay.WIDE_BAR[3]
        assert x1 <= overlay.WIDE_BAR[2] + 1
        assert y1 < 540


def _clip(path, seconds=3):
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi",
                    "-i", f"testsrc2=size=1280x720:rate=15:duration={seconds}",
                    "-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo",
                    "-shortest", "-c:v", "libx264", "-c:a", "aac", str(path)], check=True)
    return path


def _frame(video, t, dest):
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-ss", str(t), "-i", str(video),
                    "-frames:v", "1", str(dest)], check=True)
    return Image.open(dest).convert("RGB")


def _gold_pixels(im, box):
    n = 0
    for r, g, b in im.crop(box).getdata():
        if r > 200 and 150 < g < 225 and b < 170 and r - b > 60:
            n += 1
    return n


class TestPipelineUsesPlanB:
    def test_short_renders_glass_cards_and_progress(self, tmp_path):
        src = _clip(tmp_path / "src.mp4")
        ov = overlay.build("見出し", "補足", tmp_path / "s.png")
        dest = render.render_short(src, tmp_path / "out.mp4", overlay=ov)
        im = _frame(dest, 2.5, tmp_path / "f.png")
        assert im.size == (1080, 1920)
        bar = (overlay.SHORT_SAFE_LEFT, overlay.SHORT_PROGRESS_Y - 2,
               overlay.SHORT_SAFE_RIGHT, overlay.SHORT_PROGRESS_Y + overlay.SHORT_PROGRESS_H + 2)
        assert _gold_pixels(im, bar) > 50

    def test_wide_keeps_top_bar_after_the_hook_card_disappears(self, tmp_path):
        src = _clip(tmp_path / "src.mp4", seconds=4)
        ov = overlay.build_wide("見出し", "補足", tmp_path / "w.png")
        dest = render.render_wide(src, tmp_path / "out.mp4", overlay=ov, banner_seconds=1)
        early = _frame(dest, 0.3, tmp_path / "a.png")
        late = _frame(dest, 3.0, tmp_path / "b.png")
        assert early.size == (1920, 1080)
        # 上部バーの金の点は後半にも残る
        bar = (overlay.WIDE_BAR[0], overlay.WIDE_BAR[1], overlay.WIDE_BAR[2], overlay.WIDE_BAR[3])
        assert _gold_pixels(late, bar) > 20
        # フックカードの位置は後半には映像に戻る（カードの暗いガラスが消える）
        card = (60, 200, 300, 230)
        assert sum(early.crop(card).convert("L").getdata()) < sum(late.crop(card).convert("L").getdata())
