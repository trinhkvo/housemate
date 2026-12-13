// Repro: does the hidden wall overlay mirror hub state to the parent?
// Regression check for the wall overlay: with the popup closed the iframe's rAF is
// frozen, so the ONLY driver of the wall tile badge is the hub-socket mirror in
// onHubState. This drives the real web/app.js against a fake hub and asserts every
// state reaches the parent while hidden, the wake turn chimes, the follow-up stays
// silent. Run: (cd housemate && tests/.venv/bin/python tests/web/fake_hub.py &) then
// node tests/web/hidden_mirror.mjs
import { chromium } from '/home/jinnvk/.npm/_npx/e41f203b7505f1fb/node_modules/playwright/index.mjs';

const browser = await chromium.launch({ args: [
  '--ignore-certificate-errors',
  '--use-fake-ui-for-media-stream',
  '--use-fake-device-for-media-stream',
] });
const ctx = await browser.newContext({ ignoreHTTPSErrors: true });

// seed the satellite name (localStorage of the iframe origin)
const seed = await ctx.newPage();
await seed.goto('https://127.0.0.1:18443/');
await seed.evaluate(() => localStorage.setItem('housemate.name', 'TestSat'));
await seed.close();

const page = await ctx.newPage();
page.on('pageerror', e => console.log('PARENT ERR', String(e).slice(0, 120)));
await page.goto('http://127.0.0.1:18778/parent.html');

const frame = await (async () => {
  for (let i = 0; i < 50; i++) {
    const f = page.frames().find(f => f.url().startsWith('https://127.0.0.1:18443'));
    if (f) return f;
    await page.waitForTimeout(200);
  }
  throw new Error('iframe frame not found');
})();
await frame.waitForFunction(() => window.__hm && __hm.H.trusted, null, { timeout: 15000 });
console.log('paired, screen=', await frame.evaluate(() => __hm.H.hubState));

// user opens the popup and taps to start (needs a visible frame for the gesture)
await page.evaluate(() => { document.getElementById('hmov').className = 'on'; });
await frame.click('#start', { timeout: 5000 });
await frame.waitForFunction(() => __hm.A.started === true, null, { timeout: 8000 });
console.log('mic started, visible mirror posts=', (await page.evaluate(() => window.__msgs)).length);

// user closes the popup (iframe stays mounted, display:none)
await page.evaluate(() => { document.getElementById('hmov').className = ''; });
await page.waitForTimeout(500);
const hiddenFlag = await frame.evaluate(() => document.hidden);
const rafFrozen = await frame.evaluate(() => new Promise(ok => {
  let frames = 0;
  const f = () => { if (++frames > 2) ok(false); else requestAnimationFrame(f); };
  requestAnimationFrame(f);
  setTimeout(() => ok(true), 1500);
}));
console.log('iframe document.hidden =', hiddenFlag, '| rAF frozen =', rafFrozen);

// the household says "Hey Jarvis" -> hub drives states while the popup is closed
// spy on the audio graph: one createBufferSource = one chime playout
await frame.evaluate(() => { window.__chimes = 0; const c = __hm.A.ctx; const o = c.createBufferSource.bind(c); c.createBufferSource = () => { window.__chimes++; return o(); }; });
const postsBefore = (await page.evaluate(() => window.__msgs)).length;
const push = async (st) => {
  await page.evaluate(async (s) => {
    await fetch('http://127.0.0.1:18778/push', { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify({ type: 'state', state: s }) });
  }, st);
  await page.waitForTimeout(400);
};
// turn 1: wake -> listening -> thinking -> speaking
for (const st of ['listening', 'thinking', 'speaking']) await push(st);
const chimesAfterWakeTurn = await frame.evaluate(() => window.__chimes);
// turn 2 without wake: the follow-up window must NOT chime
await push('listening');
const chimesAfterFollowup = await frame.evaluate(() => window.__chimes);
await push('idle');
const msgs = await page.evaluate(() => window.__msgs);
const after = msgs.slice(postsBefore);
console.log('posts after close =', JSON.stringify(after.map(m => m.state)));
console.log('chimes: wake turn =', chimesAfterWakeTurn, '| follow-up turn added =', chimesAfterFollowup - chimesAfterWakeTurn);
const got = after.map(m => m.state);
const okMirror = ['listening', 'thinking', 'speaking', 'followup', 'idle'].every(s => got.includes(s));
const okChime = chimesAfterWakeTurn >= 1 && chimesAfterFollowup === chimesAfterWakeTurn;
console.log(okMirror && okChime ? 'RESULT: PASS (mirror live + wake chime, follow-up silent)'
  : 'RESULT: FAIL mirror=' + okMirror + ' chime=' + okChime);
await browser.close();
process.exit(okMirror && okChime ? 0 : 1);
