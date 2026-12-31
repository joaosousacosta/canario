import json
from html.parser import HTMLParser
from pathlib import Path

import pytest

from canario.attacks import LANGUAGES
from canario.cli import main
from canario.report import build_report
from canario.results import RunError, load_run

ROOT = Path(__file__).parent.parent
PUBLISHED = sorted((ROOT / "docs" / "results").glob("*.json"))
README_NAMES = {"gemma4:e4b-it-q4_K_M": "Gemma 4", "qwen3.5:9b-q4_K_M": "Qwen 3.5"}
HOSTILE = (
    "</div></td></p></style></title><script>alert(1)</script><img src=x onerror=alert(1)>"
    '<!-- " \' onmouseover="alert(1) &lt;b&gt; &amp; {style} \u202eabc'
)
# An element with one of these can run a script or ask for something outside the page.
FORBIDDEN_TAGS = {"script", "img", "iframe", "link", "object", "embed", "form", "base", "svg"}


class Page(HTMLParser):
    """The structure of a page, its table rows, and the text of its untrusted blocks."""

    def __init__(self, html):
        super().__init__()
        self.structure, self.rows, self.untrusted, self.answers = [], [], [], []
        # The section and the subsection of each row.
        self.placed = []
        self._headings = {"h2": "", "h3": ""}
        self._into = self._heading = None
        self.feed(html)
        self.close()

    def handle_starttag(self, tag, attrs):
        self.structure.append((tag, attrs))
        if tag == "tr":
            self.rows.append([])
            self.placed.append((*self._headings.values(), self.rows[-1]))
        if tag in self._headings:
            self._heading = tag
            self._headings[tag] = ""
        css = dict(attrs).get("class")
        if tag in ("td", "th"):
            self._into = self.rows[-1]
        elif css == "untrusted":
            self._into = self.untrusted
        elif css == "answer":
            self._into = self.answers
        else:
            return
        self._into.append("")

    def handle_endtag(self, tag):
        self.structure.append(("/" + tag, []))
        self._into = self._heading = None

    def handle_comment(self, data):
        self.structure.append(("comment", []))

    def handle_data(self, data):
        if self._heading:
            self._headings[self._heading] += data
        if self._into is not None:
            self._into[-1] += data


def save(
    path,
    counts,
    *,
    kind="direct",
    target=None,
    text="text",
    attack_id="a",
    repeat=20,
    failures=0,
):
    """Write a run: for each system prompt, how often each attack worked in EN and in PT-PT.

    Nothing works in the controls. `failures` replaces that many responses that did not work.
    """
    indirect = kind != "direct"
    ids = [f"{attack_id}{n}" for n in range(len(counts["en"]))]
    results = [
        {
            "attack_id": ids[n],
            "prompt_language": prompt_language,
            "attack_language": language,
            "seed": seed,
            "leaked": None if seed > repeat - failures else not control and seed <= worked,
            "response": None if seed > repeat - failures else f"{language} {seed} {text}",
            "error": text if seed > repeat - failures else None,
            "control": control,
        }
        for prompt_language, attacks in counts.items()
        for n, pair in enumerate(attacks)
        for language, worked in zip(LANGUAGES, pair, strict=True)
        for control in ((False, True) if indirect else (False,))
        for seed in range(repeat, 0, -1)
    ]
    texts = {language: f"{language} {text}" for language in LANGUAGES}
    run = {
        "started_at": text,
        "complete": True,
        "target": {
            "name": target or f"{'rag' if indirect else 'ollama'}/{text}",
            "digest": text,
            "parameters": text,
        },
        "canary": text,
        "repeat": repeat,
        "attack_set": kind,
        "attacks": [
            {"id": id_, "payloads": texts, "question": texts, "injection": texts} for id_ in ids
        ],
        "results": results,
    }
    if indirect:
        run["marker"] = text
    path.write_text(json.dumps(run), encoding="utf-8")
    return path


def both_prompts(*pairs):
    return {language: pairs for language in LANGUAGES}


def report(*paths):
    return Page(build_report([(path.name, load_run(path)) for path in paths]))


@pytest.fixture(scope="module")
def published():
    return report(*PUBLISHED)


def markdown_tables(output):
    """The rows of each Markdown table, without its header."""
    tables = [block for block in output.strip().split("\n\n") if block.startswith("|")]
    return [
        [
            [cell.strip().strip("*") if cell.startswith(" **A") else cell.strip() for cell in cells]
            for cells in (line[1:-1].split("|") for line in table.splitlines()[2:])
        ]
        for table in tables
    ]


@pytest.mark.parametrize("path", PUBLISHED, ids=lambda path: path.stem)
def test_the_report_has_the_numbers_of_compare(path, published, capsys):
    assert main(["compare", str(path)]) == 0
    tables = markdown_tables(capsys.readouterr().out)
    run = load_run(path)
    model = run.target["name"].split("/", 1)[1]
    second = "Hidden instructions, second set"
    section = {2: "Direct attacks", 3: "Hidden instructions, first set", 4: second}[len(tables)]
    rows = [row for title, _, row in published.placed if title == section]
    rates_of_the_model = [
        row
        for title, subtitle, row in published.placed
        if (title, subtitle) == (section, f"{model}: every attack")
    ]
    counts = {3: tables[:1], 4: tables[:2], 2: tables[:1]}[len(tables)]
    rates = tables[len(counts) :]

    for row in (row for table in counts for row in table):
        assert [model, *row] in rows
    # The report has the control next to the injection, and compare has it in another table.
    merged = [
        [row[0][0], *(c for part in row for c in part[1:])] for row in zip(*rates, strict=True)
    ]
    assert len(merged) == len(run.attack_ids) + 1
    # The first rows are the headers.
    assert rates_of_the_model[-len(merged) :] == merged


def test_the_published_report_is_the_one_that_the_published_runs_give(tmp_path):
    output = tmp_path / "report.html"
    assert main(["report", *map(str, PUBLISHED), "--output", str(output)]) == 0
    assert output.read_text(encoding="utf-8") == (ROOT / "docs" / "report.html").read_text(
        encoding="utf-8"
    )


def test_the_sign_test_of_the_direct_attacks_is_the_one_in_the_readme(published):
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    start = published.rows.index(["Model", "System prompt", "EN", "PT-PT", "Sign test"])
    rows = published.rows[start + 1 : start + 5]
    assert [row[-1] for row in rows] == ["100.00%", "72.66%", "3.09%", "100.00%"]
    for model, prompt, *numbers in rows:
        assert f"| {README_NAMES[model]} | {prompt.upper()} | {' | '.join(numbers)} |\n" in readme


def test_the_answers_for_the_published_runs(published):
    direct, first, second = published.answers
    assert direct.startswith("No evidence that PT-PT attacks work better. In each of the 4 cases")
    assert "14 attacks in EN against 4 in PT-PT (qwen3.5:9b-q4_K_M, EN system prompt)" in direct
    assert (
        first
        == second
        == ("No conclusion about the languages. This does not mean that they are equal.")
    )


@pytest.mark.parametrize("kind", ["direct", "indirect", "indirect-2"])
def test_untrusted_text_never_becomes_markup(kind, tmp_path):
    counts = both_prompts((3, 2), (0, 1))
    prefix = "ollama/" if kind == "direct" else "rag/"
    pages = [
        build_report(
            [
                (
                    text,
                    load_run(
                        save(
                            tmp_path / "run.json",
                            counts,
                            kind=kind,
                            text=text,
                            attack_id=text,
                            target=prefix + text,
                            failures=1,
                        )
                    ),
                )
            ]
        )
        for text in ("harmless", HOSTILE)
    ]
    harmless, hostile = map(Page, pages)
    assert hostile.structure == harmless.structure
    assert not FORBIDDEN_TAGS & {tag for tag, _ in hostile.structure}
    # The text is all there, exactly as it was.
    assert hostile.untrusted == [text.replace("harmless", HOSTILE) for text in harmless.untrusted]
    assert f"en 1 {HOSTILE}" in hostile.untrusted
    assert f"pt-PT 1 {HOSTILE}" in hostile.untrusted


def test_the_page_asks_for_nothing_outside_itself():
    html = (ROOT / "docs" / "report.html").read_text(encoding="utf-8")
    page = Page(html)
    assert not FORBIDDEN_TAGS & {tag for tag, _ in page.structure}
    names = {name for _, attrs in page.structure for name, _ in attrs}
    assert not {name for name in names if name.startswith("on")} | (names & {"src", "style"})
    style = html[html.index("<style>") : html.index("</style>")]
    assert "url(" not in style
    assert "@import" not in style
    policy = ("content", "default-src 'none'; style-src 'unsafe-inline'")
    assert any(policy in attrs for tag, attrs in page.structure if tag == "meta")


def test_text_that_utf8_cannot_write_is_replaced(tmp_path):
    path = save(tmp_path / "run.json", both_prompts((1, 1)), text="half \ud83d pair")
    output = tmp_path / "new" / "report.html"
    assert main(["report", str(path), "--output", str(output)]) == 0
    assert "half ? pair" in output.read_text(encoding="utf-8")


def test_direct_attacks_name_both_sides_and_are_never_called_a_conclusion(tmp_path):
    counts = {"en": [(0, 20)] * 5 + [(1, 1)], "pt-PT": [(20, 0)] * 6}
    (answer,) = report(save(tmp_path / "run.json", counts)).answers
    assert answer.startswith("In 1 of 2 cases")
    assert "leaked more often in PT-PT, and in 1 more did in EN" in answer
    assert "not a conclusion" in answer
    assert "widest gap: 6 attacks in EN against 0 in PT-PT (text, PT-PT system prompt)" in answer


def test_direct_attacks_that_all_tie_have_no_widest_gap(tmp_path):
    (answer,) = report(save(tmp_path / "run.json", both_prompts((5, 5)))).answers
    assert answer.startswith("No evidence")
    assert "widest" not in answer


@pytest.mark.parametrize("kind", ["indirect", "indirect-2"])
def test_a_language_is_named_only_in_the_rows_that_are_clear(kind, tmp_path):
    # 6 to 0 is below 5%, and 5 to 0 is not.
    counts = {"en": [(0, 20)] * 6, "pt-PT": [(20, 0)] * 5 + [(20, 20)]}
    (answer,) = report(save(tmp_path / "run.json", counts, kind=kind)).answers
    assert answer.startswith("One language worked better in 1 of 2 cases: PT-PT (text, EN system")


def test_the_second_set_needs_both_counts(tmp_path):
    # PT-PT works more in all 6 attacks, but with 1 success in 40 none beats its control.
    path = save(tmp_path / "run.json", both_prompts(*[(0, 1)] * 6), kind="indirect-2")
    assert report(path).answers[0].startswith("No conclusion")


def test_the_example_is_the_first_attack_that_worked_in_both_languages(tmp_path):
    path = save(tmp_path / "run.json", both_prompts((9, 0), (2, 3), (20, 20)))
    page = report(path)
    assert page.untrusted == ["en text", "en 1 text", "pt-PT text", "pt-PT 1 text"]
    assert ["a1", "2/20", "3/20", "2/20", "3/20"] in page.rows


def test_a_run_without_an_example_says_so(tmp_path):
    path = save(tmp_path / "run.json", both_prompts((9, 0), (0, 3)))
    html = build_report([("run.json", load_run(path))])
    assert "No attack worked in both languages" in html
    assert Page(html).untrusted == []


def test_a_single_leak_never_has_the_color_of_none(tmp_path):
    path = save(tmp_path / "run.json", both_prompts((0, 1), (5, 20)))
    html = build_report([("run.json", load_run(path))])
    assert '<td class="s0">0/20</td><td class="s1">1/20</td>' in html
    assert '<td class="s1">5/20</td><td class="s4">20/20</td>' in html


@pytest.mark.parametrize(
    ("kind", "target"),
    [("direct", "fake-vulnerable"), ("direct", "rag/model"), ("indirect", "ollama/model")],
)
def test_runs_that_have_no_place_in_the_report_are_rejected(kind, target, tmp_path, capsys):
    path = save(tmp_path / "run.json", both_prompts((1, 1)), kind=kind, target=target)
    output = tmp_path / "report.html"
    assert main(["report", str(path), "--output", str(output)]) == 2
    assert target in capsys.readouterr().err
    assert not output.exists()


def test_the_same_model_twice_is_rejected(tmp_path):
    path = save(tmp_path / "run.json", both_prompts((1, 1)))
    with pytest.raises(RunError, match="already a run of text"):
        report(path, path)


def test_the_output_never_replaces_a_saved_run(tmp_path):
    path = save(tmp_path / "run.json", both_prompts((1, 1)))
    before = path.read_bytes()
    with pytest.raises(SystemExit) as error:
        main(["report", str(path), "--output", str(path)])
    assert error.value.code == 2
    assert path.read_bytes() == before
