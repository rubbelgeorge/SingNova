"""Start CUSA00501 01.00 in the song list instead of the age check and the main menu.

After loading, the game's UI opens ui/export/index.xhtml. That page shows the age check
(p00000180.xhtml) while localJson/settings/verifiedYearOfBirth is unset, otherwise the main menu
(p00000002.xhtml, history marker "Launchpad"). The song list is p00000004.xhtml, normally reached
through "Play SingStar" (p00000003.xhtml).

The overlay replaces the age check in index.xhtml with what its Continue button does: it stores a
year of birth (ADULT_YEAR_OF_BIRTH) in localJson/settings/verifiedYearOfBirth and calls
script_update_parental_control_level(). Without that, sessionJson/parentalControls/level stays below
the songs' parental control level (PCL 2) and every song is blocked as age restricted.
The main menu still loads, because it sets the session state the song list and the post-performance
flow need (sessionJson/pages/*, the "Launchpad" history marker, background music). Once per session
it then opens the song list sorted by artist, as the first "Play SingStar" category does. Back from
the song list returns to the main menu.
"""

import argparse
from pathlib import Path

INDEX = Path("index.xhtml")
LAUNCHPAD = Path("p00000002.xhtml")

AGE_CHECK = (
    "script_conditional(\"$(sessionJson/buildInfo/platform=='PS4'&amp;&amp;"
    "localJson/settings/verifiedYearOfBirth==null&amp;&amp;sessionJson/buildInfo/territory!='U')\", "
    "\"script_run_script\", \"follow1\");"
)
ADULT_YEAR_OF_BIRTH = 1990
NO_AGE_CHECK = AGE_CHECK.replace('"follow1"', '"direct-age"')
INDEX_ANCHOR = '      <script id="follow1" type="text/x-ls-ui-function">'
DIRECT_AGE = f"""      <script id="direct-age" type="text/x-ls-ui-function">
script_store_value('localJson/settings/verifiedYearOfBirth', '{ADULT_YEAR_OF_BIRTH}');script_update_parental_control_level();
</script>
"""

LAUNCHPAD_ONLOAD = (
    'onload="script_bgmusic_playing(&quot;true&quot;);'
    'script_store_json(&quot;sessionJson/isUiReady&quot;, &quot;true&quot;);'
)
LAUNCHPAD_ONLOAD_DIRECT = LAUNCHPAD_ONLOAD + "script_run_script(&quot;direct-song-list&quot;);"

LAUNCHPAD_ANCHOR = '      <script id="on_click_launchpad_button" type="text/x-ls-ui-function">'
DIRECT_SONG_LIST = """      <script id="direct-song-list" type="text/x-ls-ui-function">
script_conditional("$(sessionJson/directSongList==null)", "script_run_script", "direct-song-list-go");
</script>
      <script id="direct-song-list-go" type="text/x-ls-ui-function">
script_store_json("sessionJson/directSongList", "true");script_run_script("on_click_launchpad_button");\
script_store_value("sessionStorage/mysongsSelectedSongIndex", "songs-by-act");\
script_remove_value("sessionStorage/mypinsSelectedSongIndex");\
script_set_timeout("transition", "script_followlink('p00000004.xhtml');", 100);
</script>
"""


def replace_once(text, old, new, name):
    if text.count(old) != 1:
        raise ValueError(f"Unexpected start flow in {name}")
    return text.replace(old, new)


def rewrite(source, target, edits):
    raw = source.read_bytes()
    newline = "\r\n" if b"\r\n" in raw else "\n"
    text = raw.decode("utf-8").replace("\r\n", "\n")
    for old, new in edits:
        text = replace_once(text, old, new, source.name)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(text.replace("\n", newline).encode("utf-8"))


def build_direct_start_overlay(game_export, destination_export):
    """Write index.xhtml and p00000002.xhtml from game_export (Data/ui/export) to destination_export."""
    rewrite(game_export / INDEX, destination_export / INDEX, [
        (AGE_CHECK, NO_AGE_CHECK),
        (INDEX_ANCHOR, DIRECT_AGE + INDEX_ANCHOR),
    ])
    rewrite(game_export / LAUNCHPAD, destination_export / LAUNCHPAD, [
        (LAUNCHPAD_ONLOAD, LAUNCHPAD_ONLOAD_DIRECT),
        (LAUNCHPAD_ANCHOR, DIRECT_SONG_LIST + LAUNCHPAD_ANCHOR),
    ])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("game_export", type=Path, help="the dump's Data/ui/export folder")
    parser.add_argument("destination_export", type=Path, help="overlay Data/ui/export folder")
    args = parser.parse_args()
    try:
        build_direct_start_overlay(args.game_export, args.destination_export)
    except (OSError, ValueError) as error:
        parser.exit(1, f"{error}\n")
