"""Resumable local SOILIE-3D placement batches; one fresh process per attempt.

Use --worker only internally. Failed attempts are retained for reliability
reporting, while successful-layout timing excludes arbitrary watchdog waits.
"""
from __future__ import annotations

import argparse
import base64
from contextlib import contextmanager
from datetime import datetime, UTC
import gzip
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import signal
import subprocess
import sys
import time
import zlib

from serverless.benchmark.supervise import command as supervised
from serverless.common.object_counts import (
    EXPLICIT_COUNT_DEFINITION, MAX_OBJECT_COUNT, MIN_OBJECT_COUNT,
    OBJECT_COUNT_DEFINITION, OBJECT_COUNT_POLICY, counted_object_count,
    validate_selection, window_extra_count,
)

ROOT = Path(__file__).resolve().parents[2]


@contextmanager
def run_lock(directory):
    """OS-owned lock: survives neither a crash nor an IDE restart as a stale lock."""
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / "run.lock").open("a+b") as handle:
        if os.name == "posix":
            import fcntl
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        else:
            import msvcrt
            handle.seek(0)
            handle.write(b"0")
            handle.flush()
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        try:
            yield
        finally:
            if os.name == "posix":
                fcntl.flock(handle, fcntl.LOCK_UN)
            else:
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)


def checkpoint_rows(directory):
    paths = sorted(directory.glob("attempt-*.json"))
    rows = [json.loads(path.read_text()) for path in paths]
    if [row["attempt"] for row in rows] != list(range(len(rows))):
        raise RuntimeError("Attempt checkpoint contains a gap or duplicate; do not overwrite evidence")
    return rows


def write_json(path, data):
    temporary = path.with_suffix(path.suffix+".tmp")
    temporary.write_text(json.dumps(data, separators=(",", ":")), encoding="utf-8")
    temporary.replace(path)


def retain_execution_log(path):
    """Keep exact worker output inside its artifact before temporary work is removed."""
    raw = path.read_bytes()
    return {"encoding": "gzip+base64", "bytes": len(raw),
            "sha256": hashlib.sha256(raw).hexdigest(),
            "data": base64.b64encode(gzip.compress(raw, mtime=0)).decode("ascii")}


def verify_execution_log(record):
    """Decode and verify a retained log without assuming its bytes are valid UTF-8."""
    if (not isinstance(record, dict) or record.get("encoding") != "gzip+base64"
            or type(record.get("bytes")) is not int or record["bytes"] < 0):
        raise ValueError("Invalid retained execution log")
    try:
        raw = gzip.decompress(base64.b64decode(record["data"], validate=True))
    except (KeyError, TypeError, ValueError, OSError, EOFError, zlib.error) as error:
        raise ValueError("Invalid retained execution log encoding") from error
    if len(raw) != record["bytes"] or hashlib.sha256(raw).hexdigest() != record.get("sha256"):
        raise ValueError("Retained execution log checksum differs")
    return raw


def runtime_implementation(runtime):
    """Capture the exact code used by an attempt without charging benchmark time."""
    package = json.loads((runtime/"package.json").read_text(encoding="utf-8"))
    render_path = runtime/"modules"/"render.py"
    commit = "local"
    try:
        result = subprocess.run(
            ["git", "-C", str(runtime), "rev-parse", "HEAD"],
            check=True, capture_output=True, text=True,
        )
        commit = result.stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        pass
    return {
        "modelVersion": str(package["version"]),
        "sourceCommit": commit,
        "renderSha256": hashlib.sha256(render_path.read_bytes()).hexdigest(),
    }


def _without_provenance(config):
    return {key: value for key, value in config.items() if key not in {"provenance", "provenanceSegments"}}


def _compatible_render_maintenance(previous, current):
    """Allow only a render-module repair within the same model release."""
    if any(previous.get(key) != current.get(key) for key in ("model", "version", "channel")):
        return False
    first = json.loads(json.dumps(previous))
    second = json.loads(json.dumps(current))
    for value in (first, second):
        value.pop("baselineCommit", None)
        value.pop("totalBytes", None)
        value.get("files", {}).pop("modules/render.py", None)
    return first == second


def prepare_manifest(manifest, config, rows, compatible_maintenance=False):
    """Validate a resume and record the exact implementation from each boundary."""
    if not manifest.exists():
        config["provenanceSegments"] = [{"firstAttempt": 0, "provenance": config["provenance"]}]
        write_json(manifest, config)
        return config, 0

    previous = json.loads(manifest.read_text())
    if _without_provenance(previous) != _without_provenance(config):
        raise RuntimeError("Resume configuration differs; use a new output directory")
    segments = previous.get("provenanceSegments") or [
        {"firstAttempt": 0, "provenance": previous["provenance"]}
    ]
    if segments[-1]["provenance"] != config["provenance"]:
        if not compatible_maintenance or not _compatible_render_maintenance(segments[-1]["provenance"], config["provenance"]):
            raise RuntimeError("Resume implementation differs; use a new output directory")
        segments.append({"firstAttempt": len(rows), "provenance": config["provenance"]})
        previous["provenance"] = config["provenance"]
    previous["provenanceSegments"] = segments
    write_json(manifest, previous)
    return previous, len(segments)-1


def terminate_tree(process):
    if os.name == "posix":
        os.killpg(process.pid, signal.SIGKILL)
    else:
        subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"], capture_output=True)
    process.wait()


def worker(args, *, replace_process=False):
    from serverless.common.model_runtime import generate_model_inputs_with_diagnostics, select_model_objects
    request = json.loads((args.work/"request.json").read_text())
    started = time.perf_counter()
    objects = select_model_objects(args.runtime, request, 0)
    counts = validate_selection(request, objects)
    write_json(args.work/"selection.json", {"objects": objects, "request": request})
    inputs, alignment_diagnostics = generate_model_inputs_with_diagnostics(args.runtime, objects, request["seed"])
    # Companion windows are introduced by the authored core after selection.
    # Keep them separate from selected extras and never use furniture filtering
    # here: doors, coverings and other non-window objects still consume N.
    input_windows = window_extra_count(name.split('.', 1)[0] for name in inputs)
    companion_windows = input_windows - counts['selectedWindowCount']
    if companion_windows < 0:
        raise RuntimeError('Coordinate construction lost a selected window instance')
    write_json(args.work/"input.json", inputs)
    selection_seconds = time.perf_counter()-started
    for name in ("assets", "modules", "data", "suggested_setup.blend"):
        (args.work/name).symlink_to(args.runtime/name, target_is_directory=name != "suggested_setup.blend")
    (args.work/"output").mkdir()
    cmd = [str(args.blender), "--background", "suggested_setup.blend", "--threads", str(args.blender_threads), "--python-exit-code", "2",
           "--python", str(Path(__file__).with_name("capture_model.py")), "--",
           "--input", str(args.work/"input.json"), "--output", str(args.work/"capture.json"), "--seed", str(request["seed"])]
    if args.full:
        cmd.append("--full")
    if args.support:
        cmd.append("--support")
    if args.solid_mesh_overlap:
        cmd.append("--solid-mesh-overlap")
    metadata = {
        "selectionSeconds": selection_seconds,
        **counts,
        "selectedObjectCount": len(objects),
        "companionWindowCount": companion_windows,
        "renderedWindowCount": input_windows,
        "alignmentDiagnostics": alignment_diagnostics,
    }
    if replace_process:
        # Lambda has a strict shared memory cap. The coordinate sampler imports
        # the original numerical libraries and retains large pools; do not keep
        # that Python process resident while Blender constructs native geometry.
        # The handler still owns the same process group, checks exit status and
        # requires both the original capture and worker metadata before success.
        write_json(args.work/"worker.json", metadata)
        os.chdir(args.work)
        os.execv(cmd[0], cmd)
        raise RuntimeError("Native renderer exec returned unexpectedly")
    result = subprocess.run(supervised(cmd), cwd=args.work)
    if result.returncode:
        raise RuntimeError(f"Blender exited {result.returncode}")
    if not (args.work/"capture.json").exists():
        raise RuntimeError("No final-placement capture; output is not successful")
    write_json(args.work/"worker.json", metadata)


def count_configuration(requests=None, object_count=None):
    """Describe request quotas, not selected totals or a historical default.

    Explicit object lists have literal-length quotas and may have zero counted
    non-window instances. Mixed plans therefore need per-definition count sets;
    a single non-window label would misrepresent their explicit-list requests.
    """
    definitions = {}
    counted = set()
    if requests is None:
        values = [object_count] if object_count is not None else list(range(MIN_OBJECT_COUNT, MAX_OBJECT_COUNT + 1))
        definitions[OBJECT_COUNT_DEFINITION] = set(values)
        counted.update(values)
    else:
        if not requests:
            raise ValueError('Count configuration requires a nonempty frozen request plan')
        for request in requests:
            if request['mode'] == 'objects':
                definition = EXPLICIT_COUNT_DEFINITION
                quota = len(request['objects'])
                counted.add(counted_object_count(request['objects']))
            else:
                definition = OBJECT_COUNT_DEFINITION
                quota = request['objectCount']
                counted.add(quota)
            definitions.setdefault(definition, set()).add(quota)
    policies = {OBJECT_COUNT_DEFINITION: OBJECT_COUNT_POLICY,
                EXPLICIT_COUNT_DEFINITION: OBJECT_COUNT_POLICY['explicitList']}
    if len(definitions) == 1:
        definition = next(iter(definitions))
        policy = policies[definition]
    else:
        definition = 'per-request'
        policy = {'definition': definition,
                  'byDefinition': {key: policies[key] for key in sorted(definitions)}}
    return {'objectCounts': sorted(set().union(*definitions.values())),
            'objectCountDefinition': definition, 'objectCountPolicy': policy,
            'objectCountsByDefinition': {key: sorted(values) for key, values in sorted(definitions.items())},
            'countedObjectCounts': sorted(counted)}


def batch(args):
    from serverless.common.model_runtime import load_model_provenance

    args.output.mkdir(parents=True, exist_ok=True)
    plan_document = load_request_plan(args.request_plan) if args.request_plan else None
    plan = plan_document["requests"] if plan_document else None
    manifest = args.output/"run.json"
    config = {"schemaVersion": 1, "model": "soilie", "runtime": str(args.runtime), "seed": args.seed,
              "roomType": args.room_type, "allowDuplicates": not args.no_duplicates,
              **count_configuration(plan, args.object_count),
              "timeoutSeconds": args.timeout, "targetCompletions": args.target, "blender": str(args.blender),
              "full": args.full, "support": args.support, "solidMeshOverlap": args.solid_mesh_overlap,
              "pythonVersion": platform.python_version(),
              "hardware": platform.platform(), "cpu": platform.processor(), "cpuThreadsAvailable": os.cpu_count(),
              "roomFitIncluded": False, "provenance": load_model_provenance(args.runtime)}
    if args.seed_step != 997 or args.blender_threads != 4 or args.parallel_workers != 1:
        config['execution'] = {'seedStep': args.seed_step, 'blenderThreads': args.blender_threads,
                               'parallelWorkers': args.parallel_workers,
                               'timingScope': 'parallel workload; not an uncontended serial timing sample'}
    if plan:
        # Finite evaluation workloads remain separate from the controlled
        # bedroom throughput run. Hash the inputs, not a machine-specific path.
        config.update(cohort=plan_document['cohort'],
                      requestPlanSha256=hashlib.sha256(args.request_plan.read_bytes()).hexdigest(),
                      plannedAttempts=len(plan), targetCompletions=len(plan),
                      roomType=plan_document.get('roomType', 'mixed'), allowDuplicates='per-request',
                      seed='per-request')
        if plan_document['cohort'] == 'paired_comparison':
            config['baseline'] = plan_document['baseline']
            config['baselineSceneIds'] = plan_document['baselineSceneIds']
    primary_boundary = getattr(args, "primary_placement_boundary", False)
    candidate_file = getattr(args, "review_candidate", None)
    candidate = None
    if candidate_file:
        if not primary_boundary or not args.full or not plan or len(plan) != 1:
            raise ValueError("Review capture requires one original primary placement with checkpoint mode")
        from serverless.benchmark.review_render_candidates import validate
        candidate = validate(json.loads(candidate_file.read_bytes()))
        config["reviewCandidate"] = candidate
    if primary_boundary:
        config["primaryPlacementBoundary"] = True
    rows = checkpoint_rows(args.output)
    config, provenance_segment = prepare_manifest(
        manifest, config, rows, args.compatible_maintenance_resume,
    )
    completed = sum(row["status"] == "complete" for row in rows)
    attempted = len(rows)
    implementation = runtime_implementation(args.runtime)
    while (attempted < len(plan) if plan else completed < args.target) and (not args.max_attempts or attempted < args.max_attempts):
        if shutil.disk_usage(args.output).free < 15*1024**3:
            raise RuntimeError("Paused before disk space falls below 15 GiB; checkpoint is resumable")
        index = attempted
        work = args.output/f"work-{index:05d}"
        if work.exists():
            # Only the exact interrupted attempt directory owned by this run.
            shutil.rmtree(work)
        work.mkdir()
        default_counts = range(MIN_OBJECT_COUNT, MAX_OBJECT_COUNT + 1)
        request = dict(plan[index]) if plan else {"mode": "room_type", "roomType": args.room_type,
                   "objectCount": args.object_count or default_counts[index % len(default_counts)],
                   "seed": args.seed+index*args.seed_step, "allowDuplicates": not args.no_duplicates,
                   "sameObjectsAcrossScenes": True}
        write_json(work/"request.json", request)
        command = [sys.executable, "-m", "serverless.benchmark.run_batch", "--worker", "--work", str(work),
                   "--runtime", str(args.runtime), "--blender", str(args.blender),
                   "--blender-threads", str(args.blender_threads)]
        if args.full:
            command.append("--full")
        if args.support:
            command.append("--support")
        if args.solid_mesh_overlap:
            command.append("--solid-mesh-overlap")
        started = time.perf_counter()
        room_type = request.get('roomType', config['roomType'] if plan else args.room_type)
        identity = (f"soilie-{config['cohort'].replace('_', '-')}-{index:05d}-{request['seed']}"
                    if plan else f"soilie-{args.room_type}-{request['seed']}")
        row = {"id": identity, "attempt": index, "request": request,
               "implementation": implementation,
               "provenanceSegment": provenance_segment,
               "startedAt": datetime.now(UTC).isoformat(), "status": "failed"}
        if plan:
            row['cohort'] = config['cohort']
            if config['cohort'] == 'paired_comparison':
                row['baselineSceneId'] = config['baselineSceneIds'][index]
        environment = os.environ.copy()
        environment["PYTHONHASHSEED"] = "0"
        if args.parallel_workers > 1:
            # BLAS defaults may consume every CPU inside each process. Limit
            # inner parallelism; independent scenes supply the outer parallelism.
            for variable in ('OMP_NUM_THREADS', 'OPENBLAS_NUM_THREADS', 'MKL_NUM_THREADS', 'NUMEXPR_NUM_THREADS'):
                environment[variable] = '1'
        environment.pop("SOILIE_ROOM_REQUEST", None)
        if primary_boundary:
            for name in ("SOILIE_CAPTURE_CHECKPOINT", "SOILIE_REVIEW_RENDER_CRITERIA", "SOILIE_BENCHMARK_START_NS"):
                environment.pop(name, None)
            environment["SOILIE_BENCHMARK_START_NS"] = str(time.perf_counter_ns())
            if candidate:
                environment["SOILIE_CAPTURE_CHECKPOINT"] = "1"
                environment["SOILIE_REVIEW_RENDER_CRITERIA"] = json.dumps(candidate,separators=(",",":"))
        with (work/"process.log").open("wb") as log:
            process = subprocess.Popen(supervised(command), cwd=ROOT, stdout=log, stderr=subprocess.STDOUT,
                                       env=environment, start_new_session=os.name == "posix")
            try:
                process.wait(timeout=args.timeout)
                row["errorCode"] = "GENERATION_FAILED"
                if process.returncode == 0:
                    row.update(json.loads((work/"capture.json").read_text()))
                    row.update(json.loads((work/"worker.json").read_text()))
                    row["status"] = "complete"
                    row.pop("errorCode", None)
                    for stage in row["stages"].values():
                        stage.update({"id": row["id"], "model": "soilie", "roomType": room_type})
                        if plan:
                            stage['cohort'] = config['cohort']
                    completed += 1
            except subprocess.TimeoutExpired:
                terminate_tree(process)
                row["errorCode"] = "TIMEOUT"
            except BaseException:
                if process.poll() is None:
                    terminate_tree(process)
                raise
        row["wallSeconds"] = time.perf_counter()-started
        row["generationSeconds"] = row["wallSeconds"]-row.get("observationSeconds", 0)
        if primary_boundary and row["status"] == "complete":
            row["workerWallSeconds"] = row["wallSeconds"]
            row["wallSeconds"] = row["generationBoundaryWallSeconds"]
            row["generationSeconds"] = row["generationBoundarySeconds"]
            if row["generationSeconds"] < 0 or row["wallSeconds"] > row["workerWallSeconds"] + .1:
                raise RuntimeError("Invalid original placement timing boundary")
        if primary_boundary and row["status"] == "failed" and (work/"capture.json").exists():
            # A failure after the final placement clock is not a native placement timeout.
            capture = json.loads((work/"capture.json").read_bytes())
            if "generationBoundarySeconds" in capture:
                row["errorCode"] = "POST_PLACEMENT_FAILURE"
                row["postPlacementCapture"] = capture
        row["executionLog"] = retain_execution_log(work/"process.log")
        log_text = (work/"process.log").read_text(errors="replace")
        row["collisionRecoveryActivated"] = "Object-aware collision recovery activated" in log_text
        row["collisionRecoveryMoves"] = log_text.count("---| Object-aware move")
        row["boundaryContainmentActivated"] = "Room containment repair activated" in log_text
        if (work/"selection.json").exists():
            row["selection"] = json.loads((work/"selection.json").read_text())["objects"]
        if row["status"] != "complete":
            if row["errorCode"] != "POST_PLACEMENT_FAILURE" and "Object-aware collision recovery repeated a geometric state" in log_text:
                row["errorCode"] = "COLLISION_RECOVERY_ASSERTION"
            trace_start = log_text.find("Traceback")
            row["errorTrace"] = log_text[trace_start:trace_start+2400] if trace_start >= 0 else ""
            row["errorTail"] = log_text[-1200:]
        write_json(args.output/f"attempt-{index:05d}.json", row)
        attempted += 1
        print(json.dumps({"attempts": attempted, "completed": completed, "lastStatus": row["status"],
                          "lastSeconds": round(row["wallSeconds"],2)}), flush=True)
        if (not args.full or (primary_boundary and not row.get("reviewRenderDecision", {}).get("eligible"))) \
                and row.get("errorCode") != "POST_PLACEMENT_FAILURE":
            shutil.rmtree(work)


def load_request_plan(path):
    document = json.loads(path.read_text())
    rows = document.get('requests')
    cohort = document.get('cohort')
    if document.get('schemaVersion') != 1 or cohort not in {'diversity', 'paired_comparison', 'authoritative'} or not rows:
        raise ValueError('Expected a nonempty frozen evaluation request plan')
    if cohort == 'paired_comparison':
        if document.get('roomType') not in {'bedroom', 'living_room'} or document.get('baseline') != 'layoutgpt':
            raise ValueError('Paired comparison plans require a supported room type and baseline')
        baseline_ids = document.get('baselineSceneIds')
        if not isinstance(baseline_ids, list) or len(baseline_ids) != len(rows) or len(set(baseline_ids)) != len(rows):
            raise ValueError('Paired comparison plans require one unique baseline scene per request')
    for row in rows:
        allowed = {'mode','roomType','objectCount','objects','seed','allowDuplicates','sameObjectsAcrossScenes'}
        if set(row)-allowed or type(row.get('seed')) is not int or not 0 <= row['seed'] < 2**32:
            raise ValueError('Invalid exploration request fields or seed')
        if row.get('mode') == 'objects':
            objects = row.get('objects', [])
            if not 3 <= len(objects) <= 8 or not all(isinstance(v,str) and v.strip() for v in objects):
                raise ValueError('Explicit exploration inputs require three to eight labels')
            if 'roomType' in row or 'objectCount' in row:
                raise ValueError('Explicit scenes cannot be assigned an inferred room preset')
        elif row.get('mode') in {'random','room_type'}:
            if type(row.get('objectCount')) is not int or row['objectCount'] not in range(3, 9) or 'objects' in row:
                raise ValueError('Invalid random/preset count')
            if row['mode'] == 'room_type' and row.get('roomType') not in {'bedroom','living_room','kitchen','bathroom'}:
                raise ValueError('Unknown preset')
            if row['mode'] == 'random' and 'roomType' in row:
                raise ValueError('Random scenes have no preset room label')
            if type(row.get('allowDuplicates')) is not bool:
                raise ValueError('Duplicate policy must be explicit')
        else:
            raise ValueError('Unknown generation mode')
    if cohort == 'paired_comparison' and any(row.get('mode') != 'objects' for row in rows):
        raise ValueError('Paired comparisons use explicit object inventories only')
    if cohort == 'authoritative':
        if any(row.get('mode') != 'room_type' or row.get('roomType') not in ('bedroom', 'living_room')
               or row.get('allowDuplicates') is not True for row in rows):
            raise ValueError('Authoritative requests require the frozen bedroom/living-room duplicate policy')
        seeds = [row['seed'] for row in rows]
        if len(seeds) != len(set(seeds)):
            raise ValueError('Authoritative request plans cannot repeat a seed')
    return document


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--runtime", type=Path, required=True)
    parser.add_argument("--blender", type=Path, required=True)
    parser.add_argument("--output", type=Path, default=ROOT/".codex/benchmark/soilie-bedroom")
    parser.add_argument("--target", type=int, default=10000)
    parser.add_argument("--max-attempts", type=int, default=0)
    parser.add_argument("--timeout", type=int, default=900)
    parser.add_argument("--seed", type=int, default=20260913)
    parser.add_argument('--seed-step', type=int, default=997)
    parser.add_argument('--blender-threads', type=int, default=4)
    parser.add_argument('--parallel-workers', type=int, default=1)
    parser.add_argument("--room-type", choices=["bedroom","living_room","kitchen","bathroom"], default="bedroom")
    parser.add_argument('--request-plan', type=Path)
    parser.add_argument("--object-count", type=int, choices=range(3, 9))
    parser.add_argument("--no-duplicates", action="store_true")
    parser.add_argument("--full", action="store_true")
    parser.add_argument("--primary-placement-boundary", action="store_true")
    parser.add_argument("--review-candidate", type=Path)
    parser.add_argument("--support", action="store_true")
    parser.add_argument("--solid-mesh-overlap", action="store_true")
    parser.add_argument("--compatible-maintenance-resume", action="store_true",
                        help="Resume only when provenance differs by modules/render.py within the same version")
    parser.add_argument("--worker", action="store_true")
    parser.add_argument("--work", type=Path)
    args = parser.parse_args()
    if args.seed_step < 1 or args.blender_threads < 1 or args.parallel_workers < 1:
        parser.error('Seed step, Blender threads and parallel workers must be positive')
    for name in ("runtime","blender","output","work","request_plan"):
        if getattr(args,name) is not None:
            setattr(args,name,getattr(args,name).resolve())
    if args.worker:
        worker(args)
    else:
        from serverless.benchmark.timing import record_session
        with run_lock(args.output):
            with record_session(args.output, "soilie-full-parity" if args.full else "soilie-final-placement"):
                batch(args)


if __name__ == "__main__":
    main()
