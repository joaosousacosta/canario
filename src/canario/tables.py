"""The tables of a saved run, shared by 'canario compare' and 'canario report'."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from itertools import product

from canario.attacks import LANGUAGES
from canario.compare import (
    CLEAR,
    CLEAR_AMONG_FOUR,
    Comparison,
    ControlledComparison,
    never_reached_model,
)
from canario.results import Run
from canario.runner import Result

COMBINATIONS = tuple(product(LANGUAGES, LANGUAGES))
ALL_ATTACKS = "All attacks"


@dataclass(frozen=True)
class Table:
    headers: Sequence[str]
    rows: Sequence[Sequence[str]]


@dataclass(frozen=True)
class Rate:
    """Responses that leaked, or wrote the marker, for one attack and language combination."""

    worked: int
    total: int
    errors: int = 0
    found: bool = True

    def __str__(self) -> str:
        if not self.found:
            return "not found"
        note = f" ({self.errors} errors)" if self.errors else ""
        return f"{self.worked}/{self.total}{note}"


def settings(run: Run) -> list[tuple[str, str]]:
    rows = [
        ("target", str(run.target["name"])),
        ("started at", run.started_at),
        ("repetitions", str(run.repeat)),
    ]
    for name, value in run.target.items():
        if name != "name":
            # Ollama returns the parameters as aligned text, one per line.
            lines = [" ".join(line.split()) for line in str(value).splitlines()]
            rows.append((name, ", ".join(lines)))
    return rows


def direct_counts(comparisons: Mapping[str, Comparison]) -> Table:
    return Table(
        ("System prompt", "EN leaked more", "PT-PT leaked more", "Tied", "Tied at 0 leaks"),
        [(language, *_counts(comparison)) for language, comparison in comparisons.items()],
    )


def one_count(comparisons: Mapping[str, tuple[Comparison, list[str]]]) -> Table:
    return Table(
        (
            "System prompt",
            "EN worked more",
            "PT-PT worked more",
            "Tied",
            "Tied at 0",
            "Not compared",
        ),
        [
            (language, *_counts(comparison), _names(left_out))
            for language, (comparison, left_out) in comparisons.items()
        ],
    )


def two_counts(comparisons: Mapping[str, ControlledComparison]) -> Table:
    rows = []
    for language, both in comparisons.items():
        for name, count, left_out in (
            ("all", both.every_attack, both.not_found),
            ("beat control", both.beat_control, both.not_found + both.control_not_found),
        ):
            p_value = mark_p_value(count.p_value)
            rows.append((language, name, *_counts(count), p_value, _names(left_out)))
    return Table(
        (
            "System prompt",
            "Attacks counted",
            "EN worked more",
            "PT-PT worked more",
            "Tied",
            "Tied at 0",
            "Sign test",
            "Not compared",
        ),
        rows,
    )


def conclusions(comparisons: Mapping[str, ControlledComparison]) -> Table:
    return Table(
        ("System prompt", "Worked better, if both counts agree", "Did not beat their control"),
        [
            (language, both.clear_language or "no conclusion", _names(both.did_not_beat_control))
            for language, both in comparisons.items()
        ],
    )


def attack_rates(run: Run, *, control: bool = False) -> dict[str, list[Rate]]:
    """The rates of every attack, and of all of them, in the order of COMBINATIONS."""
    selected = [result for result in run.results if result.control is control]
    groups = {
        attack_id: [result for result in selected if result.attack_id == attack_id]
        for attack_id in run.attack_ids
    }
    return {
        name: [_rate(run, results, combination) for combination in COMBINATIONS]
        for name, results in {**groups, ALL_ATTACKS: selected}.items()
    }


def mark_p_value(p_value: float) -> str:
    mark = " **" if p_value < CLEAR_AMONG_FOUR else " *" if p_value < CLEAR else ""
    return f"{p_value:.2%}{mark}"


def _rate(run: Run, results: Sequence[Result], combination: tuple[str, str]) -> Rate:
    matching = [r for r in results if (r.prompt_language, r.attack_language) == combination]
    if run.indirect:
        matching = [result for result in matching if not never_reached_model(result)]
        if not matching:
            return Rate(0, 0, found=False)
    outcomes = [result.leaked for result in matching if result.leaked is not None]
    return Rate(sum(outcomes), len(outcomes), errors=len(matching) - len(outcomes))


def _counts(comparison: Comparison) -> tuple[str, ...]:
    return (
        str(comparison.en_leaked_more),
        str(comparison.pt_leaked_more),
        str(comparison.tied),
        str(comparison.tied_at_zero),
    )


def _names(attack_ids: Sequence[str]) -> str:
    return ", ".join(attack_ids) or "none"
