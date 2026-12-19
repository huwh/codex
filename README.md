# Codex Compact

Unofficial [Codex CLI](https://github.com/openai/codex) builds for Apple Silicon. This fork keeps local compaction tool definitions for prefix cache reuse, asks for no tool calls, and accepts a summary only from the current response. On an invalid response or an explicit tool-parameter rejection, it retries once without tool definitions. If validation still fails, the original conversation is preserved. Remote compaction is unchanged.

## Releases

[Latest build](https://github.com/huwh/codex/releases/latest) · [Daily checks](https://github.com/huwh/codex/actions/workflows/compact.yml)

The default `compact` branch contains the patch, release workflow and synthetic tests. Each `vX.Y.Z-compact.N` tag points at patched source based on the matching `openai/codex` stable tag. `main` is the original fork snapshot. If upstream changes its workflow definitions, the source tag omits the upstream `.github/workflows` directory. The publisher does not install upstream CI workflows or need permission to modify them.

Daily at 01:23 UTC, the workflow checks the latest upstream stable release. It skips published versions, pre-releases and downgrades. Only the latest stable at check time is built. A patch conflict, build error or test failure stops publication. To refresh an existing upstream version after a patch change, increment `REVISION` in `release.py` and run the workflow on `compact`.

Download the archive and `SHA256SUMS` from the same release. In a new directory run

```sh
grep '  codex-compact-aarch64-apple-darwin.tar.gz$' SHA256SUMS | shasum -a 256 -c -
tar -xzf codex-compact-aarch64-apple-darwin.tar.gz
codesign --verify --strict ./codex-compact
./codex-compact --version
```

The CLI reports its upstream version. The executable is ad-hoc signed and has no Apple notarization. Use a separate path. The upstream update command and startup prompts do not install this fork. For this build, replace only your separate executable from a verified release. Do not use the official updater to upgrade a patched install.

## Verification

```sh
python3 -B -m unittest discover -s checks -p test_release.py
COMPACT_BIN=/absolute/path/to/codex-compact python3 -B checks/run_suite.py
```

The synthetic suite runs a Responses fixture on loopback with disposable CLI homes and a generated model catalog. It needs no provider credentials. Usage values are simulated. To inspect actual local compaction diagnostics, use `python3 -B checks/compaction_log.py --db /path/to/logs_2.sqlite --hours 24`. Exported events can include thread identifiers. Keep them private.

Apache-2.0. See [LICENSE](LICENSE) and [NOTICE](NOTICE).
