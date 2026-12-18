# -*- coding: utf-8 -*-
"""1.2.3: pierwsza instalacja z adresu URL i aktualizacja przez Software Update (OctoPrint 2.0.2),
z lokalną atrapą GitHuba (testy/atrapa_github.py) - nic nie jest publikowane.

Uruchomienie (z katalogu repo, po python3 -I pakuj.py; ścieżki - testy/srodowisko.py):
    D3D_ZLECENIE=<ID> ~/AI/test/srodowisko/octoprint-2.0.2/venv/bin/python -I testy/test_aktualizacja.py [wersja_testowa]

Przebieg (wersja bieżąca W z d3d_drukarka/setup.py, paczka dist/d3d_drukarka-W.zip; wersja testowa
domyślnie 1.2.99 - budowana z kopii kodu w katalogu wyników, tylko dla atrapy):
 a1  odinstalowanie d3d_drukarka przez Plugin Manager (jeśli jest),
 a2  Plugin Manager -> install z URL .../releases/latest/download/d3d_drukarka.zip
     (atrapa: 302 -> /releases/download/vW/d3d_drukarka.zip) -> restart -> wczytana W,
 a3  Software Update: same wydanie vW (+ szkic i prerelease wyższej wersji) -> brak aktualizacji,
 a4  nowe wydanie v<testowa> -> aktualizacja wykryta (lokalnie W, zdalnie v<testowa>),
 a5  Software Update -> update -> pip pobiera .../releases/download/v<testowa>/d3d_drukarka.zip
     -> restart -> wczytana wersja testowa, brak dalszej aktualizacji.
Po teście w venv zostaje wersja testowa - przywrócenie W: testy/instaluj_zip.py W.
Wynik: <wyniki>/testy/aktualizacja.json
"""

import json
import os
import re
import shutil
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import srodowisko  # noqa: E402
import test_integracja as ti  # noqa: E402
from atrapa_github import Atrapa  # noqa: E402

sys.path.insert(0, srodowisko.REPO)
import pakuj  # noqa: E402

URL_LATEST = "https://github.com/gzeszu/octoprint-d3d-drukarka/releases/latest/download/d3d_drukarka.zip"
PIP = os.path.join(srodowisko.VENV, "bin", "pip")
KATALOG = os.path.join(srodowisko.WYNIKI, "atrapa-github")
WYNIKI = []


def ok(nazwa, warunek, opis):
    WYNIKI.append({"test": nazwa, "ok": bool(warunek), "opis": opis})
    print(("OK   " if warunek else "BLAD ") + nazwa + ": " + opis)
    if not warunek:
        raise AssertionError(nazwa + ": " + opis)


def wersja_w_venv():
    r = subprocess.run([PIP, "show", "OctoPrint-D3dDrukarka"], capture_output=True, text=True)
    m = re.search(r"^Version: (\S+)", r.stdout, re.M)
    return m.group(1) if r.returncode == 0 and m else None


def czekaj_na(warunek, limit, opis):
    koniec = time.time() + limit
    while time.time() < koniec:
        if warunek():
            return True
        time.sleep(2)
    raise AssertionError("czas minal: " + opis)


def wtyczka(k):
    r = k.get("/plugin/pluginmanager/plugins/d3d_drukarka")
    if r.status_code == 404:
        return None
    r.raise_for_status()
    return r.json().get("plugin") or r.json()


def sprawdz(k):
    r = k.s.get(ti.URL + "/plugin/softwareupdate/check", params={"targets": "d3d_drukarka", "force": "true"}, timeout=60)
    r.raise_for_status()
    return r.json()["information"]["d3d_drukarka"]


def paczka_testowa(wersja):
    """Kopia kodu wtyczki z inną wersją w setup.py -> <KATALOG>/v<wersja>/d3d_drukarka.zip (jak w Actions)."""
    zrodlo = os.path.join(KATALOG, "zrodlo-" + wersja)
    shutil.rmtree(zrodlo, ignore_errors=True)
    shutil.copytree(os.path.join(srodowisko.REPO, "d3d_drukarka"), zrodlo,
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "build", "*.egg-info"))
    sp = os.path.join(zrodlo, "setup.py")
    with open(sp, encoding="utf-8") as f:
        tresc = f.read()
    with open(sp, "w", encoding="utf-8") as f:
        f.write(re.sub(r'version="[^"]+"', 'version="%s"' % wersja, tresc, count=1))
    cel = os.path.join(KATALOG, "v" + wersja, "d3d_drukarka.zip")
    os.makedirs(os.path.dirname(cel), exist_ok=True)
    pakuj.spakuj(zrodlo, cel, "d3d_drukarka-%s/" % wersja)
    return cel


def restart():
    ti.Serwer.stop()
    ti.Serwer.start()
    return ti.Klient()


def main():
    biezaca = pakuj.wersja()
    testowa = sys.argv[1] if len(sys.argv) > 1 else "1.2.99"
    zip_biezacej = os.path.join(srodowisko.DIST, "d3d_drukarka-%s.zip" % biezaca)
    if not os.path.exists(zip_biezacej):
        sys.exit("Brak %s - najpierw python3 -I pakuj.py" % zip_biezacej)
    zip_testowej = paczka_testowa(testowa)
    tag_b, tag_t = "v" + biezaca, "v" + testowa

    os.environ.update(Atrapa.start(os.path.join(KATALOG, "certyfikaty")))
    Atrapa.pliki = {tag_b: zip_biezacej, tag_t: zip_testowej}
    Atrapa.wydania = [Atrapa.wydanie(tag_b, opublikowane="2026-12-18T12:00:00Z")]
    log_pm = os.path.join(ti.BASEDIR, "logs", "plugin_pluginmanager_console.log")
    log_su = os.path.join(ti.BASEDIR, "logs", "plugin_softwareupdate_console.log")

    ti.Serwer.start()
    try:
        k = ti.Klient()
        # a1
        if wtyczka(k) is not None:
            r = k.s.post(ti.URL + "/api/plugin/pluginmanager", json={"command": "uninstall", "plugin": "d3d_drukarka"},
                         timeout=300)
            print("uninstall:", r.status_code)
            czekaj_na(lambda: wersja_w_venv() is None, 300, "odinstalowanie")
            k = restart()
        ok("a1_brak_wtyczki", wersja_w_venv() is None and wtyczka(k) is None,
           "przed instalacją z URL wtyczki nie ma (venv: %s)" % wersja_w_venv())

        # a2
        r = k.s.post(ti.URL + "/api/plugin/pluginmanager", json={"command": "install", "url": URL_LATEST}, timeout=300)
        print("install z URL:", r.status_code, r.text.strip()[:200])
        r.raise_for_status()
        czekaj_na(lambda: wersja_w_venv() == biezaca, 300, "instalacja z URL")
        k = restart()
        p = wtyczka(k)
        pobrane = [x for x in Atrapa.log if x[0] == "github.com"]
        ok("a2_instalacja_z_url", p and p.get("version") == biezaca and p.get("enabled"),
           "Plugin Manager z %s -> wczytana %s, włączona %s; żądania do github.com: %s"
           % (URL_LATEST, p and p.get("version"), p and p.get("enabled"), [(m, s, c) for _, m, s, c in pobrane]))
        ok("a2_przekierowanie_latest",
           ("GET", "/gzeszu/octoprint-d3d-drukarka/releases/latest/download/d3d_drukarka.zip", 302) in
           [(m, s, c) for _, m, s, c in pobrane]
           and ("GET", "/gzeszu/octoprint-d3d-drukarka/releases/download/%s/d3d_drukarka.zip" % tag_b, 200) in
           [(m, s, c) for _, m, s, c in pobrane],
           "latest -> 302 -> releases/download/%s/d3d_drukarka.zip -> 200" % tag_b)

        # a3
        Atrapa.wydania += [Atrapa.wydanie("v9.0.0", draft=True, opublikowane="2026-12-19T12:00:00Z"),
                           Atrapa.wydanie("v8.0.0", prerelease=True, opublikowane="2026-12-19T13:00:00Z")]
        info = sprawdz(k)
        lok, zdal = info["information"]["local"], info["information"]["remote"]
        ok("a3_brak_aktualizacji", info["updateAvailable"] is False and lok["value"] == biezaca and zdal["value"] == tag_b,
           "wydania: %s (+ szkic v9.0.0, prerelease v8.0.0) -> updateAvailable=%s, lokalnie %s, zdalnie %s"
           % (tag_b, info["updateAvailable"], lok["value"], zdal["value"]))
        ok("a3_zapytanie_do_api", any(x[0] == "api.github.com" and x[2] == "/repos/gzeszu/octoprint-d3d-drukarka/releases"
                                     for x in Atrapa.log), "OctoPrint pyta api.github.com/repos/gzeszu/octoprint-d3d-drukarka/releases")

        # a4
        Atrapa.wydania.append(Atrapa.wydanie(tag_t, opublikowane="2026-12-18T15:00:00Z"))
        info = sprawdz(k)
        lok, zdal = info["information"]["local"], info["information"]["remote"]
        ok("a4_aktualizacja_wykryta",
           info["updateAvailable"] is True and info.get("updatePossible") is True
           and lok["value"] == biezaca and zdal["value"] == tag_t,
           "nowe wydanie %s -> updateAvailable=%s, updatePossible=%s, lokalnie %s, zdalnie %s (%s)"
           % (tag_t, info["updateAvailable"], info.get("updatePossible"), lok["value"], zdal["value"], zdal.get("name")))

        # a5
        n_log = len(Atrapa.log)
        r = k.s.post(ti.URL + "/plugin/softwareupdate/update", json={"targets": ["d3d_drukarka"]}, timeout=60)
        print("update:", r.status_code, r.text.strip()[:300])
        r.raise_for_status()
        czekaj_na(lambda: wersja_w_venv() == testowa, 300, "aktualizacja przez Software Update")
        time.sleep(5)  # koniec zapisu logu / komunikatu
        nowe = [(m, s, c) for h, m, s, c in Atrapa.log[n_log:] if h == "github.com"]
        ok("a5_pobrany_zalacznik_wydania",
           ("GET", "/gzeszu/octoprint-d3d-drukarka/releases/download/%s/d3d_drukarka.zip" % tag_t, 200) in nowe,
           "pip pobrał adres z hooka z {target_version}=%s: %s" % (tag_t, nowe))
        k = restart()
        p = wtyczka(k)
        info = sprawdz(k)
        ok("a5_po_aktualizacji", p and p.get("version") == testowa and p.get("enabled") and info["updateAvailable"] is False,
           "po restarcie wczytana %s, włączona %s; kolejne sprawdzenie: updateAvailable=%s"
           % (p and p.get("version"), p and p.get("enabled"), info["updateAvailable"]))
    finally:
        ti.Serwer.stop()
        Atrapa.stop()
        for nazwa, log in (("pluginmanager", log_pm), ("softwareupdate", log_su)):
            if os.path.exists(log):
                shutil.copy(log, srodowisko.plik_wyniku("aktualizacja-%s.log" % nazwa))
        with open(srodowisko.plik_wyniku("aktualizacja.json"), "w", encoding="utf-8") as f:
            json.dump({"wersja": biezaca, "testowa": testowa, "wyniki": WYNIKI,
                       "atrapa_log": Atrapa.log}, f, ensure_ascii=False, indent=1)
    print("\nWSZYSTKIE OK (%d)" % len(WYNIKI))


if __name__ == "__main__":
    main()
