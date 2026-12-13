"""Fake Housemate hub for the wall-overlay repro.

Serves the real fork's web/ over HTTPS (18443, self-signed), answers `hello`
with `paired`, and exposes POST /push (http 18778) to send control messages
(e.g. {"type":"state","state":"listening"}) to every connected satellite.
Also serves parent.html on http 18778 (the wall-like host page).
"""
import asyncio
import json
import pathlib
import ssl

from aiohttp import web

ROOT = pathlib.Path(__file__).parent
WEB = pathlib.Path(__file__).resolve().parents[2] / "web"
CERT = pathlib.Path("/home/jinnvk/.hermes/plugin-data/housemate/hub-cert.pem")
KEY = pathlib.Path("/home/jinnvk/.hermes/plugin-data/housemate/hub-key.pem")

sessions = {}  # ws -> asyncio.Queue


async def ws_handler(request):
    ws = web.WebSocketResponse()
    await ws.prepare(request)
    q = asyncio.Queue()
    sessions[ws] = q
    try:
        async for msg in ws:
            if msg.type == web.WSMsgType.TEXT:
                try:
                    m = json.loads(msg.data)
                except ValueError:
                    continue
                if m.get("type") == "hello":
                    await ws.send_json({
                        "type": "paired", "device_key": "dk-test",
                        "room": "office", "room_name": "Office",
                        "rooms": [{"slug": "office", "name": "Office"}],
                        "wake": "hey_jarvis", "conversation": "follow", "hub_name": "TestHub",
                    })
                    asyncio.ensure_future(_pump(ws, q))
            # BINARY (mic audio) is ignored
    finally:
        sessions.pop(ws, None)
    return ws


async def _pump(ws, q):
    try:
        while not ws.closed:
            await ws.send_json(await q.get())
    except Exception:
        pass


async def push(request):
    body = await request.json()
    for q in list(sessions.values()):
        q.put_nowait(body)
    return web.json_response({"ok": True, "n": len(sessions)})


async def main():
    hub = web.Application()
    hub.router.add_get("/ws", ws_handler)
    hub.router.add_get("/", lambda r: web.FileResponse(WEB / "index.html"))
    hub.router.add_static("/static-web", str(WEB))
    for name in ("index.html", "app.js", "ui.js", "face.js", "player.js", "prompt.js",
                 "mic-worklet.js", "chime.wav", "style.css", "icon.svg", "manifest.webmanifest"):
        hub.router.add_get("/" + name, (lambda n: lambda r: web.FileResponse(WEB / n))(name))
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(str(CERT), str(KEY))

    site_api = web.Application()
    site_api.router.add_post("/push", push)
    site_api.router.add_get("/{path:.*}", lambda r: web.FileResponse(ROOT / "parent.html")
                             if r.match_info.get("path", "") in ("", "parent.html")
                             else web.Response(status=404))

    runner_hub = web.AppRunner(hub)
    runner_api = web.AppRunner(site_api)
    await runner_hub.setup()
    await runner_api.setup()
    await web.TCPSite(runner_hub, "127.0.0.1", 18443, ssl_context=ctx).start()
    await web.TCPSite(runner_api, "127.0.0.1", 18778).start()
    print("fake hub: https://127.0.0.1:18443  api http://127.0.0.1:18778", flush=True)
    await asyncio.Event().wait()


asyncio.run(main())
