# Testing

## Unit and replay tests (host, no NVDA)

`tests/support.py` mounts the add-on as package `tiktokAddon` with stand-ins
for NVDA's modules (`ui.message` is recorded in `support.spoken`, message
dialogs in `support.dialogs`). `NVDAState.WritePaths.configDir` and every file
the add-on keeps in its own folder point into a temporary folder.

`tests/feed.py` builds real-format TikTok messages and `run_session` runs them
through the add-on's own connection thread (`client.connect`) with a
`TikTokLiveClient` subclass that replays instead of connecting: real library
decoding, real event dispatch, real handlers. The sound manager is replaced by
a recorder without delays; speech is read back from the speech buffer. A
number among the frames is a pause. `past_grace_period` skips the 10 second
silence after connecting; `settle_likes` lets the like timers fire.

`feed.replaying(...)` is the same replay as a context manager; with
`end="hold"` the connection stays open until the test sets `release`, and,
like the real client in 1.8, switching the add-on off does not end it (F1).

- `test_feed.py` - the feed decodes like a live connection.
- `test_plugin.py` - the scripts: on/off, navigation, positions, clearing,
  toggles, archiving, settings file, the alarm for the puzzle.
- `test_pipeline.py` - behavior to keep.
- (`test_known_issues.py` pinned 1.8's wrong behavior, one test per
  finding; each fix moved its test, with the right expectation, to
  `test_pipeline.py` or `test_plugin.py`, and the file is gone.)
- `test_vendor.py` - `vendor.py` keeps the bundled libraries private (a small
  made-up lib in the temporary folder, and the add-on's own).
- `test_viewers.py` - the viewer menu, renaming (also in the lines already
  written) and ignoring.
- `test_transfer.py` - the file of exported settings and viewers.
- `test_store.py` - the text files kept as written while pCloud shows an older
  copy (F46), and while the folder or a file cannot be read or written (F52).
- `test_announcer.py` - the sound queue and the speech reader.
- `test_tools.py` - the anonymizer leaves nothing of the person.

One after another the modules take two to three minutes; `tools/run_tests.py`
runs them in parts side by side.

Run one module with
`-m unittest discover -s tests -t . -p test_plugin.py` (the portable Python
does not put the working folder on `sys.path` for `-m unittest tests.x`).

## Live recordings and the library comparison

- `tools/record_live.py <user> <minutes>` records a public live as raw
  messages (method, payload, ids, history flag, frame) to
  `artifacts/recordings/`, through the add-on's vendored library and vendor
  loader. Recordings hold real names: never committed; committed fixtures are
  anonymized.
- `tools/decode_recording.py <recording> <lib> <out>` decodes a recording
  with one copy of TikTokLive (run each library in its own interpreter) into
  the fields the add-on reads, by meaning, so 7.x renames line up.
- `tools/compare_libs.py <a> <b>` compares two decodings.
- `tools/check_addon.py <recording> [pace]` replays a recording through the
  add-on's real connection thread on recorded time (`feed.VirtualClock`; with
  a pace it waits the recorded pauses scaled by it instead) and compares its
  files with what happened, counted once per message id. Output in
  `artifacts/checks/`. Guest requests have no independent count: the link
  layer carries applicant queues, not single requests (F28); the report shows
  the link layer list changes of type 2 (someone applied) beside them. A
  person who cancels and applies again is a new request each time (one did it
  five times on a live on 2026-10-14). The decoded file is split on newlines
  only: `splitlines` also splits on U+2028 inside names (F37).

  On 7.0.1 with the fixes of 2026-10-14, five lives recorded that day
  (errdhigogoli, fm__102, isus.galin, princearif710, sy.1818; 5400 messages):
  comments, followers, gifts, likes, shares and visitors all match; 20 guest
  requests announced for 22 applications (15 for 17 on errdhigogoli: one
  application brought nobody new, one applicant the add-on did not know by
  name, announced since F38).

  On 2026-11-08, before 2.0, three lives (angels_venus, krisipisi03,
  wahanfx; 1916 messages in 15 minutes each) matched in everything but one
  anonymous join ("someone") and the one guest request with no independent
  count. The comparison had counted a gift streak's intermediate messages
  as gifts: 7.x's `Gift` has no `streakable`, so only `streaking` decides now.
  The same day the plugin itself ran against two real lives on the host
  (tests/support for NVDA, every event written, spoken and sounded): connected
  in 3.5 s, switched off in 0.11 s, and on krisipisi03 the live ended during
  the run and was announced and closed by itself.

- `tools/snapshot_addon.py <out.json> <recording> [...]` replays recordings
  on recorded time (`feed.VirtualClock`: pauses advance the clock the add-on's
  modules read, and its like timers, at once) and saves files, speech, sounds
  and counters. Deterministic, about two minutes for the three 2026-10-13
  lives: snapshots before and after a refactoring must be identical, and
  after a fix they show exactly what it changed (`artifacts/snapshots/`).
  `tools/compare_snapshots.py <before> <after>` lists what changed.
  Replayed in real time instead, the like timers write the speech buffer
  from their own threads beside the connection thread and corrupt it like
  F30.

- `tools/anonymize_recording.py <recording> <out> [method ...]` rewrites every
  name, handle, text and user id to stable stand-ins (the same person keeps
  the same stand-in, so deduplication and applicant queues behave as
  recorded) and re-encodes the payloads, so real message shapes can become
  committed fixtures. Until 2026-12-27 it knew only betterproto 1 and, with
  7.0.1, would have failed or left the messages as they were (nothing was
  committed with it); it stops when a replaced text is still in a message.

7.0.1 for the comparison lived in `artifacts/lib-7.0.1` (wheels for cp313
win_amd64 from PyPI; `protobuf_to_dict.py` copied from the vendored lib),
removed on 2026-10-26 with the comparison done; `tools/build_lib.py` builds
one again.

Finding lives: the TikTok LIVE gaming feed works without signing in. Mute the
page at once (autoplay with sound).

## Windows Sandbox with real NVDA

`sandbox\Run-Sandbox.ps1 [-Scenario smoke] [-Nvda 2026.2,...] [-Recording smoke.jsonl] [-Pace 1]`
(`-Stop` closes it). Scenarios: `smoke` (switch on, navigate, viewers,
switch off; `smoke-bg` the same with NVDA in Bulgarian, hearing the add-on's
Bulgarian translations: the agent sets NVDA's language for scenarios ending in
`-bg`) and `settings` (every control of the General page by name, OK
saves, Cancel does not, a bad user name is refused, Learn sounds speaks, a
new user name while connected archives the old session and reconnects). Text
is typed as Unicode characters: the sandbox takes the host's keyboard layout
(Bulgarian), so key codes would type Cyrillic. The sandbox keeps the focus of
the previous run (the tray, after a settings run). NVDA 2026.1.1 logs an
error for every character typed that way (its language is None; fixed in
2026.2); the driver leaves that error out of "no errors in NVDA's log". Adapted from BST Radio's sandbox: one persistent sandbox,
started minimized without taking the focus; `artifacts\sandbox` is mapped
read-only as `C:\Stage`, `artifacts\sandbox-runs` writable as `C:\Runs`; the
agent writes a heartbeat and takes requests from `request.txt`. Each call
removes the earlier calls' run folders, so only the latest results stay. Changing
`SandboxAgent.ps1` needs `-Stop` first (the running agent keeps its old copy).
A run fails when NVDA does not close by itself within 15 s, or leaves an FFmpeg
recording behind.

Per run the agent mutes every playback device of the sandbox (no run without
it: the sandbox's sound reaches the host). Silence: since 2026-12-12
`Run-Sandbox.ps1` also holds the sandbox's sessions in the host's own mixer
at volume 0, muted, as it starts and every second of a run (BST Radio's
shared `Sandbox.psm1`, 3530c61: on 2026-12-11 JAWS in its sandbox was heard
on the mini PC, having turned the device muted inside back on); a session
found unmuted is written to the run's `host-audio.txt`. The agent then
makes a portable NVDA of the
requested version once (`C:\NVDA\<version>`) and starts it with a fresh
configuration: silent synthesizer, no welcome or update dialogs, log level 12,
the staged add-on copied into the add-ons folder, and `tiktokLiveReader.ini`
(user "host", text files in the run's folder; written without a byte order
mark, F29). With a recording, the staged add-on's TikTokLive gets
`_sandbox_replay.py` (`sandbox/replay_client.py`) and exports its client when
`TIKTOK_REPLAY` is set; the repository's add-on is never changed.
`sandbox/driver.py` (portable Python 3.13 inside) presses real keys with
SendInput, reads speech from NVDA's log and writes `results.txt`.

`tools/make_fixtures.py` writes the synthetic recordings to
`artifacts\sandbox\fixtures`.

Smoke scenario on 2026-10-13: 1.8 passes on 2026.1.1, 2026.2 and
2026.3beta4; NVDA needs 2.85-2.90 s to answer the next key after switching the
add-on off (F27).

Since 2026-10-28 the versions are 2026.1.1, 2026.2 and 2026.3, the latest of
each line (2026.3 is NV Access's signed 2026.3.0.58174, SHA-256
A8A87CB823DA0C62CFBAE4A444AE5AE238D54DC82AD6D46D3FDB3FEF082799B2); the runs
before that date used 2026.3beta4. Since 2026-12-30, at the owner's word, the newest
stable release takes 2026.3's place: 2026.3.3 of 2026-12-20 (signed by NV Access, SHA-256
30825468FF67AFA161C7BE0BA28560FAA5A93A16A99F7E374A0F966612AEEB8E, the digest GitHub gives);
every scenario passed on it that evening (358 checks, 22 of 22 answers in the stress run,
median 0.13 s), and `smoke` on 2026.1.1 with the manifest's new minimum. On 2026-12-31, with
FFmpeg 9.1 and the question about it, everything passed on 2026.3.3 but `recording-installed`,
which found F101; after its fix that one passed twice on each version (42 checks), and
`recording` and `smoke` on both. Since 2026-12-30 the runs are on the two ends alone, the
minimum (2026.1.1, no longer 2026.1, which was never tested; the add-on store lists it) and the
newest: of the standard modules the add-on and `lib/` import, none is missing only in a middle
version's `library.zip` (2026.1.1, 2026.2, 2026.3 and 2026.3.3 compared; `secrets` is still the
only one that 2026.1.1 lacks and the later have). On 2026-10-28 every scenario passed on
2026.3 (`smoke`, `smoke-bg`, `settings`, `conflicts`, `conflicts-store`,
`stress`, `recording`, `recording-installed`): the same answers and times as
on the beta, NVDA's memory 158 MB before and 240 MB after the stress run, and
NVDA answering 0.61 s after the off key there.

On 2026-11-08, before 2.0, every scenario passed on all three versions (411
steps, `artifacts\scripts\Run-All.ps1`): stress 22 of 22 answers, median 0.13
s, NVDA's memory 150-161 MB before and 229-233 MB after, 0.50-0.64 s after
the off key. Again on 2026-11-10 with the fan club check box, the Format list
and the new fan club and share sounds: 414 steps, stress the same (22 of 22,
median 0.13 s, 150-160 MB before and 230-239 MB after, 0.13-0.60 s after the
off key). On 2026-11-12 after F40-F42: 420 steps, the two dialogs within 1 px
of the middle, stress 22 of 22 (median 0.13 s, 151-160 MB before and 226-241
MB after, 0.13-0.50 s after the off key). On 2026-12-27 after F52-F63: 1002 steps in
the twelve scenarios (45 minutes, beside other sessions' emulators and builds),
stress the same (22 of 22, median 0.13-0.14 s, 155-165 MB before and 232-242
MB after). One step failed, in `viewers` on 2026.1.1: Explorer took 3.7 s to open
its own menu, and the driver looked after 2 s; it now waits up to 10 s. On
2026-12-28 after F67-F71: 1020 steps in thirteen scenarios, all passed (52 minutes),
stress the same (22 of 22, median 0.13 s, 139-165 MB before and 227-235 MB after).
The same day after F72-F99 (da51a69): 1074 steps in the thirteen scenarios, all passed
(53 minutes), stress the same (22 of 22, median 0.13 s, 153-165 MB before and 234-242 MB
after). New in them: `settings` closes the dialog while Learn sounds speaks (F78), and
`viewers` imports a recordings folder on a network, which must not reach the INI (F93).
On the code before F72 (2026.3) `settings` failed with the error of a deleted button in
NVDA's log; the import step was not run there, its unit test fails on it.

### Other add-ons

`conflicts` installs `sandbox/probe` next to the add-on: a test add-on that,
as add-ons usually do, imports its own `pydantic`, `httpx`, `websockets` and
`anyio` at NVDA's start (its `lib/` on `sys.path` only for that) and keeps
NVDA's `certifi`, `idna`, `typing_extensions` and `attr`. NVDA+control+alt+
shift+k says who owns each name in `sys.modules` and whether code holding
those modules still works, including imports made only when used (a package
`__getattr__` importing a submodule, `from . import _client` in a function,
`idna.encode(..., uts46=True)`, `certifi.where()`). The scenario asks before,
during and after two lives in a row. `conflicts-store` also installs every
add-on in `artifacts\sandbox\extra-addons` (not in Git): real store add-ons
that bundle packages the add-on bundles too.

Of the 510 add-ons compatible with NVDA 2026.2 in the store (NVDA's cached
store list), only Document reader for NVDA 1.0 (Sujan Rai, 159 MB) bundles
any of them: `attr`/`attrs` 26.1.0, `certifi` 2026.5.20, `dateutil` 2.9.0,
`idna` 3.16, `six` 1.17.0, `typing_extensions` 4.15.0 and a `secrets.py`, the
same versions as ours or older. It puts its `libs` first on `sys.path` for
good and imports them at NVDA's start. Found by searching GitHub code under
`globalPlugins` for imports of the bundled packages and the store's source
URLs; the add-ons that use AI services mostly call the services with their
own small clients (AI-Hub) instead of bundling SDKs.

Runs on 2026-10-14, both scenarios on all three NVDA versions: during a live
the add-on decodes, NVDA's `certifi` and `idna` stay NVDA's and work, and the
probe's modules it holds work; its imports made only when used (`pydantic`,
`httpx` in the probe) get the add-on's modules, the known limit
(docs/dev/library.md, "Isolation"), which the scenario records but does not
fail. 0.3 s after switching off every name is back with its owner and works,
after each of two lives; nothing in NVDA's log. With Document reader
installed NVDA starts in 9-11 s instead of 5-6.5. The first run found NVDA's
own `idna` failing during a live, now fixed by sharing it; the sandbox's
replaying client now returns from `connect()` when disconnected, as the real
one does, so the add-on gives the modules back at once.

### Stress

`stress` replays a busy real live fast with every event written, spoken
(auto speak on) and sounded (the agent writes those settings): `-Recording
stress.jsonl -Pace 0.05`. `stress.jsonl` is the first 30 minutes of a live
recorded on 2026-10-14 (i.freshta1, 2967 messages: 1476 joins, 281 comments,
197 likes; real names, so only in `artifacts\sandbox\fixtures`), 20 times as
fast: about 33 messages a second, against 2 at most in the 37 recorded lives.
Every 4 s the driver presses NVDA+t and times the answer; then it reads the
last comment, switches off, checks that NVDA answers and that speech stops,
and notes the files and NVDA's memory (tasklist).

On 2026-10-14, all three NVDA versions: 22 of 22 answers in 0.13-0.14 s
during the live, the last comment in 0.19-0.20 s, NVDA answers 0.13 s after
switching off (0.72 s on 2026.1.1), no speech after it, nothing in the log,
NVDA's memory 152-158 MB before and 234-237 MB after (the library). The
replay waits the recorded pauses after handling each frame, so handling time
adds up: when switched off after 91 s it was at 75 s of its 90, about 6.4 ms
per message for decoding (1.4 ms of it on the host) and everything the add-on
does with it. `tools/check_addon.py` on the same fixture matches the
recording but for a comment's trailing space (the add-on trims it), a
sticker comment (F31) and one anonymous join ("someone").

### Recording

`recording` (with `-Recording smoke.jsonl`) checks the live recordings page
of the settings, then that NVDA+shift+control+e says "Not connected to a live"
before switching on, asks to install FFmpeg (the question and the progress
dialog each within 40 px of the middle of the screen, F42), downloads it (the real GitHub
release, so the sandbox needs its network; certifi's authorities, as a fresh
Windows lacks GitHub's issuer) behind the progress dialog, says "Recording
started", and after "Recording stopped" leaves one MP4 in the run's
`recordings` folder (copied into its results). `recording-installed` puts
FFmpeg in place first, so no dialog is shown before recording; since 2026-12-28 it also loses the live
while recording (`replay_client.py`'s control value "lost": the connection drops and
new ones are refused until it changes) and expects "Attempting to connect..." once,
the live found again after more than 9 s and one recording going on through it (F90). Before F90
the add-on gave up ("Connection unsuccessful.", "Recording stopped"). Since 2026-12-31 its
FFmpeg is an older one without a version: a newer one is offered after the recording,
declined with Escape and not offered again; offered once more, accepted while the old one
records (downloaded from GitHub), it takes its place, that recording goes on, and the next
one is made with it. At the end the question is left open while NVDA closes, which must not
count as "No".

Every run fails when NVDA leaves a crash dump: a crashed NVDA restarts and
writes its log anew, so the driver's log check cannot see it (F39); the agent
keeps the log written while NVDA closes as `nvda-closing.log`. The stream is served inside
the sandbox by a second FFmpeg from `artifacts\sandbox\tools` reading
`fixtures\stream.flv` in real time (`tools/make_fixtures.py` writes ten minutes
of test picture and tone); `sandbox/replay_client.py` answers the add-on's
room requests with that address when `TIKTOK_REPLAY_STREAM` is set.

On the host, `tests/test_recorder.py`, `test_ffmpeg_setup.py` and the
`Recording` tests of `test_plugin.py` use `tests/fake_ffmpeg.py` and a local
HTTP server. On 2026-10-15 a real live was recorded through
`recorder.LiveRecording` with the real room request and FFmpeg 9.0.2: 21 s,
H.264 720x1280 and AAC, 1.1 MB (deleted afterwards). Again on 2026-11-08,
in both qualities: 33 s of H.264 640x1280 and AAC 48 kHz stereo, 4.4 MB, and
29 s of AAC alone, 0.3 MB (deleted afterwards); GyanD's 9.0.2 was still the
latest release, with the same size and SHA-256. In the sandbox on
2026-10-15, after F39: `recording`, `settings` and `smoke` pass on all three
NVDA versions, no crash.

### The viewer menu

`viewers` (`-Recording viewers.jsonl`, `tools/make_fixtures.py`: Alice, Bob
and Carol commenting in turn for two and a half minutes) opens the menu with
Applications (Carol's with Shift+F10) right after a navigation key on their
lines and checks its items in order, renaming
(the dialog, the name typed over, Restore original name offered after), ignoring
Bob in this live and Carol always (the question, its buttons), Stop ignoring,
the profile link on the clipboard, the browser opening (Edge, closed after),
a stats line about nobody, Applications after NVDA+t opening the program's own
menu; then that the files have Alice's later comments under her new name and
nothing of Bob or Carol after they were ignored, and on the settings page
"Ignored viewers" that Carol is listed ("Profiles" list) and Remove leaves "No
viewers in the list" and takes her out on OK. Since 2026-12-12 (plan item 7)
her comment already written is checked to carry the new name at once, the menu
is found on "Sister: hello", and the settings part goes to the page "Viewers":
the "Renamed" list with "Sister (Alice, @alice)", Rename... to "Big sister",
Restore original name leaving "No viewers in the list", the "Ignored" list with
Carol and Remove; Cancel keeps both lists as they were; the same with OK keeps
"Big sister" and every line of hers in comments.txt carries it. Then Export
settings... writes a file with the settings and the names, Import settings...
refuses a file of no settings with a message and takes one of other settings:
on OK its user name and retry count are kept, its folder (Z:\Nowhere) is not,
and its renamed and ignored viewers are added to those there. Every window is measured within
40 px of the middle of the screen: the menu (the visible `#32768` window), the
rename dialog, the question, the question about clearing the files, the
settings and both folder dialogs (Browse...). `viewers-bg` does the same in
Bulgarian, without the browser, the settings and the clearing question.
Before it starts it closes Edge: the sandbox's Edge opened by itself after
updating and stood in the foreground (F48). `viewers-live` (`-Recording ""`, the live's user in
`artifacts\sandbox\fixtures\live-user.txt`) sets that user in the settings,
renames the last comment's viewer and ignores the one before, copies a link,
presses NVDA+t every 5 s for 90 s, and checks the files against
`tiktokLiveReader-lines.json` (since 2026-12-12 every line of the renamed
viewer, the earlier ones too).

`puzzle` (2026-12-14, plan item 8) connects to the smoke recording and then
ends the live the way TikTok did for the puzzle on 2026-12-12 (the replay's
control file "puzzle": one `WebcastControlMessage` STREAM_SUSPENDED with
`punish_reason` "captcha", built in `replay_client.py`, not the recorded one,
which names the host's account). It checks the text, not "The live has
ended"; the alarm's three lines in NVDA's input/output log ("the puzzle's
alarm, 1 of 3"), 17.5 to 21 s apart (the pause and the 8 s ring); the text
after the first; and that the key then switches the add-on on and a plain end that
follows says "The live has ended"; since 2026-12-28 also that the key pressed 4 s
into a ring stops it (F71: at once on the three versions). `puzzle-bg` does the same in Bulgarian. The
sound is not heard (the sandbox is muted); its playing is what the log shows.
The first run (2026-12-14, the three versions, both languages) passed all 66
steps: the rings 18.0 to 18.1 s apart, so the sandbox's Windows has Ring10.

`secure` (2026-12-28, F67) starts NVDA with `--secure`, as it runs on the sign-in
and UAC screens. NVDA keeps no log then, so a test add-on, `sandbox/secure_probe`,
writes which global plugins run and which of the add-on's modules are loaded; the
settings key must open no window. On the code before F67 (2026.3) the add-on was
loaded there and its key opened the settings. NVDA leaves `--config-path` aside in that mode, so
both add-ons go into the portable copy's `userConfig`.

The first sandbox run (2026-11-30, 2026.3) found the menu opening with no item
chosen ("Context menu" alone until a Down arrow); since the fix NVDA says
"Context menu" and "Rename... r" 0.25 s after the key. Then every scenario on
all three NVDA versions passed (`Run-All.ps1`, ten scenarios, 726 steps:
`viewers` 56 and `viewers-bg` 46 each; stress 22 of 22 answers, median 0.13
s, NVDA's memory 152-162 MB before and 225-241 MB after), and `viewers-live`
on real lives (wahanfx on 2026.3, angels_venus on 2026.1.1 and 2026.2): the
menu on the last comment, the name and the ignoring in the files, a link
copied, NVDA answering 18 of 18 in at most 0.14 s, nothing in the log. After
"Name saved" or "Ignored only in this live" NVDA says the window the focus goes
back to (the desktop there). Since 2026-12-05 the commands say nothing (F51):
the scenarios check that none of those messages comes, and the rename types
the new name without Control+A, so a name not chosen when the dialog opens
shows in the file as the new name before the old one (F50).

The same evening, with Applications and Shift+F10 in place of
NVDA+Shift+Control+M and every window centered, runs found F48 (the menu
without the foreground behind Edge; Shift alone taken for another key) and the
folder dialogs 132 and 57 px off the middle (Windows places them; the plugin
now moves them, and the menu, to the middle once shown). Then all ten
scenarios passed on the three versions (777 steps; `viewers` 68 and
`viewers-bg` 51 each; stress 22 of 22, median 0.13 s, 152-161 MB before and
231-237 MB after), and `viewers-live` on wahanfx on all three (29-30 steps
each, NVDA 18 of 18 in at most 0.14 s, nothing in the log).

On 2026-12-12 (plan item 7 and F46) the first full run passed but for the
file dialogs of Export and Import, 132 and 57 px off the middle (154 and 17 for
Export on 2026.2 and 2026.3), measured as they showed. Whether Windows moved
them back after the add-on centered them or the step measured too early is not
known: `popup.center_when_shown` now keeps a dialog in the middle for a second
after it shows, and the step measures it as it shows (always the old place)
and 1.5 s later, as the folder dialogs are. The second full run
(with F46's memory of the files) had them at (0, 0) and passed but for one
line, "Alice: alice 2", written with her old name just after the rename on
2026.2 (plan item 7); after that fix `viewers` and `viewers-bg` passed on the
three versions (516 steps). Every run's `host-audio.txt` found nothing of the
sandbox unmuted in the host's mixer.

On the host (2026-11-30) the add-on's session, with tests/support for NVDA,
ran twice on two real lives at once (angels_venus, wahanfx; 6 and 10 minutes,
every event written): after a minute the busiest commenter was renamed, the
next ignored in this live and another always. 1810 lines, every one but two
anonymous joins ("someone") knew its viewer; every later line of the renamed
one carried the new name (and 15 announcements); one ignored viewer wrote 21
comments afterwards, counted in stats.txt and neither written nor announced;
nothing logged. A third connection a minute after the first two failed three
times and connected on its own a minute later: the signing server's limit.
Replayed on recorded time, four recorded lives (2026-11-08 angels_venus,
krisipisi03, wahanfx; the user's of 2026-11-29) gave the same files, speech,
sounds, stats and top lists before and after the change, with names cleaned
and not (`tools/snapshot_addon.py`, `compare_snapshots.py`).

## Building

`scons` with `artifacts/tools/build-venv/Scripts` first in PATH. It rebuilds
the package only when code or catalogs change: a new sound or guide alone
leaves the old package "up to date" (2026-11-10), so delete
`TikTokLiveReader-2.0.nvda-addon` first and check the package's contents.
