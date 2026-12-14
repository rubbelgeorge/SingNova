"""Build the native 4K executable or runtime overlay for CUSA00501 01.00."""

import argparse
import hashlib
import os
from pathlib import Path
import struct
from tempfile import TemporaryDirectory

from direct_start_overlay import build_direct_start_overlay
from note_overlay import build_note_overlay
from offline_ui_overlay import build_offline_ui_overlay
from scoring_overlay import build_scoring_overlay
from upscale_overlay import DEFAULT_ART, build_upscale_overlay
from xbox_glyph_overlay import build_xbox_glyph_overlay


SUPPORTED_SHA256 = "7dfb0cdde7cc248b1ec025535bb948b36a2b16b4e47a99676e8a92879d855da9"
WIDTH, HEIGHT = 3840, 2160
SCISSOR_ROUTINE = 0x34E3A0
SCISSOR_SCALE_STUB = 0xD1EB2
DEFAULT_OUTLINE_FONTS = Path(__file__).resolve().parents[2] / "fonts"
UI_SCISSOR_SITES = (0xE21A0, 0xE22C2, 0xE22EA, 0x3479C1)
CAMERA_WORKER_WAIT = 0x34FF6F
CAMERA_WAIT_STUB = 0x350732
CONDITION_WAIT_ROUTINE = 0x379C50
LYRIC_WORD_SCAN = 0xF9790  # 0x10F62A0 in the lyric fill renderer at 0x10F6260
LYRIC_WORD_SCAN_END = 0xF980A  # 0x10F631A, where the clip rectangles are built
SONG_FRAME_BUFFER_BYTES = 12 * 1024 * 1024
SONG_FRAME_BUFFER_IMMEDIATES = (0x19E454, 0x19E475)

# The renderer places the fill edge with the integer song tick at 0x15C2CC8,
# which only advances every 60 ms at 125 BPM. The song clock also stores the
# tick with its fraction at 0x15C2FC0 every frame. Use that value, clamped to
# [tick - 1, tick] so the word selection and fill limits stay as before.
# Inputs and outputs match the original block: rax = first word, r13 = end,
# xmm0 = left edge, xmm1 = fill edge, bl = draw unsung, cl = draw sung.
SMOOTH_LYRIC_FILL = bytes.fromhex(
    "41 8B 55 E0"  # mov edx, [r13-0x20]
    "89 55 A0"  # mov [rbp-0x60], edx                 ; right edge of the line
    "C5 FA 10 40 14"  # vmovss xmm0, [rax+0x14]           ; left edge of the line
    "31 DB 31 C9"  # xor ebx, ebx; xor ecx, ecx
    "C5 F8 28 C8"  # vmovaps xmm1, xmm0
    "8B 15 0E CA 4C 00"  # mov edx, [rip -> 0x15C2CC8]       ; integer tick
    # next_word:
    "4C 39 E8 74 5B"  # cmp rax, r13; je done
    "8B 70 10 39 F2 7E 0D"  # mov esi, [rax+0x10]; cmp edx, esi; jle active_word
    "C5 FA 10 48 18"  # vmovss xmm1, [rax+0x18]           ; sung word: fill to its end
    "48 83 C0 38 B1 01 EB E7"  # add rax, 0x38; mov cl, 1; jmp next_word
    # active_word:
    "8B 78 0C B3 01"  # mov edi, [rax+0xc]; mov bl, 1
    "29 FA 7E 3E 29 FE"  # sub edx, edi; jle done; sub esi, edi
    "C5 FA 2A CE"  # vcvtsi2ss xmm1, xmm0, esi          ; word length
    "C5 FA 2A DF"  # vcvtsi2ss xmm3, xmm0, edi          ; word start
    "C5 E2 5C 25 D2 CC 4C 00"  # vsubss xmm4, xmm3, [rip -> 0x15C2FC0] ; start - smooth tick
    "F7 DA C5 FA 2A D2"  # neg edx; vcvtsi2ss xmm2, xmm0, edx  ; start - tick
    "C5 DA 5F E2"  # vmaxss xmm4, xmm4, xmm2
    "FF C2 C5 FA 2A D2"  # inc edx; vcvtsi2ss xmm2, xmm0, edx  ; start - tick + 1
    "C5 DA 5D E2"  # vminss xmm4, xmm4, xmm2
    "C5 DA 5E C9"  # vdivss xmm1, xmm4, xmm1            ; -fraction
    "C5 FA 10 50 14"  # vmovss xmm2, [rax+0x14]
    "C5 EA 5C 58 18"  # vsubss xmm3, xmm2, [rax+0x18]
    "C5 F2 59 CB C5 EA 58 C9"  # vmulss xmm1, xmm1, xmm3; vaddss xmm1, xmm2, xmm1
    "B1 01"  # mov cl, 1
)


def relative_branch(source, target):
    return struct.pack("<i", target - (source + 5))


def patched_executable(source, fix_camera_start, *, song_video_4k=False):
    game = bytearray(source.read_bytes())
    if hashlib.sha256(game).hexdigest() != SUPPORTED_SHA256:
        raise ValueError("Expected the original CUSA00501 01.00 eboot.bin")

    # The game's fixed 1080p mode table entry determines the display output size.
    struct.pack_into("<II", game, 0x4C7EF0, WIDTH, HEIGHT)

    # RenderResampler allocates matching color and depth targets. Its 960x540
    # target and the UI's 1920x1080 layout coordinates are separate.
    for offset in (0xD9A6A, 0xD9A9A):
        struct.pack_into("<I", game, offset + 1, WIDTH)  # mov esi, width
        struct.pack_into("<I", game, offset + 6, HEIGHT)  # mov edx, height

    # Keep logical UI rectangles in 1080p coordinates until they reach the GPU
    # scissor setter. Calls that already use render target pixels stay as-is.
    scale_rectangle = bytes.fromhex("01 F6 01 D2 01 C9 45 01 C0")  # double x, y, width, height
    jump_offset = SCISSOR_SCALE_STUB + len(scale_rectangle)
    stub = scale_rectangle + b"\xE9" + relative_branch(jump_offset, SCISSOR_ROUTINE)
    game[SCISSOR_SCALE_STUB:SCISSOR_SCALE_STUB + len(stub)] = stub  # function alignment NOP
    for offset in UI_SCISSOR_SITES:
        game[offset + 1:offset + 5] = relative_branch(offset, SCISSOR_SCALE_STUB)

    assert len(SMOOTH_LYRIC_FILL) == LYRIC_WORD_SCAN_END - LYRIC_WORD_SCAN
    game[LYRIC_WORD_SCAN:LYRIC_WORD_SCAN_END] = SMOOTH_LYRIC_FILL

    if fix_camera_start:
        # The worker holds its state mutex here. A pending update can predate
        # its wait, so check the request flag before blocking on the signal.
        check_pending = bytes.fromhex("41 80 7C 24 1C 00 75 05")  # cmp [r12+0x1c], 0; jne ret
        jump_offset = CAMERA_WAIT_STUB + len(check_pending)
        wait_branch = relative_branch(jump_offset, CONDITION_WAIT_ROUTINE)
        wait_stub = check_pending + b"\xE9" + wait_branch + b"\xC3"
        game[CAMERA_WAIT_STUB:CAMERA_WAIT_STUB + len(wait_stub)] = wait_stub
        game[CAMERA_WORKER_WAIT + 1:CAMERA_WORKER_WAIT + 5] = relative_branch(
            CAMERA_WORKER_WAIT, CAMERA_WAIT_STUB
        )

    if song_video_4k:
        # VideoPlayer allocates the buffer and reports its capacity separately.
        for offset in SONG_FRAME_BUFFER_IMMEDIATES:
            struct.pack_into("<I", game, offset, SONG_FRAME_BUFFER_BYTES)

    return game


def patch_game(source, destination, fix_camera_start=False, *, song_video_4k=False):
    game = patched_executable(source, fix_camera_start, song_video_4k=song_video_4k)
    with destination.open("xb") as output:
        output.write(game)


def build_runtime_overlay(source, destination, outline_fonts=DEFAULT_OUTLINE_FONTS, *, song_video_4k=False,
                          art=DEFAULT_ART, offline_ui=True):
    game = patched_executable(source, fix_camera_start=True, song_video_4k=song_video_4k)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=destination.parent) as temp:
        staged = Path(temp)
        build_note_overlay(source.parent / "Data/ui/export", staged, 256)
        # The doubled PS4 art replaces the generated 256 masks for the note bars.
        if art.is_dir():
            written = build_upscale_overlay(source.parent / "Data", staged / "Data", art)
            print(f"Doubled PS4 textures from {art}: {len(written)} files")
            for mask in (staged / "Data/ui/export/images/performance").glob("*_256.png"):
                mask.unlink()
                (destination / mask.relative_to(staged)).unlink(missing_ok=True)
        else:
            print(f"No doubled PS4 textures in {art}; using the generated 256 note masks.")
        build_scoring_overlay(source.parent / "Data", staged / "Data")
        build_direct_start_overlay(source.parent / "Data/ui/export", staged / "Data/ui/export")
        # After upscale_overlay.py, which writes performance.css with the doubled timeline sizes.
        written = build_xbox_glyph_overlay(source.parent / "Data", staged / "Data")
        print(f"Xbox button glyphs: {len(written)} files")
        # After direct_start_overlay.py, which writes p00000002.xhtml.
        if offline_ui:
            written = build_offline_ui_overlay(source.parent / "Data", staged / "Data")
            print(f"Offline UI: {len(written)} pages without online, store and community entries")
        # Sharp text needs the Graphik outline fonts, which are not part of the game dump.
        if outline_fonts.is_dir():
            from font_overlay import build_font_overlay

            for line in build_font_overlay(source.parent / "Data/ui/fonts", outline_fonts, staged / "Data/ui/fonts"):
                print(line)
        else:
            print(f"No outline fonts in {outline_fonts}; preserving any installed text atlases.")
        for asset in sorted(staged.rglob("*")):
            if asset.is_file():
                target = destination / asset.relative_to(staged)
                target.parent.mkdir(parents=True, exist_ok=True)
                os.replace(asset, target)
        executable = staged / "eboot.bin"
        executable.write_bytes(game)
        os.replace(executable, destination / executable.name)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="original eboot.bin")
    parser.add_argument("destination", type=Path, help="new eboot.bin or runtime overlay directory")
    parser.add_argument("--overlay", action="store_true", help="build the complete runtime overlay")
    parser.add_argument("--fix-camera-start", action="store_true", help="handle early camera update requests")
    parser.add_argument("--song-video-4k", action="store_true", help="use 12 MiB buffers for song video frames")
    parser.add_argument("--fonts", type=Path, default=DEFAULT_OUTLINE_FONTS,
                        help="folder with the Graphik outline fonts for the text atlases")
    parser.add_argument("--art", type=Path, default=DEFAULT_ART,
                        help="folder with the doubled PS4 performance textures")
    parser.add_argument("--no-offline-ui", action="store_true",
                        help="keep the online, store and community entries in the UI")
    args = parser.parse_args()
    try:
        if args.overlay:
            build_runtime_overlay(args.source, args.destination, args.fonts, song_video_4k=args.song_video_4k,
                                  art=args.art, offline_ui=not args.no_offline_ui)
        else:
            patch_game(args.source, args.destination, fix_camera_start=args.fix_camera_start,
                       song_video_4k=args.song_video_4k)
    except (OSError, ValueError) as error:
        parser.exit(1, f"{error}\n")
