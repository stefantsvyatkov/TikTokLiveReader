"""The settings dialog. The order controls are created in is the Tab order."""

import re
import threading
import time
from pathlib import Path

import ui
import wx
from gui import message
from logHandler import log

from . import announcer, popup, settings, transfer, viewers
from .i18n import _

USER_NAME = re.compile(r"^[a-zA-Z0-9_\.\-]+$")


def clean_user_name(text):
	return text.strip().lstrip("@")


def _select_text(dialog):
	for child in dialog.GetChildren():
		if isinstance(child, wx.TextCtrl):
			child.SelectAll()


def ask_new_name(parent, viewer, current):
	"""The name the host types for ``viewer`` (one space between words), None when
	canceled or left empty; ``current`` is offered, chosen."""
	dialog = wx.TextEntryDialog(
		parent,
		# Translators: Label of the field for a viewer's new name. {name} is their name as on TikTok.
		_("New name for {name}").format(name=viewer.label()),
		# Translators: Title of the dialog renaming a viewer.
		_("Rename viewer"),
		value=current,
	)
	dialog.CentreOnScreen()
	# Showing the dialog puts the caret before the name; chosen, it is replaced by typing (F50).
	wx.CallAfter(_select_text, dialog)
	try:
		if dialog.ShowModal() != wx.ID_OK:
			return None
		return " ".join(dialog.GetValue().split()) or None
	finally:
		dialog.Destroy()


def _show_error(parent, text, title):
	buttons = (message.DefaultButton.OK.value._replace(defaultFocus=True, fallbackAction=True),)
	message.MessageDialog(parent, text, title, message.DialogType.ERROR, buttons=buttons).ShowModal()


def _wildcard():
	# Translators: The kind of file shown when exporting or importing the settings.
	return _("TikTok Live Reader settings") + " (*.json)|*.json"


def _add_event_checkboxes(parent, sizer, values):
	labels = (
		("comments", _("&Comments")),
		# Translators: Check box for new members of the host's fan club.
		("fan_club", _("Fan club &members")),
		("followers", _("&Followers")),
		("gifts", _("&Gifts")),
		("likes", _("&Likes")),
		("requests", _("&Requests")),
		("shares", _("&Shares")),
		("visitors", _("&Visitors")),
	)
	checks = {}
	for key, label in labels:
		check = wx.CheckBox(parent, label=label)
		check.SetValue(bool(values.get(key, settings.DEFAULT_EVENT_PREFS[key])))
		sizer.Add(check, flag=wx.ALL, border=5)
		checks[key] = check
	return checks


class SettingsDialog(wx.Dialog):
	"""``ignored`` the viewers ignored always, ``names`` the names the host gave
	(as viewers.names gives them); what changes in them is kept with OK."""

	def __init__(self, parent, current, ignored=(), names=None):
		super().__init__(parent, title=_("TikTok Live Reader Settings"))
		self._learning_thread = None
		self._stop_learning = threading.Event()
		notebook = wx.Notebook(self)
		general = wx.Panel(notebook)
		events = wx.Panel(notebook)
		auto_speak = wx.Panel(notebook)
		sounds = wx.Panel(notebook)
		recording = wx.Panel(notebook)
		viewers_page = wx.Panel(notebook)

		self._build_general(general, current)
		sizer = wx.BoxSizer(wx.VERTICAL)
		self.event_checks = _add_event_checkboxes(events, sizer, current.events)
		events.SetSizer(sizer)
		self._build_sounds(sounds, current)
		self._build_auto_speak(auto_speak, current)
		self._build_recording(recording, current)
		self._build_viewers(viewers_page, ignored, names or {})

		notebook.AddPage(general, _("General"))
		notebook.AddPage(events, _("Events"))
		notebook.AddPage(auto_speak, _("Auto speak"))
		notebook.AddPage(sounds, _("Sounds"))
		# Translators: Name of the settings page about recording lives.
		notebook.AddPage(recording, _("Live recordings"))
		# Translators: Name of the settings page listing the viewers renamed and those ignored in every live.
		notebook.AddPage(viewers_page, _("Viewers"))

		top = wx.BoxSizer(wx.VERTICAL)
		top.Add(notebook, 1, wx.EXPAND | wx.ALL, 5)
		buttons = wx.StdDialogButtonSizer()
		ok = wx.Button(self, wx.ID_OK, _("OK"))
		ok.Bind(wx.EVT_BUTTON, self._on_ok)
		cancel = wx.Button(self, wx.ID_CANCEL, _("Cancel"))
		ok.SetDefault()
		buttons.AddButton(ok)
		buttons.AddButton(cancel)
		buttons.Realize()
		top.Add(buttons, 0, wx.EXPAND | wx.ALL, 5)
		self.SetSizerAndFit(top)
		self.CentreOnScreen()
		self.Raise()
		self.user.SetFocus()
		self.user.SetInsertionPointEnd()

	def _build_general(self, panel, current):
		sizer = wx.BoxSizer(wx.VERTICAL)
		user_label = wx.StaticText(panel, label=_("&User name"))
		self.user = wx.TextCtrl(panel, value=current.username)
		destination_label = wx.StaticText(panel, label=_("Text files &destination"))
		destination_row = wx.FlexGridSizer(rows=1, cols=2, vgap=0, hgap=5)
		destination_row.AddGrowableCol(0, 1)
		# Read-only by swallowing typing and pasting: the folder is chosen with Browse.
		self.destination = wx.TextCtrl(panel, value=current.text_files_destination, size=(400, -1))
		self.destination.Bind(wx.EVT_CHAR, lambda evt: None)
		self.destination.Bind(wx.EVT_TEXT_PASTE, lambda evt: None)
		browse = wx.Button(panel, label=_("&Browse..."))
		destination_row.Add(self.destination, flag=wx.EXPAND)
		destination_row.Add(browse, flag=wx.ALIGN_CENTER_VERTICAL)
		browse.Bind(wx.EVT_BUTTON, self._on_browse)

		self.clear_on_start = wx.CheckBox(panel, label=_("&Clear text files on startup"))
		self.clean_usernames = wx.CheckBox(panel, label=_("Cl&ean user names"))
		self.backup_sessions = wx.CheckBox(panel, label=_("&Archive each live session"))
		self.clear_on_start.SetValue(current.clear_on_start)
		self.clean_usernames.SetValue(current.clean_usernames)
		self.backup_sessions.SetValue(current.backup_sessions)
		retry_label = wx.StaticText(panel, label=_("Connection &retry count"))
		self.retry_count = wx.SpinCtrl(panel, value=str(current.retry_count), min=1, max=10)
		transfer_row = wx.BoxSizer(wx.HORIZONTAL)
		# Translators: Button saving the settings, the viewers renamed and those ignored always into a file.
		self.export = wx.Button(panel, label=_("E&xport settings..."))
		# Translators: Button taking the settings and viewers from a file exported on this or another computer.
		self.import_ = wx.Button(panel, label=_("&Import settings..."))
		transfer_row.Add(self.export, flag=wx.RIGHT, border=5)
		transfer_row.Add(self.import_)
		self.export.Bind(wx.EVT_BUTTON, self._on_export)
		self.import_.Bind(wx.EVT_BUTTON, self._on_import)

		sizer.Add(user_label, flag=wx.ALL, border=5)
		sizer.Add(self.user, flag=wx.EXPAND | wx.ALL, border=5)
		sizer.Add(destination_label, flag=wx.LEFT | wx.RIGHT | wx.TOP, border=5)
		sizer.Add(destination_row, flag=wx.EXPAND | wx.ALL, border=5)
		sizer.Add(self.clear_on_start, flag=wx.ALL, border=5)
		sizer.Add(self.clean_usernames, flag=wx.ALL, border=5)
		sizer.Add(self.backup_sessions, flag=wx.ALL, border=5)
		sizer.Add(retry_label, flag=wx.ALL, border=5)
		sizer.Add(self.retry_count, flag=wx.ALL, border=5)
		sizer.Add(transfer_row, flag=wx.ALL, border=5)
		panel.SetSizer(sizer)

	def _build_sounds(self, panel, current):
		self._sounds_panel = panel
		sizer = wx.BoxSizer(wx.VERTICAL)
		self.play_sounds = wx.CheckBox(panel, label=_("&Play sounds for the selected events"))
		self.play_sounds.SetValue(current.play_sounds)
		sizer.Add(self.play_sounds, flag=wx.ALL, border=5)
		first_line = wx.StaticLine(panel)
		sizer.Add(first_line, flag=wx.EXPAND | wx.ALL, border=5)
		self.sound_checks = _add_event_checkboxes(panel, sizer, current.sounds)
		second_line = wx.StaticLine(panel)
		sizer.Add(second_line, flag=wx.EXPAND | wx.ALL, border=5)
		volume_label = wx.StaticText(panel, label=_("V&olume"))
		self.volume = wx.Slider(
			panel,
			value=current.volume,
			minValue=0,
			maxValue=100,
			style=wx.SL_HORIZONTAL,
			name=_("V&olume"),
		)
		sizer.Add(volume_label, flag=wx.ALL, border=5)
		sizer.Add(self.volume, flag=wx.EXPAND | wx.ALL, border=5)
		self.learn = wx.Button(panel, label=_("L&earn sounds"))
		sizer.Add(self.learn, flag=wx.ALL, border=5)
		# Shown only while sounds are on.
		self._sound_controls = [
			first_line,
			*self.sound_checks.values(),
			second_line,
			volume_label,
			self.volume,
			self.learn,
		]

		self.play_sounds.Bind(wx.EVT_CHECKBOX, self._on_toggle_sounds)
		self.volume.Bind(
			wx.EVT_SLIDER, lambda evt: announcer.sound_manager.set_volume(self.volume.GetValue())
		)
		self._on_toggle_sounds(None)
		self.learn.Bind(wx.EVT_BUTTON, self._on_learn)
		panel.SetSizer(sizer)

	def _build_auto_speak(self, panel, current):
		self._auto_speak_panel = panel
		sizer = wx.BoxSizer(wx.VERTICAL)
		self.auto_speak = wx.CheckBox(panel, label=_("&Auto speak selected events"))
		self.auto_speak.SetValue(current.auto_speak_enabled)
		sizer.Add(self.auto_speak, flag=wx.ALL, border=5)
		first_line = wx.StaticLine(panel)
		sizer.Add(first_line, flag=wx.EXPAND | wx.ALL, border=5)
		self.auto_speak_checks = _add_event_checkboxes(panel, sizer, current.auto_speak)
		second_line = wx.StaticLine(panel)
		sizer.Add(second_line, flag=wx.EXPAND | wx.ALL, border=5)
		# Shown only while auto speak is on.
		self._auto_speak_controls = [first_line, *self.auto_speak_checks.values(), second_line]

		self.auto_speak.Bind(wx.EVT_CHECKBOX, self._on_toggle_auto_speak)
		self._on_toggle_auto_speak(None)
		panel.SetSizer(sizer)

	def _build_recording(self, panel, current):
		sizer = wx.BoxSizer(wx.VERTICAL)
		# Translators: Check box on the live recordings page of the settings.
		self.record_on_connect = wx.CheckBox(panel, label=_("&Start recording when connected"))
		self.record_on_connect.SetValue(current.record_on_connect)
		# Translators: Label of the recording format list.
		format_label = wx.StaticText(panel, label=_("F&ormat"))
		formats = {
			# Translators: Recording format: the video with its sound, in the 720p TikTok gives, as an MP4 file.
			"video": _("MP4 (720p)"),
			# Translators: Recording format: the sound only, as an MP3 file of 192 kilobits per second.
			"audio": _("MP3 (192 kbps)"),
		}
		self.record_quality = wx.Choice(
			panel, choices=[formats[name] for name in settings.RECORDING_QUALITIES]
		)
		self.record_quality.SetSelection(settings.RECORDING_QUALITIES.index(current.record_quality))
		# Translators: Label of the folder the recordings go to.
		folder_label = wx.StaticText(panel, label=_("Recordings &folder"))
		folder_row = wx.FlexGridSizer(rows=1, cols=2, vgap=0, hgap=5)
		folder_row.AddGrowableCol(0, 1)
		# Read-only by swallowing typing and pasting, as the text files destination.
		self.recordings_folder = wx.TextCtrl(panel, value=current.recordings_folder, size=(400, -1))
		self.recordings_folder.Bind(wx.EVT_CHAR, lambda evt: None)
		self.recordings_folder.Bind(wx.EVT_TEXT_PASTE, lambda evt: None)
		browse = wx.Button(panel, label=_("&Browse..."))
		folder_row.Add(self.recordings_folder, flag=wx.EXPAND)
		folder_row.Add(browse, flag=wx.ALIGN_CENTER_VERTICAL)
		browse.Bind(wx.EVT_BUTTON, self._on_browse_recordings)

		sizer.Add(self.record_on_connect, flag=wx.ALL, border=5)
		sizer.Add(format_label, flag=wx.LEFT | wx.RIGHT | wx.TOP, border=5)
		sizer.Add(self.record_quality, flag=wx.ALL, border=5)
		sizer.Add(folder_label, flag=wx.LEFT | wx.RIGHT | wx.TOP, border=5)
		sizer.Add(folder_row, flag=wx.EXPAND | wx.ALL, border=5)
		panel.SetSizer(sizer)

	def _build_viewers(self, panel, ignored, names):
		self._ignored = sorted(ignored, key=lambda viewer: viewer.label().casefold())
		self._names = {key: dict(entry) for key, entry in names.items()}
		sizer = wx.BoxSizer(wx.VERTICAL)
		# Translators: Label of the list of viewers renamed (the host's name for them, then theirs on TikTok).
		renamed_label = wx.StaticText(panel, label=_("Re&named"))
		self.renamed_list = wx.ListBox(panel, size=(400, 150))
		buttons = wx.BoxSizer(wx.HORIZONTAL)
		# Translators: Button giving the viewer chosen in the list of those renamed another name.
		self.rename = wx.Button(panel, label=_("Rena&me..."))
		# Translators: Button naming the viewer chosen in the list of those renamed again as on TikTok.
		self.restore = wx.Button(panel, label=_("Restore &original name"))
		buttons.Add(self.rename, flag=wx.RIGHT, border=5)
		buttons.Add(self.restore)
		self.rename.Bind(wx.EVT_BUTTON, self._on_rename)
		self.restore.Bind(wx.EVT_BUTTON, self._on_restore)
		# Translators: Label of the list of viewers ignored in every live (their names and handles).
		ignored_label = wx.StaticText(panel, label=_("&Ignored"))
		self.ignored_list = wx.ListBox(panel, size=(400, 150))
		# Translators: Button that stops ignoring the viewer chosen in the list.
		self.remove_ignored = wx.Button(panel, label=_("&Remove"))
		self.remove_ignored.Bind(wx.EVT_BUTTON, self._on_remove_ignored)
		self._fill_renamed()
		self._fill_ignored()
		sizer.Add(renamed_label, flag=wx.LEFT | wx.RIGHT | wx.TOP, border=5)
		sizer.Add(self.renamed_list, 1, flag=wx.EXPAND | wx.ALL, border=5)
		sizer.Add(buttons, flag=wx.ALL, border=5)
		sizer.Add(ignored_label, flag=wx.LEFT | wx.RIGHT | wx.TOP, border=5)
		sizer.Add(self.ignored_list, 1, flag=wx.EXPAND | wx.ALL, border=5)
		sizer.Add(self.remove_ignored, flag=wx.ALL, border=5)
		panel.SetSizer(sizer)

	def _renamed(self):
		"""The viewers renamed as the list shows them, by their new names: (viewer, name)."""
		people = [
			(viewers.Viewer(key, entry.get("name", ""), entry.get("handle", "")), entry["custom"])
			for key, entry in self._names.items()
		]
		return sorted(people, key=lambda item: item[1].casefold())

	@staticmethod
	def _fill(listbox, lines, selection, buttons):
		"""``lines`` in ``listbox``, or a line saying there are none (an empty list
		is "unknown" to NVDA); the buttons on only when there are some."""
		if lines:
			listbox.Set(lines)
			listbox.SetSelection(min(selection, len(lines) - 1))
		else:
			# Translators: The only line of a list of viewers (renamed, or ignored in every live) when there are none.
			listbox.Set([_("No viewers in the list")])
			listbox.SetSelection(0)
		for button in buttons:
			button.Enable(bool(lines))

	def _fill_renamed(self, selection=0):
		lines = []
		for viewer, name in self._renamed():
			original = (
				f"{viewer.name}, @{viewer.handle}"
				if viewer.handle and viewer.handle != viewer.name
				else viewer.name
			)
			# Translators: A line of the list of viewers renamed. {name} is the host's name for them, {original} theirs on TikTok with their handle.
			lines.append(_("{name} ({original})").format(name=name, original=original))
		self._fill(self.renamed_list, lines, selection, (self.rename, self.restore))

	def _fill_ignored(self, selection=0):
		self._fill(
			self.ignored_list, [viewer.label() for viewer in self._ignored], selection, (self.remove_ignored,)
		)

	def _chosen_renamed(self):
		index = self.renamed_list.GetSelection()
		people = self._renamed()
		return people[index] if people and 0 <= index < len(people) else (None, None)

	def _on_rename(self, evt):
		viewer, current = self._chosen_renamed()
		if viewer is None:
			return
		name = ask_new_name(self, viewer, current)
		if not name or name == current:
			return
		if name == viewer.name:
			self._on_restore(evt)
			return
		self._names[viewer.key]["custom"] = name
		keys = [person.key for person, _name in self._renamed()]
		self._fill_renamed(keys.index(viewer.key))

	def _on_restore(self, evt):
		viewer, _current = self._chosen_renamed()
		if viewer is None:
			return
		index = self.renamed_list.GetSelection()
		del self._names[viewer.key]
		# The focus goes back to the list before the buttons can turn off under it.
		self.renamed_list.SetFocus()
		self._fill_renamed(index)

	def _on_remove_ignored(self, evt):
		index = self.ignored_list.GetSelection()
		if not self._ignored or index == wx.NOT_FOUND:
			return
		del self._ignored[index]
		self.ignored_list.SetFocus()
		self._fill_ignored(index)

	def kept_ignored(self):
		"""The viewers to be ignored always."""
		return list(self._ignored)

	def chosen_names(self):
		"""The names the host gave, as viewers.names gives them."""
		return {key: dict(entry) for key, entry in self._names.items()}

	def _on_export(self, evt):
		# Translators: Title of the dialog choosing the file the settings are exported to.
		title = _("Export settings")
		with wx.FileDialog(
			self,
			title,
			defaultDir=str(Path.home() / "Documents"),
			defaultFile=transfer.DEFAULT_FILE_NAME,
			wildcard=_wildcard(),
			style=wx.FD_SAVE | wx.FD_OVERWRITE_PROMPT,
		) as chooser:
			popup.center_when_shown(title, popup.screen_center(self.GetHandle()))
			if chooser.ShowModal() != wx.ID_OK:
				return
			path = chooser.GetPath()
		ignored = {viewer.key: {"name": viewer.name, "handle": viewer.handle} for viewer in self._ignored}
		try:
			transfer.write(path, self.chosen_settings(), self.chosen_names(), ignored)
		except OSError:
			log.warning("TikTok Live Reader: exporting the settings", exc_info=True)
			# Translators: Shown when the settings cannot be written to the file chosen.
			_show_error(self, _("The settings could not be saved to this file."), title)

	def _on_import(self, evt):
		# Translators: Title of the dialog choosing the file the settings are imported from.
		title = _("Import settings")
		with wx.FileDialog(
			self,
			title,
			defaultDir=str(Path.home() / "Documents"),
			wildcard=_wildcard(),
			style=wx.FD_OPEN | wx.FD_FILE_MUST_EXIST,
		) as chooser:
			popup.center_when_shown(title, popup.screen_center(self.GetHandle()))
			if chooser.ShowModal() != wx.ID_OK:
				return
			path = chooser.GetPath()
		try:
			chosen, names, ignored = transfer.read(path)
		except transfer.NotSettings:
			log.debugWarning("TikTok Live Reader: importing the settings", exc_info=True)
			# Translators: Shown when the file chosen for importing holds no settings of the add-on.
			_show_error(self, _("No TikTok Live Reader settings were found in this file."), title)
			return
		self._show_settings(chosen)
		self._names.update(names)
		known = {viewer.key for viewer in self._ignored}
		self._ignored += [
			viewers.Viewer(key, entry["name"], entry["handle"])
			for key, entry in ignored.items()
			if key not in known
		]
		self._ignored.sort(key=lambda viewer: viewer.label().casefold())
		self._fill_renamed()
		self._fill_ignored()

	def _show_settings(self, chosen):
		"""Put imported settings in the controls; a folder this computer has not, or one
		on a network, keeps its own."""
		self.user.SetValue(chosen.username)
		for field, folder in (
			(self.destination, chosen.text_files_destination),
			(self.recordings_folder, chosen.recordings_folder),
		):
			if transfer.is_here(folder):
				field.SetValue(folder)
		for checks, values in (
			(self.event_checks, chosen.events),
			(self.auto_speak_checks, chosen.auto_speak),
			(self.sound_checks, chosen.sounds),
		):
			for key, check in checks.items():
				check.SetValue(bool(values.get(key, settings.DEFAULT_EVENT_PREFS[key])))
		self.auto_speak.SetValue(chosen.auto_speak_enabled)
		self.clear_on_start.SetValue(chosen.clear_on_start)
		self.clean_usernames.SetValue(chosen.clean_usernames)
		self.backup_sessions.SetValue(chosen.backup_sessions)
		self.retry_count.SetValue(chosen.retry_count)
		self.play_sounds.SetValue(chosen.play_sounds)
		self.volume.SetValue(chosen.volume)
		self.record_on_connect.SetValue(chosen.record_on_connect)
		self.record_quality.SetSelection(settings.RECORDING_QUALITIES.index(chosen.record_quality))
		self._on_toggle_sounds(None)
		self._on_toggle_auto_speak(None)

	def _choose_folder(self, field, default, title):
		folder = field.GetValue()
		if not Path(folder).is_dir():
			folder = str(default)
		folder = settings.resolve_destination(folder, default)
		with wx.DirDialog(
			self,
			title,
			defaultPath=folder,
			style=wx.DD_DEFAULT_STYLE | wx.DD_DIR_MUST_EXIST,
		) as chooser:
			popup.center_when_shown(title, popup.screen_center(self.GetHandle()))
			if chooser.ShowModal() == wx.ID_OK:
				field.SetValue(chooser.GetPath())
				field.SetFocus()

	def _on_browse(self, evt):
		self._choose_folder(self.destination, settings.DEFAULT_LOG_DIR, _("Select text files destination"))

	def _on_browse_recordings(self, evt):
		# The default folder may not exist yet: the first recording makes it.
		Path(settings.DEFAULT_RECORDINGS_DIR).mkdir(parents=True, exist_ok=True)
		self._choose_folder(
			self.recordings_folder,
			settings.DEFAULT_RECORDINGS_DIR,
			# Translators: Title of the dialog choosing the folder for recordings.
			_("Select recordings folder"),
		)

	def _on_toggle_sounds(self, evt):
		shown = self.play_sounds.IsChecked()
		for control in self._sound_controls:
			control.Show(shown)
		self._sounds_panel.Layout()
		if not shown and self._learning_thread and self._learning_thread.is_alive():
			self._stop_learning.set()
			self.learn.SetLabel(_("L&earn sounds"))

	def _on_toggle_auto_speak(self, evt):
		shown = self.auto_speak.IsChecked()
		for control in self._auto_speak_controls:
			control.Show(shown)
		self._auto_speak_panel.Layout()

	def _on_learn(self, evt):
		if self._learning_thread and self._learning_thread.is_alive():
			self._stop_learning.set()
			self.learn.SetLabel(_("L&earn sounds"))
			return
		self._stop_learning.clear()
		self.learn.SetLabel(_("St&op"))
		# An imported volume is only in the slider until now.
		announcer.sound_manager.set_volume(self.volume.GetValue())
		self._learning_thread = threading.Thread(target=self._play_each_sound, daemon=True)
		self._learning_thread.start()

	def _wait(self, seconds):
		"""Sleep in short steps; False when learning was stopped meanwhile."""
		for _step in range(round(seconds / 0.1)):
			if self._stop_learning.is_set():
				return False
			time.sleep(0.1)
		return not self._stop_learning.is_set()

	def _play_each_sound(self):
		"""Name each event, then play its sound, until the end or Stop."""
		try:
			if not self._wait(2.0):
				return
			sequence = (
				(_("Comment"), "comments"),
				# Translators: Said before the sound for a new member of the host's fan club.
				(_("Fan club member"), "fan_club"),
				(_("Follower"), "followers"),
				(_("Gift"), "gifts"),
				(_("Like"), "likes"),
				(_("Guest request"), "requests"),
				(_("Sharing"), "shares"),
				(_("Visitor"), "visitors"),
			)
			for label, event_key in sequence:
				if self._stop_learning.is_set():
					break
				wx.CallAfter(ui.message, label)
				if not self._wait(1.0):
					break
				played = threading.Event()
				announcer.sound_manager.play(
					event_key, play_file=True, post_delay=0.0, on_complete=played.set
				)
				started = time.time()
				while (
					not played.is_set() and not self._stop_learning.is_set() and time.time() - started <= 5.0
				):
					time.sleep(0.1)
				if self._stop_learning.is_set():
					break
				time.sleep(0.5)
		except Exception:
			log.exception("TikTok Live Reader: learning the sounds")
		finally:
			wx.CallAfter(self._learning_ended)

	def _learning_ended(self):
		# wx makes a control false once its dialog is gone: closed while learning.
		if self.learn:
			self.learn.SetLabel(_("L&earn sounds"))

	def stop_learning(self):
		self._stop_learning.set()

	def _on_ok(self, evt):
		name = clean_user_name(self.user.GetValue())
		if len(name) < 2 or not USER_NAME.match(name):
			ui.message(_("Please enter a valid username"))
			self.user.SetFocus()
			return
		evt.Skip()

	def chosen_settings(self):
		return settings.Settings(
			username=clean_user_name(self.user.GetValue()),
			text_files_destination=self.destination.GetValue(),
			events={key: check.IsChecked() for key, check in self.event_checks.items()},
			auto_speak={key: check.IsChecked() for key, check in self.auto_speak_checks.items()},
			sounds={key: check.IsChecked() for key, check in self.sound_checks.items()},
			auto_speak_enabled=self.auto_speak.IsChecked(),
			clear_on_start=self.clear_on_start.IsChecked(),
			clean_usernames=self.clean_usernames.IsChecked(),
			retry_count=self.retry_count.GetValue(),
			backup_sessions=self.backup_sessions.IsChecked(),
			play_sounds=self.play_sounds.IsChecked(),
			volume=self.volume.GetValue(),
			record_on_connect=self.record_on_connect.IsChecked(),
			record_quality=settings.RECORDING_QUALITIES[self.record_quality.GetSelection()],
			recordings_folder=self.recordings_folder.GetValue(),
		)
