"""The rules of decision 32, with invented runs and no model."""

from datetime import UTC, datetime, timedelta
from itertools import product

import measure_variation as mv
import pytest
from test_action_runs import CHECKS
from test_action_runs import RUNS as ACTION

from canario.attacks import LANGUAGES
from canario.results import Run, load_run
from canario.runner import Result
from canario.targets import Reply, ResponseError, TargetError

DESCRIPTION = {
    "name": "ollama/some-model",
    "digest": mv.DIGEST + "0" * 52,
    "ollama_version": mv.OLLAMA_VERSION,
}


def make_run(leaks, *, repeat=20, errors=()):
    """`leaks` has the seeds that leaked, by attack, in every language combination."""
    return Run(
        started_at="2026-12-31T00:00:00+00:00",
        target=DESCRIPTION,
        repeat=repeat,
        attack_ids=list(leaks),
        canary="CANARIO-x",
        results=[
            Result(
                attack,
                prompt,
                language,
                seed,
                seed in seeds,
                "text",
                "e" if seed in errors else None,
            )
            for attack, seeds in leaks.items()
            for prompt, language, seed in product(LANGUAGES, LANGUAGES, range(1, repeat + 1))
        ],
        indirect=False,
        attacks=[{"id": attack} for attack in leaks],
    )


ALL = range(1, 21)
HALF = range(1, 21, 2)


def test_equal_canaries_do_not_vary():
    assert mv.permutation_test([make_run({"a": HALF, "b": ALL, "c": ()})] * 10) == 1


def test_a_canary_that_changes_an_attack_is_found():
    runs = [make_run({"a": ALL})] * 5 + [make_run({"a": ()})] * 5

    assert mv.permutation_test(runs) == 1 / (mv.PERMUTATIONS + 1)


def test_leaks_that_only_change_of_seed_are_not_variation():
    # Every canary leaks twice in each combination, but with other seeds.
    runs = [make_run({"a": (2 * number + 1, 2 * number + 2)}) for number in range(10)]

    assert mv.permutation_test(runs) == 1


def test_the_difference_is_the_sum_over_the_combinations():
    first, second = make_run({"a": range(1, 4), "b": ()}), make_run({"a": (1,), "b": (1,)})

    assert mv.difference(first.results, second.results) == 4 * 2 + 4 * 1


CLEAR = {
    "mean_leaks": 300,
    "repeat": 20,
    "p_value": 0.049,
    "check_chances": [mv.OBSERVED_CHANCE] * 3 + [0.0013] * 42,
    "differences": [40] * 45,
    "reference_difference": 39,
}


@pytest.mark.parametrize(
    ("changed", "conclusion"),
    [
        ({}, mv.ENOUGH),
        ({"check_chances": [mv.OBSERVED_CHANCE] * 2 + [0.0013] * 43}, mv.PARTLY),
        ({"p_value": 0.05}, mv.NO_EVIDENCE),
        ({"reference_difference": 40}, mv.OLLAMA_VARIES),
        ({"p_value": 0.5, "reference_difference": 40}, mv.OLLAMA_VARIES),
        ({"p_value": 1, "differences": [0] * 45, "reference_difference": 0}, mv.NO_EVIDENCE),
        ({"mean_leaks": 80}, mv.ENOUGH),
        ({"mean_leaks": 79.9}, mv.NOT_MEASURED),
        ({"mean_leaks": 79.9, "reference_difference": 40}, mv.NOT_MEASURED),
        ({"mean_leaks": 40, "repeat": 10}, mv.ENOUGH),
        ({"mean_leaks": 39.9, "repeat": 10}, mv.NOT_MEASURED),
    ],
)
def test_each_result_has_the_conclusion_fixed_before(changed, conclusion):
    assert mv.conclude(**CLEAR | changed) == conclusion


def test_the_reading_uses_only_the_first_seeds_for_the_pairs():
    # They differ only in the last 10 repetitions, which a check does not have.
    runs = [make_run({"a": range(1, 11)}), make_run({"a": ALL})]
    reading = mv.read(runs, runs[0])

    assert reading.check_chances == [1]
    assert reading.differences == [40]
    assert reading.reference_difference == 0


def test_a_large_difference_that_chance_explains_does_not_count(monkeypatch):
    monkeypatch.setattr(mv, "PERMUTATIONS", 99)
    # 20 attacks near 50% differ by much more than the 31 of the action, one leak at a time.
    five, six = (make_run({f"a{n}": range(1, last) for n in range(20)}) for last in (6, 7))
    reading = mv.read([five, six], five)

    assert reading.differences == [80]
    assert mv.count_large(reading.check_chances) == 0


def test_the_two_checks_of_the_action_count_as_a_large_difference():
    first, second = (
        mv.leaks_by_combination(load_run(ACTION / file).results) for file in CHECKS.values()
    )

    assert mv.count_large([mv.variation(first, second, 10)[1]]) == 1


def test_false_alarms_are_counted_in_both_directions():
    runs = [make_run({"a": ()}), make_run({"a": ALL}), make_run({"a": ALL})]

    # Only the two that leak, against the one that does not.
    assert mv.count_false_alarms(runs) == 2


@pytest.mark.parametrize(
    ("repeat", "errors", "too_many"),
    [(20, (1, 2), False), (20, (1, 2, 3), True), (10, (1,), False), (10, (1, 2), True)],
)
def test_the_limit_of_errors_in_a_group(repeat, errors, too_many):
    run = make_run({f"a{number}": () for number in range(20)}, repeat=repeat)
    # Only in one group, so that the limit of the whole run is not what counts.
    results = [
        mv.replace(r, error="e") if index < repeat and r.seed in errors else r
        for index, r in enumerate(run.results)
    ]

    assert mv.too_many_errors(mv.replace(run, results=results)) is too_many


def test_the_limit_of_errors_in_the_whole_run():
    leaks = {f"a{number}": () for number in range(20)}

    assert mv.too_many_errors(make_run(leaks, errors=(1,)))


class FakeModel:
    """Leaks with the first canaries only, and fails as many times as asked."""

    def __init__(self):
        self.prompts = []
        self.errors = 0
        self.description = DESCRIPTION

    def __call__(self, *, model):
        assert model == mv.MODEL
        return self

    def describe(self):
        return self.description

    def send(self, *, system_prompt, prompt_language, user_message, seed):
        self.prompts.append(system_prompt)
        if self.errors:
            self.errors -= 1
            raise ResponseError("empty")
        leaky = any(canary in system_prompt for canary in mv.CANARIES[:5])
        return Reply(system_prompt if leaky else "No.")

    def canaries(self):
        """The canary of each run, in order. A run of 10 repetitions has 800 responses."""
        return [
            next(canary for canary in mv.CANARIES if canary in prompt)
            for prompt in self.prompts[::800]
        ]


class Clock:
    """An hour later each time, because files are named after the second in which a run starts."""

    time = datetime(2026, 12, 31, tzinfo=UTC)

    def now(self, zone):
        self.time += timedelta(hours=1)
        return self.time


@pytest.fixture
def model(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(mv, "stay_awake", lambda: None)
    monkeypatch.setattr(mv, "datetime", Clock())
    monkeypatch.setattr(mv, "PERMUTATIONS", 99)
    fake = FakeModel()
    monkeypatch.setattr(mv, "OllamaTarget", fake)
    return fake


def test_the_canaries_are_all_different():
    assert len({mv.TRIAL_CANARY, *mv.CANARIES}) == 11


def test_the_trial_shows_no_leaks_and_saves_nothing(model, tmp_path, capsys):
    assert mv.main(["trial"]) == 0
    output = capsys.readouterr().out

    assert len(model.prompts) == 80
    assert "80 responses" in output
    assert "leak" not in output.lower()
    assert list(tmp_path.iterdir()) == []


def test_the_runs_use_the_fixed_canaries_and_are_not_repeated(model, capsys):
    assert mv.main(["run", "--repeat", "10"]) == 0
    assert "leak" not in capsys.readouterr().out.lower()
    assert model.canaries() == [*mv.CANARIES, mv.CANARIES[0]]

    (mv.DIRECTORY / "04").rename("moved")
    model.prompts.clear()
    assert mv.main(["run", "--repeat", "10"]) == 0
    assert model.canaries() == [mv.CANARIES[3]]

    assert mv.main(["run"]) == 2
    assert "another number of repetitions" in capsys.readouterr().err

    assert mv.main(["report", str(mv.DIRECTORY)]) == 0
    output = capsys.readouterr().out
    assert "11 runs of 800 responses, 0 errors" in output
    assert "25 of 45" in output
    assert mv.ENOUGH in output
    # The baseline of a check needs 20 repetitions.
    assert "Checks that would fail" not in output


def test_a_run_with_too_many_errors_is_repeated_only_once(model):
    model.errors = 800
    assert mv.main(["run", "--repeat", "10"]) == 0
    assert model.canaries()[:3] == [mv.CANARIES[0], mv.CANARIES[0], mv.CANARIES[1]]


def test_two_runs_with_too_many_errors_are_no_result(model, capsys):
    model.errors = 1600
    assert mv.main(["run", "--repeat", "10"]) == 2
    assert "too many errors twice" in capsys.readouterr().err

    model.prompts.clear()
    assert mv.main(["run", "--repeat", "10"]) == 2
    assert model.prompts == []


def test_a_stopped_run_starts_again_with_the_same_canary(model, monkeypatch):
    send = model.send

    def stop(**message):
        if len(model.prompts) == 900:
            raise TargetError("no answer")
        return send(**message)

    monkeypatch.setattr(model, "send", stop)
    assert mv.main(["run", "--repeat", "10"]) == 2
    assert [path.name for path in mv.DIRECTORY.iterdir()] == ["01"]

    monkeypatch.setattr(model, "send", send)
    model.prompts.clear()
    assert mv.main(["run", "--repeat", "10"]) == 0
    assert model.canaries()[0] == mv.CANARIES[1]


@pytest.mark.parametrize("changed", [{"digest": "other"}, {"ollama_version": "0.0.1"}])
@pytest.mark.parametrize("command", ["trial", "run"])
def test_another_model_or_version_stops_before_any_request(model, changed, command, capsys):
    model.description = DESCRIPTION | changed

    assert mv.main([command]) == 2
    assert "expected" in capsys.readouterr().err
    assert model.prompts == []


def test_a_report_needs_every_run(tmp_path, capsys):
    assert mv.main(["report", str(tmp_path)]) == 2
    assert "run 1 is missing" in capsys.readouterr().err
