# -*- coding: utf-8 -*-
"""Wersja instrukcji wdrożenia dla użytkownika: docs/instrukcja-wdrozenia-wtyczki.md z <adres-IP-Pi>
zastąpionym adresem z pliku lokalne.ini (poza kontrolą wersji, .gitignore) -> dist/instrukcja-wdrozenia-wtyczki.md.

Uruchomienie z katalogu repo:  python3 -I publikuj_instrukcje.py
lokalne.ini (w katalogu repo, tworzy użytkownik albo CC za jego zgodą):
    [pi]
    adres_ip = <adres IP Pi w sieci domowej>
Wynik wysyła się do gcode-cc poleceniem: rclone copy dist/instrukcja-wdrozenia-wtyczki.md gdrive-zapis:
Na końcu wypisuje liczbę podmian i sumę sha256 wyniku (adresu nie wypisuje).
"""

import configparser
import hashlib
import ipaddress
import os
import sys

REPO = os.path.dirname(os.path.abspath(__file__))
ZRODLO = os.path.join(REPO, "docs", "instrukcja-wdrozenia-wtyczki.md")
CEL = os.path.join(REPO, "dist", "instrukcja-wdrozenia-wtyczki.md")
LOKALNE = os.path.join(REPO, "lokalne.ini")
ZNACZNIK = "<adres-IP-Pi>"


def main():
    if not os.path.exists(LOKALNE):
        sys.exit("brak %s - utworz go (sekcja [pi], adres_ip = ...)" % LOKALNE)
    ini = configparser.ConfigParser()
    ini.read(LOKALNE, encoding="utf-8")
    try:
        adres = ini.get("pi", "adres_ip").strip()
        ipaddress.ip_address(adres)  # tylko poprawny adres IP
    except (configparser.Error, ValueError) as e:
        sys.exit("lokalne.ini: [pi] adres_ip - brak albo niepoprawny adres (%s)" % type(e).__name__)
    with open(ZRODLO, encoding="utf-8") as f:
        tekst = f.read()
    n = tekst.count(ZNACZNIK)
    if n == 0:
        sys.exit("w %s nie ma znacznika %s" % (ZRODLO, ZNACZNIK))
    os.makedirs(os.path.dirname(CEL), exist_ok=True)
    with open(CEL, "w", encoding="utf-8", newline="") as f:
        f.write(tekst.replace(ZNACZNIK, adres))
    with open(CEL, "rb") as f:
        suma = hashlib.sha256(f.read()).hexdigest()
    print("podmian %s: %d" % (ZNACZNIK, n))
    print("%s  %s" % (suma, os.path.relpath(CEL, REPO)))


if __name__ == "__main__":
    main()
