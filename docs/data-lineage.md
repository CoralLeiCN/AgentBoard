# Data lineage and transformation rules

Producer identity updated **2026-09-11**. Canonical storage schema: **v11** (persistent session tags, 2026-09-15). API: **`/api/v1`**.

Input attribution, wait semantics, and their regression evidence updated **2026-09-07**.

How AgentBoard obtains, transforms, stores, and presents data, including interpretation and information loss. This documents **current implementation**, not the upstream Codex format or universal release compatibility. New Codex archives record mapping version `codex-jsonl-v7`; earlier normalized rows have no persisted mapping version.

Related: [requirements](specification.md), [architecture](architecture.md), [current correctness gaps](data-quality-gaps.md), and [deferred capabilities](backlog.md).

## 1. What a consumer can conclude

AgentBoard supports exploratory analysis, not independent reproduction of every field from retained raw evidence. Successful import establishes a committed transaction—not complete format/operation coverage or human authorship of every `user` event.

| Data | Supported interpretation | Interpretation not established |
| --- | --- | --- |
| Normalized source timestamp | The source supplied this instant, after documented format conversion. | The instant is necessarily the start/end of model computation; the source clock is accurate. |
| Historical LLM interval | A positive gap selected by the rollout state machine. | Actual model latency, GPU execution time, or complete LLM utilization. |
| Historical tool interval | Time between a call record and a paired result record, with possible clamping. | Pure tool execution time or completion of a process that yielded asynchronously. |
| Codex item timing | Reported duration or item lifetime. | Full model latency for an output-streaming item. |
| Between-turn wait | Time from a final/completion marker to the next recognized prompt. | Time actively spent considering a question; necessarily waiting for a human. |
| `kind=user` | A record matched a user-message mapping; v5 rollout inputs exclude recognized context/internal origins. | Verified human authorship. |
| `status=ok` | No mapped error condition was found, or the adapter used its default. | Correct task result, successful evaluation, or calibrated confidence. |
| Classification | A model result, dummy rule, or externally submitted label. | Ground truth or a reproducible evaluation experiment. |

Choose metrics supported by their evidence. Keep source, timing quality, completeness, and model/dummy identity visible; never combine unlike timing sources to rank performance.

## 2. The data path

```mermaid
flowchart TD
    R[Codex JSONL file] --> C[Codex adapter and state machine]
    T[OTLP JSON or protobuf request] --> O[OTLP decoder and adapter]
    C --> E[Canonical Session and Event values]
    O --> E
    E --> D[SQLite transaction]
    D --> A[Shared API and normalized export]
    A --> S[Source and quality grouped statistics]
    A --> U[Browser timeline and field-origin explanations]
    D --> M[Optional classification or conversation replay]
    M --> D
```

| Stage | Implementation | Important boundary |
| --- | --- | --- |
| File discovery and import summary | [`cli.py`](../backend/agentboard/cli.py), `main` | Directory search finds `*.jsonl`; one transaction per file. Glob selection is performed by the shell when supplied that way. |
| HTTP import and OTLP receive | [`api.py`](../backend/agentboard/api.py), `bounded_body`, `ingest`, `otlp` | Buffers a bounded request; decoding/ingestion runs in a worker. HTTP paths do not read arbitrary server file paths. |
| Historical normalization | [`adapters/codex.py`](../backend/agentboard/adapters/codex.py), `CodexAdapter.parse` | Parses file order with pending calls and turn state; never executes command text. |
| Telemetry normalization | [`otlp.py`](../backend/agentboard/otlp.py), `decode`, `normalize` | Preserves selected decoded evidence, not original wire bytes. |
| Domain and timestamp validation | [`domain.py`](../backend/agentboard/domain.py), [`timestamps.py`](../backend/agentboard/timestamps.py) | Common event kinds, timestamps, and interval validation. This is not complete validation of every upstream payload variant. |
| Identity, merging, aggregation | [`store.py`](../backend/agentboard/store.py), `ingest`, `stats` | Archives complete accepted Codex JSONL versions; no cross-source semantic deduplication. |
| Model operations | [`models.py`](../backend/agentboard/models.py) | Explicit optional operations; importing a trace never calls a model. |
| Display and provenance | [`static/app.js`](../frontend/app.js), [`static/provenance.js`](../frontend/provenance.js) | Codex field evidence is persisted by the backend and rendered by [`lineage.js`](../frontend/lineage.js); other-source descriptions remain display-time mappings. |

## 3. Raw Codex files

The accepted [compatibility policy](specification.md#35-codex-rollout-compatibility-policy) governs retention, version attribution, unsupported records, and semantic interpretation. The mappings below describe current implementation.

### 3.1 Envelope and observed variants

Rollouts are UTF-8 JSON Lines: one object per nonblank line, processed in file order without timestamp sorting. The one-based line counter includes skipped blank lines.

The general shape consumed by the adapter is:

```json
{
  "timestamp": "2026-09-06T08:51:24.032Z",
  "type": "event_msg",
  "payload": {
    "type": "user_message",
    "message": "Example prompt"
  }
}
```

Outer `type` and `payload.type` are separate discriminators. The outer timestamp dates the record; it does not necessarily measure an operation boundary.

The [synthetic fixture](../examples/fixtures/codex-session.jsonl) provides complete shareable examples, not evidence of real session activity. The separately labeled [redacted real excerpt](../examples/fixtures/codex-real-excerpt.md) preserves selected recorded structures and timings from CLI 0.153.4; its provenance documents omissions, redactions, and original line numbers.

A read-only inspection of a real session (pseudonymized here as `reviewed-session`) confirmed these shapes:

| Physical line | Outer timestamp | Outer / payload type | Relevant observation |
| --- | --- | --- | --- |
| 1 | `2026-09-06T08:51:22.805Z` | `session_meta` / absent | Metadata included both IDs, a nested timestamp, version/context/git/source fields, and base instructions. All payload fields now enter session metadata, and the full envelope is archived. |
| 8 | `2026-09-06T08:51:24.032Z` | `event_msg` / `user_message` | Contains `message` and additional audio/image/text-element fields. Only message text is used for this mapping. |
| 9 | `2026-09-06T08:51:26.870Z` | `response_item` / `reasoning` | Contains summary and encrypted-content fields. The adapter extracts summary text; it does not decrypt content. Encrypted content is preserved in the raw archive. |

That file also contained unmapped outer `world_state`/`token_usage_record` and inner `agent_message`/`thread_settings_applied` types. This single-file observation is not a format catalog. Private prompts and encrypted content are omitted.

### 3.2 Session and context mapping

| Raw location / condition | Stored value / behavior |
| --- | --- |
| First usable `session_meta.payload.id`, otherwise `payload.session_id` | `Session.id`; a nonempty string is required. Different IDs reject the import except for the immediately following inherited parent header described below. |
| `session_meta.timestamp` on the **outer envelope** | `Session.started_at`, normalized to UTC. The nested `payload.timestamp` is not used. |
| Agent default | `Session.agent = "codex"`. |
| Entire owning-session `session_meta.payload` | Copied into session metadata, including IDs, base instructions, git, `thread_source`, unknown fields, and nested structures. The inherited parent header remains raw evidence only. Store merging still uses `json_patch`; exact original values, including nulls, remain in the archive. |
| `turn_context.payload.turn_id` | Becomes current turn ID; absent key leaves the previous value. |
| Truthy `turn_context.payload.model` | Updates session metadata's `model`; subsequent updates replace it. No per-event model history is retained. |
| First recognized prompt while title is `Untitled session` | Strip text, take first line, truncate to 100 characters; blank falls back to `Untitled session`. The title is an application choice. |

Session metadata must precede other records. Repeated same-ID metadata rebuilds the parser’s Session object; section 8 defines store merging.

**Inherited parent header — implemented 2026-10-04, `codex-jsonl-v7`.** Observed Codex `0.153.4` and `0.159.2` paginated subagent rollouts start with the child's metadata, then copied parent metadata. Accept the second header only as the next nonblank record, when the first header has `history_mode="paginated"`, a recognized `source="subagent"` or `source.subagent` object, and a nonempty `forked_from_id` matching both `parent_thread_id` and the resolved subagent parent. A supplied `source.subagent.thread_spawn.parent_thread_id` must agree. The copied header's selected ID must equal that parent. Unrelated, repeated parent, late, or invalid identity changes still reject the entire normalization transaction.

For example, a first header with child ID `child`, parent/fork ID `parent`, and these markers may be followed by a `parent` header. Only `child` is created; its start time, metadata, producer and identity lineage continue to come from its own header. The parent header and every subsequent record remain in the exact raw archive. Subsequent history is normalized in the child's session view using existing mappings and input attribution; `subagent_history_start_ordinal` is retained without trimming history or deduplicating shared activity across sessions. Workspace overcounting remains [DQ-15](data-quality-gaps.md).

[Synthetic regressions](../backend/tests/test_codex_inherited_metadata.py) cover identity/lineage preservation, internal inputs, exact raw export, repeated/growing imports, feature-disabled lineage, and atomic rejection of unproven identity changes. Existing successful imports are unchanged until explicitly reimported. Previously rejected files can be reimported or their retained captures reprocessed; prior failed attempts remain recorded. No database migration is required for this mapping change.

### 3.2.1 Session producer

Implemented **2026-09-11**, schema v10 / mapping `codex-jsonl-v6`. `Session.producer` is a separate nullable SQLite column and API field. `"agentboard"` identifies application-generated sessions; `null` means unmarked, not verified human or external origin. Agent family, raw metadata, input attribution, and purpose labels remain separate.

| Input | Producer mapping |
| --- | --- |
| Codex `session_meta.payload.originator` exactly `agentboard` or `agentboard_classifier` | Inferred `"agentboard"`; the original payload remains unchanged. No prefix matching or general SDK exclusion. |
| OTLP merged attributes: `agentboard.producer=agentboard`, or `originator` / `service.name` exactly one of those client names | `"agentboard"`. Complete original attributes remain in capture; recorded producer evidence follows spans when their session identity is reconciled. |
| AgentBoard conversation replay | The application sets `"agentboard"` when creating the replay session. |
| `PUT /api/v1/sessions/{sid}/producer` with `{"producer":"agentboard"}` or `{"producer":null}` | Explicitly mark or clear an existing session without rewriting raw evidence. Unknown fields/values are rejected. This core endpoint also works when classification is disabled. |
| No recognized evidence | `null` on a new session. Later imports with no marker preserve an existing producer. |

Synthetic example: a rollout header with `originator="agentboard_classifier"` and `source="vscode"` keeps those values in `metadata`, adds `producer="agentboard"`, and remains fully browsable/exportable. `GET /sessions?producer=agentboard` finds marked sessions; `producer=unmarked` finds null values; omitted/empty includes both. Session counts and statistics still include marked sessions. The UI labels them **AgentBoard-generated**.

All purpose-classification entry points exclude marked sessions: CLI/UI batches, `category=unclassified`, classifier-input GET, classification POST, and external-label PUT. `--force` does not bypass exclusion. Saved older labels remain inspectable. The backend checks again before saving, so marking a session during an in-flight model request prevents the label write, but cannot cancel that already-started request. Other SDK services remain eligible.

The v10 migration preserves existing rows, labels, and archives, and backfills `producer` only from existing replay agent identity or the exact metadata `originator` / `service.name` matches above. It does not scan historical event attributes or fabricate missing worker identities. Reimport/reprocess recognized source data or mark the worker session explicitly to cover other existing data. A later import containing recognized producer evidence can restore a manually cleared marker.

Codex field lineage records the originator match as Inferred. Operator annotations and historical backfills have no verified per-field source link; lineage reports Unknown until matching source evidence is supplied. Producer labels are assertions/mappings, not authenticated authorship. Unmarked external classifier sessions can still be selected; workers must identify themselves before classification polling. Built-in purpose classification calls a model API directly and does not create a separate worker session.

[Producer regressions](../backend/tests/test_producer.py) cover exclusion, other SDK sessions, full raw retention, explicit marking, reimports, migrations, and late telemetry identity. [UI tests](../frontend/tests/features.test.cjs) cover visibility, filtering and classification controls.

### 3.3 Record-to-event mapping

The table describes the normalized view. Every source field and line also survives independently in the raw archive (§3.5).

`end_time` is null unless the rule explicitly creates a closed interval. Most message/lifecycle events retain the default `timing=unknown` and `status=ok`.

| Outer / payload type | Mapping | Retention / caveat |
| --- | --- | --- |
| `event_msg` / `task_started` | Updates current turn, enables LLM-gap tracking, sets anchor to outer timestamp. | Does not emit a start-marker event. |
| `response_item` / `message`, role `user` | Attributes input origin; emits `user` or `event`. Only human-attributed input closes a wait. | Joins content text. Role is not an authorship check. |
| `event_msg` / `user_message` | Attributes input origin and creates a fallback unless it matches remembered text in that origin; human-attributed input may close a wait. | Extracts `payload.message`; prompt mirrors are handled as below. |
| `response_item` / `function_call` or `custom_tool_call` | Opens pending `tool`, blocking `user_wait`, or internal input-request `event`; may first emit an estimated LLM gap. | Name, call key, arguments/input text retained. Event emitted on result or EOF. |
| `response_item` / `function_call_output` or `custom_tool_call_output` | Pairs with pending call by `payload.call_id`, closes interval, attaches output. | Unmatched output emits an `event` named `Unmatched tool output`, `status=incomplete`. |
| `response_item` / `message` or `reasoning`, excluding user branch and system/developer roles | May emit an LLM gap, then emits `assistant` named `Assistant` or `Reasoning summary`. | Extracts `content`, otherwise `summary`. Missing/empty text can remain empty. |
| Above with `payload.phase=final_answer` | After emitting, disables LLM-gap tracking and starts a possible wait. | This condition is literal; it is not inferred from the text. |
| `event_msg` / `task_complete` | Flushes fallback prompt, remembers previous completed turn, disables LLM-gap tracking, starts possible wait; emits lifecycle `event`. | Does not close a final LLM gap by itself. |
| `event_msg` / `turn_aborted` | Flushes fallback prompt, disables gap tracking and clears wait; emits lifecycle `event`, `status=interrupted`. | Does not clear pending tool calls. |
| Outer `compacted`, or `event_msg` / `thread_rolled_back` | Emits lifecycle `event` with full payload in `attributes`; clears active/anchor/wait state. | Does not apply rollback to earlier stored events; pending calls are not cleared. |
| `event_msg` / `token_count` | Emits `event`, name `Token usage`, `attributes.info=payload.info`. | Normalized events preserve reported info. The separate archive-based [usage report](#71-token-usage-and-api-value) computes totals and API value. |
| `event_msg` / `item_completed` | Emits a separate measured item event when recognized and both timing fields exist. | See section 5. |
| Valid but otherwise unhandled record | No event emitted. | Preserved in the raw archive; no skipped-type count or warning. |

All nonblank records undergo JSON/payload/timestamp access before type selection, so even an ignored malformed record can reject the file. Envelope errors identify the line; deeper mapping errors may not.

### 3.4 Text and mirror rules

`content_text` preserves strings or concatenates dictionary elements’ `text` fields with **no separator**. It ignores non-dictionary elements and does not inspect content-part type. Images, audio, encrypted reasoning, rich text-element metadata, and parts without text are not reconstructed.

A response-item user message is emitted immediately. Its text is remembered separately for each attributed origin (`human`, `context`, `internal`). An event-message mirror with exactly equal text in that origin is suppressed. A differing event-message input becomes a pending fallback; an older fallback in the same origin is emitted first. A later response-item input discards an equal fallback or emits a differing fallback. Remaining fallbacks are flushed on completion, abort, or EOF. Repeated response-item prompts are retained. Interleaved context cannot displace the remembered human prompt or its fallback.

**Timing consequence:** a suppressed non-context mirror still moves the active anchor, so the next LLM interval may start at its timestamp rather than the stored user event’s. Matching uses text/state, not source-message identity; it is not general semantic deduplication.

For call arguments, the adapter stores `str(payload.arguments)` or, if the key is absent, `str(payload.input)` with an empty default. A structured value here is Python's string representation, not guaranteed JSON. Tool output stays unchanged when already a string; other outputs use `json.dumps`.

Measured item commands use a separate conversion: strings unchanged; all-string arrays use `shlex.join`; null becomes empty; other structures use JSON serialization. No imported command is executed.


### 3.4.1 Input attribution

Implemented **2026-09-07** by [input_origin.py](../backend/agentboard/input_origin.py) and the [Codex adapter](../backend/agentboard/adapters/codex.py), mapping `codex-jsonl-v5`. Each normalized input carries `attributes.input_attribution` with `origin`, `method=codex-input-v1`, `basis`, and matching `evidence`. `transport_role` preserves `payload.role` for response items (null for event-message fallbacks); `input_record_type` joins outer/payload type. These fields distinguish normalized transport evidence from inferred authorship.

Rules run in this order:

| Evidence | Attribution / effect |
| --- | --- |
| Entire trimmed text comprises complete `<environment_context>` or `<recommended_plugins>` envelopes, or an anchored `# AGENTS.md instructions for …` header with a complete `<INSTRUCTIONS>` envelope and optional context envelopes | `context`; `kind=event`, name `Injected context`. Non-text content parts or nonempty `images`, `local_images`, or `audio` prevent text-only context classification. |
| `session_meta.payload.source` is `"subagent"` or an object containing `subagent`, or `thread_source` is `"guardian_review"` | `internal`; `kind=event`, name `Internal input`. Context rule takes precedence for context records in those sessions. |
| Entire text is an unquoted `<subagent_notification …>…</subagent_notification>` envelope, without multimodal input | `internal`, same mapping. |
| Other recognized user messages | `human`; `kind=user`, name `User input`. Basis explicitly states that human authorship is inferred. Missing session-source metadata alone does not exclude a prompt. |

Fenced/quoted markup, explanatory prose before or after an envelope, malformed wrappers, and standalone `<INSTRUCTIONS>` remain human-attributed absent an internal session source. Text is never stripped or rewritten by attribution. Full raw input retains images/audio; text extraction does not reconstruct them. Unknown context formats and unmarked automation can still be counted as human; a human submitting precisely an unquoted recognized envelope can be misclassified. No universal authorship detector is claimed.

The session API derives `input_origin` from retained metadata, with `origin=internal` or `unknown`. `source.subagent.thread_spawn.parent_thread_id`, falling back to `parent_thread_id`, supplies `parent_session_id`; a parent alone does not prove internal origin. The UI labels internal sessions and links recorded parents, whose sessions may not have been imported. Titles use the first nonempty human-attributed input. Counts, `/inputs`, `kind=user` export, and branch selection share that category; replay retains preceding context/internal input text as user-role model context while preserving its nonhuman event category and attribution in the saved replay, including subsequent branches.

Replay also retains calls marked `attributes.wait_type=input_request`, including internal calls stored as `kind=event`. Their arguments and recorded output become assistant-role transcript text and survive subsequent branches. This applies to new replays from retained history; existing saved replays are not rebuilt.

**Example:** a human turn completes at second 3, an environment envelope arrives at second 4, and the next human-attributed prompt arrives at second 9. The envelope is inspectable but contributes no prompt. The inferred wait is 6,000 ms, from 3 to 9, and still may include idle time.

**Existing data:** explicitly reimport the original rollout with `agentboard --config config/dev.toml import PATH`. No startup migration renormalizes events from archives. Matching input IDs/text/start timestamps receive current kind, name, attribution, and source links; conflicting text stays retained. For an imported prefix without conflicting [recorded line fingerprints](#8-identity-transactions-and-upgrades), remove superseded mirrors and recompute estimated LLM gaps/between-turn waits within that prefix, preserving later events. Surviving event IDs and row cursors stay stable; removed duplicate/derived rows do not. Internal blocking request classifications are corrected on matching reimport while preserving completed results during shorter retries. An excluded input-derived title is replaced by the first retained human prompt or `Untitled session`.

Raw versions remain unchanged; the v5 mapping creates a separate archive version even for identical source bytes. Conflicting/reordered source snapshots prevent gap/mirror reconciliation; such histories need a clean import of the chosen source into an isolated database. Reimport the complete rollout for complete metric correction. Old normalized rows without reimport, OTLP input authorship, and older saved replays retain earlier semantics. [Attribution tests](../backend/tests/test_input_origin.py) and [raw-source tests](../backend/tests/test_event_raw.py) cover these boundaries.

**Real-data evidence:** [three redacted excerpts](../examples/fixtures/input-origin-real/README.md) preserve 62 records from actual CLI 0.153.0/0.153.4 user and guardian sessions. Running v3/v4 on the original selected records and redacted copies produced matching per-input origins, counts, and between-turn gaps. The selected cases support environment/AGENTS/plugin-context exclusion and guardian-source classification; notification, `thread_spawn`, and quoted-markup coverage remains synthetic. These examples do not establish overall detection accuracy or human thinking time.

### 3.5 Raw archive and export

**Mandatory capture — Implemented 2026-09-08 (schema v9):** [core ingestion](../backend/agentboard/ingestion.py) captures exact supplied bytes before UTF-8, gzip, protobuf/JSON decoding or normalization. This applies to configured Codex imports and OTLP receivers even with all analysis/inspection off. `raw_archive` gates inspection only; downloads also require `export`.

`captured_payloads` stores source (`codex`, `otlp_logs`, `otlp_traces`), content type/encoding, SHA-256, byte count and a BLOB. Identity is the source/type/encoding/hash tuple; retries reuse bytes. `captures` separately records each attempt's time, payload ID, status (`pending`, `normalized`, `failed`), result and diagnostic. Original wire bytes include gzip envelopes and unknown protobuf/JSON fields. CLI uses a stable binary temporary-file snapshot; no decoding precedes capture. Filename and arbitrary HTTP headers are not stored.

Capture commits use WAL/`synchronous=FULL` before the canonical transaction; interpretation errors roll back canonical writes while retained bytes survive. HTTP import results and handled interpretation errors include `capture_id`, `capture_status` and `normalization_status`; OTLP responses also identify the capture in `X-AgentBoard-Capture-ID`. Normalization success means supported mapping completed, not that every record was recognized. `pending` is an unknown completion state after interruption or outcome-update failure. Canonical/outcome commits retain SQLite `NORMAL` semantics and may require a retry after power loss; no automatic retry or backfill runs.

Admission rejects unavailable sources, unsupported media/encoding, oversized wire bodies and saturation without claiming capture. If a fully captured gzip payload expands over the limit, normalization returns 413 and the original compressed payload remains retained. Capture/storage failures fail explicitly; retry only after resolving capacity. Bytes never supplied by the producer, including upstream-redacted content, cannot be recovered.

Inspect attempts with `GET /api/v1/captures?after=0&limit=50` and `/captures/{capture_id}` or `agentboard captures`. Export exact transport bytes with `/captures/{capture_id}/raw` or `agentboard capture-export ID > payload.bin`; content is octet-stream to avoid automatic decompression. `agentboard reprocess ID` explicitly reparses retained bytes using currently enabled source/current mappings and creates another attempt. Inspection need not be enabled for reprocessing. Existing event merge rules still apply; this is not a general rewritten-history correction engine. The capture API does not yet link individual normalized OTLP fields to byte offsets.

Schema v9 preserves prior archives and adds empty capture tables for older data. It cannot recreate uncaptured history or original OTLP wire bytes. [Capture regressions](../backend/tests/test_capture.py) verify exact bytes, unknown content, failure/retry outcomes and migration.

Implemented **2026-09-06** in [adapter](../backend/agentboard/adapters/codex.py), [storage](../backend/agentboard/store.py), [API](../backend/agentboard/api.py), and [CLI](../backend/agentboard/cli.py). Accepted UTF-8 Codex JSONL imports retain every input line as UTF-8 bytes in `raw_lines`, keyed by archive ID and one-based physical `sequence`. This includes blank lines, original timestamp spelling, whitespace, line endings, absent final newline, unknown fields/types, system/developer messages, content parts, and encrypted content. The archive does not decrypt, execute, redact, or normalize these bytes. HTTP gzip input archives the decompressed JSONL, not its compressed transport envelope. Invalid imports roll back these line archives and normalized changes, while the independent original capture remains available.

`raw_imports` records session ID, SHA-256 of concatenated source bytes, byte/line counts, archive creation time, and mapping version `codex-jsonl-v7`. Identical session/hash/mapping imports reuse an archive ID. Changed, appended, or shortened files create distinct archives and preserve prior versions. Latest means the most recently created distinct archive, not the longest file or most recent identical retry. Each distinct snapshot stores all its lines; storage grows with retained versions and has no automatic pruning.

`GET /api/v1/sessions/{sid}/raw-imports` lists archive metadata. `/raw?import_id=ID` exports one exact version; omitting the ID selects the latest. The UI's **Export raw trace** uses that default. CLI equivalents are `agentboard export SESSION_ID --raw [--import-id ID]`. Existing `/export` and input exports remain normalized. Import responses include `raw_import_ids`. No available source returns an empty version list and a 404 raw export, never reconstructed evidence.

**Event source links — Implemented 2026-09-06:** schema v6 stores each verified event's archive ID and physical source-line numbers separately in `event_raw_sources`. `GET /api/v1/sessions/{sid}/events/{event_id}/raw` returns archive metadata and exact line text. The inspector offers **Table / Normalized JSON / Raw JSONL**, retaining the selection across events and reloads.

A message or completed item links to its source record; a completed tool links to call and result, which supply its arguments and output. Unified rows fetch both underlying events’ links. Inferred LLM gaps and between-turn waits have no actual event record: Raw JSONL reports this explicitly and excludes records used only to calculate duration. This exclusion also applies to boundary links saved by earlier versions, without reimporting. Recorded `codex_item` LLM events retain their actual item record. These are event-record links, not per-field lineage; session and propagated turn context can come from earlier lines.

Links are created only when the newly parsed normalized event equals the stored event. Identical retries retain links; conflicting or shortened snapshots do not redirect existing evidence to the latest archive. Completion updates replace links when the resulting event matches; hybrid events combining older content with changed timing lose their link rather than claim an incorrect source. Existing archives are not automatically reparsed during migration. Reimport original rollouts to backfill matching events; mismatched legacy events remain unavailable. OTLP and replay report that they have no Codex JSONL source. [Source-link tests](../backend/tests/test_event_raw.py) cover exclusion of inferred boundaries (including older links), actual LLM items, delayed prompts, version binding, completion, hybrid updates, legacy backfill, and unified items.

Schema v3 adds the archive tables without reconstructing old evidence. Reimport original files to backfill older sessions and metadata. Line archives cover successful Codex JSONL normalization; independent capture also covers failed imports and complete OTLP wire bytes. Successful Codex imports currently duplicate original bytes between payload and line storage. Lossless consolidation is future optimization work. Exact round-trip, changed/shortened retry, rollback, CLI newline preservation, and migration coverage: [synthetic tests](../backend/tests/test_raw_traces.py).

### 3.6 Per-field Codex lineage

Detailed field-source computation, persistence, and these APIs require `field_lineage`; raw-inspection APIs need not be enabled. When disabled, existing mappings remain stored, with stale mappings removed if their normalized values change; ordinary event inspection and normalization continue. Enabling the feature does not automatically reconstruct missing mappings.

Implemented **2026-09-07**, schema **v7**, introduced in mapping **`codex-jsonl-v4`**. [`lineage.py`](../backend/agentboard/lineage.py) follows the rollout parser’s state; [`store.py`](../backend/agentboard/store.py) persists field evidence separately from normalized data. Import-only annotations do not enter normalized exports. The mappings cover every leaf of imported Codex events and session fields, including nested attributes/metadata, nulls, empty containers, defaults, and generated values.

| API | Result |
| --- | --- |
| `GET /api/v1/sessions/{sid}/events/{event_id}/lineage` | Stored event fields and calculated `duration_ms` when closed. |
| `GET /api/v1/sessions/{sid}/lineage` | Stored session fields, including merged metadata; classification has no import lineage. |

Responses identify `version=field-lineage-v1`. `fields` uses JSON Pointer keys (for example `/attributes/item/duration/secs`; literal `~` and `/` in keys escape to `~0` and `~1`). Each entry includes its stored `value`, `origin`, transformation `method`, `available`, `import_id`, and `sources`. Each source identifies an archive ID, one-based physical line, JSON Pointer, role, whether the raw key was `present`, and its decoded value. `archives` supplies hashes and mapping versions; `records` supplies deduplicated exact line text. Pointers may select a whole container when a transformation consumes it, such as joining content parts. An empty pointer selects the record; `physical_line` means the line position itself is an input.

`available` means the field has a verified mapping, including an explicit application default; it does not mean the raw field exists or the interpretation is certain. Null and empty values retain their mapping. An absent key has `present=false`; a present JSON null has `present=true, value=null`. Application constants have no raw input. SQLite `row_id` is Calculated bookkeeping, and duration lists its start/end field inputs. Unmapped legacy values are Unknown with `available=false`; source-derived values are never reconstructed from the latest archive alone.

| Case | Evidence retained |
| --- | --- |
| Session/turn/previous-turn IDs | Actual metadata, context, task-start, or preceding completion line; initial null defaults are explicit. |
| Session title/model/metadata | Prompt transformation, selected model update, and leaf-level metadata sources after SQLite merge rules. |
| Call ID/name/text | Actual selected payload key; line-generated call IDs are Calculated, absent names are Inferred, explicit names are Normalized. |
| Completed tool | Call arguments and start; paired result output, status rule, reported wall-time conversion, and both inputs to `max(result timestamp, call start)`. |
| Inferred LLM/wait interval | Both selected timestamp boundaries, including suppressed prompt mirrors and completion markers. These appear in field evidence while Raw JSONL still excludes calculation-only records. |
| Measured item | Envelope millisecond timestamps, reported duration components, explicit/propagated turn ID, command conversion, status inputs, and every retained item leaf. |

**Synthetic example:** a call on line 2 is imported in archive A with text `original`. Archive B changes that text and supplies a result on line 3. Existing merge rules retain `original` but complete the tool: `/text` stays bound to A, while `/end_time` and `/attributes/output` bind to B. Duration can therefore use sources from multiple archives. An unchanged retry or shorter snapshot does not redirect these fields. A session metadata update similarly preserves old leaf sources, replaces changed ones, and removes evidence for deleted keys. Lineage describes the stored result; it does not correct existing normalization rules.

The Table inspector consumes this API and expands each field’s raw sources with archive/hash/path labels. Raw record text enters the DOM only when its source section is expanded and is removed on collapse, avoiding duplication across collapsed fields. Unified rows select rollout text evidence when rollout text is nonempty, otherwise item text evidence; all other fields retain item provenance. Source contents are rendered as text. The independent Raw JSONL and Normalized JSON views retain their meanings.

**Existing data and limits:** migration creates empty evidence tables and does not reparse archives. Reimport original Codex files to backfill matching fields, including partial matches in hybrid events; mismatched fields remain Unknown. Stored evidence is checked against the current value before exposure. This contract does not yet trace OTLP, replay, plugin outputs, classification/model runs, or aggregate statistics to their inputs; their lineage responses explicitly report unavailable mappings. Existing non-Codex inspector explanations and preserved decoded telemetry remain available. Original OTLP wire bytes are still not archived. No producer-format compatibility or human-authorship claim is added.

Verification: [backend regression cases](../backend/tests/test_field_lineage.py) cover leaf coverage, context, mirrors, both boundaries, fallback/explicit fields, nulls, escaped nested keys, item duration, hybrid completion, session merges, retry binding, migration/backfill, isolation and rollback. [Renderer tests](../frontend/tests/lineage.test.cjs) cover escaped exact text, unavailable keys, unified text selection, and stale responses.

## 4. Historical interval state machine

### 4.1 LLM gaps (`source=codex_jsonl`)

An interval is emitted only if all four conditions hold: `active` is true, an anchor exists, no calls are pending, and the triggering timestamp is later than the anchor.

The trigger is a tool call, assistant message, or reasoning record. The emitted values are:

- `kind=llm`, name `LLM response (estimated)`, `timing=estimated`.
- `start_time=anchor`, `end_time=triggering record timestamp`.
- `attributes.basis="gap between rollout items; includes orchestration"`.
- Empty text; the separately emitted assistant event may contain text.

| Transition | Anchor/active behavior |
| --- | --- |
| Task start or non-context input | Activate; anchor becomes that timestamp. Context inputs leave both unchanged. |
| Opening a tool call | After any gap emission, clear anchor; put call in pending dictionary. |
| Tool output | Anchor becomes output timestamp only if active and no calls remain; otherwise null. |
| Assistant/reasoning | After any gap emission, anchor becomes that timestamp if active. |
| Final answer, completion, abort, compaction, rollback | Deactivate and clear anchor. |

These intervals are not an exhaustive, mutually exclusive activity partition. Missing responses leave work unrepresented; missing results suppress later LLM estimates, even across turns. Equal/backward gaps are omitted without anomaly reporting. EOF or completion alone creates no final LLM interval.

### 4.2 Tool calls and blocking input requests

A call key is selected as `payload.call_id or payload.id or str(line_number)`. The pending dictionary is keyed only by that value. A duplicate pending key overwrites the prior call; a result lacking the matching key cannot recover it.

On a matched result:

```text
start_time = call record timestamp
end_time   = max(result record timestamp, start_time)
duration   = end_time - start_time
```

Pairing two source timestamps is application logic. `timing=estimated` allows scheduling, approvals, and delivery overhead. Backward results set `attributes.end_time_clamped=true`; their end is Calculated and the original result timestamp is lost.

The output is searched for `Wall time: <number> seconds` (case-insensitive). The number is parsed as a float and multiplied by 1,000 into `reported_wall_time_ms`. This field does **not** replace the interval used in statistics. It can describe one yielded call rather than the eventual process lifetime. Error status is inferred from a positive nonzero exit-code text pattern; other error formats may leave the default `ok`.

At EOF, pending calls emit `status=incomplete`, `end_time=null`, and default `timing=unknown`. Their duration is unavailable, not zero. Reimport can complete those rows.

A name whose last dot-separated component is exactly `request_user_input` maps to `kind=user_wait`, `attributes.wait_type=input_request`. `request_user_input_async` remains a tool: its immediate return does not measure how long a user takes to answer. The blocking lifetime includes delivery overhead and is not proof that a human actively interacted throughout it. For rollout calls/items in a recognized internal session or a turn with only context/internal input, the request is a timed `kind=event` with `wait_type=input_request` and `input_scope=internal`, outside tool/human-wait totals. Other rollout requests use `input_scope=human` as an inferred scope; OTLP classification is unchanged.

### 4.3 Between-turn waits

**Current behavior:** a between-turn `user_wait` is an AgentBoard inference from recorded boundary timestamps, not a Codex record explicitly reporting human waiting. Its Raw JSONL inspector therefore has no actual event record; inspect the completion and next input separately. This differs from a blocking input-request call, whose call/result or item records supply direct operation evidence (§4.2).

`waiting_since` is set by an eligible final-answer marker and then, if present, overwritten by the later task-complete timestamp. Internal sessions and turns with only context/internal input cannot seed it. A completion with missing input evidence retains the older inferred behavior. The next human-attributed prompt consumes it; context does not consume it. A strictly later prompt emits:

```text
source = codex_jsonl
kind = user_wait
timing = estimated
start_time = waiting_since
end_time = prompt timestamp
attributes.wait_type = between_turns
attributes.basis = turn completion to next user prompt; may include idle time
```

Internal inputs, calls, assistant/reasoning records, aborts, compaction, and rollback clear the pending wait. Task start alone does not. No wait is emitted before the initial prompt or extended from the final completion to the present. A nonpositive gap emits no wait. Prompt mirrors consume the same wait only once.

Current turn ID comes from parser state at emission, usually the upcoming turn when its context/start has already arrived. User events separately carry `attributes.previous_turn_id`, updated only by completion. Neither field proves human authorship.

**Missing waits:** the UI's `— / No recorded waits` means no qualifying normalized wait events exist for the selected source. It does not establish zero human waiting. A single-prompt session without a blocking request has no completed between-turn interval; internal reviewer gaps are excluded; a partial excerpt may omit a required boundary. An unfinished blocking request is instead retained with unknown duration. The [real sample walkthrough](../examples/fixtures/input-origin-real/README.md#inspect-locally) demonstrates one desktop wait and why the CLI/reviewer samples have none. Redaction preserves their timing gaps.

### 4.4 Parallel tool groups

Implemented **2026-09-06** as a derived view in [parallel.py](../backend/agentboard/parallel.py), [Store.parallel_groups](../backend/agentboard/store.py), and the timeline/inspector. `GET /api/v1/sessions/{sid}/parallel-groups?source=codex_jsonl` returns `items`, `scope=full_session_source`, and a method explanation. Omit `source` to inspect all sources separately. Search and event pagination do not alter membership or labels.

| Rule / field | Mapping and meaning |
| --- | --- |
| Eligibility | Normalized `kind=tool`, with both endpoints and `end_time > start_time`. Exclude user waits, LLM intervals, open operations, and zero-length/clamped intervals. |
| Group scope | Partition by session, source, timing quality, turn ID, trace ID, and parent span ID. Missing IDs remain null; do not infer relationships. Known parent/child spans are separated by their parent IDs. |
| Membership | Sort by start/end/event ID. Join intervals with positive overlap into a connected group of at least two tools. Treat intervals as half-open: touching endpoints do not overlap. Chains may contain members that never overlap each other. Membership and the interpretation “parallel” are **Inferred**. |
| `id`, `method`, `label` | ID is **Calculated** with `stable_id("tool-overlap-v1", scope, sorted_member_ids)`. Method identifies this grouping rule. Labels `P1`, `P2`, etc. follow chronological group order within each source; the UI displays “Parallel P1”. |
| `event_ids`, `tool_count` | Normalized event IDs in chronological order and their **Calculated** count. Repeated tool names remain distinct by ID. |
| `start_time`, `end_time` | Earliest member start and latest member end, using the stored RFC 3339 endpoint values. Interpreting them as group boundaries is an inference. |
| `max_concurrency` | **Calculated** maximum number of simultaneously overlapping member intervals. Process all changes at the same instant together. |
| `overlap_ms` | **Calculated** union of time with at least two member intervals active, in milliseconds. Triple overlap is counted once. Arithmetic uses integer nanoseconds before conversion. |
| `origin`, `timing` | Group `origin=inferred`; member timing quality is preserved separately. Measured interval endpoints do not prove simultaneous process execution or membership in one model-request batch. |

Synthetic example: A=[0,3), B=[2,5), C=[4,7) seconds produces one group with three tools, peak concurrency 2, and `overlap_ms=2000` from [2,3) and [4,5). A=[0,2), B=[2,4) produces no group.

Groups are recomputed from a single query over existing stored tools; no migration or reimport is needed. Source events, normalized exports, raw archives, and timing totals are unchanged. IDs remain stable while scope and membership remain the same; new/completed/changed intervals can merge groups or renumber labels. This is not a frozen analysis snapshot. The UI shows source-wide group counts and marks partial membership when filtering or pagination hides members. The inspector exposes derived membership separately from the normalized source event.

Limitations: missing parent metadata can make nested operations look parallel; missing results can hide real overlap. The grouping does not recover nested calls absent from the normalized source, establish exact process lifetimes, or identify explicit model-request batches. A zero group count means no qualifying overlap was found, not proof of sequential execution. Coverage: [synthetic tests](../backend/tests/test_parallel.py) include chains, triple overlap, boundaries, nanoseconds, scope separation, pagination/filter stability, and growing imports.

## 5. Measured Codex items (`source=codex_item`)

Items are a separate source from the same JSONL file; they neither replace nor deduplicate gap/call estimates.

A synthetic example of the consumed payload is:

```json
{
  "timestamp": "2026-09-06T08:51:26.870Z",
  "type": "event_msg",
  "payload": {
    "type": "item_completed",
    "turn_id": "example-turn",
    "started_at_ms": 1788684684032,
    "completed_at_ms": 1788684686870,
    "item": {
      "type": "CommandExecution",
      "id": "example-command",
      "command": ["/bin/zsh", "-lc", "echo hello"],
      "exit_code": 0,
      "duration": {"secs": 2, "nanos": 100000000}
    }
  }
}
```

| Input / rule | Result |
| --- | --- |
| Item type `CommandExecution`, `McpToolCall`, `FileChange`, `DynamicToolCall` | `kind=tool`, unless the blocking-input rule changes it to `user_wait`. |
| Item type `Reasoning`, `AgentMessage` | `kind=llm`; item lifetime measures output streaming, not full request latency. |
| Other type, or missing/null `started_at_ms` or `completed_at_ms` | No measured event. Even reported duration alone is insufficient for the current gate. |
| No tool duration dictionary | Start/end are payload millisecond fields multiplied by 1,000,000 then formatted as RFC 3339; both Normalized. |
| Tool duration dictionary | End comes from `completed_at_ms`; start is end minus `(secs × 1,000,000,000 + nanos)`, hence Calculated. Missing duration components default to zero. |
| `item.tool`, otherwise `item.type` | Event name. |
| `payload.turn_id`, otherwise current turn | Event turn ID. |
| Nonzero/non-null exit code, or `item.status=failed` | `status=error`; otherwise `ok`. |
| Entire `payload.item` | Preserved in `attributes.item`, plus AgentBoard `basis` and optional `wait_type`. |

In the example, the reported 2.1-second duration produces `start_time=2026-09-06T08:51:24.770000000Z`, overriding the supplied started-at instant. End stays `2026-09-06T08:51:26.870000000Z`.

`attributes.item` omits the envelope and payload timing fields: it can explain a duration method without independently proving the end timestamp. Timing components use integer coercion, not complete upstream numeric-schema/range validation.

## 6. Canonical field dictionary and provenance

### 6.1 Timestamp contract

`Session.started_at`, `Event.start_time`, and nullable `Event.end_time` use UTC RFC 3339 strings with exactly nine fractional digits in domain objects, SQLite TEXT columns, HTTP results, and normalized exports. Example: `2026-09-06T08:51:24.032000000Z`.

Normalize known offsets to UTC and pad fractions without losing nanoseconds. Support starts at the Unix epoch and ends at Python’s calendar limit. Reject leap seconds, unknown `-00:00`, missing timezones, and more than nine fractional digits. Integer conversion avoids floating-point rounding; padding does not imply nanosecond source resolution.

Fixed UTC/precision permits chronological string comparison; constructors reject end-before-start. Conversion, subtraction, and unions use temporary integer nanoseconds. Millisecond aggregates are floating-point JSON, not exact nanosecond interchange. Retained raw timestamps keep their source format.

### 6.2 Origins and timing quality are separate axes

| Origin | Meaning and examples |
| --- | --- |
| **Normalized** | Extracted, selected, propagated, decoded, or reformatted: session ID, source timestamps, imported text, retained item object. |
| **Calculated** | Computed from other values: duration, start derived from end/duration, stable hash, line counter. |
| **Inferred** | Internal application logic: operation category, quality label, display fallback, default status, explanation, SQLite-assigned row ID. This label does not necessarily mean uncertain. |
| **Model-generated** | Actual ML/LLM/agent output created during an AgentBoard model operation. |
| **Unavailable** | No usable stored value. Zero and false are values; null/undefined/empty text are normally unavailable, except an explicitly described empty placeholder. |
| **Unknown** | Evidence/mapping is insufficient to assign an origin. |

Imported assistant text is Normalized: this axis describes how **AgentBoard** obtained it, separately from who originally authored it. New model replay text is Model-generated; supplied/retained replay text is Normalized; dummy output is Inferred. Older replay output without explicit evidence remains Unknown.

`timing=measured` means the mapping used explicit item/span timing or a reported duration/local replay clock. `estimated` means rollout-gap or call/result pairing. `unknown` means no supported closed timing method. These are method classifications, not probability scores. The `timing` field's own origin is Inferred because AgentBoard assigns that label.

Codex field origins, methods, and pointers follow the persisted [field contract](#36-per-field-codex-lineage). Other-source inspector descriptions still derive from source, kind, attributes, and retained evidence; these are not verified archive links. Unknown remains explicit when field evidence is unavailable.

### 6.3 Event and attribute dictionary

| Field | Current derivation |
| --- | --- |
| `id` | Stable hash; recipes in section 8. Does not prove content integrity. |
| `row_id` | SQLite-assigned ingestion cursor, scoped to this database. |
| `session_id` | Rollout metadata ID; telemetry correlation/fallback; replay-derived session hash. |
| `sequence` | Rollout physical emission line; OTLP zero-based index within each scope's record list; replay message/event index. Not globally comparable across sources. |
| `kind` | Adapter's category, from rules in sections 3–5 and 9. |
| `name` | Copied source tool/item/event name where available, otherwise assigned display label. |
| `start_time`, `end_time` | Source instants or calculations described for each timing method; absent end is null. |
| `timing` | Assigned measured/estimated/unknown method label. |
| `source` | Assigned `codex_jsonl`, `codex_item`, `otlp_trace`, `otlp_log`, or `replay`. Plugin sources need their own mapping documentation. |
| `turn_id` | Current/explicit Codex turn or OTel `turn.id`; absent replay turn stays null. Propagation is not a raw turn ID on every record. |
| `trace_id`, `span_id`, `parent_span_id` | Decoded OTel relationships when present; normally null for rollout/item/replay. |
| `status` | Default or adapter error/lifecycle mapping. No correctness score. |
| `text` | Prompt, assistant summary/content, command/arguments, unmatched output, OTel body/prompt, replay text, or empty placeholder. |
| `attributes` | Extensible JSON; mappings below. Arbitrary keys do not automatically acquire reliable provenance. |

| Source / attribute | Derivation |
| --- | --- |
| Rollout `call_id` | Selected call key, possibly the application line-number fallback. The current inspector's generic Normalized description does not distinguish all fallback cases. |
| Rollout `output` | Result payload output, optionally JSON-serialized. |
| Rollout `previous_turn_id` | ID propagated from last observed completion. |
| Rollout `info` | Token-count payload's info object; no aggregation. |
| Rollout `reported_wall_time_ms` | Parsed seconds × 1,000; Calculated and independent of timing totals. |
| Rollout `end_time_clamped` | Application flag that a backward result was clamped. |
| Rollout/item `basis`, `wait_type` | Application method explanation and wait category; Inferred. |
| Compaction/rollback attributes | Entire payload copied; some keys have no inspector-specific mapping and appear Unknown. |
| Item `item` | Preserved source item object, Normalized. |
| OTel flattened attributes / `otel` | Merge and retained decoded evidence described in section 9. |
| Replay `retained_context`, `dummy`, `content_origin` | Application annotations; real new output uses `content_origin=model_generated`, dummy output `inferred`. |

### 6.4 Worked historical example

The observed line 8 timestamp became the anchor. At line 9 the reasoning record triggered a gap. Event and session IDs below are pseudonyms:

```json
{
  "id": "reviewed-llm-event",
  "session_id": "reviewed-session",
  "sequence": 9,
  "kind": "llm",
  "name": "LLM response (estimated)",
  "start_time": "2026-09-06T08:51:24.032000000Z",
  "end_time": "2026-09-06T08:51:26.870000000Z",
  "timing": "estimated",
  "source": "codex_jsonl",
  "text": "",
  "attributes": {"basis": "gap between rollout items; includes orchestration"}
}
```

This normalized excerpt has Normalized endpoints, Calculated `duration_ms = 2,838` and hash, and Inferred LLM interpretation/name/quality/basis. Empty text is an Inferred placeholder, not decrypted reasoning. Duration is inspector-derived, not a stored Event column.

## 7. Aggregation, API, and UI semantics

Statistics operate on stored events for one session, optionally one source. Timing groups are separate `(source, kind, timing)` triples for `llm`, `tool`, and `user_wait`.

```text
sum_ms    = sum(end_i - start_i for closed intervals) / 1,000,000
active_ms = length(union of closed intervals in this group) / 1,000,000
elapsed_ms = (latest coalesce(end_time, start_time) - earliest start_time) / 1,000,000
```

Using integer nanoseconds, sort by start/end, merge overlapping/touching runs, and sum their lengths. For `[0,10]` and `[5,15]` milliseconds: sum 20 ms, active 15 ms.

| Detail | Behavior |
| --- | --- |
| Open intervals | Included in event/group counts; excluded from both duration calculations. If there are no closed intervals in a group, both duration values are null. |
| Zero-length closed interval | A known zero duration, distinct from null. |
| Empty session/source selection | No timing groups; elapsed is 0 by API convention, not evidence of measured zero activity. |
| Session elapsed | Uses all event kinds for the selected source, includes gaps, and treats an open event as a point at its start. Does not extend to now or necessarily begin at session metadata's start. |
| Group combination | No automatic union across kinds, qualities, or sources. Never add duplicate representations of an operation. Even blocking and between-turn waits share a group when source/kind/quality match. |
| Counts | Stored normalized events, not raw line counts, requests, tokens, verified human prompts, or successfully completed tasks. |
| Search | Event text/name filter affects event pages; stats endpoint only accepts source, not text/kind search. Cards can describe more events than the filtered list. |
| UI timing cards | Use `active_ms`, selecting measured group before estimated when both exist. They do not add these groups; the UI indicates that estimates also exist. |
| UI timeline | `events?timeline=true` includes `llm`, `tool`, and `user_wait` plus any event with a recorded end before the row-ID cursor and page limit; default page size 200. Loaded events are sorted by start. Relative scale covers loaded events, while stats cover the full selected source. Internal timed spans use neutral styling and remain outside the LLM/tool/wait cards and parallel groups. Untimed other events remain in All events and exports. |
| Display precision | Timeline/labels round duration for readability; exact canonical timestamps remain in JSON. Local date labels use browser timezone; stored timestamps remain UTC. |
| Export | All sources unless consumer filters afterward; HTTP supports `kind`, not `source`, on export. Normalized event JSONL, not original raw lines or a full metadata/classification backup. |

Events paginate by increasing `row_id`; `after` is exclusive. Reimport updates to old rows are not resent by advancing this cursor. A replay uses `sequence,row_id` order to reconstruct prior context. An inferred interval's line number belongs to its triggering record; a tool's line number belongs to its opening record even when it is emitted later. These orders must not be conflated.

Reads are not frozen snapshots. Pages and queries can observe different writes; `stats` itself runs multiple SELECTs without an explicit read transaction. Analyze a fixed database copy and record sources, filters, and code for reproducibility.

### 7.1 Token usage and API value

The [workspace dashboard](usage-dashboard.md#calculation-and-evidence) applies these rules across latest session archives, with UTC periods, metadata/tag filters and explicit coverage. That guide owns the aggregation semantics.

Implemented **2026-09-07**, updated **2026-09-16** to analysis version `codex-usage-v4`. [`usage.py`](../backend/agentboard/usage.py) reads one raw archive in physical line order. The default is the highest archive ID; `import_id` pins a version. Archive identity/hash, analysis version and the full dated price catalog accompany the report. No stored events, schema or Codex normalization mapping change. Existing archives work without reimport; unarchived sessions require explicit reimport. Normalized timeline filters and OTel records do not affect this report.

| Evidence | Transformation and limits |
| --- | --- |
| `token_usage_record.payload.usage` | Preferred per-response counts. Deduplicate by nonempty `response_id`; identical retries are ignored, conflicting counts retain the first and mark coverage partial. Missing IDs/invalid counts are excluded with findings. |
| `payload.thread_token_usage`; `event_msg/token_count.payload.info.total_token_usage` | When response records exist, cumulative accounts are never added. A larger cumulative total flags tokens outside the response records; no model or cost is invented for them. Consistency checks also compare valid summaries with preceding deduplicated response counts: explicit thread/turn counters use their stated scope; token-count mirrors may match either the thread or the identified turn. Known input/output and optional breakdowns must agree; missing optional fields are not assumed zero. Mismatches mark coverage partial and show a warning, with summary line, scope, turn and counters in `usage_summary_mismatches` in API/export. These checks do not establish source-file completeness or change imported lines or response totals. |
| Legacy-only `info.total_token_usage` | Difference successive counters; initial baseline is zero. Ignore repeated counters; skip a decreasing counter, rebase and mark partial. `last_token_usage` matching the input/output delta establishes a single-request delta. Otherwise the delta's model and per-request context size remain unknown. Last-only notifications cannot safely establish additive usage. |
| `usage` fields | Nonnegative integers only. `input_tokens` includes `cached_input_tokens` and `cache_write_input_tokens`; `output_tokens` includes `reasoning_output_tokens`. Total is input + output. Inconsistent totals/subsets are rejected from analysis. Missing optional breakdowns stay null; missing required input/output invalidates a record. |
| `breakdown` at report/model/row scope | Calculated `uncached_input_tokens = input_tokens − cached_input_tokens`; this includes cache writes. `reasoning_percent_of_total = 100 × reasoning_output_tokens / total_tokens`, using input + output as the denominator. Aggregate percentages use summed counts, not a mean of row percentages. Missing operands or a zero denominator produce null; known zero reasoning with a positive total produces 0%. Raw inclusive `tokens.input_tokens` is unchanged. |
| Model identity | Request `payload.model`, otherwise chronological `session_meta`/`turn_context.payload.model`. Never use the session table's last model to price earlier activity. `model_override` explicitly prices every row as a selected catalog model while preserving the recorded identity. |
| USD calculation | `(ordinary input × input rate + cached input × cached rate + cache writes × write rate + output × output rate) / 1,000,000`. Ordinary input subtracts both cache subsets. Decimal USD strings retain precision; reasoning is not charged again. Token totals and costs are Calculated from recorded counts and selected rates. |

[`data/model-pricing.toml`](../backend/agentboard/data/model-pricing.toml) contains exact supported model identifiers, named decimal-string rates, long-context rules and explicit aliases. [`pricing.py`](../backend/agentboard/pricing.py) validates the card and calculates costs. [Format and update workflow](../backend/agentboard/data/README.md). Prices were verified against [OpenAI Standard pricing](https://developers.openai.com/api/docs/pricing) on **2026-09-07**, including [cache-write billing](https://developers.openai.com/api/docs/guides/prompt-caching). Rates are current-snapshot equivalents, not historical invoice reconstruction; updating them requires a reviewed TOML/catalog-version change and process restart. The TOML conversion (card schema v2) on 2026-09-16 preserves the existing rates, verification date and public API. No fuzzy model matching or automatic network refresh occurs.

**Local valuation policy, 2026-09-16:** the `codex-auto-review` alias uses all `gpt-5.6-luna` rates and context rules by user instruction. This changes its estimated cost without changing recorded model attribution or model-filter matching. The card version is `openai-standard-2026-09-07-review-luna-v1`; the published-rate verification date is unchanged. The earlier `gpt-5.6` → `gpt-5.6-sol` alias remains in place.

For supported long-context models, **more than 272,000 input tokens** uses 2× input/cache/write rates and 1.5× output rates. GPT-5.6 and GPT-6 Astra apply this per request; GPT-5.4/5.5 families apply it across that model's session rows, following their model documentation. Unknown request boundaries leave tier-dependent costs unavailable. Missing cache counts block prices that depend on them; absent cache-write counts do not block models with no write premium. An unpublished cached-input rate with positive cached tokens remains unpriced.

**Legacy context correction (`codex-usage-v4`):** retain valid `last_token_usage.input_tokens` with the notification's chronological model (or explicit override) as request-size evidence, even when the cumulative delta spans several requests and its model remains unknown. A recorded large last request establishes that model's session-wide long tier. Otherwise, a multi-request delta whose total input exceeds a model's threshold leaves its session tier unavailable: unidentified requests could belong to that model. Deltas at or below the threshold cannot contain a larger request. Per-request tiers and preferred response records keep their existing rules. These decisions precede dashboard date/model filtering.

Synthetic example: a GPT-5.4 cumulative delta of 600,000 input tokens with a 300,000-input-token last request establishes the long tier. A later 1,000-input/100-output request with no cached tokens costs `$0.00725`, rather than `$0.004`. If only a short last request is recorded, the earlier requests' sizes remain unknown and the later session-tier estimate is unavailable. Reports recalculate existing archives; no reimport or rate-card change is required.

Worked synthetic example, GPT-5.6 Sol: 1,000 input including 200 cached and 100 cache writes, plus 100 output including 40 reasoning, gives **1,100 total tokens** and `(700×4 + 200×0.4 + 100×5 + 100×20)/1,000,000 = $0.00538`. The UI splits this into **800 uncached input**, **200 cached input** and **100 output**, with **3.64% reasoning / total**. The 40 reasoning tokens are already in output. The [browser demo](../frontend/demo.jsonl) contains separately labeled synthetic usage and uses a new identity to avoid reimport conflicts with older demo line positions.

`GET /api/v1/sessions/{id}/usage` returns full-archive totals, model groups and paginated usage rows (`after` source line, `limit` up to 1,000). Pin the returned `archive.id` with `import_id` across pages. `/usage/export` exports all rows as JSON; both accept `model_override`. `/api/v1/pricing` exposes rates and their source. The UI pins the selected archive for pagination/repricing/export; its refresh button selects the latest archive. Usage-over-time rows show USD costs beneath the uncached input, cached input and output counts. These use the existing `cost.components_usd`: uncached cost combines `input + cache_write`, cached cost uses `cached_input`, and output cost uses `output` (including reasoning). Unpriced rows show unavailable component costs; displayed amounts are rounded independently, while API/export components retain decimal strings.

Coverage is **recorded**, **partial**, or **unavailable**; recorded does not prove complete session activity. Unknown/invalid records, cumulative resets and conflicting identities can leave gaps. Costs include only supported recorded tokens; partial or unpriced usage yields a **priced subtotal**, not a complete estimate. No-usage and wholly unpriced results are null, not zero. Tool fees, regional uplifts, Fast/Batch/Flex tiers, subscription charges, taxes and activity in separate child sessions are excluded. Forked rollouts can include inherited history; do not sum these session reports as unique workspace spending. Historical rewrites use the selected raw version even if older normalized events retain previous values.

Verification: the [redacted real usage slice](../examples/fixtures/codex-real-usage-slice.md) preserves six responses with nonzero caching/reasoning and a cumulative mirror reset. [Real-slice API tests](../backend/tests/test_real_usage.py) verify exact totals, weighted percentages, pagination and export. Supplementary [usage regressions](../backend/tests/test_usage.py) cover the redacted real excerpt, mirrors/retries, cumulative deltas/resets, model changes, cache and reasoning arithmetic, thresholds, missing/invalid data, archive selection, pagination and JSON export. [UI regressions](../frontend/tests/usage.test.cjs) cover unavailable/subtotal labels, small values and escaped model names. This does not establish coverage of every Codex token format.

## 8. Identity, transactions, and upgrades

`stable_id(*parts)` is the first 32 hex characters of SHA-256 over Python `json.dumps(parts, sort_keys=True, default=str).encode()`. Serialization details are part of the current recipe; it is not a standardized cross-language canonical-JSON hash.

| Record | Hash inputs / uniqueness |
| --- | --- |
| Ordinary rollout event | `(session_id, physical_line, suffix)`. Suffix is empty by default, `llm` for inferred LLM gaps, `user-wait` for between-turn waits, or call key for calls. |
| Measured item | `(session_id, "item", item.get("id", physical_line))`. An explicitly null item ID is not replaced by the line fallback. |
| OTel span | `(source, trace_id, span_id)`. |
| OTel log | `(source, session_id, decoded_record)`. Flattened resource values are not separate hash inputs. |
| Replay session | `(parent_session_id, selected_input_id, replay_start_time)`. |
| Replay events | `(branch_id, message_index)`, `(branch_id, "llm")`, `(branch_id, "answer")`. |

SQLite enforces `UNIQUE(session_id,id)` without tenant namespaces. IDs do not checksum the full rollout, byte range, or normalized content. Conflicts are unaudited; files sharing session/line/discriminator values can collide.

Within one file/batch transaction:

1. Sessions upsert: a non-default title replaces the prior title; a default title preserves it. Incoming `codex` wins agent identity; other incoming agent labels preserve the existing agent. Start is the earliest canonical instant. Metadata uses SQLite `json_patch` (including deletion behavior for null values). Classification is preserved.
2. Events use `INSERT OR IGNORE`; newly inserted rows increment `inserted_events`.
3. For a duplicate incoming `user_wait` whose stored kind is `tool`, update kind and merge attributes.
4. For a duplicate whose stored end is null and incoming end is present, update end, timing, status, and attributes. Start/text/name/sequence are not generally replaced.
5. Other duplicate content is left unchanged. Reimport is not a general correction or synchronization protocol.

Parser exceptions roll back that file/batch. Previous successfully committed files remain committed. CLI summary distinguishes processed/successful/failed files, unique successful sessions, inserted rows, and files with no new rows. Zero inserted rows can still mean an incomplete event or metadata changed. There is no updated/skipped/unrecognized-record count. Malformed/truncated trailing JSON rejects the file; retry after writing completes.

SQLite uses WAL and `synchronous=NORMAL`, with a five-second lock timeout. Commit acknowledgment is not a promise of full power-loss durability beyond those SQLite settings. The HTTP receiver applies body/decompression limits and ingestion concurrency limits; it does not add a persistent ingestion queue.

**Mandatory snapshot fingerprints — schema v8:** `rollout_line_fingerprints` stores `(session_id, sequence, sha256)` for every imported Codex physical line, including blank lines. `sequence` is one-based; `sha256` is the 32-byte digest of UTF-8 line bytes after removing trailing CR/LF bytes. Other whitespace remains significant. LF versus CRLF and a missing final newline compare equal; exact raw archives still preserve those differences when enabled. Distinct hashes at the same session/line position are retained. Any conflicting previously observed hash in the incoming prefix prevents mirror/gap reconciliation, including after a return to an older snapshot. This is conservative conflict detection, not rewritten-history synchronization.

Fingerprint persistence is part of import correctness and remains active when `raw_archive` is off; it retains no source text. Migration to schema v8 hashes existing archives whose mapping version starts with `codex-jsonl-`, without renormalizing events or creating field mappings. Sessions without archived source bytes acquire fingerprints on explicit reimport. Migration runs once under the startup transaction; older binaries cannot open the migrated schema. Schema v9 additionally creates the independent raw-capture tables described in §3.5; it neither fabricates capture history nor renormalizes existing rows.

Schema v1 → v2 migration takes a write lock and transaction, replaces integer timestamp columns with RFC 3339 TEXT, preserves IDs/cursors/metadata/classification, and rolls back on failure. Stop old processes before upgrading. No reimport is required for representation conversion. **Migration preserves previously stored values; it cannot restore precision or evidence already lost by an older importer.** Old normalized `_ns` field names are replaced by `start_time`, `end_time`, `started_at`; raw preserved source fields are untouched. Reimport of already closed events does not generally repair old values.

## 9. Live telemetry mappings

These receiver rules do not guarantee that a Codex deployment exports each field; check received evidence.

`/v1/traces` and `/v1/logs` accept OTLP JSON and binary protobuf, optionally gzip. JSON is parsed through protobuf with unknown fields ignored. The decoder uses `MessageToDict`, then converts IDs to hexadecimal; preserved evidence is consequently decoded protobuf data, not original JSON formatting/bytes. Recursive attribute decoding supports arrays, key/value lists, and integer conversion. Duplicate attribute keys resolve to the last value.

Resource attributes are flattened first, then record attributes overwrite matching keys. Session identity uses resource → scope → record precedence, then the first truthy `session.id`, `conversation.id`, or `gen_ai.conversation.id`. `thread.id` or Codex’s `thread_id` alias qualifies only when it is a UUID string; numeric OS worker IDs are not conversations. If these are absent, a single distinct identity in nested span-event attributes supplies the span's identity. Conflicting nested identities remain ambiguous. Classification still uses resource/record attributes; decoded scope evidence is preserved.

**OTLP session correction (`otlp-session-v3`, 2026-09-06):** schema v4 indexes identity evidence per trace span. After each trace batch, spans without direct identity inherit the nearest identified ancestor’s conversation, following parent span IDs within the same trace. If no ancestor supplies identity, trace-wide inference requires exactly one conversation among all indexed evidence. Mixed traces keep ambiguous spans under their trace ID; later conflicting evidence revokes earlier trace-wide inference. Directly attributed spans retain their own identity. This is inferred association, not proof of a conversation boundary. Logs use their own identity evidence, falling back to trace ID, then `unattributed-` plus a resource hash; they do not participate in cross-batch span reconciliation.

Changed associations are recorded in `attributes.agentboard_session_association`, including method, basis, trace ID, target session, and previous session. `attributes.otel` is unchanged. Span ID, event ID and row-ID cursors survive reassignment; a retry is deduplicated by source/trace/span even after reassignment. Empty generated session shells are removed only when they have no events, raw archives, classification, or additional metadata. User-labeled shells remain.

Schema v5 adds `sessions.identity_kind`: `session`, `unattributed_trace`, or `unattributed_resource`. New telemetry sets it from identity evidence, never ID shape alone. Migration marks existing trace buckets only when all their events are OTel spans filed under their own trace ID, with no direct conversation identity or raw import contradicting that classification. Stored events and raw evidence are unchanged by this migration. `GET /api/v1/sessions` defaults to `identity_kind=session`; use `identity_kind=unattributed` or `all` for other groups. `identity_counts` reports global counts by kind, independent of search/category filters; page `total` uses the selected filters. These counts and the page share one read snapshot.

The dashboard exposes **Sessions** and **Unattributed telemetry** separately. Unattributed groups remain searchable, inspectable and exportable at their existing URLs, but are not counted as Codex sessions. Session counts cover only imported/observed identities and include automatic reviewers; they do not count human conversations or discover every local Codex task. [Correlation regressions](../backend/tests/test_otlp_sessions.py) cover aliases, delayed evidence, mixed traces and preservation during repair.

For existing databases, back up SQLite and run `agentboard repair-otlp-sessions`. It reconstructs the index from preserved decoded spans and applies the same rules transactionally; it does not recover missing telemetry or import local rollout files. Existing session URLs and session totals can change. Sources without unique conversation evidence remain separate trace buckets. [Regression tests](../backend/tests/test_otlp_sessions.py) cover worker IDs, scope/nested identity, delayed evidence, conflicting conversations, parent-based attribution, multiple traces per conversation, worker-ID reuse, retries, raw preservation, v4 migration, and repair idempotency.

| Rule | Trace | Log |
| --- | --- | --- |
| Name | First truthy record name, eventName, flattened `event.name`, string body; otherwise `Log event`. | Same fallback, except a flattened `event.name` beginning `codex.` takes priority over `eventName` (which Rust tracing may fill with a source location). |
| Timestamp | `startTimeUnixNano`; end from `endTimeUnixNano`. | `timeUnixNano`, falling back to `observedTimeUnixNano` when absent. The implementation gives `startTimeUnixNano` precedence if present. |
| Validation | Positive start; valid nonzero trace/span IDs required; end must not precede start. | Positive timestamp; optional IDs validated when present. |
| Tool category | Truthy `gen_ai.tool.name`, operation `execute_tool`, or name containing `tool`. | Name exactly `codex.tool_result`. |
| LLM category | Operation `chat`, `text_completion`, `generate_content`, or name `codex.api_request` / `codex.websocket_request`. Tool rule takes precedence. | Name exactly `codex.api_request` / `codex.websocket_request`. |
| User category | No specific trace rule. | Name exactly `codex.user_prompt`. |
| Other category | `event`. | `event`; e.g. SSE event is not automatically LLM latency. |
| Closed timing | Span endpoints, `measured`. | For tool/LLM with duration, end is record timestamp and start is end minus duration; `measured`. Otherwise end null, `unknown`. |

Log duration chooses `duration_ms`, otherwise `duration`, and **assumes milliseconds for either name**. It converts through `float`, then `int(duration × 1e6)`. A bare `duration` attribute without a verified unit must not be treated as reliable time; sub-nanosecond/floating-point rounding is possible. Source epoch timestamp conversion itself remains exact.

Blocking input classification uses `gen_ai.tool.name`, otherwise `tool_name`, otherwise event name. A matching tool log or any matching trace becomes `user_wait`, with application `wait_type` and `basis`. Status is error for span error code, flattened `success=false`, or severity number ≥17; otherwise defaults to ok. Named protobuf severities are resolved through the OTLP enum for this comparison, while the original decoded `severityNumber` remains unchanged in retained evidence (for example, `SEVERITY_NUMBER_INFO` → 9 → ok, `SEVERITY_NUMBER_ERROR` → 17 → error). User text is flattened prompt string; other text is string body or empty. Turn ID comes from `turn.id`.

`attributes.otel` preserves the decoded `record`, `resource`, and `scope`. Flattened attributes coexist with application annotations; reserved keys such as `otel`, and input-wait `basis`/`wait_type`, can override supplied keys in the flattened map. The nested evidence retains their decoded originals. Session agent is `codex` if the service name contains `codex` or event name starts `codex.`, otherwise `otel`; session start is the normalized record/derived start, merged to the earliest stored instant.

One session can contain overlapping trace/log/item/rollout representations. Correlation neither deduplicates them nor makes durations additive.

**Codex log compatibility fix (2026-09-07):** named protobuf severities previously caused HTTP 400 for the whole batch. A generic Rust tracing `eventName` also hid semantic Codex log names, preventing LLM/tool classification. The receiver now resolves severity enums and prefers Codex's explicit `event.name`, preserving both original fields. [Synthetic protobuf/JSON tests](../backend/tests/test_otlp.py) cover INFO/ERROR status, semantic names, duration classification, and retained evidence. Previously rejected batches need redelivery; stored rows are not automatically rewritten. No missing historical logs are reconstructed and no schema change is needed.

## 10. Model-derived data and continuation

Implemented 2026-09-07: purpose classification reads nonempty normalized `user`/`assistant` event text from one source. Prefer `codex_jsonl`, then `replay`, `otlp_log`, `otlp_trace`, otherwise the lexically first available source. Order OTLP messages by `start_time,row_id` because their sequence numbers restart per batch; other sources use `sequence,row_id`. Equal OTLP timestamps retain ingestion order. Source selection and traversal use one SQLite read transaction. Ignore blank text and the exact `[REDACTED]` / `[Prompt content not recorded]` placeholders (case-insensitive, after trimming). Other redaction formats are not detected. No usable conversation text or an unattributed telemetry identity produces an error without calling the model or replacing a saved label.

Render each selected event as `kind: text` plus a newline, keeping the first `max_model_chars` characters (default 60,000); one final message may be cut. `truncated=true` means additional selected text was omitted. This prefix can miss a later change of purpose. Tool calls/outputs, blocking question answers, raw records, timing, and session metadata are excluded. User-role context and automated requests are still subject to [DQ-01](data-quality-gaps.md). Choosing one source removes cross-source duplication, but does not reconstruct original model context or merge complementary telemetry.

The [prompt template](../backend/agentboard/prompts/session_purpose.txt), rendered with the [shared taxonomy](../backend/agentboard/classification.py), asks for the dominant intended outcome and a short reason. The enum-backed `ClassificationLabel` is the generated JSON Schema and local validation contract: exactly `category` and `reason`, a canonical enum value and a nonblank reason of at most 2,000 characters. Only external `ClassificationRequest` accepts `debugging` and `bug-fixing` aliases and normalizes them to `coding` under `session-purpose-v2`; raw historical classifications retain their original category/version. `ClassificationResult` validates AgentBoard-supplied metadata before storage; API responses use the same result type. See the [structured contract](session-purpose.md#structured-output-contract). See [category definitions](session-purpose.md#categories). Internal results store `taxonomy_version`, `input_selection`, `input_source`, `input_event_ids`, `input_chars`, `truncated`, and SHA-256 hashes of the exact UTF-8 transcript and system prompt, plus `output_schema_sha256` over UTF-8 JSON of the output schema with sorted keys and compact separators, and `classified_at` (UTC RFC 3339). `GET /classification-input` exposes that same bounded context without invoking a model. For example, `user: Calculate the mean\n` is 25 characters before hashing; tool text does not contribute to that input.

The optional OpenAI-compatible gateway selects the configured model or first model returned by discovery, and records model/provider/API/dummy identity. `model_api=chat_completions` (default) calls `/chat/completions` with temperature 0 and at most 600 output tokens. `model_api=responses` calls `/responses` with the same role/content messages as `input`, `store=false`, and at most 2,048 output tokens (including reasoning); sampling defaults are left to the provider. It requires a completed response without an error and nonempty SDK `output_text`; incomplete, failed, and empty responses raise errors without saving or falling back. Classification additionally sends the shared strict schema (`text.format` for Responses, `response_format.json_schema` for Chat Completions). Replay omits structured formatting. Refusals and unfinished Chat Completions classifications also raise errors. Generated JSON is validated directly, without removing Markdown fences or accepting extra fields; unsupported structured-output requests are not retried as plain JSON. This sends no tools and does not request server-side conversation persistence. See the [Responses API reference](https://developers.openai.com/api/reference/resources/responses/methods/create). Auto mode falls back to a deterministic dummy on missing client or connection/timeout failure; reachable service rejection is surfaced, not disguised as dummy success. Dummy classification uses ordered keyword rules, not a model. Internal results set `content_origin=model_generated` or `inferred` for dummy.

External classification PUT forbids unknown fields and validates category/reason/model shape and an optional 64-digit lowercase hexadecimal `input_sha256`. It records `provider=external`, `dummy=false`, `content_origin=model_generated`, `provenance=externally_asserted`, taxonomy version, and save time. These are caller-asserted model results; the model run and input hash are not verified. Classification overwrites the previous value; reimports preserve it. There is no result history, automatic invalidation when a session grows, retained full input snapshot, model artifact revision, confidence calibration, or reproducibility guarantee. Existing stored classifications are not migrated or enriched; rerun explicitly to obtain new metadata.

Conversation replay uses only events before the selected user input in `sequence,row_id` order from that same source. It retains user/assistant text and textual tool-call/output summaries, appends the replacement prompt, excludes the selected input and later events, rejects compaction/rollback in retained history, and enforces a context limit. It does not reexecute historical tools or reconstruct the original system context. A new session references the parent session and replaced input.

**Tool-result boundary correction (2026-09-16):** a tool event's sequence identifies its call, while its stored output may come from after the selected input. Replay checks the verified archived call/result line numbers. A result before the input is retained; a later result becomes `[No result recorded before the selected input]`, preserving the call arguments. Record order governs even when timestamps tie or run backward. Missing verified result links cause a reimport error before any model call. This applies to ordinary tools and blocking input requests. Existing saved replays are unchanged; recreate them from the original rollout to remove previously retained future results. [Synthetic regressions](../backend/tests/test_api_models.py) cover equal timestamps, both sides of the boundary, missing links and repeated branching.

Replay measures local wall-clock time around the gateway call, including discovery/fallback overhead. All retained/replacement message events use the new replay start timestamp; the response uses replay end. Those timestamps are not the original message times. A replay LLM event is measured even for dummy mode, so `dummy` must be considered before using it for model-performance analysis. Retained text is Normalized; new actual output is Model-generated; dummy output is Inferred.

Native Codex continuation is separate: [`resume.make_plan`](../backend/agentboard/resume.py) prepares a prior-completed-turn fork, or a fresh thread for first-input replacement. The explicit CLI executes the plan. Files are not rewound, native results are not automatically normalized into replay events, and successful plan construction is not proof of a valid controlled evaluation experiment. See the [continuation specification](specification.md) for supported boundaries.

## 11. Verification and maintenance

Existing tests establish these covered boundaries, not universal correctness:

| Claim | Evidence |
| --- | --- |
| Mirror handling, repeated prompts, structured commands, tool completion, parallel union, blocking/async waits | [`tests/test_codex.py`](../backend/tests/test_codex.py) |
| Human/context/internal attribution, wait eligibility, branch selection, replay retention, and compatible/conflicting reimports | [`tests/test_input_origin.py`](../backend/tests/test_input_origin.py), [`tests/input-origin.test.cjs`](../frontend/tests/input-origin.test.cjs) |
| Selected real CLI/Desktop/reviewer origins, exact wait boundaries, redaction allowlist, and raw round-trip | [`tests/test_real_input_origins.py`](../backend/tests/test_real_input_origins.py); [sample provenance and limits](../examples/fixtures/input-origin-real/README.md) |
| Exact nanoseconds, timezone normalization, interval validation, atomic/concurrent migration, cursor preservation | [`tests/test_timestamps.py`](../backend/tests/test_timestamps.py) |
| Protobuf/JSON identity, source separation, precision, invalid-batch rollback, input-request telemetry | [`tests/test_otlp.py`](../backend/tests/test_otlp.py) |
| Pagination/export, replay context isolation, dummy labeling, gateway errors, classification validation | [`tests/test_api_models.py`](../backend/tests/test_api_models.py) |
| Normalized endpoints versus inferred interpretation; calculated durations; model/dummy/retained origins | [`tests/provenance.test.cjs`](../frontend/tests/provenance.test.cjs) |
| Native RPC completion arriving before turn-start response | [`tests/test_resume_rpc.py`](../backend/tests/test_resume_rpc.py) |

Run [the routine checks in the developer testing guide](testing.md#routine-checks-before-handoff) from the repository root.

Earlier temporary-data audits reproduced injected context counted as user input, prompt → completion yielding no LLM span, duplicate call IDs losing the earlier call, and rewritten input text ignored on reimport. Attribution now has the v5 regression coverage above; the broader timing/identity concerns and remaining attribution limits stay in the [gap register](data-quality-gaps.md). Audit observations alone are not regression guarantees or accepted behavior.

Update mappings, fixtures, and expected values together. Review identity, evidence retention, metric comparability, and backfill: fixing future imports may leave old rows unchanged. Close a gap only after implementing and verifying its acceptance cases.
