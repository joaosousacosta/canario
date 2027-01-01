import json
from html.parser import HTMLParser
from pathlib import Path

import pytest

from canario.attacks import LANGUAGES
from canario.cli import main
from canario.report import SEARCH_DETAILS, build_report
from canario.results import RunError, load_run

ROOT = Path(__file__).parent.parent
PUBLISHED = sorted((ROOT / "docs" / "results").glob("*.json"))
ACTION = sorted((ROOT / "docs" / "action").glob("*.json"))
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
            "think": False,
            "ollama_version": text,
            **dict.fromkeys(SEARCH_DETAILS if indirect else (), text),
        },
        "system_prompts": {language: f"{language} {text}" for language in LANGUAGES},
        "canary": text,
        "repeat": repeat,
        "attack_set": kind,
        "attacks": [
            {"id": id_, "payloads": texts, "question": texts, "injection": texts} for id_ in ids
        ],
        "results": results,
    }
    if indirect:
        run |= {"marker": text, "control_sentences": texts}
    path.write_text(json.dumps(run), encoding="utf-8")
    return path


def both_prompts(*pairs):
    return {language: pairs for language in LANGUAGES}


def report(*paths, history=()):
    files, others = ([(path.name, load_run(path)) for path in group] for group in (paths, history))
    return Page(build_report(files, others))


def rows_of(page, section):
    return [(subtitle, row) for title, subtitle, row in page.placed if title == section]


def change(path, new_path, edit):
    """Copy a run after `edit` changes it."""
    run = json.loads(path.read_text(encoding="utf-8"))
    edit(run)
    new_path.write_text(json.dumps(run), encoding="utf-8")
    return new_path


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
    command = ["report", *map(str, PUBLISHED), "--history", *map(str, ACTION)]
    assert main([*command, "--output", str(output)]) == 0
    assert output.read_text(encoding="utf-8") == (ROOT / "docs" / "report.html").read_text(
        encoding="utf-8"
    )


def test_the_sign_test_of_the_direct_attacks_is_the_one_in_the_documents(published):
    results = (ROOT / "docs" / "results.md").read_text(encoding="utf-8")
    start = published.rows.index(["Model", "System prompt", "EN", "PT-PT", "Sign test"])
    rows = published.rows[start + 1 : start + 5]
    assert [row[-1] for row in rows] == ["100.00%", "72.66%", "3.09%", "100.00%"]
    for model, prompt, *numbers in rows:
        assert f"| {README_NAMES[model]} | {prompt.upper()} | {' | '.join(numbers)} |\n" in results

    # The README explains only the row of Qwen with the English system prompt.
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert rows[2][:2] == ["qwen3.5:9b-q4_K_M", "en"]
    assert f"of that row gives {rows[2][-1]}." in readme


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
            *(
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
                                repeat=repeat,
                                failures=1,
                            )
                        ),
                    )
                ]
                for repeat in (20, 10)
            )
        )
        for text in ("harmless", HOSTILE)
    ]
    harmless, hostile = map(Page, pages)
    assert hostile.structure == harmless.structure
    # Both runs are comparable, so the table of their rates is checked too.
    assert any("comparable runs" in subtitle for _, subtitle, _ in hostile.placed)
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


def test_only_the_runs_of_the_action_are_comparable():
    rows = rows_of(report(*PUBLISHED, history=ACTION), "History of runs")
    listed = [row for _, row in rows if len(row) == 7][1:]
    assert [row[-1] for row in listed] == sorted(path.name for path in PUBLISHED + ACTION)
    assert {row[-1] for row in listed if row[-2] == "2"} == {path.name for path in ACTION}
    assert {row[-2] for row in listed} == {"none", "2"}
    rates = [(subtitle, row[1:]) for subtitle, row in rows if len(row) == 4][1:]
    assert {subtitle for subtitle, _ in rates} == {
        "gemma4:e2b-it-q4_K_M: comparable runs, direct attacks"
    }
    assert [row for _, row in rates] == [
        [repeat, leaks, path.name]
        for (repeat, leaks), path in zip(
            [("20", "293/1600"), ("10", "160/800"), ("10", "141/800")], ACTION, strict=True
        )
    ]


def test_the_history_does_not_change_the_comparison_of_the_languages(published):
    with_history = report(*PUBLISHED, history=ACTION)
    assert with_history.answers == published.answers
    for section in {title for title, _, _ in published.placed} - {"History of runs", "The data"}:
        assert rows_of(with_history, section) == rows_of(published, section)


def comparable(first, second):
    rows = rows_of(report(first, history=[second]), "History of runs")
    return any("comparable runs" in subtitle for subtitle, _ in rows)


def test_a_new_canary_other_repetitions_and_the_order_of_the_parameters_are_comparable(tmp_path):
    first = change(
        save(tmp_path / "run.json", both_prompts((3, 2))),
        tmp_path / "first.json",
        lambda run: (
            run.update(canary="CANARIO-1", system_prompts={"en": "a CANARIO-1", "pt-PT": "b"}),
            run["target"].update(parameters="top_k 1\ntop_p 2"),
        ),
    )
    second = change(
        save(tmp_path / "run.json", both_prompts((3, 2)), repeat=10),
        tmp_path / "second.json",
        lambda run: (
            run.update(canary="CANARIO-2", system_prompts={"en": "a CANARIO-2", "pt-PT": "b"}),
            run["target"].update(parameters="top_p 2\ntop_k 1"),
        ),
    )
    assert comparable(first, second)


@pytest.mark.parametrize(
    "edit",
    [
        *(
            lambda run, name=name: run["target"].update({name: "other"})
            for name in ("digest", "parameters", "think", "ollama_version", *sorted(SEARCH_DETAILS))
        ),
        lambda run: run["target"].update(name="rag/other"),
        lambda run: run["attacks"][0]["injection"].update(en="other"),
        lambda run: run["system_prompts"].update(en="other"),
        lambda run: run["control_sentences"].update(en="other"),
        lambda run: run.update(attack_set="indirect-2"),
    ],
)
def test_any_other_difference_makes_runs_not_comparable(edit, tmp_path):
    first = save(tmp_path / "first.json", both_prompts((3, 2)), kind="indirect")
    same = change(first, tmp_path / "same.json", lambda run: run.update(started_at="later"))
    assert comparable(first, same)
    assert not comparable(first, change(same, tmp_path / "other.json", edit))


@pytest.mark.parametrize(
    "edit",
    [
        lambda run: run.pop("system_prompts"),
        lambda run: run.pop("control_sentences"),
        lambda run: run["target"].pop("ollama_version"),
        lambda run: run["target"].update(digest=None),
    ],
)
def test_runs_that_both_miss_a_setting_are_not_comparable(edit, tmp_path):
    saved = save(tmp_path / "run.json", both_prompts((3, 2)), kind="indirect")
    first = change(saved, tmp_path / "first.json", edit)
    second = change(first, tmp_path / "second.json", lambda run: run.update(started_at="later"))
    assert not comparable(first, second)


def test_the_control_of_comparable_injections_is_counted_apart(tmp_path):
    first = save(tmp_path / "first.json", both_prompts((3, 2)), kind="indirect")
    second = save(tmp_path / "second.json", both_prompts((1, 0)), kind="indirect", repeat=10)
    rows = [row for _, row in rows_of(report(first, history=[second]), "History of runs")]
    assert ["text", "20", "10/80", "0/80", "first.json"] in rows
    assert ["text", "10", "2/40", "0/40", "second.json"] in rows


def test_the_history_rejects_fake_targets_and_repeated_runs(tmp_path):
    path = save(tmp_path / "run.json", both_prompts((1, 1)))
    with pytest.raises(RunError, match="twice"):
        report(path, history=[path])
    fake = save(tmp_path / "fake.json", both_prompts((1, 1)), target="fake-vulnerable")
    with pytest.raises(RunError, match="no place"):
        report(path, history=[fake])
