"""Delivery system descriptors of "ts" carriers (external modulators): what the NIT announces for each
multiplex, checked byte by byte and, if TSDuck is installed, decoded by tstables (no transmitter needed).

usage: python3 tests/nit_delivery_test.py
"""
import os
import shutil
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from dvbtx import config as cfgmod        # noqa: E402
from dvbtx import si                      # noqa: E402
from dvbtx.supervisor import SiManager    # noqa: E402

HEAD = '''work_dir = "/tmp/dvbtx-test"
[network]
name = "Test"
'''
CARRIER = '''[[carrier]]
name = "M{i}"
standard = "ts"
output = "udp://127.0.0.1:{port}"
{body}
  [[carrier.service]]
  name = "S{i}"
  source = "/srv/{i}.ts"
'''


def plan(carriers, net=""):
    text = HEAD + net + "".join(CARRIER.format(i=i, port=1001 + i, body=b) for i, b in enumerate(carriers))
    return cfgmod.build(cfgmod.load(text=text))


def fails(carriers):
    try:
        plan(carriers)
    except cfgmod.ConfigError as e:
        return str(e)
    return None


def deliveries(p):
    sim = object.__new__(SiManager)
    sim.net = p.cfg["network"]
    return [sim._delivery(c) for c in p.carriers]


t0 = time.time()

# no frequency: nothing announced, as before (ts_rate still required)
p = plan(['ts_rate = 31_668_449'])
assert deliveries(p) == [b""] and p.carriers[0].params["delivery"] == "none"
e = fails([''])
assert e and "ts_rate is required" in e, e

# a frequency alone: DVB-T with the defaults (8 MHz 8k 64qam 7/8 1/32), ts_rate computed from them
p = plan(['channel = 21'])
c = p.carriers[0]
assert c.params["delivery"] == "dvbt" and abs(c.ts_rate - 31_668_449) < 1, c.ts_rate
d = deliveries(p)[0]
assert d[:2] == b"\x5a\x0b" and int.from_bytes(d[2:6], "big") == 47_400_000, d.hex()
assert d[6] >> 5 == 0 and d[7] >> 6 == 2 and d[7] & 7 == 4 and (d[8] >> 3) & 3 == 0 and (d[8] >> 1) & 3 == 1, d.hex()

# the board's own parameters: 2k 16qam 2/3 GI 1/4 7 MHz, ts_rate given is kept as is
p = plan(['frequency = 506e6\nts_rate = 31_668_449\nmode = "2k"\nconstellation = "16QAM"\ncode_rate = "2/3"\n'
          'guard = "1/4"\nbandwidth = 7e6'])
c = p.carriers[0]
assert c.ts_rate == 31_668_449 and c.params["constellation"] == "16qam"
d = deliveries(p)[0]
assert d[6] >> 5 == 1 and d[7] >> 6 == 1 and d[7] & 7 == 1 and (d[8] >> 3) & 3 == 3 and (d[8] >> 1) & 3 == 0, d.hex()

# frequency_in_nit = false: 0xFFFFFFFF, as the French DTT
p = plan(['channel = 21'], net="frequency_in_nit = false\n")
assert deliveries(p)[0][2:6] == b"\xff\xff\xff\xff"

# frequency_in_nit = false (the French DTT: 0xFFFFFFFF, "not to be taken into account"): no frequency needed,
# DVB-T announced by default; DVB-C still needs one (cable receivers tune to it)
p = plan(['ts_rate = 31_668_449', 'delivery = "dvbt2"\nts_rate = 5e7'], net="frequency_in_nit = false\n")
d = deliveries(p)
assert d[0][:2] == b"\x5a\x0b" and d[0][2:6] == b"\xff\xff\xff\xff", d[0].hex()
assert d[1][:3] == b"\x7f\x0d\x04" and d[1][10:14] == b"\xff\xff\xff\xff", d[1].hex()
assert "frequency 0xFFFFFFFF (not given)" in cfgmod.describe(p)
try:
    plan(['delivery = "dvbc"\nts_rate = 5e7'], net="frequency_in_nit = false\n")
    e = None
except cfgmod.ConfigError as x:
    e = str(x)
assert e and "needs the frequency" in e, e

# DVB-C: 256qam 6.9 MBd by default (the DVB-T constellation default does not leak), ts_rate computed
p = plan(['delivery = "dvbc"\nfrequency = 474e6'])
c = p.carriers[0]
assert c.params == {"delivery": "dvbc", "constellation": "256qam", "symbol_rate": 6_900_000.0,
                    "ts_rate": c.ts_rate}, c.params
assert abs(c.ts_rate - 50_870_588) < 1, c.ts_rate
d = deliveries(p)[0]
assert d[:2] == b"\x44\x0b" and d[2:6].hex() == "04740000" and d[6:8] == b"\xff\xf2", d.hex()
assert d[8] == 5 and d[9:13].hex() == "0069000f", d.hex()
p = plan(['delivery = "dvbc"\nfrequency = 474e6\nconstellation = "64qam"\nsymbol_rate = 6.875e6'])
d = deliveries(p)[0]
assert d[8] == 3 and d[9:13].hex() == "0068750f", d.hex()

# DVB-T2: 32k GI 1/128 by default, T2 system id and cell id announced; ts_rate is required
e = fails(['delivery = "dvbt2"\nfrequency = 474e6'])
assert e and "ts_rate is required" in e, e
p = plan(['delivery = "dvbt2"\nfrequency = 474e6\nts_rate = 50_077_449\nt2_system_id = 0x8002\ncell_id = 7'])
c = p.carriers[0]
assert c.params["fft"] == "32k" and c.params["guard"] == "1/128", c.params
d = deliveries(p)[0]
assert d[:3] == b"\x7f\x0d\x04" and d[4:6] == b"\x80\x02", d.hex()
flags = int.from_bytes(d[6:8], "big")
assert (flags >> 10) & 0xF == 0 and (flags >> 5) & 7 == 4 and (flags >> 2) & 7 == 5, hex(flags)
assert d[8:10] == b"\x00\x07" and int.from_bytes(d[10:14], "big") == 47_400_000, d.hex()

# delivery = "none" with a frequency: nothing announced
p = plan(['delivery = "none"\nchannel = 21\nts_rate = 31_668_449'])
assert deliveries(p) == [b""]

# wrong values are refused when the file is read, not when the NIT is built
for body, words in (('delivery = "dvbs"\nchannel = 21', "delivery must be"),
                    ('delivery = "dvbc"\nts_rate = 5e7', "needs the frequency"),
                    ('channel = 21\nmode = "4k "', "DVB-T mode"),
                    ('channel = 21\nconstellation = "256qam"', "DVB-T constellation"),
                    ('channel = 21\nguard = "1/128"', "DVB-T guard"),
                    ('channel = 21\nbandwidth = 10e6', "DVB-T bandwidth"),
                    ('delivery = "dvbc"\nchannel = 21\nconstellation = "qpsk"', "DVB-C constellation"),
                    ('delivery = "dvbt2"\nchannel = 21\nts_rate = 5e7\nfft = "64k"', "DVB-T2 fft")):
    e = fails([body])
    assert e and words in e, (body, e)

# the plan says what each multiplex announces
p = plan(['channel = 21', 'delivery = "dvbc"\nchannel = 22', 'delivery = "dvbt2"\nchannel = 23\nts_rate = 5e7',
          'ts_rate = 3e7'])
txt = cfgmod.describe(p)
for words in ("NIT: DVB-T 8k 64qam 7/8 GI 1/32 8 MHz at 474.000 MHz", "NIT: DVB-C 256qam 6.9 Msym/s at 482.000",
              "NIT: DVB-T2 32k GI 1/128 8 MHz, T2 system 0x8001 at 490.000", "no delivery descriptor"):
    assert words in txt, (words, txt)

# TSDuck decodes the NIT of the four multiplexes above
if shutil.which("tstables"):
    ts_list = [{"tsid": c.tsid, "onid": c.onid, "delivery": dl, "services": [(s.sid, 0x19, s.lcn, True) for s in c.services]}
               for c, dl in zip(p.carriers, deliveries(p))]
    pkts, cc = b"", 0
    for sec in si.nit_sections(0x20FA, "Test", ts_list, 0):
        data = b"\x00" + sec
        for k in range(0, len(data), 184):
            chunk = data[k:k + 184]
            pkts += bytes([0x47, 0x40 if k == 0 else 0x00, 0x10, 0x10 | cc]) + chunk + b"\xff" * (184 - len(chunk))
            cc = (cc + 1) & 15
    with tempfile.TemporaryDirectory() as tmp:
        f = os.path.join(tmp, "nit.ts")
        open(f, "wb").write(pkts)
        out = subprocess.run(["tstables", "--pid", "0x10", f], capture_output=True, text=True).stdout
    for words in ("Terrestrial Delivery System", "Centre frequency: 474,000,000 Hz, Bandwidth: 8 MHz",
                  "Constellation pattern: 64-QAM", "Code rate: high prio: 7/8", "Guard interval: 1/32",
                  "OFDM transmission mode: 8k", "Cable Delivery System", "Frequency: 482.0000 MHz",
                  "Symbol rate: 6.9000 Msymbol/s", "Modulation: 256-QAM", "T2 Delivery System",
                  "T2 system id: 0x8001", "Guard interval: 1/128", "Transmission mode: 32k",
                  "Centre frequency: 490,000,000 Hz"):
        assert words in out, (words, out)
    assert out.count("Delivery System") == 3, out
    tsduck = "tstables decodes them"
else:
    tsduck = "tstables not installed, its check skipped"

print(f"nit_delivery_test: OK, {tsduck} ({time.time() - t0:.2f} s)")
