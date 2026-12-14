"""SingNova launcher (GUI). Prepares the user's own PS4 dumps and starts them with the SingNova host."""

from __future__ import annotations

import os
import queue
import subprocess
import sys
import threading
import time
import tkinter as tk
import traceback
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

import singnova_core as core

# ------------------------------------------------------------------ texts

TEXTS = {
    "de": {
        "nav_games": "Spiele", "nav_settings": "Einstellungen", "nav_songs": "Songs", "nav_log": "Protokoll",
        "tagline": "Karaoke-Launcher für deine eigenen PS4-Dumps",
        "games_title": "Spiele", "games_hint": "Wähle den Ordner deines entpackten PS4-Dumps (Version 01.00). "
        "SingNova erzeugt daraus alles, was zum Spielen nötig ist. Es werden keine Spieldaten mitgeliefert.",
        "status_missing": "Kein Dump gewählt", "status_setup": "Nicht eingerichtet", "status_ready": "Bereit",
        "status_running": "Läuft", "status_busy": "Wird eingerichtet …", "status_offline": "Dump nicht gefunden",
        "choose_dump": "Dump wählen …", "setup": "Einrichten", "resetup": "Neu einrichten", "play": "Spielen",
        "running": "Läuft …", "dump_label": "Dump", "no_dump": "–",
        "settings_title": "Einstellungen", "settings_hint": "Gilt für beide Spiele und wird beim nächsten Start übernommen.",
        "sec_display": "Anzeige", "sec_game": "Spiel", "sec_songs": "Songs", "sec_advanced": "Erweitert",
        "language": "Sprache", "display_mode": "Bildschirm", "mode_windowed": "Fenster",
        "mode_borderless": "Vollbild (randlos)", "mode_fullscreen": "Vollbild (exklusiv)",
        "window_size": "Fenstergröße", "render": "Auflösung", "render_4k": "4K nativ (3840 × 2160)",
        "render_1080p": "1080p (PS4-Original)", "render_720p": "720p (PS4-Original)",
        "render_note": "4K nativ enthält Direktstart, Xbox-Tastensymbole und scharfe Grafiken. "
        "Bei 1080p/720p läuft das Spiel ohne diese Anpassungen.",
        "fps": "Bildrate", "fps_60": "60 FPS", "fps_120": "120 FPS",
        "songs_dir": "Songordner", "browse": "Durchsuchen …", "original_songs": "Original-Songs des Dumps einbinden (Pack0.psarc)",
        "fonts_dir": "Graphik-Schriften (optional)", "art_dir": "HD-Texturen",
        "advanced_note": "Standardmäßig sind die mitgelieferten HD-Texturen aktiv.",
        "offline_ui": "Online-, Shop- und Community-Menüs ausblenden (Ultimate Party, experimentell)",
        "logging": "Protokolldateien des Spiels schreiben (zur Fehlersuche)",
        "open_data": "Datenordner öffnen", "reset_path": "Zurücksetzen",
        "songs_title": "Songs", "songs_hint": "Alle Ordner mit einer song.json im Songordner erscheinen im Spiel. "
        "UltraStar-Songs (.txt mit Audio/Video) lassen sich hier umwandeln.",
        "import": "UltraStar-Songs importieren …", "open_songs": "Songordner öffnen", "refresh": "Aktualisieren",
        "col_artist": "Interpret", "col_title": "Titel", "col_folder": "Ordner", "song_count": "{n} Songs",
        "log_title": "Protokoll", "open_host_log": "Spielausgabe öffnen", "clear": "Leeren",
        "ready": "Bereit.", "busy": "Bitte warten, eine Aufgabe läuft noch.",
        "pick_dump_title": "Ordner des PS4-Dumps wählen", "pick_folder": "Ordner wählen",
        "pick_songs_title": "UltraStar-Song oder -Bibliothek wählen",
        "err_title": "SingNova", "err_no_dump": "In diesem Ordner wurde kein entpackter PS4-Dump gefunden "
        "(erwartet: eboot.bin und sce_sys/param.sfo).",
        "err_unsupported": "Dieser Dump wird nicht unterstützt: {detail}\n\nUnterstützt: SingStar Ultimate Party (CUSA00501) "
        "und SingStar Celebration (CUSA08824), jeweils Version 01.00.",
        "err_version": "Version {detail} wird nicht unterstützt. Bitte den Grundspiel-Dump 01.00 ohne Update wählen.",
        "err_eboot": "Die eboot.bin passt nicht zur Version 01.00 (unbekannte Prüfsumme). "
        "Bitte einen unveränderten, vollständig entpackten Dump wählen.",
        "err_incomplete": "Der Dump ist unvollständig, es fehlt: {detail}",
        "err_host_missing": "Die SingNova-Laufzeit fehlt in diesem Build ({detail}).",
        "err_not_ready": "Das Spiel ist noch nicht eingerichtet.",
        "err_vcredist": "Die Visual C++ Runtime konnte nicht installiert werden (Code {detail}).",
        "err_elevation": "Die Installation wurde abgebrochen oder nicht erlaubt.",
        "err_ffmpeg": "FFmpeg konnte nicht entpackt werden.",
        "err_ffmpeg_missing": "FFmpeg wird für den Song-Import benötigt.",
        "err_crash": "Das Spiel wurde nach {seconds} s mit Code {code} beendet.\n\nLetzte Ausgabe:\n{tail}",
        "err_generic": "Fehler: {detail}",
        "dep_vc_title": "Visual C++ Runtime fehlt",
        "dep_vc": "SingNova braucht die Microsoft Visual C++ Runtime (x64, ca. 25 MB).\n\n"
        "Jetzt von microsoft.com herunterladen und installieren? Windows fragt dabei nach Administratorrechten.",
        "dep_vulkan": "Auf diesem PC wurde kein Vulkan-Treiber gefunden (vulkan-1.dll). "
        "Bitte den aktuellen Grafiktreiber von AMD, NVIDIA oder Intel installieren.",
        "dep_ffmpeg": "Für den Import von UltraStar-Songs wird FFmpeg benötigt (ca. 100 MB, von gyan.dev).\n\n"
        "Jetzt herunterladen?",
        "downloading": "Lade herunter … {done:.0f} / {total:.0f} MB", "downloading_unknown": "Lade herunter … {done:.0f} MB",
        "step_dump": "Dump wird geprüft …", "step_host": "Laufzeit wird kopiert …", "step_game": "Spielordner wird angelegt …",
        "step_overlay": "4K-Overlay wird erzeugt …", "step_profile": "Profil wird vorbereitet …", "step_done": "Fertig.",
        "import_running": "Songs werden umgewandelt …", "import_done": "Import beendet.",
        "import_failed": "Einige Songs konnten nicht umgewandelt werden. Details im Protokoll.",
        "started": "{name} gestartet.", "stopped": "{name} beendet.",
        "assigned": "Der gewählte Ordner ist {name}. Er wurde dort eingetragen.",
    },
    "en": {
        "nav_games": "Games", "nav_settings": "Settings", "nav_songs": "Songs", "nav_log": "Log",
        "tagline": "Karaoke launcher for your own PS4 dumps",
        "games_title": "Games", "games_hint": "Choose the folder of your extracted PS4 dump (version 01.00). "
        "SingNova builds everything needed to play from it. No game data is included.",
        "status_missing": "No dump selected", "status_setup": "Not set up", "status_ready": "Ready",
        "status_running": "Running", "status_busy": "Setting up …", "status_offline": "Dump not found",
        "choose_dump": "Choose dump …", "setup": "Set up", "resetup": "Set up again", "play": "Play",
        "running": "Running …", "dump_label": "Dump", "no_dump": "–",
        "settings_title": "Settings", "settings_hint": "Applies to both games and takes effect on the next start.",
        "sec_display": "Display", "sec_game": "Game", "sec_songs": "Songs", "sec_advanced": "Advanced",
        "language": "Language", "display_mode": "Screen", "mode_windowed": "Window",
        "mode_borderless": "Fullscreen (borderless)", "mode_fullscreen": "Fullscreen (exclusive)",
        "window_size": "Window size", "render": "Resolution", "render_4k": "Native 4K (3840 × 2160)",
        "render_1080p": "1080p (PS4 original)", "render_720p": "720p (PS4 original)",
        "render_note": "Native 4K includes direct start, Xbox button glyphs and sharp graphics. "
        "At 1080p/720p the game runs without these changes.",
        "fps": "Frame rate", "fps_60": "60 FPS", "fps_120": "120 FPS",
        "songs_dir": "Song folder", "browse": "Browse …", "original_songs": "Include the dump's original songs (Pack0.psarc)",
        "fonts_dir": "Graphik fonts (optional)", "art_dir": "HD textures",
        "advanced_note": "Bundled HD textures are enabled by default.",
        "offline_ui": "Hide online, store and community menus (Ultimate Party, experimental)",
        "logging": "Write game log files (for troubleshooting)",
        "open_data": "Open data folder", "reset_path": "Reset",
        "songs_title": "Songs", "songs_hint": "Every folder with a song.json in the song folder shows up in the game. "
        "UltraStar songs (.txt with audio/video) can be converted here.",
        "import": "Import UltraStar songs …", "open_songs": "Open song folder", "refresh": "Refresh",
        "col_artist": "Artist", "col_title": "Title", "col_folder": "Folder", "song_count": "{n} songs",
        "log_title": "Log", "open_host_log": "Open game output", "clear": "Clear",
        "ready": "Ready.", "busy": "Please wait, a task is still running.",
        "pick_dump_title": "Choose the PS4 dump folder", "pick_folder": "Choose folder",
        "pick_songs_title": "Choose an UltraStar song or library",
        "err_title": "SingNova", "err_no_dump": "No extracted PS4 dump found in this folder "
        "(expected eboot.bin and sce_sys/param.sfo).",
        "err_unsupported": "This dump is not supported: {detail}\n\nSupported: SingStar Ultimate Party (CUSA00501) "
        "and SingStar Celebration (CUSA08824), version 01.00.",
        "err_version": "Version {detail} is not supported. Please choose the 01.00 base game without updates.",
        "err_eboot": "eboot.bin does not match version 01.00 (unknown checksum). "
        "Please choose an unmodified, completely extracted dump.",
        "err_incomplete": "The dump is incomplete, missing: {detail}",
        "err_host_missing": "The SingNova runtime is missing from this build ({detail}).",
        "err_not_ready": "The game is not set up yet.",
        "err_vcredist": "The Visual C++ runtime could not be installed (code {detail}).",
        "err_elevation": "The installation was cancelled or not allowed.",
        "err_ffmpeg": "FFmpeg could not be extracted.",
        "err_ffmpeg_missing": "FFmpeg is needed to import songs.",
        "err_crash": "The game exited after {seconds} s with code {code}.\n\nLast output:\n{tail}",
        "err_generic": "Error: {detail}",
        "dep_vc_title": "Visual C++ runtime missing",
        "dep_vc": "SingNova needs the Microsoft Visual C++ runtime (x64, about 25 MB).\n\n"
        "Download it from microsoft.com and install it now? Windows will ask for administrator rights.",
        "dep_vulkan": "No Vulkan driver was found on this PC (vulkan-1.dll). "
        "Please install the current graphics driver from AMD, NVIDIA or Intel.",
        "dep_ffmpeg": "Importing UltraStar songs needs FFmpeg (about 100 MB, from gyan.dev).\n\nDownload it now?",
        "downloading": "Downloading … {done:.0f} / {total:.0f} MB", "downloading_unknown": "Downloading … {done:.0f} MB",
        "step_dump": "Checking dump …", "step_host": "Copying runtime …", "step_game": "Creating game folder …",
        "step_overlay": "Building 4K overlay …", "step_profile": "Preparing profile …", "step_done": "Done.",
        "import_running": "Converting songs …", "import_done": "Import finished.",
        "import_failed": "Some songs could not be converted. See the log for details.",
        "started": "{name} started.", "stopped": "{name} exited.",
        "assigned": "The chosen folder is {name}. It was assigned there.",
    },
}

# ------------------------------------------------------------------ look

BG = "#13111c"
SIDEBAR = "#0d0b14"
CARD = "#1d1a2b"
CARD_HI = "#262238"
LINE = "#2f2a45"
TEXT = "#f3f1ff"
MUTED = "#9c97b8"
ACCENT = "#ff3d7f"
ACCENT_HI = "#ff5c93"
VIOLET = "#7c4dff"
GOOD = "#3ddc97"
WARN = "#ffb84d"
BAD = "#ff6b6b"
FONT = "Segoe UI"


class App:
    def __init__(self, root: tk.Tk, page: str = "games"):
        self.root = root
        self.data_dir = core.default_data_dir()
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.settings = core.Settings(self.data_dir)
        ui = self.settings.get("ui_language", "auto")
        self.lang = ui if ui in TEXTS else core.ui_language()
        self.events: queue.Queue = queue.Queue()
        self.busy = False
        self.processes: dict[str, tuple[subprocess.Popen, float]] = {}
        self.cards: dict[str, dict] = {}

        root.title(f"{core.APP_NAME} {core.VERSION}")
        root.configure(bg=BG)
        scale = self.scale = max(1.0, root.winfo_fpixels("1i") / 96)
        root.geometry(f"{int(1040 * scale)}x{int(720 * scale)}")
        root.minsize(int(940 * scale), int(640 * scale))
        self._icon()
        self._style()
        self._layout()
        self.show(page if page in self.pages else "games")
        self.refresh_cards()
        root.after(100, self._pump)
        root.after(400, self.check_dependencies)

    # -------------------------------------------------------------- helpers

    def t(self, key, **kw):
        text = TEXTS[self.lang].get(key) or TEXTS["en"].get(key, key)
        return text.format(**kw) if kw else text

    def _icon(self):
        for folder in (Path(__file__).resolve().parent / "assets", core.bundle_dir() / "launcher-assets"):
            png = folder / "icon.png"
            if png.is_file():
                try:
                    self.icon_image = tk.PhotoImage(file=str(png))
                    self.root.iconphoto(True, self.icon_image)
                    self.logo_image = self.icon_image.subsample(max(1, self.icon_image.width() // 44))
                except tk.TclError:
                    pass
                return

    def _style(self):
        style = ttk.Style(self.root)
        style.theme_use("clam")
        style.configure(".", background=BG, foreground=TEXT, fieldbackground=CARD_HI, bordercolor=LINE,
                        lightcolor=LINE, darkcolor=LINE, font=(FONT, 10))
        style.configure("TCombobox", arrowcolor=TEXT, foreground=TEXT, fieldbackground=CARD_HI,
                        background=CARD_HI, padding=6)
        style.map("TCombobox", fieldbackground=[("readonly", CARD_HI)], foreground=[("readonly", TEXT)],
                  selectbackground=[("readonly", CARD_HI)], selectforeground=[("readonly", TEXT)])
        self.root.option_add("*TCombobox*Listbox.background", CARD_HI)
        self.root.option_add("*TCombobox*Listbox.foreground", TEXT)
        self.root.option_add("*TCombobox*Listbox.selectBackground", ACCENT)
        self.root.option_add("*TCombobox*Listbox.font", (FONT, 10))
        style.configure("Horizontal.TProgressbar", troughcolor=CARD, background=ACCENT, bordercolor=CARD,
                        lightcolor=ACCENT, darkcolor=ACCENT, thickness=6)
        style.configure("Treeview", background=CARD, fieldbackground=CARD, foreground=TEXT, rowheight=28,
                        bordercolor=LINE, font=(FONT, 10))
        style.configure("Treeview.Heading", background=CARD_HI, foreground=MUTED, relief="flat",
                        font=(FONT, 9, "bold"))
        style.map("Treeview", background=[("selected", VIOLET)])
        style.map("Treeview.Heading", background=[("active", CARD_HI)])
        style.configure("Vertical.TScrollbar", background=CARD_HI, troughcolor=CARD, arrowcolor=MUTED,
                        bordercolor=CARD)

    def button(self, parent, text, command, kind="primary", width=None):
        colors = {"primary": (ACCENT, ACCENT_HI, "#ffffff"), "secondary": (CARD_HI, LINE, TEXT),
                  "ghost": (CARD, CARD_HI, MUTED)}[kind]
        b = tk.Label(parent, text=text, bg=colors[0], fg=colors[2], font=(FONT, 10, "bold" if kind == "primary" else "normal"),
                     padx=16, pady=8, cursor="hand2", width=width)
        b.enabled = True
        b.colors = colors

        def enter(_):
            if b.enabled:
                b.configure(bg=colors[1])

        def leave(_):
            b.configure(bg=colors[0] if b.enabled else CARD_HI)

        def click(_):
            if b.enabled:
                command()

        b.bind("<Enter>", enter)
        b.bind("<Leave>", leave)
        b.bind("<Button-1>", click)
        return b

    @staticmethod
    def set_enabled(b, enabled, text=None):
        b.enabled = enabled
        b.configure(bg=b.colors[0] if enabled else CARD_HI, fg=b.colors[2] if enabled else MUTED,
                    cursor="hand2" if enabled else "arrow")
        if text is not None:
            b.configure(text=text)

    def label(self, parent, text, size=10, color=TEXT, bold=False, bg=None, **kw):
        return tk.Label(parent, text=text, bg=bg or parent["bg"], fg=color,
                        font=(FONT, size, "bold" if bold else "normal"), **kw)

    # -------------------------------------------------------------- layout

    def _layout(self):
        side = tk.Frame(self.root, bg=SIDEBAR, width=int(230 * self.scale))
        side.pack(side="left", fill="y")
        side.pack_propagate(False)
        brand = tk.Frame(side, bg=SIDEBAR)
        brand.pack(fill="x", padx=18, pady=(22, 26))
        if getattr(self, "logo_image", None):
            tk.Label(brand, image=self.logo_image, bg=SIDEBAR).pack(side="left", padx=(0, 10))
        names = tk.Frame(brand, bg=SIDEBAR)
        names.pack(side="left")
        self.label(names, "SingNova", 17, TEXT, True).pack(anchor="w")
        self.label(names, f"v{core.VERSION}", 9, MUTED).pack(anchor="w")

        self.nav = {}
        for key in ("games", "settings", "songs", "log"):
            item = tk.Label(side, text=self.t(f"nav_{key}"), bg=SIDEBAR, fg=MUTED, font=(FONT, 11),
                            anchor="w", padx=22, pady=10, cursor="hand2")
            item.pack(fill="x")
            item.bind("<Button-1>", lambda _, k=key: self.show(k))
            self.nav[key] = item
        foot = tk.Frame(side, bg=SIDEBAR)
        foot.pack(side="bottom", fill="x", padx=18, pady=16)
        self.label(foot, self.t("tagline"), 8, MUTED, wraplength=int(190 * self.scale), justify="left").pack(anchor="w")

        main = tk.Frame(self.root, bg=BG)
        main.pack(side="left", fill="both", expand=True)
        self.pages_host = tk.Frame(main, bg=BG)
        self.pages_host.pack(fill="both", expand=True, padx=28, pady=(24, 8))
        status = tk.Frame(main, bg=BG)
        status.pack(fill="x", padx=28, pady=(0, 16))
        self.progress = ttk.Progressbar(status, mode="determinate", maximum=1.0)
        self.progress.pack(fill="x")
        self.status = self.label(status, self.t("ready"), 9, MUTED, anchor="w")
        self.status.pack(fill="x", pady=(6, 0))

        self.pages = {"games": self._games_page(), "settings": self._settings_page(),
                      "songs": self._songs_page(), "log": self._log_page()}

    def show(self, key):
        for name, page in self.pages.items():
            page.pack_forget()
            self.nav[name].configure(fg=MUTED, bg=SIDEBAR)
        self.pages[key].pack(fill="both", expand=True)
        self.nav[key].configure(fg=TEXT, bg=CARD)
        if key == "songs":
            self.refresh_songs()

    def page_header(self, page, title, hint):
        self.label(page, title, 20, TEXT, True).pack(anchor="w")
        self.label(page, hint, 10, MUTED, wraplength=int(720 * self.scale), justify="left").pack(anchor="w", pady=(4, 18))

    # -------------------------------------------------------------- games

    def _games_page(self):
        page = tk.Frame(self.pages_host, bg=BG)
        self.page_header(page, self.t("games_title"), self.t("games_hint"))
        row = tk.Frame(page, bg=BG)
        row.pack(fill="both", expand=True)
        for column, title in enumerate(core.TITLES.values()):
            row.columnconfigure(column, weight=1, uniform="cards")
            card = tk.Frame(row, bg=CARD, highlightthickness=1, highlightbackground=LINE)
            card.grid(row=0, column=column, sticky="nsew", padx=(0 if column == 0 else 10, 0 if column else 10))
            stripe = tk.Frame(card, bg=ACCENT if column == 0 else VIOLET, height=4)
            stripe.pack(fill="x")
            body = tk.Frame(card, bg=CARD)
            body.pack(fill="both", expand=True, padx=22, pady=20)
            self.label(body, "SingStar", 10, MUTED).pack(anchor="w")
            self.label(body, title.short, 18, TEXT, True).pack(anchor="w")
            self.label(body, f"{title.id} · 01.00", 9, MUTED).pack(anchor="w", pady=(2, 14))
            badge = self.label(body, "", 9, TEXT, True, bg=CARD_HI, padx=10, pady=3)
            badge.pack(anchor="w")
            self.label(body, self.t("dump_label"), 9, MUTED).pack(anchor="w", pady=(18, 0))
            path = self.label(body, "", 9, TEXT, wraplength=int(330 * self.scale), justify="left", anchor="w")
            path.pack(anchor="w", fill="x")
            buttons = tk.Frame(body, bg=CARD)
            buttons.pack(side="bottom", fill="x", pady=(18, 0))
            play = self.button(buttons, self.t("play"), lambda i=title.id: self.play(i), "primary")
            play.pack(side="left")
            setup = self.button(buttons, self.t("setup"), lambda i=title.id: self.run_setup(i), "secondary")
            setup.pack(side="left", padx=8)
            choose = self.button(buttons, self.t("choose_dump"), lambda i=title.id: self.choose_dump(i), "ghost")
            choose.pack(side="right")
            self.cards[title.id] = {"badge": badge, "path": path, "play": play, "setup": setup, "choose": choose}
        return page

    def refresh_cards(self):
        for title_id, card in self.cards.items():
            install = core.Installation(self.data_dir, core.TITLES[title_id])
            dump = self.settings["dumps"].get(title_id)
            running = title_id in self.processes
            if running:
                state, color = "status_running", GOOD
            elif self.busy == title_id:
                state, color = "status_busy", WARN
            elif not dump:
                state, color = "status_missing", MUTED
            elif install.ready():
                state, color = "status_ready", GOOD
            elif not Path(dump).is_dir():
                state, color = "status_offline", BAD
            else:
                state, color = "status_setup", WARN
            card["badge"].configure(text="●  " + self.t(state), fg=color)
            card["path"].configure(text=dump or self.t("no_dump"))
            can_play = (install.ready() or bool(dump)) and not running and not self.busy
            self.set_enabled(card["play"], can_play, self.t("running") if running else self.t("play"))
            self.set_enabled(card["setup"], bool(dump) and not self.busy and not running,
                             self.t("resetup") if install.ready() else self.t("setup"))
            self.set_enabled(card["choose"], not self.busy and not running)

    def choose_dump(self, title_id):
        if self.busy:
            return
        folder = filedialog.askdirectory(parent=self.root, title=self.t("pick_dump_title"), mustexist=True)
        if not folder:
            return
        self.run_setup(title_id, folder)

    def run_setup(self, title_id, folder=None, then_play=False):
        dump = folder or self.settings["dumps"].get(title_id)
        if not dump:
            return self.choose_dump(title_id)

        def job():
            install = core.setup(self.data_dir, self.settings, dump, log=self.log, progress=self.set_progress)
            if install.title.id != title_id:
                self.post(lambda: messagebox.showinfo(self.t("err_title"), self.t("assigned", name=install.title.name)))
            if then_play:
                self.post(lambda: self.start_game(install.title.id))

        self.run_job(job, title_id)

    def play(self, title_id):
        if self.busy or title_id in self.processes:
            return
        if not core.has_vc_runtime():
            return self.check_dependencies()
        dump = self.settings["dumps"].get(title_id)
        # Refresh the installation (quick when nothing changed) while the dump is reachable.
        if dump and Path(dump).is_dir():
            self.run_setup(title_id, then_play=True)
        else:
            self.start_game(title_id)

    def start_game(self, title_id):
        try:
            process = core.launch(self.data_dir, self.settings, title_id)
        except Exception as error:  # noqa: BLE001
            return self.error(error)
        name = core.TITLES[title_id].name
        self.processes[title_id] = (process, time.monotonic())
        self.log(self.t("started", name=name))
        self.set_status(self.t("started", name=name))
        self.refresh_cards()
        threading.Thread(target=self._watch, args=(title_id, process), daemon=True).start()

    def _watch(self, title_id, process):
        code = process.wait()
        self.post(lambda: self._game_exited(title_id, code))

    def _game_exited(self, title_id, code):
        _, started = self.processes.pop(title_id, (None, time.monotonic()))
        seconds = time.monotonic() - started
        name = core.TITLES[title_id].name
        self.log(self.t("stopped", name=name) + f" (code {code})")
        self.set_status(self.t("stopped", name=name))
        self.refresh_cards()
        if code not in (0, None) and seconds < 20:
            output = core.Installation(self.data_dir, core.TITLES[title_id]).folder / "host-output.log"
            try:
                tail = "\n".join(output.read_text(encoding="utf-8", errors="replace").splitlines()[-8:])
            except OSError:
                tail = ""
            messagebox.showerror(self.t("err_title"), self.t("err_crash", seconds=int(seconds), code=code, tail=tail))

    # -------------------------------------------------------------- settings

    def _settings_page(self):
        page = tk.Frame(self.pages_host, bg=BG)
        self.page_header(page, self.t("settings_title"), self.t("settings_hint"))
        canvas = tk.Canvas(page, bg=BG, highlightthickness=0)
        scroll = ttk.Scrollbar(page, orient="vertical", command=canvas.yview)
        inner = tk.Frame(canvas, bg=BG)
        inner.bind("<Configure>", lambda _: canvas.configure(scrollregion=canvas.bbox("all")))
        window = canvas.create_window((0, 0), window=inner, anchor="nw")
        canvas.bind("<Configure>", lambda e: canvas.itemconfigure(window, width=e.width))
        canvas.configure(yscrollcommand=scroll.set)
        canvas.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        canvas.bind_all("<MouseWheel>", lambda e: canvas.yview_scroll(int(-e.delta / 120), "units")
                        if self.pages["settings"].winfo_ismapped() else None)

        s = self.settings
        self.vars = {}

        def section(title):
            frame = tk.Frame(inner, bg=CARD, highlightthickness=1, highlightbackground=LINE)
            frame.pack(fill="x", pady=(0, 14))
            self.label(frame, title, 12, TEXT, True).grid(row=0, column=0, columnspan=3, sticky="w", padx=20, pady=(14, 6))
            frame.columnconfigure(1, weight=1)
            frame.next_row = 1
            return frame

        def row(frame, caption, widget_factory, note=None):
            r = frame.next_row
            self.label(frame, caption, 10, MUTED).grid(row=r, column=0, sticky="nw", padx=(20, 16), pady=8)
            widget = widget_factory(frame)
            widget.grid(row=r, column=1, columnspan=2, sticky="w", padx=(0, 20), pady=8)
            frame.next_row += 1
            if note:
                self.label(frame, note, 9, MUTED, wraplength=int(560 * self.scale), justify="left").grid(
                    row=frame.next_row, column=1, columnspan=2, sticky="w", padx=(0, 20), pady=(0, 8))
                frame.next_row += 1
            return widget

        def radios(options, key, convert=str):
            def factory(frame):
                box = tk.Frame(frame, bg=CARD)
                var = tk.StringVar(value=str(s.get(key)))
                self.vars[key] = var
                for value, text in options:
                    tk.Radiobutton(box, text=text, value=str(value), variable=var, bg=CARD, fg=TEXT,
                                   selectcolor=CARD_HI, activebackground=CARD, activeforeground=TEXT,
                                   font=(FONT, 10), highlightthickness=0, bd=0,
                                   command=lambda: self.save_setting(key, convert(var.get()))).pack(side="left", padx=(0, 18))
                return box
            return factory

        def check(key, text):
            def factory(frame):
                var = tk.BooleanVar(value=bool(s.get(key)))
                self.vars[key] = var
                return tk.Checkbutton(frame, text=text, variable=var, bg=CARD, fg=TEXT, selectcolor=CARD_HI,
                                      activebackground=CARD, activeforeground=TEXT, font=(FONT, 10),
                                      highlightthickness=0, bd=0, wraplength=int(560 * self.scale), justify="left",
                                      command=lambda: self.save_setting(key, var.get()))
            return factory

        def folder(key):
            def factory(frame):
                box = tk.Frame(frame, bg=CARD)
                shown = tk.Label(box, text=s.get(key) or self.default_folder_text(key), bg=CARD_HI, fg=TEXT,
                                 font=(FONT, 9), anchor="w", padx=10, pady=6, width=44)
                shown.pack(side="left")
                self.button(box, self.t("browse"), lambda: self.pick_folder(key, shown), "secondary").pack(side="left", padx=(8, 0))
                self.button(box, self.t("reset_path"), lambda: self.reset_folder(key, shown), "ghost").pack(side="left", padx=(6, 0))
                return box
            return factory

        display = section(self.t("sec_display"))

        def language_box(frame):
            names = [name for _, name, _ in core.LANGUAGES]
            box = ttk.Combobox(frame, values=names, state="readonly", width=28)
            current = next((name for value, name, _ in core.LANGUAGES if value == s.get("language")), names[1])
            box.set(current)
            box.bind("<<ComboboxSelected>>", lambda _: self.save_setting(
                "language", next(v for v, name, _ in core.LANGUAGES if name == box.get())))
            return box

        def window_box(frame):
            names = [f"{w} × {h}" for w, h in core.WINDOW_SIZES]
            box = ttk.Combobox(frame, values=names, state="readonly", width=16)
            w, h = s.get("window") or (1920, 1080)
            box.set(f"{w} × {h}")
            box.bind("<<ComboboxSelected>>", lambda _: self.save_setting(
                "window", list(core.WINDOW_SIZES[names.index(box.get())])))
            return box

        row(display, self.t("render"), radios([("4k", self.t("render_4k")), ("1080p", self.t("render_1080p")),
                                                ("720p", self.t("render_720p"))], "render"), self.t("render_note"))
        row(display, self.t("display_mode"), radios([("windowed", self.t("mode_windowed")),
                                                      ("borderless", self.t("mode_borderless")),
                                                      ("fullscreen", self.t("mode_fullscreen"))], "display_mode"))
        row(display, self.t("window_size"), window_box)
        row(display, self.t("fps"), radios([(60, self.t("fps_60")), (120, self.t("fps_120"))], "fps", int))

        game = section(self.t("sec_game"))
        row(game, self.t("language"), language_box)

        songs = section(self.t("sec_songs"))
        row(songs, self.t("songs_dir"), folder("songs_dir"))
        row(songs, "", check("original_songs", self.t("original_songs")))

        advanced = section(self.t("sec_advanced"))
        row(advanced, self.t("fonts_dir"), folder("fonts_dir"))
        row(advanced, self.t("art_dir"), folder("art_dir"), self.t("advanced_note"))
        row(advanced, "", check("offline_ui", self.t("offline_ui")))
        row(advanced, "", check("logging", self.t("logging")))
        row(advanced, "", lambda f: self.button(f, self.t("open_data"), lambda: os.startfile(self.data_dir), "secondary"))
        return page

    def default_folder_text(self, key):
        if key == "art_dir":
            return "SingNova / assets" if core.frozen() else str(core.bundled_art())
        return str(self.data_dir / "songs") if key == "songs_dir" else "–"

    def pick_folder(self, key, shown):
        folder = filedialog.askdirectory(parent=self.root, title=self.t("pick_folder"))
        if folder:
            self.save_setting(key, str(Path(folder)))
            shown.configure(text=str(Path(folder)))

    def reset_folder(self, key, shown):
        self.save_setting(key, "")
        shown.configure(text=self.default_folder_text(key))

    def save_setting(self, key, value):
        self.settings[key] = value
        self.settings.save()
        if key == "songs_dir":
            self.refresh_songs()

    # -------------------------------------------------------------- songs

    def _songs_page(self):
        page = tk.Frame(self.pages_host, bg=BG)
        self.page_header(page, self.t("songs_title"), self.t("songs_hint"))
        bar = tk.Frame(page, bg=BG)
        bar.pack(fill="x", pady=(0, 12))
        self.import_button = self.button(bar, self.t("import"), self.import_songs, "primary")
        self.import_button.pack(side="left")
        self.button(bar, self.t("open_songs"), lambda: os.startfile(core.songs_dir(self.data_dir, self.settings)),
                    "secondary").pack(side="left", padx=8)
        self.button(bar, self.t("refresh"), self.refresh_songs, "ghost").pack(side="left")
        self.song_count = self.label(bar, "", 10, MUTED)
        self.song_count.pack(side="right")
        frame = tk.Frame(page, bg=CARD)
        frame.pack(fill="both", expand=True)
        self.song_tree = ttk.Treeview(frame, columns=("artist", "title", "folder"), show="headings")
        for column, width in (("artist", 220), ("title", 260), ("folder", 260)):
            self.song_tree.heading(column, text=self.t(f"col_{column}"), anchor="w")
            self.song_tree.column(column, width=width, anchor="w")
        scroll = ttk.Scrollbar(frame, orient="vertical", command=self.song_tree.yview)
        self.song_tree.configure(yscrollcommand=scroll.set)
        self.song_tree.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        return page

    def refresh_songs(self):
        if not hasattr(self, "song_tree"):
            return
        self.song_tree.delete(*self.song_tree.get_children())
        root = core.songs_dir(self.data_dir, self.settings)
        songs = sorted(core.list_songs(self.data_dir, self.settings), key=lambda s: (s[0].lower(), s[1].lower()))
        for artist, title, folder in songs:
            try:
                relative = folder.relative_to(root).as_posix()
            except ValueError:
                relative = str(folder)
            self.song_tree.insert("", "end", values=(artist, title, relative))
        self.song_count.configure(text=self.t("song_count", n=len(songs)))

    def import_songs(self):
        if self.busy:
            return self.set_status(self.t("busy"))
        folder = filedialog.askdirectory(parent=self.root, title=self.t("pick_songs_title"), mustexist=True)
        if not folder:
            return
        need_ffmpeg = core.ffmpeg_dir(self.data_dir) is None
        if need_ffmpeg and not messagebox.askyesno(self.t("err_title"), self.t("dep_ffmpeg")):
            return

        def job():
            if need_ffmpeg:
                core.install_ffmpeg(self.data_dir, self.log, self.download_progress)
            self.set_progress(0.0, "import")
            code = core.import_songs(self.data_dir, self.settings, [folder], log=self.log)
            self.post(self.refresh_songs)
            if code:
                self.post(lambda: messagebox.showwarning(self.t("err_title"), self.t("import_failed")))
            self.set_progress(1.0, "import_done")

        self.run_job(job, "songs", indeterminate=True)

    # -------------------------------------------------------------- log

    def _log_page(self):
        page = tk.Frame(self.pages_host, bg=BG)
        self.page_header(page, self.t("log_title"), str(self.data_dir))
        bar = tk.Frame(page, bg=BG)
        bar.pack(fill="x", pady=(0, 12))
        self.button(bar, self.t("open_host_log"), self.open_host_log, "secondary").pack(side="left")
        self.button(bar, self.t("clear"), lambda: self.log_text.delete("1.0", "end"), "ghost").pack(side="left", padx=8)
        frame = tk.Frame(page, bg=CARD)
        frame.pack(fill="both", expand=True)
        self.log_text = tk.Text(frame, bg=CARD, fg=TEXT, insertbackground=TEXT, relief="flat", wrap="word",
                                font=("Cascadia Mono", 9), padx=12, pady=10, highlightthickness=0)
        scroll = ttk.Scrollbar(frame, orient="vertical", command=self.log_text.yview)
        self.log_text.configure(yscrollcommand=scroll.set)
        self.log_text.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        return page

    def open_host_log(self):
        for title in core.TITLES.values():
            output = core.Installation(self.data_dir, title).folder / "host-output.log"
            if output.is_file():
                os.startfile(output)
                return

    # -------------------------------------------------------------- jobs and events

    def post(self, callback):
        self.events.put(callback)

    def _pump(self):
        try:
            while True:
                self.events.get_nowait()()
        except queue.Empty:
            pass
        self.root.after(80, self._pump)

    def log(self, message):
        stamp = time.strftime("%H:%M:%S")

        def append():
            self.log_text.insert("end", f"[{stamp}] {message}\n")
            self.log_text.see("end")
        self.post(append)
        try:
            with (self.data_dir / "launcher.log").open("a", encoding="utf-8") as stream:
                stream.write(f"{time.strftime('%Y-%m-%d')} {stamp} {message}\n")
        except OSError:
            pass

    def set_status(self, text):
        self.post(lambda: self.status.configure(text=text))

    def set_progress(self, fraction, step=None):
        def update():
            self.progress.stop()
            self.progress.configure(mode="determinate", value=fraction)
            if step:
                key = {"import": "import_running", "import_done": "import_done"}.get(step, f"step_{step}")
                self.status.configure(text=self.t(key))
        self.post(update)

    def download_progress(self, done, total):
        mb = 1024 * 1024
        text = (self.t("downloading", done=done / mb, total=total / mb) if total
                else self.t("downloading_unknown", done=done / mb))

        def update():
            self.progress.configure(mode="determinate", value=done / total if total else 0)
            self.status.configure(text=text)
        self.post(update)

    def run_job(self, job, busy_key, indeterminate=False):
        if self.busy:
            return self.set_status(self.t("busy"))
        self.busy = busy_key
        self.refresh_cards()
        self.set_enabled(self.import_button, False)
        if indeterminate:
            self.progress.configure(mode="indeterminate")
            self.progress.start(12)

        def worker():
            try:
                job()
            except Exception as error:  # noqa: BLE001
                self.log("".join(traceback.format_exception_only(type(error), error)).strip())
                if not isinstance(error, core.SetupError):
                    self.log(traceback.format_exc())
                self.post(lambda: self.error(error))
            finally:
                self.post(self._job_done)

        threading.Thread(target=worker, daemon=True).start()

    def _job_done(self):
        self.busy = False
        self.progress.stop()
        self.progress.configure(mode="determinate")
        self.set_enabled(self.import_button, True)
        self.refresh_cards()

    def error(self, error):
        detail = str(error)
        key, _, rest = detail.partition(":")
        if isinstance(error, core.SetupError) and f"err_{key}" in TEXTS["en"]:
            text = self.t(f"err_{key}", detail=rest)
        else:
            text = self.t("err_generic", detail=detail)
        self.status.configure(text=text.splitlines()[0])
        messagebox.showerror(self.t("err_title"), text)

    # -------------------------------------------------------------- dependencies

    def check_dependencies(self):
        if not core.has_vulkan():
            messagebox.showwarning(self.t("err_title"), self.t("dep_vulkan"))
        if core.has_vc_runtime() or self.busy:
            return
        if not messagebox.askyesno(self.t("dep_vc_title"), self.t("dep_vc")):
            return

        def job():
            core.install_vc_runtime(self.data_dir, self.log, self.download_progress)
            self.log("Visual C++ Runtime: " + ("OK" if core.has_vc_runtime() else "?"))
            self.set_progress(1.0, "done")

        self.run_job(job, "deps")


def quiet_streams():
    """A windowed build has no console: keep print() in the tools from failing."""
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")  # noqa: SIM115
    if sys.stderr is None:
        sys.stderr = sys.stdout


def main():
    if os.name == "nt":
        try:
            ctypes = __import__("ctypes")
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("SingNova.Launcher")
        except (AttributeError, OSError):
            pass
    root = tk.Tk()
    page = sys.argv[sys.argv.index("--page") + 1] if "--page" in sys.argv[:-1] else "games"
    App(root, page)
    root.mainloop()


if __name__ == "__main__":
    quiet_streams()
    if len(sys.argv) > 1 and sys.argv[1] in ("setup", "launch", "check", "info"):
        sys.exit(core.main(sys.argv[1:]))
    main()
