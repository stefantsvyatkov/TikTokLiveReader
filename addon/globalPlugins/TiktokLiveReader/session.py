"""The connection's life: connecting with retries on a thread of its own, the
stats thread, and disconnecting. Events go to pipeline.py.

Each switch-on is a run of its own. Switching off ends the current run at once;
its threads finish by themselves, and nothing they still report reaches the
pipeline or the plugin (1.8 waited for them for 3 s (F27) and let an old
connection end the next session (F2))."""

import functools
import threading
import time

from logHandler import log

from . import announcer, pipeline, settings, store, tiktok_adapter, viewers

RETRY_PAUSE = 3
# A live lost while it was read is tried for at least so long, more seldom after the
# tries of the settings: the signing server limits them (F90).
KEEP_TRYING = 120
LATER_PAUSE = 10
_current = None
_lock = threading.Lock()


class _Run:
	def __init__(self):
		self.active = True
		# Whether it ever was connected: only then it has something to write (F82).
		self.connected = False
		self.stopped = threading.Event()
		self.connection = None

	def end(self):
		self.active = False
		self.stopped.set()
		if self.connection is not None:
			self.connection.stop()


def apply_settings(new):
	"""Use these settings from now on; sounds still queued stop when sounds are off."""
	if not new.play_sounds:
		announcer.silence()
	pipeline.use_settings(new)
	announcer.sound_manager.set_volume(new.volume)


def _write_files_regularly(run):
	"""The stats file when it changed and every 30 s for the duration, the top
	lists every 10 s, from connecting until the run ends (one such thread per run;
	1.8 could leave two running, F23)."""
	ticks = 0
	while not run.stopped.is_set():
		if not run.connected:
			run.stopped.wait(1)
			continue
		due = []
		if ticks % 10 == 0:
			due.append(pipeline.write_top_files)
		if ticks % 30 == 0:
			due.append(functools.partial(pipeline.update_stats_file, force=True))
		due.append(pipeline.flush_stats_file)
		for write in due:
			try:
				write()
			except Exception:
				# One that fails stops neither the others nor its own next time (F73).
				log.exception("TikTok Live Reader: writing the stats and the top lists")
		ticks += 1
		run.stopped.wait(1)


def _runner(run, username, on_connect_cb, on_retry_cb, on_fail_cb, max_attempts=3, on_live_end_cb=None):
	attempts = 0
	lost_at = 0
	connected_once = False
	live_ended = ended_by_puzzle = False

	def report(callback, *args):
		if callback and run.active:
			callback(*args)

	try:
		classes = tiktok_adapter.event_classes()
	except Exception:
		log.exception("TikTok Live Reader: cannot load TikTokLive")
		report(on_fail_cb)
		return

	def deliver(event):
		if run.active:
			try:
				pipeline.handle(event)
			except Exception:
				log.exception(f"TikTok Live Reader: handling {type(event).__name__}")

	def on_connected(room):
		nonlocal attempts, connected_once
		if not run.active:
			return
		if connected_once and room != pipeline.counted_room:
			# Another live, started while connecting again: the one before is over.
			pipeline.finish()
			pipeline.archive(username)
		with _lock:
			# Switched off meanwhile: the counters may be another session's already.
			if _current is not run:
				return
			pipeline.connected(room)
			run.connected = True
		attempts = 0
		connected_once = True
		pipeline.connection_time = time.time()
		pipeline.connected_at = pipeline.connected_at or pipeline.connection_time
		report(on_connect_cb)

	def on_stream_end(puzzle=False):
		nonlocal live_ended, ended_by_puzzle
		live_ended = True
		ended_by_puzzle = puzzle

	while run.active:
		ended_cleanly = offline = False
		try:
			run.connection = tiktok_adapter.new_client(
				username, classes, deliver, on_connected, on_stream_end
			)
			if not run.active:
				break
			run.connection.run()
			ended_cleanly = True
		except Exception as error:
			# Offline, a dropped connection, the signing server's limit: retried.
			log.debugWarning(f"TikTok Live Reader: connection to {username} failed", exc_info=True)
			offline = tiktok_adapter.is_offline(error)

		if not run.active:
			break

		# The stream is over when the library says so. Without its LiveEndEvent a
		# connection that ended cleanly, or a reconnection that found the user offline,
		# ends it only when TikTok says the user is not live: TikTok closed a connection
		# cleanly while the live went on (F44).
		if live_ended or (
			connected_once and (ended_cleanly or offline) and not _live(username, classes, offline)
		):
			if run.active:
				viewers.live_ended()
			report(on_live_end_cb, ended_by_puzzle)
			break

		attempts += 1
		if attempts == 1:
			lost_at = time.monotonic()
		if attempts < max_attempts or (connected_once and time.monotonic() - lost_at < KEEP_TRYING):
			# Said once for a live lost, at each try of the first connection.
			if attempts == 1 or not connected_once:
				report(on_retry_cb)
			run.stopped.wait(RETRY_PAUSE if attempts < max_attempts else LATER_PAUSE)
		else:
			report(on_fail_cb)
			break


def _live(username, classes, offline):
	"""Whether the live goes on after its connection ended: not when the library
	found the user offline; when TikTok cannot tell, connecting again finds out."""
	if offline:
		return False
	try:
		return tiktok_adapter.is_live(username, classes)
	except Exception:
		log.debugWarning(f"TikTok Live Reader: is {username} live", exc_info=True)
		return True


def connect(
	username=None,
	on_connect=None,
	on_retry=None,
	on_fail=None,
	retry_count=3,
	on_live_end=None,
	current=None,
	may_clear=True,
):
	"""Start a session. The settings are read again; ``current`` are the plugin's,
	used when the file cannot be read (by the defaults, the text files are cleared).
	Not ``may_clear``: the folder's files wait to be archived, and stay."""
	global _current
	if _current is not None:
		return

	loaded = settings.load(current)
	pipeline.use_settings(loaded)
	announcer.sound_manager.set_volume(loaded.volume)
	announcer.sound_manager.start()
	announcer.sound_manager.clear()
	announcer.forget_pending_speech()
	pipeline.forget_seen()
	if not loaded.clear_on_start:
		pipeline.remember_logged()
	final_user = username if username else loaded.username

	if not final_user:
		return

	chosen_folder = store.folder
	store.guard()
	store.ensure_files_exist()
	viewers.connecting(final_user)
	if loaded.clear_on_start:
		pipeline.reset_accumulators()
		if store.folder == chosen_folder:
			clear = may_clear or store.start_apart()
		else:
			# The default folder stands in for one out of reach: what it holds is of
			# earlier lives, and is cleared only once it is in its Backups.
			clear = store.put_aside() or store.start_apart()
		if clear:
			store.clear_all()
			viewers.forget_lines()
		pipeline.update_stats_file(force=True)

	with _lock:
		if _current is not None:
			return
		run = _current = _Run()
	threading.Thread(target=_write_files_regularly, args=(run,), daemon=True).start()
	threading.Thread(
		target=_runner,
		args=(run, final_user, on_connect, on_retry, on_fail, retry_count, on_live_end),
		daemon=True,
	).start()


def disconnect():
	"""End the current run; returns at once."""
	global _current
	with _lock:
		run, _current = _current, None
	# What is written below is not announced any more.
	pipeline.connection_time = 0
	# Nothing is written when nothing was connected: closing NVDA after a live
	# wrote the stats again, its duration counted on to that moment (F43).
	if run is not None:
		run.end()
		if run.connected:
			# Before the plugin archives the files.
			pipeline.finish()
		store.guard_a_while()
		viewers.save_lines()
	pipeline.like_manager.stop()
	announcer.sound_manager.stop()
