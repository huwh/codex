import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import linux_release as linux


def asset(name, checksum="0" * 64):
    return {"name": name, "state": "uploaded", "digest": "sha256:" + checksum}


class LinuxReleaseTest(unittest.TestCase):
    tag = f"v0.179.0-compact.{linux.REVISION}"
    commit = "a" * 40

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dist = Path(tmp.name)
        self.archive = self.dist / linux.ARCHIVE
        self.archive.write_bytes(b"GNU binary fixture")
        self.output = self.dist / "output"
        self.latest = {
            "tag_name": self.tag,
            "draft": False,
            "prerelease": False,
            "assets": [
                asset("compact-macos-arm64.txt"),
                *(asset(p.name, linux.digest(p)) for p in linux.PATCHES),
            ],
        }
        self.upstream = {"tag_name": "rust-v0.179.0", "draft": False, "prerelease": False}
        self.parent = {"sha": self.commit}
        data = {
            f"{linux.REPO}/releases/latest": self.latest,
            f"{linux.UPSTREAM}/releases/latest": self.upstream,
            f"{linux.REPO}/commits/{self.tag}": {"parents": [self.parent]},
            f"{linux.UPSTREAM}/commits/rust-v0.179.0": {"sha": self.commit},
        }
        self.enterContext(patch.dict(os.environ, GITHUB_OUTPUT=str(self.output), PREBUILD="false"))
        self.enterContext(patch.object(linux, "api", side_effect=data.__getitem__))
        self.run = self.enterContext(patch.object(linux.subprocess, "run"))

    def test_plan_and_skip_complete(self):
        linux.plan()
        self.assertEqual(
            self.output.read_text(),
            f"version=0.179.0\ntag={self.tag}\ncommit={self.commit}\n",
        )
        self.latest["assets"].extend(map(asset, [linux.ARCHIVE, linux.MANIFEST, linux.CHECKSUMS]))
        self.output.write_text("")
        linux.plan()
        self.assertEqual(self.output.read_text(), "")

    def test_manual_prebuild_does_not_publish_early(self):
        self.latest["tag_name"] = "v0.178.0-compact.1"
        linux.plan()
        self.assertFalse(self.output.exists())
        with patch.dict(os.environ, PREBUILD="true"):
            linux.plan()
        self.assertIn(self.tag, self.output.read_text())
        with self.assertRaises(ValueError):
            linux.publish(self.tag, self.commit, self.dist)
        self.run.assert_not_called()

    def test_reject_downgrade(self):
        self.latest["tag_name"] = "v0.180.0-compact.1"
        with patch.dict(os.environ, PREBUILD="true"), self.assertRaises(ValueError):
            linux.plan()

    def test_reject_mismatched_source(self):
        self.parent["sha"] = "b" * 40
        with self.assertRaisesRegex(ValueError, "parent"):
            linux.publish(self.tag, self.commit, self.dist)
        self.parent["sha"] = self.commit
        self.latest["assets"][1]["digest"] = "sha256:" + "b" * 64
        with self.assertRaisesRegex(ValueError, "patch"):
            linux.publish(self.tag, self.commit, self.dist)
        self.run.assert_not_called()

    def test_only_append_linux_assets_and_publish_manifest_last(self):
        linux.publish(self.tag, self.commit, self.dist)
        paths = [self.archive, self.dist / linux.CHECKSUMS, self.dist / linux.MANIFEST]
        self.assertEqual(
            [call.args[0] for call in self.run.call_args_list],
            [["gh", "release", "upload", self.tag, str(p), "--repo", linux.REPO] for p in paths],
        )
        sha = linux.digest(self.archive)
        self.assertEqual(paths[2].read_text(), f"{self.tag} {self.archive.stat().st_size} {sha}\n")
        self.assertEqual(
            paths[1].read_text(),
            f"{sha}  {linux.ARCHIVE}\n{linux.digest(paths[2])}  {linux.MANIFEST}\n",
        )
        self.run.reset_mock()
        self.latest["assets"].extend(asset(p.name, linux.digest(p)) for p in paths[:2])
        linux.publish(self.tag, self.commit, self.dist)
        self.run.assert_called_once()
        self.assertEqual(self.run.call_args.args[0][4], str(paths[2]))

    def test_never_overwrite_conflicting_asset(self):
        self.latest["assets"].append(asset(linux.MANIFEST))
        with self.assertRaisesRegex(ValueError, "overwrite"):
            linux.publish(self.tag, self.commit, self.dist)
        self.run.assert_not_called()

    def test_stop_on_unfinished_upload(self):
        self.latest["assets"].append(dict(asset(linux.ARCHIVE), state="starter"))
        with self.assertRaisesRegex(ValueError, "unfinished upload"):
            linux.publish(self.tag, self.commit, self.dist)
        self.run.assert_not_called()
