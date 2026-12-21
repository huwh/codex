"""Exercise the real updater with a disposable executable and file-backed downloads."""

import hashlib
import io
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tarfile
import tempfile
import tomllib


ROOT = Path.cwd() / "codex-rs"
ASSETS = {
    "darwin": ("compact-macos-arm64.txt", "codex-compact-aarch64-apple-darwin.tar.gz"),
    "linux": ("compact-linux-x64.txt", "codex-compact-x86_64-unknown-linux-gnu.tar.gz"),
}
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
    if sys.platform == "darwin":
        command("/usr/bin/codesign", "--force", "--sign", "-", path)
    return path.read_bytes()


def pack(data, member):
    out = io.BytesIO()
    with tarfile.open(mode="w:gz", fileobj=out) as archive:
        for name, contents in ((member, data), ("LICENSE", b"license"), ("NOTICE", b"notice")):
            info = tarfile.TarInfo(name)
            info.size = len(contents)
            archive.addfile(info, io.BytesIO(contents))
    return out.getvalue()


def exercise(folder, probe, candidate):
    manifest_name, archive_name = ASSETS[sys.platform]

    def case(
        name,
        problem=None,
        *,
        tag="v0.180.0-compact.2",
        old="0.179.0+compact.10",
        download=True,
        body=candidate,
        size=None,
        digest=None,
        filename="codex-compact",
        member="codex-compact",
    ):
        work = folder / name
        work.mkdir()
        exe = work / filename
        shutil.copyfile(probe, exe)
        exe.chmod(0o751)
        original = exe.stat().st_ino
        archive = pack(body, member)
        digest = digest or hashlib.sha256(archive).hexdigest()
        (work / manifest_name).write_text(f"{tag} {size or len(archive)} {digest}\n")
        (work / "expected").write_text(tag)
        (work / archive_name).write_bytes(archive)
        run = subprocess.run(
            [exe, old], cwd=work, capture_output=True, text=True, timeout=30
        )
        assert (work / "downloaded").exists() == download, (name, run.stderr)
        assert not list(work.glob(".compact-update-*"))
        assert not (work / "LICENSE").exists() and not (work / "NOTICE").exists()
        if problem:
            assert run.returncode and problem in run.stderr, (name, run.stderr)
        else:
            assert run.returncode == 0, (name, run.stderr)
        if problem or not download:
            assert (
                exe.stat().st_ino == original and exe.read_bytes() == probe.read_bytes()
            ), name
        else:
            assert exe.stat().st_ino != original and exe.read_bytes() == candidate
            assert exe.stat().st_mode & 0o777 == 0o751
        print("PASS", name, flush=True)

    case("same", old="0.180.0+compact.2", download=False)
    case("older", "downgrade", old="0.180.0+compact.10", download=False)
    case("wrong-name", "not named", filename="codex", download=False)
    case("preview", "invalid", tag="v0.180.0-alpha.1-compact.2", download=False)
    case("traversal", "tag", tag="../../outside", download=False)
    case("wrong-size", "size mismatch", size=1000000)
    case("wrong-sha", "SHA-256 mismatch", digest="0" * 64)
    case("wrong-member", "invalid Compact archive", member="bin/codex-compact")
    if sys.platform == "darwin":
        case("not-mach-o", "Apple Silicon", body=b"not an executable")
        broken = bytearray(candidate)
        offset = broken.index(b"codex-cli 0.180.0")
        broken[offset] ^= 1
        case("bad-signature", "signature", body=broken)
    else:
        elf_error = "Linux x86-64 ELF"
        case("not-elf", elf_error, body=b"not an executable")
        case("wrong-elf-class", elf_error, body=candidate[:4] + b"\x01" + candidate[5:])
        case("wrong-elf-machine", elf_error, body=candidate[:18] + b"\xb7\x00" + candidate[20:])
    case("wrong-version", "executable version", tag="v0.180.0-compact.3")
    case("new-upstream")
    case("new-patch", old="0.180.0+compact.1")


if __name__ == "__main__":
    machine = platform.machine()
    supported = (sys.platform, machine) == ("darwin", "arm64") or (
        (sys.platform, machine) == ("linux", "x86_64") and platform.libc_ver()[0] == "glibc"
    )
    if not supported or not __debug__:
        raise SystemExit("Run with python3 on Apple Silicon or Linux x86-64 GNU, without -O")
    with tempfile.TemporaryDirectory(prefix="compact test ") as tmp:
        root = Path(tmp)
        exercise(root, build_probe(root), make_candidate(root))
