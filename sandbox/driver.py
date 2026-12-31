"""Drives NVDA with real key presses inside the sandbox and checks what it says.

    python driver.py <scenario> <nvda log> <results folder> <text files folder> <replay control file>

Runs only inside Windows Sandbox (SandboxAgent.ps1 starts NVDA with the
add-on and the replaying TikTok client first): it presses keys on the
sandbox's desktop. Speech is read from NVDA's log ("Speaking [...]" lines at
log level 12). Writes results.txt (one PASS/FAIL line per check, then the
transcript) and exits 1 if a check failed.
"""

import ast
import ctypes
import json
import os
import re
import subprocess
import sys
import time
from ctypes import wintypes
from pathlib import Path

user32 = ctypes.WinDLL("user32", use_last_error=True)

INPUT_KEYBOARD = 1
KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002
EXTENDED = {
	"insert",
	"home",
	"end",
	"up",
	"down",
	"left",
	"right",
	"delete",
	"pageup",
	"pagedown",
	"applications",
}
VK = {
	"nvda": 0x2D,
	"insert": 0x2D,
	"control": 0x11,
	"shift": 0x10,
	"alt": 0x12,
	"home": 0x24,
	"end": 0x23,
	"up": 0x26,
	"down": 0x28,
	"left": 0x25,
	"right": 0x27,
	"tab": 0x09,
	"enter": 0x0D,
	"escape": 0x1B,
	"space": 0x20,
	"applications": 0x5D,
	"f10": 0x79,
}


class KEYBDINPUT(ctypes.Structure):
	_fields_ = [
		("wVk", wintypes.WORD),
		("wScan", wintypes.WORD),
		("dwFlags", wintypes.DWORD),
		("time", wintypes.DWORD),
		("dwExtraInfo", ctypes.c_size_t),
	]


class INPUT(ctypes.Structure):
	class _U(ctypes.Union):
		_fields_ = [("ki", KEYBDINPUT), ("padding", ctypes.c_byte * 32)]

	_anonymous_ = ("u",)
	_fields_ = [("type", wintypes.DWORD), ("u", _U)]


def _send(name, up):
	vk = VK.get(name) or ord(name.upper())
	flags = (KEYEVENTF_KEYUP if up else 0) | (
		KEYEVENTF_EXTENDEDKEY if name in EXTENDED or name == "nvda" else 0
	)
	scan = user32.MapVirtualKeyW(vk, 0)
	event = INPUT(type=INPUT_KEYBOARD, ki=KEYBDINPUT(vk, scan, flags, 0, 0))
	user32.SendInput(1, ctypes.byref(event), ctypes.sizeof(INPUT))


def press(combo):
	"""Press a combination such as "nvda+control+shift+t"."""
	keys = combo.lower().split("+")
	for key in keys:
		_send(key, up=False)
		time.sleep(0.03)
	for key in reversed(keys):
		_send(key, up=True)
		time.sleep(0.03)


STRING = re.compile(r"'(?:[^'\\]|\\.)*'|\"(?:[^\"\\]|\\.)*\"")
# Speech commands in the log, e.g. "LangChangeCommand ('en')", "CancellableSpeech (still valid)".
COMMAND = re.compile(r"\b[A-Z]\w*\s?\((?:[^()'\"]|'(?:[^'\\]|\\.)*'|\"(?:[^\"\\]|\\.)*\")*\)")
# A string or a command, whichever starts first: a spoken "MP4 (720p)" is a
# string with brackets, not a command.
TOKEN = re.compile(f"(?P<string>{STRING.pattern})|{COMMAND.pattern}")


class NvdaLog:
	def __init__(self, path):
		self.path = Path(path)

	def text(self):
		try:
			return self.path.read_text(encoding="utf-8", errors="replace")
		except OSError:
			return ""

	def speech(self):
		"""Everything spoken so far, one string per utterance."""
		spoken = []
		for line in self.text().splitlines():
			if line.startswith("Speaking ["):
				parts = [
					ast.literal_eval(match.group("string"))
					for match in TOKEN.finditer(line[len("Speaking [") :])
					if match.group("string")
				]
				parts = [part for part in parts if part.strip()]
				if parts:
					spoken.append(" ".join(parts))
		return spoken

	def errors(self):
		lines, block = [], []
		for line in self.text().splitlines():
			if re.match(r"^(ERROR|CRITICAL) - ", line):
				block = [line]
				lines.append(block)
			elif block and line and not re.match(r"^[A-Z]+ - ", line):
				block.append(line)
			else:
				block = []
		return [text for text in ("\n".join(item) for item in lines) if not NVDA_OWN_ERRORS.search(text)]


# NVDA 2026.1.1 fails to echo a character typed as Unicode input (no language);
# fixed in 2026.2. The driver types that way, so the error is not the add-on's.
NVDA_OWN_ERRORS = re.compile(r"getSpeechSequenceWithLangs[\s\S]*normalizeLanguage")


class Run:
	def __init__(self, log, out, texts, control):
		self.log, self.out, self.texts, self.control = NvdaLog(log), Path(out), Path(texts), Path(control)
		self.results = []
		self.mark = 0

	def check(self, name, ok, detail=""):
		self.results.append(("PASS" if ok else "FAIL", name, detail))
		return ok

	def since_mark(self):
		return self.log.speech()[self.mark :]

	def press_and_hear(self, combo, pattern, name, timeout=8):
		"""Press keys and wait until an utterance after the press matches ``pattern``."""
		self.mark = len(self.log.speech())
		started = time.monotonic()
		press(combo)
		while time.monotonic() - started < timeout:
			for utterance in self.since_mark():
				if re.search(pattern, utterance):
					self.check(name, True, f"{utterance!r} after {time.monotonic() - started:.2f} s")
					return utterance
			time.sleep(0.05)
		self.check(name, False, f"heard {self.since_mark()!r}")
		return None

	def hear(self, pattern, name, timeout=20):
		started = time.monotonic()
		while time.monotonic() - started < timeout:
			for utterance in self.since_mark():
				if re.search(pattern, utterance):
					self.check(name, True, repr(utterance))
					return utterance
			time.sleep(0.1)
		self.check(name, False, f"heard {self.since_mark()!r}")
		return None

	def end_stream(self, how="end"):
		self.control.write_text(how, encoding="utf-8")

	def wait_for_nvda(self, timeout=90):
		started = time.monotonic()
		while time.monotonic() - started < timeout:
			if "NVDA initialized" in self.log.text():
				time.sleep(3)
				return self.check("NVDA started", True, f"{time.monotonic() - started:.1f} s")
			time.sleep(0.5)
		return self.check("NVDA started", False)

	def finish(self):
		errors = self.log.errors()
		self.check("no errors in NVDA's log", not errors, "\n".join(errors)[:4000])
		lines = [
			f"{status}  {name}" + (f"  - {detail}" if detail else "") for status, name, detail in self.results
		]
		lines += ["", "--- transcript ---"] + self.log.speech()
		(self.out / "results.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
		return 0 if all(status == "PASS" for status, _, _ in self.results) else 1


# What the add-on says in the scenarios, from its translations (addon/locale).
SAYS = {
	"en": {
		"on": "TikTok Live Reader On",
		"off": "TikTok Live Reader Off",
		"connected": "Connected to user: host",
		"of": "of",
		"events": "Events",
		"comments": "Comments",
		"viewers": "37 viewers",
		"puzzle": "TikTok ended the live after a failed inactivity check.",
		"ended": "The live has ended",
	},
	"bg": {
		"on": "TikTok Live Reader е включен",
		"off": "TikTok Live Reader е изключен",
		"connected": "Свързан с потребител: host",
		"of": "от",
		"events": "Събития",
		"comments": "Коментари",
		"viewers": "37 зрители",
		"puzzle": "Тикток прекрати лайфа заради неуспешна проверка за неактивност.",
		"ended": "Лайфът приключи",
	},
}


def scenario_smoke(run, language="en"):
	"""The add-on loads, connects to the replay, navigates, reports, switches off."""
	says = SAYS[language]
	if not run.wait_for_nvda():
		return
	run.press_and_hear("nvda+control+shift+t", f"^{says['on']}$", "switching on")
	run.hear(f"^{says['connected']}$", "connected")
	time.sleep(4)
	run.press_and_hear(
		"control+shift+down", rf"^Alice: hello  \d\d:\d\d:\d\d \(1 {says['of']} \d+\)$", "first comment"
	)
	run.press_and_hear("control+shift+end", rf"\((\d+) {says['of']} \1\)$", "last comment")
	run.press_and_hear("control+shift+right", f"^{says['events']}$", "next file")
	run.press_and_hear("control+shift+left", f"^{says['comments']}$", "previous file")
	run.press_and_hear("nvda+control+shift+v", f"^{says['viewers']}$", "viewer count")

	run.mark = len(run.log.speech())
	started = time.monotonic()
	press("nvda+control+shift+t")
	run.hear(f"^{says['off']}$", "switching off", timeout=8)
	run.press_and_hear("nvda+t", r".", "NVDA answers right after switching off", timeout=10)
	run.results[-1] = run.results[-1][:2] + (
		run.results[-1][2] + f"; {time.monotonic() - started:.2f} s after the off key",
	)
	run.end_stream()


ALARM_LINE = re.compile(
	r"^IO - \S+ \((\d\d):(\d\d):(\d\d)\.(\d+)\) - [^\n]*\nTikTok Live Reader: the puzzle's alarm, (\d) of 3$",
	re.MULTILINE,
)


def scenario_puzzle(run, language="en"):
	"""TikTok ends the live for its puzzle: the alarm three times 10 s apart,
	the text after the first, the add-on off (plan item 8)."""
	says = SAYS[language]
	if not run.wait_for_nvda():
		return
	run.press_and_hear("nvda+control+shift+t", f"^{says['on']}$", "switching on")
	run.hear(f"^{says['connected']}$", "connected")
	time.sleep(3)
	run.mark = len(run.log.speech())
	run.end_stream("puzzle")
	run.hear(f"^{re.escape(says['puzzle'])}$", "the puzzle's text")
	started = time.monotonic()
	while time.monotonic() - started < 60 and len(ALARM_LINE.findall(run.log.text())) < 3:
		time.sleep(0.5)
	text = run.log.text()
	alarms = list(ALARM_LINE.finditer(text))
	run.check("the alarm three times", [int(m.group(5)) for m in alarms] == [1, 2, 3], repr(alarms))
	seconds = [
		int(h) * 3600 + int(m) * 60 + int(s) + int(f) / 10 ** len(f)
		for h, m, s, f, _n in (a.groups() for a in alarms)
	]
	gaps = [round(b - a, 2) for a, b in zip(seconds, seconds[1:])]
	run.check(
		"the rings 10 s apart (each 8 s long)",
		len(gaps) == 2 and all(17.5 <= gap <= 21 for gap in gaps),
		repr(gaps),
	)
	spoken_at = text.find(says["puzzle"])
	run.check(
		"the text after the first alarm", bool(alarms) and spoken_at > alarms[0].start(), f"{spoken_at}"
	)
	run.check("not the plain end", says["ended"] not in run.since_mark(), repr(run.since_mark()))
	run.press_and_hear(
		"nvda+control+shift+t", f"^{says['on']}$", "the add-on was off: the key switches it on"
	)
	run.end_stream("end")
	run.hear(f"^{says['ended']}$", "the next live ends as usual", timeout=30)
	# Its line is written once the ring is over: 8 s after it began, when nothing stops it (F71).
	run.end_stream("hold")
	run.press_and_hear("nvda+control+shift+t", f"^{says['on']}$", "switching on once more")
	run.hear(f"^{says['connected']}$", "connected once more")
	time.sleep(3)
	rung = len(ALARM_LINE.findall(run.log.text()))
	run.end_stream("puzzle")
	time.sleep(4)
	run.check("the ring is under way", len(ALARM_LINE.findall(run.log.text())) == rung, "no line of it yet")
	run.end_stream("end")
	press("nvda+control+shift+t")
	started = time.monotonic()
	while time.monotonic() - started < 12 and len(ALARM_LINE.findall(run.log.text())) == rung:
		time.sleep(0.05)
	took = time.monotonic() - started
	run.check("switching on stops the ring under way", took < 1.5, f"{took:.2f} s after the key")


def scenario_secure(run):
	"""NVDA in secure mode, as on the sign-in and UAC screens: nothing of the add-on
	runs, and its key opens no settings (F67). NVDA keeps no log there; the secure
	probe's file tells what runs."""
	probe_file = run.out / "secure-probe.json"
	started = time.monotonic()
	while time.monotonic() - started < 60 and not probe_file.exists():
		time.sleep(0.5)
	if not run.check(
		"NVDA started with the probe", probe_file.exists(), f"{time.monotonic() - started:.1f} s"
	):
		return
	time.sleep(0.5)
	found = json.loads(probe_file.read_text(encoding="utf-8"))
	run.check("NVDA is in secure mode", found["secure"] is True, repr(found["secure"]))
	run.check(
		"the add-on's place is taken by an empty plugin",
		"globalPluginHandler" in found["plugins"] and not any("Tiktok" in name for name in found["plugins"]),
		repr(found["plugins"]),
	)
	run.check(
		"none of its modules is loaded",
		found["modules"] == ["globalPlugins.TiktokLiveReader"],
		repr(found["modules"]),
	)
	press("nvda+control+shift+l")
	time.sleep(4)
	run.check(
		"its key opens no settings", offset_from_center("TikTok Live Reader Settings") is None, "no window"
	)


KEYEVENTF_UNICODE = 0x0004


def type_text(text):
	"""Type characters as themselves, whatever the keyboard layout (the sandbox
	takes the host's, here Bulgarian)."""
	for character in text:
		for flags in (KEYEVENTF_UNICODE, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP):
			event = INPUT(type=INPUT_KEYBOARD, ki=KEYBDINPUT(0, ord(character), flags, 0, 0))
			user32.SendInput(1, ctypes.byref(event), ctypes.sizeof(INPUT))
			time.sleep(0.03)


def open_dialog(run, name):
	"""Open the settings dialog, with the focus on the user name. Windows can keep
	the first dialog of portable NVDA (no UIAccess) behind the focused window until
	it is raised again and a key is pressed (F35)."""
	if run.press_and_hear("nvda+control+shift+l", r"^User name edit", name, timeout=4):
		return True
	run.results.pop()
	press("nvda+control+shift+l")
	time.sleep(1)
	press("tab")
	time.sleep(1)
	return run.press_and_hear("shift+tab", r"^User name edit", f"{name} (raised, F35)")


def settings_file(run):
	# The agent keeps the run's NVDA configuration beside its text files folder.
	try:
		return (run.texts.parent / "config" / "tiktokLiveReader.ini").read_text(encoding="utf-8")
	except OSError:
		return ""


def wait_for_file(run, name, condition, timeout=10):
	started = time.monotonic()
	while time.monotonic() - started < timeout:
		text = settings_file(run)
		if condition(text):
			return run.check(name, True)
		time.sleep(0.2)
	return run.check(name, False, settings_file(run))


def tab_to(run, pattern, name, limit=14):
	"""Press Tab until the focus is on a control whose name matches."""
	for _attempt in range(limit):
		run.mark = len(run.log.speech())
		press("tab")
		started = time.monotonic()
		while time.monotonic() - started < 2:
			if any(re.search(pattern, utterance) for utterance in run.since_mark()):
				return run.check(name, True, repr(run.since_mark()[-1]))
			time.sleep(0.05)
	return run.check(name, False, f"heard {run.since_mark()!r}")


def scenario_settings(run):
	"""The settings dialog: its controls, OK saves, Cancel does not, a bad user name
	is refused, learning the sounds speaks, a new user name reconnects."""
	if not run.wait_for_nvda():
		return
	open_dialog(run, "dialog opens")
	tab_to(run, r"Text files destination", "destination field", limit=1)
	tab_to(run, r"Browse", "browse button", limit=1)
	tab_to(run, r"Clear text files on startup.*\bchecked", "clear on start checked", limit=1)
	tab_to(run, r"Clean user names.*\bchecked", "clean user names checked", limit=1)
	tab_to(run, r"Archive each live session.*not checked", "archive not checked", limit=1)
	run.press_and_hear("space", r"^checked$", "archive checked")
	tab_to(run, r"Connection retry count", "retry count", limit=1)
	press("enter")
	wait_for_file(run, "OK saves", lambda text: "backup_sessions = true" in text)

	saved = settings_file(run)
	open_dialog(run, "dialog opens again")
	run.press_and_hear("control+tab", r"^Comments check box", "events page")
	tab_to(run, r"^Fan club members check box\s+checked", "fan club members on the events page", limit=1)
	tab_to(run, r"Followers.*\bchecked", "followers on the events page", limit=1)
	run.press_and_hear("space", r"not checked", "followers unchecked")
	press("escape")
	time.sleep(1.5)
	unchanged = settings_file(run) == saved
	run.check("Cancel does not save", unchanged, "" if unchanged else settings_file(run))

	open_dialog(run, "dialog for a bad user name")
	time.sleep(0.5)
	press("control+a")
	type_text("a")
	run.press_and_hear("enter", r"^Please enter a valid username$", "bad user name refused")
	press("escape")
	time.sleep(1.5)

	open_dialog(run, "dialog for the sounds")
	run.press_and_hear("control+tab", r"^Comments check box", "events page again")
	run.press_and_hear("control+tab", r"^Auto speak selected events check box", "auto speak page")
	run.press_and_hear(
		"control+tab", r"^Play sounds for the selected events check box\s+not checked", "sounds page"
	)
	run.press_and_hear("space", r"^checked$", "play sounds checked")
	tab_to(run, r"^Learn sounds button", "learn sounds button")
	run.mark = len(run.log.speech())
	press("space")
	run.hear(r"^Comment$", "learning speaks the first sound's name", timeout=8)
	started = time.monotonic()
	run.hear(r"^Fan club member$", "learning goes on to the next", timeout=8)
	# The next name follows when the sound has played (about 2.5 s); the add-on
	# gives up on a sound after 5 s.
	gap = time.monotonic() - started
	run.check("the first sound played to its end", gap < 4.5, f"{gap:.1f} s from one name to the next")
	press("space")
	time.sleep(1)
	press("escape")
	time.sleep(1.5)
	discarded = "play_sounds = false" in settings_file(run)
	run.check("Cancel discards play sounds", discarded, "" if discarded else settings_file(run))

	# Closed while it learns: an error in the log until F78, which finish() looks for.
	open_dialog(run, "dialog closed while learning")
	for _page in range(3):
		press("control+tab")
		time.sleep(0.5)
	run.press_and_hear("space", r"^checked$", "play sounds checked again")
	tab_to(run, r"^Learn sounds button", "learn sounds button again")
	run.mark = len(run.log.speech())
	press("space")
	run.hear(r"^Comment$", "learning started again", timeout=8)
	press("escape")
	time.sleep(4)
	run.check("closing the dialog ends learning", "Fan club member" not in run.since_mark(), "")

	run.press_and_hear("nvda+control+shift+t", r"^TikTok Live Reader On$", "switching on")
	run.hear(r"^Connected to user: host$", "connected")
	time.sleep(2)
	open_dialog(run, "dialog while connected")
	time.sleep(0.5)
	press("control+a")
	type_text("host2")
	run.mark = len(run.log.speech())
	press("enter")
	run.hear(r"^Connected to user: host2$", "a new user name reconnects", timeout=25)
	backups = run.texts / "Backups"
	archived = [folder.name for folder in backups.iterdir()] if backups.is_dir() else []
	run.check("the old session is archived", any(name.endswith(" host") for name in archived), repr(archived))
	wait_for_file(run, "the new user name is saved", lambda text: "username = host2" in text)
	run.press_and_hear("nvda+control+shift+t", r"^TikTok Live Reader Off$", "switching off")
	run.end_stream()


# The probe's imports made only when used resolve its names through sys.modules,
# which hold the add-on's copies while a live runs (docs/dev/testing.md).
LAZY = ("pydantic", "httpx")


def probe(run, when, live=False):
	"""What the conflict probe add-on (sandbox/probe) says: owners of the shared
	names, then whether its own code and NVDA's still work."""
	said = run.press_and_hear("nvda+control+alt+shift+k", r"^probe: ", f"probe answers {when}")
	if said:
		checks = said.partition("; checks: ")[2].split(", ")
		failed = [
			item for item in checks if not item.endswith(" ok") and not (live and item.split()[0] in LAZY)
		]
		run.check(f"the other add-on and NVDA work {when}", not failed, said)
	return said


def owners(said):
	return (said or "").partition(";")[0]


def probe_until_restored(run, when, before, timeout=6):
	"""Ask the probe until the owners are those from before the live: the
	connection thread gives the modules back when it has closed."""
	started = time.monotonic()
	while True:
		run.mark = len(run.log.speech())
		press("nvda+control+alt+shift+k")
		said = run.hear(r"^probe: ", f"probe answers {when}", timeout=5)
		if not said or owners(said) == owners(before) or time.monotonic() - started > timeout:
			break
		run.results.pop()
		time.sleep(0.5)
	run.check(
		f"the same owners as before, {when}",
		owners(said) == owners(before),
		f"{time.monotonic() - started:.1f} s; {said!r}",
	)
	failed = [
		item for item in (said or "").partition("; checks: ")[2].split(", ") if not item.endswith(" ok")
	]
	run.check(f"the other add-on and NVDA work {when}", bool(said) and not failed, said)


def scenario_conflicts(run):
	"""The add-on next to another add-on with its own pydantic, httpx, websockets
	and anyio, and NVDA's own certifi, idna, typing_extensions and attr: NVDA and
	what the other add-on holds keep working during a live, and everything is
	back after it, twice."""
	if not run.wait_for_nvda():
		return
	before = probe(run, "before the live")
	for live in ("first", "second"):
		run.press_and_hear("nvda+control+shift+t", r"^TikTok Live Reader On$", f"switching on, {live} live")
		run.hear(r"^Connected to user: host$", f"connected, {live} live")
		time.sleep(4)
		run.press_and_hear("control+shift+home", r"^Alice: hello  ", f"first comment, {live} live")
		probe(run, f"during the {live} live", live=True)
		run.press_and_hear("nvda+control+shift+t", r"^TikTok Live Reader Off$", f"switching off, {live} live")
		probe_until_restored(run, f"after the {live} live", before)
	run.end_stream()


def answer_delay(run, combo, pattern, timeout=10):
	"""Seconds until something said after pressing ``combo`` matches, or None."""
	run.mark = len(run.log.speech())
	started = time.monotonic()
	press(combo)
	while time.monotonic() - started < timeout:
		if any(re.search(pattern, utterance) for utterance in run.since_mark()):
			return time.monotonic() - started
		time.sleep(0.02)
	return None


def nvda_memory_mb():
	result = subprocess.run(
		["tasklist", "/FI", "IMAGENAME eq nvda.exe", "/FO", "CSV", "/NH"], capture_output=True, text=True
	)
	sizes = [int(re.sub(r"\D", "", row.rsplit(",", 1)[-1]) or 0) for row in result.stdout.splitlines()]
	return max(sizes, default=0) // 1024


class MONITORINFO(ctypes.Structure):
	_fields_ = [
		("cbSize", wintypes.DWORD),
		("rcMonitor", wintypes.RECT),
		("rcWork", wintypes.RECT),
		("dwFlags", wintypes.DWORD),
	]


user32.FindWindowW.restype = wintypes.HWND
user32.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
user32.MonitorFromWindow.restype = wintypes.HANDLE
user32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
user32.GetMonitorInfoW.argtypes = [wintypes.HANDLE, ctypes.POINTER(MONITORINFO)]


user32.IsWindowVisible.argtypes = [wintypes.HWND]
user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)


def offset_from_center(title):
	"""How far the middle of the window titled ``title`` is from the middle of its
	screen's work area, (x, y) in pixels; None when there is no such window."""
	return window_offset(user32.FindWindowW(None, title))


def open_menu():
	"""The menu open now: a visible window of Windows' menu class."""
	found = []

	def visit(hwnd, _param):
		name = ctypes.create_unicode_buffer(64)
		user32.GetClassNameW(hwnd, name, 64)
		if name.value == "#32768" and user32.IsWindowVisible(hwnd):
			found.append(hwnd)
		return True

	user32.EnumWindows(WNDENUMPROC(visit), 0)
	return found[0] if found else None


def window_offset(hwnd):
	if not hwnd:
		return None
	window = wintypes.RECT()
	user32.GetWindowRect(hwnd, ctypes.byref(window))
	info = MONITORINFO(cbSize=ctypes.sizeof(MONITORINFO))
	user32.GetMonitorInfoW(user32.MonitorFromWindow(hwnd, 2), ctypes.byref(info))
	work = info.rcWork
	return (
		(window.left + window.right - work.left - work.right) // 2,
		(window.top + window.bottom - work.top - work.bottom) // 2,
	)


def check_centered(run, title, name, timeout=0):
	started = time.monotonic()
	offset = offset_from_center(title)
	while offset is None and time.monotonic() - started < timeout:
		time.sleep(0.2)
		offset = offset_from_center(title)
	run.check(name, offset is not None and max(map(abs, offset)) <= 40, f"{offset} from the middle")


def check_menu_centered(run, name):
	offset = window_offset(open_menu())
	run.check(name, offset is not None and max(map(abs, offset)) <= 40, f"{offset} from the middle")


def replay_seconds():
	path = os.environ.get("TIKTOK_REPLAY")
	pace = float(os.environ.get("TIKTOK_REPLAY_PACE", "1"))
	rows = [json.loads(line) for line in Path(path).read_text(encoding="utf-8").splitlines()] if path else []
	times = [row["t"] for row in rows if "method" in row]
	return (times[-1] - times[0]) * pace if times else 0


def scenario_stress(run):
	"""A busy real live replayed fast with every event written, spoken and
	sounded: NVDA keeps answering, the add-on navigates and switches off at once,
	speech stops with it, nothing in the log."""
	if not run.wait_for_nvda():
		return
	memory = nvda_memory_mb()
	run.press_and_hear("nvda+control+shift+t", r"^TikTok Live Reader On$", "switching on")
	run.hear(r"^Connected to user: host$", "connected")
	length = replay_seconds()
	started = time.monotonic()
	delays = []
	while time.monotonic() - started < length:
		time.sleep(4)
		delays.append(answer_delay(run, "nvda+t", r"Program Manager"))
	answered = [delay for delay in delays if delay is not None]
	run.check(
		"NVDA answers during the live",
		bool(delays) and len(answered) == len(delays) and max(answered) < 1,
		f"{len(answered)} of {len(delays)} in {length:.0f} s, slowest {max(answered, default=0):.2f} s, "
		f"median {sorted(answered)[len(answered) // 2] if answered else 0:.2f} s",
	)
	delay = answer_delay(run, "control+shift+end", r"\((\d+) of \1\)$")
	run.check("the last comment during the live", delay is not None and delay < 1, f"{delay}")
	run.mark = len(run.log.speech())
	switched = time.monotonic()
	press("nvda+control+shift+t")
	run.hear(r"^TikTok Live Reader Off$", "switching off", timeout=8)
	delay = answer_delay(run, "nvda+t", r"Program Manager")
	run.check("NVDA answers right after switching off", delay is not None and delay < 1, f"{delay}")
	time.sleep(1)
	quiet_from = len(run.log.speech())
	time.sleep(4)
	late = run.log.speech()[quiet_from:]
	run.check(
		"speech stops with the add-on",
		not late,
		f"{time.monotonic() - switched:.1f} s after the key: {late[:5]!r}",
	)
	files = {
		path.name: len(path.read_text(encoding="utf-8").splitlines())
		for path in sorted(run.texts.glob("*.txt"))
	}
	run.check("text files", bool(files), repr(files))
	run.check("NVDA's memory", True, f"{memory} MB before, {nvda_memory_mb()} MB after")
	run.end_stream()


def scenario_recording(run):
	"""Recording in real NVDA: the command says when the add-on is not connected,
	asks to install FFmpeg, which downloads behind a progress dialog, records the
	stream served here (the replaying client gives its address) and stops."""
	if not run.wait_for_nvda():
		return
	stage = Path(__file__).resolve().parents[1]
	server = subprocess.Popen(
		[
			str(stage / "tools" / "ffmpeg.exe"),
			*("-v", "error", "-re", "-stream_loop", "-1"),
			*("-i", str(stage / "fixtures" / "stream.flv")),
			*("-c", "copy", "-f", "flv", "-listen", "1", "http://127.0.0.1:8080/live.flv"),
		],
		creationflags=0x08000000,
	)
	try:
		if open_dialog(run, "dialog opens"):
			for _page in range(3):
				press("control+tab")
				time.sleep(0.3)
			run.press_and_hear(
				"control+tab",
				r"^Start recording when connected check box\s+not checked",
				"live recordings page",
			)
			tab_to(run, r"^Format combo box\s+MP4 \(720p\)", "format", limit=1)
			tab_to(run, r"^Recordings folder edit .*recordings", "recordings folder", limit=1)
			tab_to(run, r"^Browse\.\.\. button", "browse button", limit=1)
			press("escape")
			time.sleep(1)
		run.press_and_hear(
			"nvda+shift+control+e", r"^Not connected to a live$", "the command needs a connection"
		)
		run.press_and_hear("nvda+control+shift+t", r"^TikTok Live Reader On$", "switching on")
		run.hear(r"^Connected to user: host$", "connected")
		run.press_and_hear("nvda+shift+control+e", r"Recording needs FFmpeg", "asks to install FFmpeg")
		check_centered(run, "TikTok Live Reader", "the question in the middle of the screen")
		run.mark = len(run.log.speech())
		press("enter")
		run.hear(r"^Downloading FFmpeg dialog", "the progress dialog", timeout=30)
		check_centered(run, "Downloading FFmpeg", "the progress dialog in the middle of the screen")
		run.hear(r"^FFmpeg is installed$", "FFmpeg installed", timeout=240)
		run.hear(r"^Recording started$", "recording started", timeout=30)
		time.sleep(6)
		run.press_and_hear("nvda+shift+control+e", r"^Recording stopped$", "recording stopped")
		recordings = sorted((run.texts.parent / "recordings").glob("*.mp4"))
		sizes = [(path.name, path.stat().st_size) for path in recordings]
		run.check("one recording", len(recordings) == 1 and sizes[0][1] > 10000, repr(sizes))
		time.sleep(7)
		said = run.since_mark()
		run.check("nothing newer to offer", not any("newer version" in text for text in said), repr(said))
		run.press_and_hear("nvda+control+shift+t", r"^TikTok Live Reader Off$", "switching off")
	finally:
		server.kill()
	run.end_stream()


NEWER_FFMPEG = r"A newer version of FFmpeg is available for recording, about \d+ MB\. Install it now\?"


def recorded(run, count, name):
	recordings = sorted((run.texts.parent / "recordings").glob("*.mp4"))
	sizes = [(path.name, path.stat().st_size) for path in recordings]
	run.check(name, len(sizes) == count and all(size > 10000 for _name, size in sizes), repr(sizes))


def newer_ffmpeg(run, serve):
	"""The question about a newer FFmpeg, once after a recording: declined, not asked
	again; accepted while the old one records, it is replaced and that goes on; left open
	as NVDA closes."""
	folder = run.texts.parent / "config" / "tiktokLiveReader-ffmpeg"
	old = (folder / "ffmpeg.exe").stat().st_size
	stopped = time.monotonic()
	run.hear(NEWER_FFMPEG, "offers the newer FFmpeg", timeout=15)
	waited = time.monotonic() - stopped
	run.check("the question leaves time for what was said before it", waited > 3, f"{waited:.1f} s")
	check_centered(run, "TikTok Live Reader", "the question in the middle of the screen")
	press("escape")
	time.sleep(4)  # Noted 2 s later.
	run.check("declined", (folder / "declined.txt").is_file())
	serve()
	run.press_and_hear("nvda+shift+control+e", r"^Recording started$", "records with the old one", timeout=30)
	time.sleep(3)
	run.press_and_hear("nvda+shift+control+e", r"^Recording stopped$", "recording stopped")
	time.sleep(8)
	said = run.since_mark()
	run.check("not asked again", not any(re.search(NEWER_FFMPEG, text) for text in said), repr(said))
	recorded(run, 2, "two recordings")

	(folder / "declined.txt").unlink()
	serve()
	run.press_and_hear("nvda+shift+control+e", r"^Recording started$", "recording started", timeout=30)
	time.sleep(3)
	run.press_and_hear("nvda+shift+control+e", r"^Recording stopped$", "recording stopped")
	run.hear(NEWER_FFMPEG, "offers it for the next version", timeout=15)
	run.mark = len(run.log.speech())
	press("enter")
	run.hear(r"^Downloading FFmpeg dialog", "the progress dialog", timeout=30)
	press("escape")
	time.sleep(5)
	said = run.since_mark()
	run.check(
		"canceled, the old one stays",
		"FFmpeg is installed" not in said and (folder / "ffmpeg.exe").stat().st_size == old,
		repr(said),
	)
	serve()
	run.press_and_hear("nvda+shift+control+e", r"^Recording started$", "recording started", timeout=30)
	time.sleep(3)
	run.press_and_hear("nvda+shift+control+e", r"^Recording stopped$", "recording stopped")
	run.hear(NEWER_FFMPEG, "offered again after a canceled download", timeout=15)
	serve()
	run.press_and_hear(
		"nvda+shift+control+e", r"^Recording started$", "records with the question open", timeout=30
	)
	run.mark = len(run.log.speech())
	press("enter")
	run.hear(r"^Downloading FFmpeg dialog", "the progress dialog", timeout=30)
	run.hear(r"^FFmpeg is installed$", "the newer FFmpeg installed", timeout=240)
	time.sleep(3)
	said = run.since_mark()
	run.check("the recording went on", "Recording stopped" not in said, repr(said))
	run.press_and_hear("nvda+shift+control+e", r"^Recording stopped$", "recording stopped")
	new = (folder / "ffmpeg.exe").stat().st_size
	version = (folder / "version.txt").read_text(encoding="utf-8")
	run.check("the newer one is in place", new != old and bool(version), f"{version}: {old}, now {new} bytes")
	serve()
	run.press_and_hear("nvda+shift+control+e", r"^Recording started$", "records with the newer", timeout=30)
	time.sleep(3)
	run.press_and_hear("nvda+shift+control+e", r"^Recording stopped$", "recording stopped")
	time.sleep(8)
	said = run.since_mark()
	run.check("nothing more to offer", not any(re.search(NEWER_FFMPEG, text) for text in said), repr(said))
	recorded(run, 6, "six recordings")

	# Left open: NVDA answers it with "No" as it closes, which must not count (the agent looks).
	(folder / "version.txt").write_text("9.0", encoding="utf-8")
	serve()
	run.press_and_hear("nvda+shift+control+e", r"^Recording started$", "recording started", timeout=30)
	time.sleep(3)
	run.press_and_hear("nvda+shift+control+e", r"^Recording stopped$", "recording stopped")
	run.hear(NEWER_FFMPEG, "the question left open", timeout=15)


def scenario_recording_installed(run):
	"""Recording with FFmpeg already installed (no dialog): starts, stops, a file; then
	the newer FFmpeg is offered."""
	if not run.wait_for_nvda():
		return
	stage = Path(__file__).resolve().parents[1]
	servers = []

	def serve():
		"""A server for the next recording: each serves one."""
		for server in servers:
			server.kill()
			server.wait()
		servers[:] = [
			subprocess.Popen(
				[
					str(stage / "tools" / "ffmpeg.exe"),
					*("-v", "error", "-re", "-stream_loop", "-1"),
					*("-i", str(stage / "fixtures" / "stream.flv")),
					*("-c", "copy", "-f", "flv", "-listen", "1", "http://127.0.0.1:8080/live.flv"),
				],
				creationflags=0x08000000,
			)
		]
		time.sleep(1)

	serve()
	try:
		run.press_and_hear("nvda+control+shift+t", r"^TikTok Live Reader On$", "switching on")
		run.hear(r"^Connected to user: host$", "connected")
		run.press_and_hear("nvda+shift+control+e", r"^Recording started$", "recording started", timeout=30)
		time.sleep(6)
		# The internet gone for longer than the tries of the settings take (F90).
		run.mark = len(run.log.speech())
		run.end_stream("lost")
		run.hear(r"^Attempting to connect\.\.\.$", "the connection lost")
		time.sleep(9)
		run.end_stream("hold")
		run.hear(r"^Connected to user: host$", "connected again", timeout=30)
		said = run.since_mark()
		run.check("trying again is said once", said.count("Attempting to connect...") == 1, repr(said))
		run.check(
			"the recording went on meanwhile",
			not any(re.search(r"^Recording |^Connection unsuccessful", text) for text in said),
			repr(said),
		)
		run.press_and_hear("nvda+shift+control+e", r"^Recording stopped$", "recording stopped")
		recordings = sorted((run.texts.parent / "recordings").glob("*.mp4"))
		sizes = [(path.name, path.stat().st_size) for path in recordings]
		run.check("one recording", len(recordings) == 1 and sizes[0][1] > 10000, repr(sizes))
		newer_ffmpeg(run, serve)
		run.press_and_hear("nvda+control+shift+t", r"^TikTok Live Reader Off$", "switching off")
	finally:
		for server in servers:
			server.kill()
	run.end_stream()


def clipboard_text():
	result = subprocess.run(
		["powershell", "-NoProfile", "-Command", "Get-Clipboard"],
		capture_output=True,
		text=True,
		encoding="utf-8",
		creationflags=0x08000000,
	)
	return result.stdout.strip()


def browsers():
	result = subprocess.run(
		["tasklist", "/FI", "IMAGENAME eq msedge.exe", "/FO", "CSV", "/NH"], capture_output=True, text=True
	)
	return result.stdout.count("msedge.exe")


def now():
	return time.strftime("%H:%M:%S")


def text_lines(run, name):
	try:
		return (run.texts / name).read_text(encoding="utf-8").splitlines()
	except OSError:
		return []


def stamp(line):
	return line.rsplit("  ", 1)[-1]


def viewer_menu(run, line_combo, line_pattern, who, menu=None, key="applications"):
	"""Go to a line and open its viewer menu, on Rename."""
	run.press_and_hear(line_combo, line_pattern, f"{who}'s line")
	rename = (menu or {}).get("rename", r"Rename\.\.\.")
	said = run.press_and_hear(key, rename, f"{who}'s menu opens on Rename ({key})")
	# Nothing before the first item, which would cut it (F49).
	first = run.since_mark()[:1]
	run.check(f"{who}'s menu says Rename first", bool(said) and first == [said], repr(first))
	return said


# What the menu's commands said until 2026-12-05, cut by the window NVDA said next (F51).
UNSAID = (
	r"Name saved",
	r"Original name restored",
	r"Always ignored",
	r"Ignored only in this live",
	r"No longer ignored",
	r"Profile link copied",
	r"Името е запазено",
	r"Оригиналното име е възстановено",
	r"Игнориран завинаги",
	r"Игнориран само в този лайф",
	r"Вече не е игнориран",
	r"Линкът към профила е копиран",
)


def press_unsaid(run, key, what):
	"""A viewer-menu command chosen: the add-on says nothing of it (F51)."""
	run.mark = len(run.log.speech())
	press(key)
	time.sleep(2)
	heard = run.since_mark()
	run.check(what, not any(re.search(p, text) for p in UNSAID for text in heard), repr(heard))


def custom_names(run):
	data = config_file(run, "tiktokLiveReader-viewers.json")
	return [entry.get("custom") for entry in (data.get("names") or {}).values()]


def config_file(run, name):
	try:
		return json.loads((run.texts.parent / "config" / name).read_text(encoding="utf-8"))
	except (OSError, ValueError):
		return {}


# What the viewer menu says, from the add-on's translations (addon/locale).
VIEWER_SAYS = {
	"en": {
		"rename": r"Rename\.\.\.",
		"restore": r"Restore original name",
		"ignore": r"Ignore\.\.\.",
		"stop ignoring": r"Stop ignoring",
		"copy": r"Copy profile link",
		"open": r"Open in browser",
		"rename dialog": r"Rename viewer",
		"rename title": "Rename viewer",
		"new name": r"New name for Alice \(@alice\)",
		"question": r"Ignore {name} only in this live or always\?",
		"only live": r"Only in this live\s+button",
		"always": r"Always\s+button",
		"stats line": r"Viewers: ",
		"nobody": r"No viewer found for this line",
	},
	"bg": {
		"rename": r"Преименуване\.\.\.",
		"restore": r"Връщане на оригиналното име",
		"ignore": r"Игнориране\.\.\.",
		"stop ignoring": r"Спиране на игнорирането",
		"copy": r"Копиране на линка към профила",
		"open": r"Отваряне в браузър",
		"rename dialog": r"Преименуване на зрител",
		"rename title": "Преименуване на зрител",
		"new name": r"Ново име за Alice \(@alice\)",
		"question": r"Да се игнорира ли {name} само в този лайф или винаги\?",
		"only live": r"Само в този лайф\s+бутон",
		"always": r"Винаги\s+бутон",
		"stats line": r"Зрители: ",
		"nobody": r"Не е намерен зрител за този ред",
	},
}


def scenario_viewers(run, language="en"):
	"""The viewer menu (Applications or Shift+F10 after a navigation key) in real
	NVDA on a replayed live: its items, renaming, ignoring in this live and always,
	the profile link copied and opened, a line about nobody, Applications after
	another key, the settings page of those ignored always, and every window in
	the middle of the screen (the browser, the settings and the question about
	clearing the files in English only)."""
	says, menu = SAYS[language], VIEWER_SAYS[language]
	# A browser an earlier run left open would be in the foreground.
	subprocess.run(["taskkill", "/IM", "msedge.exe", "/F"], capture_output=True)
	if not run.wait_for_nvda():
		return
	run.press_and_hear("nvda+control+shift+t", f"^{says['on']}$", "switching on")
	run.hear(f"^{says['connected']}$", "connected")
	time.sleep(3)

	viewer_menu(run, "control+shift+home", r"^Alice: hello  ", "Alice", menu)
	check_menu_centered(run, "the menu in the middle of the screen")
	run.press_and_hear("down", f"^{menu['ignore']}", "then Ignore")
	run.press_and_hear("down", f"^{menu['copy']}", "then Copy the profile link")
	run.press_and_hear("down", f"^{menu['open']}", "then Open in browser")
	run.press_and_hear("down", f"^{menu['rename']}", "and round to Rename")
	run.press_and_hear("enter", menu["rename dialog"], "the rename dialog")
	run.hear(menu["new name"], "the field names Alice", timeout=3)
	time.sleep(1)
	run.check("said as the field opens", True, repr(run.since_mark()))
	check_centered(run, menu["rename title"], "the rename dialog in the middle of the screen")
	time.sleep(0.5)
	# The name is chosen, so typing replaces it (F50).
	type_text("Sister")
	renamed_at = now()
	press_unsaid(run, "enter", "nothing said of the new name")
	run.check("typing replaced the name", custom_names(run) == ["Sister"], repr(custom_names(run)))
	comments = text_lines(run, "comments.txt")
	run.check(
		"her lines already written carry the new name",
		comments[:1]
		and comments[0].startswith("Sister: hello  ")
		and not any(line.startswith("Alice:") for line in comments),
		repr(comments[:4]),
	)

	viewer_menu(run, "control+shift+home", r"^Sister: hello  ", "Alice again", menu)
	run.press_and_hear("down", f"^{menu['restore']}", "Restore the original name after renaming")
	press("escape")
	time.sleep(1)

	viewer_menu(run, "control+shift+down", r"^Bob: hi there  ", "Bob", menu)
	run.press_and_hear("down", f"^{menu['ignore']}", "Bob's Ignore")
	run.press_and_hear("enter", menu["question"].format(name="Bob"), "the question for Bob")
	run.hear(menu["only live"], "on Only in this live", timeout=3)
	check_centered(run, "TikTok Live Reader", "the question in the middle of the screen")
	ignored_at = now()
	press_unsaid(run, "enter", "nothing said of ignoring Bob")

	viewer_menu(run, "control+shift+down", r"^Carol: hey  ", "Carol", menu, key="shift+f10")
	run.press_and_hear("down", f"^{menu['ignore']}", "Carol's Ignore")
	run.press_and_hear("enter", menu["question"].format(name="Carol"), "the question for Carol")
	run.press_and_hear("tab", f"^{menu['always']}", "the Always button")
	always_at = now()
	press_unsaid(run, "enter", "nothing said of ignoring Carol")

	viewer_menu(run, "control+shift+up", r"^Bob: hi there  ", "Bob again", menu)
	run.press_and_hear("down", f"^{menu['stop ignoring']}", "Stop ignoring for Bob")
	press("escape")
	time.sleep(1)

	# Renamed, Alice's menu has Restore original name second.
	viewer_menu(run, "control+shift+home", r"^Sister: hello  ", "Alice for the link", menu)
	for _item in range(2):
		press("down")
		time.sleep(0.3)
	run.press_and_hear("down", f"^{menu['copy']}", "Copy the profile link")
	press_unsaid(run, "enter", "nothing said of the copied link")
	copied = clipboard_text()
	run.check("the clipboard holds the link", copied == "https://www.tiktok.com/@alice", repr(copied))

	if language == "en":
		before = browsers()
		viewer_menu(run, "control+shift+home", r"^Sister: hello  ", "Alice for the browser", menu)
		for _item in range(3):
			press("down")
			time.sleep(0.3)
		run.press_and_hear("down", f"^{menu['open']}", "Open in browser")
		press("enter")
		started = time.monotonic()
		while browsers() <= before and time.monotonic() - started < 20:
			time.sleep(0.5)
		run.check("the browser opens", browsers() > before, f"{time.monotonic() - started:.1f} s")
		time.sleep(3)
		subprocess.run(["taskkill", "/IM", "msedge.exe", "/F"], capture_output=True)
		time.sleep(2)

	run.press_and_hear("control+shift+home", r"^Sister: hello  ", "Alice's line before another key")
	press("nvda+t")
	time.sleep(1)
	run.mark = len(run.log.speech())
	press("applications")
	# Explorer may take seconds to open its menu.
	started = time.monotonic()
	while not run.since_mark() and time.monotonic() - started < 10:
		time.sleep(0.2)
	time.sleep(2)
	heard = run.since_mark()
	run.check(
		"after another key Applications opens the program's menu",
		bool(heard) and not any(re.search(menu["rename"], text) for text in heard),
		repr(heard),
	)
	press("escape")
	time.sleep(1)

	for _file in range(7):
		press("control+shift+right")
		time.sleep(0.3)
	run.press_and_hear("control+shift+home", f"^{menu['stats line']}", "a line of the stats")
	run.press_and_hear("applications", f"^{menu['nobody']}$", "a line about nobody")
	for _file in range(7):
		press("control+shift+left")
		time.sleep(0.3)

	started = time.monotonic()
	while time.monotonic() - started < 200:
		if any(line.startswith("Sister: alice 50  ") for line in text_lines(run, "comments.txt")):
			break
		time.sleep(1)
	run.check("the live's last comment written", time.monotonic() - started < 200)
	time.sleep(1)
	comments = text_lines(run, "comments.txt")
	late = [line for line in comments if stamp(line) > renamed_at]
	run.check(
		"Alice's later comments carry her new name",
		any(line.startswith("Sister: alice") for line in late)
		and not any(line.startswith("Alice:") for line in comments),
		repr(late[:6]),
	)
	bob_late = [line for line in comments if line.startswith("Bob:") and stamp(line) > ignored_at]
	carol_late = [line for line in comments if line.startswith("Carol:") and stamp(line) > always_at]
	run.check("nothing of Bob after he was ignored", not bob_late, repr(bob_late[:5]))
	run.check("nothing of Carol after she was ignored", not carol_late, repr(carol_late[:5]))
	if language == "en":
		run.press_and_hear("nvda+control+shift+r", r"Are you sure", "the question about clearing the files")
		check_centered(run, "TikTok Live Reader", "that question in the middle of the screen")
		press("escape")
		time.sleep(1)
	run.press_and_hear("nvda+control+shift+t", f"^{says['off']}$", "switching off")

	if language == "en" and open_dialog(run, "the settings"):
		check_centered(run, "TikTok Live Reader Settings", "the settings in the middle of the screen")
		tab_to(run, r"^Browse\.\.\.\s+button", "the text files' Browse button", limit=2)
		press("space")
		time.sleep(1.5)
		check_centered(run, "Select text files destination", "its folder dialog in the middle", timeout=8)
		time.sleep(1.5)
		press("escape")
		time.sleep(1)
		for _page in range(4):
			press("control+tab")
			time.sleep(0.3)
		tab_to(run, r"^Browse\.\.\.\s+button", "the recordings' Browse button", limit=3)
		press("space")
		time.sleep(1.5)
		check_centered(run, "Select recordings folder", "its folder dialog in the middle", timeout=8)
		time.sleep(1.5)
		press("escape")
		time.sleep(1)
		run.press_and_hear("control+tab", r"^Renamed\s+list", "the Viewers page, on those renamed")
		run.hear(r"Sister \(Alice, @alice\)", "Sister in it with her name on TikTok", timeout=3)
		rename_in_settings(run, "Big sister")
		run.press_and_hear("shift+tab", r"Big sister \(Alice, @alice\)", "the list has her new name")
		tab_to(run, r"^Restore original name\s+button", "the Restore button", limit=2)
		run.press_and_hear("space", r"No viewers in the list", "restored, the list says it is empty")
		run.press_and_hear("tab", r"^Ignored\s+list", "the list of those ignored, the buttons off")
		run.hear(r"Carol \(@carol\)", "Carol in it", timeout=3)
		run.press_and_hear("tab", r"^Remove\s+button", "the Remove button")
		run.press_and_hear("space", r"^No viewers in the list", "the list says it is empty")
		press("escape")
		time.sleep(1.5)
		data = config_file(run, "tiktokLiveReader-viewers.json")
		run.check(
			"Cancel keeps the names and those ignored",
			custom_names(run) == ["Sister"] and len(data.get("ignored") or {}) == 1,
			repr(data),
		)
	if language == "en" and open_dialog(run, "the settings again"):
		for _page in range(4):
			press("control+tab")
			time.sleep(0.3)
		run.press_and_hear("control+tab", r"^Renamed\s+list", "the Viewers page again")
		rename_in_settings(run, "Big sister")
		tab_to(run, r"^Remove\s+button", "the Remove button again", limit=4)
		run.press_and_hear("space", r"^No viewers in the list", "Carol out of the list")
		press("enter")
		time.sleep(1.5)
		data = config_file(run, "tiktokLiveReader-viewers.json")
		run.check("nobody ignored always any more", data.get("ignored") == {}, repr(data))
		run.check("OK keeps the new name", custom_names(run) == ["Big sister"], repr(custom_names(run)))
		comments = text_lines(run, "comments.txt")
		hers = [line for line in comments if re.match(r"(Alice|Sister|Big sister): ", line)]
		run.check(
			"every line of hers carries it",
			bool(hers) and all(line.startswith("Big sister: ") for line in hers),
			repr([line for line in hers if not line.startswith("Big sister: ")][:5]),
		)
		export_and_import(run)
	else:
		run.check("the new name is kept", custom_names(run) == ["Sister"], repr(custom_names(run)))
	run.end_stream()


def rename_in_settings(run, name):
	"""From the list of those renamed: Rename, a new name typed over the old, Enter."""
	run.press_and_hear("tab", r"^Rename\.\.\.\s+button", "the Rename button")
	run.press_and_hear("space", r"Rename viewer", "its rename dialog")
	run.hear(r"New name for Alice \(@alice\)", "for Alice", timeout=3)
	time.sleep(0.5)
	type_text(name)
	run.press_and_hear("enter", r"Rename\.\.\.\s+button", "back on Rename")


def file_dialog(run, title, path, expect, what):
	"""From the button on the General page: its file dialog, ``path`` typed over
	the name there, Enter, and ``expect`` heard after (the focus back on the
	button, or a message)."""
	# Not "Export settings... button", the button itself.
	run.press_and_hear("space", rf"^{title}(?!\.)", f"the {title} dialog")
	# Measured when it shows and 1.5 s later, as the folder dialogs are.
	started = time.monotonic()
	first = offset_from_center(title)
	while first is None and time.monotonic() - started < 8:
		time.sleep(0.05)
		first = offset_from_center(title)
	time.sleep(1.5)
	check_centered(run, title, f"the {title} dialog in the middle (when it showed: {first})")
	press("control+a")
	type_text(str(path))
	time.sleep(0.5)
	return run.press_and_hear("enter", expect, what)


def export_and_import(run):
	"""The settings exported to a file, a file of no settings refused, and a file of
	other settings imported: kept with OK, the viewers added to those there."""
	exported = run.texts.parent / "exported.json"
	other = run.texts.parent / "other.json"
	broken = run.texts.parent / "broken.json"
	other.write_text(
		json.dumps(
			{
				"format": "TikTok Live Reader settings",
				"version": 1,
				"settings": {
					"main": {"username": "other.host", "text_files_destination": r"Z:\Nowhere"},
					# There, but on a network (F93).
					"recording": {"folder": r"\\localhost\C$"},
					"behavior": {"retry_count": "7"},
				},
				"names": {"999": {"custom": "Guest", "name": "Gus", "handle": "gus"}},
				"ignored": {"888": {"name": "Spammer", "handle": "spam"}},
			}
		),
		encoding="utf-8",
	)
	broken.write_text("{}", encoding="utf-8")
	if not open_dialog(run, "the settings to export"):
		return
	tab_to(run, r"^Export settings\.\.\.\s+button", "the Export button", limit=10)
	file_dialog(run, "Export settings", exported, r"^Export settings\.\.\.\s+button", "back on Export")
	try:
		data = json.loads(exported.read_text(encoding="utf-8"))
	except (OSError, ValueError) as error:
		data = {"error": repr(error)}
	run.check(
		"the file holds the settings and the viewers",
		(data.get("settings") or {}).get("main", {}).get("username") == "host"
		and [entry.get("custom") for entry in (data.get("names") or {}).values()] == ["Big sister"],
		repr(data)[:600],
	)
	tab_to(run, r"^Import settings\.\.\.\s+button", "the Import button", limit=1)
	file_dialog(
		run,
		"Import settings",
		broken,
		r"No TikTok Live Reader settings were found in this file",
		"a file of no settings refused",
	)
	run.press_and_hear("enter", r"Import settings\.\.\.\s+button", "back on Import after the message")
	file_dialog(
		run, "Import settings", other, r"^Import settings\.\.\.\s+button", "back on Import with the file read"
	)
	tab_to(run, r"^OK\s+button", "the OK button", limit=4)
	press("space")
	wait_for_file(run, "the imported user name is kept", lambda text: "username = other.host" in text)
	settings_text = settings_file(run)
	run.check("the retry count too", "retry_count = 7" in settings_text, settings_text)
	run.check(
		"a folder this computer has not is left as it was",
		"Nowhere" not in settings_text and str(run.texts) in settings_text,
		settings_text,
	)
	run.check("nor one on a network", "localhost" not in settings_text, settings_text)
	data = config_file(run, "tiktokLiveReader-viewers.json")
	run.check(
		"the viewers added to those there",
		sorted(custom_names(run)) == ["Big sister", "Guest"] and list(data.get("ignored") or {}) == ["888"],
		repr(data),
	)


def scenario_viewers_live(run):
	"""The viewer menu on a real live (fixtures/live-user.txt names whose): the
	user name set in the settings, the last comment's viewer renamed, the one
	before it ignored in this live, the link copied, NVDA answering meanwhile."""
	if not run.wait_for_nvda():
		return
	user = (Path(__file__).resolve().parents[1] / "fixtures" / "live-user.txt").read_text().strip()
	if open_dialog(run, "the settings"):
		time.sleep(0.5)
		press("control+a")
		type_text(user)
		press("enter")
		wait_for_file(run, "the live's user saved", lambda text: f"username = {user}" in text)
	run.press_and_hear("nvda+control+shift+t", r"^TikTok Live Reader On$", "switching on")
	run.hear(f"^Connected to user: {re.escape(user)}$", "connected", timeout=60)
	time.sleep(45)

	said = run.press_and_hear("control+shift+end", r"\((\d+) of \1\)$", "the last comment")
	run.press_and_hear("applications", r"Rename\.\.\.", "the menu opens")
	run.press_and_hear("enter", r"Rename viewer", "the rename dialog")
	time.sleep(1)
	type_text("Renamed Viewer")
	press_unsaid(run, "enter", "nothing said of the new name")
	run.check("typing replaced the name", "Renamed Viewer" in custom_names(run), repr(custom_names(run)))
	other = run.press_and_hear("control+shift+up", r"\(\d+ of \d+\)$", "the comment before")
	run.press_and_hear("applications", r"Rename\.\.\.", "its menu")
	ignored = None
	for _item in range(3):
		item = run.press_and_hear("down", r".", "next item")
		if item and item.startswith("Ignore"):
			ignored = now()
			run.press_and_hear("enter", r"only in this live or always\?", "the question")
			press_unsaid(run, "enter", "nothing said of ignoring")
			break
		if item and item.startswith("Stop ignoring"):
			press("escape")
			break
	time.sleep(1)
	run.press_and_hear("control+shift+end", r"\(\d+ of \d+\)$", "the last comment again")
	run.press_and_hear("applications", r"Rename\.\.\.", "the menu again")
	for _item in range(3):
		item = run.press_and_hear("down", r".", "next item")
		if item and item.startswith("Copy profile link"):
			press_unsaid(run, "enter", "nothing said of the copied link")
			break
	copied = clipboard_text()
	run.check("a profile link", bool(re.match(r"^https://www\.tiktok\.com/@[\w.]+$", copied)), repr(copied))

	delays = []
	started = time.monotonic()
	while time.monotonic() - started < 90:
		time.sleep(5)
		delays.append(answer_delay(run, "nvda+t", r"Program Manager"))
	answered = [delay for delay in delays if delay is not None]
	run.check(
		"NVDA answers during the live",
		bool(delays) and len(answered) == len(delays) and max(answered) < 1,
		f"{len(answered)} of {len(delays)}, slowest {max(answered, default=0):.2f} s",
	)
	run.press_and_hear("nvda+control+shift+t", r"^TikTok Live Reader Off$", "switching off")
	time.sleep(2)

	data = config_file(run, "tiktokLiveReader-viewers.json")
	lines = config_file(run, "tiktokLiveReader-lines.json").get("lines", {})
	renamed_keys = list(data.get("names") or {})
	ignored_keys = list((data.get("live") or {}).get("ignored") or {})
	run.check("one viewer renamed", len(renamed_keys) == 1, repr(data))
	wrong, written_after = [], []
	for name in ("comments.txt", "events.txt", "likes.txt", "gifts.txt", "visitors.txt", "followers.txt"):
		for line in text_lines(run, name):
			# Key, where the name begins, the name (version 2 of the file).
			entry = lines.get(line.strip())
			key = entry[0] if isinstance(entry, list) else entry
			if key in renamed_keys and "Renamed Viewer" not in line:
				wrong.append(line)
			if ignored and key in ignored_keys and stamp(line) > ignored:
				written_after.append(line)
	run.check("every line of the renamed viewer carries the name", not wrong, repr(wrong[:5]))
	run.check("nothing of the ignored viewer later", not written_after, repr(written_after[:5]))
	known = sum(1 for line in text_lines(run, "comments.txt") if line.strip() in lines)
	run.check(
		"every comment knows its viewer",
		known == len(text_lines(run, "comments.txt")),
		f"{known} of {len(text_lines(run, 'comments.txt'))}",
	)
	run.check("what was said", True, f"{said!r}; {other!r}")
	run.end_stream()


SCENARIOS = {
	"smoke": scenario_smoke,
	"smoke-bg": lambda run: scenario_smoke(run, "bg"),
	"settings": scenario_settings,
	"conflicts": scenario_conflicts,
	"conflicts-store": scenario_conflicts,
	"stress": scenario_stress,
	"recording": scenario_recording,
	"recording-installed": scenario_recording_installed,
	"viewers": scenario_viewers,
	"viewers-bg": lambda run: scenario_viewers(run, "bg"),
	"viewers-live": scenario_viewers_live,
	"puzzle": scenario_puzzle,
	"puzzle-bg": lambda run: scenario_puzzle(run, "bg"),
	"secure": scenario_secure,
}


def main():
	scenario, log, out, texts, control = sys.argv[1:6]
	run = Run(log, out, texts, control)
	try:
		SCENARIOS[scenario](run)
	except Exception as error:
		run.check("scenario ran to the end", False, repr(error))
	finally:
		run.end_stream()
	sys.exit(run.finish())


if __name__ == "__main__":
	main()
