"""Writes, once NVDA runs, whether it is in secure mode, the global plugins there
are and the add-on's modules loaded, into the file %TIKTOK_SECURE_PROBE%."""

import json
import os
import sys
from pathlib import Path

import globalPluginHandler
import globalVars
import wx


class GlobalPlugin(globalPluginHandler.GlobalPlugin):
	def __init__(self):
		super().__init__()
		wx.CallLater(5000, self.report)

	def report(self):
		found = {
			"secure": globalVars.appArgs.secure,
			"plugins": sorted(type(plugin).__module__ for plugin in globalPluginHandler.runningPlugins),
			"modules": sorted(name for name in sys.modules if "TiktokLiveReader" in name),
		}
		Path(os.environ["TIKTOK_SECURE_PROBE"]).write_text(json.dumps(found), encoding="utf-8")
