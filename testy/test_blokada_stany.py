# -*- coding: utf-8 -*-
"""1.2.2: blokada potwierdz/uzbroj dla KAZDEGO stanu OctoPrint 2.0.2 (test jednostkowy, bez serwera).

D3D_ZLECENIE=<ID> ~/AI/test/srodowisko/octoprint-2.0.2/venv/bin/python -I testy/test_blokada_stany.py   (z katalogu repo)
Wtyczka z zainstalowanego pakietu (to samo co w .zip), drukarka i menedzer plikow - atrapy.
Stany przejsciowe (Starting, Pausing, Resuming, Cancelling, Finishing) trwaja w Virtual Printer ulamek
sekundy - tu sprawdzane bezposrednio. Stany na zywo: t27 w test_integracja.py.
"""

import json
import logging
import os
import sys
import tempfile

import octoprint.filemanager  # noqa: F401  najpierw - inaczej cykl importow printer <-> filemanager w OctoPrint 2.0.2
import octoprint_d3d_drukarka as w
from octoprint_d3d_drukarka import logika
from octoprint.printer.connection import ConnectedPrinterState

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import srodowisko  # noqa: E402  (katalog wyników: D3D_ZLECENIE / D3D_WYNIKI)

BLOKUJACE = {"STARTING", "PRINTING", "PAUSING", "PAUSED", "RESUMING", "CANCELLING", "FINISHING"}


class Drukarka:
    def __init__(self, stan):
        self.stan = stan

    def get_state_id(self):
        return self.stan

    def get_state_string(self):
        return ConnectedPrinterState[self.stan].value

    def get_current_temperatures(self):
        return {}


class Pliki:
    def file_exists(self, *a):
        return True

    def get_metadata(self, *a):
        return {"analysis": {"estimatedPrintTime": 600}}


class Ustawienia:
    def get_boolean(self, *a):
        return False

    def get(self, *a):
        return None


class Wtyczki:
    def send_plugin_message(self, *a):
        pass


def nowa_wtyczka(stan, folder):
    p = w.D3dDrukarkaPlugin()
    p._logger = logging.getLogger("test")
    p._printer = Drukarka(stan)
    p._file_manager = Pliki()
    p._settings = Ustawienia()
    p._plugin_manager = Wtyczki()
    p._identifier = "d3d_drukarka"
    p._dane = logika.Dane(folder)
    return p


def proba(p, zid):
    wynik = {}
    for nazwa, f in (
        ("uzbroj", lambda: p.uzbroj("kolejka/x.gcode", "start_o", "2099-01-01T06:00", True)),
        ("potwierdz", lambda: p.potwierdz(zid, "2099-01-01T06:00", True)),
    ):
        try:
            f()
            wynik[nazwa] = "przyjete"
        except w.StolZajety as e:
            wynik[nazwa] = "409: %s" % e
    return wynik


def main():
    wyniki = []
    bledy = []
    stany = [s.name for s in ConnectedPrinterState]
    przypadki = [(s, None, None) for s in stany]
    przypadki += [
        ("OPERATIONAL", "znacznik", None),  # druk_w_toku w danych, drukarka juz Operational
        ("CLOSED", None, "start"),  # sciezka startu wtyczki: zasilanie, czekanie, laczenie
        ("OPERATIONAL", None, "start"),
    ]
    for stan, znacznik, start in przypadki:
        with tempfile.TemporaryDirectory() as folder:
            p = nowa_wtyczka(stan, folder)
            z = p._dane.nowe_zadanie("kolejka/y.gcode", 4070908800.0, "start_o")
            z["stan"] = logika.ZADANIE_WSTRZYMANE
            if znacznik:
                p._dane.druk_w_toku = {"plik": "trwa.gcode", "start": 1.0, "origin": "local"}
            if start:
                p._start_w_toku = {"plik": "start.gcode", "zrodlo": "upload", "krok": "czekanie"}
            przed = json.dumps(p._dane.zadania, sort_keys=True)
            r = proba(p, z["id"])
            oczekiwana_blokada = stan in BLOKUJACE or bool(znacznik) or bool(start)
            zablokowane = all(v.startswith("409: trwa druk – stół nie jest pusty") for v in r.values())
            przyjete = all(v == "przyjete" for v in r.values())
            ok = zablokowane if oczekiwana_blokada else przyjete
            if oczekiwana_blokada and json.dumps(p._dane.zadania, sort_keys=True) != przed:
                ok = False
                r["zadania"] = "ZMIENIONE"
            opis = "%-18s %-9s %-6s -> %s" % (stan, znacznik or "", start or "", r)
            wyniki.append({"stan": stan, "znacznik": bool(znacznik), "sciezka_startu": bool(start),
                           "oczekiwane": "409" if oczekiwana_blokada else "przyjete", "wynik": r, "ok": ok})
            print(("OK    " if ok else "BLAD  ") + opis)
            if not ok:
                bledy.append(opis)
    with open(srodowisko.plik_wyniku("wyniki_blokada_stany.json"), "w") as f:
        json.dump(wyniki, f, ensure_ascii=False, indent=1)
    print("\nPODSUMOWANIE: %d OK, %d BLAD" % (len(wyniki) - len(bledy), len(bledy)))
    return 1 if bledy else 0


if __name__ == "__main__":
    sys.exit(main())
