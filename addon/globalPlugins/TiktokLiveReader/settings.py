"""The add-on's settings: one Settings object, read from and written to
tiktokLiveReader.ini in NVDA's configuration folder."""

import configparser
import io
import os
import shutil
from dataclasses import dataclass, field
from pathlib import Path

from logHandler import log

ADDON_DIR = Path(__file__).resolve().parent
DEFAULT_LOG_DIR = Path.home() / "Documents" / "TikTok live"
DEFAULT_RECORDINGS_DIR = Path.home() / "Videos" / "TikTok live"
# Stored names of the recording qualities (recorder.py maps them to TikTok's).
RECORDING_QUALITIES = ("video", "audio")
DEFAULT_RECORDING = {
	"auto_start": False,
	"quality": RECORDING_QUALITIES[0],
	"folder": str(DEFAULT_RECORDINGS_DIR),
}

DEFAULT_EVENT_PREFS = {
	"comments": True,
	"fan_club": True,
	"followers": True,
	"gifts": True,
	"likes": True,
	"requests": True,
	"shares": True,
	"visitors": False,
}
DEFAULT_BEHAVIOR = {
	"clear_on_start": True,
	"clean_usernames": True,
	"retry_count": 3,
	"backup_sessions": False,
}
DEFAULT_SOUNDS = {
	"play_sounds": False,
	"volume": 70,
}
# Every section but main with its keys and their default values.
SECTION_DEFAULTS = {
	"events": DEFAULT_EVENT_PREFS,
	"auto_speak": {**DEFAULT_EVENT_PREFS, "enabled": False},
	"sound_events": DEFAULT_EVENT_PREFS,
	"behavior": DEFAULT_BEHAVIOR,
	"sounds": DEFAULT_SOUNDS,
	"recording": DEFAULT_RECORDING,
}


def user_config_dir():
	"""NVDA's own configuration folder, which survives add-on updates; the add-on
	folder when NVDA is not there."""
	try:
		import NVDAState

		path = Path(NVDAState.WritePaths.configDir)
		if path.is_dir():
			return path
	except Exception:
		pass
	try:
		import globalVars

		path = Path(globalVars.appArgs.configPath)
		if path.is_dir():
			return path
	except Exception:
		pass
	return ADDON_DIR


CONFIG_DIR = user_config_dir()
CONFIG_PATH = CONFIG_DIR / "tiktokLiveReader.ini"
POSITIONS_PATH = CONFIG_DIR / "tiktokLiveReader-positions.json"
# Where these files lived up to version 1.7, inside the add-on folder.
LEGACY_CONFIG_PATH = ADDON_DIR / "config.ini"
LEGACY_POSITIONS_PATH = ADDON_DIR / "positions.json"


def migrate_user_files():
	"""Copy settings left in the add-on folder to their new home, once."""
	for new_path, old_path in ((CONFIG_PATH, LEGACY_CONFIG_PATH), (POSITIONS_PATH, LEGACY_POSITIONS_PATH)):
		try:
			if new_path == old_path or new_path.exists() or not old_path.is_file():
				continue
			new_path.parent.mkdir(parents=True, exist_ok=True)
			shutil.copy2(str(old_path), str(new_path))
		except Exception:
			log.debugWarning(f"TikTok Live Reader: moving {old_path}", exc_info=True)


def resolve_destination(raw, default=DEFAULT_LOG_DIR):
	"""An absolute folder (for the text files, or ``default``'s); the default one
	for anything else."""
	try:
		path = Path(str(raw).strip()).expanduser()
		if not path.is_absolute():
			raise ValueError("the folder must be an absolute path")
		return str(path)
	except Exception:
		return str(default)


@dataclass
class Settings:
	username: str = ""
	text_files_destination: str = str(DEFAULT_LOG_DIR)
	events: dict = field(default_factory=lambda: dict(DEFAULT_EVENT_PREFS))
	auto_speak: dict = field(default_factory=lambda: dict(DEFAULT_EVENT_PREFS))
	sounds: dict = field(default_factory=lambda: dict(DEFAULT_EVENT_PREFS))
	auto_speak_enabled: bool = False
	clear_on_start: bool = DEFAULT_BEHAVIOR["clear_on_start"]
	clean_usernames: bool = DEFAULT_BEHAVIOR["clean_usernames"]
	retry_count: int = DEFAULT_BEHAVIOR["retry_count"]
	backup_sessions: bool = DEFAULT_BEHAVIOR["backup_sessions"]
	play_sounds: bool = DEFAULT_SOUNDS["play_sounds"]
	volume: int = DEFAULT_SOUNDS["volume"]
	record_on_connect: bool = DEFAULT_RECORDING["auto_start"]
	record_quality: str = DEFAULT_RECORDING["quality"]
	recordings_folder: str = DEFAULT_RECORDING["folder"]


def new_config():
	"""A parser that takes values as they are: "%" may be in a folder's name."""
	return configparser.ConfigParser(interpolation=None)


def replace_file(path, text):
	"""Put ``text`` in ``path`` in one step: a power cut, a full disk or a crash
	meanwhile leaves the file as it was."""
	fresh = path.with_name(path.name + ".new")
	try:
		with open(fresh, "w", encoding="utf-8") as handle:
			handle.write(text)
			handle.flush()
			os.fsync(handle.fileno())
		try:
			os.replace(fresh, path)
		except OSError:
			# Another program holds the file open: written in place, as before.
			path.write_text(text, encoding="utf-8")
	finally:
		try:
			fresh.unlink(missing_ok=True)
		except OSError:
			log.debugWarning(f"TikTok Live Reader: {fresh.name} stays", exc_info=True)


def _write_config(config):
	global _unread
	if _unread:
		# What is in it may still be of use: the first writing does not end it (F87).
		shutil.copy2(CONFIG_PATH, CONFIG_PATH.with_suffix(".damaged.ini"))
		_unread = False
	text = io.StringIO()
	config.write(text)
	replace_file(CONFIG_PATH, text.getvalue())


def _as_ini(value):
	if isinstance(value, bool):
		return "true" if value else "false"
	return str(value)


def read_config_file():
	"""The file as it is, empty when there is none; raises when it cannot be read
	(ConfigParser.read() takes such a file for an empty one)."""
	config = new_config()
	try:
		# utf-8-sig: a byte order mark (old Notepad, PowerShell 5) is not part of
		# the first section header (F29).
		with open(CONFIG_PATH, encoding="utf-8-sig") as handle:
			config.read_file(handle)
	except FileNotFoundError:
		pass
	if "events" not in config and "auto_read" in config:
		config["events"] = config["auto_read"]
	return config


def apply_config_defaults(config):
	"""Add every missing section and key with its default value."""
	if "main" not in config:
		config["main"] = {"username": ""}
	if "text_files_destination" not in config["main"]:
		config["main"]["text_files_destination"] = str(DEFAULT_LOG_DIR)
	for section, defaults in SECTION_DEFAULTS.items():
		if section not in config:
			config[section] = {}
		for key, value in defaults.items():
			if key not in config[section]:
				config[section][key] = _as_ini(value)
	return config


def _drop_bad_values(config):
	"""Remove the values that are not what their key holds (a word for a number), so
	that each is replaced by its default and not all the settings with it."""
	for section, defaults in SECTION_DEFAULTS.items():
		for key, default in defaults.items():
			read = {bool: config.getboolean, int: config.getint}.get(type(default), config.get)
			try:
				read(section, key, fallback=default)
			except ValueError:
				log.warning(f"TikTok Live Reader: {section}.{key} cannot be read; using its default")
				config.remove_option(section, key)


def _section(config, section):
	return {
		key: config.getboolean(section, key, fallback=value) for key, value in DEFAULT_EVENT_PREFS.items()
	}


def from_config(config):
	return Settings(
		username=config.get("main", "username", fallback=""),
		text_files_destination=config.get("main", "text_files_destination", fallback=str(DEFAULT_LOG_DIR)),
		events=_section(config, "events"),
		auto_speak=_section(config, "auto_speak"),
		sounds=_section(config, "sound_events"),
		auto_speak_enabled=config.getboolean("auto_speak", "enabled", fallback=False),
		clear_on_start=config.getboolean(
			"behavior", "clear_on_start", fallback=DEFAULT_BEHAVIOR["clear_on_start"]
		),
		clean_usernames=config.getboolean(
			"behavior", "clean_usernames", fallback=DEFAULT_BEHAVIOR["clean_usernames"]
		),
		retry_count=config.getint("behavior", "retry_count", fallback=DEFAULT_BEHAVIOR["retry_count"]),
		backup_sessions=config.getboolean(
			"behavior", "backup_sessions", fallback=DEFAULT_BEHAVIOR["backup_sessions"]
		),
		play_sounds=config.getboolean("sounds", "play_sounds", fallback=DEFAULT_SOUNDS["play_sounds"]),
		volume=config.getint("sounds", "volume", fallback=DEFAULT_SOUNDS["volume"]),
		record_on_connect=config.getboolean(
			"recording", "auto_start", fallback=DEFAULT_RECORDING["auto_start"]
		),
		record_quality=_quality(config.get("recording", "quality", fallback=DEFAULT_RECORDING["quality"])),
		recordings_folder=config.get("recording", "folder", fallback=DEFAULT_RECORDING["folder"]),
	)


def _quality(name):
	return name if name in RECORDING_QUALITIES else DEFAULT_RECORDING["quality"]


def load(otherwise=None):
	"""The settings in the file, defaults for missing keys; ``otherwise`` when there
	is no file or it cannot be read (without it, defaults or the error). Settings that
	could not be saved are newer than the file's: they are saved now, if they can be,
	and used."""
	if _unsaved is not None:
		newest = _unsaved
		try:
			save(newest)
		except Exception:
			log.warning("TikTok Live Reader: the settings are still not saved", exc_info=True)
		return newest
	if otherwise is None:
		return from_config(read_config_file())
	try:
		config = read_config_file()
		if config.sections():
			return from_config(config)
		log.warning("TikTok Live Reader: the settings file is missing; using the settings read before")
	except (OSError, ValueError, configparser.Error):
		log.warning(
			"TikTok Live Reader: the settings file cannot be read; using the settings read before",
			exc_info=True,
		)
	return otherwise


def load_and_complete():
	"""The settings in the file, which is written back with every missing key filled
	in; all defaults when it cannot be read."""
	global _unread
	_unread = False
	try:
		config = read_config_file()
		_drop_bad_values(config)
		loaded = from_config(apply_config_defaults(config))
	except Exception:
		log.warning("TikTok Live Reader: the settings file cannot be read; using the defaults", exc_info=True)
		_unread = True
		return Settings()
	try:
		_write_config(config)
	except Exception:
		log.warning("TikTok Live Reader: the settings file cannot be written", exc_info=True)
	loaded.text_files_destination = resolve_destination(loaded.text_files_destination)
	loaded.recordings_folder = resolve_destination(loaded.recordings_folder, DEFAULT_RECORDINGS_DIR)
	return loaded


# The file was there and could not be read, and is not written over yet.
_unread = False
# The settings of a save that failed, until one succeeds.
_unsaved = None


def save(settings):
	"""Write the settings; the folders are made absolute first."""
	global _unsaved
	_unsaved = settings
	settings.text_files_destination = resolve_destination(settings.text_files_destination)
	settings.recordings_folder = resolve_destination(settings.recordings_folder, DEFAULT_RECORDINGS_DIR)
	_write_config(to_config(settings))
	_unsaved = None


def to_config(settings):
	"""The settings as tiktokLiveReader.ini holds them."""
	config = new_config()
	config["main"] = {
		"username": settings.username,
		"text_files_destination": settings.text_files_destination,
	}
	config["events"] = {key: _as_ini(value) for key, value in settings.events.items()}
	config["auto_speak"] = {key: _as_ini(value) for key, value in settings.auto_speak.items()}
	config["auto_speak"]["enabled"] = _as_ini(settings.auto_speak_enabled)
	config["sound_events"] = {key: _as_ini(value) for key, value in settings.sounds.items()}
	config["behavior"] = {
		"clear_on_start": _as_ini(settings.clear_on_start),
		"clean_usernames": _as_ini(settings.clean_usernames),
		"retry_count": str(settings.retry_count),
		"backup_sessions": _as_ini(settings.backup_sessions),
	}
	config["sounds"] = {
		"play_sounds": _as_ini(settings.play_sounds),
		"volume": str(settings.volume),
	}
	config["recording"] = {
		"auto_start": _as_ini(settings.record_on_connect),
		"quality": _quality(settings.record_quality),
		"folder": settings.recordings_folder,
	}
	return config
