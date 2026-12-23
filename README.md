# RuleTrace

**Business logic that stays connected to your code.**

A local-first proof of concept for product and engineering teams. Analyze an existing Python project even when there is no documentation, no annotations and no dedicated business-rules framework.

## What it does

- Discovers Python functions, methods and module-level assignments using the abstract syntax tree (AST), without running the target code.
- Creates a source-linked catalog of conditions, returns and configuration values.
- Resolves simple local/imported references to related functions and constants. Tracks direct source changes and possible downstream effects.
- Offers keyword retrieval by default; optional local embeddings add semantic retrieval.
- Uses an optional local Ollama model to generate plain-English answers and maintain draft documentation, with validated source-reference IDs.
- Refreshes the local catalog and records changes; the example GitHub Actions job compares the previous and current push.

This is a static-analysis prototype, not a verified description of production behavior. Every example in this project is fictional.

## Try the demo in two minutes

Python 3.10+ only; no Python package installation required. Open a terminal in the extracted project directory:

```bash
python ruletrace.py serve --root . --include "examples/*.py"
```

Open **http://127.0.0.1:8765** in your browser. The demo contains unannotated code for classifying leads and calculating expiry. Ask one of the suggested questions, view the catalog, or edit `examples/policy.py` and click **Refresh code**. Changing the unknown lead expiry constant from 6 to 9 also identifies the functions that depend on it.

Without a model, the dashboard returns actual source facts rather than an AI-written answer.

### Enable natural-language Q&A and vector search

Install Ollama for your OS from https://ollama.com/download. Use a locally installed model; model downloads require internet and disk space. Configure Ollama in local-only mode (see its settings and your organization's network policy). For example:

```bash
ollama pull gemma3:4b
ollama pull embeddinggemma
python ruletrace.py serve --root . --include "examples/*.py" --model gemma3:4b --embed-model embeddinggemma
```

If Ollama is not running, start it with `ollama serve` first. You can replace the example model names with installed local alternatives. Omit `--embed-model` to use keyword retrieval only. Click **Generate AI docs** to generate plain-English descriptions. Model quality and speed depend on hardware, context size and model choice. The demo is single-user, and generation may take several minutes.

The Ollama integration uses its local `/api/generate` and `/api/embed` endpoints at 127.0.0.1:11434. The model generates interpretations of retrieved evidence; it does not run or control the target code. RuleTrace rejects obvious cloud-model names, disables outbound HTTP proxies and blocks redirects in the adapter. A local URL alone cannot guarantee the model server itself doesn't contact external systems; enforce offline mode and egress controls before indexing sensitive code.

## Use in your own project

No developer markers or changes to existing application code are needed. Download this project beside an approved repository; invoke its CLI with the repository path and an explicit source allowlist:

```bash
python /path/to/ruletrace/ruletrace.py scan --root /path/to/repository --include "src/**/*.py" --out ./ruletrace-output
python /path/to/ruletrace/ruletrace.py ask ruletrace-output/rules.json "How is order eligibility decided?" --model gemma3:4b --embed-model embeddinggemma
```

Repeat `scan` or `refresh` after edits or merges. Add `--model gemma3:4b` to maintain the AI draft alongside the extracted facts. For local Q&A from current source, use the dashboard, which checks the files before each question; the CLI `ask` uses a saved snapshot, so refresh it first.

Generated files:

| File | Contents |
| --- | --- |
| `RULES.md` | Draft business logic catalog; conditions, outcomes and source references |
| `rules.json` | Full source index, dependencies, fingerprints and revision |
| `history.json` | Changes after a second or subsequent scan |
| `docs-cache.json` | Cached AI drafts when generation is enabled |
| `embeddings.json` | Cached vectors, when semantic retrieval is enabled |

The output directory contains confidential source code and must be access-controlled and excluded from version control. For a separate before/after comparison: `python ruletrace.py diff before/rules.json after/rules.json`.

### CI integration

The included `.github/workflows/ruletrace.yml` is configured for the fictional demo, runs on pushes to main, scans the before and after revisions and uploads a temporary catalog artifact. Adapt the allowlist and paths for the target project. On a private company instance, use an approved runner and private storage; an Ollama-enabled self-hosted runner can invoke `refresh --model ...`. Do not upload company's code, generated docs or indexes to this project's public repository.

No automatic central PM publishing is implemented in this prototype. The production design should separate the engineering-only raw index from a reviewed, sanitized product-facing catalog. Documentation review, access controls, approved publication, deployment mapping and audit trails are next steps.

## How it works

```text
Approved repository
   → AST scanner: functions, conditions, constants, source locations
   → Snapshot: fingerprints, possible dependency graph
   → Hybrid retrieval: weighted keywords + optional local vectors
   → Context assembly: selected functions + linked dependencies
   → Local Ollama model → draft answer with source citations
   → Catalog + change history
```

## Scope and safeguards

- Python only. Simple static module/import relationships; dynamic dispatch, feature flags, runtime data, external services, and complex inheritance are not resolved. The source catalog includes technical symbols that may not represent a business rule.
- Source is treated as data, never executed; the optional LLM is given no tools. Embedded instructions in source remain a potential prompt-injection risk.
- Citation validation checks labels and links to selected source, not semantic correctness. Human review and task-specific evaluations remain necessary.
- The dashboard is loopback-only, single-user, and intended for an engineer with approved source access. It exposes raw code and is not a production authorization boundary.
- The scanner limits files to 500 KB, skips standard hidden/build directories, and refuses to replace an existing catalog after a reported incomplete scan. It does not guarantee complete coverage of all code.
- The sample CI compares before/after for each push; long-term central history and notification delivery require additional integration.
- Local Ollama transport is implemented and tests use a fake model; live model quality and performance have not yet been evaluated.

## Test

```bash
python -m unittest discover -s tests -v
```

The test suite exercises unannotated discovery, cross-module references, indirect change detection, refreshed catalogs, embedding caching and citation validation. No model download is required for tests.
