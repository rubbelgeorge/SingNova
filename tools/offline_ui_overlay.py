"""Remove the online, store and community entries from the UI of CUSA00501 01.00.

The local port has no PlayStation Network, SingStore or SingStar servers. The game's pages build
their menus from scripts: every menu entry, grid tile and landing category is shown under a
condition in the page itself, for example

    script_conditional("$(...&&true)", "script_run_script", "launchpad-push4")
    script_set_style("categoryLink2", "display", "$(true?'table-cell':'none')")

The game already turns entries off this way (What's Hot in the main menu, Song Packs in the
purchase history: the condition is false). This overlay does the same for everything that needs
the servers, so the pages keep their layout and navigation. The pages behind those entries stay
in the game; nothing links to them any more.

Kept: Play SingStar with its local song lists, My Pins for songs, local records, settings for
game, latency and screen, credits, the dashboard (microphones).
"""

import re
from pathlib import Path

EXPORT = Path("ui/export")

# Page -> entries to turn off. "items" are menu entries and tiles by their builder script id,
# "categories" the landing categories (categoryLinkN) on the left.
HIDDEN = {
    # Main menu: Buy Songs, My Gallery, Community Gallery, the phone-as-microphone tile.
    "p00000002.xhtml": {"items": ("launchpad-push1", "launchpad-push2", "launchpad-push4", "static-promo-push3")},
    # Play SingStar: Weekly SingScores and Purchase History, the Challenge Your Friends and
    # Get Connected tiles.
    "p00000003.xhtml": {"categories": (2, 7), "items": ("static-promo-push2", "static-promo-push4")},
    # Song details from the song list and from the playlist: Recommend (PSN, Facebook, Twitter).
    "p00000005.xhtml": {"items": ("songOptions-builder-push5", "songOptions-builder-push6")},
    "p00000166.xhtml": {"items": ("songOptions-builder-push5", "songOptions-builder-push6")},
    # Settings: media privacy, terms and conditions, delete content (downloaded songs and gallery).
    "p00000029.xhtml": {"categories": (2, 3, 5)},
    # My Pins: SingStore songs, My Gallery, Community Gallery, channels, comments, last pinned photo.
    "p00000030.xhtml": {"categories": (1, 2, 3, 4, 5), "items": ("static-promo-push1",)},
    # Performance gallery: Publish and Share.
    "p00000071.xhtml": {"items": ("mediaOptions-builder-push1", "mediaOptions-builder-push2")},
}

# Records from the song details: only the local tab, without the arrow to the online charts.
RECORDS = "p00000048.xhtml"
ONLINE_CHART_TABS = ("ID_WEEKLY_SINGSCORES", "ID_ONLINE_SCORE_CHARTS")
ONLINE_CHART_ARROW = re.compile(
    r'(script_set_(?:style\("nav-right-viz", "display"|attribute\("nav-right-id", "data-action"), "\$\()([^"]*)(\?)'
)


def hide_item(text, script):
    pattern = re.compile(r'(script_conditional\("\$\()[^"]*(\)", "script_run_script", "%s"\))' % re.escape(script))
    text, count = pattern.subn(r"\1false\2", text)
    if count != 1:
        raise ValueError(f"Expected one condition for {script}, found {count}")
    return text


def hide_category(text, index):
    pattern = re.compile(r'''(script_set_style\("categoryLink%d", "display", "\$\()[^"]*(\?'table-cell':'none'\)"\))''' % index)
    text, count = pattern.subn(r"\1false\2", text)
    if count != 1:
        raise ValueError(f"Expected one condition for categoryLink{index}, found {count}")
    return text


def local_records(text):
    for name in ONLINE_CHART_TABS:
        old = "script_conditional('true', 'script_push', 'sessionJson/chartPages', '{\"Name\": \"$(pageJson/strings/%s)\"" % name
        if text.count(old) != 1:
            raise ValueError(f"Expected one chart tab {name}")
        text = text.replace(old, old.replace("'true'", "'false'", 1))
    text, count = ONLINE_CHART_ARROW.subn(r"\1false\3", text)
    if count != 2:
        raise ValueError(f"Expected two conditions for the online charts arrow, found {count}")
    return text


def build_offline_ui_overlay(data, overlay_data):
    """Write the adjusted pages below overlay_data and return their paths.

    Pages already in the overlay (p00000002.xhtml from direct_start_overlay.py) are adjusted in
    place, the others are taken from the dump.
    """
    pages = {name: None for name in HIDDEN}
    pages[RECORDS] = None
    written = []
    for name in pages:
        source = data / EXPORT / name
        target = overlay_data / EXPORT / name
        raw = (target if target.is_file() else source).read_bytes()
        text = raw.decode("utf-8")
        for script in HIDDEN.get(name, {}).get("items", ()):
            text = hide_item(text, script)
        for index in HIDDEN.get(name, {}).get("categories", ()):
            text = hide_category(text, index)
        if name == RECORDS:
            text = local_records(text)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(text.encode("utf-8"))
        written.append(target)
    return written


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("data", type=Path, help="Data folder of the CUSA00501 dump")
    parser.add_argument("overlay", type=Path, help="Data folder of the overlay to write")
    arguments = parser.parse_args()
    for path in build_offline_ui_overlay(arguments.data, arguments.overlay):
        print(path)
