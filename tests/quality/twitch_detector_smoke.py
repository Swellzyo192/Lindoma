"""Exercise the release secret scanner with fake credentials and public metadata."""

import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[2]


class TwitchDetectorSmoke(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        (self.root / "scripts").mkdir()
        shutil.copyfile(ROOT / "scripts/twitch_secrets.py", self.root / "scripts/twitch_secrets.py")
        policy = json.loads((ROOT / ".secrets.baseline").read_text())
        policy["results"] = {}
        (self.root / ".secrets.baseline").write_text(json.dumps(policy))
        self.value = hashlib.sha256(b"synthetic integration fixture").hexdigest()[:30]

    def scan(self, line: str) -> subprocess.CompletedProcess[str]:
        (self.root / "fixture.conf").write_text(line + "\n")
        return subprocess.run(
            [sys.executable, "-m", "detect_secrets.pre_commit_hook", "--json",
             "--baseline", ".secrets.baseline", "fixture.conf"],
            cwd=self.root, text=True, capture_output=True, timeout=30, check=False,
        )

    def test_credentials(self) -> None:
        for prefix in ("oauth:", 'TWITCH_ACCESS_TOKEN="', "'refresh_token': '", "client_secret="):
            with self.subTest(prefix=prefix):
                result = self.scan(prefix + self.value)
                self.assertEqual(result.returncode, 1)
                self.assertIn("Twitch Token", {item["type"] for item in json.loads(result.stdout)["results"]["fixture.conf"]})

    def test_public_identifiers_and_digests_are_not_twitch_tokens(self) -> None:
        # Other detectors must stay active, even if a value resembles a public checksum.
        for line in ("TWITCH_CLIENT_ID=" + self.value, "sha256=" + self.value.ljust(64, "a")):
            with self.subTest(field=line.split("=")[0]):
                result = self.scan(line)
                self.assertEqual(result.returncode, 0)

    def test_digest_shaped_password_is_still_flagged(self) -> None:
        digest = hashlib.sha256(b"not a credential").hexdigest()
        result = self.scan('password = "' + digest + '"')
        self.assertEqual(result.returncode, 1)
        self.assertIn("Secret Keyword", result.stdout)


if __name__ == "__main__":
    unittest.main()
