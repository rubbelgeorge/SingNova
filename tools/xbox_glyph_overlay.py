"""Replace the PlayStation button glyphs of the UI with Xbox Series glyphs at twice the resolution.

The glyphs come from Kenney's Input Prompts 1.5 (CC0, assets/xbox-glyphs). The mapping follows the
host's controller bindings (shadPS4 default input config): cross = A, circle = B, square = X,
triangle = Y, L1/R1 = LB/RB, L2/R2 = LT/RT, L3/R3 = LS/RS, options = Menu, touchpad click = View.
The touchpad swipe prompts become the matching d-pad directions.

SingStar colours each glyph as one flat colour with antialiased alpha (white, two greys, black, red),
one PNG per colour. Shoulder and stick glyphs also have a second colour in their letters. Every
replacement takes the colours of the original it replaces and its place: the Kenney outline is
scaled to fit the original glyph's box, centred, and rasterized with exact area coverage. Images
that combine a glyph with an icon (square-cart.png and the like) keep the icon, scaled up from the
original. The PNGs are twice the size of the originals for the 4K render target. Where a style
sheet sets one of them as background without a background-size, the rule gets the original size
so it keeps its size on screen.
"""

import re
from pathlib import Path

import numpy as np
from PIL import Image

from font_overlay import flatten, rasterize

SCALE = 2
DEFAULT_GLYPHS = Path(__file__).resolve().parents[1] / "assets" / "xbox-glyphs"
IMAGES = Path("ui/export/images")
STYLESHEETS = Path("ui/export/stylesheet")

A, B, X, Y = (f"xbox_button_{name}_outline" for name in "abxy")
DPAD_UD, DPAD_LR = "xbox_dpad_vertical_outline", "xbox_dpad_horizontal_outline"

# Image below ui/export/images -> Kenney glyph.
GLYPHS = {
    "buttons/x.png": A,
    "buttons/x-grey.png": A,
    "buttons/x-accept-black.png": A,
    "buttons/x-take-photo-grey.png": A,
    "buttons/cross-play-green.png": A,
    "buttons/icon-x-retake-black.png": A,
    "icons/x-button.png": A,
    "icons/black_accept.png": A,
    "icons/take_photo.png": A,
    "buttons/circle.png": B,
    "buttons/circle-grey.png": B,
    "buttons/circle-rate.png": B,
    "buttons/circle-full-screen.png": B,
    "buttons/circle-full-screen-new.png": B,
    "buttons/circle-min-screen-new.png": B,
    "performance/circle-full-screen.png": B,
    "buttons/square.png": X,
    "buttons/square-grey.png": X,
    "buttons/square-black.png": X,
    "buttons/square-cart.png": X,
    "buttons/square-heart-grey.png": X,
    "buttons/square-pause.png": X,
    "buttons/square-reply.png": X,
    "buttons/square-save.png": X,
    "buttons/square-upload.png": X,
    "buttons/square-upload-white.png": X,
    "buttons/square-view-conversation.png": X,
    "icons/square-buy-grey.png": X,
    "icons/square-pause.png": X,
    "icons/square-play-grey.png": X,
    "icons/square-rate-grey.png": X,
    "icons/square-rate-red.png": X,
    "icons/square-rate-white.png": X,
    "icons/square-reply-grey.png": X,
    "icons/square-view-conversation-white.png": X,
    "buttons/triangle.png": Y,
    "buttons/triangle-grey.png": Y,
    "buttons/triangle-bin-white.png": Y,
    "buttons/triangle-cancel-white.png": Y,
    "buttons/triangle-options-grey.png": Y,
    "buttons/triangle-options-white.png": Y,
    "buttons/triangle-reset-retake-black.png": Y,
    "buttons/triangle-reset-retake-grey.png": Y,
    "buttons/icon-triangle-bin.png": Y,
    "icons/triangle.png": Y,
    "icons/triangle-button.png": Y,
    "icons/triangle-cancel-white.png": Y,
    "icons/triangle-options-grey.png": Y,
    "icons/triangle-options-white.png": Y,
    "icons/black_delete.png": Y,
    "icons/black_retry.png": Y,
    "calibration/triangle-reset-white.png": Y,
    "buttons/l1-white.png": "xbox_lb",
    "buttons/l1-grey.png": "xbox_lb",
    "buttons/l1-grey-white.png": "xbox_lb",
    "icons/L1.png": "xbox_lb",
    "buttons/l2-white.png": "xbox_lt",
    "buttons/l2-grey.png": "xbox_lt",
    "buttons/l2-grey-white.png": "xbox_lt",
    "icons/L2.png": "xbox_lt",
    "buttons/r1-white.png": "xbox_rb",
    "buttons/r1-grey.png": "xbox_rb",
    "buttons/r1-grey-white.png": "xbox_rb",
    "icons/R1.png": "xbox_rb",
    "buttons/r2-white.png": "xbox_rt",
    "buttons/r2-grey.png": "xbox_rt",
    "buttons/r2-grey-white.png": "xbox_rt",
    "icons/R2.png": "xbox_rt",
    "buttons/l3-white.png": "xbox_ls",
    "buttons/r3-white.png": "xbox_rs",
    "buttons/r3-white-transparent.png": "xbox_rs",
    "buttons/options-ps4.png": "xbox_button_menu",
    "buttons/share-ps4.png": "xbox_button_share",
    "buttons/sb-press-ps4.png": "xbox_button_view",
    "buttons/sb-press-large-ps4.png": "xbox_button_view",
    "buttons/d-pad-up-down.png": DPAD_UD,
    "buttons/d-pad-left-right.png": DPAD_LR,
    "buttons/tp-one-finger-updown.png": DPAD_UD,
    "buttons/tp-one-finger-leftright.png": DPAD_LR,
    "buttons/tp-two-finger-leftright.png": DPAD_LR,
}

# Originals whose glyph comes with a label or a touchpad drawing: the replacement fills a centred
# square of this size in original pixels. 30 is the circle of the face button glyphs.
CENTERED = {
    "buttons/options-ps4.png": 30,
    "buttons/share-ps4.png": 30,
    "buttons/sb-press-ps4.png": 30,
    "buttons/sb-press-large-ps4.png": 44,
    "buttons/tp-one-finger-updown.png": 44,
    "buttons/tp-one-finger-leftright.png": 44,
    "buttons/tp-two-finger-leftright.png": 44,
}

# Glyphs drawn as a filled shape with cut-out letters. Where the original fills its letters with a
# second colour (l1-white.png: dark letters), the replacement does the same.
FILLED = {"xbox_lb", "xbox_lt", "xbox_rb", "xbox_rt", "xbox_ls", "xbox_rs"}

ALPHA_SEEN = 40  # alpha at which an original pixel counts as part of a glyph or icon
ALPHA_SOLID = 230  # alpha of the pixels that carry the original colours


# ------------------------------------------------------------------------------- SVG outlines

def read_svg(path):
    """Subpaths of the single-path Kenney SVGs (M, L and Q commands) as line and curve segments."""
    text = Path(path).read_text(encoding="utf-8")
    if 'transform="' in text:
        raise ValueError(f"Unsupported transform in {path}")
    data = " ".join(re.findall(r'<path[^>]*\sd="([^"]*)"', text))
    tokens = re.findall(r"[MLQZmlqz]|-?\d*\.?\d+(?:e-?\d+)?", data)
    contours, contour, at, command, index = [], [], None, None, 0
    while index < len(tokens):
        if tokens[index].isalpha():
            command = tokens[index]
            index += 1
            if command in "Zz":
                if contour:
                    contours.append(contour)
                contour = []
                continue
        if command not in "MLQ":
            raise ValueError(f"Unsupported path command {command} in {path}")
        count = 4 if command == "Q" else 2
        values = [float(v) for v in tokens[index:index + count]]
        index += count
        points = [(values[i], values[i + 1]) for i in range(0, count, 2)]
        if command == "M":
            if contour:
                contours.append(contour)
            contour, at = [], points[0]
            command = "L"  # further pairs after M are implicit lines
        elif command == "L":
            contour.append((at, points[0]))
            at = points[0]
        else:
            contour.append((at, points[0], points[1]))
            at = points[1]
    if contour:
        contours.append(contour)
    return contours


def bounds(contours):
    points = np.array([p for line in flatten(contours, (1.0, 0.0, 0.0)) for p in (line[:2], line[2:])])
    # flatten mirrors y for font outlines; the y bounds come back negated.
    return points[:, 0].min(), -points[:, 1].max(), points[:, 0].max(), -points[:, 1].min()


def outer_contours(contours):
    """Subpaths that no other subpath encloses: the silhouette with the letters filled in."""
    boxes = [bounds([c]) for c in contours]

    def inside(a, b):
        return a != b and b[0] <= a[0] and b[1] <= a[1] and a[2] <= b[2] and a[3] <= b[3]

    return [c for c, box in zip(contours, boxes) if not any(inside(box, other) for other in boxes)]


def cover(contours, box_bounds, target, size):
    """Coverage of the contours scaled to fit the target box (x, y, w, h) and centred in it."""
    x0, y0, x1, y1 = box_bounds
    tx, ty, tw, th = target
    scale = min(tw / (x1 - x0), th / (y1 - y0))
    left = round(tx + (tw - (x1 - x0) * scale) / 2) - x0 * scale
    top = round(ty + (th - (y1 - y0) * scale) / 2) - y0 * scale
    mirrored = [[tuple((x, -y) for x, y in segment) for segment in contour] for contour in contours]
    return rasterize(flatten(mirrored, (scale, left, top)), *size)


# --------------------------------------------------------------------------------- images

def colour_runs(alpha):
    """Runs [start, end) of columns that hold glyph or icon pixels."""
    used = list((alpha > ALPHA_SEEN).any(axis=0)) + [False]
    runs, start = [], None
    for x, value in enumerate(used):
        if value and start is None:
            start = x
        elif not value and start is not None:
            runs.append((start, x))
            start = None
    return runs


def glyph_colours(pixels):
    """Main colour and, if present, the second colour of the solid pixels of a glyph."""
    solid = pixels[pixels[..., 3] >= ALPHA_SOLID][:, :3].astype(int)
    colours, counts = np.unique(solid, axis=0, return_counts=True)
    order = np.argsort(-counts)
    main = colours[order[0]]
    for index in order[1:]:
        if np.abs(colours[index] - main).max() > 60 and counts[index] > 0.04 * len(solid):
            return main, colours[index]
    return main, None


def upscale_rgba(image):
    premultiplied = image.convert("RGBa").resize((image.width * SCALE, image.height * SCALE), Image.LANCZOS)
    return np.array(premultiplied.convert("RGBA"))


def build_glyph(original, name, svg):
    pixels = np.array(original.convert("RGBA"))
    height, width = pixels.shape[:2]
    alpha = pixels[..., 3]
    runs = colour_runs(alpha)
    if name in CENTERED:
        side = CENTERED[name]
        glyph_box = ((width - side) / 2, (height - side) / 2, side, side)
        split = width
    elif width >= 64 and len(runs) > 1:
        # A glyph on the left, an icon on the right.
        split = (runs[0][1] + runs[1][0] + 1) // 2
        rows = np.nonzero((alpha[:, :runs[0][1]] > ALPHA_SEEN).any(axis=1))[0]
        glyph_box = (runs[0][0], rows[0], runs[0][1] - runs[0][0], rows[-1] + 1 - rows[0])
    else:
        split = width
        rows = np.nonzero((alpha > ALPHA_SEEN).any(axis=1))[0]
        glyph_box = (runs[0][0], rows[0], runs[-1][1] - runs[0][0], rows[-1] + 1 - rows[0])
    main, second = glyph_colours(pixels[:, :split])

    # The icon part, scaled up, without the original glyph.
    icon = pixels.copy()
    icon[:, :split] = 0
    result = upscale_rgba(Image.fromarray(icon))
    result[:, :split * SCALE] = 0

    contours = read_svg(svg)
    box_bounds = bounds(contours)
    target = tuple(v * SCALE for v in glyph_box)
    size = (width * SCALE, height * SCALE)
    shape = cover(contours, box_bounds, target, size)
    letters = np.zeros_like(shape)
    if second is not None and svg.stem in FILLED:
        silhouette = cover(outer_contours(contours), box_bounds, target, size)
        letters = np.clip(silhouette - shape, 0.0, 1.0)
    coverage = np.clip(shape + letters, 0.0, 1.0)
    rgb = np.where(
        coverage[..., None] > 0,
        (shape[..., None] * main + letters[..., None] * (second if second is not None else main))
        / np.maximum(coverage[..., None], 1e-6),
        0,
    )
    glyph = np.dstack([np.round(rgb), np.round(coverage * 255)]).astype(np.uint8)
    glyph[:, split * SCALE:] = 0
    return Image.fromarray(np.where(glyph[..., 3:] > 0, glyph, result))


# ------------------------------------------------------------------------------ stylesheets

def read_text(path):
    raw = path.read_bytes()
    newline = "\r\n" if b"\r\n" in raw else "\n"
    return raw.decode("utf-8").replace("\r\n", "\n"), newline


def size_backgrounds(text, sizes):
    """Give every rule that sets a replaced glyph as background without a size the original size.

    The .button rule of buttons.css stretches its backgrounds with background-size: 100% 100%, so
    the *-button rules there need nothing.
    """
    url = re.compile(r"background-image:\s*url\(\s*['\"]?\.\./images/([^'\")]+)['\"]?\s*\);?[^\n]*\n")
    output, position = [], 0
    for match in url.finditer(text):
        name = match.group(1)
        if name not in sizes:
            continue
        start = text.rfind("{", 0, match.start())
        end = text.find("}", match.end())
        selector = re.sub(r"/\*.*?\*/", "", text[text.rfind("}", 0, start) + 1:start], flags=re.S)
        button_rule = all(re.search(r"\.[\w-]+-button(-ps[34])?$", part.strip()) for part in selector.split(","))
        if "background-size" in text[start:end] or button_rule:
            continue
        width, height = sizes[name]
        indent = re.match(r"[ \t]*", text[text.rfind("\n", 0, match.start()) + 1:]).group(0)
        output.append(text[position:match.end()])
        output.append(f"{indent}background-size: {width}px {height}px;\n")
        position = match.end()
    output.append(text[position:])
    return "".join(output)


# ---------------------------------------------------------------------------------- overlay

def build_xbox_glyph_overlay(data, overlay_data, glyphs=DEFAULT_GLYPHS):
    """Write the Xbox glyphs and the adjusted style sheets below overlay_data; return the paths.

    Style sheets already in the overlay (performance.css from upscale_overlay.py) are adjusted in
    place, the others are taken from the dump.
    """
    written, sizes = [], {}
    for name, svg in GLYPHS.items():
        source = data / IMAGES / name
        if not source.is_file():
            raise FileNotFoundError(source)
        with Image.open(source) as original:
            sizes[name] = original.size
            image = build_glyph(original, name, glyphs / f"{svg}.svg")
        target = overlay_data / IMAGES / name
        target.parent.mkdir(parents=True, exist_ok=True)
        image.save(target, optimize=True)
        written.append(target)

    for stylesheet in sorted((data / STYLESHEETS).glob("*.css")):
        target = overlay_data / STYLESHEETS / stylesheet.name
        text, newline = read_text(target if target.is_file() else stylesheet)
        adjusted = size_backgrounds(text, sizes)
        if adjusted != text:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(adjusted.replace("\n", newline).encode("utf-8"))
            written.append(target)
    return written


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("data", type=Path, help="Data folder of the CUSA00501 dump")
    parser.add_argument("overlay", type=Path, help="Data folder of the overlay to write")
    parser.add_argument("--glyphs", type=Path, default=DEFAULT_GLYPHS)
    arguments = parser.parse_args()
    for path in build_xbox_glyph_overlay(arguments.data, arguments.overlay, arguments.glyphs):
        print(path)
