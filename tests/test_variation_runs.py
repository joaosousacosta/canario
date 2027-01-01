"""The runs of decision 33, read with the rules of decision 32."""

from pathlib import Path

import measure_variation as mv

ROOT = Path(__file__).parent.parent
RUNS = ROOT / "docs" / "variation"
CANARY_MATTERS = (
    "Each model was measured with a single canary, and in Gemma 4 E2B a new one changed the leaks, "
    "so some attacks could change side"
)
NOT_KNOWN = (
    "Each model was measured with a single canary, and the effect of another one is not known"
)


def read_as_one_line(path):
    return " ".join(path.read_text(encoding="utf-8").split())


def test_the_published_report_and_limitation_are_those_of_the_files(capsys):
    assert mv.main(["report", str(RUNS)]) == 0
    printed = capsys.readouterr().out.strip()
    conclusion = printed.splitlines()[-1]
    readme = read_as_one_line(ROOT / "README.md")
    guide = read_as_one_line(ROOT / "docs" / "github-action.md")
    results = read_as_one_line(ROOT / "docs" / "results.md")
    matters = conclusion in (mv.PARTLY, mv.ENOUGH)
    alarms = printed.split("Checks that would fail: ")[1].split(",")[0]

    assert f"```text\n{printed}\n```" in (ROOT / "docs" / "decisions.md").read_text(
        encoding="utf-8"
    )
    for document in (readme, guide):
        assert f"{alarms} checks between runs that differed only in the canary" in document
    for document in (readme, results):
        assert (CANARY_MATTERS in document, NOT_KNOWN in document) == (matters, not matters)


def test_the_same_canary_gave_the_same_responses():
    (*runs, reference), _ = mv.load_measurement(RUNS)

    assert runs[0].results == reference.results
