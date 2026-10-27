"""Talks to Hermes on a test NativeCluster as the chat page does: signs in,
opens the app, loads the page, connects the chat's socket, starts a turn
(POST /nc/turn) and sends a message, printing what comes back.

    try_chat.py <front> <password> <message> [seconds]
"""

import http.cookiejar
import json
import sys
import time
import urllib.request

import websockets.sync.client as wsc

front, password = sys.argv[1], sys.argv[2]
messages = sys.argv[3].split(" || ")
limit = float(sys.argv[4]) if len(sys.argv) > 4 else 300

jar = http.cookiejar.CookieJar()
opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
req = urllib.request.Request(front + "/api/v1/auth/login", method="POST",
                             data=json.dumps({"email": "developer@ncdev.local", "password": password}).encode(),
                             headers={"Content-Type": "application/json"})
token = json.load(opener.open(req))["token"]
r = opener.open(urllib.request.Request(front + "/apps/private.hermes/", headers={"Authorization": "Bearer " + token}))
app = r.geturl().split("/", 3)
origin = app[0] + "//" + app[2]
page = r.read().decode()
print("page:", r.status, "Hermes" in page, origin)
cookie = "; ".join("%s=%s" % (c.name, c.value) for c in jar if origin.split("//")[1].split(":")[0] in c.domain or not c.domain)


def post_turn():
    q = urllib.request.Request(origin + "/nc/turn", method="POST", data=json.dumps({"conversation": live}).encode(),
                               headers={"Origin": origin, "Content-Type": "application/json"})
    return opener.open(q).status


ws = wsc.connect(origin.replace("http", "ws") + "/api/ws", additional_headers={"Cookie": cookie, "Origin": origin},
                 max_size=None, open_timeout=30)
ids = iter(range(1, 10_000))
waiting = {}


def call(method, params):
    i = next(ids)
    ws.send(json.dumps({"jsonrpc": "2.0", "id": i, "method": method, "params": params}))
    return i


start = time.time()
live = None
sent = False
words = ""
while time.time() - start < limit:
    try:
        raw = ws.recv(timeout=5)
    except TimeoutError:
        continue
    for line in str(raw).splitlines():
        if not line.strip():
            continue
        m = json.loads(line)
        if m.get("method") == "event":
            p = m["params"]
            t, pl = p.get("type"), p.get("payload") or {}
            if t == "gateway.ready":
                print("gateway.ready")
                waiting[call("client.capabilities", {"server_requests": True})] = "caps"
                waiting[call("session.create", {"source": "nativecluster"})] = "create"
            elif t == "message.delta":
                words += pl.get("text", "")
            elif t == "message.complete":
                print("%.1f s  message.complete: %r" % (time.time() - start, (pl.get("text") or words)[:600]))
                words = ""
                if not messages:
                    sys.exit(0)
                print("turn:", post_turn())
                waiting[call("prompt.submit", {"session_id": live, "text": messages.pop(0)})] = "submit"
            elif t in ("tool.start", "tool.complete", "error", "status.update", "message.start"):
                print("%.1f s  %s %s" % (time.time() - start, t, json.dumps(pl)[:300]))
        elif m.get("method") and "id" in m:
            print("server asks:", m["method"], json.dumps(m.get("params"))[:300])
            ws.send(json.dumps({"jsonrpc": "2.0", "id": m["id"], "result": {"choice": "once"}}))
        elif m.get("id") in waiting:
            what = waiting.pop(m["id"])
            if "error" in m:
                print(what, "error:", m["error"])
                sys.exit(1)
            if what == "create":
                live = m["result"]["session_id"]
                print("session", live, "turn:", post_turn())
                waiting[call("prompt.submit", {"session_id": live, "text": messages.pop(0)})] = "submit"
            elif what == "submit":
                print("submitted:", m["result"])
print("no answer within %d s" % limit)
sys.exit(1)
