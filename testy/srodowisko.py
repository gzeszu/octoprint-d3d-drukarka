# -*- coding: utf-8 -*-
"""Ścieżki środowiska testowego (CLAUDE.md v9, sekcja „Środowisko testowe”) - wspólne dla skryptów w testy/.

Zmienne środowiskowe (wartości domyślne w nawiasach):
  D3D_VENV     venv z OctoPrintem      (~/AI/test/srodowisko/octoprint-2.0.2/venv)
  D3D_WZORZEC  wzorzec testowego OctoPrinta - tylko kopiowany, nigdy zmieniany
               (~/AI/test/srodowisko/octoprint-2.0.2/octoprint-test-wzor)
  D3D_ZLECENIE ID zlecenia -> wyniki w ~/AI/test/zlecenia/<ID>/
  D3D_WYNIKI   albo wprost katalog wyników (ma pierwszeństwo przed D3D_ZLECENIE)
Jedno z D3D_ZLECENIE / D3D_WYNIKI jest wymagane - wyniki, logi, zrzuty i kopia robocza OctoPrinta
nie trafiają do repo. W katalogu wyników:
  octoprint-test/  kopia robocza wzorca (tworzona przy pierwszym użyciu, potem używana dalej)
  testy/           wyniki JSON, zrzuty ekranu (testy/ui/)
Przykład (z katalogu repo):
  D3D_ZLECENIE=D3D-20261204-1404 ~/AI/test/srodowisko/octoprint-2.0.2/venv/bin/python -I testy/test_integracja.py
"""

import os
import shutil
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DOMYSLNE = os.path.expanduser("~/AI/test/srodowisko/octoprint-2.0.2")
VENV = os.path.expanduser(os.environ.get("D3D_VENV") or os.path.join(DOMYSLNE, "venv"))
WZORZEC = os.path.expanduser(os.environ.get("D3D_WZORZEC") or os.path.join(DOMYSLNE, "octoprint-test-wzor"))


def _katalog_wynikow():
    if os.environ.get("D3D_WYNIKI"):
        return os.path.abspath(os.path.expanduser(os.environ["D3D_WYNIKI"]))
    if os.environ.get("D3D_ZLECENIE"):
        return os.path.expanduser(os.path.join("~/AI/test/zlecenia", os.environ["D3D_ZLECENIE"]))
    sys.exit("Podaj D3D_ZLECENIE=<ID zlecenia> albo D3D_WYNIKI=<katalog> (wyniki testow nie trafiaja do repo).")


WYNIKI = _katalog_wynikow()
if os.path.commonpath([WYNIKI, REPO]) == REPO:
    sys.exit("Katalog wynikow %s jest w repo - podaj katalog poza repo." % WYNIKI)
BASEDIR = os.path.join(WYNIKI, "octoprint-test")
WYNIKI_TESTOW = os.path.join(WYNIKI, "testy")
UI = os.path.join(WYNIKI_TESTOW, "ui")
OCTOPRINT = os.path.join(VENV, "bin", "octoprint")
DIST = os.path.join(REPO, "dist")
SYNC = os.path.join(REPO, "sync-gcode-pi")
ATRAPA_RCLONE = os.path.join(REPO, "testy", "atrapa-rclone")


def przygotuj_katalogi():
    """Kopia robocza wzorca (jeśli jej nie ma) i katalogi wyników."""
    if not os.path.exists(OCTOPRINT):
        sys.exit("Brak OctoPrinta w venv: %s (D3D_VENV)" % OCTOPRINT)
    if not os.path.isdir(BASEDIR):
        if not os.path.isdir(WZORZEC):
            sys.exit("Brak wzorca testowego OctoPrinta: %s (D3D_WZORZEC)" % WZORZEC)
        shutil.copytree(WZORZEC, BASEDIR, symlinks=True)
    os.makedirs(UI, exist_ok=True)


def plik_wyniku(nazwa):
    return os.path.join(WYNIKI_TESTOW, nazwa)


przygotuj_katalogi()
