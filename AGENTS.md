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
(120 today). The first utterance after that much silence makes the adapter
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

### Wall live-indicator patch

The wall's Housemate tile shows live state via postMessage sent from the plugin's
`web/app.js` `enterState()`. ⚠ If this patch exists only in the runtime copy
(`~/.hermes/plugins/housemate/web/app.js`) and not on `custom`, port it here and
re-pin — then re-run `design-demos/audit-hm-live.mjs` after every plugin update
until it is safely in the fork. Wall side only accepts messages from origin
`https://house.tnzenith.com`.

## STT note (config-level, affects every answer)

`stt.local.language: en` in `~/.hermes/config.yaml` — whisper-small auto-detect
mistook English for Vietnamese (replies followed the bogus transcription).
Reverting to `''` restores bilingual auto-detect. Takes effect per call — no
gateway restart needed (another reason not to restart casually).
