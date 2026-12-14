"""SingNova launcher core: recognises a PS4 dump, prepares it and starts the host.

No game data ships with SingNova. Everything game-specific (the patched eboot.bin, the 4K UI
assets, the game folder without songs) is built on the user's machine from the user's own dump,
with the tools in ../tools. The GUI (singnova.py) and the command line both use this module.

    python singnova_core.py setup <dump folder> [--data DIR] [--fonts DIR] [--art DIR]
    python singnova_core.py launch CUSA00501 [--data DIR]
    python singnova_core.py check
"""

from __future__ import annotations

import argparse
import contextlib
import ctypes
import hashlib
import importlib.util
import io
import json
import os
import shutil
import struct
import subprocess
import sys
import threading
import time
import urllib.request
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

APP_NAME = "SingNova"
VERSION = "1.0.0"
HOST_NAME = "SingNovaHost.exe"
DATA_FOLDER = "SingNova-Data"
CREATE_NO_WINDOW = 0x08000000

VC_REDIST_URL = "https://aka.ms/vs/17/release/vc_redist.x64.exe"
FFMPEG_URL = "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip"


# ------------------------------------------------------------------ supported games

@dataclass(frozen=True)
class Title:
    id: str
    name: str
    short: str
    eboot_size: int
    eboot_sha256: str
    overlay: str  # folder next to the host that the host loads as native 4K overlay


TITLES = {
    "CUSA00501": Title("CUSA00501", "SingStar Ultimate Party", "Ultimate Party", 6275060,
                       "7dfb0cdde7cc248b1ec025535bb948b36a2b16b4e47a99676e8a92879d855da9", "native-4k"),
    "CUSA08824": Title("CUSA08824", "SingStar Celebration", "Celebration", 8080957,
                       "114500b56cdf5d55ffcb786fad143c3a816d62d021d951cb2e2e8a1b910ee058",
                       "native-4k-celebration"),
}

# Console languages of the runtime (shadPS4 system parameter values) with PSN language codes.
LANGUAGES = [
    (4, "Deutsch", "de"), (1, "English (US)", "en"), (18, "English (UK)", "en-GB"),
    (2, "Français", "fr"), (22, "Français (Canada)", "fr-CA"), (3, "Español", "es"),
    (20, "Español (Latinoamérica)", "es-LA"), (5, "Italiano", "it"), (6, "Nederlands", "nl"),
    (7, "Português", "pt"), (17, "Português (Brasil)", "pt-BR"), (16, "Polski", "pl"),
    (13, "Svenska", "sv"), (14, "Dansk", "da"), (12, "Suomi", "fi"), (15, "Norsk", "no"),
    (8, "Русский", "ru"), (19, "Türkçe", "tr"), (25, "Ελληνικά", "el"), (23, "Čeština", "cs"),
    (24, "Magyar", "hu"), (26, "Română", "ro"), (30, "Українська", "uk"), (21, "العربية", "ar"),
    (0, "日本語", "ja"), (9, "한국어", "ko"), (11, "简体中文", "zh-Hans"), (10, "繁體中文", "zh-Hant"),
]

# Window sizes offered in the settings. The game always renders at the chosen render
# resolution; the window or the screen is only the output.
WINDOW_SIZES = [(1280, 720), (1600, 900), (1920, 1080), (2560, 1440), (3840, 2160)]
DISPLAY_MODES = {"windowed": "Windowed", "borderless": "Fullscreen (Borderless)", "fullscreen": "Fullscreen"}
RENDER_MODES = {"4k": None, "1080p": (1920, 1080), "720p": (1280, 720)}
FRAME_RATES = (60, 120)


# ------------------------------------------------------------------ paths

def frozen():
    return getattr(sys, "frozen", False)


def bundle_dir() -> Path:
    """Folder with tools/, assets/ and hosts/: the PyInstaller bundle or the source tree."""
    if frozen():
        return Path(sys._MEIPASS)  # noqa: SLF001
    return Path(__file__).resolve().parents[1]


def bundled_art() -> Path:
    return bundle_dir() / "assets"


def tools_dir() -> Path:
    return bundle_dir() / "tools"


def bundled_host(title_id: str) -> Path:
    if frozen():
        return bundle_dir() / "hosts" / title_id / HOST_NAME
    # Source tree: build-launcher.ps1 stages the hosts here.
    return Path(__file__).resolve().parent / "build" / "stage" / "hosts" / title_id / HOST_NAME


def _writable(folder: Path) -> bool:
    try:
        folder.mkdir(parents=True, exist_ok=True)
        probe = folder / ".write-test"
        probe.write_bytes(b"")
        probe.unlink()
        return True
    except OSError:
        return False


def default_data_dir() -> Path:
    if env := os.environ.get("SINGNOVA_DATA"):
        return Path(env)
    if frozen():
        portable = Path(sys.executable).resolve().parent / DATA_FOLDER
        if _writable(portable):
            return portable
        return Path(os.environ.get("LOCALAPPDATA", Path.home())) / APP_NAME
    return Path(__file__).resolve().parent / "build" / "data"


# ------------------------------------------------------------------ settings

def system_language() -> int:
    """Console language matching the Windows display language, English otherwise."""
    name = ""
    if os.name == "nt":
        buffer = ctypes.create_unicode_buffer(85)
        if ctypes.windll.kernel32.GetUserDefaultLocaleName(buffer, len(buffer)):
            name = buffer.value
    name = name or os.environ.get("LANG", "")
    codes = {code.lower(): value for value, _, code in LANGUAGES}
    lowered = name.replace("_", "-").lower()
    region = {"en-gb": 18, "pt-br": 17, "fr-ca": 22}
    if lowered[:5] in region:
        return region[lowered[:5]]
    return codes.get(lowered[:2], 1)


def ui_language() -> str:
    return "de" if system_language() == 4 else "en"


DEFAULT_SETTINGS = {
    "dumps": {},
    "language": None,  # filled from the system on first start
    "display_mode": "borderless",
    "window": [1920, 1080],
    "render": "4k",
    "fps": 120,
    "original_songs": False,
    "songs_dir": "",
    "fonts_dir": "",
    "art_dir": "",
    "logging": False,
    "offline_ui": False,
    "ui_language": "auto",
}


class Settings(dict):
    def __init__(self, data_dir: Path):
        super().__init__(json.loads(json.dumps(DEFAULT_SETTINGS)))
        self.file = data_dir / "settings.json"
        if self.file.is_file():
            try:
                stored = json.loads(self.file.read_text(encoding="utf-8"))
                self.update({k: v for k, v in stored.items() if k in DEFAULT_SETTINGS})
            except (OSError, ValueError):
                pass
        if self.get("language") is None:
            self["language"] = system_language()

    def save(self):
        self.file.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.file.with_suffix(".tmp")
        tmp.write_text(json.dumps(self, indent=2, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, self.file)


# ------------------------------------------------------------------ dumps

class SetupError(Exception):
    pass


def read_param_sfo(path: Path) -> dict:
    data = path.read_bytes()
    if len(data) < 20 or data[:4] != b"\0PSF":
        raise SetupError(f"{path} is not a param.sfo")
    _, keys, values, count = struct.unpack_from("<IIII", data, 4)
    result = {}
    for i in range(count):
        key_off, fmt, length, _, data_off = struct.unpack_from("<HHIII", data, 20 + i * 16)
        key = data[keys + key_off:data.index(b"\0", keys + key_off)].decode("ascii", "replace")
        raw = data[values + data_off:values + data_off + length]
        if fmt == 0x0404:
            result[key] = struct.unpack("<I", raw[:4])[0]
        elif fmt == 0x0204:
            result[key] = raw.split(b"\0", 1)[0].decode("utf-8", "replace")
    return result


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


@dataclass
class Dump:
    path: Path
    title: Title
    has_pack0: bool


def find_dump_root(path: Path) -> Path | None:
    """The extracted game folder: the folder itself, the folder of a chosen file, or a subfolder."""
    path = Path(path)
    if path.is_file():
        path = path.parent
    candidates = [path, path.parent] + ([p for p in sorted(path.iterdir()) if p.is_dir()] if path.is_dir() else [])
    for candidate in candidates:
        if (candidate / "sce_sys" / "param.sfo").is_file() and (candidate / "eboot.bin").is_file():
            return candidate
    return None


def inspect_dump(path) -> Dump:
    root = find_dump_root(Path(path).resolve())
    if root is None:
        raise SetupError("no_dump")
    info = read_param_sfo(root / "sce_sys" / "param.sfo")
    title = TITLES.get(info.get("TITLE_ID", ""))
    if title is None:
        raise SetupError(f"unsupported:{info.get('TITLE_ID', '?')} {info.get('TITLE', '')}".strip())
    if info.get("APP_VER") != "01.00" or info.get("CATEGORY") != "gd":
        raise SetupError(f"version:{info.get('APP_VER', '?')}")
    eboot = root / "eboot.bin"
    if eboot.stat().st_size != title.eboot_size or sha256_file(eboot) != title.eboot_sha256:
        raise SetupError("eboot")
    for required in ("sce_module/libc.prx", "sce_module/libSceFios2.prx", "sce_module/libSceFace.prx", "Data"):
        if not (root / required).exists():
            raise SetupError(f"incomplete:{required}")
    pack0 = root / "Pack0.psarc"
    return Dump(root, title, pack0.exists() and pack0.stat().st_size > 0)


# ------------------------------------------------------------------ dependencies

def system32() -> Path:
    return Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32"


def has_vc_runtime() -> bool:
    if os.name != "nt":
        return True
    needed = ("msvcp140.dll", "vcruntime140.dll", "vcruntime140_1.dll", "msvcp140_atomic_wait.dll")
    return all((system32() / name).is_file() for name in needed)


def has_vulkan() -> bool:
    return os.name != "nt" or (system32() / "vulkan-1.dll").is_file()


def download(url: str, target: Path, progress=None):
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.with_suffix(target.suffix + ".part")
    request = urllib.request.Request(url, headers={"User-Agent": f"{APP_NAME}/{VERSION}"})
    with urllib.request.urlopen(request, timeout=60) as response, partial.open("wb") as output:
        total = int(response.headers.get("Content-Length") or 0)
        done = 0
        while block := response.read(1 << 18):
            output.write(block)
            done += len(block)
            if progress:
                progress(done, total)
    os.replace(partial, target)
    return target


def run_elevated_and_wait(executable: Path, arguments: str) -> int:
    """Start an installer that needs administrator rights (UAC prompt) and wait for it."""
    class ShellExecuteInfo(ctypes.Structure):
        _fields_ = [("cbSize", ctypes.c_ulong), ("fMask", ctypes.c_ulong), ("hwnd", ctypes.c_void_p),
                    ("lpVerb", ctypes.c_wchar_p), ("lpFile", ctypes.c_wchar_p),
                    ("lpParameters", ctypes.c_wchar_p), ("lpDirectory", ctypes.c_wchar_p),
                    ("nShow", ctypes.c_int), ("hInstApp", ctypes.c_void_p), ("lpIDList", ctypes.c_void_p),
                    ("lpClass", ctypes.c_wchar_p), ("hkeyClass", ctypes.c_void_p),
                    ("dwHotKey", ctypes.c_ulong), ("hIcon", ctypes.c_void_p), ("hProcess", ctypes.c_void_p)]

    info = ShellExecuteInfo()
    info.cbSize = ctypes.sizeof(info)
    info.fMask = 0x40  # SEE_MASK_NOCLOSEPROCESS
    info.lpVerb, info.lpFile, info.lpParameters, info.nShow = "runas", str(executable), arguments, 1
    if not ctypes.windll.shell32.ShellExecuteExW(ctypes.byref(info)):
        raise SetupError("elevation")
    ctypes.windll.kernel32.WaitForSingleObject(ctypes.c_void_p(info.hProcess), 0xFFFFFFFF)
    code = ctypes.c_ulong()
    ctypes.windll.kernel32.GetExitCodeProcess(ctypes.c_void_p(info.hProcess), ctypes.byref(code))
    ctypes.windll.kernel32.CloseHandle(ctypes.c_void_p(info.hProcess))
    return code.value


def install_vc_runtime(data_dir: Path, log, progress=None):
    installer = download(VC_REDIST_URL, data_dir / "downloads" / "vc_redist.x64.exe", progress)
    log("Installing the Visual C++ runtime …")
    code = run_elevated_and_wait(installer, "/install /passive /norestart")
    # 0 installed, 1638 newer version present, 3010 reboot required
    if code not in (0, 1638, 3010):
        raise SetupError(f"vcredist:{code}")


def ffmpeg_dir(data_dir: Path) -> Path | None:
    local = data_dir / "tools" / "ffmpeg"
    if (local / "ffmpeg.exe").is_file() and (local / "ffprobe.exe").is_file():
        return local
    if shutil.which("ffmpeg") and shutil.which("ffprobe"):
        return Path(shutil.which("ffmpeg")).parent
    return None


def install_ffmpeg(data_dir: Path, log, progress=None) -> Path:
    archive = download(FFMPEG_URL, data_dir / "downloads" / "ffmpeg-release-essentials.zip", progress)
    target = data_dir / "tools" / "ffmpeg"
    target.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(archive) as bundle:
        for entry in bundle.infolist():
            name = Path(entry.filename).name.lower()
            if name in ("ffmpeg.exe", "ffprobe.exe") and "/bin/" in entry.filename.replace("\\", "/"):
                with bundle.open(entry) as source, (target / name).open("wb") as output:
                    shutil.copyfileobj(source, output)
    archive.unlink(missing_ok=True)
    if not (target / "ffmpeg.exe").is_file():
        raise SetupError("ffmpeg")
    log(f"FFmpeg installed: {target}")
    return target


# ------------------------------------------------------------------ tools from ../tools

class _LineWriter(io.TextIOBase):
    """stdout replacement that hands complete lines to a callback."""

    def __init__(self, callback):
        self.callback, self.buffer = callback, ""

    def write(self, text):
        self.buffer += text
        while "\n" in self.buffer:
            line, self.buffer = self.buffer.split("\n", 1)
            if line.strip():
                self.callback(line.rstrip())
        return len(text)

    def flush(self):
        if self.buffer.strip():
            self.callback(self.buffer.rstrip())
        self.buffer = ""


_tool_lock = threading.Lock()


def load_tool(file_name: str):
    folder = str(tools_dir())
    if folder not in sys.path:
        sys.path.insert(0, folder)
    module_name = "singnova_tool_" + Path(file_name).stem.replace("-", "_")
    if module_name in sys.modules:
        return sys.modules[module_name]
    spec = importlib.util.spec_from_file_location(module_name, tools_dir() / file_name)
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    return module


@contextlib.contextmanager
def captured_output(log):
    writer = _LineWriter(log)
    with _tool_lock, contextlib.redirect_stdout(writer), contextlib.redirect_stderr(writer):
        try:
            yield
        finally:
            writer.flush()


def toolset_fingerprint(*extra: Path | None) -> str:
    """Changes when the overlay tools, the glyph assets or the optional extras change."""
    digest = hashlib.sha256(VERSION.encode())
    roots = [tools_dir(), bundle_dir() / "assets"] + [p for p in extra if p]
    for root in roots:
        if not root.is_dir():
            continue
        for path in sorted(root.rglob("*")):
            if path.is_file() and "__pycache__" not in path.parts:
                stat = path.stat()
                digest.update(f"{path.relative_to(root).as_posix()}:{stat.st_size}".encode())
                if path.suffix.lower() in {".py", ".png", ".svg"}:
                    digest.update(path.read_bytes())
    return digest.hexdigest()[:16]


# ------------------------------------------------------------------ installation

@dataclass
class Installation:
    data_dir: Path
    title: Title

    @property
    def folder(self) -> Path:
        return self.data_dir / "games" / self.title.id

    @property
    def host(self) -> Path:
        return self.folder / HOST_NAME

    @property
    def game(self) -> Path:
        return self.folder / "game"

    @property
    def user(self) -> Path:
        return self.folder / "user"

    @property
    def overlay(self) -> Path:
        return self.folder / self.title.overlay

    @property
    def overlay_off(self) -> Path:
        return self.folder / (self.title.overlay + ".off")

    @property
    def state_file(self) -> Path:
        return self.folder / "install.json"

    def state(self) -> dict:
        try:
            return json.loads(self.state_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def ready(self) -> bool:
        state = self.state()
        return bool(state) and state.get("version") == VERSION and self.host.is_file()


def _same_file(a: Path, b: Path) -> bool:
    try:
        sa, sb = a.stat(), b.stat()
    except OSError:
        return False
    return sa.st_size == sb.st_size and int(sa.st_mtime) == int(sb.st_mtime)


def mirror_game(source: Path, target: Path, log, progress=None):
    """Copy the dump without its song pack (Pack0.psarc), as hard links where possible."""
    files = []
    for path in source.rglob("*"):
        relative = path.relative_to(source)
        top = relative.parts[0]
        if top.startswith(".") or (len(relative.parts) == 1 and top.lower().startswith("pack")
                                   and top.lower().endswith(".psarc")):
            continue
        if path.is_file():
            files.append(relative)
    wanted = set(files)
    if target.is_dir():  # remove files that are no longer in the dump
        for path in sorted(target.rglob("*"), reverse=True):
            relative = path.relative_to(target)
            if path.is_file() and relative not in wanted:
                path.unlink()
    linked = copied = 0
    for number, relative in enumerate(files, 1):
        src, dst = source / relative, target / relative
        if not _same_file(src, dst):
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.unlink(missing_ok=True)
            try:
                os.link(src, dst)
                linked += 1
            except OSError:
                shutil.copy2(src, dst)
                copied += 1
        if progress and number % 50 == 0:
            progress(number / len(files))
    log(f"Game folder: {len(files)} files ({linked} linked, {copied} copied, without Pack0.psarc)")


CONFIG_TEMPLATE = {
    "Audio": {"audio_backend": 0, "openal_hrtf": 0, "openal_main_output_device": "Default Device",
              "openal_mic_device": "Default Device", "openal_output_mode": 0,
              "openal_padSpk_output_device": "Default Device", "sdl_main_output_device": "Default Device",
              "sdl_mic_device": "Default Device", "sdl_padSpk_output_device": "Default Device"},
    "Debug": {"config_version": "11557f2eb60b3b00712c8887c30852de7615d6df", "debug_dump": False,
              "shader_collect": False},
    "GPU": {"copy_gpu_buffers": False, "direct_memory_access_enabled": False, "dump_shaders": False,
            "fast_shader_math": False, "fsr_enabled": False, "full_screen": False,
            "full_screen_mode": "Windowed", "hdr_allowed": False, "inline_fetch_shader": False,
            "internal_screen_height": 720, "internal_screen_width": 1280, "null_gpu": False,
            "patch_shaders": False, "present_mode": "Mailbox", "rcas_attenuation": 250, "rcas_enabled": True,
            "readback_linear_images_enabled": False, "readbacks_mode": 0, "userfaultfd": False,
            "vblank_frequency": 120, "window_height": 720, "window_width": 1280},
    "General": {"addon_install_dir": "", "big_picture_folder_depth": 2, "big_picture_scale": 1000,
                "console_language": 1, "dev_kit_mode": False, "discord_rpc_enabled": False,
                "extra_dmem_in_mbytes": 0, "extra_fmem_in_mbytes": 0, "font_dir": "", "home_dir": "",
                "install_dirs": [], "neo_mode": False, "redzone_patches": False, "show_fps_counter": False,
                "show_splash": False, "sys_modules_dir": "", "trophy_notification_duration": 6.0,
                "trophy_notification_side": "right", "trophy_popup_disabled": False, "volume_slider": 100},
    "Input": {"background_controller_input": False, "camera_id": -1, "cursor_hide_timeout": 5,
              "cursor_state": 1, "default_controller_id": "", "ime_accessibility_enabled": False,
              "ime_url_mail_short_panel": False, "is_circle_enter": False, "motion_controls_enabled": True,
              "special_pad_class": 1, "usb_device_backend": 0, "use_keyboard_as_keyboard": False,
              "use_mice_as_mice": False, "use_special_pad": False, "use_unified_input_config": True},
    "Log": {"append": False, "enable": False, "filter": "", "flush_level": "", "max_skip_duration": 5000,
            "separate": False, "size_limit": 104857600, "skip_duplicate": True, "sync": True,
            "type": "wincolor"},
    "Network": {"connected_to_network": False, "disable_https": False, "enable_device_discovery": False,
                "enable_upnp": True, "p2p_port": 3658, "shad_net_enabled": False,
                "shadnet_server": "srv.shadps4.net:31313", "shadnet_webapi_server": "http://srv.shadps4.net:31315"},
    "Vulkan": {"gpu_id": -1, "pipeline_cache_archived": False, "pipeline_cache_enabled": False,
               "renderdoc_enabled": False, "vkcrash_diagnostic_enabled": False, "vkguest_markers": False,
               "vkhost_markers": False, "vkvalidation_core_enabled": True, "vkvalidation_enabled": False,
               "vkvalidation_gpu_enabled": False, "vkvalidation_sync_enabled": False},
}


def _user_entry(index: int, language_code: str) -> dict:
    return {"np_age": 30, "np_country": "us", "np_date_of_birth": "1994-01-01", "np_language": language_code,
            "player_index": index + 1, "shadnet_email": "", "shadnet_enabled": False, "shadnet_npid": "",
            "shadnet_password": "", "shadnet_token": "", "user_color": index + 1, "user_id": 1000 + index,
            "user_name": "SingNova" if index == 0 else f"SingNova-{index + 1}"}


def prepare_profile(install: Installation, log):
    user = install.user
    # Without home/1000 to 1003 a new profile waits for the "Save Migration" dialog.
    for index in range(4):
        for sub in ("savedata", "trophy", "inputs"):
            (user / "home" / str(1000 + index) / sub).mkdir(parents=True, exist_ok=True)
    if not (user / "config.json").is_file():
        (user / "config.json").write_text(json.dumps(CONFIG_TEMPLATE, indent=2), encoding="utf-8")
    if not (user / "users.json").is_file():
        users = {"Users": {"commit_hash": CONFIG_TEMPLATE["Debug"]["config_version"],
                           "user": [_user_entry(i, "en") for i in range(4)]}}
        (user / "users.json").write_text(json.dumps(users, indent=2), encoding="utf-8")
    log(f"Profile: {user}")


def build_overlay(dump: Dump, target: Path, fonts: Path | None, art: Path | None, log, offline_ui=False):
    """Build the native 4K overlay from the dump with the tools (patched eboot.bin and UI assets)."""
    staging = target.with_name(target.name + ".new")
    shutil.rmtree(staging, ignore_errors=True)
    missing = Path("(not set)")  # the tools skip fonts and art when the folder does not exist
    fonts = fonts if fonts and fonts.is_dir() else missing
    art = art or bundled_art()
    if not art.is_dir():
        raise SetupError(f"HD texture folder missing: {art}")
    eboot = dump.path / "eboot.bin"
    with captured_output(log):
        if dump.title.id == "CUSA00501":
            tool = load_tool("patch-hud-4k.py")
            # The offline UI (no store and community entries) is not yet checked in the game.
            tool.build_runtime_overlay(eboot, staging, fonts, song_video_4k=True, art=art, offline_ui=offline_ui)
        else:
            tool = load_tool("patch-hud-4k-celebration.py")
            tool.build_overlay(eboot, staging, fonts, art)
    for old in (target, target.with_name(target.name + ".off")):
        shutil.rmtree(old, ignore_errors=True)
    os.replace(staging, target)


def console_log(message):
    stream = sys.__stdout__
    if stream:
        stream.write(message + "\n")
        stream.flush()


def setup(data_dir: Path, settings: Settings, dump_path, log=console_log, progress=None, force=False) -> Installation:
    progress = progress or (lambda fraction, text=None: None)
    progress(0.02, "dump")
    dump = inspect_dump(dump_path)
    log(f"{dump.title.name} ({dump.title.id} 01.00) found: {dump.path}")
    settings["dumps"][dump.title.id] = str(dump.path)
    settings.save()
    install = Installation(data_dir, dump.title)
    install.folder.mkdir(parents=True, exist_ok=True)

    progress(0.08, "host")
    host = bundled_host(dump.title.id)
    if not host.is_file():
        raise SetupError(f"host_missing:{host}")
    if not _same_file(host, install.host) or sha256_file(host) != sha256_file(install.host):
        install.host.unlink(missing_ok=True)
        shutil.copy2(host, install.host)
    log(f"Host: {install.host}")

    progress(0.12, "game")
    mirror_game(dump.path, install.game, log, lambda f: progress(0.12 + 0.18 * f, "game"))

    progress(0.32, "overlay")
    fonts = Path(settings["fonts_dir"]) if settings.get("fonts_dir") else None
    art = Path(settings["art_dir"]) if settings.get("art_dir") else bundled_art()
    offline_ui = bool(settings.get("offline_ui"))
    fingerprint = toolset_fingerprint(fonts, art if art != bundled_art() else None) + ("-offline" if offline_ui else "")
    state = install.state()
    overlay_present = install.overlay.is_dir() or install.overlay_off.is_dir()
    if force or not overlay_present or state.get("overlay") != fingerprint or state.get("eboot") != dump.title.eboot_sha256:
        log("Building the native 4K overlay from the dump (this can take a few minutes) …")
        started = time.monotonic()
        build_overlay(dump, install.overlay, fonts, art, log, offline_ui)
        log(f"Native 4K overlay built in {time.monotonic() - started:.0f} s")
    else:
        log("Native 4K overlay is up to date")

    progress(0.92, "profile")
    prepare_profile(install, log)
    state = {"version": VERSION, "dump": str(dump.path), "eboot": dump.title.eboot_sha256,
             "overlay": fingerprint, "time": time.strftime("%Y-%m-%d %H:%M:%S")}
    install.state_file.write_text(json.dumps(state, indent=2), encoding="utf-8")
    progress(1.0, "done")
    log(f"{dump.title.name} is ready.")
    return install


# ------------------------------------------------------------------ settings -> runtime config

def songs_dir(data_dir: Path, settings: Settings) -> Path:
    folder = Path(settings["songs_dir"]) if settings.get("songs_dir") else data_dir / "songs"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def apply_settings(install: Installation, settings: Settings):
    config_file = install.user / "config.json"
    try:
        config = json.loads(config_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        config = json.loads(json.dumps(CONFIG_TEMPLATE))
    gpu = config.setdefault("GPU", {})
    general = config.setdefault("General", {})
    mode = settings.get("display_mode", "borderless")
    gpu["full_screen"] = mode != "windowed"
    gpu["full_screen_mode"] = DISPLAY_MODES.get(mode, "Windowed")
    width, height = settings.get("window") or (1920, 1080)
    gpu["window_width"], gpu["window_height"] = int(width), int(height)
    gpu["vblank_frequency"] = int(settings.get("fps", 120))
    render = RENDER_MODES.get(settings.get("render", "4k"))
    if render:  # without the overlay the game renders at the PS4 resolution set here
        gpu["internal_screen_width"], gpu["internal_screen_height"] = render
    else:  # the host switches to 3840 x 2160 itself when it loads the overlay
        gpu["internal_screen_width"], gpu["internal_screen_height"] = 1280, 720
    general["console_language"] = int(settings.get("language", 1))
    config.setdefault("Log", {})["enable"] = bool(settings.get("logging"))
    config_file.write_text(json.dumps(config, indent=2), encoding="utf-8")

    code = next((c for value, _, c in LANGUAGES if value == general["console_language"]), "en")
    users_file = install.user / "users.json"
    try:
        users = json.loads(users_file.read_text(encoding="utf-8"))
        for entry in users.get("Users", {}).get("user", []):
            entry["np_language"] = code.split("-")[0]
        users_file.write_text(json.dumps(users, indent=2), encoding="utf-8")
    except (OSError, ValueError):
        pass

    # The host loads the overlay folder next to it; renaming it switches native 4K off.
    if settings.get("render", "4k") == "4k":
        if not install.overlay.is_dir() and install.overlay_off.is_dir():
            os.replace(install.overlay_off, install.overlay)
    elif install.overlay.is_dir():
        shutil.rmtree(install.overlay_off, ignore_errors=True)
        os.replace(install.overlay, install.overlay_off)


def launch(data_dir: Path, settings: Settings, title_id: str) -> subprocess.Popen:
    install = Installation(data_dir, TITLES[title_id])
    if not install.ready():
        raise SetupError("not_ready")
    apply_settings(install, settings)
    game = install.game
    dump = Path(settings["dumps"].get(title_id, ""))
    if settings.get("original_songs") and (dump / "Pack0.psarc").is_file():
        game = dump  # the dump with its own songs, plus the song folders as an extra pack
    songs = songs_dir(data_dir, settings)
    output = (install.folder / "host-output.log").open("w", encoding="utf-8", errors="replace")
    flags = CREATE_NO_WINDOW if os.name == "nt" else 0
    with output:
        return subprocess.Popen([str(install.host), "--songs", str(songs), str(game)], cwd=install.folder,
                                stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.STDOUT,
                                creationflags=flags)


# ------------------------------------------------------------------ song import

def import_songs(data_dir: Path, settings: Settings, sources: list[str], log=console_log) -> int:
    ffmpeg = ffmpeg_dir(data_dir)
    if ffmpeg is None:
        raise SetupError("ffmpeg_missing")
    os.environ["PATH"] = str(ffmpeg) + os.pathsep + os.environ.get("PATH", "")
    library = songs_dir(data_dir, settings) / "build"
    with captured_output(log):
        songpack = load_tool("songpack.py")
        try:
            return songpack.main(["songpack", "add", *sources, "--no-pack", "--library", str(library)]) or 0
        except SystemExit as stop:
            return stop.code if isinstance(stop.code, int) else 1


def list_songs(data_dir: Path, settings: Settings) -> list[tuple[str, str, Path]]:
    """(artist, title, folder) for every song folder below the songs folder (up to four levels)."""
    root = songs_dir(data_dir, settings)
    found = []

    def walk(folder: Path, depth: int):
        try:
            entries = sorted(folder.iterdir())
        except OSError:
            return
        if (folder / "song.json").is_file():
            try:
                info = json.loads((folder / "song.json").read_text(encoding="utf-8"))
            except (OSError, ValueError):
                info = {}
            found.append((str(info.get("artist", "")), str(info.get("title", folder.name)), folder))
            return
        if depth < 4:
            for entry in entries:
                if entry.is_dir() and not entry.name.startswith("."):
                    walk(entry, depth + 1)

    walk(root, 0)
    return found


# ------------------------------------------------------------------ hide console windows of tools

if os.name == "nt":
    _Popen = subprocess.Popen

    class _QuietPopen(_Popen):
        def __init__(self, *args, **kwargs):
            kwargs["creationflags"] = kwargs.get("creationflags", 0) | CREATE_NO_WINDOW
            super().__init__(*args, **kwargs)

    subprocess.Popen = _QuietPopen


# ------------------------------------------------------------------ command line

def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=("setup", "launch", "check", "info"))
    parser.add_argument("target", nargs="?", help="dump folder (setup) or title id (launch)")
    parser.add_argument("--data", type=Path, default=None)
    parser.add_argument("--fonts", type=Path)
    parser.add_argument("--art", type=Path)
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args(argv)
    data_dir = args.data or default_data_dir()
    settings = Settings(data_dir)
    if args.fonts:
        settings["fonts_dir"] = str(args.fonts)
    if args.art:
        settings["art_dir"] = str(args.art)
    try:
        if args.command == "check":
            print(f"VC++ runtime: {has_vc_runtime()}  Vulkan: {has_vulkan()}  FFmpeg: {ffmpeg_dir(data_dir)}")
            print(f"Data: {data_dir}")
        elif args.command == "info":
            print(inspect_dump(args.target))
        elif args.command == "setup":
            setup(data_dir, settings, args.target, force=args.force)
        else:
            process = launch(data_dir, settings, args.target)
            print(f"started pid {process.pid}")
    except SetupError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
