# Modes

How each mode is received and sent. For the list of modes see the
[README](README.md#modes-mode-menu), for operating the program
[USAGE.md](USAGE.md).

## CW

- **Receive** — waterfall display, an adaptive Goertzel-based decoder that
  tracks variable/hand-keyed sending speed, adjustable squelch and
  detection bandwidth (automatic or manual), a tunable pitch reference to
  match your radio's sidetone. The waterfall marks the side of the pitch
  that the radio's sideband puts the signal on (LSB/USB selector next to
  the pitch; it follows the rig automatically over CAT).
- **Transmit** — audio-tone sidetone output or Hamlib CAT keying,
  adjustable speed with a one-click "match RX speed" shortcut, manual-
  keying jitter emulation.

## RTTY

Baudot/ITA2, AFSK through the sound card.

- **Receive** — two-tone (mark/space) decoder with a one-bit matched
  filter and UART framing (a level squelch like the CW one: the signal
  must stand out of the noise measured beside the tone pair); the waterfall shows labelled MARK and SPACE markers with
  tolerance bands, to tune the signal in by.
- **Transmit** — phase-continuous AFSK, ITA2/US-TTY Baudot with automatic
  LTRS/FIGS shifts, optional CAT PTT (follows the TX tab: the same rig).
  The rig is put into data-USB (Hamlib PKTUSB, e.g. Yaesu DATA-USB),
  falling back to USB.
- **Settings, all on the main window** — baud rate (45.45 / 50 / 75 /
  100), mark tone (default 2125 Hz), shift (default 170 Hz), stop bits
  (1 / 1.5 / 2), reverse, unshift-on-space.

## PSK31 / BPSK63

PSK31 Varicode at 31.25 / 62.5 baud, through the sound card.

- **Receive** — differential BPSK detector (one-symbol matched filter,
  automatic symbol timing and a few Hz of frequency tracking) feeding a
  Varicode decoder, with the same kind of level squelch as RTTY. The
  waterfall marker shows the carrier to tune the signal in by.
- **Transmit** — raised-cosine-shaped phase reversals on a single audio
  carrier (the *Carrier* box, default 1000 Hz), optional CAT PTT (same rig
  as the TX tab; the rig goes to data-USB like in RTTY). Logged to ADIF as
  `MODE=PSK`, `SUBMODE=PSK31` / `BPSK63`.

## Olivia / Contestia

Pawel Jalocha's MFSK modes, in the format of fldigi.

- 4–64 tones in 125–2000 Hz; Gray-coded tones, Walsh–Hadamard block code
  (Olivia: 7-bit characters in 64-symbol blocks; Contestia: 6-bit,
  upper case, 32-symbol blocks).
- **Receive** — soft-decision block decoder that finds the block timing and
  the tuning error itself; squelch on its signal-to-noise ratio.
- **Transmit** — single carrier audio with fldigi-style framing tones,
  optional CAT PTT. Logged as `MODE=OLIVIA`, `SUBMODE=OLIVIA 32/1000` (etc.)
  or `MODE=CONTESTI`.

## SITOR-B / NAVTEX

Receive only; CCIR 476, 100 baud, 170 Hz shift.

- Maritime safety messages (518 / 490 / 4209.5 kHz) and other SITOR FEC.
  Automatic synchronisation and sideband, both copies of each character
  combined. Logged as `MODE=TOR`, `SUBMODE=SITORB`.

## WEFAX

Receive only; HF radiofax, IOC 576, 60–240 lines per minute.

- Weather charts and satellite pictures, drawn line by line. The left edge
  follows the phasing signal (or click the picture), a slant correction makes
  up for the sound card's clock, and the picture can be saved as PNG.

## Time signal

Receive only; long wave stations which send the date and time.

| Station | kHz | Time shown | Tried with |
|---------|-----|------------|------------|
| **HGA22** (Hungary) | 135.6 | Central European | on the air |
| **DCF49**, **DCF39** (Germany) | 129.1, 139 | Central European | not yet |
| **ALS162** (France) | 162 | French | on the air |
| **DCF77** (Germany) | 77.5 | Central European | a recording |
| **MSF** (United Kingdom) | 60 | UK | a recording |
| **WWVB** (USA) | 60 | UTC | a short recording |
| **JJY** (Japan) | 40, 60 | Japan | a recording |
| **BPC** (China) | 68.5 | China | a recording |

- **HGA22, DCF49, DCF39** are the transmitters of EFR (European radio ripple
  control): FSK with 340 Hz shift, 200 baud, 8 data bits, even parity, IEC
  60870-5 FT 1.2 telegrams; the time every 10 s. The other telegrams switch
  equipment such as street lights and tariffs; they are not interpreted, and
  shown as bytes only on request. Only telegrams with a right checksum are
  printed.
- **The others** key their carrier once a second (ALS162: its phase) and send
  one time frame a minute (BPC: every 20 s). A frame is printed only when its
  markers and parity bits are right; BPC, which has few of those, only when
  two frames agree. A recording shorter than a whole frame shows that the
  seconds are read, not that the date comes out right.

## UVB-76 buzzer

Receive only, and a joke. The Russian station UVB-76 ("The Buzzer", 4625 kHz
USB) sends a buzz of about a second, with no content.

- A buzz is a pulse train repeated about 109 times a second (measured on the
  air: 9.17 ms), so it sounds like a comb of lines 109 Hz apart. The detector
  asks for that period (7–12 ms) at one and at two periods' distance, a
  steady period over half a second, and not at half the period: noise,
  speech and a plain tone don't pass.
- Each buzz prints one line: time, number, joke. A buzz which fades and comes
  back within 0.3 s is one buzz.
- Tried on the air: all four buzzes of a 43 s recording were found, and
  synthetic noise, speech-like and tone signals give none.
