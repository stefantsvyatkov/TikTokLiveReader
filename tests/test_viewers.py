"""The viewer menu: who each line is about, renaming, ignoring, the profile."""

import json
import threading
import time
import types
import unittest
from unittest import mock

from . import feed as f
from . import support
from .test_plugin import Gesture, PluginTest, make_plugin

viewers = support.load("viewers")
events = support.load("events")
G = support.load("globalPlugin")
alice, bob = f.user("Alice", "alice.tt"), f.user("Bob", "bob.tt")
dave = f.user("Dave", "dave.tt")
# Another viewer named as Alice is.
other_alice = f.user("Alice", "alice.two")
EVERY_EVENT = {"events": {"visitors": True}}


def person(user):
	return events.Person(True, user.id, user.nickname, user.nickname, user.display_id)


def viewer(person):
	return viewers.Viewer(str(person.id), person.nickname, person.display_id)


def logged(result, name):
	return f.without_times(result.files[name])


def forget_viewers():
	for path in (viewers.PATH, viewers.LINES_PATH):
		if path.exists():
			path.unlink()
	viewers.load()
	viewers.connecting("host")


def every_event(who):
	return (
		f.comment(who, "hi"),
		f.gift(who, "Rose", 5, 1),
		f.like(who, 3, 3),
		f.follow(who),
		f.share(who),
		f.join(who),
		f.fan_club_join(who, 7),
	)


class ViewerTest(unittest.TestCase):
	def setUp(self):
		forget_viewers()
		self.addCleanup(forget_viewers)


class LinesKnowTheirViewer(ViewerTest):
	def test_every_line_about_someone_names_them(self):
		r = f.run_session(*every_event(alice), *every_event(bob), settings=EVERY_EVENT)
		for name, lines in r.files.items():
			if name in ("stats.txt", "requests.txt"):
				continue
			self.assertTrue(lines, name)
			for line in lines:
				about = alice if "Alice" in line else bob
				self.assertEqual(viewers.for_line(line), viewer(about), (name, line))

	def test_stats_lines_name_nobody(self):
		r = f.run_session(f.comment(alice, "hi"))
		for line in r.files["stats.txt"]:
			self.assertIsNone(viewers.for_line(line))

	def test_two_viewers_with_one_name_stay_apart(self):
		r = f.run_session(f.comment(alice, "hi"), f.comment(other_alice, "hello"))
		first, second = r.files["comments.txt"]
		self.assertEqual(viewers.for_line(first).handle, "alice.tt")
		self.assertEqual(viewers.for_line(second).handle, "alice.two")

	def test_a_guest_request_names_its_viewer(self):
		r = f.run_session(f.comment(alice, "hi"), f.applicant_queue(bob), f.applicant_queue(bob, alice))
		self.assertEqual(logged(r, "requests.txt"), ["Alice"])
		self.assertEqual(viewers.for_line(r.files["requests.txt"][0]), viewer(alice))

	def test_an_applicant_named_later_is_known_by_their_handle(self):
		r = f.run_session(
			f.applicant_queue(alice), f.named_queue(alice, dave), f.applicant_queue(alice, dave)
		)
		self.assertEqual(viewers.for_line(r.files["requests.txt"][0]), viewer(dave))

	def test_lines_are_known_after_nvda_starts_again(self):
		off = {"behavior": {"clear_on_start": False}}
		r = f.run_session(f.comment(alice, "hi"), settings=off)
		viewers.load()
		self.assertEqual(viewers.for_line(r.files["comments.txt"][0]), viewer(alice))

	def test_lines_cleared_on_start_are_forgotten(self):
		first = f.run_session(f.comment(alice, "one"))
		f.run_session(f.comment(bob, "two"), log_dir=first.log_dir)
		self.assertIsNone(viewers.for_line(first.files["comments.txt"][0]))


class Renaming(ViewerTest):
	def test_a_renamed_viewer_is_called_so_everywhere(self):
		viewers.rename(viewer(alice), "Sister")
		r = f.run_session(*every_event(alice), f.comment(bob, "hi"), settings=EVERY_EVENT)
		self.assertEqual(logged(r, "comments.txt"), ["Sister: hi", "Bob: hi"])
		self.assertEqual(logged(r, "gifts.txt"), ["Sister: 1 Rose"])
		self.assertEqual(logged(r, "likes.txt"), ["Sister: 3 likes"])
		self.assertEqual(logged(r, "followers.txt"), ["Sister"])
		self.assertEqual(logged(r, "shares.txt"), ["Sister shared the live"])
		self.assertEqual(logged(r, "visitors.txt"), ["Sister"])
		self.assertIn("Sister became fan number 7", logged(r, "events.txt"))
		self.assertEqual(r.files["top gifters.txt"], ["Sister: 5 diamonds"])
		self.assertEqual(r.files["top likes.txt"], ["Sister: 3"])
		self.assertIn("Sister: hi", r.speech)
		self.assertFalse([text for text in r.speech if "Alice" in text])

	def test_the_name_is_kept_for_later_lives(self):
		viewers.rename(viewer(alice), "Sister")
		viewers.load()
		r = f.run_session(f.comment(alice, "hi"))
		self.assertEqual(logged(r, "comments.txt"), ["Sister: hi"])

	def test_only_that_viewer_is_renamed(self):
		viewers.rename(viewer(alice), "Sister")
		r = f.run_session(f.comment(alice, "hi"), f.comment(other_alice, "hi"))
		self.assertEqual(logged(r, "comments.txt"), ["Sister: hi", "Alice: hi"])

	def test_a_top_list_keeps_only_its_lines_of_now(self):
		# F88: each count of before stayed, and pushed the oldest comments' lines out.
		viewers.forget_lines()
		f.run_session(f.comment(alice, "hi"), f.gift(alice, "Rose", 5, 1), f.gift(alice, "Rose", 5, 1))
		f.pipeline.write_top_files()
		for _gift in range(3):
			f.pipeline.handle(events.Gift(0, person(alice), False, 1, "Rose", 5))
			f.pipeline.write_top_files()
		top = [line for line in viewers._lines if line.endswith(" diamonds")]
		self.assertEqual(len(top), 1, top)
		self.assertEqual(viewers.for_line(top[0]), viewer(alice))
		with mock.patch.object(viewers, "MAX_LINES", len(viewers._lines)):
			first = next(iter(viewers._lines))
			f.pipeline.top_gifters[viewer(alice).key] += 5
			f.pipeline.write_top_files()
			self.assertIn(first, viewers._lines)

	def test_the_original_name_comes_back(self):
		viewers.rename(viewer(alice), "Sister")
		viewers.restore_name(viewer(alice))
		r = f.run_session(f.comment(alice, "hi"))
		self.assertEqual(logged(r, "comments.txt"), ["Alice: hi"])

	def test_the_renamed_viewer_s_lines_name_them(self):
		viewers.rename(viewer(alice), "Sister")
		r = f.run_session(f.comment(alice, "hi"))
		about = viewers.for_line(r.files["comments.txt"][0])
		self.assertEqual(about, viewer(alice))
		self.assertEqual(viewers.custom_name(about.key), "Sister")

	def test_a_requester_known_by_id_has_their_new_name(self):
		viewers.rename(viewer(alice), "Sister")
		r = f.run_session(f.comment(alice, "hi"), f.applicant_queue(bob), f.applicant_queue(bob, alice))
		self.assertEqual(logged(r, "requests.txt"), ["Sister"])

	def test_a_request_known_by_id_does_not_lose_the_original_name(self):
		# F86: the new name was remembered as theirs, and restoring brought it back.
		queues = f.applicant_queue(bob), f.applicant_queue(bob, alice)
		for frames in ((f.comment(alice, "hi"), *queues), queues):
			with self.subTest(seen_before=len(frames) == 3):
				forget_viewers()
				f.pipeline._known_users.clear()
				f.pipeline._known_handles.clear()
				viewers.rename(viewer(alice), "Sister")
				r = f.run_session(*frames)
				self.assertEqual(logged(r, "requests.txt"), ["Sister"])
				self.assertEqual(viewers.for_line(r.files["requests.txt"][0]), viewer(alice))
				viewers.restore_name(viewer(alice))
				self.assertEqual(now(r, "requests.txt"), ["Alice"])


def now(result, name):
	"""A text file as it is now, after the session, without its times."""
	path = result.log_dir / name
	return f.without_times(path.read_text(encoding="utf-8").splitlines())


class RenamingWrittenLines(ViewerTest):
	def test_the_lines_already_written_name_them_anew(self):
		r = f.run_session(*every_event(alice), f.comment(bob, "hi Alice"), settings=EVERY_EVENT)
		viewers.rename(viewer(alice), "Sister")
		self.assertEqual(now(r, "comments.txt"), ["Sister: hi", "Bob: hi Alice"])
		self.assertEqual(now(r, "gifts.txt"), ["Sister: 1 Rose"])
		self.assertEqual(now(r, "likes.txt"), ["Sister: 3 likes"])
		self.assertEqual(now(r, "followers.txt"), ["Sister"])
		self.assertEqual(now(r, "shares.txt"), ["Sister shared the live"])
		self.assertEqual(now(r, "visitors.txt"), ["Sister"])
		self.assertEqual(now(r, "top gifters.txt"), ["Sister: 5 diamonds"])
		self.assertEqual(now(r, "top likes.txt"), ["Sister: 3"])
		self.assertEqual(
			now(r, "events.txt"),
			[
				"Sister: hi",
				"Gift: Sister: 1 Rose",
				"New follower: Sister",
				"Sister shared the live",
				"Sister joined",
				"Sister became fan number 7",
				"Bob: hi Alice",
				"Sister: 3 likes",
			],
		)

	def late(self, person, line, shown):
		"""A line the connection formatted before a rename and wrote after it."""
		store = support.load("store")
		events = support.load("events")
		store.append(store.COMMENTS, line)
		who = events.Person(
			present=True,
			user_id=person.id,
			nick_name=person.nickname,
			nickname=person.nickname,
			unique_id=person.display_id,
		)
		viewers.note(line, who, person.nickname, shown, 0)

	def test_a_line_written_as_the_viewer_is_renamed_gets_the_new_name(self):
		# The sandbox, 2026-12-12: "Alice: alice 2" left among Sister's lines.
		r = f.run_session(f.comment(alice, "hi"))
		viewers.rename(viewer(alice), "Sister")
		self.late(alice, "Alice: late  10:00:00", "Alice")
		self.assertEqual(now(r, "comments.txt"), ["Sister: hi", "Sister: late"])

	def test_and_the_original_name_as_it_comes_back(self):
		r = f.run_session(f.comment(alice, "hi"))
		viewers.rename(viewer(alice), "Sister")
		viewers.restore_name(viewer(alice))
		self.late(alice, "Sister: late  10:00:00", "Sister")
		self.assertEqual(now(r, "comments.txt"), ["Alice: hi", "Alice: late"])

	def test_a_name_never_replaced_is_left_as_written(self):
		r = f.run_session(f.comment(bob, "hi"))
		self.late(bob, "Bobby: late  10:00:00", "Bobby")
		self.assertEqual(now(r, "comments.txt"), ["Bob: hi", "Bobby: late"])

	def test_the_renamed_lines_still_name_their_viewer(self):
		r = f.run_session(f.comment(alice, "hi"))
		viewers.rename(viewer(alice), "Sister")
		line = (r.log_dir / "comments.txt").read_text(encoding="utf-8").splitlines()[0]
		self.assertEqual(viewers.for_line(line), viewer(alice))
		viewers.rename(viewer(alice), "Little sister")
		self.assertEqual(now(r, "comments.txt"), ["Little sister: hi"])

	def test_the_original_name_comes_back_in_them(self):
		r = f.run_session(f.comment(alice, "hi"), f.gift(alice, "Rose", 5, 1), settings=EVERY_EVENT)
		viewers.rename(viewer(alice), "Sister")
		viewers.restore_name(viewer(alice))
		self.assertEqual(now(r, "comments.txt"), ["Alice: hi"])
		self.assertEqual(now(r, "events.txt"), ["Alice: hi", "Gift: Alice: 1 Rose"])

	def test_lines_written_under_a_name_are_named_anew(self):
		viewers.rename(viewer(alice), "Sister")
		r = f.run_session(f.comment(alice, "hi"))
		viewers.rename(viewer(alice), "Little sister")
		self.assertEqual(now(r, "comments.txt"), ["Little sister: hi"])
		viewers.restore_name(viewer(alice))
		self.assertEqual(now(r, "comments.txt"), ["Alice: hi"])

	def test_only_where_the_line_names_them(self):
		gift = f.user("Gift", "gift.tt")
		r = f.run_session(f.gift(gift, "Rose", 5, 1), f.comment(gift, "Gift for Gift"), settings=EVERY_EVENT)
		viewers.rename(viewer(gift), "Bo")
		self.assertEqual(now(r, "events.txt"), ["Gift: Bo: 1 Rose", "Bo: Gift for Gift"])

	def test_a_translation_may_put_the_name_anywhere(self):
		pipeline = support.load("pipeline")
		self.assertEqual(
			pipeline._with_name("Fan {number}: {name}!", "Bo", number=12), ("Fan 12: Bo!", len("Fan 12: "))
		)

	def test_lines_known_after_nvda_starts_again_are_named_anew(self):
		off = {"behavior": {"clear_on_start": False}}
		r = f.run_session(f.comment(alice, "hi"), settings=off)
		viewers.load()
		viewers.rename(viewer(alice), "Sister")
		self.assertEqual(now(r, "comments.txt"), ["Sister: hi"])

	def test_lines_of_the_first_lines_file_stay_as_they_are(self):
		off = {"behavior": {"clear_on_start": False}}
		r = f.run_session(f.comment(alice, "hi"), settings=off)
		data = json.loads(viewers.LINES_PATH.read_text(encoding="utf-8"))
		data["version"] = 1
		data["lines"] = {line: entry[0] for line, entry in data["lines"].items()}
		viewers.LINES_PATH.write_text(json.dumps(data), encoding="utf-8")
		viewers.load()
		line = (r.log_dir / "comments.txt").read_text(encoding="utf-8").splitlines()[0]
		self.assertEqual(viewers.for_line(line), viewer(alice))
		viewers.rename(viewer(alice), "Sister")
		self.assertEqual(now(r, "comments.txt"), ["Alice: hi"])

	def test_the_settings_dialog_s_names_rename_and_restore(self):
		viewers.rename(viewer(bob), "Brother")
		r = f.run_session(f.comment(alice, "hi"), f.comment(bob, "hello"), f.comment(dave, "hey"))
		viewers.rename(viewer(dave), "Uncle")
		chosen = viewers.names()
		chosen[viewer(alice).key] = {"custom": "Sister", "name": "Alice", "handle": "alice.tt"}
		del chosen[viewer(bob).key]
		viewers.set_names(chosen)
		self.assertEqual(now(r, "comments.txt"), ["Sister: hi", "Bob: hello", "Uncle: hey"])
		self.assertEqual(set(viewers.names()), {viewer(alice).key, viewer(dave).key})

	def test_a_renamed_visitor_coming_again_is_no_new_visitor(self):
		renamed = f.user("Alice in pink", "alice.tt", user_id=alice.id)
		r = f.run_session(f.join(alice), f.join(renamed), settings=EVERY_EVENT)
		self.assertEqual(logged(r, "visitors.txt"), ["Alice"])
		self.assertEqual(r.stats["total_viewers"], 1)

	def test_a_rename_after_the_live_is_known_after_nvda_starts_again(self):
		off = {"behavior": {"clear_on_start": False}}
		r = f.run_session(f.comment(alice, "hi"), settings=off)
		viewers.set_names({viewer(alice).key: {"custom": "Sister", "name": "Alice", "handle": "alice.tt"}})
		viewers.load()
		(line,) = (r.log_dir / "comments.txt").read_text(encoding="utf-8").splitlines()
		self.assertTrue(line.startswith("Sister: hi"))
		self.assertEqual(viewers.for_line(line).key, viewer(alice).key)

	def test_a_line_in_a_file_out_of_reach_keeps_its_viewer(self):
		off = {"behavior": {"clear_on_start": False}}
		r = f.run_session(f.comment(alice, "hi"), settings=off)
		(line,) = r.files["comments.txt"]
		viewers.store.forget()
		away = r.log_dir.with_name(r.log_dir.name + " away")
		r.log_dir.rename(away)
		viewers.set_names({viewer(alice).key: {"custom": "Sister", "name": "Alice", "handle": "alice.tt"}})
		away.rename(r.log_dir)
		viewers.load()
		self.assertEqual(viewers.for_line(line).key, viewer(alice).key)
		# The next name reaches it.
		viewers.rename(viewers.for_line(line), "Sis")
		self.assertTrue(store_lines(r)[0].startswith("Sis: hi"), store_lines(r))
		self.assertEqual(viewers.for_line(store_lines(r)[0]).key, viewer(alice).key)


def store_lines(result):
	return (result.log_dir / "comments.txt").read_text(encoding="utf-8").splitlines()


class SavingFromTwoThreads(ViewerTest):
	def test_the_newest_is_kept(self):
		def write_slowly(path, text, write=viewers.settings.replace_file):
			if "Older" in text and "Newer" not in text:
				time.sleep(0.3)
			write(path, text)

		people = [viewers.Viewer(name, name, name.lower()) for name in ("Older", "Newer")]
		with mock.patch.object(viewers.settings, "replace_file", write_slowly):
			first = threading.Thread(target=viewers.ignore, args=(people[0], True))
			first.start()
			time.sleep(0.1)
			viewers.ignore(people[1], True)
			first.join()
		viewers.load()
		self.assertEqual({person.name for person in viewers.always_ignored()}, {"Older", "Newer"})


class IgnoringInThisLive(ViewerTest):
	def test_nothing_of_the_viewer_is_written_said_or_played(self):
		viewers.ignore(viewer(alice), always=False)
		settings = {**EVERY_EVENT, "sounds": {"play_sounds": True}}
		r = f.run_session(*every_event(alice), f.comment(bob, "hi"), settings=settings)
		for name, lines in r.files.items():
			self.assertFalse([line for line in lines if "Alice" in line], name)
		self.assertEqual(logged(r, "comments.txt"), ["Bob: hi"])
		self.assertEqual(r.speech, ["Bob: hi"])
		self.assertEqual(r.sounds, [("comments", True)])

	def test_the_viewer_still_counts_in_the_stats(self):
		viewers.ignore(viewer(alice), always=False)
		r = f.run_session(*every_event(alice))
		stats = r.stats
		self.assertEqual(
			(
				stats["total_comments"],
				stats["total_diamonds"],
				stats["total_gifts"],
				stats["total_followers"],
				stats["total_shares"],
				stats["total_viewers"],
				stats["total_likes"],
			),
			(1, 5, 1, 1, 1, 1, 3),
		)

	def test_the_viewer_is_ignored_until_the_next_live(self):
		viewers.ignore(viewer(alice), always=False)
		r = f.run_session(f.comment(alice, "hi"), end="error")
		self.assertEqual(r.callbacks, ["connected", "fail"])
		r = f.run_session(
			f.comment(alice, "hi"), f.like(alice, 3, 3), f.gift(alice, "Rose", 5), f.live_ended()
		)
		self.assertEqual(r.callbacks, ["connected", "live_end"])
		self.assertEqual((logged(r, "likes.txt"), r.files["top gifters.txt"]), ([], []))
		self.assertTrue(viewers.ignored(viewer(alice).key))
		r = f.run_session(f.comment(alice, "next live"))
		self.assertEqual(logged(r, "comments.txt"), ["Alice: next live"])
		self.assertFalse(viewers.ignored(viewer(alice).key))

	def test_another_user_s_live_is_another_live(self):
		viewers.ignore(viewer(alice), always=False)
		viewers.connecting("someone.else")
		self.assertFalse(viewers.ignored(viewer(alice).key))

	def test_a_live_started_at_another_time_is_another_live(self):
		viewers.live_started(1000)
		viewers.ignore(viewer(alice), always=False)
		viewers.live_started(1000)
		self.assertTrue(viewers.ignored(viewer(alice).key))
		viewers.live_started(2000)
		self.assertFalse(viewers.ignored(viewer(alice).key))

	def test_ignored_before_the_start_time_came(self):
		viewers.ignore(viewer(alice), always=False)
		viewers.live_started(1000)
		self.assertTrue(viewers.ignored(viewer(alice).key))

	def test_kept_when_nvda_starts_again_in_the_live(self):
		viewers.live_started(1000)
		viewers.ignore(viewer(alice), always=False)
		viewers.load()
		viewers.connecting("host")
		viewers.live_started(1000)
		self.assertTrue(viewers.ignored(viewer(alice).key))

	def test_written_again_when_no_longer_ignored(self):
		viewers.ignore(viewer(alice), always=False)
		viewers.stop_ignoring(viewer(alice))
		r = f.run_session(f.comment(alice, "hi"))
		self.assertEqual(logged(r, "comments.txt"), ["Alice: hi"])


class IgnoringAlways(ViewerTest):
	def test_ignored_in_later_lives(self):
		viewers.ignore(viewer(alice), always=True)
		viewers.load()
		r = f.run_session(f.comment(alice, "hi"), f.comment(bob, "hi"), f.live_ended())
		self.assertEqual(logged(r, "comments.txt"), ["Bob: hi"])
		r = f.run_session(f.comment(alice, "again"))
		self.assertEqual(logged(r, "comments.txt"), [])

	def test_the_settings_list_names_them_and_takes_them_out(self):
		viewers.ignore(viewer(bob), always=True)
		viewers.ignore(viewer(alice), always=True)
		self.assertEqual(
			[v.label() for v in viewers.always_ignored()], ["Alice (@alice.tt)", "Bob (@bob.tt)"]
		)
		viewers.set_always_ignored([viewer(bob)])
		viewers.load()
		self.assertEqual(viewers.always_ignored(), [viewer(bob)])
		self.assertFalse(viewers.ignored(viewer(alice).key))

	def test_a_damaged_file_ignores_nobody(self):
		viewers.PATH.write_text("{not json", encoding="utf-8")
		viewers.load()
		self.assertEqual(viewers.always_ignored(), [])

	def test_a_file_of_another_shape_does_not_stop_the_add_on(self):
		good = {"custom": "Ally", "name": "Alice", "handle": "alice.tt"}
		for data in (
			{"names": {"1": good, "2": 5, "3": {"custom": ["x"]}}, "ignored": [1], "live": "x"},
			{"names": {"1": good}, "ignored": {"1": 5}, "live": {"started": "abc", "ignored": 7}},
			{
				"names": {"1": {**good, "extra": 1}},
				"live": {"user": 3, "started": None, "ignored": {"4": []}},
			},
		):
			with self.subTest(data=data):
				viewers.PATH.write_text(json.dumps(data), encoding="utf-8")
				viewers.LINES_PATH.write_text(
					json.dumps({"people": {"1": 5, "2": {"name": 7}}, "lines": ["x"]}), encoding="utf-8"
				)
				G.GlobalPlugin()
				self.assertEqual(viewers.names(), {"1": good})
				self.assertEqual(viewers.always_ignored(), [])
				self.assertFalse(viewers.ignored("4"))

	def test_a_damaged_file_is_kept_aside_when_a_new_one_is_written(self):
		aside = viewers.PATH.with_suffix(".damaged.json")
		self.addCleanup(aside.unlink, missing_ok=True)
		text = '{"names": {"1": {"custom": "Ally"'
		viewers.PATH.write_text(text, encoding="utf-8")
		viewers.load()
		self.assertFalse(aside.exists())
		viewers.ignore(viewer(alice), always=True)
		self.assertEqual(aside.read_text(encoding="utf-8"), text)
		viewers.ignore(viewer(bob), always=True)
		self.assertEqual(aside.read_text(encoding="utf-8"), text)
		viewers.load()
		self.assertTrue(viewers.ignored(str(alice.id)) and viewers.ignored(str(bob.id)))

	def test_the_file_holds_names_and_handles(self):
		viewers.ignore(viewer(alice), always=True)
		viewers.rename(viewer(bob), "Brother")
		data = json.loads(viewers.PATH.read_text(encoding="utf-8"))
		self.assertEqual(data["ignored"], {viewer(alice).key: {"name": "Alice", "handle": "alice.tt"}})
		self.assertEqual(
			data["names"], {viewer(bob).key: {"custom": "Brother", "name": "Bob", "handle": "bob.tt"}}
		)


class FakeField:
	def __init__(self, dialog):
		self.dialog = dialog

	def SelectAll(self):
		self.dialog.selected = True


class FakeTextEntry:
	answer = None

	def __init__(self, parent, label, title, value=""):
		self.label, self.title, self.value = label, title, value
		self.selected = False
		FakeTextEntry.shown = self

	def CentreOnScreen(self):
		pass

	def GetChildren(self):
		return [object(), FakeField(self)]

	def ShowModal(self):
		if FakeTextEntry.answer is None:
			return "cancel"
		self.value = FakeTextEntry.answer
		return "ok"

	def GetValue(self):
		return self.value

	def Destroy(self):
		pass


class TheMenu(PluginTest):
	def setUp(self):
		forget_viewers()
		self.addCleanup(forget_viewers)
		wx = support.sys.modules["wx"]
		for name, value in (("TextEntryDialog", FakeTextEntry), ("TextCtrl", FakeField), ("ID_OK", "ok")):
			self.addCleanup(setattr, wx, name, getattr(wx, name, None))
			setattr(wx, name, value)
		FakeTextEntry.answer = None
		self.shown = []
		self.plugin, _ = make_plugin()
		self.plugin._show_viewer_menu = self.shown.append

	def on_line(self, *frames):
		self.start(self.plugin, *frames, lines=len(frames))
		# The viewer is noted after the line is written.
		last = self.read(self.plugin, "comments.txt")[-1]
		self.assertTrue(f.wait_until(lambda: viewers.for_line(last)), last)
		self.navigate("script_nextItem")
		support.spoken.clear()

	def navigate(self, name):
		"""A navigation key as NVDA gives it: the deciders see it first."""
		self.key(getattr(self.plugin, name))
		getattr(self.plugin, name)(None)

	def key(self, found):
		self.addCleanup(setattr, G.scriptHandler, "findScript", G.scriptHandler.findScript)
		G.scriptHandler.findScript = lambda gesture: found
		gesture = Gesture()
		self.assertTrue(self.plugin._note_gesture(gesture))
		return gesture

	def menu(self):
		self.shown.clear()
		self.plugin.script_viewerMenu(self.key(self.plugin.script_viewerMenu))
		self.assertEqual(len(self.shown), 1, support.spoken)
		return {label: action for label, action in self.plugin._viewer_menu(self.shown[0])}

	def test_the_gesture_is_there_while_on(self):
		self.on_line(f.comment(alice, "hi"))
		for key in ("kb:applications", "kb:shift+f10"):
			self.assertEqual(self.plugin.boundGestures[key], "viewerMenu")
		self.assertNotIn("kb:NVDA+shift+control+m", self.plugin.boundGestures)

	def test_the_keys_open_it_only_after_navigation(self):
		self.on_line(f.comment(alice, "hi"))
		self.key(None)
		gesture = self.key(self.plugin.script_viewerMenu)
		self.plugin.script_viewerMenu(gesture)
		self.assertTrue(gesture.sent)
		self.assertEqual(self.shown, [])
		self.navigate("script_firstItem")
		gesture = self.key(self.plugin.script_viewerMenu)
		self.plugin.script_viewerMenu(gesture)
		self.assertFalse(gesture.sent)
		self.assertEqual(len(self.shown), 1)
		self.key(self.plugin.script_toggleAutoSpeak)
		gesture = self.key(self.plugin.script_viewerMenu)
		self.plugin.script_viewerMenu(gesture)
		self.assertTrue(gesture.sent)

	def test_shift_alone_changes_nothing(self):
		# Shift+F10 comes after Shift pressed alone, a gesture of its own.
		self.on_line(f.comment(alice, "hi"))
		shift = Gesture()
		shift.isModifier = True
		self.addCleanup(setattr, G.scriptHandler, "findScript", G.scriptHandler.findScript)
		G.scriptHandler.findScript = lambda gesture: None
		self.plugin._note_gesture(shift)
		self.assertEqual(len(self.menu()), 4)

	def test_keys_in_the_menu_and_its_dialogs_keep_it(self):
		self.on_line(f.comment(alice, "hi"))
		self.plugin._viewerMenuBusy = True
		self.key(None)
		self.plugin._viewerMenuBusy = False
		self.assertEqual(len(self.menu()), 4)

	def test_while_off_no_key_is_looked_up(self):
		# F77: NVDA looks each up itself.
		looked_up = []
		with mock.patch.object(G.scriptHandler, "findScript", looked_up.append):
			self.assertTrue(self.plugin._note_gesture(Gesture()))
			self.assertEqual(looked_up, [])
			self.on_line(f.comment(alice, "hi"))
		with mock.patch.object(G.scriptHandler, "findScript", looked_up.append):
			self.plugin._note_gesture(Gesture())
		self.assertEqual(len(looked_up), 1)

	def test_in_a_top_list_it_is_of_the_viewer_said(self):
		# F84: the lists are written again every 10 s, with another viewer in that place.
		self.start(self.plugin, f.gift(alice, "Rose", 5, 2), f.gift(bob, "Rose", 5, 1))
		self.assertTrue(f.wait_until(lambda: f.pipeline.total_diamonds == 15))
		f.pipeline.write_top_files()
		while support.spoken[-1] != "Top gifters":
			self.navigate("script_nextFile")
		self.navigate("script_nextItem")
		self.assertEqual(support.spoken[-1], "Alice: 10 diamonds (1 of 2)")
		f.pipeline.handle(events.Gift(0, person(bob), False, 9, "Rose", 5))
		f.pipeline.write_top_files()
		self.menu()
		self.assertEqual(self.shown, [viewer(alice)])
		self.navigate("script_firstItem")
		self.assertEqual(support.spoken[-1], "Bob: 50 diamonds (1 of 2)")
		self.menu()
		self.assertEqual(self.shown, [viewer(bob)])

	def test_the_viewer_said_is_there_also_when_their_list_is_empty(self):
		# Ignored as the only one in it: the menu is to undo that.
		self.start(self.plugin, f.gift(alice, "Rose", 5, 2))
		self.assertTrue(f.wait_until(lambda: f.pipeline.total_diamonds == 10))
		f.pipeline.write_top_files()
		while support.spoken[-1] != "Top gifters":
			self.navigate("script_nextFile")
		self.navigate("script_nextItem")
		viewers.ignore(viewer(alice), always=False)
		f.pipeline.write_top_files()
		self.assertEqual(self.read(self.plugin, "top gifters.txt"), [])
		self.menu()
		self.assertEqual(self.shown, [viewer(alice)])

	def test_the_decider_goes_when_nvda_closes(self):
		self.assertIn(self.plugin._note_gesture, support.deciders)
		self.plugin.terminate()
		self.assertNotIn(self.plugin._note_gesture, support.deciders)

	def test_its_items_in_order(self):
		self.on_line(f.comment(alice, "hi"))
		self.assertEqual(
			list(self.menu()), ["&Rename...", "&Ignore...", "&Copy profile link", "Open in &browser"]
		)

	def test_a_line_about_nobody(self):
		self.on_line(f.comment(alice, "hi"))
		while G.FILES[self.plugin.currentFileIndex][1] != "stats.txt":
			self.navigate("script_nextFile")
		self.navigate("script_firstItem")
		support.spoken.clear()
		self.plugin.script_viewerMenu(self.key(self.plugin.script_viewerMenu))
		self.assertEqual(support.spoken, ["No viewer found for this line"])
		self.assertEqual(self.shown, [])

	def test_renaming(self):
		self.on_line(f.comment(alice, "hi"))
		FakeTextEntry.answer = "  My\nsister  "
		self.menu()["&Rename..."]()
		self.assertEqual(FakeTextEntry.shown.label, "New name for Alice (@alice.tt)")
		self.assertEqual(FakeTextEntry.shown.title, "Rename viewer")
		self.assertEqual(viewers.custom_name(viewer(alice).key), "My sister")
		# Choosing the command is enough; a message would be cut by the window NVDA says next (F51).
		self.assertEqual(support.spoken, [])
		self.assertEqual(
			list(self.menu()),
			[
				"&Rename...",
				"Restore &original name",
				"&Ignore...",
				"&Copy profile link",
				"Open in &browser",
			],
		)

	def test_renaming_offers_the_current_name(self):
		viewers.rename(viewer(alice), "Sister")
		self.on_line(f.comment(alice, "hi"))
		self.menu()["&Rename..."]()
		self.assertEqual(FakeTextEntry.shown.value, "Sister")
		# Chosen, so that typing replaces it (F50).
		self.assertTrue(FakeTextEntry.shown.selected)
		self.assertEqual(support.spoken, [])

	def test_an_empty_name_changes_nothing(self):
		self.on_line(f.comment(alice, "hi"))
		FakeTextEntry.answer = "   "
		self.menu()["&Rename..."]()
		self.assertIsNone(viewers.custom_name(viewer(alice).key))
		self.assertEqual(support.spoken, [])

	def test_restoring_the_original_name(self):
		viewers.rename(viewer(alice), "Sister")
		self.on_line(f.comment(alice, "hi"))
		self.menu()["Restore &original name"]()
		self.assertIsNone(viewers.custom_name(viewer(alice).key))
		self.assertEqual(support.spoken, [])

	def test_ignoring_asks_for_how_long(self):
		self.on_line(f.comment(alice, "hi"))
		for button, always in (("custom1", False), ("custom2", True)):
			support.dialogs.clear()
			support.spoken.clear()
			self.menu()["&Ignore..."]()
			(dialog,) = support.dialogs
			self.assertEqual(dialog.message, "Ignore Alice only in this live or always?")
			self.assertEqual([b.label for b in dialog.buttons], ["Only in this &live", "&Always", "Cancel"])
			dialog.press(button)
			self.assertTrue(viewers.ignored(viewer(alice).key))
			self.assertEqual(viewers.always_ignored() == [viewer(alice)], always)
			self.menu()["Stop &ignoring"]()
			self.assertFalse(viewers.ignored(viewer(alice).key))
			self.assertEqual(support.spoken, [])

	def test_canceling_ignores_nobody(self):
		self.on_line(f.comment(alice, "hi"))
		self.menu()["&Ignore..."]()
		support.dialogs[0].press("cancel")
		self.assertFalse(viewers.ignored(viewer(alice).key))

	def test_copying_the_profile_link(self):
		self.on_line(f.comment(alice, "hi"))
		support.clipboard.clear()
		self.menu()["&Copy profile link"]()
		self.assertEqual(support.clipboard, ["https://www.tiktok.com/@alice.tt"])
		self.assertEqual(support.spoken, [])

	def test_a_handle_is_only_a_part_of_the_link(self):
		# F75: it may come from an imported file.
		self.assertEqual(
			viewers.Viewer("1", "X", "a b/?c=1#d&").profile_link,
			"https://www.tiktok.com/@a%20b%2F%3Fc%3D1%23d%26",
		)

	def test_opening_the_profile(self):
		self.on_line(f.comment(alice, "hi"))
		opened = []
		self.addCleanup(setattr, G, "os", G.os)
		G.os = types.SimpleNamespace(startfile=opened.append)
		self.menu()["Open in &browser"]()
		self.assertEqual(opened, ["https://www.tiktok.com/@alice.tt"])

	def test_the_menu_starts_on_its_first_item_unsaid(self):
		self.on_line(f.comment(alice, "hi"))
		support.keys_sent.clear()
		handled = []
		menu = types.SimpleNamespace(role="popupmenu")
		other = types.SimpleNamespace(role="window")
		self.plugin.event_gainFocus(menu, lambda: handled.append("menu"))
		self.plugin._viewerMenuOpening = True
		self.plugin.event_gainFocus(other, lambda: handled.append("other"))
		self.plugin.event_gainFocus(menu, lambda: handled.append("viewer menu"))
		self.plugin.event_gainFocus(menu, lambda: handled.append("menu"))
		# NVDA is not told of the viewer menu's own focus, only of its first item's.
		self.assertEqual(handled, ["menu", "other", "menu"])
		self.assertEqual(support.keys_sent, ["downArrow"])

	def test_no_profile_items_without_a_handle(self):
		self.on_line(f.comment(alice, "hi"))
		self.assertEqual(
			[label for label, _action in self.plugin._viewer_menu(viewers.Viewer("123", "Someone", ""))],
			["&Rename...", "&Ignore..."],
		)


if __name__ == "__main__":
	unittest.main()
