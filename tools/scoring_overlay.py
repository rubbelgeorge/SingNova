"""Switch the sing game mode of CUSA00501 01.00 to the classic 10000-point scoring.

The game ships two scoring processors. Its sequence uses SingNextScoringProcessor (up to 3000000
points); SingScoringProcessor is the classic SingStar scoring and reads
Data/Performance/Specifications/SingScoringProcessor_0Spec.xml. The classic processor takes no rap
input, so its stream list drops RapStream and RapNoiseStream. The host completes the processor's
score records at run time (src/classic_scoring.cpp).
"""

from pathlib import Path

SEQUENCE = Path("Performance/Sequences/Sequencer_GameMode.xml")

NEXT_PROCESSOR = """    <Processor id="SingNextScoringProcessor_0" type="SingNextScoringProcessor">
      <!-- input -->
      <Stream id="SingGameModeOutStream_0"/>
      <Stream id="SingMelodyStatisticsStream_0"/>
      <Stream id="RapStream_0"/>
\t  <Stream id="RapNoiseStream_0"/>
      <!-- output -->
      <Stream id="SingScoreStream_0"/>
    </Processor>
"""

CLASSIC_PROCESSOR = """    <Processor id="SingScoringProcessor_0" type="SingScoringProcessor">
      <!-- input -->
      <Stream id="SingGameModeOutStream_0"/>
      <Stream id="SingMelodyStatisticsStream_0"/>
      <!-- output -->
      <Stream id="SingScoreStream_0"/>
    </Processor>
"""


PERFORMANCE_CONFIG = Path("ui/export/json/performance.json")

# The live score plays a particle effect at 1000000 and 2000000 of the new scoring's 3000000
# points. Keep them at a third and two thirds of the classic 10000.
SCORE_THRESHOLDS = {'"Threshold": 1000000,': '"Threshold": 3333,', '"Threshold": 2000000,': '"Threshold": 6667,'}


def scale_score_thresholds(destination_data, game_data):
    """Rewrite the live score thresholds in the overlay's performance.json (or the game's)."""
    target = destination_data / PERFORMANCE_CONFIG
    source = target if target.is_file() else game_data / PERFORMANCE_CONFIG
    text = source.read_bytes().decode("utf-8")
    for old, new in SCORE_THRESHOLDS.items():
        if text.count(old) != 1:
            raise ValueError(f"Unexpected score thresholds in {source}")
        text = text.replace(old, new)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(text.encode("utf-8"))


def build_scoring_overlay(game_data, destination_data):
    """Write the classic-scoring files from game_data (the dump's Data folder) to destination_data."""
    scale_score_thresholds(destination_data, game_data)
    raw = (game_data / SEQUENCE).read_bytes()
    newline = b"\r\n" if b"\r\n" in raw else b"\n"
    text = raw.replace(b"\r\n", b"\n").decode("utf-8")
    if text.count(NEXT_PROCESSOR) != 1:
        raise ValueError(f"Unexpected scoring processor in {game_data / SEQUENCE}")
    text = text.replace(NEXT_PROCESSOR, CLASSIC_PROCESSOR)
    target = destination_data / SEQUENCE
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(text.encode("utf-8").replace(b"\n", newline))
