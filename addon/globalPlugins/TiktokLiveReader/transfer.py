"""Exporting the settings with the viewers renamed and ignored always into one file,
and importing them on another computer (the settings dialog's General page)."""

import configparser
import json
import re
from pathlib import Path

from . import settings, viewers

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


def is_here(folder):
	"""Whether this computer has the folder a file names, whole and with a drive letter.
	One on a network is not looked for: NVDA would wait for it, and Windows would sign
	in to the server of whoever made the file (F93)."""
	path = Path(folder)
	return bool(re.fullmatch("[A-Za-z]:", path.drive)) and path.is_absolute() and path.is_dir()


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
	config = settings.new_config()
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
	return chosen, viewers.named(data.get("names")), viewers.entries(data.get("ignored"), "name", "handle")
