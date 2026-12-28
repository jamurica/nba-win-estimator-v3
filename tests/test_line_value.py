"""What one point of line is worth: the committed values and the way they are measured."""

import json
from datetime import date, timedelta

import numpy as np
import pytest

from nba_win_estimator import line_value
from nba_win_estimator.line_value import FULL, Q1_TEAM, Q1_TOTAL, LineValue


def test_the_committed_values_carry_their_provenance():
    values = line_value.load()
    assert set(values) == {FULL, Q1_TOTAL, Q1_TEAM}
    assert values[FULL].d == 0.022 < values[Q1_TOTAL].d < values[Q1_TEAM].d
    saved = json.loads(line_value.SETTING_FILE.read_text(encoding="utf-8"))
    assert saved["agrees_with_stage_16"] is True
    for name, group in saved["groups"].items():
        assert group["source"] and group["measured"]["games"] > 4000
        assert group["d"] <= group["measured"]["d"] < group["d"] + 0.001  # Rounded down.
        low, high = group["measured"]["interval_95"]
        assert low < group["d"] < high and values[name].reach == line_value.REACH[name]
    for name in (Q1_TOTAL, Q1_TEAM):  # The model's errors are wider than those of a line, so its value is the smaller one.
        assert saved["groups"][name]["d"] < saved["check_q1"][name]["d"]


def test_a_gain_counts_only_up_to_the_measured_reach_and_never_below_zero():
    value = LineValue(0.05, 2.0)
    assert value.gain(1.0) == pytest.approx(0.05)
    assert value.gain(2.0) == value.gain(9.0) == pytest.approx(0.10)
    assert value.gain(-1.0) == 0.0


@pytest.mark.parametrize("change", [{"d": 0.0}, {"d": 0.4}, {"reach": 0.0}])
def test_a_value_that_cannot_be_right_is_refused(tmp_path, change):
    saved = json.loads(line_value.SETTING_FILE.read_text(encoding="utf-8"))
    saved["groups"][FULL].update(change)
    (tmp_path / "bad.json").write_text(json.dumps(saved), encoding="utf-8")
    with pytest.raises(ValueError, match="cannot be right"):
        line_value.load(tmp_path / "bad.json")


def test_the_measure_finds_the_density_of_a_known_distribution():
    rng = np.random.default_rng(1)
    distance = np.round(rng.normal(0, 18, 40_000)) + 0.5
    days = [date(2024, 10, 22) + timedelta(days=int(number) // 8) for number in range(len(distance))]
    found = line_value.measured(distance, 5.0, days)
    assert found["d"] == pytest.approx(1 / (18 * np.sqrt(2 * np.pi)), abs=0.0008)
    assert found["interval_95"][0] < found["d"] < found["interval_95"][1]
    assert [row["points"] for row in found["real_gains"]] == [1, 2, 3, 4, 5]
    assert found["real_gains"][4]["gain"] == pytest.approx(5 * found["d"], abs=0.006)
    assert line_value.measured(distance, 5.0)["interval_95"][0] < found["d"]


def test_a_push_counts_half():
    assert line_value.real_gains(np.array([0.0, 0.0, 1.0, -1.0]), 1.0)[0]["gain"] == pytest.approx(0.375)


def test_the_command_never_overwrites_a_file(tmp_path):
    with pytest.raises(ValueError, match="already exists"):
        line_value.main(["--data-dir", str(tmp_path), "--output", str(line_value.SETTING_FILE)])
