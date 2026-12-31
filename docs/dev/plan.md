# Version 2.0

Stabilization and restructuring, agreed 2026-10-13. No new user-facing
strings; behavior changes only where a finding is proven by a test or by a
live recording.

## Decisions

- Minimum NVDA 2026.1.1 since 2026-12-30, 2026.1 before (Python 3.13, 64-bit only); `lastTestedNVDAVersion`
  2026.3.3, tested on it the same day. 2026.3 keeps `BACK_COMPAT_TO = 2026.1` and has no
  breaking add-on API changes.
- Settings stay in the separate `tiktokLiveReader.ini` in NVDA's config
  folder (not `config.conf`: changes would go into whichever profile is
  active; `registerSection(isBaseOnly=True)` only exists from 2026.3).
- The settings dialog stays the user's own; it is stabilized, not replaced.
- Code style follows the NVDA add-on template (tabs, ruff, line length 110),
  applied in one commit of its own.
- TikTokLive 6.6.5 vs 7.0.1 is decided on data: both decode the same recorded
  raw messages. 7.x needs pydantic-core (compiled; one cp313 win_amd64 build
  suffices with the 2026.1 minimum) and is AGPL-3.0 with an integration
  exception.
- Live tests never use the user's own live: busy public lives are recorded
  raw, controlled cases are real recorded messages with one field changed,
  and the live page's chat is a second, library-independent source.

## Phases

1. Safety net - [x] tests that pin 1.8's event pipeline; [x] tests for the
   scripts, navigation, positions, archive and settings file; [x] raw live
   recorder and replay; [x] library comparison (no decoding difference for the
   add-on; recommendation: stay on 6.6.5, isolate the library in one module);
   [x] Windows Sandbox with NVDA 2026.1.1, 2026.2 and 2026.3beta4 running the
   add-on; [x] CI workflow (passes on GitHub); [x] replay of the three live
   recordings through 1.8 (F5, F7, F30-F33 confirmed or found).
   Decided afterwards: upgrade to TikTokLive 7.0.1 in 2.0, after the adapter
   (6.6.5 signs through the old `tiktok.eulerstream.com`); license 2.0 as GPL
   v2 or later, applied at release once the code written by the contributor
   Muhammad (vendor_loader.py, parts of client.py) is rewritten - his
   Indonesian translation stays; conflict tests with test add-ons and real
   store add-ons (list them for the user before downloading).
   License wording to apply at the 2.0 release (approved): README line
   "Distributed under the **GNU General Public License, version 2 or
   later**." plus "The bundled TikTokLive library and its dependencies keep
   their own licenses (TikTokLive: AGPL-3.0 with additional permissions); their
   license files are included in the add-on."; buildVars `addon_license`
   "GNU General Public License v2.0 or later"; doc/en and doc/id "It is
   distributed under the GNU General Public License, version 2 or later.";
   doc/bg "Разпространява се под лиценз GNU General Public License, версия 2
   или по-късна." Show the user the exact diff when applying.
2. Module split behind the tests, behavior unchanged. After each step the
   suite and the sandbox smoke run, then commit and push.
   - [x] 1 `settings.py`, `i18n.py`
   - [x] 2 `store.py` (the place for the F22/F30 lock and tolerant reads)
   - [x] 3 `announcer.py` (F17, F19 are fixed there)
   - [x] 4 `likes.py` (`flush_pending` is the F11 fix)
   - [x] 5 `tiktok_adapter.py`, `events.py`, `pipeline.py`; snapshots of the
     three 2026-10-13 lives identical before and after
   - [x] 6 `session.py` (was `client.py`), `vendor.py` written anew in place
     of `vendor_loader.py`. Muhammad's code is gone: `vendor_loader.py`
     (replaced), and from his client.py changes `_identity`/`_cached_translate`
     (step 1), the speech callbacks and sample clamping (steps 3, 6), the
     comment text extraction (rewritten in `tiktok_adapter._comment_text` and
     `pipeline._display_name`), the vendor runtime calls; the listener
     registrations are written anew in `tiktok_adapter.new_client`. Left: his
     four lines keeping auto speak on when switching on
     (`script_toggleActive`), rewritten in step 7. His Indonesian translation
     stays (user's decision).
   - [x] 7 `dialogs.py` (the dialog as `SettingsDialog`, controls created in
     the same order, so the same Tab order), `positions.py`; his four lines
     are now `_follow_auto_speak`. Checked by the sandbox's `settings`
     scenario before and after, on all three NVDA versions.
   - [x] 8 NVDA formatting with ruff 0.14.5 (same syntax tree before and
     after for every file)
   Phase 4 also runs the smoke with NVDA in Bulgarian (translations come
   through `i18n.py` since step 1).
3. Fixes from `findings.md`, each with a test or recording.
   - [x] F4 with F5, F6, F8, F13, F32, F33: duplicates by message id
   - [x] F7: gifts that cannot streak
   - [x] F9, F10: one line per entry, a name for every entry
   - [x] F11, F12: pending likes and top lists written at the end
   - [x] F19, F22, F29, F30: speech queue, file lock, tolerant reads, BOM
   - [x] F1, F2, F3, F15, F23, F27: the connection stops at once and alone
   - [x] F35: the settings dialog comes to the front
   - [x] F17: sounds on NVDA's output device
   - [x] F24: one script category
   - [x] F18: nothing loaded or started before the add-on is used
   - [x] F21: failures logged
   - [x] F28: the newcomer in the applicant queue (F25 waits for data)
   - [x] TikTokLive 7.0.1: snapshots of the three lives the same as on 6.6.5
     but for one anonymous join ("someone" instead of an empty name)
4. Stress test in the sandbox on all three NVDA versions, live comparison
   loop.
   - [x] other add-ons: probe add-on and Document reader (`conflicts`,
     `conflicts-store`); NVDA's `certifi` and `idna` shared
   - [x] `stress`: a busy live 20 times as fast, auto speak and sounds on
   - [x] smoke with NVDA in Bulgarian (`smoke-bg`, all three versions; the
     catalogs match their .mo files and have every string the code
     translates but the script category, the add-on's name, as in 1.8)
   - [x] live comparison on 7.0.1: the 2026-10-14 recordings found the link
     layer decode error, F36 and F37; five lives then matched
     (docs/dev/testing.md)
5. Version 2.0, minimum 2026.1, changelog draft for the user.

## New features for 2.0 (agreed 2026-10-15, plan only)

Chosen by the user from the list of everything the library can do
(`artifacts/library-features.txt`, not in Git); they go into 2.0, whose
version and user documentation wait until then (the documentation is the
user's: the new tab, the command, the stats lines, reposts, the fan club and
pause lines). Every text below is a new msgid unless marked; the Bulgarian is
the user's wording for the catalog, which the user maintains.

1. Reposts (`SocialEvent` action 4, key
   `ttlive_repost_commentsArea_repostedUsername_im`; 50 in 14 of 34 recorded
   lives, dropped today). Same file and settings as shares (events, auto
   speak, sound); `shares.txt` lines say what happened, a share with the
   existing "{name} shared the live" / "{name} сподели лайфа" (until now the
   line was the name only).
   - "{name} reposted the live" / "{name} препубликува лайфа"
2. New fan club member (`RoomEvent`, key `pm_mt_fan_live_joined_comment`,
   pieces: the user and the number; 12 in 5 lives): at first `events.txt`
   only; on 2026-11-09 the user asked for an event like the others, with its
   check box in Events, Auto speak and Sounds (key `fan_club`, on by default
   in all three, after Comments) and a sound of its own, but no file of its
   own. The sound is chosen by the user from six candidates made from Kenney's
   CC0 packs (Digital Audio, Interface Sounds, Music Jingles; kenney.nl,
   downloaded 2026-11-09 through the browser, the site refuses curl): trimmed,
   mono 22050 Hz 16 bit, the loudest 50 ms at -15 dBFS like the add-on's own
   sounds. The user chose the second, Interface Sounds' confirmation_002, on
   2026-11-10 and asked for a separate file no more (rare: events.txt keeps
   them). The same day the user asked for a new gift sound, too like the share
   sound (both 1.06 s): more CC0 packs were downloaded (Kenney's Casino, RPG,
   UI and Sci-Fi; OpenGameArt's 512 Sound Effects, 100 and 50 and 80 CC0 SFX,
   10 8bit coin sounds, GUI Sound Effects, two UI packs, Level up/Coin get and
   14 single sounds, all CC0, in `artifacts/downloads`) and made the same way
   into `...\TikTok Live Reader\sound-packs` in pCloud for the user to pick
   from, with a folder of name-picked gift ideas. The user then kept the gift
   sound and changed two others (2026-11-10): confirmation_002 became the
   share sound (`share.wav`), and the fan club got Rise05 from wobbleboxx's
   "Level up, power up, Coin get (13 Sounds)" on OpenGameArt (CC0), 2.16 s.
   - "{name} became fan number {number}" / "{name} стана фен номер {number}"
     (the user shortened it on 2026-11-09)
   - check box "Fan club &members" / "&Членове на фен клуба"
   - learning the sounds: "Fan club member" / "Член на фен клуба"
3. Pause and resume (`ControlEvent` STREAM_PAUSED with source "app_pause" /
   STREAM_UNPAUSED; TikTokLive's `LivePauseEvent` / `LiveUnpauseEvent`; in 7
   lives, some several times a minute): always spoken, as "The live has
   ended" is, and in `events.txt`, each one.
   - "The live is paused" / "Лайфът е на пауза"
   - "The live has resumed" / "Лайфът продължава"
4. Stats file, four lines after the five there, in their form. Duration is
   H:MM since the live started, from the room info's `create_time` fetched
   once on connecting (a TikTok request, not the sign server); the counts are
   the add-on's own (the room info's like, comment and share counts are 0 in
   the web API). Since 2026-11-16, at the user's poll, the nine lines go
   viewers, duration, visitors, followers, comments, likes, shares, gifts,
   diamonds (F43).
   - "Duration: {time}" / "Продължителност: {time}"
   - "Comments: {count}" / "Коментари: {count}"
   - "Shares: {count}" / "Споделяния: {count}" (reposts included)
   - "Gifts: {count}" / "Гифтове: {count}"
5. Recording the live. What is recorded is the stream TikTok sends viewers:
   the host's camera and microphone with the app's filters; comments and gift
   animations are drawn by each viewer's app and are not in it (to check:
   lives with guests may be the combined picture). Recording works only while
   the add-on is connected; it stops on switching off and when the live ends,
   and goes on while the add-on reconnects (F40; until 2026-11-12 a
   reconnection started a new file).
   - Settings tab, in this order:
     - tab "Live recordings" / "Запис на лайфове"
     - check box "&Start recording when connected" / "&Започване на запис при
       свързване" (off by default)
     - list "F&ormat" / "&Формат" (F is the folder's): "MP4 (720p)"
       (default) and "MP3 (192 kbps)", the same in Bulgarian (the user's
       names of 2026-11-09, first "&Quality" with "Video (720p)" and "Audio
       only"): all TikTok gives a viewer who is not logged in (see the trial
       below), so the original, 1080p, 540p and 360p first planned do not
       exist; the settings keep the names "video" and "audio"
     - last, as the text files destination: "Recordings &folder" /
       "&Местоположение на записите", with the existing "&Browse..." /
       "&Преглед..." button and "Select recordings folder" / "Изберете
       местоположение на записите"; default Videos\TikTok live; files named
       as archives, "2026-10-15 20-30-05 host.mp4"
   - Command NVDA+shift+control+e, only while connected:
     - description "Start or stop recording the live" / "Започва или спира
       записа на лайфа"
     - "Recording started" / "Записът е стартиран"
     - "Recording stopped" / "Записът е спрян"
     - not connected: "Not connected to a live" / "Няма връзка с лайф"
     - "Could not start recording" / "Неуспешно започване на запис"
   - FFmpeg, asked for when the check box is set or the command is used and
     it is not installed: downloaded with a progress dialog (with Cancel) and
     installed into NVDA's configuration folder (kept across add-on updates).
     The build: GyanD/codexffmpeg's release 9.1 (2026-11-20) on GitHub since
     2026-12-31, `ffmpeg-9.1-essentials_build.zip`, 119 467 219 bytes, SHA-256
     b9bbbb3acece000cbeec994f856649354e52c773807841e78908374b24d658fd (GitHub's
     digest, checked on the download; versioned releases stay, BtbN's dated
     builds are pruned), 9.0.2 before; only `bin/ffmpeg.exe` (111 MB) and
     `LICENSE` are kept, and the version in `version.txt`. It copies the stream
     into MP4, or makes MP3 of the audio (see "MP4 and MP3" below), in its own
     process; NVDA only starts and stops it.
     Trial on 2026-10-15 (one minute of a public phone live in each quality,
     the files deleted after): the room info's stream data offers only `hd`
     (720x1280, 1000 kbit/s for phone lives, 1800 for lives from a computer)
     and `ao` (audio only), with FLV, HLS and CMAF URLs; FFmpeg used 0.1 s of
     CPU in 30 s; the video file had H.264 at about 15 frames a second and 113
     kbit/s (a still picture), so at most about 0.5 GB an hour; audio only
     about 30 MB an hour. A frame showed no comments or gift animations; that
     live had guests and the picture was TikTok's grid of them. The audio is
     the broadcaster's, the same in both qualities: AAC, 48 kHz, stereo, 64
     kbit/s from the phone app (3 lives), 128 kbit/s from computers (2 lives).
     - "Recording needs FFmpeg, a free program of about {size} MB. Install it
       now?" / "За записа е нужна безплатната програма FFmpeg, около {size}
       MB. Да се инсталира ли сега?"
     - "Downloading FFmpeg" / "Изтегляне на FFmpeg"
     - "Downloaded {done} of {total} MB" / "Изтеглени {done} от {total} MB"
     - "FFmpeg is installed" / "FFmpeg е инсталиран"
     - "Could not install FFmpeg: {error}" / "Неуспешно инсталиране на FFmpeg:
       {error}"
   - Checks before it counts as done: record a few minutes of public phone
     lives in each quality and check them with ffprobe and a frame; a live
     with guests; NVDA's CPU and memory in the sandbox while recording; a
     recording cut off by switching off and by the live ending; the download,
     checksum and progress dialog in the sandbox on all three NVDA versions.

A newer FFmpeg, from 2026-12-31 (the user decided for Sonos Controller that a new
version of the add-on brings a newer FFmpeg and asks before downloading it, and wanted
the same here; his polls the same day for what differs in a live):
- Asked after a recording, not before it: the live does not wait for the download.
  The question comes 5 s after the recording ended, however it did, so it does not cut
  what is said then, and waits for the settings dialog, a viewer's menu and the puzzle's
  alarm; when another recording has started, it comes 5 s after that one.
- "No" (Escape too) keeps the old one until an add-on with a newer version still
  (`declined.txt`); a download canceled or failed is offered after the next recording. NVDA
  answers an open question with its "No" as it closes (`MessageDialog.closeInstances`), so
  a "No" is noted 2 s later, which a closing NVDA does not reach.
- "A newer version of FFmpeg is available for recording, about {size} MB. Install it
  now?" / "Има по-нова версия на FFmpeg за записа, около {size} MB. Да се инсталира ли
  сега?" In the guides only the size changed.
- Windows does not delete a running program but renames its folder: a recording or a
  join under way goes on with the old FFmpeg, which NVDA's next start removes. A rename
  refused (an antivirus looking at the new one) is tried for 3 s; an old one that could not
  be put back stays beside and is put back by the next start or installation.
- To move to another version: `VERSION`, `SIZE` and `SHA256` in `ffmpeg_setup.py` and the
  size in the three guides. 9.1 was tried on the host: FLV over HTTP into MP4 and MP3,
  stopped with "q" (0.1-0.2 s), killed (both readable to the end) and joined.

Done on 2026-10-15: all five, with tests (117) and the sandbox's `recording`
scenario on all three NVDA versions (F39 found and fixed there). The new texts
wait for the user's translation; the user guide for the user's update.

MP4 and MP3, from 2026-11-08 at the user's wish ("MP4 за видеото и MP3 за
аудиото"; MP3 at 192 kbit/s, the user's choice). It was fragmented MP4
(`-movflags +frag_keyframe+empty_moov+default_base_moof`) for both, and FFmpeg
9.0.2 showed on the host:
- Windows gave no length for those files (the shell's System.Media.Duration
  empty, for .mp4 and .m4a alike).
- The audio-only file was never cut into fragments (`frag_keyframe` cuts only
  at video keyframes), so all of it waited in FFmpeg's memory until the end:
  a recording cut short lost everything.
- FFmpeg wrote to disk in pieces of 256 KB; a video killed after 10 s was 28
  bytes.

Now `-flush_packets 1` writes each packet (MP4: each fragment) as it comes, and
- video: `-c copy -movflags +hybrid_fragmented`, fragmented while recording
  and turned into a standard MP4 (ftyp, free, mdat, moov) when FFmpeg
  finishes ("q", or the stream ending). Killed after 15 s it kept 14 s that
  FFmpeg reads without errors (Windows then sees only the first fragment's
  2 s). Three hours of the test stream: the stop took 0.37 s (the plugin
  waits 5 s), FFmpeg 103 MB of memory (21 MB fragmented), 27 s of CPU (1.2 s
  fragmented), 0.25 % over the three hours.
- audio: `-c:a libmp3lame -b:a 192k -write_xing 0`, constant rate and no Xing
  header, so a file killed early still shows its length in Windows (with the
  header it showed none); LAME ran at 143x real time (0.47 s of CPU a minute);
  about 86 MB an hour.
A real live from a computer (wahanfx, 20 s each through the add-on's
recorder): MP4 with H.264 720x1280 and AAC 48 kHz, MP3 48 kHz stereo at 192
kbit/s, both decoded without errors and with their length in Windows (the files
deleted after). No phone live was on at the time; its audio is the same AAC at
64 kbit/s.

Dropped: gift restrictions (`WebcastGiftDynamicRestrictionMessage` is empty in
all 84 recorded, its field of length 0); the room title.

6. The viewer menu, asked for by the user on 2026-11-30, before 2.0 is
   published (his polls that day). NVDA+Shift+Control+M (free in NVDA 2026.x:
   its own M gestures are NVDA+M, NVDA+Control+M, NVDA+Alt+M and the laptop
   NVDA+Shift+M), bound while the add-on is on, acts on the viewer of the line
   navigation is on. The items, in his order: Rename..., Restore original
   name (only when renamed), Ignore... (Stop ignoring when ignored), Copy
   profile link, Open in browser (the last two only with a handle). The texts
   were mine, English and Bulgarian (Indonesian mine too); he reviewed them the
   same day in strings.txt (113-136) and chose the settings page's list label
   "&Profiles" / "П&рофили" (no repeat of the page's name, which NVDA does not
   say on Control+Tab) and, for an empty list (NVDA said "unknown"), the one
   line "No viewers in the list" / "Няма зрители в списъка".
   - A viewer is TikTok's user id (their handle when there is none), so a
     rename survives their changing names and two viewers with one name stay
     apart. `viewers.py` keeps names, the viewers ignored always and those
     ignored in the current live in `tiktokLiveReader-viewers.json`, and which
     viewer each line is about in `tiktokLiveReader-lines.json` (written when a
     session ends, forgotten when the text files are cleared; at most 50000
     lines). Lines written before 2.0, or by another person's NVDA, are about
     nobody the add-on knows: "No viewer found for this line".
   - Renaming changes what is written and said from then on (his answer:
     "only in the new lines"; since 2026-12-12 the lines already written too,
     item 7); the top lists, rewritten every 10 s, name their
     viewers as they are now, and are kept by viewer instead of by name. An
     empty name, or the same, changes nothing; the TikTok name restores it.
   - Ignoring asks "only in this live or always" (his answer instead of a
     separate item). An ignored viewer's events are not written, said or
     played, but their comments, gifts, diamonds, follows, shares and visit
     still count in stats.txt (his poll), and they stay out of the top lists
     while ignored. "In this live" lasts until the next live: a new user, a
     new start time from the room info, or connecting after the live ended
     (likes summed until then and the top lists are written after the end).
     Those ignored always are listed on the settings page "Ignored viewers"
     with Remove, kept or removed on OK (his choice of how to bring one back);
     since 2026-12-12 the page "Viewers" (item 7).
   - The menu is a wx popup on NVDA's main frame between prePopup and
     postPopup, as NVDA shows its own menu, with the chosen item's action run
     before postPopup; the question is NVDA's MessageDialog with two buttons of
     its own (`ReturnCode.CUSTOM_1`, `CUSTOM_2`) and Cancel. Windows chose no
     item of the menu (the sandbox heard only "Context menu" until a Down
     arrow), so when the menu takes the focus the plugin's `event_gainFocus`
     sends one Down arrow, and the menu's own focus is not passed on to NVDA
     (F49): NVDA says only "Rename... r". The commands say nothing of their
     result (F51): a message was cut by the window NVDA says when the focus
     goes back. The rename dialog opens with the name chosen (F50).

7. The viewers on another computer, and renaming in the lines already written,
   asked for by the user on 2026-12-12, in 2.0 (his polls that day). No add-on
   he knew had it; NVDA itself only copies its whole configuration.
   - The settings page "Ignored viewers" became "Viewers" with two lists:
     "Renamed" (the host's name, then theirs on TikTok and the handle in
     parentheses) with Rename... (the menu's dialog, the name chosen) and
     Restore original name, and "Ignored" (the list called "Profiles" until
     then) with Remove. As Remove was, what changes there is kept on OK
     (`viewers.set_names`, `set_always_ignored`) and Cancel drops it. A button
     whose list empties gives the focus to the list first.
   - Export settings... and Import settings... at the end of the General page
     (his choice over the dialog's bottom row): one JSON file
     (`transfer.py`, "TikTok Live Reader settings.json" in Documents by
     default) with every setting as the INI has it, the names and those
     ignored always (not those ignored in this live, positions or lines: they
     belong to this computer). Export writes what the dialog shows. Import
     fills the dialog, kept only with OK: the settings replace those shown,
     but a folder this computer has not stays as it was; the viewers are added
     to those there (a name for the same viewer is the file's). Neither says
     anything when it worked (his poll, as for the menu); a file of no settings
     or one that cannot be written gives an error dialog (NVDA's
     MessageDialog).
   - Renaming, restoring and the names kept with OK name the viewer anew in the
     text files of the live (not the archives in Backups, his poll) at once,
     also during a live (his poll, knowing that pCloud may give an older copy
     back, F46). Each line in `tiktokLiveReader-lines.json` (version 2) keeps
     where the name begins in it and the name, so only that part changes: a
     comment's text or a name that is also a word of the line ("Gift: Gift: 1
     Rose") stays. A translation may put the name anywhere: the pipeline
     formats each line with a mark for the name and finds it there
     (`_with_name`). `store.rewrite` reads and writes a file under the lock
     the appends take, so no line coming meanwhile is lost; the navigation's
     place is a line number and stays. Lines of a version 1 file (2.0's first
     builds) have no place and keep their names. A line the connection formatted
     with the old name and wrote just after the rename (the sandbox, once in
     three runs: "Alice: alice 2" among Sister's lines) is named anew when noted:
     `viewers.py` keeps the names each viewer had before a rename or a restore,
     and a line naming them by one of those is renamed at once.
   - The visitors are told apart by viewer, not by name: renamed in the live,
     one coming again is no new visitor.
8. An alarm when TikTok ends the live for its puzzle, asked for by the user on
   2026-12-14, in 2.0 (his polls that day). On his live of 2026-12-12 evening,
   streamed from his phone with nobody watching it, TikTok ended the live an
   hour in for the verification puzzle the phone showed (`library.md`). No
   message tells of the puzzle while it waits; the end does:
   `WebcastControlMessage` STREAM_SUSPENDED, `punish_info.punish_reason`
   "captcha" (`tiktok_adapter.ended_by_puzzle`; TikTokLive gives it as
   `LiveEndEvent`). Then the add-on rings three times, 10 s apart, whatever
   the sound settings, and after the first ring says "TikTok ended
   the live after a failed inactivity check." (his text, in Bulgarian "Тикток
   прекрати лайфа заради неуспешна проверка за неактивност.") and "Recording
   stopped" after it, instead of "The live has ended". Only for the puzzle
   (his poll); any other end stays as it was. Switching the add-on on again
   or closing NVDA stops the alarm (`announcer.alarm`). The ring is Windows'
   own `Media\Ring10.wav` (8 s), played from Windows' folder, not shipped:
   he turned down four tones made for it with Python's `wave` and chose it
   among Windows' ten alarms and ten rings, put in pCloud for him. It is
   quieter than the event sounds (mean -29 dB against -20 to -27), and he
   wanted it louder than them: its samples are taken 4.5 times (mean -16
   dB, peak -2.3 dB, nothing clipped), then the add-on's volume applies.
   An app on the phone could see the puzzle while it waits (an accessibility
   service, like a screen reader); asked about, he has not asked for it.
