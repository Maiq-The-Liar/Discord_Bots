"""Draw actual primary/secondary RGB swatches from the registry (not screenshots)."""
from io import BytesIO
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from domain.house_colour_palette import PALETTES

_FONT = Path(__file__).resolve().parents[1] / "resources" / "house_points" / "font" / "Crimson-Bold.otf"
_BG = "#20232B"

def _font(size: int):
    # Supplied font is shipped with the bot; Pillow's bundled face is a fallback.
    try:
        return ImageFont.truetype(str(_FONT), size)
    except OSError:
        return ImageFont.load_default(size=size)

def render_palette(house: str) -> BytesIO:
    entries = PALETTES[house]
    image = Image.new("RGB", (1080, 1038), _BG)
    draw = ImageDraw.Draw(image)
    draw.text((34, 22), f"{house} colour collection", font=_font(45), fill="#F5F1E9")
    draw.text((36, 81), "SOLID  /  HOUSE AFFINITY  /  SIGNATURE GRADIENT", font=_font(24), fill="#B9BDC9")
    for i, entry in enumerate(entries):
        x = 34 + (i % 2) * 515
        y = 129 + (i // 2) * 148
        w, h = 497, 134
        draw.rounded_rectangle((x, y, x+w, y+h), radius=13, fill="#292D36", outline="#424753", width=1)
        swatch_w, swatch_h = w-30, 48
        first = entry.primary.to_bytes(3, "big")
        last = (entry.secondary if entry.secondary is not None else entry.primary).to_bytes(3, "big")
        swatch = Image.new("RGB", (swatch_w, swatch_h))
        sd = ImageDraw.Draw(swatch)
        for px in range(swatch_w):
            t = px / (swatch_w-1)
            sd.line((px, 0, px, swatch_h), fill=tuple(round(a+(b-a)*t) for a,b in zip(first,last)))
        mask = Image.new("L", swatch.size)
        ImageDraw.Draw(mask).rounded_rectangle((0,0,swatch_w-1,swatch_h-1), radius=9, fill=255)
        image.paste(swatch, (x+15,y+12), mask)
        draw.text((x+15,y+67), entry.name, font=_font(31), fill="#F4F2F0")
        codes = f"#{entry.primary:06X}"
        if entry.secondary is not None:
            codes += f"   →   #{entry.secondary:06X}"
        draw.text((x+15,y+106), codes, font=_font(20), fill="#B9BDC9")
    output = BytesIO()
    image.save(output, "PNG", optimize=True)
    output.seek(0)
    return output
