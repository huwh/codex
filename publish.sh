#!/usr/bin/env bash
# Run only in the isolated publisher. Do not execute downloaded artifacts or upstream code.
set -euo pipefail
[[ "$GITHUB_REPOSITORY" == huwh/codex && "$GITHUB_REF" == refs/heads/compact ]]
[[ "$VERSION" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ && "$UPSTREAM" =~ ^[0-9a-f]{40}$ ]]
[[ "$TAG" == "v$VERSION-compact."* && "${TAG##*.}" =~ ^[1-9][0-9]*$ ]]
export GH_REPO="$GITHUB_REPOSITORY"
archive=codex-compact-aarch64-apple-darwin.tar.gz
test -s "dist/$archive"
cp patches/compact-v3.patch patches/compact-update.patch dist/
(
  cd dist
  digest=$(sha256sum "$archive" | cut -d ' ' -f1)
  size=$(wc -c < "$archive")
  printf '%s %s %s\n' "$TAG" "$size" "$digest" > compact-macos-arm64.txt
  sha256sum "$archive" compact-v3.patch compact-update.patch compact-macos-arm64.txt > SHA256SUMS
)
# Recreate the tag from trusted patch text and the pinned upstream tree.
# Only the temporary index changes, never the publishing checkout.
git fetch --no-tags --depth=1 https://github.com/openai/codex.git "$UPSTREAM"
export GIT_INDEX_FILE="$RUNNER_TEMP/compact-release.index"
git read-tree "$UPSTREAM"
git apply --cached patches/compact-v3.patch patches/compact-update.patch
# A release must never introduce or update a workflow in this fork. Compare
# against the original fork branch, without changing that branch or its files.
git fetch --no-tags --depth=1 origin refs/heads/main
workflow_note=''
if [[ "$(git ls-tree FETCH_HEAD .github/workflows)" != "$(git ls-tree "$UPSTREAM" .github/workflows)" ]]; then
  git ls-files -z -- .github/workflows/ | git update-index --force-remove -z --stdin
  workflow_note='The source tag omits upstream workflow definitions that differ from the fork snapshot. Application code is unaffected.'
  echo "::notice::$workflow_note"
fi
git diff --cached --check "$UPSTREAM"
tree=$(git write-tree)
existing=$(git ls-remote --tags origin "refs/tags/$TAG" | cut -f1)
if [[ -n "$existing" ]]; then
  git fetch --no-tags --depth=2 origin "refs/tags/$TAG"
  test "$(git rev-parse 'FETCH_HEAD^{tree}')" = "$tree"
  test "$(git rev-parse 'FETCH_HEAD^')" = "$UPSTREAM"
else
  export GIT_AUTHOR_NAME='github-actions[bot]' GIT_AUTHOR_EMAIL='41898282+github-actions[bot]@users.noreply.github.com'
  export GIT_COMMITTER_NAME="$GIT_AUTHOR_NAME" GIT_COMMITTER_EMAIL="$GIT_AUTHOR_EMAIL"
  patched=$(git commit-tree "$tree" -p "$UPSTREAM" -m "Apply local compaction patch for $TAG")
  git push origin "$patched:refs/tags/$TAG"
fi
unset GIT_INDEX_FILE
cat > "$RUNNER_TEMP/notes.md" <<EOF
Unofficial CLI build for Apple Silicon, based on [rust-v$VERSION](https://github.com/openai/codex/commit/$UPSTREAM).

Local compaction keeps tool schemas, requests no tool calls, validates new summaries and retries without tools once for supported failure cases. Remote compaction is unchanged.

The archive contains the standalone codex-compact executable and license notices. It is ad-hoc signed, without Apple notarization. Verify SHA256SUMS before use. Keep the name codex-compact and install it separately from official clients. Run ./codex-compact update to check this fork and atomically replace this standalone binary after verification. No daemon or package manager is updated.

$workflow_note

[Release workflow](https://github.com/$GITHUB_REPOSITORY/actions/runs/$GITHUB_RUN_ID) · [Build scripts](https://github.com/$GITHUB_REPOSITORY/tree/$GITHUB_SHA)
EOF
# Recover an interrupted upload without ever overwriting a published release.
if draft=$(gh release view "$TAG" --json isDraft --jq .isDraft); then
  test "$draft" = true || { echo "Already published $TAG"; exit 0; }
else
  gh release create "$TAG" --verify-tag --draft --title "Codex Compact $TAG" --notes-file "$RUNNER_TEMP/notes.md"
fi
gh release upload "$TAG" "dist/$archive" dist/compact-v3.patch dist/compact-update.patch dist/compact-macos-arm64.txt dist/SHA256SUMS --clobber
gh release edit "$TAG" --draft=false --latest --notes-file "$RUNNER_TEMP/notes.md"
gh release view "$TAG" --json url,tagName,isDraft,assets --jq '{url,tagName,isDraft,assets:[.assets[].name]}'
