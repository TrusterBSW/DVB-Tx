# Validation scripts

| Script | What it checks | Needs |
|---|---|---|
| `dvbt_ref.c` + `gr_dvbt_ref.py` + `cmp_dvbt.py` | the C DVB-T coder against GNU Radio gr-dtv, carrier by carrier | GNU Radio 3.10 with gr-dtv |
| `dvbc_ref.c` + `cmp_dvbc_docsis.py` | DVB-C (J.83 A) symbols against the mini-cmts encoder (validated with a cable modem) | the mini-cmts sources |
| `rx_dvbc_check.py` | demodulates a DVB-C I/Q capture (null radio, `format=cs16`) with the mini-cmts receiver | the mini-cmts sources, numpy, scipy |
| `rx_sc_mer.py` | MER of a QAM carrier in a null-radio capture with an ideal receiver (exact shift, exact RRC matched filter, timing to 1e-6 symbol): measures the transmitter alone | numpy |
| `rx_t2_pilots.py` | MER of the DVB-T2 continual pilots in a null-radio capture (symbol timing from the guard interval, FFT at the radio rate): checks the direct T2 synthesis | numpy |
| `dvbt2_group_test.c` + `cmp_dvbt2_interp.py` | the T2 synthesis at k x the T2 rate against `dvbt2_samples()` (identity, interpolation, sums of carriers, speed) | FFTW |
| `fcbank_check.c` + `fcbank_check.py` | the frequency-domain filter bank (DVB-C/S/S2/T2 shaping at the radio rate) against an ideal synthesis, and its speed against the time-domain filter | FFTW |
| `fcbank_threads_check.c` | the filter bank with 1 to 5 worker threads against the single-thread bank, two members stopped and started again: bit-identical output | FFTW |
| `rx_sat.py` | DVB-S (leandvb) and DVB-S2 (gr-dvbs2rx: QPSK, 8PSK) reception of a capture or live from a USRP, then a TS check (sync, TEI, continuity) | leansdr, gr-dvbs2rx |
| `live_channels_test.py` | the engine with services and inputs added, changed, removed while running: PAT content and version, the other services undisturbed, no video gap on a change of source (33 checks) | ffmpeg |
| `live_supervisor_test.py` | the same through `dvbtx run` and `dvbtx channel`: PAT and SDT received, the configuration file rewritten, a hand edit applied by SIGHUP, an engine crash after changes, the API refusing `exec:` and other sites, the file edited when dvbtx is stopped (32 checks) | ffmpeg |
| `live_failover_test.py` | a channel with two sources in order of preference (UDP streams started and stopped): an unstable source (on 5 s, off 2.5 s) left for the next one and not taken back at once, the second used when the first fails, back to the first without a cut, backup when both fail, the list changed through the API and written to the file; the other channel undisturbed (19 checks) | ffmpeg |
| `live_discont_test.py` | an HTTP source whose ffmpeg keeps reporting timestamp discontinuities (audio PTS moved back 0.17 s every other 0.33 s by a local server): started again beside itself and swapped in without a cut, the new ffmpeg clean, the other channel undisturbed (8 checks) | ffmpeg |
| `cmp_dvbs2x.py` | every DVB-S2X MODCOD (55, pilots off and on) of the dvbtx coder against GNU Radio gr-dtv, symbol by symbol (110 of 110 identical) | GNU Radio with gr-dtv |
| `dvbs2_coder_check.c` | DVB-S2 symbols of several MODCODs written to a file, to compare two builds with `cmp` (bit-exactness of an optimisation), and their speed | — |
| `planner_test.py` | the frequency planner: LO inside a single wide carrier, warnings near a radio's practical rate; a radio without multiplex left out of `engine.ini` (the others numbered 0..n-1, the statistics translated back); the error naming the stopped multiplexes that count in a radio's band; an edgeQAM board (its multiplexes from the channels, its fixed DVB-T parameters, `engine.ini` without radio) | — |
| `nit_delivery_test.py` | the NIT delivery system descriptors of "ts" carriers (DVB-T, DVB-C, DVB-T2, none), byte by byte and decoded by `tstables`, and the refusal of impossible values | TSDuck (optional) |
| `devices_test.py` | radios bound to a serial number: `hackrf_info`, `uhd_find_devices` and `SoapySDRUtil` outputs read, the `serial` key given to the driver, duplicates and conflicts with `args` refused, HackRF serials matched by their end, edgeQAM boards read from `avahi-browse`, `dvbtx devices --save` / `--serial` with a stand-in `uhd_find_devices` | — |
| `live_radio_empty_test.py` | `dvbtx run` with two null radios: a multiplex moved so that one radio has none, applied (engine running, both channels on air, status numbers right); the serial in the status and `/api/devices`; a configuration the engine refuses: the apply fails with its error, the previous one back on air, the change still pending (17 checks) | ffmpeg |
| `live_edgeqam_test.py` + `fake_edgeqam.py` | `dvbtx run` feeding an edgeQAM board (FPGA DVB-T modulator on the network) simulated with a clock 5 ppm fast: two multiplexes sent to its multiplexes 1 and 3, the board set (frequency, the others disabled), its buffers filled then tracked (no null inserted, none dropped), the PCRs against the board's clock (within 1.5 µs), the status; its frequency changed by someone else: set again; the board restarted: set again and filled again; both multiplexes stopped: nothing sent, neither polled nor set, started again: set and filled again (22 checks) | ffmpeg |
| `epg_manual_test.py` | the programme guide of the Guide TV tab: programmes entered by hand checked, their repeats (once, every day, Monday to Friday, the weekend, every week, until a date, the change of time kept at the local hour), their place over the guide's programmes they overlap, channels matched by `epg_id`, by name and by the closest name (a provider's tag, a word more, the empty twin of a channel left out, nothing rather than a look-alike), an unchanged guide not parsed again, the `[epg]` settings written with the file's comments kept and not restarting the transmission (49 checks) | — |
| `live_epg_test.py` | the Guide TV tab through `dvbtx run`: an XMLTV guide set by URL from the API (saved, loaded, no restart, nothing pending), channels matched by name and by the `epg_id` chosen, programmes entered by hand (once, every day) in the place of the guide's, changed and removed, the EIT p/f and schedule received in the multiplex (TSDuck), invalid settings refused with the file untouched, an unreachable URL reported (36 checks) | ffmpeg, TSDuck |
| `channels_test.py` | the channel operations on the configuration and the TOML editor (comments kept, sub-tables, refusals, a file edited meanwhile left untouched, a move to another multiplex: number, service_id, sources and settings kept, PIDs changed only when taken there) | — |
| `live_move_test.py` | a channel moved to another multiplex through `dvbtx run` (two null radios): a copied one keeps its input and ffmpeg and plays in the other multiplex within seconds, in its PAT and no more in the first one's, written under the other `[[carrier]]`; one too big for the room left refused then moved when forced (overload alert); a re-encoded one with a new encoder; a move pending in the file (the page) applied without restart; to a stopped multiplex: its source paused, playing when the multiplex is on again; `dvbtx channel move --offline` (29 checks) | ffmpeg |
| `bench_dvbt.c` | speed of the DVB-T coder (share of one core per carrier) | — |
| `gr_dvbt_tx.py` | known-good GNU Radio DVB-T transmitter on a HackRF, to compare reception | gr-osmosdr |

DVB-T comparison (6 configurations, 300 symbols each):

```bash
gcc -O2 -o /tmp/dvbt_ref tests/dvbt_ref.c engine/src/dvbt.c engine/src/outer.c engine/src/ofdm.c engine/src/util.c -lfftw3f -lm -lpthread
/tmp/dvbt_ref in.ts mine.cf32 8192 6 7 8 32 300          # fft bits k n gi symbols
python3 tests/gr_dvbt_ref.py in.ts gr.cf32 8192 6 7 8 32 300
python3 tests/cmp_dvbt.py mine.cf32 gr.cf32 8192 32 0    # -> "300 symbols compared, 0 with differences"
```

DVB-S / DVB-S2: the null radio writes the I/Q (`args = "file=/tmp/s2.cs16,format=cs16"`), then
`rx_sat.py dvbs2 --file /tmp/s2.cs16 --rate RATE --offset OFFSET --sr 20e6 --modcod 8psk9/10 --rolloff 0.2`
(rate and offset: `dvbtx check`). Results (20 Msym/s): DVB-S2 8PSK 9/10 rolloff 0.2 pilots, 157 025 packets
(52.1 Mbit/s) without any error; DVB-S QPSK 7/8, 103 338 packets, one TEI on the very first (acquisition).

DVB-C shaping (null radio, cs16, 256-QAM, real multiplex), `rx_sc_mer.py`: two adjacent carriers (6.9 and
6.875 Msym/s, 8 MHz apart, 16.23 MS/s) 85.6 and 85.7 dB with the filter bank, 21.0 dB with the former
time-domain filter (16-symbol RRC, its side lobes fall on the neighbour); one carrier 88.8 dB (bank).

Over the air: a DVB-T USB stick (RTL2832U) cabled to the radio, `dvbv5-zap -c channels.conf -P -o rx.ts -t 20 NAME`,
then `tsp -I file rx.ts -P continuity -P pcrverify -P analyze` and `tstables`.
