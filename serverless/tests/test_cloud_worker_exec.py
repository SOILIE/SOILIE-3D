"""Synthetic process handoff only: no model generation or Blender invocation."""
from pathlib import Path
from types import SimpleNamespace
import json
import tempfile
import unittest
from unittest.mock import patch

from serverless.benchmark import run_batch


class CloudWorkerExecTests(unittest.TestCase):
    def test_exec_releases_sampler_without_changing_renderer_command(self):
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            (work / 'request.json').write_text(json.dumps({'seed': 123}))
            args = SimpleNamespace(work=work, runtime=work, blender='/opt/blender',
                                   blender_threads=1, full=True, support=True, solid_mesh_overlap=True)
            inputs = {'chair': {'coords': [1, 2, 3]}}
            class Handoff(Exception):
                pass
            def execv(program, command):
                self.assertEqual(program, command[0])
                self.assertEqual('/opt/blender', program)
                self.assertEqual(['--full', '--support', '--solid-mesh-overlap'], command[-3:])
                self.assertIn('--seed', command)
                self.assertEqual(json.loads((work / 'input.json').read_text()), inputs)
                metadata = json.loads((work / 'worker.json').read_text())
                self.assertEqual(metadata['selectedObjectCount'], 1)
                self.assertEqual(metadata['alignmentDiagnostics'], [{'fixture': True}])
                self.assertFalse((work / 'capture.json').exists())
                raise Handoff
            with patch('serverless.common.model_runtime.select_model_objects', return_value=['chair']), \
                 patch('serverless.common.model_runtime.generate_model_inputs_with_diagnostics', return_value=(inputs,[{'fixture': True}])), \
                 patch.object(run_batch, 'validate_selection', return_value={'selectedWindowCount': 0}), \
                 patch.object(Path, 'symlink_to'), patch.object(run_batch.os, 'chdir') as chdir, \
                 patch.object(run_batch.os, 'execv', side_effect=execv), \
                 patch.object(run_batch.subprocess, 'run') as child:
                with self.assertRaises(Handoff):
                    run_batch.worker(args, replace_process=True)
                chdir.assert_called_once_with(work)
                child.assert_not_called()
