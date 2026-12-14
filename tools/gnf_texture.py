"""Encode a PNG using the format and tiling of a PS4 effect texture."""

import argparse
from io import BytesIO
from pathlib import Path
import struct

import numpy as np
from PIL import Image


# AMD Thin1DThin uses row-major 8x8 tiles of texels or BC blocks. Inside each
# tile, the low three coordinate bits are interleaved as x0,y0,x1,y1,x2,y2.
FORMATS = {10: (None, 1, 4), 35: ("DXT1", 4, 8), 36: ("DXT3", 4, 16), 37: ("DXT5", 4, 16)}


def ceil_div(value, divisor):
    return (value + divisor - 1) // divisor


def tile_count(pixels, unit, pow2_padding):
    blocks = ceil_div(pixels, unit)
    if pow2_padding:
        blocks = 1 << (blocks - 1).bit_length()
    return ceil_div(blocks, 8)


MORTON_X = np.array([sum(((x >> i) & 1) << (2 * i) for i in range(3)) for x in range(8)])


def tile_level(blocks, width, height, unit, stride, pow2_padding):
    columns, rows = ceil_div(width, unit), ceil_div(height, unit)
    tiles_across = tile_count(width, unit, pow2_padding)
    tiles_down = tile_count(height, unit, pow2_padding)
    x, y = np.arange(columns)[None, :], np.arange(rows)[:, None]
    tiles = y // 8 * tiles_across + x // 8
    offsets = tiles * 64 + MORTON_X[x % 8] + 2 * MORTON_X[y % 8]
    tiled = np.zeros((tiles_across * tiles_down * 64, stride), dtype=np.uint8)
    tiled[offsets] = blocks.reshape(rows, columns, stride)
    return tiled.tobytes()


def encode_level(image, format_name, swizzle):
    pixels = np.asarray(image)
    if format_name is None:
        order = [swizzle.index(channel) for channel in (4, 5, 6, 7)]
        return pixels[..., order]

    height, width = pixels.shape[:2]
    padded = np.pad(pixels, ((0, -height % 4), (0, -width % 4), (0, 0)), mode="edge")
    dds = BytesIO()
    Image.fromarray(padded).save(dds, format="DDS", pixel_format=format_name)
    blocks = np.frombuffer(dds.getbuffer()[128:], dtype=np.uint8).copy()
    if format_name == "DXT3":
        # Write BC2's explicit 4-bit alpha, including for partly transparent edges.
        rows, columns = padded.shape[0] // 4, padded.shape[1] // 4
        alpha = (padded[..., 3].astype(np.uint16) + 8) // 17
        alpha = alpha.reshape(rows, 4, columns, 4).transpose(0, 2, 1, 3).reshape(-1, 16)
        blocks.reshape(-1, 16)[:, :8] = alpha[:, ::2] | (alpha[:, 1::2] << 4)
    return blocks


def encode_gnf(image, template):
    """Use a single-surface GNF v2 template from a 2D PS4 effect texture."""
    signature, content_size, version, count, alignment, stream_size = struct.unpack_from("<4sIBBHI", template)
    if (signature, version, count, alignment, stream_size) != (b"GNF ", 2, 1, 8, len(template)):
        raise ValueError("Expected a single-surface GNF v2 texture with 256-byte alignment")

    data_offset = 8 + content_size
    _, fmt, size, view, pitch, _, _, data_size = struct.unpack_from("<8I", template, 16)
    format_id, number_format = (fmt >> 20) & 63, (fmt >> 26) & 15
    tile_mode, texture_type = (view >> 20) & 31, view >> 28
    base_level, pow2_padding = (view >> 12) & 15, bool(view & (1 << 25))
    if (tile_mode, texture_type, base_level) != (13, 9, 0):
        raise ValueError("Expected a Thin1DThin 2D texture with base level zero")
    if format_id not in FORMATS or number_format not in (0, 9):
        raise ValueError("Expected RGBA8, BC1, BC2 or BC3 with UNORM or sRGB channels")
    format_name, unit, stride = FORMATS[format_id]

    swizzle = [(view >> (3 * i)) & 7 for i in range(4)]
    if sorted(swizzle) != [4, 5, 6, 7] or (format_name and swizzle != [4, 5, 6, 7]):
        raise ValueError("Unsupported component swizzle for this format")

    original_width, original_height = (size & 0x3fff) + 1, ((size >> 14) & 0x3fff) + 1
    original_levels = ((view >> 16) & 15) + 1
    original_size = sum(
        tile_count(max(1, original_width >> i), unit, pow2_padding)
        * tile_count(max(1, original_height >> i), unit, pow2_padding) * 64 * stride
        for i in range(original_levels)
    )
    original_pitch = ((pitch >> 13) & 0x3fff) + 1
    if (original_pitch, data_size, len(template)) != (original_width, original_size, data_offset + original_size):
        raise ValueError("Template has an unexpected pitch or mip layout")

    image = image.convert("RGBA")
    width, height = image.size
    if max(width, height) > 16384:
        raise ValueError("Image dimensions exceed the GNF descriptor")
    levels = 1 if original_levels == 1 else max(width, height).bit_length()
    payload = bytearray()
    for level in range(levels):
        level_width, level_height = max(1, width >> level), max(1, height >> level)
        mip = image if level == 0 else image.resize((level_width, level_height), Image.Resampling.BOX)
        blocks = encode_level(mip, format_name, swizzle)
        payload += tile_level(blocks, level_width, level_height, unit, stride, pow2_padding)

    header = bytearray(template[:data_offset])
    struct.pack_into("<I", header, 12, data_offset + len(payload))
    struct.pack_into("<I", header, 24, (size & 0xf0000000) | (width - 1) | ((height - 1) << 14))
    struct.pack_into("<I", header, 28, (view & ~(15 << 16)) | ((levels - 1) << 16))
    struct.pack_into("<I", header, 32, (pitch & ~(0x3fff << 13)) | ((width - 1) << 13))
    struct.pack_into("<I", header, 44, len(payload))
    return header + payload


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="new PNG")
    parser.add_argument("template", type=Path, help="original GNF texture")
    parser.add_argument("destination", type=Path, help="output GNF texture")
    args = parser.parse_args()
    with Image.open(args.source) as image:
        result = encode_gnf(image, args.template.read_bytes())
    with args.destination.open("xb") as output:
        output.write(result)
