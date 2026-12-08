import unittest
from copy import deepcopy

from serverless.benchmark.geometry import box_corners
from serverless.benchmark.matched_coverage import measure_pairs, projected_coverage
from serverless.benchmark.stimuli import digest


def item(name, xy, size, z=1):
    return {"id": str((name, z)), "label": name,
            "corners": box_corners([*xy, z], [*size, 1])}


def scene(identity, model, room, objects):
    return {"id": identity, "model": model, "roomType": room, "objects": objects,
            "room": {"polygon": [[0, 0], [4, 0], [4, 4], [0, 4]]}}


class MatchedCoverageTests(unittest.TestCase):
    def test_projection_union_clips_the_boundary_and_hole(self):
        table = item("table", [1, 1], [4, 4])
        room = scene("left", "soilie", "bedroom", [
            table, item("book", [1, 1], [1, 1], 2), item("window", [3, 3], [2, 2])])
        room["room"]["holes"] = [[[1, 1], [2, 1], [2, 2], [1, 2]]]
        self.assertAlmostEqual(projected_coverage(room), 8 / 15)

    def test_frozen_groups_signed_difference_and_one_to_one_constraint(self):
        scenes, pairs = {}, []
        for room in ("bedroom", "living_room"):
            for i in range(120):
                left = scene(f"{room}-{i}", "soilie", room, [item("table", [1, 1], [2, 2])])
                scenes[left["id"]] = left
                for model in ("layoutgpt", "infinigen_controlled"):
                    right = scene(f"{model}-{room}-{i}", model, room, [item("table", [1, 1], [1, 1])])
                    scenes[right["id"]] = right
                    pairs.append({"baseline": model, "roomType": room, "soilieScene": left["id"],
                                  "soilieDigest": digest(left), "baselineScene": right["id"],
                                  "baselineDigest": digest(right)})
        report = measure_pairs(pairs, scenes)
        self.assertEqual(len(report["pairs"]), 480)
        self.assertAlmostEqual(report["pairs"][0]["meanCoverage"], 5 / 32)
        self.assertAlmostEqual(report["pairs"][0]["soilieMinusBaselineCoverage"], 3 / 16)
        with self.assertRaisesRegex(ValueError, "Incomplete"):
            measure_pairs(pairs[:2], scenes)
        with self.assertRaisesRegex(ValueError, "Repeated"):
            measure_pairs([pairs[0], pairs[0]], scenes)
        changed = deepcopy(pairs[0])
        changed["soilieDigest"] = "0" * 64
        with self.assertRaisesRegex(ValueError, "digest mismatch"):
            measure_pairs([changed], scenes)
