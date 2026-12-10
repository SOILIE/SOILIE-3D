import hashlib
import json
from pathlib import Path
import tempfile
import types
import unittest
from unittest.mock import patch

from serverless.benchmark.render_worker import (
    file_identity, prepare_case, parse_render_result, run, verify_preflight, verify_runtime,
)


class RenderWorkerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.request = {'seed': 123, 'mode': 'objects', 'objects': ['chair']}
        self.stages = {name: {'name': name} for name in ('beforeSeparation', 'afterSeparation', 'final')}
        self.case = {'request': self.request, 'selection': ['chair'],
                     'native': {'request': self.request, 'selection': ['chair'],
                                'status': 'complete', 'stages': self.stages}}

    def test_case_rejects_mismatch_and_unattributed_override(self):
        self.assertEqual(prepare_case(self.case), self.stages)
        self.case['selection'] = ['table']
        with self.assertRaisesRegex(ValueError, 'selected objects'):
            prepare_case(self.case)
        self.case['selection'] = ['chair']
        self.case['inputs'] = {}
        with self.assertRaisesRegex(ValueError, 'require identified correction'):
            prepare_case(self.case)

    def test_corrected_final_is_not_forced_to_original_stages(self):
        final = {'final': {'changed': True}}
        self.case.update(correction={'sha256': 'a' * 64}, expectedStages=final, inputs={})
        self.assertEqual(prepare_case(self.case), final)
        self.case['expectedStages'] = {'beforeSeparation': {}}
        with self.assertRaisesRegex(ValueError, 'final snapshot'):
            prepare_case(self.case)

    def test_runtime_verifies_receipt_files_and_blender(self):
        runtime = self.root / 'runtime'
        (runtime / 'modules').mkdir(parents=True)
        module = runtime / 'modules' / 'render.py'
        module.write_bytes(b'frozen')
        blender = self.root / 'blender'
        blender.write_bytes(b'blender')
        digest = lambda b: hashlib.sha256(b).hexdigest()
        receipt = self.root / 'receipt.json'
        receipt.write_text(json.dumps({'files': {'modules/render.py': {
            'bytes': 6, 'sha256': digest(b'frozen')}}}))
        receipt_sha = digest(receipt.read_bytes())
        verify_runtime(runtime, receipt, receipt_sha, blender, digest(b'blender'))
        preflight = self.root / 'preflight.json'
        preflight.write_text(json.dumps({'receiptSha256': receipt_sha,
            'blenderSha256': digest(b'blender'), 'blenderIdentity': file_identity(blender),
            'files': {'modules/render.py': file_identity(module)}}))
        verify_preflight(runtime, receipt, receipt_sha, blender, digest(b'blender'), preflight)
        module.write_bytes(b'change')
        with self.assertRaisesRegex(ValueError, 'changed after preflight'):
            verify_preflight(runtime, receipt, receipt_sha, blender, digest(b'blender'), preflight)
        with self.assertRaisesRegex(ValueError, 'Runtime file checksum'):
            verify_runtime(runtime, receipt, receipt_sha, blender, digest(b'blender'))

    def test_parse_requires_single_successful_json(self):
        self.assertEqual(parse_render_result('Blender output\n{"status":"success","data":[]}\n')['data'], [])
        with self.assertRaisesRegex(ValueError, 'one successful'):
            parse_render_result('{"status":"success"}\n{"status":"success"}')

    def test_hash_seed_fails_before_work_creation(self):
        work = self.root / 'work'
        with patch.dict('os.environ', {'PYTHONHASHSEED': '1'}):
            with self.assertRaisesRegex(ValueError, 'PYTHONHASHSEED'):
                run(self.case, self.root, self.root, 'x', self.root, 'x', work)
        self.assertFalse(work.exists())

    def test_geometry_gate_stops_before_render(self):
        import importlib.util
        import sys

        helper = Path(__file__).resolve().parents[1] / 'benchmark' / 'render_worker_blender.py'
        fake_capture = types.ModuleType('serverless.benchmark.capture_model')
        def snapshot(_inputs, stage):
            return {'units': 'm', 'room': {'floorZ': 1}, 'objects': []}
        fake_capture.snapshot = snapshot
        fake_bpy = types.SimpleNamespace(app=types.SimpleNamespace(version_string='3.6'))
        with patch.dict(sys.modules, {'bpy': fake_bpy, 'serverless.benchmark.capture_model': fake_capture}):
            spec = importlib.util.spec_from_file_location('test_render_worker_blender', helper)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
        expected = self.root / 'expected.json'
        expected.write_text(json.dumps({'final': {'units': 'm', 'room': {'floorZ': 0}, 'objects': []}}))
        inputs = self.root / 'input.json'
        inputs.write_text('{}')
        capture = self.root / 'capture.json'
        rendered = []
        model = types.SimpleNamespace(adjust_overlapping_objects=lambda inputs: None,
                                      finalize_room_placement=lambda inputs: None)
        def visualize(data):
            model.adjust_overlapping_objects(data)
            model.finalize_room_placement(data)
            rendered.append(True)
        model.visualize = visualize
        fake_spec = types.SimpleNamespace(loader=types.SimpleNamespace(exec_module=lambda _: None))
        argv = ['blender', '--', '--input', str(inputs), '--expected', str(expected),
                '--capture', str(capture), '--seed', '1']
        with patch.object(sys, 'argv', argv), \
                patch.object(module.importlib.util, 'spec_from_file_location', return_value=fake_spec), \
                patch.object(module.importlib.util, 'module_from_spec', return_value=model):
            with self.assertRaisesRegex(ValueError, 'Frozen placement differs at final'):
                module.main()
        self.assertEqual(rendered, [])
        self.assertFalse(capture.exists())
