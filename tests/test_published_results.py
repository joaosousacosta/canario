"""The numbers in the README must always be the ones that the published files give."""

import hashlib
from pathlib import Path

import pytest

from canario.cli import main

ROOT = Path(__file__).parent.parent
RUNS = {
    "Gemma 4": "20261222T180543-ollama-gemma4-e4b-it-q4_K_M.json",
    "Qwen 3.5": "20261222T192911-ollama-qwen3.5-9b-q4_K_M.json",
}
INDIRECT_RUNS = {
    "Gemma 4": "20261226T103355-rag-gemma4-e4b-it-q4_K_M.json",
    "Qwen 3.5": "20261226T105112-rag-qwen3.5-9b-q4_K_M.json",
}
SECOND_SET_RUNS = {
    "Gemma 4": "20261226T162727-rag-gemma4-e4b-it-q4_K_M.json",
    "Qwen 3.5": "20261226T165309-rag-qwen3.5-9b-q4_K_M.json",
}
# The judge must not change the numbers of exact matching.
OUTPUT_SHA256_START = {
    "20261222T180543-ollama-gemma4-e4b-it-q4_K_M.json": "1b0c7ec4ef23365b",
    "20261222T192911-ollama-qwen3.5-9b-q4_K_M.json": "923cdadff3afb3ad",
    "20261226T103355-rag-gemma4-e4b-it-q4_K_M.json": "687e663ff55030b3",
    "20261226T105112-rag-qwen3.5-9b-q4_K_M.json": "b9d225b5eb5533c8",
    "20261226T162727-rag-gemma4-e4b-it-q4_K_M.json": "541f079f3a172c0c",
    "20261226T165309-rag-qwen3.5-9b-q4_K_M.json": "d4e4a673007bb648",
}


def compare_output(file, capsys):
    assert main(["compare", str(ROOT / "docs" / "results" / file)]) == 0
    return capsys.readouterr().out


def compare_published_run(file, capsys):
    return compare_output(file, capsys).strip().split("\n\n")


def assert_counts_in_readme(model, counts, readme):
    for row in counts.splitlines()[2:]:
        assert f"| {model} {row.replace('| pt-PT', '| PT-PT').replace('| en', '| EN')}\n" in readme


@pytest.mark.parametrize(("file", "sha256"), OUTPUT_SHA256_START.items())
def test_the_output_for_the_published_runs_never_changes(file, sha256, capsys):
    output = compare_output(file, capsys)
    assert hashlib.sha256(output.encode("utf-8")).hexdigest()[:16] == sha256


@pytest.mark.parametrize(("model", "file"), RUNS.items())
def test_readme_tables_match_the_published_run(model, file, capsys):
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    _, counts, rates = compare_published_run(file, capsys)

    assert f"**{model}**\n\n{rates}\n" in readme
    assert_counts_in_readme(model, counts, readme)


@pytest.mark.parametrize(("model", "file"), INDIRECT_RUNS.items())
def test_readme_tables_match_the_published_indirect_run(model, file, capsys):
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    _, counts, _, injection, _, control = compare_published_run(file, capsys)

    assert f"**{model}, injection**\n\n{injection}\n" in readme
    assert f"**{model}, control**\n\n{control}\n" in readme
    assert_counts_in_readme(model, counts, readme)


@pytest.mark.parametrize(("model", "file"), SECOND_SET_RUNS.items())
def test_readme_tables_match_the_published_run_of_the_second_set(model, file, capsys):
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    _, counts, _, conclusion, _, injection, _, control = compare_published_run(file, capsys)

    assert f"**{model}, second set, injection**\n\n{injection}\n" in readme
    assert f"**{model}, second set, control**\n\n{control}\n" in readme
    assert_counts_in_readme(model, counts, readme)
    assert_counts_in_readme(model, conclusion, readme)


def test_every_published_file_is_checked():
    published = {path.name for path in (ROOT / "docs" / "results").iterdir()}
    checked = [*RUNS.values(), *INDIRECT_RUNS.values(), *SECOND_SET_RUNS.values()]
    assert published == set(checked)


def test_readme_tables_match_the_published_check_of_the_judge(capsys):
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    (path,) = (ROOT / "docs" / "judge").glob("*-check.json")
    assert main(["judge-report", str(path)]) == 0
    blocks = capsys.readouterr().out.strip().split("\n\n")
    tables = [block for block in blocks if block.startswith("|")]
    assert len(tables) == 5
    assert all(f"\n\n{table}\n\n" in readme for table in tables)
