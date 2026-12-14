"""Install the doubled PS4 performance textures (assets) in the native 4K overlay.

The art in assets is rendered at twice the size of the PS4 originals:

- export/images/performance/*.png and note_detail_fine.png: note bars, vibrato, lead-in and
  timeline graphics, used as they are.
- effects/**.png and Performance/**.png: particle, glow and line-rating textures. The game reads
  them as GNF, so each one is encoded with the format, tiling and mip layout of its original from
  the dump (tools/gnf_texture.py).

The game sizes the note bar textures through ui/export/json/performance.json and two timeline
graphics through ui/export/stylesheet/performance.css, so those are rewritten from the dump with
the doubled sizes. The note bars then use the doubled PS4 art instead of the generated 256 masks
of note_overlay.py.
"""

import json
import re
from pathlib import Path

DEFAULT_ART = Path(__file__).resolve().parents[1] / "assets"

IMAGES = Path("ui/export/images/performance")
CONFIG = Path("ui/export/json/performance.json")
STYLESHEET = Path("ui/export/stylesheet/performance.css")
# 2x art folder -> folder below the game's Data folder that holds the GNF originals.
GNF_FOLDERS = {"effects": Path("ORBIS/effects"), "Performance": Path("Performance")}
EXTRA_IMAGES = ("note_detail_fine.png",)

# Runtime inputs shared by both games. Loose note previews and Xbox glyphs are separate.
REQUIRED_ART = {
    "effects/Textures/64_star_gold.png": (256, 256),
    "effects/Textures/anamoprhic_glare_strong.png": (1024, 80),
    "effects/Textures/Flare.png": (512, 512),
    "effects/Textures/glow_blue_A.png": (512, 512),
    "effects/Textures/glow_blue_B.png": (512, 512),
    "effects/Textures/glow_blue_C.png": (512, 512),
    "effects/Textures/glow_blue_D.png": (512, 512),
    "effects/Textures/glow_blue_E.png": (512, 512),
    "effects/Textures/glow_dot.png": (256, 256),
    "effects/Textures/glowDust.png": (512, 512),
    "effects/Textures/glowDust_bright.png": (512, 512),
    "effects/Textures/GlowRoundBig.png": (256, 256),
    "effects/Textures/lineranking/lineranking_cool_bg_glow.png": (1024, 512),
    "effects/Textures/lineranking/lineranking_cool_BGBright_blur.png": (1024, 512),
    "effects/Textures/lineranking/lineranking_good_bg_glow.png": (1024, 512),
    "effects/Textures/lineranking/lineranking_good_BGBright_blur.png": (1024, 512),
    "effects/Textures/lineranking/lineranking_great_bg_glow.png": (1024, 512),
    "effects/Textures/lineranking/lineranking_great_BGBright_blur.png": (1024, 512),
    "effects/Textures/lineranking/lineranking_okay_bg_glow.png": (1024, 512),
    "effects/Textures/lineranking/lineranking_okay_BGBright_blur.png": (1024, 512),
    "effects/Textures/lineranking/lineranking_perfect_bg_glow.png": (1024, 512),
    "effects/Textures/lineranking/lineranking_perfect_BGBright_blur.png": (1024, 512),
    "effects/Textures/marker_glow_bw_glow_lc.png": (512, 512),
    "effects/Textures/markerGlow.png": (512, 512),
    "effects/Textures/radial_gradient.png": (1024, 1024),
    "effects/Textures/side_glow.png": (1024, 1024),
    "effects/Textures/side_glow_2.png": (1024, 1024),
    "effects/Textures/triangle.png": (256, 256),
    "export/images/performance/lead_in-p1.png": (576, 112),
    "export/images/performance/lead_in-p2.png": (576, 112),
    "export/images/performance/note_bevel_round.png": (128, 128),
    "export/images/performance/note_detail.png": (32, 32),
    "export/images/performance/note_fill_round.png": (128, 128),
    "export/images/performance/note_fill_transparent_round.png": (128, 128),
    "export/images/performance/note_golden_filled.png": (256, 256),
    "export/images/performance/note_golden_guide.png": (128, 128),
    "export/images/performance/note_gradient_round.png": (128, 128),
    "export/images/performance/note_shadow_round.png": (160, 160),
    "export/images/performance/time-flag-pulse-p1.png": (96, 96),
    "export/images/performance/time-flag-pulse-p2.png": (96, 96),
    "export/images/performance/time-pulse-p1.png": (32, 96),
    "export/images/performance/time-pulse-p2.png": (32, 96),
    "export/images/performance/vibrato.png": (128, 128),
    "export/images/performance/vibrato2.png": (128, 128),
    "export/images/performance/vibrato3.png": (128, 128),
    "export/images/performance/vibrato_mask.png": (128, 32),
    "note_detail_fine.png": (32, 32),
    "Performance/AnimUVMeshes/textures/glint.png": (2048, 2048),
    "Performance/AnimUVMeshes/textures/streamer.png": (1024, 1024),
}


def validate_art(art=DEFAULT_ART):
    """Check exact spelling even on case-insensitive build machines."""
    from PIL import Image

    paths = {p.relative_to(art).as_posix(): p for p in art.rglob("*.png")}
    missing = sorted(REQUIRED_ART.keys() - paths.keys())
    if missing:
        raise ValueError(f"Missing HD textures in {art}: {', '.join(missing)}")
    for name, size in REQUIRED_ART.items():
        with Image.open(paths[name]) as image:
            if image.format != "PNG" or image.size != size:
                raise ValueError(f"{paths[name]} must be a {size[0]}x{size[1]} PNG")
            image.verify()


# NoteLineTextures entries with their sizes in texels, doubled for the 2x art. TargetShadow keeps
# its Extend of 8, BonusFill doubles it with its golden fill.
DOUBLED = {
    "TargetFill": ("SizeX", "SizeY", "BorderX"),
    "TargetGradient": ("SizeX", "SizeY", "BorderX"),
    "TargetBonus": ("SizeX", "SizeY", "BorderX"),
    "TargetShadow": ("SizeX", "SizeY", "BorderX"),
    "Outline": ("SizeX", "SizeY", "BorderX"),
    "SungFill": ("SizeX", "SizeY", "BorderX"),
    "SungGradient": ("SizeX", "SizeY", "BorderX"),
    "GuideFill": ("SizeX", "SizeY", "BorderX"),
    "BonusFill": ("SizeX", "SizeY", "BorderX", "Extend"),
    "Bevel": ("SizeX", "SizeY", "BorderX"),
    "VibratoMask": ("BorderX",),
    "Vibrato": ("BorderX",),
    "Vibrato2": ("BorderX",),
    "Vibrato3": ("BorderX",),
}
# The finer pitch line of the detail layer.
RENAMED = {"Detail": ("note_detail", "note_detail_fine")}

# The doubled timeline pulse and lead-in graphics keep their on-screen size.
STYLE_INSERTS = (
    ("#time-pulse-p1,\n#time-pulse-p2 {\n", "  background-size: 16px 48px;\n"),
    (".lead-in-visual {\n", "  background-size: 288px 56px;\n"),
)


def read_text(path):
    raw = path.read_bytes()
    newline = "\r\n" if b"\r\n" in raw else "\n"
    return raw.decode("utf-8").replace("\r\n", "\n"), newline


def write_text(path, text, newline):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.replace("\n", newline).encode("utf-8"))


def object_span(text, key, start=0, end=None):
    """Span of the JSON object value of key between start and end, nested objects included."""
    end = len(text) if end is None else end
    matches = list(re.compile(rf'"{key}"\s*:\s*\{{').finditer(text, start, end))
    if len(matches) != 1:
        raise ValueError(f"Unexpected entry {key} in performance.json")
    depth = 0
    for index in range(matches[0].end() - 1, end):
        depth += {"{": 1, "}": -1}.get(text[index], 0)
        if depth == 0:
            return matches[0].start(), index + 1
    raise ValueError(f"Unterminated entry {key} in performance.json")


def entry_span(text, layer):
    section_start, section_end = object_span(text, "NoteLineTextures")
    return object_span(text, layer, section_start + 1, section_end)


def configure_textures(source):
    """Return performance.json with the note bar sizes doubled, keeping the file's layout."""
    original = json.loads(source)
    text = source
    expected = json.loads(source)
    layers = expected["NoteLineTextures"]
    for layer, keys in DOUBLED.items():
        start, end = entry_span(text, layer)
        entry = text[start:end]
        for key in keys:
            value = original["NoteLineTextures"][layer][key]
            entry, count = re.subn(rf'("{key}"\s*:\s*){value}\b', lambda m: m[1] + str(2 * value), entry)
            if count != 1:
                raise ValueError(f"Unexpected {key} for {layer}")
            layers[layer][key] = 2 * value
        text = text[:start] + entry + text[end:]
    for layer, (old, new) in RENAMED.items():
        start, end = entry_span(text, layer)
        entry, count = re.subn(rf'("Texture"\s*:\s*"){old}"', lambda m: m[1] + new + '"', text[start:end])
        if count != 1:
            raise ValueError(f"Unexpected texture for {layer}")
        text = text[:start] + entry + text[end:]
        layers[layer]["Texture"] = new
    if json.loads(text) != expected:
        raise ValueError("The upscale overlay changed settings outside the note bar textures")
    return text


def build_upscale_overlay(game_data, destination_data, art=DEFAULT_ART):
    """Write the doubled textures and their sizes from art and game_data to destination_data.

    Returns the overlay paths (relative to destination_data) of the files it wrote.
    """
    from gnf_texture import encode_gnf
    from PIL import Image

    validate_art(art)
    written = []
    images = art / "export/images/performance"
    sources = sorted(images.glob("*.png")) + [art / name for name in EXTRA_IMAGES]
    for source in sources:
        target = destination_data / IMAGES / source.name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(source.read_bytes())
        written.append(IMAGES / source.name)

    for folder, game_folder in GNF_FOLDERS.items():
        for source in sorted((art / folder).rglob("*.png")):
            relative = game_folder / source.relative_to(art / folder).with_suffix(".gnf")
            template = (game_data / relative).read_bytes()
            with Image.open(source) as image:
                texture = encode_gnf(image, template)
            target = destination_data / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(texture)
            written.append(relative)

    config, newline = read_text(game_data / CONFIG)
    write_text(destination_data / CONFIG, configure_textures(config), newline)
    written.append(CONFIG)

    style, newline = read_text(game_data / STYLESHEET)
    for anchor, line in STYLE_INSERTS:
        if style.count(anchor) != 1:
            raise ValueError(f"Unexpected stylesheet rule {anchor.splitlines()[-1]}")
        style = style.replace(anchor, anchor + line)
    write_text(destination_data / STYLESHEET, style, newline)
    written.append(STYLESHEET)
    return written


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("game_data", type=Path, help="the dump's Data folder")
    parser.add_argument("destination_data", type=Path, help="overlay Data folder")
    parser.add_argument("--art", type=Path, default=DEFAULT_ART, help="folder with the 2x art")
    args = parser.parse_args()
    for path in build_upscale_overlay(args.game_data, args.destination_data, args.art):
        print(path.as_posix())
