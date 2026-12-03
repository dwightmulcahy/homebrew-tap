#!/usr/bin/env python3
"""Generate Homebrew formulae for the owner's git-* repos that ship a GITTOOL.yaml.

For each public, non-fork, non-archived repo named git-*:
  1. find the highest stable SemVer tag,
  2. read GITTOOL.yaml at that tag,
  3. pick the source: per-platform release binaries when the manifest declares
     `binary:` (verified against the checksums file), else the release asset named
     like the script (verified the same way), else the tag's source tarball,
  4. write Formula/<repo>.rb if it changed.

Stdlib only. Set GITHUB_TOKEN to raise the API rate limit.
"""
import argparse
import hashlib
import io
import json
import os
import re
import shlex
import sys
import tarfile
import urllib.error
import urllib.request
from pathlib import Path

API = 'https://api.github.com'
ROOT = Path(__file__).resolve().parent.parent
FORMULA_DIR = ROOT / 'Formula'
PYTHON_FORMULA = os.environ.get('PYTHON_FORMULA', 'python@3.14')
# Requirements every supported system already has; never declared as brew deps.
SYSTEM_PROVIDED = {'git', 'bash', 'sh', 'awk', 'sed', 'grep', 'curl', 'tar'}
# GITTOOL.yaml requirement name -> Homebrew formula name, where they differ.
BREW_NAMES = {'python3': PYTHON_FORMULA, 'python': PYTHON_FORMULA}
SEMVER = re.compile(r'^v?(\d+)\.(\d+)\.(\d+)$')
# GITTOOL.yaml platform -> Homebrew OS block; Go-style arch -> Homebrew CPU block.
OS_BLOCKS = (('darwin', 'on_macos'), ('linux', 'on_linux'))
ARCH_BLOCKS = (('arm64', 'on_arm'), ('amd64', 'on_intel'))


class SyncError(Exception):
    pass


# --- HTTP ----------------------------------------------------------------------
def http_get(url, accept=None):
    headers = {'User-Agent': 'homebrew-tap-sync'}
    if accept:
        headers['Accept'] = accept
    token = os.environ.get('GITHUB_TOKEN')
    if token and url.startswith(API):
        headers['Authorization'] = f'Bearer {token}'
    request = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(request, timeout=60) as response:
        return response.read(), response.headers


def api(path):
    """GET an API path, following pagination; returns a list or a dict."""
    url = f'{API}/{path.lstrip("/")}'
    items = []
    while url:
        body, headers = http_get(url, 'application/vnd.github+json')
        data = json.loads(body)
        if not isinstance(data, list):
            return data
        items.extend(data)
        match = re.search(r'<([^>]+)>;\s*rel="next"', headers.get('Link', ''))
        url = match.group(1) if match else None
    return items


def api_or_none(path):
    try:
        return api(path)
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return None
        raise


# --- GITTOOL.yaml (flat subset) -----------------------------------------------
def parse_manifest(text):
    """Return {key: [values...]} for 'key: value' lines; '#' comments allowed."""
    raw_keys = {'install', 'uninstall', 'check', 'test'}
    result = {}
    for line in text.splitlines():
        if line.lstrip().startswith('#') or ':' not in line:
            continue
        key, value = line.split(':', 1)
        key = key.strip()
        value = value.strip()
        if key not in raw_keys:
            value = re.sub(r'\s+#.*$', '', value)
        if len(value) >= 2 and value[0] == value[-1] and value[0] in '"\'':
            value = value[1:-1]
        if value:
            result.setdefault(key, []).append(value)
    return result


def first(manifest, key, default=''):
    return manifest.get(key, [default])[0]


def split_list(value):
    return [item.strip() for item in value.split(',') if item.strip()]


def validate(manifest):
    if first(manifest, 'schema') != '1':
        raise SyncError('unsupported or missing schema')
    if not re.fullmatch(r'[a-z0-9][a-z0-9-]*', first(manifest, 'name')):
        raise SyncError('invalid name')
    for key in ('script', 'man'):
        path = first(manifest, key)
        if path.startswith('/') or '..' in path.split('/'):
            raise SyncError(f'invalid {key} path')
    if not first(manifest, 'script'):
        raise SyncError('missing script')
    binary = first(manifest, 'binary')
    if binary:
        if not re.fullmatch(r'[A-Za-z0-9._-]*\{os\}[A-Za-z0-9._-]*\{arch\}[A-Za-z0-9._-]*', binary):
            raise SyncError('binary must be an asset name containing {os} then {arch}')
        if not first(manifest, 'checksums'):
            raise SyncError('binary requires checksums')


# --- Ruby rendering ---------------------------------------------------------------
def class_name(formula):
    """Port of Homebrew's Formulary.class_s."""
    name = formula[:1].upper() + formula[1:].lower()
    name = re.sub(r'[-_.\s]([a-zA-Z0-9])', lambda m: m.group(1).upper(), name)
    name = name.replace('+', 'x')
    return re.sub(r'(.)@(\d)', r'\1AT\2', name, count=1)


def rb(value):
    escaped = value.replace('\\', '\\\\').replace('"', '\\"').replace('#{', '\\#{')
    return f'"{escaped}"'


def brew_desc(text, formula):
    desc = text.strip().rstrip('.')
    desc = re.sub(r'^(an?|the)\s+', '', desc, flags=re.IGNORECASE)
    desc = desc[:1].upper() + desc[1:]
    if not desc:
        raise SyncError('missing description')
    if len(desc) > 80:
        raise SyncError('description longer than 80 characters')
    if desc.lower().startswith(formula.lower()):
        raise SyncError('description must not start with the formula name')
    return desc


def render(info):
    lines = [
        f'# Generated by scripts/sync_formulae.py from {info["repo"]}@{info["tag"]} GITTOOL.yaml.',
        '# Do not edit by hand: changes are overwritten on the next sync.',
        f'class {class_name(info["formula"])} < Formula',
    ]
    if info['python_shebang']:
        lines.append('  include Language::Python::Shebang')
        lines.append('')
    lines += [
        f'  desc {rb(info["desc"])}',
        f'  homepage {rb(info["homepage"])}',
    ]
    binaries = info.get('binaries')
    if not binaries:
        lines.append(f'  url {rb(info["url"])}')
        lines.append(f'  sha256 {rb(info["sha256"])}')
    if info['license']:
        lines.append(f'  license {rb(info["license"])}')
    lines.append('')
    lines.append('  livecheck do')
    lines.append('    url :stable')
    lines.append('    strategy :github_latest' if info['from_release'] else '    regex(/^v?(\\d+(?:\\.\\d+)+)$/i)')
    lines.append('  end')
    if info['platform'] or info['deps']:
        lines.append('')
    if info['platform']:
        lines.append(f'  depends_on :{info["platform"]}')
    lines += [f'  depends_on {rb(dep)}' for dep in info['deps']]
    for os_name, os_block in OS_BLOCKS if binaries else ():
        if not any(key[0] == os_name for key in binaries):
            continue
        lines += ['', f'  {os_block} do']
        for arch, arch_block in ARCH_BLOCKS:
            url, sha = binaries[(os_name, arch)]
            lines += [f'    {arch_block} do', f'      url {rb(url)}', f'      sha256 {rb(sha)}', '    end']
        lines.append('  end')
    lines += ['', '  def install']
    if binaries:
        pattern = info['binary'].replace('{os}', '#{os}').replace('{arch}', '#{arch}')
        lines.append('    os = OS.mac? ? "darwin" : "linux"')
        lines.append('    arch = Hardware::CPU.arm? ? "arm64" : "amd64"')
        lines.append(f'    bin.install "{pattern}" => {rb(info["command"])}')
    elif info['script_path'] == info['command']:
        lines.append(f'    bin.install {rb(info["script_path"])}')
    else:
        lines.append(f'    bin.install {rb(info["script_path"])} => {rb(info["command"])}')
    if info['python_shebang']:
        lines.append(f'    rewrite_shebang detected_python_shebang, bin/{rb(info["command"])}')
    if info['man_path']:
        lines.append(f'    man1.install {rb(info["man_path"])} => {rb(info["command"] + ".1")}')
    lines += ['  end', '', '  test do']
    test = info['test']
    if test == ['--version']:
        lines.append(f'    assert_match version.to_s, shell_output("#{{bin}}/{info["command"]} --version")')
    else:
        args = ', '.join(rb(arg) for arg in test)
        lines.append(f'    system bin/{rb(info["command"])}' + (f', {args}' if args else ''))
    lines += ['  end', 'end', '']
    return '\n'.join(lines)


# --- discovery ----------------------------------------------------------------------
def latest_tag(full_name):
    tags = [t['name'] for t in api(f'repos/{full_name}/tags?per_page=100') if SEMVER.match(t['name'])]
    return max(tags, key=lambda t: tuple(int(p) for p in SEMVER.match(t).groups()), default=None)


def tool_info(repo):
    full_name, tag = repo['full_name'], latest_tag(repo['full_name'])
    if not tag:
        raise SyncError('no stable SemVer tag')
    try:
        text, _ = http_get(f'https://raw.githubusercontent.com/{full_name}/{tag}/GITTOOL.yaml')
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return None
        raise
    manifest = parse_manifest(text.decode())
    validate(manifest)

    formula = repo['name']
    command = 'git-' + first(manifest, 'name')
    script = first(manifest, 'script')
    man = first(manifest, 'man')
    if manifest.get('install') or manifest.get('uninstall'):
        print(f'  warning: {full_name}: install/uninstall commands are not supported by Homebrew; ignored',
              file=sys.stderr)

    platforms = set(split_list(first(manifest, 'platforms'))) or {'linux', 'darwin'}
    if not platforms & {'linux', 'darwin'}:
        raise SyncError('no supported platforms (linux, darwin)')
    platform = None if {'linux', 'darwin'} <= platforms else ('macos' if 'darwin' in platforms else 'linux')

    # Source: per-platform binaries, else release asset named like the script, else the tag tarball.
    release = api_or_none(f'repos/{full_name}/releases/tags/{tag}')
    assets = {a['name']: a['browser_download_url'] for a in (release or {}).get('assets', [])}
    sums_name = first(manifest, 'checksums')

    def checksums():
        if sums_name not in assets:
            raise SyncError(f'{sums_name} not attached to release {tag}')
        sums, _ = http_get(assets[sums_name])
        return {parts[1].lstrip('*'): parts[0] for parts in
                (line.split() for line in sums.decode().splitlines()) if len(parts) == 2}

    binary, binaries = first(manifest, 'binary'), None
    asset_url = assets.get(script.rsplit('/', 1)[-1])
    if binary:
        if man:
            raise SyncError('binary and man cannot be combined')
        expected, binaries = checksums(), {}
        for os_name, _ in OS_BLOCKS:
            if os_name not in platforms:
                continue
            for arch, _ in ARCH_BLOCKS:
                name = binary.replace('{os}', os_name).replace('{arch}', arch)
                if name not in assets:
                    raise SyncError(f'binary {name} not attached to release {tag}')
                data, _ = http_get(assets[name])
                sha = hashlib.sha256(data).hexdigest()
                if expected.get(name) != sha:
                    raise SyncError(f'binary {name} does not match {sums_name}')
                binaries[(os_name, arch)] = (assets[name], sha)
        url = sha = None
        script_path, head, from_release = None, b'', True
    elif asset_url and not man:
        data, _ = http_get(asset_url)
        sha = hashlib.sha256(data).hexdigest()
        if sums_name and checksums().get(script.rsplit('/', 1)[-1]) != sha:
            raise SyncError(f'release asset does not match {sums_name}')
        url, script_path, head, from_release = asset_url, script.rsplit('/', 1)[-1], data[:200], True
    else:
        url = f'https://github.com/{full_name}/archive/refs/tags/{tag}.tar.gz'
        data, _ = http_get(url)
        sha = hashlib.sha256(data).hexdigest()
        with tarfile.open(fileobj=io.BytesIO(data)) as archive:
            members = {m.name.split('/', 1)[1]: m for m in archive.getmembers() if '/' in m.name}
            if script not in members:
                raise SyncError(f'script {script} not found in {tag} archive')
            if man and man not in members:
                raise SyncError(f'man page {man} not found in {tag} archive')
            head = archive.extractfile(members[script]).read(200)
        script_path, from_release = script, False

    is_python = head.startswith(b'#!') and b'python' in head.split(b'\n', 1)[0]

    # Dependencies: explicit `brew:` key wins, else derived from `requires:`.
    if 'brew' in manifest:
        deps = split_list(first(manifest, 'brew'))
    else:
        deps = []
        for req in split_list(first(manifest, 'requires')):
            name = re.split(r'[<>=]', req, maxsplit=1)[0].strip()
            if name not in SYSTEM_PROVIDED:
                deps.append(BREW_NAMES.get(name, name))
    if is_python and not any(d.startswith('python@') for d in deps):
        deps.append(PYTHON_FORMULA)
    deps = sorted(dict.fromkeys(deps))

    license_id = (repo.get('license') or {}).get('spdx_id')
    return {
        'repo': full_name, 'tag': tag, 'formula': formula, 'command': command,
        'desc': brew_desc(first(manifest, 'description') or repo.get('description') or '', formula),
        'homepage': repo['html_url'], 'url': url, 'sha256': sha,
        'license': license_id if license_id and license_id != 'NOASSERTION' else None,
        'from_release': from_release, 'deps': deps,
        'binary': binary or None, 'binaries': binaries,
        'platform': platform, 'script_path': script_path, 'man_path': man or None,
        'python_shebang': is_python and any(d.startswith('python@') for d in deps),
        'test': shlex.split(first(manifest, 'test', '--help')),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--owner', default=os.environ.get('TAP_OWNER', 'dwightmulcahy'))
    parser.add_argument('--only', nargs='*', help='limit to these repo names')
    parser.add_argument('--check', action='store_true', help='exit 1 if any formula would change; write nothing')
    parser.add_argument('--github-output', help='append changed=<names> to this file')
    args = parser.parse_args()

    repos = [r for r in api(f'users/{args.owner}/repos?per_page=100&type=owner')
             if r['name'].startswith('git-') and not r['fork'] and not r['archived']
             and (not args.only or r['name'] in args.only)]
    FORMULA_DIR.mkdir(exist_ok=True)
    changed, failed = [], 0
    for repo in sorted(repos, key=lambda r: r['name']):
        try:
            info = tool_info(repo)
        except (SyncError, urllib.error.URLError, tarfile.TarError) as exc:
            print(f'  error: {repo["full_name"]}: {exc}', file=sys.stderr)
            failed += 1
            continue
        if info is None:
            print(f'  skip: {repo["full_name"]}: no GITTOOL.yaml at latest tag', file=sys.stderr)
            continue
        path = FORMULA_DIR / f'{info["formula"]}.rb'
        content = render(info)
        if path.exists() and path.read_text() == content:
            print(f'  ok: {info["formula"]} {info["tag"]}', file=sys.stderr)
            continue
        changed.append(info['formula'])
        print(f'  {"would update" if args.check else "updated"}: {info["formula"]} {info["tag"]}', file=sys.stderr)
        if not args.check:
            path.write_text(content)

    if args.github_output:
        with open(args.github_output, 'a') as out:
            out.write(f'changed={" ".join(changed)}\n')
    print(' '.join(changed))
    if failed:
        return 2
    return 1 if args.check and changed else 0


if __name__ == '__main__':
    sys.exit(main())
