"""The text files kept as the add-on wrote them while a synchronized folder (pCloud
Drive) shows an older copy of them for a while (F46)."""

import tempfile
import time
import unittest
from pathlib import Path

from . import feed, support

store = support.load("store")

WRITTEN = ["line 1", "line 2", "line 3"]


class OlderCopies(unittest.TestCase):
	def setUp(self):
		folder = tempfile.TemporaryDirectory()
		self.addCleanup(folder.cleanup)
		self.addCleanup(store.forget)
		store.set_folder(folder.name)
		store.ensure_files_exist()
		self.file = store.path(store.EVENTS)
		for line in WRITTEN:
			store.append(store.EVENTS, line)

	def roll_back(self, lines=1):
		"""What pCloud Drive showed: the file without its last lines."""
		kept = self.on_disk()[:-lines]
		with open(self.file, "w", encoding="utf-8") as handle:
			handle.write("".join(line + "\n" for line in kept))

	def on_disk(self):
		return self.file.read_text(encoding="utf-8").splitlines()

	def test_a_line_added_to_an_older_copy_loses_none(self):
		# 2026-11-22: "nz_randomm: 616 likes" lost from events.txt this way.
		self.roll_back()
		store.append(store.EVENTS, "line 4")
		self.assertEqual(self.on_disk(), WRITTEN + ["line 4"])

	def test_navigation_reads_what_was_written(self):
		self.roll_back()
		self.assertEqual(store.read_entries(store.EVENTS), WRITTEN)

	def test_the_check_writes_an_older_copy_again(self):
		self.roll_back(2)
		store.check()
		self.assertEqual(self.on_disk(), WRITTEN)

	def test_a_file_as_written_is_left_alone(self):
		before = self.file.stat().st_mtime_ns
		time.sleep(0.05)
		store.check()
		self.assertEqual(self.file.stat().st_mtime_ns, before)

	def test_a_cleared_file_shown_full_again_is_emptied(self):
		# 2026-11-29: after clearing, events.txt read as the last session's lines for 75 s.
		old = self.file.read_text(encoding="utf-8")
		store.clear_all()
		self.file.write_text(old, encoding="utf-8")
		store.check()
		self.assertEqual(self.on_disk(), [])
		store.append(store.EVENTS, "new")
		self.assertEqual(self.on_disk(), ["new"])

	def test_a_file_rewritten_whole_loses_none(self):
		self.roll_back()
		store.write(store.STATS, "Viewers: 5\n")
		store.rewrite(store.EVENTS, lambda text: "LINE 3" if text == "line 3" else None)
		self.assertEqual(self.on_disk(), ["line 1", "line 2", "LINE 3"])
		self.assertEqual(store.read_entries(store.STATS), ["Viewers: 5"])

	def test_the_backup_holds_what_was_written(self):
		self.roll_back()
		target = store.archive_session("host")
		self.assertEqual((target / store.EVENTS).read_text(encoding="utf-8").splitlines(), WRITTEN)

	def test_files_kept_from_before_are_read_from_the_folder(self):
		store.forget()
		with open(self.file, "ab") as handle:
			handle.write("line 4\r\n".encode())
		self.assertEqual(store.read_entries(store.EVENTS), WRITTEN + ["line 4"])

	def test_another_folder_is_read_anew(self):
		other = tempfile.TemporaryDirectory()
		self.addCleanup(other.cleanup)
		(Path(other.name) / store.EVENTS).write_text("elsewhere\n", encoding="utf-8")
		store.set_folder(other.name)
		self.assertEqual(store.read_entries(store.EVENTS), ["elsewhere"])


class Guarding(unittest.TestCase):
	def setUp(self):
		# A guard left by a session of another test waits its 5 s.
		store.stop_guarding()
		folder = tempfile.TemporaryDirectory()
		self.addCleanup(folder.cleanup)
		self.addCleanup(store.forget)
		self.addCleanup(store.stop_guarding)
		for name, value in (("CHECK_EVERY", 0.05), ("KEEP_CHECKING", 0.5)):
			self.addCleanup(setattr, store, name, getattr(store, name))
			setattr(store, name, value)
		store.set_folder(folder.name)
		store.guard()
		store.ensure_files_exist()
		self.file = store.path(store.COMMENTS)
		for line in WRITTEN:
			store.append(store.COMMENTS, line)

	def roll_back(self):
		self.file.write_text("line 1\n", encoding="utf-8")

	def as_written(self):
		return self.file.read_text(encoding="utf-8").splitlines() == WRITTEN

	def test_the_files_are_written_again_while_the_session_runs(self):
		self.roll_back()
		self.assertTrue(feed.wait_until(self.as_written, timeout=2))

	def test_and_a_while_after_it_ended(self):
		store.guard_a_while()
		self.roll_back()
		self.assertTrue(feed.wait_until(self.as_written, timeout=2))

	def test_then_the_files_are_the_truth_again(self):
		store.guard_a_while()
		time.sleep(0.8)
		self.roll_back()
		time.sleep(0.3)
		self.assertEqual(store.read_entries(store.COMMENTS), ["line 1"])

	def test_a_new_session_keeps_guarding(self):
		store.guard_a_while()
		store.guard()
		time.sleep(0.8)
		self.roll_back()
		self.assertTrue(feed.wait_until(self.as_written, timeout=2))

	def test_closing_nvda_checks_once_more(self):
		self.roll_back()
		store.stop_guarding()
		self.assertTrue(self.as_written())
