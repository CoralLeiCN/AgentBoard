# Session purpose classification

Implemented 2026-09-07. Run an optional LLM to assign one primary purpose per session, or let an external agent submit a result. Importing and collecting telemetry do not invoke models. The `classification` feature is off by default; add it to the chosen [feature allowlist](features.md#configuration) for HTTP/UI use or CLI commands.

For turn-level experiments across multiple models, use the separate [dataset curation module](dataset-curation.md). It reviews disagreements, preserves inferred versus human-verified labels, and suggests duplicates from target user input without changing session classification.

AgentBoard-generated sessions (`producer="agentboard"`) are retained for inspection and excluded from all classification paths, including `--force` and external submissions. Use the **AgentBoard-generated** producer filter to inspect them. See [producer identity, marking and backfill rules](data-lineage.md#321-session-producer).

The [full turn-purpose encoder v1 plan](turn-classifier-plan.md) covers the Astra-labeled dataset, chronological session splits, ModernBERT truncation, Spark training/serving, evaluation and limitations. Base and Large comparisons are complete and both selected checkpoints are archived on Spark. See the [execution record](turn-classifier-run.md) for measured results, memory and evaluation limits. The session classifier below remains a separate capability.

## Categories

**Updated 2026-11-04, `session-purpose-v2`.** AgentBoard uses an application taxonomy inspired by OpenAI's [The state of enterprise AI blog post](https://openai.com/index/the-state-of-enterprise-ai-2025-report/) (8 December 2025). The direct source for six display names is the task-comparison chart on [page 14 of the linked report](https://cdn.openai.com/pdf/7ef17d82-96bf-4dd1-9df2-228f7f377a29/the-state-of-enterprise-ai_2025-report.pdf#page=14). We borrow those broad names; the chart does not establish OpenAI's complete internal taxonomy or annotation rules.

| API category | Display label | Label provenance | Our operational scope |
| --- | --- | --- | --- |
| `writing` | Writing & communication | Report chart | Draft, edit, summarize, or translate text |
| `coding` | Coding | Report chart | Implement, refactor, test, review, debug, or fix software |
| `research` | Information gathering | Report chart | Find, compare, or synthesize information |
| `analysis` | Analysis & calculations | Report chart | Analyze data or perform calculations |
| `creative-media` | Creative media | Report chart | Create or edit visual, audio, or video material |
| `guidance` | How-to & procedural guidance | Report chart | Explain a procedure, teach, or advise |
| `other` | Other / unclear | AgentBoard extension | Another purpose or insufficient evidence for a more specific label |

**AgentBoard's adaptations:**

- All operational definitions above, category boundaries, prompts and the rule to choose one dominant intended outcome are ours. Applying them to whole sessions or individual turns, selecting predecessor context, and requiring reasons are our implementation decisions.
- `other` is our fallback for both out-of-scope purposes and insufficient evidence, retained to support future category expansion. It is not one of the six labels shown in that chart; this makes no claim about other categories OpenAI may use internally.
- The separate `bug-fixing`/Debugging class in v1 was our extension. Merging it into `coding` in v2 is our alignment decision, not a published OpenAI migration or a verified reproduction of its coding boundary.
- API IDs such as `research`, aliases, taxonomy versions, datasets, model training and evaluation procedures are ours. Our results measure our task and do not reproduce the report's enterprise-usage statistics.

The `research` ID stays stable. New external submissions normalize `bug-fixing` and `debugging` to `coding`. The dashboard displays historical debugging labels as Coding; all three filter spellings include those saved labels. Raw stored results, reasons and v1 taxonomy provenance remain unchanged. `unclassified` is a list filter for missing results on sessions whose producer is not AgentBoard, not a model category. Reimports preserve labels. Reclassification explicitly replaces the saved result; there is no automatic refresh after a session grows.

Native historical experiment archives and eight-class checkpoints remain v1. **On 2026-11-05, saved local inference results received explicit v2 revisions**, now selected by current comparison, coverage and review navigation. Each revision maps `bug-fixing` to `coding` while retaining the original category/version, explanations, source probabilities and input hashes. See the [migration coverage and remaining Spark-only gap](experiment-storage.md#dataset-and-classification-coverage).

New data preparation likewise writes a separate v2 dataset, and new training requires v2. Inference from saved checkpoints keeps their declared category order and taxonomy; converting its saved result is a separate step. Review workspaces reject mixed versions. See the [classifier version boundary](../cronjob/classifier/README.md#taxonomy-versions). This merge does not itself retrain models or resolve disagreements between coding, analysis, guidance and other.

## Prompt management

Implemented 2026-09-07. Edit [prompts/session_purpose.txt](../backend/agentboard/prompts/session_purpose.txt) to change the classification instructions. Its `${categories}` placeholder receives IDs and descriptions from the shared taxonomy. The rendered prompt includes the active category definitions, and `prompt_sha256` identifies the exact rendered text supplied by AgentBoard. See the [prompts README](../backend/agentboard/prompts/README.md) for template syntax, adding prompts, and restart behavior.

## Structured output contract

Implemented 2026-09-07. [The data models](../backend/agentboard/classification.py) define the contract:

| Model | Responsibility |
| --- | --- |
| `PurposeCategory` | Enum of the seven current canonical IDs; taxonomy metadata references these members |
| `ClassificationLabel` | Model output: required enum `category` and nonblank `reason` (1–2,000 characters); extra fields forbidden |
| `ClassificationRequest` | External-agent input: adds `model` and optional `input_sha256`; accepts `debugging` and `bug-fixing` aliases |
| `ClassificationResult` | Saved/API result: adds typed timestamps, provenance, hashes, and input metadata supplied by AgentBoard |

`GET /api/v1/classification-schema` returns `ClassificationLabel.model_json_schema()`. Both the model contract and API request/result enums are inspectable in `/openapi.json`. The model generates only this payload:

```json
{"category": "coding", "reason": "The session diagnoses and fixes a checkout rounding regression."}
```

For model classification, Responses sends the generated schema in `text.format`; Chat Completions sends it in `response_format.json_schema`. Both use `type=json_schema` and `strict=true`. This is [Structured Outputs](https://developers.openai.com/api/docs/guides/structured-outputs), rather than JSON mode. A compatible model/server must support this format; schema rejection is an error and does not retry with unconstrained output. Conversation replay uses ordinary text output.

Every generated label is also validated locally. Unknown categories, missing/extra fields, blank/oversized reasons, and Markdown-wrapped JSON are rejected before persistence. Refusals and incomplete responses do not replace saved labels. The reason pattern uses an anchored full-string form so compatible decoders with full-match regex semantics still permit complete explanations.

`debugging` and `bug-fixing` are accepted only for external submissions and normalized to `coding`; generated labels must use the canonical enum. New external requests reject unknown fields, including attempts to supply provider or dummy provenance. Existing stored classifications are preserved without migration; new runs add `output_schema_sha256` for the contract used. See [contract tests](../backend/tests/test_classification_contract.py) and [wire-format tests](../backend/tests/test_responses.py).

## Run a model

Install the model extra, configure an OpenAI-compatible endpoint, then classify sessions explicitly:

```sh
uv sync --extra models
# Classification on an existing dataset; add other feature IDs when needed.
export AGENTBOARD_FEATURES=classification
export AGENTBOARD_MODEL_MODE=local
export AGENTBOARD_MODEL_BASE_URL=http://localhost:30000/v1
export AGENTBOARD_MODEL=my-model
# For a Responses API server (otherwise defaults to chat_completions):
export AGENTBOARD_MODEL_API=responses
# Optional for slower local models (default 30 seconds):
export AGENTBOARD_MODEL_TIMEOUT_SECONDS=120
# Set AGENTBOARD_MODEL_KEY if your endpoint requires authentication.
uv run agentboard classify SESSION_ID
uv run agentboard classify --all --limit 100
uv run agentboard classify --all --force
```

`--all` snapshots unclassified conversation IDs, newest first; unattributed telemetry is excluded. Explicit IDs also skip saved labels unless `--force` is set. Each result is printed as JSONL immediately, with a summary on stderr. A failed session does not stop later sessions; any failure yields exit status 1. `--limit` bounds the number selected with `--all`. Use `--config` or `--database` before `classify` to select a dataset. The command requires the `classification` feature.

`local` requires a reachable model. `auto` permits a labeled dummy fallback on missing dependencies, connection failures, or timeouts. `dummy` always uses test keyword rules. Model rejection or malformed output remains an error. Dummy labels are not LLM judgments.

For isolated development, copy the [dev profile](../config/dev.toml) to a temporary configuration, add `classification` to its feature array, keep `model_mode = "dummy"`, and set `database` to the absolute path of this worktree's independent dev database. The default dev allowlist excludes classification; environment feature settings do not override TOML. Then use that configuration for fixtures, classification and UI:

```sh
uv run agentboard --config /absolute/path/to/classification-dev.toml import examples/fixtures/codex-session.jsonl
uv run agentboard --config /absolute/path/to/classification-dev.toml classify --all
uv run agentboard --config /absolute/path/to/classification-dev.toml serve
```

In the [dev UI](http://127.0.0.1:4319), choose **Classify purpose** inside a session or **Classify this page** for unclassified rows on the current page (up to 20). Page classification runs sequentially and reports progress, dummy results, and failures. **Stop after current session** prevents subsequent requests; closing the page also stops scheduling further requests. Use the purpose filter to inspect each category or unclassified sessions. Labels show the reason and model identity; truncated input is marked **Partial transcript**. The dev TOML explicitly pins dummy mode; an environment variable does not override it.

## Live Responses API test

Implemented 2026-09-07. [The opt-in test](../backend/tests/test_classification_endpoint_e2e.py) imports four synthetic sessions into temporary databases, calls AgentBoard's classification API using a real Responses endpoint, expects `coding` for both a debugging task and an implementation task, `writing` for drafting an email, and `analysis` for calculating statistics, and verifies saved results. It requests the strict schema, checks explanatory reasons, and prints model identity, reason, schema/input hashes, and elapsed seconds. It uses `model_mode=local` with no dummy fallback, plugins, or live telemetry. Neither the collector nor dev database is used. Normal test runs skip these cases unless explicitly enabled.

```sh
uv run --extra dev pytest --run-private-e2e -q -s backend/tests/test_classification_endpoint_e2e.py
```

Live tests accept only `http://192.168.1.220:30000/v1`. The shared harness discovers a single advertised model, or uses `AGENTBOARD_E2E_CLASSIFICATION_MODEL`; multiple advertised models require a pin. Set `AGENTBOARD_E2E_CLASSIFICATION_API_KEY` if the private endpoint needs a credential. See [private model tests](testing.md#private-model-tests). The live test allows 120 seconds per request, configurable through `AGENTBOARD_E2E_CLASSIFICATION_TIMEOUT_SECONDS`; normal gateway calls retain the 30-second default. This test checks protocol compatibility and four simple purposes, not general classification accuracy. Its settings do not switch the dev dashboard out of dummy mode.

## Run an external agent

Use the same backend API as the frontend. If the worker runs through Codex, identify its client as `agentboard_classifier` so its imported rollout is marked automatically. For an already imported worker, call `PUT /api/v1/sessions/WORKER_SESSION_ID/producer` with `{"producer":"agentboard"}` before polling. Mark the worker's own session, not the session it is classifying. This preserves its logs while preventing classification of classifier sessions. Other SDK client names are not excluded automatically.

1. Read `GET /api/v1/config` for `classification_taxonomy` (version, IDs, descriptions, source), and `GET /api/v1/classification-schema` for the model JSON Schema.
2. List sessions with `GET /api/v1/sessions?category=unclassified`; follow `next_offset`. Collect candidate IDs before writing labels so the filtered pages do not shift under the worker.
3. Fetch `GET /api/v1/sessions/SESSION_ID/classification-input`. It returns ready-to-use `messages`, input/prompt hashes, selected event IDs, and truncation metadata. This read does not invoke a model.
4. Pass `messages` and the generated strict schema to your chosen LLM, or have your agent apply the included classification instructions to the transcript as data.
5. Submit `PUT /api/v1/sessions/SESSION_ID/classification` with `category`, a nonempty `reason` of at most 2,000 characters, `model`, and optionally the returned `input_sha256`.

External results are marked `provider=external` and `provenance=externally_asserted`; submitted model identity and input hash are not independently verified. The endpoint validates category and field shape, not whether an agent ran or whether its judgment is correct. [Example 09](../examples/09_external_classification.py) runs this workflow using the model gateway; an agent may also inspect normalized exports directly.

See [model data lineage](data-lineage.md#10-model-derived-data-and-continuation) for input selection, information loss, and provenance. [Automated tests](../backend/tests/test_classification.py) cover categories, validation, bounded inputs, source preference, batch behavior, and external submissions. They do not establish classification accuracy on real sessions.

**Verification, 2026-11-04:** the [routine offline checks](testing.md#routine-checks-before-handoff) passed: 710 backend tests, 55 frontend tests, Ruff, formatting, local Markdown link targets and `git diff --check`. The independent classifier suite passed 165 tests; four optional PyTorch checks and the opt-in Spark checkpoint test were skipped because their dependencies/checkpoint were unavailable. Seven live endpoint tests were deselected; no inference or retraining was performed. Synthetic regressions cover legacy checkpoint class order, explicit label projection, source hashes, taxonomy-specific curation, merged filters and frontend rendering. Browser verification was blocked because local browser use is disabled in Work settings; the isolated dummy server was stopped afterward.
