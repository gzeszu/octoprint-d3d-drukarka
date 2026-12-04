# -*- coding: utf-8 -*-
"""1.2.1: wyglad okienka "Druk przerwany – sprawdź stół" i zadania wstrzymanego w zakladce Kolejka.

D3D_ZLECENIE=<ID> ~/AI/test/srodowisko/octoprint-2.0.2/venv/bin/python -I testy/test_ui_przerwany.py   (z katalogu repo)
Druk przerwany udawany zapisem znacznika druk_w_toku w dane.json przy zatrzymanym OctoPrint
(to samo, co zostawia zanik pradu); prawdziwe przerwanie sprawdzaja t24/t25 w test_integracja.py.
"""

import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_integracja as ti  # noqa: E402
from playwright.sync_api import sync_playwright  # noqa: E402

KATALOG = ti.srodowisko.UI


def main():
    os.makedirs(KATALOG, exist_ok=True)
    serwer_ha = ti.przygotuj()
    ti.Serwer.start()
    wynik = {}
    bledy = []
    try:
        k = ti.Klient()
        ti.ustaw_webhook(k)
        ti.drukarka_wylaczona(k)
        k.upload("kostka.gcode", ti.gcode_dlugi(30))
        k.upload("nocny.gcode", ti.gcode_dlugi(30), sciezka="kolejka")
        time.sleep(3)
        r = k.cmd("uzbroj", plik="nocny.gcode", tryb="start_o", czas=ti.czas_iso(3600), stol_pusty_potwierdzony=True)
        zid = r.json()["zadanie"]["id"]
        ti.Serwer.stop()
        sciezka = os.path.join(ti.DANE, "dane.json")
        with open(sciezka, encoding="utf-8") as f:
            d = json.load(f)
        d["druk_w_toku"] = {"plik": "kostka.gcode", "start": time.time() - 1800, "origin": "local"}
        with open(sciezka, "w", encoding="utf-8") as f:
            json.dump(d, f)
        ti.WEBHOOK.clear()
        ti.Serwer.start()
        with sync_playwright() as p:
            przegladarka = p.chromium.launch()
            strona = przegladarka.new_page(viewport={"width": 1400, "height": 900}, device_scale_factor=1)
            strona.on("console", lambda m: bledy.append(m.text)
                      if m.type == "error" and "Permissions policy violation: unload" not in m.text else None)
            strona.on("pageerror", lambda e: bledy.append("pageerror: %s" % e))
            strona.goto(ti.URL + "/")
            strona.wait_for_selector("#login-user", timeout=30000)
            strona.fill("#login-user", "tester")
            strona.fill("#login-password", "test1234")
            strona.click("#login-button")
            strona.wait_for_selector("#navbar_plugin_d3d_drukarka", state="visible", timeout=60000)
            strona.wait_for_timeout(3000)
            if strona.locator("#wizard_dialog").is_visible():
                strona.evaluate("$('#wizard_dialog').modal('hide')")
                strona.wait_for_timeout(1500)
            strona.wait_for_selector(".d3d-powiadomienie", timeout=20000)
            strona.wait_for_timeout(1000)
            wynik["okienko_tekst"] = strona.locator(".d3d-powiadomienie").inner_text()
            strona.screenshot(path=os.path.join(KATALOG, "okienko_druk_przerwany.png"))
            tab = "#tab_plugin_d3d_drukarka"
            strona.evaluate("$('a[href=\"%s\"]').tab('show')" % tab)
            strona.wait_for_timeout(2000)
            wynik["zadanie_w_tabeli"] = strona.locator(tab + " table.d3d-tabela-zadan").locator("tbody tr:visible").first.inner_text()
            strona.screenshot(path=os.path.join(KATALOG, "kolejka_po_przerwaniu.png"), full_page=True)
            strona.locator('.d3d-powiadomienie button:has-text("Zamknij")').click()
            strona.wait_for_timeout(2000)
            wynik["okienko_zamkniete"] = strona.locator(".d3d-powiadomienie").count() == 0
            przegladarka.close()
        k = ti.Klient()
        wynik["webhook"] = [w for w in ti.WEBHOOK if w["zdarzenie"] == "druk_przerwany"]
        k.cmd("anuluj", id=zid)
    finally:
        ti.Serwer.stop()
        serwer_ha.shutdown()
    wynik["bledy_konsoli"] = bledy
    ok = (
        "Druk przerwany – sprawdź stół" in wynik["okienko_tekst"]
        and "kostka.gcode" in wynik["okienko_tekst"]
        and "nocny.gcode" in wynik["okienko_tekst"]
        and "Zamknij" in wynik["okienko_tekst"]
        and "wstrzymane" in wynik["zadanie_w_tabeli"]
        and wynik["okienko_zamkniete"]
        and len(wynik["webhook"]) == 1
        and not bledy
    )
    print(json.dumps(wynik, ensure_ascii=False, indent=1))
    with open(ti.srodowisko.plik_wyniku("wyniki_ui_przerwany.json"), "w") as f:
        json.dump(dict(wynik, ok=bool(ok)), f, ensure_ascii=False, indent=1)
    print("UI przerwany:", "OK" if ok else "BLAD")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
