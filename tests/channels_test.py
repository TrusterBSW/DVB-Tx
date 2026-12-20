"""Channel operations on the configuration and the TOML file (no transmitter needed).

usage: python3 tests/channels_test.py
"""
import os
import sys
import tempfile
import tomllib

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from dvbtx import channels as ch          # noqa: E402
from dvbtx import config as cfgmod        # noqa: E402

SAMPLE = '''# test configuration
work_dir = "/tmp/dvbtx-test"

[network]
name = "Test"

[[radio]]
name = "r"
driver = "null"

[[carrier]]
name = "Mux A"
radio = "r"
frequency = 482_000_000
tsid = 1
  # first channel
  [[carrier.service]]
  name = "Un"
  source = "/srv/un.ts"   # a file
  backup = "/srv/backup.ts"

  [[carrier.service]]
  name = "Deux"
  source = "udp://239.1.1.1:1234"
  [carrier.service.encode]
  video_bitrate = "3M"

  [[carrier.service]]
  name = "Trois"
  source = "lavfi:testsrc2"

[[carrier]]
name = "Mux B"
radio = "r"
frequency = 490_000_000
tsid = 2
  [[carrier.service]]
  name = "Quatre"
  source = "/srv/quatre.ts"

[epg]
dir = ""
'''

FAILS = []


def check(cond, what):
    print(("ok   " if cond else "FAIL ") + what)
    if not cond:
        FAILS.append(what)


def load(path):
    cfg = cfgmod.load(path)
    return cfg, cfgmod.build(cfg)


def main():
    d = tempfile.mkdtemp()
    path = os.path.join(d, "dvbtx.toml")
    with open(path, "w") as f:
        f.write(SAMPLE)
    cfg, plan = load(path)
    sids = {s.name: s.sid for s in plan.services}
    check(sids == {"Un": 0x101, "Deux": 0x102, "Trois": 0x103, "Quatre": 0x201}, f"default sids {sids}")

    # designation
    check(ch.find(plan, "2").name == "Deux", "find by number")
    check(ch.find(plan, "0x0103").name == "Trois", "find by service_id")
    check(ch.find(plan, "quatre").name == "Quatre", "find by name, any case")
    try:
        ch.find(plan, "Cinq")
        check(False, "unknown channel refused")
    except ch.ChannelError:
        check(True, "unknown channel refused")

    # remove the second: the third keeps its sid, number and PIDs
    trois = ch.find(plan, "Trois")
    new, nplan, sid = ch.remove(cfg, plan, "Deux")
    ch.persist(path, cfg, new, removed=(0, 1))
    cfg, plan = load(path)
    t = ch.find(plan, "Trois")
    check((t.sid, t.lcn, t.pid_base) == (trois.sid, trois.lcn, trois.pid_base),
          f"removal keeps the others ({t.sid:#x} {t.lcn} {t.pid_base:#x})")
    text = open(path).read()
    check("# test configuration" in text and "# a file" in text and "# first channel" in text, "comments kept")
    check("Deux" not in text and "video_bitrate" not in text, "removed block and its sub-table gone")
    check(text.count("[[carrier.service]]") == 3, "three services left in the file")

    # add to the first multiplex, with options (which one must be said: there are two)
    try:
        ch.add(cfg, plan, {"name": "Cinq", "source": "x.ts"})
        check(False, "multiplex required when there are several")
    except ch.ChannelError:
        check(True, "multiplex required when there are several")
    new, nplan, sid = ch.add(cfg, plan, {"carrier": "mux a", "name": "Cinq", "source": "https://example.org/live.m3u8",
                                         "backup": "/srv/backup.ts", "ytdlp_format": "b"})
    ch.persist(path, cfg, new)
    cfg, plan = load(path)
    c = ch.find(plan, "Cinq")
    check(c.carrier.index == 0 and c.sid == 0x102 and c.lcn == 2, f"added: carrier {c.carrier.index}, "
          f"sid {c.sid:#x} (the free one), number {c.lcn}")
    raw = tomllib.load(open(path, "rb"))["carrier"][0]["service"][-1]
    check(raw.get("ytdlp_format") == "b" and raw["name"] == "Cinq", "options written")
    check(open(path).read().index("Cinq") < open(path).read().index("Mux B"), "added inside its multiplex")

    # rename, change of source, backup removed
    new, nplan, sid = ch.update(cfg, plan, "Cinq", {"name": "Cinq HD", "source": "udp://239.1.1.5:1234",
                                                     "backup": ""})
    ch.persist(path, cfg, new)
    cfg, plan = load(path)
    c = ch.find(plan, "Cinq HD")
    check(c.source == "udp://239.1.1.5:1234" and c.backup == "", "renamed, new source, no backup")

    # renumber: refused when taken, swapped on demand
    try:
        ch.update(cfg, plan, "Cinq HD", {"lcn": 1})
        check(False, "taken number refused")
    except ch.ChannelError as e:
        check("swap" in str(e), f"taken number refused ({e})")
    new, nplan, sid = ch.update(cfg, plan, "Cinq HD", {"lcn": 1, "swap": True})
    ch.persist(path, cfg, new)
    cfg, plan = load(path)
    check(ch.find(plan, "Cinq HD").lcn == 1 and ch.find(plan, "Un").lcn == 2, "numbers swapped")

    # several sources in order of preference, and the cache
    new, nplan, sid = ch.update(cfg, plan, "Trois", {"source": ["http://a.example/fhd.ts", "http://a.example/hd.ts",
                                                                "http://b.example/sd.m3u8"], "buffer_ms": 8000})
    ch.persist(path, cfg, new)
    cfg, plan = load(path)
    t = ch.find(plan, "Trois")
    check(t.sources == ["http://a.example/fhd.ts", "http://a.example/hd.ts", "http://b.example/sd.m3u8"]
          and t.source == t.sources[0], "list of sources written and read back in order")
    check(t.input.options["buffer_ms"] == 8000, "cache set by the administrator")
    i3 = cfgmod.primary_input(99, t, 20000, src=t.sources[2])
    check(i3.options["buffer_ms"] == 8000 and t.input.index != 99, "a later source keeps the cache, service untouched")
    new, nplan, sid = ch.update(cfg, plan, "Trois", {"buffer_ms": None})
    check(ch.find(nplan, "Trois").input.options["buffer_ms"] == 1000, "cache back to auto (1 s for a file over HTTP)")
    check(cfgmod.input_options("ytdlp:https://www.youtube.com/@x/live", {})["buffer_ms"] == 6000
          and cfgmod.input_options("twitch://x", {})["buffer_ms"] == 6000, "auto cache: 6 s for YouTube, Twitch")
    for bad, what in (({"source": ["a.ts", "a.ts"]}, "the same source twice"), ({"source": []}, "an empty list"),
                      ({"buffer_ms": 50}, "a cache too small"), ({"buffer_ms": "x"}, "a cache that is not a number"),
                      ({"source": ["a.ts", "exec:id"]}, "exec: in a list, from the API")):
        try:
            ch.update(cfg, plan, "Trois", bad, allow_exec=False)
            check(False, f"{what} refused")
        except ch.ChannelError as e:
            check(True, f"{what} refused ({e})")

    # move to another multiplex: number, service_id, sources and settings kept; PIDs changed only if taken there
    new, nplan, sid = ch.update(cfg, plan, "Trois", {"encode": {"video_bitrate": "3M"}})
    ch.persist(path, cfg, new)
    cfg, plan = load(path)
    un, quatre = ch.find(plan, "Un"), ch.find(plan, "Quatre")
    try:
        ch.move(cfg, plan, "Un", "Mux A")
        check(False, "move to its own multiplex refused")
    except ch.ChannelError as e:
        check("already" in str(e), f"move to its own multiplex refused ({e})")
    new, nplan, sid, removed = ch.move(cfg, plan, "Un", "mux b")
    ch.persist(path, cfg, new, removed)
    cfg, plan = load(path)
    m = ch.find(plan, "Un")
    check(m.carrier.name == "Mux B" and (m.sid, m.lcn, m.source, m.backup) == (un.sid, un.lcn, un.source, un.backup),
          f"moved: same service_id, number, source, backup ({m.carrier.name} {m.sid:#x} {m.lcn})")
    check(m.pid_base != quatre.pid_base and un.pid_base == quatre.pid_base, f"its PIDs, taken there, changed "
          f"({un.pid_base:#x} -> {m.pid_base:#x})")
    text = open(path).read()
    check(text.index('name = "Un"') > text.index("Mux B") and text.count('name = "Un"') == 1, "written under Mux B, once")
    check([s.name for s in plan.carriers[0].services] == ["Trois", "Cinq HD"], f"the others of Mux A left as they were {[s.name for s in plan.carriers[0].services]}")
    t = ch.find(plan, "Trois")
    new, nplan, sid, removed = ch.move_and_update(cfg, plan, "Trois", {"carrier": 1, "name": "Trois HD", "force": True})
    ch.persist(path, cfg, new, removed)
    cfg, plan = load(path)
    m = ch.find(plan, "Trois HD")
    check(m.carrier.index == 1 and m.sources == t.sources and m.input.options["buffer_ms"] == 8000
          and m.opts["encode"]["video_bitrate"] == "3M", "moved and renamed at once: its sources, cache, encoding kept")
    new, nplan, sid, removed = ch.move(cfg, plan, "Un", 0)
    ch.persist(path, cfg, new, removed)
    cfg, plan = load(path)
    check(ch.find(plan, "Un").carrier.index == 0 and ch.find(plan, "Un").pid_base == un.pid_base,
          "moved back: its first PIDs free again there, kept")
    new, nplan, sid, removed = ch.move_and_update(cfg, plan, "Un", {"carrier": 0, "name": "Un"})
    check(removed is None, "the multiplex it is in: no move")

    # validation by the configuration builder
    for bad, what in (({"name": 'a"b', "source": "x.ts"}, "quote in a name"),
                      ({"name": "X", "source": "x.ts", "lcn": 9, "sid": 0x201}, "sid already used"),
                      ({"name": "X", "source": "exec:rm -rf /"}, "exec: source from the API"),
                      ({"name": "X", "source": "x.ts", "ffmpeg_output": ["-y", "/etc/x"]}, "raw ffmpeg arguments from the API")):
        try:
            ch.add(cfg, plan, dict(bad, carrier=0), allow_exec=False)
            check(False, f"{what} refused")
        except ch.ChannelError as e:
            check(True, f"{what} refused ({e})")

    # hand-edited file meanwhile: not overwritten
    with open(path, "a") as f:
        f.write('\n')
    before = open(path).read().replace('name = "Quatre"', 'name = "Quatre bis"')
    with open(path, "w") as f:
        f.write(before)
    new, nplan, sid = ch.update(cfg, plan, "Un", {"name": "Un bis"})
    try:
        ch.persist(path, cfg, new)
        check(False, "file edited meanwhile: refused")
    except ch.ChannelError:
        check(open(path).read() == before, "file edited meanwhile: left untouched")
    print("all checks passed" if not FAILS else f"FAILED: {len(FAILS)}")
    sys.exit(1 if FAILS else 0)


if __name__ == "__main__":
    main()
