# -*- coding: utf-8 -*-
"""Budowanie paczek z repo: dist/d3d_drukarka-<wersja>.zip (wtyczka) i dist/sync-gcode-pi.zip.

Uruchomienie z katalogu repo:  python3 -I pakuj.py
Wersja wtyczki z d3d_drukarka/setup.py. Pliki w zip-ie posortowane, data plików stała (jak w paczkach
1.0.0-1.2.2), bez __pycache__, *.pyc, build/, *.egg-info - ta sama treść daje ten sam zip i tę samą sumę.
Na końcu wypisuje sumy sha256.
"""

import hashlib
import os
import re
import zipfile

REPO = os.path.dirname(os.path.abspath(__file__))
DIST = os.path.join(REPO, "dist")
POMIN_KATALOGI = {"__pycache__", "build"}
DATA = (2026, 12, 2, 12, 0, 0)


def wersja():
    with open(os.path.join(REPO, "d3d_drukarka", "setup.py"), encoding="utf-8") as f:
        return re.search(r'version="([^"]+)"', f.read()).group(1)


def dodaj(zf, sciezka, nazwa_w_zip):
    info = zipfile.ZipInfo(nazwa_w_zip, DATA)
    info.compress_type = zipfile.ZIP_DEFLATED
    info.external_attr = (0o755 if os.access(sciezka, os.X_OK) else 0o644) << 16
    with open(sciezka, "rb") as f:
        zf.writestr(info, f.read())


def spakuj(zrodlo, cel, prefiks):
    pliki = []
    for kat, podkat, nazwy in os.walk(zrodlo):
        podkat[:] = sorted(d for d in podkat if d not in POMIN_KATALOGI and not d.endswith(".egg-info"))
        for n in sorted(nazwy):
            if n.endswith((".pyc", ".pyo")):
                continue
            pelna = os.path.join(kat, n)
            pliki.append((pelna, prefiks + os.path.relpath(pelna, zrodlo)))
    with zipfile.ZipFile(cel, "w") as zf:
        for pelna, wzip in pliki:
            dodaj(zf, pelna, wzip)
    return [w for _, w in pliki]


def sha256(sciezka):
    h = hashlib.sha256()
    with open(sciezka, "rb") as f:
        h.update(f.read())
    return h.hexdigest()


def main():
    os.makedirs(DIST, exist_ok=True)
    w = wersja()
    wtyczka = os.path.join(DIST, "d3d_drukarka-%s.zip" % w)
    sync = os.path.join(DIST, "sync-gcode-pi.zip")
    spakuj(os.path.join(REPO, "d3d_drukarka"), wtyczka, "d3d_drukarka-%s/" % w)
    spakuj(os.path.join(REPO, "sync-gcode-pi"), sync, "")
    for p in (wtyczka, sync):
        print("%s  %s" % (sha256(p), os.path.relpath(p, REPO)))


if __name__ == "__main__":
    main()
