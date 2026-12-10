"""Idle session rotation: one Hermes conversation per episode of talking.

After ``session_idle_minutes`` of silence (config knob, seconds on the router), the adapter hands
the gateway its own ``/new`` for that chat right before the utterance — Hermes keeps the session
KEY and starts the next generation, exactly as when a person types /new in a chat. Never while a
turn or a pending prompt holds the chat. The reset banner is captioned in the room, never spoken.
"""

import sqlite3
import time

import pytest

from adapter_kit import Kit, utterance

from housemate.core.config import HousemateConfig
from housemate.core.router import SessionRouter
from housemate.core.store import HousemateStore


class Clock:
    def __init__(self, t: float = 1000.0) -> None:
        self.t = t

    def __call__(self) -> float:
        return self.t


# --- config --------------------------------------------------------------------------------------


def test_session_idle_defaults_off():
    cfg = HousemateConfig.from_extra({})
    assert cfg.session_idle_s == 0.0
    assert cfg.warnings == ()


def test_session_idle_reads_minutes():
    cfg = HousemateConfig.from_extra({"session_idle_minutes": 120})
    assert cfg.session_idle_s == 120 * 60.0


def test_session_idle_zero_turns_rotation_off():
    cfg = HousemateConfig.from_extra({"session_idle_minutes": 0})
    assert cfg.session_idle_s == 0.0
    assert cfg.warnings == ()


def test_session_idle_bad_value_falls_back_with_warning():
    cfg = HousemateConfig.from_extra({"session_idle_minutes": "soon"})
    assert cfg.session_idle_s == 0.0
    assert any("session_idle_minutes" in w for w in cfg.warnings)


# --- router --------------------------------------------------------------------------------------


def test_rotation_disabled_never_expires():
    clock = Clock()
    router = SessionRouter("per_room", clock=clock)  # session_idle_s unset -> off
    router.note_utterance("office")
    clock.t += 999_999
    assert not router.session_expired("office")


def test_unknown_chat_expires_when_rotation_enabled():
    # A chat with no episode record: an upgrade over a long-lived session (or a fresh install —
    # rotating an empty conversation costs nothing the user can see).
    router = SessionRouter("per_room", clock=Clock(), session_idle_s=1800)
    assert router.session_expired("office")


def test_expired_only_past_the_window():
    clock = Clock()
    router = SessionRouter("per_room", clock=clock, session_idle_s=1800)
    router.note_utterance("office")
    clock.t += 1799
    assert not router.session_expired("office")
    clock.t += 2
    assert router.session_expired("office")


def test_renoteing_holds_the_episode_open():
    clock = Clock()
    router = SessionRouter("per_room", clock=clock, session_idle_s=1800)
    router.note_utterance("office")
    clock.t += 1700
    router.note_utterance("office")
    clock.t += 1700
    assert not router.session_expired("office")


def test_active_turn_never_rotates():
    clock = Clock()
    router = SessionRouter("per_room", clock=clock, session_idle_s=60)
    router.note_utterance("office")
    router.begin_turn("office", "Office", "m1")
    clock.t += 3600
    assert not router.session_expired("office")
    router.on_turn_end("office", "m1")
    assert router.session_expired("office")


def test_rooms_expire_independently():
    clock = Clock()
    router = SessionRouter("per_room", clock=clock, session_idle_s=60)
    router.note_utterance("office")
    clock.t += 120
    router.note_utterance("kitchen")
    assert router.session_expired("office")
    assert not router.session_expired("kitchen")


# --- store ---------------------------------------------------------------------------------------


def test_store_remembers_chat_activity():
    store = HousemateStore(sqlite3.connect(":memory:", check_same_thread=False))
    assert store.get_chat_activity("office") is None
    store.set_chat_activity("office", 1234.5)
    assert store.get_chat_activity("office") == 1234.5
    assert store.all_chat_activity() == {"office": 1234.5}


# --- adapter -------------------------------------------------------------------------------------


@pytest.fixture
async def kit(tmp_path):
    k = Kit(tmp_path, extra={"conversation": "per_room", "session_idle_minutes": 120}).wire()
    k.add_device("dev-office", "Office", "Office laptop")
    # Swap the router onto a clock the tests can turn.
    k.clock = Clock()
    k.adapter.router._clock = k.clock
    return k


def resets(kit):
    return [e for e in kit.events if getattr(e, "text", "") == "/new"]


async def test_first_utterance_rotates_then_speaks(kit):
    kit.adapter._on_utterance("dev-office", utterance(), "wake")
    await kit.settle()
    assert len(resets(kit)) == 1
    reset = resets(kit)[0]
    assert kit.events.index(reset) < len(kit.events) - 1  # /new entered before the utterance
    assert reset.message_id.startswith("hm-reset-")
    assert any(getattr(e, "media_urls", None) for e in kit.events)  # the utterance itself arrived


async def test_no_second_reset_while_the_episode_is_live(kit):
    kit.adapter._on_utterance("dev-office", utterance(), "wake")
    await kit.settle()
    kit.clock.t += 30
    kit.adapter._on_utterance("dev-office", utterance(), "wake")
    await kit.settle()
    assert len(resets(kit)) == 1


async def test_reset_fires_again_past_the_idle_window(kit):
    kit.adapter._on_utterance("dev-office", utterance(), "wake")
    await kit.settle()
    voice = [e for e in kit.events if getattr(e, "media_urls", None)][0]
    await kit.adapter.send("office", "Answered.", reply_to=voice.message_id)  # the episode closes
    kit.clock.t += 120 * 60 + 5
    kit.adapter._on_utterance("dev-office", utterance(), "wake")
    await kit.settle()
    assert len(resets(kit)) == 2


async def test_reset_banner_is_captioned_not_spoken(kit):
    kit.adapter._on_utterance("dev-office", utterance(), "wake")
    await kit.settle()
    reset = resets(kit)[0]
    await kit.adapter.send("office", "\u2728 New session started!", reply_to=reset.message_id)
    captions = kit.hub.controls("dev-office", "caption")
    assert any("\u2728" in c.get("text", "") for c in captions)
    assert kit.hub.pcm("dev-office") == b""


async def test_utterance_persists_activity(kit):
    kit.adapter._on_utterance("dev-office", utterance(), "wake")
    await kit.settle()
    assert kit.store.get_chat_activity("office") is not None


CONFIRM_GATE_TEXT = (
    "\u26a0\ufe0f **Confirm /new**\n\nThis starts a fresh session and discards the current conversation "
    "history.\n\nChoose:\n\u2022 **Approve Once** \u2014 proceed this time only\n\u2022 **Always Approve** "
    "\u2014 proceed and silence this prompt permanently\n\u2022 **Cancel** \u2014 keep current "
    "conversation\n\n_Text fallback: reply `/approve`, `/always`, or `/cancel`._"
)


def approvals(kit):
    return [e for e in kit.events if getattr(e, "text", "") == "/approve"]


async def test_confirm_gate_on_our_reset_is_answered_once(kit):
    # The gateway gates a destructive /new behind a confirm the voice room can neither render
    # buttons for nor hear (the banner rail never speaks): the adapter asked, so it answers once.
    kit.adapter._on_utterance("dev-office", utterance(), "wake")
    await kit.settle()
    reset = resets(kit)[0]
    await kit.adapter.send("office", CONFIRM_GATE_TEXT, reply_to=reset.message_id)
    await kit.settle()
    assert len(approvals(kit)) == 1
    assert approvals(kit)[0].source.user_id == reset.source.user_id  # the same actor answers
    assert kit.hub.pcm("dev-office") == b""  # the confirm prompt is never spoken
    assert reset.message_id not in kit.adapter._resets  # the gate reply consumed its entry


async def test_banner_after_the_confirm_is_still_captioned(kit):
    kit.adapter._on_utterance("dev-office", utterance(), "wake")
    await kit.settle()
    reset = resets(kit)[0]
    await kit.adapter.send("office", CONFIRM_GATE_TEXT, reply_to=reset.message_id)
    await kit.settle()
    approve = approvals(kit)[0]
    await kit.adapter.send("office", "\u2728 Session reset! Starting fresh.", reply_to=approve.message_id)
    captions = kit.hub.controls("dev-office", "caption")
    assert any("\u2728" in c.get("text", "") for c in captions)
    assert kit.hub.pcm("dev-office") == b""


async def test_unconfirmation_reply_is_answered_exactly_once(kit):
    kit.adapter._on_utterance("dev-office", utterance(), "wake")
    await kit.settle()
    reset = resets(kit)[0]
    await kit.adapter.send("office", CONFIRM_GATE_TEXT, reply_to=reset.message_id)
    await kit.settle()
    # The same gate text arriving twice (a resend) must not open a second approval.
    await kit.adapter.send("office", CONFIRM_GATE_TEXT, reply_to=reset.message_id)
    await kit.settle()
    assert len(approvals(kit)) == 1


async def test_seed_after_restart_decides_from_wall_clock(tmp_path):
    conn = sqlite3.connect(":memory:", check_same_thread=False)
    store = HousemateStore(conn)
    kit = Kit(tmp_path, extra={"conversation": "per_room", "session_idle_minutes": 120}).wire()
    # Yesterday's episode: the first utterance must rotate.
    store.set_chat_activity("office", time.time() - 24 * 3600)
    store.set_chat_activity("kitchen", time.time() - 60)
    kit.adapter._seed_episodes(store)
    assert kit.adapter.router.session_expired("office")
    assert not kit.adapter.router.session_expired("kitchen")
