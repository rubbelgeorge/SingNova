"""Generate higher-resolution textures for SingStar's gray target bar."""

import json
import math
from pathlib import Path
import re
import struct
import zlib


SAMPLES = 8
REPLACEMENTS = {
    "TargetFill": "note_fill_transparent_round",
    "Outline": "note_fill_transparent_round",
    "TargetGradient": "note_gradient_round",
}


def smoothstep(start, end, value):
    t = min(1.0, max(0.0, (value - start) / (end - start)))
    return t * t * (3 - 2 * t)


def fill_and_outline(x, y):
    # Work in the original 64 px texture's coordinates to keep its proportions.
    radius = math.hypot((x - 32.1) / 30.2, (y - 31.7) / 30.2)
    if radius >= 1:
        return 0.0, 0.0
    depth = (1 - radius) * 30.2
    interior = smoothstep(1.1, 2.7, depth)
    edge_shade = 255 - 16 * min(1.0, max(0.0, (y - 2) / 59))
    shade = edge_shade + (213 - edge_shade) * interior
    alpha = 204 - 102 * interior
    return shade, alpha


def upper_gradient(x, y):
    radius = math.hypot((x - 32) / 31.5, (y - 32) / 31.8)
    if radius >= 1:
        return 255.0, 0.0
    return 255.0, 75 * (1 - smoothstep(0, 32, y))


def png_chunk(chunk_type, data):
    body = chunk_type + data
    return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))


def write_mask(path, shape, size):
    rows = bytearray()
    sample_area = SAMPLES * SAMPLES
    for y in range(size):
        rows.append(0)
        for x in range(size):
            alpha_sum = 0.0
            intensity_sum = 0.0
            for sy in range(SAMPLES):
                for sx in range(SAMPLES):
                    # Supersample the analytic edge and average premultiplied color.
                    px = (x + (sx + 0.5) / SAMPLES) * 64 / size
                    py = (y + (sy + 0.5) / SAMPLES) * 64 / size
                    shade, alpha = shape(px, py)
                    alpha_sum += alpha
                    intensity_sum += shade * alpha
            shade = round(intensity_sum / alpha_sum) if alpha_sum else 255
            rows.extend((shade, shade, shade, round(alpha_sum / sample_area)))

    header = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + png_chunk(b"IHDR", header)
                     + png_chunk(b"IDAT", zlib.compress(rows, 9)) + png_chunk(b"IEND", b""))


def configure_layers(source, size):
    original = json.loads(source)
    modified = source
    for layer, old_name in REPLACEMENTS.items():
        new_name = f"{old_name}_{size}"
        pattern = (rf'("{layer}"\s*:\s*\{{[^{{}}]*?"Texture"\s*:\s*"){old_name}'
                   r'("[^{}]*?"BorderX"\s*:\s*32)\b')

        def update_layer(match):
            entry = match[1] + new_name + match[2]
            for key, old_value, new_value in (("SizeX", 64, size), ("SizeY", 64, size),
                                               ("BorderX", 32, size // 2)):
                entry, count = re.subn(rf'("{key}"\s*:\s*){old_value}\b',
                                       lambda field: field[1] + str(new_value), entry)
                if count != 1:
                    raise ValueError(f"Unexpected {key} for {layer}")
            return entry

        modified, count = re.subn(pattern, update_layer, modified)
        if count != 1:
            raise ValueError(f"Unexpected texture entry for {layer}")

    expected = original["NoteLineTextures"]
    for layer, old_name in REPLACEMENTS.items():
        expected[layer].update(Texture=f"{old_name}_{size}", SizeX=size, SizeY=size, BorderX=size // 2)
    if json.loads(modified) != original:
        raise ValueError("The overlay changed settings outside the three target bar layers")
    return modified


def build_note_overlay(source, overlay, size):
    export = overlay / "Data" / "ui" / "export"
    images = export / "images" / "performance"
    config = export / "json" / "performance.json"
    source_json = (source / "json" / "performance.json").read_bytes().decode("utf-8")
    modified = configure_layers(source_json, size)
    images.mkdir(parents=True, exist_ok=True)
    config.parent.mkdir(parents=True, exist_ok=True)
    write_mask(images / f"note_fill_transparent_round_{size}.png", fill_and_outline, size)
    write_mask(images / f"note_gradient_round_{size}.png", upper_gradient, size)
    config.write_bytes(modified.encode("utf-8"))

