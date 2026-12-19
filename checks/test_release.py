import unittest

from release import REVISION, candidate


def release(tag, draft=False, prerelease=False):
    return {"tag_name": tag, "draft": draft, "prerelease": prerelease}


class ReleaseTest(unittest.TestCase):
    upstream = release("rust-v0.179.0")
    tag = f"v0.179.0-compact.{REVISION}"

    def test_first(self):
        self.assertEqual(candidate(self.upstream, []), ("0.179.0", self.tag))

    def test_skip_duplicate_or_rollback(self):
        for tag in [self.tag, "v0.180.0-compact.1", "v0.179.0-compact.100"]:
            self.assertIsNone(candidate(self.upstream, [release(tag)]))

    def test_draft_and_older_dont_block(self):
        previous = [release(self.tag, draft=True), release("v0.99.0-compact.9")]
        self.assertEqual(candidate(self.upstream, previous), ("0.179.0", self.tag))

    def test_never_ship_preview_or_unrelated_tags(self):
        for item in [
            release("rust-v0.180.0-alpha.4"),
            release("rust-v0.179.1", True),
            release("rust-v0.179.1", prerelease=True),
            release("rusty-v8-v1.2.3"),
        ]:
            with self.assertRaises(ValueError):
                candidate(item, [])
