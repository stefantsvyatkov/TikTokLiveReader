"""The session's text files in the folder chosen in the settings: written by the
connection, read by navigation, cleared and archived. What the add-on wrote is
kept in memory too, and a file that is not as written is written again from it
(F46), as is one that could not be written when it was due."""

import datetime
import os
import re
import threading
import time
from pathlib import Path

from logHandler import log

from . import settings

COMMENTS = "comments.txt"
EVENTS = "events.txt"
FOLLOWERS = "followers.txt"
GIFTS = "gifts.txt"
LIKES = "likes.txt"
REQUESTS = "requests.txt"
SHARES = "shares.txt"
STATS = "stats.txt"
TOP_GIFTERS = "top gifters.txt"
TOP_LIKES = "top likes.txt"
VISITORS = "visitors.txt"
SESSION_FILES = (
	COMMENTS,
	EVENTS,
	FOLLOWERS,
	GIFTS,
	LIKES,
	REQUESTS,
	SHARES,
	STATS,
	TOP_GIFTERS,
	TOP_LIKES,
	VISITORS,
)
BACKUPS_DIR_NAME = "Backups"
# An entry is one line of its file (F9).
LINE_BREAKS = re.compile(r"[\r\n\u2028\u2029]+")
_INVALID_NAME_CHARS = '<>:"/\\|?*'

folder = settings.DEFAULT_LOG_DIR
# The connection thread, the like timers and NVDA's main thread all write here;
# Windows appends by seeking to the end, so unguarded writes overwrite each
# other (F30), and clearing raced with writing (F22).
_lock = threading.Lock()
# Each file's text as last written or read.
_memory = {}
# The files the add-on has written: for these memory is the truth while a session
# runs and for a while after (F46: pCloud Drive showed an older copy of a file for up
# to 75 s, and a line appended to that copy took the place of the line it lacked).
# One only read is never written from memory: that may be the older copy (F94).
_ours = set()
# Those whose last writing failed: one of the same size may hold something else.
_failed = set()
# Lines for a file that is not the add-on's yet, until they are in it.
_waiting = {}
CHECK_EVERY = 5
KEEP_CHECKING = 120
_guard = None


def set_folder(directory):
	"""Use ``directory`` when it is an absolute path, the default folder otherwise."""
	global folder
	try:
		path = Path(str(directory).strip()).expanduser()
		if not path.is_absolute():
			raise ValueError("text_files_destination must be an absolute path")
	except Exception:
		path = settings.DEFAULT_LOG_DIR
	with _lock:
		if path != folder:
			_forget()
		folder = path


def _forget():
	_memory.clear()
	_ours.clear()
	_failed.clear()
	_waiting.clear()


def _read(name):
	"""What the file holds now; None when it cannot be read: taken for empty, it would
	be written over."""
	try:
		return (folder / name).read_text(encoding="utf-8", errors="replace")
	except FileNotFoundError:
		return "" if folder.is_dir() else None
	except OSError:
		log.debugWarning(f"TikTok Live Reader: reading {name}", exc_info=True)
		return None


def _fuller(before, now):
	"""Of two texts of a file, or None, the one that is no older copy: the files only
	grow. ``now`` when neither goes on from the other."""
	if now is None or (before is not None and before.startswith(now)):
		return before
	return now


def _known(name):
	"""The file's text, to be changed or copied (under the lock), None when it cannot
	be read: as the add-on wrote it, or read anew when it only read it."""
	if name in _ours:
		return _memory[name]
	now = _read(name)
	if now is None:
		return None
	_memory[name] = _fuller(_memory.get(name), now)
	return _memory[name] + "".join(_waiting.get(name, ()))


def _size(text):
	# Written in text mode: each newline takes os.linesep.
	return len(text.encode("utf-8")) + text.count("\n") * (len(os.linesep) - 1)


def _as_written(name, text):
	if name in _failed:
		return False
	try:
		return (folder / name).stat().st_size == _size(text)
	except OSError:
		return False


def _put(name, text):
	"""The whole file written, and remembered (under the lock): remembered first,
	so that the check writes what could not be written now."""
	_memory[name] = text
	_ours.add(name)
	_waiting.pop(name, None)
	_failed.add(name)
	with open(folder / name, "w", encoding="utf-8") as handle:
		handle.write(text)
	_failed.discard(name)


def _add_waiting(name):
	"""The first lines for a file the add-on has only read (under the lock). Another
	copy of it may be shown before or after they are added: the fullest one with
	them at its end holds, and the file is the add-on's from then on."""
	lines = "".join(_waiting[name])
	text = _fuller(_memory.get(name), _read(name))
	with open(folder / name, "a", encoding="utf-8") as handle:
		handle.write(lines)
	now = _read(name)
	text = _fuller(text, now if now is None else now.removesuffix(lines))
	if text is not None and now != text + lines:
		_put(name, text + lines)
		return
	if text is not None:
		_memory[name] = now
		_ours.add(name)
	# Only now: until the file is read again, navigation finds the lines here (F100).
	del _waiting[name]


def load():
	"""Read the files the add-on has not written, when not read yet or changed since:
	navigation finds them in memory and does not wait for a slow folder (F81). Not
	under the lock, which NVDA's main thread takes too."""
	for name in SESSION_FILES:
		file, before = folder / name, _memory.get(name)
		if name in _ours or (before is not None and _as_written(name, before)):
			continue
		try:
			now = file.read_text(encoding="utf-8", errors="replace")
		except OSError:
			continue
		with _lock:
			if file == folder / name and name not in _ours:
				_memory[name] = _fuller(_memory.get(name), now)


def check():
	"""Write again, from memory, each file of the add-on's writing whose size is not
	what it wrote; True when all are as written."""
	with _lock:
		for name in list(_waiting):
			try:
				_add_waiting(name)
			except OSError:
				log.debugWarning(f"TikTok Live Reader: writing {name}", exc_info=True)
		written = not _waiting
		for name in _ours:
			text = _memory[name]
			if not _as_written(name, text):
				try:
					_put(name, text)
					log.debug(f"TikTok Live Reader: {name} written again, it was not as written")
				except OSError:
					written = False
					log.debugWarning(f"TikTok Live Reader: writing {name} again", exc_info=True)
	return written


class _Guard:
	"""Checks the files every CHECK_EVERY seconds until told to stop, then
	KEEP_CHECKING seconds more, and for as long as something could not be written
	(F80); then forgets them, and the files are the truth again."""

	def __init__(self):
		self.until = None
		self.stopped = threading.Event()
		threading.Thread(target=self._run, daemon=True).start()

	def _run(self):
		global _guard
		load()
		while not self.stopped.wait(CHECK_EVERY):
			written = check()
			load()
			# Decided under the lock: a session starting now keeps this guard on.
			with _lock:
				if written and self.until is not None and time.monotonic() >= self.until:
					if _guard is self:
						_guard = None
						_forget()
					return


def guard():
	"""Keep the files as written while a session runs."""
	global _guard
	with _lock:
		if _guard is not None:
			_guard.until = None
		else:
			# Read again: they may have been changed by hand since.
			_forget()
			_guard = _Guard()


def guard_a_while():
	"""The session ended: check its files KEEP_CHECKING seconds more."""
	with _lock:
		if _guard is not None:
			_guard.until = time.monotonic() + KEEP_CHECKING


def stop_guarding():
	"""NVDA closes: the files checked once more, now."""
	global _guard
	with _lock:
		running, _guard = _guard, None
		if running is not None:
			running.stopped.set()
	if running is not None:
		check()
	forget()


def forget():
	"""Read the files again, as kept from before (the add-on starting anew)."""
	with _lock:
		_forget()


def path(name):
	return folder / name


def session_files():
	return [folder / name for name in SESSION_FILES]


def usable_folder(directory):
	"""``directory`` if it can be created, else the default folder."""
	for candidate in (directory, settings.DEFAULT_LOG_DIR):
		try:
			path = Path(str(candidate).strip()).expanduser()
			if not path.is_absolute():
				continue
			path.mkdir(parents=True, exist_ok=True)
			return path
		except Exception:
			continue
	return settings.DEFAULT_LOG_DIR


def ensure_files_exist():
	set_folder(usable_folder(folder))
	with _lock:
		for name in SESSION_FILES:
			# Made only when it is not there: a file that cannot be looked at stays.
			try:
				with open(folder / name, "x", encoding="utf-8") as handle:
					handle.write(_memory.setdefault(name, ""))
			except FileExistsError:
				pass
			except OSError:
				log.debugWarning(f"TikTok Live Reader: creating {name}", exc_info=True)


def clear_all():
	with _lock:
		for name in SESSION_FILES:
			try:
				_put(name, "")
			except OSError:
				log.debugWarning(f"TikTok Live Reader: clearing {name}", exc_info=True)


def append(name, line):
	"""Add a line; to a file not as written, the whole text from memory (F46)."""
	with _lock:
		if name not in _ours:
			_waiting.setdefault(name, []).append(line + "\n")
			_add_waiting(name)
			return
		text = _memory[name]
		if _as_written(name, text):
			_memory[name] = text + line + "\n"
			with open(folder / name, "a", encoding="utf-8") as handle:
				handle.write(line + "\n")
		else:
			_put(name, text + line + "\n")
			log.debug(f"TikTok Live Reader: {name} written again, it was not as written")


def write(name, text):
	"""Make ``text`` the whole file; one that holds it already is left alone."""
	with _lock:
		if _memory.get(name) != text or not _as_written(name, text):
			_put(name, text)


def rewrite(name, change):
	"""Put ``change(line)`` in place of each line it does not answer None for (the
	line stripped); nothing is written when it changes none. Read and written
	under one lock: no line appended meanwhile is lost. False when the file cannot
	be read, and stays as it is."""
	with _lock:
		text = _known(name)
		if text is None:
			return False
		lines = text.split("\n")
		changed = False
		for index, line in enumerate(lines):
			new = change(line.strip()) if line.strip() else None
			if new is not None:
				lines[index] = new
				changed = True
		if changed:
			_put(name, "\n".join(lines))
	return True


def read_text(name):
	"""The file's text as the add-on wrote it (empty when there is none); read from
	the file the first time, a damaged character as U+FFFD. What is remembered is
	given at once, also while a slow folder keeps a writer at its file."""
	text = _memory.get(name)
	if text is not None:
		return text + "".join(_waiting.get(name, ()))
	with _lock:
		return _known(name) or ""


def read_entries(name):
	"""The file's non-empty lines, stripped."""
	return [line.strip() for line in read_text(name).split("\n") if line.strip()]


def safe_name(name):
	cleaned = "".join(ch for ch in str(name) if ch not in _INVALID_NAME_CHARS and ord(ch) >= 32)
	return cleaned.strip().rstrip(".")


def archive_session(username):
	"""Copy the finished session's text files, as written, into Backups/<date time host>/.
	False when any of them could not be read or copied."""
	try:
		with _lock:
			texts = {
				name: _known(name) for name in SESSION_FILES if name in _memory or (folder / name).is_file()
			}
		if not texts and not folder.is_dir():
			return False
		_archive(username, {name: text for name, text in texts.items() if text is not None})
		return None not in texts.values()
	except Exception:
		log.debugWarning("TikTok Live Reader: archiving the session", exc_info=True)
		return False


def put_aside():
	"""Copy all the folder's text files into Backups, for them to be cleared; False
	when any of them could not be read or copied: then they must not be."""
	try:
		with _lock:
			texts = {name: _known(name) for name in SESSION_FILES}
		if None in texts.values():
			raise OSError("a text file cannot be read")
		_archive("", texts)
		return True
	except Exception:
		log.warning("TikTok Live Reader: the earlier text files stay, they were not copied", exc_info=True)
		return False


def start_apart():
	"""Use a new folder in this one, whose files must stay as they are; False when it
	cannot be made."""
	apart = folder / datetime.datetime.now().strftime("%Y-%m-%d %H-%M-%S")
	try:
		apart.mkdir()
	except OSError:
		log.warning("TikTok Live Reader: no new folder for the text files", exc_info=True)
		return False
	set_folder(apart)
	ensure_files_exist()
	return True


def _archive(username, texts):
	if not any(texts.values()):
		return None

	host = safe_name(username) or "unknown"
	stamp = datetime.datetime.now().strftime("%Y-%m-%d %H-%M-%S")
	base = folder / BACKUPS_DIR_NAME / f"{stamp} {host}"

	target = base
	suffix = 2
	while target.exists():
		target = base.with_name(f"{base.name} ({suffix})")
		suffix += 1

	target.mkdir(parents=True, exist_ok=True)
	for name, text in texts.items():
		with open(target / name, "w", encoding="utf-8") as handle:
			handle.write(text)
	return target
