# Codex Compact

Unofficial [Codex CLI](https://github.com/openai/codex) builds for Apple Silicon. This fork keeps local compaction tool definitions for prefix cache reuse, asks for no tool calls, and accepts a summary only from the current response. On an invalid response or an explicit tool-parameter rejection, it retries once without tool definitions. If validation still fails, the original conversation is preserved. Remote compaction is unchanged.

## Releases

[Latest build](https://github.com/huwh/codex/releases/latest) · [Daily checks](https://github.com/huwh/codex/actions/workflows/compact.yml)

The default `compact` branch contains the compaction and updater patches, release workflow and synthetic tests. Each `vX.Y.Z-compact.N` tag points at patched source based on the matching `openai/codex` stable tag. `main` is the original fork snapshot. If upstream changes its workflow definitions, the source tag omits the upstream `.github/workflows` directory. The publisher does not install upstream CI workflows or need permission to modify them.

Daily at 01:23 UTC, the workflow checks the latest upstream stable release. It skips published versions, pre-releases and downgrades. Only the latest stable at check time is built. A patch conflict, build error or test failure stops publication. To refresh an existing upstream version after a patch change, bump the `+compact.N` suffix of `VERSION` in `patches/compact-update.patch` and run the workflow on `compact`.

The macOS job restores Cargo registry and Git sources and compiled third-party dependencies using a pinned [rust-cache](https://github.com/Swatinem/rust-cache/tree/d1527c8f67ef9af357290475d4af4b0fab8f12e0) action. It excludes Cargo's bin directory, workspace crates, and the shipped executable. Cached data is shared across compatible builds. Only successful scheduled builds or owner-dispatched runs of the release workflow on `compact` can save it. A no-change check skips the entire build. The job summary reports the number of third-party compiler artifacts Cargo marked fresh and the duration of the Cargo build.

Download the archive and `SHA256SUMS` from the same release. In a new directory run

```sh
grep '  codex-compact-aarch64-apple-darwin.tar.gz$' SHA256SUMS | shasum -a 256 -c -
tar -xzf codex-compact-aarch64-apple-darwin.tar.gz
codesign --verify --strict ./codex-compact
./codex-compact --version
```

The CLI reports `X.Y.Z+compact.N`. The executable is ad-hoc signed and has no Apple notarization. Keep its name and install it separately in a directory you own. Do not replace the official CLI or an app-managed runtime.

## Manual updates

Run `./codex-compact update` to check this fork. The updater downloads the latest small manifest over HTTPS, compares the upstream version and patch revision numerically, and fetches the exact tagged archive for a newer release. It checks length, SHA-256, arm64 architecture, the local code signature and the reported version before renaming the staged executable over itself. Only the named executable is extracted. The running CLI and background services are not restarted. A failed check leaves the installed binary intact.

The checksums and manifest come from the same GitHub release. They protect against corrupted transfers. Trust in the publisher rests on access to `huwh/codex`. The ad-hoc signature does not establish publisher identity. There is no automatic install, official package-manager update or daemon update in this command.

## Verification

```sh
python3 -B -m unittest discover -s checks -p test_release.py
COMPACT_BIN=/absolute/path/to/codex-compact python3 -B checks/run_suite.py
```

The workflow also runs `python3 -B .compact-ci/checks/test_update.py` from the patched source checkout after Cargo dependencies have been cached. It tests replacement using temporary binaries and a file-backed transport.

The synthetic suite runs a Responses fixture on loopback with disposable CLI homes and a generated model catalog. It needs no provider credentials. Usage values are simulated. To inspect actual local compaction diagnostics, use `python3 -B checks/compaction_log.py --db /path/to/logs_2.sqlite --hours 24`. Exported events can include thread identifiers. Keep them private.

Apache-2.0. See [LICENSE](LICENSE) and [NOTICE](NOTICE).
