//! Manual update of the standalone Codex Compact executable.
use anyhow::Context;
use anyhow::Result;
use anyhow::ensure;
use std::fs;
use std::fs::File;
#[cfg(target_os = "linux")]
use std::io::Read;
use std::os::unix::fs::MetadataExt;
use std::os::unix::fs::PermissionsExt;
use std::path::Path;
use std::process::Command;

pub const VERSION: &str = concat!(env!("CARGO_PKG_VERSION"), "+compact.2");
const RELEASES: &str = "https://github.com/huwh/codex/releases";
#[cfg(target_os = "macos")]
const MANIFEST: &str = "compact-macos-arm64.txt";
#[cfg(target_os = "linux")]
const MANIFEST: &str = "compact-linux-x64.txt";
#[cfg(target_os = "macos")]
const ARCHIVE: &str = "codex-compact-aarch64-apple-darwin.tar.gz";
#[cfg(target_os = "linux")]
const ARCHIVE: &str = "codex-compact-x86_64-unknown-linux-gnu.tar.gz";
const NAME: &str = "codex-compact";
const MAX_ARCHIVE: u64 = 512 * 1024 * 1024;

fn version(tag: &str) -> Result<[u32; 4]> {
    let (base, rev) = tag
        .strip_prefix('v')
        .and_then(|s| s.split_once("-compact."))
        .context("unexpected Compact release tag")?;
    let mut fields = base.split('.');
    let mut next = || -> Result<u32> { Ok(fields.next().context("incomplete version")?.parse()?) };
    let numbers = [next()?, next()?, next()?, rev.parse()?];
    let [major, minor, patch, rev] = numbers;
    ensure!(
        rev > 0 && tag == format!("v{major}.{minor}.{patch}-compact.{rev}"),
        "invalid Compact tag"
    );
    Ok(numbers)
}

fn tool(name: &str) -> Command {
    let mut cmd = Command::new(name);
    cmd.env_clear().env("PATH", "/usr/bin:/bin:/usr/sbin:/sbin");
    cmd
}

fn download(url: &str, dest: &Path, limit: u64) -> Result<()> {
    let status = Command::new("/usr/bin/curl")
        .args([
            "-q",
            "--fail",
            "--silent",
            "--show-error",
            "--location",
            "--proto",
            "=https",
            "--proto-redir",
            "=https",
            "--max-redirs",
            "5",
            "--connect-timeout",
            "12",
            "--max-time",
            "240",
            "--retry",
            "2",
            "--max-filesize",
            &limit.to_string(),
            "--output",
        ])
        .arg(dest)
        .arg("--url")
        .arg(url)
        .status()?;
    ensure!(
        status.success(),
        "download failed from huwh/codex ({status})"
    );
    ensure!(
        fs::metadata(dest)?.len() <= limit,
        "download exceeds size limit"
    );
    Ok(())
}

struct Release {
    tag: String,
    version: [u32; 4],
    size: u64,
    digest: String,
}

fn latest_release(dir: &Path, fetch: impl Fn(&str, &Path, u64) -> Result<()>) -> Result<Release> {
    let manifest = dir.join(MANIFEST);
    fetch(
        &format!("{RELEASES}/latest/download/{MANIFEST}"),
        &manifest,
        1024,
    )?;
    let text = fs::read_to_string(&manifest)?;
    let fields: Vec<_> = text.split_whitespace().collect();
    let [tag, size, digest] = fields.as_slice() else {
        anyhow::bail!("invalid Compact release manifest");
    };
    let version = version(tag)?;
    let size: u64 = size.parse()?;
    ensure!(
        (1..=MAX_ARCHIVE).contains(&size)
            && digest.len() == 64
            && digest.bytes().all(|b| b.is_ascii_hexdigit()),
        "invalid release size or SHA-256"
    );
    Ok(Release {
        tag: (*tag).to_owned(),
        version,
        size,
        digest: (*digest).to_owned(),
    })
}

pub fn run() -> Result<()> {
    update(&std::env::current_exe()?, VERSION, download)
}

fn update(exe: &Path, current: &str, fetch: impl Fn(&str, &Path, u64) -> Result<()>) -> Result<()> {
    ensure!(
        exe.file_name().and_then(|s| s.to_str()) == Some(NAME),
        "refusing to update a binary not named codex-compact"
    );
    let parent = exe.parent().context("missing install directory")?;
    let original = fs::symlink_metadata(exe)?;
    ensure!(
        original.is_file() && original.nlink() == 1 && original.mode() & 0o6022 == 0,
        "expected a private, unlinked standalone executable"
    );
    let lock = File::open(exe)?;
    lock.try_lock().context("another update is in progress")?;
    let tmp = tempfile::Builder::new()
        .prefix(".compact-update-")
        .tempdir_in(parent)?;
    ensure!(
        fs::metadata(tmp.path())?.uid() == original.uid(),
        "install owner mismatch"
    );
    let Release {
        tag,
        version: remote,
        size,
        digest,
    } = latest_release(tmp.path(), &fetch)?;
    let local = version(&format!("v{}", current.replace("+compact.", "-compact.")))?;
    ensure!(
        remote >= local,
        "refusing to downgrade from {current} to {tag}"
    );
    if remote == local {
        println!("Codex Compact {current} is up to date.");
        return Ok(());
    }

    let archive = tmp.path().join(ARCHIVE);
    println!("Downloading {tag} from huwh/codex...");
    fetch(
        &format!("{RELEASES}/download/{tag}/{ARCHIVE}"),
        &archive,
        size,
    )?;
    ensure!(
        fs::metadata(&archive)?.len() == size,
        "release size mismatch"
    );
    #[cfg(target_os = "macos")]
    let mut hash = tool("/usr/bin/shasum");
    #[cfg(target_os = "macos")]
    hash.args(["-a", "256"]);
    #[cfg(target_os = "linux")]
    let mut hash = tool("/usr/bin/sha256sum");
    let hash = hash.stdin(File::open(&archive)?).output()?;
    ensure!(
        hash.status.success()
            && std::str::from_utf8(&hash.stdout)?.split_whitespace().next()
                == Some(digest.as_str()),
        "release SHA-256 mismatch"
    );

    // Decode only the expected member to a file we own. Never unpack archive paths.
    let staged = tmp.path().join(NAME);
    let out = File::create_new(&staged)?;
    let unpack = tool("/usr/bin/tar")
        .arg("-xzOf")
        .arg(&archive)
        .arg(NAME)
        .stdout(out.try_clone()?)
        .status()?;
    ensure!(
        unpack.success() && out.metadata()?.len() > 0,
        "invalid Compact archive"
    );
    out.set_permissions(fs::Permissions::from_mode(original.mode() & 0o755))?;
    out.sync_all()?;
    drop(out);
    verify_executable(&staged)?;
    let candidate = Command::new(&staged)
        .arg("--version")
        .env_clear()
        .env("PATH", "/usr/bin:/bin:/usr/sbin:/sbin")
        .env("HOME", tmp.path())
        .env("CODEX_HOME", tmp.path())
        .env("TMPDIR", tmp.path())
        .current_dir(tmp.path())
        .output()?;
    let expected = tag[1..].replace("-compact.", "+compact.");
    ensure!(
        candidate.status.success()
            && std::str::from_utf8(&candidate.stdout)?.trim() == format!("codex-cli {expected}"),
        "unexpected executable version"
    );
    let now = fs::symlink_metadata(exe)?;
    ensure!(
        now.dev() == original.dev() && now.ino() == original.ino() && now.nlink() == 1,
        "installed file changed during update"
    );
    fs::rename(&staged, exe).context("atomic replacement failed")?;
    println!("Updated Codex Compact from {current} to {expected}.");
    Ok(())
}

#[cfg(target_os = "macos")]
fn verify_executable(staged: &Path) -> Result<()> {
    let arch = tool("/usr/bin/lipo").arg("-archs").arg(staged).output()?;
    ensure!(
        arch.status.success() && std::str::from_utf8(&arch.stdout)?.trim() == "arm64",
        "expected an Apple Silicon binary"
    );
    ensure!(
        tool("/usr/bin/codesign")
            .args(["--verify", "--strict"])
            .arg(staged)
            .status()?
            .success(),
        "invalid code signature"
    );
    Ok(())
}

#[cfg(target_os = "linux")]
fn verify_executable(staged: &Path) -> Result<()> {
    const EXPECTED: &str = "expected a Linux x86-64 ELF executable";
    let mut header = [0; 64];
    File::open(staged)?
        .read_exact(&mut header)
        .context(EXPECTED)?;
    // ELF64, little-endian, version 1, ET_EXEC or ET_DYN, and EM_X86_64.
    ensure!(
        header.starts_with(b"\x7fELF\x02\x01\x01")
            && matches!(u16::from_le_bytes([header[16], header[17]]), 2 | 3)
            && header[18..20] == 62_u16.to_le_bytes()
            && header[20..24] == 1_u32.to_le_bytes()
            && header[52..54] == 64_u16.to_le_bytes(),
        EXPECTED
    );
    Ok(())
}
