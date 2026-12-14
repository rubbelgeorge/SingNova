"""Install the doubled song player textures of the Ultimate Party 4K build in SingStar Celebration.

The art is the same as upscale_overlay.py uses (performance_ps4_x2/2x), but Celebration keeps most
of it in archives instead of loose files:

- Data/Theme_Standard/ORBIS/effects.psarc (Textures/...) and
  Data/Theme_Standard/Performance/AnimUVMeshes.psarc (textures/...): particle, glow, line rating
  and light band textures. Their originals are byte-identical to Ultimate Party's loose GNF files.
- Data/ORBIS/pitchdisplay.psarc: the note bars as GNF instead of PNG, plus note_detail_fine.gnf for
  the finer pitch line. Celebration recolors three of them (orange golden notes, a darker target
  fill): per color channel a monotonic curve of the Ultimate Party original. The curves are read
  from the 1x originals next to the 2x art and applied to the 2x art.
- loose PNGs in Data/ui/export/images/performance: timeline pulse and lead-in graphics.

Each archive is rebuilt from the dump with the replaced entries; the overlay serves it in place of
the original. performance.json (Data/Theme_Standard/ui/json) and performance.css get the same size
changes as in upscale_overlay.py.
"""

from pathlib import Path
import struct

import numpy as np

from gnf_texture import MORTON_X, encode_gnf, tile_count
from psarc import Psarc, write_psarc
from upscale_overlay import (DEFAULT_ART, EXTRA_IMAGES, STYLE_INSERTS, configure_textures, read_text,
                             write_text)

EFFECTS = Path("Theme_Standard/ORBIS/effects.psarc")
ANIM_UV_MESHES = Path("Theme_Standard/Performance/AnimUVMeshes.psarc")
PITCH_DISPLAY = Path("ORBIS/pitchdisplay.psarc")
IMAGES = Path("ui/export/images/performance")
CONFIG = Path("Theme_Standard/ui/json/performance.json")
STYLESHEET = Path("ui/export/stylesheet/performance.css")
# 2x art folder -> archive with the GNF originals, entry names relative to that folder.
ARCHIVE_ART = {"effects": EFFECTS, "Performance/AnimUVMeshes": ANIM_UV_MESHES}
FINE_DETAIL = ("note_detail_fine", "note_detail")  # new entry, template


def decode_rgba8(texture):
    """Level 0 of an uncompressed Thin1DThin GNF texture as an RGBA array."""
    _, _, size, view, *_ = struct.unpack_from("<8I", texture, 16)
    if (struct.unpack_from("<I", texture, 20)[0] >> 20) & 63 != 10:
        raise ValueError("Expected an RGBA8 texture")
    width, height = (size & 0x3fff) + 1, ((size >> 14) & 0x3fff) + 1
    tiles_across = tile_count(width, 1, bool(view & (1 << 25)))
    x, y = np.arange(width)[None, :], np.arange(height)[:, None]
    offsets = (y // 8 * tiles_across + x // 8) * 64 + MORTON_X[x % 8] + 2 * MORTON_X[y % 8]
    stored = np.frombuffer(texture, np.uint8, offset=8 + struct.unpack_from("<I", texture, 4)[0])
    stored = stored.reshape(-1, 4)[offsets]
    swizzle = [(view >> (3 * i)) & 7 for i in range(4)]
    pixels = np.zeros_like(stored)
    pixels[..., [swizzle.index(channel) for channel in (4, 5, 6, 7)]] = stored
    return pixels


def color_curves(original, recolored):
    """Per channel a lookup table mapping original to recolored, or None when they are equal.

    Raises when the recoloring is not a monotonic function of each channel or touches alpha."""
    visible = original[..., 3] > 0
    if not np.array_equal(original[..., 3], recolored[..., 3]):
        raise ValueError("Recolored texture has a different alpha channel")
    if np.array_equal(original[visible, :3], recolored[visible, :3]):
        return None
    curves = []
    for channel in range(3):
        source, target = original[visible, channel], recolored[visible, channel]
        points = {}
        for a, b in zip(source.tolist(), target.tolist()):
            if points.setdefault(a, b) != b:
                raise ValueError("Recoloring is not a per-channel curve")
        known = sorted(points)
        values = [points[a] for a in known]
        if any(b < a for a, b in zip(values, values[1:])):
            raise ValueError("Recoloring curve is not monotonic")
        curves.append(np.interp(np.arange(256), known, values))
    return curves


def recolor(image, curves):
    pixels = np.asarray(image.convert("RGBA")).copy()
    for channel, curve in enumerate(curves):
        pixels[..., channel] = np.rint(curve[pixels[..., channel]]).astype(np.uint8)
    return pixels


def rebuild_archive(source, target, replacements, additions=()):
    """Write source to target with entries replaced (lowercase name -> bytes) and added."""
    archive = Psarc(source)
    files, pending = [], dict(replacements)
    for name, entry in archive.files.items():
        files.append((name, pending.pop(name.lower(), None) or archive.read_entry(entry)))
    if pending:
        raise ValueError(f"{source.name} has no entries {sorted(pending)}")
    names = {name.lower() for name, _ in files}
    for name, data in additions:
        if name.lower() in names:
            raise ValueError(f"{source.name} already has {name}")
        files.append((name, data))
    archive.file.close()
    target.parent.mkdir(parents=True, exist_ok=True)
    write_psarc(target, files)
    return len(replacements) + len(additions)


def archive_entries(path):
    archive = Psarc(path)
    try:
        return {name.lower(): archive.read_entry(entry) for name, entry in archive.files.items()}
    finally:
        archive.file.close()


def build_celebration_player_overlay(game_data, destination_data, art=DEFAULT_ART):
    """Write the doubled song player textures and their sizes for Celebration's game_data.

    Returns one report line per file written."""
    from PIL import Image

    report = []
    for folder, archive in ARCHIVE_ART.items():
        templates = archive_entries(game_data / archive)
        replacements = {}
        for source in sorted((art / folder).rglob("*.png")):
            name = source.relative_to(art / folder).with_suffix(".gnf").as_posix().lower()
            with Image.open(source) as image:
                replacements[name] = encode_gnf(image, templates[name])
        count = rebuild_archive(game_data / archive, destination_data / archive, replacements)
        report.append(f"{archive.as_posix()}: {count} doubled textures")

    images = art / "export/images/performance"
    templates = archive_entries(game_data / PITCH_DISPLAY)
    replacements, recolored = {}, []
    for source in sorted(images.glob("*.png")):
        name = source.stem.lower() + ".gnf"
        if name not in templates:
            target = destination_data / IMAGES / source.name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(source.read_bytes())
            report.append(f"{(IMAGES / source.name).as_posix()}")
            continue
        with Image.open(art.parent / source.name) as original:
            curves = color_curves(np.asarray(original.convert("RGBA")), decode_rgba8(templates[name]))
        with Image.open(source) as image:
            if curves:
                image = Image.fromarray(recolor(image, curves), "RGBA")
                recolored.append(source.stem)
            replacements[name] = encode_gnf(image, templates[name])
    fine, template = FINE_DETAIL
    extra = [name for name in EXTRA_IMAGES if Path(name).stem == fine]
    with Image.open(art / extra[0]) as image:
        additions = [(f"{fine}.gnf", encode_gnf(image, templates[f"{template}.gnf"]))]
    count = rebuild_archive(game_data / PITCH_DISPLAY, destination_data / PITCH_DISPLAY, replacements,
                            additions)
    report.append(f"{PITCH_DISPLAY.as_posix()}: {count} doubled note textures, recolored as in "
                  f"Celebration: {', '.join(recolored) or 'none'}")

    config, newline = read_text(game_data / CONFIG)
    write_text(destination_data / CONFIG, configure_textures(config), newline)
    report.append(CONFIG.as_posix())

    style, newline = read_text(game_data / STYLESHEET)
    for anchor, line in STYLE_INSERTS:
        if style.count(anchor) != 1:
            raise ValueError(f"Unexpected stylesheet rule {anchor.splitlines()[-1]}")
        style = style.replace(anchor, anchor + line)
    write_text(destination_data / STYLESHEET, style, newline)
    report.append(STYLESHEET.as_posix())
    return report


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("game_data", type=Path, help="the CUSA08824 dump's Data folder")
    parser.add_argument("destination_data", type=Path, help="overlay Data folder")
    parser.add_argument("--art", type=Path, default=DEFAULT_ART, help="folder with the 2x art")
    args = parser.parse_args()
    for line in build_celebration_player_overlay(args.game_data, args.destination_data, args.art):
        print(line)
