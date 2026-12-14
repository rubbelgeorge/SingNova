# SingNova

SingNova runs your own copy of **SingStar Ultimate Party** and **SingStar Celebration** for PS4 natively on Windows: in native 4K, at up to 120 FPS, with your own song library.

SingNova contains **no game data**. You need an extracted dump of a game you own. The launcher builds everything game-specific on your PC from that dump, like a console emulator.

*Deutsch weiter unten.*

## What you get

- Native 3840 × 2160 rendering of the game and its UI (patched render path, sharp HUD)
- 60 or 120 FPS
- Direct start into the song list, Xbox button glyphs
- Songs straight from folders: every folder with a `song.json` shows up in the game
- UltraStar import (`.txt` plus audio/video) right in the launcher
- Window, borderless or exclusive fullscreen, console language

## Supported dumps

| Game | Title ID | Version |
| --- | --- | --- |
| SingStar Ultimate Party | CUSA00501 | 01.00 |
| SingStar Celebration | CUSA08824 | 01.00 |

The dump must be the extracted base game (folder with `eboot.bin`, `sce_sys/param.sfo`, `sce_module/`, `Data/`). The launcher checks the `eboot.bin` checksum. A dump without `Pack0.psarc` works: the games then only show your own songs.

## Using the launcher

1. Download `SingNova.exe` from the [releases](../../releases) and put it into a folder of its own, for example `D:\Games\SingNova`.
2. Start it. If the Microsoft Visual C++ runtime is missing, the launcher offers to install it.
3. Under **Games**, choose your dump folder. SingNova detects the game, copies the game folder without its song pack (as hard links where possible), builds the 4K overlay from your `eboot.bin` and UI files and creates a profile. This takes under a minute.
4. Press **Play**.

All data lives in `SingNova-Data` next to the EXE (or in `%LOCALAPPDATA%\SingNova` if that folder is not writable):

```
SingNova-Data/
  settings.json        launcher settings
  songs/               default song folder
  games/CUSA00501/     host, game folder, 4K overlay, profile (saves, config.json)
  games/CUSA08824/
  tools/ffmpeg/        downloaded on demand for the song import
```

### Settings

| Setting | Effect |
| --- | --- |
| Resolution | Native 4K (patched game, recommended), or the unpatched game at 1080p/720p |
| Screen | Window, borderless fullscreen, exclusive fullscreen; window size |
| Frame rate | 60 or 120 FPS (VBlank rate) |
| Language | Console language the game uses |
| Song folder | Any folder; every subfolder with a `song.json` (up to four levels deep) is a song |
| Original songs | Use the dump's `Pack0.psarc` in addition to the song folder |
| Graphik fonts, HD textures | Optional folders that are built into the 4K overlay if you have them |

### Songs

**Songs → Import UltraStar songs** converts a song folder or a whole library. The first import downloads FFmpeg (essentials build from gyan.dev). Converted songs land in `songs/build/<id>/`. See [docs/song-format.md](docs/song-format.md) for the format.

## Building from source

Windows with Visual Studio 2022 (x64 C++ tools, Windows SDK), Git and Python 3.11 or newer.

1. **Host** (the runtime that loads the game, based on [shadPS4](https://github.com/shadps4-emu/shadPS4) v0.21.0):
   ```powershell
   # LLVM 23.1.4 for Windows x64 unpacked so that clang-cl.exe is in .deps\llvm\bin
   git clone --branch v.0.21.0 --recurse-submodules https://github.com/shadps4-emu/shadPS4.git .deps/shadPS4
   .\build.ps1                                     # applies patches\*.patch and builds out\bin
   python tools\build-performance.py --no-probes   # release host without timing probes: out\no-probes
   ```
   Run `build-performance.py` from a Visual Studio developer shell with LLVM on the `PATH`.
2. **Launcher**:
   ```powershell
   .\launcher\build-launcher.ps1                   # creates launcher\build\dist\SingNova.exe
   ```
   The script creates a virtual environment with numpy, Pillow and PyInstaller and bundles the host from `out\no-probes`.

The launcher also runs from source: `python launcher\singnova.py` (needs numpy and Pillow, and the host staged by `build-launcher.ps1`). The command line form `python launcher\singnova.py setup <dump>` and `... launch CUSA00501` does the same without a window.

### Repository layout

| Path | Content |
| --- | --- |
| `src/`, `cmake/` | Host code added to the shadPS4 runtime (song folders, native 4K, scoring, device service) |
| `patches/` | Changes to shadPS4 v0.21.0, applied in order by `build.ps1` |
| `tools/` | Overlay builders (4K render path patch, UI assets, fonts, textures) and `songpack.py` |
| `assets/xbox-glyphs/` | Xbox button glyphs by Kenney (CC0) |
| `launcher/` | The SingNova launcher |

## Legal

SingNova is a fan project. It is not affiliated with or endorsed by Sony Interactive Entertainment. SingStar and PlayStation are trademarks of Sony Interactive Entertainment. This repository and its releases contain no game code, game assets or songs. Use SingNova only with games you own.

SingNova is licensed under the GNU General Public License v2.0 or later, see [LICENSE](LICENSE). Third-party components are listed in [THIRD-PARTY.md](THIRD-PARTY.md).

---

## Deutsch

SingNova startet deine eigene Kopie von **SingStar Ultimate Party** und **SingStar Celebration** (PS4) direkt unter Windows: in nativem 4K, mit bis zu 120 FPS und mit eigenen Songs. Es werden **keine Spieldaten** mitgeliefert. Du brauchst den entpackten Dump eines Spiels, das du besitzt (Version 01.00). Der Launcher erzeugt daraus auf deinem PC alles Spielspezifische.

1. `SingNova.exe` aus den [Releases](../../releases) in einen eigenen Ordner legen und starten.
2. Unter **Spiele** den Dump-Ordner wählen. SingNova erkennt das Spiel, legt den Spielordner ohne Songpaket an, baut das 4K-Overlay und ein Profil.
3. **Spielen** drücken.

Unter **Einstellungen**: Auflösung (4K nativ oder Original), Fenster/Vollbild, Fenstergröße, 60/120 FPS, Sprache, Songordner. Unter **Songs** lassen sich UltraStar-Songs importieren, FFmpeg wird dafür bei Bedarf heruntergeladen. Fehlt die Visual C++ Runtime, bietet der Launcher die Installation an.
