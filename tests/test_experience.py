import json
from dcss_ai.experience import ExperienceRecorder, export_cases
from dcss_ai.game import DCSSGame
import pytest


def test_observations_and_review_export(tmp_path):
    g = DCSSGame(stats_path=str(tmp_path / "stats.json"))
    g._in_game = True
    g._hp, g._max_hp, g._turn = 5, 20, 42
    g._place, g._depth = "D", 2
    r = ExperienceRecorder(tmp_path, "test-model")
    def heal(params):
        assert params == {"key":"consumable:b"}
        g._hp = 12
        g._turn += 1
        return "Healed."
    original = {"name":"use_item", "handler":heal, "parameters":{}}
    wrapped = r.wrap([original], g)
    assert wrapped[0]["handler"]({"key":"consumable:b"}) == "Healed."
    assert original["handler"] is heal
    r.finish(g, "test")
    rows = [json.loads(line) for line in r.path.read_text().splitlines()]
    assert [row["event"] for row in rows] == ["run_start","action_start","action_end","run_end"]
    assert rows[1]["before"]["hp"] == 5
    assert rows[2]["after"]["hp"] == 12
    assert rows[2]["turn_delta"] == 1
    assert rows[2]["hp_delta"] == 7
    path, count = export_cases(tmp_path)
    assert count == 1
    case = json.loads(path.read_text())
    assert case["review_required"] is True
    assert "low_hp" in case["tags"]
    assert case["action"]["args"] == {"key":"consumable:b"}


def test_failure_and_synthetic_excluded(tmp_path):
    g = DCSSGame(stats_path=str(tmp_path / "stats.json"))
    g._in_game = True
    def boom(_):
        raise RuntimeError("test")
    recorder = ExperienceRecorder(tmp_path, "test", source="synthetic")
    with pytest.raises(RuntimeError):
        recorder.wrap([{"name":"rest", "handler":boom}], g)[0]["handler"]({})
    rows = [json.loads(line) for line in recorder.path.read_text().splitlines()]
    assert rows[-1]["error"] == "RuntimeError"
    assert export_cases(tmp_path)[1] == 0
