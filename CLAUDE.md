# HAM Digi Robot – munkajegyzet

Amatőr rádiós digitális mód adó-vevő (Python, PySide6, numpy/scipy, Hamlib).
Felhasználói leírás: `README.md`, `USAGE.md`.

## Alapok

- Környezet: `.venv/`; tesztek: `.venv/bin/pytest`.
- Verzió egy helyen: `src/hamdigirobot/__init__.py`. A tag puszta semver
  (pl. `0.3.0`, `v` nélkül), és a tag push GitHub Release-t épít.
- Kód, kommentek, commit üzenetek és felhasználói doksi: angolul.
- Commit, push, tag, release csak kérésre.

## Branch-ek

- Minden új detektor / mód külön branchben készül (`feature/<név>`), a `main`-ből.
- Meglévő hibák javítása közvetlenül a `main`-re mehet.

## Automatikus módfelismerés

Kód: `src/hamdigirobot/decoder/mode_detect.py` és `other_modes.py`, teszt:
`tests/test_mode_detect.py` (szintetikus jelek).

Elvek:

- Inkább ne váltson módot, mint rosszul; bizonytalan esetben *not recognised*.
- Amit nem tudunk dekódolni, azt legfeljebb megnevezzük (`Detection.other`).
- Saját, szabályalapú detektorok, nyilvános jelparaméterekből (baud, shift,
  hangszám, keretidő).

### Referenciaadat: Artemis / sigidwiki adatbázis

**Csak fejlesztéshez.** Sem a programba, sem a repóba nem kerül belőle semmi:
adatbázis, leírás, kép, hangminta, mentett kiértékelés, és opcionális letöltés
vagy integráció sem. A kliens GPL-3, az adatokra nem találtunk kimondott
licencet; a program MIT.

A helyi telepítés Flatpak; a `data.sqlite` + `media/` helyét a szkript
megtalálja (vagy `ARTEMIS_DB`, `--db`).

### Mérés valódi mintákon

`tools/eval_mode_detect.py` (ffmpeg kell hozzá).

1. Módosítás **előtt**: `--save <repón kívüli fájl>`.
2. Módosítás után: `--compare <ugyanaz a fájl>`, és minden változást nézz át:
   egy javítás ne rontson el mást.
3. `pytest` is fusson; a javított hibára kerüljön szintetikus teszt.

A mérés durva (becsült marker, ismételt rövid minták), ezért egy-egy eltérést
a mintán ellenőrizni kell, mielőtt hibának könyveled el. Ne hangold a
küszöböket egyetlen felvételre.

### Ismert tévesztések (2026-12-12, javítás előtt)

- RTTY: sok más FSK is annak látszik (SITOR-A/B, PACTOR, ARQ-változatok, MT63);
  a baud rate-et nem vizsgálja.
- A Contestia mintát RTTY-nak (170 Hz) látja.
- THROB és CLOVER-I → PSK31.
- WSPR, Link-11, MPDA → CW.

Tervezett sorrend: RTTY szigorítás baud méréssel → Contestia, THROB, WSPR →
új névadó detektorok (SITOR-B/NAVTEX, ALE, MFSK, DominoEX/THOR, VARA, PACTOR).
