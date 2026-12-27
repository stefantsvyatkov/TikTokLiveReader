"""The developer tools a mistake in would show: the anonymizer of live recordings."""

import base64
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from . import feed as f

REPO = Path(__file__).resolve().parents[1]
PRIVATE = ("Real Name", "real.handle", "my secret words")


class Anonymizing(unittest.TestCase):
	def test_nothing_of_the_person_stays(self):
		folder = tempfile.TemporaryDirectory()
		self.addCleanup(folder.cleanup)
		source, target = Path(folder.name, "live.jsonl"), Path(folder.name, "anonymous.jsonl")
		who = f.user("Real Name", "real.handle", 123456789)
		rows = [
			{"method": message.method, "payload": base64.b64encode(message.payload).decode("ascii")}
			for message in (f.comment(who, "my secret words"), f.gift(who, "Rose"), f.fan_club_join(who, 7))
		]
		source.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
		self.assertIn(b"Real Name", base64.b64decode(rows[0]["payload"]))
		result = subprocess.run(
			[sys.executable, "-X", "utf8", str(REPO / "tools" / "anonymize_recording.py"), source, target],
			capture_output=True,
			text=True,
			encoding="utf-8",
		)
		self.assertEqual(result.returncode, 0, result.stderr)
		payloads = [
			base64.b64decode(json.loads(line)["payload"])
			for line in target.read_text(encoding="utf-8").splitlines()
		]
		self.assertEqual(len(payloads), 3)
		for payload in payloads:
			for private in PRIVATE:
				self.assertNotIn(private.encode(), payload)
			self.assertIn(b"Person 1", payload)
		self.assertIn(b"Rose", payloads[1])


if __name__ == "__main__":
	unittest.main()
