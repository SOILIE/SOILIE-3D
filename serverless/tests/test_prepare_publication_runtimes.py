import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from serverless.benchmark.prepare_publication_runtimes import build


def digest(data):
    return hashlib.sha256(data).hexdigest()


class RuntimeBuilderTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.base = self.root / 'base'
        for name in ('assets', 'data', 'modules', '.codex/runtime'):
            (self.base / name).mkdir(parents=True)
        self.files = {'modules/render.py': b'original', 'assets/chair.obj': b'mesh',
                      'data/objects.csv': b'data', 'suggested_setup.blend': b'setup'}
        for name, data in self.files.items():
            (self.base / name).write_bytes(data)
        receipt = self.base / '.codex/runtime/model-provenance.json'
        receipt.write_bytes(b'local-receipt')
        snapshot = {'version': '4', 'sourceCommit': 'abc',
                    'provenanceSha256': digest(receipt.read_bytes()),
                    'files': {name: digest(data) for name, data in self.files.items()}}
        self.export = self.root / 'manifest.json'
        self.export.write_text(json.dumps({'sources': [
            {'segment': name, 'configuration': {'runtimeSnapshot': snapshot}}
            for name in ('local', 'lambda-original', 'lambda-repaired')]}))
        self.corrected = self.root / 'render.py'
        self.corrected.write_bytes(b'corrected')
        self.blender = self.root / 'blender'
        self.blender.write_bytes(b'blender')
        self.python = self.root / 'python'
        self.python.write_bytes(b'python')
        self.state = self.root / 'state'

    def build(self):
        return build(self.root, self.state, self.base, self.export, self.blender, self.python,
                     self.corrected, 'test', export_sha=digest(self.export.read_bytes()),
                     corrected_sha=digest(b'corrected'), original_sha=digest(b'original'),
                     blender_sha=digest(b'blender'))

    def test_build_and_preserve_existing_map(self):
        config = self.build()
        self.assertEqual(len(config['runtimes']), 8)
        for name, item in config['runtimes'].items():
            receipt = json.loads(Path(item['receipt']).read_text())
            wanted = b'corrected' if name.endswith('/corrected') else b'original'
            self.assertEqual(receipt['files']['modules/render.py']['sha256'], digest(wanted))
            self.assertEqual(digest(Path(item['preflight']).read_bytes()), item['preflightSha256'])
            self.assertTrue((Path(item['runtime']) / 'assets').is_symlink())
        before = (self.state / 'runtimes.json').read_bytes()
        with self.assertRaises(FileExistsError):
            self.build()
        self.assertEqual((self.state / 'runtimes.json').read_bytes(), before)

    def test_reject_changed_shared_asset(self):
        self.state.mkdir()
        unrelated = self.state / 'other-agent.txt'
        unrelated.write_text('keep')
        (self.base / 'assets/chair.obj').write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError, 'runtime differs'):
            self.build()
        self.assertFalse((self.state / 'runtimes.json').exists())
        self.assertEqual([p.name for p in self.state.iterdir()], ['other-agent.txt'])
        (self.base / 'assets/chair.obj').write_bytes(b'mesh')
        self.assertEqual(len(self.build()['runtimes']), 8)
        self.assertEqual(unrelated.read_text(), 'keep')

    def test_venv_python_path_is_preserved(self):
        interpreter = self.root / 'venv-python'
        interpreter.symlink_to(self.python)
        self.python = interpreter
        config = self.build()
        self.assertEqual(config['python'], str(interpreter))
