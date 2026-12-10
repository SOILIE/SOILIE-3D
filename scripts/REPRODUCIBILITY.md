# Publication tools on Windows and Linux

The private Cloudflare bucket `soilie3d-publication-work` holds the room indexes,
pair assignments, review packets and results. Open its root `START-HERE.md`
to find the current study. Use the repository's ignored `.codex/` folder for
local selectors, temporary files and validation logs. [Publication data directory](../serverless/cloud_benchmark/R2_CONTINUITY.md#find-the-current-publication-data)

Run the terminal examples from the repository root with Python 3.11+ and the
dependencies in `requirements.txt` and `serverless/requirements-ci.txt`.
Set `SOILIE_PYTHON` to the interpreter for your environment if needed. Bash
defaults to `python3` and PowerShell defaults to `python`. Linux Blender and
Infinigen use their own pinned environments. On Windows, their Linux steps
run under WSL.

## Browse the packets or watch review progress

On a fresh checkout, open `active-review.json` in the private bucket and
verify its SHA-256 against `START-HERE.md`. Download the object named by
`preparation.key` into `.codex/`. Copy `preparation.sha256` and the local,
repository-relative path of the downloaded receipt into
`.codex/active-review-controls.json`. Use forward slashes on either platform.

```json
{"schemaVersion":1,"receiptPath":".codex/your-review/final-review-preparation.json","receiptSha256":"<preparation.sha256 from active-review.json>"}
```

Both launchers verify the receipt against the selector. Set
`SOILIE_R2_CREDENTIAL_FILE` to your existing private credential file. The gallery
and monitor are read-only and can be opened in separate terminals.

**PowerShell**

```powershell
$env:SOILIE_R2_CREDENTIAL_FILE = '/private/path/credentials.json'
./scripts/Browse-ReviewPackets.ps1
./scripts/Watch-Reviews.ps1 -PollSeconds 30
```

**Bash**

```bash
export SOILIE_R2_CREDENTIAL_FILE=/private/path/credentials.json
bash scripts/Browse-ReviewPackets.sh
bash scripts/Watch-Reviews.sh --poll-seconds 30
```

Use `-Once` or `--once` for a single progress snapshot. Either launcher accepts
`-Check` or `--check` for a local check of the selector, receipt checksum and
credential-file presence. The gallery listens on loopback. **Close viewer** or
Ctrl+C stops its server. Ctrl+C exits the monitor.

## Reproduce a method

The shared runner executes a Python module or script from the repository root.
It preserves argument boundaries and the Python exit status. Substitute any
documented generation, preparation, export or audit command for the help example.

| Task | PowerShell | Bash |
| --- | --- | --- |
| Run a method | `./scripts/run-method.ps1 -m serverless.cloud_benchmark.review_work --help` | `bash scripts/run-method.sh -m serverless.cloud_benchmark.review_work --help` |
| Rebuild working combinations | `./scripts/rebuild-working-combos.ps1 --help` | `bash scripts/rebuild-working-combos.sh --help` |
| Compile the runtime | `./serverless/scripts/build-runtime.ps1 -OutputPath "$PWD/.codex/your-runtime"` | `bash serverless/scripts/build-runtime.sh "$PWD" "$PWD/.codex/your-runtime"` |
| Inspect a saved review relay | `./scripts/watch-ai-reviews.ps1 -Root .codex/your-review-relay -Once` | `bash scripts/watch-ai-reviews.sh --root .codex/your-review-relay --once` |
| Inspect a saved generation relay | `./scripts/watch-room-generation.ps1 -Root .codex/your-room-relay -Once` | `bash scripts/watch-room-generation.sh --root .codex/your-room-relay --once` |
| Run or resume the selected SOILIE visual exports | `./scripts/Render-PublicationRooms.ps1` | `bash scripts/Render-PublicationRooms.sh` |
| Watch verified visual exports | `./scripts/Watch-PublicationRenders.ps1` | `bash scripts/Watch-PublicationRenders.sh` |

The working-combinations command requires the reviewed triplet checksum, source
catalogs and asset directory. Supply paths for its output and receipt. The relay
commands read a local `progress.json`. For the current Cloudflare review, use
`Watch-Reviews` above.

## Runtime inputs and infrastructure

- The `serverless/scripts/hydrate-runtime` PowerShell and Bash scripts fetch
  runtime inputs from the legacy S3 bucket and verify the manifest. Both read
  `SOILIE_RUNTIME_BUCKET`, `AWS_REGION` and `AWS_PROFILE`. The publication
  directory documents recovery from the migrated Cloudflare archive.
- The `serverless/infinigen_cloud/build` PowerShell and Bash scripts build and
  check the pinned Linux baseline image. The Windows helper uses WSL to retain
  Blender's shared-library links. Both require the pinned source, dependencies
  and Blender inputs under `.codex/`.
- To reproduce cloud timings, use the campaign CLI with the recorded runtime
  image and function configuration. Deployment, role provisioning and CI scripts
  are separate infrastructure tools. [Campaign methods](../serverless/cloud_benchmark/R2_CONTINUITY.md)
