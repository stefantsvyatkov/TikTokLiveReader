"""What the add-on plays and says for an event: the event's sound first, then its
text, which the speech reader passes to NVDA's speech while auto speak is on."""

import array
import functools
import os
import queue
import threading
import time
import wave
from pathlib import Path

import ui
import wx
from logHandler import log

ADDON_DIR = Path(__file__).resolve().parent

SOUND_FILES = {
	"comments": "comment.wav",
	"fan_club": "fan_club.wav",
	"followers": "follower.wav",
	"gifts": "gift.wav",
	"likes": "like.wav",
	"shares": "share.wav",
	"visitors": "visitor.wav",
	"requests": "request.wav",
}


class SoundManager:
	"""Plays queued sounds one at a time on its own thread, each followed by its
	callback and a pause."""

	def __init__(self, base_dir):
		self.base_dir = base_dir
		self.sounds_dir = base_dir.parent.parent / "sounds"
		self.volume = 100
		self._player = None
		self._queue = queue.Queue()
		# The worker starts with the first session or the settings dialog (F18).
		self._running = False
		self._thread = None

	def set_volume(self, volume):
		self.volume = max(0, min(100, int(volume)))

	def stop(self):
		self._running = False
		with self._queue.mutex:
			self._queue.queue.clear()

	def clear(self):
		with self._queue.mutex:
			self._queue.queue.clear()

	def stop_playing(self):
		player = self._player
		if player is not None:
			player.stop()

	def start(self):
		if not self._running:
			self._queue = queue.Queue()
			self._running = True
			self._thread = threading.Thread(target=self._worker, args=(self._queue,), daemon=True)
			self._thread.start()

	def play(self, event_name, play_file=True, on_complete=None, post_delay=1.0):
		fname = SOUND_FILES.get(event_name, f"{event_name}.wav")
		self._queue.put((fname, play_file, on_complete, post_delay))

	def _worker(self, tasks):
		me = threading.current_thread()
		while self._running and self._thread is me:
			try:
				fname, play_file, callback, post_delay = tasks.get(timeout=1.0)
			except queue.Empty:
				continue

			if fname and play_file:
				self.play_now(fname)

			# Switched off during the sound: its text is of a session that is over.
			if callback and self._running and self._thread is me:
				try:
					callback()
				except Exception:
					log.exception("TikTok Live Reader: after a sound")

			if post_delay > 0:
				time.sleep(post_delay)

	def play_now(self, fname, gain=1.0, stopped=None, least=0):
		"""Play to its end, on the calling thread, on the output device chosen in
		NVDA's settings at the add-on's own volume (1.8 used winsound: the Windows
		default device, the volume applied sample by sample in Python, F17), its
		samples times ``gain``. ``fname`` is in the add-on's sounds, or a full path.
		``stopped``, an event, ends it early; ``least`` is the lowest volume it has."""
		fpath = self.sounds_dir / fname
		if not fpath.exists():
			return
		try:
			import config
			import nvwave
		except ImportError:
			return
		try:
			with wave.open(str(fpath), "rb") as wav:
				params = wav.getparams()
				frames = wav.readframes(params.nframes)
			if gain != 1 and params.sampwidth == 2:
				frames = _louder(frames, gain)
			# A speech player: NVDA applies its sound volume only to sounds players.
			player = nvwave.WavePlayer(
				channels=params.nchannels,
				samplesPerSec=params.framerate,
				bitsPerSample=params.sampwidth * 8,
				outputDevice=config.conf["audio"]["outputDevice"],
				wantDucking=False,
			)
		except Exception:
			log.debugWarning(f"TikTok Live Reader: cannot play {fname}", exc_info=True)
			return
		self._player = player
		try:
			player.setVolume(all=max(self.volume, least) / 100)
			if stopped is None:
				player.feed(frames)
			else:
				# In parts: a stop that comes before the player has the sound is heeded too.
				part = params.framerate // 4 * params.nchannels * params.sampwidth
				for start in range(0, len(frames), part):
					if stopped.is_set():
						return
					player.feed(frames[start : start + part])
			player.sync()
		except Exception:
			log.debugWarning(f"TikTok Live Reader: playing {fname} failed", exc_info=True)
		finally:
			self._player = None
			player.close()


def _louder(frames, gain):
	"""16-bit samples times ``gain``, clipped."""
	samples = array.array("h")
	samples.frombytes(frames)
	return array.array("h", (max(-32768, min(32767, int(sample * gain))) for sample in samples)).tobytes()


sound_manager = SoundManager(ADDON_DIR)
settings_open = False

# Windows' own ring, the user's choice; louder than the event sounds (plan item 8).
PUZZLE_SOUND = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Media" / "Ring10.wav"
PUZZLE_GAIN = 4.5
# To be heard also with the volume turned down (F92).
PUZZLE_LEAST_VOLUME = 50
ALARM_TIMES = 3
ALARM_PAUSE = 10


class Alarm:
	"""The puzzle's alarm: its sound ``ALARM_TIMES`` times, ``ALARM_PAUSE``
	seconds apart, on a thread of its own and whatever the sound settings."""

	def __init__(self):
		self._stopped = None
		self._thread = None

	@property
	def sounding(self):
		"""From the first sound to the last, the pauses too."""
		return self._thread is not None and self._thread.is_alive()

	def start(self, then=None):
		"""Sound the alarm; ``then`` is called on the main thread after the first
		sound."""
		self.stop()
		stopped = self._stopped = threading.Event()

		def run():
			for time_ in range(ALARM_TIMES):
				if time_ and stopped.wait(ALARM_PAUSE):
					return
				try:
					sound_manager.play_now(PUZZLE_SOUND, PUZZLE_GAIN, stopped, PUZZLE_LEAST_VOLUME)
				except Exception:
					log.debugWarning("TikTok Live Reader: the alarm's sound failed", exc_info=True)
				log.io(f"TikTok Live Reader: the puzzle's alarm, {time_ + 1} of {ALARM_TIMES}")
				if not time_ and then and not stopped.is_set():
					wx.CallAfter(then)

		self._thread = threading.Thread(target=run, daemon=True)
		self._thread.start()

	def stop(self):
		"""Stop at once, also in the middle of the ring."""
		if self._stopped is not None:
			self._stopped.set()
			self._stopped = None
			sound_manager.stop_playing()


alarm = Alarm()


def set_settings_open(is_open):
	global settings_open
	settings_open = is_open


def silence():
	"""Drop the queued sounds and stop the one playing."""
	try:
		sound_manager.clear()
		sound_manager.stop_playing()
	except Exception:
		log.debugWarning("TikTok Live Reader: stopping the sound failed", exc_info=True)


def announce(event_key, text, settings):
	"""The event's sound, then ``text`` for speech, each as the settings ask;
	nothing while the settings dialog is open."""
	if settings_open:
		return
	sound_enabled = settings.play_sounds and settings.sounds.get(event_key, False)
	speech_enabled = settings.auto_speak_enabled and settings.auto_speak.get(event_key, False)
	if sound_enabled or speech_enabled:
		then_speak = functools.partial(queue_speech, text, _speech) if speech_enabled else None
		sound_manager.play(event_key, play_file=sound_enabled, on_complete=then_speak)


def say(text):
	"""Speak ``text`` now, whatever the auto speak setting, as "The live has
	ended" is."""
	wx.CallAfter(ui.message, text)


# Texts waiting for the speech reader. 1.8 used a file polled every 0.5 s,
# written from several threads (F19, F30).
_speech = queue.Queue()
_listening = False


def queue_speech(text, reader=None):
	"""Speak ``text`` when the speech reader runs; without it the text is dropped,
	as the reader starts with what comes after it. ``reader`` is the ``_speech`` the
	text was meant for: one that waited for its sound since before the reader was
	started again is dropped too."""
	if _listening and (reader is None or reader is _speech):
		_speech.put(text)


def forget_pending_speech():
	while True:
		try:
			_speech.get_nowait()
		except queue.Empty:
			return


class SpeechReader:
	"""Speaks the texts queued for speech while it runs, with ``delay`` seconds
	after each."""

	def __init__(self, delay=1.0):
		self.delay = delay
		self._stopped = None

	def start(self):
		global _listening, _speech
		if self._stopped is not None:
			return
		# A queue of its own: a reader just stopped may still wait at the one before.
		_speech = queue.Queue()
		_listening = True
		self._stopped = threading.Event()
		threading.Thread(target=self._worker, args=(_speech, self._stopped), daemon=True).start()

	def stop(self):
		"""Stop at once: a text already on its way is not spoken any more."""
		global _listening
		_listening = False
		if self._stopped is not None:
			self._stopped.set()
			self._stopped = None

	def _worker(self, texts, stopped):
		def speak(text):
			if not stopped.is_set():
				ui.message(text)

		while not stopped.is_set():
			try:
				text = texts.get(timeout=0.5)
			except queue.Empty:
				continue
			# Spoken on NVDA's main thread (F3).
			wx.CallAfter(speak, text)
			stopped.wait(self.delay)
