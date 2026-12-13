# HAM Digi Robot – munkajegyzet

Amatőr rádiós digitális mód adó-vevő (Python, PySide6, numpy/scipy, Hamlib).
Felhasználói leírás: `README.md`, `USAGE.md`.

## Alapok

- Környezet: `.venv/`; tesztek: `.venv/bin/python -m pytest`.
- Verzió egy helyen: `src/hamdigirobot/__init__.py`. A tag puszta semver
  (pl. `0.3.0`, `v` nélkül), és a tag push GitHub Release-t épít.
- Kód, kommentek, commit üzenetek és felhasználói doksi: angolul.
- Új mód: egy sor a `README.md` mód-táblázatában (RX/TX), a részletek a
  `MODES.md`-be, a kezelés a `USAGE.md`-be.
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

### Mérés élő jelen

A rádió hangja a hangkártya bemenetén jön (`parec -d <forrás> ... --raw`, a
forrás a program `rx_input_device` beállítása); felvétel a repón kívülre. A
szintetikus jeleken nem látszik, ami élőben számít: adások közti zaj, fading,
több állomás egyszerre. Detektor módosítása után élő jelen is ellenőrizni kell.

### Ismert tévesztések (2026-12-13)

- THROB → PSK31: egyes szakaszai azonosak az üresjáratú PSK31-gyel.
- Coquelet → RTTY.
- POL-ARQ a SITOR-B-t rövid szakaszokon becsapja (ugyanaz a kód); a felismerő
  ezért a DX/RX példányok egyezését is megköveteli.
- Időjelek és jeladók (BPC, JJY, WWVB, Sonne, NDB), OPERA, CIS-40.5, Link-11,
  HP Laptop → CW: lassú vagy Morse-szerű billentyűzés.
- A CW-ellenőrzés élő CW jelen még nincs kipróbálva.

A dekódolható módokat váltható módként vesszük fel; ami csak vehető, az
`ModeSpec.can_transmit=False`. Kész, a `main`-ben, élőben kipróbálva:
SITOR-B/NAVTEX és WEFAX.

A WEFAX felismerése csak 120 sor/perces térképtartalomra vált; a fázisjelet és
a kezdőjelet nem használja.

Következő lépés: új detektorok / módok (ALE, MFSK, DominoEX/THOR, VARA,
PACTOR), mind külön branchben.
