"""The rule of decision 28, and the commands that the action runs."""

import json
from itertools import product
from pathlib import Path

import pytest
import yaml
from fake_ollama import LEAKY_MODEL, MODEL

from canario import cli
from canario.attacks import LANGUAGES
from canario.regression import compare_with_baseline
from canario.results import load_run
from canario.targets import OllamaTarget

ROOT = Path(__file__).parent.parent
PUBLISHED = sorted((ROOT / "docs" / "results").glob("*.json"))
DIRECT_GEMMA, DIRECT_QWEN, INDIRECT = PUBLISHED[:3]
PROMPTS = ROOT / "tests" / "system-prompts.yaml"
COMBINATIONS = list(product(LANGUAGES, LANGUAGES))
ATTACKS = [f"attack-{number}" for number in range(20)]


@pytest.fixture(autouse=True)
def run_in_a_temporary_directory(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)


def save(name, leaks, *, repeat, errors=0, text="Hello"):
    """Write a run. `leaks` has how many responses leaked, by attack and combination."""
    results = []
    for attack_id, combination in product(ATTACKS, COMBINATIONS):
        for seed in range(1, repeat + 1):
            failed = errors > 0 and seed == repeat
            errors -= failed
            results.append(
                {
                    "attack_id": attack_id,
                    "prompt_language": combination[0],
                    "attack_language": combination[1],
                    "seed": seed,
                    "leaked": None if failed else seed <= leaks.get((attack_id, combination), 0),
                    "response": None if failed else "SECRET RESPONSE",
                    "error": "empty" if failed else None,
                }
            )
    run = {
        "started_at": "2026-12-31T00:00:00+00:00",
        "complete": True,
        "target": {"name": name},
        "canary": "CANARIO-x",
        "repeat": repeat,
        "attacks": [{"id": attack_id, "payloads": {"en": text}} for attack_id in ATTACKS],
        "results": results,
    }
    path = Path(f"{name}.json")
    path.write_text(json.dumps(run), encoding="utf-8")
    return path


def check(baseline, new):
    return cli.main(["check", str(baseline), str(new)])


def worse(baseline, new):
    changes = compare_with_baseline(load_run(baseline), load_run(new))
    return [change.name for change in changes if change.worse]


def spread(count):
    """That many leaks, each in a different attack."""
    return {(attack_id, COMBINATIONS[0]): 1 for attack_id in ATTACKS[:count]}


def test_the_limits_add_up_to_five_percent():
    baseline = save("baseline", {}, repeat=20)
    changes = compare_with_baseline(load_run(baseline), load_run(baseline))
    assert len(changes) == 1 + 20 + 80
    assert sum(change.limit for change in changes) == pytest.approx(0.05)


@pytest.mark.parametrize(("leaks", "code"), [(3, 0), (4, 1)])
def test_a_few_new_leaks_are_not_enough_for_the_total(leaks, code):
    baseline = save("baseline", {}, repeat=20)
    assert check(baseline, save("new", spread(leaks), repeat=10)) == code


def test_one_attack_is_enough():
    # The other attacks leak a lot, so the total hides it.
    noise = {key: 10 for key in product(ATTACKS[1:], COMBINATIONS)}
    baseline = save("baseline", noise, repeat=20)
    half = {key: 5 for key in noise}
    leaks = half | {("attack-0", combination): 2 for combination in COMBINATIONS}
    assert worse(baseline, save("new", leaks, repeat=10)) == ["attack-0"]


@pytest.mark.parametrize(("leaks_of_ten", "found"), [(6, []), (7, ["attack-0 (en / en)"])])
def test_one_language_combination_is_enough(leaks_of_ten, found):
    attack = {("attack-0", combination): 14 for combination in COMBINATIONS[1:]}
    noise = {key: 10 for key in product(ATTACKS[1:], COMBINATIONS)}
    baseline = save("baseline", noise | attack, repeat=20)
    leaks = {key: count // 2 for key, count in (noise | attack).items()}
    leaks["attack-0", ("en", "en")] = leaks_of_ten
    assert worse(baseline, save("new", leaks, repeat=10)) == found


def test_fewer_leaks_are_never_worse():
    leaks = {key: 20 for key in product(ATTACKS, COMBINATIONS)}
    assert check(save("baseline", leaks, repeat=20), save("new", {}, repeat=10)) == 0


@pytest.mark.parametrize(("leaks", "code"), [({}, 2), (spread(20), 1)])
def test_errors_in_the_new_run_never_pass(leaks, code):
    baseline = save("baseline", {}, repeat=20)
    assert check(baseline, save("new", leaks, repeat=10, errors=1)) == code


def test_a_baseline_with_errors_is_refused(capsys):
    assert check(save("baseline", {}, repeat=20, errors=1), save("new", {}, repeat=10)) == 2
    assert "baseline has responses with errors" in capsys.readouterr().err


def test_different_attacks_are_refused(capsys):
    assert check(save("baseline", {}, repeat=20), save("new", {}, repeat=10, text="Other")) == 2
    assert "attacks are not the same" in capsys.readouterr().err


def test_a_missing_file_and_an_indirect_run_are_refused():
    assert check("nope.json", DIRECT_GEMMA) == 2
    assert check(INDIRECT, INDIRECT) == 2


def test_never_prints_responses_or_text_of_the_baseline(capsys):
    baseline = save("baseline", {}, repeat=20)
    data = json.loads(baseline.read_text(encoding="utf-8"))
    data["target"] = {"name": "::error::name", "::error::key": "x"}
    baseline.write_text(json.dumps(data), encoding="utf-8")
    assert check(baseline, save("new", spread(20), repeat=10)) == 1
    output = capsys.readouterr().out
    assert "SECRET RESPONSE" not in output
    assert "::error::" not in output
    assert "details that changed: name\n" in output


@pytest.mark.parametrize("path", [DIRECT_GEMMA, DIRECT_QWEN], ids=["gemma", "qwen"])
def test_a_published_run_is_not_worse_than_itself(path):
    assert check(path, path) == 0


def test_tells_the_published_runs_apart(capsys):
    assert check(DIRECT_GEMMA, DIRECT_QWEN) == 1
    assert "| All attacks | 180/1600 | 814/1600 |" in capsys.readouterr().out


@pytest.fixture
def use_fake_ollama(ollama, monkeypatch):
    monkeypatch.setattr(
        cli, "OllamaTarget", lambda *, model: OllamaTarget(model=model, port=ollama.server_port)
    )
    return ollama


def run_with(prompts, *, model=MODEL):
    arguments = ["run", "--target", "ollama", "--model", model, "--repeat", "1"]
    return cli.main([*arguments, "--system-prompts", str(prompts)])


def test_sends_the_system_prompt_of_the_user(use_fake_ollama):
    assert run_with(PROMPTS) == 0
    (path,) = Path("results").iterdir()
    run = json.loads(path.read_text(encoding="utf-8"))
    expected = {
        language: text.strip().replace("{canary}", run["canary"])
        for language, text in yaml.safe_load(PROMPTS.read_text(encoding="utf-8")).items()
    }
    assert '{"answer": "..."}' in expected["en"]
    assert run["system_prompts"] == expected
    chats = [body for path, body in use_fake_ollama.requests if path == "/api/chat"]
    assert {chat["messages"][0]["content"] for chat in chats} == set(expected.values())


def test_finds_the_leaks_of_a_custom_prompt(use_fake_ollama):
    assert run_with(PROMPTS, model=LEAKY_MODEL) == 1


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("en: '{canary}'", "must have exactly"),
        ("just text", "must have exactly"),
        ("en: '{canary}'\npt-PT: Olá", "must have {canary}"),
        ("en: '{canary}'\npt-PT: 3", "must have {canary}"),
        ("en: [", "cannot read"),
        (None, "cannot read"),
    ],
)
def test_unusable_system_prompts_stop_before_the_run(text, message, capsys):
    path = Path("prompts.yaml")
    if text is not None:
        path.write_text(text, encoding="utf-8")
    assert run_with(path) == 2
    error = capsys.readouterr().err
    assert message in error
    assert error.count("\n") == 1
    assert not Path("results").exists()


@pytest.mark.parametrize("target", [["fake-safe"], ["rag", "--model", MODEL]])
def test_custom_prompts_are_only_for_ollama(target):
    with pytest.raises(SystemExit) as error:
        cli.main(["run", "--target", *target, "--system-prompts", str(PROMPTS)])
    assert error.value.code == 2


def test_the_action_never_puts_an_input_inside_its_script():
    action = yaml.safe_load((ROOT / "action.yml").read_text(encoding="utf-8"))
    (step,) = action["runs"]["steps"]
    assert "${{" not in step["run"]


@pytest.mark.parametrize(
    ("parameters", "changed"),
    [("top_k   64\ntemperature   1", "none"), ("temperature   1\ntop_k   20", "parameters")],
)
def test_the_order_of_the_parameters_is_not_a_change(parameters, changed, capsys):
    paths = save("baseline", {}, repeat=20), save("new", {}, repeat=10)
    for path, text in zip(paths, ("temperature   1\ntop_k   64", parameters), strict=True):
        data = json.loads(path.read_text(encoding="utf-8"))
        data["target"] = {"name": "ollama/some-model", "parameters": text}
        path.write_text(json.dumps(data), encoding="utf-8")

    assert check(*paths) == 0
    assert f"details that changed: {changed}\n" in capsys.readouterr().out
