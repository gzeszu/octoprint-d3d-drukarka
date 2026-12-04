# -*- coding: utf-8 -*-
"""Dostep do GPIO: lgpio na Raspberry Pi albo symulacja (testy na komputerze bez GPIO).

Przekaznik i czujnik obsluguje jedna klasa, zeby po wylaczeniu starych wtyczek
RPi.GPIO nie bylo juz uzywane (specyfikacja 12).
"""

import os
import re
import subprocess
import threading


class BladGpio(Exception):
    pass


def _odczyt_pinctrl(pin):
    """Zwraca (kierunek, poziom) pinu z `pinctrl get <pin>`, np. ("op", "lo"), albo None.

    Uzywane tylko przy starcie wtyczki, zeby nie przelaczyc przekaznika, jesli
    zasilanie bylo wlaczone (np. restart OctoPrint w trakcie druku).
    """
    try:
        wynik = subprocess.run(
            ["pinctrl", "get", str(pin)],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    tekst = wynik.stdout.strip()
    # przyklad: "4: op dl pn | lo // GPIO4 = output"
    m = re.match(r"^\s*%d:\s+(\w+).*\|\s*(hi|lo)\b" % pin, tekst)
    if not m:
        return None
    return m.group(1), m.group(2)


class GpioLgpio:
    """Prawdziwe GPIO przez bibliotekę lgpio (/dev/gpiochipN)."""

    nazwa = "lgpio"

    def __init__(self, pin_przekaznik, przekaznik_aktywny_niski, pin_czujnik, folder_roboczy, logger):
        # lgpio tworzy pliki pomocnicze w katalogu biezacym albo w LG_WD
        os.environ.setdefault("LG_WD", folder_roboczy)
        import lgpio  # noqa: import tutaj, zeby wtyczka ladowala sie bez lgpio (symulacja)

        self._lg = lgpio
        self._logger = logger
        self._pin_przekaznik = pin_przekaznik
        self._aktywny_niski = przekaznik_aktywny_niski
        self._pin_czujnik = pin_czujnik
        self._lock = threading.Lock()
        self._h = self._otworz_chip()

        # czujnik: wejscie z podciagnieciem do 3,3 V
        self._sprawdz(lgpio.gpio_claim_input(self._h, pin_czujnik, lgpio.SET_PULL_UP), "czujnik")

        # przekaznik: zachowaj biezacy stan, jesli da sie go odczytac
        self.wlaczony_na_starcie = False
        odczyt = _odczyt_pinctrl(pin_przekaznik)
        if odczyt and odczyt[0] == "op":
            poziom_wl = "lo" if przekaznik_aktywny_niski else "hi"
            self.wlaczony_na_starcie = odczyt[1] == poziom_wl
        poziom = self._poziom(self.wlaczony_na_starcie)
        self._sprawdz(lgpio.gpio_claim_output(self._h, pin_przekaznik, poziom), "przekaznik")
        logger.info(
            "GPIO (lgpio): przekaznik BCM %d (%s), czujnik BCM %d; zasilanie na starcie: %s",
            pin_przekaznik,
            "aktywny niski" if przekaznik_aktywny_niski else "aktywny wysoki",
            pin_czujnik,
            "wlaczone" if self.wlaczony_na_starcie else "wylaczone",
        )

    def _otworz_chip(self):
        lg = self._lg
        # Pi 3 na jadrze 6.6: gpiochip0 = pinctrl-bcm2835; szukamy na wszelki wypadek po etykiecie
        for nr in range(0, 6):
            try:
                h = lg.gpiochip_open(nr)
            except Exception:
                continue
            try:
                info = lg.gpio_get_chip_info(h)
                etykieta = str(info[3]) if len(info) > 3 else ""
            except Exception:
                etykieta = ""
            if "pinctrl-bcm" in etykieta or "pinctrl-rp1" in etykieta:
                return h
            lg.gpiochip_close(h)
        try:
            return lg.gpiochip_open(0)
        except Exception as e:
            raise BladGpio("nie mozna otworzyc /dev/gpiochip0: %s" % e)

    def _sprawdz(self, wynik, co):
        if isinstance(wynik, int) and wynik < 0:
            raise BladGpio("%s: %s" % (co, self._lg.error_text(wynik)))

    def _poziom(self, wlaczony):
        if self._aktywny_niski:
            return 0 if wlaczony else 1
        return 1 if wlaczony else 0

    def ustaw_przekaznik(self, wlaczony):
        with self._lock:
            self._sprawdz(self._lg.gpio_write(self._h, self._pin_przekaznik, self._poziom(wlaczony)), "przekaznik")

    def czytaj_czujnik(self):
        """Poziom pinu czujnika: 0 (niski) albo 1 (wysoki)."""
        with self._lock:
            w = self._lg.gpio_read(self._h, self._pin_czujnik)
        if w < 0:
            raise BladGpio("czujnik: %s" % self._lg.error_text(w))
        return int(w)

    def zamknij(self):
        # przekaznika NIE zwalniamy do stanu wylaczonego: po zamknieciu OctoPrint
        # stan wyjscia zostaje taki, jaki byl (drukarka nie gasnie przy restarcie)
        try:
            self._lg.gpio_free(self._h, self._pin_czujnik)
        except Exception:
            pass
        try:
            self._lg.gpiochip_close(self._h)
        except Exception:
            pass


class GpioSymulacja:
    """Symulacja GPIO na plikach (tylko testy na claude-server).

    <folder>/czujnik    - poziom pinu czujnika "0" (filament jest) albo "1" (brak); "blad" = blad odczytu
    <folder>/przekaznik - zapisywany fizyczny poziom wyjscia przekaznika ("0"/"1")
    """

    nazwa = "symulacja"

    def __init__(self, pin_przekaznik, przekaznik_aktywny_niski, pin_czujnik, folder_roboczy, logger):
        self._folder = os.path.join(folder_roboczy, "symulacja")
        os.makedirs(self._folder, exist_ok=True)
        self._aktywny_niski = przekaznik_aktywny_niski
        self._plik_czujnik = os.path.join(self._folder, "czujnik")
        self._plik_przekaznik = os.path.join(self._folder, "przekaznik")
        if not os.path.exists(self._plik_czujnik):
            with open(self._plik_czujnik, "w") as f:
                f.write("0")
        self.wlaczony_na_starcie = False
        if os.path.exists(self._plik_przekaznik):
            with open(self._plik_przekaznik) as f:
                poziom = f.read().strip()
            self.wlaczony_na_starcie = poziom == ("0" if przekaznik_aktywny_niski else "1")
        self.ustaw_przekaznik(self.wlaczony_na_starcie)
        logger.warning("GPIO: SYMULACJA (folder %s) - tylko do testow, nie na drukarce", self._folder)

    def ustaw_przekaznik(self, wlaczony):
        if self._aktywny_niski:
            poziom = "0" if wlaczony else "1"
        else:
            poziom = "1" if wlaczony else "0"
        with open(self._plik_przekaznik, "w") as f:
            f.write(poziom)

    def czytaj_czujnik(self):
        try:
            with open(self._plik_czujnik) as f:
                t = f.read().strip()
        except OSError as e:
            raise BladGpio(str(e))
        if t not in ("0", "1"):
            raise BladGpio("symulowany blad czujnika")
        return int(t)

    def zamknij(self):
        pass
