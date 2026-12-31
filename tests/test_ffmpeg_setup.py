"""Installing FFmpeg (ffmpeg_setup.py), from a download served on this machine."""

import hashlib
import http.server
import io
import os
import shutil
import subprocess
import threading
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from . import support

setup = support.load("ffmpeg_setup")


def archive(exe=b"MZ fake ffmpeg"):
	data = io.BytesIO()
	with zipfile.ZipFile(data, "w") as zipped:
		for name, member in setup.MEMBERS.items():
			zipped.writestr(member, exe if name == "ffmpeg.exe" else b"license")
		zipped.writestr(f"ffmpeg-{setup.VERSION}-essentials_build/bin/ffplay.exe", b"not kept")
	return data.getvalue()


class _Server:
	def __init__(self, body):
		class Handler(http.server.BaseHTTPRequestHandler):
			def do_GET(handler):
				handler.send_response(200)
				handler.send_header("Content-Length", str(len(body)))
				handler.end_headers()
				handler.wfile.write(body)

			def log_message(handler, *args):
				pass

		self.server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
		threading.Thread(target=self.server.serve_forever, daemon=True).start()
		self.url = f"http://127.0.0.1:{self.server.server_port}/ffmpeg.zip"

	def close(self):
		self.server.shutdown()
		self.server.server_close()


class Install(unittest.TestCase):
	def setUp(self):
		self.saved = (setup.URL, setup.SIZE, setup.SHA256, setup.CHUNK)
		self.server = None
		shutil.rmtree(setup.folder(), ignore_errors=True)
		patch = mock.patch.object(setup, "RENAME_PAUSE", 0.01)
		patch.start()
		self.addCleanup(patch.stop)

	def tearDown(self):
		setup.URL, setup.SIZE, setup.SHA256, setup.CHUNK = self.saved
		shutil.rmtree(setup.folder(), ignore_errors=True)
		if self.server:
			self.server.close()

	def serve(self, body, digest=None):
		self.server = _Server(body)
		setup.URL, setup.SIZE = self.server.url, len(body)
		setup.SHA256 = digest or hashlib.sha256(body).hexdigest()
		setup.CHUNK = 64

	def test_downloaded_checked_and_unpacked_with_progress(self):
		body = archive()
		self.serve(body)
		seen = []
		path = setup.install(progress=lambda done, total: seen.append((done, total)))
		self.assertEqual(path, setup.executable())
		self.assertEqual(path.read_bytes(), b"MZ fake ffmpeg")
		self.assertEqual(
			sorted(p.name for p in setup.folder().iterdir()), ["LICENSE.txt", "ffmpeg.exe", "version.txt"]
		)
		self.assertEqual(seen[-1], (len(body), len(body)))
		self.assertGreater(len(seen), 1)
		self.assertFalse(setup.folder().with_name(setup.folder().name + ".download").exists())

	def test_a_download_that_is_not_the_expected_file_is_refused(self):
		self.serve(archive(), digest="0" * 64)
		with self.assertRaises(ValueError):
			setup.install()
		self.assertIsNone(setup.executable())

	def test_canceling_leaves_nothing(self):
		self.serve(archive())
		with self.assertRaises(setup.Canceled):
			setup.install(canceled=lambda: True)
		self.assertIsNone(setup.executable())
		self.assertFalse(setup.folder().with_name(setup.folder().name + ".download").exists())

	def installed(self, version=None, exe=b"MZ old ffmpeg"):
		setup.folder().mkdir(parents=True)
		(setup.folder() / "ffmpeg.exe").write_bytes(exe)
		if version is not None:
			(setup.folder() / setup.INSTALLED).write_text(version, encoding="utf-8")

	def with_version(self, version):
		self.addCleanup(setattr, setup, "VERSION", setup.VERSION)
		setup.VERSION = version

	def test_the_archive_is_of_the_version_named(self):
		self.assertIn(f"/{setup.VERSION}/ffmpeg-{setup.VERSION}-", setup.URL)

	def test_an_older_ffmpeg_or_one_without_a_version_has_a_newer(self):
		self.with_version("9.10")
		for version, newer in (
			(None, True),
			("9.0.2", True),
			("9.9.1", True),
			("9.10", False),
			("9.10.1", False),
			("10.0", False),
		):
			with self.subTest(version):
				shutil.rmtree(setup.folder(), ignore_errors=True)
				self.installed(version)
				self.assertEqual(setup.newer_available(), newer)

	def test_without_ffmpeg_there_is_nothing_newer(self):
		self.assertFalse(setup.newer_available())

	def test_one_declined_is_not_offered_again_and_the_next_is(self):
		self.installed("9.0.2")
		setup.decline()
		self.assertFalse(setup.newer_available())
		self.with_version("99.0")
		self.assertTrue(setup.newer_available())

	def test_the_newer_one_takes_the_place_of_the_old(self):
		self.installed("9.0.2")
		setup.decline()
		self.serve(archive())
		setup.install()
		self.assertEqual(setup.executable().read_bytes(), b"MZ fake ffmpeg")
		self.assertFalse(setup.newer_available())
		self.assertFalse((setup.folder() / setup.DECLINED).exists())
		self.assertFalse(setup._work_folder().exists())

	def test_a_failed_download_keeps_the_old_one(self):
		self.installed("9.0.2")
		self.serve(archive(), digest="0" * 64)
		with self.assertRaises(ValueError):
			setup.install()
		self.assertEqual(setup.executable().read_bytes(), b"MZ old ffmpeg")
		self.assertTrue(setup.newer_available())

	def test_one_that_cannot_be_put_in_place_keeps_the_old_one(self):
		self.installed("9.0.2")
		self.serve(archive())
		rename = Path.rename

		def refuse(path, target):
			if path.name == "unpacked":
				raise PermissionError("in use")
			return rename(path, target)

		with mock.patch.object(Path, "rename", refuse), self.assertRaises(OSError):
			setup.install()
		self.assertEqual(setup.executable().read_bytes(), b"MZ old ffmpeg")

	def test_one_that_cannot_be_put_back_either_is_kept_for_later(self):
		self.installed("9.0.2")
		self.serve(archive())
		rename = Path.rename

		def refuse(path, target):
			if path.name in ("unpacked", "old"):
				raise PermissionError("in use")
			return rename(path, target)

		with mock.patch.object(Path, "rename", refuse), self.assertRaises(OSError):
			setup.install()
		self.assertIsNone(setup.executable())
		setup.clean()
		self.assertEqual(setup.executable().read_bytes(), b"MZ old ffmpeg")
		self.assertFalse(setup._work_folder().exists())

	def test_a_new_one_held_for_a_moment_is_put_in_place(self):
		self.installed("9.0.2")
		self.serve(archive())
		rename = Path.rename
		refusals = [PermissionError("scanned")] * 3

		def refuse(path, target):
			if path.name == "unpacked" and refusals:
				raise refusals.pop()
			return rename(path, target)

		with mock.patch.object(Path, "rename", refuse):
			setup.install()
		self.assertEqual(setup.executable().read_bytes(), b"MZ fake ffmpeg")

	def test_canceling_while_it_is_unpacked_keeps_the_old_one(self):
		self.installed("9.0.2")
		self.serve(archive())
		unpacking = threading.Event()

		def unpack(path):
			unpacking.set()
			return zipfile.ZipFile(path)

		stand_in = mock.Mock(ZipFile=unpack)
		with mock.patch.object(setup, "zipfile", stand_in), self.assertRaises(setup.Canceled):
			setup.install(canceled=unpacking.is_set)
		self.assertTrue(unpacking.is_set())
		self.assertEqual(setup.executable().read_bytes(), b"MZ old ffmpeg")

	def test_a_running_ffmpeg_goes_on_while_the_newer_takes_its_place(self):
		cmd = Path(os.environ["SystemRoot"], "System32", "cmd.exe")
		self.installed("9.0.2", cmd.read_bytes())
		running = subprocess.Popen(
			[str(setup.executable()), "/q", "/k"],
			stdin=subprocess.PIPE,
			stdout=subprocess.DEVNULL,
			stderr=subprocess.DEVNULL,
			creationflags=0x08000000,
		)
		try:
			self.serve(archive())
			setup.install()
			self.assertIsNone(running.poll())
			self.assertEqual(setup.executable().read_bytes(), b"MZ fake ffmpeg")
			self.assertFalse(setup.newer_available())
		finally:
			running.communicate(b"exit\r\n", timeout=10)
		# The next start of NVDA removes the old one.
		self.assertTrue(setup._work_folder().exists())
		setup.clean()
		self.assertFalse(setup._work_folder().exists())

	def test_the_size_asked_about_is_in_megabytes(self):
		self.server = _Server(b"")
		self.assertEqual(setup.size_mb(), round(self.saved[1] / 1048576))


if __name__ == "__main__":
	unittest.main()
