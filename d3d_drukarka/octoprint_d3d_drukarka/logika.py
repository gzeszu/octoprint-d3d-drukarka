# -*- coding: utf-8 -*-
"""Logika bez zaleznosci od OctoPrint: filtr czujnika, zapis danych, zadania kolejki."""

import json
import os
import threading
import time
import uuid
from datetime import datetime


# ---------------------------------------------------------------- czujnik

FILAMENT_JEST = "jest"
FILAMENT_BRAK = "brak"
FILAMENT_BLAD = "blad"
FILAMENT_NIEZNANY = "nieznany"


class FiltrCzujnika:
    """Zmiana stanu uznana dopiero po N kolejnych zgodnych odczytach (filtr zaklocen).

    Odczyt: poziom pinu (0/1) albo None (blad odczytu).
    `poziom_jest` - poziom oznaczajacy obecnosc filamentu (u nas 0: styk zwarty do masy).
    """

    def __init__(self, zgodne_odczyty, poziom_jest=0):
        self._n = zgodne_odczyty
        self._poziom_jest = poziom_jest
        self.stan = FILAMENT_NIEZNANY
        self.ostatni_poziom = None
        self._kandydat = None
        self._licznik = 0

    def odczyt(self, poziom):
        """Podaj surowy odczyt. Zwraca nowy stan, jesli sie zmienil, inaczej None."""
        self.ostatni_poziom = poziom
        if poziom is None:
            nowy = FILAMENT_BLAD
        else:
            nowy = FILAMENT_JEST if poziom == self._poziom_jest else FILAMENT_BRAK
        if nowy == self._kandydat:
            self._licznik += 1
        else:
            self._kandydat = nowy
            self._licznik = 1
        if self._licznik >= self._n and nowy != self.stan:
            self.stan = nowy
            return nowy
        return None


# ---------------------------------------------------------------- dane wtyczki

ZADANIE_UZBROJONE = "uzbrojone"
ZADANIE_WSTRZYMANE = "wstrzymane"
ZADANIE_W_TOKU = "w_toku"


class Dane:
    """Trwale dane wtyczki w jej folderze danych (trafia do kopii Backup & Restore).

    licznik_mesh, mesh_webhook_wyslany, ostatni_start_druku (epoch), zadania (lista dict),
    powiadomienia (od 1.2.0: okienka trwale do zamkniecia - dict id/poziom/tytul/tekst/plik/czas),
    ze_slicera (od 1.2.0: pliki w glownym folderze wystartowane prosto ze slicera - po udanym druku
    trafiaja do "wydrukowane"), druk_w_toku (od 1.2.1: dict plik/start/origin zapisany przy
    PRINT_STARTED, kasowany przy PRINT_DONE/FAILED/CANCELLED; obecny przy starcie wtyczki = druk
    przerwany bez zdarzenia konca). Pole bez_startu z 1.1.0 jest pomijane.
    """

    def __init__(self, folder):
        self._plik = os.path.join(folder, "dane.json")
        self._lock = threading.RLock()
        self.licznik_mesh = 0
        self.mesh_webhook_wyslany = False
        self.ostatni_start_druku = 0.0
        self.zadania = []
        self.powiadomienia = []
        self.ze_slicera = []
        self.druk_w_toku = None
        self.wczytaj()

    @property
    def lock(self):
        return self._lock

    def wczytaj(self):
        with self._lock:
            if not os.path.exists(self._plik):
                return
            with open(self._plik, encoding="utf-8") as f:
                d = json.load(f)
            self.licznik_mesh = int(d.get("licznik_mesh", 0))
            self.mesh_webhook_wyslany = bool(d.get("mesh_webhook_wyslany", False))
            self.ostatni_start_druku = float(d.get("ostatni_start_druku", 0.0))
            self.zadania = list(d.get("zadania", []))
            self.powiadomienia = list(d.get("powiadomienia", []))  # brak w danych z 1.0.0/1.1.0 -> pusta lista
            self.ze_slicera = list(d.get("ze_slicera", []))
            w = d.get("druk_w_toku")  # brak w danych sprzed 1.2.1 -> None
            self.druk_w_toku = dict(w) if isinstance(w, dict) else None

    def zapisz(self):
        with self._lock:
            d = {
                "wersja": 4,
                "licznik_mesh": self.licznik_mesh,
                "mesh_webhook_wyslany": self.mesh_webhook_wyslany,
                "ostatni_start_druku": self.ostatni_start_druku,
                "zadania": self.zadania,
                "powiadomienia": self.powiadomienia,
                "ze_slicera": self.ze_slicera,
                "druk_w_toku": self.druk_w_toku,
            }
            tmp = self._plik + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(d, f, ensure_ascii=False, indent=1)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, self._plik)
            # 1.2.1: utrwal tez zmiane nazwy w katalogu - przy zaniku pradu zaraz po starcie druku
            # nowy dane.json (znacznik "druk w toku") nie moze zniknac razem z buforem systemu plikow
            try:
                fd = os.open(os.path.dirname(self._plik), os.O_RDONLY)
                try:
                    os.fsync(fd)
                finally:
                    os.close(fd)
            except OSError:
                pass

    # -- zadania

    def nowe_zadanie(self, plik, start_ts, tryb, teraz=None, koniec_ts=None):
        teraz = time.time() if teraz is None else teraz
        z = {
            "id": uuid.uuid4().hex[:8],
            "plik": plik,
            "tryb": tryb,
            "start": float(start_ts),
            "koniec": float(koniec_ts) if koniec_ts is not None else None,
            "potwierdzenie": teraz,
            "stan": ZADANIE_UZBROJONE,
            "przyczyna": None,
            "utworzone": teraz,
        }
        with self._lock:
            self.zadania.append(z)
            self.zapisz()
        return z

    def zadanie(self, zid):
        with self._lock:
            for z in self.zadania:
                if z["id"] == zid:
                    return z
        return None

    def usun_zadanie(self, zid):
        with self._lock:
            n = len(self.zadania)
            self.zadania = [z for z in self.zadania if z["id"] != zid]
            if len(self.zadania) != n:
                self.zapisz()
                return True
        return False

    def potwierdzenie_wazne(self, z):
        """Regula pustego stolu: wazne, dopoki po potwierdzeniu nie rozpoczal sie zaden druk."""
        return float(z["potwierdzenie"]) > float(self.ostatni_start_druku)

    def po_restarcie(self, teraz=None):
        """Zadania z minionym czasem albo przerwane w trakcie startu -> wstrzymane (nie startuja same)."""
        teraz = time.time() if teraz is None else teraz
        zmienione = []
        with self._lock:
            for z in self.zadania:
                if z["stan"] == ZADANIE_W_TOKU:
                    z["stan"] = ZADANIE_WSTRZYMANE
                    z["przyczyna"] = "start przerwany restartem OctoPrint - potwierdz pusty stol"
                    zmienione.append(z)
                elif z["stan"] == ZADANIE_UZBROJONE and float(z["start"]) <= teraz:
                    z["stan"] = ZADANIE_WSTRZYMANE
                    z["przyczyna"] = "czas startu minal podczas restartu OctoPrint - potwierdz pusty stol"
                    zmienione.append(z)
            if zmienione:
                self.zapisz()
        return zmienione

    def po_przerwanym_druku(self, przyczyna):
        """1.2.1: znacznik "druk w toku" przy starcie wtyczki -> druk przerwany bez zdarzenia konca.

        Wszystkie zadania uzbrojone (takze z przyszlym czasem) i przerwane w trakcie startu ->
        wstrzymane (wymagaja ponownego potwierdzenia stolu); plik przerwanego druku traci znacznik
        "ze slicera" (plik zostaje na miejscu); znacznik "druk w toku" skasowany.
        Zwraca (opis przerwanego druku, lista wstrzymanych zadan) albo (None, []), gdy znacznika brak.
        """
        with self._lock:
            druk = self.druk_w_toku
            if not druk:
                return None, []
            zmienione = []
            for z in self.zadania:
                if z["stan"] in (ZADANIE_UZBROJONE, ZADANIE_W_TOKU):
                    z["stan"] = ZADANIE_WSTRZYMANE
                    z["przyczyna"] = przyczyna
                    zmienione.append(z)
            plik = druk.get("plik")
            if plik in self.ze_slicera:
                self.ze_slicera.remove(plik)
            self.druk_w_toku = None
            self.zapisz()
        return dict(druk), zmienione


def czas_z_tekstu(tekst):
    """ISO 8601 -> epoch. Bez strefy = czas lokalny Pi (Europe/Warsaw)."""
    if isinstance(tekst, (int, float)):
        return float(tekst)
    t = str(tekst).strip()
    if t.endswith("Z"):
        t = t[:-1] + "+00:00"
    return datetime.fromisoformat(t).timestamp()


def czas_tekst(ts):
    if ts is None:
        return None
    return datetime.fromtimestamp(float(ts)).astimezone().isoformat(timespec="seconds")
