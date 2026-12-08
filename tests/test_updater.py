from pathlib import Path
import os
import shutil
import subprocess
import sys
import unittest
import uuid
from unittest.mock import patch

from sullairlink.web.updater import SoftwareUpdater


class SoftwareUpdaterTests(unittest.TestCase):
    def setUp(self):
        self.directory = Path('.tmp').resolve() / f'updater-test-{uuid.uuid4().hex}'
        self.directory.mkdir(parents=True)
        self.root = self.directory / 'checkout'
        self.root.mkdir()
        self._run_git(['init', '--initial-branch=main'], cwd=self.root)
        self._run_git(['config', 'user.email', 'test@example.invalid'], cwd=self.root)
        self._run_git(['config', 'user.name', 'SullairLink Test'], cwd=self.root)
        (self.root / '.gitignore').write_text('data/\n', encoding='utf-8')
        self._write_release_files(self.root, 'initial')
        self._run_git(['add', '.'], cwd=self.root)
        self._run_git(['commit', '-m', 'Initial release'], cwd=self.root)
        self.previous_commit = self._run_git(['rev-parse', 'HEAD'], cwd=self.root).stdout.strip()
        self._write_release_files(self.root, 'updated')
        self._run_git(['add', '.'], cwd=self.root)
        self._run_git(['commit', '-m', 'Updated release'], cwd=self.root)
        self.updated_commit = self._run_git(['rev-parse', 'HEAD'], cwd=self.root).stdout.strip()
        self._run_git(['reset', '--hard', self.previous_commit], cwd=self.root)
        self._run_git(['update-ref', 'refs/remotes/origin/main', self.updated_commit], cwd=self.root)

    def tearDown(self):
        shutil.rmtree(self.directory, ignore_errors=True)

    @staticmethod
    def _write_release_files(root: Path, marker: str):
        (root / 'src' / 'sullairlink' / 'web' / 'dist').mkdir(parents=True, exist_ok=True)
        (root / 'src' / 'sullairlink' / 'web' / 'dist' / 'index.html').write_text(
            f'<html>{marker}</html>', encoding='utf-8'
        )
        (root / 'pyproject.toml').write_text(
            '[build-system]\nrequires = ["setuptools"]\nbuild-backend = "setuptools.build_meta"\n',
            encoding='utf-8',
        )

    @staticmethod
    def _run_git(args: list[str], *, cwd: Path | None = None):
        result = subprocess.run(
            ['git', '-c', 'safe.directory=*', *args], cwd=cwd,
            capture_output=True, text=True, check=False,
        )
        if result.returncode:
            raise AssertionError(result.stderr)
        return result

    def test_failed_install_restores_previous_source_and_package(self):
        with patch.object(SoftwareUpdater, '_start_periodic_checks'):
            updater = SoftwareUpdater(self.root)
        real_run = subprocess.run
        pip_calls = 0

        def run_with_failed_first_install(args, **kwargs):
            nonlocal pip_calls
            if args[:4] == ['git', 'fetch', '--quiet', 'origin']:
                self._run_git(
                    ['update-ref', 'refs/remotes/origin/main', self.updated_commit],
                    cwd=Path(kwargs['cwd']),
                )
                return subprocess.CompletedProcess(args, 0, '', '')
            if args[:4] == [sys.executable, '-m', 'pip', 'install']:
                pip_calls += 1
                if pip_calls == 1:
                    return subprocess.CompletedProcess(args, 1, '', 'simulated install failure')
                return subprocess.CompletedProcess(args, 0, 'restored', '')
            return real_run(args, **kwargs)

        with (
            patch.dict(os.environ, {
                'GIT_CONFIG_COUNT': '1',
                'GIT_CONFIG_KEY_0': 'safe.directory',
                'GIT_CONFIG_VALUE_0': '*',
            }),
            patch('sullairlink.web.updater.subprocess.run', side_effect=run_with_failed_first_install),
        ):
            updater._run_action('install')

        current_commit = self._run_git(['rev-parse', 'HEAD'], cwd=self.root).stdout.strip()
        self.assertEqual(current_commit, self.previous_commit)
        self.assertEqual(pip_calls, 2)
        self.assertEqual(updater.snapshot()['state'], 'error')
        self.assertIn('previous source and Python package were restored', updater.snapshot()['detail'])
        self.assertIn('initial', (self.root / 'src' / 'sullairlink' / 'web' / 'dist' / 'index.html').read_text(encoding='utf-8'))


if __name__ == '__main__':
    unittest.main()
