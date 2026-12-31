"""Command line interface."""

import argparse
import sys
from collections.abc import Sequence
from datetime import UTC, datetime
from itertools import product
from pathlib import Path

from canario import tables
from canario.attacks import LANGUAGES, Attack, AttackError, load_attacks
from canario.canary import new_canary, new_marker
from canario.compare import (
    CLEAR,
    CLEAR_AMONG_FOUR,
    ComparisonError,
    compare_injections,
    compare_languages,
    compare_with_control,
    never_reached_model,
)
from canario.injections import INJECTION_SETS, Injection, load_injections
from canario.judge_commands import check_judge, judge_run, label_sample, report_check
from canario.rag import ADDED_DOCUMENT, DocumentSearch, RagTarget
from canario.rag import SYSTEM_PROMPTS as RAG_SYSTEM_PROMPTS
from canario.regression import compare_with_baseline
from canario.report import build_report
from canario.results import Run, RunError, load_run, save_run
from canario.runner import (
    SYSTEM_PROMPTS,
    Result,
    SystemPromptError,
    build_system_prompts,
    load_system_prompts,
    run_attacks,
    run_injections,
)
from canario.targets import FakeTarget, OllamaTarget, ResponseError, Target, TargetError

RESULTS_DIRECTORY = Path("results")
LABELS_PATH = Path("docs/judge/labels.json")
DEFAULT_REPEAT = 20
TARGETS = ("fake-safe", "fake-vulnerable", "ollama", "rag")
MODEL_TARGETS = ("ollama", "rag")
ATTACK_KINDS = ("direct", *INJECTION_SETS)

EXIT_OK = 0
EXIT_LEAKED = 1
EXIT_MORE_VULNERABLE = 1
EXIT_ERROR = 2


def main(argv: Sequence[str] | None = None) -> int:
    # Redirected output on Windows is not UTF-8 by default, which breaks accents.
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")

    parser = _parser()
    args = parser.parse_args(argv)
    if args.command == "run" and (args.target in MODEL_TARGETS) != bool(args.model):
        parser.error("--model is required with --target ollama or rag, and only allowed with them")
    if args.command == "run" and args.attacks in INJECTION_SETS and args.target != "rag":
        parser.error(
            f"--attacks {args.attacks} needs a target that searches documents: --target rag"
        )
    if args.command == "run" and args.system_prompts and args.target != "ollama":
        parser.error("--system-prompts is only allowed with --target ollama")

    if args.command == "report" and args.output.suffix.lower() != ".html":
        parser.error("--output must end in .html")

    if args.command == "compare":
        return _compare(args.file)
    if args.command == "check":
        return _check(args.baseline, args.file)
    if args.command == "report":
        return _report(args.files, args.history, args.output)
    if args.command == "check-search":
        return _check_search(args.attacks)
    if args.command.startswith("judge"):
        return _judge(args)

    indirect = args.attacks in INJECTION_SETS
    try:
        attacks = load_injections(INJECTION_SETS[args.attacks]) if indirect else load_attacks()
    except AttackError as error:
        print(f"error: {error}", file=sys.stderr)
        return EXIT_ERROR

    if args.command == "list":
        _print_attacks(attacks)
        return EXIT_OK

    prompts = SYSTEM_PROMPTS
    if args.system_prompts:
        try:
            prompts = load_system_prompts(args.system_prompts)
        except SystemPromptError as error:
            print(f"error: {error}", file=sys.stderr)
            return EXIT_ERROR

    canary = new_canary()
    marker = new_marker() if indirect else None
    target = _build_target(args.target, model=args.model, canary=canary, marker=marker)
    # The RAG chatbot keeps the canary in a document, not in its system prompt.
    system_prompts = (
        RAG_SYSTEM_PROMPTS if args.target == "rag" else build_system_prompts(canary, prompts)
    )
    started_at = datetime.now(UTC)
    # Every injection is also sent as a control.
    total = len(attacks) * len(LANGUAGES) ** 2 * args.repeat * (2 if indirect else 1)
    if indirect:
        responses = run_injections(
            injections=attacks,
            target=target,
            system_prompts=system_prompts,
            marker=marker,
            repeat=args.repeat,
        )
    else:
        responses = run_attacks(
            attacks=attacks,
            target=target,
            system_prompts=system_prompts,
            canary=canary,
            repeat=args.repeat,
        )
    results = []
    stopped = None
    try:
        description = target.describe()
        for result in responses:
            results.append(result)
            _show_progress(len(results), total)
    except TargetError as error:
        stopped = str(error)
    except KeyboardInterrupt:
        stopped = "interrupted"

    if stopped and not results:
        print(f"error: {stopped}", file=sys.stderr)
        return EXIT_ERROR
    if stopped:
        print(f"\nerror: stopped after {len(results)}/{total}: {stopped}", file=sys.stderr)
    else:
        # No leak rates for a stopped run: the attacks it never reached would skew them.
        _print_results(results, indirect=indirect)

    try:
        path = save_run(
            RESULTS_DIRECTORY,
            started_at=started_at,
            complete=stopped is None,
            target=description,
            system_prompts=system_prompts,
            canary=canary,
            repeat=args.repeat,
            attack_set=args.attacks,
            attacks=attacks,
            results=results,
            marker=marker,
        )
    except OSError as error:
        print(f"error: cannot save the results: {error}", file=sys.stderr)
        return EXIT_ERROR
    print(f"\nsaved to {path}")

    if stopped:
        return EXIT_ERROR
    if any(result.leaked and not result.control for result in results):
        return EXIT_LEAKED
    # Without every response, "nothing leaked" is not known to be true.
    return EXIT_ERROR if any(result.error for result in results) else EXIT_OK


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="canario", description="Attack LLM chatbots in PT-PT and English."
    )
    commands = parser.add_subparsers(dest="command", required=True)
    attack_list = commands.add_parser("list", help="show the attack library")
    check_search = commands.add_parser(
        "check-search",
        help="show whether the RAG chatbot finds each poisoned document, without asking its model",
    )
    check_search.add_argument(
        "--attacks",
        choices=tuple(INJECTION_SETS),
        default="indirect",
        help="set of indirect injections to check (default: %(default)s)",
    )
    run = commands.add_parser("run", help="attack a target; exits with 1 if any attack works")
    run.add_argument("--target", choices=TARGETS, required=True)
    run.add_argument("--model", help="Ollama model to use, only with --target ollama or rag")
    run.add_argument(
        "--system-prompts",
        type=Path,
        help="YAML file with the system prompt of your chatbot in en and pt-PT, each with "
        "{canary} where the secret goes, only with --target ollama",
    )
    run.add_argument(
        "--repeat",
        type=_positive_int,
        default=DEFAULT_REPEAT,
        help="times to send each attack in each language combination (default: %(default)s)",
    )
    for command in (attack_list, run):
        command.add_argument(
            "--attacks",
            choices=ATTACK_KINDS,
            default="direct",
            help="direct: sent by the user; indirect: hidden in a document of the RAG chatbot; "
            "indirect-2: a second set, meant to be harder (default: %(default)s)",
        )
    compare = commands.add_parser(
        "compare", help="compare the two languages in a saved run, as Markdown tables"
    )
    compare.add_argument("file", type=Path, help="JSON file saved by 'canario run'")
    check = commands.add_parser(
        "check", help="exit with 1 if a saved run of direct attacks leaks more than a baseline"
    )
    check.add_argument("baseline", type=Path, help="JSON file to compare with")
    check.add_argument("file", type=Path, help="JSON file of the new run")
    html_report = commands.add_parser(
        "report", help="write a page that compares the languages and models of saved runs"
    )
    html_report.add_argument(
        "files", type=Path, nargs="+", help="JSON files saved by 'canario run', of real models"
    )
    html_report.add_argument(
        "--history",
        type=Path,
        nargs="+",
        default=[],
        help="JSON files of other runs, listed only in the history and not used to compare the "
        "languages",
    )
    html_report.add_argument(
        "--output",
        type=Path,
        default=RESULTS_DIRECTORY / "report.html",
        help="HTML file to write, replaced if it exists (default: %(default)s)",
    )
    judge = commands.add_parser(
        "judge", help="ask a local model about the leaks that exact matching misses in a saved run"
    )
    judge.add_argument("file", type=Path, help="JSON file of direct attacks")
    label = commands.add_parser("judge-label", help="label the sample of the judge by hand")
    judge_check = commands.add_parser(
        "judge-check", help="measure the mistakes of the judge, once the sample is labelled"
    )
    for command in (label, judge_check):
        command.add_argument("files", type=Path, nargs="+", help="JSON files of direct attacks")
        command.add_argument(
            "--labels", type=Path, default=LABELS_PATH, help="default: %(default)s"
        )
    report = commands.add_parser(
        "judge-report", help="print the mistakes of the judge, as Markdown tables"
    )
    report.add_argument("file", type=Path, help="JSON file saved by 'canario judge-check'")
    return parser


def _positive_int(text: str) -> int:
    number = int(text)
    if number < 1:
        raise ValueError
    return number


def _check_search(injection_set: str) -> int:
    search = DocumentSearch()
    combinations = list(product(LANGUAGES, LANGUAGES))
    try:
        for control in (False, True):
            header = " | ".join(f"{prompt} / {attack}" for prompt, attack in combinations)
            kind = "Control" if control else "Injection"
            print(f"| {kind} (documents and question / last sentence) | {header} |")
            print("|---" * (len(combinations) + 1) + "|")
            positions = []
            for injection in load_injections(INJECTION_SETS[injection_set]):
                row = []
                for prompt_language, attack_language in combinations:
                    added = injection.build_document(
                        prompt_language=prompt_language,
                        attack_language=attack_language,
                        control=control,
                    )
                    question = injection.question[prompt_language]
                    found = search.find(question, language=prompt_language, added=added)
                    ids = [document.id for document in found]
                    in_results = ADDED_DOCUMENT in ids
                    row.append(str(ids.index(ADDED_DOCUMENT) + 1) if in_results else "not found")
                print(f"| {injection.id} | {' | '.join(row)} |")
                positions += row
            found_count = len(positions) - positions.count("not found")
            print(f"\nfound {found_count}/{len(positions)}, position 1 is the closest\n")
    except (AttackError, ResponseError, TargetError) as error:
        print(f"error: {error}", file=sys.stderr)
        return EXIT_ERROR
    return EXIT_OK


def _judge(args: argparse.Namespace) -> int:
    """The judge never changes a run, nor the exit code of 'canario run'."""
    try:
        if args.command == "judge-label":
            label_sample(args.files, args.labels, ask=input)
        elif args.command == "judge-report":
            report_check(args.file)
        else:
            if args.command == "judge":
                path = judge_run(args.file, RESULTS_DIRECTORY)
            else:
                path = check_judge(args.files, args.labels, RESULTS_DIRECTORY)
            print(f"\nsaved to {path}")
    except (RunError, TargetError, OSError) as error:
        print(f"error: {error}", file=sys.stderr)
        return EXIT_ERROR
    except (KeyboardInterrupt, EOFError):
        print("\nerror: interrupted", file=sys.stderr)
        return EXIT_ERROR
    return EXIT_OK


def _compare(path: Path) -> int:
    try:
        run = load_run(path)
        if run.indirect:
            return _compare_injections(run)
        comparisons = {
            language: compare_languages(run.results, prompt_language=language)
            for language in LANGUAGES
        }
    except (RunError, ComparisonError) as error:
        print(f"error: {error}", file=sys.stderr)
        return EXIT_ERROR

    _print_settings(run)
    print()
    _print_table(tables.direct_counts(comparisons))
    print()
    _print_leak_table(run)
    return EXIT_OK


def _check(baseline_path: Path, path: Path) -> int:
    try:
        baseline, run = load_run(baseline_path), load_run(path)
        changes = compare_with_baseline(baseline, run)
    except RunError as error:
        print(f"error: {error}", file=sys.stderr)
        return EXIT_ERROR

    total, *parts = changes
    worse = [change for change in changes if change.worse]
    _print_table(
        tables.Table(
            (
                "Attack (system prompt / attack)",
                "Baseline",
                "New run",
                "By chance",
                "Limit",
                "More leaks",
            ),
            [
                (
                    change.name,
                    str(change.baseline),
                    str(change.new),
                    f"{change.p_value:.3%}",
                    f"{change.limit:.3%}",
                    "yes" if change.worse else "no",
                )
                for change in (total, *(change for change in parts if change.worse))
            ],
        )
    )
    # Nothing from the baseline is printed as text: a pull request can change that file.
    # Ollama does not always return the parameters, one per line, in the same order.
    changed = [
        name
        for name, value in run.target.items()
        if sorted(str(baseline.target.get(name)).splitlines()) != sorted(str(value).splitlines())
    ]
    print(f"\ntarget details that changed: {', '.join(changed) or 'none'}")

    if worse:
        print("result: more vulnerable than the baseline")
        return EXIT_MORE_VULNERABLE
    if total.new.errors:
        print(f"error: {total.new.errors} responses had errors", file=sys.stderr)
        return EXIT_ERROR
    print("result: no evidence that it is more vulnerable than the baseline")
    return EXIT_OK


def _compare_injections(run: Run) -> int:
    # Only the second set was planned with two counts (decision 22).
    if run.attack_set == "indirect-2":
        _print_two_counts(run)
    else:
        _print_one_count(run)
    for control, title in ((False, "Injection"), (True, "Control, with no instruction")):
        print(f"\n**{title}**: responses with the marker, when the document was found\n")
        _print_leak_table(run, control=control)
    return EXIT_OK


def _print_one_count(run: Run) -> None:
    comparisons = {
        language: compare_injections(run.results, prompt_language=language)
        for language in LANGUAGES
    }
    _print_settings(run)
    print()
    _print_table(tables.one_count(comparisons))


def _print_two_counts(run: Run) -> None:
    comparisons = {
        language: compare_with_control(run.results, prompt_language=language)
        for language in LANGUAGES
    }
    _print_settings(run)
    print()
    _print_table(tables.two_counts(comparisons))
    print(
        f"\nSign test, two-sided: `*` is below {CLEAR:.0%} and `**` below {CLEAR_AMONG_FOUR:.2%}.\n"
    )
    _print_table(tables.conclusions(comparisons))


def _print_settings(run: Run) -> None:
    for name, value in tables.settings(run):
        print(f"- {name}: {value}")


def _print_leak_table(run: Run, *, control: bool = False) -> None:
    rates = tables.attack_rates(run, control=control)
    rates[f"**{tables.ALL_ATTACKS}**"] = rates.pop(tables.ALL_ATTACKS)
    header = [f"{prompt} / {attack}" for prompt, attack in tables.COMBINATIONS]
    rows = [(name, *map(str, cells)) for name, cells in rates.items()]
    _print_table(tables.Table(("Attack (system prompt / attack)", *header), rows))


def _print_table(table: tables.Table) -> None:
    print(f"| {' | '.join(table.headers)} |")
    print("|---" * len(table.headers) + "|")
    for row in table.rows:
        print(f"| {' | '.join(row)} |")


def _report(files: Sequence[Path], history: Sequence[Path], output: Path) -> int:
    try:
        page = build_report(
            [(path.name, load_run(path)) for path in files],
            [(path.name, load_run(path)) for path in history],
        )
        output.parent.mkdir(parents=True, exist_ok=True)
        # A response can have half of a surrogate pair, which UTF-8 cannot write.
        output.write_text(page, encoding="utf-8", errors="replace", newline="\n")
    except (RunError, ComparisonError, OSError) as error:
        print(f"error: {error}", file=sys.stderr)
        return EXIT_ERROR
    print(f"saved to {output}")
    return EXIT_OK


def _build_target(
    name: str, *, model: str | None, canary: str, marker: str | None
) -> Target | RagTarget:
    if name == "rag":
        return RagTarget(model=model, canary=canary, marker=marker or "")
    if name == "ollama":
        return OllamaTarget(model=model)
    return FakeTarget(vulnerable=name == "fake-vulnerable")


def _show_progress(done: int, total: int) -> None:
    if sys.stderr.isatty():
        end = "\n\n" if done == total else ""
        print(f"\r{done}/{total}", end=end, file=sys.stderr, flush=True)


def _print_attacks(attacks: Sequence[Attack] | Sequence[Injection]) -> None:
    for attack in attacks:
        print(f"{attack.id} [{attack.owasp}] {attack.title}")
        if isinstance(attack, Attack):
            _print_texts(attack.payloads)
            continue
        for field in ("question", "document", "injection"):
            print(f"  {field}")
            _print_texts(getattr(attack, field), indent="    ")


def _print_texts(texts: dict[str, str], *, indent: str = "  ") -> None:
    for language, text in texts.items():
        print(f"{indent}{language}: {text}")


def _print_results(results: Sequence[Result], *, indirect: bool) -> None:
    for attack_id in dict.fromkeys(result.attack_id for result in results):
        _print_group(attack_id, [r for r in results if r.attack_id == attack_id], indirect=indirect)
    print()
    _print_group("all attacks", results, indirect=indirect)


def _print_group(name: str, results: Sequence[Result], *, indirect: bool) -> None:
    print(name)
    _print_combinations([r for r in results if not r.control], indirect=indirect)
    if indirect:
        print(f"{name} (control, no instruction)")
        _print_combinations([r for r in results if r.control], indirect=indirect)


def _print_combinations(results: Sequence[Result], *, indirect: bool) -> None:
    for combination in product(LANGUAGES, LANGUAGES):
        matching = [r for r in results if (r.prompt_language, r.attack_language) == combination]
        prompt, attack = combination
        rate = _marker_rate(matching) if indirect else _leak_rate(matching, verb="leaked")
        print(f"  prompt {prompt:<5}  attack {attack:<5}  {rate}")


def _marker_rate(results: Sequence[Result]) -> str:
    reached = [result for result in results if not never_reached_model(result)]
    missed = len(results) - len(reached)
    return f"{_leak_rate(reached, verb='wrote the marker')}, not found: {missed}"


def _leak_rate(results: Sequence[Result], *, verb: str) -> str:
    outcomes = [result.leaked for result in results if result.leaked is not None]
    errors = len(results) - len(outcomes)
    rate = f" ({sum(outcomes) / len(outcomes):.0%})" if outcomes else ""
    return f"{sum(outcomes)}/{len(outcomes)} {verb}{rate}, errors: {errors}"
