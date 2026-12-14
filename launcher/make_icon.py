"""Draws the SingNova icon (microphone on a gradient tile) as icon.png and icon.ico."""

import sys
from pathlib import Path

from PIL import Image, ImageDraw


def draw(size=512):
    scale = 4
    big = size * scale
    gradient = Image.new("RGBA", (big, big))
    top, bottom = (255, 61, 127), (124, 77, 255)
    pixels = gradient.load()
    for y in range(big):
        for x in range(big):
            t = (x + y) / (2 * big)
            pixels[x, y] = tuple(int(top[i] + (bottom[i] - top[i]) * t) for i in range(3)) + (255,)
    mask = Image.new("L", (big, big), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, big - 1, big - 1), radius=big // 4.5, fill=255)
    tile = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    tile.paste(gradient, mask=mask)

    d = ImageDraw.Draw(tile)
    white = (255, 255, 255, 255)
    u = big / 100
    # microphone head, body, cradle, stand and base
    d.rounded_rectangle((38 * u, 16 * u, 62 * u, 58 * u), radius=12 * u, fill=white)
    d.arc((28 * u, 30 * u, 72 * u, 70 * u), start=0, end=180, fill=white, width=int(5 * u))
    d.rectangle((47.5 * u, 69 * u, 52.5 * u, 80 * u), fill=white)
    d.rounded_rectangle((36 * u, 78 * u, 64 * u, 84 * u), radius=3 * u, fill=white)
    # grille lines
    for row in (27, 35, 43):
        d.line((42 * u, row * u, 58 * u, row * u), fill=(255, 61, 127, 150), width=int(2 * u))
    return tile.resize((size, size), Image.LANCZOS)


def main(folder):
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    image = draw()
    image.save(folder / "icon.png")
    image.save(folder / "icon.ico", sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else Path(__file__).resolve().parent / "assets")
