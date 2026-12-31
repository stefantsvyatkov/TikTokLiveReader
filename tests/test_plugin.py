"""The add-on's scripts: switching on and off, navigation, clearing, archiving, settings."""

import array
import dataclasses
import importlib.util
import json
import re
import shutil
import stat
import sys
import tempfile
import threading
import time
import types
import unittest
from unittest import mock
from pathlib import Path

from . import feed as f
from . import support
from .test_recorder import FAKE_FFMPEG, room_info

G = support.load("globalPlugin")
settings = f.addon_settings
store = f.store
announcer = f.announcer
alice, bob = f.user("Alice"), f.user("Bob")
BASE_GESTURES = {"kb:NVDA+control+shift+t", "kb:NVDA+control+shift+l", "kb:NVDA+shift+control+e"}


class Gesture:
	sent = False

	def send(self):
		self.sent = True


def make_plugin(**sections):
	log_dir = f.fresh_log_dir()
	main = {"username": "host", "text_files_destination": str(log_dir)}
	main.update(sections.pop("main", {}))
	for path in (settings.CONFIG_PATH, settings.POSITIONS_PATH):
		if path.exists():
			path.unlink()
	f.write_settings(main=main, **sections)
	support.spoken.clear()
	support.dialogs.clear()
	return G.GlobalPlugin(), log_dir


def said(text):
	return lambda: text in support.spoken


class PluginTest(unittest.TestCase):
	def start(self, plugin, *frames, lines=None, end="hold", room=1, **losing):
		"""Switch on with a held replay; wait until connected and ``lines`` comments are logged."""
		self.replay = f.replaying(*frames, end=end, room=room, **losing)
		self.replay.__enter__()
		self.addCleanup(self.stop, plugin)
		plugin.script_toggleActive(None)
		self.assertTrue(f.wait_until(said("Connected to user: host")), support.spoken)
		if lines is not None:
			self.assertTrue(f.wait_until(lambda: len(self.read(plugin, "comments.txt")) >= lines))

	def stop(self, plugin):
		if plugin.active:
			plugin.script_toggleActive(None)
		self.replay.__exit__(None, None, None)

	def shorten_pauses(self, seconds=0.05):
		"""The pauses between the tries to connect."""
		for name in ("RETRY_PAUSE", "LATER_PAUSE"):
			self.addCleanup(setattr, f.addon_session, name, getattr(f.addon_session, name))
			setattr(f.addon_session, name, seconds)

	def read(self, plugin, name):
		path = store.path(name)
		return path.read_text(encoding="utf-8").splitlines() if path.exists() else []


class SwitchingOnAndOff(PluginTest):
	def test_switching_off_closes_the_connection_at_once(self):
		# F1, F27: 1.8 left the connection open and froze NVDA for 3 s.
		plugin, _ = make_plugin()
		with f.replaying(end="hold") as session:
			plugin.script_toggleActive(None)
			self.assertTrue(f.wait_until(said("Connected to user: host")))
			started = time.perf_counter()
			plugin.script_toggleActive(None)
			self.assertLess(time.perf_counter() - started, 0.5)
			session.threads[0].join(5)
			self.assertFalse(session.threads[0].is_alive())

	def test_an_old_connection_ending_does_not_end_the_new_session(self):
		# F2
		plugin, _ = make_plugin()
		with f.replaying(end="hold") as old:
			plugin.script_toggleActive(None)
			self.assertTrue(f.wait_until(said("Connected to user: host")))
			plugin.script_toggleActive(None)
			support.spoken.clear()
			with f.replaying(end="hold") as new:
				plugin.script_toggleActive(None)
				self.assertTrue(f.wait_until(said("Connected to user: host")))
				old.release.set()
				time.sleep(0.5)
				self.assertNotIn("The live has ended", support.spoken)
				self.assertTrue(plugin.active)
				new.release.set()
				self.assertTrue(f.wait_until(said("The live has ended")), support.spoken)

	def test_refuses_without_a_user_name(self):
		plugin, _ = make_plugin(main={"username": ""})
		plugin.script_toggleActive(None)
		self.assertEqual(support.spoken, ["Please enter a valid username"])
		self.assertFalse(plugin.active)

	def test_on_and_off(self):
		plugin, _ = make_plugin()
		self.start(plugin)
		self.assertTrue(plugin.active)
		self.assertIn("kb:control+shift+downArrow", plugin.boundGestures)
		plugin.script_toggleActive(None)
		self.assertEqual(
			support.spoken, ["TikTok Live Reader On", "Connected to user: host", "TikTok Live Reader Off"]
		)
		self.assertEqual(set(plugin.boundGestures), BASE_GESTURES)

	def test_stream_end_switches_off(self):
		plugin, _ = make_plugin()
		with f.replaying(f.comment(alice, "bye")):
			plugin.script_toggleActive(None)
			self.assertTrue(f.wait_until(said("The live has ended")), support.spoken)
		self.assertEqual(
			support.spoken, ["TikTok Live Reader On", "Connected to user: host", "The live has ended"]
		)
		self.assertFalse(plugin.active)
		self.assertEqual(set(plugin.boundGestures), BASE_GESTURES)

	PUZZLE = "TikTok ended the live after a failed inactivity check."

	def alarms(self, replay):
		return [name for name, how in replay.sounds.played if how == "now"]

	def test_a_live_ended_for_the_puzzle_sounds_the_alarm_three_times(self):
		plugin, _ = make_plugin()
		with mock.patch.object(announcer, "ALARM_PAUSE", 0.05):
			with f.replaying(f.comment(alice, "bye"), f.live_ended_by_puzzle()) as replay:
				plugin.script_toggleActive(None)
				self.assertTrue(f.wait_until(lambda: len(self.alarms(replay)) == 3), replay.sounds.played)
				time.sleep(0.2)
		self.assertEqual(self.alarms(replay), [announcer.PUZZLE_SOUND] * 3)
		self.assertEqual(support.spoken, ["TikTok Live Reader On", "Connected to user: host", self.PUZZLE])
		self.assertFalse(plugin.active)
		self.assertEqual(set(plugin.boundGestures), BASE_GESTURES)

	def test_a_live_the_streamer_ended_sounds_no_alarm(self):
		plugin, _ = make_plugin()
		with mock.patch.object(announcer, "ALARM_PAUSE", 0.05):
			with f.replaying(f.comment(alice, "bye"), f.live_ended()) as replay:
				plugin.script_toggleActive(None)
				self.assertTrue(f.wait_until(said("The live has ended")), support.spoken)
				time.sleep(0.3)
		self.assertEqual(self.alarms(replay), [])
		self.assertNotIn(self.PUZZLE, support.spoken)

	def test_switching_on_again_stops_the_alarm(self):
		plugin, _ = make_plugin()
		with mock.patch.object(announcer, "ALARM_PAUSE", 0.3):
			with f.replaying(f.live_ended_by_puzzle()) as replay:
				plugin.script_toggleActive(None)
				self.assertTrue(f.wait_until(said(self.PUZZLE)), support.spoken)
				with f.replaying(end="hold") as again:
					plugin.script_toggleActive(None)
					time.sleep(1)
					self.assertEqual(self.alarms(replay), [announcer.PUZZLE_SOUND])
					self.assertEqual(self.alarms(again), [])
					plugin.script_toggleActive(None)

	def test_the_alarm_is_windows_ring_made_louder_without_clipping(self):
		self.assertEqual(announcer.PUZZLE_SOUND.name, "Ring10.wav")
		samples = array.array("h", [1000, -1000, 20000, -20000])
		louder = array.array("h")
		louder.frombytes(announcer._louder(samples.tobytes(), 4.5))
		self.assertEqual(list(louder), [4500, -4500, 32767, -32768])

	def test_a_connection_closed_while_the_live_goes_on_connects_again(self):
		# F44: on 2026-11-22 TikTok closed the connection cleanly while the live went on.
		self.addCleanup(setattr, f.addon_session, "RETRY_PAUSE", f.addon_session.RETRY_PAUSE)
		f.addon_session.RETRY_PAUSE = 0.1
		plugin, _ = make_plugin()
		with f.replaying(f.comment(alice, "x"), end="close"):
			plugin.script_toggleActive(None)
			self.assertTrue(
				f.wait_until(lambda: support.spoken.count("Connected to user: host") == 2), support.spoken
			)
			self.assertIn("Attempting to connect...", support.spoken)
			self.assertNotIn("The live has ended", support.spoken)
			self.assertTrue(plugin.active)
			plugin.script_toggleActive(None)

	def test_failed_connection_switches_off(self):
		plugin, _ = make_plugin(behavior={"retry_count": 1})
		with f.replaying(end="error"):
			plugin.script_toggleActive(None)
			self.assertTrue(f.wait_until(said("Connection unsuccessful.")), support.spoken)
		self.assertFalse(plugin.active)

	def test_report_viewers(self):
		plugin, _ = make_plugin()
		self.start(plugin, f.viewers(37))
		self.assertTrue(f.wait_until(lambda: f.pipeline.viewer_count == 37))
		plugin.script_reportViewers(None)
		self.assertEqual(support.spoken[-1], "37 viewers")


class LosingTheConnection(PluginTest):
	"""F90: 3 tries were over in some 6 s, and the add-on went off in the middle of a live."""

	def test_a_live_lost_is_tried_for_longer_and_said_once(self):
		self.shorten_pauses()
		plugin, _log_dir = make_plugin(behavior={"retry_count": 2})
		self.start(plugin, f.comment(alice, "x"), end="drop", failures=3, keep_trying=60)
		again = f.wait_until(lambda: support.spoken.count("Connected to user: host") == 2, 40)
		self.assertTrue(again, support.spoken)
		self.assertEqual(support.spoken.count("Attempting to connect..."), 1)
		self.assertTrue(plugin.active)

	def test_not_for_ever(self):
		self.shorten_pauses()
		plugin, log_dir = make_plugin(behavior={"retry_count": 2, "backup_sessions": True})
		self.start(plugin, f.comment(alice, "x"), end="drop", failures=1000, keep_trying=0.5)
		self.assertTrue(f.wait_until(said("Connection unsuccessful.")), support.spoken)
		self.assertFalse(plugin.active)
		self.assertTrue(f.wait_until(lambda: (log_dir / "Backups").is_dir()))

	def test_for_two_minutes_and_the_later_tries_10_s_apart(self):
		pauses, connected = [], iter([True])
		run = f.addon_session._Run()
		clock = types.SimpleNamespace(time=time.time, monotonic=lambda: sum(pauses))
		run.stopped = types.SimpleNamespace(wait=pauses.append)

		def new_client(_username, _classes, _deliver, on_connected, _on_stream_end):
			def connect():
				if next(connected, False):
					on_connected(95)
				raise ConnectionError("no internet")

			return types.SimpleNamespace(run=connect)

		said = []
		with (
			mock.patch.object(f.addon_session, "time", clock),
			mock.patch.object(f.addon_session, "_current", run),
			mock.patch.object(f.addon_session.tiktok_adapter, "new_client", new_client),
		):
			f.addon_session._runner(
				run,
				"host",
				lambda: said.append("connected"),
				lambda: said.append("retry"),
				lambda: said.append("fail"),
			)
		self.assertEqual(said, ["connected", "retry", "fail"])
		self.assertEqual(pauses, [3, 3] + [10] * 12)

	def test_the_first_connection_is_tried_as_the_settings_say(self):
		self.shorten_pauses()
		plugin, _log_dir = make_plugin(behavior={"retry_count": 3})
		with f.replaying(end="refused", keep_trying=10):
			plugin.script_toggleActive(None)
			self.assertTrue(f.wait_until(said("Connection unsuccessful.")), support.spoken)
		self.assertEqual(support.spoken.count("Attempting to connect..."), 2)


class Navigation(PluginTest):
	def setUp(self):
		self.plugin, _ = make_plugin()
		self.start(
			self.plugin, f.comment(alice, "one"), f.comment(bob, "two"), f.comment(alice, "three"), lines=3
		)
		support.spoken.clear()

	def assertSaid(self, pattern):
		self.assertRegex(support.spoken[-1], pattern)

	def test_items(self):
		p = self.plugin
		p.script_nextItem(None)
		self.assertSaid(r"^Alice: one  \d\d:\d\d:\d\d \(1 of 3\)$")
		p.script_nextItem(None)
		self.assertSaid(r"^Bob: two  .* \(2 of 3\)$")
		p.script_lastItem(None)
		self.assertSaid(r"\(3 of 3\)$")
		p.script_nextItem(None)
		self.assertSaid(r"\(3 of 3\)$")
		p.script_firstItem(None)
		self.assertSaid(r"\(1 of 3\)$")
		p.script_prevItem(None)
		self.assertSaid(r"\(1 of 3\)$")

	def test_a_damaged_line_does_not_stop_navigation(self):
		# F30: two lines written at the same moment once cut a line inside a character.
		with open(store.path("comments.txt"), "ab") as handle:
			handle.write(b"Bob: \xf0\x9f broken  10:00:00\nAlice: four  10:00:01\n")
		# Read as a file kept from before: within a session what was written is read (F46).
		store.forget()
		p = self.plugin
		p.script_lastItem(None)
		self.assertSaid(r"^Alice: four  .* \(5 of 5\)$")
		p.script_prevItem(None)
		self.assertSaid(r"^Bob: � broken  .* \(4 of 5\)$")

	def test_files_wrap_around(self):
		p = self.plugin
		p.script_nextFile(None)
		self.assertEqual(support.spoken[-1], "Events")
		p.script_prevFile(None)
		p.script_prevFile(None)
		self.assertEqual(support.spoken[-1], "Visitors")

	def test_empty_file(self):
		p = self.plugin
		p.script_nextFile(None)
		p.script_nextFile(None)
		self.assertEqual(support.spoken[-1], "Followers")
		p.script_nextItem(None)
		self.assertEqual(support.spoken[-1], "No entries")

	def test_stats_lines_have_no_position(self):
		p = self.plugin
		while support.spoken[-1:] != ["Stats"]:
			p.script_nextFile(None)
		p.script_nextItem(None)
		self.assertEqual(support.spoken[-1], "Viewers: 0")

	def test_a_place_past_the_end_goes_to_the_last_line(self):
		# F76: a file kept from before, then shortened, or a top list a viewer left.
		for script in (self.plugin.script_nextItem, self.plugin.script_prevItem):
			self.plugin.index = 10
			script(None)
			self.assertSaid(r"^Alice: three  .* \(3 of 3\)$")
		self.plugin.script_prevItem(None)
		self.assertSaid(r"\(2 of 3\)$")

	def test_each_file_keeps_its_own_position(self):
		p = self.plugin
		p.script_nextItem(None)
		p.script_nextItem(None)
		p.script_nextFile(None)
		p.script_prevFile(None)
		p.script_nextItem(None)
		self.assertSaid(r"\(3 of 3\)$")


class Positions(PluginTest):
	def test_kept_across_sessions_when_clearing_is_off(self):
		off = {"behavior": {"clear_on_start": False}}
		plugin, log_dir = make_plugin(**off)
		self.start(plugin, f.comment(alice, "one"), f.comment(bob, "two"), f.comment(alice, "three"), lines=3)
		plugin.script_nextItem(None)
		plugin.script_nextItem(None)
		self.stop(plugin)
		saved = json.loads(settings.POSITIONS_PATH.read_text(encoding="utf-8"))
		self.assertEqual(saved["files"]["comments"], {"line": 1})

		f.write_settings(main={"username": "host", "text_files_destination": str(log_dir)}, **off)
		again = G.GlobalPlugin()
		self.start(again, lines=3)
		support.spoken.clear()
		again.script_nextItem(None)
		self.assertRegex(support.spoken[-1], r"\(3 of 3\)$")

	def test_the_events_file_keeps_its_place_too(self):
		# F41: the events file's line was not saved, so it started again at the first.
		off = {"behavior": {"clear_on_start": False}}
		plugin, log_dir = make_plugin(**off)
		self.start(plugin, f.comment(alice, "one"), f.comment(bob, "two"), f.comment(alice, "three"), lines=3)
		self.assertTrue(f.wait_until(lambda: len(self.read(plugin, "events.txt")) == 3))
		plugin.script_nextFile(None)
		plugin.script_nextItem(None)
		plugin.script_nextItem(None)
		self.stop(plugin)

		f.write_settings(main={"username": "host", "text_files_destination": str(log_dir)}, **off)
		again = G.GlobalPlugin()
		self.start(again, lines=3)
		again.script_nextFile(None)
		again.script_nextItem(None)
		self.assertRegex(support.spoken[-1], r"^Alice: three  .* \(3 of 3\)$")

	def test_cleared_files_are_read_from_their_first_line(self):
		# F41: the next session's navigation went on from the line the previous one had reached.
		plugin, _ = make_plugin()
		self.start(plugin, f.comment(alice, "one"), f.comment(bob, "two"), f.comment(alice, "three"), lines=3)
		self.assertTrue(f.wait_until(lambda: len(self.read(plugin, "events.txt")) == 3))
		plugin.script_nextFile(None)
		plugin.script_lastItem(None)
		plugin.script_nextFile(None)
		plugin.script_prevFile(None)
		self.stop(plugin)

		self.start(plugin, f.comment(bob, "new"), f.comment(alice, "newer"), lines=2)
		self.assertTrue(f.wait_until(lambda: len(self.read(plugin, "events.txt")) == 2))
		plugin.script_nextItem(None)
		self.assertRegex(support.spoken[-1], r"^Bob: new  .* \(1 of 2\)$")

	def test_top_lists_of_another_live_are_read_from_their_first_line(self):
		top = [name for _label, name in G.FILES].index("top gifters.txt")
		for elsewhere, room in ((True, 41), (False, 43)):
			with self.subTest(elsewhere=elsewhere):
				plugin, _ = make_plugin(behavior={"clear_on_start": False})
				gifts = [f.gift(f.user(name), "Rose", 5, 1) for name in ("Alice", "Bob", "Carol")]
				self.start(plugin, *gifts, room=room)
				self.assertTrue(f.wait_until(lambda: len(self.read(plugin, "gifts.txt")) == 3))
				f.pipeline.write_top_files()
				while plugin.currentFileIndex != top:
					plugin.script_nextFile(None)
				plugin.script_lastItem(None)
				self.assertRegex(support.spoken[-1], r"\(3 of 3\)$")
				if elsewhere:
					plugin.script_nextFile(None)
				self.stop(plugin)

				support.spoken.clear()
				self.start(plugin, f.gift(bob, "Rose", 5, 2), room=room + 1)
				self.assertTrue(f.wait_until(lambda: len(self.read(plugin, "gifts.txt")) == 4))
				f.pipeline.write_top_files()
				if elsewhere:
					plugin.script_prevFile(None)
				plugin.script_nextItem(None)
				self.assertEqual(support.spoken[-1], "Bob: 10 diamonds (1 of 1)")
				self.stop(plugin)


class Clearing(PluginTest):
	def setUp(self):
		self.plugin, _ = make_plugin()
		self.start(self.plugin, f.comment(alice, "one"), lines=1)

	def test_asks_first(self):
		self.plugin.script_clearTextFiles(None)
		(dialog,) = support.dialogs
		self.assertEqual(dialog.message, "Are you sure you want to delete the contents of all text files?")
		dialog.press("no")
		self.assertEqual(len(self.read(self.plugin, "comments.txt")), 1)

	def test_yes_clears_every_file(self):
		# The stats written once: the next time is 30 s later.
		self.assertTrue(f.wait_until(lambda: "Comments: 1" in self.read(self.plugin, "stats.txt")))
		self.plugin.script_clearTextFiles(None)
		support.dialogs[0].press("yes")
		self.assertEqual(support.spoken[-1], "All files cleared.")
		for path in store.session_files():
			self.assertEqual(path.read_text(encoding="utf-8"), "", path.name)

	def test_the_duration_goes_on(self):
		# F83: it stayed 0:00 until the next connection.
		f.pipeline.connected_at -= 3700
		self.plugin.script_clearTextFiles(None)
		support.dialogs[0].press("yes")
		self.assertEqual(f.pipeline.total_comments, 0)
		self.assertEqual(f.pipeline._duration(), "1:01")


class ClearingDuringLikes(PluginTest):
	def test_likes_being_reported_do_not_come_back(self):
		# Their timer had taken them when the files were cleared.
		pipeline = f.pipeline
		plugin, _ = make_plugin()
		self.start(plugin)
		taken, go_on = threading.Event(), threading.Event()

		def report(key, count):
			taken.set()
			go_on.wait(5)
			store.append(store.LIKES, f"Alice: {count} likes")

		with mock.patch.object(pipeline.like_manager, "_report", report):
			pipeline.like_manager.add("7", 5)
			timer = threading.Thread(target=pipeline.like_manager.flush_pending)
			timer.start()
			self.assertTrue(taken.wait(5))
			threading.Timer(0.5, go_on.set).start()
			plugin._clear_text_files_after_confirmation()
			timer.join(5)
		self.assertEqual(self.read(plugin, "likes.txt"), [])


class Toggles(PluginTest):
	def test_auto_speak_and_sounds_are_saved(self):
		plugin, _ = make_plugin()
		self.start(plugin)
		plugin.script_toggleAutoSpeak(None)
		plugin.script_togglePlaySounds(None)
		self.assertEqual(support.spoken[-2:], ["Auto speak On", "Sounds On"])
		saved = settings.load()
		self.assertTrue(saved.auto_speak_enabled)
		self.assertTrue(saved.play_sounds)
		plugin.script_toggleAutoSpeak(None)
		self.assertEqual(support.spoken[-1], "Auto speak Off")

	def test_toggles_pass_the_key_through_when_off(self):
		plugin, _ = make_plugin()
		gesture = Gesture()
		plugin.script_toggleAutoSpeak(gesture)
		self.assertTrue(gesture.sent)
		self.assertEqual(support.spoken, [])

	def test_auto_speak_reads_new_events_aloud(self):
		plugin, _ = make_plugin(auto_speak={"enabled": True})
		self.start(plugin, 0.3, f.comment(alice, "hello"))
		self.assertTrue(f.wait_until(said("Alice: hello"), timeout=5), support.spoken)

	def test_auto_speak_switched_on_and_off_during_the_live(self):
		plugin, _ = make_plugin()
		self.start(
			plugin,
			f.comment(alice, "before"),
			1,
			f.comment(alice, "during"),
			1,
			f.comment(alice, "after"),
			lines=1,
		)
		plugin.script_toggleAutoSpeak(None)
		self.assertTrue(f.wait_until(said("Alice: during"), timeout=5), support.spoken)
		plugin.script_toggleAutoSpeak(None)
		self.assertTrue(f.wait_until(lambda: len(self.read(plugin, "comments.txt")) == 3, timeout=5))
		time.sleep(0.3)
		self.assertNotIn("Alice: before", support.spoken)
		self.assertNotIn("Alice: after", support.spoken)


class Archiving(PluginTest):
	def archives(self, log_dir):
		backups = log_dir / "Backups"
		return sorted(backups.iterdir()) if backups.exists() else []

	def test_switching_off_archives_the_session(self):
		plugin, log_dir = make_plugin(behavior={"backup_sessions": True})
		self.start(plugin, f.comment(alice, "keep me"), lines=1)
		plugin.script_toggleActive(None)
		(folder,) = self.archives(log_dir)
		self.assertRegex(folder.name, r"^\d{4}-\d\d-\d\d \d\d-\d\d-\d\d host$")
		self.assertIn("keep me", (folder / "comments.txt").read_text(encoding="utf-8"))

	def test_stream_end_archives_the_session(self):
		plugin, log_dir = make_plugin(behavior={"backup_sessions": True})
		with f.replaying(f.comment(alice, "bye")):
			plugin.script_toggleActive(None)
			self.assertTrue(f.wait_until(said("The live has ended")))
		self.assertEqual(len(self.archives(log_dir)), 1)

	def test_nothing_is_archived_when_off(self):
		plugin, log_dir = make_plugin()
		self.start(plugin, f.comment(alice, "x"), lines=1)
		plugin.script_toggleActive(None)
		self.assertEqual(self.archives(log_dir), [])

	def test_a_connection_never_made_is_not_archived(self):
		plugin, log_dir = make_plugin(behavior={"backup_sessions": True, "retry_count": 1})
		with f.replaying(end="refused"):
			plugin.script_toggleActive(None)
			self.assertTrue(f.wait_until(said("Connection unsuccessful.")))
		self.assertEqual(self.archives(log_dir), [])

	def test_a_connection_lost_for_good_is_archived(self):
		plugin, log_dir = make_plugin(behavior={"backup_sessions": True, "retry_count": 1})
		with f.replaying(f.comment(alice, "keep me"), end="error"):
			plugin.script_toggleActive(None)
			self.assertTrue(f.wait_until(said("Connection unsuccessful.")))
			self.assertTrue(f.wait_until(lambda: self.archives(log_dir)))
		(folder,) = self.archives(log_dir)
		self.assertIn("keep me", (folder / "comments.txt").read_text(encoding="utf-8"))

	def test_a_live_restarted_while_connecting_again_is_finished_first(self):
		self.addCleanup(setattr, f.addon_session, "RETRY_PAUSE", f.addon_session.RETRY_PAUSE)
		f.addon_session.RETRY_PAUSE = 0.1
		plugin, log_dir = make_plugin(behavior={"backup_sessions": True})
		self.start(plugin, f.gift(alice, "Rose", 5, 2), f.like(bob, 3, 3), end="restart")
		self.assertTrue(f.wait_until(lambda: support.spoken.count("Connected to user: host") == 2))
		(folder,) = self.archives(log_dir)
		self.assertIn("Bob: 3 likes", (folder / "likes.txt").read_text(encoding="utf-8"))
		self.assertEqual((folder / "top gifters.txt").read_text(encoding="utf-8"), "Alice: 10 diamonds\n")
		self.assertEqual((folder / "top likes.txt").read_text(encoding="utf-8"), "Bob: 3\n")
		self.assertIn("Diamonds: 10", (folder / "stats.txt").read_text(encoding="utf-8"))
		self.assertEqual((self.read(plugin, "top gifters.txt"), self.read(plugin, "top likes.txt")), ([], []))
		self.assertIn("Diamonds: 0", self.read(plugin, "stats.txt"))

	def test_a_session_that_could_not_be_archived_is_before_its_files_are_cleared(self):
		plugin, log_dir = make_plugin(behavior={"backup_sessions": True})
		self.start(plugin, f.comment(alice, "keep me"), lines=1)
		with mock.patch.object(store, "_archive", side_effect=OSError("out of reach")):
			plugin.script_toggleActive(None)
		self.assertEqual(self.archives(log_dir), [])
		self.replay.__exit__(None, None, None)
		support.spoken.clear()
		with f.replaying(end="hold", room=2):
			plugin.script_toggleActive(None)
			self.assertTrue(f.wait_until(said("Connected to user: host")))
			(folder,) = self.archives(log_dir)
			self.assertIn("keep me", (folder / "comments.txt").read_text(encoding="utf-8"))
			self.assertEqual(self.read(plugin, "comments.txt"), [])
			plugin.script_toggleActive(None)
		self.assertEqual(len(self.archives(log_dir)), 2)

	def test_files_that_still_cannot_be_archived_are_not_cleared(self):
		plugin, log_dir = make_plugin(behavior={"backup_sessions": True})
		self.start(plugin, f.comment(alice, "keep me"), lines=1)
		with mock.patch.object(store, "_archive", side_effect=OSError("no room")):
			plugin.script_toggleActive(None)
			self.replay.__exit__(None, None, None)
			support.spoken.clear()
			self.start(plugin, f.comment(bob, "the next live"), lines=1, room=2)
			self.assertIn("keep me", (log_dir / "comments.txt").read_text(encoding="utf-8"))
			self.assertNotEqual(store.folder, log_dir)
		plugin.script_toggleActive(None)
		self.assertEqual(self.archives(log_dir), [])
		self.replay.__exit__(None, None, None)
		support.spoken.clear()
		self.start(plugin, room=3)
		(folder,) = self.archives(log_dir)
		text = (folder / "comments.txt").read_text(encoding="utf-8")
		self.assertIn("keep me", text)
		self.assertNotIn("the next live", text)
		self.assertEqual(self.read(plugin, "comments.txt"), [])

	def test_switching_off_while_a_restarted_live_is_finished_resets_nothing_after(self):
		self.addCleanup(setattr, f.addon_session, "RETRY_PAUSE", f.addon_session.RETRY_PAUSE)
		f.addon_session.RETRY_PAUSE = 0.1
		plugin, _ = make_plugin(behavior={"backup_sessions": True})
		archiving, go_on = threading.Event(), threading.Event()
		archive = store.archive_session

		def slow(username):
			if threading.current_thread() is not threading.main_thread():
				archiving.set()
				go_on.wait(5)
			return archive(username)

		with mock.patch.object(store, "archive_session", slow):
			self.start(plugin, f.gift(alice, "Rose", 5, 2), end="restart")
			self.assertTrue(archiving.wait(5))
			plugin.script_toggleActive(None)
			go_on.set()
			self.replay.__exit__(None, None, None)
		self.assertEqual(f.pipeline.total_diamonds, 10)
		self.assertEqual(self.read(plugin, "top gifters.txt"), ["Alice: 10 diamonds"])

	def test_a_connection_never_made_is_not_taken_for_an_earlier_one(self):
		plugin, log_dir = make_plugin(behavior={"retry_count": 1})
		self.start(plugin, f.comment(alice, "x"), lines=1)
		plugin.script_toggleActive(None)
		self.replay.__exit__(None, None, None)
		plugin._apply_settings(dataclasses.replace(plugin.settings, backup_sessions=True))
		with f.replaying(end="refused"):
			plugin.script_toggleActive(None)
			self.assertTrue(f.wait_until(said("Connection unsuccessful.")))
		time.sleep(0.2)
		self.assertEqual(self.archives(log_dir), [])

	def test_nor_does_it_touch_the_files_kept_of_that_one(self):
		# F82: the duration in stats.txt went on, or came to be nought after a restart of NVDA.
		plugin, log_dir = make_plugin(behavior={"retry_count": 1, "clear_on_start": False})
		self.start(plugin, f.gift(alice, "Rose", 5, 2), room=82)
		self.assertTrue(f.wait_until(lambda: f.pipeline.total_diamonds == 10))
		plugin.script_toggleActive(None)
		self.replay.__exit__(None, None, None)
		f.pipeline.connected_at -= 3600
		names = ("stats.txt", "top gifters.txt")
		before = [self.read(plugin, name) for name in names]
		self.assertIn("Diamonds: 10", before[0])
		for restarted in (False, True):
			with self.subTest(restarted=restarted):
				if restarted:
					f.pipeline.reset_accumulators()
				support.spoken.clear()
				with f.replaying(end="refused"):
					plugin.script_toggleActive(None)
					self.assertTrue(f.wait_until(said("Connection unsuccessful.")))
				time.sleep(0.2)
				self.assertEqual([self.read(plugin, name) for name in names], before)

	def test_closing_nvda_archives_an_active_session(self):
		plugin, log_dir = make_plugin(behavior={"backup_sessions": True})
		self.start(plugin, f.comment(alice, "x"), lines=1)
		plugin.terminate()
		self.assertEqual(len(self.archives(log_dir)), 1)


class Recording(PluginTest):
	def setUp(self):
		self.ffmpeg = support.load("ffmpeg_setup")
		self.addCleanup(setattr, self.ffmpeg, "executable", self.ffmpeg.executable)
		self.ffmpeg.executable = lambda: FAKE_FFMPEG
		self.front = mock.Mock()
		for patch in (
			mock.patch.object(G.gui, "mainFrame", self.front.frame),
			mock.patch.object(G.popup, "bring_to_front", self.front.bring),
		):
			patch.start()
			self.addCleanup(patch.stop)
		self.addCleanup(setattr, G.recorder, "SETTLE", G.recorder.SETTLE)
		G.recorder.SETTLE = 0.3
		self.folder = Path(tempfile.mkdtemp(dir=support.ROOT))

	def plugin(self, **recording):
		plugin, _log_dir = make_plugin(recording=dict({"folder": str(self.folder)}, **recording))
		stream = room_info({"hd": "https://cdn/hd.flv", "ao": "https://cdn/ao.flv"})
		plugin.recording = G.recorder.LiveRecording(room_info=lambda username: stream)
		return plugin

	def record(self, plugin):
		"""Start a recording and wait until it says so."""
		support.spoken.clear()
		plugin.script_toggleRecording(None)
		self.assertTrue(f.wait_until(said("Recording started")), support.spoken)

	def offers(self):
		return [dialog for dialog in support.dialogs if "newer version of FFmpeg" in dialog.message]

	def with_old_ffmpeg(self):
		"""A plugin whose FFmpeg is older than the add-on's; what installs it is noted."""
		folder = self.ffmpeg.folder()
		folder.mkdir(parents=True, exist_ok=True)
		self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
		support.later.clear()
		support.dialogs.clear()
		self.addCleanup(support.later.clear)
		plugin = self.plugin()
		self.installs = []
		plugin._install_ffmpeg = lambda then, otherwise=None: self.installs.append((then, otherwise))
		return plugin

	def test_a_newer_ffmpeg_is_offered_after_the_recording(self):
		plugin = self.with_old_ffmpeg()
		self.start(plugin)
		self.record(plugin)
		support.run_later()
		self.assertEqual(self.offers(), [])
		plugin.script_toggleRecording(None)
		self.assertEqual(support.spoken[-1], "Recording stopped")
		self.assertEqual(self.offers(), [])
		self.assertEqual([call.pause for call in support.later], [G.OFFER_PAUSE])
		support.run_later()
		self.assertEqual(len(self.offers()), 1)
		self.assertIn(f"about {self.ffmpeg.size_mb()} MB", self.offers()[0].message)
		# F101
		frame = self.front.frame
		self.assertEqual(
			self.front.mock_calls,
			[
				mock.call.frame.prePopup(),
				mock.call.frame.GetHandle(),
				mock.call.bring(frame.GetHandle.return_value),
				mock.call.frame.postPopup(),
			],
		)
		self.offers()[0].press("yes")
		self.assertEqual(len(self.installs), 1)
		# Asked no more while it installs, and again after a failure.
		plugin._offer_newer_ffmpeg()
		self.assertEqual(support.later, [])
		self.installs[0][1]()
		plugin._offer_newer_ffmpeg()
		support.run_later()
		self.assertEqual(len(self.offers()), 2)

	def test_a_newer_ffmpeg_declined_is_not_offered_again(self):
		plugin = self.with_old_ffmpeg()
		self.start(plugin)
		self.record(plugin)
		plugin.script_toggleRecording(None)
		support.run_later()
		self.offers()[0].press("no")
		support.run_later()
		self.assertEqual(self.installs, [])
		self.record(plugin)
		plugin.script_toggleRecording(None)
		self.assertEqual(support.later, [])
		self.assertEqual(len(self.offers()), 1)

	def test_a_newer_ffmpeg_is_offered_when_the_live_has_ended(self):
		plugin = self.with_old_ffmpeg()
		self.start(plugin, 1.5, f.live_ended(), end="clean")
		self.record(plugin)
		self.assertTrue(f.wait_until(said("The live has ended")), support.spoken)
		self.assertTrue(f.wait_until(lambda: support.later), support.spoken)
		support.run_later()
		self.assertEqual(len(self.offers()), 1)

	def test_a_newer_ffmpeg_is_offered_when_the_stream_was_lost(self):
		for name, value in (("WATCH", 0.05), ("RESTART_PAUSE", 0.05)):
			self.addCleanup(setattr, G.recorder, name, getattr(G.recorder, name))
			setattr(G.recorder, name, value)
		plugin = self.with_old_ffmpeg()
		answers = ["https://cdn/cut.flv"]
		ended = {**room_info({"hd": "https://cdn/fail.flv"}), "status": G.recorder.ROOM_ENDED}
		plugin.recording = G.recorder.LiveRecording(
			room_info=lambda username: room_info({"hd": answers.pop()}) if answers else ended
		)
		self.start(plugin)
		self.record(plugin)
		self.assertTrue(f.wait_until(said("Recording stopped")), support.spoken)
		self.assertTrue(f.wait_until(lambda: support.later), support.spoken)
		support.run_later()
		self.assertEqual(len(self.offers()), 1)

	def test_the_offer_waits_for_the_next_recording_to_end(self):
		plugin = self.with_old_ffmpeg()
		self.start(plugin)
		self.record(plugin)
		plugin.script_toggleRecording(None)
		self.record(plugin)
		support.run_later()
		self.assertEqual(self.offers(), [])
		(waiting,) = support.later
		plugin.script_toggleRecording(None)
		# The whole pause again, after this one.
		self.assertEqual(len(support.later), 1)
		self.assertIsNot(support.later[0], waiting)
		support.run_later()
		self.assertEqual(len(self.offers()), 1)

	def test_the_offer_comes_when_the_next_recording_cannot_start(self):
		plugin = self.with_old_ffmpeg()
		self.start(plugin)
		self.record(plugin)
		plugin.script_toggleRecording(None)
		answer = threading.Event()
		stream = room_info({"hd": "https://cdn/fail.flv"})
		plugin.recording = G.recorder.LiveRecording(room_info=lambda username: answer.wait(5) and stream)
		plugin.script_toggleRecording(None)
		support.run_later()
		self.assertEqual(self.offers(), [])
		answer.set()
		self.assertTrue(f.wait_until(said("Could not start recording")), support.spoken)
		support.run_later()
		self.assertEqual(len(self.offers()), 1)

	def test_nvda_closing_the_question_does_not_decline(self):
		plugin = self.with_old_ffmpeg()
		self.start(plugin)
		self.record(plugin)
		plugin.script_toggleRecording(None)
		support.run_later()
		# As NVDA closes, before the add-on: gui.message.MessageDialog.closeInstances.
		self.offers()[0].press("no")
		plugin.terminate()
		support.run_later()
		self.assertTrue(self.ffmpeg.newer_available())

	def test_the_offer_waits_for_what_is_open_or_sounding(self):
		plugin = self.with_old_ffmpeg()
		self.start(plugin)
		self.record(plugin)
		plugin.script_toggleRecording(None)
		plugin._settingsDialog = object()
		support.run_later()
		plugin._settingsDialog = None
		plugin._viewerMenuBusy = True
		support.run_later()
		plugin._viewerMenuBusy = False
		with mock.patch.object(type(G.announcer.alarm), "sounding", True):
			support.run_later()
		self.assertEqual(self.offers(), [])
		support.run_later()
		self.assertEqual(len(self.offers()), 1)

	def test_nothing_is_offered_as_nvda_closes(self):
		plugin = self.with_old_ffmpeg()
		self.start(plugin)
		self.record(plugin)
		plugin.script_toggleRecording(None)
		plugin.terminate()
		support.run_later()
		self.assertEqual((self.offers(), support.later), ([], []))

	def finished_recording(self):
		"""The one recording, once FFmpeg has ended its file."""

		def last_lines():
			return [path.read_text(encoding="utf-8").splitlines()[-1:] for path in self.folder.iterdir()]

		self.assertTrue(f.wait_until(lambda: last_lines() == [["done"]]), last_lines())
		return next(self.folder.iterdir())

	def test_a_start_stopped_at_once_does_not_undo_the_next(self):
		# The first start's late "could not start" ended the second recording.
		answers = [threading.Event(), threading.Event()]
		waiting = iter(answers)
		plugin = self.plugin()
		stream = room_info({"hd": "https://cdn/hd.flv"})

		def slow(username):
			next(waiting).wait(5)
			return stream

		plugin.recording = G.recorder.LiveRecording(room_info=slow)
		self.start(plugin)
		for _press in range(3):
			plugin.script_toggleRecording(None)
			time.sleep(0.1)
		answers[0].set()
		time.sleep(0.5)
		answers[1].set()
		self.assertTrue(f.wait_until(said("Recording started")), support.spoken)
		self.assertNotIn("Could not start recording", support.spoken)
		plugin.script_toggleRecording(None)
		self.assertEqual(support.spoken.count("Recording stopped"), 2)

	def test_a_plugin_closed_starts_no_recording(self):
		# NVDA's reports to the main thread may come after the plugin was closed.
		waiting = []
		plugin = self.plugin(auto_start=True)
		with mock.patch.object(G.wx, "CallAfter", lambda function, *args: waiting.append((function, args))):
			with f.replaying(end="hold"):
				plugin.script_toggleActive(None)
				self.assertTrue(f.wait_until(lambda: waiting))
				plugin.terminate()
			for function, args in waiting:
				function(*args)
		self.assertFalse(plugin.recording.active)
		self.assertNotIn("Connected to user: host", support.spoken)

	def test_the_command_needs_a_connection(self):
		plugin = self.plugin()
		plugin.script_toggleRecording(None)
		self.assertEqual(support.spoken, ["Not connected to a live"])

	def test_started_and_stopped_by_the_command(self):
		plugin = self.plugin()
		self.start(plugin)
		plugin.script_toggleRecording(None)
		self.assertTrue(f.wait_until(said("Recording started")), support.spoken)
		plugin.script_toggleRecording(None)
		self.assertIn("Recording stopped", support.spoken)
		recording = self.finished_recording()
		self.assertRegex(recording.name, r"^\d{4}-\d\d-\d\d \d\d-\d\d-\d\d host\.mp4$")
		self.assertIn("https://cdn/hd.flv", recording.read_text(encoding="utf-8"))
		self.assertEqual(recording.read_text(encoding="utf-8").splitlines()[-1], "done")

	def test_started_on_connecting_and_stopped_by_switching_off(self):
		plugin = self.plugin(auto_start=True, quality="audio")
		self.start(plugin)
		self.assertTrue(f.wait_until(said("Recording started")), support.spoken)
		plugin.script_toggleActive(None)
		self.assertIn("Recording stopped", support.spoken)
		recording = self.finished_recording()
		self.assertEqual(recording.suffix, ".mp3")
		self.assertIn("https://cdn/ao.flv", recording.read_text(encoding="utf-8"))
		self.assertIn(
			"-c:a libmp3lame -b:a 192k -write_xing 0 -flush_packets 1", recording.read_text(encoding="utf-8")
		)

	def test_a_reconnection_keeps_the_recording_going(self):
		# F40: a live of 2026-11-12 was cut into two files when the connection dropped once.
		self.addCleanup(setattr, f.addon_session, "RETRY_PAUSE", f.addon_session.RETRY_PAUSE)
		f.addon_session.RETRY_PAUSE = 0.1
		plugin = self.plugin(auto_start=True)
		self.start(plugin, 1.0, end="drop")
		self.assertTrue(f.wait_until(said("Recording started")), support.spoken)
		self.assertTrue(
			f.wait_until(lambda: support.spoken.count("Connected to user: host") == 2), support.spoken
		)
		self.assertIn("Attempting to connect...", support.spoken)
		time.sleep(0.5)
		self.assertNotIn("Recording stopped", support.spoken)
		self.assertEqual(support.spoken.count("Recording started"), 1)
		self.assertTrue(plugin.recording.active)
		plugin.script_toggleActive(None)
		self.finished_recording()

	def test_stopped_by_the_user_it_stays_so_until_the_next_live(self):
		# F91: with recording on connecting, a reconnection started it again.
		self.shorten_pauses(0.1)
		plugin = self.plugin(auto_start=True)
		self.start(plugin, 1.5, end="drop", room=91)
		self.assertTrue(f.wait_until(said("Recording started")), support.spoken)
		plugin.script_toggleRecording(None)
		self.assertTrue(f.wait_until(lambda: support.spoken.count("Connected to user: host") == 2))
		time.sleep(0.5)
		self.assertEqual(support.spoken.count("Recording started"), 1)
		plugin.script_toggleRecording(None)
		self.assertTrue(f.wait_until(lambda: support.spoken.count("Recording started") == 2))
		plugin.script_toggleRecording(None)
		self.stop(plugin)
		self.start(plugin, room=92)
		self.assertTrue(f.wait_until(lambda: support.spoken.count("Recording started") == 3))
		plugin.script_toggleRecording(None)
		self.stop(plugin)
		support.spoken.clear()
		self.start(plugin, room=91)
		self.assertTrue(f.wait_until(said("Connected to user: host")), support.spoken)
		time.sleep(0.1)
		self.assertFalse(plugin._recordingWanted)

	def test_it_can_be_stopped_while_connecting_again(self):
		self.shorten_pauses(0.1)
		plugin = self.plugin(auto_start=True)
		self.start(plugin, 1.0, end="drop", failures=1000, keep_trying=30)
		self.assertTrue(f.wait_until(said("Recording started")), support.spoken)
		self.assertTrue(f.wait_until(said("Attempting to connect...")), support.spoken)
		plugin.script_toggleRecording(None)
		self.assertEqual(support.spoken[-1], "Recording stopped")
		plugin.script_toggleRecording(None)
		self.assertEqual(support.spoken[-1], "Not connected to a live")

	def test_a_recording_that_cannot_go_on_is_said(self):
		# F45: FFmpeg ended by itself and TikTok ended the room before it could be started again.
		for name, value in (("WATCH", 0.05), ("RESTART_PAUSE", 0.05)):
			self.addCleanup(setattr, G.recorder, name, getattr(G.recorder, name))
			setattr(G.recorder, name, value)
		plugin, _log_dir = make_plugin(recording={"folder": str(self.folder)})
		answers = ["https://cdn/cut.flv"]
		ended = {**room_info({"hd": "https://cdn/fail.flv"}), "status": G.recorder.ROOM_ENDED}
		plugin.recording = G.recorder.LiveRecording(
			room_info=lambda username: room_info({"hd": answers.pop()}) if answers else ended
		)
		self.start(plugin)
		plugin.script_toggleRecording(None)
		self.assertTrue(f.wait_until(said("Recording started")), support.spoken)
		self.assertTrue(f.wait_until(said("Recording stopped")), support.spoken)
		self.assertFalse(plugin.recording.active)
		self.assertTrue(plugin.active)
		support.spoken.clear()
		plugin.script_toggleRecording(None)
		self.assertTrue(f.wait_until(said("Could not start recording")), support.spoken)

	def test_a_stream_ffmpeg_cannot_open_is_said(self):
		plugin = self.plugin()
		stream = room_info({"hd": "https://cdn/fail.flv"})
		plugin.recording = G.recorder.LiveRecording(room_info=lambda username: stream)
		self.start(plugin)
		plugin.script_toggleRecording(None)
		self.assertTrue(f.wait_until(said("Could not start recording")), support.spoken)
		self.assertFalse(plugin.recording.active)

	def test_an_age_restricted_live_is_said(self):
		def refused(username):
			raise G.recorder.AgeRestricted(username)

		plugin = self.plugin()
		plugin.recording = G.recorder.LiveRecording(room_info=refused)
		self.start(plugin)
		plugin.script_toggleRecording(None)
		self.assertTrue(
			f.wait_until(said("Could not start recording: the live is age restricted")), support.spoken
		)
		self.assertNotIn("Could not start recording", support.spoken)
		self.assertFalse(plugin.recording.active)
		self.assertEqual(list(self.folder.iterdir()), [])

	def test_without_ffmpeg_the_command_asks_to_install_it(self):
		self.ffmpeg.executable = lambda: None
		plugin = self.plugin()
		self.start(plugin)
		plugin.script_toggleRecording(None)
		self.assertIn("Recording needs FFmpeg", support.dialogs[-1].message)
		self.assertIn("Install it now?", support.dialogs[-1].message)
		support.dialogs[-1].press("no")
		self.assertFalse(plugin.recording.active)

	def test_declining_ffmpeg_turns_recording_on_connecting_off(self):
		self.ffmpeg.executable = lambda: None
		plugin = self.plugin()
		plugin.settings.record_on_connect = True
		plugin._apply_settings(plugin.settings)
		plugin._with_ffmpeg(lambda: None, otherwise=plugin._turn_off_auto_recording)
		support.dialogs[-1].press("no")
		self.assertFalse(plugin.settings.record_on_connect)
		self.assertFalse(G.GlobalPlugin().settings.record_on_connect)


class DialogOpenMeanwhile(PluginTest):
	"""What happens while the settings dialog is open is not undone by closing it."""

	def close_with(self, plugin, result, meanwhile, **chosen):
		class Dialog:
			def __init__(self, *args):
				pass

			def ShowModal(self):
				meanwhile()
				return result

			def chosen_settings(self):
				return dataclasses.replace(plugin.settings, **chosen)

			def kept_ignored(self):
				return []

			def chosen_names(self):
				return {}

			def stop_learning(self):
				pass

			def Destroy(self):
				pass

		frame = mock.Mock()
		with (
			mock.patch.object(G.dialogs, "SettingsDialog", Dialog),
			mock.patch.object(G.gui, "mainFrame", frame),
			mock.patch.object(G.wx, "ID_OK", "ok", create=True),
		):
			plugin._showSettingsDialog()

	def end_live(self, plugin):
		self.replay_session.release.set()
		self.assertTrue(f.wait_until(lambda: not plugin.active), support.spoken)

	def connected(self, **sections):
		plugin, _log_dir = make_plugin(**sections)
		self.replay = f.replaying(end="hold")
		self.replay_session = self.replay.__enter__()
		self.addCleanup(self.stop, plugin)
		plugin.script_toggleActive(None)
		self.assertTrue(f.wait_until(said("Connected to user: host")))
		return plugin

	def test_a_live_that_ended_is_not_connected_to_another(self):
		plugin = self.connected()
		self.close_with(plugin, "ok", lambda: self.end_live(plugin), username="other")
		self.assertFalse(plugin.active)
		self.assertEqual(plugin.settings.username, "other")
		self.assertEqual(set(plugin.boundGestures), BASE_GESTURES)

	def test_nor_is_the_speech_reader_started_again(self):
		plugin = self.connected(auto_speak={"enabled": True})
		self.close_with(plugin, "cancel", lambda: self.end_live(plugin))
		self.assertIsNone(plugin.speech_manager._stopped)

	def test_a_live_still_on_goes_on(self):
		plugin = self.connected(auto_speak={"enabled": True})
		self.close_with(plugin, "cancel", lambda: None)
		self.assertTrue(plugin.active)
		self.assertIsNotNone(plugin.speech_manager._stopped)

	def test_cancel_brings_the_volume_back(self):
		# F79: the slider changes it at once.
		plugin, _log_dir = make_plugin(sounds={"volume": 40})
		played = announcer.sound_manager
		self.close_with(plugin, "cancel", lambda: played.set_volume(90))
		self.assertEqual(played.volume, 40)
		self.close_with(plugin, "ok", lambda: played.set_volume(90), volume=90)
		self.assertEqual(played.volume, 90)

	def test_a_closed_plugin_opens_no_dialog(self):
		plugin, _log_dir = make_plugin()
		plugin.terminate()
		opened = []
		self.close_with(plugin, "cancel", lambda: opened.append(True))
		self.assertEqual(opened, [])


class LearningTheSounds(unittest.TestCase):
	class Button:
		"""A wx control: false once destroyed, when calling it raises."""

		def __init__(self):
			self.label, self.there = "", True

		def __bool__(self):
			return self.there

		def SetLabel(self, label):
			if not self.there:
				raise RuntimeError("wrapped C/C++ object of type Button has been deleted")
			self.label = label

	def dialog(self, volume):
		dialog = object.__new__(G.dialogs.SettingsDialog)
		dialog.learn = self.Button()
		dialog.volume = types.SimpleNamespace(GetValue=lambda: volume)
		dialog._learning_thread = None
		dialog._stop_learning = threading.Event()
		self.addCleanup(announcer.sound_manager.set_volume, announcer.sound_manager.volume)
		return dialog

	def learn_until_stopped(self, dialog, meanwhile=lambda: None):
		"""Learn, with ``meanwhile`` done before the first name; what its thread raised."""
		raised = []
		with (
			mock.patch.object(announcer.sound_manager, "play"),
			mock.patch.object(threading, "excepthook", raised.append),
		):
			dialog._on_learn(None)
			self.assertEqual(dialog.learn.label, "St&op")
			meanwhile()
			dialog.stop_learning()
			dialog._learning_thread.join(5)
		return raised

	def test_the_button_says_learn_again(self):
		dialog = self.dialog(50)
		self.assertEqual(self.learn_until_stopped(dialog), [])
		self.assertEqual(dialog.learn.label, "L&earn sounds")

	def test_closing_the_dialog_meanwhile_is_no_error(self):
		# F78
		dialog = self.dialog(50)
		self.assertEqual(self.learn_until_stopped(dialog, lambda: setattr(dialog.learn, "there", False)), [])

	def test_the_volume_moved_meanwhile_stays(self):
		dialog = self.dialog(50)
		moved = []

		def move():
			moved.append(announcer.sound_manager.volume)
			announcer.sound_manager.set_volume(80)
			# Past the pause before the first name.
			self.assertTrue(f.wait_until(lambda: "Comment" in support.spoken, 5))

		support.spoken.clear()
		self.learn_until_stopped(dialog, move)
		self.assertEqual(moved, [50])
		self.assertEqual(announcer.sound_manager.volume, 80)


class StatsThread(unittest.TestCase):
	def test_one_that_fails_stops_neither_the_others_nor_itself(self):
		# F73
		run = mock.Mock()
		run.stopped.is_set.side_effect = [False] * 11 + [True]
		run.stopped.wait.return_value = False
		with (
			mock.patch.object(f.pipeline, "write_top_files", side_effect=ValueError("odd")) as top,
			mock.patch.object(f.pipeline, "update_stats_file") as stats,
			mock.patch.object(f.pipeline, "flush_stats_file") as flush,
		):
			f.addon_session._write_files_regularly(run)
		self.assertEqual((top.call_count, stats.call_count, flush.call_count), (2, 1, 11))

	def test_a_top_list_out_of_reach_does_not_stop_the_other(self):
		written = []

		def write(name, text):
			if name == store.TOP_GIFTERS:
				raise PermissionError("busy")
			written.append((name, text))

		f.run_session(f.gift(alice, "Rose", 5, 2), f.like(bob, 3, 3))
		with mock.patch.object(store, "write", write):
			f.pipeline.write_top_files()
		self.assertEqual(written, [("top likes.txt", "Bob: 3\n")])

	def test_a_file_that_holds_the_same_is_not_written_again(self):
		# F88: pCloud uploads each writing.
		f.run_session(f.gift(alice, "Rose", 5, 2))
		path = store.path("top gifters.txt")
		with mock.patch.object(store, "_put") as put:
			f.pipeline.write_top_files()
			put.assert_not_called()
		path.write_text("", encoding="utf-8")
		f.pipeline.write_top_files()
		self.assertEqual(path.read_text(encoding="utf-8"), "Alice: 10 diamonds\n")


class FoldersAndFilesOutOfReach(PluginTest):
	def test_what_cannot_be_put_aside_is_not_cleared(self):
		default = f.fresh_log_dir()
		default.mkdir(parents=True)
		for name in ("comments.txt", "stats.txt", "top gifters.txt"):
			(default / name).write_text("an earlier live\n", encoding="utf-8")
		# Backups cannot be made where a file has its name.
		(default / "Backups").write_text("", encoding="utf-8")
		with mock.patch.object(settings, "DEFAULT_LOG_DIR", default):
			plugin, _log_dir = make_plugin(
				main={"text_files_destination": str(default / "Backups" / "texts")}
			)
			self.start(plugin, f.comment(alice, "now"), lines=1)
			plugin.script_toggleActive(None)
			self.assertEqual(store.folder.parent, default)
			self.assertIn("now", self.read(plugin, "comments.txt")[0])
			self.assertTrue(self.read(plugin, "stats.txt"))
			for name in ("comments.txt", "stats.txt", "top gifters.txt"):
				self.assertEqual((default / name).read_text(encoding="utf-8"), "an earlier live\n", name)

	def test_settings_that_could_not_be_saved_are_the_ones_used(self):
		plugin, log_dir = make_plugin()
		self.addCleanup(setattr, settings, "_unsaved", None)
		log_dir.mkdir(parents=True)
		(log_dir / "comments.txt").write_text("Bob: kept  10:00:00\n", encoding="utf-8")
		with mock.patch.object(settings, "_write_config", side_effect=OSError("full")):
			plugin._apply_settings(dataclasses.replace(plugin.settings, clear_on_start=False))
			self.start(plugin, f.comment(alice, "now"), lines=2)
		self.assertEqual(self.read(plugin, "comments.txt")[0], "Bob: kept  10:00:00")
		self.assertFalse(settings.load().clear_on_start)
		self.assertFalse(settings.from_config(settings.read_config_file()).clear_on_start)

	def test_the_default_folder_standing_in_keeps_what_it_had(self):
		default = f.fresh_log_dir()
		default.mkdir(parents=True)
		(default / "comments.txt").write_text("an earlier live\n", encoding="utf-8")
		nowhere = default / "a file"
		nowhere.write_text("", encoding="utf-8")
		with mock.patch.object(settings, "DEFAULT_LOG_DIR", default):
			plugin, _log_dir = make_plugin(main={"text_files_destination": str(nowhere / "texts")})
			self.start(plugin, f.comment(alice, "now"), lines=1)
			self.assertEqual(store.folder, default)
			self.assertIn("now", self.read(plugin, "comments.txt")[0])
			(kept,) = (default / "Backups").iterdir()
			self.assertEqual((kept / "comments.txt").read_text(encoding="utf-8"), "an earlier live\n")
			self.assertEqual(plugin.settings.text_files_destination, str(nowhere / "texts"))
			plugin.script_toggleActive(None)

	def test_a_missing_settings_file_does_not_clear_the_files(self):
		plugin, log_dir = make_plugin(behavior={"clear_on_start": False})
		log_dir.mkdir(parents=True)
		(log_dir / "comments.txt").write_text("Bob: kept  10:00:00\n", encoding="utf-8")
		settings.CONFIG_PATH.unlink()
		self.start(plugin, f.comment(alice, "now"), lines=2)
		self.assertEqual(self.read(plugin, "comments.txt")[0], "Bob: kept  10:00:00")

	def test_an_unreadable_settings_file_is_not_replaced_by_the_defaults(self):
		make_plugin(main={"username": "someone"})

		def busy(path, mode="r", *args, open=open, **kwargs):
			if "r" in mode and Path(path) == settings.CONFIG_PATH:
				raise PermissionError("busy")
			return open(path, mode, *args, **kwargs)

		with mock.patch("builtins.open", busy):
			self.assertEqual(settings.load_and_complete().username, "")
		self.assertEqual(settings.load().username, "someone")

	def test_a_damaged_positions_file_does_not_stop_the_add_on(self):
		for text in (
			"[1]",
			'{"files": [1]}',
			'{"files": {"comments": 5}}',
			'{"files": {"comments": {"line": "x"}}}',
		):
			with self.subTest(text=text):
				make_plugin(behavior={"clear_on_start": False})
				settings.POSITIONS_PATH.write_text(text, encoding="utf-8")
				self.assertEqual(set(G.GlobalPlugin().filePositions.values()), {-1})

	def test_events_are_spoken_when_the_files_cannot_be_written(self):
		plugin, _log_dir = make_plugin(auto_speak={"enabled": True})
		with mock.patch.object(store, "append", side_effect=OSError("P: is gone")):
			self.start(plugin, f.comment(alice, "still heard"))
			self.assertTrue(f.wait_until(lambda: "Alice: still heard" in self.replay_speech()))

	def replay_speech(self):
		return f._ReplayClient.session.speech


class SecureScreens(unittest.TestCase):
	"""F67: on the sign-in and UAC screens NVDA runs as the system user."""

	def plugin_class(self, secure):
		name = f"addonWhenSecure{secure}"
		real = types.SimpleNamespace(GlobalPlugin=object())
		stand_ins = {
			"globalVars": types.SimpleNamespace(appArgs=types.SimpleNamespace(secure=secure)),
			f"{name}.globalPlugin": real,
		}
		spec = importlib.util.spec_from_file_location(
			name, support.ADDON / "__init__.py", submodule_search_locations=[str(support.ADDON)]
		)
		with mock.patch.dict(sys.modules, stand_ins):
			package = sys.modules[name] = importlib.util.module_from_spec(spec)
			spec.loader.exec_module(package)
		return package.GlobalPlugin, real.GlobalPlugin

	def test_nothing_of_the_add_on_runs_there(self):
		loaded, _real = self.plugin_class(secure=True)
		self.assertIs(loaded, sys.modules["globalPluginHandler"].GlobalPlugin)

	def test_it_runs_elsewhere(self):
		loaded, real = self.plugin_class(secure=False)
		self.assertIs(loaded, real)


class ComingFrom18(PluginTest):
	"""The settings, positions and text files 1.8 left, with 2.0's first start."""

	EVENTS = (
		"comments = true\nfollowers = true\ngifts = false\nlikes = false\nrequests = true\nshares = true\n"
	)

	def setUp(self):
		_plugin, self.log_dir = make_plugin()
		settings.CONFIG_PATH.write_text(
			f"[main]\nusername = host\ntext_files_destination = {self.log_dir}\n\n"
			f"[events]\n{self.EVENTS}visitors = true\n\n"
			f"[auto_speak]\n{self.EVENTS}visitors = false\nenabled = true\n\n"
			f"[sound_events]\n{self.EVENTS}visitors = true\n\n"
			"[behavior]\nclear_on_start = false\nclean_usernames = false\nretry_count = 7\n"
			"backup_sessions = true\n\n[sounds]\nplay_sounds = true\nvolume = 35\n\n",
			encoding="utf-8",
		)
		keys = ("comments", "events", "followers", "gifts", "likes", "requests", "shares", "visitors")
		places = {"version": 1, "files": {key: {"line": 1 if key == "comments" else -1} for key in keys}}
		settings.POSITIONS_PATH.write_text(json.dumps(places), encoding="utf-8")
		self.kept = ["Alice: one  10:00:00", "Bob: two  10:00:01", "Bob: three  10:00:02"]
		self.log_dir.mkdir(parents=True, exist_ok=True)
		(self.log_dir / "comments.txt").write_text("\n".join(self.kept) + "\n", encoding="utf-8")

	def test_the_settings_stay_and_the_new_ones_have_their_defaults(self):
		loaded = G.GlobalPlugin().settings
		self.assertEqual((loaded.username, loaded.text_files_destination), ("host", str(self.log_dir)))
		self.assertEqual((loaded.clear_on_start, loaded.clean_usernames), (False, False))
		self.assertEqual((loaded.retry_count, loaded.backup_sessions), (7, True))
		self.assertEqual((loaded.play_sounds, loaded.volume, loaded.auto_speak_enabled), (True, 35, True))
		old = {"comments", "followers", "requests", "shares"}
		for chosen, more in (
			(loaded.events, {"visitors"}),
			(loaded.auto_speak, set()),
			(loaded.sounds, {"visitors"}),
		):
			self.assertEqual({key for key, on in chosen.items() if on}, old | more | {"fan_club"})
		self.assertFalse(loaded.record_on_connect)
		self.assertEqual(G.GlobalPlugin().settings, loaded)

	def test_navigation_goes_on_in_the_kept_files(self):
		plugin = G.GlobalPlugin()
		self.start(plugin, f.comment(alice, "new"), lines=4)
		support.spoken.clear()
		plugin.script_nextItem(None)
		self.assertEqual(support.spoken[-1], "Bob: three  10:00:02 (3 of 4)")
		self.assertEqual(self.read(plugin, "comments.txt")[:3], self.kept)
		self.stop(plugin)


class SettingsFile(unittest.TestCase):
	def test_a_percent_sign_in_a_folder_is_kept(self):
		plugin, log_dir = make_plugin()
		plugin.settings.text_files_destination = str(log_dir / "100% live")
		plugin._apply_settings(plugin.settings)
		self.assertEqual(G.GlobalPlugin().settings.text_files_destination, str(log_dir / "100% live"))

	def test_a_file_that_cannot_be_written_is_still_read(self):
		make_plugin(main={"username": "someone"})
		settings.CONFIG_PATH.chmod(stat.S_IREAD)
		self.addCleanup(settings.CONFIG_PATH.chmod, stat.S_IWRITE)
		self.assertEqual(G.GlobalPlugin().settings.username, "someone")
		self.assertEqual(settings.load().username, "someone")

	def test_a_bad_value_loses_only_itself(self):
		make_plugin(
			main={"username": "someone"},
			behavior={"retry_count": "abc", "clear_on_start": False},
			auto_speak={"enabled": "maybe", "gifts": False},
			sounds={"volume": "3.5", "play_sounds": True},
		)
		for _start in range(2):
			loaded = settings.load_and_complete()
			self.assertEqual((loaded.username, loaded.clear_on_start), ("someone", False))
			self.assertEqual((loaded.retry_count, loaded.volume, loaded.auto_speak_enabled), (3, 70, False))
			self.assertEqual((loaded.auto_speak["gifts"], loaded.play_sounds), (False, True))
		self.assertEqual(settings.read_config_file()["behavior"]["retry_count"], "3")

	def test_a_file_that_cannot_be_read_is_kept_aside_before_it_is_written_over(self):
		# F87
		make_plugin(main={"username": "someone"})
		aside = settings.CONFIG_PATH.with_name("tiktokLiveReader.damaged.ini")
		self.addCleanup(aside.unlink, missing_ok=True)
		damaged = "username = someone\n" + settings.CONFIG_PATH.read_text(encoding="utf-8")
		settings.CONFIG_PATH.write_text(damaged, encoding="utf-8")
		plugin = G.GlobalPlugin()
		self.assertEqual(plugin.settings.username, "")
		self.assertFalse(aside.exists())
		for name in ("first", "second"):
			plugin._apply_settings(dataclasses.replace(plugin.settings, username=name))
		self.assertEqual(aside.read_text(encoding="utf-8"), damaged)
		self.assertEqual(settings.load().username, "second")

	def test_a_full_disk_leaves_the_file_as_it_was(self):
		make_plugin(main={"username": "someone"})
		before = settings.CONFIG_PATH.read_bytes()
		with mock.patch.object(settings.os, "fsync", side_effect=OSError("full")):
			with mock.patch.object(Path, "write_text", side_effect=AssertionError("written over")):
				with self.assertRaises(OSError):
					settings.replace_file(settings.CONFIG_PATH, "new")
		self.assertEqual(settings.CONFIG_PATH.read_bytes(), before)
		self.assertEqual(list(settings.CONFIG_PATH.parent.glob("*.new")), [])

	def test_a_file_another_program_holds_is_written_in_place(self):
		make_plugin()
		with mock.patch.object(settings.os, "replace", side_effect=PermissionError("in use")):
			settings.replace_file(settings.CONFIG_PATH, "[main]\nusername = new\n")
		self.assertEqual(settings.load().username, "new")
		self.assertEqual(list(settings.CONFIG_PATH.parent.glob("*.new")), [])

	def test_settings_that_cannot_be_saved_still_apply(self):
		plugin, _log_dir = make_plugin()
		self.addCleanup(setattr, settings, "_unsaved", None)
		plugin.settings.volume = 33
		with mock.patch.object(settings, "_write_config", side_effect=OSError("full")):
			plugin._apply_settings(plugin.settings)
		self.assertEqual(announcer.sound_manager.volume, 33)

	def test_a_byte_order_mark_is_not_part_of_the_settings(self):
		# F29: old Notepad and PowerShell 5 save UTF-8 with a byte order mark.
		make_plugin(main={"username": "someone"})
		text = settings.CONFIG_PATH.read_text(encoding="utf-8")
		settings.CONFIG_PATH.write_text("﻿" + text, encoding="utf-8")
		self.assertEqual(G.GlobalPlugin().settings.username, "someone")

	def test_saved_settings_are_read_back(self):
		plugin, log_dir = make_plugin()
		prefs = dict(settings.DEFAULT_EVENT_PREFS, likes=False)
		speak = dict(settings.DEFAULT_EVENT_PREFS, gifts=False)
		sounds = dict(settings.DEFAULT_EVENT_PREFS, visitors=True)
		plugin._apply_settings(
			settings.Settings(
				username="someone",
				text_files_destination=str(log_dir),
				events=prefs,
				auto_speak=speak,
				sounds=sounds,
				clear_on_start=False,
				clean_usernames=False,
				retry_count=7,
				backup_sessions=True,
				play_sounds=True,
				volume=40,
				record_on_connect=True,
				record_quality="audio",
				recordings_folder=str(log_dir / "videos"),
			)
		)
		again = G.GlobalPlugin().settings
		self.assertEqual(again.username, "someone")
		self.assertEqual((again.events, again.auto_speak, again.sounds), (prefs, speak, sounds))
		self.assertEqual(
			(again.clear_on_start, again.clean_usernames, again.retry_count, again.play_sounds, again.volume),
			(False, False, 7, True, 40),
		)
		self.assertEqual(again.text_files_destination, str(log_dir))
		self.assertTrue(again.backup_sessions)
		self.assertEqual(
			(again.record_on_connect, again.record_quality, again.recordings_folder),
			(True, "audio", str(log_dir / "videos")),
		)

	def test_missing_file_gives_the_defaults(self):
		for path in (settings.CONFIG_PATH, settings.POSITIONS_PATH):
			if path.exists():
				path.unlink()
		loaded = G.GlobalPlugin().settings
		self.assertEqual(loaded.username, "")
		self.assertEqual(loaded.events, settings.DEFAULT_EVENT_PREFS)
		self.assertEqual(loaded.volume, 70)
		self.assertTrue(re.search(r"Documents[\\/]TikTok live$", loaded.text_files_destination))
		self.assertFalse(loaded.record_on_connect)
		self.assertEqual(loaded.record_quality, "video")
		self.assertTrue(re.search(r"Videos[\\/]TikTok live$", loaded.recordings_folder))

	def test_an_unknown_recording_quality_gives_the_default(self):
		make_plugin(recording={"quality": "4k"})
		self.assertEqual(G.GlobalPlugin().settings.record_quality, "video")


if __name__ == "__main__":
	unittest.main()
