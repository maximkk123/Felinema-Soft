"""Generated duration is a checked promise; local model brevity cannot pass silently."""
import json
from types import SimpleNamespace

import pytest

from autotube.models import StoryConfig
from autotube.story import _generate_narration, _validate_generated_duration, estimate_story


class TextClient:
    def __init__(self, values):
        self.values = iter(values)
        self.prompts = []

    def generate_text(self, prompt, model, **kwargs):
        self.prompts.append(prompt)
        return next(self.values)


def generate(config, client, tmp_path):
    context = SimpleNamespace(check_cancel=lambda: None, progress=lambda *_: None)
    return _generate_narration(config, client, "Current part: a sailor repairs a lamp.",
                               target_seconds=20, stage="script", scene_id="part-001", output_dir=tmp_path, ctx=context)


def adequate_text():
    return ("Смотритель заметил, что стекло фонаря покрылось солью после ночного шторма. "
            "Он осторожно поднял металлическую крышку и протёр каждую грань мягкой тканью. "
            "Внизу у пристани рыбак проверял верёвки и время от времени смотрел на башню. "
            "Когда лампа загорелась ровным светом, смотритель открыл окно и махнул рукой. "
            "Рыбак ответил, поднял парус и направил лодку к выходу из гавани.")


def test_local_short_draft_gets_bounded_meaningful_rewrite(tmp_path):
    client = TextClient(["Маяк сломался.", adequate_text()])
    result = generate(StoryConfig(input_mode="idea", text_provider="local_model"), client, tmp_path)
    assert result == adequate_text()
    assert len(client.prompts) == 2
    assert "Previous draft:" in client.prompts[1]
    assert "without changing its events" in client.prompts[1]
    reports = [json.loads(p.read_text(encoding='utf-8')) for p in sorted(tmp_path.glob("*.json"))]
    assert [r["accepted"] for r in reports] == [False, True]


def test_local_continued_underwriting_stops_after_two_rewrites(tmp_path):
    client = TextClient(["Краткий пересказ."] * 3)
    with pytest.raises(ValueError, match="две бесплатные доработки"):
        generate(StoryConfig(input_mode="idea", text_provider="local_model"), client, tmp_path)
    assert len(client.prompts) == 3
    assert len(list(tmp_path.glob("*.json"))) == 3


def test_paid_short_draft_never_issues_unestimated_rewrite(tmp_path):
    client = TextClient(["Краткий пересказ."])
    with pytest.raises(ValueError, match="Дополнительный платный запрос не отправлен"):
        generate(StoryConfig(input_mode="idea", text_provider="fal"), client, tmp_path)
    assert len(client.prompts) == 1


def test_repeated_paragraph_cannot_fill_generated_duration(tmp_path):
    text = adequate_text() + "\n\n" + adequate_text()
    client = TextClient([text] * 3)
    with pytest.raises(ValueError, match="не написала достаточный"):
        generate(StoryConfig(input_mode="idea", text_provider="local_model"), client, tmp_path)
    assert json.loads((tmp_path / "part-001-attempt-03.json").read_text(encoding='utf-8'))["repeated_paragraph"]


@pytest.mark.parametrize("settings", [{"input_mode": "idea"}, {"adapt_script": True}])
def test_generated_measured_duration_cannot_silently_underfill(settings):
    config = StoryConfig(target_duration_seconds=600, **settings)
    with pytest.raises(ValueError, match="Изображения ещё не создавались"):
        _validate_generated_duration(config, 150)
    _validate_generated_duration(config, 600)


def test_own_unadapted_script_keeps_natural_length():
    _validate_generated_duration(StoryConfig(script_text="Кот уснул.", target_duration_seconds=600), 2)


def test_estimate_counts_exact_paid_outline_and_parts():
    config = StoryConfig(input_mode="idea", target_duration_seconds=60, generation_count=100, text_provider="fal")
    estimate = estimate_story(config)
    assert next(s for s in estimate["stages"] if s["stage"] == "script")["units"] == 1 + config.narration_part_count()
    assert StoryConfig(input_mode="idea", target_duration_seconds=720, generation_count=20, text_provider="local_model").narration_part_count() == 8
