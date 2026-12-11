# R2 publication and review collection

## Find the current publication data

Open `START-HERE.md` at the root of the private `soilie3d-publication-work`
bucket. It points to `files/outputs/2026-10-25/README.md` and gives the SHA-256
of the adjacent `manifest.json`. The manifest identifies
the authoritative room membership and timing records. For the current review,
follow the separate root pointer `active-review.json` in `START-HERE.md`.
Its preparation receipt identifies the corrected pair assignments, packet and
results location. The date is the start of the room-generation campaign.
Individual records carry their actual generation dates.

| To find | Bucket and location |
| --- | --- |
| All 10,000 final SOILIE rooms | Private publication directory, `soilie/rooms.jsonl.gz`. Each row links the native input, canonical geometry digest, timing and public JSON/SVG. |
| Baseline room sources | The dated private directory indexes the LayoutGPT and Infinigen rooms in `layoutgpt/rooms.jsonl.gz` and `infinigen/rooms.jsonl.gz`. Each contains 120 bedrooms and 120 living rooms. |
| Geometry shown to reviewers | Under the active review prefix, `artifacts/source/source-scenes.json` contains the selected rooms, including the corrected Infinigen floor outlines. |
| Matched comparisons | Under the active review prefix, `artifacts/source/pair-slots.json` lists each current pair ID and both scene IDs. Join the public judgments on the current pair ID (`newPairId`). |
| Source verification | Private publication directory, `verification/`. The baseline map identifies all 480 native sources, including archive members and the supplementary records for two Infinigen bedrooms. |
| Public benchmark geometry and drawings | `soilie3d-data-staging/files/outputs/2026-10-25/soilie/`, indexed by `catalog/files-index.json`. Each benchmark record has a geometry JSON and a diagram SVG. |
| Reviewer instructions, paired images and progress | Follow `preparation.key` in `active-review.json`. The gallery and monitor both use this receipt. [Windows and Linux commands](../../scripts/REPRODUCIBILITY.md) |

The dated indexes link back to the original keys. Older private comparison
archives also hold baseline source rooms and earlier review exposure records.
Original generation dates govern historical retention because the Cloudflare
migration gave older objects new storage timestamps.

### What the public room files contain

The June 2024 run stores the ordinary SOILIE output in each room folder.
The Blender input JSON records the coordinates supplied to the renderer.
Two bird's-eye PNGs show the fully visible room and its imagination effect.
Numbered PNGs supply the source frames for the animated GIF. The CSV records
the final placements.

The October campaign timed layout generation. Its observer saved the final
placement and exited before the renderer wrote those files. The JSON in each
benchmark folder describes measured geometry, and the SVG visualizes that
geometry. The private AI review packets use their own standardized views.
Verifying the benchmark index or the review packets establishes coverage for
those artifacts only. A subsequent visual export must match the frozen room
and keep its render time separate from the measured generation time.

The 480 corrected review pairs use 386 distinct SOILIE rooms. A room used
in two comparisons has one visual export. Each public bundle lives in
`render/` beside its room's geometry JSON and SVG. The original export queue
covers 385 of those rooms. A supplement renders the remaining room from its
frozen placement, preserving the existing exports and generation timings.

On the prepared workstation, run or resume the export with
`./scripts/Render-PublicationRooms.ps1` (PowerShell) or
`bash scripts/Render-PublicationRooms.sh` (Linux). Supply the R2 credential
file through `SOILIE_R2_CREDENTIAL_FILE`. The private runtime map under
`.codex/publication-render-20261209/` identifies the pinned Blender binary,
historical assets and source for each generation group. The worker verifies
the recorded placements before writing images, uploads one room at a time,
reads the files back from R2, verifies catalog inclusion and clears that
room's local staging directory. Relaunch the same command after an interruption.

To queue the extra room, run `./scripts/Render-PublicationRooms.ps1 --supplement --run`
(PowerShell) or `bash scripts/Render-PublicationRooms.sh --supplement --run`
(Linux). This command can run alongside the original controller. It waits for
the original exports and acquires the same exclusive render lock before starting
Blender. The private `render-verification/supplements/<protocol>/binding.json`
maps the corrected pairs to the intended renders. Once all 386 bundles have
passed checksum and catalog verification, `verified-linkage.json` in the same
directory identifies the receipt and files for every pair.

To build the map from the archived runtime inputs on a fresh workstation, run
the same launcher with `--prepare`. Use `--prepare --help` for the paths to the
cohort manifest, baseline runtime, corrected renderer, Blender and Python.
Preparation checks their source files before creating the private overlays.

Watch pair coverage for each baseline and room type (120 pairs per condition),
and the distinct SOILIE rooms used in those pairs by local or Lambda generation,
with `./scripts/Watch-PublicationRenders.ps1` or
`bash scripts/Watch-PublicationRenders.sh`. Add `--once` for a snapshot.

For a 2026 visual export, validate the output directory against the final
placement snapshot for that room. Supply the placement captured by the same
Blender process that rendered the images as `--geometry-proof`. For a room with
a recorded correction, use its corrected placement as the reference. Both
commands below read local files.

```powershell
./scripts/run-method.ps1 -m serverless.benchmark.render_bundle ".codex/room/output/1" --native-final ".codex/room/frozen-final.json" --geometry-proof ".codex/room/rendered-final.json"
```

```bash
bash scripts/run-method.sh -m serverless.benchmark.render_bundle ".codex/room/output/1" --native-final ".codex/room/frozen-final.json" --geometry-proof ".codex/room/rendered-final.json"
```

The December 8 selection completes the 480 pairs for the publication review.
The November handoff contained 458 pairs under its original criteria. The
cohort history below records the matching rules and subsequent additions.
The publication review uses a fresh GPT-6.2 Astra Max Codex subagent for each
judgment. The R2 tools prepare its inputs and preserve the exact outputs.
The separate Luna/Work comparison uses the Work interface, targets 120
bedrooms and 120 living rooms, and still requires its own pilot.

The personal account endpoint is fixed in code. `--credentials` reads the existing private `CloudFlareDNSAdmin` JSON file, verifies its account token, and derives R2 access credentials in memory. It neither reads an AWS profile nor passes credentials to ChatGPT Work. Review data uses private `soilie3d-publication-work`; the R2 S3 API has no equivalent of S3 public-access-block, so independently verify private bucket settings and token scope before use. R2 checkpoint identity is SHA-256; original AWS version IDs remain provenance and are not R2 version IDs.

For the separate Luna comparison, this read-only command retrieves the November
authorization from R2, checks the manifest and artifact hashes, and creates a
new local file under `.codex`.

```powershell
python -B -m serverless.cloud_benchmark.handoff_r2 --credentials 'C:\Users\mike\Dropbox\Projects\Websites\SOILIE-3D-WEB\.secrets\credentials.json' --manifest-key 'handoffs/20261119-bedroom-comparison/manifest.json' --manifest-sha256 '0ca14a8c43d649915ccb19e3f20b1880a104fc9844773b9c21c12cb7b29b9b1a' --artifact-key 'handoffs/20261119-bedroom-comparison/files/.codex/project-dashboard-20261118T232940Z/LAYOUTGPT-LUNA-FULL-SET-DECISION-20261119.md' --output '.codex/r2-continuity/luna-decision.md'
```

The same command accepts another exact member of that manifest, including the terminal matched-input and cohort files. It never overwrites the local destination. The handoff is not a frozen Luna prompt set and does not itself establish the pilot/method gates.

For existing code that reads original benchmark receipts or publishes validated analysis, set `SOILIE_RESEARCH_STORE=r2`, `SOILIE_R2_ENDPOINT=https://3753eb0b5e08a8aa26d796828482f953.r2.cloudflarestorage.com`, and `SOILIE_R2_CREDENTIAL_FILE` to the private credentials path in the controlling process. The adapter preserves original logical bucket/key values and routes `files/outputs/` and `catalog/files-index.json` to `soilie3d-data-staging`, `private/` to `soilie3d-private-staging`, the original `research-checkpoints/` bucket to `soilie3d-research-checkpoints`, and the temporary-result `attempts/` bucket to `soilie3d-benchmark-attempts`. It rejects other paths and never falls back to AWS credentials. `compile_box_support`, `publish_release`, `publish_counterbalanced`, and the existing benchmark evidence reader use it. The `files/outputs/website-comparisons/` source prefix was observed empty during migration, so that older publication entrypoint is not proven ready; do not infer that a final manifest or cohort exists. Other historical AWS-only scripts, including the legacy versioned/evicting private archive and metered generation controllers, have not been converted and must not be run under a claim of R2 continuity. The temporary attempts are recovery material, not automatically accepted results.

To retrieve one migrated research archive without altering its frozen receipt, run `python -B -m serverless.cloud_benchmark.research_restore --credentials $CredentialPath --receipt $OriginalReceipt --output $NewScratchFile`. The output must be a new path in project `.codex`; the program verifies exact length and SHA-256 and does not extract or delete the archive. It uses the receipt's original bucket, key, and version identity as provenance, but reads and verifies the migrated R2 object by its unchanged key.

## Original 480-pair Work/UI study

For a new individual-judge run with GPT-6.2 Astra, pass `--provider chatgpt --model "GPT-6.2 Astra" --effort max` during protocol preparation. Each accepted judgment needs the visible model and Max setting from its own isolated Work session. Ultra enables delegation. The choice of effort matters when comparing independent judges. [ChatGPT model settings](https://learn.chatgpt.com/docs/models#choose-a-model)

The December 6 readiness check streamed and verified all 13 files in the November handoff. Its private receipt is `soilie3d-publication-work/handoffs/review-readiness-20261206/7c6d4607d520fe4ed9b32ff76de037cc45e4aefa82c9a0354926d3552f2e6b4a.json`. The matching report records 111 LayoutGPT and 107 controlled Infinigen bedroom pairs, plus 120 living-room pairs for each baseline. The receipt records input availability. Collection progress comes from the selected protocol's validated response checkpoints.

### Cohort selection for the publication

The timing cohort contains 2,500 rooms per platform and room type. Each
completed replacement takes the place of a distinct, previously unpaired
local room of the same type and requested furniture count. Include every
completed replacement, including rooms that add no pair. Keep the individual
attempts, execution dates, selection decisions and before-and-after timing
distributions. Report the inventory conditioning when interpreting local timings.

The first replacement batch used the ordinary bedroom preset without an
inventory screen. It produced 54 completed rooms in 60 attempts. One room
added a pair to each bedroom comparison, bringing the totals to 112 for
LayoutGPT and 108 for controlled Infinigen. Both living-room groups already
had 120. Preserve these counts as the checkpoint before targeted sampling.

A pre-score check applied the LayoutGPT limits (40% role agreement and a
0.25 density gap) to the existing controlled Infinigen pairs. Of those pairs,
59 of 108 bedrooms and 30 of 120 living rooms qualified. Allowing new
one-to-one assignments across the entire eligible pool at that checkpoint
raised the maxima under those same limits to 80 bedrooms and 32 living
rooms. This quantifies the trade-off between sample size and comparability
before targeted sampling. Recompute achieved balance on the final pairs
when reporting the publication results.

Changing only the density limit gives a different result. At controlled
Infinigen's original one-third role requirement, tightening the density gap
from 1.0 to 0.25 retains 82 of the 108 paired bedrooms. Reassigning the rooms
at 0.25 still permits 108 one-to-one bedroom pairs. For living rooms, 116 of
120 existing pairs pass and reassignment permits 119. At LayoutGPT's 40%
role requirement, the 0.25 gap permits 112 bedroom pairs, compared with 118
if density is ignored. Thus the broad Infinigen gap changes which bedrooms
pair, even where it gives no increase in the number that can be paired.

On December 7 the publication protocol adopted the same rules for both
comparisons. Role overlap must be at least one-third, the absolute summed
footprint density difference at most 0.25, and room type, furniture count and
bed or sofa count must match exactly. Full reassignment of the preceding
10,000-room cohort yields 117 LayoutGPT and 108 Infinigen bedroom pairs, and
120 LayoutGPT and 119 Infinigen living-room pairs. Of 121 controlled Infinigen
living rooms, 119 have a compatible SOILIE partner and all 119 can pair
simultaneously. The totals describe pre-generation feasibility.

An independent geometry check recovered all 836 distinct scenes in these
464 provisional pairs and recomputed the eligibility rules. Ten selected
SOILIE scenes were streamed from the private R2 archive for this check.
The two remaining Infinigen living rooms have summed densities of 1.525 and
1.687. With the 0.25 limit, a new partner needs a density of at least 1.275
or 1.437 respectively. The highest observed density in the original 5,000
SOILIE living rooms was 0.625.

Screen stock bedroom and living-room preset seeds for compatible inventories.
Use earlier SOILIE geometry with the same role inventory to estimate which
inputs are more likely to meet the density limit. Record missing historical
evidence explicitly. Realized geometry establishes eligibility. For each wave
of 12, preselect eight bedroom and four living-room requests. Stop after a
verified full wave achieves all four quotas or after five waves. Preserve
completed rooms and all attempt records. Indicate any residual shortfall if the
ceiling is reached. Report numbers screened, attempted, completed, replaced and
paired. Inventory screening, geometry readback and upload are outside the
native generation timer. Keep review collection pending until the final
membership, timing strata, canonical scenes and rendered packets are verified.

The frozen continuation screened 251,838 candidate seeds for 60 distinct
requests. The bedroom presets request four, five or six furniture items. All
20 living-room presets request six. Selection used the original timing
cohort's furniture inventories and summed densities before generating any of
the 60 rooms. The closest previously observed density for a selected living
inventory was still about 1.00 away from its prospective comparator.
[Pair definitions and threshold history](../benchmark/README.md#how-rooms-are-paired-for-review)

On December 8, one prospectively selected controlled Infinigen living room
completed the last pair. The matcher retained all 479 earlier pairs. The
final sample contains 120 bedrooms and 120 living rooms per baseline.
The 10,000 SOILIE rooms stayed in their four 2,500-room timing groups.
The supplemental Infinigen generation has a separate timing record.

After verifying the native Infinigen floors, one bedroom pair received a
different SOILIE room from the final cohort. Across the two comparisons,
the 480 corrected pairs use 480 distinct baseline rooms and 386 distinct
SOILIE rooms. The same 75 SOILIE bedrooms and 19 SOILIE
living rooms occur in both baseline comparisons. Each individual
baseline-by-room-type group is one-to-one. Preserve the shared scene IDs
when analyzing results across baselines. Each pair has five review
dimensions with two opposite presentations per dimension, yielding
4,800 planned judgments.

All SOILIE rooms shown to reviewers belong to the final 10,000-room cohort.
Before judging, we reproduced the archived layouts of the 107 rooms containing
both a bed and a nightstand from their recorded seeds and ordered object lists,
then applied the nearest-bed heading rule. The timing analysis retains the
original generation measurements. The packet receipt
links the final geometry to its private validation record. Each room pair
keeps its assigned reviewers, presentation order and left/right positions.

Keep documented exposure to earlier reviews when interpreting this sample.
Of the 480 selected baseline rooms, 375 appeared in the recovered earlier
full review and 82 appeared in development. None of the selected SOILIE
rooms matched the recovered earlier SOILIE scene identifiers or digests.
The records cannot establish whether a room was inspected informally.
The private `source-exposure.json` under
`cohorts/359e863afc2f7b4b3bb56b76eb93c83cc7c63da3c5bc08635cf63836e84a055e/`
records both flags for each pair before judging.

The private R2 pointer `active-review.json` gives the object key and SHA-256
of the active preparation receipt. The receipt records the sealed manifest,
room and presentation audits, and monitor index. The pointer also identifies
the collector qualification and the predecessor. The workstation launchers read the
pinned receipt in `.codex/active-review-controls.json`. Use the receipt when
restoring the gallery or collection on another machine.

For a fresh metric-size preparation using pixel scenes, pass `--metric-scales`
to `full_review --prepare` with the `metricScaleEvidence` mapping from the
sealed protocol as a JSON file. Each entry binds an exact scene digest to its
source room, floor-metadata checksum and metres-per-pixel factor. The other
scenes carry metre coordinates directly.

#### Room storage during local generation

Private Cloudflare R2 is the durable home for native attempts, canonical
room geometry, diagrams and measurement results. The native worker needs
temporary files while it runs. After it exits, stream those files and any
in-memory derivatives to R2 and verify the archived bytes before deleting
the local payload, including failed-attempt output. If transfer fails, hold
the next dispatch until the outstanding payload is safely archived.

Keep IDs, requests, timings, remote keys and hashes in local control files.
Read completed rooms from R2 into memory for matching, progress updates,
and review preparation. Local ledgers and completion checkpoints should
contain only the information needed to locate and verify the remote scene.
The native preflight checks for 15 GiB of free space on its output volume.
This is a free-space check before dispatch. It does not reserve 15 GiB or
estimate the size of the generated rooms.

Only after the exact full ChatGPT protocol is genuinely frozen, authorized, diagram-audited, and packet-preflighted, seal it with:

```powershell
python -B -m serverless.cloud_benchmark.review_r2 --credentials $CredentialPath seal --root $FrozenReviewRoot --owner $ExistingOwnerId
```

#### Isolated Astra subagent route

Prepare the publication protocol with `--provider codex-subagent --model "GPT-6.2 Astra" --effort max`. Each assignment uses an opaque task name and a single fresh judge with `fork_turns="none"`. The judge's one permitted tool call loads the frozen text and PNG from a neutral packet. The collector verifies the actual tool output and rejects any additional tool use or delegation.

The collector keeps the original answer, input bytes, requested launcher text, and hashes of the parent and child runtime events. The child trace identifies the configured model, effort, context and turn. The parent trace records the spawn arguments but encrypts the launcher text. Its plaintext hash comes from the collector's launch input. The backend snapshot is unknown. Only the collector receives the assignment's source mapping.

After the judge finishes, extract the three capture files from its actual runtime record and the dispatching parent's record.

```powershell
python -B -m serverless.cloud_benchmark.review_agent_trace --parent-rollout $ParentRollout --child-rollout $ChildRollout --packet $OpaquePacketPath --packet-sha256 $NeutralPacketSha256 --output $ExtractedTraceDirectory
```

Validate and store the result using the original reservation.

```powershell
python -B -m serverless.cloud_benchmark.review_r2 --credentials $CredentialPath finalize-subagent --root $OneCaseCollectorRoot --owner $ExistingOwnerId --protocol-sha256 $FrozenProtocolSha256 --manifest-sha256 $SealedManifestSha256 --assignment $AssignmentId --capture-dir $ExtractedTraceDirectory --packet $OpaquePacketPath --packet-sha256 $NeutralPacketSha256
```

The finalizer archives the verbatim answer and both evidence files in private R2 before parsing. It verifies the original assignment, task, context, launcher, PNG and text hashes, and records a checkpoint after validation. On interruption, reconcile that reservation and its existing captures before continuing.

#### Work UI collection and shared storage commands

For each actual UI artifact, immediately retain it before proceeding: `python -B -m serverless.cloud_benchmark.review_r2 --credentials $CredentialPath capture --root $FrozenReviewRoot --owner $ExistingOwnerId --assignment $AssignmentId --path $CapturedFile`. It must be inside that assignment's `execution/` directory. Capture is marked unvalidated and never counts an answer. Once the genuine answer, screenshot/DOM evidence, prompt and attachment captures, and receipt exist, invoke `python -B -m serverless.cloud_benchmark.review_r2 --credentials $CredentialPath ingest --root $FrozenReviewRoot --owner $ExistingOwnerId --assignment $AssignmentId --answer $AnswerJson --receipt $ReceiptJson`. Existing frozen validators check the model/effort observation, input bytes, visible prompt and answer, isolation, and receipt before a private immutable checkpoint is committed. The local response is installed only after the checkpoint succeeds. Repeating the same valid capture or ingestion is safe; mismatched bytes fail closed.

To resume on another workstation, `python -B -m serverless.cloud_benchmark.review_r2 --credentials $CredentialPath restore --root $EmptyScratchRoot --owner $ExistingOwnerId --protocol-sha256 $FrozenProtocolSha256` restores and hash-checks the sealed inputs and checkpoints. The root must be an empty directory in project `.codex`; existing result-count and receipt validators still determine validity. The stored owner identity prevents accidental cross-owner writes but is not a distributed lease: the dashboard owner and no-pause status must still be checked, and only one operator may collect. No old answers are silently imported.

For one-at-a-time delivery, use the frozen package receipt's `protocolSha256` and exact `sealed.json` SHA-256:

```powershell
python -B -m serverless.cloud_benchmark.review_r2 --credentials $CredentialPath open --root $ScratchReviewRoot --owner $ExistingOwnerId --protocol-sha256 $FrozenProtocolSha256 --manifest-sha256 $SealedManifestSha256 --assignment $AssignmentId
```

Add `--dry-run` to check one delivery entirely in memory. A materialized `open` uses a dedicated one-case directory under `.codex`. It verifies shared metadata and the selected PNG against the sealed manifest and restores any existing captures or checkpoint. Its status indicates whether the assignment is fresh or requires reconciliation.

After ingestion, remove the one-case directory with the following command.

```powershell
python -B -m serverless.cloud_benchmark.review_r2 --credentials $CredentialPath discard --root $OneCaseScratchRoot --owner $ExistingOwnerId --protocol-sha256 $FrozenProtocolSha256 --manifest-sha256 $SealedManifestSha256 --assignment $AssignmentId
```

Disposal reads the checkpoint, shared inputs and PNG back from R2 before removing the local copies. It checks the answer, receipt and file inventory. Extra files, links, locks or damaged remote objects preserve the local copy.

## Returning publication work to AWS

Once AWS access returns, use the private publication bucket and the frozen protocol digest as the source for review recovery. Copy its complete `reviews/<protocol-sha256>/` tree to private storage, including the owner, sealed inputs, raw acquisitions and validated checkpoints. Use a fresh destination prefix, preserve relative keys, and compare lengths and SHA-256 values after copying. Identical copies can be skipped on resume. Investigate conflicting bytes before updating any existing release. Preserve the original handoff manifest and its recorded S3 source identities alongside the copy.

The website release takes its public figures and summaries from the validated analysis export. Keep raw reviewer responses and private scene mappings in the private archive. Before restoring production traffic, verify the website's data index, a public room, a private-path denial and an end-to-end render through the existing AWS deployment. The staging Worker serves public data independently during that recovery.

## Separate 120+120 LayoutGPT Luna/Work path

`luna_work_r2` transports a request from an already frozen original-prompt `requests.json`; it never sends an API call and does not copy the archived GPT-4 model label into the new Work request. The controlling owner must first complete and independently verify the existing authors' prompt, retrieval, candidate order, parser, object mapping, renderer, and one-to-one eligibility checks. The required eligibility JSON is a **transport gate**, not independent proof of those checks: it contains `schemaVersion: 1`, `study: "layoutgpt-luna-work-120x120"`, `passed: true`, `planSha256` of the exact requests file, `provider: "chatgpt-work"`, `model: "GPT-6 Luna"`, `effort: "lowest"`, `targets: {"bedroom": 120, "living_room": 120}`, `methodChecksPassed: true`, `eligibleTaskIds`, and `phase` of `pilot` or `full`. Full phase additionally requires `pilotPassed: true`; the actual pilot evidence and all method gates must be independently checked before setting it. No such completed Luna eligibility/pilot evidence was found in this handoff.

After those checks, stage one eligible original request with `python -B -m serverless.cloud_benchmark.luna_work_r2 --credentials $CredentialPath --owner $ExistingOwnerId stage --plan $FrozenRequestsJson --eligibility $VerifiedEligibilityJson --task $TaskId`. It verifies the original request hash and stores only its exact prompt messages, with the held-out target ending in a user message. Read it back with `python -B -m serverless.cloud_benchmark.luna_work_r2 --credentials $CredentialPath --owner $ExistingOwnerId open --plan-sha256 $PlanSha256 --task $TaskId --output $NewPacketJson`; output must be new and inside project `.codex`. Deliver the packet in a fresh, verified GPT-6 Luna ChatGPT Work session at the lowest effort. The stored source roles do not imply that the Work UI can reproduce API system/assistant roles or sampling parameters; record the actual delivery and resolve any method discrepancy during the pilot. Do not expose the archived target answer or give credentials to Work.

Immediately retain a genuine Work response directly from the clipboard to R2, with its separately captured nonempty visible-UI evidence file:

```powershell
python -B -m serverless.cloud_benchmark.luna_work_r2 --credentials $CredentialPath --owner $ExistingOwnerId capture --plan-sha256 $PlanSha256 --task $TaskId --raw-clipboard --ui-evidence $UiEvidenceFile
```

Copy the genuine response first. The program reads clipboard text in memory and stores its UTF-8 encoding without changing whitespace; a clipboard is text, so the stored bytes are that UTF-8 representation, not an asserted byte-for-byte copy of an underlying service response. Alternatively `--raw -` reads exact bytes from standard input without decoding, or `--raw $RawOutputFile` reads a file. Both response and UI evidence must be nonempty; the UI evidence is retained unvalidated and must actually document the visible Work session. The immutable manifest returns `captureSha256`; save it. Recover with the same global options and `recover --plan-sha256 $PlanSha256 --task $TaskId --capture-sha256 $CaptureSha256 --output $EmptyScratchDirectory`. Captures are explicitly `captured_unvalidated`; transporting an arbitrary UI file does not authenticate a model, prove a pilot, parse a layout, establish a match, or count a scene. Record actual model/effort, Work transport, prompt, raw failures and method checks and run the existing parser/renderer/matcher and pilot gates before eligibility or any final inference. No model or fallback is launched by these commands.


## Review attempts and collection

The corrected publication review has 4,800 assignments. Each identifies one
pair of rooms, one dimension and one presentation order. If an attempt ends
without a usable judgment, a fresh GPT-6.2 Astra Max reviewer receives the same
prompt and image. The first response that passes the frozen checks for packet
access, execution provenance and rubric completeness counts for that assignment.
Either room can win, a tie is valid, and the two presentation orders can disagree.

Each finished attempt retains its own reservation, evidence and outcome in
Cloudflare. A collector recovering from an interruption first checks whether
the original reviewer finished or its response was saved. A lost acknowledgment
alone cannot establish a failed attempt. The public results contain one file
per accepted assignment. Report the numbers of assignments and attempts
separately. The dated amendment records when retries began and how many
unusable attempts had already occurred.
[Collection amendment](https://soilie3d-web-staging.mike-cichonski.workers.dev/data/files/outputs/2026-10-25/reviews/97264c15393835e6cdedac5a9770c7f46b78ec7e8ef131351ffc41e6f19147e8/collection-policy.json)

### Inspect the queue

Inspect the next wave without reserving an assignment. The collector gives
eligible retries priority and uses frozen assignment order within each group.

```powershell
python -B -m serverless.cloud_benchmark.review_attempts --credentials $CredentialPath --protocol-sha256 $FrozenProtocolSha256 --owner $ExistingOwnerId plan --manifest-sha256 $SealedManifestSha256 --slots 3 --limit 3
```

The planner defaults to three slots. Use `--limit 0` for counts alone.
Pending attempts occupy slots until the collector reconciles them. A verified
checkpoint closes the assignment. Each retry receives its own atomic
reservation and private evidence. The public judgment keeps its original
assignment ID. For repeated inspections, construct
`AttemptQueuePlanner(vault, manifest_sha)` once and call
`.plan(slots=3, limit=3)`.

### Read-only terminal progress

From the repository root, the monitor reads the active preparation receipt and
the credential file identified by `SOILIE_R2_CREDENTIAL_FILE`.

```powershell
& .\scripts\Watch-Reviews.ps1
```

```bash
bash scripts/Watch-Reviews.sh
```

The dashboard verifies the assignment index at startup and checks Cloudflare
for newly saved judgments every 15 seconds. It shows progress overall, by
comparison and room type, and by review dimension. Each accepted judgment
counts once. Rolling rates divide the number saved in the past 1, 6 or 24
hours by the full length of that window. The all-time rate uses elapsed time
since the first dispatch of the active campaign, including downtime.
Two finish estimates show when the remaining judgments would be saved at the
all-time rate or at the rate over the last 60 minutes. Both use unrounded rates
from the last successful refresh and display local time. A zero or unavailable
rate shows `--` for that estimate.

The status line shows the local controller's phase and wave. A recorded error
shows **FAILED**. A recorded stop or the disappearance of the controller
process shows **STOPPED**. A live controller shows **POSSIBLY STALLED** after
35 minutes without local activity or, when a fresh Cloudflare check confirms it,
without a saved judgment. A newly launched controller gets time to complete
its first wave. A delayed or failed Cloudflare read has its own warning and
leaves the last successful counts and rates on screen with their update time.

Press **Q** or **Ctrl+C** to exit the dashboard. Use `-Once` in PowerShell or
`--once` in Bash for a plain snapshot.

### Browse the frozen reviewer packets

Open the private gallery from the prepared workstation.

```powershell
& .\scripts\Browse-ReviewPackets.ps1
```

```bash
bash scripts/Browse-ReviewPackets.sh
```

From another checkout with access to the private bucket, supply the preparation receipt and R2 credential file.

```powershell
python -B -m serverless.cloud_benchmark.review_gallery --receipt $PreparationReceipt --credentials $CredentialPath
```

Scroll through one card per pair, use the left and right arrows, or enter a pair number. The room and baseline filters narrow the list. **Fit whole pair** shows all six views at once. Click the packet for its original resolution.

**Swap A / B** opens the other frozen presentation. Each side shows **Plan View**, **Oblique View 1** and **Oblique View 2**. The two oblique views look at the room from opposite sides at the same elevation and scale. **Judge text** shows the exact instructions and case evidence for the selected dimension and side order. **Copy reference** gives you the stable pair ID, room type, comparison group and side order to use when reporting an issue. The gallery controls and filter labels are visible only to the person browsing.

The strip above the packet names the generator on each side in the current order. **Check directions** opens the original plan and an operator record for each numbered object. The source and sheet bearings use clockwise degrees from the top of the plan. The check compares arrow origins and directions in all three views. [Front conventions and evidence](../benchmark/FRONT_CONVENTIONS.md)

Open **Reviewer prompts** and select a reviewer and pair. The packet text starts
with general instructions, introduces all five dimensions, and gives the reviewer
their assignment. Instructions for reading the case evidence come next, followed
by the evidence as JSON and the required response format. Size reviewers receive
dimensions, volumes and ratios inside that JSON. The gallery also formats them
as tables for inspection. **Exact message for a room pair** shows the complete
prompt text. Expand **Room-pair image (PNG)** to see the image delivered after
the text in the reviewer's assigned A/B order. All ten reviewers and all 480
pairs are available. Returning to **Pair packets** restores the selected pair,
filters and A/B order.

The gallery verifies each displayed PNG against its sealed checksum and keeps a bounded image cache in memory. The server listens on the loopback interface and sends private packets on demand with browser caching disabled. **Close viewer** stops the server. Browsing leaves study progress untouched.
