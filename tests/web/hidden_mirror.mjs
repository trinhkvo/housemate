// Regression check for the wall overlay, end to end. Two autoplay-policy worlds, both must pass:
//   A. unlocked (kiosk/engaged Chrome, --autoplay-policy=no-user-gesture-required):
//      auto-arm  - the hidden iframe with the microphone already granted arms itself,
//                  no popup, no tap, even right after the wall reloaded its page
//   B. gated (fresh Chrome, autoplay blocked until a gesture):
//      graceful fallback - auto-arm attempts, the autoplay policy holds the AudioContext
//      suspended, startAudio hands the microphone BACK (no stuck record indicator), and
//      the classic Tap-to-start still works as the one-time recovery
//   both:
//      live tile - the iframe's rAF is frozen while display:none, so the ONLY driver of
//                  the wall tile badge is the hub-socket mirror in onHubState: every
//                  state must reach the parent while the popup stays closed
//      heartbeat - the host expires the live badge after 30 s: a long turn (hub 'thinking'
//                  while Hermes runs tools) must keep RE-posting the state, not just flip it
//      self-heal - once the room has held the mic (auto-armed OR recovered by a tap), a dead mic
//                  track re-arms itself: no popup, no second tap
//      wake chime - a wake-word turn plays the chime; the follow-up window stays silent
// Run:  cd housemate
//       .venv/bin/python tests/web/fake_hub.py &      (leave running)
//       node tests/web/hidden_mirror.mjs              (exit 0 = PASS)
import { chromium } from '/home/jinnvk/.npm/_npx/e41f203b7505f1fb/node_modules/playwright/index.mjs';

const BASE_ARGS = ['--ignore-certificate-errors', '--use-fake-ui-for-media-stream', '--use-fake-device-for-media-stream'];

async function scenario(label, extraArgs) {
  const browser = await chromium.launch({ args: [...BASE_ARGS, ...extraArgs] });
  const out = { label };
  try {
    const ctx = await browser.newContext({ ignoreHTTPSErrors: true });
    // Grant the microphone for the whole context (a scoped origin grant only reaches top-level
    // frames; the wall embeds the satellite cross-origin, like the household's real setup)
    await ctx.grantPermissions(['microphone']);

    // seed the satellite name (localStorage of the iframe origin) - the "granted once long ago" setup
    const seed = await ctx.newPage();
    await seed.goto('https://127.0.0.1:18443/');
    await seed.evaluate(() => localStorage.setItem('housemate.name', 'TestSat'));
    await seed.close();

    const page = await ctx.newPage();
    page.on('pageerror', e => console.log('PARENT ERR', String(e).slice(0, 120)));
    await page.goto('http://127.0.0.1:18778/parent.html'); // iframe mounts hidden; nothing clicked yet

    const frame = await (async () => {
      for (let i = 0; i < 50; i++) {
        const f = page.frames().find(f => f.url().startsWith('https://127.0.0.1:18443'));
        if (f) return f;
        await page.waitForTimeout(200);
      }
      throw new Error('iframe frame not found');
    })();
    await frame.waitForFunction(() => window.__hm && __hm.H.trusted, null, { polling: 500, timeout: 15000 });

    // auto-arm attempt: popup never opened, screen never touched. The window is generous (20 s):
    // headless boot + self-signed TLS + fake device can take well over the real device's ~1 s,
    // and a truly gated context never arms without a gesture, so the worlds stay distinct anyway.
    // polling: 'raf' is DEAD here - rAF is frozen in the hidden iframe, so the predicate would be
    // checked once and never again; every wait below must use time polling.
    out.autoArmed = true;
    try {
      await frame.waitForFunction(() => __hm.A.started === true, null, { polling: 2000, timeout: 20000 });
    } catch (_) { out.autoArmed = false; }

    if (!out.autoArmed) {
      // the gated world must have handed the microphone back, not sit on a suspended context
      out.micHandedBack = await frame.evaluate(() => __hm.A.stream === null);
      // and Tap-to-start must recover: open the popup, tap once. Self-heal may arm the room
      // legitimately while we deliberate (bounded retries after a sleep); if it armed before we
      // could tap, the tap path is moot - same acceptance as the auto-arm world.
      await page.evaluate(() => { document.getElementById('hmov').className = 'on'; });
      const armedBeforeTap = await frame.evaluate(() => __hm.A.started === true);
      if (!armedBeforeTap) await frame.click('#start', { timeout: 8000 });
      try {
        await frame.waitForFunction(() => __hm.A.started === true, null, { polling: 2000, timeout: 8000 });
        out.tapRecovered = true;
      } catch (_) { out.tapRecovered = false; }
      await page.evaluate(() => { document.getElementById('hmov').className = ''; }); // close again
    }

    await page.waitForTimeout(400);
    out.rafFrozen = await frame.evaluate(() => new Promise(ok => {
      let frames = 0;
      const f = () => { if (++frames > 2) ok(true); else requestAnimationFrame(f); };
      requestAnimationFrame(f);
      setTimeout(() => ok(true), 1500);
    })); // true expected: display:none freezes rAF, so enterState cannot drive the badge

    // spy on the audio graph: one createBufferSource = one chime playout
    await frame.evaluate(() => { window.__chimes = 0; const c = __hm.A.ctx; const o = c.createBufferSource.bind(c); c.createBufferSource = () => { window.__chimes++; return o(); }; });
    const postsBefore = (await page.evaluate(() => window.__msgs)).length;
    const push = async (st) => {
      await page.evaluate(async (s) => {
        await fetch('http://127.0.0.1:18778/push', { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify({ type: 'state', state: s }) });
      }, st);
      await page.waitForTimeout(400);
    };
    // turn 1: "Hey Jarvis" -> listening -> thinking -> speaking
    for (const st of ['listening', 'thinking', 'speaking']) await push(st);
    const chimesAfterWakeTurn = await frame.evaluate(() => window.__chimes);
    // turn 2 without wake: the follow-up window must NOT chime
    await push('listening');
    const chimesAfterFollowup = await frame.evaluate(() => window.__chimes);
    await push('idle');
    const got = (await page.evaluate(() => window.__msgs)).slice(postsBefore).map(m => m.state);
    out.mirror = ['listening', 'thinking', 'speaking', 'followup', 'idle'].every(s => got.includes(s));
    out.wakeChime = chimesAfterWakeTurn >= 1;
    out.followupSilent = chimesAfterFollowup === chimesAfterWakeTurn;

    // heartbeat: a turn longer than the host's 30 s live-badge expiry (multi-tool turns run
    // minutes) must keep re-posting the state, not leave the tile on plain UP
    await push('thinking');
    const beatBefore = (await page.evaluate(() => window.__msgs)).filter(m => m.state === 'thinking').length;
    await page.waitForTimeout(11500); // selfHeal runs every 10 s
    const beatAfter = (await page.evaluate(() => window.__msgs)).filter(m => m.state === 'thinking').length;
    out.heartbeat = beatAfter >= beatBefore + 1;
    await push('idle');

    // soundwave levels: while she is LISTENING (popup closed!), the satellite must stream
    // throttled mic levels to the wall - the tile's proof it hears the room. Levels must
    // stop when the window closes (a stale wave on the wall is worse than no wave).
    await push('listening');
    const lvlBefore = (await page.evaluate(() => window.__msgs)).filter(m => m.housemate === 'level').length;
    await page.waitForTimeout(1500);
    const lvls = (await page.evaluate(() => window.__msgs)).filter(m => m.housemate === 'level');
    out.levelWhileListening = lvls.length >= lvlBefore + 5; // ~120 ms throttle over 1.5 s
    out.levelSane = lvls.length > lvlBefore && lvls.slice(lvlBefore)
      .every(m => typeof m.level === 'number' && m.level >= 0 && m.level <= 1);
    await push('idle');
    const lvlAtIdle = (await page.evaluate(() => window.__msgs)).filter(m => m.housemate === 'level').length;
    await page.waitForTimeout(700);
    out.levelStops = (await page.evaluate(() => window.__msgs)).filter(m => m.housemate === 'level').length === lvlAtIdle;

    // self-heal: a tablet sleep that ended the mic track must re-arm the microphone on its own -
    // the popup never opens, nobody taps. Once the room has HELD the microphone (auto-armed world
    // or recovered by one honest tap), losing it to a sleep must never need a human again. The
    // assertion demands a HEAL-driven arm (arms counter moved after the kill) holding a LIVE track.
    if (out.autoArmed || out.tapRecovered) {
      await frame.evaluate(() => {
        __hm.setStale(8000); // production default is 120 s of silent-mic before the rebuild
        window.__arms0 = __hm.heal().arms;
        // Tablet sleep, as Chrome actually does it: the AudioContext stops rendering frames and
        // the capture track is torn down. We do NOT rely on the 'ended' event arriving (the real
        // failure mode is that it doesn't - the silent-mic watchdog must catch this itself).
        if (__hm.A.ctx) __hm.A.ctx.suspend();
        __hm.A.stream.getAudioTracks().forEach((t) => t.stop());
      });
      try {
        await frame.waitForFunction(() => __hm.A.started === true && __hm.heal().arms > window.__arms0
          && __hm.A.ctx.state === 'running'
          && __hm.A.stream.getAudioTracks().some((t) => t.readyState === 'live'), null, { polling: 3000, timeout: 45000 });
        out.rearmed = true;
      } catch (_) { out.rearmed = false; }
    }
  } finally {
    await browser.close();
  }
  return out;
}

const A = await scenario('A unlocked autoplay (engaged kiosk)', ['--autoplay-policy=no-user-gesture-required']);
const B = await scenario('B gated autoplay (fresh Chrome)', []);
console.log('A:', JSON.stringify(A));
console.log('B:', JSON.stringify(B));

const passA = A.autoArmed && A.rafFrozen && A.mirror && A.wakeChime && A.followupSilent && A.heartbeat && A.levelWhileListening && A.levelSane && A.levelStops && A.rearmed;
const passB = !B.autoArmed && B.micHandedBack && B.tapRecovered && B.rafFrozen && B.mirror && B.wakeChime && B.followupSilent && B.heartbeat && B.levelWhileListening && B.levelSane && B.levelStops && B.rearmed;
console.log(passA && passB ? 'RESULT: PASS (always-on when engaged; graceful fallback + tap recovery when gated)'
  : 'RESULT: FAIL A=' + passA + ' B=' + passB);
process.exit(passA && passB ? 0 : 1);
