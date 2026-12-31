# Findings in 1.8

IDs are referenced by `tests/test_known_issues.py`. "Pinned" means a test
holds today's behavior; "live" means it is only fixed once a recording
confirms it.

## Connection

Fixed in phase 3 (2026-10-13): F1, F2, F27, F15, F23, F3. The adapter runs the
client on an event loop of its own (`tiktok_adapter.Connection`) and stops it
by disconnecting and canceling on that loop, without waiting; each switch-on
is a run (`session._Run`) whose events and reports are dropped once it ended;
one stats thread per run; the plugin's connection callbacks and the speech
reader speak through `wx.CallAfter`, and a report of a session switched off
since is dropped. Measured in the sandbox on all three NVDA versions: NVDA
answers 0.13 s after switching off (was 2.85-2.90 s). The tests run in 25 s
instead of 85 and leave no event loop unclosed.

- F1 Pinned. `disconnect()` calls `client.stop()`, which does not exist; the error is
  swallowed and the websocket stays open until the stream ends.
- F2 Pinned. A connection left open by F1 shares `_should_run` with the next one: when
  its stream ends it reports "live ended" into the new session.
- F27 Pinned. Because of F1, `disconnect()` waits its full 3 s join for the
  connection thread. Scripts run on NVDA's main thread, so switching the
  add-on off while connected freezes NVDA for 3 s; so do closing NVDA and
  changing the user name in the settings during a session. Measured in real
  NVDA 2026.1.1, 2026.2 and 2026.3beta4: the next key is answered 2.85-2.90 s
  later.
- F3 `ui.message` and gesture rebinding (`_unbind_nav` in the failure and
  live-end callbacks) run on the connection thread instead of NVDA's main
  thread.
- F15 `_client_loop` is never the loop the client runs on (see library.md);
  each connection also leaves two event loops unclosed (ResourceWarning in the
  tests).
- F16 `DiggEvent` is imported unconditionally; TikTokLive 6.6.6+ has no such
  class, so updating the library would break connecting. Fixed: only
  `tiktok_adapter.event_classes()` imports event classes, `DiggEvent` as an
  optional one; the add-on runs on TikTokLive 7.0.1.
- F23 After a quick off/on, the old stats thread can keep running beside the
  new one (`_stop_event` is cleared again before it notices).
- F40 Fixed on 2026-11-12: a reconnection cut the recording in two. On the
  user's live of 2026-11-12 the connection dropped once, about 8 minutes in;
  the add-on reconnected within seconds, but `on_retry` stopped FFmpeg and the
  reconnection started a new file (01:19:10 to 01:27:23, then 01:27:30 to
  02:58:36; 7 s missing). FFmpeg reads the stream from TikTok's servers, not
  through the connection, so the recording now goes on while the add-on
  reconnects; it stops on switching off, when the live ends and when the
  retries give up. If FFmpeg ended by itself meanwhile, the reconnection still
  started a new file; since F45 the recording starts FFmpeg again itself.
  `tests/feed.py`'s end "drop" drops a replayed connection once.
- F44 Fixed on 2026-11-22: a connection TikTok closed cleanly was taken for the
  live's end. On the user's live of 2026-11-22 the add-on said "The live has
  ended" at 03:36:34, 2 h 40 min in, stopped the recording and archived the
  files, while the live went on (TikTok LIVE Studio's clock ran on; the
  recorder's own connection, made the same minute, got every message through
  to 04:20). No LiveEndEvent came and nothing at all in the messages around
  03:36; the library's `connect()` simply returned. The user switched on again
  at 03:51 and the cleared files started empty; 15 minutes went unfollowed.
  Without a LiveEndEvent, a clean end now asks TikTok whether the user is live
  (`tiktok_adapter.is_live`, the library's `is_live()`, a web request, not the
  sign server): live, it connects again as after a dropped connection
  ("Attempting to connect...", then "Connected to user"), keeping the run, the
  files, navigation and the recording; not live, the live has ended as before.
  When TikTok cannot tell, connecting again finds out: a reconnection that
  finds the user offline (`UserOfflineError`) after the run had been connected
  is the live's end too, not "Connection unsuccessful". `tests/feed.py`'s ends
  "close" and "drop-offline" replay both.
- F45 Fixed on 2026-11-22: FFmpeg ended by itself and the add-on did not
  notice. On the same live the first video holds 27 minutes, 00:56 to 01:23:33,
  of the 2 h 40 min the add-on believed it recorded ("Recording stopped" came
  only with F44's false end). Its error went with the next start's log; the
  second recording ended the same way at the live's real end, "Error during
  demuxing: I/O error", exit code 0 (no warning in NVDA's log either time).
  Nothing in the live's messages around 01:23. `recorder.LiveRecording` now
  looks at FFmpeg every second; when it ended by itself it takes the room info
  again (a fresh stream address) and starts FFmpeg into a part of its own
  (`<name> (2).mp4`), at once and then every 10 s, six tries. When the
  recording stops the parts are joined into the first file by FFmpeg's concat
  demuxer, copied, not encoded, in a thread of its own; the others go. When
  FFmpeg cannot be started again (the live has ended), the recording ends and
  says "Recording stopped". Checked with real FFmpeg on the host: a stream
  served by FFmpeg, killed 8 s in and served again, gave one MP4 of 21.4 s and
  one MP3 of 20.9 s. Left as it is: when NVDA closes during a join, FFmpeg
  finishes `<name> (joined).mp4` but nothing replaces the first file with it,
  so the parts, the joined copy and `(parts).txt` stay; nothing is lost.
  Seen live on 2026-11-29: at 04:21:33 FFmpeg ended ("Error during demuxing:
  I/O error") two seconds after two LinkLayer messages and a StreamStatus one;
  the room info still gave the same stream address, which answered 404 to all
  six tries (04:21:36 to 04:22:36), and "Recording stopped" was said. The room
  stayed `status` 2 with the address still 404 until TikTok ended it at
  04:26:36 (ControlMessage STREAM_ENDED). The video, one file, holds
  01:50:21 to 04:21:33 whole (2:31:12).
- F51 Fixed on 2026-12-05, found watching the user's live of that day: what
  the viewer menu's commands said ("Name saved", "Ignored only in this live",
  "Always ignored", "No longer ignored", "Profile link copied", "Original
  name restored") came 33-94 ms before NVDA said the window the focus went
  back to, which cut it (NVDA stops speech when the foreground changes): in
  every sandbox run of 2026-12-04 and on the live. The user chose no message
  at all ("Потвърждаваш и е ясно какво се случва"); the strings went from
  the catalogs and the strings file in pCloud (124, 125, 129-132) at his poll.
- F50 Fixed on 2026-12-05, found watching the user's live of that day: the
  rename dialog opened with the caret before the name and nothing chosen,
  so his three Backspaces deleted nothing and the new name went in front
  of the old one ("БениБена Къркова - Бени"; the second time he pressed End
  first). wx's TextEntryDialog chooses the text when it is made; showing it
  most likely sets the value again (TransferDataToWindow), which puts the
  caret at the start. The sandbox had pressed Control+A before typing and
  missed it. At the user's poll the name is chosen once the dialog is shown
  (`wx.CallAfter` before `ShowModal`), as in Windows' own renaming: typing
  replaces it, Backspace clears it, End goes to its end.
- F49 Fixed on 2026-12-03, at the user's poll after the Windows sessions'
  check of menus for cut speech: opening the viewer menu, NVDA began
  "Context menu" (in Bulgarian "Context меню", the name being Windows')
  and the first item, chosen by the Down the plugin sends, cut it 6-33 ms
  later: 48 of 48 openings in the sandbox runs of 2026-11-30, with
  Applications and Shift+F10, on all three NVDA versions and in both
  languages. The user chose to hear only the first item, as with Windows'
  menus opened by a letter (BST Radio's choice too): the menu's own focus is
  no longer passed on to NVDA (`event_gainFocus` returns without
  `nextHandler`), so only "Rename... r" is said.
- F48 Fixed on 2026-11-30, found by the sandbox before the viewer menu was
  published: opened with Applications while another program (Edge, which
  started by itself after updating) was in the foreground, the menu showed but
  NVDA had not the foreground, so the keyboard stayed with Edge (Down arrows
  and Enter went there, and further menus opened inside the first, which
  returned only when NVDA closed, with wx's "m_menuDepth > 0" assertion).
  Opened with NVDA+Shift+Control+M it worked, and Applications too after that:
  Windows lets a process take the foreground after input of its own, and
  NVDA without UIAccess (portable, as in the sandbox) gets that from the Shift
  and Control it lets through, while it keeps Applications whole. The plugin
  now joins the input of the foreground window's thread for the moment it
  takes the foreground (`popup.bring_to_front`, `AttachThreadInput`); then the
  menu opened with Applications first had the foreground and said "Rename...
  r". The same runs found Shift+F10 losing the menu: Shift pressed alone is a
  gesture of its own (it pauses speech), which the decider took for another
  key; modifiers alone are left out now.
- F47 Fixed on 2026-11-29, at the user's poll after that live: the six tries of
  F45 gave up after a minute, so a stream TikTok served again later while the
  room went on would not have been recorded. FFmpeg is now started again every
  10 s for as long as the recording goes on: until the plugin stops it (the
  live's end, switching off) or the room info's `status` is 4 (ended; 2 while
  live, and still 2 for the five minutes without a stream). Only the first try
  of each cut logs warnings, the rest go to the debug log; a failed start logs
  one warning, not two (its `stop()` no longer repeats the error). Checking it
  with real FFmpeg found the start's test too weak: FFmpeg was taken for
  recording when alive after 2 s, but an address that refuses the connection
  keeps it waiting 5.6 s on Windows before it fails, and writes nothing, so a
  25 s cut left five empty parts and broke the join. A start now counts once
  FFmpeg has written to its file (at most 15 s, then it is stopped), the join
  leaves out empty and missing parts, and a recording's name moves to the next
  second when the file is there already (two recordings in one second would
  have been written over by FFmpeg's `-y`, and the new test would have seen
  the old file's data). Real FFmpeg on the host, 25 s cut: one MP4 of 22.0 s
  in two parts; a short cut gave one MP3 of 21.5 s.

## Events

Fixed in phase 3 (2026-10-13): F4, F5, F6, F8, F13, F32, F33. Every event
carries TikTok's message id and `pipeline.handle` handles each (kind, id) once;
the text and one-second rules are gone, a person still counts once as a
follower and as a visitor. With kept text files, the history sent on connecting
is not logged again (F68).
`tools/check_addon.py` on the three 2026-10-13 lives, before -> after: comments
78 -> 102 of 102, 92 -> 96 of 97 (the one left is a sticker, F31) and 43 -> 45
of 45; shares 58 -> 71 of 71; the like sums that were off by a repeated message
are right.

- F4 Pinned. `_is_processed` looks for `msgId`, `id` and
  `base_message.msg_id`; the field is `base_message.message_id`, so
  deduplication by message id never happens and only the text checks below
  catch duplicates.
- F5 Pinned. The same comment from the same person is dropped for the rest
  of the session. The text check does catch something real: TikTok sends the
  history (messages from before connecting) twice, in the first frame and a
  few frames later, with the same message ids (recorded 2026-10-13). The fix is
  F4, deduplicating by message id, not dropping the check. Confirmed live with
  `tools/check_addon.py`: on a Bulgarian live 24 of 102 comments were lost
  (people repeating an unanswered question: one asked "кой град си" 7 times),
  3 of 97 and 2 of 45 on two other lives.
- F6 Pinned. `events.txt` drops a line identical to an earlier one (a second
  share, the same like count again), while the per-type file keeps it.
- F7 Fixed in phase 3: a gift is skipped only while the library says it is
  streaking (`GiftEvent.streaking`, false for gifts that cannot streak); the
  live check finds 18 of 18 gifts (was 17). Before: A gift that cannot streak (`type != 1`) is
  dropped when `repeat_end` is 0; the library treats only streakable gifts as
  streaking. Recorded 2026-10-13: of 73 gifts, the one that cannot streak
  ("Heart Me") came with `repeat_end` 0, so 1.8 lost it.
- F8 Pinned. The same gift with the same count from the same person within a
  second is logged once.
- F9 Fixed in phase 3: line breaks in a comment become spaces. Before: a new
  line inside a comment split the entry into two lines.
- F37 Fixed on 2026-10-14, as F9 for names: line breaks (including U+2028 and
  U+2029) in a name become spaces, cleaned or not (`_sanitize_name`); nothing
  else in raw names changes. Before: a visitor whose name had a U+2028 in it,
  on a live recorded that day, was one line for the add-on (it splits on
  newlines only) but two in Notepad and in `check_addon` (`splitlines`).
- F10 Fixed in phase 3: with names cleaned, a name cleaning would leave
  without a letter or digit becomes the person's handle (or stays as it is);
  names not cleaned stay exactly as they are. Before: entries such as ": hey"
  and empty follower lines. With names cleaned this was every name in Arabic,
  Thai, Vietnamese... script: on islam8qurann's live their visitors merged into
  one empty visitor (1679 instead of 1916) and their likes were dropped (158
  lines instead of 204); a name cleaned to "[] ." looked non-empty.
- F11 Fixed in phase 3: `session.disconnect` reports the pending sums. Before:
  likes still being summed (10 s timer per person) are dropped
  when the session ends: `like_manager.stop()` cancels the timers.
- F12 Fixed in phase 3: `session.disconnect` writes the top files before the
  plugin archives. Before: the top gifters and top likes files were written
  every 10 s but not at the end; a short session leaves them empty, an archive copies them
  stale.
- F13 The add-on listens to `SocialEvent` and to the derived
  `FollowEvent`/`ShareEvent`, so each follow and share is handled twice; the
  follower set and the one-second share check hide it.
- F38 Fixed on 2026-10-14: guest requests from people the add-on had not seen
  yet (no comment, join or like before) were dropped: the link layer lists
  the applicant queue by user id only. TikTokLive 7's `LinkEvent`
  (WebcastLinkMessage) lists the same queue with full users; in the 15 lives
  with applicants recorded by then its applicants were exactly the link
  layer's, named before or with the link layer change for 58 of 63 newcomers
  and at most 0.86 s after it for the other 5. The add-on now learns the
  names from it (`events.LinkMessage.named`) and waits up to `NAME_WAIT` (5 s)
  for a newcomer's name; `LinkEvent` is never a request itself and does not
  touch the queue. Requests against applications (`check_addon`): 33 of 50
  before, 45 of 50 after (errdhigogoli 15 to 16 of 17, saligullu0740 15 to 22
  of 25, islam8qurann 3 to 7 of 8, princearif710 5 of 5): now every newcomer
  in the queue, the rest being the queue found on connecting (people who
  applied before) and type 2 changes that brought nobody new. The user
  guide's limitation
  on requests from people without activity no longer holds.
- F39 Fixed on 2026-10-15, before release: after FFmpeg was downloaded behind
  `wx.ProgressDialog`, NVDA crashed when it exited, on all three versions: an
  access violation reading address 0 in `wxmsw32u_core_vc140_x64.dll` at
  +0xd8bcf, after "NVDA exit" (the minidump, read with the `minidump`
  package). NVDA then restarted and wrote its log anew, so the sandbox's log
  check passed; the agent now fails a run that leaves `nvda_crash.dmp` and
  keeps the log written while NVDA closed (`nvda-closing.log`). Not the new
  settings page (the settings scenario did not crash), not the recording
  (`recording-installed`, FFmpeg already there, did not crash), not
  `wx.PD_APP_MODAL` nor closing the dialog as NVDA's update download does
  (Hide, Destroy, postPopup): still crashed. `wx.GenericProgressDialog`, wx's
  own, does not, on all three. NVDA reads its title ("Downloading FFmpeg
  dialog") and Cancel, and beeps the gauge, but not the message under it.
- F25 Live. Guest requests carrying only `user_id` (LinkMicMethod) are not
  resolved to a name; real requests may use other message shapes. Needs
  recordings: all 277 LinkMicMethod messages recorded by 2026-10-13 are
  m_type 8 (fan tickets), which the add-on skips.
- F30 Fixed in phase 3: `store.py` writes and clears under one lock and reads
  with damaged characters replaced; the speech buffer is gone (F19). Before: Text files are appended from several threads (the
  connection thread, one like timer per person) without a lock; Windows emulates
  append as seek-to-end plus write, so two lines written at the same moment
  overwrite each other. Replaying a busy live left a like line cut in half,
  starting in the middle of an emoji. Navigation reads the files as strict
  UTF-8 and only catches OSError, so after such a line the file can no longer
  be browsed and NVDA stays silent on it for the rest of the session.
- F31 Live. A comment that is only a sticker or emote has empty text and is
  dropped. Kept as it is (user's decision, 2026-10-13): announcing it would need
  a new string.
- F32 Live. A second share by the same person within a second is dropped (the
  rule hides F13's double handling): one viewer sharing every 0.8 s lost 9 of
  10 shares.
- F33 Live. Besides the history, about 0.3-0.6 % of live messages arrive twice
  with the same id (joins, likes, gifts restrictions, viewer counts). Likes have
  no duplicate check at all, so a repeated like message is counted twice per
  person (and in top likes). Deduplicating every event by message id (F4)
  covers F5, F6, F8, F32 and F33 at once.
- F28 Fixed in phase 3: on a list change the applicants not in the previous
  queue are announced, by the name the add-on has seen for their id; nobody at
  the first queue. On islam8qurann's live (19 list changes, a queue of about 25)
  it finds the 7 newcomers and names those it knows (3 or 4, depending on what
  it saw before); 1.8 announced 8 requests, mostly of people who had applied
  long before, two of them twice. Before: A `LinkLayerEvent` list change carries the whole
  applicant queue (`list_content.user_list.applied_list`, user ids only) and the
  guests already linked. The add-on announces the first applicant whose name it
  has seen before, so on a busy live it names someone who applied earlier, not
  the newcomer; the new applicant is the id missing from the previous list.
  With one applicant the result is right, which is why it looked fine.

## NVDA integration

- F17 Fixed in phase 3: sounds play through `nvwave.WavePlayer` on the output
  device chosen in NVDA, at the add-on's volume (`setVolume`); the sandbox's
  settings scenario checks that a sound plays to its end. Before: sounds used
  `winsound` (Windows default device, not NVDA's output
  device) and scale volume in a Python loop over every sample.
- F18 Fixed in phase 3: the bundled library loads on the first switch-on, in
  the connection thread (`tiktok_adapter.runtime()`), the sound worker starts
  with the first session or the settings dialog; a test starts the plugin in a
  fresh interpreter and finds neither. Loading took 0.7 s on a fast machine;
  NVDA started in the sandbox in 4.5 s instead of 5.0-5.5. Before: importing
  the add-on at NVDA start imports TikTokLive and its
  dependencies, reads the settings and starts the sound thread, even when the
  add-on is never used.
- F19 Fixed in phase 3: texts for speech go through an in-memory queue to the
  speech reader, only while it runs. Before: speech went through
  `speechbuffer.json`, polled every 0.5 s, although writer and reader are in
  the same process; replaying a busy live in real time corrupted it (F30).
- F29 Fixed in phase 3: the settings file is read as `utf-8-sig`. Before: it
  was read as plain UTF-8: saved with a byte order
  mark (old Notepad, PowerShell 5's `-Encoding UTF8`), the first section header
  is not recognized, reading fails and every setting silently falls back to
  its default. Found by the sandbox, whose agent first wrote the file that way.
- F35 Fixed in phase 3: `gui.mainFrame.prePopup()`/`postPopup()` around the
  dialog; in the sandbox it now opens on the first press on all three NVDA
  versions. Before: the settings dialog was shown with `ShowModal()` alone, without
  `gui.mainFrame.prePopup()`/`postPopup()`. With portable NVDA (no UIAccess)
  Windows kept the first dialog behind the focused window ("Foreground took
  too long to change" in NVDA's log): nothing was spoken, keys went to the
  window behind, and since `_settingsDialog` was set, switching the add-on on
  was refused until the dialog was raised by pressing the shortcut again and
  then another key. NVDA's own dialogs (prePopup) came up at once. Installed
  NVDA may hide it; the fix is NVDA's way of showing a dialog.
- F20 Fixed in phase 2 step 1. Settings lived in three places kept in sync by
  hand: the ini file, `GlobalPlugin` attributes and `client` module globals.
  Now one `settings.Settings` owned by the plugin and handed to
  `client.apply_settings`; `connect()` still re-reads the file, as 1.8 did.
  The ini file is byte for byte what 1.8 wrote (compared for a missing, a
  partial and an odd file).
- F21 Fixed in phase 3: `logHandler.log` everywhere an exception was
  swallowed; a bug in handling an event is logged as an error with its
  traceback (`session` around `pipeline.handle`), expected failures (offline,
  a file that cannot be written, the signing server's limit) at debug-warning
  level. `feed.run_session` fails a test when the add-on logged an error, so
  the snapshots of the three lives also check that none is logged. Before:
  exceptions were swallowed without logging, so failures could not be
  diagnosed from NVDA's log.
- F22 Fixed in phase 3 with F30's lock. Before: clearing files (main thread)
  raced with handlers writing (connection thread).
- F24 Fixed in phase 3: one `scriptCategory = _("TikTok Live Reader")` for the
  plugin (an existing string), `_watcherThread` gone. Before: script categories
  differed (literal, translated, none), so the scripts
  are scattered in Input gestures. Dead code: `_watcherThread`, the inactive
  branch of `script_reportViewers` (`SpeechManager.speak`, `audioop` and the
  winsound constant shims went with phase 2 step 3, the shims also patched
  the shared `winsound` module, which has no `SND_SYNC`; `setup()` and
  `client.py`'s `__main__` block with step 5).
- F36 Fixed on 2026-10-14: TikTokLive's log (the client sets it to ERROR)
  reaches NVDA's as warnings ("TikTokLive: ..."), through
  `tiktok_adapter._LibraryLog`. Before: its own handler wrote to stderr, which
  NVDA logs as ERROR (`logHandler.redirectStdout`), with the error sound in
  NVDA's test builds. In 1.8 and 6.6.5 the same; on 7.0.1 a message that fails
  to decode is such an error (the type 18 link layer message before
  `_build_message_classes`). In 19 + 18 recorded lives no other library wrote
  to stderr.
- F41 Fixed on 2026-11-12: with the text files cleared on start (the default),
  switching on again kept, in memory, the line navigation had reached in the
  previous session in each file left for another. The new session's files
  start empty, so navigation said "No entries" until a file grew past that
  line, then went on from there, in the middle of the file. Now every file
  starts again at its first line when the files are cleared. Found while
  looking into the user's report from the live of 2026-11-12, which it does
  not explain: the first pause read fine (9 comments by then); after the
  second, 15-20 minutes later, only Ctrl+Shift+Down brought early lines again
  (Gergana's "Уникален си", line 8 of events.txt; Tony's greeting, line 21),
  as if the place had jumped back. The files were in order and whole (116
  lines, times rising, the stats counts matching). Only the add-on's keys and
  switching on move the place: switching on (this fix), another file and back
  (each keeps its own place; comments.txt also had exactly 9 lines then) and
  Ctrl+Shift+Home. His next live, 2026-11-14 (2 h 20 min), was watched with
  NVDA's log at input/output and the files followed every 1.5 s: 267
  navigation keys (189 Down, 40 Up, 2 End, 1 Home, 35 file switches), each
  said the line it should and the next in turn, and no file changed anything
  but its end; he heard no jump either. The log showed his way: while playing
  he turns NVDA's speech off (NVDA+S), and twice pressed Ctrl+Shift+Right
  before turning it on again, silently moving to Followers. A key pressed
  unheard like that is the likeliest cause of the jump, but it stays unproven.
  Watched the same way on 2026-11-22 (3 h 24 min, about 410 navigation keys):
  every key right again; F44-F46 were found then. And on 2026-11-29 (2 h 36 min,
  232 navigation keys): every key right; no reconnection came, so F44 was not
  exercised, and the only end said was the real one.
  With the files kept, the events file's line was not saved in
  `tiktokLiveReader-positions.json` (`TRACKED_KEYS` lacked it), so after NVDA
  restarted it started again at the first line; it is saved now. Ruled out:
  the text files folder on pCloud Drive (the user's `P:`): writing and reading
  a file there as the add-on does (490 lines in 150 s, 1400 reads) found every
  read whole and in order.
- F42 Fixed on 2026-11-12: the FFmpeg download's progress dialog
  (`wx.GenericProgressDialog`, F39) opened away from the middle of the screen,
  (-458, -169) px in the sandbox: wx centers it on its parent, NVDA's hidden
  main frame. `CentreOnScreen()` after creating it, (-1, 0) px; the question
  before it, NVDA's own message dialog, was already in the middle. The
  recording scenario measures both from the middle of the work area.
- F43 Fixed on 2026-11-16: closing NVDA after a live wrote stats.txt and the
  top lists again: `session.disconnect()` wrote them also when nothing was
  connected, the duration counted from the live's start to that moment. The
  user switched the add-on off at 03:57 on 2026-11-14 and NVDA restarted at
  04:43: "Duration: 3:07" for a live of 2:21 (the Backups copy was right).
  Now they are written only when a run ends. At the same time, at the user's
  poll, the stats lines go viewers, duration, visitors, followers, comments,
  likes, shares, gifts, diamonds (before: duration sixth, gifts far from
  diamonds).
- F46 Fixed on 2026-12-12 (below). pCloud Drive sometimes shows an older
  copy of a file just written. On 2026-11-22, with the text files in
  `P:\Documents\TikTok live`, the file watcher saw six times, 5 to 45 s after a
  line was written, the file without its last line; five times the line came
  back by itself, once the add-on wrote its next line in that moment and it took
  the lost line's place ("nz_randomm: 616 likes 01:02:14" is missing from
  events.txt and still in likes.txt). Appending seeks to the end Windows
  reports, which is the older copy's. The add-on's own reads saw the older
  copy too: "1 of 10" for a moment where the file had 11 lines. Not seen on
  2026-11-14, nor in F41's test. Asked whether the add-on should guard against
  it (rewriting a file whole when it is shorter than what was written), the
  user would rather not keep the files in a synchronized folder.
  On 2026-11-29 it showed at clearing: two seconds after the add-on emptied
  the files at connecting (01:50:09), events.txt read as the last session's
  1894 lines (ziki_music's) for 75 s; the add-on's first append (01:51:26) went
  into the empty file, so only pCloud's view was old. The user read nothing
  in those 75 s. On 2026-12-12 a line was lost for good: visitors.txt "Koko
  Ivanov 01:50:51" rolled back at 01:50:55 and never came back. Again that
  evening (the add-on of 01:30, without the fix below): gifts.txt "Светла
  Димова: 5 Rose 20:38:50" rolled back at 20:38:56 and never came back; it is
  in events.txt.
  Fixed on 2026-12-12 at the user's poll (he keeps the files in pCloud; his
  idea was to keep everything in memory and compare at switching off; he chose
  comparing all the time): `store.py` keeps each file's text as written
  (read from the file the first time, forgotten when the folder changes).
  Appending first compares the file's size with what was written; a file not
  as written gets the whole text from memory with the new line. While a
  session runs and 2 minutes after it ends a thread compares every file every
  5 s and writes again those not as written; then the memory is forgotten and
  the files are the truth again (a file kept from before is read from the
  folder). Navigation, the kept files' duplicate check, renaming and the
  Backups copy read the memory, not pCloud's view; closing NVDA checks once
  more. Only the size is compared: the older copies lacked lines.
  `tests/test_store.py`.

## The review of 2026-12-27

GPT-6.3-Astra read the whole code before 2.0 was published, at the user's wish
(20 findings, checked in the code before they were taken), and then the fixes
themselves twice (10 and 2 more, all taken, in the same items below). Fixed on 2026-12-27,
each with a test that failed before:

- F52 The text files could be lost while the folder or a file was out of reach
  (pCloud). A file whose first read failed was taken for empty, and the next
  line, or F46's check, wrote it over; now it is read again later and lines are
  only added to it. Making the missing files could empty one that could not be
  looked at; they are now made only where there is none. An event whose line
  could not be written was not spoken or sounded either; now it is, and the
  check writes the line once the folder is back. Lines for a file not read yet
  wait in memory (`store._waiting`) and follow what it holds. A session starting
  reads the files anew: renaming in the settings between two lives left their
  old text in memory, and it would have been written over changes made by hand
  (closing NVDA did so too; it checks the files only after a session).
- F53 With the chosen folder out of reach, the default one stands in, and what
  it held from earlier lives was cleared; it goes to its Backups first, and is not
  cleared when any file could not be read or copied (`store.put_aside`): the
  live then gets a folder of its own there, named by the time. Opening
  the settings meanwhile put the default folder in place of the chosen one.
- F54 A settings file missing or unreadable when the add-on was switched on
  meant the defaults, so the text files were cleared with "clear on start" off;
  the settings already loaded are used, as are those a failed save left newer
  than the file (saved at the next connecting). The settings and the viewers are written
  into a new file that takes the old one's place, so a power cut or a full disk
  leaves one of the two whole; two threads saving the viewers no longer write over each other.
- F55 Settings that could not be saved left the add-on's keys dead until NVDA
  started again: the dialog was never let go. A folder with "%" in its name was
  such a case (ConfigParser's interpolation, now off).
- F56 FFmpeg, slow to finish a recording, held NVDA for up to 5 s; it now ends
  in a thread of its own (closing NVDA waits for all of them, 6 s at most, or
  FFmpeg could be left running). Nor does a stop wait for a slow recordings folder.
- F57 A recording stopped while it was starting still started FFmpeg, for up to
  15 s, and with NVDA closed meanwhile until the live ended. Its late "could not
  start" also ended a recording started after it.
- F58 A recording's part that could not be looked at was left out of the joined
  file and then removed; now all the parts stay.
- F59 Reports on their way to the main thread when NVDA reloaded the add-ons
  could start a recording in the plugin already closed. The settings dialog,
  closed after the live had ended, started its session again.
- F60 Switching off, or auto speak off, waited up to 1 s for the speech
  reader's pause, and a text on its way was still spoken.
- F61 With auto speak off every event of a kind checked for it still waited its
  second in the sound queue: in a busy live old comments were spoken when auto
  speak came on, and sounds came late. A text waiting for its sound is not spoken
  either once auto speak was switched off and on.
- F62 Clearing the files left the likes being summed: they were written after it
  by the viewer's id, and the viewer's next likes were not; clearing now also
  waits for a report under way. With the files
  kept, a viewer's first likes were written with those of the session before.
- F63 A viewer renamed in the settings after the live was not found by the menu
  once NVDA started again (`tiktokLiveReader-lines.json` was not written). A line
  in a file out of reach during a rename stays known by its old name.
- F64 A live whose connection was lost for good was not archived, and clearing at
  the next start lost it. Archived since 2026-12-27, at the user's poll; a
  connection never made is still not.
- F65 With the files kept ("clear on start" off), the counters and the top lists
  went on from the live before until NVDA started again. At the user's poll the
  same day they start from zero in another live, and go on in the same one after
  switching off and on. A live is told by its room id, known before its first
  event (`pipeline.connected`; the five lives of his recorded each had their
  own). The top lists' files, always written whole, are emptied then.
- F66 Astra's review of F64 and F65, the same day:
  - a live restarted while connecting again lost the likes still being summed and
    the top lists of the one before: that one is finished first, and archived when
    archiving is on. The lines of both stay in the text files;
  - a session whose folder was out of reach as it ended was never archived, and
    clearing at the next start lost it: it is archived before that start clears,
    or, when it still cannot be, the new session gets a folder of its own (as
    F53). Not across a restart of NVDA;
  - a top list on its way to its file came back after the list was emptied;
  - with archiving switched on after a live, a connection never made was archived
    in that live's place;
  - navigation in the top lists went on from its place in another live's (as F41).

Found by Claude Fable, which read the whole code on 2026-12-28 at the user's
wish, and fixed the same day:

- F67 The add-on ran on Windows' secure screens too (sign-in, UAC), for someone
  who copied it there with NVDA's button for that. NVDA runs there as the system
  user, and the settings dialog's Browse, Export and Import open files. Now
  `__init__.py` gives NVDA an empty plugin in secure mode and imports nothing.
- F68 The one case left of F5: with the text files kept, a comment the same person
  had made in an earlier live was not written, counted or spoken in any later one,
  and no line of events.txt was written twice. Now only the history is compared
  with the kept comments. TikTok marks it (`is_history`), the library drops the
  mark from its events, so the adapter takes it from `WebsocketResponseEvent`. In
  the six recordings of lives joined under way the history is the last 6 or 7
  comments, nothing else, all marked, within 0.5 s, each with the id it had live;
  the user's own lives, joined as they start, have none. Two recordings of one live
  20 s apart, replayed in turn with the files kept, have the comments in both
  written once. Left: a comment from before connecting, the same as a kept one of
  another live, is not written (it would not be spoken either).
- F69 A viewers, lines or positions file that is JSON of another shape stopped the
  add-on from loading. What can be read of it is used. A viewers file that cannot be
  read at all is copied to `tiktokLiveReader-viewers.damaged.json` before it is
  first written over: the names in it are the user's.
- F70 A settings file that could be read but not written (read-only) gave the
  defaults, without the user name, until NVDA started again; one bad value in it
  (a word for a number) did the same, and the next saving made it so for good. A
  bad value now loses only itself. An imported file with one is still refused.
- F71 Switching on again during the puzzle's alarm stopped the rings to come, not
  the one under way (up to 8 s).

Fable's smaller findings, fixed the same day:

- F72 A follow or share without a user was an error in the log and was not written:
  the library gives None for a user TikTok did not send. It is "someone"'s now, as a
  gift's is, each counted; a user without a name has their handle, as in comments.
- F73 An unexpected error (anything but a file out of reach) ended the thread that
  writes the stats and the top lists for the rest of the session. It is logged, and
  the next writing comes as usual.
- F74 A name with a line break in an imported (or edited) viewers file split the
  lines of the text files. The names read from a file are of one line now.
- F75 The handle was put in the profile's link as it came. It is quoted now, so
  that it stays a part of the address.
- F76 With the place where navigation stopped past the end of the file, the arrows
  said "No entries" until Home or End. It happens to a file shortened since, and in a
  live to the top lists, when a viewer in them is ignored. They go to the last line.
- F77 Each key pressed in NVDA was looked up a second time for the viewer menu
  (`scriptHandler.findScript`), also with the add-on off. Only while on now.
- F78 Closing the settings while Learn sounds ran left an error in the log: its
  thread named the button of a dialog that was gone. Moving the volume slider in the
  two seconds before the first sound had no effect; it has.
- F79 The volume slider changes the volume at once, to be heard, and Cancel left it
  so until the settings were read again. Cancel brings it back.

Found by GPT-6.3-Astra and Claude Fable in their reviews before publishing, the same
day, each proved by a test that failed before its fix:

- F80 With the folder out of reach (pCloud off) for more than two minutes after the
  live, what could not be written was forgotten, and the archive made at the next
  start lacked it. It is kept until it is written, or NVDA closes. Changing the
  folder meanwhile still loses it.
- F81 With the files kept, the first key at a file read it on the main thread, and
  waited while a slow folder kept a writer. The guard's thread reads them all as the
  session starts.
- F82 With the files kept, switching on for a host who is not live wrote the stats of
  the live before again: its duration went on to that moment (F43 once more), and
  after a restart of NVDA all were nought. A run writes only once it was connected.
- F83 Clearing the files in a live left "Duration: 0:00" until the next connection.
- F84 The viewer menu took the viewer from the line's place, and a top list, written
  again every 10 s, could have another viewer there by then: the menu is of the
  viewer whose line was said.
- F85 Half a character (a lone surrogate, which JSON can hold) in an imported or
  edited viewers file could not be written to a text file: the guard's thread ended,
  and the viewers were not saved again. It becomes "?".
- F86 A renamed viewer known only by id (a guest request) was remembered with the
  host's name for them as their own: restoring the original name gave it back.
- F87 A settings file that cannot be read at all gives the defaults, and the next
  saving ended what it held. It is copied to `tiktokLiveReader.damaged.ini` first, as
  the viewers' is (F69).
- F88 The top lists were written every 10 s also when nothing in them had changed
  (pCloud uploads each writing), and each of their lines with an older count stayed
  known to the viewer menu: in a busy live those would push the lines of the first
  comments out (50,000 are kept). Only a changed file is written, and only the lines
  in it are known.
- F89 Smaller ones: a top list that cannot be written no longer stops the other; a gift
  or a visitor without a name has their handle, as in F72; the menu does not join
  the input of a window that does not answer (NVDA would wait for it; from the
  code, not seen); the speech reader starts with a session, not with NVDA (F18).

Behavior changed at the user's poll of the same day, from the same reviews:

- F90 A live lost while it was read (the internet gone) was given up after the tries
  of the settings, some 6 s for 3 of them: the add-on went off and the recording
  stopped. It is tried for two minutes at least, every 10 s after those tries (the
  signing server limits them), and "Attempting to connect..." is said once. The
  settings' count is for the first connection, and holds for a lost one when it
  takes longer. The recording can be stopped meanwhile.
- F91 With "Start recording when connected" on, a recording the user stopped started
  again after a reconnection. It stays stopped to the end of that live, unless they
  start it again.
- F92 The puzzle's alarm had the volume of the sounds, which may be 0, and its slider
  is hidden while they are off: at least 50 now.
- F93 A folder on a network in an imported file was looked for at once: NVDA waited
  for it, and Windows would sign in to a stranger's server. Only one on a
  drive with a letter is taken now, else this computer's stays; Browse still takes
  a network's.

GPT-6.3-Astra then read these fixes alone and found eight faults in them, all right:

- F94 The files read ahead (F81) could be older copies, and a check wrote them over the
  newer ones, also when no connection was made. A file the add-on has only read is
  read again when it changes and before its first line, and the longer of the two
  texts holds, as the files only grow. It is read once more after that line, and the
  fullest text with the line at its end holds from then on (six more cases of
  Astra's, in a second and a third reading). The reading held the lock the main thread takes as the session
  starts: it holds none now. The first key at a file not read yet still waits for a
  slow folder, as does the look whether the folder is there when a file is empty.
- F95 A top list whose writing failed stayed old when its new text had the same size
  (F88 compared sizes): a failed writing is remembered.
- F96 "C:" or "C:folder" in an imported file was taken for a folder of this computer,
  and OK put the default folder in its place (F93): only a whole path is taken.
- F97 A recording stopped by hand in one live, then in another, started again back in
  the first (F91): each such live is remembered.
- F98 The menu did not open for the viewer said last when their top list was empty by
  then: ignored in this live as its only one, they could not be taken back there.
- F99 The top lists' new lines were known before their old ones were forgotten: with
  50,000 lines kept, each writing pushed comments out (F88). The two minutes and the
  pauses of F90 have a test now.
- F100 Fixed on 2026-12-31, found by a test that failed 5 times in 20 since F94-F99: the
  first line added to a file kept from before was out of navigation's sight while the file
  was read again ("3 of 3" for "3 of 4"), a moment on a disk, longer in a slow folder. It
  leaves the waiting lines only once it is in memory.
- F101 Fixed on 2026-12-31, before anyone had it: the question about a newer FFmpeg comes
  from a timer, so Windows did not let NVDA (without UIAccess) take the foreground: it
  opened behind the window in front, unsaid (2 of 3 sandbox runs; "Foreground took too
  long to change"). Shown as the viewer's menu is (F48).

Not taken, as rare or small beside their cost: a live restarted while connecting again
whose archive fails (the lines stay in the files, its top lists are lost); a recording
stopped within the second its new part starts (that second is lost); switching off
between the connection and its report; an event of the session before finishing its
two writings in the next one.

Navigation no longer waits while a slow folder holds a writer at its file, but
making, clearing and archiving the files is still done by the main thread. Not
taken: two viewers with one name whose lines are the same to the second share
the line (the menu acts on the later one), and comparing the files' content, not
only their size (F46).

## Not issues

- F26 (likes counted twice through `LikeEvent` and `DiggEvent`): 1088 like
  messages recorded on 2026-10-13, no `WebcastDiggMessage` at all.
- Double spaces inside a comment do not break the time stamp split: it splits
  from the right.
