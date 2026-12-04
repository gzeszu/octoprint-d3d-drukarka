#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Synchronizacja G-code: Google Drive (folder gcode-cc) -> OctoPrint, folder "kolejka".

Uruchamiany co 5 min przez timer systemd (d3d-sync-gcode.timer) jako uzytkownik pi.
Projekt Druk 3d, zlecenie D3D-20261202-1020, specyfikacja sekcja 10.

- Na Dysku nic nie zmienia i nie usuwa (tylko odczyt: rclone lsjson + backend copyid).
- Nowe pliki .gcode wysyla do OctoPrint przez API (POST /api/files/local, path=kolejka),
  dzieki czemu OctoPrint od razu robi analize i miniature.
- Pliki juz pobrane nie sa pobierane drugi raz: lista w ~/.local/share/d3d-sync/pobrane.json
  (klucz: ID pliku na Dysku + rozmiar + data zmiany - nowa wersja pliku o tej samej nazwie
  zostanie pobrana ponownie).

Konfiguracja: ~/.config/d3d-sync/config.ini (wzor: config.ini.przyklad),
klucz API OctoPrint: ~/.config/d3d-sync/octoprint-api-key (uprawnienia 600).

Uzycie:
    d3d-sync-gcode.py                 jedna synchronizacja (tak wola timer)
    d3d-sync-gcode.py --sprawdz       test konfiguracji: rclone, Dysk, OctoPrint (nic nie pobiera)
    d3d-sync-gcode.py --oznacz-istniejace
                                      oznacz wszystko, co juz jest w gcode-cc, jako pobrane
                                      (pierwsze uruchomienie - bez zalewania kolejki starymi plikami)
    d3d-sync-gcode.py --help
"""

import argparse
import configparser
import fcntl
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import uuid

KATALOG_KONFIGURACJI = os.path.expanduser("~/.config/d3d-sync")
PLIK_KONFIGURACJI = os.path.join(KATALOG_KONFIGURACJI, "config.ini")
KATALOG_DANYCH = os.path.expanduser("~/.local/share/d3d-sync")
PLIK_POBRANYCH = os.path.join(KATALOG_DANYCH, "pobrane.json")
PLIK_BLOKADY = os.path.join(KATALOG_DANYCH, "sync.lock")

DOMYSLNE = {
    "remote": "gdrive-gcode:",
    "octoprint_url": "http://127.0.0.1:5000",
    "plik_klucza_api": os.path.join(KATALOG_KONFIGURACJI, "octoprint-api-key"),
    "folder_octoprint": "kolejka",
    "rozszerzenia": ".gcode,.gco,.g",
}


def log(tekst):
    print(tekst, flush=True)


def wczytaj_konfiguracje():
    cp = configparser.ConfigParser()
    cp["sync"] = DOMYSLNE
    if os.path.exists(PLIK_KONFIGURACJI):
        cp.read(PLIK_KONFIGURACJI, encoding="utf-8")
    k = dict(cp["sync"])
    if not k["remote"].endswith(":"):
        k["remote"] += ":"
    k["plik_klucza_api"] = os.path.expanduser(k["plik_klucza_api"])
    k["rozszerzenia"] = tuple(r.strip().lower() for r in k["rozszerzenia"].split(",") if r.strip())
    return k


def klucz_api(k):
    sciezka = k["plik_klucza_api"]
    if not os.path.exists(sciezka):
        raise SystemExit("Brak pliku z kluczem API OctoPrint: %s" % sciezka)
    if os.stat(sciezka).st_mode & 0o077:
        raise SystemExit("Plik %s ma za szerokie uprawnienia - wpisz: chmod 600 %s" % (sciezka, sciezka))
    with open(sciezka, encoding="utf-8") as f:
        wartosc = f.read().strip()
    if not wartosc:
        raise SystemExit("Plik z kluczem API jest pusty: %s" % sciezka)
    return wartosc


def rclone(*argumenty, timeout=300):
    wynik = subprocess.run(["rclone", *argumenty], capture_output=True, text=True, timeout=timeout)
    if wynik.returncode != 0:
        tekst = (wynik.stderr or wynik.stdout).strip()
        if "invalid_grant" in tekst or "token expired" in tekst.lower():
            tekst += "\n-> autoryzacja rclone wygasla: wykonaj ponownie 'rclone config reconnect' (instrukcja, krok 3)"
        raise RuntimeError("rclone %s: %s" % (argumenty[0], tekst[-800:]))
    return wynik.stdout


def lista_dysku(k):
    """Pliki G-code bezposrednio w gcode-cc (bez podfolderow)."""
    dane = json.loads(rclone("lsjson", k["remote"], "--files-only", "--no-mimetype"))
    return [p for p in dane if p.get("Name", "").lower().endswith(k["rozszerzenia"])]


def klucz_pliku(p):
    return "%s|%s|%s" % (p.get("ID"), p.get("Size"), p.get("ModTime"))


def wczytaj_pobrane():
    if not os.path.exists(PLIK_POBRANYCH):
        return {}
    with open(PLIK_POBRANYCH, encoding="utf-8") as f:
        return json.load(f)


def zapisz_pobrane(pobrane):
    os.makedirs(KATALOG_DANYCH, exist_ok=True)
    tmp = PLIK_POBRANYCH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(pobrane, f, ensure_ascii=False, indent=1)
    os.replace(tmp, PLIK_POBRANYCH)


def zapytanie_octoprint(k, metoda, sciezka, dane=None, naglowki=None, timeout=60):
    url = k["octoprint_url"].rstrip("/") + sciezka
    zad = urllib.request.Request(url, data=dane, method=metoda)
    zad.add_header("X-Api-Key", klucz_api(k))
    for n, w in (naglowki or {}).items():
        zad.add_header(n, w)
    with urllib.request.urlopen(zad, timeout=timeout) as odp:
        return odp.status, odp.read()


def wyslij_do_octoprint(k, sciezka_lokalna, nazwa):
    """POST /api/files/local z path=kolejka (multipart/form-data, bez dodatkowych bibliotek)."""
    granica = "d3dsync" + uuid.uuid4().hex
    with open(sciezka_lokalna, "rb") as f:
        zawartosc = f.read()
    nazwa_naglowek = nazwa.replace('"', "_").replace("\r", "_").replace("\n", "_")
    czesci = [
        ("--%s\r\n" % granica).encode(),
        b'Content-Disposition: form-data; name="path"\r\n\r\n',
        k["folder_octoprint"].encode() + b"\r\n",
        ("--%s\r\n" % granica).encode(),
        ('Content-Disposition: form-data; name="file"; filename="%s"\r\n' % nazwa_naglowek).encode("utf-8"),
        b"Content-Type: application/octet-stream\r\n\r\n",
        zawartosc,
        b"\r\n",
        ("--%s--\r\n" % granica).encode(),
    ]
    cialo = b"".join(czesci)
    status, _ = zapytanie_octoprint(
        k,
        "POST",
        "/api/files/local",
        dane=cialo,
        naglowki={"Content-Type": "multipart/form-data; boundary=%s" % granica},
        timeout=300,
    )
    return status


def synchronizuj(k):
    pobrane = wczytaj_pobrane()
    pliki = lista_dysku(k)
    nowe = [p for p in pliki if klucz_pliku(p) not in pobrane]
    if not nowe:
        log("Brak nowych plikow (na Dysku: %d)." % len(pliki))
        return 0
    bledy = 0
    with tempfile.TemporaryDirectory(prefix="d3d-sync-") as tmp:
        for p in sorted(nowe, key=lambda x: x.get("ModTime", "")):
            nazwa = p["Name"]
            try:
                rclone("backend", "copyid", k["remote"], p["ID"], tmp + "/")
                lokalny = os.path.join(tmp, nazwa)
                if not os.path.exists(lokalny):
                    raise RuntimeError("po pobraniu brak pliku %s" % lokalny)
                if p.get("Size") is not None and os.path.getsize(lokalny) != int(p["Size"]):
                    raise RuntimeError("rozmiar sie nie zgadza (%s != %s)" % (os.path.getsize(lokalny), p["Size"]))
                status = wyslij_do_octoprint(k, lokalny, nazwa)
                if status not in (200, 201):
                    raise RuntimeError("OctoPrint odpowiedzial HTTP %s" % status)
                pobrane[klucz_pliku(p)] = {"nazwa": nazwa, "pobrano": time.strftime("%Y-%m-%d %H:%M:%S")}
                zapisz_pobrane(pobrane)
                log("Dodano do kolejki: %s" % nazwa)
                os.remove(lokalny)
            except (RuntimeError, urllib.error.URLError, OSError, subprocess.TimeoutExpired) as e:
                bledy += 1
                log("BLAD %s: %s (sprobuje ponownie przy nastepnym uruchomieniu)" % (nazwa, e))
    return 1 if bledy else 0


def sprawdz(k):
    ok = True
    try:
        wersja = rclone("version").splitlines()[0]
        log("rclone: %s" % wersja)
    except Exception as e:
        log("rclone: BLAD %s" % e)
        return 1
    try:
        pliki = lista_dysku(k)
        log("Dysk (%s): %d plikow G-code" % (k["remote"], len(pliki)))
        for p in pliki[:10]:
            log("  %s" % p["Name"])
    except Exception as e:
        ok = False
        log("Dysk: BLAD %s" % e)
    try:
        status, tresc = zapytanie_octoprint(k, "GET", "/api/version", timeout=10)
        log("OctoPrint: HTTP %s %s" % (status, json.loads(tresc).get("text")))
        status, tresc = zapytanie_octoprint(k, "GET", "/api/files/local/%s" % k["folder_octoprint"], timeout=10)
        log("OctoPrint: folder '%s' istnieje (HTTP %s)" % (k["folder_octoprint"], status))
    except urllib.error.HTTPError as e:
        ok = False
        log("OctoPrint: BLAD HTTP %s (%s)" % (e.code, "zly klucz API?" if e.code in (401, 403) else "brak folderu kolejka? - wlacz wtyczke D3D Drukarka"))
    except Exception as e:
        ok = False
        log("OctoPrint: BLAD %s" % e)
    log("Pobranych dotad: %d" % len(wczytaj_pobrane()))
    return 0 if ok else 1


def oznacz_istniejace(k):
    pobrane = wczytaj_pobrane()
    pliki = lista_dysku(k)
    for p in pliki:
        pobrane.setdefault(klucz_pliku(p), {"nazwa": p["Name"], "pobrano": "oznaczony przy instalacji"})
    zapisz_pobrane(pobrane)
    log("Oznaczono jako pobrane: %d plikow (nie trafia do kolejki)." % len(pliki))
    return 0


def main():
    parser = argparse.ArgumentParser(
        description="Synchronizacja G-code z Google Drive (gcode-cc) do kolejki OctoPrint.",
        epilog="Konfiguracja: %s; lista pobranych: %s" % (PLIK_KONFIGURACJI, PLIK_POBRANYCH),
    )
    grupa = parser.add_mutually_exclusive_group()
    grupa.add_argument("--sprawdz", action="store_true", help="test konfiguracji (nic nie pobiera)")
    grupa.add_argument("--oznacz-istniejace", action="store_true", help="oznacz obecne pliki z Dysku jako pobrane")
    args = parser.parse_args()

    k = wczytaj_konfiguracje()
    os.makedirs(KATALOG_DANYCH, exist_ok=True)
    with open(PLIK_BLOKADY, "w") as blokada:
        try:
            fcntl.flock(blokada, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            log("Poprzednia synchronizacja jeszcze trwa - pomijam.")
            return 0
        if args.sprawdz:
            return sprawdz(k)
        if args.oznacz_istniejace:
            return oznacz_istniejace(k)
        try:
            return synchronizuj(k)
        except RuntimeError as e:
            log("BLAD: %s" % e)
            return 1


if __name__ == "__main__":
    sys.exit(main())
