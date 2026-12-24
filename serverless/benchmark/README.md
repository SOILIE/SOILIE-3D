# Room-generation comparison

The evaluator consumes untouched final scene geometry. Optional website room
sizing is excluded. The original publication model remains in `modules/` and
is staged, byte-checked, by the existing runtime compiler.

## Evidence boundaries

### Local-only authoritative cohort

`serverless.cloud_benchmark.authoritative prepare --platforms local` freezes a
distinct 5,000-request cohort: 2,500 bedrooms and 2,500 living rooms. In each room
type, requested non-window counts three through six receive 417 requests each;
seven and eight receive 416 each. Optional selected windows and derived window
companions remain in the complete scene inventory.

This freeze requires the current source audit, geometry/animation fixtures and
local execution qualification (`--local-qualification`), including ordinary
renderer/observer parity, the actual production worker and deterministic asset
ordering. Omit Lambda function/image, result bucket, rates and budget inputs.
Cloud parity, timing and cost remain explicitly deferred. Status and export
require all 5,000 local requests, without missing Lambda targets or substitute
attempts.

Freeze the full request schedule before generation. Use repeated
`run --platform local --eligible-request REQUEST_ID` arguments to restrict the
initial wave to the first scheduled request in each count/room stratum. After
those 12 original cohort requests pass actual private/public readback and the
remaining wave is approved, continue the original 4,988 pending requests.
Eligibility preserves the frozen order and never replaces IDs or seeds.

Public JSON/SVG geometry is stored under
`files/outputs/<date>/soilie/<full-plan-sha256>/<scene-id>/`; exact worker evidence
stays private and is evicted locally only after verified archival and a durable
recovery sidecar. The new plan hash separates same-date runs. Historical plans
without this namespace policy retain their original paths when read.

### Replacement seven/eight-object LayoutGPT extension

The replacement extension is a new, fixed 120-attempt design: 30 requests per
room type and requested count (seven/eight), under one separately authorized
US$40 ceiling. It retains the pinned authors' GPT-4 CSS prompt, retrieval and
parser. It does not reuse retired SOILIE rooms or replace failed requests with
better-looking seeds. The first 30 **scheduled local** authoritative SOILIE
requests in each cell supply the shared inventories; freeze those source IDs
with `layoutgpt_inventory_extension source-slots` before inspecting outcomes.
An unsupported inventory requires an explicit methods decision, not skipping
that source seed. Native category mappings and any permitted single-instance
substitution remain disclosed in the private task manifest.

Prepare with `--inventory-policy fresh-soilie-first-scheduled-local-v1` on the
`design` command, and pass the frozen `--source-slots` and exact
`--source-campaign` to `prepare`. The source gate reads the selected requests'
complete original worker artifacts locally or through verified private S3
receipts, checks their exact SHA-256, request/runtime and retained failed
attempts, and derives inventories from their actual original selections.
Production duplicate/window-assembly helpers separately verify final object
identities: added companion windows are normalized final objects, not extra
requested instances. Original selected, normalized final and furniture-only
inventories are recorded separately in a compact binding receipt. Its exact
hash/task bindings are checked again before paid dispatch. Preparation
does not authorize inference. Once the exact source inventories and publication
permissions have passed their gates, the single-owner controller is:

```powershell
python -m serverless.benchmark.layoutgpt_extension_store run `
  --root .codex/benchmark/replacement-baselines-20261023/layoutgpt `
  --credential-file <existing-private-credential-file> `
  --authorized-budget-usd 40 --workers 3
```

Use one consistent host: the pinned WSL campaign Python environment and the
task-local Linux Node executable supplied with `--node-path` during preparation.
The prepared plan pins that exact executable, Python, dependency versions and
normalization/storage implementation hashes; run and archival fail on drift.
Use working AWS profile `darkest`. Keep the credential in its existing file
(referenced through `/mnt/c/...` from WSL); never paste it into
commands or copy it into campaign evidence. The controller binds the approval
to one plan/root so creating another folder cannot reset its cap. On restart,
reserved or ambiguous calls retain their maximum possible charge and are never
automatically repeated. A dead controller lock is recovered only after a
non-mutating process-liveness check; a live/reused PID fails closed.

The authors' parser extracts CSS lines and leaves unmatched fences/comment text
as private diagnostics. No geometry is repaired. Each terminal attempt's exact
dispatched JSON and raw provider body are uploaded
privately under `private/new-benchmark-20261023/layoutgpt/`, then content-verified
before local payload eviction. A provider body that exceptionally echoes the
credential is redacted and explicitly marked rather than copied. Failed and
uncertain attempts remain private evidence. Only finite, typed geometry and
neutral SVG diagrams that satisfy the exact requested inventory enter
`files/outputs/2026-10-23/layoutgpt/`; these are labelled **comparisons pending**,
not final comparison scores, AI review, or mesh realization. Upload failure
stops new dispatch, drains in-flight calls and resumes storage without paid
reinference. The importer can read evicted responses directly from verified
private archives without restoring local scene files.

For an actually prepared/running extension, its read-only colorful monitor is:

```powershell
python -m serverless.benchmark.layoutgpt_extension_store watch `
  --root .codex/benchmark/replacement-baselines-20261023/layoutgpt --color always
```

The four bars retain failed/uncertain counts and show verified-archive receipts
separately from completed API responses. This command does not create or start
a campaign. No existing benchmark result becomes authoritative through this
tooling alone.

### Isolated seven/eight-object Infinigen extension

`baseline_extension_run.py` freezes a separate 120-attempt model-native design:
30 attempts per room type and count, with immutable disjoint seeds. Its v2
inventory does not relabel the frozen v1 three-to-six-object rooms or assert
identical categories across models. Keep every failed or interrupted attempt;
there is no retry-until-success replenishment.

New plans default to `.codex/benchmark/replacement-baselines-20261025/infinigen`.
Pass `--archive-date 2026-10-25` to `baseline_extension_run prepare` to freeze
`files/outputs/2026-10-25/infinigen/` and its corresponding private namespace.
Both destinations are derived from that one recorded date and remain part of
the plan checksum. The earlier October 23 plan and receipts are not rewritten
or treated as the new run; create a fresh plan with the same approved native
seed/inventory condition. This storage amendment does not change the original
Infinigen algorithm, native dependencies, or 120-attempt ceiling.

The original Blender 3.6.0 / embedded Python 3.10 / Infinigen package bytes stay
unchanged. Their legacy Pillow dependency remains
[unpatched](https://github.com/python-pillow/Pillow/security/advisories/GHSA-8g5g-8vmr-9782); network and
filesystem isolation mitigate exposure rather than fix the dependency. The
small `infinigen_isolation.Dockerfile` supplies OS libraries and supervision,
not a replacement native model environment. Freeze its actual immutable image
ID, runtime bytes and resource policy. Only native Blender enters the
credential-free, network-disabled container: source/runtime inputs are read-only
and only the individual scene scratch directory is writable. A patched modern
host handles geometry export, private archival and allowlisted public geometry.

Before freezing the plan, use `native_isolation prepare-cache` to compile a
shared checked-hash bytecode cache with the original embedded interpreter.
Pass its producer receipt to `baseline_extension_run prepare` using
`--bytecode-cache-receipt`. The plan binds the compiled bytes to their original
sources and interpreter; native imports use this cache read-only and ignore
pre-existing unpinned caches. Preparation is untimed shared setup, not a room
solve. Per-room measurements still include normal Docker startup/shutdown;
report this isolation condition separately from historical host timings and
do not assume its overhead is zero.

Do not overlap these native solves with SOILIE local timing jobs. The controller
uses the shared local-timing lock and requires an explicit scheduling
confirmation. For an actual prepared run, monitor its four cells with
`python -m serverless.benchmark.baseline_extension_run watch --color always`;
this read-only command does not start generation. Native scenes, logs and
operational receipts remain private; upload verification precedes local scene
eviction, and public room geometry remains labelled comparisons pending.

### Balanced room-type campaign

`balanced_campaign.py` freezes the first 5,000 completed bedrooms in source
filename order, independent of quality scores. Their source bytes and original
timing are retained; only downstream vertical support correction is replayed.
Validated repair checkpoints can be reused if only mesh-restoration code changed.
The model, mesh sampler, solid-overlap evaluator and asset checksums must match.

The 5,000 new living rooms use the ordinary tracked pipeline, with duplicates
allowed and 1,250 completed requests at each requested object count from 3 to 6.
Twenty 250-scene shards use interleaved, non-overlapping seed sequences. Six
local jobs (one Blender thread each, single-threaded BLAS) share an eight-CPU
WSL instance. Repair jobs and generation shards advance together; no images are
rendered. The watchdog remains 900 seconds and unsuccessful attempts are kept.

```bash
.codex/linux-env/bin/python -m serverless.benchmark.balanced_campaign \
  --source .codex/benchmark/soilie-bedroom-v4.0.2 \
  --repaired .codex/benchmark/soilie-support-corrected-v3 \
  --runtime . --blender .codex/tools/blender-3.6.23-linux-x64/blender \
  --output .codex/benchmark/soilie-balanced-v4.0.2 --workers 6
```

Refresh `.codex/runtime/model-provenance.json` from the committed source before
launch. Resume with the same command and unchanged execution code. The manifest
pins bedroom checksums and the request schedule; each shard checks its own
checkpoints rather than trusting a controller's last progress message. Create
`STOP` inside the campaign directory to stop scheduling after active shards
finish. Interruptions terminate only owned subprocesses; complete scene records
remain available for resume. A 15 GiB disk guard protects the remaining workspace.

Keep the measured serial-bedroom timing distinct from the new parallel living
workload; do not impute mixed-corpus time from the bedroom sample. Before
publication, audit all 5,000 corrected bedrooms and all 5,000 new living rooms,
then create bedroom- and living-room-specific matched review sets. Changed
images require fresh AI votes. The existing comparison remains unchanged until
that complete evidence bundle passes validation.

### Baseline evidence

- SOILIE: final placement after its existing Blender corrections. A fresh
  worker includes object selection, initialization and placement. Rendering is
  excluded. Failed attempts and watchdog terminations are reported as counts
  but do not enter successful-layout latency or throughput.
- LayoutGPT: all 476 official released GPT-4 layouts at commit
  `fc31954962553e5b65bf267a904a6930d50b1f5e`. Native pixel geometry is preserved.
  Inference timing, complete token usage and physical mesh support are absent.
- Infinigen Indoors: initial Indoors release
  `fb7991e06580639202a4687937082cb63e931eb0`. The original single-room `coarse`
  task without `fast_solve` is the full-quality reference. A separately labelled
  room-scale profile uses the release's documented `fast_solve.gin`, retains the
  full primary and medium furniture domain, and skips the decorative small-object
  population stage. A second, controlled profile adds a disclosed six-object
  room constraint through `infinigen_controlled_entry.py`. Infinigen still
  selects assets and performs placement, annealing, collision handling, and
  scene construction; the profile exists only for count-matched comparisons
  and is not presented as the untouched native workload. Objects are never
  removed after solving. Because reduced-iteration solving can serialize an
  unsatisfied constraint graph, the runner verifies the six semantic roles in
  `solve_state.json`; incomplete seeds advance the deterministic sequence and
  do not count toward the 40-room cohort. None of these profiles is only a
  bounding-box proposal or an image-rendering benchmark.
- GRAINS reports 94 seconds of GPU time for 10,000 bedroom hierarchies and
  933 seconds of CPU time to convert them to placed 3D scenes. This gives
  0.1027 seconds per bedroom averaged over that batch. Its endpoint is object
  placement. The paper reports no PNG or animation time in that figure.
  Compare it descriptively with SOILIE's bedroom generation times, reporting
  local and Lambda separately. SOILIE's per-attempt elapsed time includes
  process startup, selection, input construction and placement, with timed
  observation overhead subtracted. The two studies used different hardware,
  room workloads and batching. The final SOILIE cohort has 2,500 bedrooms per
  platform, with mean generation times of 33.53 seconds locally and 20.49
  seconds on Lambda. Report any later visual export separately. The SOILIE
  benchmark uses the published GRAINS timing because the pretrained weights
  for a new run were unavailable. Its geometry analyses use native scene data.
  [Li et al., §6.1](https://www.cse.iitb.ac.in/~sidch/docs/tog2019_grains.pdf#page=9)

## Shared geometry policy

`solid_overlap.py` observes evaluated Blender triangle meshes without moving the
scene. Disjoint world-space bounds prove that two meshes cannot intersect. If
the bounds intersect, closed manifold operands use Blender's exact Boolean
intersection volume. Non-manifold assets use exact triangle-surface tests to
prove separation. Crossing open surfaces remain incomplete because they do not
enclose a mathematically defined volume. Penetration at or below the same
one-part-per-million tolerance used by the final validity check is classified
as numerical contact. Publication requires a complete result for every SOILIE
scene rather than silently reducing its sample size. Run the Blender fixtures
with:

```bash
blender --background --factory-startup --python-exit-code 2 \
  --python serverless/tests/blender_solid_overlap_fixtures.py
```

`geometry.py` also keeps a separate cross-source envelope diagnostic using
eight world-space oriented-box corners per object instance. That diagnostic is
available for LayoutGPT's box-only release, but it is never described as a
solid-mesh collision measurement.

Boundary intrusion is the outside portion of each floor-supported object's
projected footprint, averaged per scene. Wall-mounted and ceiling-mounted
instances use other support surfaces and therefore do not enter this floor
measure. The original room geometry is used, not a newly fitted room.
Architecture is explicitly classified in `ARCHITECTURE`; parts of one semantic
assembly do not collide with each other. Importers must preserve instance IDs
and group parts into one semantic object before matching counts.

The review sheets use recorded source headings. SOILIE uses the corrected
asset's local +X axis in its final pose. LayoutGPT uses its released yaw and
the 3D-FRONT local +Z axis. In all three views, the green arrow points from the
center of each marked object toward its modeled front. On a bed it points
toward the foot. Preparation checks the source convention and direction before
drawing an arrow.
[Source conventions](FRONT_CONVENTIONS.md)

Each reviewer first reads the same five questions about orientation, size,
object relationships, access and circulation, and overall room function.
They then receive one assignment. Orientation asks which way a marked object
faces. Access asks whether a person has room to reach and use it. A chair can
face its desk with too little space to pull back, or face away with ample
clearance. Size asks about each object's physical size and the proportions of
object pairs.
Relationships asks how the positions of two objects support a specific use.
For example, a surface can be useful to someone lying near the pillow or
sitting at the foot of a bed. Its position at either end alone earns no penalty.
Room function asks which activities the arrangement supports as a whole.
[Exact reviewer prompts](../study/functional_rubric_v9.py)

For Size, reviewers record one observation per object about its plausible
physical size and one per unordered object pair about their relative volumes.
They see each box's horizontal spans and height in metres, its volume in cubic
metres, and each pair's first-to-second volume ratio. Scaling the whole room
changes the physical dimensions while preserving the ratios. Reviewers give a
single verdict based on the severity and extent of the observed size problems.
The box includes empty space, such as the space beneath a tabletop. For pixel-based LayoutGPT rooms,
the conversion uses the shorter side of the original source floor in metres
divided by 256. The volume conversion uses the cube of that length scale.
[LayoutGPT scale recovery](layoutgpt_scale.py)

Connected space erodes the room by 0.3 m and expands obstructions by 0.3 m for
a 0.6 m-wide, 1.8 m-tall circular footprint. It reports the largest connected
component as a percentage of room area, not a building-code or accessibility
certification. Explicitly wall-mounted and ceiling-mounted instances are also
excluded from floor-level clearance. Support gaps require real lower-mesh ray samples; unknown
physical units or absent mesh samples produce unavailable values, never zero.

The shared `mesh_support.py` sampler combines actual lowest mesh vertices with
lower-surface rays and checks real supporting meshes, including the actual
floor. An earlier nine-ray grid could miss thin legs and is excluded from
published support scores. Sampling version 2 is validated using a narrow-legged
grounded table, a lifted table, an item supported on the tabletop, below-floor
geometry, and an object beyond the real floor. Run those Blender fixtures with:

```bash
blender --background --factory-startup --threads 1 --python-exit-code 2 \
  --python serverless/tests/blender_support_fixtures.py
```

Old support replays remain useful placement-parity evidence but cannot supply
current support scores. Repeat the same predetermined 40 attempts in a new
`soilie-support-mesh-v2` directory using the original `--support` command and
attach that directory only after parity passes. Never overwrite old checkpoints
or mix these observation replays into generation throughput. Positive sampled
gaps can still miss a contact; contact alone does not establish physical stability.

Support observations identify the nearest sampled mesh below the object as
`floor`, `object`, or `architecture`, with the supporting instance ID. A book
on a table is measured against that table, not against the floor. The floor and
object categories each average only their measured objects within a room;
absent categories remain unavailable rather than zero. Published distributions
then give each measured room equal weight. The downward-gap analysis omits
objects intended to hang from a ceiling or wall from both the numerator and
the denominator. For example, the empty space beneath a pendant light is
intentional. A wall shelf is excluded as a target, while a book resting on
that shelf can still be measured against it. A room with no eligible gap
observations contributes no gap value.

Box and mesh measurements use the same [target policy](support_policy.py).
It recognizes explicit mounted categories and recorded wall or ceiling
attachment, including native Infinigen relations. A generic lamp, TV or shelf
remains eligible when its only evidence is a label or a position near a wall.
LayoutGPT contributes box measurements where its physical scale is known.

`settle_saved.py` restores saved placements without repeating selection or the
relational solver. It checks asset checksums, reconstructs the import/front
rotation order and both mass-centroid passes (including their normalization
scales), and rejects mismatching recorded bounds. `--observe-only`
adds support identities with no placement changes and checks sampled distances
against the source. `--audit-original` performs the same measurement check before
correction. The Blender restoration fixture additionally compares actual vertices,
including the last selected import whose import-axis rotation is baked first
and thin window coverings with nonuniform final dimensions.

For correction, the finite floor and actual supporting meshes stop vertical
motion; higher objects settle after their supports. Contact uses projected
triangle intersections, including edge crossings missed by vertex rays. The
ten-micrometre numerical contact tolerance is retained in recorded distances.
Changed scenes must pass fresh mesh-intersection measurements. Original attempts
stay untouched; derived records retain source/code checksums and separate
correction time. Do not transfer old AI votes to changed geometry or present
original generation time alone as timing the corrected pipeline.

Every pair involving a moved object is tested against restored mesh geometry.
Pairs with two untouched objects may retain the original disjoint-bounds proof;
otherwise float32 reconstruction can turn exact contact into a false microscopic
intersection. This reuse is counted as `preservedBoundsDisjointPairs`, requires
restored bounds within 0.00001 m of the originals, and never certifies overlapping
original bounds as separated. The solid-overlap implementation is checksummed
alongside the replay and settlement code.

```bash
blender --background --factory-startup --threads 1 --python-exit-code 2 \
  --python serverless/benchmark/settle_saved.py -- \
  --input .codex/benchmark/soilie-bedroom-v4.0.2 \
  --output .codex/benchmark/soilie-support-corrected
```

Reusing the output directory resumes only when source and correction checksums
match. `--start` and `--limit` allow bounded validation before the full replay.

Audit a running cohort without Blender, and require a complete one before any
publication. The report checks provenance, inventory, original timing, unchanged
room bounds, Z-only movement, contact distances and complete mesh checks. It
also lists the changed scene IDs that need new visual stimuli and AI judgements.
Remove `--require-complete` for a progress report; invalid records still fail.

```bash
python -m serverless.benchmark.audit_support_corrections \
  --source .codex/benchmark/soilie-bedroom-v4.0.2 \
  --derived .codex/benchmark/soilie-support-corrected \
  --output .codex/benchmark/support-correction-audit.json --require-complete
```

Matching uses room type, exact furniture count and 0.25-wide bins of summed
furniture footprint area divided by room area. Each shared stratum has equal
weight in comparisons. Native-output distributions retain unmatched scenes.
No scene is discarded because its quality score is poor. These observational
subsets are not identical-input experiments or an overall model ranking.

## Local execution (Linux / WSL)

Keep runtime assets, virtual environments and all working output in `.codex/`.
Blender 3.6.23 was used for the parity checks. Before a long batch, compare
`--full` and layout-only captures for the same fixed seeds. The original
functions run in both modes; layout-only exits after the final placement.

```bash
python -m serverless.compiler.build_runtime --repository . --output .codex/runtime
python -m serverless.benchmark.run_batch \
  --runtime . \
  --blender .codex/tools/blender-3.6.23-linux-x64/blender \
  --output .codex/benchmark/soilie-bedroom --target 10000 --seed 20260913
python -m serverless.benchmark.import_layoutgpt --output .codex/benchmark/layoutgpt
```

The batch cycles requested counts 3–6 with duplicates enabled. Repeating an
identical command resumes its completed checkpoints. A 900-second watchdog
records a timeout; it never substitutes a solver. `--max-attempts` permits a
bounded checkpoint session without changing the eventual completion target.
An OS lock prevents two writers from overwriting a run. Pauses between sessions
are not included in active-attempt seconds. Keep runs with different settings
in separate directories. Full-render parity runs are rejected by the
placement-timing publisher.

`--runtime .` deliberately executes the model source, data, and assets from the
checked-out commit. `.codex/runtime` contains generated API indexes and the
checksum provenance record only; it is not a second copy of the model.

`timing.py` records new invocation sessions separately from per-attempt timers.
It records the CPU model and visible RAM/CPU allocation without hostnames or
account identifiers. Calendar span includes pauses, while model time sums all
attempts after subtracting read-only observation time. Older checkpoints without
a session ledger do not acquire invented batch wall-time measurements.

For support diagnostics, rerun a predetermined seed range with `--support` into
a separate directory. Pass that directory as `--support-replays` to the
publisher. Every request, selection, and placement stage must match exactly
before support samples can be attached. The replay neither adds scenes nor
changes generation timings. Failed seed replays remain in the parity accounting.

The main SOILIE campaign uses `--solid-mesh-overlap`. Its read-only observation
time is recorded separately and subtracted from model generation timing.
Support remains a predetermined parity-checked replay because sampling every
object in 10,000 scenes would add observation work without changing placement.

Every failed supported selection retains its error trace and attempt record
during diagnosis.
A maintenance fix may continue a checkpoint only when fixed-seed parity proves
that previously successful scenes are unchanged and the affected failure is an
unintended edge case rather than an alternate placement method. The next session
records the new source provenance, and final accounting reports only failures
that remain active under the published maintenance version. Preserve concurrent
workload and machine-state records when interpreting desktop throughput.

For Infinigen use the documented standalone-Blender installation when the old
`bpy` wheel is unavailable. `run_infinigen.py` accepts its repository, Blender,
Python site-packages, output directory, and a frozen profile. `default` preserves
the original solver. `tutorial-fast` uses the release's documented reduced-
iteration configuration. `matched-furniture-fast` additionally disables the
small decorative-object stage while retaining the full room-scale furniture
domain. Profile identity
and exact Gin overrides are checkpoint provenance and cannot change on resume.
A missing dependency, timeout, or unfinished population stage is a failure, not
a zero-quality scene. `--per-room` specifies completed scenes for each requested
room type; unsuccessful seeds remain in the internal run evidence while the
deterministic seed sequence advances until that completed sample is reached.
Geometry export must be validated against the final scene
before results are published. Independent scene exports may run concurrently
with `import_infinigen.py --workers` only after generation timing has stopped;
each scene keeps its own geometry receipt and log.
If another benchmark process shared CPU during a completed scene, identify that
scene in an internal `--timing-exclusions` ledger. Its geometry remains in the
40-scene sample, but its contaminated stopwatch cannot enter latency summaries.
The room boundary is the union of the horizontal projections of all tagged
visible support triangles in Blender's emitted floor mesh. This includes
sloped floor faces and thresholds and preserves holes and disconnected regions.
The dominant horizontal layer supplies the reference elevation for vertical
measurements. Restricting the footprint to that layer can make furniture on
a sloped face appear to sit outside the room.

`run_campaign.py` sequences the long local work after any existing Infinigen run
releases its OS lock: first-40 support replays and their parity check, the first
Infinigen case and its export, a 200-completion
living-room cohort, the 10,000-completion bedroom batch, and the rest of the
20-bedroom/20-living-room Infinigen workload. It requires explicit runtime,
Blender and pinned Infinigen paths, runs one heavy command at a time, and keeps
stage journals under `.codex/benchmark/campaign/`. Rerunning the same command
resumes unfinished stages; it does not publish, bump versions or deploy. A
finished command is not a substitute for validating its exported geometry.

`supervise.py` sets a Linux parent-death signal before exec, at every controller
and native-worker boundary. An abrupt controller exit therefore cannot release
its lock while a Blender child continues writing. A real parent-kill test covers
this boundary. Interrupted output is quarantined and never imported; lost timing
stays unavailable instead of silently improving campaign throughput.

## Cost accounting

`cost.py` snapshots AWS's public **Canada Central x86 on-demand** rate card and
records the source checksum, offer version and rate identifiers. The separate
GPT-4 tariff snapshot links to official model documentation. All amounts are
USD. The per-room comparison excludes credits, while the monthly hosting
scenarios explicitly show standard allowances available and exhausted.

`lambda_charge` prices a complete billed-invocation ledger, including failed
and skipped invocations, and divides by newly completed scenes. No completions
means cost per completed scene is unavailable, not free. Desktop elapsed time
is never silently converted into Lambda billed time. Parsed LayoutGPT objects
are not complete prompts or billing receipts.

The direct per-room comparison reconstructs the evaluated LayoutGPT GPT-4 call
from its official 3D-bedroom configuration: eight retrieved examples, the
released prompt template, the released room descriptions and the released
parsed layouts. It reports prompt-length percentiles against the checked GPT-4
tariff. The released outputs do not include billing receipts, the exact
retrieved examples, retries or provider-side token counts, so this remains a
reproducible estimate rather than an observed invoice.

SOILIE's side transfers the successful local placement-time distribution to a
generic 4 GB x86 Lambda scenario with 10 GB ephemeral storage and the checked
Canada Central tariff. It is not a measured cloud bill. Both sides stop at a
completed furniture-layout proposal; rendering, animation, storage, API
Gateway, data preparation and training are excluded. The comparison is hidden
when either cost profile fails validation rather than substituting a raw model
price or an unrelated request floor.

The monthly hosting panel includes Lambda, Cloud Run Jobs, AWS Fargate and
Cloudflare Containers. `hosting.py` pins anonymous public tariffs with sources
and a verification date. It applies each platform's per-job billing minimum,
allocated versus consumed CPU rules, included temporary storage and required
monthly plan fee. Cloudflare Workers alone are not treated as a native Blender
runtime. Cloud Run's writable files use RAM, so its illustrative configuration
includes more memory; candidate capacities are not identical hardware.

The same assumed 30-second lifetime is a **pricing scenario**, not measured
cross-platform performance or confirmation that the runtime fits every host.
Cloudflare's $5 plan is included even at zero usage. Startup, sleep delays,
minimum task charges and failed attempts must be accounted for before using
measured durations. Batching can amortize those costs but changes the workload.
Rented VM and local costs remain unpriced without an explicit utilization,
electricity/hardware budget or selected VM tariff. No provider is declared
universally cheapest. No additional paid deployments were made for this work.

The expandable Lambda calculation considers its 400,000 GB-second and
one-million-request account-wide allowances. It shows the same 600-invocation,
30-second workload with those allowances fully available and already exhausted.
These are generic workload assumptions, not the website owner's deployment
settings. Public artifacts must never include account identifiers, billed usage,
remaining allowance or other private AWS-account information. The publication
path validates the public rate-card schema and does not query AWS credentials
or usage APIs. Additional ephemeral storage is still priced, and all other AWS
services remain outside this worker-only estimate.
This practical low-volume subsidy is distinct from pre-credit computational
cost. Promotional API credits can also reduce cash cost when available; none
are assumed here. The existence of an LLM alone does not prove a nonzero bill.

## Publication and AI pilot

`publish_comparison.py` generates `comparison.json` and `measured-scenes.json`
from checkpoint artifacts, the LayoutGPT import, the checked rate card and
`selection-audit.json`. The latter replays the registered duplicate-disabled
sampler calls and explains all 14 shorter selections; it is not a quality score.
The compact `selection-fixture.json` preserves those inputs and selections.
Replay it
with `PYTHONHASHSEED=0 python -m serverless.benchmark.audit_selection`, supplying
`--runtime`, `--source` and `--output`; the output records the fixture checksum.

The publication also derives four direct pass rates from the same final scene
measurements: no oriented furniture-envelope intersection, full footprint
containment, both conditions together, and no occupied-mesh intersection where
evaluated meshes are available. Cross-model rates are calculated only
inside shared room-type, object-count and density strata, with each shared
stratum receiving equal weight. A missing mesh result is unavailable rather
than a pass; SOILIE publication rejects any such missing result. Pass/fail
classification allows at most 0.0001% (one part per million) numerical contact.
Raw overlap and boundary distributions retain the unrounded values, so this
tolerance does not hide the measured amount.

SOILIE's final placement is additionally compared with its measured relational
proposal. The report gives horizontal object displacement in centimetres,
absolute pair-distance change in centimetres, and pair-direction change in
degrees. These values answer how much collision handling altered the proposed
relations; they are not presented as cross-model scores because released
baseline layouts do not contain an equivalent intermediate proposal. The
number of distinct duplicate-aware object combinations and the most frequent
combination's share describe sampler breadth without claiming spatial quality.
The same diagnostic counts proposals with intersecting oriented furniture
envelopes and reports the fraction for which the model's ordinary separation stage
removes every such intersection. This correction rate is paired with the
relation-change distances rather than presented as evidence of plausibility by
itself.

Category co-occurrence fidelity compares conditional presence probabilities in
completed selections with the published bedroom combination catalog, separately
for requested counts 3 through 6. Duplicate instances count once because the
question is whether a category is present. Pairs below 5% in both source and
generated data are omitted so shared absences cannot inflate agreement. The
mean absolute percentage-point difference measures sampler fidelity to this
catalog only; it is analogous to the GRAINS paper's category statistic but is
not a cross-dataset model ranking or a placement-quality score.

Each run's `generationBreakdown` reports completed-attempt time and separately
counts failures by error code. Failed durations do not enter the reported
successful-layout latency or throughput because an operational watchdog cutoff
is not the generation time of an indefinitely stuck attempt. Queue gaps,
pauses, geometry observation, other cohorts, validation, uploads and image
rendering are also excluded.

### How rooms are paired for review

Each pair contains one SOILIE room and one room from the comparison generator.
Rooms must have the same room type, the same number of furniture items, and the
same number of beds in a bedroom or sofas in a living room. Architecture,
including windows, is excluded from the furniture count. Two further rules
limit differences that could influence a review of placement.

- **Furniture roles.** A bed, desk and chair present different placement
  problems from a bed and two nightstands. The matcher maps documented aliases
  such as “double bed” and “single bed” to a common role. For each role, it
  counts the smaller of the two instance counts, sums across roles, and divides
  by the furniture count in one room. Two nightstands opposite one contribute
  one shared instance. In the publication cohort, both comparisons require at
  least one-third agreement, including the anchor. In a six-item room this
  requires two shared furniture instances.
- **Furniture density.** Divide the summed horizontal areas of the furniture
  bounding boxes by the room's floor area. A table with an object stacked on it
  contributes both footprints. This measure can exceed 1. Both comparisons
  allow an absolute density difference up to 0.25. For example, 6 m² of
  furniture footprints gives 0.50 in a 12 m² room and 0.20 in a 30 m² room.
  Those rooms differ by 0.30 and fall outside the limit.

These are study design choices. The earlier LayoutGPT protocol required 40%
role agreement and a 0.25 density gap. The controlled Infinigen protocol used
one-third and 1.0. One-third comes from the original six-object design's
minimum of two shared roles. The 0.25 scale comes from an earlier workload
stratification. Neither cutoff has been calibrated against perceived crowding.
The common rules give both comparison generators the same eligibility criteria.

[Original workload strata](https://github.com/SOILIE/SOILIE-3D/commit/6d1019e7d7d737b43c763b97634a5be84cc74853)
· [LayoutGPT design](https://github.com/SOILIE/SOILIE-3D/commit/9a1eeb7301ce6e9c2a5f4404e1bd93d081503b84)
· [Controlled Infinigen design](https://github.com/SOILIE/SOILIE-3D/commit/6249813d971fee4462ab5ab8ab9f14372587e63e)
· [Four-condition implementation](../cloud_benchmark/reviews.py)

For each comparator and room type, select as many one-to-one pairs as possible,
up to 120. A SOILIE room may appear once in each comparator's sample. Among
assignments of that size, preserve as many previously chosen pairs as possible,
then minimize total role disagreement plus absolute density difference.
Resolve numerical ties using sorted scene identifiers in the frozen assignment
implementation. Select pairs before scoring. Reviewers see one plan and two
oblique views of each room. The oblique cameras have the same elevation and
image scale and face the room from azimuths 180 degrees apart. Each object
keeps its number across the three views and both left/right presentations.

Report the achieved role agreement and density gaps separately for each
comparator and room type. As a secondary analysis, calculate the fraction of
floor area covered by the union of projected furniture boxes clipped to the
floor boundary. Stacked footprints contribute once, and floor holes are excluded.
For each pair record its mean coverage and the signed difference (SOILIE minus
comparator). The first describes how furnished the pair is overall. The second
describes which room covers more floor. Associations with judgments apply to
the matched pairs and do not establish a causal effect of density.

After all four sets are frozen, measure coverage from canonical, digest-verified
geometry. The checkpoint contains the selected pairs. The scene bundle contains
the corresponding canonical geometries.

```powershell
python -m serverless.benchmark.matched_coverage --checkpoint CHECKPOINT --scenes SCENE_BUNDLE --output COVERAGE_JSON
```

Keep the analyst file outside reviewer packets. Report full-cohort density
distributions separately from results on the matched pairs.
[Matching code](stimuli.py) · [Cohort selection](../cloud_benchmark/R2_CONTINUITY.md#cohort-selection-for-the-publication)

Controlled Infinigen front arrows use its canonical `Subpart.Front`
convention: positive local X transformed by the final asset-root pose. This is
the facing axis used when the solver tags canonical front surfaces, not a
direction inferred from the finished box shape.

The same frozen pairs can be evaluated in three explicitly separate evidence
conditions: views only, symmetric measurements only, and views plus
measurements. Numeric evidence includes only measurements available for both
rooms in each pair. In the current LayoutGPT comparison this permits envelope
and boundary intrusion; physical-unit clearance, floor penetration and support
are omitted when equivalent baseline evidence is absent. Missing values are
never treated as zero. Keeping the conditions separate reveals whether
measurements change a visual preference; combining their votes into one
undifferentiated score is not permitted.

Ten fresh-context reviewers use the common rubric and registered prompt
profiles in `serverless/study/service.py`. Signed invitations control identity,
model provenance and prompt profile. The server balances side assignment,
preserves sessions across reloads and rejects conflicting resubmissions.
Two reversed-side repeated cases test consistency and are excluded from main
vote totals. Human enrollment remains closed.

`serverless.study.local_server` serves the real service on loopback with SQLite;
Lambda uses the same service with DynamoDB. Keep browser smoke-test databases
and actual pilot databases separate. `export_pilot.py --require-complete`
requires all ten reviewers and exports AI-labelled records without private
invitations or bearer credentials. Do not publish smoke-test votes as independent
reviewers. A provider model ID that is not exposed must be reported as
unavailable, not guessed from the product name. Preference intervals resample
whole room pairs. The exact sign test first collapses repeated ratings to one
majority outcome per distinct pair, so ten ratings do not become ten room
samples.

The website scripts `pilot-browser.mjs` and `check-comparison-browser.mjs` use
Playwright, store artifacts in `.codex/`, and close their browser processes.
Stop the loopback server when finished. Browser automation fills only choices
supplied by a reviewer; it does not manufacture pilot judgments.

### Room shape and architectural doors in the publication review

The 480 selected pairs compare furniture arrangements within the floor outlines
shown on the sheets. SOILIE builds a rectangular enclosure around its furniture
and can expand it to contain the final placement. LayoutGPT's displayed rectangle
uses the maximum length and width supplied in its prompt. Infinigen's outline
follows its projected native floor mesh, including threshold geometry, holes
and separate floor regions where present. These are different constraints on
the placement task. Reviewers see anonymous A/B labels, but a distinctive
outline can still suggest the source.
[SOILIE enclosure](../../modules/render.py) · [LayoutGPT import](import_layoutgpt.py) · [Infinigen floor extraction](infinigen_metadata.py)

We verified all 240 selected Infinigen outlines against floor meshes identified
by the SHA-256 hashes of both the Blender scene and its solver state. An earlier
extraction omitted slightly sloped floor triangles. After correcting the floor
areas, we reapplied the original matching criteria. Of the 480 pairs, 479 kept
their original rooms. One Infinigen bedroom received a different SOILIE bedroom
from the same frozen set of 10,000. Judgments collected with the earlier
packets are archived separately and excluded from the corrected review.

Across the 866 distinct rooms in the corrected pairs, we measured rectangularity
as floor area divided by the area of the smallest enclosing rectangle at any
rotation. Floor area
excludes holes. An exact rectangle has one region, no holes and a ratio within
`1e-8` of 1. All 386 SOILIE and all 240 LayoutGPT rooms met that definition.
None of the 120 Infinigen bedrooms or 120 Infinigen living rooms met it, even
allowing up to 1% missing area with the same topology.
Median Infinigen rectangularity was 0.765 for bedrooms and 0.614 for living
rooms. The 1% check describes geometric similarity. It has no established
perceptual interpretation.

Keep all 120 pairs per comparator and room type in the primary analysis.
An outline matters to a rating only through observable consequences for its
assigned dimension, such as a recess that leaves too little space to use a chair.
Rectangularity itself earns neither a bonus nor a penalty. Report
Infinigen outcomes by room type alongside its continuous rectangularity values,
keeping both presentations of each pair together for each dimension and
retaining ties. Any trend describes the selected rooms. The selected Infinigen
rooms supply no rectangular subgroup for a shape-controlled comparison.
Isolating placement performance under identical architectural constraints would
require a shared-floor-plan study.

The sheets supply no room entrance location or swing direction. Access refers
to local furniture use, such as clearance in front of a sofa or space to pull
out a chair. Doorway clearance, entrance-to-furniture routes and emergency
egress are outside the study. An indentation in a floor outline supplies no
verified entrance. A cabinet door or drawer with an identified access face
is a furniture feature and remains relevant.
[Sheet geometry](stimuli.py) · [Access rubric](../study/functional_rubric_v5.py)

## Broad scene exploration and rolling evidence

`diversity.py` freezes a separate, finite 260-attempt workload before observing
quality: all four original presets and random mode, counts 3–6, both duplicate
policies, and 128 coverage-selected explicit inputs. Explicit inputs preserve
the order of existing catalog prefixes or recorded triplets with registered
assets and size entries. This reaches classes omitted by the refined preset
catalog without rebuilding it. Labels and label-pair coverage guide selection;
overlap scores and reviewer preferences never do.

The publication runtime's bathroom preset is empty. Four original-path probes
document that limitation; no replacement combinations are injected into its
sampler. An explicit bathroom-object input is not called a working bathroom
preset. `diversity.py --run ... --plan ... --output ...` exports actual completed
class coverage and all-attempt accounting separately. `publish_comparison.py`
rejects diversity runs, preventing exploratory input choices from changing the
controlled bedroom timing or geometric comparison cohort.

`run_campaign.py` sequences diversity before the long bedroom batch, and includes
the updated 40-seed mesh-support replay/parity checks. On Linux, the optional
`--handoff-after-stage PID` verifies an owned older controller, pauses only that
controller, lets its active child finish, and resumes checkpoints under the new
plan. It never pauses or terminates an active model worker to change the queue.

Additional pilot waves use `stimuli.py --exclude-protocol ... --limit ...` to
exclude previously reviewed scenes on both sides within each baseline. Do not
relax matching or reuse scenes merely to reach a requested sample count.
`serverless.study.combine_pilots` requires complete ten-reviewer waves, rejects
reused scenes, excludes reversed controls, and bootstraps whole pairs rather
than pretending that correlated votes are independent room samples.

`archive.py` publishes completed geometry and neutral plan/oblique diagrams
under `files/outputs/benchmark-YYYY-MM-DD/`. These are not full rendered rooms
or recency animations. It stores original AI-labelled exports, exact stimulus
paths, content checksums, combined pilot data and a generated discussion note.
`--extra-measurements` accepts separately labelled diversity evidence without
adding it to the benchmark comparison. Public geometry is allow-checked for
private execution metadata; invitations, session credentials and logs never
enter the archive.

Content-addressed artifacts are immutable, the manifest advances last, and
the existing gzip data index is merged with an ETag condition. No bucket policy,
listing access, deletion or lifecycle rule is changed. The dated archive lies
outside the temporary `generated/` prefix and therefore persists.

## Validation

```bash
python -m unittest discover -s serverless/tests -v
```

Fixtures cover touching, rotated, contained, stacked and intersecting boxes,
boundary fractions, physical-unit availability, clearance, checkpoint resume,
watchdogs, cost units, failed-attempt accounting, immutable submissions,
balanced blinded assignments, reloads and exclusion of human/test versions
from AI exports. Do not mark the release complete until the actual batches,
ten-reviewer pilot, browser checks and live deployment checks have finished.


## Comparison coverage and cost evidence

### LayoutGPT output stages

The evaluated LayoutGPT data are 423 official GPT-4 bedroom layouts and 121
recorded GPT-4 living-room proposals. Both describe categories, translations,
dimensions and rotations. `run_layoutgpt_controlled.mjs` makes an API call;
`import_layoutgpt_controlled.py` parses the returned text with the original
parser. Neither invokes mesh retrieval.

The [authors' mesh-export procedure](https://github.com/UCSB-AI/LayoutGPT#blender-visualization)
is a separate ATISS `render_from_files.py --export_scene` operation using
3D-FUTURE assets and its furniture index. It can produce OBJ/material files.
Those realized meshes are not present in this evaluation. This is an unexecuted
stage, not an inherent inability of LayoutGPT to produce furnished scenes.
Measuring contacts after retrieval requires the actual retrieved assets and
transforms, not substituting SOILIE assets or treating boxes as mesh surfaces.

#### Realization prerequisites and verified access blocker

The pinned LayoutGPT checkout is available locally under
`.codex/layoutgpt-realization/source` at commit
`fc31954962553e5b65bf267a904a6930d50b1f5e`. The authors' public preprocessed
archive is reachable. Its ZIP directory contains 88,293 entries, including
both furniture indexes, but **no OBJ furniture meshes**. The extracted indexes
are retained in `.codex/layoutgpt-realization/metadata/`:

| File | SHA256 |
| --- | --- |
| `threed_future_model_bedroom.pkl` | `9dd2659bdb5d8a825215e00afdeae836a346a59e58cae3492df34f77bbd5027a` |
| `threed_future_model_livingroom.pkl` | `cdb429ca4e192d49da09411a36937556329ce015be111741b84019e388a7707f` |

The source's `get_textured_objects` calls
`ThreedFutureDataset.get_closest_furniture_to_box`, selecting a same-category
asset by squared half-size distance. It uses the asset's dataset scale, centers
its bounds, then applies the predicted rotation and translation. It does not
stretch the mesh to exactly fill the predicted box. The pickles do not cache
the computed `size` property; selection itself needs asset bounds/meshes.
Use these upstream functions and preserve retrieved dimensions, object
instances and transforms. Do not replace missing assets with SOILIE models,
change placement, ground floating meshes, or silently remove objects.

The access audit checked both official download routes with HTTP and Chromium:
`https://tianchi.aliyun.com/dataset/98063` redirects to the general dataset
listing; `https://tianchi.aliyun.com/specials/promotion/alibaba-3d-future`
renders the provider's 404 page. Neither exposes a mesh download in that
unauthenticated session. The authors' [research-use agreement](https://terms.aliyun.com/legal-agreement/terms/suit_bu1_ali_cloud/suit_bu1_ali_cloud202004171628_60052.html)
and [dataset-maintainer contact](https://github.com/3D-FRONT-FUTURE/3D-FUTURE-ToolBox#contact)
remain reachable. This is a missing authorized asset source, not a technical
claim that mesh realization is impossible. A licensed local archive or valid
provider download link is needed; third-party mirrors do not establish access
rights. Do not publish raw licensed furniture in the public S3 archive.

Once assets are accessible, realize all 423 released bedrooms and 121 recorded
living rooms without additional GPT calls. Keep proposed-box metrics and frozen
AI review inputs intact, and record mesh realization as a downstream stage with
source/index/asset hashes. Run `mesh_contact.measure_contacts` and
`solid_overlap.measure` on the realized objects without corrective movement.
Verify a bedroom and a living room against upstream OBJ export before batch
processing; attach results to matching scene IDs, and distinguish changed
retrieved bounds from the original proposed bounds. No realized LayoutGPT mesh
measurements have been produced yet.

The official bedroom files contain no original API timers or token receipts.
A separate timing pilot supplies 20 fresh GPT-4 bedroom calls, using the
original K=8 prompt, a 512-token output limit and no added count instruction.
Targets are a seeded sample of distinct rectangular test rooms, selected before
generation (seed 20260925). All 20 parsed successfully with no omitted lines.
Median request-to-response latency is 5.6409 s; p95 is 8.1275 s. Their returned
token counts price to $1.78797 total at the public rates. Network/provider
queueing is included; retrieval, parsing, mesh realization and rendering are
excluded. The API client runs locally; the GPT model runs at its provider.
These observations do not replace or augment the 423 released bedrooms in
geometry comparisons or change the frozen AI review stimuli.

### Cost distributions

The compiler emits `cost-measurements.json`: 5,000 SOILIE generation-stage
durations, 141 LayoutGPT token records (20 bedrooms, 121 living rooms) and 38 isolated Infinigen construction
durations (20 bedrooms, 18 living rooms). It contains only public numerical
inputs, anonymous observation identities and fixed public tariffs. No account
identity, private usage allowances, provider request IDs or billing totals are
published. The comparison artifact pins the ledger's checksum.

To reproduce the timing pilot preparation, use `layoutgpt_controlled` with
`--bedroom-pilot` and the pinned upstream `run_layoutgpt_3d.py`. This requires
the authors' processed metadata, not licensed furniture meshes. The runner
validates a separate $6.15 maximum reservation for exactly 20 calls and never
retries ambiguous outcomes. Import with `import_layoutgpt_controlled`, then
pass the export to `publication_views --bedroom-timing`. Private prompts,
provider response IDs and operational receipts remain outside public exports.

- SOILIE: measured cloud generation seconds at a 4 GiB x86-64 AWS Lambda tariff,
  10 GiB ephemeral storage (9.5 GiB chargeable), plus one request. This is not
  complete billed invocation duration. Benchmark measurement and other
  invocation overhead are excluded; downstream correction has a separate timer.
- LayoutGPT: each call's actual returned input/output token counts at the
  published GPT-4 rates, $30/$60 per million tokens. A token-priced API charge
  is not an invoice after credits, taxes or discounts. Retrieval, parsing,
  mesh realization and rendering are outside that charge.
- Infinigen: explicitly hypothetical transfer of isolated desktop duration to
  the same worker tariff. The local task used four Blender threads; equivalent
  performance on a 4 GiB Lambda worker is **not** established. Memory adequacy,
  container compatibility and cloud execution were not tested. This scenario
  is an illustration, not evidence of achievable cloud cost or a cost ranking.

Every price is calculated per observation before summarizing. The median,
quartiles, full range and p95 show variability across rooms at fixed prices.
They are not confidence intervals, measurement-error bars or uncertainty about
the tariff. The Infinigen assumption adds unquantified systematic uncertainty;
the spread of its desktop runtimes does not estimate that uncertainty.

Private operational records do contain billed durations for all 5,000 cloud
benchmark invocations. Those include benchmark observation and startup work,
and therefore are not a clean price for a production layout alone. They must
not be silently relabeled as generation-only cost or published as account data.

### Other missing entries

Controlled-inventory Infinigen generation shared CPUs across workers. Its
observed elapsed times cannot establish isolated latency or allocated resource
cost per room. The site explains this adjacent to timing/cost plots. The 40
room-scale scenes all enter geometry comparisons; only 38 isolated timings
enter speed and hypothetical cost distributions.

GRAINS contributes its authors' 1,027-second / 10,000-bedroom timing reference.
No evaluated GRAINS scenes, per-room latency records or matching resource costs
are available. It cannot supply distributions, mesh-contact results or AI votes.

### Mesh contact versus enclosing-box overlap

See [Enclosing boxes and final surface contact](#enclosing-boxes-and-final-surface-contact). Nonzero enclosing-box
intersection after surface settlement is not by itself a model defect. Preserve
the raw box scores and present them separately from mesh-intersection detection.
Never move a supported object off its support just to force that proxy to zero.

## Enclosing boxes and final surface contact

The placement pipeline separates object boxes before settling furniture onto
actual supporting surfaces. Final enclosing-box overlap is therefore not an
invariant of the completed model. A pillow resting on a mattress can lie inside
the box extending to the bed's headboard; an object below a desk can occupy
empty box volume. Reapplying box separation would undo legitimate contact.

The frozen four-condition cohort has 10,000 scenes. Its enclosing-box mean is
22.74610179% before separation, approximately 0% immediately after separation,
and 1.25587178% after final contact. 679 rooms have positive final box overlap.
Of their 875 recorded intersecting box pairs, 834 also have a recorded direct
support relationship. Neither the pairs nor their percentages are removed.

The recorded mesh diagnostics detect no intersections under their documented
tests. This is not a claim that every asset defines a closed solid: open mesh
surfaces cannot establish an enclosed volume or exclude containment inside an
undefined interior. The largest box-score scene and four high-overlap examples
without a direct support relationship were reconstructed with saved transforms
and mesh-bound parity checks, then their mesh diagnostics were recalculated:

- `soilie-bedroom-20410463`: bed with bag and three pillows, 80.16599691% box
  score. The smaller objects contact the mattress below the headboard.
- `soilie-bedroom-20970777`, `soilie-bedroom-20405478`,
  `soilie-bedroom-20979750`: small objects beneath a desk, with floor contact.
- `soilie-bedroom-22752416`: telephone within the bed's enclosing space.

All five recalculated diagnostics completed with no detected intersection.
No placement change, regeneration, timing substitution or reviewer rerun follows
from the box score alone. Scene and review hashes remain frozen. A newly detected
mesh crossing would require a separate repair and affected-stimulus review.

The surface-contact charts use all available room measurements, including
zeroes. SOILIE has 5,000 measured rooms per room type for floor penetration;
object-support gaps apply only to 964 bedrooms and 954 living rooms containing
that contact category. Coincident points do not mean missing observations.
LayoutGPT's box-only predictions cannot supply real surface contacts. Its
clearance metric can be computed after source-metadata scale recovery, which
is documented in [the controlled comparison campaign guide](../cloud_benchmark/README.md#final-release-gate-and-publication).
