"""Converts UltraStar songs to SingStar Ultimate Party songs and packs them as an extra
song pack that the game loads next to its own Pack0.psarc.

    python songpack.py add <song folder | song .txt | library folder> ...
    python songpack.py build              rebuild the pack from all imported songs
    python songpack.py list               show imported songs
    python songpack.py remove <id | name> ...

`add` converts the given songs (a library folder is searched recursively), remembers them
and rebuilds the pack, which always holds every imported song. Paths with spaces may be
given unquoted. The old form `build <Pack0.psarc> <Pack1.psarc> <song> ...` still works.

The game enumerates /app0/Pack0.psarc, Pack1.psarc, ... at boot and mounts each at
FileSystem/Export/. The output pack carries a full catalog (the original 30 songs plus the
imported ones) and the imported song folders; the original media stay in Pack0.psarc.
By default it is written to dumps/CUSA00501-mods/Pack1.psarc, the runtime's overlay folder.
Use --imports-only --out <separate game folder>/Pack0.psarc for a standalone archive.

Converted songs live in songs/build/<id>/ inside this repository, so rebuilding the pack
needs neither the sources nor a new encode. songs/build/library.json keeps ids stable.
"""

import argparse
import datetime
import json
import math
import os
import re
import shutil
import struct
import subprocess
import sys
import traceback
import zlib
from fractions import Fraction
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.sax.saxutils import escape, quoteattr

sys.path.insert(0, str(Path(__file__).resolve().parent))
import psarc  # noqa: E402

REPO = Path(__file__).resolve().parents[2]
DEFAULT_BASE = REPO / "dumps" / "CUSA00501" / "Pack0.psarc"
DEFAULT_OUTPUT = REPO / "dumps" / "CUSA00501-mods" / "Pack1.psarc"
DEFAULT_LIBRARY = REPO / "songs" / "build"

EXPORT = "FileSystem/Export/"
FIRST_IMPORT_ID = 90001
VIDEO_SIZE = (1280, 720)
MAX_VIDEO_SIZE = (3840, 2160)
# Visible song-details video (904 x 494 in the UI), rendered at 2x in native 4K.
PREVIEW_SIZE = (1808, 988)
FPS = 25
PREVIEW_SECONDS = 30.0
CACHE_VERSION = 3
AAC_ENCODE = ("-c:a", "aac", "-b:a", "256k", "-ac", "2", "-ar", "48000")
AUDIO_TRUE_PEAK_LIMIT = -1.0  # dBTP after decoding AAC
COVER_PAGE_SIZE = 512
# Longest single note or rest the game gets; the shipped melodies stay below 960 units.
MAX_REST_UNITS = 768

AUDIO_EXTS = (".mp3", ".ogg", ".m4a", ".opus", ".wav", ".flac", ".aac", ".wma")
VIDEO_EXTS = (".mp4", ".mkv", ".avi", ".webm", ".mov", ".flv", ".mpg", ".mpeg", ".divx", ".m4v", ".wmv")
IMAGE_EXTS = (".jpg", ".jpeg", ".png", ".webp", ".bmp")
STEM_EXTRAS = ("vocals", "instrumental", "voice", "karaoke", "inst")


class SongError(Exception):
    """A problem with one song: reported, the song is skipped, the run goes on."""


# ---------------------------------------------------------------- finding songs

def join_split_paths(args):
    """Re-joins paths that the shell split at spaces (e.g. after PowerShell ate the quotes)."""
    cleaned = [a.strip().strip('"').strip("'") for a in args if a.strip().strip('"').strip("'")]
    out, i = [], 0
    while i < len(cleaned):
        for j in range(len(cleaned), i, -1):
            candidate = " ".join(cleaned[i:j])
            if Path(candidate).exists():
                out.append(Path(candidate))
                i = j
                break
        else:
            raise SystemExit(f"error: path not found: {cleaned[i]}\n"
                             f"(in PowerShell put the path in single quotes: 'C:\\songs\\Artist - Title')")
    return out


def is_song_txt(path):
    try:
        head = path.read_bytes()[:4096]
    except OSError:
        return False
    text = decode_text(head, partial=True).upper()
    return "#TITLE" in text and "#BPM" in text


def song_txt_in(folder):
    """The UltraStar .txt of a song folder, or None if the folder holds no song."""
    candidates = sorted(p for p in folder.iterdir() if p.is_file() and p.suffix.lower() == ".txt"
                        and is_song_txt(p))
    if not candidates:
        return None
    if len(candidates) == 1:
        return candidates[0]
    named = [p for p in candidates if p.stem.lower() == folder.name.lower()]
    if named:
        return named[0]
    solo = [p for p in candidates if "duet" not in p.stem.lower()]
    choice = (solo or candidates)[0]
    print(f"  note: {folder.name}: several song files, using {choice.name}")
    return choice


def find_songs(paths):
    found = []
    for path in paths:
        if path.is_file():
            if path.suffix.lower() != ".txt" or not is_song_txt(path):
                raise SystemExit(f"error: not an UltraStar song file: {path}")
            found.append(path)
            continue
        txt = song_txt_in(path)
        if txt:
            found.append(txt)
            continue
        before = len(found)
        for root, dirs, _ in os.walk(path):
            dirs.sort()
            txt = song_txt_in(Path(root))
            if txt:
                found.append(txt)
        if len(found) == before:
            print(f"  warning: no UltraStar song found in {path}")
        else:
            print(f"  {path}: {len(found) - before} song(s) found")
    return found


# ---------------------------------------------------------------- UltraStar parsing

NOTE_RE = re.compile(r"^([:*FRG])\s*(-?\d+)\s+(-?\d+)\s+(-?\d+)(?:[ \t](.*))?$")
PLAYER_RE = re.compile(r"^P\s*(\d+)\s*$")


def decode_text(raw, partial=False):
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw[3:].decode("utf-8", "replace")
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16", "replace")
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError as e:
        if partial and e.start >= len(raw) - 3:
            return raw[:e.start].decode("utf-8")
        return raw.decode("cp1252", "replace")


def clean_text(text):
    """Drops characters that XML 1.0 cannot carry."""
    return "".join(c for c in text if c in "\t\n\r" or ord(c) >= 0x20)


class UltraStarSong:
    def __init__(self, txt):
        self.txt = Path(txt)
        self.folder = self.txt.parent
        text = decode_text(self.txt.read_bytes())

        self.tags = {}
        self.lines = [[]]          # sentences: lists of notes
        self.breaks = []           # beat of each line break
        self.warnings = []
        relative_base = 0
        player = None
        skipped_players = set()
        for number, line in enumerate(text.splitlines(), 1):
            line = clean_text(line.rstrip("\r\n"))
            if line.startswith("#"):
                key, _, value = line[1:].partition(":")
                self.tags.setdefault(key.strip().upper(), value.strip())
                continue
            if not line.strip():
                continue
            kind = line.lstrip()[0]
            if kind == "E":
                break
            m = PLAYER_RE.match(line.strip())
            if m:
                player = int(m.group(1))
                if player not in (1, 3):
                    skipped_players.add(player)
                continue
            if player is not None and player not in (1, 3):
                continue
            if kind == "-":
                parts = line.lstrip()[1:].split()
                try:
                    beat = int(parts[0]) + relative_base
                    if self.relative:
                        relative_base += int(parts[1]) if len(parts) > 1 else int(parts[0])
                except (IndexError, ValueError):
                    self.warnings.append(f"line {number}: odd line break {line!r}, ignored")
                    continue
                self.breaks.append(beat)
                self.lines.append([])
                continue
            m = NOTE_RE.match(line.lstrip(" \t"))
            if not m:
                self.warnings.append(f"line {number}: cannot parse {line[:40]!r}, ignored")
                continue
            self.lines[-1].append({
                "kind": m.group(1),
                "beat": int(m.group(2)) + relative_base,
                "length": max(1, int(m.group(3))),
                "pitch": int(m.group(4)),
                "text": m.group(5) if m.group(5) is not None else "",
            })
        # Drop empty sentences together with the line break that opened them.
        kept_lines, kept_breaks = [], []
        for index, notes in enumerate(self.lines):
            if notes:
                if kept_lines and index - 1 < len(self.breaks):
                    kept_breaks.append(self.breaks[index - 1])
                kept_lines.append(notes)
        self.lines, self.breaks = kept_lines, kept_breaks
        if skipped_players:
            self.warnings.append("duet: only the first singer's part is imported")
        if not self.lines:
            raise SongError("no notes found")
        if self.number("BPM") <= 0:
            raise SongError("missing or invalid #BPM")
        if len(self.warnings) > 20:
            self.warnings = self.warnings[:20] + [f"... {len(self.warnings) - 20} more"]

    @property
    def relative(self):
        return self.tags.get("RELATIVE", "").lower() == "yes"

    @property
    def title(self):
        return self.tags.get("TITLE") or self.folder.name

    @property
    def artist(self):
        return self.tags.get("ARTIST") or "Unknown"

    def number(self, key, default=0.0):
        value = self.tags.get(key, "").strip().replace(",", ".")
        try:
            return float(value) if value else default
        except ValueError:
            raise SongError(f"#{key} is not a number: {value!r}") from None

    def _named(self, key):
        name = self.tags.get(key)
        if not name:
            return None
        path = self.folder / name
        if path.is_file():
            return path
        lowered = name.lower()
        for p in self.folder.iterdir():
            if p.name.lower() == lowered and p.is_file():
                return p
        return None

    def _by_extension(self, exts, prefer=None, exclude=()):
        files = [p for p in self.folder.iterdir() if p.is_file() and p.suffix.lower() in exts
                 and not any(x in p.stem.lower() for x in exclude)]
        if not files:
            return None
        if prefer:
            hits = [p for p in files if prefer(p)]
            if hits:
                return sorted(hits)[0]
        same = [p for p in files if p.stem.lower() == self.txt.stem.lower()]
        return sorted(same or files)[0]

    def audio_file(self):
        return (self._named("AUDIO") or self._named("MP3")
                or self._by_extension(AUDIO_EXTS, exclude=STEM_EXTRAS))

    def video_file(self):
        return self._named("VIDEO") or self._by_extension(VIDEO_EXTS)

    def cover_file(self):
        return self._named("COVER") or self._by_extension(
            IMAGE_EXTS, prefer=lambda p: "[co]" in p.name.lower() or "cover" in p.name.lower(),
            exclude=("[bg]", "background"))

    def background_file(self):
        return self._named("BACKGROUND") or self._by_extension(
            IMAGE_EXTS, prefer=lambda p: "[bg]" in p.name.lower() or "background" in p.name.lower())


# ---------------------------------------------------------------- melody conversion

def syllable(note, next_note):
    """SingStar lyric for one sung note: no spaces, a trailing '-' when the word goes on,
    held notes ('~' in UltraStar) are a lone '-'."""
    text = note["text"]
    core = text.strip()
    if core in ("~", "-", ""):
        core = "-"
    elif core.startswith("~"):
        core = core.lstrip("~").strip() or "-"
    if core == "-":
        return "-"
    continues = False
    if next_note is not None:
        nxt = next_note["text"]
        held = nxt.strip() in ("~", "-", "") or nxt.strip().startswith("~")
        continues = held or (not text.endswith((" ", "\t")) and not nxt.startswith((" ", "\t")))
    core = core.replace(" ", "")
    return core + "-" if continues and not core.endswith("-") else core


class Melody:
    """Note timeline on the SingStar grid: one unit is a 32nd note, 60 / tempo / 8 seconds."""

    def __init__(self, song, media_seconds, *, chart_shift=0.0, delay_media=True):
        bpm = song.number("BPM")
        if bpm <= 0:
            raise SongError("missing #BPM")
        beat_seconds = 60.0 / (bpm * 4)
        units_per_beat = 1
        while bpm / 2 / units_per_beat > 250:
            units_per_beat *= 2
        self.tempo = round(bpm / 2 / units_per_beat, 2)
        self.unit = 60.0 / self.tempo / 8
        gap = song.number("GAP") / 1000.0 + chart_shift
        # Delay the media by less than one unit so that the first note lands on the grid.
        self.offset = (math.ceil(gap / self.unit - 1e-9) * self.unit - gap
                       if delay_media and gap > 0 else 0.0)
        self.media_seconds = media_seconds + self.offset

        def units(beat):
            return round((gap + beat * beat_seconds + self.offset) / self.unit)

        self.sentences = []
        for index, line in enumerate(song.lines):
            notes = []
            for i, note in enumerate(line):
                start = units(note["beat"])
                end = max(start + 1, units(note["beat"] + note["length"]))
                pitch = note["pitch"] + 60
                while pitch < 24:     # keep wild charts inside the singable MIDI range
                    pitch += 12
                while pitch > 108:
                    pitch -= 12
                notes.append({
                    "start": start, "end": end, "pitch": pitch,
                    "lyric": syllable(note, line[i + 1] if i + 1 < len(line) else None),
                    "bonus": note["kind"] in ("*", "G"),
                })
            self.sentences.append(notes)
        self.breaks = [units(b) for b in song.breaks]
        self._normalize()
        self.total = int(self.media_seconds / self.unit)

    def _normalize(self):
        """Removes overlaps from rounding or sloppy charts and keeps at least one unit of rest
        before every sentence, as in all shipped melodies."""
        position = 0
        for notes in self.sentences:
            for i, note in enumerate(notes):
                floor = position + 1 if i == 0 else position
                if note["start"] < floor:
                    if i == 0 and position > 0:
                        previous = self._last_before(notes)
                        if previous and previous["end"] - previous["start"] > 1:
                            previous["end"] = max(previous["start"] + 1, note["start"] - 1)
                            floor = previous["end"] + 1
                    note["start"] = max(note["start"], floor)
                    note["end"] = max(note["end"], note["start"] + 1)
                position = note["end"]

    def _last_before(self, notes):
        index = self.sentences.index(notes)
        return self.sentences[index - 1][-1] if index > 0 else None

    def seconds(self, units):
        return units * self.unit

    def to_xml(self, title, artist, medley):
        """medley: dict kind -> (start sentence index, end sentence index) for Normal/Micro."""
        out = ['<?xml version="1.0" encoding="UTF-8"?>',
               f'<MELODY Version="1" Tempo="{self.tempo:.2f}" FixedTempo="Yes" Resolution="Demisemiquaver" '
               'm2xVersion="0" audioVersion="0" shouldHaveAdrs="No" xmlns="http://www.singstargame.com">',
               f"  <!--Artist:  {escape(artist).replace('--', '- -')}-->",
               f"  <!--Title:  {escape(title).replace('--', '- -')}-->",
               f'  <TRACK Name="Player1" Artist={quoteattr(artist)} />']
        ends = {}
        for kind, (_, e) in medley.items():
            ends.setdefault(e, []).append(f"Medley{kind}End")
        begins_at = {}
        for kind, (s, _) in medley.items():
            begins_at.setdefault(s, []).append(f"Medley{kind}Begin")

        def rest(duration, markers, indent="    "):
            if not markers:
                return [f'{indent}<NOTE MidiNote="0" Duration="{duration}" Lyric="" />']
            return ([f'{indent}<NOTE MidiNote="0" Duration="{duration}" Lyric="">']
                    + [f'{indent}  <MARKER_N Type="{m}" Delay="32" />' for m in markers]
                    + [f"{indent}</NOTE>"])

        position = 0
        pending = []   # end markers that found no room in their own sentence
        number = 0     # sentences written so far

        def open_sentence():
            nonlocal number
            number += 1
            out.append("  <SENTENCE>")
            out.append(f"    <!--Track 1, Sentence {number}-->")
            if number == 1:
                out.append('    <LABEL Name="Bar Marker" Delay="0" />')

        def rest_sentences(total, markers):
            """Long pauses as sentences that hold only a rest, like the instrumental breaks of
            the shipped songs; no single rest gets longer than MAX_REST_UNITS."""
            pieces = math.ceil(total / MAX_REST_UNITS)
            for k in range(pieces):
                chunk = total // pieces + (1 if k < total % pieces else 0)
                open_sentence()
                out.extend(rest(chunk, markers if k == 0 else []))
                out.append("  </SENTENCE>")

        count = len(self.sentences)
        for index, notes in enumerate(self.sentences):
            # Leading rest: from the previous sentence's end (or the song start).
            lead = notes[0]["start"] - position
            if lead < 1:
                raise SongError(f"line {index + 1} has no leading rest")
            if lead > MAX_REST_UNITS:
                own = MAX_REST_UNITS // 2
                rest_sentences(lead - own, pending)
                pending, lead = [], own
            open_sentence()
            out += rest(lead, pending)
            pending = []
            position = notes[0]["start"]
            for i, note in enumerate(notes):
                if note["start"] > position:
                    out.append(f'    <NOTE MidiNote="0" Duration="{note["start"] - position}" Lyric="" />')
                    position = note["start"]
                bonus = ' Bonus="Yes"' if note["bonus"] else ""
                attrs = f'MidiNote="{note["pitch"]}" Duration="{note["end"] - position}" Lyric={quoteattr(note["lyric"])}{bonus}'
                markers = begins_at.get(index, []) if i == 0 else []
                if markers:
                    out.append(f"    <NOTE {attrs}>")
                    for m in markers:
                        out.append(f'      <MARKER_N Type="{m}" Delay="32" />')
                    out.append("    </NOTE>")
                else:
                    out.append(f"    <NOTE {attrs} />")
                position = note["end"]
            # Trailing rest up to the line break (the rest of the gap opens the next sentence),
            # or up to the song end after the last sentence.
            end_markers = ends.get(index, [])
            last = index + 1 == count
            if not last:
                limit = self.sentences[index + 1][0]["start"] - 1
                tail_end = min(max(self.breaks[index] if index < len(self.breaks) else position, position), limit)
                if end_markers and tail_end <= position and limit > position:
                    tail_end = position + 1
            else:
                tail_end = max(self.total, position + 1)
            outro = 0
            if tail_end - position > MAX_REST_UNITS:
                if last:
                    outro = tail_end - position - MAX_REST_UNITS // 2
                tail_end = position + MAX_REST_UNITS // 2
            if tail_end > position:
                out += rest(tail_end - position, end_markers)
                position = tail_end
            else:
                pending = end_markers
            out.append("  </SENTENCE>")
            if outro:
                rest_sentences(outro, [])
                position += outro
        out.append("</MELODY>")
        return "\r\n".join(out).encode("utf-8")

    def sentence_start(self, index):
        return self.seconds(self.sentences[index][0]["start"])

    def sentence_end(self, index):
        return self.seconds(self.sentences[index][-1]["end"])

    def pick_window(self, from_seconds, min_length):
        """First sentence starting at or after from_seconds, extended by whole sentences until
        the window lasts at least min_length seconds."""
        first = next((i for i in range(len(self.sentences)) if self.sentence_start(i) >= from_seconds),
                     len(self.sentences) - 1)
        last = first
        while last + 1 < len(self.sentences) and self.sentence_end(last) - self.sentence_start(first) < min_length:
            last += 1
        return first, last


# ---------------------------------------------------------------- media

def run_tool(args, what, *, read_stderr=False):
    result = subprocess.run(args, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if result.returncode != 0:
        tail = " | ".join(result.stderr.strip().splitlines()[-3:])
        raise SongError(f"{what} failed: {tail or 'exit code %d' % result.returncode}")
    return result.stderr if read_stderr else result.stdout


def ffprobe(path, *args):
    return run_tool(["ffprobe", "-v", "error", *args, "-of", "default=nw=1:nk=1", str(path)],
                    f"ffprobe {Path(path).name}").strip()


def ffprobe_duration(path):
    value = ffprobe(path, "-show_entries", "format=duration")
    try:
        return float(value.splitlines()[0])
    except (ValueError, IndexError):
        raise SongError(f"cannot read the length of {Path(path).name}") from None


def probe_stream(path, selector, *, count_packets=False):
    args = ["ffprobe", "-v", "error", "-select_streams", selector]
    if count_packets:
        args.append("-count_packets")
    args += ["-show_streams", "-of", "json", str(path)]
    streams = json.loads(run_tool(args, f"ffprobe {path.name}")).get("streams", [])
    return streams[0] if streams else None


def stream_duration(path, stream):
    return float(value) if (value := stream.get("duration")) not in (None, "N/A") else ffprobe_duration(path)


def stream_rotation(stream):
    return next((data["rotation"] for data in stream.get("side_data_list", []) if "rotation" in data), 0)


def video_size(stream):
    width, height = stream["width"], stream["height"]
    sar = stream.get("sample_aspect_ratio", "1:1").split(":")
    if len(sar) == 2 and int(sar[0]) > 0 and int(sar[1]) > 0:
        width *= int(sar[0]) / int(sar[1])
    if abs(stream_rotation(stream)) % 180 == 90:
        width, height = height, width
    scale = min(1.0, MAX_VIDEO_SIZE[0] / width, MAX_VIDEO_SIZE[1] / height)
    return max(2, int(width * scale) // 2 * 2), max(2, int(height * scale) // 2 * 2)


def can_copy_video(stream):
    rate = stream.get("avg_frame_rate", "0/0")
    return (stream["codec_name"] == "h264" and stream.get("pix_fmt") == "yuv420p"
            and stream.get("field_order", "progressive") == "progressive"
            and 0 < stream.get("level", 0) <= 51
            and stream.get("sample_aspect_ratio", "1:1") == "1:1"
            and not stream_rotation(stream)
            and video_size(stream) == (stream["width"], stream["height"])
            and rate != "0/0" and rate == stream.get("r_frame_rate") and 0 < Fraction(rate) <= 30)


def ffmpeg(args, what):
    run_tool(["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-y"] + args, what)


def audio_true_peak(path):
    report = run_tool(["ffmpeg", "-hide_banner", "-nostats", "-nostdin", "-loglevel", "info", "-xerror",
                       "-i", str(path), "-map", "0:a:0", "-af", "ebur128=peak=true:framelog=verbose",
                       "-c:a", "pcm_f32le", "-f", "null", "-"],
                      f"measure audio in {path.name}", read_stderr=True)
    match = re.search(r"True peak:\s+Peak:\s+(-?(?:\d+(?:\.\d+)?|inf))\s+dBFS", report)
    if not match:
        raise SongError(f"cannot read the true peak of {path.name}")
    return float(match[1])


def ensure_audio_headroom(source, target):
    peak = audio_true_peak(source)
    if peak <= AUDIO_TRUE_PEAK_LIMIT:
        return source

    # AAC can overshoot again after encoding. Measure the result and retry from the original.
    gain = AUDIO_TRUE_PEAK_LIMIT - peak - 1.0
    with TemporaryDirectory(dir=target.parent) as temp:
        candidate = Path(temp) / target.name
        for _ in range(3):
            ffmpeg(["-copyts", "-i", str(source), "-map", "0", "-c", "copy", "-c:a:0", "aac",
                    "-b:a:0", "256k", "-af:a:0", f"volume={gain:.2f}dB", "-avoid_negative_ts", "disabled",
                    "-movflags", "+faststart", str(candidate)], f"adjust audio in {source.name}")
            adjusted_peak = audio_true_peak(candidate)
            if adjusted_peak <= AUDIO_TRUE_PEAK_LIMIT:
                os.replace(candidate, target)
                print(f"  audio headroom for {source.name}: {peak:+.1f} -> {adjusted_peak:+.1f} dBTP")
                return target
            gain -= adjusted_peak - AUDIO_TRUE_PEAK_LIMIT + 1.0
    raise SongError(f"cannot bring {source.name} below {AUDIO_TRUE_PEAK_LIMIT:g} dBTP")


def encode_video(song, melody, audio, video, video_stream, target, *, copy_audio, video_gap, loop_video):
    still = song.background_file() or song.cover_file()
    shared_input = video == audio
    audio_args = ["-c:a", "copy"] if copy_audio else [
        "-af", f"adelay={round(melody.offset * 1000)}:all=1", *AAC_ENCODE]
    if shared_input and not melody.offset and can_copy_video(video_stream):
        ffmpeg(["-i", str(video), "-map", "0:V:0", "-map", "0:a:0", "-map_metadata", "-1",
                "-c:v", "copy", *audio_args, "-movflags", "+faststart", str(target)], "video remux")
        return

    w, h = video_size(video_stream) if video_stream else VIDEO_SIZE
    fit = f"scale={w}:{h},setsar=1,fps={FPS},format=yuv420p"
    args = []
    if video is not None:
        if video_gap > 0:
            args += ["-ss", f"{video_gap:.3f}"]
        if loop_video:
            # A short clip (a loop, as many UltraStar videos are) repeats for the whole song.
            args += ["-stream_loop", "-1"]
        args += ["-i", str(video)]
        # tpad clones the last frame when the video is shorter than the song.
        vfilter = (fit + f",tpad=start_duration={melody.offset + max(0.0, -video_gap):.3f}:color=black"
                   f":stop_mode=clone:stop_duration={melody.media_seconds:.3f}")
    elif still is not None:
        args += ["-loop", "1", "-framerate", str(FPS), "-i", str(still)]
        vfilter = (f"scale={w}:{h}:force_original_aspect_ratio=decrease,"
                   f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2,setsar=1,format=yuv420p")
    else:
        args += ["-f", "lavfi", "-i", f"color=black:s={w}x{h}:r={FPS}"]
        vfilter = "format=yuv420p"
    if not shared_input:
        args += ["-i", str(audio)]
    if w <= 1280 and h <= 720:
        level, rate = "3.1", "8M"
    elif w <= 1920 and h <= 1080:
        level, rate = "4.0", "12M"
    else:
        level, rate = "5.1", "16M"
    args += ["-map", "0:V:0", "-map", "0:a:0" if shared_input else "1:a:0", "-map_metadata", "-1",
             "-vf", vfilter,
             "-t", f"{melody.media_seconds:.3f}",
             "-c:v", "libx264", "-profile:v", "main", "-level", level, "-preset", "fast", "-crf", "20",
             "-maxrate", rate, "-bufsize", rate, "-g", str(FPS * 2), *audio_args,
             "-movflags", "+faststart", str(target)]
    ffmpeg(args, "video encode")


def encode_previews(video, start, length, preview, audio_preview=None):
    w, h = PREVIEW_SIZE
    fade = f"afade=t=in:st=0:d=1,afade=t=out:st={max(0.0, length - 2):.2f}:d=2"
    ffmpeg(["-ss", f"{start:.3f}", "-t", f"{length:.2f}", "-i", str(video),
            "-map", "0:v:0", "-map", "0:a:0", "-map_metadata", "-1",
            "-vf", (f"scale={w}:{h}:force_original_aspect_ratio=decrease:force_divisible_by=2,"
                    f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2,setsar=1,fps={FPS},format=yuv420p"), "-af", fade,
            "-c:v", "libx264", "-profile:v", "high", "-level", "4.0", "-crf", "23", "-g", str(FPS * 2),
            *AAC_ENCODE,
            "-movflags", "+faststart", str(preview)], "preview encode")
    if audio_preview is not None:
        ffmpeg(["-ss", f"{start:.3f}", "-t", f"{length:.2f}", "-i", str(video),
                "-map", "0:a:0", "-map_metadata", "-1", "-vn", "-af", fade,
                *AAC_ENCODE,
                "-movflags", "+faststart", str(audio_preview)], "audio preview encode")


def encode_cover(song, size, target):
    source = song.cover_file() or song.background_file()
    if source is not None:
        try:
            ffmpeg(["-i", str(source), "-frames:v", "1",
                    "-vf", f"scale={size}:{size}:force_original_aspect_ratio=increase,crop={size}:{size},"
                           "format=yuvj420p",
                    "-q:v", "2", str(target)], "cover")
            return
        except SongError as e:
            print(f"  warning: cover unusable ({e}), using a plain one")
    ffmpeg(["-f", "lavfi", "-i", f"color=gray:s={size}x{size}", "-frames:v", "1", "-q:v", "2", str(target)],
           "cover")


# ---------------------------------------------------------------- catalog

def key_of(text):
    # Like the original catalogs: only letters, digits and spaces ("Ex's & Oh's" -> "EXS  OHS").
    key = "".join(c for c in text.upper() if c.isalnum() or c == " ")
    for article in ("THE ", "A ", "AN "):
        if key.startswith(article):
            key = key[len(article):]
    return key


def phonemes(text):
    letters = " ".join(c for c in text.lower() if c.isalnum() or c == " ").split()
    return " ".join(letters) or "x"


def song_xml(info, act_id):
    title, artist = info["title"], info["artist"]
    length = f"{info['media_seconds']:.1f}"
    preview_start, frames = info["preview_start"], info["frames"]
    w, h = info.get("video_size", VIDEO_SIZE)
    frame_rate = info.get("frame_rate", FPS)
    normal, micro = info["medley_seconds"]["Normal"], info["medley_seconds"]["Micro"]
    lines = [
        f'  <SONG ID="{info["id"]}" PERFORMANCE_TYPE="MIXED_GROUP">',
        f"    <TITLE>{escape(title)}</TITLE>",
        f"    <TITLE_KEY>{escape(key_of(title))}</TITLE_KEY>",
        "    <TITLE_PHONEMES>",
        '      <PHONEME_SET LANG="EN">',
        f"        <PHONEME>{escape(phonemes(title))}</PHONEME>",
        "      </PHONEME_SET>",
        "    </TITLE_PHONEMES>",
        "    <ALBUM />",
        "    <SHORT_VER>false</SHORT_VER>",
        "    <ORIG_GAMEVER>UltraStar import</ORIG_GAMEVER>",
        f"    <CREDITS>{escape(title)} performed by {escape(artist)}</CREDITS>",
        f'    <TEMPO BPM="{info["tempo"]:g}" RESOLUTION="Demisemiquaver" />',
        f'    <CHORUS TIME="{preview_start:.4f}" />',
        "    <INFO>",
        f"      <GENRE>{escape(info['genre'])}</GENRE>",
        "      <GAMEPLAY>Singing</GAMEPLAY>",
        f"      <RELEASE_DATE>{info['year']}-01-01</RELEASE_DATE>",
        f"      <VOXLANGUAGE>{info['language']}</VOXLANGUAGE>",
        '      <RATING_PEGI PCL="2" />',
        "    </INFO>",
        "    <MEDLEYS>",
        f'      <TYPE Start="{normal[0]:.4f}" End="{normal[1]:.4f}">Normal</TYPE>',
        f'      <TYPE Start="{micro[0]:.4f}" End="{micro[1]:.4f}">Micro</TYPE>',
        "    </MEDLEYS>",
        f'    <PERFORMED_BY ID="{act_id}">',
        f'      <ACT ID="{act_id}" />',
        "    </PERFORMED_BY>",
        f"    <PERFORMANCE_NAME>{escape(artist)}</PERFORMANCE_NAME>",
        f"    <PERFORMANCE_NAME_KEY>{escape(key_of(artist))}</PERFORMANCE_NAME_KEY>",
        "    <PERFORMANCE_NAME_PHONEMES>",
        '      <PHONEME_SET LANG="EN">',
        f"        <PHONEME>{escape(phonemes(artist))}</PHONEME>",
        "      </PHONEME_SET>",
        "    </PERFORMANCE_NAME_PHONEMES>",
        '    <MUSIC REVISION="1.0">',
        '      <TRACK ID="0" NAME="Stereo" />',
        "    </MUSIC>",
        '    <MELODY REVISION="1.0" />',
        f'    <VIDEO REVISION="1.0" FRAME_COUNT="{frames}" WIDTH="{w}" HEIGHT="{h}" FRAME_RATE="{frame_rate}" '
        f'LENGTH="{length}" PREVIEWSTART="{preview_start:.2f}">',
        f'      <TRACK ID="0" NAME="HDVideo" FRAME_COUNT="{frames}" WIDTH="{w}" HEIGHT="{h}" '
        f'FRAME_RATE="{frame_rate}" LENGTH="{length}" />',
        "    </VIDEO>",
        '    <PREV_VIDEO FOURCC="avc1" />',
        "  </SONG>",
    ]
    return "\r\n".join(lines)


def insert_before(document, closing_tag, snippet):
    text = document.decode("utf-8")
    index = text.rindex(closing_tag)
    return (text[:index] + snippet + "\r\n" + text[index:]).encode("utf-8")


def build_melody_cache(entries):
    """entries: list of (song id, melody xml bytes) -> melodies_1.chc bytes."""
    blobs = [(sid, zlib.compress(xml, 9), len(xml)) for sid, xml in entries]
    offset = 4 + 16 * len(blobs)
    header = struct.pack("<I", len(blobs))
    data = b""
    for sid, blob, size in blobs:
        header += struct.pack("<4I", sid, offset + len(data), len(blob), size)
        data += blob
    return header + data


def read_melody_cache(data):
    count = struct.unpack_from("<I", data, 0)[0]
    out = []
    for i in range(count):
        sid, offset, packed, size = struct.unpack_from("<4I", data, 4 + 16 * i)
        out.append((sid, zlib.decompress(data[offset:offset + packed])))
    return out


# ---------------------------------------------------------------- library

MEDIA_FILES = ("melody_1.xml", "video.mp4", "preview.mp4", "audiopreview.mp4", "image.jpg", "cover.jpg")
LANGUAGES = {"english": "EN", "englisch": "EN", "german": "DE", "deutsch": "DE", "french": "FR",
             "französisch": "FR", "spanish": "ES", "spanisch": "ES", "italian": "IT", "italienisch": "IT"}


def song_key(artist, title):
    return re.sub(r"\s+", " ", f"{artist} - {title}").strip().lower()


class Library:
    def __init__(self, root):
        self.root = Path(root)
        self.file = self.root / "library.json"
        self.songs = {}
        if self.file.exists():
            self.songs = json.loads(self.file.read_text(encoding="utf-8")).get("songs", {})
        legacy = self.root / "ids.json"
        if legacy.exists():
            for key, song_id in json.loads(legacy.read_text(encoding="utf-8")).items():
                self.songs.setdefault(str(song_id), {"key": key.lower()})
            legacy.unlink()
            self.save()

    def save(self):
        self.root.mkdir(parents=True, exist_ok=True)
        tmp = self.file.with_suffix(".tmp")
        tmp.write_text(json.dumps({"songs": self.songs}, indent=2, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, self.file)

    def id_for(self, key):
        for song_id, entry in self.songs.items():
            if entry.get("key") == key:
                return int(song_id)
        used = [int(i) for i in self.songs] + [FIRST_IMPORT_ID - 1]
        return max(used) + 1

    def folder(self, song_id):
        return self.root / str(song_id)

    def info(self, song_id):
        path = self.folder(song_id) / "song.json"
        if not path.exists():
            return None
        info = json.loads(path.read_text(encoding="utf-8"))
        if info.get("cache_version") not in (2, CACHE_VERSION):
            return None
        if any(not (self.folder(song_id) / name).exists() for name in MEDIA_FILES):
            return None
        return info


def convert(txt, library, force=False):
    song = UltraStarSong(txt)
    for warning in song.warnings:
        print(f"  warning: {warning}")
    video = song.video_file()
    try:
        video_stream = probe_stream(video, "V:0") if video is not None else None
    except SongError:
        video_stream = None
    if video is not None and video_stream is None:
        print(f"  warning: {video.name} has no video stream, using the cover as picture")
        video = None
    video_audio = probe_stream(video, "a:0") if video is not None else None
    audio = video if video_audio is not None else song.audio_file()
    audio_stream = video_audio or (probe_stream(audio, "a:0") if audio is not None else None)
    if audio_stream is None:
        raise SongError("no audio stream found in the video or a separate #MP3/#AUDIO file")
    copy_audio = audio_stream["codec_name"] == "aac"
    source_gap = song.number("VIDEOGAP")
    chart_shift = source_gap if video_audio is not None else 0.0
    video_gap = 0.0 if video_audio is not None else source_gap
    # Keep the original video and audio in sync. Move the chart from the separate audio timeline.
    melody = Melody(song, stream_duration(audio, audio_stream), chart_shift=chart_shift,
                    delay_media=not copy_audio)
    title, artist = song.title, song.artist
    song_id = library.id_for(song_key(artist, title))

    preview_from = (song.number("PREVIEWSTART") + chart_shift if song.tags.get("PREVIEWSTART")
                    else melody.media_seconds * 0.3)
    normal = melody.pick_window(preview_from, 25.0)
    micro = melody.pick_window(preview_from, 6.0)
    medley = {"Normal": normal, "Micro": micro}
    medley_seconds = {k: (melody.sentence_start(s), melody.seconds(melody.sentences[e][-1]["end"]))
                      for k, (s, e) in medley.items()}
    preview_length = min(PREVIEW_SECONDS, melody.media_seconds)
    preview_start = max(0.0, min(melody.sentence_start(normal[0]) - 1.0,
                                 melody.media_seconds - preview_length))

    out = library.folder(song_id)
    out.mkdir(parents=True, exist_ok=True)
    melody_xml = melody.to_xml(title, artist, medley)

    def stamp_of(path):
        if path is None:
            return None
        st = path.stat()
        return [str(path), st.st_size, int(st.st_mtime)]

    want = {"version": CACHE_VERSION, "audio": stamp_of(audio), "video": stamp_of(video),
            "cover": stamp_of(song.cover_file()), "background": stamp_of(song.background_file()),
            "offset": round(melody.offset, 4), "preview": round(preview_start, 3),
             "videogap": video_gap, "chart_shift": chart_shift}
    loop_video = False
    if video is not None and video_audio is None:
        clip = stream_duration(video, video_stream) - max(0.0, video_gap)
        loop_video = clip < melody.media_seconds - 5.0
        if loop_video:
            want["video_loop"] = True   # only set when used, so cached full-length videos stay valid
            print(f"  note: the video ({clip:.0f} s) is shorter than the song, it is looped")
    stamp = out / "media.json"
    have = json.loads(stamp.read_text(encoding="utf-8")) if stamp.exists() else {}
    previous_preview_size = have.pop("preview_size", None)
    check_cached_audio = have.pop("audio_true_peak_limit", None) != AUDIO_TRUE_PEAK_LIMIT
    encode_media = (force or have != want
                    or any(not (out / name).is_file() for name in ("video.mp4", "image.jpg", "cover.jpg")))
    encode_audio_preview = encode_media or not (out / "audiopreview.mp4").is_file()
    encode_video_preview = (encode_audio_preview or previous_preview_size != list(PREVIEW_SIZE)
                            or not (out / "preview.mp4").is_file())
    if encode_video_preview or check_cached_audio:
        origin = "video" if video_audio is not None else "separate file"
        audio_mode = "copy AAC" if copy_audio else "encode AAC at 256 kbit/s"
        if encode_media:
            print(f"  preparing {artist} - {title}; audio from {origin} ({audio_mode}) ...", flush=True)
        elif encode_video_preview:
            print(f"  updating preview for {artist} - {title} ...", flush=True)
        with TemporaryDirectory(dir=out) as temp:
            staged = Path(temp)
            full_video = out / "video.mp4"
            if encode_media:
                full_video = staged / "video.mp4"
                encode_video(song, melody, audio, video, video_stream, full_video,
                             copy_audio=copy_audio, video_gap=video_gap, loop_video=loop_video)
                encode_cover(song, 1080, staged / "image.jpg")
                encode_cover(song, 256, staged / "cover.jpg")
            if encode_media or check_cached_audio:
                full_video = ensure_audio_headroom(full_video, staged / "video.mp4")
            if encode_video_preview:
                audio_preview = staged / "audiopreview.mp4" if encode_audio_preview else None
                encode_previews(full_video, preview_start, preview_length, staged / "preview.mp4", audio_preview)
            for name in ("preview.mp4", "audiopreview.mp4"):
                target = staged / name
                if target.is_file() or check_cached_audio:
                    ensure_audio_headroom(target if target.is_file() else out / name, target)
            for asset in staged.iterdir():
                os.replace(asset, out / asset.name)
        stamp.write_text(json.dumps(dict(want, preview_size=list(PREVIEW_SIZE),
                                         audio_true_peak_limit=AUDIO_TRUE_PEAK_LIMIT), indent=2), encoding="utf-8")

    output_video = probe_stream(out / "video.mp4", "V:0", count_packets=True)
    frame_rate = f'{float(Fraction(output_video["r_frame_rate"])):.6f}'.rstrip("0").rstrip(".")
    year = song.tags.get("YEAR", "")[:4]
    info = {
        "cache_version": CACHE_VERSION, "id": song_id, "title": title, "artist": artist,
        "year": year if re.fullmatch(r"\d{4}", year) else "2000",
        "language": LANGUAGES.get(song.tags.get("LANGUAGE", "").split(",")[0].strip().lower(), "EN"),
        "genre": song.tags.get("GENRE") or "Pop",
        "tempo": melody.tempo, "media_seconds": melody.media_seconds, "preview_start": preview_start,
        "medley_seconds": medley_seconds, "frames": int(output_video["nb_read_packets"]),
        "video_size": [output_video["width"], output_video["height"]], "frame_rate": frame_rate,
    }
    (out / "melody_1.xml").write_bytes(melody_xml)
    (out / "song.json").write_text(json.dumps(info, indent=2, ensure_ascii=False), encoding="utf-8")
    library.songs[str(song_id)] = {"key": song_key(artist, title), "artist": artist, "title": title,
                                   "source": str(Path(txt).resolve())}
    library.save()
    print(f"  ok {song_id}: {artist} - {title} (tempo {melody.tempo}, {len(melody.sentences)} lines, "
          f"{sum(len(s) for s in melody.sentences)} notes, preview at {preview_start:.1f} s)")
    return song_id


# ---------------------------------------------------------------- pack

def shelf_cover(folder):
    # Existing imports already contain a 1080 px image. Only the shelf page
    # needs a new encode, so the song and its previews can stay cached.
    image = folder / "image.jpg"
    cover = folder / f"cover-{COVER_PAGE_SIZE}.jpg"
    if cover.is_file() and cover.stat().st_mtime_ns >= image.stat().st_mtime_ns:
        return cover, COVER_PAGE_SIZE
    if not shutil.which("ffmpeg"):
        print(f"  warning: FFmpeg unavailable, using the existing 256 px cover for {folder.name}")
        return folder / "cover.jpg", 256

    with TemporaryDirectory(dir=folder) as temp:
        staged = Path(temp) / cover.name
        ffmpeg(["-i", str(image), "-frames:v", "1",
                "-vf", f"scale={COVER_PAGE_SIZE}:{COVER_PAGE_SIZE}:flags=lanczos,format=yuvj420p",
                "-q:v", "2", str(staged)], "shelf cover")
        os.replace(staged, cover)
    return cover, COVER_PAGE_SIZE


def empty_catalog(root):
    return (f'<?xml version="1.0" encoding="UTF-8"?>\r\n'
            f'<{root} xmlns="http://www.singstargame.com">\r\n</{root}>\r\n').encode("utf-8")


def write_pack(base_pack, output, library, imports_only=False):
    base_pack, output = Path(base_pack), Path(output)
    if not base_pack.is_file():
        raise SystemExit(f"error: game pack not found: {base_pack}")
    if imports_only and output.name.lower() != "pack0.psarc":
        raise SystemExit("error: --imports-only requires --out pointing to a separate Pack0.psarc")
    if output.exists() and (output.samefile(base_pack) or
                            (imports_only and DEFAULT_BASE.is_file() and output.samefile(DEFAULT_BASE))):
        raise SystemExit(f"error: refusing to overwrite the game's original pack: {output}")

    songs = []
    for song_id in sorted(library.songs, key=int):
        info = library.info(song_id)
        if info is None:
            entry = library.songs[song_id]
            print(f"  warning: {song_id} ({entry.get('artist', entry.get('key'))}) is not converted yet, "
                  "left out; run add on its folder again")
            continue
        songs.append(info)

    base = psarc.Psarc(base_pack)
    with base.file:
        def read(name):
            return base.read_entry(base.files[EXPORT + name])

        config_xml = read("config.xml")
        if imports_only:
            songs_xml = empty_catalog("SONG_SET")
            acts_xml = empty_catalog("ACT_SET")
            covers_xml = empty_catalog("TPAGE_BIT_SET")
            melodies = []
            page_count = 0
            extra_catalog = [(EXPORT + name, read(name)) for name in ("songlists_1.xml", "credits.xml")]
        else:
            songs_xml = read("songs_1_0.xml")
            acts_xml = read("acts_1_0.xml")
            covers_xml = read("covers.xml")
            melodies = read_melody_cache(read("melodies_1.chc"))
            page_count = sum(1 for n in base.files if n.startswith(EXPORT + "textures/"))
            extra_catalog = []

    acts = {m.group(2).lower(): int(m.group(1)) for m in
            re.finditer(r'<ACT ID="(\d+)">\s*<NAME>([^<]*)</NAME>', acts_xml.decode("utf-8"))}
    files, song_snippets, act_snippets, cover_snippets = [], [], [], []
    for index, info in enumerate(songs):
        name = escape(info["artist"]).lower()
        act_id = acts.get(name)
        if act_id is None:
            act_id = acts[name] = info["id"]
            act_snippets.append(f'  <ACT ID="{act_id}">\r\n    <NAME>{escape(info["artist"])}</NAME>\r\n'
                                f'    <NAME_KEY>{escape(key_of(info["artist"]))}</NAME_KEY>\r\n  </ACT>')
        song_snippets.append(song_xml(info, act_id))
        page = f"page_{page_count + index}"
        folder = library.folder(info["id"])
        cover, size = shelf_cover(folder)
        cover_snippets.append(f'  <TPAGE_BIT NAME="cover_{info["id"]}" TEXTURE="{page}" U="0" V="0" '
                              f'WIDTH="{size}" HEIGHT="{size}" />')
        melodies.append((info["id"], (folder / "melody_1.xml").read_bytes()))
        for media in MEDIA_FILES[:-1]:
            files.append((f'{EXPORT}{info["id"]}/{media}', folder / media))
        files.append((f"{EXPORT}textures/{page}.jpg", cover))

    if song_snippets:
        songs_xml = insert_before(songs_xml, "</SONG_SET>", "\r\n".join(song_snippets))
        covers_xml = insert_before(covers_xml, "</TPAGE_BIT_SET>", "\r\n".join(cover_snippets))
    if act_snippets:
        acts_xml = insert_before(acts_xml, "</ACT_SET>", "\r\n".join(act_snippets))
    stamp = datetime.datetime.now().strftime("%Y-%m-%dT%H:%M:%S")
    config_xml = re.sub(rb'TIMESTAMP="[^"]*"', f'TIMESTAMP="{stamp}"'.encode(), config_xml, count=1)

    catalog = [
        (EXPORT + "acts_1_0.xml", acts_xml),
        (EXPORT + "config.xml", config_xml),
        (EXPORT + "covers.xml", covers_xml),
        (EXPORT + "melodies_1.chc", build_melody_cache(melodies)),
        (EXPORT + "songs_1_0.xml", songs_xml),
    ] + extra_catalog
    output.parent.mkdir(parents=True, exist_ok=True)
    if not songs and not imports_only:
        if output.exists():
            try:
                output.unlink()
            except PermissionError:
                raise SystemExit(f"error: {output} is locked; close the game and run again") from None
        print(f"no imported songs, {output.name} removed")
        return
    with TemporaryDirectory(dir=output.parent) as temp:
        tmp = Path(temp) / output.name
        psarc.write_psarc(tmp, catalog + files)
        try:
            os.replace(tmp, output)
        except PermissionError:
            raise SystemExit(f"error: {output} is locked; close the game and run again") from None
    print(f"wrote {output} ({output.stat().st_size / 1e6:.1f} MB, {len(songs)} imported song(s))")


# ---------------------------------------------------------------- commands

def check_tools():
    missing = [tool for tool in ("ffmpeg", "ffprobe") if shutil.which(tool) is None]
    if missing:
        raise SystemExit(f"error: {', '.join(missing)} not found on PATH (winget install Gyan.FFmpeg)")


def cmd_add(args, paths):
    check_tools()
    library = Library(args.library)
    txts = find_songs(join_split_paths(paths))
    failed = []
    for number, txt in enumerate(txts, 1):
        print(f"[{number}/{len(txts)}] {txt.parent.name}", flush=True)
        try:
            song_id = convert(txt, library, force=args.force)
            # The host reads song folders directly, so the shelf cover belongs in the folder too.
            shelf_cover(library.folder(song_id))
        except SongError as e:
            print(f"  skipped: {e}")
            failed.append((txt, str(e)))
        except KeyboardInterrupt:
            raise
        except Exception as e:  # keep going with the other songs, but show where it broke
            print(f"  skipped: unexpected {type(e).__name__}: {e}")
            traceback.print_exc(limit=3)
            failed.append((txt, f"{type(e).__name__}: {e}"))
    if not args.no_pack:
        write_pack(args.base, args.out, library, imports_only=args.imports_only)
    if failed:
        print(f"\n{len(failed)} of {len(txts)} song(s) skipped:")
        for txt, reason in failed:
            print(f"  {txt.parent.name}: {reason}")
        return 1
    return 0


def cmd_build(args, paths):
    # Old form: build <Pack0.psarc> <Pack1.psarc> <song> ...
    packs = [p for p in paths if p.lower().endswith(".psarc")]
    songs = [p for p in paths if not p.lower().endswith(".psarc")]
    if len(packs) >= 1:
        args.base = packs[0]
    if len(packs) >= 2:
        args.out = packs[1]
    if songs:
        return cmd_add(args, songs)
    write_pack(args.base, args.out, Library(args.library), imports_only=args.imports_only)
    return 0


def cmd_list(args, _):
    library = Library(args.library)
    if not library.songs:
        print("no imported songs")
    for song_id in sorted(library.songs, key=int):
        entry = library.songs[song_id]
        state = "ok" if library.info(song_id) else "not converted"
        print(f"{song_id}  {entry.get('artist', '?')} - {entry.get('title', entry.get('key'))}  [{state}]"
              f"  {entry.get('source', '')}")
    return 0


def cmd_remove(args, names):
    library = Library(args.library)
    removed = 0
    for name in names:
        wanted = name.strip().lower()
        hits = [i for i, e in library.songs.items()
                if wanted == i or wanted == e.get("key") or wanted in e.get("key", "")]
        if len(hits) != 1:
            print(f"  {name}: {'no' if not hits else 'several'} matching song(s), nothing removed")
            continue
        song_id = hits[0]
        shutil.rmtree(library.folder(song_id), ignore_errors=True)
        print(f"  removed {song_id}: {library.songs.pop(song_id).get('key')}")
        removed += 1
    library.save()
    if removed and not args.no_pack:
        write_pack(args.base, args.out, library, imports_only=args.imports_only)
    return 0


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=("add", "build", "list", "remove"))
    parser.add_argument("paths", nargs="*", help="song folders, song .txt files or library folders")
    parser.add_argument("--base", default=str(DEFAULT_BASE), help="the game's Pack0.psarc")
    parser.add_argument("--out", default=str(DEFAULT_OUTPUT), help="the pack to write")
    parser.add_argument("--imports-only", action="store_true", help="write a standalone Pack0.psarc with only imports")
    parser.add_argument("--library", default=str(DEFAULT_LIBRARY), help="where converted songs are kept")
    parser.add_argument("--force", action="store_true", help="re-encode media even if cached")
    parser.add_argument("--no-pack", action="store_true", help="convert only, do not write the pack")
    args, extra = parser.parse_known_args(argv[1:])
    paths = args.paths + extra
    if args.command in ("add", "remove") and not paths:
        parser.error(f"{args.command} needs at least one song")
    command = {"add": cmd_add, "build": cmd_build, "list": cmd_list, "remove": cmd_remove}[args.command]
    return command(args, paths)


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv))
    except KeyboardInterrupt:
        sys.exit(130)
