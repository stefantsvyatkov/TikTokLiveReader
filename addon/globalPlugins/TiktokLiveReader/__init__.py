import globalPluginHandler
import globalVars

if globalVars.appArgs.secure:
	# NVDA on the sign-in and UAC screens runs as the system user, and the settings
	# dialog opens files: nothing of the add-on is loaded there (F67).
	GlobalPlugin = globalPluginHandler.GlobalPlugin
else:
	from .globalPlugin import GlobalPlugin as GlobalPlugin
