"""Offline tests for scripts/sync_formulae.py: run with `python3 -m unittest discover tests`.

`python3 tests/test_sync_formulae.py --sample` prints a generated per-platform binary
formula so CI can run `brew style` and `brew audit` on it without a real release.
"""
import hashlib
import sys
import importlib.util
import unittest
from pathlib import Path
from unittest import mock

spec = importlib.util.spec_from_file_location('sync', Path(__file__).resolve().parent.parent / 'scripts' / 'sync_formulae.py')
sync = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sync)

REPO = {'full_name': 'o/git-demo', 'name': 'git-demo', 'html_url': 'https://github.com/o/git-demo',
        'license': {'spdx_id': 'MIT'}, 'description': ''}
DL = 'https://github.com/o/git-demo/releases/download/v1.2.3/'
SCRIPT = b'#!/usr/bin/env python3\nprint()\n'


def fake(manifest, files, sums=None):
    """Patch network access with a release holding `files` (name -> bytes)."""
    if sums is None:
        sums = ''.join(f'{hashlib.sha256(data).hexdigest()}  {name}\n' for name, data in files.items())
    files = dict(files, SHA256SUMS=sums.encode())
    urls = {DL + name: data for name, data in files.items()}
    urls['https://raw.githubusercontent.com/o/git-demo/v1.2.3/GITTOOL.yaml'] = manifest.encode()

    def api(path):
        if path.startswith('repos/o/git-demo/tags'):
            return [{'name': 'v1.2.3'}, {'name': 'v1.2.0'}]
        return {'assets': [{'name': n, 'browser_download_url': DL + n} for n in files]}
    return mock.patch.multiple(sync, api=api, api_or_none=api, http_get=lambda url, accept=None: (urls[url], {}))


BASE = 'schema: 1\nname: demo\ndescription: Demo tool\nscript: git-demo\nchecksums: SHA256SUMS\n'
BINARIES = {f'git-demo-{o}-{a}': f'{o}/{a}'.encode() for o in ('linux', 'darwin') for a in ('amd64', 'arm64')}


class ScriptAsset(unittest.TestCase):
    def test_python_script_formula_unchanged(self):
        with fake(BASE + 'requires: git, python3>=3.10, gh\n', {'git-demo': SCRIPT}):
            info = sync.tool_info(REPO)
        text = sync.render(info)
        self.assertIsNone(info['binaries'])
        self.assertIn(f'  url "{DL}git-demo"', text)
        self.assertIn('rewrite_shebang detected_python_shebang', text)
        self.assertIn('depends_on "python@', text)

    def test_script_checksum_mismatch(self):
        with fake(BASE, {'git-demo': SCRIPT}, sums='0' * 64 + '  git-demo\n'):
            with self.assertRaisesRegex(sync.SyncError, 'does not match'):
                sync.tool_info(REPO)


class PlatformBinaries(unittest.TestCase):
    manifest = BASE + 'binary: git-demo-{os}-{arch}\nrequires: git, gh\ntest: --version\n'

    def test_binary_formula(self):
        with fake(self.manifest, dict(BINARIES, **{'git-demo': SCRIPT})):
            info = sync.tool_info(REPO)
        text = sync.render(info)
        self.assertEqual(info['deps'], ['gh'])
        self.assertNotIn('python', text.lower())
        self.assertNotIn('\n  url ', text)
        for o, block in (('darwin', 'on_macos'), ('linux', 'on_linux')):
            self.assertIn(f'  {block} do\n    on_arm do\n      url "{DL}git-demo-{o}-arm64"', text)
            sha = hashlib.sha256(f'{o}/amd64'.encode()).hexdigest()
            self.assertIn(f'    on_intel do\n      url "{DL}git-demo-{o}-amd64"\n      sha256 "{sha}"', text)
        self.assertIn('    bin.install "git-demo-#{os}-#{arch}" => "git-demo"', text)
        self.assertIn('strategy :github_latest', text)
        self.assertIn('shell_output("#{bin}/git-demo --version")', text)

    def test_single_platform(self):
        files = {k: v for k, v in BINARIES.items() if 'darwin' in k}
        with fake(self.manifest + 'platforms: darwin\n', files):
            text = sync.render(sync.tool_info(REPO))
        self.assertIn('on_macos do', text)
        self.assertNotIn('on_linux do', text)
        self.assertIn('depends_on :macos', text)

    def test_missing_binary(self):
        files = dict(BINARIES)
        del files['git-demo-linux-arm64']
        with fake(self.manifest, files):
            with self.assertRaisesRegex(sync.SyncError, 'git-demo-linux-arm64 not attached'):
                sync.tool_info(REPO)

    def test_binary_checksum_mismatch(self):
        sums = ''.join(f'{"0" * 64}  {name}\n' for name in BINARIES)
        with fake(self.manifest, BINARIES, sums=sums):
            with self.assertRaisesRegex(sync.SyncError, 'does not match'):
                sync.tool_info(REPO)

    def test_manifest_validation(self):
        for extra, error in (('binary: git-demo\n', 'contain'), ('binary: ../{os}-{arch}\n', 'contain'),
                             ('binary: x-{arch}-{os}\n', 'contain')):
            with self.subTest(extra=extra), self.assertRaisesRegex(sync.SyncError, error):
                sync.validate(sync.parse_manifest(BASE + extra))
        no_sums = BASE.replace('checksums: SHA256SUMS\n', '') + 'binary: x-{os}-{arch}\n'
        with self.assertRaisesRegex(sync.SyncError, 'requires checksums'):
            sync.validate(sync.parse_manifest(no_sums))

    def test_binary_with_man_rejected(self):
        with fake(self.manifest + 'man: docs/x.1\n', BINARIES):
            with self.assertRaisesRegex(sync.SyncError, 'man'):
                sync.tool_info(REPO)


if __name__ == '__main__':
    if sys.argv[1:] == ['--sample']:
        with fake(PlatformBinaries.manifest, BINARIES):
            sys.stdout.write(sync.render(sync.tool_info(REPO)))
    else:
        unittest.main()
