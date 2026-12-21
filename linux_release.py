"""Append verified Linux assets to a matching published Compact release."""

import hashlib
import os
from pathlib import Path
import re
import subprocess
import sys

from release import PATCHES, REPO, REVISION, SHA, STABLE, UPSTREAM, api, candidate

ARCHIVE = "codex-compact-x86_64-unknown-linux-gnu.tar.gz"
MANIFEST = "compact-linux-x64.txt"
CHECKSUMS = "SHA256SUMS-linux-x64"


def digest(path):
    with path.open("rb") as data:
        return hashlib.file_digest(data, "sha256").hexdigest()


def verify_release(release, tag, commit):
    if (
        release["tag_name"] != tag
        or release["draft"]
        or release["prerelease"]
        or not re.fullmatch("v" + STABLE + rf"-compact\.{REVISION}", tag)
        or not re.fullmatch(SHA, commit)
    ):
        raise ValueError("Expected a published Compact release of this revision")
    assets = {a["name"]: a for a in release["assets"] if a["state"] == "uploaded"}
    for asset in release["assets"]:
        if asset["name"] in (ARCHIVE, MANIFEST, CHECKSUMS) and asset["state"] != "uploaded":
            raise ValueError(f"Inspect unfinished upload before retrying: {asset['name']}")
    if "compact-macos-arm64.txt" not in assets:
        raise ValueError("Missing macOS manifest")
    for path in PATCHES:
        if assets.get(path.name, {}).get("digest") != "sha256:" + digest(path):
            raise ValueError(f"Published patch differs: {path.name}")
    parents = api(f"{REPO}/commits/{tag}")["parents"]
    if [p["sha"] for p in parents] != [commit]:
        raise ValueError("Published source tag has a different upstream parent")
    return assets


def plan():
    latest = api(f"{REPO}/releases/latest")
    if os.environ.get("PREBUILD") == "true":
        # Optional manual start alongside a running macOS build.
        upstream = api(f"{UPSTREAM}/releases/latest")
        version, tag = candidate(upstream, [])
        if tag != latest["tag_name"] and not candidate(upstream, [latest]):
            raise ValueError("Refusing to build an older Compact release")
    else:
        tag = latest["tag_name"]
        match = re.fullmatch("v" + STABLE + rf"-compact\.{REVISION}", tag)
        if not match:
            print("No matching published Compact revision")
            return
        version = ".".join(match.groups())
    commit = api(f"{UPSTREAM}/commits/rust-v{version}")["sha"]
    if not re.fullmatch(SHA, commit):
        raise ValueError("Invalid upstream commit")
    if tag == latest["tag_name"]:
        assets = verify_release(latest, tag, commit)
        if {ARCHIVE, MANIFEST, CHECKSUMS} <= assets.keys():
            print("Linux assets already published", tag)
            return
    print(f"Linux {tag} from {commit}")
    with open(os.environ["GITHUB_OUTPUT"], "a") as output:
        print(f"version={version}\ntag={tag}\ncommit={commit}", file=output)


def publish(tag, commit, dist):
    # Never create or edit tags, releases or macOS files. Publish the manifest last.
    release = api(f"{REPO}/releases/latest")
    assets = verify_release(release, tag, commit)
    archive = dist / ARCHIVE
    size = archive.stat().st_size
    if not 0 < size <= 512 * 1024 * 1024:
        raise ValueError("Invalid archive size")
    checksum = digest(archive)
    manifest = dist / MANIFEST
    manifest.write_text(f"{tag} {size} {checksum}\n")
    sums = dist / CHECKSUMS
    sums.write_text(f"{checksum}  {ARCHIVE}\n{digest(manifest)}  {MANIFEST}\n")
    files = [archive, sums, manifest]
    for path in files:
        if path.name in assets and assets[path.name]["digest"] != "sha256:" + digest(path):
            raise ValueError(f"Refusing to overwrite {path.name}. Retry the original publish job.")
    for path in files:
        if path.name not in assets:
            subprocess.run(
                ["gh", "release", "upload", tag, str(path), "--repo", REPO], check=True
            )


if __name__ == "__main__":
    if sys.argv[1:] == ["plan"]:
        plan()
    elif sys.argv[1:] == ["publish"]:
        if os.environ["GITHUB_REPOSITORY"] != REPO or os.environ["GITHUB_REF"] != "refs/heads/compact":
            raise SystemExit("Only the compact branch may publish")
        publish(os.environ["TAG"], os.environ["UPSTREAM"], Path("dist"))
    else:
        raise SystemExit("Expected plan or publish")
