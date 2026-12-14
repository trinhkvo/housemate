# housemate — Agent Guide (our fork)

Dev checkout of `trinhkvo/housemate`, a fork of upstream `RaYYeR220/housemate`.
Branch `custom` (branched off upstream main @ `09c1a1d`). What the app itself does
is documented in the upstream `README.md` — this file covers only our fork's
mechanics, which the inventory used to carry.

## Fork maintenance model (2026-12-09)

- Canonical dev checkout = this repo. The old "LOCAL CHANGE will be overwritten by
  plugin updates" caveat is superseded: customizations are commits on `custom`
  (room badge patch = `5f55bf4a4`).
- Runtime install = `~/.hermes/plugins/housemate`, **pinned by commit SHA**:
  `HERMES_HOME=/home/jinnvk/.hermes hermes plugins install --force --yes-deps --ref <40-char-sha> https://github.com/trinhkvo/housemate`
  (`--yes-deps` is required for non-interactive installs).
- Dev loop: edit here → commit → push → install new SHA → restart hub. `.py`
  changes need the restart; `web/` is served from disk (visible after refresh).
- Merge `upstream/main` into `custom` occasionally; send genuinely useful fixes
  upstream as PRs.

## ACTIVE PIN ≠ RUNNING CODE

The hub runs **inside the default multiplex gateway process**
(`hermes-gateway.service` on the server), serving HTTPS on **:8742** with a
self-signed cert from `~/.hermes/plugin-data/housemate/`. Consequences:

- Installing a new SHA does **not** activate it — a full gateway restart does.
- `hermes gateway restart` cycles **ALL** platforms, voice, and the hub at once.
  Never run it casually; time it with the user.
- Pick the live process with `ps -o lstart` on the gateway/hub pids (newest wins).
- After a restart, the first utterance rotates the room session (see below) —
  verify `end_reason=session_reset` on the old session in sessions.db and a fresh
  room row at the top of the webui.

Public path: NPM host 15 `https://house.tnzenith.com` → `.241:8742` (HTTPS
forward; nginx does not verify the self-signed upstream; LE cert, Force SSL,
Websockets ON, "Local only" ACL). Full TLS-front rationale: wall tablet + mic
secure-context (see `~/workspace/wall/AGENTS.md`).

## Our customizations

### Conversation episodes — session idle rotation (`custom@4d7287c`)

Config knob `platforms.housemate.session_idle_minutes` in `~/.hermes/config.yaml`
(30 since 2026-12-13; was 120 - kept dead conversations alive nobody meant to
resume; voice-path only - web-UI text typing into the session bypasses this).
Read at adapter init: config edits need a gateway restart. The first utterance
after that much silence makes the adapter
synthesize the gateway's own `/new` on the same session key
(`agent:main:housemate:dm:<room>`), routing through Hermes' reset funnel — zero
core changes (pattern copied from the plugin's own `/discard`).

- Fixes the never-rotating session (Dec 3 session reached 75 msgs / 31k tokens →
  minutes-per-answer on the local LLM).
- No rotation mid-turn/mid-prompt. Activity is persisted in the `chat_activity`
  table (`~/.hermes/plugin-data/housemate/data.db`) — survives restarts; chats
  with no record rotate once.
- The rotation shows a "✨ …" banner caption that is **never spoken** (`_resets`
  reply map) — deliberate, don't "fix" it.
- Tests: `tests/test_session_idle.py` (17) in the dev venv:
  `.venv/bin/python -m pytest -m "not slow"`.

### Wall live tile, wake chime, auto-arm (`web/app.js`)

The wall's Housemate tile follows the satellite live via postMessage; a new wake-word
turn acknowledges with the local chime (`onHubState` → `playChime('wake')`; follow-up
window and tap-to-talk stay silent). The mirror has two drivers: `enterState()` while
the overlay is visible, and the hub socket in `onHubState` while it is closed. The
socket driver must NOT be gated on `document.hidden`: modern Chromium keeps it **false**
on a `display:none` iframe while freezing its rAF loop, so the old gate (e9c4a4a) made
the mirror a silent no-op there; only the Chrome 81 kiosk reported hidden=true.
`mirrorState()` is deduped, so posting unconditionally is safe. Dedupe takes a `force`
flag for the HEARTBEAT: while `H.hubState !== 'idle'` (a live turn) `selfHeal` re-posts
`mirrorState(visualState(), true)` every 10 s, because the wall badge carries a 30 s TTL
(`hmLiveUntil`) and a multi-tool-call turn runs 30 s - 12 min (observed `reply_text`
121 s, gateway turns up to 704 s). Without the heartbeat the tile decays THINKING → UP
while the model is still working. The wall pings the hidden iframe `{housemate:'check'}`
every 15 s so the heartbeat does not depend on the hidden frame's (untrusted) own timers.

Self-heal (10 s `setInterval` + the wall's `check` ping): resume a suspended AudioContext
while armed; re-`autoArm()` when a room that has HELD the mic (`A.everArmed`) lost it
(tablet sleep tears down track and context; the `ended` event may never arrive); rebuild
the episode entirely when the armed idle mic has sent NO frames or only constant synthetic
silence for `staleArmedMs` (default 120 s) on a live socket - the "tile UP, Hey Jarvis
ignored" wedged state. `healTries` (max 6, reset on any gesture or fresh success) bounds
fights with the autoplay policy; `A.everArmed` keeps a never-held mic on Tap-to-start
(a heal-retry would itself unlock the policy; the household wants one honest tap there).
`__hm.heal()` exposes `{tries, arms, busy}`, `__hm.setStale(ms)` shortens the window for tests.

Follow-up window after a spoken answer is `platforms.housemate.followup_s` (config,
default 6 s - 15 for this household since 2026-12-13 evening, restart applied same
night; 0-30, gateway restart to apply); the hub
opens it (`_open_window` → listener `followup` + state `listening`) and idles it after
`followup_s + 1` s, so the tile shows LISTENING for exactly the no-wake window.

Soundwave levels (`onMicFrame`): while embedded + trusted + `hubState === 'listening'`,
the satellite posts `{housemate:'level', level}` to the host page throttled to ~120 ms
(level = `micLevel()`, the same dB-mapped 0..1 scale the face draws; levels only, never
audio). It runs off the AudioWorklet port, so it flows with the overlay closed and the
rAF frozen. No frames = no posts, so the wall can read a dead mic as a missing wave.


Auto-arm (`custom@d12d5b5`): embedded (`window.parent !== window`) + mic permission
already granted → the satellite calls `startAudio()` itself after `paired` (and on
visibility when the tablet slept and the track died): no popup, no "Tap to start",
even right after the wall reloads its page. Chrome's autoplay policy, not
getUserMedia, is the real gate; when a fresh context is held suspended, `startAudio`
races `resume()`, then **stops the mic tracks and falls back to Tap-to-start** - never
a stuck record indicator. Standalone use keeps the explicit visible tap.

Regression check: `.venv/bin/python tests/web/fake_hub.py &` then
`node tests/web/hidden_mirror.mjs` - two autoplay worlds (A unlocked: zero-tap
auto-arm; B gated: mic handed back, tap recovers), both asserting the live mirror and
wake-chime/follow-up-silent while the popup never opens; a sleep-kill (ctx.suspend +
track.stop, no `ended` assumed) must re-arm via the silent-mic watchdog (`rearmed`).
(Playwright pitfalls: grant the mic context-wide — an origin-scoped grant never reaches
the cross-origin iframe; and `waitForFunction` defaults to rAF polling, which is FROZEN
in a hidden iframe — pass `polling: <ms>` or the predicate runs once and the wait always
times out. Also: headless boot + fake device is slow — 20 s windows, and never assert on
the `started` flag alone right after a kill: an in-flight `startAudio` can flip it.)
The wall-side handler is covered by the wall repo's `design-demos/audit-hm-live.mjs`.
Wall side only accepts messages from origin `https://house.tnzenith.com`.

## STT note (config-level, affects every answer)

`stt.local.language: en` in `~/.hermes/config.yaml` — whisper-small auto-detect
mistook English for Vietnamese (replies followed the bogus transcription).
Reverting to `''` restores bilingual auto-detect. Takes effect per call — no
gateway restart needed (another reason not to restart casually).
