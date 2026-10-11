"""生成 image/avradar.ico（雷达标记多尺寸图标，供 CLI 窗口与 exe 使用）。

用法:
    uv run python tools/make_icon.py

设计同 image/avradar.svg：同心环 + 扫描扇区 + 目标点，GitHub 绿 #3FB950。
PIL 无抗锯齿，采用 4x 超采样绘制后 LANCZOS 缩小。
"""
from pathlib import Path

from PIL import Image, ImageDraw

GREEN = (63, 185, 80, 255)
GREEN_FAINT = (63, 185, 80, 77)    # 30% 透明度扇区

S = 4                                # 超采样倍数
BASE = 256                           # 基准尺寸
CX = CY = 128


def draw_mark(size: int) -> Image.Image:
    """在 size×size 画布上绘制雷达标记（坐标按 BASE 设计再整体缩放）"""
    k = size / BASE * S              # 实际绘制缩放（含超采样）
    img = Image.new('RGBA', (size * S, size * S), (0, 0, 0, 0))

    # 扇区（单独图层，半透明）
    sector = Image.new('RGBA', img.size, (0, 0, 0, 0))
    d2 = ImageDraw.Draw(sector)
    r_out = 100 * k
    d2.pieslice([(CX * k - r_out, CY * k - r_out), (CX * k + r_out, CY * k + r_out)],
                start=-60, end=0, fill=GREEN_FAINT)
    img = Image.alpha_composite(img, sector)

    d = ImageDraw.Draw(img)
    # 同心环（外/中/内）与扫描指针
    for r, w, opa in ((100, 6, 255), (63, 4, 140), (26, 3, 100)):
        c = GREEN[:3] + (opa,)
        rr = r * k
        d.ellipse([(CX * k - rr, CY * k - rr), (CX * k + rr, CY * k + rr)],
                  outline=c, width=max(1, round(w * k)))
    x2 = (CX + 100) * k
    d.line([(CX * k, CY * k), (x2, CY * k)], fill=GREEN, width=max(1, round(6 * k)))
    # 中心点与目标光点
    for ox, oy, r, opa in ((0, 0, 9, 255), (26, -30, 8, 255), (42, -14, 6, 166)):
        c = GREEN[:3] + (opa,)
        rr = r * k
        x, y = (CX + ox) * k, (CY + oy) * k
        d.ellipse([(x - rr, y - rr), (x + rr, y + rr)], fill=c)

    return img.resize((size, size), Image.LANCZOS)


def main():
    out = Path(__file__).resolve().parent.parent / 'image' / 'avradar.ico'
    base = draw_mark(BASE)
    sizes = [(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]
    base.save(out, sizes=sizes)
    print(f'[OK] {out} ({out.stat().st_size} bytes, sizes={[s[0] for s in sizes]})')


if __name__ == '__main__':
    main()
