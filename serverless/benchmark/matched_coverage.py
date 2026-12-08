"""Measure projected furniture coverage on the frozen four-condition review pairs."""

import argparse
from collections import Counter
import json
from pathlib import Path

from shapely.ops import unary_union

from serverless.benchmark.geometry import Box, furniture, room_geometry
from serverless.benchmark.stimuli import digest


def projected_coverage(scene):
    floor = room_geometry(scene["room"])
    footprints = [Box(item).footprint for item in furniture(scene)]
    # A tabletop and an object directly above it cover the same plan area.
    covered = unary_union(footprints).intersection(floor)
    return covered.area / floor.area


def measure_pairs(pairs, scenes):
    """Check frozen scene bytes and measure each unique room only once."""
    measured = {}
    used = set()
    results = []
    counts = Counter()
    for pair in pairs:
        model, room = pair["baseline"], pair["roomType"]
        coverage = {}
        for side, expected_model in (("soilie", "soilie"), ("baseline", model)):
            identity = pair[side + "Scene"]
            key = (model, room, side, identity)
            if key in used:
                raise ValueError(f"Repeated {side} room in {model}/{room}: {identity}")
            used.add(key)
            if identity not in measured:
                scene = scenes[identity]
                measured[identity] = (scene["id"], scene["model"], scene["roomType"],
                                      digest(scene), projected_coverage(scene))
            *metadata, value = measured[identity]
            if metadata != [identity, expected_model, room, pair[side + "Digest"]]:
                raise ValueError(f"Scene identity or digest mismatch: {identity}")
            coverage[side] = value
        left, right = coverage["soilie"], coverage["baseline"]
        results.append({"baseline": model, "roomType": room, "soilieScene": pair["soilieScene"],
                        "baselineScene": pair["baselineScene"], "soilieCoverage": left,
                        "baselineCoverage": right, "meanCoverage": (left + right) / 2,
                        "soilieMinusBaselineCoverage": left - right})
        counts[model, room] += 1
    expected = {(model, room): 120 for model in ("layoutgpt", "infinigen_controlled")
                for room in ("bedroom", "living_room")}
    if counts != expected:
        raise ValueError(f"Incomplete or unexpected pair groups: {dict(counts)}")
    return {"pairsSha256": digest(pairs), "pairs": results}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--checkpoint", type=Path, required=True)
    parser.add_argument("--scenes", type=Path, required=True, nargs="+",
                        help="Canonical geometry bundles containing a scenes array")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    checkpoint = json.loads(args.checkpoint.read_bytes())
    pairs = checkpoint["pairs"]
    if digest(pairs) != checkpoint["pairsSha256"]:
        raise ValueError("Checkpoint pair digest mismatch")
    wanted = {p[side] for p in pairs for side in ("soilieScene", "baselineScene")}
    scenes = {}
    for path in args.scenes:
        for scene in json.loads(path.read_bytes())["scenes"]:
            identity = scene["id"]
            if identity in wanted:
                if identity in scenes and scene != scenes[identity]:
                    raise ValueError(f"Conflicting geometry for {identity}")
                scenes[identity] = scene
    report = measure_pairs(pairs, scenes)
    with args.output.open("x", encoding="utf-8") as stream:
        json.dump(report, stream, allow_nan=False, separators=(",", ":"))
        stream.write("\n")


if __name__ == "__main__":
    main()
