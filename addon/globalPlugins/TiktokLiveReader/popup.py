"""Windows of the add-on that place themselves put in the middle of the screen: wx's
popup menu opens at a point, Windows' folder dialog where it likes (docs/dev/plan.md,
the viewer menu)."""

import ctypes
import os
from ctypes import wintypes

import wx

# A copy of user32 of its own, so these prototypes do not change ctypes.windll's.
_user32 = ctypes.WinDLL("user32", use_last_error=True)
_user32.GetForegroundWindow.restype = wintypes.HWND
_user32.MonitorFromWindow.restype = wintypes.HANDLE
_user32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
_user32.FindWindowExW.restype = wintypes.HWND
_user32.FindWindowExW.argtypes = [wintypes.HWND, wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR]
_user32.IsWindowVisible.argtypes = [wintypes.HWND]
_user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
_user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
_user32.SetWindowPos.argtypes = [
	wintypes.HWND,
	wintypes.HWND,
	ctypes.c_int,
	ctypes.c_int,
	ctypes.c_int,
	ctypes.c_int,
	wintypes.UINT,
]

MONITOR_DEFAULTTONEAREST = 2
SWP_NOSIZE = 0x0001
SWP_NOZORDER = 0x0004
SWP_NOACTIVATE = 0x0010
# Windows' class of menu windows.
MENU_CLASS = "#32768"


class _MonitorInfo(ctypes.Structure):
	_fields_ = [
		("cbSize", wintypes.DWORD),
		("rcMonitor", wintypes.RECT),
		("rcWork", wintypes.RECT),
		("dwFlags", wintypes.DWORD),
	]


_user32.GetMonitorInfoW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_MonitorInfo)]


def screen_center(hwnd=None):
	"""The middle of the work area of the screen ``hwnd`` (by default the window
	in the foreground) is on."""
	monitor = _user32.MonitorFromWindow(hwnd or _user32.GetForegroundWindow(), MONITOR_DEFAULTTONEAREST)
	info = _MonitorInfo(cbSize=ctypes.sizeof(_MonitorInfo))
	_user32.GetMonitorInfoW(monitor, ctypes.byref(info))
	work = info.rcWork
	return (work.left + work.right) // 2, (work.top + work.bottom) // 2


def _ours(hwnd):
	if not hwnd or not _user32.IsWindowVisible(hwnd):
		return False
	process = wintypes.DWORD()
	_user32.GetWindowThreadProcessId(hwnd, ctypes.byref(process))
	return process.value == os.getpid()


def _shown(window_class, title):
	"""A window of this process shown now, by class and title (None for any)."""
	hwnd = None
	while True:
		hwnd = _user32.FindWindowExW(None, hwnd, window_class, title)
		if not hwnd or _ours(hwnd):
			return hwnd


def _center_when_shown(window_class, title, center, tries, settle=0):
	def attempt(left, settling):
		hwnd = _shown(window_class, title)
		if hwnd:
			rect = wintypes.RECT()
			_user32.GetWindowRect(hwnd, ctypes.byref(rect))
			x = center[0] - (rect.right - rect.left) // 2
			y = center[1] - (rect.bottom - rect.top) // 2
			if (rect.left, rect.top) != (x, y):
				_user32.SetWindowPos(hwnd, None, x, y, 0, 0, SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE)
			if settling:
				wx.CallLater(50, attempt, 0, settling - 1)
		elif left:
			wx.CallLater(20, attempt, left - 1, settling)

	# wx's timers go on while a menu or a dialog of Windows has the keyboard.
	wx.CallLater(20, attempt, tries, settle)


def center_when_shown(title, center, tries=100, settle=20):
	"""Center on ``center`` the window titled ``title`` once it shows, and keep it
	there for ``settle`` times 50 ms: Windows' file dialog may still place itself
	after it shows."""
	_center_when_shown(None, title, center, tries, settle)


def center_menu_when_shown(center, tries=50):
	"""Center on ``center`` the menu about to open."""
	_center_when_shown(MENU_CLASS, None, center, tries)


_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_user32.AttachThreadInput.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]
_user32.SetForegroundWindow.argtypes = [wintypes.HWND]
_user32.IsHungAppWindow.argtypes = [wintypes.HWND]


def bring_to_front(hwnd):
	"""Make ``hwnd`` the window in the foreground. Windows lets a process take the
	foreground after input of its own, and a key NVDA keeps for itself (Applications)
	is none: NVDA without UIAccess opened a menu behind the browser, which kept the
	keyboard (docs/dev/findings.md, F48). Joined to the input of the window in the
	foreground, it may; not to one that does not answer, which NVDA would wait for."""
	foreground = _user32.GetForegroundWindow()
	if not foreground or foreground == hwnd:
		return
	theirs = _user32.GetWindowThreadProcessId(foreground, None)
	ours = _kernel32.GetCurrentThreadId()
	joined = (
		bool(theirs)
		and theirs != ours
		and not _user32.IsHungAppWindow(foreground)
		and _user32.AttachThreadInput(ours, theirs, True)
	)
	try:
		_user32.SetForegroundWindow(hwnd)
	finally:
		if joined:
			_user32.AttachThreadInput(ours, theirs, False)
