"""The viewers the host renamed or ignored, and which viewer each line of the text
files is about: what the viewer menu (NVDA+Shift+Control+M) acts on.

A viewer is known by TikTok's user id, which stays when they change their name,
else by their handle. Names and the viewers ignored always are kept in
tiktokLiveReader-viewers.json with those ignored in the current live; the lines,
with where each names its viewer, in tiktokLiveReader-lines.json, written when a
session ends. A viewer renamed is named so in the lines already written as well."""

import json
import shutil
import threading
import urllib.parse
from dataclasses import dataclass

from logHandler import log

from . import settings, store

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
		return PROFILE + urllib.parse.quote(self.handle, safe="") if self.handle else ""

	def label(self):
		return f"{self.name} (@{self.handle})" if self.handle and self.handle != self.name else self.name


_lock = threading.Lock()
# One writer of a file at a time, each with what there is by then: the connection
# thread and the main thread both save.
_saving = threading.Lock()
_names = {}
_always = {}
# The live connected to, by its user and start time, and the viewers ignored in
# it, still ignored after it ended (the last likes and the top lists are written
# then) until the next live.
_live = {"user": "", "started": 0, "ended": False, "ignored": {}}
# Line -> (key, where the name begins in it, the name), oldest first; the place is
# None when not known (a file of 2.0's first builds). The people by key.
_lines = {}
_people = {}
# The names each viewer had before a rename or a restore: a line formatted with
# one of them and written just after is named anew when noted.
_replaced = {}
# The files that were there and could not be read.
_unread = set()
# The text files a viewer's lines are in: not stats.txt, which names nobody.
LINE_FILES = tuple(name for name in store.SESSION_FILES if name != store.STATS)


def _text(value):
	return value if isinstance(value, str) else ""


def _writable(value):
	"""Text from a file, of one line and such as a text file can hold: JSON may have
	half of a character (F85)."""
	return store.LINE_BREAKS.sub(" ", _text(value).encode("utf-8", "replace").decode("utf-8"))


def key_of(person):
	"""The key of an events.Person, "" for nobody."""
	if person is None or not person.present:
		return ""
	uid = person.user_id
	if uid not in (None, "", 0, "0"):
		return str(uid)
	handle = _text(person.unique_id)
	return "@" + handle if handle else ""


def entries(found, *fields):
	"""The people in a part of a file (key -> entry), each with ``fields`` as text of
	one line. What is no such entry is left out: the file may be damaged or edited
	by hand."""
	if not isinstance(found, dict):
		return {}
	return {
		_writable(str(key)): {field: _writable(entry.get(field)) for field in fields}
		for key, entry in found.items()
		if isinstance(entry, dict)
	}


def named(found):
	"""The names the host gave in a part of a file, as ``names`` gives them."""
	people = entries(found, "custom", "name", "handle")
	for entry in people.values():
		# As the dialog asking for a new name gives it.
		entry["custom"] = " ".join(entry["custom"].split())
	return {key: entry for key, entry in people.items() if entry["custom"]}


def _entry(viewer):
	return {"name": viewer.name, "handle": viewer.handle}


def _viewer(key, entry):
	return Viewer(key, entry["name"], entry["handle"])


def load():
	"""Read what was kept; nothing when the files are missing, and what can be read of
	damaged ones."""
	global _live
	data = _read(PATH)
	lines = _read(LINES_PATH)
	with _lock:
		_names.clear()
		_always.clear()
		_lines.clear()
		_people.clear()
		_names.update(named(data.get("names")))
		_always.update(entries(data.get("ignored"), "name", "handle"))
		live = _part(data, "live")
		started = live.get("started")
		_live = {
			"user": _text(live.get("user")),
			"started": started if isinstance(started, int) else 0,
			"ended": bool(live.get("ended")),
			"ignored": entries(live.get("ignored"), "name", "handle"),
		}
		for key, entry in entries(lines.get("people"), "name", "handle").items():
			_people[key] = _viewer(key, entry)
		for line, value in _part(lines, "lines").items():
			entry = _line_entry(value)
			if entry[0] in _people:
				_lines[line] = entry


def _part(data, name):
	value = data.get(name)
	return value if isinstance(value, dict) else {}


def _line_entry(value):
	"""(key, place, name) from the lines file: a list, or the key alone (version 1)."""
	if isinstance(value, list) and len(value) == 3:
		key, at, name = value
		if isinstance(at, int) and isinstance(name, str) and name:
			return str(key), at, name
		return str(key), None, None
	return str(value), None, None


def _read(path):
	_unread.discard(path)
	try:
		data = json.loads(path.read_text(encoding="utf-8"))
		if not isinstance(data, dict):
			raise ValueError("not an object")
		return data
	except FileNotFoundError:
		return {}
	except Exception:
		log.warning(f"TikTok Live Reader: {path.name} cannot be read", exc_info=True)
		_unread.add(path)
		return {}


def _write(path, data):
	try:
		if path in _unread:
			# The names in it may still be of use: the first writing does not end them.
			if path == PATH:
				shutil.copy2(path, path.with_suffix(".damaged.json"))
			_unread.discard(path)
		settings.replace_file(path, json.dumps(data, ensure_ascii=False))
	except Exception:
		log.debugWarning(f"TikTok Live Reader: writing {path.name}", exc_info=True)


def _save():
	with _saving:
		with _lock:
			live = {**_live, "ignored": dict(_live["ignored"])}
			data = {"version": 1, "names": dict(_names), "ignored": dict(_always), "live": live}
		_write(PATH, data)


def save_lines():
	with _saving:
		with _lock:
			people = {key: _entry(_people[key]) for key, _at, _name in _lines.values() if key in _people}
			data = {
				"version": 2,
				"people": people,
				"lines": {line: list(entry) for line, entry in _lines.items()},
			}
		_write(LINES_PATH, data)


def note(line, person, name, shown=None, at=0):
	"""``line``, just written to a text file, is about ``person``, whom the add-on
	names ``name`` when not renamed; the line names them ``shown`` from ``at`` on."""
	key = key_of(person)
	if not key:
		return
	viewer = Viewer(key, name or _text(person.unique_id), _text(person.unique_id))
	text = line.strip()
	at -= len(line) - len(line.lstrip())
	place = (at, shown) if shown and at >= 0 and text[at : at + len(shown)] == shown else (None, None)
	with _lock:
		if _people.get(key) != viewer:
			_people[key] = viewer
		_lines.pop(text, None)
		_lines[text] = (key, *place)
		while len(_lines) > MAX_LINES:
			del _lines[next(iter(_lines))]
		custom = _names.get(key)
		now = custom["custom"] if custom else viewer.name
		late = place[0] is not None and shown != now and shown in _replaced.get(key, ())
	if late:
		_rename_lines({key: now})


def forget(lines):
	"""``lines`` are in none of the text files any more."""
	with _lock:
		for line in lines:
			_lines.pop(line, None)


def known(key):
	"""The viewer with this key: of a line, or one the host renamed; else None."""
	with _lock:
		return _people.get(key) or (_viewer(key, _names[key]) if key in _names else None)


def for_line(line):
	"""The viewer a line of a text file is about, None when not known."""
	with _lock:
		entry = _lines.get(line.strip())
		return _people.get(entry[0]) if entry else None


def _current_name(key, entry=None):
	"""What the add-on names the viewer now: the host's name, else TikTok's
	(``entry`` is their names entry, when they were renamed until now)."""
	custom = _names.get(key)
	if custom:
		return custom["custom"]
	if key in _people:
		return _people[key].name
	return _text((entry or {}).get("name"))


def _rename_lines(names):
	"""Name the viewers in the lines already written as ``names`` (key -> name) has
	it: only where a line names them, the rest of it as it was."""
	with _lock:
		changes = {}
		for line, (key, at, shown) in _lines.items():
			name = names.get(key)
			if at is None or not name or name == shown:
				continue
			changes[line] = (line[:at] + name + line[at + len(shown) :], (key, at, name))
	if not changes:
		return
	everywhere = True
	for name in LINE_FILES:
		try:
			if not store.rewrite(name, lambda text: changes[text][0] if text in changes else None):
				everywhere = False
		except OSError:
			everywhere = False
			log.debugWarning(f"TikTok Live Reader: renaming in {name}", exc_info=True)
	with _lock:
		renamed = {}
		for line, entry in _lines.items():
			new, new_entry = changes.get(line, (line, entry))
			if new != line and not everywhere:
				# A file out of reach may hold the line as it was: still the viewer's.
				renamed[line] = entry
			renamed[new] = new_entry
		_lines.clear()
		_lines.update(renamed)


def forget_lines():
	"""The text files were cleared."""
	with _lock:
		_lines.clear()
		_people.clear()
		_replaced.clear()
	save_lines()


def custom_name(person_or_key):
	"""The name the host gave this person (an events.Person or a key), else None."""
	key = person_or_key if isinstance(person_or_key, str) else key_of(person_or_key)
	if not key:
		return None
	with _lock:
		entry = _names.get(key)
		return entry["custom"] if entry else None


def _replacing(key, entry=None):
	"""Note the viewer's name as it is before it changes (under the lock)."""
	_replaced.setdefault(key, set()).add(_current_name(key, entry))


def rename(viewer, name):
	with _lock:
		_replacing(viewer.key, _entry(viewer))
		_names[viewer.key] = {"custom": name, **_entry(viewer)}
	_save()
	_rename_lines({viewer.key: name})


def restore_name(viewer):
	with _lock:
		_replacing(viewer.key, _entry(viewer))
		entry = _names.pop(viewer.key, None)
		name = _current_name(viewer.key, entry or _entry(viewer))
	_save()
	_rename_lines({viewer.key: name})


def names():
	"""The names the host gave: key -> {"custom", "name", "handle"}."""
	with _lock:
		return {key: dict(entry) for key, entry in _names.items()}


def set_names(chosen):
	"""Keep only the names in ``chosen`` (as ``names`` gives them, the settings
	dialog's list); the lines of every viewer whose name changed name them anew."""
	chosen = {str(key): dict(entry) for key, entry in chosen.items() if _text(entry.get("custom"))}
	with _lock:
		before = {key: dict(entry) for key, entry in _names.items()}
		for key in set(before) | set(chosen):
			if before.get(key, {}).get("custom") != chosen.get(key, {}).get("custom"):
				_replacing(key, before.get(key) or chosen.get(key))
		_names.clear()
		_names.update(chosen)
		changed = {
			key: _current_name(key, before.get(key) or chosen.get(key))
			for key in set(before) | set(chosen)
			if before.get(key, {}).get("custom") != chosen.get(key, {}).get("custom")
		}
	_save()
	_rename_lines(changed)
	if changed:
		# Also between sessions, whose end would write them.
		save_lines()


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


def set_always_ignored(people):
	"""Ignore always just these viewers (the settings dialog's list)."""
	with _lock:
		_always.clear()
		_always.update({viewer.key: _entry(viewer) for viewer in people})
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
