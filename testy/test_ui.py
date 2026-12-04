# -*- coding: utf-8 -*-
"""Test interfejsu wtyczki: pasek, zakladka Kolejka, ustawienia, bledy konsoli JS (Playwright + Chromium).

D3D_ZLECENIE=<ID> ~/AI/test/srodowisko/octoprint-2.0.2/venv/bin/python -I testy/test_ui.py   (z katalogu repo)
"""

import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_integracja as ti  # noqa: E402
from playwright.sync_api import sync_playwright  # noqa: E402

KATALOG = ti.srodowisko.UI


def test_ui():
    wynik = {}
    bledy = []
    with sync_playwright() as p:
        przegladarka = p.chromium.launch()
        strona = przegladarka.new_page(viewport={"width": 1400, "height": 900}, device_scale_factor=1)
        # "Permissions policy violation: unload" zglasza Chromium dla kodu rdzenia OctoPrint - nie wtyczki
        strona.on(
            "console",
            lambda m: bledy.append(m.text)
            if m.type == "error" and "Permissions policy violation: unload" not in m.text
            else None,
        )
        strona.on("pageerror", lambda e: bledy.append("pageerror: %s" % e))

        strona.goto(ti.URL + "/")
        strona.wait_for_selector("#login-user", timeout=30000)
        strona.fill("#login-user", "tester")
        strona.fill("#login-password", "test1234")
        strona.click("#login-button")
        strona.wait_for_selector("#navbar_plugin_d3d_drukarka", state="visible", timeout=60000)
        strona.wait_for_timeout(4000)
        # swieza instalacja testowa: kreator wtyczki File Check - zamknac (nie dotyczy D3D Drukarka)
        if strona.locator("#wizard_dialog").is_visible():
            strona.evaluate("$('#wizard_dialog').modal('hide')")
            strona.wait_for_timeout(1500)

        nav = "#navbar_plugin_d3d_drukarka"
        wynik["pasek_zasilanie_wylaczone"] = strona.locator(nav + " .fa-power-off.d3d-wyl").count() == 1
        wynik["pasek_filament_jest"] = strona.locator(nav + " .d3d-filament.d3d-jest").count() == 1
        strona.locator(nav).screenshot(path=os.path.join(KATALOG, "pasek_wylaczona.png"))

        # wlaczenie z paska (bez potwierdzenia), wylaczenie z potwierdzeniem
        strona.click(nav + " a")
        strona.wait_for_selector(nav + " .fa-power-off.d3d-wl", timeout=10000)
        wynik["pasek_wlaczenie"] = True
        strona.wait_for_timeout(5000)  # polaczenie po 2 s (tryb skrocony)
        strona.click(nav + " a")
        strona.wait_for_selector(".modal:visible >> text=Wyłączyć drukarkę?", timeout=10000)
        wynik["pasek_wylaczenie_pyta"] = True
        strona.screenshot(path=os.path.join(KATALOG, "wylaczenie_potwierdzenie.png"))
        t0 = time.time()
        strona.click('.modal:visible >> text="Wyłącz"')
        strona.wait_for_selector(nav + " .fa-power-off.d3d-wyl", timeout=15000)
        # musi to byc przycisk, nie automatyczne wylaczenie po 8 s (tryb skrocony)
        wynik["pasek_wylaczenie_s"] = round(time.time() - t0, 1)
        strona.wait_for_function("() => $('.modal:visible').length === 0", timeout=10000)
        strona.wait_for_timeout(1000)
        wynik["pasek_wylaczenie"] = True

        # brak filamentu -> ikona
        ti.czujnik(1)
        strona.wait_for_selector(nav + " .d3d-filament.d3d-brak", timeout=10000)
        wynik["pasek_filament_brak"] = True
        strona.locator(nav).screenshot(path=os.path.join(KATALOG, "pasek_brak_filamentu.png"))
        ti.czujnik(0)
        strona.wait_for_selector(nav + " .d3d-filament.d3d-jest", timeout=10000)

        # zakladka Kolejka
        tab = "#tab_plugin_d3d_drukarka"
        # przy tej szerokosci zakladka jest w menu rozwijanym - pokazujemy ja tak jak klikniecie (Bootstrap tab)
        strona.evaluate("$('a[href=\"%s\"]').tab('show')" % tab)
        strona.wait_for_timeout(2000)
        wynik["kolejka_wiersze"] = strona.locator(tab + " table.d3d-tabela-kolejki").locator("tbody tr").count()
        wynik["kolejka_czas_pierwszego"] = strona.locator(tab + " table.d3d-tabela-kolejki").locator("tbody tr").first.locator("td").nth(2).inner_text()
        wynik["kolejka_filament_pierwszego"] = strona.locator(tab + " table.d3d-tabela-kolejki").locator("tbody tr").first.locator("td").nth(3).inner_text()
        strona.locator(tab + ' button:has-text("Start o godzinie")').first.click()
        strona.wait_for_timeout(2000)
        wynik["panel_uzbrajania"] = strona.locator(tab + " .d3d-uzbrajanie").is_visible()
        wynik["zdjecie_w_panelu_px"] = strona.evaluate(
            "() => { const i = document.querySelector('%s .d3d-zdjecie img'); return i ? [i.naturalWidth, i.naturalHeight] : null; }" % tab
        )
        strona.screenshot(path=os.path.join(KATALOG, "kolejka_uzbrajanie.png"), full_page=True)
        strona.locator(tab + ' button:has-text("uzbrój")').click()
        strona.wait_for_timeout(2500)
        wynik["zadania_po_uzbrojeniu"] = strona.locator(tab + " table.d3d-tabela-zadan").locator("tbody tr").count()
        strona.screenshot(path=os.path.join(KATALOG, "kolejka_zadanie.png"), full_page=True)
        strona.locator(tab + " table.d3d-tabela-zadan").locator('button:has-text("Anuluj")').click()
        strona.wait_for_timeout(2000)
        wynik["zadania_po_anulowaniu"] = strona.locator(tab + " table.d3d-tabela-zadan").locator("tbody tr:visible").count()

        # 1.2.0: upload ze startem z Orca w trakcie druku -> plik w kolejce + okienko z przyciskiem "Zamknij"
        k = ti.Klient()
        k.upload("trwa_ui.gcode", ti.gcode_dlugi(90), print_=True)
        ti.czekaj(lambda: k.stan_drukarki() == "PRINTING", 40, "druk")
        strona.evaluate("PNotify.removeAll()")
        ti.upload_kluczem("Orca", "z_orca_w_trakcie.gcode", ti.gcode_krotki(), print_=True)
        strona.wait_for_selector(".d3d-powiadomienie", timeout=15000)
        strona.wait_for_timeout(1000)
        wynik["okienko_tekst"] = strona.locator(".d3d-powiadomienie").inner_text()
        wynik["plik_w_kolejce"] = os.path.exists(os.path.join(ti.UPLOADS, "kolejka", "z_orca_w_trakcie.gcode"))
        strona.screenshot(path=os.path.join(KATALOG, "okienko_dodany_do_kolejki.png"))
        strona.locator('.d3d-powiadomienie button:has-text("Zamknij")').click()
        strona.wait_for_timeout(2000)
        wynik["okienko_zamkniete"] = strona.locator(".d3d-powiadomienie").count() == 0 and not k.stan()["powiadomienia"]
        # okienko zamkniete przez API (inna karta / HA) znika samo w przegladarce
        ti.upload_kluczem("Cura", "z_cura_w_trakcie.gcode", ti.gcode_krotki(), print_=True)
        strona.wait_for_selector(".d3d-powiadomienie", timeout=15000)
        k.cmd("zamknij_powiadomienie", id=k.stan()["powiadomienia"][-1]["id"])
        strona.wait_for_timeout(3000)
        wynik["okienko_znika_po_obsludze_z_api"] = strona.locator(".d3d-powiadomienie").count() == 0
        # okienko trwale: pojawia sie po ponownym otwarciu strony
        ti.upload_kluczem("Orca", "po_odswiezeniu.gcode", ti.gcode_krotki())
        strona.wait_for_selector(".d3d-powiadomienie", timeout=15000)
        strona.reload()
        strona.wait_for_selector("#navbar_plugin_d3d_drukarka", state="visible", timeout=60000)
        strona.wait_for_selector(".d3d-powiadomienie", timeout=20000)
        wynik["okienko_po_odswiezeniu"] = "po_odswiezeniu" in strona.locator(".d3d-powiadomienie").inner_text()
        strona.wait_for_timeout(2000)
        strona.evaluate("$('#wizard_dialog').modal('hide')")
        strona.wait_for_timeout(1500)
        for p in k.stan()["powiadomienia"]:
            k.cmd("zamknij_powiadomienie", id=p["id"])
        k.job("cancel")
        ti.czekaj(lambda: k.stan_drukarki() == "OPERATIONAL", 30, "anulowano")
        strona.evaluate("PNotify.removeAll()")
        strona.wait_for_timeout(1000)

        # ustawienia
        strona.click("#navbar_show_settings")
        strona.wait_for_selector("#settings_dialog", state="visible", timeout=15000)
        strona.click('#settings_dialog_menu a:has-text("D3D Drukarka")')
        strona.wait_for_timeout(1000)
        strona.click('#settings_plugin_d3d_drukarka button:has-text("Test czujnika")')
        strona.wait_for_timeout(2000)
        wynik["test_czujnika"] = strona.locator("#d3d-wynik-testu").inner_text()
        wynik["webhook_pole_haslo"] = strona.locator('#settings_plugin_d3d_drukarka input[type="password"]').count() == 1
        wynik["czasy_w_polach"] = [strona.input_value(s) for s in ("#d3d-czas-po-wlaczeniu", "#d3d-limit-operational", "#d3d-bezczynnosc")]
        strona.locator("#settings_dialog").screenshot(path=os.path.join(KATALOG, "ustawienia.png"))
        strona.fill("#d3d-czas-po-wlaczeniu", "7")
        strona.locator("#d3d-czas-po-wlaczeniu").press("Tab")
        strona.get_by_role("button", name="Save", exact=True).click(timeout=10000)
        strona.wait_for_timeout(3000)
        wynik["czas_po_zapisie_z_ui"] = ti.Klient().stan()["czasy"]["czas_po_wlaczeniu_s"]
        przegladarka.close()
    wynik["bledy_konsoli"] = bledy
    return wynik


def main():
    os.makedirs(KATALOG, exist_ok=True)
    serwer_ha = ti.przygotuj()
    ti.Serwer.start()
    try:
        k = ti.Klient()
        ti.ustaw_webhook(k)
        ti.utworz_klucze(k)
        ti.drukarka_wylaczona(k)
        k.upload("kostka_ui.gcode", ti.gcode_dlugi(30), sciezka="kolejka")
        k.upload("drugi_ui.gcode", ti.gcode_dlugi(10), sciezka="kolejka")
        time.sleep(5)  # analiza OctoPrint (czas, filament)
        r = k.get("/api/plugin/d3d_drukarka?zdjecie=1")
        zdjecie = (r.status_code, r.headers.get("Content-Type"), len(r.content))
        wynik = test_ui()
        wynik["zdjecie_api"] = zdjecie
    finally:
        ti.Serwer.stop()
        serwer_ha.shutdown()
    print(json.dumps(wynik, ensure_ascii=False, indent=1))
    ok = (
        wynik["pasek_zasilanie_wylaczone"]
        and wynik["pasek_filament_jest"]
        and wynik["kolejka_wiersze"] >= 2
        and wynik["panel_uzbrajania"]
        and wynik["zadania_po_uzbrojeniu"] == 1
        and wynik["zadania_po_anulowaniu"] == 0
        and wynik["pasek_wylaczenie_s"] < 4
        and wynik["kolejka_czas_pierwszego"] not in ("", "-")
        and "lo" in wynik["test_czujnika"]
        and "Druk w toku – dodany do kolejki" in wynik["okienko_tekst"]
        and "Zamknij" in wynik["okienko_tekst"]
        and "Przenieś" not in wynik["okienko_tekst"]
        and "Cancel" not in wynik["okienko_tekst"]
        and wynik["plik_w_kolejce"]
        and wynik["okienko_zamkniete"]
        and wynik["okienko_znika_po_obsludze_z_api"]
        and wynik["okienko_po_odswiezeniu"]
        and wynik["czasy_w_polach"] == ["5", "30", "8"]
        and wynik["czas_po_zapisie_z_ui"] == 7
        and not wynik["bledy_konsoli"]
    )
    with open(ti.srodowisko.plik_wyniku("wyniki_ui.json"), "w") as f:
        json.dump(dict(wynik, ok=bool(ok)), f, ensure_ascii=False, indent=1)
    print("UI:", "OK" if ok else "BLAD")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
