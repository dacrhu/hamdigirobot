# Using HAM Digi Robot

Quick reference for the main window's controls. For install/build
instructions, see [README.md](README.md).

## Modes

The **Mode** menu has two groups: *Transmit and receive* (CW, RTTY, PSK31,
BPSK63, Olivia, Contestia) and *Receive only* (SITOR-B / NAVTEX, WEFAX, Time signal, UVB-76 buzzer). In a
receive-only mode there is no TX panel, as in SWL mode. The panels keep their layout; in RTTY the
*Pitch* box becomes the **mark tone** (the space tone is mark + shift, the
waterfall marker sits between the two), a **baud rate** selector appears on
the RX panel (usable in SWL mode too), and the CW-only controls (automatic speed,
bandwidth, manual-keying emulation) are hidden. *Squelch sensitivity* works
like in CW: the signal has to stand out of the noise (measured beside the
tone pair) by that factor; below it the squelch LED goes grey, the
waterfall dims and nothing is decoded (0 = squelch off, which prints
garbage on noise). Shift, reverse and
unshift-on-space are on the RX panel with it, the stop bits (transmit only)
on the TX panel.
RTTY audio goes through the sound card (Settings → Audio Devices); PTT
follows Settings → TX: with *Hamlib CAT* the same rig is keyed over CAT
around each transmission, with *Audio (sound card)* the rig must be keyed
by VOX / the audio itself. You can't
change mode while transmitting.

In **PSK31** and **BPSK63** the *Pitch* box becomes the **carrier** frequency (the waterfall
marker sits on it; the decoder follows a few Hz of mistuning); there is
nothing else to set — the speed is fixed (31.25 / 62.5 baud) and the CW/RTTY
controls are hidden. Squelch, audio devices and PTT work as in RTTY. Type
plain text (upper and lower case are both sent; Enter = new line); the
code table covers ASCII up to `z` (no `{ | } ~`).

In **Olivia** and **Contestia** the *Pitch* box becomes the **centre** of the
signal (the waterfall tints its whole width), and *Tones / width* picks the
variant, e.g. 8 / 250 Hz or 32 / 1000 Hz. **Both stations must use the same
variant.** Each mode remembers its own. The decoder tolerates a mistuning of
up to ±4 tone spacings. These modes send in blocks, so text arrives **late**
and keeps coming after the other station has stopped: by default about 3.5
blocks after a block has arrived (about 7 s in Olivia 8/250 or 32/1000, much
longer in the narrow variants with many tones). Tick **Fast** for about 1.5
blocks (3 s); the price is roughly 1 dB of sensitivity at the very limit.
Switching it restarts the reception. Contestia is
twice as fast but upper case only; Olivia sends upper and lower case ASCII
(no accented letters in either). Squelch 14 is a good default; 0 prints
garbage on noise. These modes are used on USB; there is no reverse option.

**SITOR-B / NAVTEX** (receive only) is the broadcast mode of the maritime
safety messages: navigation and weather warnings in English on **518 kHz**,
in national languages on 490 kHz, also on 4209.5 kHz; other SITOR FEC and
AMTOR FEC transmissions decode too. Tune in USB so that the two tones fall
around the *Centre* frequency (dial 1.7 kHz below the channel for the default
1700 Hz, e.g. 516.3 kHz), or drag the marker onto them, within about 40 Hz.
Speed (100 baud), shift (170 Hz) and sideband are automatic, and there is no
squelch setting: text appears only while the decoder is synchronised to a
transmission (green dot). Every character is sent twice; `*` marks one which
neither copy could give. NAVTEX stations send in scheduled slots, so the
frequency is often quiet.

**WEFAX** (receive only) shows HF weather charts as a picture, in place of the
text. Use USB and tune **1.9 kHz below** the published frequency (e.g. DWD on
7880 kHz: dial 7878.1 kHz), so that black falls on 1500 Hz and white on
2300 Hz — the two waterfall marks. A chart is mostly white, so usually only
the white one shows on the waterfall. Drawing goes on all the time: you can
join halfway through a chart. A grey band marks a start or stop tone.

- **Left edge** — set from the phasing signal before a chart; if you missed
  it, click in the picture where the lines should begin.
- **Slant** — a sound card clock error tilts the picture. Going down, do
  vertical lines move left? Lower the value; right? Raise it. It is remembered,
  as it depends on your sound card.
- **Drum speed** — 120 lines per minute for nearly all weather charts.
- **Save picture…** writes everything received since **Clear picture** as a
  PNG. The picture stays when you change mode, but not across a restart.

**Time signal** (receive only) reads the date and time which long wave
stations send. Pick the **Station** on the RX panel and tune the rig as the
text below it says: USB, 1.5 kHz below the station for the default centre
(e.g. DCF77 77.5 kHz: dial 76.0 kHz), so that its carrier is heard at 1500 Hz.
Tuned to the station's own frequency nothing is decoded.

- **HGA22, DCF49, DCF39**: the two tones fall on the waterfall marks (1330 and
  1670 Hz), a time line appears every 10 s. The sideband is automatic. Their
  other telegrams (switching commands to the utilities' equipment) are not
  interpreted; tick **Show other telegrams** to see their bytes.
- **DCF77, ALS162, MSF, WWVB, JJY, BPC**: first *Second marks found* appears,
  then the time, once a minute (BPC every 20 s). The first one takes one to two
  minutes, as a whole frame has to be received; with a weak signal or
  interference it takes longer. The green dot shows that the seconds are being
  followed. JJY's frames at minutes 15 and 45 carry its call sign and are
  skipped.

A time which differs from the computer's clock by more than 3 s is noted. It is
meant for reading, not for setting a clock precisely.

**UVB-76 buzzer** (receive only) is a joke: tune the rig to 4625 kHz USB and
every buzz of the Russian "Buzzer" station gets a line with the time and a
joke; the jokes come in a random order and none repeats before all were used.
The waterfall shows the buzz as a comb of lines about 109 Hz apart. The
**Centre** box only moves the waterfall's marker. The buzzer is often weak or
away; a buzz which fades is still counted once. Auto detect does not
recognise it.

## SWL mode

The **SWL Mode** button (right end of the menu bar, also in the Mode menu)
is for listening only: the TX panel is removed, a running transmission is
stopped, and nothing can be sent until you switch it off. It is remembered
across restarts.

## Auto detect

Drag the waterfall marker onto a signal and, **while the station is
transmitting**, press **Auto detect mode** (top right corner of the waterfall, or Mode → Auto detect,
Ctrl+D). The program listens, then switches to the detected mode, tunes the
pitch / carrier / centre to the signal and, for RTTY and Olivia/Contestia,
sets the shift or the tones / bandwidth. Press the button again to cancel;
moving the pitch, changing mode or sending cancels too.

- CW, PSK31, BPSK63, RTTY and SITOR-B / NAVTEX take about 6 s.
- Time signal takes about 6 s. For HGA22 / DCF49 / DCF39 the marker may be on
  either tone or between them. With CAT the station is picked from the rig's
  frequency; without it, check the **Station**, as DCF77, MSF and others sound
  alike.
- WEFAX takes about 6 s while a chart is being drawn (not during its blank
  parts or the start and phasing signals). The marker may be on either tone or
  between them. If the rig is so far off that black or white falls outside the
  passband, it says how far to tune instead of switching. Only 120 lines per
  minute is recognised.
- Olivia and Contestia look alike on the waterfall, so every plausible variant
  is trial-decoded: usually 8–13 s, up to about 30 s.
- The result is shown in a popup: the mode it switched to, or what else it
  thinks the signal is. It names FT8, FT4, SSTV, voice (SSB) and a plain
  carrier, which it can't decode, and changes nothing then. A wide signal
  repeating every 106.67 ms is reported as *probably STANAG 4285* (a serial HF
  modem): only the frame period is checked. With Hamlib CAT,
  a rig on a usual FT8 / FT4 / WSPR frequency is reported as such.
- If it isn't sure it changes nothing and says *not recognised*.
- RTTY is recognised by its characters too, at 45.45, 50 or 75 baud; other
  two-tone signals (ARQ, PACTOR…) are not taken for it.
- ARDOP is named when at least two whole bursts with its two tone leader and
  4FSK arrive in the first 6 s, so press the button while the bursts are
  coming. Only the 200 Hz frames with 50 baud 4FSK are known; nothing is
  decoded.
- A two-tone link which only alternates its tones (idling, 20–110 baud) is
  named with its speed and shift. It carries no data while it does that. Not
  found when the speed is high compared with the shift.
- Synchronous FSK (two tones keyed at 50, 75, 100, 150 or 200 baud with no
  start / stop bits, typically military or utility data) is named with its
  speed and shift, after about 30 s. There is no text to decode in it for us.
  At 50 baud with a shift near 200 Hz it is named "probably CIS-50-50". That
  is a guess from speed and shift alone: other links share them, and nothing
  here shows who sends it or whether it is encrypted.
- SITOR-B / NAVTEX is recognised by decoding it: its characters' two copies
  have to agree.
- CW needs a few letters of Morse timing within the 6 s; very uneven keying
  may be reported as not recognised.
- The RTTY baud rate and *Reverse* setting are left as they are.
- With Hamlib CAT, switching between CW and a sound-card mode also changes the
  rig's mode (CW / data-USB), which can move the signal's audio pitch or take
  it out of the passband: retune if so.

## Receive (RX panel)

- Waterfall + decoded text pane at the top. Drag the marker (anywhere in
  its tinted area) with the mouse to retune the pitch / carrier; the value
  is applied when you let go.
- **Pitch (Hz)** — set to match your radio's own sidetone frequency.
- **Bandwidth** — how wide a slice around the pitch the decoder listens
  to; **Automatic** lets it track the signal instead of a fixed width.
- **Squelch** — how strong a signal has to be before it's
  decoded; the dot next to it lights up while the squelch is open.
- **Input level** — software gain on the received audio, 0–300 % (100 % =
  unchanged). Set the sound card / rig output level first; this is for fine
  adjustment (it also changes the waterfall brightness).
- **RX speed** shows the sender's live estimated WPM.
- Select any decoded text to pop up **Callsign / RSTs / RSTr / QTH /
  Locator / Name** buttons — one click sends the selection straight into
  the matching QSO Data field below.
- Right-click the decoded text for **Clear**.

## Transmit levels (TX panel)

- **Output level** — 0–100 % of the audio sent to the sound card in the
  audio modes (RTTY, BPSK63, CW with the audio sidetone backend); adjust it
  live while sending, so the rig's ALC barely moves. Greyed out for CW over
  Hamlib CAT, where no audio is sent.

## QSO Data

Callsign, RSTs/RSTr, QTH, Locator, Name, Frequency, Start/End time for the
contact in progress. Fill by typing, or via the RX selection popup above.
Locator is always forced to upper case.

- **Start** is captured automatically the moment Callsign is first filled
  in; **End** keeps ticking to "now" until you log the QSO. Both are UTC
  (per ADIF convention), not your local time zone.
- **Frequency** — when Hamlib CAT is connected, the current VFO frequency
  is polled once a second and the field becomes read-only; otherwise type
  it in by hand.
- **✓ Log QSO** writes the contact out (file or UDP — see Settings →
  Logging) and clears the panel for the next one. Missing required fields
  (Callsign, Frequency) are highlighted in red instead of silently
  failing.

## Transmit (TX panel)

- **Upper / lower case** — in PSK31, BPSK63 and Olivia the text goes out as
  you type it (lower case is noticeably faster in PSK). In CW, RTTY and
  Contestia, which have no lower case, the box turns everything into capitals.
  The built-in quick-button texts are written in capitals; right-click a
  button to rewrite it in lower case.

- **Quick Buttons** — eight macro buttons in two sets of four, each
  following the QSO flow (CQ, reply, report, bye): **F1–F4** and
  **F5–F8**. They fill in `{MY_CALLSIGN}`, `{CALLSIGN}`,
  `{RST_SENT}`, etc. from your own data (Settings → My Data) and the
  current QSO Data fields. Right-click a button to rename it or edit its
  text (the editor also lists the variables).
- Shortcuts: **F12** Send, **Esc** Stop, **F9** Log QSO.
- Type or edit the text box directly, then **▶ Send**; **■ Stop** aborts
  mid-transmission.
- **Speed (WPM)** sets sending speed; **⇄ RX speed** copies the RX panel's
  currently measured speed over.
- **Manual keying emulation** adds hand-sent-style timing jitter (slider
  controls how much); only available when a Hamlib rig with a working CAT
  connection is configured (see Settings → TX) — the checkbox explains why
  it's disabled otherwise via its tooltip.
- Right-click the text box for **Clear**.
- TX goes out either as an audio sidetone or as Hamlib CAT keying,
  whichever is chosen in Settings → TX.

## Settings (Settings menu → Settings…)

- **My Data** — your own callsign/name/locator/QTH, used by the macro
  variables above.
- **Audio Devices** — input/output device selection.
- **TX** — audio vs. Hamlib CAT mode, and a connection test button. Hamlib
  CAT connects either over a local **serial port** (rig model / port /
  baud rate) or over the **network to a `rigctld` daemon** (host / port,
  default `localhost:4532`) — pick one with the *Connection* selector.
- **Logging** — how **Log QSO** delivers contacts: to a local ADIF file
  (one file per your callsign) or over UDP, either as raw ADIF (Log4OM-
  style) or the WSJT-X protocol (QLog, JTAlert, GridTracker, ...).
