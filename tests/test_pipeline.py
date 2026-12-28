"""What a live session writes, says and plays: behavior to keep."""

import threading
import unittest
from unittest import mock

from . import feed as f
from . import support

alice, bob = f.user("Alice"), f.user("Bob")


def logged(result, name):
	return f.without_times(result.files[name])


class Comments(unittest.TestCase):
	def test_logged_in_comments_and_events_and_spoken(self):
		r = f.run_session(f.comment(alice, "hello"))
		self.assertEqual(logged(r, "comments.txt"), ["Alice: hello"])
		self.assertEqual(logged(r, "events.txt"), ["Alice: hello"])
		self.assertEqual(r.speech, ["Alice: hello"])
		self.assertEqual(r.sounds, [("comments", False)])

	def test_same_text_from_different_people(self):
		r = f.run_session(f.comment(alice, "hi"), f.comment(bob, "hi"))
		self.assertEqual(logged(r, "comments.txt"), ["Alice: hi", "Bob: hi"])

	def test_a_comment_on_several_lines_is_one_entry(self):
		# F9
		r = f.run_session(f.comment(alice, "line1\nline2\r\nline3"))
		self.assertEqual(logged(r, "comments.txt"), ["Alice: line1 line2 line3"])

	def test_a_name_on_several_lines_is_one_entry(self):
		# F37: a name with U+2028 seen on a live, 2026-10-14.
		anna = f.user("♪\u2028 Anna\nX", "anna")
		for clean in (True, False):
			r = f.run_session(f.join(anna), settings={"behavior": {"clean_usernames": clean}})
			self.assertEqual(len(r.files["visitors.txt"]), 1)
			self.assertNotRegex(r.files["visitors.txt"][0], "[\u2028\u2029\r\n]")

	def test_a_name_cleaning_would_empty_becomes_the_handle(self):
		# F10
		emoji = f.user("✨🌸", "flowers")
		r = f.run_session(f.comment(emoji, "hey"), f.follow(emoji))
		self.assertEqual(logged(r, "comments.txt"), ["flowers: hey"])
		self.assertEqual(logged(r, "followers.txt"), ["flowers"])

	def test_names_are_left_alone_when_not_cleaned(self):
		dollar = f.user("$", "dollar.man")
		r = f.run_session(f.comment(dollar, "hey"), settings={"behavior": {"clean_usernames": False}})
		self.assertEqual(logged(r, "comments.txt"), ["$: hey"])

	def test_a_name_cleaning_would_leave_without_letters_becomes_the_handle(self):
		artist = f.user("الفنان [عمار] 🎶🎤.", "ammar.art")
		r = f.run_session(f.gift(artist, "Rose", 1, 1))
		self.assertEqual(logged(r, "gifts.txt"), ["ammar.art: 1 Rose"])

	def test_lines_carry_a_time_stamp(self):
		r = f.run_session(f.comment(alice, "hello"))
		self.assertRegex(r.files["comments.txt"][0], r"^Alice: hello  \d\d:\d\d:\d\d$")


class Gifts(unittest.TestCase):
	def test_streak_is_logged_once_when_it_ends(self):
		r = f.run_session(
			f.gift(alice, "Rose", 1, 3, repeat_end=0), f.gift(alice, "Rose", 1, 5, repeat_end=1)
		)
		self.assertEqual(logged(r, "gifts.txt"), ["Alice: 5 Rose"])
		self.assertEqual(logged(r, "events.txt"), ["Gift: Alice: 5 Rose"])
		self.assertEqual(r.speech, ["Gift: Alice: 5 Rose"])
		self.assertEqual(r.stats["total_diamonds"], 5)

	def test_gift_that_cannot_streak_is_logged_whatever_repeat_end_says(self):
		# F7: TikTok sent "Heart Me" (type 2) with repeat_end 0 (recorded 2026-10-13).
		r = f.run_session(f.gift(alice, "Heart Me", 10, 1, repeat_end=0, streakable=False))
		self.assertEqual(logged(r, "gifts.txt"), ["Alice: 1 Heart Me"])
		self.assertEqual(r.stats["total_diamonds"], 10)

	def test_diamonds_are_count_times_value(self):
		r = f.run_session(f.gift(alice, "Galaxy", 1000, 2, repeat_end=1))
		self.assertEqual(r.stats["total_diamonds"], 2000)
		self.assertIn("Diamonds: 2000", r.files["stats.txt"])


class Likes(unittest.TestCase):
	def test_bursts_are_summed_per_person(self):
		r = f.run_session(f.like(alice, 5, 10), f.like(alice, 3, 13), f.like(bob, 2, 15))
		self.assertEqual(logged(r, "likes.txt"), ["Alice: 8 likes", "Bob: 2 likes"])
		self.assertEqual(r.speech, ["Alice: 8 likes", "Bob: 2 likes"])

	def test_total_comes_from_the_stream(self):
		r = f.run_session(f.like(alice, 5, 900))
		self.assertEqual(r.stats["total_likes"], 900)
		self.assertIn("Likes: 900", r.files["stats.txt"])

	def test_single_like_is_singular(self):
		r = f.run_session(f.like(alice, 1, 1))
		self.assertEqual(logged(r, "likes.txt"), ["Alice: 1 like"])


class FollowsSharesVisitors(unittest.TestCase):
	def test_follow_is_logged_once(self):
		r = f.run_session(f.follow(alice))
		self.assertEqual(logged(r, "followers.txt"), ["Alice"])
		self.assertEqual(logged(r, "events.txt"), ["New follower: Alice"])
		self.assertEqual(r.speech, ["New follower: Alice"])
		self.assertEqual(r.stats["total_followers"], 1)

	def test_share_is_logged_once(self):
		r = f.run_session(f.share(alice))
		self.assertEqual(logged(r, "shares.txt"), ["Alice shared the live"])
		self.assertEqual(r.speech, ["Alice shared the live"])

	def test_a_repost_is_logged_with_the_shares(self):
		r = f.run_session(f.share(alice), f.repost(bob), settings={"events": {"shares": True}})
		self.assertEqual(logged(r, "shares.txt"), ["Alice shared the live", "Bob reposted the live"])
		self.assertEqual(logged(r, "events.txt"), ["Alice shared the live", "Bob reposted the live"])
		self.assertEqual(r.speech, ["Alice shared the live", "Bob reposted the live"])

	def test_a_follow_or_share_without_a_user_is_someone_s(self):
		# F72: the library gives None for a user TikTok did not send.
		r = f.run_session(f.follow(None), f.share(None), f.repost(None), f.follow(None))
		self.assertEqual(logged(r, "followers.txt"), ["someone", "someone"])
		self.assertEqual(logged(r, "shares.txt"), ["someone shared the live", "someone reposted the live"])
		self.assertEqual(r.stats["total_followers"], 2)
		self.assertEqual(r.stats["total_shares"], 2)

	def test_a_follower_without_a_name_has_their_handle(self):
		nameless = f.user("", "nameless.tt")
		r = f.run_session(f.follow(nameless), f.share(nameless))
		self.assertEqual(logged(r, "followers.txt"), ["nameless.tt"])
		self.assertEqual(logged(r, "shares.txt"), ["nameless.tt shared the live"])

	def test_nor_is_a_gift_or_a_visitor_nameless(self):
		nameless = f.user("", "nameless.tt")
		r = f.run_session(f.gift(nameless, "Rose", 5, 1), f.join(nameless))
		self.assertEqual(logged(r, "gifts.txt"), ["nameless.tt: 1 Rose"])
		self.assertEqual(logged(r, "visitors.txt"), ["nameless.tt"])
		self.assertEqual(r.files["top gifters.txt"], ["nameless.tt: 5 diamonds"])

	def test_visitors_are_counted_once_each(self):
		r = f.run_session(f.join(alice), f.join(alice), f.join(bob))
		self.assertEqual(logged(r, "visitors.txt"), ["Alice", "Bob"])
		self.assertEqual(r.stats["total_viewers"], 2)

	def test_viewer_count_follows_the_stream(self):
		r = f.run_session(f.viewers(37))
		self.assertEqual(r.stats["viewer_count"], 37)
		self.assertIn("Viewers: 37", r.files["stats.txt"])


class Settings(unittest.TestCase):
	def test_visitors_are_off_by_default_in_events_and_speech(self):
		r = f.run_session(f.join(alice))
		self.assertEqual(r.files["events.txt"], [])
		self.assertEqual(r.speech, [])

	def test_events_setting_only_affects_events_file(self):
		r = f.run_session(f.comment(alice, "quiet"), settings={"events": {"comments": False}})
		self.assertEqual(logged(r, "comments.txt"), ["Alice: quiet"])
		self.assertEqual(r.files["events.txt"], [])
		self.assertEqual(r.speech, ["Alice: quiet"])

	def test_auto_speak_setting_only_affects_speech(self):
		r = f.run_session(f.comment(alice, "x"), settings={"auto_speak": {"comments": False}})
		self.assertEqual(logged(r, "comments.txt"), ["Alice: x"])
		self.assertEqual(r.speech, [])

	def test_sounds_play_when_enabled(self):
		r = f.run_session(f.comment(alice, "x"), settings={"sounds": {"play_sounds": True}})
		self.assertEqual(r.sounds, [("comments", True)])

	def test_names_keep_letters_when_cleaned(self):
		r = f.run_session(f.comment(f.user("Ана ✨"), "здравей"))
		self.assertEqual(logged(r, "comments.txt"), ["Ана: здравей"])

	def test_names_stay_as_they_are_when_not_cleaned(self):
		r = f.run_session(f.comment(f.user("Ана ✨"), "x"), settings={"behavior": {"clean_usernames": False}})
		self.assertEqual(logged(r, "comments.txt"), ["Ана ✨: x"])


class ConnectionLifecycle(unittest.TestCase):
	def test_nothing_is_spoken_in_the_first_ten_seconds(self):
		r = f.run_session(f.comment(alice, "early"), past_grace_period=False)
		self.assertEqual(logged(r, "comments.txt"), ["Alice: early"])
		self.assertEqual(r.speech, [])
		self.assertEqual(r.sounds, [])

	def test_stream_end_reports_live_end(self):
		r = f.run_session(f.comment(alice, "bye"), f.live_ended())
		self.assertEqual(r.callbacks, ["connected", "live_end"])

	def test_clean_return_after_connecting_reports_live_end(self):
		r = f.run_session(f.comment(alice, "bye"))
		self.assertEqual(r.callbacks, ["connected", "live_end"])

	def test_dropped_connection_reports_failure_after_retries(self):
		r = f.run_session(f.comment(alice, "x"), end="error")
		self.assertEqual(r.callbacks, ["connected", "fail"])

	def test_a_reconnection_that_finds_the_user_offline_reports_live_end(self):
		# F44: the live ended while its connection was down.
		self.addCleanup(setattr, f.addon_session, "RETRY_PAUSE", f.addon_session.RETRY_PAUSE)
		f.addon_session.RETRY_PAUSE = 0.1
		r = f.run_session(f.comment(alice, "x"), end="drop-offline", retry_count=3)
		self.assertEqual(r.callbacks, ["connected", "retry", "live_end"])

	def test_files_are_cleared_on_start(self):
		first = f.run_session(f.comment(alice, "one"))
		second = f.run_session(f.comment(bob, "two"), log_dir=first.log_dir)
		self.assertEqual(logged(second, "comments.txt"), ["Bob: two"])

	def test_files_are_kept_when_clearing_is_off(self):
		off = {"behavior": {"clear_on_start": False}}
		first = f.run_session(f.comment(alice, "one"), settings=off)
		second = f.run_session(f.comment(bob, "two"), settings=off, log_dir=first.log_dir)
		self.assertEqual(logged(second, "comments.txt"), ["Alice: one", "Bob: two"])

	def test_counters_start_from_zero_in_another_live(self):
		# With the files kept, the statistics of two lives were mixed.
		off = {"behavior": {"clear_on_start": False}}
		first = f.run_session(
			f.comment(alice, "one"), f.gift(alice, "Rose", 5, 2), f.like(bob, 3, 3), settings=off, room=11
		)
		self.assertEqual(first.files["top gifters.txt"], ["Alice: 10 diamonds"])
		second = f.run_session(f.comment(bob, "two"), settings=off, log_dir=first.log_dir, room=12)
		self.assertEqual(logged(second, "comments.txt"), ["Alice: one", "Bob: two"])
		self.assertEqual(logged(second, "gifts.txt"), logged(first, "gifts.txt"))
		self.assertEqual((second.stats["total_comments"], second.stats["total_diamonds"]), (1, 0))
		self.assertEqual((second.files["top gifters.txt"], second.files["top likes.txt"]), ([], []))
		self.assertIn("Comments: 1", second.files["stats.txt"])

	def test_a_top_list_being_written_does_not_come_back_in_another_live(self):
		f.run_session(f.gift(alice, "Rose", 5, 2), settings={"behavior": {"clear_on_start": False}}, room=31)
		ranking, go_on = threading.Event(), threading.Event()
		ranked = f.pipeline._ranked

		def slow(counts):
			answer = ranked(counts)
			ranking.set()
			go_on.wait(5)
			return answer

		with mock.patch.object(f.pipeline, "_ranked", slow):
			writer = threading.Thread(target=f.pipeline.write_top_files)
			writer.start()
			self.assertTrue(ranking.wait(5))
			connecting = threading.Thread(target=f.pipeline.connected, args=(32,))
			connecting.start()
			connecting.join(0.3)
			go_on.set()
			writer.join(5)
			connecting.join(5)
		self.assertEqual(f.store.read_text("top gifters.txt"), "")

	def test_likes_that_come_while_the_lists_wait_to_be_emptied_go_with_them(self):
		f.run_session(f.comment(alice, "x"))
		person = f.pipeline.events.Person(True, 7, "Bob", "Bob", "bob")
		with f.pipeline._top_lock:
			clearing = threading.Thread(target=f.pipeline.reset_accumulators)
			clearing.start()
			clearing.join(0.2)
			f.pipeline.handle(f.pipeline.events.Like(0, person, 3, 3))
		clearing.join(5)
		self.assertEqual(f.pipeline.like_manager._counts, {})

	def test_counters_go_on_in_the_same_live(self):
		off = {"behavior": {"clear_on_start": False}}
		first = f.run_session(f.comment(alice, "one"), f.gift(alice, "Rose", 5, 2), settings=off, room=21)
		second = f.run_session(
			f.history(f.comment(alice, "one")),
			f.comment(bob, "two"),
			f.gift(alice, "Rose", 5, 1),
			settings=off,
			log_dir=first.log_dir,
			room=21,
		)
		self.assertEqual((second.stats["total_comments"], second.stats["total_diamonds"]), (2, 15))
		self.assertEqual(second.files["top gifters.txt"], ["Alice: 15 diamonds"])

	def test_likes_of_an_earlier_session_are_not_reported_again(self):
		# The second session's 2 likes were written as 7 when the files were kept.
		off = {"behavior": {"clear_on_start": False}}
		first = f.run_session(f.like(alice, 5, 5), settings=off)
		second = f.run_session(f.like(alice, 2, 2), settings=off, log_dir=first.log_dir)
		self.assertEqual(logged(second, "likes.txt"), ["Alice: 5 likes", "Alice: 2 likes"])

	def test_clearing_forgets_the_likes_being_summed(self):
		# They were written after clearing, by the viewer's id, and the next likes were lost.
		pipeline = f.pipeline
		pipeline.like_manager.add("7", 5)
		pipeline.reset_accumulators()
		reported = []
		with mock.patch.object(pipeline.like_manager, "_report", lambda *likes: reported.append(likes)):
			pipeline.like_manager.flush_pending()
			pipeline.like_manager.add("7", 1)
			pipeline.like_manager.flush_pending()
		self.assertEqual(reported, [("7", 1)])

	def test_history_already_in_kept_files_is_not_logged_again(self):
		off = {"behavior": {"clear_on_start": False}}
		first = f.run_session(f.comment(alice, "one"), settings=off)
		second = f.run_session(
			f.history(f.comment(alice, "one")), f.comment(bob, "two"), settings=off, log_dir=first.log_dir
		)
		self.assertEqual(logged(second, "comments.txt"), ["Alice: one", "Bob: two"])
		self.assertEqual(logged(second, "events.txt"), ["Alice: one", "Bob: two"])

	def test_what_was_in_an_earlier_live_is_logged_and_announced_again(self):
		# F68: with the files kept, "hi" from the same person was lost in every later live.
		kept = {
			"behavior": {"clear_on_start": False},
			"events": {"visitors": True},
			"auto_speak": {"visitors": True},
		}

		def items():
			return f.comment(alice, "hi"), f.join(alice), f.gift(alice, "Rose", 5, 1), f.share(alice)

		first = f.run_session(*items(), settings=kept, room=41)
		second = f.run_session(*items(), settings=kept, log_dir=first.log_dir, room=42)
		self.assertEqual(logged(second, "comments.txt"), ["Alice: hi"] * 2)
		self.assertEqual(logged(second, "events.txt"), logged(first, "events.txt") * 2)
		self.assertEqual(second.stats["total_comments"], 1)
		self.assertEqual(second.speech, first.speech)
		self.assertIn("Alice: hi", second.speech)

	def test_history_not_in_the_kept_files_is_logged(self):
		off = {"behavior": {"clear_on_start": False}}
		first = f.run_session(f.comment(alice, "one"), settings=off)
		second = f.run_session(f.history(f.comment(bob, "while off")), settings=off, log_dir=first.log_dir)
		self.assertEqual(logged(second, "comments.txt"), ["Alice: one", "Bob: while off"])

	def test_likes_still_being_summed_are_written_at_the_end(self):
		# F11
		r = f.run_session(f.like(alice, 5, 5), settle_likes=False)
		self.assertEqual(logged(r, "likes.txt"), ["Alice: 5 likes"])
		self.assertEqual(r.stats["total_likes"], 5)

	def test_top_lists_are_written_at_the_end(self):
		# F12
		r = f.run_session(f.gift(alice, "Rose", 1, 1), f.like(bob, 5, 5))
		self.assertEqual(r.files["top gifters.txt"], ["Alice: 1 diamonds"])
		self.assertEqual(r.files["top likes.txt"], ["Bob: 5"])

	def test_stats_file_lines(self):
		r = f.run_session()
		self.assertEqual(
			r.files["stats.txt"],
			[
				"Viewers: 0",
				"Duration: 0:00",
				"Visitors: 0",
				"Followers: 0",
				"Comments: 0",
				"Likes: 0",
				"Shares: 0",
				"Gifts: 0",
				"Diamonds: 0",
			],
		)

	def test_nothing_is_written_after_the_session_ended(self):
		# F43: NVDA closing after the live wrote the stats and the top lists again.
		r = f.run_session(f.gift(alice, "Rose", 1, 1))
		for name in ("stats.txt", "top gifters.txt", "top likes.txt"):
			(r.log_dir / name).unlink()
		f.addon_session.disconnect()
		self.assertEqual(
			[
				name
				for name in ("stats.txt", "top gifters.txt", "top likes.txt")
				if (r.log_dir / name).exists()
			],
			[],
		)

	def test_the_duration_counts_from_the_start_of_the_live(self):
		clock = f.VirtualClock()
		r = f.run_session(f.viewers(3), clock=clock, room_info={"create_time": int(clock.time()) - 83 * 60})
		self.assertIn("Duration: 1:23", r.files["stats.txt"])

	def test_without_room_info_the_start_comes_from_the_room_id_request(self):
		# An age restricted live: TikTok gives its room info only to signed-in viewers.
		clock = f.VirtualClock()
		r = f.run_session(
			f.viewers(3),
			clock=clock,
			room_info=RuntimeError("Age restricted stream"),
			room_data={"data": {"liveRoom": {"startTime": int(clock.time()) - 83 * 60}}},
		)
		self.assertIn("Duration: 1:23", r.files["stats.txt"])

	def test_comments_shares_and_gifts_are_counted(self):
		r = f.run_session(
			f.comment(alice, "hi"),
			f.comment(bob, "hello"),
			f.share(alice),
			f.repost(bob),
			f.gift(alice, "Rose", count=5, repeat_end=1),
			f.gift(bob, "Rose", repeat_end=1),
		)
		self.assertEqual(
			(r.stats["total_comments"], r.stats["total_shares"], r.stats["total_gifts"]), (2, 2, 6)
		)
		self.assertIn("Gifts: 6", r.files["stats.txt"])


class LiveNotices(unittest.TestCase):
	def test_a_new_fan_club_member_is_in_the_events_file_and_spoken(self):
		r = f.run_session(f.fan_club_join(alice, 4))
		self.assertEqual(logged(r, "events.txt"), ["Alice became fan number 4"])
		self.assertEqual(r.speech, ["Alice became fan number 4"])
		self.assertEqual(r.sounds, [("fan_club", False)])

	def test_fan_club_members_follow_their_check_boxes(self):
		r = f.run_session(
			f.fan_club_join(alice, 4),
			settings={
				"events": {"fan_club": False},
				"auto_speak": {"fan_club": False},
				"sounds": {"play_sounds": True},
				"sound_events": {"fan_club": True},
			},
		)
		self.assertEqual(logged(r, "events.txt"), [])
		self.assertEqual(r.speech, [])
		self.assertEqual(r.sounds, [("fan_club", True)])

	def test_every_pause_and_resume_is_written_and_spoken(self):
		del support.spoken[:]
		r = f.run_session(
			f.paused(), f.resumed(), f.paused(), f.resumed(), settings={"auto_speak": {"enabled": False}}
		)
		notices = ["The live is paused", "The live has resumed"] * 2
		self.assertEqual(logged(r, "events.txt"), notices)
		self.assertEqual([text for text in support.spoken if text in notices], notices)

	def test_a_pause_delivered_twice_counts_once(self):
		message = f.paused()
		r = f.run_session(message, message)
		self.assertEqual(logged(r, "events.txt"), ["The live is paused"])


class GuestRequests(unittest.TestCase):
	def test_the_newcomer_in_the_applicant_queue_is_announced(self):
		# F28: the queue holds everyone waiting; 1.8 named the first person it knew.
		carol = f.user("Carol")
		r = f.run_session(
			f.comment(alice, "hi"),
			f.comment(bob, "hi"),
			f.comment(carol, "hi"),
			f.applicant_queue(alice),
			f.applicant_queue(alice, bob),
			f.applicant_queue(carol, alice, bob),
			f.applicant_queue(carol, bob),
		)
		self.assertEqual(logged(r, "requests.txt"), ["Bob", "Carol"])

	def test_who_waited_before_connecting_is_not_announced(self):
		r = f.run_session(f.comment(alice, "hi"), f.applicant_queue(alice))
		self.assertEqual(logged(r, "requests.txt"), [])

	def test_an_applicant_never_seen_is_named_by_the_link_message(self):
		# F38: 1.8 dropped requests from people it had not seen yet.
		dave = f.user("Dave")
		r = f.run_session(
			f.applicant_queue(alice), f.named_queue(alice, dave), f.applicant_queue(alice, dave)
		)
		self.assertEqual(logged(r, "requests.txt"), ["Dave"])

	def test_a_name_that_comes_just_after_the_application_is_announced(self):
		erin = f.user("Erin")
		r = f.run_session(
			f.applicant_queue(alice),
			f.applicant_queue(alice, erin),
			0.9,
			f.named_queue(alice, erin),
			clock=f.VirtualClock(),
		)
		self.assertEqual(logged(r, "requests.txt"), ["Erin"])

	def test_a_name_that_comes_much_later_is_not_announced(self):
		frank = f.user("Frank")
		r = f.run_session(
			f.applicant_queue(alice),
			f.applicant_queue(alice, frank),
			6,
			f.named_queue(alice, frank),
			clock=f.VirtualClock(),
		)
		self.assertEqual(logged(r, "requests.txt"), [])

	def test_the_link_message_is_not_a_request_and_keeps_the_queue(self):
		r = f.run_session(
			f.comment(alice, "hi"),
			f.applicant_queue(alice),
			f.named_queue(alice),
			f.applicant_queue(alice, bob),
			f.named_queue(alice, bob),
			f.applicant_queue(alice, bob),
		)
		self.assertEqual(logged(r, "requests.txt"), ["Bob"])


class EachMessageOnce(unittest.TestCase):
	"""Duplicates are recognized by TikTok's message id (findings F4, F5, F6, F8,
	F13, F32, F33): a message delivered twice counts once, two messages twice."""

	def test_a_comment_delivered_twice_is_logged_once(self):
		message = f.comment(alice, "hi")
		r = f.run_session(message, message)
		self.assertEqual(logged(r, "comments.txt"), ["Alice: hi"])
		self.assertEqual(r.speech, ["Alice: hi"])

	def test_the_same_comment_written_twice_is_logged_twice(self):
		r = f.run_session(f.comment(alice, "hi"), f.comment(alice, "hi"))
		self.assertEqual(logged(r, "comments.txt"), ["Alice: hi", "Alice: hi"])
		self.assertEqual(logged(r, "events.txt"), ["Alice: hi", "Alice: hi"])

	def test_a_like_delivered_twice_counts_once(self):
		message = f.like(alice, 5, 5)
		r = f.run_session(message, message)
		self.assertEqual(logged(r, "likes.txt"), ["Alice: 5 likes"])

	def test_the_same_gift_sent_twice_is_logged_twice(self):
		r = f.run_session(
			f.gift(alice, "Rose", 1, 1, repeat_end=1), f.gift(alice, "Rose", 1, 1, repeat_end=1)
		)
		self.assertEqual(logged(r, "gifts.txt"), ["Alice: 1 Rose", "Alice: 1 Rose"])
		self.assertEqual(r.stats["total_diamonds"], 2)

	def test_every_share_is_logged(self):
		r = f.run_session(f.share(alice), f.share(alice), f.share(alice))
		self.assertEqual(logged(r, "shares.txt"), ["Alice shared the live"] * 3)
		self.assertEqual(logged(r, "events.txt"), ["Alice shared the live"] * 3)

	def test_a_follow_counts_once_although_the_library_reports_it_twice(self):
		r = f.run_session(f.follow(alice))
		self.assertEqual(logged(r, "events.txt"), ["New follower: Alice"])
		self.assertEqual(r.speech, ["New follower: Alice"])


if __name__ == "__main__":
	unittest.main()
