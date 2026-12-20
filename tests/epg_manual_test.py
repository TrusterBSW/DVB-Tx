#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""The programme guide of the Guide TV tab: programmes entered by hand (checks, repeats, the change of
time in October), their place over the guide's programmes, the channels matched to an XMLTV guide (by
epg_id, by name, by the closest name), a source parsed once while it does not change, and the [epg] settings applied
without restarting the transmission."""
import datetime as dt
import os
import sys
import tempfile
from types import SimpleNamespace
from zoneinfo import ZoneInfo

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from dvbtx import confedit, epg  # noqa: E402

PARIS = ZoneInfo("Europe/Paris")
UTC = dt.timezone.utc
n = 0


def check(cond, what):
    global n
    n += 1
    if not cond:
        print(f"FAIL {what}")
        sys.exit(1)


def refused(entry, part):
    try:
        epg.manual_check(entry, {257})
    except epg.ManualError as e:
        return part in str(e)
    return False


OK = {"sid": 257, "title": "Journal", "start": "2026-12-20T20:00", "duration": 30, "repeat": "none"}
check(epg.manual_check(OK, {257})["until"] == "", "an entry checked")
check(refused(dict(OK, sid=999), "no channel"), "unknown channel refused")
check(refused(dict(OK, title=" "), "title"), "empty title refused")
check(refused(dict(OK, start="20/12/2026 20:00"), "start"), "bad date refused")
check(refused(dict(OK, duration=0), "duration"), "zero duration refused")
check(refused(dict(OK, repeat="monthly"), "repeat"), "unknown repeat refused")
check(refused(dict(OK, repeat="daily", until="2026-12-01"), "until"), "until before the start refused")
check(refused(dict(OK, age=2), "age"), "age below 4 refused")
check(epg.manual_check(dict(OK, until="2027-01-01"), {257})["until"] == "", "until dropped without repeat")

# repeats, seen from Saturday 2026-12-19 at noon (Paris), 7 days ahead
now = dt.datetime(2026, 12, 19, 12, 0, tzinfo=PARIS).astimezone(UTC)


def dates(repeat, start="2026-12-14T20:00", until=""):
    p = dict(OK, id="a", start=start, repeat=repeat, until=until)
    return [e["start"].astimezone(PARIS).strftime("%a %d %H:%M") for e in epg.manual_events([p], PARIS, now, 7)[257]]


d = dates("daily")
check(d[0] == "Fri 18 20:00" and d[-1] == "Sat 26 20:00" and len(d) == 9, f"daily: yesterday to the horizon {d}")
check(all(x[:3] not in ("Sat", "Sun") for x in dates("weekdays")) and len(dates("weekdays")) == 6, "Monday to Friday")
check(sorted({x[:3] for x in dates("weekend")}) == ["Sat", "Sun"], "the weekend")
check(dates("weekly") == ["Mon 21 20:00"], f"every week, on the day of the first one {dates('weekly')}")
check(dates("daily", until="2026-12-20") == ["Fri 18 20:00", "Sat 19 20:00", "Sun 20 20:00"], "until, included")
check(dates("none", start="2026-12-24T21:00") == ["Thu 24 21:00"], "once")
# 20:00 in Paris all along, across the change of time (25 October 2026)
oct_now = dt.datetime(2026, 10, 23, 12, 0, tzinfo=PARIS).astimezone(UTC)
evs = epg.manual_events([dict(OK, id="b", start="2026-10-01T20:00", repeat="daily")], PARIS, oct_now, 4)[257]
check([e["start"].astimezone(PARIS).hour for e in evs] == [20] * len(evs), "local hour kept over the change of time")
check({e["start"].hour for e in evs} == {18, 19}, "UTC hour moves by one")

# the store: an XMLTV guide, a channel matched by name, one by epg_id, the programmes by hand over it
tmp = tempfile.mkdtemp()
guide = os.path.join(tmp, "guide")
os.mkdir(guide)
base = dt.datetime.now(PARIS).replace(hour=18, minute=0, second=0, microsecond=0)


def xt(t):
    return t.strftime("%Y%m%d%H%M%S %z")


progs = "".join(f'<programme start="{xt(base + dt.timedelta(hours=h))}" stop="{xt(base + dt.timedelta(hours=h + 1))}" '
                f'channel="{cid}"><title>{cid} {h}</title><category>Film</category></programme>'
                for cid in ("c1.fr", "c2.fr") for h in range(6))
with open(os.path.join(guide, "g.xml"), "w") as f:
    f.write(f'<tv><channel id="c1.fr"><display-name>Chaîne Une</display-name></channel>'
            f'<channel id="c2.fr"><display-name>Deux</display-name></channel>{progs}</tv>')
manual = os.path.join(tmp, "epg-manual.json")
svcs = [SimpleNamespace(sid=257, name="chaine une", epg_id=""), SimpleNamespace(sid=258, name="Autre", epg_id="c2.fr"),
        SimpleNamespace(sid=259, name="Sans guide", epg_id="")]
st = epg.EpgStore(guide, [], svcs, PARIS, 7, 3600, manual)
st.refresh(force=True)
check(st.matches[257] == {"id": "c1.fr", "how": "name", "source": "g.xml"}, f"matched by name {st.matches.get(257)}")
check(st.matches[258]["how"] == "epg_id", "matched by epg_id")
check(259 not in st.matches and not st.events(259), "a channel without guide")
check(len(st.events(257)) == 6 and st.events(257)[0]["content"] == 0x10, "the guide's programmes")
check(set(st.channels) == {"c1.fr", "c2.fr"} and st.channels["c1.fr"]["programmes"] == 6, "the guide's channels")
check(st.sources[0]["channels"] == 2 and st.sources[0]["programmes"] == 12, "source counted")
parsed = st._parsed[next(iter(st._parsed))][1]

mg = st.manual
a = mg.change("add", entry={"sid": 257, "title": "Match", "start": (base + dt.timedelta(hours=1, minutes=30)).strftime("%Y-%m-%dT%H:%M"),
                            "duration": 90, "content": 0x40, "age": 10}, sids={257, 258, 259})
check(len(a["id"]) == 8 and os.path.isfile(manual), "programme by hand saved")
st.refresh(remap=True)
check(st._parsed[next(iter(st._parsed))][1] is parsed, "the unchanged guide not parsed again")
t = [(e["start"].astimezone(PARIS).strftime("%H:%M"), e["title"], e.get("origin", "guide")) for e in st.events(257)]
check(t[:3] == [("18:00", "c1.fr 0", "guide"), ("19:30", "Match", "manual"), ("21:00", "c1.fr 3", "guide")],
      f"the guide's programmes it overlaps left out {t[:4]}")
ev = next(e for e in st.events(257) if e["title"] == "Match")
check(ev["duration"] == 5400 and ev["content"] == 0x40 and ev["rating"] == 7 and ev["manual_id"] == a["id"], "its fields")
mg.change("add", entry={"sid": 259, "title": "Boucle", "start": base.strftime("%Y-%m-%dT%H:%M"), "duration": 60,
                        "repeat": "daily"}, sids={257, 258, 259})
st.refresh(remap=True)
check(len(st.events(259)) >= 7, f"a channel without guide filled by hand ({len(st.events(259))})")
mg.change("update", a["id"], {"title": "Match retour"}, sids={257, 258, 259})
st.refresh(remap=True)
check(any(e["title"] == "Match retour" for e in st.events(257)), "programme changed")
mg.change("remove", a["id"])
st.refresh(remap=True)
check(len(st.events(257)) == 6, "removed: the guide's programmes back")
try:
    mg.change("remove", "deadbeef")
    check(False, "unknown programme")
except epg.ManualError:
    check(True, "unknown programme refused")

# the closest name: a provider's tag before the names, a word more in the guide, the empty twin of a channel
# left out, a guide channel with programmes only, nothing rather than a channel that only looks alike
g2 = os.path.join(tmp, "guide2")
os.mkdir(g2)
CH2 = [("CANAL+.fr", "CANAL+", 3), ("Canal+.fr", "Canal+", 0), ("CANAL+SPORT.fr", "CANAL+SPORT", 3),
       ("Comedy.Central.fr", "Comedy Central", 3), ("Science.et.Vie.TV.fr", "Science et Vie TV", 3),
       ("TCM.Cinéma.fr", "TCM Cinéma", 3), ("Ciné+.Frisson.fr", "Ciné+ Frisson", 3), ("Ciné+.Club.fr", "Ciné+ Club", 3),
       ("Toute.l'Histoire.fr", "Toute l'Histoire", 3), ("Histoire.fr", "Histoire", 0), ("France.2.fr", "France 2", 3),
       ("France.24.fr", "France 24", 3), ("BFM.TV.fr", "BFM TV", 3), ("TV5.Monde.fr", "TV5 Monde", 3),
       ("Sport.TV.fr", "Sport TV", 3), ("LCI.fr", "LCI", 0)]
with open(os.path.join(g2, "g2.xml"), "w") as f:
    f.write("<tv>" + "".join(f'<channel id="{c}"><display-name>{n}</display-name></channel>' for c, n, _ in CH2)
            + "".join(f'<programme start="{xt(base + dt.timedelta(hours=h))}" stop="{xt(base + dt.timedelta(hours=h + 1))}" '
                      f'channel="{c}"><title>{n} {h}</title></programme>' for c, n, k in CH2 for h in range(k)) + "</tv>")
want = {"BsTV CANAL+": ("CANAL+.fr", "close"), "BsT Comedy Central": ("Comedy.Central.fr", "close"),
        "BsT science & vie": ("Science.et.Vie.TV.fr", "close"), "BsT TCM": ("TCM.Cinéma.fr", "close"),
        "FR| France 2 HD": ("France.2.fr", "close"), "Ciné+ Frisson": ("Ciné+.Frisson.fr", "name"),
        "Canal+": ("CANAL+.fr", "name"), "BsT Histoire TV": None, "LCI": None, "BsT": None}
svc2 = [SimpleNamespace(sid=300 + i, name=n, epg_id="") for i, n in enumerate(want)]
svc2.append(SimpleNamespace(sid=399, name="BsT Comedy Central", epg_id="-"))
st2 = epg.EpgStore(g2, [], svc2, PARIS, 7, 3600, os.path.join(tmp, "m2.json"))
st2.refresh(force=True)
for s in svc2[:-1]:
    m = st2.matches.get(s.sid)
    check((m["id"], m["how"]) == want[s.name] if want[s.name] else m is None, f"closest name: {s.name} -> {m}")
check(399 not in st2.matches, "epg_id '-': no guide even with a close name")
check(st2.matches[300]["score"] == 1.0 and 0.5 <= st2.matches[303]["score"] < 1, "how close, shown on the page")
check(len(st2.events(300)) == 3, "its programmes")

# the [epg] settings: edited in the file, not a reason to restart the transmission
cfgp = os.path.join(tmp, "dvbtx.toml")
with open(cfgp, "w") as f:
    f.write('[epg]\ndir = "/x"                # comment kept\nurls = []\ndays = 7\npf_cycle_ms = 1000\n\n'
            '[[radio]]\nname = "r"\ndriver = "null"\n\n[[carrier]]\nname = "M"\nfrequency = 474_000_000\n')
d = confedit.Draft(cfgp, lambda text: None)
old = d.doc()
d.update_section("epg", confedit.EPG_KEYS, {"urls": ["http://h:8409/iptv/xmltv.xml"], "days": 3})
new = d.doc()
check(new["epg"]["urls"] == ["http://h:8409/iptv/xmltv.xml"] and new["epg"]["days"] == 3, "settings written")
check('dir = "/x"                # comment kept' in open(cfgp).read(), "the file's comments kept")
check(not confedit.needs_restart(old, new), "EPG sources: no restart")
new2 = dict(new, epg=dict(new["epg"], pf_cycle_ms=500))
check(confedit.needs_restart(old, new2), "EIT cycle (engine setting): restart")
try:
    d.update_section("epg", confedit.EPG_KEYS, {"schedule_cycle_ms": 1})
    check(False, "key not editable")
except Exception:                       # noqa: BLE001
    check(True, "a key the page does not edit refused")

print(f"epg_manual_test: OK ({n} checks)")
