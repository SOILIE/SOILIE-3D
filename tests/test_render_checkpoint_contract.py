import json,random
from unittest import TestCase
from serverless.benchmark.render_checkpoint import as_tuple,canonical_hash,layout_evidence

class NativeCheckpointContractTests(TestCase):
    def test_rng_survives_json_and_preserves_animation_shuffle(self):
        original=random.Random(123);original.random()
        state=json.loads(json.dumps(original.getstate()))
        resumed=random.Random();resumed.setstate(as_tuple(state))
        items=list("abcdefghi");expected=items.copy()
        original.shuffle(expected);resumed.shuffle(items)
        self.assertEqual(expected,items)
    def test_geometry_binding_ignores_observation_only_fields(self):
        stage={"units":"m","room":{"polygon":[[0,0],[1,0],[1,1],[0,1]]},"objects":[{"id":"chair","corners":[[0,0,0]],"support":{"gap":0}}]}
        original=canonical_hash(layout_evidence(stage))
        stage["objects"][0]["support"]={"gap":1}
        self.assertEqual(original,canonical_hash(layout_evidence(stage)))
        stage["objects"][0]["corners"]=[[0.1,0,0]]
        self.assertNotEqual(original,canonical_hash(layout_evidence(stage)))
