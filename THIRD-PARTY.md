# Third-party components

| Component | Use | License |
| --- | --- | --- |
| [shadPS4](https://github.com/shadps4-emu/shadPS4) v0.21.0 and its submodules | PS4 runtime of the host (loader, system libraries, Vulkan renderer). Fetched at build time, changed by `patches/`. | GPL-2.0-or-later (submodules: see the shadPS4 repository) |
| [Input Prompts 1.5](https://kenney.nl/assets/input-prompts) by Kenney | Xbox button glyphs in `assets/xbox-glyphs` | CC0 1.0 |
| [Python](https://www.python.org/), [NumPy](https://numpy.org/), [Pillow](https://python-pillow.github.io/), [PyInstaller](https://pyinstaller.org/) | Launcher and overlay tools, bundled into `SingNova.exe` | PSF-2.0, BSD-3-Clause, MIT-CMU, GPL-2.0 with bootloader exception |
| [FFmpeg](https://ffmpeg.org/) essentials build from [gyan.dev](https://www.gyan.dev/ffmpeg/builds/) | Song import, downloaded by the launcher on demand, not part of the release | GPL-3.0 |
| Microsoft Visual C++ Redistributable | Runtime of the host, installed from microsoft.com on demand | Microsoft license terms |
