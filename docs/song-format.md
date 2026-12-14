# Song format of SingStar Ultimate Party (CUSA00501 01.00)

Findings from extracting the shipped songs with [`tools/psarc.py`](../tools/psarc.py). Song content itself (lyrics, media) stays in the local, git-ignored `analysis/extracted/`.

## Container

All 30 shipped songs live in `Pack0.psarc` (11.7 GB): PSARC 1.4, zlib, 64 KiB blocks, 187 files, case-insensitive paths. Nothing song-related lies loose in `Data/`.

```
FileSystem/Export/
  config.xml            entry point: names every other catalog file below
  songs_1_0.xml         song catalog (SONG_SET)
  acts_1_0.xml          artists (ACT_SET), referenced by SONG/PERFORMED_BY/ACT@ID
  covers.xml            cover atlas: TPAGE_BIT NAME="cover_<id>" TEXTURE="page_<n>" 256x256
  textures/page_<n>.jpg one 256x256 cover per page
  melodies_1.chc        melody cache (see below)
  songlists_1.xml       song subsets, only an empty Root group here
  credits.xml           game credits (HTML in XML)
  <song id>/
    melody_1.xml        notes, lyrics, timing
    video.mp4           full music video: H.264 + AAC, audio and video in one file
    preview.mp4         30 s preview clip, H.264 + AAC (song selection)
    audiopreview.mp4    30 s audio-only preview, AAC
    image.jpg           1080x1080 cover
```

`config.xml` also carries `SONGS/LAYER` (0), an empty `PACK_NAME`, a `TIMESTAMP` and product codes (`PRODUCT_CODE` 00501, `CROSS_TITLE_PRODUCT_CODE` 00011). These look like the hooks for stacking further song packs; not yet tested.

## Song catalog (`songs_1_0.xml`)

Namespace `http://www.singstargame.com`, one `SONG` per song:

| Element | Content |
| --- | --- |
| `SONG@ID`, `@PERFORMANCE_TYPE` | numeric id = folder name; e.g. `FEMALE_SOLO`, `MIXED_GROUP` |
| `TITLE`, `TITLE_KEY` | display title and upper-case sort key |
| `TITLE_PHONEMES/PHONEME_SET@LANG/PHONEME` | phoneme strings per language (DE, EN, ES, ...), presumably for voice commands |
| `PERFORMANCE_NAME`, `_KEY`, `_PHONEMES` | artist name, same pattern |
| `PERFORMED_BY/ACT@ID` | link into `acts_1_0.xml` |
| `TEMPO@BPM`, `@RESOLUTION` | rounded tempo, `Demisemiquaver` |
| `CHORUS@TIME` | seconds |
| `MEDLEYS/TYPE@Start/@End` (`Micro`, `Normal`) | medley windows in seconds |
| `VIDEO` and `VIDEO/TRACK` | `FRAME_COUNT`, `WIDTH`, `HEIGHT`, `FRAME_RATE`, `LENGTH`, `PREVIEWSTART` |
| `MUSIC/TRACK`, `MELODY@REVISION`, `PREV_VIDEO@FOURCC` | revisions, `Stereo`, `avc1` |
| `INFO` | `GENRE`, `GAMEPLAY` (`Singing`, `Duet`), `RELEASE_DATE`, `VOXLANGUAGE`, age ratings |
| `SOLO`, `DUET/PLAYER`, `RAP/PLAYER/USE` | singer names per part, duet and rap settings |
| `SHORT_VER`, `ORIG_GAMEVER`, `CREDITS` | flags, origin title, credit text |

No hashes, signatures or checksums appear anywhere in the catalog.

## Melody (`melody_1.xml`)

Root `MELODY` with `Tempo` (BPM, two decimals), `Resolution="Demisemiquaver"`, `FixedTempo`, `Version`, `Duet`.

**Timing:** a `Duration` unit is a 32nd note, one eighth of a beat: `seconds = units * 60 / Tempo / 8`. Notes are back to back with no absolute times, so the sum of all durations is the song length. For song 32544 that gives 249.4 s against 249.43 s of `video.mp4`; the first sung note starts after a leading rest.

```
MELODY
  TRACK Name="Player1" Artist=...          (solo: header only, sentences follow at root level)
  SENTENCE Singer="Solo 1|Solo 2|Group" Part="Verse|Chorus"    one lyric line
    NOTE MidiNote="60" Duration="8" Lyric="..." [Bonus="Yes"]
    NOTE MidiNote="0"  Duration="24" Lyric=""                  rest
    LABEL Name="Bar Marker|Short End" ...                       optional
    MARKER_S Type="PTM"                                         optional, sentence marker
    NOTE ... > MARKER_N Type="MedleyNormalBegin" Delay="16"     medley boundaries inside a note
```

- `MidiNote` is the MIDI pitch (0 = rest, which always has an empty lyric). Song 32544 spans 52 to 67.
- `Bonus="Yes"` marks the golden notes.
- **Duets** (`Duet="Yes"`, version 4): two `TRACK` elements `Player1`/`Player2`, each holding its own `SENTENCE` list.
- Unclear so far: the exact meaning of `MARKER_S Type="PTM"` (pass-the-mic point is a guess), of the `LABEL` delays, and whether `Version` 1 and 4 differ beyond the duet layout.

## Melody cache (`melodies_1.chc`)

Little-endian: `u32 count`, then `count` entries of `u32 song id, u32 offset, u32 packed size, u32 xml size`, then the data. Each blob is the song's `melody_1.xml` compressed with zlib. All 30 blobs decompress to files byte-identical to the XMLs in the song folders. The cache can therefore be regenerated from the XMLs.

## How the game finds songs

At boot the eboot tries `/app0/Pack0.psarc`, `Pack1.psarc`, ... in order until one is missing (`FUN_012eeaf0`, format `%sPack%d%s`). It mounts each with the game's own `libSceFios2` (`sceFiosArchiveMountSync`) at `FileSystem/Export/`, then reads `config.xml` once from the merged view (`FUN_012ee8a0` → `FUN_012ed090`, `orbis/PackageEnumerator.cpp`). The store path (`/download0/`, online catalogue, entitlements, `scee-drm-signature`) is a separate, server-bound route.

## Importing UltraStar songs

[`tools/songpack.py`](../tools/songpack.py) turns UltraStar songs into `Pack1.psarc`:

```powershell
python port/tools/songpack.py add 'C:\path\to\Artist - Title'      # a song folder, a .txt or a whole library folder
python port/tools/songpack.py list                                 # imported songs
python port/tools/songpack.py remove 90002                         # by id or name
python port/tools/songpack.py build                                # rebuild the pack from the library
```

- With `--no-pack`, `add` only converts. The Windows host then serves `songs/build` itself as a virtual pack (`--songs`, see the port README), so no pack needs to be built. `add` also writes the 512 px shelf cover `cover-512.jpg` into the song folder.
- Every run writes a pack with all imported songs, not only the ones just given. Converted songs stay in `songs/build/<id>/` (repository, git-ignored) with a `song.json`, so a rebuild needs neither the sources nor a new encode; `songs/build/library.json` keeps ids stable (key: artist and title).
- Robustness: paths split by the shell at spaces are joined again; library folders are searched recursively; a folder with several `.txt` files uses the one named like the folder; missing or misnamed `#MP3`/`#VIDEO`/`#COVER` files fall back to files found by extension; encodings UTF-8, UTF-16 and CP1252; duets import the first singer; a broken song is skipped and listed at the end, the others still go into the pack; the pack is written to a temporary file and swapped in, with a clear message if the game still holds it open.
- The old form `build <Pack0.psarc> <Pack1.psarc> <song> ...` still works.
- The pack holds a full catalog (the 30 original songs plus the new ones: `songs_1_0.xml`, `acts_1_0.xml`, `covers.xml`, `melodies_1.chc`, `config.xml` with a fresh `TIMESTAMP`) and the new song folders plus one cover page each. Original media stay in `Pack0.psarc`.
- `dumps/CUSA00501-mods/` is the runtime's per-file overlay over `/app0`, so the dump itself stays untouched.
- Timing: `Tempo = BPM / 2` makes one UltraStar beat exactly one 32nd unit. If the video provides the audio, `#VIDEOGAP` shifts the chart to the video's timeline. When copying AAC, the media timestamps are preserved and notes are rounded to the closest grid position. When encoding audio, the media can be delayed by up to one grid unit to match the chart.
- Pitch: `MidiNote = UltraStar pitch + 60`. `*` and `G` become `Bonus="Yes"`. Lines become sentences, each opening with a rest; the gap between lines is split at the UltraStar line-break beat.
- No single note or rest is longer than 768 units (the shipped melodies stay below 960). Longer pauses, such as a long intro or outro, become sentences that hold only a rest, as the shipped instrumental breaks do.
- Lyrics follow the shipped convention: no spaces, `-` appended when the word continues, held notes (`~`) as a lone `-`.
- A video clearly shorter than the song (a loop clip) is repeated for the whole song.
- Media: `video.mp4` uses H.264 up to 3840 × 2160. The importer can copy compatible H.264 from the original video with its frame rate, or encode at 25 fps. It takes audio from the video when available, with `#MP3`/`#AUDIO` as a fallback. It copies existing AAC when possible and encodes other audio to AAC at 256 kbit/s, 48 kHz stereo. The two 30-second previews have fades and use the same encoding settings. The importer measures decoded true peaks in the song and both previews, including cached imports when added again. Above −1 dBTP it lowers the audio gain, re-encodes the AAC and checks the result, copying the video stream. Without video, the importer uses the cover, background or a black frame. The Windows host needs the expanded song-video buffer supplied by the current build for 4K playback.
- Video preview: `preview.mp4` is 1808 × 988 at 25 fps (H.264 High Level 4.0). This matches the 904 × 494 visible song-details area at twice the UI scale. Adding an already-converted song again updates a cached low-resolution preview without having to recreate the full song video or the audio-only preview.
- Covers: `image.jpg` is 1080 × 1080. The pack builder uses this image to generate a 512 × 512 shelf cover with FFmpeg. If FFmpeg is unavailable, it uses an existing 512 × 512 cover or the cached 256 × 256 cover.
- Medley windows (Normal about 25 s, Micro about 6 s) and the preview start at the first line after `#PREVIEWSTART` or 30 % of the song.
- Not yet supported: real duets (only the first singer is imported), phonemes for voice control (a placeholder is written), pass-the-mic markers.
