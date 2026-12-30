"""The text files kept as the add-on wrote them while a synchronized folder (pCloud
Drive) shows an older copy of them for a while (F46)."""

import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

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
		self.assertTrue(store.archive_session("host"))
		(target,) = (store.folder / store.BACKUPS_DIR_NAME).iterdir()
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


class OutOfReach(unittest.TestCase):
	"""A folder or a file that cannot be read or written for a while (pCloud)."""

	def setUp(self):
		root = tempfile.TemporaryDirectory()
		self.addCleanup(root.cleanup)
		self.addCleanup(store.forget)
		self.folder = Path(root.name) / "texts"
		self.folder.mkdir()
		self.file = self.folder / store.COMMENTS
		self.file.write_text("kept 1\nkept 2\n", encoding="utf-8")
		store.set_folder(self.folder)
		store.forget()

	def lines(self):
		return self.file.read_text(encoding="utf-8").splitlines()

	def unreadable(self):
		return mock.patch.object(Path, "read_text", side_effect=PermissionError("busy"))

	def test_a_file_that_could_not_be_read_is_not_written_over(self):
		with self.unreadable():
			self.assertEqual(store.read_entries(store.COMMENTS), [])
			store.append(store.COMMENTS, "new")
			store.check()
		store.check()
		self.assertEqual(self.lines(), ["kept 1", "kept 2", "new"])
		self.assertEqual(store.read_entries(store.COMMENTS), ["kept 1", "kept 2", "new"])

	def test_nor_is_one_whose_folder_was_gone(self):
		away = self.folder.with_name("away")
		self.folder.rename(away)
		self.assertEqual(store.read_entries(store.COMMENTS), [])
		away.rename(self.folder)
		store.check()
		store.append(store.COMMENTS, "new")
		self.assertEqual(self.lines(), ["kept 1", "kept 2", "new"])

	def test_an_unreadable_file_is_not_renamed_in_or_archived_as_empty(self):
		with self.unreadable():
			self.assertFalse(store.rewrite(store.COMMENTS, lambda line: "changed"))
			self.assertFalse(store.archive_session("host"))
		self.assertFalse((self.folder / store.BACKUPS_DIR_NAME).exists())
		self.assertEqual(self.lines(), ["kept 1", "kept 2"])

	def test_files_out_of_reach_are_not_archived_and_empty_ones_need_not_be(self):
		away = self.folder.with_name("away")
		self.folder.rename(away)
		self.assertFalse(store.archive_session("host"))
		away.rename(self.folder)
		self.file.write_text("", encoding="utf-8")
		self.assertTrue(store.archive_session("host"))
		self.assertFalse((self.folder / store.BACKUPS_DIR_NAME).exists())

	def test_a_line_that_could_not_be_written_is_written_by_the_check(self):
		store.append(store.COMMENTS, "before")
		away = self.folder.with_name("away")
		self.folder.rename(away)
		for line in ("missed 1", "missed 2"):
			with self.assertRaises(OSError):
				store.append(store.COMMENTS, line)
		self.assertEqual(store.read_entries(store.COMMENTS)[-1], "missed 2")
		away.rename(self.folder)
		store.check()
		self.assertEqual(self.lines(), ["kept 1", "kept 2", "before", "missed 1", "missed 2"])

	def test_a_text_of_the_same_size_that_could_not_be_written_is_written_later(self):
		# F94: "10 diamonds" stayed in the file for ever in place of "15 diamonds".
		for again in (lambda: store.write(store.TOP_GIFTERS, "Alice: 15\n"), store.check):
			store.write(store.TOP_GIFTERS, "Alice: 10\n")
			with mock.patch.object(store, "open", side_effect=PermissionError("busy"), create=True):
				with self.assertRaises(PermissionError):
					store.write(store.TOP_GIFTERS, "Alice: 15\n")
			again()
			self.assertEqual(store.path(store.TOP_GIFTERS).read_text(encoding="utf-8"), "Alice: 15\n")

	def test_a_line_for_a_file_never_read_waits_for_it(self):
		away = self.folder.with_name("away")
		self.folder.rename(away)
		for line in ("missed 1", "missed 2"):
			with self.assertRaises(OSError):
				store.append(store.COMMENTS, line)
		away.rename(self.folder)
		store.check()
		self.assertEqual(self.lines(), ["kept 1", "kept 2", "missed 1", "missed 2"])
		store.append(store.COMMENTS, "new")
		self.assertEqual(self.lines()[-2:], ["missed 2", "new"])

	def test_the_first_line_is_there_while_the_file_is_read_again(self):
		# F100
		(store.folder / "comments.txt").write_text("kept\n", encoding="utf-8")
		self.assertEqual(store.read_entries("comments.txt"), ["kept"])
		seen = []
		read = store._read

		def looked_at_meanwhile(name):
			now = read(name)
			seen.append(store.read_entries(name))
			return now

		with mock.patch.object(store, "_read", looked_at_meanwhile):
			store.append("comments.txt", "new")
		self.assertEqual(seen, [["kept", "new"]] * 2)
		self.assertEqual(store.read_entries("comments.txt"), ["kept", "new"])
		store.append("comments.txt", "next")
		self.assertEqual(store.read_entries("comments.txt"), ["kept", "new", "next"])
		self.assertEqual((store.folder / "comments.txt").read_text(encoding="utf-8"), "kept\nnew\nnext\n")

	def test_a_waiting_line_is_written_by_the_next_that_can_be(self):
		with self.unreadable():
			with mock.patch("builtins.open", side_effect=PermissionError("busy")):
				with self.assertRaises(OSError):
					store.append(store.COMMENTS, "missed")
			store.append(store.COMMENTS, "new")
		store.check()
		self.assertEqual(self.lines(), ["kept 1", "kept 2", "missed", "new"])

	def test_files_are_put_aside_only_whole(self):
		(self.folder / store.GIFTS).write_text("a gift\n", encoding="utf-8")
		read = Path.read_text

		def busy(path, *args, **kwargs):
			if path == self.file:
				raise PermissionError("busy")
			return read(path, *args, **kwargs)

		with mock.patch.object(Path, "read_text", busy):
			self.assertFalse(store.put_aside())
		self.assertTrue(store.put_aside())
		(kept,) = (self.folder / store.BACKUPS_DIR_NAME).iterdir()
		self.assertEqual((kept / store.COMMENTS).read_text(encoding="utf-8"), "kept 1\nkept 2\n")
		self.assertEqual((kept / store.GIFTS).read_text(encoding="utf-8"), "a gift\n")

	def test_an_empty_folder_has_nothing_to_put_aside(self):
		self.file.write_text("", encoding="utf-8")
		self.assertTrue(store.put_aside())
		self.assertFalse((self.folder / store.BACKUPS_DIR_NAME).exists())

	def test_closing_nvda_without_a_session_writes_nothing(self):
		self.assertTrue(
			store.rewrite(store.COMMENTS, lambda line: "named anew" if line == "kept 1" else None)
		)
		self.file.write_text("by hand\n", encoding="utf-8")
		store.stop_guarding()
		self.assertEqual(self.lines(), ["by hand"])

	def test_a_new_session_reads_the_files_again(self):
		# Renaming in the settings between two lives left the old text in memory.
		self.assertTrue(
			store.rewrite(store.COMMENTS, lambda line: "named anew" if line == "kept 1" else None)
		)
		self.file.write_text("by hand\n", encoding="utf-8")
		store.guard()
		self.addCleanup(store.stop_guarding)
		store.check()
		self.assertEqual(self.lines(), ["by hand"])

	def test_making_the_files_leaves_one_that_cannot_be_looked_at(self):
		with (
			mock.patch("os.path.exists", return_value=False),
			mock.patch.object(Path, "exists", return_value=False),
		):
			store.ensure_files_exist()
		self.assertEqual(self.lines(), ["kept 1", "kept 2"])
		self.assertTrue((self.folder / store.EVENTS).is_file())

	def test_one_file_that_cannot_be_cleared_does_not_keep_the_others(self):
		(self.folder / store.VISITORS).write_text("old\n", encoding="utf-8")
		self.file.chmod(0o444)
		store.clear_all()
		self.assertEqual((self.folder / store.VISITORS).read_text(encoding="utf-8"), "")
		self.assertEqual(self.lines(), ["kept 1", "kept 2"])
		self.file.chmod(0o666)
		store.check()
		self.assertEqual(self.lines(), [])

	def test_navigation_does_not_wait_for_a_slow_folder(self):
		store.read_entries(store.COMMENTS)
		read = []
		with store._lock:
			reader = threading.Thread(target=lambda: read.append(store.read_entries(store.COMMENTS)))
			reader.start()
			reader.join(2)
		self.assertEqual(read, [["kept 1", "kept 2"]])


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

	def test_what_could_not_be_written_is_not_forgotten(self):
		# F80: the folder away for longer than the files are checked after a session.
		folder, away = store.folder, store.folder.with_name(store.folder.name + "-away")
		folder.rename(away)
		with self.assertRaises(OSError):
			store.append(store.COMMENTS, "line 4")
		store.guard_a_while()
		time.sleep(0.8)
		away.rename(folder)
		self.assertTrue(
			feed.wait_until(
				lambda: self.file.read_text(encoding="utf-8").splitlines() == [*WRITTEN, "line 4"], timeout=2
			)
		)
		time.sleep(0.3)
		self.roll_back()
		self.assertEqual(store.read_entries(store.COMMENTS), ["line 1"])

	def test_kept_files_are_read_before_navigation_asks(self):
		# F81: the first key at a file read it, and waited while a slow folder kept a writer.
		store.stop_guarding()
		self.roll_back()
		store.guard()
		self.assertTrue(feed.wait_until(lambda: set(store.SESSION_FILES) <= set(store._memory), timeout=2))
		read = []
		with store._lock:
			reader = threading.Thread(target=lambda: read.append(store.read_entries(store.COMMENTS)))
			reader.start()
			reader.join(2)
		self.assertEqual(read, [["line 1"]])

	def test_a_file_only_read_is_never_written_over(self):
		# F94: read at the start as an older copy, it came to be written over the newer.
		store.stop_guarding()
		newer = self.file.read_text(encoding="utf-8")
		self.roll_back()
		store.guard()
		self.assertTrue(feed.wait_until(lambda: set(store.SESSION_FILES) <= set(store._memory), timeout=2))
		self.file.write_text(newer, encoding="utf-8")
		time.sleep(0.3)
		self.assertTrue(self.as_written())
		store.append(store.COMMENTS, "line 4")
		self.assertEqual(self.file.read_text(encoding="utf-8").splitlines(), [*WRITTEN, "line 4"])

	def kept(self, lines):
		"""A new session with the files kept, once it has read them."""
		store.stop_guarding()
		self.file.write_text("".join(line + "\n" for line in lines), encoding="utf-8")
		store.guard()
		self.assertTrue(feed.wait_until(lambda: set(store.SESSION_FILES) <= set(store._memory), timeout=2))

	def test_a_newer_copy_that_comes_as_the_first_line_is_added_stays(self):
		self.kept(WRITTEN[:1])
		looked = []

		def then_newer(look):
			def looking(name, *args):
				answer = look(name, *args)
				if name == store.COMMENTS and not looked:
					looked.append(name)
					self.file.write_text("".join(line + "\n" for line in WRITTEN), encoding="utf-8")
				return answer

			return looking

		looks = {name: then_newer(getattr(store, name)) for name in ("_as_written", "_read")}
		with mock.patch.multiple(store, **looks):
			store.append(store.COMMENTS, "line 4")
			store.append(store.COMMENTS, "line 5")
			time.sleep(0.2)
		self.assertEqual(looked, [store.COMMENTS])
		self.assertEqual(self.file.read_text(encoding="utf-8").splitlines(), [*WRITTEN, "line 4", "line 5"])

	def test_an_older_copy_there_for_the_first_line_loses_none(self):
		self.kept(WRITTEN)
		self.file.write_text("line 1\nline 2\n", encoding="utf-8")
		store.append(store.COMMENTS, "line 4")
		self.assertEqual(self.file.read_text(encoding="utf-8").splitlines(), [*WRITTEN, "line 4"])

	def test_another_copy_shown_around_the_first_line_loses_none(self):
		# An older one before the line is added, one without the line after it.
		for at, shown in ((1, WRITTEN[:1]), (2, WRITTEN), (2, WRITTEN[:1]), (2, [])):
			with self.subTest(at=at, shown=shown):
				self.kept(WRITTEN)
				looked, read = [], store._read

				def look(name):
					looked.append(name)
					text = "".join(line + "\n" for line in shown)
					if name == store.COMMENTS and looked.count(name) == at == 2:
						self.file.write_text(text, encoding="utf-8")
					answer = read(name)
					if name == store.COMMENTS and looked.count(name) == at == 1:
						self.file.write_text(text, encoding="utf-8")
					return answer

				with mock.patch.object(store, "_read", look):
					store.append(store.COMMENTS, "line 4")
				time.sleep(0.2)
				self.assertEqual(self.file.read_text(encoding="utf-8").splitlines(), [*WRITTEN, "line 4"])
				self.assertEqual(store.read_entries(store.COMMENTS), [*WRITTEN, "line 4"])

	def test_navigation_does_not_wait_for_a_file_read_again(self):
		self.kept(WRITTEN)
		reading, go_on = threading.Event(), threading.Event()
		self.addCleanup(go_on.set)
		read_text = Path.read_text

		def slow(path, *args, **kwargs):
			if threading.current_thread() is not threading.main_thread():
				reading.set()
				go_on.wait(5)
			return read_text(path, *args, **kwargs)

		with mock.patch.object(Path, "read_text", slow):
			self.file.write_text("line 1\n", encoding="utf-8")
			writer = threading.Thread(target=store.append, args=(store.COMMENTS, "line 4"))
			writer.start()
			self.assertTrue(reading.wait(2))
			time.sleep(0.1)
			started = time.monotonic()
			lines = store.read_entries(store.COMMENTS)
			self.assertLess(time.monotonic() - started, 1)
			go_on.set()
			writer.join(5)
		self.assertEqual(lines[:3], WRITTEN)

	def test_navigation_sees_the_newer_copy_once_it_is_there(self):
		self.kept(WRITTEN[:1])
		self.file.write_text("".join(line + "\n" for line in WRITTEN), encoding="utf-8")
		self.assertTrue(feed.wait_until(lambda: store.read_entries(store.COMMENTS) == WRITTEN, timeout=2))

	def test_reading_the_kept_files_holds_nobody(self):
		# F94: the main thread makes the missing files while the first is being read.
		store.stop_guarding()
		reading, go_on = threading.Event(), threading.Event()
		self.addCleanup(go_on.set)
		read_text = Path.read_text

		def slow(path, *args, **kwargs):
			if threading.current_thread() is not threading.main_thread():
				reading.set()
				go_on.wait(5)
			return read_text(path, *args, **kwargs)

		with mock.patch.object(Path, "read_text", slow):
			store.guard()
			self.assertTrue(reading.wait(2))
			started = time.monotonic()
			store.ensure_files_exist()
			store.append(store.COMMENTS, "line 4")
			self.assertLess(time.monotonic() - started, 1)
			go_on.set()
			self.assertTrue(
				feed.wait_until(lambda: set(store.SESSION_FILES) <= set(store._memory), timeout=2)
			)
		self.assertEqual(store.read_entries(store.COMMENTS), [*WRITTEN, "line 4"])

	def test_closing_nvda_checks_once_more(self):
		self.roll_back()
		store.stop_guarding()
		self.assertTrue(self.as_written())
