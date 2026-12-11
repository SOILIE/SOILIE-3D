"""Offline launcher boundaries and forwarding; never invokes a real reviewer."""
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from scripts import review_controls, watch_local_progress


class ReviewControlsTests(unittest.TestCase):
    def setUp(self):
        scratch = review_controls.ROOT / '.codex'
        scratch.mkdir(parents=True, exist_ok=True)
        self.temp = tempfile.TemporaryDirectory(prefix='launcher-test-', dir=scratch)
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        private = self.root / '.codex'
        private.mkdir()
        self.receipt = private / 'receipt with spaces.json'
        self.receipt.write_text(json.dumps({'owner': 'fixture-owner', 'protocolSha256': 'a' * 64,
            'watchIndex': {'key': 'fixture/index.json', 'sha256': 'b' * 64}}))
        self.selector = private / 'selector.json'
        self.credentials = private / 'credentials with spaces.json'
        self.credentials.write_text('{}')
        self.write_selector()

    def write_selector(self, **overrides):
        document = {'schemaVersion': 1, 'receiptPath': '.codex/receipt with spaces.json',
                    'receiptSha256': hashlib.sha256(self.receipt.read_bytes()).hexdigest()}
        document.update(overrides)
        self.selector.write_text(json.dumps(document))

    def call(self, control, *extra):
        # Patch only the repository boundary; subprocess is mocked separately.
        with patch.object(review_controls, 'ROOT', self.root):
            original = review_controls.load_receipt
            with patch.object(review_controls, 'load_receipt',
                              side_effect=lambda path: original(path, self.root)):
                return review_controls.main([control, '--selector', str(self.selector),
                    '--credentials', str(self.credentials), *extra])

    def test_checksum_and_private_boundary_are_enforced(self):
        for fields in ({'receiptSha256': 'c' * 64}, {'receiptPath': '../outside.json'},
                       {'schemaVersion': True}, {'receiptPath': '.codex\\receipt.json'}):
            self.write_selector(**fields)
            with self.assertRaises(ValueError):
                review_controls.load_receipt(self.selector, self.root)

    def test_selector_cannot_live_outside_private_folder(self):
        outside = self.root / 'selector.json'
        outside.write_bytes(self.selector.read_bytes())
        with self.assertRaises(ValueError):
            review_controls.load_receipt(outside, self.root)

    def test_check_never_starts_a_process(self):
        with patch.object(review_controls.subprocess, 'call') as launch, patch('sys.stdout', new=io.StringIO()):
            for control in ('browse', 'watch'):
                self.assertEqual(0, self.call(control, '--check'))
            launch.assert_not_called()

    def test_browse_forwards_pinned_receipt_and_spaces_without_shell(self):
        with patch.object(review_controls.subprocess, 'call', return_value=7) as launch:
            self.assertEqual(7, self.call('browse', '--no-open'))
        args, = launch.call_args.args
        self.assertIn('serverless.cloud_benchmark.review_gallery', args)
        self.assertEqual(str(self.receipt), args[args.index('--receipt') + 1])
        self.assertEqual(str(self.credentials), args[args.index('--credentials') + 1])
        self.assertIn('--no-open', args)
        self.assertEqual({'cwd': self.root}, launch.call_args.kwargs)

    def test_watch_forwards_exact_pins_and_once(self):
        with patch.object(review_controls.subprocess, 'call', return_value=0) as launch:
            self.assertEqual(0, self.call('watch', '--once', '--poll-seconds', '30'))
        args, = launch.call_args.args
        self.assertIn('serverless.cloud_benchmark.watch_review', args)
        for flag, value in (('--owner', 'fixture-owner'), ('--protocol-sha256', 'a' * 64),
                            ('--index-key', 'fixture/index.json'), ('--index-sha256', 'b' * 64),
                            ('--poll-seconds', '30.0')):
            self.assertEqual(value, args[args.index(flag) + 1])
        self.assertIn('--once', args)

    def test_watch_wrappers_route_through_shared_method_runners(self):
        powershell = (review_controls.ROOT / 'scripts/Watch-Reviews.ps1').read_text()
        bash = (review_controls.ROOT / 'scripts/Watch-Reviews.sh').read_text()
        self.assertIn("'run-method.ps1'", powershell)
        self.assertIn("'serverless.cloud_benchmark.review_dashboard'", powershell)
        for option in ('--selector', '--poll-seconds', '--credentials', '--once', '--check'):
            self.assertIn(option, powershell)
        self.assertIn('run-method.sh', bash)
        self.assertIn('serverless.cloud_benchmark.review_dashboard', bash)
        self.assertIn('"$@"', bash)

    def test_missing_watch_index_fails_before_launch(self):
        self.receipt.write_text(json.dumps({'owner': 'fixture', 'protocolSha256': 'a' * 64}))
        self.write_selector()
        with patch.object(review_controls.subprocess, 'call') as launch, patch('sys.stderr', new=io.StringIO()):
            self.assertEqual(1, self.call('watch', '--check'))
            launch.assert_not_called()

    def test_symlink_receipt_cannot_escape_private_folder(self):
        external = self.root / 'outside.json'
        external.write_bytes(self.receipt.read_bytes())
        self.receipt.unlink()
        try:
            self.receipt.symlink_to(external)
        except OSError:
            self.skipTest('Creating symlinks is unavailable')
        with self.assertRaises(ValueError):
            review_controls.load_receipt(self.selector, self.root)


class LocalProgressTests(unittest.TestCase):
    def test_six_review_bars_retain_actual_counts(self):
        state = {'state': 'running', 'completed': 25, 'expected': 50, 'dimensions': [
            {'key': key, 'completed': 5, 'expected': 10, 'active': 1}
            for key in watch_local_progress.DIMENSIONS]}
        lines = watch_local_progress.frame('reviews', state, 48)
        bars = [line for line in lines if line.startswith('[')]
        self.assertEqual(6, len(bars))
        self.assertTrue(all(line.count('#') == 23 for line in bars))
        self.assertEqual(6, '\n'.join(lines).count('50.0%'))

    def test_room_dashboard_retains_delivery_and_budget_fields(self):
        state = {'state': 'running', 'completed': 3, 'expected': 6, 'apiAccountedUsd': 2,
                 'apiCapUsd': 8, 'groups': [{'key': 'infinigen', 'completed': 3, 'expected': 6,
                 'rooms': {'bedroom': 2, 'living_room': 1}, 'failed': 1, 'delivered': 3,
                 'retained': 2, 'archived': 3}]}
        text = '\n'.join(watch_local_progress.frame('rooms', state, 48))
        for detail in ('Bedrooms 2 | Living rooms 1', '1 need attention', '3 files delivered',
                       '2 retained pairs', '3/6 rooms archived', 'US$2.00 / US$8.00 cap'):
            self.assertIn(detail, text)


class MethodRunnerTests(unittest.TestCase):
    def setUp(self):
        scratch = review_controls.ROOT / '.codex'
        scratch.mkdir(parents=True, exist_ok=True)
        self.temp = tempfile.TemporaryDirectory(prefix='launcher-test-', dir=scratch)
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name)
        self.vector = ['two words', '', 'embedded"quote', 'trailing\\', '$(not executed)', '--flag=value']
        self.code = 'import json,os,sys; print(json.dumps(dict(args=sys.argv[1:],cwd=os.getcwd())))'
        self.env = {**os.environ, 'SOILIE_PYTHON': sys.executable}

    def verify(self, result):
        self.assertEqual(0, result.returncode, result.stderr)
        output = json.loads(result.stdout)
        self.assertEqual(self.vector, output['args'])
        self.assertEqual(review_controls.ROOT.resolve(), Path(output['cwd']).resolve())

    @unittest.skipIf(os.name == 'nt', 'Native Linux Bash test; WSL is exercised separately')
    def test_bash_runner_forwards_exact_arguments_and_status(self):
        script = review_controls.ROOT / 'scripts/run-method.sh'
        self.verify(subprocess.run(['bash', str(script), '-c', self.code, *self.vector],
            cwd=self.folder, env=self.env, capture_output=True, text=True))
        failure = subprocess.run(['bash', str(script), '-c', 'raise SystemExit(7)'],
            cwd=self.folder, env=self.env, capture_output=True)
        self.assertEqual(7, failure.returncode)

    @unittest.skipUnless(os.name == 'nt', 'Native Windows PowerShell test')
    def test_powershell_runners_forward_exact_arguments_and_status(self):
        def quote(value):
            return "'" + value.replace("'", "''") + "'"
        script = review_controls.ROOT / 'scripts/run-method.ps1'
        for host in ('pwsh', 'powershell'):
            if not shutil.which(host):
                continue
            with self.subTest(host=host):
                fixture = self.folder / 'runner fixture.ps1'
                fixture.write_text('$vector = @(' + ','.join(map(quote, self.vector)) + ')\n'
                    + '& ' + quote(str(script)) + ' -c ' + quote(self.code) + ' @vector\n', encoding='utf-8')
                self.verify(subprocess.run([host, '-NoProfile', '-File', str(fixture)],
                    cwd=self.folder, env=self.env, capture_output=True, text=True))
                fixture.write_text('& ' + quote(str(script)) + " -c 'raise SystemExit(7)'\nexit $LASTEXITCODE\n",
                                   encoding='utf-8')
                failure = subprocess.run([host, '-NoProfile', '-File', str(fixture)],
                    cwd=self.folder, env=self.env, capture_output=True)
                self.assertEqual(7, failure.returncode)


if __name__ == '__main__':
    unittest.main()
