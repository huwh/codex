"""Select one upstream stable release, verify its source, and prepare the patch."""

import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tomllib

HERE = Path(__file__).resolve().parent
REPO = "huwh/codex"
UPSTREAM = "openai/codex"
PATCHES = [
    HERE / "patches" / name for name in ("compact-v3.patch", "compact-update.patch")
]
# Read the revision from the version compiled into the standalone updater.
(REVISION_TEXT,) = re.findall(r'\+compact\.([1-9][0-9]*)"\);', PATCHES[1].read_text())
REVISION = int(REVISION_TEXT)
STABLE = r"(\d+)\.(\d+)\.(\d+)"
SHA = r"[0-9a-f]{40}"


def api(path):
    return json.loads(subprocess.check_output(["gh", "api", f"repos/{path}"]))


def candidate(upstream, published):
    match = re.fullmatch("rust-v" + STABLE, upstream["tag_name"])
    if not match or upstream["draft"] or upstream["prerelease"]:
        raise ValueError("Upstream latest is not a stable CLI release")
    version = upstream["tag_name"][6:]
    revision = (*map(int, match.groups()), REVISION)
    tag = f"v{version}-compact.{REVISION}"
    for release in published:
        name = release["tag_name"]
        if release["draft"] or release["prerelease"]:
            continue
        existing = re.fullmatch("v" + STABLE + r"-compact\.(\d+)", name)
        if existing and tuple(map(int, existing.groups())) >= revision:
            return None
    return version, tag


def plan():
    latest = api(f"{UPSTREAM}/releases/latest")
    result = candidate(latest, api(f"{REPO}/releases?per_page=100"))
    if not result:
        print("Already current", latest["tag_name"])
        return
    version, tag = result
    commit = api(f"{UPSTREAM}/commits/rust-v{version}")["sha"]
    if not re.fullmatch(SHA, commit):
        raise ValueError("Invalid upstream commit")
    print(f"{tag} from {commit}")
    with open(os.environ["GITHUB_OUTPUT"], "a") as output:
        print(f"version={version}\ntag={tag}\ncommit={commit}", file=output)


def prepare(version, commit):
    if not re.fullmatch(STABLE, version) or not re.fullmatch(SHA, commit):
        raise ValueError("Invalid release coordinates")
    if (
        subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
        != commit
    ):
        raise ValueError("Source checkout does not match release")
    workspace = tomllib.loads(Path("codex-rs/Cargo.toml").read_text())["workspace"]
    if workspace["package"]["version"] != version:
        raise ValueError("Upstream manifest version mismatch")
    subprocess.run(["git", "apply", "--index", "--check", *PATCHES], check=True)
    subprocess.run(["git", "apply", "--index", *PATCHES], check=True)
    subprocess.run(["git", "diff", "--cached", "--check"], check=True)


def normalize_lock(version):
    # Tagged workspaces can keep 0.0.0 for local crates in the source lockfile.
    # Only these entries may change. Cargo --locked rejects any other drift.
    lock = Path("codex-rs/Cargo.lock")
    data = lock.read_text().split("[[package]]")
    for i in range(1, len(data)):
        package = tomllib.loads(data[i])
        if "source" not in package and package["version"] == "0.0.0":
            data[i] = data[i].replace('version = "0.0.0"', f'version = "{version}"', 1)
    lock.write_text("[[package]]".join(data))


if __name__ == "__main__":
    if sys.argv[1:] == ["plan"]:
        plan()
    elif sys.argv[1:2] == ["prepare"] and len(sys.argv) == 4:
        prepare(*sys.argv[2:])
        normalize_lock(sys.argv[2])
    else:
        raise SystemExit("Expected plan or prepare VERSION COMMIT")
