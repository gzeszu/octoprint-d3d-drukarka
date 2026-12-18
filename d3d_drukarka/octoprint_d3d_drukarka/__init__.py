# -*- coding: utf-8 -*-
"""D3D Drukarka - zasilanie (przekaznik), czujnik filamentu i kolejka dla Ender 3 V2 uzytkownika.

Zastepuje PSU Control + PSU Control - RPi.GPIO, Filament Sensor Simplified i Print Scheduler.
Specyfikacja: wtyczka-psu-czujnik-v2.md (projekt Druk 3d), zlecenie D3D-20261202-1020.
1.2.1 (zlecenie D3D-20261203-2231): druk przerwany bez zdarzenia konca -> zadania wstrzymane.
1.2.2 (zlecenie D3D-20261204-1113): potwierdzenie stolu i uzbrajanie zablokowane w trakcie druku (HTTP 409).
1.2.3 (zlecenie D3D-20261218-1625): aktualizacje przez Software Update z GitHub Releases.

Wzory (pomysly, nie kopiowany kod): kantlivelong/OctoPrint-PSUControl (AGPLv3),
jescholl/OctoPrint-PSUControl (AGPLv3; wlacz -> polacz -> czekaj -> start po uploadzie),
LuckyX182/Filament_sensor_simplified, jneilliii/OctoPrint-PrintScheduler.
Licencja: AGPLv3.
"""

import hmac
import os
import re
import threading
import time
import uuid

import flask
import octoprint.plugin
from octoprint.access.permissions import Permissions
from octoprint.events import Events

from . import logika
from .gpio import BladGpio, GpioLgpio, GpioSymulacja
from .logika import (
    FILAMENT_BLAD,
    FILAMENT_BRAK,
    FILAMENT_JEST,
    FILAMENT_NIEZNANY,
    ZADANIE_UZBROJONE,
    ZADANIE_W_TOKU,
    ZADANIE_WSTRZYMANE,
    czas_tekst,
    czas_z_tekstu,
)

# =====================================================================================
# WARTOSCI STALE (specyfikacja 3, 4, 5, 6, 7) - jedyne miejsce, w ktorym sie je zmienia
# =====================================================================================
PIN_PRZEKAZNIK = 4  # BCM; przekaznik zasilacza
PRZEKAZNIK_AKTYWNY_NISKI = True  # stan niski = zasilanie wlaczone
PIN_CZUJNIK = 22  # BCM; krancowka do masy, podciagniecie do 3,3 V
CZUJNIK_POZIOM_FILAMENT_JEST = 0  # filament wciska przycisk -> styk zamkniety -> pin niski
CZUJNIK_ODPYTYWANIE_S = 0.5  # odczyt co 0,5 s
CZUJNIK_ZGODNE_ODCZYTY = 4  # zmiana uznana po 4 zgodnych odczytach (ok. 2 s)
AKCJA_KONIEC_FILAMENTU = "PAUZA_OCTOPRINT"  # "PAUZA_OCTOPRINT" albo "M600" (test po wdrozeniu)
MAX_PONOWNYCH_PAUZ = 1  # po wznowieniu bez filamentu: najwyzej tyle ponownych pauz, potem tylko okienko
LIMIT_START_DRUKU_S = 20  # od wyslania startu do stanu "Printing"
TEMP_WYLACZ_C = 40  # automatyczne wylaczenie dopiero gdy dysza i stol ponizej 40 C
MESH_PROG = 20  # przypomnienie o meshu po 20 udanych wydrukach
FOLDER_KOLEJKA = "kolejka"
FOLDER_WYDRUKOWANE = "wydrukowane"
ZEGAR_S = 1.0  # krok watku planujacego (zadania, wylaczenie, kontrola po wznowieniu)
MAX_POWIADOMIEN = 20  # tyle ostatnich okienek "plik ze slicera" pamieta wtyczka (do zamkniecia)
# Klucze aplikacji OctoPrint (Application Keys) uzywane przez slicery (od 1.2.0, decyzja D3D 2026-12-03).
# Upload z takim kluczem: bez startu albo z nieudanym startem -> plik do "kolejka";
# udany druk prosto ze slicera -> po zakonczeniu do "wydrukowane". Porownanie bez wielkosci liter.
KLUCZE_SLICERA = ("Orca", "Cura")
CZEKAJ_NA_ZRODLO_UPLOADU_S = 3.0  # ile zdarzenie Upload czeka na rozpoznanie klucza z zadania HTTP

# Czasy ustawiane w interfejsie (Settings -> D3D Drukarka, od 1.1.0): (domyslnie, min, max).
# Walidacja w API ustawien i przy zapisie; zmiana dziala od razu, bez restartu.
CZASY = {
    "czas_po_wlaczeniu_s": (15, 5, 60),  # wlaczenie -> odczekac -> polaczyc [s]
    "limit_operational_s": (60, 30, 180),  # od polaczenia do stanu "Operational" [s]
    "bezczynnosc_min": (30, 5, 240),  # automatyczne wylaczenie po tylu minutach bez druku [min]
}

# Tylko testy na claude-server (zmienna srodowiskowa ustawiana recznie, nigdy na Pi):
# D3D_DRUKARKA_SYMULACJA=1 -> GPIO na plikach; D3D_DRUKARKA_SKROC=1 -> "minuta" bezczynnosci trwa 1 s.
SEKUND_NA_MINUTE_BEZCZYNNOSCI = 1 if os.environ.get("D3D_DRUKARKA_SKROC") == "1" else 60
# =====================================================================================

STANY_ZAJETA = {
    "STARTING",
    "PRINTING",
    "PAUSING",
    "PAUSED",
    "RESUMING",
    "CANCELLING",
    "FINISHING",
}
STANY_PAUZA = {"PAUSING", "PAUSED", "RESUMING"}

# 1.2.2: w tych stanach (= STANY_ZAJETA, nazwy stanow OctoPrint 2.0.2 ConnectedPrinterState) stol nie jest
# pusty - potwierdzenie stolu i uzbrajanie odrzucane (HTTP 409). Lista D3D + FINISHING (koncowka druku).
STANY_BLOKADY_STOLU = STANY_ZAJETA
BLOKADA_STOLU = "trwa druk – stół nie jest pusty"

ZDARZENIA_WEBHOOK = (
    "filament_brak_start",
    "filament_brak_druk",
    "start_nieudany",
    "zadanie_uzbrojone",
    "zadanie_wstrzymane",
    "druk_rozpoczety",
    "druk_zakonczony",
    "druk_anulowany",
    "mesh_przypomnienie",
    "upload_bez_startu",
    "druk_przerwany",  # 1.2.1: przy starcie wtyczki znacznik "druk w toku" (zanik pradu, restart, kill)
)

# 1.2.1: webhook druk_przerwany wysylany przy starcie OctoPrint (np. po zaniku pradu siec Pi moze
# jeszcze nie dzialac) - kilka prob z przerwa; pozostale zdarzenia - jedna proba jak dotad.
WEBHOOK_PROBY_PO_STARCIE = 4
WEBHOOK_PRZERWA_S = 15

TAGI = {"source:plugin", "plugin:d3d_drukarka"}

_G29_P1 = re.compile(r"^\s*G29\b.*\bP1\b(?!\d)", re.IGNORECASE)


def sprawdz_czas(klucz, wartosc):
    """Zwraca poprawna wartosc czasu (int) albo zglasza ValueError z opisem dla uzytkownika."""
    _, mini, maks = CZASY[klucz]
    if isinstance(wartosc, bool):
        raise ValueError("%s: oczekiwana liczba" % klucz)
    try:
        liczba = float(wartosc)
    except (TypeError, ValueError):
        raise ValueError("%s: oczekiwana liczba, jest %r" % (klucz, wartosc))
    if liczba != int(liczba):
        raise ValueError("%s: oczekiwana liczba calkowita, jest %s" % (klucz, wartosc))
    if not (mini <= liczba <= maks):
        raise ValueError("%s: dozwolony zakres %d-%d, jest %s" % (klucz, mini, maks, wartosc))
    return int(liczba)


def nazwa_bez_kolizji(file_manager, folder, nazwa):
    """Sciezka folder/nazwa; jesli zajeta - z dopiskiem daty i godziny przed rozszerzeniem."""
    cel = "%s/%s" % (folder, nazwa)
    if not file_manager.file_exists("local", cel):
        return cel
    baza, rozszerzenie = os.path.splitext(nazwa)
    znacznik = time.strftime("%Y%m%d-%H%M%S")
    cel = "%s/%s_%s%s" % (folder, baza, znacznik, rozszerzenie)
    n = 2
    while file_manager.file_exists("local", cel):
        cel = "%s/%s_%s-%d%s" % (folder, baza, znacznik, n, rozszerzenie)
        n += 1
    return cel


class StolZajety(Exception):
    """1.2.2: potwierdzenie stolu / uzbrojenie w trakcie druku -> HTTP 409."""


class StartNieudany(Exception):
    def __init__(self, przyczyna, zdarzenie="start_nieudany"):
        super().__init__(przyczyna)
        self.przyczyna = przyczyna
        self.zdarzenie = zdarzenie


class D3dDrukarkaPlugin(
    octoprint.plugin.StartupPlugin,
    octoprint.plugin.ShutdownPlugin,
    octoprint.plugin.SettingsPlugin,
    octoprint.plugin.AssetPlugin,
    octoprint.plugin.TemplatePlugin,
    octoprint.plugin.SimpleApiPlugin,
    octoprint.plugin.EventHandlerPlugin,
):
    def __init__(self):
        super().__init__()
        self._gpio = None
        self._blad_gpio = None
        self._zasilanie = False
        self._filtr = logika.FiltrCzujnika(CZUJNIK_ZGODNE_ODCZYTY, CZUJNIK_POZIOM_FILAMENT_JEST)
        self._dane = None
        self._koniec = threading.Event()
        self._start_lock = threading.Lock()
        self._wylaczanie_lock = threading.Lock()
        self._zrodla_uploadu = {}  # sciezka pliku -> (nazwa klucza slicera, monotonic) z after_request
        self._zrodla_lock = threading.Lock()
        self._start_w_toku = None  # opis biezacego startu (plik, zrodlo, krok)
        self._przerwij_start = threading.Event()
        self._bezczynny_od = None
        self._czeka_na_temperature_zalogowane = False
        self._kontrola_po_wznowieniu = None  # monotonic, kiedy sprawdzic filament po wznowieniu
        self._ponowne_pauzy = 0
        self._ostrzezenie_po_wznowieniu_wyslane = False
        self._wlasny_start_do = 0.0  # monotonic: do kiedy PRINT_STARTED pochodzi z naszej sciezki startu
        self._zamykanie = False  # 1.2.1: po SHUTDOWN zdarzenia konca druku nie kasuja znacznika "druk w toku"

    # ------------------------------------------------------------------ start / stop

    def on_after_startup(self):
        folder = self.get_plugin_data_folder()
        self._dane = logika.Dane(folder)
        przerwany = self._sprawdz_przerwany_druk()  # 1.2.1 - przed regula minionego czasu i przed watkami
        for z in self._dane.po_restarcie():
            self._logger.info("Zadanie %s (%s) wstrzymane po restarcie: %s", z["id"], z["plik"], z["przyczyna"])

        klasa = GpioSymulacja if os.environ.get("D3D_DRUKARKA_SYMULACJA") == "1" else GpioLgpio
        try:
            self._gpio = klasa(PIN_PRZEKAZNIK, PRZEKAZNIK_AKTYWNY_NISKI, PIN_CZUJNIK, folder, self._logger)
            self._zasilanie = bool(self._gpio.wlaczony_na_starcie)
        except Exception as e:  # brak lgpio, brak uprawnien do /dev/gpiochip0 ...
            self._gpio = None
            self._blad_gpio = str(e)
            self._filtr.stan = FILAMENT_BLAD
            self._logger.exception("GPIO niedostepne - zasilanie i czujnik nie dzialaja")

        self._utworz_foldery()
        if przerwany is not None:
            self._zglos_przerwany_druk(*przerwany)

        threading.Thread(target=self._watek_czujnika, name="d3d-czujnik", daemon=True).start()
        threading.Thread(target=self._watek_zegara, name="d3d-zegar", daemon=True).start()

    def _sprawdz_przerwany_druk(self):
        """1.2.1: znacznik "druk w toku" z poprzedniego uruchomienia -> druk przerwany bez DONE/FAILED/CANCELLED.

        (a) wszystkie zadania uzbrojone -> wstrzymane, (d) plik traci znacznik "ze slicera".
        Zwraca (druk, wstrzymane, czas wykrycia) albo None. Webhook i okienko - _zglos_przerwany_druk.
        """
        wykryto = time.time()
        druk, wstrzymane = self._dane.po_przerwanym_druku("druk przerwany bez zakończenia - sprawdź stół i potwierdź pusty stół")
        if druk is None:
            return None
        self._logger.warning(
            "Druk przerwany bez zdarzenia konca: %s (start %s); wstrzymane zadania: %s",
            druk.get("plik"), czas_tekst(druk.get("start")), ", ".join(z["id"] for z in wstrzymane) or "brak",
        )
        return druk, wstrzymane, wykryto

    def _zglos_przerwany_druk(self, druk, wstrzymane, wykryto):
        """(b) webhook druk_przerwany, (c) trwale okienko "Druk przerwany – sprawdź stół"."""
        plik = druk.get("plik")
        start = czas_tekst(druk.get("start"))
        przyczyna = "OctoPrint zamknięty w trakcie druku (restart, awaria lub zanik prądu); start %s; wstrzymane zadania: %d" % (
            start, len(wstrzymane)
        )
        self._webhook(
            "druk_przerwany", plik, przyczyna,
            dodatkowe={"czas_startu": start, "czas_wykrycia": czas_tekst(wykryto), "wstrzymane_zadania": len(wstrzymane)},
            proby=WEBHOOK_PROBY_PO_STARCIE,
        )
        tekst = (
            "%s: druk rozpoczęty %s nie został zakończony – OctoPrint zamknięto w trakcie druku "
            "(restart, awaria lub zanik prądu). Wykryto %s. Sprawdź i opróżnij stół." % (plik, start, czas_tekst(wykryto))
        )
        if wstrzymane:
            tekst += " Wstrzymane zadania (%d): %s – potwierdź pusty stół w zakładce Kolejka." % (
                len(wstrzymane), ", ".join(z["plik"] for z in wstrzymane)
            )
        self._dodaj_powiadomienie("error", "Druk przerwany – sprawdź stół", tekst, plik)

    def on_shutdown(self):
        self._zamykanie = True
        self._koniec.set()
        self._przerwij_start.set()
        if self._gpio is not None:
            self._gpio.zamknij()

    def _utworz_foldery(self):
        for f in (FOLDER_KOLEJKA, FOLDER_WYDRUKOWANE):
            try:
                self._file_manager.add_folder("local", f, ignore_existing=True)
            except Exception:
                self._logger.exception("Nie mozna utworzyc folderu %s", f)

    # ------------------------------------------------------------------ ustawienia

    def get_settings_defaults(self):
        d = {"ha_powiadomienia": False, "ha_webhook": ""}
        for klucz, (domyslnie, _, _) in CZASY.items():
            d[klucz] = domyslnie
        return d

    def get_settings_restricted_paths(self):
        # adres webhooka zawiera tajny identyfikator - tylko dla administratora
        return {"admin": [["ha_webhook"]]}

    def on_settings_save(self, data):
        """Druga linia obrony (pierwsza: hook API ustawien zwraca 400): bledny czas nie zostaje zapisany."""
        data = dict(data or {})
        for klucz in CZASY:
            if klucz in data:
                try:
                    data[klucz] = sprawdz_czas(klucz, data[klucz])
                except ValueError as e:
                    del data[klucz]
                    self._powiadom("error", "Ustawienie nie zapisane", str(e))
        wynik = octoprint.plugin.SettingsPlugin.on_settings_save(self, data)
        self._logger.info("Czasy: %s", self._czasy())
        self._wyslij_stan()
        return wynik

    def _czas(self, klucz):
        """Biezaca wartosc czasu z ustawien; uszkodzona wartosc w config.yaml -> domyslna."""
        try:
            return sprawdz_czas(klucz, self._settings.get([klucz]))
        except (ValueError, KeyError):
            return CZASY[klucz][0]

    def _czasy(self):
        return {k: self._czas(k) for k in CZASY}

    def _czekaj_po_wlaczeniu_s(self):
        return self._czas("czas_po_wlaczeniu_s")

    def _limit_operational_s(self):
        return self._czas("limit_operational_s")

    def _bezczynnosc_s(self):
        return self._czas("bezczynnosc_min") * SEKUND_NA_MINUTE_BEZCZYNNOSCI

    # ------------------------------------------------------------------ szablony i zasoby

    def get_template_configs(self):
        return [
            {"type": "navbar", "custom_bindings": True},
            {"type": "tab", "name": "Kolejka", "custom_bindings": True},
            {"type": "settings", "name": "D3D Drukarka", "custom_bindings": True},
        ]

    def is_template_autoescaped(self):
        return True

    def get_assets(self):
        return {"js": ["js/d3d_drukarka.js"], "css": ["css/d3d_drukarka.css"]}

    # ------------------------------------------------------------------ powiadomienia

    def _powiadom(self, poziom, tytul, tekst):
        """Okienko w OctoPrint (PNotify). poziom: error / notice / info / success."""
        log = self._logger.warning if poziom in ("error", "notice") else self._logger.info
        log("%s: %s", tytul, tekst)
        self._plugin_manager.send_plugin_message(
            self._identifier, {"typ": "powiadomienie", "poziom": poziom, "tytul": tytul, "tekst": tekst}
        )

    def _webhook(self, zdarzenie, plik=None, przyczyna=None, dodatkowe=None, proby=1):
        """dodatkowe: pola dopisane do tresci (od 1.2.1 tylko druk_przerwany); proby: ile prob przy bledzie sieci."""
        if zdarzenie not in ZDARZENIA_WEBHOOK:
            raise ValueError(zdarzenie)
        if not self._settings.get_boolean(["ha_powiadomienia"]):
            return
        adres = (self._settings.get(["ha_webhook"]) or "").strip()
        if not adres:
            return
        tresc = {
            "zdarzenie": zdarzenie,
            "plik": plik,
            "czas": czas_tekst(time.time()),
            "przyczyna": przyczyna,
        }
        tresc.update(dodatkowe or {})

        def wyslij():
            import requests

            for proba in range(1, proby + 1):
                try:
                    r = requests.post(adres, json=tresc, timeout=10)
                    if r.status_code >= 400:
                        self._logger.warning("Webhook HA %s: odpowiedz HTTP %s", zdarzenie, r.status_code)
                    return
                except Exception as e:
                    # adresu nie logujemy (tajny identyfikator)
                    self._logger.warning("Webhook HA %s nie wyslany (proba %d/%d): %s", zdarzenie, proba, proby, type(e).__name__)
                if proba < proby and self._koniec.wait(WEBHOOK_PRZERWA_S):
                    return

        threading.Thread(target=wyslij, name="d3d-webhook", daemon=True).start()

    def _wyslij_stan(self):
        try:
            self._plugin_manager.send_plugin_message(self._identifier, {"typ": "stan", "stan": self._stan()})
        except Exception:
            self._logger.exception("Nie mozna wyslac stanu do interfejsu")

    # ------------------------------------------------------------------ stan

    def _stan_drukarki(self):
        try:
            return self._printer.get_state_id()
        except Exception:
            return "UNKNOWN"

    def _zajeta(self):
        return self._stan_drukarki() in STANY_ZAJETA

    def _blokada_stolu(self):
        """1.2.2: None albo tekst "trwa druk – stół nie jest pusty (...)" - wtedy potwierdz/uzbroj odrzucane.

        Warunki: stan drukarki z STANY_BLOKADY_STOLU, trwa sciezka startu wtyczki (wlaczanie zasilania,
        laczenie, start), w danych jest znacznik "druk w toku" (od PRINT_STARTED do konca druku).
        """
        stan = self._stan_drukarki()
        if stan in STANY_BLOKADY_STOLU:
            try:
                opis = self._printer.get_state_string()
            except Exception:
                opis = stan
            return "%s (drukarka: %s)" % (BLOKADA_STOLU, opis)
        start = self._start_w_toku
        if start is not None:
            return "%s (trwa uruchamianie druku: %s)" % (BLOKADA_STOLU, start.get("plik"))
        if self._dane is not None and self._dane.druk_w_toku:
            return "%s (niezakończony druk: %s)" % (BLOKADA_STOLU, self._dane.druk_w_toku.get("plik"))
        return None

    def _stan(self):
        dane = self._dane
        zadania = []
        if dane is not None:
            with dane.lock:
                for z in dane.zadania:
                    d = dict(z)
                    d["start_tekst"] = czas_tekst(z["start"])
                    d["koniec_tekst"] = czas_tekst(z.get("koniec"))
                    d["potwierdzenie_tekst"] = czas_tekst(z["potwierdzenie"])
                    d["potwierdzenie_wazne"] = dane.potwierdzenie_wazne(z)
                    zadania.append(d)
        licznik = dane.licznik_mesh if dane else 0
        return {
            "zasilanie": self._zasilanie,
            "gpio": self._gpio.nazwa if self._gpio else None,
            "blad_gpio": self._blad_gpio,
            "stan_drukarki": self._stan_drukarki(),
            "filament": self._filtr.stan,
            "mesh": {"licznik": licznik, "prog": MESH_PROG, "przypomnienie": licznik >= MESH_PROG},
            "start_w_toku": dict(self._start_w_toku) if self._start_w_toku else None,
            "zadania": zadania,
            "ostatni_start_druku": czas_tekst(dane.ostatni_start_druku) if dane and dane.ostatni_start_druku else None,
            "akcja_koniec_filamentu": AKCJA_KONIEC_FILAMENTU,
            "czasy": self._czasy(),
            "zakresy_czasow": {k: {"min": v[1], "max": v[2], "domyslnie": v[0]} for k, v in CZASY.items()},
            "powiadomienia": [dict(p, czas_tekst=czas_tekst(p["czas"])) for p in dane.powiadomienia] if dane else [],
            "klucze_slicera": list(KLUCZE_SLICERA),
            "blokada_stolu": self._blokada_stolu(),  # 1.2.2: None albo powod odmowy potwierdz/uzbroj
        }

    # ------------------------------------------------------------------ zasilanie

    def _ustaw_przekaznik(self, wlaczony):
        if self._gpio is None:
            raise BladGpio("GPIO niedostepne: %s" % self._blad_gpio)
        self._gpio.ustaw_przekaznik(wlaczony)
        self._zasilanie = wlaczony
        self._bezczynny_od = None
        self._czeka_na_temperature_zalogowane = False
        self._logger.info("Zasilanie %s", "WLACZONE" if wlaczony else "WYLACZONE")
        self._wyslij_stan()

    def _polacz(self):
        pref = self._settings.global_get(["printerConnection", "preferred"]) or {}
        connector = pref.get("connector") or "serial"
        parametry = {k: v for k, v in (pref.get("parameters") or {}).items() if v is not None}
        self._logger.info("Laczenie z drukarka: %s %s", connector, parametry)
        self._printer.connect(connector=connector, parameters=parametry)

    def wlacz(self, polacz=True):
        """Przycisk / API: wlacz zasilanie, po 15 s polacz (w tle)."""
        if self._zasilanie:
            if polacz and self._printer.is_closed_or_error():
                threading.Thread(target=self._bezpiecznie, args=(self._polacz,), daemon=True).start()
            return
        self._ustaw_przekaznik(True)
        if polacz:

            def po_wlaczeniu():
                if self._koniec.wait(self._czekaj_po_wlaczeniu_s()):
                    return
                if self._zasilanie and self._printer.is_closed_or_error():
                    self._polacz()

            threading.Thread(target=self._bezpiecznie, args=(po_wlaczeniu,), daemon=True).start()

    def wylacz(self, przyczyna="przycisk"):
        """Zwraca None albo tekst bledu. Jedno wylaczenie naraz (przycisk i automat nie dubluja sie)."""
        with self._wylaczanie_lock:
            stan = self._stan_drukarki()
            if stan in STANY_ZAJETA:
                return "wylaczenie zablokowane - drukarka w stanie %s" % stan
            if not self._zasilanie and self._printer.is_closed_or_error():
                return None  # juz wylaczona
            self._przerwij_start.set()  # przerwij ewentualna sciezke startu
            try:
                if not self._printer.is_closed_or_error():
                    self._printer.disconnect()
                    time.sleep(1.0)
            except Exception:
                self._logger.exception("Blad przy rozlaczaniu")
            self._ustaw_przekaznik(False)
            self._logger.info("Wylaczono zasilanie (%s)", przyczyna)
            return None

    def _bezpiecznie(self, funkcja, *args):
        try:
            funkcja(*args)
        except Exception:
            self._logger.exception("Blad w watku %s", getattr(funkcja, "__name__", funkcja))

    # ------------------------------------------------------------------ wspolna sciezka startu (3.4)

    def start_wspolny(self, plik, zrodlo, zadanie_id=None, slicer=None):
        """Uruchom w tle: wlacz -> czekaj -> polacz -> Operational -> filament -> wybierz -> start.

        slicer: nazwa klucza aplikacji (Orca/Cura), jesli plik przyszedl ze slicera - wtedy
        nieudany start przenosi plik do kolejki, a udany oznacza go do "wydrukowane" (1.2.0).
        Zwraca None (przyjete) albo tekst, dlaczego nie przyjeto (inny start w toku).
        """
        if not self._start_lock.acquire(blocking=False):
            return "inny start jest w toku (%s)" % (self._start_w_toku or {}).get("plik")
        self._przerwij_start.clear()
        self._start_w_toku = {"plik": plik, "zrodlo": zrodlo, "krok": "przyjety", "zadanie": zadanie_id}
        threading.Thread(
            target=self._sciezka_startu, args=(plik, zrodlo, zadanie_id, slicer), name="d3d-start", daemon=True
        ).start()
        return None

    def _krok(self, opis):
        if self._start_w_toku is not None:
            self._start_w_toku["krok"] = opis
        self._logger.info("Start: %s", opis)
        self._wyslij_stan()

    def _czekaj(self, sekundy):
        if self._przerwij_start.wait(sekundy) or self._koniec.is_set():
            raise StartNieudany("start przerwany (wylaczenie zasilania lub zamkniecie OctoPrint)")

    def _sciezka_startu(self, plik, zrodlo, zadanie_id, slicer=None):
        nieudany = None
        try:
            self._sciezka_startu_kroki(plik, zrodlo)
        except StartNieudany as e:
            nieudany = (e.przyczyna, e.zdarzenie)
        except Exception as e:
            self._logger.exception("Nieoczekiwany blad sciezki startu")
            nieudany = ("blad wtyczki: %s" % e, "start_nieudany")
        else:
            if zadanie_id and self._dane is not None:
                self._dane.usun_zadanie(zadanie_id)
            if slicer:
                self._oznacz_ze_slicera(plik)  # przypadek 2: druk ruszyl -> po udanym druku do "wydrukowane"
        finally:
            self._start_w_toku = None
            self._start_lock.release()
            self._wyslij_stan()  # 1.2.2: koniec sciezki startu zmienia blokade stolu
        if nieudany is not None:
            przyczyna, zdarzenie = nieudany
            if slicer:
                # przypadek 4: start nieudany -> plik do kolejki, webhook jak w 1.1.0
                self._webhook(zdarzenie, plik, przyczyna)
                self._do_kolejki_ze_slicera(
                    plik, slicer, "Start nieudany – plik w kolejce", "start nieudany: %s – plik w kolejce" % przyczyna, "error"
                )
            else:
                self._start_nieudany(plik, zrodlo, zadanie_id, przyczyna, zdarzenie)
        self._wyslij_stan()

    def _sciezka_startu_kroki(self, plik, zrodlo):
        if not self._file_manager.file_exists("local", plik):
            raise StartNieudany("plik %s nie istnieje" % plik)
        if self._zajeta():
            raise StartNieudany("drukarka zajeta (%s)" % self._stan_drukarki())

        if not self._zasilanie:
            self._krok("wlaczanie zasilania")
            try:
                self._ustaw_przekaznik(True)
            except BladGpio as e:
                raise StartNieudany(str(e))
            czekanie = self._czekaj_po_wlaczeniu_s()
            self._krok("czekanie %d s po wlaczeniu" % czekanie)
            self._czekaj(czekanie)

        # polaczenie i czekanie na Operational (limit liczony od pierwszej proby polaczenia)
        limit_s = self._limit_operational_s()
        limit = time.monotonic() + limit_s
        ostatnia_proba = 0.0
        self._krok("laczenie i czekanie na Operational")
        while not self._printer.is_ready():
            if self._zajeta():
                raise StartNieudany("drukarka zajeta (%s)" % self._stan_drukarki())
            if self._printer.is_closed_or_error() and time.monotonic() - ostatnia_proba >= 5.0:
                ostatnia_proba = time.monotonic()
                try:
                    self._polacz()
                except Exception as e:
                    self._logger.warning("Proba polaczenia nieudana: %s", e)
            if time.monotonic() > limit:
                raise StartNieudany(
                    "drukarka nie osiagnela stanu Operational w %d s (stan: %s)"
                    % (limit_s, self._printer.get_state_string())
                )
            self._czekaj(0.25)

        self._krok("sprawdzanie filamentu")
        limit_czujnika = time.monotonic() + (CZUJNIK_ZGODNE_ODCZYTY + 2) * CZUJNIK_ODPYTYWANIE_S
        while self._filtr.stan == FILAMENT_NIEZNANY and time.monotonic() < limit_czujnika:
            self._czekaj(CZUJNIK_ODPYTYWANIE_S)
        if self._filtr.stan == FILAMENT_BRAK:
            raise StartNieudany("brak filamentu", "filament_brak_start")
        if self._filtr.stan != FILAMENT_JEST:
            raise StartNieudany("czujnik filamentu: %s" % self._filtr.stan, "filament_brak_start")

        if not self._file_manager.file_exists("local", plik):
            raise StartNieudany("plik %s nie istnieje" % plik)
        self._krok("wybor pliku i start")
        self._przypomnij_mesh_przy_starcie()
        job = self._file_manager.create_job("local", plik)
        self._wlasny_start_do = time.monotonic() + LIMIT_START_DRUKU_S + 10
        self._printer.set_job(job, print_after_select=True, tags=set(TAGI))
        limit_druku = time.monotonic() + LIMIT_START_DRUKU_S
        while self._stan_drukarki() not in STANY_ZAJETA:
            if time.monotonic() > limit_druku:
                self._wlasny_start_do = 0.0
                raise StartNieudany("drukarka nie rozpoczela druku (stan: %s)" % self._printer.get_state_string())
            self._czekaj(0.25)
        self._logger.info("Start udany: %s (%s)", plik, zrodlo)

    def _start_nieudany(self, plik, zrodlo, zadanie_id, przyczyna, zdarzenie):
        tytul = "Brak filamentu - druk nie rozpoczety" if zdarzenie == "filament_brak_start" else "Start nieudany"
        self._powiadom("error", tytul, "%s: %s" % (plik, przyczyna))
        self._webhook(zdarzenie, plik, przyczyna)
        if zadanie_id and self._dane is not None:
            z = self._dane.zadanie(zadanie_id)
            if z is not None:
                with self._dane.lock:
                    z["stan"] = ZADANIE_WSTRZYMANE
                    z["przyczyna"] = "start nieudany: %s" % przyczyna
                    self._dane.zapisz()

    # ------------------------------------------------------------------ czujnik (4)

    def _watek_czujnika(self):
        while not self._koniec.is_set():
            if self._gpio is not None:
                try:
                    poziom = self._gpio.czytaj_czujnik()
                except Exception as e:
                    if self._filtr.ostatni_poziom is not None:
                        self._logger.warning("Blad odczytu czujnika: %s", e)
                    poziom = None
                nowy = self._filtr.odczyt(poziom)
                if nowy is not None:
                    self._bezpiecznie(self._zmiana_filamentu, nowy)
            self._koniec.wait(CZUJNIK_ODPYTYWANIE_S)

    def _zmiana_filamentu(self, stan):
        self._logger.info("Czujnik filamentu: %s", stan)
        self._wyslij_stan()
        if stan == FILAMENT_JEST:
            self._ponowne_pauzy = 0
            self._ostrzezenie_po_wznowieniu_wyslane = False
            return
        if stan == FILAMENT_BLAD:
            self._powiadom("error", "Blad czujnika filamentu", "Odczyt pinu %d nieudany" % PIN_CZUJNIK)
            return
        if stan != FILAMENT_BRAK:
            return
        sid = self._stan_drukarki()
        if sid in STANY_PAUZA:
            # 4.4.2: w pauzie czujnik nie wywoluje kolejnej pauzy
            self._logger.info("Brak filamentu w pauzie (%s) - bez akcji", sid)
            return
        if sid in ("PRINTING", "STARTING"):
            self._akcja_brak_filamentu()

    def _akcja_brak_filamentu(self, ponowna=False):
        plik = self._plik_biezacy()
        if AKCJA_KONIEC_FILAMENTU == "M600":
            self._printer.commands("M600", tags=set(TAGI))
        else:
            self._printer.pause_print(tags=set(TAGI))
        tekst = "Druk wstrzymany. Zaladuj filament na drukarce (Load, Purge), potem wznow."
        if ponowna:
            tekst = "Po wznowieniu nadal brak filamentu - ponowna pauza. " + tekst
        self._powiadom("error", "Koniec filamentu", tekst)
        self._webhook("filament_brak_druk", plik, "ponowna pauza po wznowieniu" if ponowna else None)

    def _kontrola_po_wznowieniu_teraz(self):
        """4.4.3: po wznowieniu bez filamentu - najwyzej MAX_PONOWNYCH_PAUZ pauz, potem tylko okienko."""
        if self._stan_drukarki() != "PRINTING" or self._filtr.stan != FILAMENT_BRAK:
            return
        if self._ponowne_pauzy < MAX_PONOWNYCH_PAUZ:
            self._ponowne_pauzy += 1
            self._akcja_brak_filamentu(ponowna=True)
        elif not self._ostrzezenie_po_wznowieniu_wyslane:
            self._ostrzezenie_po_wznowieniu_wyslane = True
            self._powiadom(
                "error",
                "Brak filamentu - druk trwa",
                "Czujnik nadal pokazuje brak filamentu; kolejnej pauzy nie bedzie (ochrona przed petla). "
                "Sprawdz filament i czujnik.",
            )
            self._webhook("filament_brak_druk", self._plik_biezacy(), "druk trwa mimo braku filamentu (bez kolejnej pauzy)")

    def _plik_biezacy(self):
        try:
            job = self._printer.get_current_job() or {}
            return (job.get("file") or {}).get("path")
        except Exception:
            return None

    # ------------------------------------------------------------------ zegar: zadania, wylaczenie, kontrola

    def _watek_zegara(self):
        while not self._koniec.wait(ZEGAR_S):
            self._bezpiecznie(self._krok_zegara)

    def _krok_zegara(self):
        if self._kontrola_po_wznowieniu is not None and time.monotonic() >= self._kontrola_po_wznowieniu:
            self._kontrola_po_wznowieniu = None
            self._kontrola_po_wznowieniu_teraz()
        self._planuj_zadania()
        self._auto_wylaczenie()

    def _planuj_zadania(self):
        dane = self._dane
        if dane is None:
            return
        teraz = time.time()
        do_startu = None
        with dane.lock:
            for z in sorted(dane.zadania, key=lambda x: x["start"]):
                if z["stan"] != ZADANIE_UZBROJONE or z["start"] > teraz:
                    continue
                if not dane.potwierdzenie_wazne(z):
                    self._wstrzymaj(z, "po potwierdzeniu pustego stolu rozpoczal sie inny druk - potwierdz pusty stol")
                    continue
                if self._zajeta() or self._start_w_toku is not None:
                    self._wstrzymaj(z, "w chwili startu drukarka byla zajeta - potwierdz pusty stol")
                    continue
                if do_startu is None:
                    do_startu = z
        if do_startu is not None:
            with dane.lock:
                do_startu["stan"] = ZADANIE_W_TOKU
                do_startu["przyczyna"] = None
                dane.zapisz()
            blad = self.start_wspolny(do_startu["plik"], "zadanie", do_startu["id"])
            if blad:
                with dane.lock:
                    self._wstrzymaj(do_startu, blad)

    def _wstrzymaj(self, z, przyczyna):
        z["stan"] = ZADANIE_WSTRZYMANE
        z["przyczyna"] = przyczyna
        self._dane.zapisz()
        self._powiadom("notice", "Zadanie wstrzymane", "%s: %s" % (z["plik"], przyczyna))
        self._webhook("zadanie_wstrzymane", z["plik"], przyczyna)
        self._wyslij_stan()

    def _auto_wylaczenie(self):
        if not self._zasilanie or self._start_w_toku is not None:
            self._bezczynny_od = None
            return
        if self._zajeta():
            self._bezczynny_od = None
            return
        teraz = time.monotonic()
        if self._bezczynny_od is None:
            self._bezczynny_od = teraz
            return
        if teraz - self._bezczynny_od < self._bezczynnosc_s():
            return
        goraco = self._gorace_grzalki()
        if goraco:
            if not self._czeka_na_temperature_zalogowane:
                self._czeka_na_temperature_zalogowane = True
                self._logger.info("Automatyczne wylaczenie czeka na ostygniecie: %s", goraco)
            return
        blad = self.wylacz("automatycznie po bezczynnosci")
        if blad:
            self._logger.info("Automatyczne wylaczenie: %s", blad)
        else:
            self._powiadom("info", "Drukarka wylaczona", "Automatycznie po %d min bez druku." % self._czas("bezczynnosc_min"))

    def _gorace_grzalki(self):
        """Lista grzalek >= TEMP_WYLACZ_C. Brak polaczenia = brak odczytow = nic goracego."""
        try:
            temps = self._printer.get_current_temperatures() or {}
        except Exception:
            return []
        wynik = []
        for nazwa, t in temps.items():
            if not (nazwa.startswith("tool") or nazwa == "bed"):
                continue
            actual = (t or {}).get("actual")
            if actual is not None and actual >= TEMP_WYLACZ_C:
                wynik.append("%s %.0f C" % (nazwa, actual))
        return wynik

    # ------------------------------------------------------------------ mesh (6)

    def _przypomnij_mesh_przy_starcie(self):
        if self._dane is not None and self._dane.licznik_mesh >= MESH_PROG:
            self._powiadom(
                "notice",
                "Czas na mesh",
                "%d udanych wydrukow od ostatniego mesha (prog %d). Uruchom G29 P1 (Bed Visualizer)."
                % (self._dane.licznik_mesh, MESH_PROG),
            )

    def zeruj_mesh(self, przyczyna):
        if self._dane is None:
            return
        with self._dane.lock:
            self._dane.licznik_mesh = 0
            self._dane.mesh_webhook_wyslany = False
            self._dane.zapisz()
        self._logger.info("Licznik mesha wyzerowany (%s)", przyczyna)
        self._wyslij_stan()

    def hook_gcode_queuing(self, comm_instance, phase, cmd, cmd_type, gcode, *args, **kwargs):
        if gcode == "G29" and cmd and _G29_P1.match(cmd):
            threading.Thread(target=self._bezpiecznie, args=(self.zeruj_mesh, cmd.strip()), daemon=True).start()
        return None

    # ------------------------------------------------------------------ blokada standardowego startu bez filamentu (3.6, 4.4.1)

    def hook_before_request(self, *args, **kwargs):
        return [self._kontrola_zadania_startu]

    def hook_after_request(self, *args, **kwargs):
        return [self._po_zadaniu_uploadu]

    def _filament_ok(self):
        return self._filtr.stan == FILAMENT_JEST

    # ------------------------------------------------------------------ pliki ze slicera (1.2.0)

    def _slicer_z_zadania(self, request):
        """Nazwa klucza aplikacji (Orca/Cura), ktorym podpisano zadanie, albo None.

        OctoPrint 2.0.2 nie przekazuje nazwy aplikacji w zdarzeniach; bierzemy klucz API z zadania
        (naglowek X-Api-Key, "Authorization: Bearer" albo parametr apikey - jak OctoPrint) i szukamy go
        wsrod kluczy wtyczki Application Keys (kazdy klucz ma app_id = nazwa aplikacji).
        Logowanie przez strone WWW (sesja, bez klucza) i inne klucze -> None.
        """
        try:
            from octoprint.server.util import get_api_key

            klucz = get_api_key(request)
        except Exception:
            return None
        if not klucz:
            return None
        info = self._plugin_manager.get_plugin_info("appkeys")
        impl = getattr(info, "implementation", None) if info is not None else None
        pobierz = getattr(impl, "_all_api_keys", None)
        if pobierz is None:
            self._logger.warning("Wtyczka Application Keys niedostepna - nie rozpoznam slicera po kluczu")
            return None
        nazwy = {n.lower() for n in KLUCZE_SLICERA}
        for k in pobierz():
            app_id = getattr(k, "app_id", None) or ""
            wartosc = getattr(k, "api_key", None)
            if wartosc and app_id.lower() in nazwy and hmac.compare_digest(str(wartosc), str(klucz)):
                return app_id
        return None

    def _po_zadaniu_uploadu(self, response):
        """after_request: wynik uploadu ze slicera (sciezka, czy OctoPrint wystartowal druk)."""
        try:
            info = getattr(flask.g, "d3d_upload", None)
            if not info or response.status_code not in (200, 201):
                return response
            dane = response.get_json(silent=True) or {}
            plik = ((dane.get("files") or {}).get("local") or {}).get("path")
            if not plik:
                return response
            slicer = info.get("slicer")
            with self._zrodla_lock:
                # takze "nie slicer" (None) - zdarzenie Upload nie czeka wtedy niepotrzebnie
                self._zrodla_uploadu[plik] = (slicer, time.monotonic())
            if not slicer:
                return response
            if info.get("start_zablokowany"):
                # przypadek 4 (drukarka gotowa, brak filamentu / blad czujnika): webhook wyslany w before_request
                self._w_tle(
                    self._do_kolejki_ze_slicera, plik, slicer, "Start nieudany – plik w kolejce",
                    "start nieudany: %s – plik w kolejce" % info["start_zablokowany"], "error",
                )
            elif not info.get("print"):
                # przypadek 1: "Zaladuj" (upload bez startu), dowolny stan drukarki
                self._w_tle(
                    self._do_kolejki_ze_slicera, plik, slicer, "Dodany do kolejki",
                    "przesłany z %s bez startu" % slicer, "info",
                )
            elif dane.get("effectivePrint") is True:
                self._oznacz_ze_slicera(plik)  # przypadek 2: OctoPrint wystartowal sam
            # upload ze startem przy drukarce niegotowej -> zdarzenie Upload (_upload_ze_startem)
        except Exception:
            self._logger.exception("Blad obslugi uploadu ze slicera")
        return response

    def _w_tle(self, funkcja, *args):
        threading.Thread(target=self._bezpiecznie, args=(funkcja,) + args, daemon=True).start()

    def _slicer_dla_pliku(self, plik, czekaj_s=CZEKAJ_NA_ZRODLO_UPLOADU_S):
        """Czy upload pliku przyszedl ze slicera (after_request moze byc chwile po zdarzeniu Upload)."""
        koniec = time.monotonic() + czekaj_s
        while True:
            with self._zrodla_lock:
                teraz = time.monotonic()
                for p in [p for p, (_, t) in self._zrodla_uploadu.items() if teraz - t > 300]:
                    del self._zrodla_uploadu[p]
                wpis = self._zrodla_uploadu.get(plik)
            if wpis is not None:
                return wpis[0]  # nazwa slicera albo None (upload z innego zrodla)
            if time.monotonic() >= koniec:
                return None
            time.sleep(0.1)

    def _oznacz_ze_slicera(self, plik):
        """Druk ruszyl prosto ze slicera -> po UDANYM druku plik do "wydrukowane"."""
        if self._dane is None or not plik or plik.startswith(FOLDER_KOLEJKA + "/"):
            return
        with self._dane.lock:
            if plik not in self._dane.ze_slicera:
                self._dane.ze_slicera.append(plik)
                self._dane.ze_slicera = self._dane.ze_slicera[-MAX_POWIADOMIEN:]
                self._dane.zapisz()

    def _odznacz_ze_slicera(self, plik):
        if self._dane is None or not plik:
            return False
        with self._dane.lock:
            if plik in self._dane.ze_slicera:
                self._dane.ze_slicera.remove(plik)
                self._dane.zapisz()
                return True
        return False

    def _do_kolejki_ze_slicera(self, plik, slicer, tytul, tekst, poziom):
        """Przypadki 1, 3, 4: plik -> kolejka (kolizja nazwy -> dopisek daty), nic nie uzbrajane (5.3), trwale okienko."""
        time.sleep(0.5)  # upload konczy sie w OctoPrint (metadane, analiza w kolejce)
        cel = plik
        if not self._file_manager.file_exists("local", plik):
            self._logger.warning("Plik ze slicera %s juz nie istnieje - nie przenosze", plik)
        elif not plik.startswith(FOLDER_KOLEJKA + "/"):
            self._file_manager.add_folder("local", FOLDER_KOLEJKA, ignore_existing=True)
            cel = nazwa_bez_kolizji(self._file_manager, FOLDER_KOLEJKA, plik.split("/")[-1])
            self._file_manager.move_file("local", plik, cel)
            self._logger.info("Plik ze slicera (%s) do kolejki: %s -> %s", slicer, plik, cel)
        self._dodaj_powiadomienie(poziom, tytul, "%s: %s" % (cel, tekst), cel)
        return cel

    def _dodaj_powiadomienie(self, poziom, tytul, tekst, plik=None):
        """Okienko trwale do zamkniecia (widac je takze po pozniejszym otwarciu OctoPrint)."""
        log = self._logger.warning if poziom in ("error", "notice") else self._logger.info
        log("%s: %s", tytul, tekst)
        if self._dane is None:
            return
        with self._dane.lock:
            self._dane.powiadomienia.append(
                {"id": uuid.uuid4().hex[:8], "poziom": poziom, "tytul": tytul, "tekst": tekst, "plik": plik, "czas": time.time()}
            )
            self._dane.powiadomienia = self._dane.powiadomienia[-MAX_POWIADOMIEN:]
            self._dane.zapisz()
        self._wyslij_stan()

    def zamknij_powiadomienie(self, pid):
        if self._dane is None:
            return
        with self._dane.lock:
            przed = len(self._dane.powiadomienia)
            self._dane.powiadomienia = [p for p in self._dane.powiadomienia if p["id"] != pid]
            if len(self._dane.powiadomienia) != przed:
                self._dane.zapisz()
        self._wyslij_stan()

    def _kontrola_zadania_startu(self):
        request = flask.request
        if request.method != "POST":
            return None
        sciezka = request.path or ""

        if sciezka.endswith("/api/files/local"):
            # 1.2.0: zapamietaj, czy upload przyszedl ze slicera i czy prosi o start (dla after_request)
            flask.g.d3d_upload = {
                "slicer": self._slicer_z_zadania(request),
                "print": str(request.values.get("print", "")).lower() in ("true", "1", "yes"),
            }

        if sciezka.endswith("/api/settings"):
            # walidacja czasow po stronie serwera: bledna wartosc -> HTTP 400, nic nie zostaje zapisane
            dane = request.get_json(silent=True) or {}
            nasze = ((dane.get("plugins") or {}).get(self._identifier) or {}) if isinstance(dane, dict) else {}
            bledy = []
            for klucz in CZASY:
                if isinstance(nasze, dict) and klucz in nasze:
                    try:
                        sprawdz_czas(klucz, nasze[klucz])
                    except ValueError as e:
                        bledy.append(str(e))
            if bledy:
                return flask.make_response(flask.jsonify(error="D3D Drukarka: " + "; ".join(bledy)), 400)
            return None

        if self._filament_ok():
            return None
        przyczyna = "brak filamentu" if self._filtr.stan == FILAMENT_BRAK else "czujnik filamentu: %s" % self._filtr.stan

        if sciezka.endswith("/api/job"):
            dane = request.get_json(silent=True) or {}
            if dane.get("command") == "start":
                return self._odrzuc_start(None, przyczyna)
            return None

        m = re.search(r"/api/files/local/(.+)$", sciezka)
        if m:
            dane = request.get_json(silent=True) or {}
            if dane.get("command") == "select" and str(dane.get("print")).lower() in ("true", "1", "yes"):
                return self._odrzuc_start(m.group(1), przyczyna)
            return None

        if sciezka.endswith("/api/files/local"):
            wartosci = request.values
            if str(wartosci.get("print", "")).lower() not in ("true", "1", "yes"):
                return None
            if not self._printer.is_ready():
                # drukarka wylaczona/niepolaczona: OctoPrint i tak nie wystartuje,
                # zajmie sie tym zdarzenie Upload -> sciezka startu (tam sprawdzenie filamentu)
                return None
            # plik zapisujemy, ale bez startu
            from werkzeug.datastructures import MultiDict

            nowe = MultiDict(wartosci)
            nowe.poplist("print")
            request.values = nowe
            nazwa = wartosci.get("file.name") or wartosci.get("upload_name") or "?"
            self._webhook("filament_brak_start", nazwa, przyczyna)
            info = getattr(flask.g, "d3d_upload", None)
            if info and info.get("slicer"):
                info["start_zablokowany"] = przyczyna  # przypadek 4 - plik do kolejki w after_request
            else:
                self._powiadom("error", "Brak filamentu - druk nie rozpoczety", "%s zapisany bez startu: %s" % (nazwa, przyczyna))
        return None

    def _odrzuc_start(self, plik, przyczyna):
        self._powiadom("error", "Brak filamentu - druk nie rozpoczety", przyczyna)
        self._webhook("filament_brak_start", plik, przyczyna)
        return flask.make_response(flask.jsonify(error="D3D Drukarka: %s - start zablokowany" % przyczyna), 409)

    # ------------------------------------------------------------------ zdarzenia

    def on_event(self, event, payload):
        payload = payload or {}
        if event == Events.SHUTDOWN:
            self._zamykanie = True  # 1.2.1: zamykanie OctoPrint w trakcie druku = druk przerwany
        elif event in (Events.PRINT_DONE, Events.PRINT_FAILED, Events.PRINT_CANCELLED):
            self._skasuj_druk_w_toku(event)
        if event == Events.UPLOAD:
            self._po_uploadzie(payload)
        elif event == Events.PRINT_STARTED:
            self._po_starcie_druku(payload)
        elif event == Events.PRINT_DONE:
            self._po_udanym_druku(payload)
        elif event in (Events.PRINT_FAILED, Events.PRINT_CANCELLED):
            przyczyna = "anulowany" if event == Events.PRINT_CANCELLED else "nieudany: %s" % payload.get("reason", "")
            self._webhook("druk_anulowany", payload.get("path"), przyczyna)
            self._odznacz_ze_slicera(payload.get("path"))  # anulowany/nieudany - plik zostaje na miejscu
            self._bezczynny_od = None
        elif event == Events.PRINT_RESUMED:
            self._kontrola_po_wznowieniu = time.monotonic() + (CZUJNIK_ZGODNE_ODCZYTY + 2) * CZUJNIK_ODPYTYWANIE_S
        elif event == Events.CLIENT_OPENED:
            self._wyslij_stan()
        if event in (
            Events.PRINTER_STATE_CHANGED,
            Events.CONNECTED,
            Events.DISCONNECTED,
            Events.PRINT_PAUSED,
            Events.PRINT_RESUMED,
        ):
            self._wyslij_stan()

    def _po_uploadzie(self, payload):
        """3.4: upload z automatycznym startem przy wylaczonej / niepolaczonej drukarce."""
        if payload.get("target") != "local":
            return
        if str(payload.get("print")).lower() not in ("true", "1", "yes"):
            return  # 3.5: upload bez startu - zasilanie sie nie wlacza
        if payload.get("effective_print") in (True, "true"):
            return  # OctoPrint wystartowal sam (drukarka byla gotowa) - 3.6
        self._w_tle(self._upload_ze_startem, payload.get("path"))

    def _upload_ze_startem(self, plik):
        """Upload ze startem przy drukarce niegotowej (wylaczona / zajeta / trwa inny start)."""
        slicer = self._slicer_dla_pliku(plik)
        zajeta = self._printer.is_operational() and not self._printer.is_ready()
        przyczyna = None
        if zajeta:
            przyczyna = "drukarka zajęta (%s)" % self._printer.get_state_string()
        elif self._start_w_toku is not None:
            przyczyna = "trwa uruchamianie innego druku (%s)" % self._start_w_toku.get("plik")
        else:
            blad = self.start_wspolny(plik, "upload", slicer=slicer)
            if not blad:
                return  # sciezka startu: sukces -> przypadek 2, porazka -> przypadek 4
            przyczyna = "trwa uruchamianie innego druku (%s)" % blad
        # przypadek 3: drukarka zajeta albo trwa uruchamianie innego druku
        self._webhook("upload_bez_startu", plik, przyczyna)
        if slicer:
            self._do_kolejki_ze_slicera(plik, slicer, "Druk w toku – dodany do kolejki", przyczyna, "notice")
        else:
            # upload z innego zrodla (strona WWW, inny klucz) - bez przenoszenia, tylko informacja
            self._dodaj_powiadomienie("notice", "Plik zapisany bez startu", "%s: %s" % (plik, przyczyna), plik)

    def _skasuj_druk_w_toku(self, event):
        """1.2.1: druk zakonczony zdarzeniem OctoPrint -> znacznik "druk w toku" skasowany.

        Nie w trakcie zamykania OctoPrint: wtedy druk jest przerwany i znacznik ma przetrwac do startu.
        """
        if self._dane is None or self._zamykanie:
            return
        with self._dane.lock:
            if self._dane.druk_w_toku is None:
                return
            self._dane.druk_w_toku = None
            self._dane.zapisz()
        self._logger.info("Znacznik druku w toku skasowany (%s)", event)
        self._wyslij_stan()  # 1.2.2: interfejs odblokowuje potwierdzenie stolu

    def _po_starcie_druku(self, payload):
        if self._dane is not None:
            with self._dane.lock:
                teraz = time.time()
                self._dane.ostatni_start_druku = teraz
                # 1.2.1: znacznik "druk w toku" - w tym samym zapisie co czas startu
                self._dane.druk_w_toku = {"plik": payload.get("path"), "start": teraz, "origin": payload.get("origin")}
                self._dane.zapisz()
        self._bezczynny_od = None
        self._ponowne_pauzy = 0
        self._ostrzezenie_po_wznowieniu_wyslane = False
        plik = payload.get("path")
        wlasny = time.monotonic() < self._wlasny_start_do
        self._wlasny_start_do = 0.0
        # zabezpieczenie: start spoza API i spoza wtyczki (np. inna wtyczka) przy braku filamentu
        if not wlasny and self._filtr.stan in (FILAMENT_BRAK, FILAMENT_BLAD):
            self._logger.warning("Druk wystartowal mimo braku filamentu (%s) - anuluje", self._filtr.stan)
            self._printer.cancel_print(tags=set(TAGI))
            self._odrzuc_start(plik, "brak filamentu" if self._filtr.stan == FILAMENT_BRAK else "blad czujnika")
            return
        if not wlasny:
            self._przypomnij_mesh_przy_starcie()
        self._webhook("druk_rozpoczety", plik)
        self._wyslij_stan()

    def _po_udanym_druku(self, payload):
        plik = payload.get("path") or ""
        origin = payload.get("origin")
        self._bezczynny_od = None
        if self._dane is not None:
            with self._dane.lock:
                self._dane.licznik_mesh += 1
                wyslij = self._dane.licznik_mesh >= MESH_PROG and not self._dane.mesh_webhook_wyslany
                if wyslij:
                    self._dane.mesh_webhook_wyslany = True
                self._dane.zapisz()
            if wyslij:
                self._webhook("mesh_przypomnienie", None, "%d wydrukow od ostatniego mesha" % self._dane.licznik_mesh)
        self._webhook("druk_zakonczony", plik)
        ze_slicera = self._odznacz_ze_slicera(plik)
        if origin == "local" and (plik.startswith(FOLDER_KOLEJKA + "/") or ze_slicera):
            # z kolejki (5.1) albo wydrukowany prosto ze slicera (1.2.0) -> "wydrukowane"
            threading.Thread(target=self._bezpiecznie, args=(self._przenies_do_wydrukowanych, plik), daemon=True).start()
        self._wyslij_stan()

    def _przenies_do_wydrukowanych(self, plik):
        # plik zostaje wybrany po druku - odznacz, potem przenies (5.1)
        for _ in range(20):
            if not self._zajeta():
                break
            time.sleep(0.5)
        try:
            if self._printer.is_ready():
                self._printer.set_job(None)
        except Exception:
            self._logger.exception("Nie mozna odznaczyc pliku")
        self._file_manager.add_folder("local", FOLDER_WYDRUKOWANE, ignore_existing=True)
        cel = nazwa_bez_kolizji(self._file_manager, FOLDER_WYDRUKOWANE, plik.split("/")[-1])
        self._file_manager.move_file("local", plik, cel)
        self._logger.info("Wydrukowany plik przeniesiony: %s -> %s", plik, cel)
        self._wyslij_stan()

    # ------------------------------------------------------------------ kolejka (5)

    def _lista_kolejki(self):
        wynik = []
        try:
            wpisy = self._file_manager.list_storage_entries(
                "local", path=FOLDER_KOLEJKA, recursive=False
            ).get("local", {})
        except Exception:
            self._logger.exception("Nie mozna odczytac folderu kolejki")
            return wynik
        for nazwa, w in wpisy.items():
            if getattr(w, "entry_type", None) != "machinecode":
                continue
            sciezka = w.path or "%s/%s" % (FOLDER_KOLEJKA, nazwa)
            analiza = w.metadata.analysis if w.metadata is not None else None
            filament_mm = 0.0
            czas = None
            if analiza is not None:
                for narzedzie in (analiza.filament or {}).values():
                    filament_mm += float(narzedzie.length or 0.0)
                czas = float(analiza.estimatedPrintTime) if analiza.estimatedPrintTime else None
            dodano_ts = w.date.timestamp() if w.date is not None else None
            miniatura = None
            if w.thumbnails:
                # natywne miniatury OctoPrint (wzgledny adres jak w /api/files)
                miniatura = "downloads/thumbs/local/%s" % sciezka
            wynik.append(
                {
                    "plik": sciezka,
                    "nazwa": w.display or nazwa,
                    "czas_s": czas,
                    "filament_m": round(filament_mm / 1000.0, 2) if filament_mm else None,
                    "dodano": czas_tekst(dodano_ts),
                    "dodano_ts": dodano_ts,
                    "miniatura": miniatura,
                }
            )
        wynik.sort(key=lambda x: x.get("dodano_ts") or 0)
        return wynik

    def _czas_druku(self, sciezka):
        """Przewidywany czas druku (s) z analizy OctoPrint; PrintTimeGenius nadpisuje to samo pole."""
        try:
            meta = self._file_manager.get_metadata("local", sciezka) or {}
        except Exception:
            meta = {}
        if hasattr(meta, "model_dump"):
            meta = meta.model_dump()
        analiza = meta.get("analysis") or {}
        czas = analiza.get("estimatedPrintTime")
        return float(czas) if czas else None

    def _plik_kolejki(self, plik):
        if not plik:
            raise ValueError("brak nazwy pliku")
        plik = str(plik).strip("/")
        if "/" not in plik:
            plik = FOLDER_KOLEJKA + "/" + plik
        if ".." in plik.split("/"):
            raise ValueError("niedozwolona sciezka")
        if not self._file_manager.file_exists("local", plik):
            raise ValueError("plik %s nie istnieje" % plik)
        return plik

    def _sprawdz_stol_wolny(self):
        blokada = self._blokada_stolu()
        if blokada:
            self._logger.info("Potwierdzenie stolu odrzucone: %s", blokada)
            raise StolZajety(blokada)

    def uzbroj(self, plik, tryb, czas, potwierdzony):
        self._sprawdz_stol_wolny()  # 1.2.2
        if potwierdzony is not True:
            raise ValueError("wymagane stol_pusty_potwierdzony: true")
        plik = self._plik_kolejki(plik)
        teraz = time.time()
        koniec = None
        if tryb == "teraz":
            start = teraz
        elif tryb == "start_o":
            start = czas_z_tekstu(czas)
        elif tryb == "koniec_o":
            koniec = czas_z_tekstu(czas)
            trwanie = self._czas_druku(plik)
            if not trwanie:
                raise ValueError("brak przewidywanego czasu druku (analiza OctoPrint niegotowa)")
            start = koniec - trwanie
        else:
            raise ValueError("tryb musi byc: teraz, start_o albo koniec_o")
        if start < teraz - 60:
            raise ValueError("czas startu %s juz minal" % czas_tekst(start))
        z = self._dane.nowe_zadanie(plik, max(start, teraz), tryb, teraz=teraz, koniec_ts=koniec)
        self._logger.info("Uzbrojono zadanie %s: %s, start %s", z["id"], plik, czas_tekst(z["start"]))
        self._webhook("zadanie_uzbrojone", plik, "start %s" % czas_tekst(z["start"]))
        self._wyslij_stan()
        return z

    def potwierdz(self, zid, czas, potwierdzony):
        self._sprawdz_stol_wolny()  # 1.2.2
        if potwierdzony is not True:
            raise ValueError("wymagane stol_pusty_potwierdzony: true")
        z = self._dane.zadanie(zid)
        if z is None:
            raise ValueError("nie ma zadania %s" % zid)
        if z["stan"] == ZADANIE_W_TOKU:
            raise ValueError("zadanie jest w trakcie startu")
        teraz = time.time()
        start = teraz if not czas else czas_z_tekstu(czas)
        if start < teraz - 60:
            raise ValueError("czas startu %s juz minal" % czas_tekst(start))
        with self._dane.lock:
            z["potwierdzenie"] = teraz
            z["start"] = max(start, teraz)
            z["tryb"] = "teraz" if not czas else "start_o"
            z["stan"] = ZADANIE_UZBROJONE
            z["przyczyna"] = None
            self._dane.zapisz()
        self._webhook("zadanie_uzbrojone", z["plik"], "start %s" % czas_tekst(z["start"]))
        self._wyslij_stan()
        return z

    def anuluj(self, zid):
        z = self._dane.zadanie(zid)
        if z is None:
            raise ValueError("nie ma zadania %s" % zid)
        if z["stan"] == ZADANIE_W_TOKU:
            raise ValueError("zadanie jest w trakcie startu - wylacz zasilanie albo poczekaj")
        self._dane.usun_zadanie(zid)
        self._wyslij_stan()

    def usun_z_kolejki(self, plik):
        plik = self._plik_kolejki(plik)
        if not plik.startswith(FOLDER_KOLEJKA + "/"):
            raise ValueError("plik nie jest w kolejce")
        cel = plik.split("/")[-1]
        if self._file_manager.file_exists("local", cel):
            raise ValueError("w glownym folderze jest juz plik %s" % cel)
        self._file_manager.move_file("local", plik, cel)
        self._wyslij_stan()

    # ------------------------------------------------------------------ API (8)

    def is_api_protected(self):
        return True

    def get_api_commands(self):
        return {
            "wlacz": [],
            "wylacz": [],
            "start_teraz": ["plik"],
            "uzbroj": ["plik", "tryb", "stol_pusty_potwierdzony"],
            "potwierdz": ["id", "stol_pusty_potwierdzony"],
            "anuluj": ["id"],
            "usun_z_kolejki": ["plik"],
            "zeruj_mesh": [],
            "test_czujnika": [],
            "zamknij_powiadomienie": ["id"],
        }

    def on_api_get(self, request):
        if not Permissions.STATUS.can():
            return flask.abort(403)
        if request.values.get("zdjecie"):
            return self._zdjecie()
        stan = self._stan()
        stan["kolejka"] = self._lista_kolejki()
        return flask.jsonify(stan)

    def _zdjecie(self):
        if not Permissions.WEBCAM.can():
            return flask.abort(403)
        try:
            from octoprint.webcams import get_snapshot_webcam

            kamera = get_snapshot_webcam()
            if kamera is None:
                return flask.make_response("brak kamery ze zdjeciami", 404)
            dane = b"".join(kamera.providerPlugin.take_webcam_snapshot(kamera.config.name))
        except Exception as e:
            self._logger.warning("Zdjecie z kamery nieudane: %s", e)
            return flask.make_response("zdjecie nieudane", 502)
        odp = flask.make_response(dane)
        odp.headers["Content-Type"] = "image/jpeg"
        odp.headers["Cache-Control"] = "no-store"
        return odp

    def on_api_command(self, command, data):
        uprawnienia = {
            "wlacz": Permissions.CONTROL,
            "wylacz": Permissions.CONTROL,
            "start_teraz": Permissions.PRINT,
            "uzbroj": Permissions.PRINT,
            "potwierdz": Permissions.PRINT,
            "anuluj": Permissions.PRINT,
            "usun_z_kolejki": Permissions.FILES_UPLOAD,
            "zeruj_mesh": Permissions.CONTROL,
            "test_czujnika": Permissions.CONTROL,
            "zamknij_powiadomienie": Permissions.STATUS,
        }
        if command in uprawnienia and not uprawnienia[command].can():
            return flask.abort(403)
        try:
            if command == "wlacz":
                self.wlacz()
                return flask.jsonify(ok=True, zasilanie=self._zasilanie)
            if command == "wylacz":
                blad = self.wylacz("API/przycisk")
                if blad:
                    return flask.make_response(flask.jsonify(error=blad), 409)
                return flask.jsonify(ok=True, zasilanie=self._zasilanie)
            if command == "start_teraz":
                plik = self._plik_kolejki(data.get("plik"))
                blad = self.start_wspolny(plik, "kolejka")
                if blad:
                    return flask.make_response(flask.jsonify(error=blad), 409)
                return flask.jsonify(ok=True)
            if command == "uzbroj":
                z = self.uzbroj(data.get("plik"), data.get("tryb"), data.get("czas"), data.get("stol_pusty_potwierdzony"))
                return flask.jsonify(ok=True, zadanie=z, start=czas_tekst(z["start"]))
            if command == "potwierdz":
                z = self.potwierdz(data.get("id"), data.get("czas"), data.get("stol_pusty_potwierdzony"))
                return flask.jsonify(ok=True, zadanie=z, start=czas_tekst(z["start"]))
            if command == "anuluj":
                self.anuluj(data.get("id"))
                return flask.jsonify(ok=True)
            if command == "usun_z_kolejki":
                self.usun_z_kolejki(data.get("plik"))
                return flask.jsonify(ok=True)
            if command == "zamknij_powiadomienie":
                self.zamknij_powiadomienie(data.get("id"))
                return flask.jsonify(ok=True)
            if command == "zeruj_mesh":
                self.zeruj_mesh("przycisk w ustawieniach")
                return flask.jsonify(ok=True)
            if command == "test_czujnika":
                poziom = None
                blad = None
                try:
                    if self._gpio is None:
                        raise BladGpio(self._blad_gpio or "GPIO niedostepne")
                    poziom = self._gpio.czytaj_czujnik()
                except Exception as e:
                    blad = str(e)
                return flask.jsonify(
                    ok=blad is None,
                    pin=PIN_CZUJNIK,
                    poziom=("lo" if poziom == 0 else "hi") if poziom is not None else None,
                    filament=self._filtr.stan,
                    gpio=self._gpio.nazwa if self._gpio else None,
                    blad=blad,
                )
        except StolZajety as e:
            return flask.make_response(flask.jsonify(error=str(e)), 409)
        except ValueError as e:
            return flask.make_response(flask.jsonify(error=str(e)), 400)
        except BladGpio as e:
            return flask.make_response(flask.jsonify(error=str(e)), 500)
        return flask.make_response(flask.jsonify(error="nieznana komenda"), 400)

    # ------------------------------------------------------------------ Software Update (od 1.2.3)

    def get_update_information(self):
        """Hook octoprint.plugin.softwareupdate.check_config: nowe wersje z GitHub Releases.

        github_release czyta /releases (nie same tagi); {target_version} = nazwa tagu (np. v1.2.3).
        Paczka d3d_drukarka.zip jest załącznikiem Release tworzonym przez GitHub Actions
        (.github/workflows/wydanie.yml). Repo publiczne - bez tokenu.
        """
        return {
            "d3d_drukarka": {
                "displayName": __plugin_name__,
                "displayVersion": self._plugin_version,
                "type": "github_release",
                "user": "gzeszu",
                "repo": "octoprint-d3d-drukarka",
                "current": self._plugin_version,
                "pip": "https://github.com/gzeszu/octoprint-d3d-drukarka/releases/download/{target_version}/d3d_drukarka.zip",
            }
        }


__plugin_name__ = "D3D Drukarka"
__plugin_pythoncompat__ = ">=3.9,<4"


def __plugin_load__():
    global __plugin_implementation__
    __plugin_implementation__ = D3dDrukarkaPlugin()

    global __plugin_hooks__
    __plugin_hooks__ = {
        "octoprint.comm.protocol.gcode.queuing": __plugin_implementation__.hook_gcode_queuing,
        "octoprint.server.api.before_request": __plugin_implementation__.hook_before_request,
        "octoprint.server.api.after_request": __plugin_implementation__.hook_after_request,
        "octoprint.plugin.softwareupdate.check_config": __plugin_implementation__.get_update_information,
    }
