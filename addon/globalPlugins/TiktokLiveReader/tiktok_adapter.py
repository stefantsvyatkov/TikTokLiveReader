"""Everything that knows TikTokLive: the bundled copy, the client, and turning the
library's events into the add-on's own (events.py). A follow or share reaches
the pipeline as itself and as a social message; the pipeline handles each
message once by its id. Reads TikTokLive 6 and 7 (docs/dev/library.md)."""

import asyncio
import contextlib
import logging
import sys
import threading
from pathlib import Path

from logHandler import log

from . import events, recorder, vendor

LIB_DIR = Path(__file__).resolve().parent / "lib"
# TikTok's status for the room info of an age restricted live asked without signing in.
AGE_RESTRICTED = 4003110
_runtime = None
_runtime_lock = threading.Lock()

LINK_EVENTS = ("LinkLayerEvent", "LinkMicMethodEvent", "GuestInviteEvent", "LinkEvent")
# NVDA's own copies, used while a live runs; any version serves httpx.
SHARED = ("certifi", "idna")


def runtime():
	"""The bundled library, loaded on first use: it takes 0.7 s or more, which
	NVDA's start should not pay when the add-on is not used (F18)."""
	global _runtime
	with _runtime_lock:
		if _runtime is None:
			loaded = vendor.load(
				LIB_DIR, "TikTokLive", "httpx", "websockets", optional=("google.protobuf",), shared=SHARED
			)
			with vendor.scope(loaded):
				_build_message_classes()
			_route_library_log()
			_runtime = loaded
		return _runtime


class _LibraryLog(logging.Handler):
	"""TikTokLive's log in NVDA's. Its own handler writes to stderr, which NVDA
	logs as errors, with the error sound in test builds."""

	def emit(self, record):
		try:
			text = f"TikTokLive: {self.format(record)}"
		except Exception:
			return
		(log.warning if record.levelno >= logging.ERROR else log.debugWarning)(text)


def _route_library_log():
	logger = logging.getLogger("TikTokLive")
	for handler in list(logger.handlers):
		logger.removeHandler(handler)
	logger.addHandler(_LibraryLog())
	logger.propagate = False


def _build_message_classes():
	"""Build now the TikTokLiveProto classes pydantic left for their first use,
	where it would resolve their types with the caller's names too, and some
	messages could not be decoded (docs/dev/library.md). TikTokLive 6 has none."""
	try:
		import betterproto2
		from pydantic.dataclasses import rebuild_dataclass
	except ImportError:
		return
	for name, module in list(sys.modules.items()):
		if name.partition(".")[0] != "TikTokLiveProto":
			continue
		for value in list(vars(module).values()):
			if (
				isinstance(value, type)
				and issubclass(value, betterproto2.Message)
				and value.__module__ == name
				and not getattr(value, "__pydantic_complete__", True)
			):
				rebuild_dataclass(value, raise_errors=False, _parent_namespace_depth=0)


def library_scope():
	"""The bundled TikTokLive and its dependencies importable by their names."""
	return vendor.scope(runtime())


def _optional(module, *names):
	"""The named classes, or None for all of them when one is missing."""
	try:
		return {name: getattr(module, name) for name in names}
	except AttributeError:
		return dict.fromkeys(names)


def event_classes():
	"""The client class and the event classes the add-on listens to; raises when
	the library cannot be loaded."""
	with library_scope():
		import TikTokLive.events as module
		from TikTokLive import TikTokLiveClient
		from TikTokLive.events import (
			CommentEvent,
			ConnectEvent,
			FollowEvent,
			GiftEvent,
			JoinEvent,
			LikeEvent,
			WebsocketResponseEvent,
		)

		classes = {
			"TikTokLiveClient": TikTokLiveClient,
			"CommentEvent": CommentEvent,
			"ConnectEvent": ConnectEvent,
			"FollowEvent": FollowEvent,
			"GiftEvent": GiftEvent,
			"JoinEvent": JoinEvent,
			"LikeEvent": LikeEvent,
			"WebsocketResponseEvent": WebsocketResponseEvent,
		}
		# Gone in TikTokLive 7 (1.8 imported DiggEvent unconditionally, F16).
		classes.update(_optional(module, "DiggEvent"))
		classes.update(_optional(module, "CommentsEvent"))
		classes.update(_optional(module, "EmoteChatEvent"))
		classes.update(_optional(module, "ScreenChatEvent"))
		classes.update(_optional(module, "ViewerUpdateEvent", "RoomUserSeqEvent"))
		if classes["ViewerUpdateEvent"] is None:
			classes.update(_optional(module, "RoomUserSeqEvent"))
		for name in (
			"ShareEvent",
			"SocialEvent",
			"LiveEndEvent",
			"LivePauseEvent",
			"LiveUnpauseEvent",
			"RoomEvent",
		) + LINK_EVENTS:
			classes.update(_optional(module, name))
	return classes


def new_client(username, classes, deliver, on_connected, on_live_end):
	"""A connection to ``username``'s live that calls ``deliver`` with each of the
	add-on's events, ``on_connected(room)`` when connected (``room`` is the live's id) and ``on_live_end(puzzle)``
	when the live ends, ``puzzle`` telling whether TikTok ended it for its
	verification puzzle."""
	with library_scope():
		client = classes["TikTokLiveClient"](unique_id=username)

		def listen(event, convert):
			async def listener(library_event):
				converted = convert(library_event)
				if converted is not None:
					deliver(converted)

			client.add_listener(event, listener)

		# TikTok marks the history; the library drops the mark from its events, but
		# gives the whole response before them.
		history = set()

		async def response(library_event):
			history.update(message.msg_id for message in library_event.raw.messages if message.is_history)

		client.add_listener(classes["WebsocketResponseEvent"], response)
		for name in ("CommentEvent", "CommentsEvent", "EmoteChatEvent", "ScreenChatEvent"):
			if classes[name]:
				listen(classes[name], lambda library_event: _comment(library_event, history))
		listen(classes["FollowEvent"], _follow)
		listen(classes["GiftEvent"], _gift)
		listen(classes["LikeEvent"], _like)
		if classes["DiggEvent"]:
			listen(classes["DiggEvent"], _like)
		listen(classes["JoinEvent"], _join)
		for name, convert in (("ShareEvent", _share), ("SocialEvent", _social)):
			if classes[name]:
				try:
					listen(classes[name], convert)
				except Exception:
					pass
		for name in ("ViewerUpdateEvent", "RoomUserSeqEvent"):
			if classes[name]:
				listen(classes[name], _viewer_count)
		for name in LINK_EVENTS:
			if classes[name]:
				listen(classes[name], _link)
		for name, convert in (
			("RoomEvent", _room),
			("LivePauseEvent", _paused),
			("LiveUnpauseEvent", _resumed),
		):
			if classes[name]:
				listen(classes[name], convert)

		async def connected(library_event):
			on_connected(client.room_id)
			started = await _live_start(client)
			if started:
				deliver(events.LiveStart(0, started))

		async def live_ended(library_event):
			on_live_end(ended_by_puzzle(library_event))

		client.add_listener(classes["ConnectEvent"], connected)
		if classes["LiveEndEvent"]:
			client.add_listener(classes["LiveEndEvent"], live_ended)
	return Connection(client)


def room_info(username):
	"""The room info of ``username``'s live (stream addresses, start time): TikTok
	requests, not the sign server. Runs a loop of its own, so call it from a worker
	thread; raises recorder.AgeRestricted for an age restricted live, and something
	else when it cannot be fetched."""

	async def fetch(client_class, webcast_url):
		client = client_class(unique_id=username)
		try:
			return await _room_info(client, webcast_url)
		finally:
			await client.web.close()

	with library_scope():
		from TikTokLive import TikTokLiveClient
		from TikTokLive.client.web.web_settings import WebDefaults

		return asyncio.run(fetch(TikTokLiveClient, WebDefaults.tiktok_webcast_url))


async def _room_info(client, webcast_url):
	room_id = int(await client.web.fetch_room_id_from_api(client.unique_id))
	client.web.params["room_id"] = str(room_id)
	try:
		return await client.web.fetch_room_info()
	except Exception as error:
		# The library's AgeRestrictedError is no proof (docs/dev/library.md); TikTok's
		# status, which the library does not keep, is.
		if type(error).__name__ == "AgeRestrictedError":
			response = await client.web.get(
				url=webcast_url + "/room/info/", extra_params={"room_id": str(room_id)}
			)
			if response.json().get("status_code") == AGE_RESTRICTED:
				raise recorder.AgeRestricted(client.unique_id) from error
		raise


def is_live(username, classes):
	"""Whether ``username`` is live now: a TikTok request, not the sign server. Runs a
	loop of its own, so call it from a worker thread; raises when it cannot tell."""

	async def fetch(client_class):
		client = client_class(unique_id=username)
		try:
			return bool(await client.is_live())
		finally:
			await client.web.close()

	with library_scope():
		return asyncio.run(fetch(classes["TikTokLiveClient"]))


def is_offline(error):
	"""Whether ``error`` is the library's saying the user is not live."""
	return type(error).__name__ == "UserOfflineError"


async def _live_start(client):
	"""When the live started, from the room info, or else from the room id request
	(an age restricted live has no room info without signing in): TikTok requests,
	not the sign server, made apart from connecting so that their failing does not
	stop the connection. None when neither tells."""
	try:
		info = await client.web.fetch_room_info()
		started = int((info or {}).get("create_time") or 0)
	except Exception:
		log.debugWarning("TikTok Live Reader: no room info", exc_info=True)
		started = 0
	if started:
		return started
	try:
		data = await client.web.fetch_room_id_from_api.fetch_user_room_data(
			web=client.web, unique_id=client.unique_id
		)
		return int(((data or {}).get("data") or {}).get("liveRoom", {}).get("startTime") or 0) or None
	except Exception:
		log.debugWarning("TikTok Live Reader: no start time", exc_info=True)
		return None


class Connection:
	"""One connection: the library's client and the event loop it runs on, in the
	thread that calls ``run``. 1.8 ran it in a loop nobody kept, so switching off
	could not close it (F1) and waited 3 s for it (F27)."""

	def __init__(self, client):
		self.client = client
		self._loop = None
		self._task = None
		self._stopping = False

	def run(self):
		"""Connect and handle the live until it ends, the connection drops or
		``stop`` is called; raises when connecting fails."""
		loop = asyncio.new_event_loop()
		asyncio.set_event_loop(loop)
		try:
			with library_scope():
				self._task = loop.create_task(self._connect())
				self._loop = loop
				try:
					loop.run_until_complete(self._task)
				except asyncio.CancelledError:
					pass
				finally:
					_close_loop(loop, self.client)
		finally:
			asyncio.set_event_loop(None)

	async def _connect(self):
		if not self._stopping:
			await self.client.connect()

	def stop(self):
		"""Close the connection, from any thread; returns at once."""
		self._stopping = True
		loop = self._loop
		if loop is not None and loop.is_running():
			with contextlib.suppress(RuntimeError):
				asyncio.run_coroutine_threadsafe(self._shut_down(), loop)

	async def _shut_down(self):
		with contextlib.suppress(Exception):
			await self.client.disconnect()
		# Disconnecting ends a connected client's task; cancel only one still
		# connecting. TikTokLive 7's connect() reacts to a cancel by running its
		# loop again, which fails inside the running loop.
		if self._task is not None and not self._task.done():
			await asyncio.wait({self._task}, timeout=2)
			self._task.cancel()


def _close_loop(loop, client):
	"""Leave nothing running on the loop and close it (F15)."""
	with contextlib.suppress(Exception):
		loop.run_until_complete(client.web.close())
	pending = [task for task in asyncio.all_tasks(loop) if not task.done()]
	for task in pending:
		task.cancel()
	with contextlib.suppress(Exception):
		loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
	with contextlib.suppress(Exception):
		loop.run_until_complete(loop.shutdown_asyncgens())
	loop.close()


def _common(event):
	"""The part every message shares: ``base_message`` in TikTokLive 6, ``common`` in 7."""
	return getattr(event, "base_message", None) or getattr(event, "common", None)


def message_id(event):
	common = _common(event)
	return getattr(common, "message_id", None) or getattr(common, "msg_id", None) or 0


def _first(value, names):
	"""The first of the attributes ``value`` has, None when it has none of them."""
	for name in names:
		if hasattr(value, name):
			return getattr(value, name)
	return None


def _person(user):
	"""A user (``nick_name`` in TikTokLive 6, ``nickname`` in 7) or a player in a
	link layer list (only ``uid`` in 6, ``user_id`` in 7)."""
	if user is None:
		return None
	return events.Person(
		present=bool(user),
		user_id=_first(user, ("id", "uid", "user_id")),
		nick_name=_first(user, ("nick_name", "nickname")),
		nickname=getattr(user, "nickname", None),
		unique_id=_first(user, ("unique_id", "display_id")),
	)


def _user(event):
	return _person(getattr(event, "user", None))


COMMENT_TEXT_ATTRIBUTES = ("comment", "content", "text", "msg", "message")


def _comment_text(event):
	"""The text however the comment-like event carries it, a falsy value without."""
	for name in COMMENT_TEXT_ATTRIBUTES:
		value = getattr(event, name, None)
		if value:
			return value
	parts = getattr(event, "comments", None)
	if isinstance(parts, (list, tuple)) and parts:
		joined = " ".join(str(part) for part in parts if part is not None).strip()
		if joined:
			return joined
	display_text = getattr(event, "display_text", None)
	return getattr(display_text, "default_pattern", None) or getattr(display_text, "key", None)


def _comment(event, history=()):
	number = message_id(event)
	return events.Comment(number, _user(event), _comment_text(event), number in history)


def _follow(event):
	return events.Follow(message_id(event), _user(event))


def _share(event, repost=False):
	return events.Share(message_id(event), _user(event), repost)


def _social(event):
	action = getattr(event, "action", None)
	display_text = getattr(event, "display_text", None) or getattr(_common(event), "display_text", None)
	key = getattr(display_text, "key", "").lower()
	pattern = getattr(display_text, "default_pattern", "").lower()
	if action == 4 or "repost" in key or "repost" in pattern:
		return _share(event, repost=True)
	if action == 3 or "share" in key or "share" in pattern:
		return _share(event)
	if action == 1 or "follow" in key or "follow" in pattern:
		return _follow(event)
	return None


FAN_CLUB_JOINED = "pm_mt_fan_live_joined_comment"


def _room(event):
	"""A new fan club member, from TikTok's notices in the live; other notices
	are left out."""
	display_text = getattr(_common(event), "display_text", None)
	if getattr(display_text, "key", "") != FAN_CLUB_JOINED:
		return None
	user, number = None, ""
	for piece in getattr(display_text, "pieces", None) or ():
		value = getattr(piece, "user_value", None)
		if user is None and getattr(value, "user", None) is not None:
			user = _person(value.user)
		elif getattr(piece, "string_value", ""):
			number = piece.string_value
	return events.FanClubJoin(message_id(event), user, number)


def ended_by_puzzle(event):
	"""Whether TikTok ended the live because the host's phone did not pass its
	verification puzzle: the end's punishment names a captcha."""
	punish = getattr(event, "punish_info", None)
	return getattr(punish, "punish_reason", "") == "captcha"


def _paused(event):
	return events.LiveState(message_id(event), paused=True)


def _resumed(event):
	return events.LiveState(message_id(event), paused=False)


def _streaking(event, gift):
	try:
		return bool(event.streaking)
	except Exception:
		# A plain Gift has no ``streakable``; the library's rule: type 1 can streak.
		return getattr(gift, "type", 1) == 1 and not getattr(event, "repeat_end", True)


def _gift(event):
	gift = getattr(event, "gift", None)
	return events.Gift(
		message_id=message_id(event),
		user=_user(event),
		streaking=_streaking(event, gift),
		repeat_count=getattr(event, "repeat_count", 1),
		name=getattr(gift, "name", "Gift"),
		diamond_count=getattr(gift, "diamond_count", 0),
	)


def _like(event):
	total = None
	for name in ("totalLikeCount", "total", "totalDiggCount"):
		if hasattr(event, name):
			total = getattr(event, name)
			break
	increment = next(
		(
			getattr(event, name)
			for name in ("likeCount", "count", "diggCount", "increment", "delta")
			if hasattr(event, name)
		),
		0,
	)
	count = increment if isinstance(increment, int) and increment > 0 else 1
	return events.Like(message_id(event), _user(event), total, count)


def _join(event):
	return events.Join(message_id(event), _user(event))


def _viewer_count(event):
	if hasattr(event, "m_total"):
		return events.ViewerCount(message_id(event), event.m_total)
	if hasattr(event, "total"):
		return events.ViewerCount(message_id(event), event.total)
	if hasattr(event, "viewer_count"):
		return events.ViewerCount(message_id(event), event.viewer_count)
	return events.ViewerCount(message_id(event), None)


def _as_int(value):
	try:
		return int(value)
	except (TypeError, ValueError):
		return value


def _link(event):
	try:
		has_apply = hasattr(event, "apply_content") and event.apply_content is not None
		has_invite = hasattr(event, "invite_content") and event.invite_content is not None
		display_people = []
		if _common(event):
			display_text = getattr(_common(event), "display_text", None)
			if display_text and hasattr(display_text, "pieces") and display_text.pieces:
				for piece in display_text.pieces:
					value = getattr(piece, "user_value", None)
					if value and hasattr(value, "user"):
						display_people.append(_person(value.user))
		# TikTokLive 6 / 7: list_content / list_change_content, list_change_type /
		# type, user_list / list, link_user / user.
		content = _first(event, ("list_content", "list_change_content"))
		named = []
		if type(event).__name__ == "LinkEvent":
			for group in ("applied_users", "linked_users", "connecting_users"):
				for item in getattr(content, group, None) or ():
					person = _person(getattr(item, "user", None))
					if person:
						named.append(person)
			content = None
		has_list_change = bool(content)
		change_type = None
		applied = []
		if has_list_change:
			change_type = _first(content, ("list_change_type", "type"))
			user_list = _first(content, ("user_list", "list"))
			if user_list and getattr(user_list, "applied_list", None):
				for application in user_list.applied_list:
					player = _first(application, ("link_user", "user"))
					if player:
						applied.append(_person(player))
		message_type = str(getattr(event, "message_type", ""))
		m_type = str(getattr(event, "m_type", getattr(event, "mType", "")))
		if type(event).__name__ == "LinkMicMethodEvent" and not hasattr(event, "m_type"):
			# TikTokLive 7 calls 6's m_type message_type (8: fan tickets, skipped).
			m_type, message_type = str(_as_int(event.message_type)), ""
		return events.LinkMessage(
			message_id=message_id(event),
			kind=type(event).__name__,
			has_apply=has_apply,
			applicant=_person(_first(event.apply_content, ("applicant", "applier"))) if has_apply else None,
			has_invite=has_invite,
			invitee=_person(getattr(event.invite_content, "invitee", None)) if has_invite else None,
			user=_person(event.user) if hasattr(event, "user") else None,
			inviter_nickname=getattr(event, "inviter_nickname", None),
			display_people=tuple(display_people),
			has_list_change=has_list_change,
			list_change_type=None if change_type is None else _as_int(change_type),
			applied=tuple(applied),
			message_type=message_type,
			m_type=m_type,
			named=tuple(named),
		)
	except Exception:
		log.debugWarning(f"TikTok Live Reader: unexpected {type(event).__name__}", exc_info=True)
		return None
