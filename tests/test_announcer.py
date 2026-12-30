"""The sound queue and the speech reader (announcer.py), with no sound played."""

import sys
import tempfile
import threading
import time
import types
import unittest
import wave
from pathlib import Path
from unittest import mock

from . import feed as f
from . import support

announcer = f.announcer
settings = f.addon_settings


class Sounds(unittest.TestCase):
	def setUp(self):
		self.manager = announcer.SoundManager(announcer.ADDON_DIR)
		self.manager.play_now = lambda fname, gain=1.0, stopped=None, least=0: time.sleep(0.3)
		self.addCleanup(self.manager.stop)

	def test_switched_off_and_on_during_a_sound(self):
		# The text of the sound of the session before was spoken in the next.
		done = []
		self.manager.start()
		self.manager.play("comments", on_complete=lambda: done.append("old"), post_delay=0)
		time.sleep(0.1)
		old = self.manager._thread
		self.manager.stop()
		self.manager.start()
		self.manager.play("comments", on_complete=lambda: done.append("new"), post_delay=0)
		self.assertTrue(f.wait_until(lambda: done))
		old.join(3)
		self.assertFalse(old.is_alive())
		self.assertTrue(self.manager._thread.is_alive())
		self.assertEqual(done, ["new"])

	def test_what_waited_for_its_sound_is_not_spoken_by_the_next_reader(self):
		support.spoken.clear()
		reader = announcer.SpeechReader(delay=0)
		self.addCleanup(reader.stop)
		self.manager.start()
		chosen = settings.Settings(auto_speak_enabled=True, play_sounds=True)
		chosen.sounds["comments"] = chosen.auto_speak["comments"] = True
		with mock.patch.object(announcer, "sound_manager", self.manager):
			reader.start()
			announcer.announce("comments", "old", chosen)
			reader.stop()
			reader.start()
			announcer.announce("comments", "new", chosen)
			self.assertTrue(f.wait_until(lambda: "new" in support.spoken), support.spoken)
		self.assertEqual(support.spoken, ["new"])

	def test_nothing_waits_while_neither_sound_nor_speech_is_on(self):
		with mock.patch.object(announcer, "sound_manager", self.manager):
			chosen = settings.Settings(auto_speak_enabled=False, play_sounds=False)
			announcer.announce("comments", "Alice: hi", chosen)
			self.assertTrue(self.manager._queue.empty())
			chosen.auto_speak_enabled = True
			announcer.announce("comments", "Alice: hi", chosen)
			self.assertFalse(self.manager._queue.empty())


class Speech(unittest.TestCase):
	def setUp(self):
		support.spoken.clear()
		self.reader = announcer.SpeechReader()
		self.addCleanup(self.reader.stop)

	def test_stopping_does_not_wait_for_the_pause(self):
		self.reader.start()
		announcer.queue_speech("one")
		self.assertTrue(f.wait_until(lambda: support.spoken == ["one"]))
		started = time.monotonic()
		self.reader.stop()
		self.assertLess(time.monotonic() - started, 0.2)

	def test_a_text_on_its_way_is_not_spoken_after_stopping(self):
		waiting = []
		with mock.patch.object(
			announcer.wx, "CallAfter", lambda function, *args: waiting.append((function, args))
		):
			self.reader.start()
			announcer.queue_speech("late")
			self.assertTrue(f.wait_until(lambda: waiting))
			self.reader.stop()
		for function, args in waiting:
			function(*args)
		self.assertEqual(support.spoken, [])

	def test_a_reader_started_again_speaks_every_new_text(self):
		self.reader.delay = 0
		for number in range(5):
			self.reader.start()
			announcer.queue_speech(f"text {number}")
			self.assertTrue(f.wait_until(lambda: f"text {number}" in support.spoken), support.spoken)
			self.reader.stop()


if __name__ == "__main__":
	unittest.main()


class _Player:
	"""nvwave.WavePlayer as far as it matters here: what it is fed plays in real time."""

	made = None
	RATE = 8000

	def __init__(self, **kwargs):
		self.fed = 0
		self.stopped = threading.Event()
		type(self).made = self

	def setVolume(self, all):
		self.volume = all

	def feed(self, data):
		self.fed += len(data)
		self.stopped.wait(len(data) / 2 / self.RATE)

	def stop(self):
		self.stopped.set()

	def sync(self):
		pass

	def close(self):
		pass


class PuzzleAlarm(unittest.TestCase):
	"""F71: switching on again left the ring under way playing, up to 8 s."""

	SECONDS = 4

	def setUp(self):
		folder = tempfile.TemporaryDirectory()
		self.addCleanup(folder.cleanup)
		ring = Path(folder.name) / "ring.wav"
		with wave.open(str(ring), "wb") as wav:
			wav.setnchannels(1)
			wav.setsampwidth(2)
			wav.setframerate(_Player.RATE)
			wav.writeframes(bytes(2 * _Player.RATE * self.SECONDS))
		_Player.made = None
		self.nvwave = types.SimpleNamespace(WavePlayer=_Player)
		config = types.SimpleNamespace(conf={"audio": {"outputDevice": "default"}})
		for patch in (
			mock.patch.dict(sys.modules, {"nvwave": self.nvwave, "config": config}),
			mock.patch.object(announcer, "PUZZLE_SOUND", ring),
			mock.patch.object(announcer, "sound_manager", announcer.SoundManager(announcer.ADDON_DIR)),
		):
			patch.start()
			self.addCleanup(patch.stop)
		self.alarm = announcer.Alarm()
		self.addCleanup(self.alarm.stop)

	def test_stopping_ends_the_ring_under_way(self):
		said = []
		self.alarm.start(then=lambda: said.append("ended"))
		self.assertTrue(f.wait_until(lambda: _Player.made and _Player.made.fed))
		self.alarm.stop()
		self.assertTrue(_Player.made.stopped.is_set())
		time.sleep(0.3)
		self.assertLess(_Player.made.fed, 2 * _Player.RATE)
		self.assertEqual(said, [])

	def test_stopping_before_the_player_has_the_sound(self):
		making, go_on = threading.Event(), threading.Event()

		def slow_player(**kwargs):
			making.set()
			go_on.wait(5)
			return _Player(**kwargs)

		self.nvwave.WavePlayer = slow_player
		self.alarm.start()
		self.assertTrue(making.wait(5))
		self.alarm.stop()
		go_on.set()
		self.assertTrue(f.wait_until(lambda: _Player.made))
		time.sleep(0.2)
		self.assertEqual(_Player.made.fed, 0)

	def test_it_is_heard_with_the_volume_turned_down(self):
		# F92
		for chosen, heard in ((0, 0.5), (50, 0.5), (80, 0.8)):
			_Player.made = None
			announcer.sound_manager.set_volume(chosen)
			self.alarm.start()
			self.assertTrue(f.wait_until(lambda: _Player.made and _Player.made.fed))
			self.alarm.stop()
			self.assertEqual(_Player.made.volume, heard)

	def test_it_sounds_from_the_first_ring_to_the_last(self):
		self.assertFalse(self.alarm.sounding)
		with (
			mock.patch.object(_Player, "RATE", _Player.RATE * 100),
			mock.patch.object(announcer, "ALARM_TIMES", 2),
			mock.patch.object(announcer, "ALARM_PAUSE", 0.5),
		):
			said = []
			self.alarm.start(then=lambda: said.append("ended"))
			self.assertTrue(f.wait_until(lambda: said))
			self.assertTrue(self.alarm.sounding)
			self.assertTrue(f.wait_until(lambda: not self.alarm.sounding))

	def test_a_ring_not_stopped_plays_to_its_end(self):
		with (
			mock.patch.object(_Player, "RATE", _Player.RATE * 100),
			mock.patch.object(announcer, "ALARM_TIMES", 1),
		):
			said = []
			self.alarm.start(then=lambda: said.append("ended"))
			self.assertTrue(f.wait_until(lambda: said))
		self.assertEqual(_Player.made.fed, 2 * 8000 * self.SECONDS)
