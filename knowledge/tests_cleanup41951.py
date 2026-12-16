import subprocess
from unittest.mock import Mock, patch
from django.test import SimpleTestCase
from .deep4195 import _workspace, _stop_worker


class Cleanup(SimpleTestCase):
    def test_eof_before_wait(self):
        proc = Mock()
        proc.wait.side_effect = lambda timeout: proc.stdin.close.assert_called_once()
        _stop_worker(proc)
        proc.kill.assert_not_called()
        proc.stdout.close.assert_called_once()

    def test_timeout(self):
        proc = Mock()
        proc.wait.side_effect = [subprocess.TimeoutExpired('python', 15), 0]
        _stop_worker(proc)
        proc.kill.assert_called_once()
        self.assertEqual(proc.wait.call_count, 2)

    def test_broken_pipe(self):
        proc = Mock()
        proc.stdin.close.side_effect = BrokenPipeError()
        _stop_worker(proc)
        proc.wait.assert_called_once()
        proc.stdout.close.assert_called_once()

    @patch('knowledge.deep4195.tempfile.mkdtemp', return_value='test-dir')
    @patch('knowledge.deep4195.time.sleep')
    @patch('knowledge.deep4195.shutil.rmtree')
    def test_transient_lock(self, remove, sleep, create):
        lock = PermissionError()
        lock.winerror = 32
        remove.side_effect = [lock, PermissionError(), None]
        with _workspace() as folder:
            self.assertEqual(folder,'test-dir')
        self.assertEqual(remove.call_count,3)

    @patch('knowledge.deep4195.tempfile.mkdtemp', return_value='test-dir')
    @patch('knowledge.deep4195.time.sleep')
    @patch('knowledge.deep4195.shutil.rmtree', side_effect=PermissionError())
    def test_lock_does_not_hide_primary_error(self, remove, sleep, create):
        with self.assertLogs('knowledge.deep4195', level='WARNING'), self.assertRaisesRegex(ValueError,'original'):
            with _workspace():
                raise ValueError('original')
        self.assertEqual(remove.call_count,6)

    @patch('knowledge.deep4195.tempfile.mkdtemp', return_value='test-dir')
    @patch('knowledge.deep4195.time.sleep')
    @patch('knowledge.deep4195.shutil.rmtree', side_effect=PermissionError())
    def test_persistent_lock(self, remove, sleep, create):
        with self.assertLogs('knowledge.deep4195',level='WARNING') as logs:
            with _workspace():
                pass
        self.assertIn('test-dir',logs.output[0])
