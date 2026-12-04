# -*- coding: utf-8 -*-
"""Instalacja d3d_drukarka-<wersja>.zip przez Plugin Manager (jak "Install from file" na Pi).

Uruchomienie (z folderu zlecenia): venv/bin/python -I testy/instaluj_zip.py 1.2.1
Upload .zip -> czekanie na koniec instalacji -> restart OctoPrint -> sprawdzenie wersji wczytanej wtyczki.
"""

import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_integracja as ti  # noqa: E402


def wersja_wtyczki(k):
    r = k.get("/plugin/pluginmanager/plugins/d3d_drukarka")
    r.raise_for_status()
    p = r.json().get("plugin") or r.json()
    return p.get("version"), p.get("enabled"), p.get("pending_install") or p.get("pending_enable")


def main():
    wersja = sys.argv[1]
    # opcjonalnie sciezka do .zip (np. wejscie/d3d_drukarka-1.2.0.zip do sprawdzenia stanu 1.2.0)
    plik = sys.argv[2] if len(sys.argv) > 2 else os.path.join(ti.ZLECENIE, "wynik", "d3d_drukarka-%s.zip" % wersja)
    ti.Serwer.start()
    try:
        k = ti.Klient()
        print("przed:", wersja_wtyczki(k))
        with open(plik, "rb") as f:
            r = k.post("/plugin/pluginmanager/upload_file", files={"file": (os.path.basename(plik), f, "application/zip")})
        print("upload:", r.status_code, r.text.strip())
        r.raise_for_status()
        # instalacja w tle (pip); koniec = brak zadania instalacji i nowy wpis w logu
        log = os.path.join(ti.BASEDIR, "logs", "plugin_pluginmanager_console.log")
        koniec = time.time() + 300
        while time.time() < koniec:
            time.sleep(3)
            if os.path.exists(log):
                with open(log, encoding="utf-8", errors="replace") as f:
                    tresc = f.read()
                if "Successfully installed OctoPrint-D3dDrukarka-%s" % wersja in tresc:
                    break
        else:
            raise SystemExit("instalacja nie zakonczona w 300 s")
        print("pip: Successfully installed OctoPrint-D3dDrukarka-%s" % wersja)
    finally:
        ti.Serwer.stop()
    ti.Serwer.start()  # restart wymagany po instalacji
    try:
        k = ti.Klient()
        po = wersja_wtyczki(k)
        print("po restarcie:", po)
        if po[0] != wersja or not po[1]:
            raise SystemExit("BLAD: wczytana wersja %s, wlaczona %s" % po[:2])
        print("OK: Plugin Manager - wtyczka %s zainstalowana z .zip i wczytana po restarcie" % wersja)
    finally:
        ti.Serwer.stop()


if __name__ == "__main__":
    main()
