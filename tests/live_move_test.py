#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""A channel moved to another multiplex through `dvbtx run` (two null radios): a copied channel keeps its
source running (same input, its ffmpeg not restarted) and plays in the other multiplex within seconds, in
that multiplex's PAT and no more in the first one's, with the same service_id and number, written under
the other [[carrier]] of the file; a channel too big for the room left refused, moved when forced; a
re-encoded channel moved with its encoder started again; a move pending in the file (the page) applied
without restarting the transmission; to a stopped multiplex, its source paused at once and playing when
the multiplex is on again; the command line moving one in the file while dvbtx is stopped.

Ports 27100-27999, 18195.

usage: python3 tests/live_move_test.py
"""
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import tomllib
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import live_channels_test as lc          # noqa: E402  (clips)

URL = "http://127.0.0.1:18195"
check, wait_for, FAILS = lc.check, lc.wait_for, lc.FAILS


def api(method, path, body=None):
    data = json.dumps(body).encode() if body is not None else (b"{}" if method == "POST" else None)
    req = urllib.request.Request(URL + path, method=method, data=data, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        return dict(json.load(e), status=e.code)


def status():
    try:
        return api("GET", "/api/status")
    except (OSError, ValueError):
        return {}


def where(st, sid):
    """(index of the carrier that lists the channel, its live source, carriers whose engine has it)"""
    listed = next((c["index"] for c in st.get("carriers", []) for s in c["services"] if s["sid"] == sid), None)
    live = next(((s.get("live") or {}).get("source") for c in st.get("carriers", []) for s in c["services"]
                 if s["sid"] == sid), None)
    eng = [c["index"] for c in st.get("carriers", []) if any(x["sid"] == sid for x in (c.get("live") or {}).get("services", []))]
    return listed, live, eng


def input_of(st, name):
    return next((i for i in st.get("inputs", []) if i["name"] == name and i["role"] == "primary"), None)


def pat(mux, seconds=3):
    """program numbers of the PAT of a multiplex's monitoring stream"""
    data = b""
    try:
        with urllib.request.urlopen(f"{URL}/api/mux/{mux}.ts", timeout=10) as r:
            end = time.monotonic() + seconds
            while time.monotonic() < end:
                data += r.read(188 * 256)
    except OSError:
        pass
    progs = set()
    for i in range(0, len(data) - 187, 188):
        p = data[i:i + 188]
        if p[0] != 0x47 or ((p[1] & 0x1F) << 8 | p[2]) != 0 or not p[1] & 0x40:
            continue
        off = 4 + (1 + p[4 + 1] if p[3] & 0x20 else 0)
        off += 1 + p[off]                             # pointer field
        if p[off] != 0:
            continue
        end = off + 3 + ((p[off + 1] & 0x0F) << 8 | p[off + 2]) - 4
        for j in range(off + 8, end, 4):
            n = p[j] << 8 | p[j + 1]
            if n:
                progs.add(n)
    return progs


def big_clip(path):
    """6 s at 4 Mbit/s constant: more than the small multiplex leaves"""
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                    "testsrc2=size=640x360:rate=25,noise=alls=40:allf=t", "-f", "lavfi", "-i", "sine=frequency=500",
                    "-t", "6", "-c:v", "libx264", "-preset", "ultrafast", "-g", "25", "-b:v", "4M", "-minrate", "4M",
                    "-maxrate", "4M", "-bufsize", "1M", "-x264-params", "nal-hrd=cbr", "-c:a", "aac", "-b:a", "64k",
                    "-f", "mpegts", "-muxrate", "4300k", path], check=True)


def main():
    tmp = tempfile.mkdtemp(prefix="dvbtx-move-")
    a, b, g = (os.path.join(tmp, f"{n}.ts") for n in ("a", "b", "g"))
    lc.make_clip(a, 0, 300)
    lc.make_clip(b, 120, 450)
    big_clip(g)
    cfgp = os.path.join(tmp, "dvbtx.toml")
    with open(cfgp, "w") as f:
        f.write(f"""# test
work_dir = "{tmp}/work"
[network]
name = "Test"
[web]
listen = "127.0.0.1:18195"
[ingest]
base_port = 27100
monitor_base_port = 27900
[monitoring]
tsduck = false
[engine]
binary = "{ROOT}/engine/build/dvbtx-engine"
[[radio]]
name = "r1"
driver = "null"
[[radio]]
name = "r2"
driver = "null"
[[carrier]]
name = "Mux A"
radio = "r1"
standard = "dvbt"
frequency = 482_000_000
  [[carrier.service]]
  name = "Alpha"
  source = "{a}"
  [[carrier.service]]
  name = "Gros"
  source = "{g}"
  [[carrier.service]]
  name = "Mire"
  source = "lavfi:testsrc2=size=320x180:rate=25"
[[carrier]]
name = "Mux B"
radio = "r2"
standard = "dvbt"
frequency = 490_000_000
bandwidth = 6_000_000
constellation = "qpsk"
code_rate = "1/2"
guard = "1/4"
  [[carrier.service]]
  name = "Bravo"
  source = "{b}"
""")
    sup = subprocess.Popen([sys.executable, "-m", "dvbtx", "run", "-c", cfgp], cwd=ROOT,
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    log = []
    threading.Thread(target=lambda: [log.append(l.rstrip()) for l in sup.stdout], daemon=True).start()
    try:
        def playing(name):
            st = status()
            return all((s.get("live") or {}).get("source") == "primary" for c in st.get("carriers", [])
                       for s in c["services"] if s["name"] == name) and any(
                s["name"] == name for c in st.get("carriers", []) for s in c["services"])
        check(wait_for(lambda: all(playing(n) for n in ("Alpha", "Gros", "Mire", "Bravo")), 90), "all four on air")
        time.sleep(3)
        st = status()
        sid = {s["name"]: s["sid"] for c in st["carriers"] for s in c["services"]}
        lcn = {s["name"]: s["lcn"] for c in st["carriers"] for s in c["services"]}
        before = input_of(st, "Alpha")
        check(pat(0) >= {sid["Alpha"], sid["Gros"]} and sid["Alpha"] not in pat(1), "Alpha in the PAT of Mux A only")

        # 1. a copied channel to Mux B: its source keeps running
        r = api("PATCH", f"/api/channels/0x{sid['Alpha']:04X}", {"carrier": "Mux B"})
        check(r.get("ok") and r.get("saved") and [d["what"] for d in r.get("detail", [])] == ["moved"]
              and r["detail"][0]["to"] == "Mux B", f"moved: {r.get('detail')} {r.get('error')}")
        check(wait_for(lambda: where(status(), sid["Alpha"]) == (1, "primary", [1]), 10),
              f"playing in Mux B, gone from Mux A's engine: {where(status(), sid['Alpha'])}")
        st = status()
        after = input_of(st, "Alpha")
        check(after and after["index"] == before["index"] and after["uptime"] >= before["uptime"]
              and after["restarts"] == before["restarts"], f"same input, its ffmpeg not restarted "
              f"({before['index']} up {before['uptime']} s -> {after and after['index']} up {after and after['uptime']} s)")
        s = next(x for c in st["carriers"] for x in c["services"] if x["name"] == "Alpha")
        check((s["sid"], s["lcn"]) == (sid["Alpha"], lcn["Alpha"]), "same service_id and number")
        time.sleep(3)                       # the monitoring stream is a few seconds behind the air
        p0, p1 = pat(0), pat(1)
        check(sid["Alpha"] in p1 and sid["Alpha"] not in p0, f"in the PAT of Mux B, no more in Mux A's ({p0} / {p1})")
        doc = tomllib.load(open(cfgp, "rb"))
        check([x["name"] for x in doc["carrier"][1]["service"]] == ["Bravo", "Alpha"]
              and "Alpha" not in [x["name"] for x in doc["carrier"][0]["service"]], "written under Mux B in the file")
        check(not api("GET", "/api/config").get("pending"), "nothing pending")

        # 2. too big for the room left in Mux B: refused, then forced
        r = api("PATCH", f"/api/channels/0x{sid['Gros']:04X}", {"carrier": 1})
        check(r.get("status") == 400 and "does not fit" in r.get("error", ""), f"Gros refused: {r.get('error')}")
        check(where(status(), sid["Gros"])[0] == 0, "Gros still in Mux A")
        r = api("PATCH", f"/api/channels/0x{sid['Gros']:04X}", {"carrier": 1, "force": True})
        check(r.get("ok"), f"moved when forced: {r.get('error')}")
        check(wait_for(lambda: any("overload.1" == a.get("key") or "exceeds" in (a.get("message") or "")
                                   for a in status().get("alerts", [])), 15), "Mux B overloaded: alert")
        r = api("PATCH", f"/api/channels/0x{sid['Gros']:04X}", {"carrier": "Mux A"})
        check(r.get("ok") and wait_for(lambda: where(status(), sid["Gros"]) == (0, "primary", [0]), 15),
              "Gros back in Mux A")

        # 3. a re-encoded channel: its encoder started again, for the new multiplex's share
        enc = input_of(status(), "Mire")
        r = api("PATCH", f"/api/channels/0x{sid['Mire']:04X}", {"carrier": "Mux B"})
        check(r.get("ok") and [d["what"] for d in r.get("detail", [])] == ["moved"], f"Mire moved: {r.get('error')}")
        check(wait_for(lambda: where(status(), sid["Mire"]) == (1, "primary", [1]), 30), "Mire plays in Mux B")
        new = input_of(status(), "Mire")
        check(new and new["index"] != enc["index"], "a new encoder")

        # 4. pending in the file (the page), then applied: no restart
        r = api("PATCH", f"/api/channels/0x{sid['Alpha']:04X}?apply=0", {"carrier": 0})
        check(r.get("ok") and r.get("pending"), f"saved, pending: {r}")
        pend = api("GET", "/api/config").get("pending") or []
        check(any(p.get("name") == "Alpha" and (p.get("keys") or {}).get("carrier") == [1, 0] for p in pend),
              f"the pending change says it: {pend}")
        check(where(status(), sid["Alpha"])[0] == 1, "not applied yet")
        r = api("POST", "/api/config/apply")
        check(r.get("ok") and r.get("restarted") is False, f"applied without restarting: {r.get('error')}")
        check(wait_for(lambda: where(status(), sid["Alpha"]) == (0, "primary", [0]), 10), "Alpha back in Mux A")
        check(input_of(status(), "Alpha")["index"] == before["index"], "still the same input")
        check(status()["engine"]["restarts"] == 0, "the engine never restarted")

        # 5. to a multiplex stopped: its source paused at once, playing when the multiplex is on again
        r = api("POST", "/api/carrier/1/stop")
        check(r.get("ok"), f"Mux B stopped: {r.get('error')}")
        r = api("PATCH", f"/api/channels/0x{sid['Alpha']:04X}", {"carrier": 1})
        check(r.get("ok") and input_of(status(), "Alpha")["state"] == "paused",
              f"moved to the stopped Mux B: its source paused ({input_of(status(), 'Alpha')['state']})")
        r = api("POST", "/api/carrier/1/start")
        check(r.get("ok") and wait_for(lambda: where(status(), sid["Alpha"]) == (1, "primary", [1]), 30),
              f"Mux B on again: Alpha plays there {where(status(), sid['Alpha'])}")
        check(not any("Traceback" in x for x in log), "no error in the log")
    finally:
        sup.terminate()
        try:
            sup.wait(15)
        except subprocess.TimeoutExpired:
            sup.kill()
    if FAILS:
        print("\n".join(log[-40:]))

    # 5. dvbtx stopped: the command line moves it in the file
    r = subprocess.run([sys.executable, "-m", "dvbtx", "channel", "move", "Bravo", "Mux A", "-c", cfgp, "--offline"],
                       cwd=ROOT, capture_output=True, text=True)
    doc = tomllib.load(open(cfgp, "rb"))
    check(r.returncode == 0 and "Bravo" in [x["name"] for x in doc["carrier"][0]["service"]],
          f"dvbtx channel move, offline: {r.stdout.strip()} {r.stderr.strip()}")
    print("live_move_test: OK" if not FAILS else f"live_move_test: FAILED ({len(FAILS)})")
    sys.exit(1 if FAILS else 0)


if __name__ == "__main__":
    main()
