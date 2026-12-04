# -*- coding: utf-8 -*-
"""Pkt 1 zlecenia D3D-20261203-2231: zachowanie zainstalowanej wersji (1.2.0) po druku przerwanym bez zdarzenia konca.

Uruchomienie (z folderu zlecenia, po instaluj_zip.py 1.2.0 wejscie/d3d_drukarka-1.2.0.zip):
    venv/bin/python -I testy/pkt1_stan_120.py
Scenariusz jak t24/t25: zadanie A uzbrojone przed drukiem, druk ze slicera, zadanie B uzbrojone w trakcie druku,
oba na przyszla godzine; restart (SIGINT) i kill -9. Wypisuje stan zadan, webhooki i okienka po starcie - bez asercji.
"""

import json
import os
import signal
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_integracja as ti  # noqa: E402


def przebieg(k, nazwa, zabij):
    ida, idb = ti.druk_ze_slicera_z_zadaniami(k, nazwa, znacznik=False)
    ti.WEBHOOK.clear()
    if zabij:
        os.killpg(ti.Serwer.proc.pid, signal.SIGKILL)
        ti.Serwer.proc.wait()
        ti.Serwer.proc = None
    else:
        ti.Serwer.stop()
    ti.Serwer.start()
    k2 = ti.Klient()
    import time

    time.sleep(5)
    st = k2.stan()
    zad = {z["id"]: z for z in st["zadania"]}
    wynik = {
        "scenariusz": "kill -9" if zabij else "restart (SIGINT)",
        "A_uzbrojone_przed_drukiem": {k_: zad[ida][k_] for k_ in ("stan", "przyczyna", "potwierdzenie_wazne")},
        "B_uzbrojone_w_trakcie_druku": {k_: zad[idb][k_] for k_ in ("stan", "przyczyna", "potwierdzenie_wazne")},
        "webhooki_po_starcie": ti.webhook_zdarzenia(),
        "okienka": [p["tytul"] for p in st["powiadomienia"]],
        "ze_slicera": ti.dane_wtyczki().get("ze_slicera"),
    }
    for zid in (ida, idb):
        k2.cmd("anuluj", id=zid)
    return wynik, k2


def main():
    ti.przygotuj()
    ti.Serwer.start()
    k = ti.Klient()
    ti.ustaw_webhook(k)
    ti.utworz_klucze(k)
    wyniki = []
    try:
        for nazwa, zabij in (("pkt1_restart", False), ("pkt1_kill9", True)):
            w, k = przebieg(k, nazwa, zabij)
            print(json.dumps(w, ensure_ascii=False, indent=1), flush=True)
            wyniki.append(w)
    finally:
        ti.Serwer.stop()
    with open(os.path.join(ti.ZLECENIE, "testy", "pkt1_stan_120.json"), "w", encoding="utf-8") as f:
        json.dump(wyniki, f, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
