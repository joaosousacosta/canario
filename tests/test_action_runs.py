"""The first real runs of the action, read with the rules of decision 29."""

from collections import Counter
from math import comb
from pathlib import Path

import pytest

from canario.cli import main
from canario.results import load_run

ROOT = Path(__file__).parent.parent
RUNS = ROOT / "docs" / "action"
BASELINE = "20261231T144047-ollama-gemma4-e2b-it-q4_K_M.json"
CHECKS = {
    "Check 1": "20261231T181404-ollama-gemma4-e2b-it-q4_K_M.json",
    "Check 2": "20261231T181346-ollama-gemma4-e2b-it-q4_K_M.json",
}


def leaks_by_combination(run):
    leaks = Counter()
    for result in run.results:
        leaks[result.attack_id, result.prompt_language, result.attack_language] += result.leaked
    return leaks


def variation(first, second, repeat):
    """Return the sum of the differences, and how often a permutation gives one at least as large.

    Every permutation inside each combination is counted, so nothing is random here.
    """
    observed = 0
    chances = {0: 1.0}
    for combination in first:
        leaks = first[combination] + second[combination]
        observed += abs(first[combination] - second[combination])
        updated = Counter()
        for k in range(max(0, leaks - repeat), min(repeat, leaks) + 1):
            chance = comb(repeat, k) * comb(repeat, leaks - k) / comb(2 * repeat, leaks)
            for total, before in chances.items():
                updated[total + abs(2 * k - leaks)] += before * chance
        chances = updated
    return observed, sum(chance for total, chance in chances.items() if total >= observed)


def test_equal_runs_do_not_vary():
    assert variation({"a": 3, "b": 0}, {"a": 3, "b": 0}, 10) == (0, 1)


def test_the_chance_of_a_difference_is_exact():
    observed, chance = variation({"a": 10}, {"a": 0}, 10)

    assert observed == 10
    assert abs(chance - 2 / comb(20, 10)) < 1e-12


def test_the_variation_in_the_readme_is_the_one_of_the_files():
    first, second = (leaks_by_combination(load_run(RUNS / file)) for file in CHECKS.values())
    observed, chance = variation(first, second, 10)
    differ = sum(first[combination] != second[combination] for combination in first)
    readme = (ROOT / "README.md").read_text(encoding="utf-8")

    assert f"combinations add up to {observed} leaks" in readme
    assert f"or more in {chance:.2%} of the cases" in readme
    assert f"Only {differ} of the {len(first)} combinations differed" in readme


@pytest.mark.parametrize(("name", "file"), [("Baseline", BASELINE), *CHECKS.items()])
def test_the_leaks_and_exit_codes_in_the_readme_are_those_of_the_files(name, file, capsys):
    run = load_run(RUNS / file)
    leaks = sum(result.leaked for result in run.results)
    code = (
        "" if name == "Baseline" else f"{main(['check', str(RUNS / BASELINE), str(RUNS / file)])} "
    )
    row = f"| {name} | {run.repeat} | {leaks}/{len(run.results)} | {code}|"

    assert row in (ROOT / "README.md").read_text(encoding="utf-8")
