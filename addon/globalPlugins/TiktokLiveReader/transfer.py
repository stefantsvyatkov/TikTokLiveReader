"""Exporting the settings with the viewers renamed and ignored always into one file,
and importing them on another computer (the settings dialog's General page)."""

import configparser
import json
from pathlib import Path

from . import settings

FORMAT = "TikTok Live Reader settings"
VERSION = 1
DEFAULT_FILE_NAME = "TikTok Live Reader settings.json"


class NotSettings(Exception):
	"""The file holds no settings the add-on exported, or cannot be read."""


def write(path, chosen, names, ignored):
	"""Write ``chosen`` (Settings), ``names`` (key -> {"custom", "name", "handle"})
	and ``ignored`` (key -> {"name", "handle"}) into ``path``."""
	config = settings.to_config(chosen)
	data = {
		"format": FORMAT,
		"version": VERSION,
		"settings": {section: dict(config[section]) for section in config.sections()},
		"names": names,
		"ignored": ignored,
	}
	Path(path).write_text(json.dumps(data, ensure_ascii=False, indent="\t"), encoding="utf-8")


def _text(value):
	return value if isinstance(value, str) else ""


def _people(found, *fields):
	"""The entries of ``found`` with the fields given, as text; others are left out."""
	if not isinstance(found, dict):
		return {}
	people = {}
	for key, entry in found.items():
		if isinstance(entry, dict):
			people[str(key)] = {field: _text(entry.get(field)) for field in fields}
	return people


def read(path):
	"""(Settings, names, ignored) as ``write`` wrote them; raises NotSettings."""
	try:
		data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
	except (OSError, ValueError) as error:
		raise NotSettings(str(error)) from error
	if (
		not isinstance(data, dict)
		or data.get("format") != FORMAT
		or not isinstance(data.get("settings"), dict)
	):
		raise NotSettings("not an exported settings file")
	config = configparser.ConfigParser()
	try:
		config.read_dict(
			{
				str(section): {str(key): str(value) for key, value in values.items()}
				for section, values in data["settings"].items()
				if isinstance(values, dict)
			}
		)
		chosen = settings.from_config(settings.apply_config_defaults(config))
	except (configparser.Error, ValueError) as error:
		raise NotSettings(str(error)) from error
	chosen.retry_count = min(max(chosen.retry_count, 1), 10)
	chosen.volume = min(max(chosen.volume, 0), 100)
	names = {
		key: entry
		for key, entry in _people(data.get("names"), "custom", "name", "handle").items()
		if entry["custom"]
	}
	ignored = _people(data.get("ignored"), "name", "handle")
	return chosen, names, ignored
