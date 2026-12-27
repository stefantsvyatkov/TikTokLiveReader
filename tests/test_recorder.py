"""Recording a live (recorder.py): the stream address, the file and FFmpeg's process."""

import asyncio
import datetime
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from . import support

recorder = support.load("recorder")
adapter = support.load("tiktok_adapter")
FAKE_FFMPEG = [sys.executable, str(Path(__file__).with_name("fake_ffmpeg.py"))]


def wait_until(condition, timeout=10):
	end = time.monotonic() + timeout
	while time.monotonic() < end:
		if condition():
			return True
		time.sleep(0.02)
	return False


def room_info(qualities=None, flv_pull_url=None):
	"""Room info with the stream data TikTok gives: quality name -> FLV address."""
	data = {name: {"main": {"flv": url}} for name, url in (qualities or {}).items()}
	stream = {"live_core_sdk_data": {"pull_data": {"stream_data": json.dumps({"data": data})}}}
	if flv_pull_url:
		stream["flv_pull_url"] = flv_pull_url
	return {"stream_url": stream}


class StreamAddress(unittest.TestCase):
	def test_video_is_the_hd_stream_and_audio_the_audio_only_one(self):
		info = room_info({"hd": "https://cdn/hd.flv", "ao": "https://cdn/ao.flv"})
		self.assertEqual(recorder.stream_url(info, "video"), "https://cdn/hd.flv")
		self.assertEqual(recorder.stream_url(info, "audio"), "https://cdn/ao.flv")

	def test_video_falls_back_to_another_video_quality(self):
		info = room_info({"sd": "https://cdn/sd.flv", "ao": "https://cdn/ao.flv"})
		self.assertEqual(recorder.stream_url(info, "video"), "https://cdn/sd.flv")

	def test_without_stream_data_video_takes_the_plain_flv_address(self):
		info = {"stream_url": {"flv_pull_url": {"HD1": "https://cdn/plain.flv"}}}
		self.assertEqual(recorder.stream_url(info, "video"), "https://cdn/plain.flv")

	def test_no_address_without_a_stream(self):
		self.assertIsNone(recorder.stream_url({}, "video"))
		self.assertIsNone(recorder.stream_url(room_info({"hd": "https://cdn/hd.flv"}), "audio"))


class FileName(unittest.TestCase):
	def test_named_as_archives_with_the_quality_s_file_type(self):
		now = datetime.datetime(2026, 10, 15, 20, 30, 5)
		folder = Path("C:/Videos/TikTok live")
		self.assertEqual(
			recorder.file_path(folder, "host", "video", now).name, "2026-10-15 20-30-05 host.mp4"
		)
		self.assertEqual(
			recorder.file_path(folder, "ho:st?", "audio", now).name, "2026-10-15 20-30-05 host.mp3"
		)

	def test_a_name_taken_moves_to_the_next_second(self):
		# A recording started again within the same second would be written over.
		now = datetime.datetime(2026, 10, 15, 20, 30, 59)
		folder = Path(tempfile.mkdtemp(dir=support.ROOT))
		(folder / "2026-10-15 20-30-59 host.mp4").write_text("first", encoding="utf-8")
		self.assertEqual(
			recorder.file_path(folder, "host", "video", now).name, "2026-10-15 20-31-00 host.mp4"
		)


class Process(unittest.TestCase):
	def setUp(self):
		self.folder = Path(tempfile.mkdtemp(dir=support.ROOT))
		self.path = self.folder / "live.mp4"

	def test_ffmpeg_copies_the_stream_until_stopped(self):
		rec = recorder.Recorder(FAKE_FFMPEG)
		self.assertTrue(rec.start("https://cdn/hd.flv", self.path, settle=0.5))
		self.assertTrue(rec.recording)
		rec.stop()
		self.assertFalse(rec.recording)
		lines = self.path.read_text(encoding="utf-8").splitlines()
		self.assertEqual((lines[0], lines[-1]), ("recording", "done"))
		self.assertIn("-c copy -movflags +hybrid_fragmented -flush_packets 1", lines[1])

	def test_an_ffmpeg_that_ends_at_once_is_a_failure_with_its_error_logged(self):
		del support.logged[:]
		rec = recorder.Recorder(FAKE_FFMPEG)
		self.assertFalse(rec.start("https://cdn/fail.flv", self.path, settle=5))
		self.assertFalse(rec.recording)
		self.assertTrue(any("404 Not Found" in text for level, text in support.logged))

	def test_an_ffmpeg_that_writes_nothing_is_stopped_as_a_failure(self):
		# F47: an address that does not answer kept FFmpeg waiting for 5 s, past the
		# 2 s it was watched, and counted as recording.
		del support.logged[:]
		rec = recorder.Recorder(FAKE_FFMPEG)
		self.assertFalse(rec.start("https://cdn/silent.flv", self.path, settle=0.5))
		self.assertFalse(rec.recording)
		self.assertFalse(self.path.exists())
		self.assertTrue(any("wrote nothing in 0.5 s" in text for level, text in support.logged))

	def test_an_ffmpeg_that_does_not_finish_is_stopped(self):
		os.environ["FAKE_FFMPEG_DEAF"] = "1"
		try:
			rec = recorder.Recorder(FAKE_FFMPEG)
			self.assertTrue(rec.start("https://cdn/hd.flv", self.path, settle=0.5))
			rec.stop(timeout=0.5)
			self.assertFalse(rec.recording)
		finally:
			del os.environ["FAKE_FFMPEG_DEAF"]

	def test_one_stopped_while_it_starts_ends_at_once_without_a_warning(self):
		del support.logged[:]
		rec = recorder.Recorder(FAKE_FFMPEG)
		started = []
		thread = threading.Thread(
			target=lambda: started.append(rec.start("https://cdn/silent.flv", self.path, settle=20))
		)
		thread.start()
		self.assertTrue(wait_until(lambda: rec.recording))
		rec.stop()
		thread.join(5)
		self.assertEqual(started, [False])
		self.assertFalse(rec.recording)
		self.assertEqual([text for level, text in support.logged if level == "warning"], [])

	def test_one_stopped_before_it_starts_does_not_start(self):
		rec = recorder.Recorder(FAKE_FFMPEG)
		rec.stop()
		self.assertFalse(rec.start("https://cdn/hd.flv", self.path, settle=0.5))
		self.assertFalse(self.path.exists())

	def test_a_missing_ffmpeg_is_a_failure(self):
		rec = recorder.Recorder(self.folder / "no-ffmpeg.exe")
		self.assertFalse(rec.start("https://cdn/hd.flv", self.path, settle=0.5))


class Joining(unittest.TestCase):
	def setUp(self):
		self.folder = Path(tempfile.mkdtemp(dir=support.ROOT))
		self.first = self.folder / "2026-11-22 00-56-09 it's me.mp4"
		self.files = [self.first, recorder.part_path(self.first, 2), recorder.part_path(self.first, 3)]
		for number, path in enumerate(self.files, 1):
			path.write_text(f"part {number}\n", encoding="utf-8")

	def test_the_parts_are_joined_into_the_first(self):
		self.assertTrue(recorder.join(FAKE_FFMPEG, self.files))
		self.assertEqual([path.name for path in self.folder.iterdir()], [self.first.name])
		self.assertEqual(self.first.read_text(encoding="utf-8"), "part 1\npart 2\npart 3\n")

	def test_empty_and_missing_parts_are_left_out(self):
		self.files[1].write_text("", encoding="utf-8")
		self.files.append(recorder.part_path(self.first, 4))
		self.assertTrue(recorder.join(FAKE_FFMPEG, self.files))
		self.assertEqual([path.name for path in self.folder.iterdir()], [self.first.name])
		self.assertEqual(self.first.read_text(encoding="utf-8"), "part 1\npart 3\n")

	def test_a_part_that_cannot_be_looked_at_keeps_them_all(self):
		stat = Path.stat

		def busy(path, **kwargs):
			if path == self.files[1]:
				raise PermissionError("busy")
			return stat(path, **kwargs)

		with mock.patch.object(Path, "stat", busy):
			self.assertFalse(recorder.join(FAKE_FFMPEG, self.files))
			self.assertFalse(recorder.join(FAKE_FFMPEG, self.files[:2]))
		self.assertEqual(sorted(self.folder.iterdir()), sorted(self.files))

	def test_parts_ffmpeg_cannot_join_stay(self):
		os.environ["FAKE_FFMPEG_JOIN_FAILS"] = "1"
		try:
			self.assertFalse(recorder.join(FAKE_FFMPEG, self.files))
		finally:
			del os.environ["FAKE_FFMPEG_JOIN_FAILS"]
		self.assertEqual(sorted(self.folder.iterdir()), sorted(self.files))
		self.assertEqual(self.first.read_text(encoding="utf-8"), "part 1\n")


class StartingAgain(unittest.TestCase):
	# F45: on 2026-11-22 TikTok cut the stream after 27 minutes; FFmpeg ended and the
	# rest of the live, 2 h 13 min, was not recorded.
	def setUp(self):
		self.folder = Path(tempfile.mkdtemp(dir=support.ROOT))
		ffmpeg = support.load("ffmpeg_setup")
		self.addCleanup(setattr, ffmpeg, "executable", ffmpeg.executable)
		ffmpeg.executable = lambda: FAKE_FFMPEG
		for name, value in (("SETTLE", 0.3), ("WATCH", 0.05), ("RESTART_PAUSE", 0.05)):
			self.addCleanup(setattr, recorder, name, getattr(recorder, name))
			setattr(recorder, name, value)

	def recording(self, *answers):
		"""A recording whose room info gives these stream addresses (or room infos) in
		turn, the last from then on."""
		answers = list(answers)
		self.asked = 0

		def info(username):
			self.asked += 1
			answer = answers.pop(0) if len(answers) > 1 else answers[0]
			return room_info({"hd": answer}) if isinstance(answer, str) else answer

		self.started, self.lost = [], []
		live = recorder.LiveRecording(room_info=info)
		live.start(
			"host",
			"video",
			self.folder,
			lambda started, age_restricted: self.started.append(started),
			lambda: self.lost.append(True),
		)
		self.assertTrue(wait_until(lambda: self.started), "not started")
		return live

	def test_ffmpeg_ending_by_itself_is_started_again_and_the_parts_joined(self):
		live = self.recording("https://cdn/cut.flv", "https://cdn/hd.flv")
		# The second part counts once FFmpeg has settled; one stopped before is dropped.
		self.assertTrue(wait_until(lambda: len(live._parts.files) == 2), "no second part")
		self.assertTrue(live.active)
		self.assertTrue(live.stop())
		self.assertTrue(wait_until(lambda: len(list(self.folder.iterdir())) == 1), "not joined")
		(recording,) = self.folder.iterdir()
		self.assertRegex(recording.name, r"^\d{4}-\d\d-\d\d \d\d-\d\d-\d\d host\.mp4$")
		lines = recording.read_text(encoding="utf-8").splitlines()
		self.assertEqual(
			[line for line in lines if line in ("recording", "cut", "done")],
			["recording", "cut", "recording", "done"],
		)
		self.assertIn("https://cdn/cut.flv", lines[1])
		self.assertIn("https://cdn/hd.flv", lines[4])
		self.assertEqual(self.lost, [])

	def test_a_stream_back_after_many_tries_is_recorded_again(self):
		# F47: on 2026-11-29 the stream answered 404 for the five minutes the room stayed live.
		del support.logged[:]
		failing = ["https://cdn/fail.flv"] * 8
		live = self.recording("https://cdn/cut.flv", *failing, "https://cdn/hd.flv")
		self.assertTrue(wait_until(lambda: len(live._parts.files) == 2), "no second part")
		self.assertEqual(self.asked, 10)
		self.assertEqual(self.lost, [])
		warned = [text for level, text in support.logged if level == "warning" and "404" in text]
		self.assertEqual(len(warned), 1, "only the first try's failure is a warning")
		self.assertTrue(live.stop())
		self.assertTrue(wait_until(lambda: len(list(self.folder.iterdir())) == 1), "not joined")

	def test_a_stream_that_does_not_come_back_is_tried_until_stopped(self):
		live = self.recording("https://cdn/cut.flv", "https://cdn/fail.flv")
		self.assertTrue(wait_until(lambda: self.asked > 5), "not tried again")
		self.assertTrue(live.active)
		self.assertTrue(live.stop())
		self.assertEqual(self.lost, [])
		(recording,) = self.folder.iterdir()
		self.assertEqual(recording.read_text(encoding="utf-8").splitlines()[-1], "cut")

	def test_stopped_while_tiktok_is_asked_ffmpeg_is_not_started(self):
		asked, answer, done = threading.Event(), threading.Event(), []

		def slow(username):
			asked.set()
			answer.wait(5)
			return room_info({"hd": "https://cdn/hd.flv"})

		live = recorder.LiveRecording(room_info=slow)
		live.start("host", "video", self.folder, lambda *result: done.append(result))
		self.assertTrue(asked.wait(5))
		self.assertTrue(live.stop())
		answer.set()
		self.assertTrue(wait_until(lambda: done))
		self.assertEqual(done, [(False, False)])
		self.assertEqual(list(self.folder.iterdir()), [])

	def test_stopped_while_ffmpeg_starts_it_ends(self):
		recorder.SETTLE = 20
		done = []
		live = recorder.LiveRecording(room_info=lambda username: room_info({"hd": "https://cdn/silent.flv"}))
		live.start("host", "video", self.folder, lambda *result: done.append(result))
		self.assertTrue(wait_until(lambda: live._recorder is not None and live._recorder.recording))
		process = live._recorder._process
		self.assertTrue(live.stop())
		self.assertTrue(wait_until(lambda: done, timeout=5))
		self.assertEqual(done, [(False, False)])
		self.assertIsNotNone(process.poll())

	def test_a_slow_ffmpeg_does_not_hold_the_one_who_stops_it(self):
		with mock.patch.dict(os.environ, FAKE_FFMPEG_DEAF="1"):
			live = self.recording("https://cdn/hd.flv")
		process = live._recorder._process
		self.addCleanup(process.kill)
		started = time.monotonic()
		self.assertTrue(live.stop())
		self.assertLess(time.monotonic() - started, 0.5)
		self.assertFalse(live.active)
		self.assertIsNone(process.poll())
		# As NVDA closes: until FFmpeg is stopped.
		live.stop(wait=True)
		self.assertIsNotNone(process.poll())

	def test_closing_waits_for_every_slow_ffmpeg(self):
		done = []
		with mock.patch.dict(os.environ, FAKE_FFMPEG_DEAF="1"):
			live = self.recording("https://cdn/hd.flv")
			processes = [live._recorder._process]
		self.assertTrue(live.stop())
		# The second, quick to end, must not hide the first.
		live.start("host", "video", self.folder, lambda *result: done.append(result))
		self.assertTrue(wait_until(lambda: done))
		processes.append(live._recorder._process)
		for process in processes:
			self.addCleanup(process.kill)
		self.assertTrue(live.stop())
		live.stop(wait=True)
		self.assertEqual([process.poll() is None for process in processes], [False, False])
		self.assertEqual(live._finishing, set())

	def stopped_while_making(self, target, name):
		"""Stop while ``target.name`` holds FFmpeg's start up; the processes made."""
		reached, go_on, made, done = threading.Event(), threading.Event(), [], []
		real, popen = getattr(target, name), recorder.subprocess.Popen

		def slow(*args, **kwargs):
			reached.set()
			go_on.wait(5)
			return real(*args, **kwargs)

		def noted(*args, **kwargs):
			made.append(popen(*args, **kwargs))
			return made[-1]

		live = recorder.LiveRecording(room_info=lambda username: room_info({"hd": "https://cdn/hd.flv"}))
		with mock.patch.object(recorder.subprocess, "Popen", noted):
			if target is recorder.subprocess:
				real = noted
			with mock.patch.object(target, name, slow):
				live.start("host", "video", self.folder, lambda *result: done.append(result))
				self.assertTrue(reached.wait(5))
				threading.Timer(1, go_on.set).start()
				started = time.monotonic()
				self.assertTrue(live.stop())
				self.assertLess(time.monotonic() - started, 0.5)
				live.stop(wait=True)
			self.assertTrue(wait_until(lambda: done))
		self.assertEqual(done, [(False, False)])
		return made

	def test_a_slow_folder_does_not_hold_the_one_who_stops_it(self):
		self.assertEqual(self.stopped_while_making(Path, "mkdir"), [])

	def test_an_ffmpeg_made_as_it_is_stopped_ends(self):
		(process,) = self.stopped_while_making(recorder.subprocess, "Popen")
		self.assertIsNotNone(process.poll())

	def test_a_room_tiktok_ended_ends_the_recording(self):
		ended = {**room_info({"hd": "https://cdn/fail.flv"}), "status": recorder.ROOM_ENDED}
		live = self.recording("https://cdn/cut.flv", "https://cdn/fail.flv", ended)
		self.assertTrue(wait_until(lambda: self.lost), "not given up")
		self.assertFalse(live.active)
		self.assertFalse(live.stop())
		(recording,) = self.folder.iterdir()
		self.assertEqual(recording.read_text(encoding="utf-8").splitlines()[-1], "cut")


class AgeRestricted(unittest.TestCase):
	# 2026-11-26: ziki_music's live could not be recorded, and the add-on only said so.
	class Web:
		def __init__(self, info=None, error=None, status_code=None):
			self.params = {}
			self.info, self.error, self.status_code = info, error, status_code
			self.asked = []

		async def fetch_room_id_from_api(self, unique_id):
			return "7"

		async def fetch_room_info(self):
			if self.error:
				raise self.error
			return self.info

		async def get(self, url, extra_params):
			self.asked.append((url, extra_params))
			status_code = self.status_code

			class Response:
				def json(self):
					return {"status_code": status_code, "data": {"prompts": ""}}

			return Response()

	class AgeRestrictedError(Exception):
		"""Named as the library's, which it raises for any room info of at most one key."""

	def room_info(self, web):
		client = type("Client", (), {"unique_id": "host", "web": web})()
		return asyncio.run(adapter._room_info(client, "https://webcast"))

	def test_tiktok_s_status_tells_an_age_restricted_live(self):
		web = self.Web(error=self.AgeRestrictedError(), status_code=adapter.AGE_RESTRICTED)
		with self.assertRaises(recorder.AgeRestricted):
			self.room_info(web)
		self.assertEqual(web.asked, [("https://webcast/room/info/", {"room_id": "7"})])

	def test_the_library_s_error_alone_is_not_taken_for_one(self):
		# It is also raised for offline users and when many requests come at once.
		web = self.Web(error=self.AgeRestrictedError(), status_code=0)
		with self.assertRaises(self.AgeRestrictedError):
			self.room_info(web)

	def test_a_room_info_given_is_not_asked_again(self):
		web = self.Web(info={"status": 2})
		self.assertEqual(self.room_info(web), {"status": 2})
		self.assertEqual(web.asked, [])

	def test_the_recording_tells_it(self):
		def refused(username):
			raise recorder.AgeRestricted(username)

		results = []
		folder = Path(tempfile.mkdtemp(dir=support.ROOT))
		live = recorder.LiveRecording(room_info=refused)
		live.start("host", "video", folder, lambda *result: results.append(result))
		self.assertTrue(wait_until(lambda: results), "not told")
		self.assertEqual(results, [(False, True)])
		self.assertFalse(live.active)
		self.assertEqual(list(folder.iterdir()), [])


if __name__ == "__main__":
	unittest.main()
