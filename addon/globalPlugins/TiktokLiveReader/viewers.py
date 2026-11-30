"""The viewers the host renamed or ignored, and which viewer each line of the text
files is about: what the viewer menu (NVDA+Shift+Control+M) acts on.

A viewer is known by TikTok's user id, which stays when they change their name,
else by their handle. Names and the viewers ignored always are kept in
tiktokLiveReader-viewers.json with those ignored in the current live; the lines
in tiktokLiveReader-lines.json, written when a session ends."""

import json
import threading
from dataclasses import dataclass

from logHandler import log

from . import settings

PATH = settings.CONFIG_DIR / "tiktokLiveReader-viewers.json"
LINES_PATH = settings.CONFIG_DIR / "tiktokLiveReader-lines.json"
MAX_LINES = 50000
PROFILE = "https://www.tiktok.com/@"


@dataclass(frozen=True)
class Viewer:
	"""``name`` is the one the add-on gave them before any renaming; ``handle`` is
	empty when TikTok did not send it."""

	key: str
	name: str
	handle: str

	@property
	def profile_link(self):
		return PROFILE + self.handle if self.handle else ""

	def label(self):
		return f"{self.name} (@{self.handle})" if self.handle and self.handle != self.name else self.name


_lock = threading.Lock()
_names = {}
_always = {}
# The live connected to, by its user and start time, and the viewers ignored in
# it, still ignored after it ended (the last likes and the top lists are written
# then) until the next live.
_live = {"user": "", "started": 0, "ended": False, "ignored": {}}
# Line -> key, oldest first; the people by key.
_lines = {}
_people = {}


def _text(value):
	return value if isinstance(value, str) else ""


def key_of(person):
	"""The key of an events.Person, "" for nobody."""
	if person is None or not person.present:
		return ""
	uid = person.user_id
	if uid not in (None, "", 0, "0"):
		return str(uid)
	handle = _text(person.unique_id)
	return "@" + handle if handle else ""


def _entry(viewer):
	return {"name": viewer.name, "handle": viewer.handle}


def _viewer(key, entry):
	return Viewer(key, _text(entry.get("name")), _text(entry.get("handle")))


def load():
	"""Read what was kept; nothing when the files are missing or damaged."""
	global _live
	data = _read(PATH)
	lines = _read(LINES_PATH)
	with _lock:
		_names.clear()
		_always.clear()
		_lines.clear()
		_people.clear()
		_names.update(
			{str(k): dict(v) for k, v in (data.get("names") or {}).items() if _text(v.get("custom"))}
		)
		_always.update({str(k): dict(v) for k, v in (data.get("ignored") or {}).items()})
		live = data.get("live") or {}
		_live = {
			"user": _text(live.get("user")),
			"started": int(live.get("started") or 0),
			"ended": bool(live.get("ended")),
			"ignored": {str(k): dict(v) for k, v in (live.get("ignored") or {}).items()},
		}
		for key, entry in (lines.get("people") or {}).items():
			_people[str(key)] = _viewer(str(key), entry)
		for line, key in (lines.get("lines") or {}).items():
			if str(key) in _people:
				_lines[line] = str(key)


def _read(path):
	try:
		data = json.loads(path.read_text(encoding="utf-8"))
		return data if isinstance(data, dict) else {}
	except FileNotFoundError:
		return {}
	except Exception:
		log.debugWarning(f"TikTok Live Reader: reading {path.name}", exc_info=True)
		return {}


def _write(path, data):
	try:
		path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
	except Exception:
		log.debugWarning(f"TikTok Live Reader: writing {path.name}", exc_info=True)


def _save():
	with _lock:
		data = {"version": 1, "names": dict(_names), "ignored": dict(_always), "live": dict(_live)}
	_write(PATH, data)


def save_lines():
	with _lock:
		people = {key: _entry(_people[key]) for key in set(_lines.values()) if key in _people}
		data = {"version": 1, "people": people, "lines": dict(_lines)}
	_write(LINES_PATH, data)


def note(line, person, name):
	"""``line``, just written to a text file, is about ``person``, whom the add-on
	names ``name`` when not renamed."""
	key = key_of(person)
	if not key:
		return
	viewer = Viewer(key, name or _text(person.unique_id), _text(person.unique_id))
	with _lock:
		if _people.get(key) != viewer:
			_people[key] = viewer
		_lines.pop(line.strip(), None)
		_lines[line.strip()] = key
		while len(_lines) > MAX_LINES:
			del _lines[next(iter(_lines))]


def for_line(line):
	"""The viewer a line of a text file is about, None when not known."""
	with _lock:
		key = _lines.get(line.strip())
		return _people.get(key) if key else None


def forget_lines():
	"""The text files were cleared."""
	with _lock:
		_lines.clear()
		_people.clear()
	save_lines()


def custom_name(person_or_key):
	"""The name the host gave this person (an events.Person or a key), else None."""
	key = person_or_key if isinstance(person_or_key, str) else key_of(person_or_key)
	if not key:
		return None
	with _lock:
		entry = _names.get(key)
		return entry["custom"] if entry else None


def rename(viewer, name):
	with _lock:
		_names[viewer.key] = {"custom": name, **_entry(viewer)}
	_save()


def restore_name(viewer):
	with _lock:
		_names.pop(viewer.key, None)
	_save()


def ignored(person_or_key):
	"""Whether this person's events are ignored, in this live or always."""
	key = person_or_key if isinstance(person_or_key, str) else key_of(person_or_key)
	if not key:
		return False
	with _lock:
		return key in _always or key in _live["ignored"]


def ignore(viewer, always):
	with _lock:
		(_always if always else _live["ignored"])[viewer.key] = _entry(viewer)
	_save()


def stop_ignoring(viewer):
	with _lock:
		_always.pop(viewer.key, None)
		_live["ignored"].pop(viewer.key, None)
	_save()


def always_ignored():
	"""The viewers ignored always, by their names."""
	with _lock:
		people = [_viewer(key, entry) for key, entry in _always.items()]
	return sorted(people, key=lambda viewer: viewer.label().casefold())


def keep_always_ignored(keys):
	"""Ignore always only the viewers with these keys (the settings dialog's list)."""
	keys = set(keys)
	with _lock:
		for key in [key for key in _always if key not in keys]:
			del _always[key]
	_save()


def connecting(username):
	"""A session connects to ``username``'s live: those ignored in a live that
	ended or in another user's live are not ignored here."""
	with _lock:
		changed = _live["user"] != username or _live["ended"]
		if changed:
			_live.update(user=username, started=0, ended=False, ignored={})
	if changed:
		_save()


def live_started(started):
	"""The live connected to started at ``started``: a live started at another time
	is another live."""
	if not started:
		return
	with _lock:
		changed = _live["started"] != started
		if changed:
			if _live["started"]:
				_live["ignored"] = {}
			_live["started"] = started
	if changed:
		_save()


def live_ended():
	with _lock:
		_live["ended"] = True
	_save()
