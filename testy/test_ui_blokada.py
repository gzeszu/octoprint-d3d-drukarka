# -*- coding: utf-8 -*-
"""1.2.2: zakladka Kolejka w trakcie druku - przyciski potwierdzenia/uzbrojenia nieaktywne z podpowiedzia.

D3D_ZLECENIE=<ID> ~/AI/test/srodowisko/octoprint-2.0.2/venv/bin/python -I testy/test_ui_blokada.py   (z katalogu repo)
"""

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_integracja as ti  # noqa: E402
from playwright.sync_api import sync_playwright  # noqa: E402

KATALOG = ti.srodowisko.UI
TAB = "#tab_plugin_d3d_drukarka"


def przyciski(strona):
    def stan(selektor):
        loc = strona.locator(selektor).first
        return {"aktywny": loc.is_enabled(), "podpowiedz": loc.get_attribute("title") or ""}

    return {
        "start_o_godzinie": stan(TAB + ' table.d3d-tabela-kolejki button:has-text("Start o godzinie")'),
        "koniec_o_godzinie": stan(TAB + ' table.d3d-tabela-kolejki button:has-text("Koniec o godzinie")'),
        "potwierdz_pusty_stol": stan(TAB + ' table.d3d-tabela-zadan button:has-text("Potwierdź pusty stół")'),
        "anuluj_zadanie": stan(TAB + ' table.d3d-tabela-zadan button:has-text("Anuluj")'),
        "usun_z_kolejki": stan(TAB + ' table.d3d-tabela-kolejki button:has-text("Usuń z kolejki")'),
        "alert_widoczny": strona.locator(TAB + " .d3d-blokada-stolu").is_visible(),
        "alert_tekst": strona.locator(TAB + " .d3d-blokada-stolu").inner_text() if strona.locator(TAB + " .d3d-blokada-stolu").is_visible() else "",
    }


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
        k.upload("kostka_ui.gcode", ti.gcode_dlugi(30), sciezka="kolejka")
        # zadanie wstrzymane (w wierszu widac przycisk "Potwierdz pusty stol"): uzbrojone przez API,
        # stan "wstrzymane" ustawiony w danych przy zatrzymanym serwerze
        r = k.cmd("uzbroj", plik="kostka_ui.gcode", tryb="start_o", czas=ti.czas_iso(3600), stol_pusty_potwierdzony=True)
        zid = r.json()["zadanie"]["id"]
        ti.Serwer.stop()
        sciezka = os.path.join(ti.DANE, "dane.json")
        with open(sciezka, encoding="utf-8") as f:
            d = json.load(f)
        for zad in d["zadania"]:
            if zad["id"] == zid:
                zad["stan"] = "wstrzymane"
                zad["przyczyna"] = "test UI"
        with open(sciezka, "w", encoding="utf-8") as f:
            json.dump(d, f)
        ti.Serwer.start()
        k = ti.Klient()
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
            strona.evaluate("PNotify.removeAll()")
            strona.evaluate("$('a[href=\"%s\"]').tab('show')" % TAB)
            strona.wait_for_timeout(2000)
            wynik["przed_drukiem"] = przyciski(strona)
            # druk ze strony WWW (bez odswiezania - przyciski maja sie zablokowac same)
            k.upload("druk_ui.gcode", ti.gcode_dlugi(120), print_=True)
            strona.wait_for_selector(TAB + " .d3d-blokada-stolu", state="visible", timeout=30000)
            strona.wait_for_timeout(500)
            wynik["w_sciezce_startu"] = przyciski(strona)  # drukarka byla wylaczona: wlaczanie, czekanie, laczenie
            ti.czekaj(lambda: k.stan_drukarki() == "PRINTING", 60, "druk")
            strona.wait_for_timeout(1500)
            wynik["w_trakcie_druku"] = przyciski(strona)
            strona.screenshot(path=os.path.join(KATALOG, "kolejka_blokada_w_druku.png"), full_page=True)
            k.job("cancel")
            strona.wait_for_selector(TAB + " .d3d-blokada-stolu", state="hidden", timeout=30000)
            strona.wait_for_timeout(1500)
            wynik["po_anulowaniu"] = przyciski(strona)
            przegladarka.close()
        k.cmd("anuluj", id=zid)
    finally:
        ti.Serwer.stop()
        serwer_ha.shutdown()
    wynik["bledy_konsoli"] = bledy
    w = wynik["w_trakcie_druku"]
    ok = (
        all(wynik["przed_drukiem"][n]["aktywny"] for n in ("start_o_godzinie", "koniec_o_godzinie", "potwierdz_pusty_stol"))
        and not wynik["przed_drukiem"]["alert_widoczny"]
        and not any(w[n]["aktywny"] for n in ("start_o_godzinie", "koniec_o_godzinie", "potwierdz_pusty_stol"))
        and not any(wynik["w_sciezce_startu"][n]["aktywny"] for n in ("start_o_godzinie", "koniec_o_godzinie", "potwierdz_pusty_stol"))
        and all("trwa druk – stół nie jest pusty" in w[n]["podpowiedz"] for n in ("start_o_godzinie", "koniec_o_godzinie", "potwierdz_pusty_stol"))
        and w["alert_widoczny"] and "zablokowane" in w["alert_tekst"] and "(drukarka: Printing)" in w["alert_tekst"]
        and w["alert_tekst"].count("rwa druk") == 1
        and w["anuluj_zadanie"]["aktywny"] and w["usun_z_kolejki"]["aktywny"]
        and all(wynik["po_anulowaniu"][n]["aktywny"] for n in ("start_o_godzinie", "koniec_o_godzinie", "potwierdz_pusty_stol"))
        and not bledy
    )
    print(json.dumps(wynik, ensure_ascii=False, indent=1))
    with open(ti.srodowisko.plik_wyniku("wyniki_ui_blokada.json"), "w") as f:
        json.dump(dict(wynik, ok=bool(ok)), f, ensure_ascii=False, indent=1)
    print("UI blokada:", "OK" if ok else "BLAD")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
