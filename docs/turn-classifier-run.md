# ModernBERT Spark execution

**2026-09-29: Base and Large comparisons complete.** The [accepted plan](turn-classifier-plan.md) owns scope and trade-offs. Both validation-selected models were evaluated, archived and served on Spark. The services were stopped when checked on 4 October; incremental batch execution below used the saved checkpoints. Large improved agreement on the frozen validation and reused test partitions; repeat-seed variability and the previously inspected test set limit the conclusion.

The [Base vs Large report](turn-classifier-comparison.md) owns comparative metrics, all ten loss curves, fixed-checkpoint train/validation diagnostics, seed variability and fit analysis. Its supporting evidence is archived privately; this page owns operational settings, preparation evidence and launch commands.

September/October results below retain their original eight-category taxonomy. The [recalculated summary report](#recalculated-summary-report) compares all models using the seven current categories on both the latest and combined cohorts where predictions are available.

## Frozen data and measured truncation

All 1,431 Astra `xhigh` independent answers joined uniquely to 247 sessions. Preparation recomputed the historical complete-input SHA-256 from preceding/target role-content pairs, verified label hashes and immediate predecessors, and retained all three empty targets. No new Astra calls were made.

Raw headers were available for every selected session. The audit read `parent_thread_id` / `forked_from_id` relationships and grouped substantial exact shared targets (at least 1,024 content characters) and matching 2,048-character conversation prefixes. This produced 239 groups. Generic short replies do not connect groups. This conservative audit does not establish the absence of near duplicates.

Groups are ordered by latest included target timestamp in UTC, then stable group identity. The 70/15/15 allocation uses group counts and never optimizes label balance. Every session belongs to exactly one partition.

| Partition | Groups | Sessions | Turns | Truncated | Empty targets | Median original tokens | Maximum original tokens |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Train | 167 | 173 | 1,011 | 4 | 3 | 746 | 48,972 |
| Validation | 36 | 36 | 173 | 0 | 0 | 537 | 2,530 |
| Test | 36 | 38 | 247 | 0 | 0 | 556 | 2,798 |

| Category | Train | Validation | Test |
| --- | ---: | ---: | ---: |
| writing | 151 | 29 | 14 |
| coding | 334 | 59 | 79 |
| bug-fixing | 145 | 9 | 15 |
| research | 94 | 14 | 25 |
| analysis | 20 | 7 | 31 |
| creative-media | 4 | 1 | 1 |
| guidance | 213 | 40 | 56 |
| other | 50 | 14 | 26 |

Training spans November 17, 2025–September 16, 2026; validation August 13–September 19, 2026; test September 19–24, 2026 (UTC). Keeping whole sessions causes overlap at both boundaries. No session crosses a boundary, but this is not strict nonoverlapping time-window evaluation.

[Shared preprocessing](../cronjob/classifier/classifier/turn_encoder.py) serializes target first, then predecessor, using section/role markers and explicit empty markers. Each section preserves message order. Right truncation retains at most 8,192 tokens, including special tokens. Every row records full source/text hashes, retained-token hash, original/used/dropped counts and the preprocessing version. Token hashes use UTF-8 JSON arrays with default separators and a trailing newline; padding is excluded.

Only four inputs (0.28%) exceed the limit: two coding and two bug-fixing training turns. The largest loses 40,780 tokens. The holdout contains no truncated or empty target, so its scores cannot measure quality on those cases. `creative-media` has one validation and one test example; conclusions for that class remain weak. Astra labels remain inferred references, not human ground truth.

## Completed Base comparison

[Training](../cronjob/classifier/train_modernbert.py) uses ModernBERT-base revision `8949b909ec900327062f0ebf497f51aef5e6f0c8`, a new eight-class head, BF16 autocast, SDPA attention and gradient checkpointing. Microbatch 2 accumulates to effective batch 16; the final smaller batch is normalized by its actual example count. AdamW uses weight decay 0.01, linear decay and 10% warmup.

The comparison tries learning rates `2e-5`, `1e-5`, `5e-5` with seed 42, then repeats the winning rate with seeds 43 and 44. Each run has at most five epochs and two-check validation patience. Selection maximizes fixed-eight-class validation macro-F1, breaking ties by lower loss. Test evaluation occurs only after the selected checkpoint hash is written to `selection.json`.

The smoke run used the longest training input and a short input, performed a finite optimizer update, validated, saved and reloaded weights successfully. That step took 3.53 seconds and peak GPU allocation was approximately 3.85 GiB. This worst-length two-example check is not an estimate of average training throughput.

The five-run comparison selected learning rate `5e-5`, seed 42, epoch 5. The [comparison report](turn-classifier-comparison.md) records its validation/test metrics and later fixed-checkpoint diagnosis. Training-majority and TF-IDF/logistic test agreement were 31.98% and 40.89%.

The selected checkpoint hash is `6b1377cd02d3db9dd3a16b3d37298108e0d23780e14188659cdf3065540d0172`. The checkpoint evidence is archived privately. Comparative inference measurements are in the report.

Spark uses [Dockerfile.spark](../cronjob/classifier/Dockerfile.spark), based on the pinned NVIDIA 26.02 ARM64 PyTorch image. The resulting local image is `agentboard-turn-encoder:20260929`; its ID and installed package snapshot are retained with the run. PyTorch reports `2.11.0a0+eb65b36914.nv26.02`; Transformers is `4.57.6`. Base weights and input artifacts are hash-pinned. Training and serving use local files with the Hugging Face offline settings enabled.

The container `agentboard-encoder-train-01` served the selected Base model after training. Its code is in a separate read-only snapshot; later workspace edits do not change the service. `evidence/train-01/` holds progress, epoch histories, checkpoints, environment pins and original source inputs. `evidence/dataset/` holds the frozen split and token cache. No transcript, label row or checkpoint is committed to Git.

The first dataset snapshot stored source copies under logical names. A complete `train-01/original-inputs/` copy preserves the original manifest filenames for direct preparation replay. The current preparation script preserves that layout itself; a synthetic restoration regression checks identical reconstructed split files. This correction does not change training features, labels or assignments.

Optional `--archive-home` uses the existing filesystem recorder. Spark enables it and archives both successful and failed attempts, their source/code snapshots and checkpoints outside Git. The standalone trainer otherwise needs no AgentBoard import. Ordinary exceptions retain `failure.txt`; abrupt process/host termination can leave working artifacts without a finalized archive. Restarting requires a new output directory; optimizer-state resume is not implemented.

Set `AGENTBOARD_SPARK_HOST` to the SSH host alias and `AGENTBOARD_SPARK_WORKSPACE` to the remote workspace path. Inspect progress without changing the job:

```sh
ssh "$AGENTBOARD_SPARK_HOST" "cat $AGENTBOARD_SPARK_WORKSPACE/evidence/train-01/progress.json"
ssh "$AGENTBOARD_SPARK_HOST" 'docker logs --tail 20 agentboard-encoder-train-01'
```

The exercised entry points, inside the image with the code and evidence mounted, are:

```sh
python prepare_turn_encoder.py --sources /evidence/inputs/sources.json \
  --model /evidence/base-model --output /evidence/dataset
python train_modernbert.py --dataset /evidence/dataset --model /evidence/base-model \
  --output /evidence/train-01 --archive-home /evidence/archive --mode train
```

These paths already exist; do not rerun preparation/training into them. New experiments require new paths. `download_modernbert.py --output NEW_PATH` explicitly downloads only public model files, resolving the revision before download and recording file checksums. Preparation/training never download a replacement model.

The implemented final report compares the encoder, training-majority and training-only TF-IDF/logistic baselines on the exact test partition. It includes fixed-eight-class metrics, confusion matrices, per-class support, truncated/complete/empty/host slices, 1,000 group-bootstrap samples and single-item inference timings. Baselines use decoded retained tokens. Confidence calibration is not attempted on this small validation cohort; scores are uncalibrated. Historical LLM comparisons and real HTTP throughput measurements are not produced by this first launcher.

## ModernBERT-large follow-up

The downloaded checkpoint is `answerdotai/ModernBERT-large`, revision `45bb4654a4d5aaff24dd11d4781fa46d39bf8c13`, with 28 layers and hidden size 1,024. The September Large run used `--match-dataset /evidence/dataset` to verify identical ordered session/turn/group membership, labels, source/text hashes, token IDs and lengths in every partition. The sealed Large dataset is `evidence/dataset-large-01/`; the original Base dataset stays unchanged. Inputs, taxonomy, truncation, effective batch 16, learning-rate candidates, seeds, weight decay, warmup and epoch/patience limits stay the same.

[The benchmark](../cronjob/classifier/benchmark_modernbert.py) compares independent disposable models with one warm-up update and six timed updates on 96 shuffled training turns. It additionally tests one optimizer update on 16 copies of the longest retained input (8,192 tokens), without changing dataset rows or retaining trained weights. Initial predictions on four training examples check attention-backend consistency; this is a limited numerical smoke check, not proof of identical learning trajectories.

| Configuration | Mean seconds/update | Turns/second | Conservative peak memory | Result |
| --- | ---: | ---: | ---: | --- |
| SDPA, checkpointing, microbatch 2 | 5.32 | 3.01 | 18.34 GB | Passed |
| SDPA, no checkpointing, up to 16 examples / 32,768 padded tokens | — | — | GPU allocation cap reached | Rejected |
| FlashAttention 2, no checkpointing, up to 16 examples / 32,768 padded tokens | 1.45 | 11.06 | 59.20 GB | Selected |
| FlashAttention 2, no checkpointing, up to 16 examples / 65,536 padded tokens | — | — | GPU allocation cap reached | Rejected |

The selected setting was **3.68× faster** than conservative Large training in this short sample. It uses BF16 autocast with FP32 parameters, fused AdamW, dynamic padding and length sorting only inside each effective batch. Microbatches are split by both example count and `max_sequence_length × batch_size`; loss weighting preserves each example's contribution. No additional input truncation occurs. Initial SDPA/FlashAttention softmax scores differed by at most 0.00943, below the predeclared 0.02 smoke tolerance; bitwise reproducibility across backends is not claimed.

The memory allowance is interpreted as decimal **80,000,000,000 bytes** (74.51 GiB). All new Spark containers have that Docker memory limit and the same memory-plus-swap limit, allowing no additional swap. The PyTorch CUDA allocator is capped at 60,000,000,000 bytes for runtime/host headroom. The selected stress case peaked at 45.69 GB CUDA allocation, 57.29 GB reserved and 59.20 GB reserved plus process RSS. The last quantity is a conservative estimate on unified memory and may double-count shared allocations. Training also records cgroup usage and checks the budget after physical batches and optimizer steps. These samples and allocator limits are not an exact measurement of every driver allocation.

Benchmark outcomes, including rejected cases and their logs, are retained in `evidence/profile-large-01/`. The original benchmark code is in `code-large/`; the full run uses the separate `code-large-train-01/` snapshot. The new runtime restores the attention backend from each checkpoint manifest; older Base manifests default to SDPA.

The container `agentboard-encoder-large-train-01` served the selected Large checkpoint after training; completed artifacts are in `evidence/large-train-01/`. Its smoke checkpoint reloaded with zero score difference. All five full runs completed five epochs without an out-of-memory failure. Their recorded training/validation/checkpoint time totals **2,036.72 seconds (33.95 minutes)**, excluding initial loading, the smoke test, final reporting and archiving. Maximum CUDA allocation was **32.08 GB**, reserved memory **45.76 GB**, and the conservative reserved-plus-RSS estimate **48.65 GB**, below the 80 GB allowance.

The output includes the performance profile and its original code, preflight test log, image ID and package snapshot. The profile was archived privately. Validation selected learning rate `5e-5`, seed 43, epoch 5, checkpoint hash `b32dd71138af35cd4f62f11e2e38239108595907ac57736a3767c1f25f5f69bd`.

The [comparison report](turn-classifier-comparison.md#loss-curves-and-fit-diagnosis) interprets the quality improvement, late-epoch loss increase and seed instability. Both services returned HTTP 200 for readiness. A synthetic request to Large's classification route returned HTTP 200, category `coding` and the selected checkpoint hash.

Read current progress without changing the job:

```sh
ssh "$AGENTBOARD_SPARK_HOST" "cat $AGENTBOARD_SPARK_WORKSPACE/evidence/large-train-01/progress.json"
ssh "$AGENTBOARD_SPARK_HOST" 'docker logs --tail 10 agentboard-encoder-large-train-01'
```

The following preparation, profiling and training commands used the archived September code and eight-label dataset. With the current scripts, prepare a seven-label dataset first and point `--match-dataset` at a dataset with the same labels. See the [classifier version requirements](../cronjob/classifier/README.md#taxonomy-versions).

```sh
python download_modernbert.py --model-id answerdotai/ModernBERT-large --output /evidence/large-model
python prepare_turn_encoder.py --sources /evidence/inputs/sources.json \
  --model /evidence/large-model --output /evidence/dataset-large-01 \
  --match-dataset /evidence/dataset
python benchmark_modernbert.py --dataset /evidence/dataset-large-01 \
  --model /evidence/large-model --output /evidence/profile-large-01
```

The September training run used these settings and a new output directory.

```sh
python train_modernbert.py --dataset /evidence/dataset-large-01 --model /evidence/large-model \
  --output /evidence/large-train-01 --archive-home /evidence/archive --mode train \
  --microbatch 16 --attention flash_attention_2 --no-gradient-checkpointing \
  --sort-microbatches --max-padded-tokens 32768 --fused-optimizer \
  --memory-limit-bytes 80000000000 --cuda-memory-limit-bytes 60000000000 \
  --evaluation-policy reused-holdout-comparison
```

Validation alone selects checkpoints and learning rates. Since the existing test results informed follow-up discussion, any repeated test score is a **retrospective comparison**, explicitly labeled in the report; a fresh later cohort is needed for a new untouched holdout estimate. Regularization, class weighting, chunking and new labels are not part of this run. The measured generalization gap and scarce classes remain limitations.

## Dedicated service

[The service](../cronjob/classifier/classifier/encoder_service.py) loads one pinned checkpoint and reuses the training serializer/tokenizer. It accepts up to 16 items, a 2 MiB request body and one concurrent inference request; overload returns 429. Invalid inputs and failed inference are explicit errors. Routine logs and validation errors omit transcript bodies. No Codex process, provider fallback or generated explanation is involved.

On 29 September, Base was ready on Spark loopback port 8766 and Large on port 8767. Both containers were stopped and neither port was listening on 4 October; the incremental batch jobs did not restart these services. Both publish the matching container port. Startup verifies the selection/checkpoint hash and artifact/version contracts. Routes are `/healthz`, `/readyz`, `/v1/model` and `POST /v1/turn-classifications`, as specified in the [API contract](turn-classifier-plan.md#7-dedicated-inference-service-on-spark).

**Post-run rule, clarified 4 October:** stop this experiment's Spark services after execution and verification, preserving its artifacts. Persistent serving requires a separate user request. Check container state, GPU compute processes and ports 8766/8767 before handoff; see the [cleanup requirement](specification.md#turn-purpose-encoder-v1). The post-run check confirmed both service containers and all four incremental-job containers exited with restart policy `no`, both ports closed, and no GPU compute processes.

The launcher can also be used independently once `selection.json` exists:

```sh
python serve_turn_encoder.py --selection /evidence/train-01/selection.json --port 8766
```

From the connected machine, an SSH tunnel keeps inference on Spark:

```sh
ssh -N -L 8766:127.0.0.1:8766 "$AGENTBOARD_SPARK_HOST"
```

Identical input IDs are required offline and through the service. Identical batching agrees within `1e-5` absolute score in the smoke check. BF16 single versus padded batches showed a maximum 0.00418 absolute score difference on the synthetic smoke examples; the regression allows 0.01 for that comparison and verifies their categories. Near-tied predictions may change with batch shape; uncalibrated scores are not verified correctness probabilities.

## Incremental inference through 3 October 2026

**Completed 2026-10-04.** The expanded dataset contains 1,915 turns from 311 eligible user sessions. All 1,431 prior full input hashes are unchanged. The 484 added turns span 67 sessions: 381 local and 103 Spark turns. Of these, 456 belong to 64 sessions absent from the earlier cohort and 28 extend three previously seen sessions. Every added turn has recorded terminal evidence and nonempty conversational text. None has the same complete classifier-input hash as an earlier target; related-session and near-duplicate independence is not established.

Selection retains the earlier CLI/editor user-session policy, excluding internal/AgentBoard sources and unsupported thread origins. Complete imported files must precede `2026-10-04T00:00:00+01:00`; 18 files containing later activity, including seven spanning the cutoff, were excluded by the import. The prior dataset remains pinned, and the 87 added eligible source files are retained whole. Target plus immediate-predecessor role/content serialization reproduces every earlier input hash. The expanded dataset is archived privately.

Both original selected checkpoints classified all 484 added turns in isolated Spark containers with networking disabled, BF16 autocast, physical batch 2, and the existing 8,192-token right truncation. No training or checkpoint selection occurred. Saved input hashes, retained-token hashes and truncation metadata match between models for every target.

| Measurement | Base | Large |
| --- | ---: | ---: |
| Completed predictions | 484 | 484 |
| Truncated inputs | 2 | 2 |
| Model loading | 9.42 s | 13.18 s |
| Loading plus input preparation/batch inference/output writing | 22.96 s | 28.09 s |
| Peak CUDA allocation | 2.37 GB | 2.20 GB |

These single-run timings exclude container startup and initial artifact verification; they are not HTTP latency or repeated throughput benchmarks. The largest original input has 8,992 tokens and loses 800. Large uses FlashAttention 2 and Base uses SDPA, as saved with their checkpoints.

The encoders agree with each other on **320/484 turns (66.12%)** and disagree on 164. The user explicitly authorized the external transcript transfer, and all eight historical GPT model/effort configurations also classified the same 484 targets through ChatGPT OAuth. Each GPT call receives one full target plus its immediate predecessor, using the existing prompt and taxonomy. GPT inputs are untruncated. This run uses Codex CLI 0.160.0, with up to six concurrent calls per configuration; CLI/runtime and provider revisions are not controlled across historical runs.

| Configuration | Matches with Astra / 484 | Astra agreement | Eight-class macro-F1 |
| --- | ---: | ---: | ---: |
| ModernBERT Base, frozen | 301 | 62.19% | 0.5000 |
| ModernBERT Large, frozen | 350 | 72.31% | 0.6014 |
| GPT-5.6 Luna, low | 347 | 71.69% | 0.6159 |
| GPT-5.6 Luna, max | 392 | 80.99% | 0.7766 |
| GPT-5.6 Sol, xhigh | 408 | 84.30% | 0.7244 |
| GPT-5.6 Terra, low | 400 | 82.64% | 0.8324 |
| GPT-6 Luna, low | 360 | 74.38% | 0.6288 |
| GPT-6 Luna, max | 404 | 83.47% | 0.7257 |
| GPT-6 Sol, xhigh | 421 | 86.98% | 0.8215 |

The reference is GPT-6 Astra xhigh, independently run on all 484 targets. Scores measure agreement with model-generated labels; human adjudication was not performed. Macro-F1 equally weights all eight classes, with zero division set to zero. GPT-6 Sol has the highest overall agreement among the compared configurations; GPT-5.6 Terra has the highest macro-F1. Only two reference targets are creative-media, so rare-class results have little support.

Large exceeds Base agreement by 49 turns (10.12 percentage points): 89 match Astra only with Large, 40 only with Base, 261 with both and 94 with neither. On the 456 turns from new sessions, agreement is 331/456 (72.59%) for Large and 283/456 (62.06%) for Base; on the 28 extending earlier sessions it is 19/28 and 18/28. Of the two truncated inputs, Large matches one and Base matches neither; this slice is too small to characterize truncation quality.

All 3,872 GPT classifications succeeded in 3,873 attempts. One GPT-6 Luna max call timed out after WebSocket connection errors and succeeded on an identical-input retry. Both attempts are retained. Call timing includes CLI startup and transport under concurrent execution and is not a serial model benchmark. The existing 1,431 labels per configuration remain preserved in their original archives; [combined coverage](experiment-storage.md#dataset-and-classification-coverage) is complete for all 1,915 targets.

Verification checks all 4,840 prediction identities and input hashes, every GPT prompt/response contract, and encoder checkpoint hashes, scores and input lengths. The initial Base launch failed before inference because its module path was wrong; its complete log is retained with the successful corrected run and Large run. Prior labels, checkpoints and training partitions remain unchanged. The Spark execution archive pins both original checkpoint archives. All 32 files were also verified from the host account after correcting this run's container-created ownership.

The final comparison archive pins all eight GPT runs, prior labels, the expanded dataset and encoder evidence. Its standalone analysis regenerated all 11 result files byte-for-byte. The archive includes consolidated labels, reference answers, disagreements, per-class metrics, cohort slices, usage and execution evidence. The earlier encoder-only report remains immutable; its pending-GPT status records the state before transfer approval.

## Incremental inference through 21 October 2026

**Encoder phase completed 2026-10-22; reference comparison completed 2026-10-23.** Imported 1,408 local and 398 Spark rollout files into the isolated worktree database before inference. Plain JSONL and decompressed Zstandard rollouts retain every source line; complete files containing activity at or after `2026-10-22T00:00:00+01:00` were excluded (25 files, including six spanning the cutoff). All 1,806 selected files passed raw-archive and capture SHA-256 round trips. SQLite integrity and foreign-key checks passed; the shared baseline remained unchanged. The local import exhausted disk space once, then completed after removing verified redundant staging copies and retrying failed/remaining files. Initial attempts and recovery evidence remain private.

Using the earlier source policy, the expanded cohort contains **2,704 turns from 405 user sessions**. All 1,915 earlier input hashes are unchanged. There are 789 added turns from 104 complete source files; 11 empty target conversations are recorded as excluded. The 778 eligible completed turns comprise 700 local and 78 Spark turns; 751 belong to previously unseen sessions and 27 extend earlier sessions. New-source selection requires activity since the preceding 3 October cutoff. Related-session and near-duplicate independence remain unestablished.

The original frozen Base and Large checkpoints each produced 778 verified predictions. They agree on **578/778 (74.29%)**, with 200 disagreements. At the end of the encoder phase, no new reference labels had been generated; the subsequent Astra comparison is recorded below. Earlier labels, training splits and checkpoints remain unchanged. One input has 8,360 tokens and loses 168 under the existing 8,192-token right truncation. Full input hashes, retained-token hashes and lengths match between both models.

| Measurement | Base | Large |
| --- | ---: | ---: |
| Completed predictions | 778 | 778 |
| Loading plus preparation/inference/output writing | 64.03 s | 75.99 s |
| Peak CUDA allocation | 2.37 GB | 2.15 GB |

Jobs ran sequentially in network-disabled Spark containers, with BF16 autocast, physical batch two, 12 GB container limits and 6 GB CUDA allocation limits. Another GPU workload remained running, so these single-run durations are not controlled throughput measurements. Both classifier containers exited successfully; inference ports 8766/8767 were closed, and only the unrelated GPU workload remained.

The dataset archive retains the complete added source files and pins the prior dataset. The result archive retains all 1,556 predictions, exact inputs, code, execution logs and import/recovery evidence. Checkpoint weights remain in the pinned Spark archives; their hashes were verified during loading. The comparison and disagreement outputs regenerated byte-for-byte from saved artifacts without model calls. This encoder-only archive remains unchanged; the subsequent GPT comparison pins it as evidence.

Verification: 63 focused import/capture/adapter tests and four synthetic cutoff-selection checks passed. All prediction identities, scores, input/checkpoint hashes and truncation metadata passed validation. Archive verification, documentation links and `git diff --check` passed. Full application suites, browser, private-endpoint and schema checks were not run because no product code, UI, Codex CLI or app-server integration changed.

### Astra reference and repeated GPT comparison

**Completed 2026-10-23.** Following explicit transfer approval, all eight historical GPT configurations independently labeled the same 778 eligible turns using the saved ChatGPT login, unchanged prompt/taxonomy and full target/immediate-predecessor text. GPT-6 Astra xhigh is the model-generated reference; human adjudication has not been performed. All 6,224 calls succeeded in 6,224 attempts. Initial simultaneous archive allocation caused local lock collisions before seven configurations started; sequential allocation resolved these without model-call retries, and the invocation evidence is retained.

The table also includes all three frozen UltraBERT checkpoints, added in the [subsequent inference run](#ultrabert-on-the-same-778-turns). Existing reference and comparator labels are unchanged.

| Configuration | Matches with Astra | Agreement | Macro-F1 |
| --- | ---: | ---: | ---: |
| GPT-5.6 Luna max | 596 / 778 | 76.61% | 0.7944 |
| GPT-5.6 Sol xhigh | 582 / 778 | 74.81% | 0.6391 |
| GPT-6 Sol xhigh | 579 / 778 | 74.42% | 0.7726 |
| ModernBERT Large, frozen | 579 / 778 | 74.42% | 0.6080 |
| GPT-6 Luna low | 573 / 778 | 73.65% | 0.6090 |
| GPT-6 Luna max | 570 / 778 | 73.26% | 0.7672 |
| GPT-5.6 Terra low | 552 / 778 | 70.95% | 0.6844 |
| GPT-5.6 Luna low | 543 / 778 | 69.79% | 0.5978 |
| ModernBERT Base, frozen | 523 / 778 | 67.22% | 0.5144 |
| UltraBERT-380M, recommended optimizer, frozen | 508 / 778 | 65.30% | 0.5411 |
| UltraBERT-380M, original optimizer, frozen | 496 / 778 | 63.75% | 0.5164 |
| UltraBERT-150M, frozen | 475 / 778 | 61.05% | 0.5010 |

Macro-F1 weights all eight categories equally, with zero division set to zero. Astra assigned only one new turn to creative-media, so that class's metrics are particularly sensitive to individual labels. These results describe agreement on this cohort, not human accuracy or a general model ranking. GPT-5.6 Luna max has the highest new-turn agreement (596/778); GPT-6 Sol xhigh has the highest combined agreement across all 2,693 labeled turns (2,295/2,693, 85.22%). The combined result preserves the earlier 1,915 labels and is not a rerun of those inputs.

Large exceeds Base by 56 matches (7.20 percentage points): 105 match Astra only with Large, 49 only with Base, 474 with both and 150 with neither. On 751 turns from previously unseen sessions, Large matches 555 (73.90%) and Base 505 (67.24%). On the 27 turns extending earlier sessions, they match 24 and 18 respectively. Both match the single truncated input; this does not establish truncation quality.

The GPT run used Codex 0.163.0; the prior incremental run used 0.160.0. Provider model revisions and sampling state are not exposed. The calls spanned 96.67 minutes with up to six workers per configuration; timing includes startup and transport under concurrent execution and is not a serial model benchmark. Different cohorts and runtime versions prevent attributing historical agreement changes to any single cause.

The comparison archive pins the dataset, both encoder results, all eight new GPT runs and the eight prior result sets. All 12 comparison/consolidation output files regenerated byte-for-byte from saved inputs without model calls. The private artifacts retain full inputs, responses, usage, per-class confusion matrices, cohort slices, disagreements and source references. [Current coverage](experiment-storage.md#dataset-and-classification-coverage) records 2,693 available labels per configuration and the 11 empty targets excluded from the requested run.

Verification checks all 6,224 new GPT identities/input hashes and response contracts, every recorded prompt/log/response hash, and the two existing 778-row encoder result sets. The synthetic end-to-end analysis check covers consolidation, cohort slices, reference answers and exact excluded-target coverage. Archive verification and deterministic replay passed. Coverage replay also regenerated byte-for-byte, with exact identity checks for the 11 excluded targets. Documentation links, result-table arithmetic and `git diff --check` passed. Application, browser, private-endpoint and schema checks were not repeated for this results-only update.

### UltraBERT on the same 778 turns

**Completed 2026-10-23.** All three saved validation-selected checkpoints produced 778 predictions each, with no retraining or reselection. The 150M checkpoint is LR 2e-5 / seed 44 / epoch 4; original 380M is LR 1e-5 / seed 42 / epoch 4; recommended-optimizer 380M is LR 1e-5 / seed 42 / epoch 5. Selection manifests and every checkpoint file matched their saved hashes before and after inference. The exact serialized inputs match the earlier comparison, and all ten existing model/reference result sets reproduce their earlier metrics.

The recommended 380M matches Astra on 508/778 turns (65.30%, macro-F1 0.5411), 12 more than original 380M: 43 match only with the recommended checkpoint, 31 only with the original, 465 with both and 239 with neither. All three UltraBERT checkpoints have lower agreement than both ModernBERT checkpoints and all seven GPT comparators on this cohort. Recommended 380M trails ModernBERT Large by 71 matches (9.13 percentage points); its macro-F1 exceeds ModernBERT Base's 0.5144 despite lower overall agreement. On 751 turns from previously unseen sessions, the UltraBERT checkpoints match 457, 474 and 487 respectively; on 27 turns extending earlier sessions, they match 18, 22 and 21. These are descriptive model-label comparisons, not human accuracy or an established optimizer effect.

All three UltraBERT tokenizers produce identical retained tokens. One input has 8,518 tokens and loses 326 under right truncation to 8,192, versus 8,360 original tokens and 168 dropped for ModernBERT. All five encoders match Astra on that input; a single example cannot establish truncation quality. The private report includes class confusion matrices, host/session slices, pairwise model agreement and disagreements.

| Measurement | 150M | 380M original | 380M recommended |
| --- | ---: | ---: | ---: |
| Completed predictions | 778 | 778 | 778 |
| Loading plus preparation/inference/output writing and final integrity check | 31.95 s | 50.34 s | 52.52 s |
| Peak CUDA allocation | 1.08 GB | 2.13 GB | 2.13 GB |

Spark jobs ran sequentially with networking disabled, read-only checkpoint mounts, BF16 autocast, FlashAttention 2, physical batch two, 12 GB container limits and a 6 GB CUDA allocation cap. The pinned image used Transformers 5.16.1 and NVIDIA PyTorch 2.11.0a0. All containers exited successfully without OOM or published ports; no GPU processes remained. Timings include model loading and evidence validation and are not controlled throughput comparisons with the earlier ModernBERT run.

The Spark archive retains all three complete selected checkpoints, inputs, runtime, commands and results; all 73 files passed archive verification. The local comparison archive pins the prior comparison, dataset and GPT coverage, and retains the collected inference evidence and standalone analysis. Selected weights remain in the verified Spark archive. This extension supplied the native v1 comparison; the [November 5 revision](#merged-label-revision--5-november-2026) merged its labels. GPT coverage remains 2,693/2,704 per configuration, while this UltraBERT follow-up covers only the 778 new eligible turns. Earlier archives remain unchanged.

Verification checked all 2,334 prediction identities, full/retained input hashes, finite normalized scores, category maxima, token lengths and checkpoint hashes. A synthetic metric check and six invalid-evidence rejection cases passed. All three comparison outputs regenerated byte-for-byte from saved inputs without model calls. Archive verification, documentation links, result arithmetic and `git diff --check` passed. Application, browser, provider-endpoint and schema checks were not repeated because this follow-up changes no product code or integration.

The subsequent [category disagreement diagnosis](ultrabert-turn-classifier.md#category-disagreements-on-newer-turns) finds that 109 repeated monitoring turns contribute 65 of recommended 380M's 71-match deficit to Large. It records category confusions, reference ambiguity and exploratory session/task exclusions; the full-cohort results above remain unchanged.

## Merged-label revision — 5 November 2026

**Local results revised on 5 November 2026.** All locally cataloged saved inference artifacts received explicit `session-purpose-v2` views, merging `bug-fixing` into `coding`. The November 5 navigation selected these views for Astra, the seven GPT comparators, both ModernBERT models and all three UltraBERT checkpoints, plus regenerated comparison, disagreements, coverage and review references. [Archive coverage](experiment-storage.md#dataset-and-classification-coverage) records the 138 source references, preservation checks and remote-only gap. Those 25,434 predictions include 1,890 mapped Bug-fixing labels. The revision made no inference calls.

The conversion maps each saved hard decision. Original probabilities are retained separately; supplementary merged probabilities sum Coding and Bug-fixing. Their argmax differs from the mapped winner on one latest ModernBERT Base prediction and six UltraBERT-150M predictions, so using it would be a separate decision rule. None of those seven saved winners was replaced by that alternative.

**Verification:** all source/result hashes and input identities passed; every regenerated confusion matrix matches a direct collapse of its native eight-category matrix. All 164 projection outputs and the separate coverage report reproduced byte-for-byte. Current coverage remains 2,693 available and 11 excluded empty targets per GPT configuration. All three saved review workspaces retain their input, label status, duplicate pairs and embeddings; the supported review API exposes seven categories. Offline checks passed: 710 backend tests, 181 classifier tests, 55 frontend tests, lint and formatting. Seven live tests were deselected; four optional PyTorch tests and the opt-in Spark checkpoint test were skipped. No browser or live model check was run for this saved-data conversion.

### Recalculated summary report

**6 November 2026, using turns through 21 October.** Agreement measures how often the saved prediction and GPT-6 Astra xhigh assigned the same category after merging Bug-fixing into Coding. All configurations cover the latest 778 eligible turns. Each GPT configuration covers 2,693 labeled turns in total. The source dataset includes 11 additional empty turns excluded from the October run.

| Comparator | Matches / 778 | Agreement | Extra matches from merge | Macro-F1 | Matches / 2,693 | Agreement | Macro-F1 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| GPT-5.6 Luna max | 602 | 77.38% | +6 | 0.7986 | 2,260 | 83.92% | 0.8015 |
| ModernBERT Large | 590 | 75.84% | +11 | 0.6085 | — | — | — |
| GPT-5.6 Sol xhigh | 589 | 75.71% | +7 | 0.6181 | 2,255 | 83.74% | 0.7148 |
| GPT-6 Sol xhigh | 587 | 75.45% | +8 | 0.7671 | 2,321 | 86.19% | 0.8211 |
| GPT-6 Luna low | 586 | 75.32% | +13 | 0.6136 | 2,093 | 77.72% | 0.6718 |
| GPT-6 Luna max | 575 | 73.91% | +5 | 0.7643 | 2,246 | 83.40% | 0.7960 |
| GPT-5.6 Terra low | 562 | 72.24% | +10 | 0.6951 | 2,137 | 79.35% | 0.7367 |
| GPT-5.6 Luna low | 556 | 71.47% | +13 | 0.5965 | 2,041 | 75.79% | 0.6761 |
| ModernBERT Base | 541 | 69.54% | +18 | 0.5212 | — | — | — |
| UltraBERT 380M, recommended optimizer | 521 | 66.97% | +13 | 0.5253 | — | — | — |
| UltraBERT 380M, original optimizer | 509 | 65.42% | +13 | 0.5044 | — | — | — |
| UltraBERT 150M | 495 | 63.62% | +20 | 0.5205 | — | — | — |

Extra matches count former Coding versus Bug-fixing disagreements on the latest turns. Macro-F1 gives each of the seven categories equal weight. The combined columns cover the seven GPT comparators. The five encoder comparisons use the latest-turn cohort.

| Astra category | Latest 778 turns | All 2,693 labeled turns |
| --- | ---: | ---: |
| Writing & communication | 104 | 352 |
| Coding | 263 | 1,088 |
| Information gathering | 106 | 305 |
| Analysis & calculations | 64 | 175 |
| Creative media | 1 | 9 |
| How-to & procedural guidance | 78 | 462 |
| Other / unclear | 162 | 302 |

Recalculation joined predictions to Astra by session, turn and full input hash. All agreement counts, confusion matrices and macro-F1 scores matched the pinned seven-label comparison. The calculation reused the saved decisions and made zero model calls.

The verified report archive contains the source references, calculation and rendering scripts, and matching JSON and Markdown outputs. Both outputs reproduced byte-for-byte.

## GPT-6.2 Sol comparison

**Initial attempt on 2026-11-17.** The private endpoint was unreachable. After the user authorized this cohort for the saved ChatGPT login, Codex CLI 0.163.0 attempted the first target with GPT-6.2 Sol at `xhigh`. The provider returned HTTP 400 `model_not_found`, and the refreshed account model catalog lacked that ID. The attempt produced zero predictions.

The verified private archive preserves the failed attempt, pinned inputs, runner and zero-coverage report.

### GPT-6.2 Sol and Astra at high

The user selected `high` for both models after the model catalog listed GPT-6.2 Sol and Astra. Codex CLI 0.169.1 uses the saved ChatGPT OAuth login for independent seven-label classification of all 2,704 pinned target and predecessor inputs. The comparison uses the saved GPT-6 Astra xhigh reference on 2,693 turns and encoder predictions on the latest 778. The 11 previously excluded empty targets count toward coverage and agreement between the two new models.

Both initial requests completed. The runner originally rejected startup notices because Codex emitted them as errors. It now accepts those exact messages, validates the two original replies, and retains the initial receipts and the validation records. The full runs checkpoint each accepted label as they proceed.

**Sol completed on 18 November 2026.** GPT-6.2 Sol high classified all 2,704 turns in 2,704 recorded calls. It matched saved GPT-6 Astra xhigh on 2,315 of 2,693 turns (85.96%, macro-F1 0.8152). GPT-6 Sol xhigh led the saved comparators on this cohort with 2,321 matches (86.19%). On the latest 778 turns, GPT-6.2 Sol high matched 591 (75.96%, macro-F1 0.7557). ModernBERT Large matched 590, GPT-6 Sol xhigh matched 587, and GPT-5.6 Luna max led with 602. All 11 newly covered turns without a saved label had empty target text and were classified as Other.

**Astra completed on 18 November 2026.** GPT-6.2 Astra high led agreement on both cohorts. It matched saved GPT-6 Astra xhigh on 2,374 of 2,693 turns (88.15%, macro-F1 0.8327) and 607 of 778 latest turns (78.02%, macro-F1 0.7857). GPT-5.6 Luna max recorded the highest latest-cohort comparator macro-F1 at 0.7986. The new GPT-6.2 models agreed with each other on 2,504 of 2,704 turns (92.60%), including 702 of the latest 778 (90.23%). Both assigned Other to all 11 additional empty targets.

Codex backed off after HTTP 429 responses and a capacity warning on the GPT-6.2 Astra route. The queue resumed with two concurrent workers during the Sol run and four after Sol finished. The validator checked the saved structured replies after startup and transport notices, and both runs finished with 2,704 accepted labels from 2,704 recorded calls each. Independent counts from the saved labels matched the final report and all paired input hashes. The private archive verified both runs and the joint report.

### Astra at the lowest supported effort

The user requested no reasoning effort, or the lowest supported setting. The Codex OAuth catalog lists `low` as the minimum for both `gpt-6.2-astra` and `gpt-6-astra`. Both run independently on all 2,704 pinned turns with the seven-label rubric. Comparisons pair the 2,693 saved GPT-6 Astra xhigh references, both prior GPT-6.2 high runs, and the frozen encoder results on the latest 778. Direct model agreement also includes the 11 empty targets.

GPT-6.2 Astra low completed all 2,704 targets. It matched saved GPT-6 Astra xhigh on 2,397 of 2,693 labeled turns (89.01%, macro-F1 0.8513) and 617 of the latest 778 (79.31%, macro-F1 0.7995). Its labels agree with GPT-6.2 Astra high on 2,610 of 2,704 turns. The verified private archive records the full comparison and call evidence.

On the 778-turn latest cohort, GPT-6.2 Astra low matched 617 saved labels (79.31%, macro-F1 0.7995). GPT-6.2 Astra high matched 607 (78.02%, macro-F1 0.7857). The two effort settings agreed with each other on 748 of these turns.

GPT-6 Astra low completed all 2,704 targets. It matched saved GPT-6 Astra xhigh on 2,338 of 2,693 labeled turns (86.82%, macro-F1 0.8657) and 639 of the latest 778 (82.13%, macro-F1 0.8327). Its labels agree with GPT-6.2 Astra high on 2,307 of 2,704 turns. The verified private archive records the full comparison and call evidence.

The GPT-6 Astra provider continued to return HTTP 429 after the GPT-6.2 queue finished. A local worker with two concurrent calls resumed from validated labels and completed the run. The two `low` models agreed on 2,325 of all 2,704 turns (85.98%). The verified archive contains the joint report from both archived runs.

### GPT-6.2 Astra high reference

**Selected 19 November 2026.** GPT-6.2 Astra high provides model-generated labels for all 2,704 turns. The seven-label comparison uses 2,693 common turns for GPT models and the latest 778 for all comparators, including five encoder checkpoints. The report also measures full 2,704-turn agreement for the recent GPT runs that scored the 11 empty targets.

The `low` run of GPT-6.2 Astra is closest to the selected reference on both cohorts, with **2,599/2,693 (96.51%)** and **748/778 (96.14%)**. GPT-6.2 Sol high follows with **2,493/2,693 (92.57%)** and **702/778 (90.23%)**. UltraBERT 380M with the original optimizer leads the encoders on the latest cohort with **613/778 (78.79%)**. ModernBERT Large matches **511/778 (65.68%)**. [Earlier scores](#recalculated-summary-report) use the original GPT-6 Astra xhigh reference.

The historical audit scored 90,732 prediction rows across 71 distinct saved artifacts representing 138 source references. Repeated predictions in different artifacts retain their own denominators. The join excluded 828 rows without a turn identity, 119 with a different full input hash, and two invalid results. The stopped GPT-6.2 Astra `xhigh` run matched 122 of its 129 saved predictions and is reported in a separate partial result. The recalculation made no model calls. Predictions stored only on Spark remain outside the audit because its hostname could not be resolved on 19 November.

The verified private archive preserves the reference, coverage, paired scores, historical audit and partial-run evidence. The seven core outputs replayed byte-for-byte and independent confusion counts matched the report. Offline checks passed with 710 backend, 182 classifier and 55 frontend tests, plus lint and formatting.

## Verification

- Offline backend after the inherited-metadata importer fix: `pytest -m 'not e2e' -q` — 639 passed, six live tests deselected.
- Frontend: `node --test frontend/tests/*.test.cjs` — 54 passed.
- Independent classifier: `PYTHONPATH=cronjob/classifier .venv/bin/pytest cronjob/classifier/tests -q` — 79 passed; three local skips (older optional ML round trip, new PyTorch accumulation regression and explicit Spark GPU test).
- Base Spark checks: real 8,192-token smoke training/save/reload and 17 synthetic direct-service/tokenizer tests passed. Selected-checkpoint HTTP readiness was confirmed in the original run.
- Large Spark: real smoke training/save/reload passed with zero prediction difference; 40 tests passed for batching, uneven gradient accumulation, source/split integrity, tokenizer boundaries and direct-service parity. Tests used `TURN_ENCODER_SMOKE_MODEL=/evidence/large-preflight-01/smoke` and the three focused files `test_encoder_batches.py`, `test_turn_encoder.py`, `test_spark_encoder.py`. Two larger benchmark candidates hit the intentional CUDA allocation cap and were rejected; the selected setting passed.
- Python lint, repository formatting and `git diff --check` passed. The locked developer setup preserved the existing dev database.

The September training completion check confirmed all five Large manifests, the frozen selection, final report, successful archive, both readiness routes and one synthetic selected-model HTTP classification. The October incremental analysis passed five synthetic metric-parity cases and a synthetic end-to-end report/consolidation check before real-result verification and deterministic replay. Documentation links and `git diff --check` passed; application tests were not repeated for this results-only update. HTTP throughput has not been benchmarked. Browser and private integration tests were not run: no app UI or Codex integration changed. The separately authorized classifier experiments use frozen Spark inference and ChatGPT OAuth as recorded above.
