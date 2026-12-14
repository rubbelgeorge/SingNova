"""Build the native 4K overlay for SingStar Celebration CUSA08824 01.00: only the patched eboot.bin.

The same render path changes as patch-hud-4k.py makes for Ultimate Party, found in Celebration by
their code patterns (file offsets, as in the Ultimate Party tool):

- the 1080p entry of the display mode table becomes 3840x2160,
- RenderResampler allocates its color and depth targets at 3840x2160,
- UI rectangles stay in 1080p layout coordinates until the GPU scissor setter, where a small stub
  doubles them. The two callers that already pass render target pixels stay as they are.

No UI changes. When the Graphik outline fonts are in the repository's fonts folder,
font_overlay.py renders the text atlases at twice their resolution, and when the 2x song player art
(performance_ps4_x2/2x) is there, celebration_player_overlay.py installs it, as for Ultimate Party.
"""

import argparse
import hashlib
import os
from pathlib import Path
import struct
from tempfile import TemporaryDirectory

from celebration_player_overlay import build_celebration_player_overlay
from font_overlay import build_font_overlay
from upscale_overlay import DEFAULT_ART

DEFAULT_OUTLINE_FONTS = Path(__file__).resolve().parents[2] / "fonts"

SUPPORTED_SHA256 = "114500b56cdf5d55ffcb786fad143c3a816d62d021d951cb2e2e8a1b910ee058"
WIDTH, HEIGHT = 3840, 2160

MODE_1080P = 0x5FF990  # Ultimate Party: 0x4C7EF0
RESAMPLER_TARGETS = (0x14F1A3, 0x14F1CA)  # mov esi, 1920; mov edx, 1080 (UP: 0xD9A6A, 0xD9A9A)
SCISSOR_ROUTINE = 0x444FC0  # GPU scissor setter (UP: 0x34E3A0)
SCISSOR_SCALE_STUB = 0x444FE1  # alignment NOPs behind the scissor setter's tail jump
UI_SCISSOR_SITES = (0x15A97C, 0x15AA9B, 0x15AAC3, 0x43E331)  # UP: 0xE21A0, 0xE22C2, 0xE22EA, 0x3479C1


def relative_branch(source, target):
    return struct.pack("<i", target - (source + 5))


def expect(game, offset, data, what):
    if bytes(game[offset:offset + len(data)]) != data:
        raise ValueError(f"Unexpected code for {what} at {offset:#x}")


def patched_executable(source):
    game = bytearray(source.read_bytes())
    if hashlib.sha256(game).hexdigest() != SUPPORTED_SHA256:
        raise ValueError("Expected the original CUSA08824 01.00 eboot.bin")

    expect(game, MODE_1080P, struct.pack("<II", 1920, 1080), "the 1080p display mode")
    struct.pack_into("<II", game, MODE_1080P, WIDTH, HEIGHT)

    for offset in RESAMPLER_TARGETS:
        expect(game, offset, bytes.fromhex("BE 80 07 00 00 BA 38 04 00 00"), "RenderResampler")
        struct.pack_into("<I", game, offset + 1, WIDTH)  # mov esi, width
        struct.pack_into("<I", game, offset + 6, HEIGHT)  # mov edx, height

    scale_rectangle = bytes.fromhex("01 F6 01 D2 01 C9 45 01 C0")  # double x, y, width, height
    jump_offset = SCISSOR_SCALE_STUB + len(scale_rectangle)
    stub = scale_rectangle + b"\xE9" + relative_branch(jump_offset, SCISSOR_ROUTINE)
    expect(game, SCISSOR_SCALE_STUB, bytes.fromhex("66 66 66 66 66 66 2E 0F 1F 84 00 00 00 00 00")[:len(stub)],
           "the scissor stub padding")
    game[SCISSOR_SCALE_STUB:SCISSOR_SCALE_STUB + len(stub)] = stub
    for offset in UI_SCISSOR_SITES:
        if game[offset] not in (0xE8, 0xE9) or bytes(game[offset + 1:offset + 5]) != relative_branch(
                offset, SCISSOR_ROUTINE):
            raise ValueError(f"Unexpected scissor call at {offset:#x}")
        game[offset + 1:offset + 5] = relative_branch(offset, SCISSOR_SCALE_STUB)
    return game


def build_overlay(source, destination, outline_fonts=DEFAULT_OUTLINE_FONTS, art=DEFAULT_ART):
    game = patched_executable(source)
    destination.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=destination) as temp:
        staged = Path(temp)
        if outline_fonts.is_dir():
            for line in build_font_overlay(source.parent / "Data/ui/fonts", outline_fonts,
                                           staged / "Data/ui/fonts"):
                print(line if len(line) < 160 else line[:157] + "...")
        else:
            print(f"No outline fonts in {outline_fonts}; original text atlases kept.")
        if art.is_dir():
            for line in build_celebration_player_overlay(source.parent / "Data", staged / "Data", art):
                print(line)
        else:
            print(f"No 2x song player art in {art}; original song player textures kept.")
        for asset in sorted(staged.rglob("*")):
            if asset.is_file():
                target = destination / asset.relative_to(staged)
                target.parent.mkdir(parents=True, exist_ok=True)
                os.replace(asset, target)
        executable = staged / "eboot.bin"
        executable.write_bytes(game)
        os.replace(executable, destination / "eboot.bin")
    return hashlib.sha256(game).hexdigest()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("source", type=Path, help="original CUSA08824 eboot.bin")
    parser.add_argument("destination", type=Path, help="overlay directory, e.g. out/bin/native-4k-celebration")
    parser.add_argument("--fonts", type=Path, default=DEFAULT_OUTLINE_FONTS,
                        help="folder with the Graphik outline fonts for the text atlases")
    parser.add_argument("--art", type=Path, default=DEFAULT_ART, help="folder with the 2x song player art")
    args = parser.parse_args()
    try:
        digest = build_overlay(args.source, args.destination, args.fonts, args.art)
        print(f"Celebration 4K eboot.bin written, SHA-256 {digest}")
    except (OSError, ValueError) as error:
        parser.exit(1, f"{error}\n")
