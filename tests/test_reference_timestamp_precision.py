"""Older FFmpeg prints rounded human-readable times, even for exact source PTS."""
from fractions import Fraction

import pytest

from studio.story_reference_analysis import _showinfo_times


def test_old_ffmpeg_rounded_times_do_not_change_source_timestamps():
    log = """[Parsed_showinfo_2 @ 0xaaa] config in time_base: 1/12288, frame_rate: 24/1
[Parsed_showinfo_2 @ 0xaaa] config out time_base: 0/0, frame_rate: 0/0
[Parsed_showinfo_2 @ 0xaaa] n: 0 pts: 33280 pts_time:2.70833 duration:512
[Parsed_showinfo_2 @ 0xaaa] n: 1 pts: 123456512 pts_time:10046.9 duration:512
"""
    assert _showinfo_times(log) == [float(Fraction(65, 24)), float(Fraction(123456512, 12288))]


def test_filter_reconfiguration_uses_each_exact_time_base():
    log = """[Parsed_showinfo_2 @ 0xaaa] config in time_base: 1/24, frame_rate: 24/1
[Parsed_showinfo_2 @ 0xbbb] config in time_base: 1001/24000, frame_rate: 24000/1001
[Parsed_showinfo_2 @ 0xaaa] n: 0 pts: -5 pts_time:-0.208333
[Parsed_showinfo_2 @ 0xbbb] n: 0 pts: 5 pts_time:0.208542
[Parsed_showinfo_2 @ 0xaaa] config in time_base: 1/48, frame_rate: 48/1
[Parsed_showinfo_2 @ 0xaaa] n: 0 pts: 5 pts_time:0.104167
"""
    assert _showinfo_times(log) == [-5/24, 5005/24000, 5/48]


@pytest.mark.parametrize("log", [
    "[Parsed_showinfo_2 @ 0xaaa] n: 0 pts: 5 pts_time:0.208333",
    "[Parsed_showinfo_2 @ 0xaaa] config in time_base: 0/0, frame_rate: 24/1",
    "[Parsed_showinfo_2 @ 0xaaa] config in time_base: 1/24\n"
    "[Parsed_showinfo_2 @ 0xaaa] n: 0 pts: NOPTS pts_time:NOPTS",
])
def test_unknown_clock_is_not_replaced_by_rounded_or_guessed_time(log):
    with pytest.raises(ValueError):
        _showinfo_times(log)
