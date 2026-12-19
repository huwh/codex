"""Exercise the real updater with a disposable executable and file-backed downloads."""

import hashlib
import io
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile
import tomllib


ROOT = Path.cwd() / "codex-rs"
# Only the test binary has a mock transport. No mirror or local URL override
# exists in the shipped CLI.
DRIVER = r"""
fn main() -> Result<()> {
    let old = std::env::args().nth(1).unwrap();
    let root = std::env::current_dir()?;
    let exe = std::env::current_exe()?;
    update(&exe, &old, |url, dest, limit| {
        let expected = fs::read_to_string(root.join("expected"))?;
        let name = if dest.ends_with(MANIFEST) {
            ensure!(url == format!("https://github.com/huwh/codex/releases/latest/download/{MANIFEST}"));
            MANIFEST
        } else {
            ensure!(url == format!("https://github.com/huwh/codex/releases/download/{expected}/{ARCHIVE}"));
            fs::write(root.join("downloaded"), "yes")?;
            ARCHIVE
        };
        ensure!(fs::copy(root.join(name), dest)? <= limit, "size limit");
        Ok(())
    })
}
"""


def command(*args, **kwargs):
    return subprocess.run(args, check=True, **kwargs)


def build_probe(folder):
    packages = tomllib.loads((ROOT / "Cargo.lock").read_text())["package"]
    versions = {p["name"]: p["version"] for p in packages}
    (folder / "src").mkdir()
    (folder / "Cargo.toml").write_text(
        '[workspace]\n[package]\nname="update-probe"\nversion="1.0.0"\nedition="2024"\n'
        "[dependencies]\n"
        + "".join(f'{dep}="={versions[dep]}"\n' for dep in ("anyhow", "tempfile"))
    )
    shutil.copyfile(ROOT / "Cargo.lock", folder / "Cargo.lock")
    source = (ROOT / "cli/src/compact_update.rs").read_text()
    (folder / "src/main.rs").write_text(source + DRIVER)
    target = folder / "target"
    command(
        "cargo", "build", "--offline", "--quiet", "--target-dir", target, cwd=folder
    )
    return target / "debug/update-probe"


def make_candidate(folder):
    source = folder / "new.c"
    source.write_text(
        '#include <stdio.h>\nint main(void) { puts("codex-cli 0.180.0+compact.2"); }\n'
    )
    path = folder / "new"
    command("/usr/bin/cc", source, "-o", path)
    command("/usr/bin/codesign", "--force", "--sign", "-", path)
    return path.read_bytes()


def pack(data):
    out = io.BytesIO()
    with tarfile.open(mode="w:gz", fileobj=out) as archive:
        info = tarfile.TarInfo("codex-compact")
        info.size = len(data)
        archive.addfile(info, io.BytesIO(data))
    return out.getvalue()


def exercise(folder, probe, signed):
    def case(
        name,
        problem=None,
        *,
        tag="v0.180.0-compact.2",
        old="0.179.0+compact.10",
        download=True,
        body=signed,
        size=None,
        digest=None,
        filename="codex-compact",
    ):
        work = folder / name
        work.mkdir()
        exe = work / filename
        shutil.copyfile(probe, exe)
        exe.chmod(0o751)
        original = exe.stat().st_ino
        archive = pack(body)
        digest = digest or hashlib.sha256(archive).hexdigest()
        (work / "compact-macos-arm64.txt").write_text(
            f"{tag} {size or len(archive)} {digest}\n"
        )
        (work / "expected").write_text(tag)
        (work / "codex-compact-aarch64-apple-darwin.tar.gz").write_bytes(archive)
        run = subprocess.run(
            [exe, old], cwd=work, capture_output=True, text=True, timeout=30
        )
        assert (work / "downloaded").exists() == download, (name, run.stderr)
        assert not list(work.glob(".compact-update-*"))
        if problem:
            assert run.returncode and problem in run.stderr, (name, run.stderr)
        else:
            assert run.returncode == 0, (name, run.stderr)
        if problem or not download:
            assert (
                exe.stat().st_ino == original and exe.read_bytes() == probe.read_bytes()
            ), name
        else:
            assert exe.stat().st_ino != original and exe.read_bytes() == signed
            assert exe.stat().st_mode & 0o777 == 0o751
        print("PASS", name, flush=True)

    case("same", old="0.180.0+compact.2", download=False)
    case("older", "downgrade", old="0.180.0+compact.10", download=False)
    case("wrong-name", "not named", filename="codex", download=False)
    case("preview", "invalid", tag="v0.180.0-alpha.1-compact.2", download=False)
    case("traversal", "tag", tag="../../outside", download=False)
    case("wrong-size", "size mismatch", size=1000000)
    case("wrong-sha", "SHA-256 mismatch", digest="0" * 64)
    case("not-mach-o", "Apple Silicon", body=b"not an executable")
    broken = bytearray(signed)
    offset = broken.index(b"codex-cli 0.180.0")
    broken[offset] ^= 1
    case("bad-signature", "signature", body=broken)
    case("wrong-version", "executable version", tag="v0.180.0-compact.3")
    case("new-upstream")
    case("new-patch", old="0.180.0+compact.1")


if __name__ == "__main__":
    if sys.platform != "darwin" or not __debug__:
        raise SystemExit("Run with python3 on Apple Silicon, without -O")
    with tempfile.TemporaryDirectory(prefix="compact test ") as tmp:
        root = Path(tmp)
        exercise(root, build_probe(root), make_candidate(root))
