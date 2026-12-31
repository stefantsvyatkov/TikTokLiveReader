import os
import threading

from . import (
	announcer,
	dialogs,
	ffmpeg_setup,
	pipeline,
	popup,
	positions,
	recorder,
	session,
	settings,
	store,
	viewers,
)
from .i18n import _
import api
import controlTypes
from globalPluginHandler import GlobalPlugin as NVDA_GlobalPlugin
import inputCore
import keyboardHandler
import scriptHandler
from scriptHandler import script
import gui
from gui import message
import ui
import wx
from logHandler import log


FILES = [
	("Comments", "comments.txt"),
	("Events", "events.txt"),
	("Followers", "followers.txt"),
	("Gifts", "gifts.txt"),
	("Likes", "likes.txt"),
	("Requests", "requests.txt"),
	("Shares", "shares.txt"),
	("Stats", "stats.txt"),
	("Top gifters", "top gifters.txt"),
	("Top likes", "top likes.txt"),
	("Visitors", "visitors.txt"),
]

NAV_GESTURES = {
	"kb:control+shift+downArrow": "nextItem",
	"kb:control+shift+upArrow": "prevItem",
	"kb:control+shift+home": "firstItem",
	"kb:control+shift+end": "lastItem",
	"kb:control+shift+leftArrow": "prevFile",
	"kb:control+shift+rightArrow": "nextFile",
	"kb:NVDA+control+shift+s": "toggleAutoSpeak",
	"kb:NVDA+control+shift+r": "clearTextFiles",
	"kb:NVDA+control+shift+v": "reportViewers",
	"kb:NVDA+shift+control+p": "togglePlaySounds",
	"kb:applications": "viewerMenu",
	"kb:shift+f10": "viewerMenu",
}
# After these the keys of the viewer menu open it; after any other key, the
# program's own context menu (the user's choice, 2026-11-30).
NAVIGATION_SCRIPTS = {"nextItem", "prevItem", "firstItem", "lastItem", "prevFile", "nextFile"}

# From the end of a recording to the question about a newer FFmpeg, which would cut what is
# said then, and between looks whether a recording is on or anything else is open.
OFFER_PAUSE = 5000
# From "No" to noting it. NVDA answers a question left open with its "No" as it closes:
# that is no answer.
DECLINE_PAUSE = 2000

TRACKED_KEYS = {"comments", "events", "followers", "gifts", "likes", "visitors", "shares", "requests"}


def _filename_key_map():
	m = {}
	for i, (_label, fname) in enumerate(FILES):
		base = fname.split(".")[0].lower().replace(" ", "")
		m[i] = base
	return m


INDEX_TO_KEY = _filename_key_map()


class GlobalPlugin(NVDA_GlobalPlugin):
	# One category in Input gestures for every script (1.8 mixed three ways, F24).
	scriptCategory = _("TikTok Live Reader")

	__gestures = {
		"kb:NVDA+control+shift+t": "toggleActive",
		"kb:NVDA+control+shift+l": "openSettingsDialog",
		"kb:NVDA+shift+control+e": "toggleRecording",
	}

	def __init__(self):
		super().__init__()
		self.active = False

		self.index = -1
		self._settingsDialog = None
		self._connectionToken = None
		self.speech_manager = announcer.SpeechReader()
		self.currentFileIndex = 0
		self.filePositions = {i: -1 for i in range(len(FILES))}
		settings.migrate_user_files()
		self.settings = settings.load_and_complete()
		viewers.load()
		self._sessionConnected = False
		# The user of a session that could not be archived, by the folder of its files.
		self._unarchived = {}
		# The live whose top lists navigation has positions in.
		self._topListsRoom = None
		self.recording = recorder.LiveRecording()
		# Connected to the live now (not while retrying), and whether the session
		# should be recording, which a reconnection then starts again.
		self._connected = False
		self._recordingWanted = False
		self._recordingAttempt = None
		# The lives whose recording the user stopped: it does not start again by itself.
		self._recordingStoppedIn = set()
		self._closed = threading.Event()
		# The question about a newer FFmpeg: its timer, and whether it is open or
		# answered with yes and being installed.
		self._offerTimer = None
		self._offeringFFmpeg = False
		ffmpeg_setup.clean()
		self._viewerMenuOpening = False
		# The last key was one of the navigation's, or went to the viewer menu and
		# its dialogs (``_viewerMenuBusy``).
		self._onLine = False
		self._viewerMenuBusy = False
		# The file and place of the line said last, and its viewer.
		self._said = None
		inputCore.decide_executeGesture.register(self._note_gesture)

		store.set_folder(self.settings.text_files_destination)
		session.apply_settings(self.settings)

		if not self.settings.clear_on_start:
			self._load_positions_json()
			self.index = self.filePositions.get(self.currentFileIndex, -1)

	def _apply_settings(self, new):
		self.settings = new
		session.apply_settings(new)
		try:
			settings.save(new)
		except Exception:
			log.error("TikTok Live Reader: the settings were not saved", exc_info=True)

	def _load_positions_json(self):
		lines = positions.read()
		for i in range(len(FILES)):
			k = INDEX_TO_KEY[i]
			if k in TRACKED_KEYS:
				self.filePositions[i] = lines.get(k, -1)

	def _save_positions_json(self):
		positions.write(
			{
				INDEX_TO_KEY[i]: self.filePositions.get(i, -1)
				for i in range(len(FILES))
				if INDEX_TO_KEY[i] in TRACKED_KEYS
			}
		)

	def _follow_auto_speak(self):
		"""Read new events aloud exactly while auto speak is on."""
		if self.settings.auto_speak_enabled:
			self.speech_manager.start()
		else:
			self.speech_manager.stop()

	def _bind_nav(self):
		for g, s in NAV_GESTURES.items():
			self.bindGesture(g, s)

	def _unbind_nav(self):
		self.clearGestureBindings()
		for g, s in self.__gestures.items():
			self.bindGesture(g, s)

	def _get_current_file(self):
		name, filename = FILES[self.currentFileIndex]
		return _(name), store.path(filename)

	def _load_items(self):
		return store.read_entries(FILES[self.currentFileIndex][1])

	def _report_no_items(self):
		try:
			available = store.folder.is_dir()
		except Exception:
			available = False
		if available:
			ui.message(_("No entries"))
		else:
			# Translators: Announced when the folder holding the text files cannot be reached,
			# for example when it is on a removable drive that has been unplugged.
			ui.message(_("The text files folder is not available"))

	def _speak_current(self, items):
		if 0 <= self.index < len(items):
			self._said = self.currentFileIndex, self.index, viewers.for_line(items[self.index])
			if FILES[self.currentFileIndex][1] == "stats.txt":
				ui.message(items[self.index])
			else:
				num = self.index + 1
				total = len(items)
				ui.message(
					# Translators: Announced when navigating list items. {item} is content, {num} is current position, {total} is total count.
					_("{item} ({num} of {total})").format(item=items[self.index], num=num, total=total)
				)
		else:
			ui.message(_("No entries"))

	def _connection_callbacks(self):
		def on_conn():
			self._ensure_temp_files_exist()
			self._sessionConnected = True
			self._follow_top_lists()
			# Translators: Announced when successfully connected to a TikTok live. {username} is the streamer's name.
			ui.message(_("Connected to user: {username}").format(username=self.settings.username))
			self._connected = True
			automatic = (
				self.settings.record_on_connect and pipeline.counted_room not in self._recordingStoppedIn
			)
			if self._recordingWanted or automatic:
				self._recordingWanted = True
				self._start_recording()

		def on_retry():
			# FFmpeg reads the stream, not the connection: the recording goes on (F40).
			self._connected = False
			ui.message(_("Attempting to connect..."))

		def stop_session(say_recording=True):
			self._connectionToken = None
			self.active = False
			self._connected = False
			recording_stopped = self._stop_recording(say=say_recording)
			self._unbind_nav()
			session.disconnect()
			self.speech_manager.stop()
			return recording_stopped

		def on_fail():
			ui.message(_("Connection unsuccessful."))
			stop_session()
			# Lost for good after it was there: its live is archived as any other.
			self._archive_session(self.settings.username)
			self._cleanup_temp_files()

		def on_live_end(puzzle=False):
			if puzzle:
				# The alarm first, then what happened (the user's poll, 2026-12-14).
				recording_stopped = stop_session(say_recording=False)

				def say():
					# Translators: Announced after an alarm when TikTok ended the live because the streamer's phone did not pass its inactivity check (a puzzle).
					ui.message(_("TikTok ended the live after a failed inactivity check."))
					if recording_stopped:
						ui.message(_("Recording stopped"))

				announcer.alarm.start(then=say)
			else:
				# Translators: Announced when the streamer has ended the live.
				ui.message(_("The live has ended"))
				stop_session()
			self._archive_session(self.settings.username)
			self._cleanup_temp_files()

		token = self._connectionToken = object()

		def on_main_thread(callback):
			# The connection thread reports; NVDA's speech and gestures belong to
			# the main thread (F3). A report of a session switched off since is dropped.
			def run(*args):
				if self._connectionToken is token:
					callback(*args)

			return lambda *args: wx.CallAfter(run, *args)

		return tuple(on_main_thread(callback) for callback in (on_conn, on_retry, on_fail, on_live_end))

	def _archive_session(self, username):
		connected, self._sessionConnected = self._sessionConnected, False
		if connected and self.settings.backup_sessions:
			self._unarchived[store.folder] = username
			self._archive_waiting()

	def _archive_waiting(self):
		"""Archive the session the folder's files hold, if it waits for that; False
		when it still does (its folder is out of reach)."""
		username = self._unarchived.get(store.folder)
		if username and not store.archive_session(username):
			return False
		self._unarchived.pop(store.folder, None)
		return True

	def _use_text_folder(self):
		"""Before connecting; False when the files there must not be cleared."""
		store.set_folder(self.settings.text_files_destination)
		return self._archive_waiting()

	def _follow_top_lists(self):
		"""The top lists of another live are new ones, and so is where navigation
		stopped in them."""
		if self._topListsRoom == pipeline.counted_room:
			return
		self._topListsRoom = pipeline.counted_room
		for i, (_label, filename) in enumerate(FILES):
			if filename in (store.TOP_GIFTERS, store.TOP_LIKES):
				self.filePositions[i] = -1
				if i == self.currentFileIndex:
					self.index = -1

	@script(description=_("Toggle TikTok Live Reader on or off"))
	def script_toggleActive(self, gesture):
		if self._settingsDialog:
			return

		test_username = self.settings.username.strip().lstrip("@")
		if not self.active and len(test_username) < 2:
			ui.message(_("Please enter a valid username"))
			return

		self.active = not self.active
		self._onLine = False
		if self.active:
			announcer.alarm.stop()
			self._bind_nav()
			if self.settings.clear_on_start:
				# The files are cleared on connecting, so is where navigation stopped (F41).
				self.filePositions = {i: -1 for i in range(len(FILES))}
			else:
				self._load_positions_json()
			self.index = self.filePositions.get(self.currentFileIndex, -1)
			self._follow_auto_speak()
			ui.message(_("TikTok Live Reader On"))

			on_conn, on_retry, on_fail, on_live_end = self._connection_callbacks()
			may_clear = self._use_text_folder()
			session.connect(
				username=self.settings.username,
				on_connect=on_conn,
				on_retry=on_retry,
				on_fail=on_fail,
				on_live_end=on_live_end,
				retry_count=self.settings.retry_count,
				current=self.settings,
				may_clear=may_clear,
			)
		else:
			self._connectionToken = None
			self._unbind_nav()
			ui.message(_("TikTok Live Reader Off"))
			self._connected = False
			self._stop_recording()
			session.disconnect()
			self.speech_manager.stop()
			self._archive_session(self.settings.username)
			self._cleanup_temp_files()

	def _cleanup_temp_files(self, hard_reset=False):
		try:
			announcer.forget_pending_speech()

			if hard_reset:
				positions.remove()
				if hasattr(self, "filePositions"):
					self.filePositions = {i: -1 for i in range(len(FILES))}
					self.index = -1
			else:
				self._save_positions_json()
		except Exception:
			log.debugWarning("TikTok Live Reader: cleaning up after a session", exc_info=True)

	def _ensure_temp_files_exist(self):
		try:
			positions.create_if_missing()
		except Exception:
			log.debugWarning("TikTok Live Reader: creating the positions file", exc_info=True)

	@script(description=_("Toggle automatic speaking of new events"))
	def script_toggleAutoSpeak(self, gesture):
		if not self.active:
			gesture.send()
			return
		self.settings.auto_speak_enabled = not self.settings.auto_speak_enabled
		self._apply_settings(self.settings)

		if self.settings.auto_speak_enabled:
			ui.message(_("Auto speak On"))
			self.speech_manager.start()
		else:
			ui.message(_("Auto speak Off"))
			self.speech_manager.stop()

	@script(description=_("Toggle sound playback for selected events"))
	def script_togglePlaySounds(self, gesture):
		if not self.active:
			gesture.send()
			return

		self.settings.play_sounds = not self.settings.play_sounds
		self._apply_settings(self.settings)

		if self.settings.play_sounds:
			ui.message(_("Sounds On"))
		else:
			ui.message(_("Sounds Off"))

	@script(description=_("Open TikTok Live Reader settings"))
	def script_openSettingsDialog(self, gesture):
		if self._settingsDialog:
			self._settingsDialog.Raise()
			return
		wx.CallAfter(self._showSettingsDialog)

	def _showSettingsDialog(self):
		if self._settingsDialog or self._closed.is_set():
			return
		was_active = self.active
		old_username = self.settings.username
		if was_active:
			self.speech_manager.stop()
			announcer.sound_manager.clear()
			announcer.set_settings_open(True)

		announcer.sound_manager.start()
		dlg = None
		try:
			# NVDA's way to show a dialog: its main frame takes the foreground first, so
			# the dialog does not open behind the focused window (F35).
			gui.mainFrame.prePopup()
			try:
				dlg = dialogs.SettingsDialog(
					gui.mainFrame, self.settings, viewers.always_ignored(), viewers.names()
				)
				self._settingsDialog = dlg
				res = dlg.ShowModal()
			finally:
				gui.mainFrame.postPopup()
			dlg.stop_learning()
			announcer.set_settings_open(False)
			# The live may have ended meanwhile: its session is not started again.
			self._settings_closed(dlg, res, was_active and self.active, old_username)
		finally:
			# Whatever failed, the add-on's keys work again.
			announcer.set_settings_open(False)
			if dlg is not None:
				dlg.Destroy()
			self._settingsDialog = None

	def _settings_closed(self, dlg, res, was_active, old_username):
		if res == wx.ID_OK:
			auto_recording_before = self.settings.record_on_connect
			self._apply_settings(dlg.chosen_settings())
			viewers.set_always_ignored(dlg.kept_ignored())
			viewers.set_names(dlg.chosen_names())
			if self._closed.is_set():
				return
			new_username = self.settings.username
			if self.settings.record_on_connect and not auto_recording_before:
				self._with_ffmpeg(lambda: None, otherwise=self._turn_off_auto_recording)

			if was_active:
				if new_username != old_username:
					self.active = False
					self._unbind_nav()
					self._connected = False
					self._stop_recording()
					session.disconnect()
					self._archive_session(old_username)
					self._cleanup_temp_files(hard_reset=True)

					self.active = True
					announcer.sound_manager.clear()
					self._bind_nav()
					if not self.settings.clear_on_start:
						self._load_positions_json()
					self.index = self.filePositions.get(self.currentFileIndex, -1)
					if self.settings.auto_speak_enabled:
						self.speech_manager.start()

					on_conn, on_retry, on_fail, on_live_end = self._connection_callbacks()
					may_clear = self._use_text_folder()
					session.connect(
						username=self.settings.username,
						on_connect=on_conn,
						on_retry=on_retry,
						on_fail=on_fail,
						on_live_end=on_live_end,
						retry_count=self.settings.retry_count,
						current=self.settings,
						may_clear=may_clear,
					)
				else:
					if self.settings.auto_speak_enabled:
						self.speech_manager.start()
		else:
			# The slider changes it at once, to be heard while choosing.
			announcer.sound_manager.set_volume(self.settings.volume)
			if was_active and self.settings.auto_speak_enabled:
				self.speech_manager.start()

	@script(description=_("Start or stop recording the live"))
	def script_toggleRecording(self, gesture):
		# Also while connecting again: the recording goes on meanwhile.
		if self.active and (self._recordingWanted or self.recording.active):
			self._recordingStoppedIn.add(pipeline.counted_room)
			self._stop_recording()
			return
		if not (self.active and self._connected):
			# Translators: Announced when recording is asked for while the add-on is not connected to a live.
			ui.message(_("Not connected to a live"))
			return
		self._with_ffmpeg(self._begin_recording)

	def _begin_recording(self):
		if self.active and self._connected and not self.recording.active:
			self._recordingStoppedIn.discard(pipeline.counted_room)
			self._recordingWanted = True
			self._start_recording()

	def _start_recording(self):
		if self.recording.active:
			return
		# What an attempt stopped since still reports is not of the next one.
		attempt = self._recordingAttempt = object()

		def done(started, age_restricted):
			def report():
				if self._recordingAttempt is not attempt:
					return
				if started:
					# Translators: Announced when the recording of the live starts.
					ui.message(_("Recording started"))
					return
				self._recordingWanted = False
				if age_restricted:
					# Translators: Announced when the recording cannot start because the live is age restricted.
					ui.message(_("Could not start recording: the live is age restricted"))
				else:
					# Translators: Announced when the recording of the live cannot start.
					ui.message(_("Could not start recording"))

			wx.CallAfter(report)

		def lost():
			def report():
				if self._recordingAttempt is not attempt:
					return
				self._recordingWanted = False
				# Translators: Announced when the recording of the live stops.
				ui.message(_("Recording stopped"))
				self._offer_newer_ffmpeg()

			wx.CallAfter(report)

		self.recording.start(
			self.settings.username, self.settings.record_quality, self.settings.recordings_folder, done, lost
		)

	def _stop_recording(self, say=True):
		self._recordingWanted = False
		self._recordingAttempt = None
		stopped = self.recording.stop()
		if stopped and say:
			# Translators: Announced when the recording of the live stops.
			ui.message(_("Recording stopped"))
		if stopped:
			self._offer_newer_ffmpeg()
		return stopped

	def _turn_off_auto_recording(self):
		self.settings.record_on_connect = False
		self._apply_settings(self.settings)

	def _with_ffmpeg(self, then, otherwise=None):
		"""Run ``then`` with FFmpeg installed, asking to download it first;
		``otherwise`` when that is declined or fails."""
		if ffmpeg_setup.executable():
			then()
			return
		self._ask_about_ffmpeg(
			# Translators: Asked before downloading FFmpeg, which recording needs. {size} is the download's size in megabytes.
			_("Recording needs FFmpeg, a free program of about {size} MB. Install it now?"),
			yes=lambda: self._install_ffmpeg(then, otherwise),
			no=lambda: otherwise and otherwise(),
		)

	def _offer_newer_ffmpeg(self):
		"""After a recording, so that none of the live is lost to the download: ask to
		replace an FFmpeg older than the add-on's, once for each version."""
		if self._closed.is_set() or self._offeringFFmpeg or not ffmpeg_setup.newer_available():
			return
		self._drop_offer()
		self._offerTimer = wx.CallLater(OFFER_PAUSE, self._ask_about_newer_ffmpeg)

	def _drop_offer(self):
		timer, self._offerTimer = self._offerTimer, None
		if timer is not None:
			timer.Stop()

	def _ask_about_newer_ffmpeg(self):
		self._offerTimer = None
		if self._closed.is_set():
			return
		if self.recording.active or self._settingsDialog or self._viewerMenuBusy or announcer.alarm.sounding:
			self._offerTimer = wx.CallLater(OFFER_PAUSE, self._ask_about_newer_ffmpeg)
			return
		self._offeringFFmpeg = True

		def over():
			self._offeringFFmpeg = False

		def declined():
			if not self._closed.is_set():
				ffmpeg_setup.decline()
			over()

		self._ask_about_ffmpeg(
			# Translators: Asked after a recording when the add-on comes with a newer FFmpeg than the one installed. {size} is the download's size in megabytes.
			_("A newer version of FFmpeg is available for recording, about {size} MB. Install it now?"),
			yes=lambda: self._install_ffmpeg(over, over),
			no=lambda: wx.CallLater(DECLINE_PAUSE, declined),
		)

	def _ask_about_ffmpeg(self, question, yes, no):
		yes_button = message.DefaultButton.YES.value._replace(
			callback=lambda payload=None: yes(),
			defaultFocus=True,
		)
		no_button = message.DefaultButton.NO.value._replace(
			callback=lambda payload=None: no(),
			fallbackAction=True,
		)
		dialog = message.MessageDialog(
			gui.mainFrame,
			question.format(size=ffmpeg_setup.size_mb()),
			_("TikTok Live Reader"),
			message.DialogType.STANDARD,
			buttons=(yes_button, no_button),
		)
		# From a timer, not a key, it would open behind the window in front, unheard (F48, F101).
		gui.mainFrame.prePopup()
		popup.bring_to_front(gui.mainFrame.GetHandle())
		dialog.Show()
		gui.mainFrame.postPopup()

	def _install_ffmpeg(self, then, otherwise=None):
		"""Download FFmpeg in a worker thread behind a progress dialog with Cancel."""
		total_mb = ffmpeg_setup.size_mb()

		def text(done_mb):
			# Translators: Progress while FFmpeg downloads. {done} and {total} are megabytes.
			return _("Downloaded {done} of {total} MB").format(done=done_mb, total=total_mb)

		canceled = threading.Event()
		# wx's own progress dialog: the native one crashed NVDA when NVDA exited, on
		# all three versions (docs/dev/findings.md, F39). prePopup until it is gone.
		gui.mainFrame.prePopup()
		progress = wx.GenericProgressDialog(
			# Translators: Title of the window shown while FFmpeg downloads.
			_("Downloading FFmpeg"),
			text(0),
			maximum=100,
			parent=gui.mainFrame,
			style=wx.PD_CAN_ABORT | wx.PD_AUTO_HIDE,
		)
		# wx centers it on its parent, NVDA's hidden main frame (F42).
		progress.CentreOnScreen()
		shown = [-1]

		def update(percent, done_mb):
			if not canceled.is_set():
				going, _skip = progress.Update(min(percent, 99), text(done_mb))
				if not going:
					canceled.set()

		def on_progress(done, total):
			percent = done * 100 // max(total, 1)
			if percent != shown[0]:
				shown[0] = percent
				wx.CallAfter(update, percent, round(done / (1024 * 1024)))

		def is_canceled():
			# The dialog itself too: nothing updates it while the archive is unpacked.
			return canceled.is_set() or self._closed.is_set() or progress.WasCancelled()

		def finished(error):
			progress.Hide()
			progress.Destroy()
			gui.mainFrame.postPopup()
			if self._closed.is_set():
				return
			if error is None:
				# Translators: Announced when FFmpeg has been installed.
				ui.message(_("FFmpeg is installed"))
				then()
				return
			if not isinstance(error, ffmpeg_setup.Canceled):
				# Translators: Announced when FFmpeg could not be installed. {error} says why.
				ui.message(_("Could not install FFmpeg: {error}").format(error=error))
			if otherwise:
				otherwise()

		def work():
			error = None
			try:
				ffmpeg_setup.install(on_progress, is_canceled)
			except Exception as failure:
				if not isinstance(failure, ffmpeg_setup.Canceled):
					log.warning("TikTok Live Reader: installing FFmpeg", exc_info=True)
				error = failure
			wx.CallAfter(finished, error)

		threading.Thread(target=work, daemon=True).start()

	def _persist_index(self):
		if not self.settings.clear_on_start:
			self.filePositions[self.currentFileIndex] = self.index
			self._save_positions_json()

	@script(description=_("Next item"))
	def script_nextItem(self, gesture):
		if not self.active:
			return
		items = self._load_items()
		if not items:
			self._report_no_items()
			return
		# At most the last: the file may be shorter than when navigation stopped in it.
		self.index = min(self.index + 1, len(items) - 1)
		self._persist_index()
		self._speak_current(items)

	@script(description=_("Previous item"))
	def script_prevItem(self, gesture):
		if not self.active:
			return
		items = self._load_items()
		if not items:
			self._report_no_items()
			return
		self.index = min(max(self.index - 1, 0), len(items) - 1)
		self._persist_index()
		self._speak_current(items)

	@script(description=_("First item"))
	def script_firstItem(self, gesture):
		if not self.active:
			return
		items = self._load_items()
		if not items:
			self._report_no_items()
			return
		self.index = 0
		self._persist_index()
		self._speak_current(items)

	@script(description=_("Last item"))
	def script_lastItem(self, gesture):
		if not self.active:
			return
		items = self._load_items()
		if not items:
			self._report_no_items()
			return
		self.index = len(items) - 1
		self._persist_index()
		self._speak_current(items)

	@script(description=_("Previous file"))
	def script_prevFile(self, gesture):
		if not self.active:
			return
		self.filePositions[self.currentFileIndex] = self.index
		self.currentFileIndex = (self.currentFileIndex - 1) % len(FILES)
		self.index = self.filePositions.get(self.currentFileIndex, -1)
		self._persist_index()
		name, _path = self._get_current_file()
		ui.message(name)

	@script(description=_("Next file"))
	def script_nextFile(self, gesture):
		if not self.active:
			return
		self.filePositions[self.currentFileIndex] = self.index
		self.currentFileIndex = (self.currentFileIndex + 1) % len(FILES)
		self.index = self.filePositions.get(self.currentFileIndex, -1)
		self._persist_index()
		name, _path = self._get_current_file()
		ui.message(name)

	@script(description=_("Clear all log files and reset positions"))
	def script_clearTextFiles(self, gesture):
		if not self.active:
			return

		# Translators: Confirmation shown before clearing the contents of all text files.
		yes_button = message.DefaultButton.YES.value._replace(
			callback=self._clear_text_files_after_confirmation,
		)
		no_button = message.DefaultButton.NO.value._replace(
			defaultFocus=True,
			fallbackAction=True,
		)
		dialog = message.MessageDialog(
			gui.mainFrame,
			_("Are you sure you want to delete the contents of all text files?"),
			_("TikTok Live Reader"),
			message.DialogType.WARNING,
			buttons=(yes_button, no_button),
		)
		dialog.Show()

	def _clear_text_files_after_confirmation(self, payload=None):
		if not self.active:
			return

		self._cleanup_temp_files(hard_reset=True)
		announcer.sound_manager.clear()
		pipeline.reset_accumulators(same_live=True)
		store.clear_all()
		viewers.forget_lines()
		self._said = None
		positions.reset()

		ui.message(_("All files cleared."))

	@script(description=_("Report the current number of live viewers"))
	def script_reportViewers(self, gesture):
		if not self.active:
			ui.message(_("Addon is not active."))
			return
		count = pipeline.viewer_count
		# Translators: Announced when reporting live viewer count. {count} is the number of viewers.
		ui.message(_("{count} viewers").format(count=count))

	# Translators: Describes the command opening the menu of the viewer the current line is about.
	@script(description=_("Show the menu of the viewer on the current line"))
	def script_viewerMenu(self, gesture):
		if not (self.active and self._onLine):
			gesture.send()
			return
		items = self._load_items()
		viewer = self._viewer_here(items)
		if viewer is None and not items:
			self._report_no_items()
			return
		if viewer is None:
			# Translators: Announced when the viewer menu is asked for on a line about no viewer the add-on knows.
			ui.message(_("No viewer found for this line"))
			return
		wx.CallAfter(self._show_viewer_menu, viewer)

	def _viewer_here(self, items):
		"""The viewer of the line said last: a top list may have another in that place
		by now (F84). Of the line navigation is on when none was said there."""
		if self._said and self._said[:2] == (self.currentFileIndex, self.index) and self._said[2]:
			return self._said[2]
		return viewers.for_line(items[self.index]) if 0 <= self.index < len(items) else None

	def _viewer_menu(self, viewer):
		"""The viewer menu's items: (label, action)."""
		# Translators: Item of the viewer menu: gives the viewer a name of the host's choosing.
		items = [(_("&Rename..."), lambda: self._rename_viewer(viewer))]
		if viewers.custom_name(viewer.key):
			# Translators: Item of the viewer menu: the viewer is named again as on TikTok.
			items.append((_("Restore &original name"), lambda: self._restore_viewer_name(viewer)))
		if viewers.ignored(viewer.key):
			# Translators: Item of the viewer menu of a viewer whose events are ignored.
			items.append((_("Stop &ignoring"), lambda: self._stop_ignoring(viewer)))
		else:
			# Translators: Item of the viewer menu: the viewer's events are no longer written, spoken or played.
			items.append((_("&Ignore..."), lambda: self._ask_to_ignore(viewer)))
		if viewer.handle:
			# Translators: Item of the viewer menu: copies the link to the viewer's TikTok profile.
			items.append((_("&Copy profile link"), lambda: self._copy_profile_link(viewer)))
			# Translators: Item of the viewer menu: opens the viewer's TikTok profile in the web browser.
			items.append((_("Open in &browser"), lambda: self._open_profile(viewer)))
		return items

	def _note_gesture(self, gesture):
		"""Whether the viewer menu's keys open it: after the navigation's. Shift,
		Control and Alt pressed alone come as gestures of their own (Shift pauses
		speech) and change nothing: Shift+F10 starts with one. While off there is no
		navigation, and NVDA's keys are not looked up a second time for it."""
		if self.active and not (self._viewerMenuBusy or getattr(gesture, "isModifier", False)):
			found = scriptHandler.findScript(gesture)
			name = getattr(found, "__name__", "")[len("script_") :]
			if getattr(found, "__self__", None) is not self:
				self._onLine = False
			elif name in NAVIGATION_SCRIPTS:
				self._onLine = True
			elif name != "viewerMenu":
				self._onLine = False
		return True

	def _show_viewer_menu(self, viewer):
		menu = wx.Menu()
		actions = {}
		for label, action in self._viewer_menu(viewer):
			actions[menu.Append(wx.ID_ANY, label).GetId()] = action
		center = popup.screen_center()
		gui.mainFrame.prePopup()
		popup.bring_to_front(gui.mainFrame.GetHandle())
		self._viewerMenuBusy = self._viewerMenuOpening = True
		try:
			# Opened at the middle of the screen, then moved to have its middle there.
			popup.center_menu_when_shown(center)
			at = gui.mainFrame.ScreenToClient(wx.Point(*center))
			action = actions.get(gui.mainFrame.GetPopupMenuSelectionFromUser(menu, at))
			self._viewerMenuOpening = False
			if action:
				action()
		finally:
			self._viewerMenuBusy = self._viewerMenuOpening = False
			gui.mainFrame.postPopup()
			menu.Destroy()

	def event_gainFocus(self, obj, nextHandler):
		if self._viewerMenuOpening and obj.role == controlTypes.Role.POPUPMENU:
			self._viewerMenuOpening = False
			# Windows chooses no item of a menu a script opens; a context menu opened
			# from the keyboard starts on its first. The menu itself is not said: its
			# first item would cut "Context menu" (F49).
			keyboardHandler.KeyboardInputGesture.fromName("downArrow").send()
			return
		nextHandler()

	def _viewer_name(self, viewer):
		return viewers.custom_name(viewer.key) or viewer.name

	def _rename_viewer(self, viewer):
		current = self._viewer_name(viewer)
		name = dialogs.ask_new_name(gui.mainFrame, viewer, current)
		if not name or name == current:
			return
		if name == viewer.name:
			viewers.restore_name(viewer)
		else:
			viewers.rename(viewer, name)

	def _restore_viewer_name(self, viewer):
		viewers.restore_name(viewer)

	def _ask_to_ignore(self, viewer):
		def ignore(always):
			def callback(payload=None):
				viewers.ignore(viewer, always)

			return callback

		buttons = (
			message.Button(
				id=message.ReturnCode.CUSTOM_1,
				# Translators: Button ignoring the viewer until the live ends.
				label=_("Only in this &live"),
				callback=ignore(False),
				defaultFocus=True,
			),
			message.Button(
				id=message.ReturnCode.CUSTOM_2,
				# Translators: Button ignoring the viewer in every live.
				label=_("&Always"),
				callback=ignore(True),
			),
			message.DefaultButton.CANCEL.value._replace(fallbackAction=True),
		)
		dialog = message.MessageDialog(
			gui.mainFrame,
			# Translators: Asked before ignoring a viewer. {name} is the viewer's name.
			_("Ignore {name} only in this live or always?").format(name=self._viewer_name(viewer)),
			_("TikTok Live Reader"),
			message.DialogType.STANDARD,
			buttons=buttons,
		)
		# Modal, so that the viewer menu's keys still open it after the answer.
		dialog.ShowModal()

	def _stop_ignoring(self, viewer):
		viewers.stop_ignoring(viewer)

	def _copy_profile_link(self, viewer):
		api.copyToClip(viewer.profile_link)

	def _open_profile(self, viewer):
		try:
			os.startfile(viewer.profile_link)
		except OSError:
			log.warning("TikTok Live Reader: opening a profile in the browser", exc_info=True)

	def terminate(self):
		inputCore.decide_executeGesture.unregister(self._note_gesture)
		# Reports still on their way to the main thread find a session that is over.
		self._closed.set()
		self._connectionToken = self._recordingAttempt = None
		self.active = self._connected = self._recordingWanted = False
		self._drop_offer()
		try:
			announcer.alarm.stop()
			self.recording.stop(wait=True)
			session.disconnect()
			if hasattr(self, "speech_manager"):
				self.speech_manager.stop()
			self._archive_session(self.settings.username)
			store.stop_guarding()
		except Exception:
			log.exception("TikTok Live Reader: closing")
		return super().terminate()
