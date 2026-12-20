#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""The Guide TV tab through `dvbtx run` (null radio): an XMLTV guide given by URL from the API, saved in the
file and loaded without restarting the transmission nor leaving a pending change; a channel matched by its
name, another by the epg_id chosen; programmes entered by hand (once, every day) sent in the EIT at once and
taking the place of the guide's programme they overlap, changed then removed; the EIT received in the
multiplex (TSDuck); invalid settings refused with the file left as it was.

Ports 26100-26999, 18191.

usage: python3 tests/live_epg_test.py
"""
import datetime as dt
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from zoneinfo import ZoneInfo

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import live_channels_test as lc          # noqa: E402  (clips)

URL = "http://127.0.0.1:18191"
PARIS = ZoneInfo("Europe/Paris")
check, wait_for, FAILS = lc.check, lc.wait_for, lc.FAILS


def api(method, path, body=None):
    data = json.dumps(body).encode() if body is not None else (b"{}" if method == "POST" else None)
    req = urllib.request.Request(URL + path, method=method, data=data, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        return dict(json.load(e), status=e.code)


def get(f, default=None):
    try:
        return f(api("GET", "/api/status"))
    except (OSError, ValueError, KeyError, IndexError, TypeError):
        return default


def eit_titles(seconds=7):
    """event names of the EIT of multiplex 0 received during a few seconds: {service_id: set(names)}"""
    ts = []
    try:
        with urllib.request.urlopen(URL + "/api/mux/0.ts", timeout=10) as r:
            end = time.monotonic() + seconds
            while time.monotonic() < end:
                ts.append(r.read(188 * 512))
    except OSError:
        pass
    # every section (an EIT schedule table with empty segments is never complete): text output only
    p = subprocess.run(["tstables", "--pid", "0x12", "--all-sections"], input=b"".join(ts), capture_output=True, timeout=60)
    out, sid = {}, None
    for line in p.stdout.decode("utf-8", "replace").splitlines():
        m = re.match(r"\s*Service Id: 0x[0-9A-Fa-f]+ \((\d+)\)", line)
        if m:
            sid = int(m.group(1))
        m = re.match(r'\s*Event name: "(.*)"$', line)
        if m and sid is not None:
            out.setdefault(sid, set()).add(m.group(1))
    return out


def xmltv(path):
    base = dt.datetime.now(PARIS).replace(minute=0, second=0, microsecond=0) - dt.timedelta(hours=1)
    t = lambda h: (base + dt.timedelta(hours=h)).strftime("%Y%m%d%H%M%S %z")      # noqa: E731
    progs = "".join(f'<programme start="{t(h)}" stop="{t(h + 1)}" channel="{cid}"><title>{cid} prog {h}</title>'
                    f'<desc>Description {h}</desc><category>Sport</category></programme>'
                    for cid in ("alpha.fr", "autre.fr") for h in range(30))
    with open(path, "w") as f:
        f.write('<?xml version="1.0" encoding="UTF-8"?><tv><channel id="alpha.fr"><display-name>Alpha</display-name>'
                f'</channel><channel id="autre.fr"><display-name>Autre chaîne</display-name></channel>{progs}</tv>')
    return base


def main():
    tmp = tempfile.mkdtemp(prefix="dvbtx-epg-")
    clips = [os.path.join(tmp, f"{n}.ts") for n in "ab"]
    for i, c in enumerate(clips):
        lc.make_clip(c, i * 70, 300 + 150 * i)
    cfgp = os.path.join(tmp, "dvbtx.toml")
    with open(cfgp, "w") as f:
        f.write(f"""# test
work_dir = "{tmp}/work"
[network]
name = "Test"
[epg]
schedule_cycle_ms = 2000            # the EIT schedule every 2 s: quickly received
[web]
listen = "127.0.0.1:18191"
[ingest]
base_port = 26100
monitor_base_port = 26900
[monitoring]
tsduck = false
[engine]
binary = "{ROOT}/engine/build/dvbtx-engine"
[[radio]]
name = "r"
driver = "null"
[[carrier]]
name = "Mux A"
standard = "dvbt"
frequency = 482_000_000
  [[carrier.service]]
  name = "Alpha"
  source = "{clips[0]}"
  [[carrier.service]]
  name = "Bravo"
  source = "{clips[1]}"
""")
    guide = os.path.join(tmp, "guide.xml")
    base = xmltv(guide)
    sup = subprocess.Popen([sys.executable, "-m", "dvbtx", "run", "-c", cfgp], cwd=ROOT,
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    log = []
    threading.Thread(target=lambda: [log.append(l.rstrip()) for l in sup.stdout], daemon=True).start()
    try:
        check(wait_for(lambda: get(lambda s: s["engine"]["running"]) and len(get(lambda s: s["inputs"], [])) >= 2, 60),
              "transmitting")
        v = api("GET", "/api/epg")
        sids = {s["name"]: s["sid"] for s in v.get("services", [])}
        check(set(sids) == {"Alpha", "Bravo"} and v.get("editable") and v.get("sources") == [],
              f"guide view: two channels, no source yet ({v.get('error')})")
        check(v.get("manual_file") == os.path.join(tmp, "epg-manual.json"), "programmes by hand beside the configuration")

        # 1. the guide by URL: saved, loaded, no restart, nothing pending
        r = api("PATCH", "/api/epg/settings", {"urls": [f"file://{guide}"], "days": 3, "url_refresh_s": 600})
        check(r.get("ok") and r.get("saved") and r.get("events", 0) >= 20, f"guide set and loaded: {r}")
        text = open(cfgp).read()
        check(f'urls = ["file://{guide}"]' in text and "days = 3" in text, "written in the file")
        c = api("GET", "/api/config")
        check(not c.get("pending"), f"not a pending change: {c.get('pending')}")
        check(get(lambda s: s["engine"]["restarts"]) == 0 and get(lambda s: s["engine"]["running"]), "no restart")
        v = api("GET", "/api/epg")
        sv = {s["name"]: s for s in v["services"]}
        check((sv["Alpha"]["match"] or {}).get("how") == "name" and sv["Alpha"]["events"] >= 20,
              f"Alpha matched by its name: {sv['Alpha']['match']}")
        check(sv["Bravo"]["match"] is None and sv["Bravo"]["events"] == 0, "Bravo without guide")
        check([x["id"] for x in v["channels"]] == ["alpha.fr", "autre.fr"] and v["sources"][0]["programmes"] == 60,
              f"the guide's channels listed: {[x['id'] for x in v['channels']]}")
        check(sv["Alpha"]["now"] and sv["Alpha"]["now"]["title"] == "alpha.fr prog 1", f"now: {sv['Alpha']['now']}")
        evs = api("GET", f"/api/epg/{sids['Alpha']}")
        check(evs and evs[0]["origin"] == "guide" and evs[0]["content"] == 0x40 and evs[0]["description"],
              "events with their category and description")

        # 2. Bravo given the guide's other channel
        r = api("PATCH", f"/api/channels/0x{sids['Bravo']:04X}", {"epg_id": "autre.fr"})
        check(r.get("ok"), f"epg_id set: {r}")
        v = api("GET", "/api/epg")
        sv = {s["name"]: s for s in v["services"]}
        check((sv["Bravo"]["match"] or {}).get("how") == "epg_id" and sv["Bravo"]["events"] >= 20, "Bravo matched by epg_id")
        check('epg_id = "autre.fr"' in open(cfgp).read(), "epg_id written in the file")

        # 3. programmes by hand
        start = (base + dt.timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M")      # this hour, 90 min: on now whatever the minute
        r = api("POST", "/api/epg/manual", {"sid": sids["Alpha"], "title": "Direct saisi", "start": start, "duration": 90,
                                            "content": 0x20, "age": 12})
        check(r.get("ok") and r.get("id"), f"programme added: {r}")
        pid = r.get("id")
        daily = api("POST", "/api/epg/manual", {"sid": sids["Bravo"], "title": "Rendez-vous quotidien", "repeat": "daily",
                                                "start": (base + dt.timedelta(hours=5)).strftime("%Y-%m-%dT%H:%M"), "duration": 30})
        check(daily.get("ok"), "daily programme added")
        man = json.load(open(os.path.join(tmp, "epg-manual.json")))["programmes"]
        check(len(man) == 2, "both in epg-manual.json")
        evs = api("GET", f"/api/epg/{sids['Alpha']}")
        titles = [e["title"] for e in evs[:4]]
        check(titles[:3] == ["alpha.fr prog 0", "Direct saisi", "alpha.fr prog 3"],
              f"the guide's programmes it overlaps left out: {titles}")
        v = api("GET", "/api/epg")
        check(next(s for s in v["services"] if s["name"] == "Alpha")["now"]["title"] == "Direct saisi", "now: the one by hand")
        bad = api("POST", "/api/epg/manual", {"sid": sids["Alpha"], "title": "x", "start": "demain", "duration": 10})
        check(bad.get("status") == 400 and "start" in bad.get("error", ""), f"bad date refused: {bad}")

        # 4. in the multiplex: the EIT (now/next and schedule)
        got = eit_titles()
        check("Direct saisi" in got.get(sids["Alpha"], set()), f"EIT: the programme by hand sent ({sorted(got.get(sids['Alpha'], []))[:4]})")
        check("Rendez-vous quotidien" in got.get(sids["Bravo"], set()) and "autre.fr prog 2" in got.get(sids["Bravo"], set()),
              "EIT: Bravo's guide and its daily programme")
        check("alpha.fr prog 2" not in got.get(sids["Alpha"], set()), "EIT: the programme replaced not sent")

        # 5. changed, then removed
        r = api("PATCH", f"/api/epg/manual/{pid}", {"title": "Direct modifié"})
        check(r.get("ok"), "programme changed")
        time.sleep(4)                       # the monitoring stream is a few seconds behind the air
        got = eit_titles()
        check("Direct modifié" in got.get(sids["Alpha"], set()) and "Direct saisi" not in got.get(sids["Alpha"], set()),
              "EIT: the new title")
        r = api("DELETE", f"/api/epg/manual/{pid}")
        check(r.get("ok"), "programme removed")
        evs = api("GET", f"/api/epg/{sids['Alpha']}")
        check([e["title"] for e in evs[:3]] == ["alpha.fr prog 0", "alpha.fr prog 1", "alpha.fr prog 2"], "the guide's back")
        check(api("DELETE", f"/api/epg/manual/{pid}").get("status") == 400, "removing it twice refused")

        # 6. invalid settings
        before = open(cfgp).read()
        r = api("PATCH", "/api/epg/settings", {"days": 40})
        check(r.get("status") == 400 and "days" in r.get("error", ""), f"40 days refused: {r}")
        r = api("PATCH", "/api/epg/settings", {"urls": ["ftp://x/guide.xml"]})
        check(r.get("status") == 400, "ftp:// refused")
        r = api("PATCH", "/api/epg/settings", {"pf_cycle_ms": 10})
        check(r.get("status") == 400, "a setting the page does not edit refused")
        check(open(cfgp).read() == before, "the file left as it was")
        # an unreachable guide: reported, the programmes already there kept
        r = api("PATCH", "/api/epg/settings", {"urls": [f"file://{guide}", "http://127.0.0.1:9/none.xml"]})
        v = api("GET", "/api/epg")
        check(r.get("ok") and any(x["error"] for x in v["sources"]) and next(s for s in v["services"] if s["name"] == "Alpha")["events"] >= 20,
              "an unreachable URL reported, the other guide kept")
        check(get(lambda s: s["engine"]["restarts"]) == 0, "still no engine restart")
        check(not any("Traceback" in l for l in log), "no error in the log")
    finally:
        sup.terminate()
        try:
            sup.wait(20)
        except subprocess.TimeoutExpired:
            sup.kill()
    if FAILS:
        print("\n".join(log[-40:]))
        print(f"live_epg_test: {len(FAILS)} FAILED")
        sys.exit(1)
    print("live_epg_test: OK")


if __name__ == "__main__":
    main()
