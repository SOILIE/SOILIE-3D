"""Publication-only ownership locks survive an orphaned Blender subprocess."""
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from serverless.benchmark import render_worker as worker


ROOT = Path(__file__).resolve().parents[2]


class PublicationLockLifecycleTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=ROOT / '.codex', prefix='publication-lock-test-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def test_default_subprocess_keeps_normal_descriptor_isolation(self):
        with patch.object(worker.subprocess, 'run') as run:
            worker.run_blender(['blender'], self.root, None)
        self.assertNotIn('pass_fds', run.call_args.kwargs)

    def test_cli_passes_only_explicit_lock_arguments(self):
        case = self.root / 'case.json'
        case.write_text('{}')
        argv = ['worker', '--case', str(case), '--runtime', 'runtime', '--receipt', 'receipt',
                '--blender', 'blender', '--work', 'work', '--receipt-sha256', 'receipt-sha',
                '--blender-sha256', 'blender-sha', '--publication-lock-fd', '7',
                '--publication-lock-fd', '9']
        with patch.object(sys, 'argv', argv), patch.object(worker, 'run', return_value={}) as run, \
                patch('builtins.print'):
            worker.main()
        self.assertEqual(run.call_args.kwargs['publication_lock_fds'], (7, 9))

    def test_closed_or_invalid_descriptor_stops_before_launch(self):
        with patch.object(worker.os, 'name', 'posix'), patch.object(worker.subprocess, 'run') as run:
            with self.assertRaises(ValueError):
                worker.run_blender(['blender'], self.root, None, publication_lock_fds=(1,))
            with self.assertRaises(ValueError):
                worker.run_blender(['blender'], self.root, None, publication_lock_fds=(7, 7))
            with patch.object(worker.os, 'fstat', side_effect=OSError('closed')):
                with self.assertRaises(OSError):
                    worker.run_blender(['blender'], self.root, None, publication_lock_fds=(7,))
        run.assert_not_called()

    @unittest.skipUnless(os.name == 'posix', 'Requires real POSIX flock and descriptor inheritance')
    def test_orphaned_blender_retains_both_controller_locks_but_no_other_fd(self):
        import fcntl

        first, second, unrelated = (self.root / name for name in ('original.lock', 'supplement.lock', 'unrelated'))
        marker = self.root / 'child.json'
        handles = [path.open('a+b') for path in (first, second, unrelated)]
        fds = [handle.fileno() for handle in handles]
        for handle in handles[:2]:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        # This synthetic Blender lives for at most 20 seconds even if a test
        # fails. It reports inherited descriptors before opening its marker.
        child_code = (
            'import json,os,time; from pathlib import Path; '
            'fds={}; '
            '\nfor fd in ' + repr(fds) + ':\n'
            ' try: fds[fd]=os.readlink("/proc/self/fd/"+str(fd))\n'
            ' except OSError: pass\n'
            'Path(' + repr(str(marker)) + ').write_text(json.dumps({"pid":os.getpid(),"fds":fds})); '
            'time.sleep(20)')
        wrapper_code = (
            'import sys; from serverless.benchmark.render_worker import run_blender; '
            'run_blender([sys.executable,"-c",' + repr(child_code) + '],'
            + repr(str(self.root)) + ',None,publication_lock_fds=' + repr(tuple(fds[:2])) + ')')
        wrapper = None
        child_pid = None
        try:
            wrapper = subprocess.Popen([sys.executable, '-B', '-c', wrapper_code], cwd=ROOT,
                                       pass_fds=tuple(fds), stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
            for handle in handles:
                handle.close()
            deadline = time.monotonic() + 10
            while not marker.exists() and wrapper.poll() is None and time.monotonic() < deadline:
                time.sleep(.05)
            self.assertTrue(marker.exists(), 'Synthetic Blender did not start')
            observed = json.loads(marker.read_bytes())
            child_pid = observed['pid']
            self.assertEqual(set(observed['fds']), {str(fd) for fd in fds[:2]})
            wrapper.kill()
            wrapper.wait(timeout=5)
            for path in (first, second):
                with path.open('a+b') as contender:
                    with self.assertRaises(BlockingIOError):
                        fcntl.flock(contender, fcntl.LOCK_EX | fcntl.LOCK_NB)
            os.kill(child_pid, signal.SIGTERM)
            child_pid = None
            deadline = time.monotonic() + 5
            for path in (first, second):
                with path.open('a+b') as contender:
                    while True:
                        try:
                            fcntl.flock(contender, fcntl.LOCK_EX | fcntl.LOCK_NB)
                            break
                        except BlockingIOError:
                            if time.monotonic() >= deadline:
                                raise
                            time.sleep(.05)
        finally:
            for handle in handles:
                handle.close()
            if child_pid is not None:
                try:
                    os.kill(child_pid, signal.SIGTERM)
                except ProcessLookupError:
                    pass
            if wrapper is not None:
                if wrapper.poll() is None:
                    wrapper.kill()
                wrapper.wait(timeout=5)
                wrapper.stderr.close()


if __name__ == '__main__':
    unittest.main()
