"""FFmpeg for recording lives: downloaded when first needed and kept in NVDA's
configuration folder, so add-on updates keep it; one that comes with a newer FFmpeg
offers it after a recording. A versioned release on GitHub, checked against its
SHA-256 before anything is unpacked (docs/dev/plan.md)."""

import hashlib
import re
import shutil
import ssl
import time
import urllib.request
import zipfile

from . import settings
from logHandler import log

VERSION = "9.1"
URL = (
	f"https://github.com/GyanD/codexffmpeg/releases/download/{VERSION}/ffmpeg-{VERSION}-essentials_build.zip"
)
SIZE = 119_467_219
SHA256 = "b9bbbb3acece000cbeec994f856649354e52c773807841e78908374b24d658fd"
# The archive's members kept, by their names in the FFmpeg folder.
MEMBERS = {
	"ffmpeg.exe": f"ffmpeg-{VERSION}-essentials_build/bin/ffmpeg.exe",
	"LICENSE.txt": f"ffmpeg-{VERSION}-essentials_build/LICENSE",
}
# In the FFmpeg folder: the version there (none beside the 9.0.2 of 2.0's test builds)
# and the newer one the user declined.
INSTALLED = "version.txt"
DECLINED = "declined.txt"
# In the folder an installation works in: the FFmpeg being replaced.
OLD = "old"
RENAME_TRIES = 10
RENAME_PAUSE = 0.3
CHUNK = 256 * 1024


class Canceled(Exception):
	pass


def folder():
	return settings.CONFIG_DIR / "tiktokLiveReader-ffmpeg"


def executable():
	"""FFmpeg's path when it is installed, else None."""
	path = folder() / "ffmpeg.exe"
	return path if path.is_file() else None


def _version(name):
	"""The version written in the FFmpeg folder's file ``name``, as numbers to compare."""
	try:
		text = (folder() / name).read_text(encoding="utf-8")
	except (OSError, ValueError):
		return ()
	return tuple(int(number) for number in re.findall(r"\d+", text))


def newer_available():
	"""Whether the FFmpeg installed is older than this add-on's, and that one was not
	declined."""
	ours = tuple(int(number) for number in VERSION.split("."))
	return executable() is not None and _version(INSTALLED) < ours and _version(DECLINED) != ours


def decline():
	"""Keep the FFmpeg installed; the next newer one is offered again."""
	try:
		(folder() / DECLINED).write_text(VERSION, encoding="utf-8")
	except OSError:
		log.debugWarning("TikTok Live Reader: the FFmpeg declined was not noted", exc_info=True)


def _work_folder():
	return folder().with_name(folder().name + ".download")


def clean():
	"""Remove what an installation left: the FFmpeg it replaced, when that was still
	recording. One that has nothing in its place is put back first."""
	old = _work_folder() / OLD
	if old.exists() and not folder().exists():
		try:
			_rename(old, folder())
		except OSError:
			log.debugWarning("TikTok Live Reader: the FFmpeg replaced was not put back", exc_info=True)
			return
	shutil.rmtree(_work_folder(), ignore_errors=True)


def _rename(path, target):
	"""Tried again for a while: an antivirus may hold a program just written."""
	for left in reversed(range(RENAME_TRIES)):
		try:
			path.rename(target)
			return
		except OSError:
			if not left:
				raise
			time.sleep(RENAME_PAUSE)


def size_mb():
	"""The download's size in megabytes, for the question asking to install it."""
	return round(SIZE / (1024 * 1024))


def _tls():
	"""Certificates checked against certifi's authorities (NVDA's copy): in a fresh
	Windows, NVDA's Python does not find GitHub's issuer in the Windows store."""
	try:
		import certifi

		return ssl.create_default_context(cafile=certifi.where())
	except Exception:
		return ssl.create_default_context()


def install(progress=None, canceled=lambda: False):
	"""Download, check and unpack FFmpeg; returns its path. ``progress(done, total)``
	gets the bytes downloaded; ``canceled()`` returning True stops the download
	(Canceled). Raises OSError or ValueError on failure, leaving nothing behind and
	an FFmpeg installed before as it was."""
	target = folder()
	work = _work_folder()
	clean()
	work.mkdir(parents=True, exist_ok=True)
	try:
		archive = work / "ffmpeg.zip"
		digest = hashlib.sha256()
		done = 0
		request = urllib.request.Request(URL, headers={"User-Agent": "TikTok Live Reader"})
		with (
			urllib.request.urlopen(request, timeout=30, context=_tls()) as response,
			open(archive, "wb") as out,
		):
			total = int(response.headers.get("Content-Length") or SIZE)
			while True:
				if canceled():
					raise Canceled()
				chunk = response.read(CHUNK)
				if not chunk:
					break
				out.write(chunk)
				digest.update(chunk)
				done += len(chunk)
				if progress:
					progress(done, total)
		if digest.hexdigest() != SHA256:
			raise ValueError("the download is not the expected FFmpeg (SHA-256 differs)")
		unpacked = work / "unpacked"
		unpacked.mkdir(exist_ok=True)
		with zipfile.ZipFile(archive) as zipped:
			for name, member in MEMBERS.items():
				with zipped.open(member) as source, open(unpacked / name, "wb") as copy:
					shutil.copyfileobj(source, copy)
		(unpacked / INSTALLED).write_text(VERSION, encoding="utf-8")
		# A running FFmpeg cannot be deleted, but its folder can be renamed: a
		# recording under way goes on with the old one.
		if canceled():
			raise Canceled()
		if target.exists():
			_rename(target, work / OLD)
		_rename(unpacked, target)
	finally:
		clean()
	return target / "ffmpeg.exe"
