"""The sound queue and the speech reader (announcer.py), with no sound played."""

import time
import unittest
from unittest import mock

from . import feed as f
from . import support

announcer = f.announcer
settings = f.addon_settings


class Sounds(unittest.TestCase):
	def setUp(self):
		self.manager = announcer.SoundManager(announcer.ADDON_DIR)
		self.manager.play_now = lambda fname, gain=1.0: time.sleep(0.3)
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
