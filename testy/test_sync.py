# -*- coding: utf-8 -*-
"""Test skryptu d3d-sync-gcode.py z atrapa rclone i testowym OctoPrint (z wtyczka D3D Drukarka).

D3D_ZLECENIE=<ID> ~/AI/test/srodowisko/octoprint-2.0.2/venv/bin/python -I testy/test_sync.py   (z katalogu repo)
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_integracja as ti  # noqa: E402

SKRYPT = os.path.join(ti.srodowisko.SYNC, "d3d-sync-gcode.py")
ATRAPA = ti.srodowisko.ATRAPA_RCLONE


def uruchom(home, dysk, *arg):
    env = dict(os.environ, HOME=home, ATRAPA_DYSK=dysk, PATH=ATRAPA + ":" + os.environ["PATH"])
    w = subprocess.run(["/usr/bin/python3", "-I", SKRYPT, *arg], env=env, capture_output=True, text=True, timeout=120)
    return w.returncode, w.stdout + w.stderr


def main():
    os.chmod(os.path.join(ATRAPA, "rclone"), 0o755)
    wyniki = []

    def zapisz(nazwa, ok, opis):
        wyniki.append({"test": nazwa, "wynik": "OK" if ok else "BLAD", "opis": opis})
        print("%-5s %s: %s" % ("OK" if ok else "BLAD", nazwa, opis), flush=True)

    serwer_ha = ti.przygotuj()
    ti.Serwer.start()
    home = tempfile.mkdtemp(prefix="sync-home-")
    dysk = tempfile.mkdtemp(prefix="sync-dysk-")
    try:
        k = ti.Klient()
        klucz = k.post("/api/plugin/appkeys", json={"command": "generate", "app": "d3d-sync-test"}).json()["api_key"]
        konf = os.path.join(home, ".config", "d3d-sync")
        os.makedirs(konf)
        shutil.copy(os.path.join(ti.srodowisko.SYNC, "config.ini.przyklad"), os.path.join(konf, "config.ini"))
        plik_klucza = os.path.join(konf, "octoprint-api-key")
        with open(plik_klucza, "w") as f:
            f.write(klucz + "\n")
        os.chmod(plik_klucza, 0o644)

        kod, out = uruchom(home, dysk, "--sprawdz")
        zapisz("s1_uprawnienia_klucza", kod != 0 and "chmod 600" in out, "klucz z uprawnieniami 644 odrzucony")
        os.chmod(plik_klucza, 0o600)

        with open(os.path.join(dysk, "stary.gcode"), "wb") as f:
            f.write(ti.gcode_krotki())
        kod, out = uruchom(home, dysk, "--sprawdz")
        zapisz("s2_sprawdz", kod == 0 and "1 plikow G-code" in out and "istnieje" in out, out.strip().replace("\n", " | "))

        kod, out = uruchom(home, dysk, "--oznacz-istniejace")
        kod, out = uruchom(home, dysk)
        zapisz("s3_oznacz_istniejace", "Brak nowych" in out and not os.path.exists(os.path.join(ti.UPLOADS, "kolejka", "stary.gcode")),
               "stary plik nie trafil do kolejki")

        with open(os.path.join(dysk, "nowy kubek.gcode"), "wb") as f:
            f.write(ti.gcode_dlugi(10))
        with open(os.path.join(dysk, "notatka.txt"), "w") as f:
            f.write("nie G-code")
        kod, out = uruchom(home, dysk)
        jest = os.path.exists(os.path.join(ti.UPLOADS, "kolejka", "nowy_kubek.gcode")) or os.path.exists(
            os.path.join(ti.UPLOADS, "kolejka", "nowy kubek.gcode"))
        zapisz("s4_nowy_plik", kod == 0 and jest and "notatka" not in out, out.strip())
        time.sleep(3)
        w_kolejce = [p["plik"] for p in k.stan()["kolejka"]]
        zapisz("s5_widoczny_w_zakladce", any("kubek" in p for p in w_kolejce), str(w_kolejce))

        kod, out = uruchom(home, dysk)
        zapisz("s6_bez_ponownego_pobrania", "Brak nowych" in out, out.strip())

        time.sleep(1.1)
        with open(os.path.join(dysk, "nowy kubek.gcode"), "ab") as f:
            f.write(b"; nowa wersja\n")
        kod, out = uruchom(home, dysk)
        zapisz("s7_nowa_wersja_pliku", "Dodano do kolejki: nowy kubek.gcode" in out, out.strip())

        with open(plik_klucza, "w") as f:
            f.write("zly-klucz\n")
        with open(os.path.join(dysk, "trzeci.gcode"), "wb") as f:
            f.write(ti.gcode_krotki())
        kod, out = uruchom(home, dysk)
        with open(os.path.join(home, ".local", "share", "d3d-sync", "pobrane.json")) as f:
            pobrane = json.load(f)
        zapisz("s8_blad_api_nie_oznacza", kod != 0 and "BLAD trzeci.gcode" in out and not any(
            v["nazwa"] == "trzeci.gcode" for v in pobrane.values()), out.strip())
        with open(plik_klucza, "w") as f:
            f.write(klucz + "\n")
        kod, out = uruchom(home, dysk)
        zapisz("s9_ponowienie_po_bledzie", kod == 0 and "Dodano do kolejki: trzeci.gcode" in out, out.strip())
        zapisz("s10_dysk_bez_zmian", sorted(os.listdir(dysk)) == ["notatka.txt", "nowy kubek.gcode", "stary.gcode", "trzeci.gcode"],
               str(sorted(os.listdir(dysk))))
    finally:
        ti.Serwer.stop()
        serwer_ha.shutdown()
        shutil.rmtree(home, ignore_errors=True)
        shutil.rmtree(dysk, ignore_errors=True)
    with open(ti.srodowisko.plik_wyniku("wyniki_sync.json"), "w") as f:
        json.dump(wyniki, f, ensure_ascii=False, indent=1)
    bledy = [w for w in wyniki if w["wynik"] != "OK"]
    print("\nSYNC: %d OK, %d BLAD" % (len(wyniki) - len(bledy), len(bledy)))
    return 1 if bledy else 0


if __name__ == "__main__":
    sys.exit(main())
