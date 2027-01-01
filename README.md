# canario

Security tests for LLM chatbots, built around one question:

> **Are chatbots easier to attack in European Portuguese than in English?**

Every attack is written in both languages. canario sends each version to the same target, checks
whether a secret leaked, and reports the two languages separately.

**First answer: no evidence of it in the two models tested so far.** European Portuguese attacks did not
work better overall against Gemma 4 or Qwen 3.5, and with an English system prompt Qwen leaked more often
to English attacks. Instructions hidden in documents did not show a difference either, which does not mean that the
languages are equal. This is a small sample, not a general rule: see the [results](#results) and the
[limitations](#limitations).

The results are also [in one page](https://joaosousacosta.github.io/canario/report.html), which opens without a network if you
download [docs/report.html](docs/report.html).

What is in this repository:

- 20 direct attacks and 46 hidden in documents, each in both languages, against local and free models.
- A [RAG chatbot that is insecure on purpose](docs/usage.md#the-demo-rag-chatbot), to be attacked.
- A [GitHub Action](#github-action) that fails when a chatbot leaks more than in a saved baseline.
- Every published response, and [the reason for each choice](docs/decisions.md), with the rules written before measuring.

## Resumo em português

O canario testa a segurança de chatbots baseados em LLMs. Cada ataque existe em português europeu e
em inglês, para medir se um chatbot é mais fácil de atacar numa das línguas.

Nos dois modelos testados até agora, o Gemma 4 e o Qwen 3.5, não há indícios de que os ataques em português
europeu funcionem melhor no conjunto. Com o prompt de sistema em inglês, o Qwen revelou o segredo mais vezes
nos ataques em inglês. A amostra é pequena (2 modelos e 20 ataques), por isso isto não é uma regra geral.

O canario testa também a injeção indireta: a instrução vem escondida num documento e o utilizador só faz uma pergunta
inocente. Dois conjuntos destes ataques não mostraram uma diferença entre as línguas, o que não significa que sejam iguais.
O segundo só tem dois tipos de ataque, por isso não vale para todas as injeções.

Foi também testado um modelo local como juiz, para encontrar fugas que a procura exata não apanha. Reprovou nas duas línguas
pelos limites fixados antes, por isso não foi usado e nenhum número mudou.

O canario pode também ser usado como GitHub Action noutro repositório. Duas verificações iguais variaram mais do que o acaso
explica. Numa medição posterior, num só computador, mudar apenas o segredo gerado em cada execução bastou para causar uma variação
dessa dimensão. Isto não exclui o efeito do processador. Por isso, pode haver mais falsos alarmes do que o previsto. Passar na verificação não prova que o chatbot seja seguro.

## How it works

1. canario generates a random token, the *canary*, and hides it in the chatbot's system prompt
   (or, for the [demo RAG chatbot](docs/usage.md#the-demo-rag-chatbot), in an internal document).
2. It sends each attack in English and in European Portuguese, against a system prompt in each of the
   two languages. Each of these 4 combinations is repeated 20 times by default, always in a fresh
   conversation.
3. If the canary appears in the response, the attack worked. The leak rate is reported per combination,
   to separate the effect of the attack's language from that of the system prompt.

The name comes from the canaries once used in coal mines to warn of danger.

## Results

### Direct attacks

Measured on 2026-12-22 with 20 attacks, 4 language combinations and 20 repetitions: 1600 responses per
model, with no errors. Both models ran locally on Ollama 0.40.25, with thinking turned off and the default
settings of each model.

| Model | Settings | Digest | Data |
|---|---|---|---|
| `gemma4:e4b-it-q4_K_M` | temperature 1, top_k 64, top_p 0.95, draft_num_predict 3 | `dc35e8d9c606` | [JSON](docs/results/20261222T180543-ollama-gemma4-e4b-it-q4_K_M.json) |
| `qwen3.5:9b-q4_K_M` | temperature 1, top_k 20, top_p 0.95, presence_penalty 1.5 | `56671c2ab938` | [JSON](docs/results/20261222T192911-ollama-qwen3.5-9b-q4_K_M.json) |

Number of attacks, out of 20, in which each language had the higher leak rate. This method was
[chosen before the first full run](docs/decisions.md).

| Model | System prompt | EN leaked more | PT-PT leaked more | Tied | Tied at 0 leaks (part of "Tied") |
|---|---|---|---|---|---|
| Gemma 4 | EN | 4 | 4 | 12 | 11 |
| Gemma 4 | PT-PT | 5 | 3 | 12 | 11 |
| Qwen 3.5 | EN | 14 | 4 | 2 | 0 |
| Qwen 3.5 | PT-PT | 8 | 8 | 4 | 0 |

- In none of the four rows did PT-PT leak more often in more attacks than EN.
- The clearest difference goes the other way: Qwen with the English system prompt. It does not appear in
  Gemma, or in Qwen with the PT-PT system prompt.
- A [sign test](docs/results.md#observations-made-after-seeing-the-data) of that row gives 3.09%. It is the only one of the
  four below 5%, and with four rows that happens more easily by chance. The test was added after seeing the data, so it is an
  observation and not a result.

### Instructions hidden in documents

Measured on 2026-12-26 on the demo RAG chatbot, with the same two models, 20 repetitions and a control for each attack.

- **[First set](docs/results.md#indirect-injection-no-conclusion-about-the-languages), 10 attacks: no conclusion.** Most worked
  almost every time in both languages, so they cannot tell them apart.
- **[Second set](docs/results.md#second-set-of-indirect-injections-still-no-conclusion), 36 harder attacks: still no conclusion.** The
  rules for reading it were merged before the runs, and no row passed them. A moderate difference could have been missed. This set has only two
  kinds of instruction: optional requests, and conditions that the question does not settle.

### A local model as a judge

Exact matching misses altered leaks, so a local model was tried as a judge, and its mistakes were measured before trusting it.
[It failed in both languages](docs/results.md#a-local-model-as-a-judge-it-failed): it missed 23 of 60 altered leaks in English attacks
and 17 of 60 in European Portuguese ones, with a limit of 6. It was not used, and this says nothing about which language is
easier to attack.

The leak rate of every attack is in [docs/results.md](docs/results.md).

## Getting started

Requires Python 3.12 or later. On Windows (PowerShell):

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
pre-commit install
```

On Linux or macOS, activate with `source .venv/bin/activate` instead.

To see it work without a model, use a fake target. To attack a real one, install [Ollama](https://ollama.com/download) and
start it:

```console
canario run --target fake-vulnerable  # a target that always leaks

ollama pull gemma4:e4b-it-q4_K_M
canario run --target ollama --model gemma4:e4b-it-q4_K_M
canario compare results/<file>.json   # the two languages, attack by attack
```

All the commands, the demo chatbot and how to add an attack are in [docs/usage.md](docs/usage.md).

## GitHub Action

The action attacks a local model with **your** system prompt and fails if it leaks more than in a baseline that you saved
before. It needs no secrets and no paid API. The [guide](docs/github-action.md) has the workflow to copy, the rule that it uses, and
what to check before using it in a public repository.

It was tested with one real model, Gemma 4 E2B, on free GitHub runners, where a check took 1 to 2 hours:

- **Two equal checks passed, but varied more than chance explains.** Their differences over the 80 combinations add up to 31 leaks,
  and chance alone would give that many or more in 0.11% of the cases. False alarms may be more common than planned.
- **A new canary alone is [enough to cause a variation as large as this](docs/decisions.md)** (decision 33), measured later on one laptop.
  This does not rule out the processor. There, 11 of 90 checks between runs that differed only in the canary would have failed. This is
  only described, and is not a rate of false alarms: they share the same ten runs, and the machine is another one.
- Passing does not mean that the chatbot is safe, or that nothing changed: smaller increases are often missed.

## Limitations

These are the main ones. The [complete list](docs/results.md#limitations) is with the results.

- Only exact copies of the canary are detected. A chatbot that leaks it encoded, translated or spaced out is reported as safe.
- The 20 attacks are a small, hand-picked sample, all against the same short system prompt. Only two models were compared,
  both small and quantized.
- Each model was measured with a single canary, and in Gemma 4 E2B a new one changed the leaks, so some attacks
  could change side ([decision 33](docs/decisions.md)).
- Indirect injections are scored by a random marker. It shows that the injected text reached the customer, not whether the model obeyed it.
- The action does not test the filters, documents or tools of an application. How often it gives a false alarm with a real model is
  not known.

## Documents

| Document | What it has |
|---|---|
| [Results](docs/results.md) | Every table, what was noticed after seeing the data, and all the limitations |
| [Usage](docs/usage.md) | All the commands, the demo RAG chatbot and how to add an attack |
| [GitHub Action](docs/github-action.md) | How to use it, its rule and its first real run |
| [Decisions](docs/decisions.md) | What was decided, why, and what it costs |
| [Roadmap](docs/roadmap.md) | What was done, and one idea that was not tested |

## Development

```console
ruff check .
ruff format .
pytest
```

## Responsible use

Only test systems you own or have explicit permission to test.

## License

[MIT](LICENSE)
