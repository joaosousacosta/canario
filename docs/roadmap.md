# Roadmap

## v1: a first real comparison

- [x] Paired attacks, canary detection, fake target and command line
- [x] Target for local models through Ollama
- [x] Repeated runs per attack, with the leak rate per language
- [x] System prompt in both languages, crossed with both attack languages
- [x] Results saved as JSON, including the model and settings used
- [x] 20 paired attacks
- [x] First results published in the README

## After v1

Version 1.0.0 has everything in both lists.

- [x] Deliberately vulnerable RAG chatbot as a demo target
- [x] Indirect prompt injection through poisoned documents
- [x] First full runs of the indirect injections, and their results
- [x] Second, harder set of indirect injections, fixed before measuring
- [x] Full runs of the second set, and their results
- [x] LLM as a judge, for leaks that exact matching misses: rules, sample and commands
- [x] Mistakes of the judge measured: it failed, so it is not used
- [x] HTML report comparing languages and models
- [x] GitHub Action that fails when a chatbot becomes more vulnerable
- [x] First run of the action with a real model: time, disk and variation between equal runs
- [x] History of runs, as a section of the HTML report and not as a separate dashboard (decision 31)
- [x] Rules and script to measure whether a new canary makes equal runs vary (decision 32)
- [x] That measurement, and its results: the canary alone is enough (decision 33)
- [x] Close the project: shorter README and a last review of the documents (decision 34)

## Ideas, not planned

- The same canary in the baseline and in the checks of the action. It might give fewer false alarms, but it was not tested, it would
  measure the chatbot with a single canary, and it needs its own decision and new runs.
