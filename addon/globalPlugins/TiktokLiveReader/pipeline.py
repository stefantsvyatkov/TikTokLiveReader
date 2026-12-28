"""What the add-on does with each event (events.py): the duplicate checks, the
lines in the text files, the counters, the stats and top files, and what is
announced. Runs on the connection thread; holds the state of the session."""

import datetime
import threading
import time
import unicodedata

from logHandler import log

from . import announcer, events, likes, store, viewers
from .i18n import _
from .settings import Settings

MAX_TRACKED_ITEMS = 50000
# Message ids remembered to recognize a message delivered again; repeats come
# within seconds, the history repeated in the first frames.
MAX_MESSAGE_IDS = 10000
MAX_TIMESTAMP_ITEMS = 5000
STATS_MIN_INTERVAL = 1.0
# Announcements wait this long after connecting: the first seconds bring the
# live's history.
GRACE_PERIOD = 10.0


class BoundedSet:
	"""Set that forgets the oldest entries instead of dropping everything at once."""

	def __init__(self, limit):
		self._limit = limit
		self._items = {}

	def add(self, item):
		self._items[item] = None
		while len(self._items) > self._limit:
			del self._items[next(iter(self._items))]

	def clear(self):
		self._items.clear()

	def __contains__(self, item):
		return item in self._items

	def __len__(self):
		return len(self._items)


_settings = Settings()
connection_time = 0

# Diamonds and likes by viewer key (their name when they have none), and each
# one's person and name as received, named when the top lists are written.
top_gifters = {}
top_likers = {}
_top_people = {}
total_likes = 0
total_followers = 0
total_diamonds = 0
total_comments = 0
total_shares = 0
total_gifts = 0
# When the live started (room info), else 0 and the duration counts from the
# session's first connection (kept across reconnections, unlike connection_time).
live_started = 0
connected_at = 0
visitors = set()
viewer_count = 0
total_viewers = 0
# The room of the live all these are of: each live has a room of its own.
counted_room = None
# Comments of earlier sessions in the kept text file: the history TikTok sends on
# connecting, the live's last comments (F5), is not logged again.
_comments_logged_before = BoundedSet(MAX_TRACKED_ITEMS)
_known_followers = BoundedSet(MAX_TRACKED_ITEMS)
_known_users = {}
_known_handles = {}
_requests_log = {}
_seen_messages = BoundedSet(MAX_MESSAGE_IDS)
# User ids in the last guest applicant queue seen; None before the first.
_applicants = None
# Applicants without a name yet, by user id, with when they applied.
_unnamed_applicants = {}
NAME_WAIT = 5.0

_stats_lock = threading.Lock()
# Held while the top lists are written or emptied: a list on its way to its file
# would come back after it was emptied.
_top_lock = threading.Lock()
_stats_dirty = False
_stats_last_write = 0.0


def use_settings(new):
	global _settings
	_settings = new


def _now():
	return datetime.datetime.now().strftime("%H:%M:%S")


def _prune_timestamps(mapping, max_age):
	if len(mapping) <= MAX_TIMESTAMP_ITEMS:
		return
	cutoff = time.time() - max_age
	for key in [k for k, v in mapping.items() if v < cutoff]:
		del mapping[key]


def _remember_user(uid, name, handle=None):
	if not uid or not name:
		return
	_known_users[str(uid)] = name
	if isinstance(handle, str) and handle:
		_known_handles[str(uid)] = handle
	while len(_known_users) > MAX_TRACKED_ITEMS:
		del _known_users[next(iter(_known_users))]
	while len(_known_handles) > MAX_TRACKED_ITEMS:
		del _known_handles[next(iter(_known_handles))]


def _sanitize_name(name):
	if isinstance(name, str):
		name = store.LINE_BREAKS.sub(" ", name)
	if not _settings.clean_usernames or not isinstance(name, str):
		return name
	out = []
	for ch in name:
		cat = unicodedata.category(ch)
		if ch.isspace() or cat.startswith("P"):
			out.append(ch)
		elif cat == "Nd":
			out.append(ch)
		elif cat[0] == "L":
			uname = unicodedata.name(ch, "")
			if "LATIN" in uname or "CYRILLIC" in uname:
				out.append(ch)
	return "".join(out).strip()


def _display_name(person):
	"""The person's nickname, else their handle, else "someone"."""
	if person is not None:
		for value in (person.nickname, person.unique_id):
			if value:
				return value
	return "someone"


def _clean_name(name, person=None):
	"""The name the host gave the person, else ``name`` as ``_original_name`` makes it."""
	return viewers.custom_name(person) or _original_name(name, person)


def _original_name(name, person=None):
	"""``name`` as the user names setting wants it. A name cleaning would leave
	without a letter or digit (emoji, Arabic script) becomes the person's handle,
	or stays as it is (F10)."""
	cleaned = _sanitize_name(name)
	if not _settings.clean_usernames or not name or not isinstance(cleaned, str):
		return cleaned
	if any(ch.isalnum() for ch in cleaned):
		return cleaned
	handle = _sanitize_name(person.unique_id) if person is not None and person.unique_id else ""
	return handle or name


def _one_line(text):
	"""Each entry is one line of its file (F9)."""
	return store.LINE_BREAKS.sub(" ", str(text)).strip()


_NAME_MARK = ""


def _with_name(template, name, **values):
	"""``template`` formatted with the person's ``name``, and where the name begins
	in it: a translation may put it anywhere."""
	marked = template.format(name=_NAME_MARK, **values)
	return marked.replace(_NAME_MARK, name), marked.find(_NAME_MARK)


def _note(line, person, shown=None, at=0):
	"""The viewer menu finds ``person`` from ``line``, which names them ``shown``
	from ``at`` on (renaming them names them anew there)."""
	if person is not None:
		viewers.note(line, person, _original_name(_display_name(person), person), shown, at)


def _write(name, line, person, shown=None, at=0):
	"""Add the line to its file. The event is announced also when the folder cannot
	be reached (pCloud); the store writes the line once it can."""
	try:
		store.append(name, line)
	except OSError:
		log.debugWarning(f"TikTok Live Reader: writing {name}", exc_info=True)
	_note(line, person, shown, at)


def forget_seen():
	"""Start a connection: nothing has been seen yet."""
	global connection_time, _applicants
	_applicants = None
	_unnamed_applicants.clear()
	_comments_logged_before.clear()
	_seen_messages.clear()
	connection_time = 0
	_known_followers.clear()


def remember_logged():
	"""Know the comments the text file already holds, when it is kept."""
	try:
		for line in store.read_text(store.COMMENTS).split("\n"):
			line = line.strip()
			if line:
				_comments_logged_before.add(line.rsplit("  ", 1)[0])
	except OSError:
		log.debugWarning("TikTok Live Reader: reading the kept text files", exc_info=True)


def connected(room):
	"""Connected to the live in ``room``: the counters and the top lists go on in the
	live they are of, also after switching off and on, and start from zero in another."""
	global counted_room
	if room == counted_room:
		return
	counted_room = room
	_reset_counters()
	for name in (store.TOP_GIFTERS, store.TOP_LIKES):
		try:
			store.write(name, "")
		except OSError:
			log.debugWarning(f"TikTok Live Reader: clearing {name}", exc_info=True)
	update_stats_file(force=True)


def finish():
	"""The live is over: write the likes still being summed and the top lists,
	otherwise written only every 10 s (F11, F12)."""
	like_manager.flush_pending()
	write_top_files()
	# Written again for the final duration, also when nothing else changed.
	update_stats_file(force=True)


def archive(username):
	if _settings.backup_sessions:
		store.archive_session(username)


def reset_accumulators(same_live=False):
	"""Start from zero; ``same_live``: in the live under way, whose duration goes on."""
	global live_started, connected_at
	started = live_started, connected_at
	_reset_counters()
	if same_live:
		live_started, connected_at = started
	_comments_logged_before.clear()
	_known_followers.clear()
	_requests_log.clear()
	_seen_messages.clear()


def _reset_counters():
	global top_gifters, top_likers, total_likes, total_followers, total_diamonds, visitors, viewer_count
	global total_viewers, total_comments, total_shares, total_gifts, live_started, connected_at
	with _top_lock:
		top_gifters = {}
		top_likers = {}
		_top_people.clear()
	# Likes still being summed go with the lists that name their people; after them,
	# as more may come while the lock is waited for.
	like_manager.stop()
	total_likes = 0
	total_followers = 0
	total_diamonds = 0
	total_comments = 0
	total_shares = 0
	total_gifts = 0
	live_started = 0
	connected_at = 0
	visitors = set()
	viewer_count = 0
	total_viewers = 0


def _duration():
	"""Hours and minutes since the live started, like 1:23."""
	start = live_started or connected_at
	minutes = int(max(0, time.time() - start) // 60) if start else 0
	return f"{minutes // 60}:{minutes % 60:02d}"


def _write_stats_file():
	try:
		lines = [
			# Translators: Stats file lines. {count} represents the respective count.
			_("Viewers: {count}").format(count=viewer_count),
			# Translators: Stats file line. {time} is hours and minutes since the live started, like 1:23.
			_("Duration: {time}").format(time=_duration()),
			_("Visitors: {count}").format(count=total_viewers),
			_("Followers: {count}").format(count=total_followers),
			# Translators: Stats file line. {count} is the number of comments.
			_("Comments: {count}").format(count=total_comments),
			_("Likes: {count}").format(count=total_likes),
			# Translators: Stats file line. {count} is the number of shares and reposts.
			_("Shares: {count}").format(count=total_shares),
			# Translators: Stats file line. {count} is the number of gifts.
			_("Gifts: {count}").format(count=total_gifts),
			_("Diamonds: {count}").format(count=total_diamonds),
		]
		store.write(store.STATS, "".join(line + "\n" for line in lines))
	except OSError:
		log.debugWarning("TikTok Live Reader: writing the stats file", exc_info=True)


def update_stats_file(force=False):
	global _stats_dirty, _stats_last_write
	with _stats_lock:
		now = time.time()
		if not force and (now - _stats_last_write) < STATS_MIN_INTERVAL:
			_stats_dirty = True
			return
		_stats_dirty = False
		_stats_last_write = now
		_write_stats_file()


def flush_stats_file():
	with _stats_lock:
		if not _stats_dirty:
			return
	update_stats_file(force=True)


def _top_key(person, name):
	return viewers.key_of(person) or f"name:{name}"


def _ranked(counts):
	"""(name, count, person) by count, most first, without the viewers ignored."""
	ranked = []
	for key, count in sorted(counts.items(), key=lambda item: item[1], reverse=True):
		person, raw_name = _top_people.get(key, (None, key))
		if not viewers.ignored(person):
			ranked.append((_clean_name(raw_name, person), count, person))
	return ranked


def top_list(counts):
	"""A top list as its file names it: (name, count), most first."""
	return [(name, count) for name, count, _person in _ranked(counts)]


def write_top_files():
	with _top_lock:
		_write_top_files()


def _write_top_files():
	for name, counts, line in (
		(store.TOP_GIFTERS, top_gifters, "{user}: {count} diamonds"),
		(store.TOP_LIKES, top_likers, "{user}: {count}"),
	):
		if not counts:
			continue
		ranked = _ranked(counts)
		lines = [line.format(user=user, count=count) for user, count, _person in ranked]
		before = store.read_entries(name)
		try:
			store.write(name, "".join(text + "\n" for text in lines))
		except OSError:
			log.debugWarning(f"TikTok Live Reader: writing {name}", exc_info=True)
		# Those of before, with older counts, would push the comments' lines out (F88).
		viewers.forget(set(before).difference(text.strip() for text in lines))
		for text, (user, _count, person) in zip(lines, ranked):
			_note(text, person, user)


def _log_to_events(log_text, person=None, shown=None, at=0):
	_write(store.EVENTS, log_text, person, shown, at)


def _announce(event_key, speak_text):
	if connection_time == 0 or (time.time() - connection_time) < GRACE_PERIOD:
		return
	announcer.announce(event_key, speak_text, _settings)


def _track_user(person):
	if person is not None and person.present:
		uid = person.user_id
		nick_name = person.nick_name
		if uid and nick_name:
			_remember_user(uid, _original_name(nick_name, person), person.unique_id)


def _report_likes(key, count):
	person, raw_name = _top_people.get(key, (None, None))
	# No name: the lists were cleared as the like came.
	if raw_name is None or viewers.ignored(person):
		return
	user = _clean_name(raw_name, person)
	# Translators: Singular and plural forms for likes in the logs.
	likes_word = _("like") if count == 1 else _("likes")
	log_line = f"{user}: {count} {likes_word}  {_now()}"
	_write(store.LIKES, log_line, person, user)
	if _settings.events.get("likes", False):
		_log_to_events(log_line, person, user)
	_announce("likes", f"{user}: {count} {likes_word}")


like_manager = likes.LikeAggregator(_report_likes)


def _on_comment(event):
	_track_user(event.user)

	nickname = _clean_name(_display_name(event.user), event.user)
	if event.user:
		_remember_user(event.user.user_id, _original_name(_display_name(event.user), event.user))
	text = _one_line(event.text) if event.text else ""
	if not text:
		return
	user_comment = f"{nickname}: {text}"
	if event.history and user_comment in _comments_logged_before:
		return
	log_line = f"{user_comment}  {_now()}"
	global total_comments
	total_comments += 1
	if viewers.ignored(event.user):
		return
	_write(store.COMMENTS, log_line, event.user, nickname)
	if _settings.events.get("comments", True):
		_log_to_events(log_line, event.user, nickname)
	_announce("comments", user_comment)


def _on_follow(event):
	global total_followers
	_track_user(event.user)

	# TikTokLive gives no user when TikTok sent none (F72): nobody to know again.
	follower = (event.user.unique_id or event.user.nickname) if event.user else None
	if follower:
		if follower in _known_followers:
			return
		_known_followers.add(follower)

	total_followers += 1
	if viewers.ignored(event.user):
		update_stats_file()
		return
	name = _clean_name(_display_name(event.user), event.user)
	_write(store.FOLLOWERS, f"{name}  {_now()}", event.user, name)
	# Translators: Announced when a new user follows the streamer. {name} is the user's name.
	speak_msg, at = _with_name(_("New follower: {name}"), name)
	if _settings.events.get("followers", False):
		_log_to_events(f"{speak_msg}  {_now()}", event.user, name, at)
	_announce("followers", speak_msg)
	update_stats_file()


def _on_gift(event):
	global total_diamonds
	_track_user(event.user)

	if event.streaking:
		return
	count = event.repeat_count or 1
	name = event.name
	diamonds = count * event.diamond_count
	raw_name = _display_name(event.user)
	display_name = _clean_name(raw_name, event.user)

	if diamonds > 0:
		total_diamonds += diamonds
		key = _top_key(event.user, display_name)
		_top_people[key] = (event.user, raw_name)
		top_gifters[key] = top_gifters.get(key, 0) + diamonds

	global total_gifts
	total_gifts += count
	if viewers.ignored(event.user):
		update_stats_file()
		return
	speak_msg = f"Gift: {display_name}: {count} {name}"
	log_msg = f"{speak_msg}  {_now()}"
	_write(store.GIFTS, f"{display_name}: {count} {name}  {_now()}", event.user, display_name)
	if _settings.events.get("gifts", False):
		_log_to_events(log_msg, event.user, display_name, len("Gift: "))
	_announce("gifts", speak_msg)
	update_stats_file()


def _on_like(event):
	global total_likes
	_track_user(event.user)
	if event.total is not None:
		total_likes = event.total
	update_stats_file()

	user = event.user
	if user is None or not user.present:
		return
	raw_name = user.nickname if user.nickname else user.unique_id
	if not raw_name:
		return
	user_name = _clean_name(raw_name, user)
	if not user_name:
		return

	key = _top_key(user, user_name)
	_top_people[key] = (user, raw_name)
	top_likers[key] = top_likers.get(key, 0) + event.count
	like_manager.add(key, event.count)


def _on_share(event):
	_track_user(event.user)

	display_name = _clean_name(_display_name(event.user), event.user)
	if event.repost:
		# Translators: Announced when a user reposts the live, showing it to their followers. {name} is the user's name.
		msg, at = _with_name(_("{name} reposted the live"), display_name)
	else:
		# Translators: Announced when a user shares the live stream. {name} is the user's name.
		msg, at = _with_name(_("{name} shared the live"), display_name)
	global total_shares
	total_shares += 1
	update_stats_file()
	if viewers.ignored(event.user):
		return
	_write(store.SHARES, f"{msg}  {_now()}", event.user, display_name, at)
	if _settings.events.get("shares", False):
		_log_to_events(f"{msg}  {_now()}", event.user, display_name, at)
	_announce("shares", msg)


def _on_join(event):
	global total_viewers
	_track_user(event.user)

	display_name = _clean_name(_display_name(event.user), event.user)
	# By the viewer, not the name: renamed in the live, they are no new visitor.
	visitor = viewers.key_of(event.user) or display_name
	if visitor in visitors:
		return
	visitors.add(visitor)

	total_viewers = len(visitors)
	if viewers.ignored(event.user):
		update_stats_file()
		return
	_write(store.VISITORS, f"{display_name}  {_now()}", event.user, display_name)
	if _settings.events.get("visitors", False):
		# Translators: Announced when a user joins the live stream. {name} is the user's name.
		msg, at = _with_name(_("{name} joined"), display_name)
		_log_to_events(f"{msg}  {_now()}", event.user, display_name, at)
	msg = _("{name} joined").format(name=display_name)
	_announce("visitors", msg)
	update_stats_file()


def _on_viewer_count(event):
	global viewer_count
	if event.total is not None:
		viewer_count = event.total
	update_stats_file()


def _name_of(person):
	"""A name for the person: the host's, theirs cleaned, or the one remembered for their id."""
	if not person or not person.present:
		return None
	uid = person.user_id
	if person.nick_name:
		name = _clean_name(person.nick_name, person)
		if name:
			_remember_user(uid, _original_name(person.nick_name, person), person.unique_id)
			return name
	return _known_name(uid)


def _known_name(uid):
	if not uid:
		return None
	return viewers.custom_name(str(uid)) or _known_users.get(str(uid))


def _known_person(uid):
	"""A person known by id only, as the add-on has seen them, by their own name: the
	host's is not to take its place (F86)."""
	viewer = viewers.known(str(uid))
	name = _known_users.get(str(uid)) or (viewer.name if viewer else None)
	handle = _known_handles.get(str(uid)) or (viewer.handle if viewer else None)
	return events.Person(True, uid, name, name, handle)


REQUEST_KINDS = (
	"LinkMicMethodEvent",
	"GuestInviteEvent",
	"LinkLayerEvent",
	"WebcastLinkLayerMessage",
	"WebcastLinkMicMethodMessage",
	"WebcastGuestInviteMessage",
)


def _newcomers(applied):
	"""The applicants not in the previous queue: a link layer list change carries
	the whole queue, and 1.8 named whoever in it it knew, often someone who had
	applied long before (F28). Nobody at the first queue: they applied before."""
	global _applicants
	current = {person.user_id: person for person in applied if person.user_id}
	previous, _applicants = _applicants, set(current)
	if previous is None:
		return []
	return [person for user_id, person in current.items() if user_id not in previous]


def _announce_named_applicants():
	"""The applicants whose name came after them: the link message naming the
	queue comes up to a second after the link layer change in the recordings."""
	now = time.time()
	for user_id, applied_at in list(_unnamed_applicants.items()):
		late = now - applied_at > NAME_WAIT
		name = None if late else _known_name(user_id)
		if late or name:
			del _unnamed_applicants[user_id]
			if name:
				_report_request(name, _known_person(user_id))


def _on_link(event):
	try:
		for person in event.named:
			_name_of(person)
		_announce_named_applicants()
		if event.kind == "LinkEvent":
			return
		if event.has_list_change:
			for person in _newcomers(event.applied):
				name = _name_of(person)
				if name:
					_report_request(name, _requester(person))
				elif person.user_id:
					_unnamed_applicants[person.user_id] = time.time()
			return

		user_name = who = None
		is_request = False

		def take(person):
			nonlocal user_name, who
			name = _name_of(person)
			if name:
				user_name, who = name, _requester(person)

		if event.has_apply:
			is_request = True
			take(event.applicant)

		if not user_name and event.has_invite:
			is_request = True
			take(event.invitee)

		if not user_name and event.user is not None:
			take(event.user)

		if not user_name and event.inviter_nickname:
			sanitized = _sanitize_name(event.inviter_nickname)
			if sanitized:
				user_name = sanitized
			is_request = True

		if not user_name:
			for person in event.display_people:
				take(person)
				if user_name:
					break

		if "Apply" in event.message_type or "APPLY" in event.message_type:
			is_request = True
		if event.m_type in ("1", "2"):
			is_request = True
		elif event.m_type == "8":
			return
		if event.kind in REQUEST_KINDS:
			is_request = True

		if is_request and user_name:
			_report_request(user_name, who)
	except Exception:
		log.exception("TikTok Live Reader: guest request")


def _requester(person):
	"""The person as the add-on knows them: a link layer list names people by id only."""
	if person.nick_name or not person.user_id:
		return person
	return _known_person(person.user_id)


def _report_request(user_name, person=None):
	if viewers.ignored(person):
		return
	now = time.time()
	if now - _requests_log.get(user_name, 0) < 10.0:
		return
	_requests_log[user_name] = now
	_prune_timestamps(_requests_log, 10.0)

	# Translators: Announced when someone requests to join the live stream. {name} is the user's name.
	speak_msg, at = _with_name(_("Guest request: {name}"), user_name)
	_write(store.REQUESTS, f"{user_name}  {_now()}", person, user_name)
	if _settings.events.get("requests", True):
		_log_to_events(f"{speak_msg}  {_now()}", person, user_name, at)
	_announce("requests", speak_msg)


def _on_fan_club(event):
	if event.user is None or viewers.ignored(event.user):
		return
	name = _clean_name(_display_name(event.user), event.user)
	# Translators: Written to the events file and announced when someone joins the host's fan club. {name} is their name, {number} their place in the fan club.
	msg, at = _with_name(_("{name} became fan number {number}"), name, number=event.number)
	if _settings.events.get("fan_club", True):
		_log_to_events(f"{msg}  {_now()}", event.user, name, at)
	_announce("fan_club", msg)


def _on_live_start(event):
	global live_started
	live_started = event.started
	viewers.live_started(event.started)
	update_stats_file()


def _on_live_state(event):
	if event.paused:
		# Translators: Announced when the live pauses, for example when the host leaves the TikTok app.
		msg = _("The live is paused")
	else:
		# Translators: Announced when a paused live goes on.
		msg = _("The live has resumed")
	# Each pause is written, also when the events file kept an earlier one.
	try:
		store.append(store.EVENTS, f"{msg}  {_now()}")
	except OSError:
		log.debugWarning("TikTok Live Reader: writing the events file", exc_info=True)
	announcer.say(msg)


_HANDLERS = {
	events.Comment: _on_comment,
	events.Follow: _on_follow,
	events.Share: _on_share,
	events.Gift: _on_gift,
	events.Like: _on_like,
	events.Join: _on_join,
	events.ViewerCount: _on_viewer_count,
	events.LinkMessage: _on_link,
	events.FanClubJoin: _on_fan_club,
	events.LiveState: _on_live_state,
	events.LiveStart: _on_live_start,
}


def handle(event):
	"""Handle an event once: TikTok sends some messages twice, and the library
	turns one message into more than one event of a kind (findings F4, F13)."""
	if event.message_id:
		key = (type(event), event.message_id)
		if key in _seen_messages:
			return
		_seen_messages.add(key)
	_HANDLERS[type(event)](event)
