"""Exporting the settings with the viewers into a file and importing them."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from . import support

settings = support.load("settings")
transfer = support.load("transfer")

NAMES = {"101": {"custom": "Бени", "name": "БениБена Къркова", "handle": "beni.k"}}
IGNORED = {"202": {"name": "Spam", "handle": "spam.tt"}, "@bot.tt": {"name": "Bot", "handle": "bot.tt"}}


class Transfer(unittest.TestCase):
	def setUp(self):
		folder = tempfile.TemporaryDirectory()
		self.addCleanup(folder.cleanup)
		self.path = Path(folder.name) / transfer.DEFAULT_FILE_NAME

	def chosen(self):
		chosen = settings.Settings(
			username="host.tt",
			text_files_destination=r"P:\Documents\TikTok live",
			clear_on_start=False,
			retry_count=6,
			backup_sessions=True,
			volume=35,
			record_on_connect=True,
			record_quality="audio",
			recordings_folder=r"D:\Recordings",
		)
		chosen.events["visitors"] = True
		chosen.auto_speak["likes"] = False
		chosen.sounds["gifts"] = False
		return chosen

	def write_json(self, data):
		self.path.write_text(json.dumps(data), encoding="utf-8")

	def test_what_is_exported_comes_back(self):
		transfer.write(self.path, self.chosen(), NAMES, IGNORED)
		self.assertEqual(transfer.read(self.path), (self.chosen(), NAMES, IGNORED))

	def test_the_file_is_utf_8_with_the_names_as_they_are(self):
		transfer.write(self.path, self.chosen(), NAMES, IGNORED)
		self.assertIn("БениБена Къркова", self.path.read_text(encoding="utf-8"))

	def test_missing_settings_have_their_defaults(self):
		self.write_json(
			{"format": transfer.FORMAT, "version": 1, "settings": {"main": {"username": "host.tt"}}}
		)
		chosen, names, ignored = transfer.read(self.path)
		self.assertEqual(chosen, settings.Settings(username="host.tt"))
		self.assertEqual((names, ignored), ({}, {}))

	def test_numbers_out_of_range_are_brought_in(self):
		data = {"behavior": {"retry_count": "50"}, "sounds": {"volume": "-5"}}
		self.write_json({"format": transfer.FORMAT, "settings": data})
		chosen, _names, _ignored = transfer.read(self.path)
		self.assertEqual((chosen.retry_count, chosen.volume), (10, 0))

	def test_a_name_without_the_host_s_is_left_out(self):
		names = {**NAMES, "303": {"custom": "", "name": "X", "handle": "x"}, "404": "not an entry"}
		self.write_json({"format": transfer.FORMAT, "settings": {}, "names": names})
		self.assertEqual(transfer.read(self.path)[1], NAMES)

	def test_a_name_of_more_lines_becomes_one(self):
		# F74: each entry of the text files is one line.
		names = {
			"101": {"custom": "Бени\r\n от  София\u2028", "name": "Бени\nБена", "handle": "beni.k"},
			"303": {"custom": "\n", "name": "X", "handle": "x"},
		}
		ignored = {"202": {"name": "Spam\nSpam", "handle": "spam.tt"}}
		self.write_json({"format": transfer.FORMAT, "settings": {}, "names": names, "ignored": ignored})
		_chosen, names, ignored = transfer.read(self.path)
		self.assertEqual(names, {"101": {"custom": "Бени от София", "name": "Бени Бена", "handle": "beni.k"}})
		self.assertEqual(ignored, {"202": {"name": "Spam Spam", "handle": "spam.tt"}})

	def test_half_a_character_does_not_come_in(self):
		# F85: JSON may hold it, a text file cannot, and writing there stopped for good.
		names = {"101": {"custom": "Бени\ud800", "name": "\udfffX", "handle": "beni.k"}}
		self.write_json({"format": transfer.FORMAT, "settings": {}, "names": names})
		_chosen, names, _ignored = transfer.read(self.path)
		self.assertEqual(names, {"101": {"custom": "Бени?", "name": "?X", "handle": "beni.k"}})

	def test_a_folder_on_a_network_is_not_looked_for(self):
		# F93
		with mock.patch.object(Path, "is_dir", side_effect=AssertionError("looked for")):
			for folder in (
				r"\\server\share",
				"//server/share",
				r"/\server\share",
				r"\\?\UNC\server\share",
				r"\??\UNC\server\share",
			):
				self.assertFalse(transfer.is_here(folder), folder)
		self.assertTrue(transfer.is_here(str(self.path.parent)))
		self.assertFalse(transfer.is_here(str(self.path.parent / "missing")))
		# Not whole: OK would put the default folder in its place.
		self.assertFalse(transfer.is_here("C:"))
		self.assertFalse(transfer.is_here("."))

	def test_a_file_of_no_settings_is_refused(self):
		for text in ("{not json", json.dumps([1, 2]), json.dumps({"settings": {}}), ""):
			self.path.write_text(text, encoding="utf-8")
			with self.assertRaises(transfer.NotSettings, msg=text):
				transfer.read(self.path)

	def test_a_damaged_value_is_refused(self):
		self.write_json({"format": transfer.FORMAT, "settings": {"behavior": {"retry_count": "many"}}})
		with self.assertRaises(transfer.NotSettings):
			transfer.read(self.path)

	def test_a_missing_file_is_refused(self):
		with self.assertRaises(transfer.NotSettings):
			transfer.read(self.path.with_name("missing.json"))

	def test_written_with_a_byte_order_mark_it_is_read(self):
		transfer.write(self.path, self.chosen(), NAMES, IGNORED)
		text = self.path.read_text(encoding="utf-8")
		self.path.write_text(text, encoding="utf-8-sig")
		self.assertEqual(transfer.read(self.path)[0], self.chosen())
