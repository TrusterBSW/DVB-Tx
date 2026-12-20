"""Programme guide: everything dropped in the EPG folder (or fetched from XMLTV URLs) becomes
events per service, then EIT present/following and schedule sections.

Accepted files:
  *.xml / *.xml.gz  XMLTV (<tv>): channels matched by service epg_id, else by display name
                    TSDuck EIT XML (<tsduck><EIT service_id=...>): matched by service_id

Programmes entered by hand (web page, Guide TV tab) are kept in a JSON file (epg.manual, by default
epg-manual.json beside the configuration file), once or repeated (every day, Monday to Friday, the
weekend, every week); on their channel they take the place of the guide's programmes they overlap.
"""

import datetime as dt
import gzip
import hashlib
import io
import json
import logging
import math
import os
import re
import secrets
import threading
import unicodedata
import urllib.request
import xml.etree.ElementTree as ET

log = logging.getLogger("dvbtx.epg")

UTC = dt.timezone.utc

_CONTENT = [
    (("film", "movie", "cinéma", "cinema", "téléfilm"), 0x10),
    (("série", "serie", "series", "feuilleton", "soap"), 0x15),
    (("info", "news", "journal", "actualité", "météo", "weather"), 0x20),
    (("jeu", "game show", "quiz", "divertissement", "entertainment", "variétés", "talk"), 0x30),
    (("sport", "football", "rugby", "tennis", "cyclisme", "motor"), 0x40),
    (("jeunesse", "enfant", "children", "kids", "dessin animé", "animation", "cartoon"), 0x50),
    (("musique", "music", "concert", "clip"), 0x60),
    (("culture", "art", "théâtre", "theatre", "opéra"), 0x70),
    (("magazine", "société", "society", "reportage"), 0x80),
    (("documentaire", "documentary", "découverte", "nature", "science", "histoire"), 0x90),
    (("loisirs", "leisure", "cuisine", "cooking", "voyage", "travel"), 0xA0),
]


# the categories offered by the web page (DVB content_descriptor nibbles)
CATEGORIES = [(0x10, "Film"), (0x15, "Série"), (0x20, "Information"), (0x30, "Divertissement, jeu"),
              (0x40, "Sport"), (0x50, "Jeunesse"), (0x60, "Musique"), (0x70, "Culture"),
              (0x80, "Magazine, société"), (0x90, "Documentaire"), (0xA0, "Loisirs")]


def _norm(s):
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "", s)


# words left out when names are compared: the joining words, the quality and country tags of the IPTV lists
_NAME_NOISE = {"et", "and", "the", "la", "le", "les", "l", "de", "du", "des", "d",
               "hd", "fhd", "uhd", "sd", "4k", "hevc", "fr"}


def _words(s):
    """the words of a channel name: no case, no accents, + read as "plus" (CANAL+), & as "et"."""
    s = unicodedata.normalize("NFKD", (s or "").replace("+", " plus ").replace("&", " et "))
    return frozenset(w for w in re.findall(r"[a-z0-9]+", s.encode("ascii", "ignore").decode().lower())
                     if w not in _NAME_NOISE)


def channel_words(cid, names):
    """the word sets of a guide channel: those of its names and of its id (Comedy.Central.fr: comedy central)."""
    sets = {_words(n) for n in names} | {_words(re.sub(r"\.[A-Za-z]{2,3}$", "", cid or "").replace(".", " "))}
    return [w for w in sets if w]


def closest_channel(name, candidates, df, total, minimum=0.5):
    """The guide channel whose name is closest to a service's name. candidates: [(key, programmes, word
    sets)], only channels that have programmes; df: in how many guide channels each word is; total: their
    number. A candidate must have all the words of one name in the other (a provider's tag before the
    name, a word more such as TV or Cinéma, the case, the accents, the punctuation do not matter); the
    words of the service that no guide channel has (the provider's tag) are left out. Score: the weight
    of the common words over that of all the words, each word weighed by its rarity in the guide (TV,
    Cinéma weigh little, TCM much); the best one from `minimum` up, then the one with more programmes.
    -> (key, score) or None"""
    sig = frozenset(w for w in _words(name) if w in df)
    if not sig:
        return None
    weight = lambda ws: sum(math.log(1 + total / df.get(w, 1)) for w in ws)      # noqa: E731
    best = None
    for key, count, sets in candidates:
        for c in sets:
            if not (c <= sig or sig <= c):
                continue
            score = weight(c & sig) / weight(c | sig)
            if score >= minimum and (best is None or (score, count) > best[0]):
                best = ((score, count), key)
    return (best[1], round(best[0][0], 2)) if best else None


def content_code(categories):
    for cat in categories:
        c = cat.lower()
        for words, code in _CONTENT:
            if any(w in c for w in words):
                return code
    return None


def _xmltv_time(s, default_tz):
    s = s.strip()
    m = re.match(r"(\d{14})(?:\s*([+-]\d{4}))?", s) or re.match(r"(\d{12})(?:\s*([+-]\d{4}))?", s)
    if not m:
        raise ValueError(s)
    digits = m.group(1)
    fmt = "%Y%m%d%H%M%S" if len(digits) == 14 else "%Y%m%d%H%M"
    t = dt.datetime.strptime(digits, fmt)
    if m.group(2):
        sign = 1 if m.group(2)[0] == "+" else -1
        off = dt.timedelta(hours=int(m.group(2)[1:3]), minutes=int(m.group(2)[3:5]))
        return t.replace(tzinfo=dt.timezone(sign * off)).astimezone(UTC)
    return t.replace(tzinfo=default_tz).astimezone(UTC)


def _rating(value):
    m = re.search(r"(\d+)", value or "")
    if not m:
        return None
    age = int(m.group(1))
    return max(1, min(0x0F, age - 3)) if age >= 4 else None


def _event_id(start):
    return int(start.timestamp() // 60) & 0xFFFF


def _open(path_or_bytes):
    if isinstance(path_or_bytes, bytes):
        data = path_or_bytes
        if data[:2] == b"\x1f\x8b":
            data = gzip.decompress(data)
        return io.BytesIO(data)
    if str(path_or_bytes).endswith(".gz"):
        return gzip.open(path_or_bytes, "rb")
    return open(path_or_bytes, "rb")


def parse_xmltv(src, default_tz):
    """-> (channels {id: [display names]}, programmes {channel id: [event]})."""
    channels, progs = {}, {}
    with _open(src) as f:
        for _, el in ET.iterparse(f, events=("end",)):
            if el.tag == "channel":
                channels[el.get("id")] = [d.text or "" for d in el.findall("display-name")]
                el.clear()
            elif el.tag == "programme":
                try:
                    start = _xmltv_time(el.get("start"), default_tz)
                    stop = _xmltv_time(el.get("stop"), default_tz) if el.get("stop") else None
                except ValueError:
                    el.clear()
                    continue
                title = el.find("title")
                ev = {
                    "start": start,
                    "stop": stop,
                    "title": (title.text or "").strip() if title is not None else "",
                    "lang": title.get("lang") if title is not None else None,
                    "subtitle": (el.findtext("sub-title") or "").strip(),
                    "description": (el.findtext("desc") or "").strip(),
                    "content": content_code([c.text or "" for c in el.findall("category")]),
                }
                r = el.find("rating")
                if r is not None:
                    ev["rating"] = _rating(r.findtext("value"))
                progs.setdefault(el.get("channel"), []).append(ev)
                el.clear()
    return channels, progs


def parse_tsduck_eit(path):
    """-> {service_id: [event]} from a TSDuck XML file of EIT tables."""
    out = {}
    root = ET.parse(path).getroot()
    for eit in root.iter("EIT"):
        sid = int(eit.get("service_id", "0"), 0)
        for e in eit.findall("event"):
            try:
                start = dt.datetime.strptime(e.get("start_time"), "%Y-%m-%d %H:%M:%S").replace(tzinfo=UTC)
                h, m, s = (int(x) for x in e.get("duration", "00:00:00").split(":"))
            except (TypeError, ValueError):
                continue
            ev = {"start": start, "duration": h * 3600 + m * 60 + s, "event_id": int(e.get("event_id", "0"), 0)}
            se = e.find("short_event_descriptor")
            if se is not None:
                ev["lang"] = se.get("language_code")
                ev["title"] = (se.findtext("event_name") or "").strip()
                ev["subtitle"] = (se.findtext("text") or "").strip()
            ext = [x.findtext("text") or "" for x in e.findall("extended_event_descriptor")]
            if ext:
                ev["description"] = "".join(ext).strip()
                if ev.get("subtitle") and ev["description"].startswith(ev["subtitle"].rstrip(".")[:40]):
                    ev["subtitle"] = ""
            c = e.find("content_descriptor/content")
            if c is not None:
                ev["content"] = (int(c.get("content_nibble_level_1", "0"), 0) << 4) | int(c.get("content_nibble_level_2", "0"), 0)
            pr = e.find("parental_rating_descriptor/country")
            if pr is not None:
                ev["rating"] = int(pr.get("rating", "0"), 0) or None
                ev["country"] = pr.get("country_code")
            out.setdefault(sid, []).append(ev)
    return out


def _finish(events, max_days):
    """sort, compute durations, drop overlaps and the far future"""
    now = dt.datetime.now(UTC)
    horizon = now + dt.timedelta(days=max_days)
    evs = sorted((e for e in events if e.get("start")), key=lambda e: e["start"])
    out = []
    for i, e in enumerate(evs):
        if "duration" not in e or e["duration"] is None:
            stop = e.get("stop") or (evs[i + 1]["start"] if i + 1 < len(evs) else e["start"] + dt.timedelta(hours=1))
            e["duration"] = int((stop - e["start"]).total_seconds())
        if e["duration"] <= 0:
            continue
        end = e["start"] + dt.timedelta(seconds=e["duration"])
        if end <= now - dt.timedelta(hours=1) or e["start"] > horizon:
            continue
        if out and e["start"] < out[-1]["start"] + dt.timedelta(seconds=out[-1]["duration"]):
            # overlapping: shorten the previous one
            prev = out[-1]
            prev["duration"] = int((e["start"] - prev["start"]).total_seconds())
            if prev["duration"] <= 0:
                out.pop()
        e.setdefault("event_id", _event_id(e["start"]))
        out.append(e)
    ids = set()
    for e in out:                     # event ids unique within the service
        while e["event_id"] in ids:
            e["event_id"] = (e["event_id"] + 1) & 0xFFFF
        ids.add(e["event_id"])
    return out


REPEATS = ("none", "daily", "weekdays", "weekend", "weekly")
MANUAL_LIMITS = {"title": 120, "subtitle": 200, "description": 1500}


class ManualError(ValueError):
    pass


def manual_check(entry, sids):
    """an entry of the manual programmes, checked and normalised (raises ManualError)"""
    e = {}
    try:
        e["sid"] = int(entry.get("sid"))
    except (TypeError, ValueError):
        raise ManualError("channel missing") from None
    if sids is not None and e["sid"] not in sids:
        raise ManualError(f"no channel with service_id {e['sid']}")
    for k, n in MANUAL_LIMITS.items():
        v = str(entry.get(k) or "").strip()
        if k == "title" and not v:
            raise ManualError("title missing")
        if len(v) > n:
            raise ManualError(f"{k}: {n} characters at most")
        e[k] = v
    try:
        start = dt.datetime.strptime(str(entry.get("start") or ""), "%Y-%m-%dT%H:%M")
    except ValueError:
        raise ManualError("start: date and time expected (YYYY-MM-DDTHH:MM)") from None
    e["start"] = start.strftime("%Y-%m-%dT%H:%M")
    try:
        e["duration"] = int(entry.get("duration"))
    except (TypeError, ValueError):
        raise ManualError("duration: minutes expected") from None
    if not 1 <= e["duration"] <= 24 * 60:
        raise ManualError("duration: 1 minute to 24 hours")
    e["repeat"] = str(entry.get("repeat") or "none")
    if e["repeat"] not in REPEATS:
        raise ManualError(f"repeat: one of {', '.join(REPEATS)}")
    until = str(entry.get("until") or "").strip()
    if until:
        try:
            u = dt.date.fromisoformat(until)
        except ValueError:
            raise ManualError("until: date expected (YYYY-MM-DD)") from None
        if u < start.date():
            raise ManualError("until: before the first broadcast")
    e["until"] = until if e["repeat"] != "none" else ""
    c = entry.get("content")
    if c in (None, "", 0):
        e["content"] = None
    else:
        try:
            e["content"] = int(c, 0) if isinstance(c, str) else int(c)
        except ValueError:
            raise ManualError("content: a DVB content code") from None
        if not 0 < e["content"] <= 0xFF:
            raise ManualError("content: a DVB content code")
    a = entry.get("age")
    if a in (None, "", 0):
        e["age"] = None
    else:
        try:
            e["age"] = int(a)
        except (TypeError, ValueError):
            raise ManualError("age: a number of years") from None
        if not 4 <= e["age"] <= 18:
            raise ManualError("age: 4 to 18 years")
    return e


class ManualGuide:
    """the programmes entered by hand: a JSON file {"programmes": [entry, ...]}, each entry with its id"""

    def __init__(self, path):
        self.path = path

    def load(self):
        if not self.path or not os.path.isfile(self.path):
            return []
        with open(self.path, encoding="utf-8") as f:
            doc = json.load(f)
        progs = doc.get("programmes", []) if isinstance(doc, dict) else []
        return [p for p in progs if isinstance(p, dict) and p.get("id")]

    def save(self, progs):
        if not self.path:
            raise ManualError("no file for the programmes entered by hand (no configuration file)")
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"programmes": progs}, f, ensure_ascii=False, indent=1)
            f.write("\n")
        try:                                    # owned like the configuration file beside it
            st = os.stat(os.path.dirname(os.path.abspath(self.path)))
            os.chown(tmp, st.st_uid, st.st_gid)
        except OSError:
            pass
        os.replace(tmp, self.path)

    def change(self, op, pid=None, entry=None, sids=None):
        """op: add, update or remove; returns the entry (its id)"""
        progs = self.load()
        if op == "add":
            e = manual_check(entry or {}, sids)
            e = {"id": secrets.token_hex(4), **e}
            progs.append(e)
        else:
            k = next((i for i, p in enumerate(progs) if p.get("id") == pid), None)
            if k is None:
                raise ManualError(f"no programme {pid}")
            if op == "remove":
                e = progs.pop(k)
            else:
                e = {"id": pid, **manual_check(dict(progs[k], **(entry or {})), sids)}
                progs[k] = e
        progs.sort(key=lambda p: (p.get("sid", 0), p.get("start", "")))
        self.save(progs)
        return e


def manual_events(progs, tz, now, days):
    """{sid: [event]}: the occurrences of the entries from yesterday to the horizon"""
    out = {}
    today = now.astimezone(tz).date()
    first, last = today - dt.timedelta(days=1), today + dt.timedelta(days=days)
    for p in progs:
        try:
            p = dict(p, **manual_check(p, None))
        except ManualError as e:
            log.warning("EPG programme %s: %s", p.get("id"), e)
            continue
        start = dt.datetime.strptime(p["start"], "%Y-%m-%dT%H:%M")
        until = dt.date.fromisoformat(p["until"]) if p["until"] else None
        if p["repeat"] == "none":
            dates = [start.date()]
        else:
            d0 = max(start.date(), first)
            d1 = min(last, until) if until else last
            dates = []
            while d0 <= d1:
                wd = d0.weekday()
                if (p["repeat"] == "daily" or (p["repeat"] == "weekdays" and wd < 5)
                        or (p["repeat"] == "weekend" and wd >= 5)
                        or (p["repeat"] == "weekly" and wd == start.weekday())):
                    dates.append(d0)
                d0 += dt.timedelta(days=1)
        for d in dates:
            local = dt.datetime.combine(d, start.time()).replace(tzinfo=tz)
            ev = {"start": local.astimezone(UTC), "duration": p["duration"] * 60, "title": p["title"],
                  "subtitle": p["subtitle"], "description": p["description"], "content": p["content"],
                  "origin": "manual", "manual_id": p["id"]}
            if p["age"]:
                ev["rating"] = _rating(str(p["age"]))
            out.setdefault(p["sid"], []).append(ev)
    return out


def _overlaps(e, spans):
    st = e["start"]
    end = e.get("stop") or (st + dt.timedelta(seconds=e["duration"]) if e.get("duration") else st)
    return any(st < b and end > a for a, b in spans)


class EpgStore:
    """Watches the EPG folder, URLs and the programmes entered by hand; .events(sid) gives the current
    list of a service."""

    def __init__(self, directory, urls, services, tz, days=7, url_refresh_s=3600, manual=None):
        self.services = services            # objects with .sid .name .epg_id
        self.tz = tz
        self._url_cache = {}                # url -> (fetched_at, bytes)
        self._url_errors = {}               # url -> why its last fetch failed
        self._parsed = {}                   # file (path, mtime, size) or url data -> parsed source
        self._events = {}
        self._digest = None
        self._mtimes = None
        self._day = None
        self.lock = threading.Lock()
        self.errors = []
        self.sources = []                   # [{"source", "kind", "channels", "programmes", "error"}]
        self.channels = {}                  # XMLTV channel id -> {"names", "source", "programmes"}
        self.matches = {}                   # sid -> {"id", "how", "source"} (how: epg_id, name, close, service_id)
        self.loaded_at = None
        self.reconfigure(directory, urls, days, url_refresh_s, manual)

    def reconfigure(self, directory, urls, days=7, url_refresh_s=3600, manual=None):
        self.dir = directory
        self.urls = list(urls or [])
        self.days = int(days)
        self.url_refresh_s = int(url_refresh_s)
        self.manual = ManualGuide(manual)
        self._url_cache = {u: v for u, v in self._url_cache.items() if u in self.urls}
        self._url_errors = {u: v for u, v in self._url_errors.items() if u in self.urls}
        self._mtimes = None                 # read again at the next refresh

    def events(self, sid):
        with self.lock:
            return self._events.get(sid, [])

    def _snapshot(self):
        snap = {}
        if self.dir and os.path.isdir(self.dir):
            for n in sorted(os.listdir(self.dir)):
                p = os.path.join(self.dir, n)
                if os.path.isfile(p) and (n.endswith(".xml") or n.endswith(".xml.gz") or n.endswith(".xmltv")):
                    st = os.stat(p)
                    snap[p] = (st.st_mtime_ns, st.st_size)
        return snap

    def _manual_stamp(self):
        try:
            st = os.stat(self.manual.path) if self.manual.path else None
        except OSError:
            st = None
        return (st.st_mtime_ns, st.st_size) if st else None

    def _fetch_urls(self, force=False):
        changed = False
        now = dt.datetime.now().timestamp()
        for u in self.urls:
            t, _ = self._url_cache.get(u, (0, None))
            if force or now - t >= self.url_refresh_s:
                try:
                    with urllib.request.urlopen(u, timeout=60) as r:
                        data = r.read()
                    old = self._url_cache.get(u, (0, None))[1]
                    self._url_cache[u] = (now, data)
                    self._url_errors.pop(u, None)
                    changed |= data != old
                except (OSError, ValueError) as e:
                    self._url_errors[u] = str(e)
                    log.warning("EPG %s: %s", u, e)
                    self._url_cache[u] = (now, self._url_cache.get(u, (0, None))[1])
        return changed

    def _parse(self, key, kind, src):
        """a source parsed once while it does not change: ("xmltv", channels, progs) or ("eit", {sid: events})"""
        hit = self._parsed.get(key)
        if hit is not None and (kind == "file" or hit[0] is src):     # a file: its key has its mtime and size
            return hit[1]
        if kind == "file":
            with _open(src) as f:
                head = f.read(4096)
            res = ("eit", parse_tsduck_eit(src)) if b"<tsduck" in head else ("xmltv",) + parse_xmltv(src, self.tz)
        else:
            res = ("xmltv",) + parse_xmltv(src, self.tz)
        self._parsed[key] = (src, res)
        return res

    def refresh(self, force=False, remap=False):
        """Reloads if something changed; returns True if the events changed. remap: the channels or the
        programmes entered by hand changed, events matched again (URLs not fetched again)."""
        snap = self._snapshot()
        snap["\0manual"] = self._manual_stamp()
        today = dt.datetime.now(self.tz).date()
        url_changed = False if remap else self._fetch_urls(force)
        if not force and not remap and not url_changed and snap == self._mtimes and today == self._day:
            return False
        self._mtimes, self._day = snap, today
        errors = []
        by_sid, sources, channels, matches = {}, [], {}, {}
        parsed, xml = [], []
        files = [p for p in snap if p != "\0manual"]
        for p in files:
            label = os.path.basename(p)
            try:
                parsed.append((label, "file", self._parse((p,) + snap[p], "file", p)))
            except (OSError, ET.ParseError, EOFError, ValueError) as e:
                errors.append(f"{label}: {e}")
                sources.append({"source": label, "kind": "file", "error": str(e)})
                log.warning("EPG file %s: %s", p, e)
        for u in self.urls:
            t, data = self._url_cache.get(u, (0, None))
            if u in self._url_errors:
                errors.append(f"{u}: {self._url_errors[u]}")
            if not data:
                sources.append({"source": u, "kind": "url", "error": self._url_errors.get(u, "not fetched yet")})
                continue
            try:
                parsed.append((u, "url", self._parse(("url", u), "url", data)))
            except (OSError, ET.ParseError, EOFError, ValueError) as e:
                errors.append(f"{u}: {e}")
                sources.append({"source": u, "kind": "url", "error": str(e)})
        live = {(p,) + snap[p] for p in files} | {("url", u) for u in self.urls}
        self._parsed = {k: v for k, v in self._parsed.items() if k in live}
        for label, kind, res in parsed:
            if res[0] == "eit":
                n = 0
                for sid, evs in res[1].items():
                    by_sid.setdefault(sid, []).extend(dict(e) for e in evs)
                    n += len(evs)
                    if any(s.sid == sid for s in self.services):
                        matches.setdefault(sid, {"id": None, "how": "service_id", "source": label})
                sources.append({"source": label, "kind": kind, "format": "eit", "channels": len(res[1]),
                                "programmes": n, "error": None})
                continue
            _, chans, progs = res
            sources.append({"source": label, "kind": kind, "format": "xmltv", "channels": len(chans),
                            "programmes": sum(len(v) for v in progs.values()),
                            "error": self._url_errors.get(label) if kind == "url" else None,
                            "fetched": self._url_cache[label][0] if kind == "url" else None})
            for cid, dn in chans.items():
                channels.setdefault(cid, {"names": dn, "source": label, "programmes": len(progs.get(cid, []))})
            xml.append((label, chans, progs))
        # the guide channel of each service: its epg_id, else the same name (source after source), else
        # the closest name among all the sources; always a channel that has programmes (a guide often
        # lists the same channel twice, one of them empty)
        for label, chans, progs in xml:
            names = {}
            for cid, dn in chans.items():
                if progs.get(cid):
                    for n in dn:
                        names.setdefault(_norm(n), cid)
            for s in self.services:
                if s.sid in matches:
                    continue
                how = "epg_id" if progs.get(s.epg_id) else None
                cid = s.epg_id if how else None
                if not cid and not s.epg_id:
                    cid, how = names.get(_norm(s.name)), "name"
                    if not cid and progs.get(s.name):
                        cid = s.name
                if cid:
                    matches[s.sid] = {"id": cid, "how": how, "source": label}
                    by_sid.setdefault(s.sid, []).extend(dict(e) for e in progs[cid])
        pending = [s for s in self.services if s.sid not in matches and not s.epg_id]
        if pending and xml:
            df, cands, total = {}, [], 0
            for label, chans, progs in xml:
                for cid in set(chans) | set(progs):
                    sets = channel_words(cid, chans.get(cid, []))
                    total += 1
                    for w in frozenset().union(*sets):
                        df[w] = df.get(w, 0) + 1
                    if progs.get(cid):
                        cands.append(((label, cid), len(progs[cid]), sets))
            progs_of = {label: progs for label, _, progs in xml}
            for s in pending:
                best = closest_channel(s.name, cands, df, total)
                if best:
                    (label, cid), score = best
                    matches[s.sid] = {"id": cid, "how": "close", "score": score, "source": label}
                    by_sid.setdefault(s.sid, []).extend(dict(e) for e in progs_of[label][cid])
        # the programmes entered by hand, in the place of what they overlap
        try:
            manual = manual_events(self.manual.load(), self.tz, dt.datetime.now(UTC), self.days)
        except (OSError, ValueError) as e:
            errors.append(f"{os.path.basename(self.manual.path or '')}: {e}")
            manual = {}
        sids = {s.sid for s in self.services}
        for sid, evs in manual.items():
            if sid not in sids:
                continue
            spans = [(e["start"], e["start"] + dt.timedelta(seconds=e["duration"])) for e in evs]
            by_sid[sid] = [e for e in by_sid.get(sid, []) if not _overlaps(e, spans)] + evs
        result = {sid: _finish(evs, self.days) for sid, evs in by_sid.items()}
        digest = hashlib.sha1(repr(sorted((k, [(e["event_id"], e["start"], e["duration"], e.get("title"),
                                                e.get("subtitle"), e.get("description"), e.get("content"))
                                               for e in v]) for k, v in result.items())).encode()).hexdigest()
        with self.lock:
            self._events = result
            self.sources, self.channels, self.matches = sources, channels, matches
            self.errors = errors
            self.loaded_at = dt.datetime.now(UTC)
        changed = digest != self._digest
        self._digest = digest
        if changed:
            log.info("EPG: %d events for %d services", sum(len(v) for v in result.values()), len(result))
        return changed


def present_following(events, now):
    """(present, following, next_boundary) for a sorted event list."""
    present = following = None
    boundary = None
    for i, e in enumerate(events):
        end = e["start"] + dt.timedelta(seconds=e["duration"])
        if end <= now:
            continue
        if e["start"] <= now:
            present = e
            following = events[i + 1] if i + 1 < len(events) else None
            boundary = end
        else:
            following = e
            boundary = e["start"]
        break
    return present, following, boundary
