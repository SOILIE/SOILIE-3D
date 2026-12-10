"""A failed or incomplete Blender check must never look like a passing gate."""
from contextlib import redirect_stderr, redirect_stdout
import io
import json
import os
from pathlib import Path
import socket
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from tests import __main__ as runner
from tests.offline_network import gallery_fixture, offline_network


class TestRunnerTests(unittest.TestCase):
    def test_full_gate_recognizes_only_native_platform_launcher_skips(self):
        self.assertIn('Native Windows PowerShell test', runner.platform_skip_reasons('posix'))
        self.assertNotIn('Native Windows PowerShell test', runner.platform_skip_reasons('nt'))
        self.assertIn('Native Linux Bash test; WSL is exercised separately', runner.platform_skip_reasons('nt'))
        self.assertNotIn('Native Linux Bash test; WSL is exercised separately', runner.platform_skip_reasons('posix'))

    def test_all_gate_accepts_other_os_skip_but_rejects_missing_dependencies(self):
        scratch = runner.ROOT / '.codex/tests'
        scratch.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=scratch) as directory:
            folder = Path(directory)
            blender, database = folder / 'fixture-blender', folder / 'fixture.sqlite3'
            blender.touch()
            database.touch()
            native_skip = ('Native Windows PowerShell test' if os.name == 'posix'
                           else 'Native Linux Bash test; WSL is exercised separately')
            for reason, expected in ((native_skip, 0), ('Required dependency unavailable', 1)):
                with self.subTest(reason=reason):
                    result = SimpleNamespace(testsRun=1, failures=[], errors=[],
                        skipped=[(unittest.FunctionTestCase(lambda: None), reason)], wasSuccessful=lambda: True)
                    with patch.dict(os.environ, {'SOILIE_RUNTIME_DB': str(database)}), \
                         patch.object(runner, 'source_fingerprint', return_value='fixture-source'), \
                         patch.object(runner, 'unit_suite', return_value=unittest.TestSuite()), \
                         patch.object(runner.unittest.TextTestRunner, 'run', return_value=result), \
                         patch.object(runner, 'run_blender', return_value=[{'returnCode': 0}]) as fixtures, \
                         redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                        code = runner.main(['--all', '--blender', str(blender), '--report', str(folder / 'result.json')])
                    self.assertEqual(expected, code)
                    self.assertEqual(expected == 0, json.loads((folder / 'result.json').read_bytes())['passed'])
                    fixtures.assert_called_once()

    def test_timeout_preserves_partial_diagnostics_and_fails(self):
        error = subprocess.TimeoutExpired(["blender"], 5, output=b"asset 42\n", stderr=b"detail\n")
        stdout, stderr = io.StringIO(), io.StringIO()
        with patch.object(runner.subprocess, "run", side_effect=error), \
             redirect_stdout(stdout), redirect_stderr(stderr):
            result, raw = runner.blender_command(["blender"], "assets", 5)
        self.assertEqual(1, result["returnCode"])
        self.assertIn("Timed out", result["error"])
        self.assertEqual("asset 42\n", raw)
        self.assertEqual(raw, result["stdoutTail"])
        self.assertEqual("detail\n", stderr.getvalue())

    def test_launch_failure_is_an_explicit_fixture_failure(self):
        with patch.object(runner.subprocess, "run", side_effect=FileNotFoundError("missing Blender")):
            result, raw = runner.blender_command(["blender"], "collision", 5)
        self.assertEqual("collision", result["fixture"])
        self.assertEqual(1, result["returnCode"])
        self.assertEqual("", raw)

    def test_asset_success_requires_one_complete_receipt(self):
        manifest = json.loads((runner.ROOT / "serverless/runtime-assets.json").read_text())
        count = sum(item["path"].startswith("assets/") and item["path"].endswith(".obj")
                    for item in manifest["files"])
        receipt = json.dumps({"assetSmoke": "passed", "count": count})
        self.assertEqual(count, runner.asset_smoke_receipt("import log\n" + receipt)["count"])
        for output in ("", json.dumps({"assetSmoke": "passed", "count": 0}),
                       json.dumps({"assetSmoke": "passed", "count": count - 1}), receipt + "\n" + receipt):
            with self.subTest(output=output), self.assertRaises(ValueError):
                runner.asset_smoke_receipt(output)


class OfflineNetworkTests(unittest.TestCase):
    def gallery(self):
        from serverless.cloud_benchmark.review_gallery import GalleryServer

        data = Mock()
        data.pairs = []
        server = GalleryServer(data)
        self.addCleanup(server.server_close)
        return server

    def test_only_registered_gallery_endpoint_connects_and_permission_expires(self):
        server = self.gallery()
        address = ('127.0.0.1', server.server_port)
        with offline_network():
            with self.assertRaises(AssertionError):
                socket.create_connection(address)
            with gallery_fixture(server):
                with socket.create_connection(address, timeout=1):
                    pass
                with socket.socket() as connection:
                    connection.settimeout(1)
                    self.assertEqual(0, connection.connect_ex(address))
            with socket.socket() as connection, self.assertRaises(AssertionError):
                connection.connect(address)

    def test_other_loopback_services_external_ips_hostnames_and_udp_stay_blocked(self):
        server = self.gallery()
        with offline_network(), gallery_fixture(server):
            for address in (('127.0.0.1', server.server_port + 1), ('127.0.0.2', server.server_port),
                            ('localhost', server.server_port), ('192.0.2.1', 443), ('::1', server.server_port)):
                with self.subTest(address=address):
                    with self.assertRaises(AssertionError):
                        socket.create_connection(address)
                    with socket.socket() as connection:
                        with self.assertRaises(AssertionError):
                            connection.connect(address)
                        with self.assertRaises(AssertionError):
                            connection.connect_ex(address)
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as connection, self.assertRaises(AssertionError):
                connection.connect(('127.0.0.1', server.server_port))

    def test_closed_listener_and_non_gallery_registration_cannot_open_a_port(self):
        server = self.gallery()
        with offline_network(), gallery_fixture(server):
            address = ('127.0.0.1', server.server_port)
            server.server_close()
            with self.assertRaises(AssertionError):
                socket.create_connection(address)
            with self.assertRaises(ValueError), gallery_fixture(Mock()):
                pass
