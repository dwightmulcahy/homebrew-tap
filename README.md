# dwightmulcahy/homebrew-tap

Homebrew formulae for [dwightmulcahy](https://github.com/dwightmulcahy)'s `git-*` commands. Works on macOS and on Linux with Homebrew.

```sh
brew tap dwightmulcahy/tap
brew install git-unreleased git-suggest-version
```

Or in one step: `brew install dwightmulcahy/tap/git-unreleased`.

Homebrew installs each tool's dependencies (for example `gh` and Python for `git-unreleased`). Update and remove tools the usual way: `brew upgrade`, `brew uninstall`.

| Formula | Command | Description |
|---|---|---|
| `git-suggest-version` | `git suggest-version` | Suggest the next SemVer tag from Conventional Commits |
| `git-unreleased` | `git unreleased` | Report commits ahead of the latest GitHub release or semver tag (run `gh auth login` first) |

## How formulae are maintained

Formulae are generated, not hand-written. [`scripts/sync_formulae.py`](scripts/sync_formulae.py) runs every 24 hours (08:23 UTC), or on demand from the **Sync formulae** workflow. Each run:

1. Lists the owner's public repos named `git-*`, skipping forks and archived repos.
2. Finds each repo's highest stable SemVer tag and reads `GITTOOL.yaml` at that tag. Repos without the file are skipped.
3. If the manifest declares `binary`, uses the release's per-platform binaries (macOS and Linux, Intel and ARM), each checked against the `checksums` file. Otherwise it uses the release asset with the script's name if the release has one, checked the same way, or else the tag's source tarball.
4. Writes `Formula/<repo>.rb`, runs `brew style`, `audit`, `install` and `test` on macOS and Linux, and commits only if everything passes.

### Publishing a new tool or version

Add a `GITTOOL.yaml` to the tool's repo root, then push a SemVer tag. The next sync picks it up.

```yaml
schema: 1
name: unreleased                  # installed as git-unreleased → `git unreleased`
description: Report commits ahead of the latest GitHub release   # brew desc: ≤80 chars, no trailing period
script: git-unreleased            # path in the repo (or name of the release asset)
requires: git, python3>=3.10, gh  # mapped to brew deps; git/bash/sh are assumed present
checksums: SHA256SUMS             # optional release asset used to verify the script
                                  # (required with `binary`)
binary: git-unreleased-{os}-{arch} # optional prebuilt release assets; {os} is darwin/linux,
                                  # {arch} is amd64/arm64; replaces `script` for Homebrew
platforms: linux, darwin          # optional; one value adds `depends_on :macos` / `:linux`
man: docs/git-unreleased.1        # optional man page (forces the source tarball)
brew: gh, python@3.14             # optional: exact brew deps, overriding `requires`
test: --version                   # optional: args for `brew test` (default --help);
                                  # `--version` asserts the formula version is printed
```

Rules:
- One `key: value` per line, no nesting. `#` starts a comment.
- With `binary`, every declared platform must have both an `amd64` and an `arm64` asset in the release, or the sync fails and keeps the previous formula. `script` stays required for other installers. `binary` cannot be combined with `man`.
- A Python script (one with a `python` shebang) gets a `python@3.x` dependency, and the installed copy's shebang is pointed at that Python.
- `install`/`uninstall` keys are ignored, because Homebrew formulae can't run arbitrary setup commands.

### Releasing immediately instead of waiting for the schedule

A tool's release workflow can trigger a sync right after it publishes:

```yaml
- run: gh api repos/dwightmulcahy/homebrew-tap/dispatches -f event_type=tool-released
  env:
    GH_TOKEN: ${{ secrets.TAP_DISPATCH_TOKEN }} # fine-grained PAT: homebrew-tap, Contents: read & write
```

### Local use

```sh
python3 scripts/sync_formulae.py            # regenerate (GITHUB_TOKEN optional)
python3 scripts/sync_formulae.py --check    # exit 1 if anything is out of date
python3 -m unittest discover tests          # offline generator tests
scripts/test_formulae.sh [formula...]       # style, audit, install, test
```
