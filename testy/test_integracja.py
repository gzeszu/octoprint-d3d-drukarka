# -*- coding: utf-8 -*-
"""Testy integracyjne wtyczki D3D Drukarka: OctoPrint 2.0.2 + Virtual Printer + GPIO w symulacji.

Uruchomienie (z katalogu repo; ścieżki środowiska i wyników - testy/srodowisko.py):
    D3D_ZLECENIE=<ID> ~/AI/test/srodowisko/octoprint-2.0.2/venv/bin/python -I testy/test_integracja.py [nazwa_testu ...]

Skrypt sam uruchamia i zatrzymuje OctoPrint (basedir: kopia robocza wzorca w katalogu wyników, 127.0.0.1:5000),
z D3D_DRUKARKA_SYMULACJA=1 i D3D_DRUKARKA_SKROC=1 (15 s -> 2 s, 30 min -> 8 s, 60 s -> 20 s).
"""

import http.server
import json
import os
import shutil
import signal
import subprocess
import sys
import threading
import time
import traceback
from datetime import datetime, timedelta

import requests

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import srodowisko  # noqa: E402  (ścieżki: D3D_VENV, D3D_WZORZEC, D3D_ZLECENIE / D3D_WYNIKI)

BASEDIR = srodowisko.BASEDIR
DANE = os.path.join(BASEDIR, "data", "d3d_drukarka")
SYM = os.path.join(DANE, "symulacja")
URL = "http://127.0.0.1:5000"
OCTOPRINT = srodowisko.OCTOPRINT
UPLOADS = os.path.join(BASEDIR, "uploads")

WYNIKI = []
WEBHOOK = []


# ----------------------------------------------------------------------------- serwer OctoPrint

class Serwer:
    proc = None

    @classmethod
    def start(cls):
        env = dict(os.environ, D3D_DRUKARKA_SYMULACJA="1", D3D_DRUKARKA_SKROC="1", TZ="Europe/Warsaw")
        log = open(os.path.join(BASEDIR, "serve.log"), "a")
        cls.proc = subprocess.Popen(
            [OCTOPRINT, "serve", "--basedir", BASEDIR, "--host", "127.0.0.1", "--port", "5000"],
            env=env,
            stdout=log,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        koniec = time.time() + 120
        while time.time() < koniec:
            try:
                if requests.get(URL + "/api/version", timeout=2).status_code in (200, 403):
                    break
            except requests.RequestException:
                pass
            time.sleep(1)
        else:
            raise RuntimeError("OctoPrint nie wystartowal")
        time.sleep(3)  # watki wtyczki

    @classmethod
    def stop(cls):
        if cls.proc is None:
            return
        os.killpg(cls.proc.pid, signal.SIGINT)
        try:
            cls.proc.wait(30)
        except subprocess.TimeoutExpired:
            os.killpg(cls.proc.pid, signal.SIGKILL)
            cls.proc.wait()
        cls.proc = None


# ----------------------------------------------------------------------------- klient

class Klient:
    def __init__(self):
        self.s = requests.Session()
        self.s.get(URL + "/", timeout=10)
        self._csrf()
        r = self.s.post(URL + "/api/login", json={"user": "tester", "pass": "test1234", "remember": False}, timeout=10)
        r.raise_for_status()
        self._csrf()

    def _csrf(self):
        for c in self.s.cookies:
            if c.name.startswith("csrf_token"):
                self.s.headers["X-CSRF-Token"] = c.value

    def get(self, sciezka, **kw):
        return self.s.get(URL + sciezka, timeout=15, **kw)

    def post(self, sciezka, **kw):
        return self.s.post(URL + sciezka, timeout=15, **kw)

    def stan(self):
        return self.get("/api/plugin/d3d_drukarka").json()

    def cmd(self, komenda, **dane):
        dane["command"] = komenda
        return self.post("/api/plugin/d3d_drukarka", json=dane)

    def gcode(self, *linie):
        return self.post("/api/printer/command", json={"commands": list(linie)})

    def upload(self, nazwa, tresc, sciezka="", print_=False):
        dane = {"print": "true" if print_ else "false"}
        if sciezka:
            dane["path"] = sciezka
        return self.post("/api/files/local", files={"file": (nazwa, tresc)}, data=dane)

    def job(self, komenda):
        return self.post("/api/job", json={"command": komenda})

    def stan_drukarki(self):
        return self.stan()["stan_drukarki"]


# ----------------------------------------------------------------------------- pomocnicze

def czujnik(poziom):
    with open(os.path.join(SYM, "czujnik"), "w") as f:
        f.write(str(poziom))


def przekaznik_fizycznie():
    with open(os.path.join(SYM, "przekaznik")) as f:
        return f.read().strip()


def czekaj(warunek, limit, opis, krok=0.25):
    koniec = time.time() + limit
    ostatni = None
    while time.time() < koniec:
        try:
            ostatni = warunek()
            if ostatni:
                return ostatni
        except Exception as e:
            ostatni = e
        time.sleep(krok)
    raise AssertionError("timeout %ss: %s (ostatnio: %r)" % (limit, opis, ostatni))


def sprawdz(warunek, opis):
    if not warunek:
        raise AssertionError(opis)


def gcode_dlugi(sekundy):
    """Plik druku trwajacy ok. `sekundy` w Virtual Printer (G4 = czekanie)."""
    linie = ["; test", "G28", "G90", "M82", "G92 E0"]
    e = 0.0
    for i in range(int(sekundy * 4)):
        e += 0.5  # wytlaczanie - zeby analiza OctoPrint podala czas i filament
        linie.append("G1 X%d Y%d E%.2f F3000" % (10 + i % 100, 10 + (i * 7) % 100, e))
        linie.append("G4 P250")
    return ("\n".join(linie) + "\n").encode()


def gcode_krotki():
    return b"; krotki\nG28\nG1 X10 Y10 F3000\nG1 X20 Y20\nG4 P500\nM400\n"


def drukarka_wylaczona(k):
    """Przywroc stan wyjsciowy: koniec druku, rozlaczenie, przekaznik wylaczony, filament jest."""
    czujnik(0)
    sid = k.stan_drukarki()
    if sid in ("PRINTING", "PAUSED", "PAUSING", "RESUMING", "STARTING"):
        k.job("cancel")
        czekaj(lambda: k.stan_drukarki() in ("OPERATIONAL", "READY"), 60, "anulowanie")
    st = k.stan()
    if st["zasilanie"]:
        r = k.cmd("wylacz")
        sprawdz(r.status_code == 200, "wylacz: %s %s" % (r.status_code, r.text))
    czekaj(lambda: not k.stan()["zasilanie"], 10, "zasilanie wylaczone")
    for z in k.stan()["zadania"]:
        k.cmd("anuluj", id=z["id"])
    czekaj(lambda: k.stan()["filament"] == "jest", 10, "filament jest")


def webhook_zdarzenia():
    return [w["zdarzenie"] for w in WEBHOOK]


def jpeg_testowy():
    """Maly JPEG udajacy zdjecie stolu z kamery."""
    import io

    from PIL import Image, ImageDraw

    obraz = Image.new("RGB", (320, 240), (90, 90, 90))
    ImageDraw.Draw(obraz).rectangle((40, 60, 280, 200), outline=(220, 220, 220), width=3)
    bufor = io.BytesIO()
    obraz.save(bufor, "JPEG")
    return bufor.getvalue()


class HakHA(http.server.BaseHTTPRequestHandler):
    """Udaje webhook HA (POST) i kamere ze zdjeciami (GET /snapshot.jpg)."""

    def do_GET(self):
        dane = jpeg_testowy()
        self.send_response(200)
        self.send_header("Content-Type", "image/jpeg")
        self.send_header("Content-Length", str(len(dane)))
        self.end_headers()
        self.wfile.write(dane)

    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0))
        WEBHOOK.append(json.loads(self.rfile.read(n)))
        self.send_response(200)
        self.end_headers()

    def log_message(self, *a):
        pass


# ----------------------------------------------------------------------------- testy

def t01_upload_start_wylaczona(k):
    """3.4: upload z automatycznym startem przy wylaczonej drukarce -> wlacz, czekaj, polacz, start (jedno wyslanie)."""
    drukarka_wylaczona(k)
    sprawdz(przekaznik_fizycznie() == "1", "przekaznik wylaczony = poziom wysoki")
    t0 = time.time()
    r = k.upload("orca_test.gcode", gcode_dlugi(20), print_=True)
    sprawdz(r.status_code == 201, "upload %s" % r.status_code)
    sprawdz(r.json().get("effectivePrint") is False, "OctoPrint sam nie startuje przy wylaczonej drukarce")
    czekaj(lambda: k.stan()["zasilanie"], 3, "zasilanie wlaczone po uploadzie")
    sprawdz(przekaznik_fizycznie() == "0", "przekaznik aktywny niski: wlaczony = 0")
    czekaj(lambda: k.stan_drukarki() == "PRINTING", 40, "druk rozpoczety")
    dt = time.time() - t0
    sprawdz(dt >= 5, "polaczenie dopiero po odczekaniu (%.1f s)" % dt)
    job = k.get("/api/job").json()
    sprawdz(job["job"]["file"]["path"] == "orca_test.gcode", "drukowany wlasciwy plik")
    k.job("cancel")
    czekaj(lambda: k.stan_drukarki() == "OPERATIONAL", 30, "anulowanie")
    return "start po %.1f s od uploadu (czekanie po wlaczeniu ustawione na 5 s)" % dt


def t02_upload_bez_startu_wylaczona(k):
    """3.5: upload bez startu przy wylaczonej drukarce -> zasilanie sie nie wlacza."""
    drukarka_wylaczona(k)
    r = k.upload("bez_startu.gcode", gcode_krotki(), print_=False)
    sprawdz(r.status_code == 201, "upload")
    time.sleep(4)
    sprawdz(not k.stan()["zasilanie"], "zasilanie nadal wylaczone")
    return "zasilanie wylaczone"


def t03_upload_start_brak_filamentu_wylaczona(k):
    """3.4 + 4.4.1: upload z drukiem przy wylaczonej drukarce i braku filamentu -> brak startu, webhook."""
    drukarka_wylaczona(k)
    czujnik(1)
    czekaj(lambda: k.stan()["filament"] == "brak", 5, "filament brak")
    WEBHOOK.clear()
    k.upload("bez_filamentu.gcode", gcode_krotki(), print_=True)
    czekaj(lambda: "filament_brak_start" in webhook_zdarzenia(), 40, "webhook filament_brak_start")
    sprawdz(k.stan_drukarki() != "PRINTING", "brak startu")
    sprawdz(k.stan()["start_w_toku"] is None, "sciezka startu zakonczona")
    czujnik(0)
    return "brak startu; webhook: %s" % webhook_zdarzenia()


def t04_start_wlaczona_brak_filamentu(k):
    """3.6 + 4.4.1: drukarka wlaczona, brak filamentu: /api/job start -> 409; upload z drukiem -> zapis bez startu."""
    drukarka_wylaczona(k)
    # 1.1.0: bezczynnosc liczy sie od wlaczenia; 8 s (tryb testowy) to za malo na ten test
    k.post("/api/settings", json={"plugins": {"d3d_drukarka": {"bezczynnosc_min": 60}}})
    k.cmd("wlacz")
    czekaj(lambda: k.stan_drukarki() == "OPERATIONAL", 30, "polaczenie po wlaczeniu przyciskiem")
    k.upload("wybrany.gcode", gcode_krotki())
    k.post("/api/files/local/wybrany.gcode", json={"command": "select"})
    czujnik(1)
    czekaj(lambda: k.stan()["filament"] == "brak", 5, "filament brak")
    r = k.job("start")
    sprawdz(r.status_code == 409, "start przez API zablokowany (%s)" % r.status_code)
    r2 = k.post("/api/files/local/wybrany.gcode", json={"command": "select", "print": True})
    sprawdz(r2.status_code == 409, "select+print zablokowany (%s)" % r2.status_code)
    r3 = k.upload("orca_wlaczona.gcode", gcode_krotki(), print_=True)
    sprawdz(r3.status_code == 201, "upload przyjety")
    sprawdz(r3.json().get("effectivePrint") is False, "upload bez startu (effectivePrint=false)")
    time.sleep(2)
    sprawdz(k.stan_drukarki() == "OPERATIONAL", "nie drukuje")
    sprawdz(os.path.exists(os.path.join(UPLOADS, "orca_wlaczona.gcode")), "plik zapisany")
    czujnik(0)
    czekaj(lambda: k.stan()["filament"] == "jest", 5, "filament jest")
    r4 = k.upload("orca_wlaczona2.gcode", gcode_krotki(), print_=True)
    sprawdz(r4.json().get("effectivePrint") is True, "z filamentem - standardowy start OctoPrint")
    czekaj(lambda: k.stan_drukarki() in ("OPERATIONAL",), 30, "krotki druk zakonczony")
    k.post("/api/settings", json={"plugins": {"d3d_drukarka": {"bezczynnosc_min": 8}}})
    return "409 dla /api/job i select+print; upload zapisany bez startu; z filamentem start standardowy"


def t05_auto_wylaczenie(k):
    """3.7: wylaczenie po bezczynnosci tylko < 40 C; rozlaczenie przed wylaczeniem."""
    drukarka_wylaczona(k)
    k.post("/api/settings", json={"plugins": {"d3d_drukarka": {"bezczynnosc_min": 60}}})  # na czas grzania
    k.cmd("wlacz")
    czekaj(lambda: k.stan_drukarki() == "OPERATIONAL", 30, "polaczono")
    k.gcode("M140 S60", "M104 S200")
    czekaj(lambda: k.get("/api/printer").json()["temperature"]["bed"]["actual"] > 45, 60, "stol > 45 C")
    k.post("/api/settings", json={"plugins": {"d3d_drukarka": {"bezczynnosc_min": 8}}})  # bez restartu
    time.sleep(12)  # dluzej niz 8 s bezczynnosci
    sprawdz(k.stan()["zasilanie"], "nie wylacza przy goracym stole/dyszy")
    k.gcode("M140 S0", "M104 S0")
    t0 = time.time()
    czekaj(lambda: not k.stan()["zasilanie"], 240, "wylaczenie po ostygnieciu", krok=1)
    sprawdz(k.stan_drukarki() in ("OFFLINE", "CLOSED"), "rozlaczone (%s)" % k.stan_drukarki())
    sprawdz(przekaznik_fizycznie() == "1", "przekaznik wylaczony")
    return "wylaczone %.0f s po zdjeciu grzania (po ostygnieciu < 40 C)" % (time.time() - t0)


def t06_auto_wylaczenie_blokada_pauzy(k):
    """3.7: brak wylaczenia w pauzie; przycisk wylacz odrzucony w druku i pauzie."""
    drukarka_wylaczona(k)
    k.upload("pauza.gcode", gcode_dlugi(60), print_=True)
    czekaj(lambda: k.stan_drukarki() == "PRINTING", 40, "druk")
    r = k.cmd("wylacz")
    sprawdz(r.status_code == 409, "wylacz w druku odrzucone (%s)" % r.status_code)
    k.job("pause") if False else k.post("/api/job", json={"command": "pause", "action": "pause"})
    czekaj(lambda: k.stan_drukarki() == "PAUSED", 20, "pauza")
    time.sleep(14)
    sprawdz(k.stan()["zasilanie"], "zasilanie wlaczone w pauzie po > 8 s")
    r = k.cmd("wylacz")
    sprawdz(r.status_code == 409, "wylacz w pauzie odrzucone (%s)" % r.status_code)
    k.job("cancel")
    czekaj(lambda: k.stan_drukarki() == "OPERATIONAL", 30, "anulowano")
    return "14 s pauzy bez wylaczenia; przycisk wylacz: 409 w druku i w pauzie"


def t07_filtr_czujnika(k):
    """4.2: krotkie zaklocenie (< 4 odczytow) nie zmienia stanu i nie pauzuje."""
    drukarka_wylaczona(k)
    k.upload("filtr.gcode", gcode_dlugi(60), print_=True)
    czekaj(lambda: k.stan_drukarki() == "PRINTING", 40, "druk")
    for _ in range(3):
        czujnik(1)
        time.sleep(1.0)  # 2 odczyty
        czujnik(0)
        time.sleep(1.0)
    sprawdz(k.stan_drukarki() == "PRINTING", "nadal drukuje po zakloceniach")
    sprawdz(k.stan()["filament"] == "jest", "filament nadal 'jest'")
    t0 = time.time()
    czujnik(1)
    czekaj(lambda: k.stan_drukarki() in ("PAUSING", "PAUSED"), 10, "pauza po trwalym braku")
    dt = time.time() - t0
    sprawdz(dt >= 1.5, "pauza nie wczesniej niz po ~2 s (%.1f s)" % dt)
    czujnik(0)
    czekaj(lambda: k.stan()["filament"] == "jest", 5, "filament jest")
    k.job("cancel")
    czekaj(lambda: k.stan_drukarki() == "OPERATIONAL", 30, "anulowano")
    return "3 zaklocenia po 1 s bez pauzy; trwaly brak -> pauza po %.1f s" % dt


def t08_pauza_bez_petli(k):
    """4.3-4.4: brak filamentu -> pauza OctoPrint; w pauzie brak kolejnej; wznowienie bez filamentu -> 1 ponowna pauza, potem tylko okienko."""
    drukarka_wylaczona(k)
    WEBHOOK.clear()
    k.upload("petla.gcode", gcode_dlugi(90), print_=True)
    czekaj(lambda: k.stan_drukarki() == "PRINTING", 40, "druk")
    czujnik(1)
    czekaj(lambda: k.stan_drukarki() == "PAUSED", 15, "pauza 1")
    time.sleep(4)
    sprawdz(webhook_zdarzenia().count("filament_brak_druk") == 1, "jeden webhook w pauzie: %s" % webhook_zdarzenia())
    # wznowienie bez filamentu -> ponowna pauza
    k.post("/api/job", json={"command": "pause", "action": "resume"})
    czekaj(lambda: k.stan_drukarki() == "PAUSED" and webhook_zdarzenia().count("filament_brak_druk") == 2, 20, "ponowna pauza")
    # drugie wznowienie bez filamentu -> bez pauzy, tylko okienko/webhook
    k.post("/api/job", json={"command": "pause", "action": "resume"})
    czekaj(lambda: webhook_zdarzenia().count("filament_brak_druk") == 3, 20, "okienko bez pauzy")
    time.sleep(4)
    sprawdz(k.stan_drukarki() == "PRINTING", "brak trzeciej pauzy (petli) - drukuje")
    # nowy koniec filamentu w tym samym druku (4.4.4): filament wraca, potem znowu brak
    czujnik(0)
    czekaj(lambda: k.stan()["filament"] == "jest", 5, "filament jest")
    czujnik(1)
    czekaj(lambda: k.stan_drukarki() == "PAUSED", 15, "pauza przy drugim koncu filamentu")
    czujnik(0)
    czekaj(lambda: k.stan()["filament"] == "jest", 5, "filament jest")
    k.post("/api/job", json={"command": "pause", "action": "resume"})
    time.sleep(5)
    sprawdz(k.stan_drukarki() == "PRINTING", "wznowione z filamentem drukuje")
    k.job("cancel")
    czekaj(lambda: k.stan_drukarki() == "OPERATIONAL", 30, "anulowano")
    return "pauza -> wznowienie bez filamentu: 1 ponowna pauza -> potem tylko okienko; drugi koniec filamentu obsluzony"


def t09_pauza_reczna_brak_drugiej(k):
    """4.4.2: pauza z innego zrodla (@pause/przycisk) - wyjecie filamentu nie wywoluje drugiej pauzy ani akcji."""
    drukarka_wylaczona(k)
    WEBHOOK.clear()
    k.upload("atpause.gcode", gcode_dlugi(60), print_=True)
    czekaj(lambda: k.stan_drukarki() == "PRINTING", 40, "druk")
    k.post("/api/job", json={"command": "pause", "action": "pause"})
    czekaj(lambda: k.stan_drukarki() == "PAUSED", 20, "pauza reczna")
    czujnik(1)
    czekaj(lambda: k.stan()["filament"] == "brak", 5, "brak")
    time.sleep(3)
    sprawdz("filament_brak_druk" not in webhook_zdarzenia(), "brak akcji w pauzie")
    czujnik(0)
    czekaj(lambda: k.stan()["filament"] == "jest", 5, "jest")
    k.post("/api/job", json={"command": "pause", "action": "resume"})
    time.sleep(4)
    sprawdz(k.stan_drukarki() == "PRINTING", "wznowione")
    k.job("cancel")
    czekaj(lambda: k.stan_drukarki() == "OPERATIONAL", 30, "anulowano")
    return "bez akcji czujnika w pauzie recznej"


def t10_kolejka_wydrukowane(k):
    """5.1: Start teraz z kolejki (drukarka wylaczona) -> po udanym druku plik w 'wydrukowane'; anulowany zostaje."""
    drukarka_wylaczona(k)
    k.upload("kostka.gcode", gcode_krotki(), sciezka="kolejka")
    k.upload("anulowany.gcode", gcode_dlugi(30), sciezka="kolejka")
    st = k.stan()
    sprawdz(any(p["plik"] == "kolejka/kostka.gcode" for p in st["kolejka"]), "plik w liscie kolejki")
    r = k.cmd("start_teraz", plik="kostka.gcode")
    sprawdz(r.status_code == 200, "start_teraz %s %s" % (r.status_code, r.text))
    czekaj(lambda: os.path.exists(os.path.join(UPLOADS, "wydrukowane", "kostka.gcode")), 60, "plik w wydrukowane")
    sprawdz(not os.path.exists(os.path.join(UPLOADS, "kolejka", "kostka.gcode")), "plik usuniety z kolejki")
    k.cmd("start_teraz", plik="kolejka/anulowany.gcode")
    czekaj(lambda: k.stan_drukarki() == "PRINTING", 30, "druk 2")
    k.job("cancel")
    czekaj(lambda: k.stan_drukarki() == "OPERATIONAL", 30, "anulowano")
    time.sleep(2)
    sprawdz(os.path.exists(os.path.join(UPLOADS, "kolejka", "anulowany.gcode")), "anulowany zostaje w kolejce")
    r = k.cmd("usun_z_kolejki", plik="kolejka/anulowany.gcode")
    sprawdz(r.status_code == 200 and os.path.exists(os.path.join(UPLOADS, "anulowany.gcode")), "usun z kolejki -> glowny folder")
    return "kostka -> wydrukowane; anulowany zostal w kolejce; usun z kolejki -> glowny folder"


def czas_iso(sek):
    return (datetime.now() + timedelta(seconds=sek)).strftime("%Y-%m-%dT%H:%M:%S")


def t11_uzbrajanie_walidacja(k):
    """8: uzbroj bez stol_pusty_potwierdzony -> odrzucenie; koniec_o bez analizy/z analiza."""
    drukarka_wylaczona(k)
    k.upload("uzbr.gcode", gcode_krotki(), sciezka="kolejka")
    r = k.cmd("uzbroj", plik="uzbr.gcode", tryb="start_o", czas=czas_iso(60), stol_pusty_potwierdzony=False)
    sprawdz(r.status_code == 400, "false -> 400 (%s)" % r.status_code)
    r = k.post("/api/plugin/d3d_drukarka", json={"command": "uzbroj", "plik": "uzbr.gcode", "tryb": "start_o"})
    sprawdz(r.status_code == 400, "brak pola -> 400 (%s)" % r.status_code)
    r = k.cmd("uzbroj", plik="uzbr.gcode", tryb="start_o", czas=czas_iso(-600), stol_pusty_potwierdzony=True)
    sprawdz(r.status_code == 400, "czas miniony -> 400 (%s)" % r.status_code)
    r = k.cmd("uzbroj", plik="uzbr.gcode", tryb="start_o", czas=czas_iso(3600), stol_pusty_potwierdzony=True)
    sprawdz(r.status_code == 200, "poprawne -> 200 (%s %s)" % (r.status_code, r.text))
    zid = r.json()["zadanie"]["id"]
    r = k.cmd("anuluj", id=zid)
    sprawdz(r.status_code == 200 and not k.stan()["zadania"], "anuluj")
    return "400 bez potwierdzenia / bez pola / czas miniony; 200 poprawne; anuluj"


def t12_regula_pustego_stolu(k):
    """5.3: uzbrojone zadanie, przed jego godzina inny druk (z Orca) -> wstrzymane; nowe potwierdzenie -> start."""
    drukarka_wylaczona(k)
    WEBHOOK.clear()
    k.upload("zadanie.gcode", gcode_krotki(), sciezka="kolejka")
    r = k.cmd("uzbroj", plik="zadanie.gcode", tryb="start_o", czas=czas_iso(25), stol_pusty_potwierdzony=True)
    sprawdz(r.status_code == 200, "uzbrojone")
    zid = r.json()["zadanie"]["id"]
    k.upload("z_orca.gcode", gcode_krotki(), print_=True)  # inny druk przed godzina zadania
    czekaj(lambda: k.stan_drukarki() == "PRINTING", 30, "druk z Orca")
    czekaj(lambda: k.stan_drukarki() == "OPERATIONAL", 60, "druk z Orca zakonczony")
    z = [z for z in k.stan()["zadania"] if z["id"] == zid][0]
    sprawdz(z["potwierdzenie_wazne"] is False, "potwierdzenie uniewaznione")
    czekaj(lambda: [z for z in k.stan()["zadania"] if z["id"] == zid][0]["stan"] == "wstrzymane", 40, "zadanie wstrzymane")
    sprawdz("zadanie_wstrzymane" in webhook_zdarzenia(), "webhook zadanie_wstrzymane")
    sprawdz(os.path.exists(os.path.join(UPLOADS, "kolejka", "zadanie.gcode")), "plik nie drukowany")
    r = k.cmd("potwierdz", id=zid, stol_pusty_potwierdzony=True)
    sprawdz(r.status_code == 200, "potwierdz teraz")
    czekaj(lambda: os.path.exists(os.path.join(UPLOADS, "wydrukowane", "zadanie.gcode")), 60, "zadanie wydrukowane")
    sprawdz(not k.stan()["zadania"], "zadanie usuniete po starcie")
    return "wstrzymane po druku z Orca; po potwierdzeniu wydrukowane; webhooki: %s" % sorted(set(webhook_zdarzenia()))


def t13_dwa_zadania(k):
    """5.3: dwa zadania uzbrojone - drugie traci potwierdzenie po pierwszym druku."""
    drukarka_wylaczona(k)
    k.upload("pierwsze.gcode", gcode_dlugi(10), sciezka="kolejka")
    k.upload("drugie.gcode", gcode_krotki(), sciezka="kolejka")
    # 1.2.2: najpierw drugie (start_o), potem pierwsze (teraz) - odwrotna kolejnosc trafialaby w sciezke
    # startu pierwszego (zegar co 1 s) i dostawala 409 "trwa druk - stol nie jest pusty"
    r = k.cmd("uzbroj", plik="drugie.gcode", tryb="start_o", czas=czas_iso(30), stol_pusty_potwierdzony=True)
    sprawdz(r.status_code == 200, "drugie uzbrojone: %s" % r.text)
    zid = r.json()["zadanie"]["id"]
    r = k.cmd("uzbroj", plik="pierwsze.gcode", tryb="teraz", stol_pusty_potwierdzony=True)
    sprawdz(r.status_code == 200, "pierwsze uzbrojone: %s" % r.text)
    czekaj(lambda: k.stan_drukarki() == "PRINTING", 40, "pierwsze drukuje")
    czekaj(lambda: [z for z in k.stan()["zadania"] if z["id"] == zid][0]["stan"] == "wstrzymane", 60, "drugie wstrzymane")
    czekaj(lambda: os.path.exists(os.path.join(UPLOADS, "wydrukowane", "pierwsze.gcode")), 60, "pierwsze wydrukowane")
    k.cmd("anuluj", id=zid)
    return "pierwsze wydrukowane, drugie wstrzymane"


def t14_restart(k):
    """5.3: zadania przezywaja restart; miniony czas -> wstrzymane; przyszly -> startuje; licznik mesha zachowany."""
    drukarka_wylaczona(k)
    k.upload("restart_miniety.gcode", gcode_krotki(), sciezka="kolejka")
    k.upload("restart_przyszly.gcode", gcode_krotki(), sciezka="kolejka")
    r1 = k.cmd("uzbroj", plik="restart_miniety.gcode", tryb="start_o", czas=czas_iso(15), stol_pusty_potwierdzony=True)
    r2 = k.cmd("uzbroj", plik="restart_przyszly.gcode", tryb="start_o", czas=czas_iso(70), stol_pusty_potwierdzony=True)
    id1, id2 = r1.json()["zadanie"]["id"], r2.json()["zadanie"]["id"]
    mesh_przed = k.stan()["mesh"]["licznik"]
    Serwer.stop()
    time.sleep(20)  # czas pierwszego zadania mija przy wylaczonym OctoPrint
    Serwer.start()
    k2 = Klient()
    zad = {z["id"]: z for z in k2.stan()["zadania"]}
    sprawdz(zad[id1]["stan"] == "wstrzymane", "miniony -> wstrzymane (%s)" % zad[id1]["stan"])
    sprawdz(zad[id2]["stan"] == "uzbrojone", "przyszly -> uzbrojone (%s)" % zad[id2]["stan"])
    sprawdz(k2.stan()["mesh"]["licznik"] == mesh_przed, "licznik mesha zachowany")
    czekaj(lambda: os.path.exists(os.path.join(UPLOADS, "wydrukowane", "restart_przyszly.gcode")), 120, "przyszly wydrukowany po restarcie", krok=1)
    sprawdz(os.path.exists(os.path.join(UPLOADS, "kolejka", "restart_miniety.gcode")), "miniety nie wystartowal sam")
    k2.cmd("anuluj", id=id1)
    return "miniony -> wstrzymane, przyszly -> wydrukowany po restarcie; licznik mesha %d zachowany" % mesh_przed, k2


def t15_licznik_mesha(k):
    """6: udany wydruk +1, anulowany bez zmian, G29 P1 zeruje, przycisk zeruje, prog 20 -> przypomnienie + webhook."""
    drukarka_wylaczona(k)
    k.cmd("zeruj_mesh")
    sprawdz(k.stan()["mesh"]["licznik"] == 0, "zero")
    k.upload("mesh.gcode", gcode_krotki(), print_=True)
    czekaj(lambda: k.stan()["mesh"]["licznik"] == 1, 60, "licznik 1 po udanym druku")
    k.upload("mesh_anul.gcode", gcode_dlugi(30), print_=True)
    czekaj(lambda: k.stan_drukarki() == "PRINTING", 30, "druk")
    k.job("cancel")
    czekaj(lambda: k.stan_drukarki() == "OPERATIONAL", 30, "anulowano")
    sprawdz(k.stan()["mesh"]["licznik"] == 1, "anulowany nie liczy sie")
    k.gcode("G29 P10")
    time.sleep(2)
    sprawdz(k.stan()["mesh"]["licznik"] == 1, "G29 P10 nie zeruje")
    k.gcode("G29 P1")
    czekaj(lambda: k.stan()["mesh"]["licznik"] == 0, 10, "G29 P1 zeruje")
    # prog: ustaw 19 w danych (restart), jeden druk -> 20
    Serwer.stop()
    with open(os.path.join(DANE, "dane.json")) as f:
        d = json.load(f)
    d["licznik_mesh"] = 19
    with open(os.path.join(DANE, "dane.json"), "w") as f:
        json.dump(d, f)
    Serwer.start()
    k = Klient()
    ustaw_webhook(k)
    WEBHOOK.clear()
    k.upload("mesh20.gcode", gcode_krotki(), print_=True)
    czekaj(lambda: k.stan()["mesh"]["przypomnienie"], 60, "przypomnienie przy 20")
    czekaj(lambda: "mesh_przypomnienie" in webhook_zdarzenia(), 10, "webhook mesh_przypomnienie")
    k.cmd("zeruj_mesh")
    sprawdz(k.stan()["mesh"]["licznik"] == 0 and not k.stan()["mesh"]["przypomnienie"], "przycisk zeruje")
    return "+1 udany, anulowany bez zmian, G29 P10 bez zmian, G29 P1 zeruje, 20 -> przypomnienie+webhook, przycisk zeruje", k


def t16_api_klucz_aplikacji(k):
    """8: API wtyczki z kluczem aplikacji (jak HA); bez klucza -> 403."""
    r = requests.get(URL + "/api/plugin/d3d_drukarka", timeout=10)
    sprawdz(r.status_code in (401, 403), "bez klucza odrzucone (%s)" % r.status_code)
    r = k.post("/api/plugin/appkeys", json={"command": "generate", "app": "HomeAssistant-test"})
    sprawdz(r.status_code == 200, "klucz aplikacji wygenerowany (%s %s)" % (r.status_code, r.text[:100]))
    klucz = r.json()["api_key"]
    r = requests.get(URL + "/api/plugin/d3d_drukarka", headers={"X-Api-Key": klucz}, timeout=10)
    sprawdz(r.status_code == 200 and "kolejka" in r.json(), "stan z kluczem")
    r = requests.post(
        URL + "/api/plugin/d3d_drukarka", headers={"X-Api-Key": klucz}, json={"command": "wlacz"}, timeout=10
    )
    sprawdz(r.status_code == 200, "wlacz z kluczem (%s)" % r.status_code)
    czekaj(lambda: k.stan_drukarki() == "OPERATIONAL", 30, "polaczono")
    r = requests.post(
        URL + "/api/plugin/d3d_drukarka", headers={"X-Api-Key": klucz}, json={"command": "wylacz"}, timeout=10
    )
    sprawdz(r.status_code == 200, "wylacz z kluczem (%s)" % r.status_code)
    return "bez klucza 403; z kluczem aplikacji: stan, wlacz, wylacz"


def t17_webhook_tresc(k):
    """9: tresc webhooka: zdarzenie, plik, czas, przyczyna."""
    sprawdz(WEBHOOK, "sa zebrane webhooki")
    w = WEBHOOK[-1]
    sprawdz(set(w) == {"zdarzenie", "plik", "czas", "przyczyna"}, "pola %s" % sorted(w))
    sprawdz("+01:00" in w["czas"] or "+02:00" in w["czas"], "czas lokalny z przesunieciem: %s" % w["czas"])
    return "pola: %s; przyklad: %s" % (sorted(w), json.dumps(w, ensure_ascii=False))


def t18_blad_czujnika(k):
    """4.4.5: blad czujnika -> stan 'blad', start zablokowany; test czujnika z ustawien."""
    drukarka_wylaczona(k)
    r = k.cmd("test_czujnika")
    sprawdz(r.json()["poziom"] == "lo" and r.json()["filament"] == "jest", "test: lo / jest")
    czujnik("x")
    czekaj(lambda: k.stan()["filament"] == "blad", 5, "stan blad")
    r = k.cmd("test_czujnika")
    sprawdz(r.json()["ok"] is False, "test zwraca blad")
    k.upload("blad.gcode", gcode_krotki(), print_=True)
    time.sleep(8)
    sprawdz(k.stan_drukarki() != "PRINTING", "start zablokowany przy bledzie czujnika")
    czujnik(0)
    czekaj(lambda: k.stan()["filament"] == "jest", 5, "jest")
    return "test czujnika lo/jest; blad -> stan 'blad' i brak startu"


def stan_dane():
    with open(os.path.join(DANE, "dane.json")) as f:
        return json.load(f)


def _stary_t19_1_1_0(k):
    """NIEUZYWANY od 1.2.0 (przycisk "Przenies do kolejki" usuniety decyzja D3D) - zostaje tylko jako historia."""
    drukarka_wylaczona(k)
    WEBHOOK.clear()
    k.upload("trwa.gcode", gcode_dlugi(90), print_=True)
    czekaj(lambda: k.stan_drukarki() == "PRINTING", 40, "druk")
    r = k.upload("w_trakcie.gcode", gcode_krotki(), print_=True)
    sprawdz(r.status_code == 201 and r.json().get("effectivePrint") is False, "upload przyjety bez startu")
    czekaj(lambda: "upload_bez_startu" in webhook_zdarzenia(), 10, "webhook upload_bez_startu")
    w = [x for x in WEBHOOK if x["zdarzenie"] == "upload_bez_startu"][-1]
    sprawdz(w["plik"] == "w_trakcie.gcode" and w["przyczyna"] == "drukarka zajęta (Printing)", "tresc webhooka: %s" % w)
    lista = k.stan()["zapisane_bez_startu"]
    sprawdz([p["plik"] for p in lista] == ["w_trakcie.gcode"], "lista okienek: %s" % lista)
    sprawdz(stan_dane()["bez_startu"][0]["plik"] == "w_trakcie.gcode", "lista zapisana trwale (dane.json)")
    sprawdz(k.stan_drukarki() == "PRINTING", "obecny druk trwa")
    # pauza -> drugi plik
    k.post("/api/job", json={"command": "pause", "action": "pause"})
    czekaj(lambda: k.stan_drukarki() == "PAUSED", 20, "pauza")
    k.upload("w_pauzie.gcode", gcode_krotki(), print_=True)
    czekaj(lambda: len(k.stan()["zapisane_bez_startu"]) == 2, 10, "drugi wpis")
    w2 = [x for x in WEBHOOK if x["zdarzenie"] == "upload_bez_startu"][-1]
    sprawdz(w2["przyczyna"] == "drukarka zajęta (Paused)", "przyczyna w pauzie: %s" % w2["przyczyna"])
    # B: przycisk "Przenies do kolejki" - z kolizja nazwy
    k.upload("w_trakcie.gcode", gcode_krotki(), sciezka="kolejka")
    r = k.cmd("przenies_do_kolejki", plik="w_trakcie.gcode")
    sprawdz(r.status_code == 200, "przenies %s %s" % (r.status_code, r.text))
    cel = r.json()["plik"]
    sprawdz(cel.startswith("kolejka/w_trakcie_") and cel.endswith(".gcode"), "kolizja -> dopisek z data: %s" % cel)
    sprawdz(os.path.exists(os.path.join(UPLOADS, cel)) and not os.path.exists(os.path.join(UPLOADS, "w_trakcie.gcode")),
            "plik przeniesiony")
    sprawdz(os.path.exists(os.path.join(UPLOADS, "kolejka", "w_trakcie.gcode")), "istniejacy plik w kolejce nietkniety")
    sprawdz(not any(z["plik"] == cel for z in k.stan()["zadania"]), "przeniesienie niczego nie uzbraja")
    sprawdz([p["plik"] for p in k.stan()["zapisane_bez_startu"]] == ["w_pauzie.gcode"], "wpis usuniety z listy")
    # "Zostaw"
    r = k.cmd("zamknij_powiadomienie", plik="w_pauzie.gcode")
    sprawdz(r.status_code == 200 and not k.stan()["zapisane_bez_startu"], "zostaw -> lista pusta")
    sprawdz(os.path.exists(os.path.join(UPLOADS, "w_pauzie.gcode")), "zostaw -> plik zostaje w glownym folderze")
    # bledy przycisku
    sprawdz(k.cmd("przenies_do_kolejki", plik="nie_ma.gcode").status_code == 400, "brak pliku -> 400")
    sprawdz(k.cmd("przenies_do_kolejki", plik=cel).status_code == 400, "plik juz w kolejce -> 400")
    k.job("cancel")
    czekaj(lambda: k.stan_drukarki() == "OPERATIONAL", 30, "anulowano")
    # bez przycisku: start zapisanego pliku zdejmuje go z listy
    k.upload("trwa2.gcode", gcode_dlugi(60), print_=True)
    czekaj(lambda: k.stan_drukarki() == "PRINTING", 20, "druk 2")
    k.upload("potem.gcode", gcode_krotki(), print_=True)
    czekaj(lambda: len(k.stan()["zapisane_bez_startu"]) == 1, 10, "wpis potem")
    k.job("cancel")
    czekaj(lambda: k.stan_drukarki() == "OPERATIONAL", 30, "anulowano 2")
    k.post("/api/files/local/potem.gcode", json={"command": "select", "print": True})
    czekaj(lambda: not k.stan()["zapisane_bez_startu"], 20, "start pliku zdejmuje wpis")
    czekaj(lambda: k.stan_drukarki() == "OPERATIONAL", 60, "koniec")
    return "Printing i Paused -> webhook z przyczyna, lista trwala; przenies (kolizja -> %s), zostaw, 400 dla bledow; start pliku zdejmuje wpis" % cel


def ustaw(k, **czasy):
    return k.post("/api/settings", json={"plugins": {"d3d_drukarka": czasy}})


def t20_czasy_w_ustawieniach(k):
    """1.1.0 C: trzy czasy w ustawieniach, zakresy walidowane w API (400), zmiana bez restartu."""
    drukarka_wylaczona(k)
    przed = k.stan()["czasy"]
    zle = [
        {"czas_po_wlaczeniu_s": 4}, {"czas_po_wlaczeniu_s": 61}, {"czas_po_wlaczeniu_s": "abc"},
        {"limit_operational_s": 29}, {"limit_operational_s": 181}, {"limit_operational_s": 45.5},
        {"bezczynnosc_min": 4}, {"bezczynnosc_min": 241}, {"bezczynnosc_min": True},
        {"czas_po_wlaczeniu_s": 10, "bezczynnosc_min": 0},
    ]
    kody = []
    for z in zle:
        r = ustaw(k, **z)
        kody.append(r.status_code)
        sprawdz(r.status_code == 400 and "D3D Drukarka" in r.json().get("error", ""), "%s -> %s %s" % (z, r.status_code, r.text[:120]))
    sprawdz(k.stan()["czasy"] == przed, "po blednych wartosciach nic sie nie zmienilo (%s)" % k.stan()["czasy"])
    for z in ({"czas_po_wlaczeniu_s": 5}, {"czas_po_wlaczeniu_s": 60}, {"limit_operational_s": 30},
              {"limit_operational_s": 180}, {"bezczynnosc_min": 5}, {"bezczynnosc_min": 240}):
        sprawdz(ustaw(k, **z).status_code == 200, "granica %s przyjeta" % z)
    # czekanie po wlaczeniu - zmiana bez restartu
    ustaw(k, czas_po_wlaczeniu_s=12, limit_operational_s=30, bezczynnosc_min=8)
    sprawdz(k.stan()["czasy"] == {"czas_po_wlaczeniu_s": 12, "limit_operational_s": 30, "bezczynnosc_min": 8}, "wartosci zapisane")
    t0 = time.time()
    k.upload("czas12.gcode", gcode_krotki(), print_=True)
    czekaj(lambda: k.stan_drukarki() in ("PRINTING", "OPERATIONAL") and not k.stan()["start_w_toku"], 60, "start po 12 s")
    dt12 = time.time() - t0
    sprawdz(dt12 >= 12, "start nie wczesniej niz po 12 s (%.1f)" % dt12)
    czekaj(lambda: k.stan_drukarki() == "OPERATIONAL", 60, "koniec druku")
    drukarka_wylaczona(k)
    ustaw(k, czas_po_wlaczeniu_s=5)
    t0 = time.time()
    k.upload("czas5.gcode", gcode_krotki(), print_=True)
    czekaj(lambda: k.stan_drukarki() in ("PRINTING", "OPERATIONAL") and not k.stan()["start_w_toku"], 60, "start po 5 s")
    dt5 = time.time() - t0
    sprawdz(5 <= dt5 < 12, "start po 5 s (%.1f)" % dt5)
    czekaj(lambda: k.stan_drukarki() == "OPERATIONAL", 60, "koniec druku 2")
    # bezczynnosc - zmiana bez restartu (tryb SKROC: minuta = 1 s)
    ustaw(k, bezczynnosc_min=40)
    time.sleep(15)
    sprawdz(k.stan()["zasilanie"], "przy 40 'min' po 15 s nadal wlaczona")
    ustaw(k, bezczynnosc_min=8)
    czekaj(lambda: not k.stan()["zasilanie"], 15, "po zmianie na 8 wylacza sie bez restartu")
    # limit Operational - zmiana bez restartu: drukarka "nie odpowiada" (Virtual Printer wylaczony), limit 31 s
    ustaw(k, limit_operational_s=31)
    k.post("/api/settings", json={"plugins": {"virtual_printer": {"enabled": False}}})
    WEBHOOK.clear()
    t0 = time.time()
    try:
        k.upload("limit.gcode", gcode_krotki(), print_=True)
        czekaj(lambda: "start_nieudany" in webhook_zdarzenia(), 90, "start nieudany po limicie", krok=1)
        dt = time.time() - t0
        w = [x for x in WEBHOOK if x["zdarzenie"] == "start_nieudany"][-1]
    finally:
        k.post("/api/settings", json={"plugins": {"virtual_printer": {"enabled": True}}})
        ustaw(k, czas_po_wlaczeniu_s=5, limit_operational_s=30, bezczynnosc_min=8)
    sprawdz(k.stan_drukarki() != "PRINTING", "nie drukuje")
    sprawdz("w 31 s" in (w["przyczyna"] or ""), "przyczyna z nowym limitem: %s" % w["przyczyna"])
    sprawdz(5 + 31 <= dt < 5 + 31 + 15, "czas do przerwania %.0f s (5 + 31)" % dt)
    return "10 blednych wartosci -> 400 (%s); granice przyjete; start po %.1f s (12) i %.1f s (5); bezczynnosc 40->8 bez restartu; limit 31 s: '%s'" % (
        sorted(set(kody)), dt12, dt5, w["przyczyna"])


# ----------------------------------------------------------------------------- 1.2.0: pliki ze slicera

KLUCZE = {}  # nazwa aplikacji -> klucz API (Orca, Cura, HomeAssistant)


def utworz_klucze(k):
    for app in ("Orca", "Cura", "HomeAssistant"):
        r = k.post("/api/plugin/appkeys", json={"command": "generate", "app": app})
        r.raise_for_status()
        KLUCZE[app] = r.json()["api_key"]


def upload_kluczem(app, nazwa, tresc, print_=False, sciezka=""):
    """Upload jak slicer: tylko klucz aplikacji w naglowku X-Api-Key, bez sesji przegladarki."""
    dane = {"print": "true" if print_ else "false"}
    if sciezka:
        dane["path"] = sciezka
    r = requests.post(URL + "/api/files/local", headers={"X-Api-Key": KLUCZE[app]},
                      files={"file": (nazwa, tresc)}, data=dane, timeout=30)
    sprawdz(r.status_code == 201, "upload %s %s: %s %s" % (app, nazwa, r.status_code, r.text[:200]))
    return r


def gcode_z_miniatura(sekundy):
    """G-code z miniatura w formacie slicera (thumbnail begin/end, PNG base64)."""
    import base64
    import io

    from PIL import Image

    obraz = Image.new("RGB", (64, 64), (230, 120, 40))
    b = io.BytesIO()
    obraz.save(b, "PNG")
    b64 = base64.b64encode(b.getvalue()).decode()
    linie = ["; generated by OrcaSlicer 2.4.2", "; thumbnail begin 64x64 %d" % len(b64)]
    linie += ["; " + b64[i:i + 78] for i in range(0, len(b64), 78)]
    linie += ["; thumbnail end", ";"]
    return ("\n".join(linie) + "\n").encode() + gcode_dlugi(sekundy)


def jest(sciezka):
    return os.path.exists(os.path.join(UPLOADS, sciezka))


def powiadomienia(k):
    return k.stan()["powiadomienia"]


def zamknij_wszystkie(k):
    for p in powiadomienia(k):
        k.cmd("zamknij_powiadomienie", id=p["id"])


def t19_przypadek1_zaladuj(k):
    """1.2.0 przypadek 1: upload bez startu ze slicera (Orca, Cura) w dowolnym stanie -> kolejka; kolizja -> data."""
    drukarka_wylaczona(k)
    zamknij_wszystkie(k)
    upload_kluczem("Orca", "zaladuj_orca.gcode", gcode_krotki())
    czekaj(lambda: jest("kolejka/zaladuj_orca.gcode") and not jest("zaladuj_orca.gcode"), 10, "Orca -> kolejka")
    p = czekaj(lambda: [x for x in powiadomienia(k) if "zaladuj_orca" in x["tekst"]], 5, "okienko")
    sprawdz(p[0]["tytul"] == "Dodany do kolejki", "okienko 'Dodany do kolejki': %s" % p)
    sprawdz(not k.stan()["zasilanie"], "zasilanie nadal wylaczone (3.5)")
    # Cura w trakcie druku
    k.upload("trwa_p1.gcode", gcode_dlugi(60), print_=True)
    czekaj(lambda: k.stan_drukarki() == "PRINTING", 40, "druk")
    upload_kluczem("Cura", "zaladuj_cura.gcode", gcode_z_miniatura(5))
    czekaj(lambda: jest("kolejka/zaladuj_cura.gcode"), 10, "Cura w trakcie druku -> kolejka")
    sprawdz(k.stan_drukarki() == "PRINTING", "druk trwa")
    # kolizja nazwy
    upload_kluczem("Orca", "zaladuj_orca.gcode", gcode_krotki())
    czekaj(lambda: any(n.startswith("zaladuj_orca_") for n in os.listdir(os.path.join(UPLOADS, "kolejka"))), 10, "kolizja -> dopisek")
    kolizja = [n for n in os.listdir(os.path.join(UPLOADS, "kolejka")) if n.startswith("zaladuj_orca_")][0]
    sprawdz(jest("kolejka/zaladuj_orca.gcode"), "pierwszy plik nietkniety")
    sprawdz(not k.stan()["zadania"], "nic nie uzbrojone (5.3)")
    k.job("cancel")
    czekaj(lambda: k.stan_drukarki() == "OPERATIONAL", 30, "anulowano")
    # OctoPrint wstrzymuje analize w trakcie druku - sprawdzamy po anulowaniu
    wpis = czekaj(lambda: {p["plik"]: p for p in k.stan()["kolejka"]}.get("kolejka/zaladuj_cura.gcode", {}).get("czas_s")
                  and {p["plik"]: p for p in k.stan()["kolejka"]}["kolejka/zaladuj_cura.gcode"], 30, "analiza po przeniesieniu")
    sprawdz(wpis.get("miniatura"), "miniatura po przeniesieniu: %s" % wpis)
    return "Orca (wylaczona) i Cura (w trakcie druku) -> kolejka, okienko 'Dodany do kolejki'; kolizja -> %s; analiza po przeniesieniu OK" % kolizja


def t20b_przypadek2_druk_ruszyl(k):
    """1.2.0 przypadek 2: druk ze slicera ruszyl -> plik w glownym folderze; po udanym druku -> wydrukowane; anulowany zostaje."""
    drukarka_wylaczona(k)
    zamknij_wszystkie(k)
    # Orca, drukarka wylaczona -> sciezka startu wtyczki
    upload_kluczem("Orca", "p2_orca.gcode", gcode_dlugi(4), print_=True)
    czekaj(lambda: k.stan_drukarki() == "PRINTING", 40, "druk Orca")
    sprawdz(jest("p2_orca.gcode"), "w trakcie druku plik w glownym folderze")
    czekaj(lambda: jest("wydrukowane/p2_orca.gcode"), 60, "po udanym druku -> wydrukowane")
    sprawdz(not jest("p2_orca.gcode") and not jest("kolejka/p2_orca.gcode"), "nie ma w glownym ani w kolejce")
    # Cura, drukarka gotowa -> standardowy start OctoPrint (effectivePrint=true)
    czekaj(lambda: k.stan_drukarki() == "OPERATIONAL", 30, "gotowa")
    r = upload_kluczem("Cura", "p2_cura.gcode", gcode_dlugi(3), print_=True)
    sprawdz(r.json().get("effectivePrint") is True, "OctoPrint wystartowal sam")
    czekaj(lambda: jest("wydrukowane/p2_cura.gcode"), 60, "Cura po udanym druku -> wydrukowane")
    # kolizja w wydrukowane
    czekaj(lambda: k.stan_drukarki() == "OPERATIONAL", 30, "gotowa 2")
    upload_kluczem("Cura", "p2_cura.gcode", gcode_dlugi(3), print_=True)
    czekaj(lambda: any(n.startswith("p2_cura_") for n in os.listdir(os.path.join(UPLOADS, "wydrukowane"))), 60, "kolizja w wydrukowane")
    # anulowany zostaje w glownym folderze
    czekaj(lambda: k.stan_drukarki() == "OPERATIONAL", 30, "gotowa 3")
    upload_kluczem("Orca", "p2_anulowany.gcode", gcode_dlugi(60), print_=True)
    czekaj(lambda: k.stan_drukarki() == "PRINTING", 20, "druk 3")
    k.job("cancel")
    czekaj(lambda: k.stan_drukarki() == "OPERATIONAL", 30, "anulowano")
    time.sleep(3)
    sprawdz(jest("p2_anulowany.gcode") and not jest("wydrukowane/p2_anulowany.gcode"), "anulowany zostaje w glownym folderze")
    # ponowny druk anulowanego pliku z interfejsu (nie ze slicera) -> zostaje w glownym folderze
    k.post("/api/files/local/p2_anulowany.gcode", json={"command": "select", "print": True})
    czekaj(lambda: k.stan_drukarki() == "PRINTING", 20, "druk 4")
    k.job("cancel")
    czekaj(lambda: k.stan_drukarki() == "OPERATIONAL", 30, "anulowano 2")
    sprawdz(not [p for p in powiadomienia(k)], "przypadek 2 bez okienek: %s" % powiadomienia(k))
    return "Orca (wylaczona, start wtyczki) i Cura (gotowa, start OctoPrint) -> po udanym druku wydrukowane, kolizja z data; anulowany zostaje"


def t21_przypadek3_zajeta(k):
    """1.2.0 przypadek 3: upload ze startem przy drukarce zajetej / trwa inny start -> kolejka + upload_bez_startu."""
    drukarka_wylaczona(k)
    zamknij_wszystkie(k)
    WEBHOOK.clear()
    k.upload("trwa_p3.gcode", gcode_dlugi(90), print_=True)
    czekaj(lambda: k.stan_drukarki() == "PRINTING", 40, "druk")
    upload_kluczem("Orca", "p3_orca.gcode", gcode_krotki(), print_=True)
    czekaj(lambda: jest("kolejka/p3_orca.gcode") and not jest("p3_orca.gcode"), 15, "Orca w druku -> kolejka")
    w = [x for x in WEBHOOK if x["zdarzenie"] == "upload_bez_startu"]
    sprawdz(w and w[-1]["przyczyna"] == "drukarka zajęta (Printing)", "webhook: %s" % w)
    p = czekaj(lambda: [x for x in powiadomienia(k) if "p3_orca" in x["tekst"]], 5, "okienko p3_orca")
    sprawdz(p and p[0]["tytul"] == "Druk w toku – dodany do kolejki", "okienko: %s" % p)
    k.post("/api/job", json={"command": "pause", "action": "pause"})
    czekaj(lambda: k.stan_drukarki() == "PAUSED", 20, "pauza")
    upload_kluczem("Cura", "p3_cura.gcode", gcode_krotki(), print_=True)
    czekaj(lambda: jest("kolejka/p3_cura.gcode"), 15, "Cura w pauzie -> kolejka")
    w = [x for x in WEBHOOK if x["zdarzenie"] == "upload_bez_startu"]
    sprawdz(w[-1]["przyczyna"] == "drukarka zajęta (Paused)", "przyczyna w pauzie: %s" % w[-1])
    sprawdz(k.stan_drukarki() == "PAUSED", "pauza trwa")
    k.job("cancel")
    czekaj(lambda: k.stan_drukarki() == "OPERATIONAL", 30, "anulowano")
    # trwa uruchamianie innego druku (drukarka wylaczona, czekanie 5 s)
    drukarka_wylaczona(k)
    WEBHOOK.clear()
    upload_kluczem("Orca", "p3_pierwszy.gcode", gcode_krotki(), print_=True)
    czekaj(lambda: k.stan()["start_w_toku"], 5, "start w toku")
    upload_kluczem("Cura", "p3_drugi.gcode", gcode_krotki(), print_=True)
    czekaj(lambda: jest("kolejka/p3_drugi.gcode"), 15, "drugi -> kolejka")
    w = [x for x in WEBHOOK if x["zdarzenie"] == "upload_bez_startu"]
    sprawdz(w and w[-1]["przyczyna"].startswith("trwa uruchamianie innego druku"), "przyczyna: %s" % w)
    czekaj(lambda: jest("wydrukowane/p3_pierwszy.gcode"), 60, "pierwszy wydrukowany")
    sprawdz(not k.stan()["zadania"], "nic nie uzbrojone")
    return "Orca (Printing) i Cura (Paused) -> kolejka + upload_bez_startu; w trakcie uruchamiania innego druku -> kolejka ('%s')" % w[-1]["przyczyna"]


def t22_przypadek4_start_nieudany(k):
    """1.2.0 przypadek 4: start nieudany (brak filamentu, blad czujnika, brak Operational) -> kolejka + webhook jak w 1.1.0."""
    drukarka_wylaczona(k)
    zamknij_wszystkie(k)
    WEBHOOK.clear()
    # Orca, drukarka wylaczona, brak filamentu -> sciezka startu konczy sie bledem
    czujnik(1)
    czekaj(lambda: k.stan()["filament"] == "brak", 5, "brak")
    upload_kluczem("Orca", "p4_orca.gcode", gcode_krotki(), print_=True)
    czekaj(lambda: jest("kolejka/p4_orca.gcode") and not jest("p4_orca.gcode"), 30, "Orca -> kolejka")
    sprawdz("filament_brak_start" in webhook_zdarzenia(), "webhook filament_brak_start")
    p = czekaj(lambda: [x for x in powiadomienia(k) if "p4_orca" in x["tekst"]], 5, "okienko p4_orca")
    sprawdz(p and p[0]["tytul"] == "Start nieudany – plik w kolejce" and "brak filamentu" in p[0]["tekst"], "okienko: %s" % p)
    # Cura, drukarka gotowa, brak filamentu -> blokada w before_request (plik zapisany bez startu)
    k.post("/api/settings", json={"plugins": {"d3d_drukarka": {"bezczynnosc_min": 60}}})
    czujnik(0)
    czekaj(lambda: k.stan()["filament"] == "jest", 5, "jest")
    k.cmd("wlacz")
    czekaj(lambda: k.stan_drukarki() == "OPERATIONAL", 30, "gotowa")
    czujnik(1)
    czekaj(lambda: k.stan()["filament"] == "brak", 5, "brak 2")
    WEBHOOK.clear()
    r = upload_kluczem("Cura", "p4_cura.gcode", gcode_krotki(), print_=True)
    sprawdz(r.json().get("effectivePrint") is False, "bez startu")
    czekaj(lambda: jest("kolejka/p4_cura.gcode"), 10, "Cura -> kolejka")
    sprawdz("filament_brak_start" in webhook_zdarzenia(), "webhook filament_brak_start (Cura)")
    # blad czujnika
    czujnik("x")
    czekaj(lambda: k.stan()["filament"] == "blad", 5, "blad czujnika")
    upload_kluczem("Orca", "p4_blad.gcode", gcode_krotki(), print_=True)
    czekaj(lambda: jest("kolejka/p4_blad.gcode"), 10, "blad czujnika -> kolejka")
    p = czekaj(lambda: [x for x in powiadomienia(k) if "p4_blad" in x["tekst"]], 5, "okienko p4_blad")
    sprawdz(p and "czujnik filamentu: blad" in p[0]["tekst"], "okienko: %s" % p)
    czujnik(0)
    czekaj(lambda: k.stan()["filament"] == "jest", 5, "jest 2")
    k.post("/api/settings", json={"plugins": {"d3d_drukarka": {"bezczynnosc_min": 8}}})
    # brak "Operational": Virtual Printer wylaczony, limit 30 s
    drukarka_wylaczona(k)
    WEBHOOK.clear()
    k.post("/api/settings", json={"plugins": {"virtual_printer": {"enabled": False}}})
    try:
        upload_kluczem("Cura", "p4_operational.gcode", gcode_krotki(), print_=True)
        czekaj(lambda: jest("kolejka/p4_operational.gcode"), 70, "brak Operational -> kolejka", krok=1)
    finally:
        k.post("/api/settings", json={"plugins": {"virtual_printer": {"enabled": True}}})
    w = [x for x in WEBHOOK if x["zdarzenie"] == "start_nieudany"]
    sprawdz(w and "Operational" in w[-1]["przyczyna"], "webhook start_nieudany: %s" % w)
    sprawdz(not k.stan()["zadania"], "nic nie uzbrojone")
    return "brak filamentu (wylaczona: Orca; gotowa: Cura), blad czujnika, brak Operational -> kolejka + webhooki jak w 1.1.0, okienko 'Start nieudany – plik w kolejce'"


def t23_inne_zrodla_bez_zmian(k):
    """1.2.0: upload ze strony WWW (sesja) i innym kluczem - bez przenoszenia; okienka zamykane przez API."""
    drukarka_wylaczona(k)
    zamknij_wszystkie(k)
    k.upload("www_bez_startu.gcode", gcode_krotki())
    upload_kluczem("HomeAssistant", "ha_bez_startu.gcode", gcode_krotki())
    time.sleep(4)
    sprawdz(jest("www_bez_startu.gcode") and jest("ha_bez_startu.gcode"), "zostaja w glownym folderze")
    sprawdz(not jest("kolejka/www_bez_startu.gcode") and not jest("kolejka/ha_bez_startu.gcode"), "nie ma w kolejce")
    # inny klucz, udany druk -> zostaje w glownym folderze (nie ze slicera)
    upload_kluczem("HomeAssistant", "ha_druk.gcode", gcode_dlugi(3), print_=True)
    czekaj(lambda: k.stan_drukarki() == "PRINTING", 40, "druk HA")
    czekaj(lambda: k.stan_drukarki() == "OPERATIONAL", 60, "koniec druku HA")
    time.sleep(3)
    sprawdz(jest("ha_druk.gcode") and not jest("wydrukowane/ha_druk.gcode"), "druk innym kluczem zostaje w glownym folderze")
    # inny klucz w trakcie druku -> bez przenoszenia, informacja + webhook
    k.upload("trwa_p5.gcode", gcode_dlugi(60), print_=True)
    czekaj(lambda: k.stan_drukarki() == "PRINTING", 20, "druk")
    WEBHOOK.clear()
    upload_kluczem("HomeAssistant", "ha_w_druku.gcode", gcode_krotki(), print_=True)
    czekaj(lambda: "upload_bez_startu" in webhook_zdarzenia(), 10, "webhook")
    time.sleep(2)
    sprawdz(jest("ha_w_druku.gcode") and not jest("kolejka/ha_w_druku.gcode"), "inny klucz w druku - bez przenoszenia")
    p = powiadomienia(k)
    sprawdz(p and p[-1]["tytul"] == "Plik zapisany bez startu", "okienko informacyjne: %s" % p)
    k.job("cancel")
    czekaj(lambda: k.stan_drukarki() == "OPERATIONAL", 30, "anulowano")
    # zamykanie okienek
    pid = p[-1]["id"]
    sprawdz(k.cmd("zamknij_powiadomienie", id=pid).status_code == 200, "zamknij")
    sprawdz(pid not in [x["id"] for x in powiadomienia(k)], "okienko zamkniete")
    sprawdz(k.post("/api/plugin/d3d_drukarka", json={"command": "przenies_do_kolejki", "plik": "x"}).status_code == 400,
            "komenda przenies_do_kolejki usunieta (400)")
    return "strona WWW i klucz HomeAssistant: bez przenoszenia (takze po udanym druku); okienko informacyjne + webhook w trakcie druku; zamknij_powiadomienie po id"


# ----------------------------------------------------------------------------- 1.2.1: druk przerwany bez zdarzenia konca

TYTUL_PRZERWANY = "Druk przerwany – sprawdź stół"


def dane_wtyczki():
    with open(os.path.join(DANE, "dane.json"), encoding="utf-8") as f:
        return json.load(f)


def druk_ze_slicera_z_zadaniami(k, nazwa, znacznik=True):
    """Zadania A i C uzbrojone przed drukiem, druk prosto ze slicera (Orca); proba uzbrojenia B W TRAKCIE druku.

    Wszystkie na przyszla godzine. 1.2.1: B bylo przyjmowane (luka z odpowiedzi 2231).
    1.2.2: uzbrojenie B w trakcie druku -> 409; zwracane id A i C (C zamiast B - dwa zadania do wstrzymania).
    """
    drukarka_wylaczona(k)
    for z in k.stan()["powiadomienia"]:
        k.cmd("zamknij_powiadomienie", id=z["id"])
    k.upload(nazwa + "_A.gcode", gcode_krotki(), sciezka="kolejka")
    k.upload(nazwa + "_B.gcode", gcode_krotki(), sciezka="kolejka")
    ra = k.cmd("uzbroj", plik=nazwa + "_A.gcode", tryb="start_o", czas=czas_iso(600), stol_pusty_potwierdzony=True)
    sprawdz(ra.status_code == 200, "uzbroj A: %s" % ra.text)
    rc = k.cmd("uzbroj", plik=nazwa + "_B.gcode", tryb="start_o", czas=czas_iso(900), stol_pusty_potwierdzony=True)
    sprawdz(rc.status_code == 200, "uzbroj C (plik B, przed drukiem): %s" % rc.text)
    time.sleep(1.1)
    upload_kluczem("Orca", nazwa + ".gcode", gcode_dlugi(120), print_=True)
    czekaj(lambda: k.stan_drukarki() == "PRINTING", 60, "druk ze slicera ruszyl")
    if znacznik:  # False: sprawdzanie wersji 1.2.0 (bez znacznika)
        czekaj(lambda: (dane_wtyczki().get("druk_w_toku") or {}).get("plik") == nazwa + ".gcode", 10, "znacznik druk_w_toku")
    czekaj(lambda: nazwa + ".gcode" in dane_wtyczki().get("ze_slicera", []), 10, "znacznik ze_slicera")
    time.sleep(1.1)
    przed = k.stan()["zadania"]
    rb = k.cmd("uzbroj", plik=nazwa + "_B.gcode", tryb="start_o", czas=czas_iso(600), stol_pusty_potwierdzony=True)
    sprawdz(rb.status_code == 409 and rb.json()["error"].startswith("trwa druk – stół nie jest pusty"),
            "1.2.2: uzbroj B w trakcie druku -> 409: %s %s" % (rb.status_code, rb.text))
    sprawdz(k.stan()["zadania"] == przed, "zadania bez zmian po odmowie")
    time.sleep(3)  # kilka sekund druku
    return ra.json()["zadanie"]["id"], rc.json()["zadanie"]["id"]


def sprawdz_po_przerwaniu(k2, nazwa, ida, idb):
    zad = {z["id"]: z for z in k2.stan()["zadania"]}
    sprawdz(zad[ida]["stan"] == "wstrzymane", "A (uzbrojone przed drukiem) -> wstrzymane: %s" % zad[ida])
    sprawdz(zad[idb]["stan"] == "wstrzymane", "C (uzbrojone przed drukiem, pozniejsza godzina) -> wstrzymane: %s" % zad[idb])
    sprawdz("druk przerwany" in (zad[idb]["przyczyna"] or ""), "przyczyna: %s" % zad[idb]["przyczyna"])
    w = czekaj(lambda: [x for x in WEBHOOK if x["zdarzenie"] == "druk_przerwany"], 15, "webhook druk_przerwany")[-1]
    sprawdz(w["plik"] == nazwa + ".gcode", "webhook plik: %s" % w)
    sprawdz(w.get("czas_startu") and w.get("czas_wykrycia") and w["czas_wykrycia"] > w["czas_startu"], "webhook czasy: %s" % w)
    sprawdz(w.get("wstrzymane_zadania") == 2, "webhook liczba wstrzymanych: %s" % w)
    p = [x for x in k2.stan()["powiadomienia"] if x["tytul"] == TYTUL_PRZERWANY]
    sprawdz(len(p) == 1 and p[0]["poziom"] == "error" and p[0]["plik"] == nazwa + ".gcode", "okienko: %s" % p)
    d = dane_wtyczki()
    sprawdz(d.get("druk_w_toku") is None, "znacznik skasowany po obsludze: %s" % d.get("druk_w_toku"))
    sprawdz(nazwa + ".gcode" not in d.get("ze_slicera", []), "znacznik ze_slicera zdjety")
    sprawdz(os.path.exists(os.path.join(UPLOADS, nazwa + ".gcode")), "plik przerwanego druku zostaje na miejscu")
    time.sleep(3)
    sprawdz(len([x for x in WEBHOOK if x["zdarzenie"] == "druk_przerwany"]) == 1, "jeden webhook druk_przerwany")
    # okienko trwale - po ponownym otwarciu nadal jest, znika dopiero po zamknieciu
    sprawdz([x for x in Klient().stan()["powiadomienia"] if x["tytul"] == TYTUL_PRZERWANY], "okienko trwale (nowa sesja)")
    k2.cmd("zamknij_powiadomienie", id=p[0]["id"])
    sprawdz(not [x for x in k2.stan()["powiadomienia"] if x["tytul"] == TYTUL_PRZERWANY], "okienko zamkniete")
    # ponowne potwierdzenie stolu przywraca zadanie
    r = k2.cmd("potwierdz", id=idb, czas=czas_iso(600), stol_pusty_potwierdzony=True)
    sprawdz(r.status_code == 200 and r.json()["zadanie"]["stan"] == "uzbrojone", "ponowne potwierdzenie: %s" % r.text)
    for zid in (ida, idb):
        k2.cmd("anuluj", id=zid)
    return w


def t24_restart_w_trakcie_druku(k):
    """1.2.1: restart OctoPrint (SIGINT, czyste zamkniecie) w trakcie druku -> zadania wstrzymane, webhook, okienko."""
    ida, idb = druk_ze_slicera_z_zadaniami(k, "przerwany_restart")
    WEBHOOK.clear()
    Serwer.stop()
    zdarzenia_przy_zamknieciu = webhook_zdarzenia()
    Serwer.start()
    k2 = Klient()
    w = sprawdz_po_przerwaniu(k2, "przerwany_restart", ida, idb)
    return "uzbrojenie w trakcie druku 409; zamkniecie: webhooki %s; po starcie: A i C wstrzymane, webhook %s/%s/%s, okienko trwale, ze_slicera zdjety, plik zostaje" % (
        zdarzenia_przy_zamknieciu, w["zdarzenie"], w["czas_startu"], w["czas_wykrycia"]
    ), k2


def t25_kill9_w_trakcie_druku(k):
    """1.2.1: kill -9 procesu OctoPrint w trakcie druku -> zadania wstrzymane, webhook, okienko."""
    ida, idb = druk_ze_slicera_z_zadaniami(k, "przerwany_kill9")
    WEBHOOK.clear()
    os.killpg(Serwer.proc.pid, signal.SIGKILL)
    Serwer.proc.wait()
    Serwer.proc = None
    zdarzenia_przy_zabiciu = webhook_zdarzenia()
    Serwer.start()
    k2 = Klient()
    w = sprawdz_po_przerwaniu(k2, "przerwany_kill9", ida, idb)
    return "uzbrojenie w trakcie druku 409; kill -9: webhooki %s; po starcie: A i C wstrzymane, webhook %s, okienko trwale, ze_slicera zdjety" % (
        zdarzenia_przy_zabiciu, w["zdarzenie"]
    ), k2


def t26_restart_bez_druku(k):
    """1.2.1: druk zakonczony (DONE) i anulowany (CANCELLED) kasuja znacznik; restart bez druku -> bez zmian."""
    drukarka_wylaczona(k)
    for z in k.stan()["powiadomienia"]:
        k.cmd("zamknij_powiadomienie", id=z["id"])
    k.upload("bez_druku_zad.gcode", gcode_krotki(), sciezka="kolejka")
    r = k.cmd("uzbroj", plik="bez_druku_zad.gcode", tryb="start_o", czas=czas_iso(600), stol_pusty_potwierdzony=True)
    zid = r.json()["zadanie"]["id"]
    # druk anulowany (zadanie traci potwierdzenie z reguly 1.2.0 - potwierdzamy ponownie po nim)
    k.upload("bez_druku_anul.gcode", gcode_dlugi(60), print_=True)
    czekaj(lambda: k.stan_drukarki() == "PRINTING", 60, "druk")
    czekaj(lambda: dane_wtyczki().get("druk_w_toku"), 10, "znacznik przy PRINT_STARTED")
    k.job("cancel")
    czekaj(lambda: dane_wtyczki().get("druk_w_toku") is None, 30, "znacznik skasowany przy CANCELLED")
    # druk udany
    czekaj(lambda: k.stan_drukarki() == "OPERATIONAL", 30, "po anulowaniu")
    mesh = k.stan()["mesh"]["licznik"]
    start_przed = dane_wtyczki().get("ostatni_start_druku", 0)
    k.upload("bez_druku_ok.gcode", gcode_krotki(), print_=True)
    czekaj(lambda: k.stan()["mesh"]["licznik"] == mesh + 1, 60, "druk udany (PRINT_DONE)")
    sprawdz(dane_wtyczki().get("ostatni_start_druku", 0) > start_przed, "druk udany wystartowal")
    czekaj(lambda: dane_wtyczki().get("druk_w_toku") is None, 10, "znacznik skasowany przy DONE")
    r = k.cmd("potwierdz", id=zid, czas=czas_iso(600), stol_pusty_potwierdzony=True)
    sprawdz(r.status_code == 200, "potwierdzenie po drukach")
    WEBHOOK.clear()
    Serwer.stop()
    Serwer.start()
    k2 = Klient()
    time.sleep(3)
    zad = {z["id"]: z for z in k2.stan()["zadania"]}
    sprawdz(zad[zid]["stan"] == "uzbrojone", "zadanie nadal uzbrojone: %s" % zad[zid])
    sprawdz("druk_przerwany" not in webhook_zdarzenia(), "brak webhooka druk_przerwany: %s" % webhook_zdarzenia())
    sprawdz(not [x for x in k2.stan()["powiadomienia"] if x["tytul"] == TYTUL_PRZERWANY], "brak okienka")
    k2.cmd("anuluj", id=zid)
    return "CANCELLED i DONE kasuja znacznik; restart bez druku: zadanie uzbrojone, bez webhooka i okienka", k2


# ----------------------------------------------------------------------------- 1.2.2: blokada potwierdzenia stolu w trakcie druku

BLOKADA = "trwa druk – stół nie jest pusty"


def odmowa(k, zid, plik_kolejki, gdzie):
    """uzbroj i potwierdz -> 409 z komunikatem blokady; zadania bez zmian. Zwraca tekst bledu."""
    przed = k.stan()["zadania"]
    r1 = k.cmd("uzbroj", plik=plik_kolejki, tryb="start_o", czas=czas_iso(600), stol_pusty_potwierdzony=True)
    r2 = k.cmd("potwierdz", id=zid, czas=czas_iso(600), stol_pusty_potwierdzony=True)
    r3 = k.cmd("uzbroj", plik=plik_kolejki, tryb="teraz", stol_pusty_potwierdzony=True)
    po = k.stan()
    for r, n in ((r1, "uzbroj start_o"), (r2, "potwierdz"), (r3, "uzbroj teraz")):
        sprawdz(r.status_code == 409 and r.json().get("error", "").startswith(BLOKADA),
                "%s: %s -> %s %s" % (gdzie, n, r.status_code, r.text))
    # potwierdzenie_wazne jest liczone na biezaco (zmienia sie w chwili startu druku) - porownujemy zapisane pola
    bez = lambda lista: [{x: v for x, v in z.items() if x != "potwierdzenie_wazne"} for z in lista]  # noqa: E731
    sprawdz(bez(po["zadania"]) == bez(przed), "%s: zadania bez zmian" % gdzie)
    sprawdz((po["blokada_stolu"] or "").startswith(BLOKADA), "%s: blokada_stolu w GET: %s" % (gdzie, po["blokada_stolu"]))
    return r2.json()["error"]


def przyjete(k, zid, gdzie):
    r = k.cmd("potwierdz", id=zid, czas=czas_iso(600), stol_pusty_potwierdzony=True)
    sprawdz(r.status_code == 200 and r.json()["zadanie"]["stan"] == "uzbrojone", "%s: potwierdz -> %s %s" % (gdzie, r.status_code, r.text))
    sprawdz(k.stan()["blokada_stolu"] is None, "%s: blokada_stolu pusta" % gdzie)
    return r


def t27_blokada_stolu_stany(k):
    """1.2.2: potwierdz/uzbroj -> 409 w sciezce startu, Printing, Paused, Cancelling; po CANCELLED, FAILED, DONE -> przyjete."""
    drukarka_wylaczona(k)
    for z in k.stan()["powiadomienia"]:
        k.cmd("zamknij_powiadomienie", id=z["id"])
    k.upload("blok_zad.gcode", gcode_krotki(), sciezka="kolejka")
    k.upload("blok_inne.gcode", gcode_krotki(), sciezka="kolejka")
    r = k.cmd("uzbroj", plik="blok_zad.gcode", tryb="start_o", czas=czas_iso(600), stol_pusty_potwierdzony=True)
    zid = r.json()["zadanie"]["id"]
    sprawdz(k.stan()["blokada_stolu"] is None, "bez druku: brak blokady")
    wyniki = []
    # sciezka startu wtyczki (wlaczanie zasilania, czekanie 5 s, laczenie) - drukarka jeszcze nie drukuje
    k.upload("blok_druk.gcode", gcode_dlugi(60), print_=True)
    czekaj(lambda: k.stan()["start_w_toku"], 3, "sciezka startu")
    sprawdz(k.stan_drukarki() not in ("PRINTING", "STARTING"), "jeszcze nie drukuje")
    wyniki.append("start: " + odmowa(k, zid, "blok_inne.gcode", "sciezka startu"))
    czekaj(lambda: k.stan_drukarki() == "PRINTING", 40, "druk")
    wyniki.append("druk: " + odmowa(k, zid, "blok_inne.gcode", "Printing"))
    k.job("pause")
    czekaj(lambda: k.stan_drukarki() == "PAUSED", 20, "pauza")
    wyniki.append("pauza: " + odmowa(k, zid, "blok_inne.gcode", "Paused"))
    k.post("/api/job", json={"command": "pause", "action": "resume"})
    czekaj(lambda: k.stan_drukarki() == "PRINTING", 20, "wznowienie")
    # CANCELLED; probujemy trafic w stan Cancelling (Virtual Printer zwykle przechodzi go w ulamku sekundy)
    k.job("cancel")
    t0 = time.time()
    w_cancelling = None
    while time.time() - t0 < 5:
        sid = k.stan_drukarki()
        if sid == "CANCELLING":
            w_cancelling = odmowa(k, zid, "blok_inne.gcode", "Cancelling")
            break
        if sid == "OPERATIONAL":
            break
    wyniki.append("cancelling: " + (w_cancelling or "stan nie zlapany (za krotki)"))
    czekaj(lambda: k.stan_drukarki() == "OPERATIONAL" and dane_wtyczki().get("druk_w_toku") is None, 30, "po anulowaniu")
    przyjete(k, zid, "po PRINT_CANCELLED")
    # FAILED: rozlaczenie drukarki w trakcie druku
    WEBHOOK.clear()
    k.upload("blok_fail.gcode", gcode_dlugi(60), print_=True)
    czekaj(lambda: k.stan_drukarki() == "PRINTING", 30, "druk do FAILED")
    odmowa(k, zid, "blok_inne.gcode", "Printing (przed FAILED)")
    k.post("/api/connection", json={"command": "disconnect"})
    w = czekaj(lambda: [x for x in WEBHOOK if x["zdarzenie"] == "druk_anulowany" and (x["przyczyna"] or "").startswith("nieudany")],
               20, "PRINT_FAILED (webhook druk_anulowany 'nieudany')")
    czekaj(lambda: dane_wtyczki().get("druk_w_toku") is None, 10, "znacznik skasowany po FAILED")
    przyjete(k, zid, "po PRINT_FAILED")
    # DONE
    k.cmd("wlacz")
    czekaj(lambda: k.stan_drukarki() == "OPERATIONAL", 40, "ponowne polaczenie")
    mesh = k.stan()["mesh"]["licznik"]
    k.upload("blok_done.gcode", gcode_krotki(), print_=True)
    czekaj(lambda: k.stan()["mesh"]["licznik"] == mesh + 1, 60, "PRINT_DONE")
    czekaj(lambda: dane_wtyczki().get("druk_w_toku") is None and k.stan_drukarki() == "OPERATIONAL", 20, "po DONE")
    przyjete(k, zid, "po PRINT_DONE")
    r = k.cmd("uzbroj", plik="blok_inne.gcode", tryb="start_o", czas=czas_iso(600), stol_pusty_potwierdzony=True)
    sprawdz(r.status_code == 200, "uzbroj po DONE: %s" % r.text)
    for z in k.stan()["zadania"]:
        k.cmd("anuluj", id=z["id"])
    return "; ".join(wyniki) + "; FAILED: %s; po CANCELLED/FAILED/DONE przyjete" % w[-1]["przyczyna"]


def t28_scenariusz_2231_niemozliwy(k):
    """1.2.2: potwierdzenie w trakcie druku -> koniec druku -> start zadania: niemozliwe (odmowa, nic nie startuje)."""
    drukarka_wylaczona(k)
    k.upload("noc.gcode", gcode_krotki(), sciezka="kolejka")
    k.upload("wstrz.gcode", gcode_krotki(), sciezka="kolejka")
    # zadanie wstrzymane: uzbrojone, potem inny druk
    r = k.cmd("uzbroj", plik="wstrz.gcode", tryb="start_o", czas=czas_iso(600), stol_pusty_potwierdzony=True)
    zid = r.json()["zadanie"]["id"]
    k.upload("trwa.gcode", gcode_dlugi(15), print_=True)
    czekaj(lambda: k.stan_drukarki() == "PRINTING", 40, "druk")
    # w trakcie druku: uzbrojenie na godzine tuz po koncu druku i ponowne potwierdzenie - odmowa
    r1 = k.cmd("uzbroj", plik="noc.gcode", tryb="start_o", czas=czas_iso(30), stol_pusty_potwierdzony=True)
    r2 = k.cmd("potwierdz", id=zid, czas=czas_iso(30), stol_pusty_potwierdzony=True)
    sprawdz(r1.status_code == 409 and r2.status_code == 409, "odmowa w trakcie druku: %s %s" % (r1.status_code, r2.status_code))
    czekaj(lambda: k.stan()["mesh"]["licznik"] >= 0 and k.stan_drukarki() == "OPERATIONAL", 60, "koniec druku")
    start_po = dane_wtyczki().get("ostatni_start_druku")
    time.sleep(40)  # minela godzina, na ktora probowano uzbroic
    sprawdz(dane_wtyczki().get("ostatni_start_druku") == start_po, "po koncu druku nic nie wystartowalo")
    sprawdz(os.path.exists(os.path.join(UPLOADS, "kolejka", "noc.gcode")), "noc.gcode nadal w kolejce")
    zad = [z for z in k.stan()["zadania"] if z["plik"] == "kolejka/noc.gcode"]
    sprawdz(not zad, "zadanie noc.gcode nie powstalo")
    z = [z for z in k.stan()["zadania"] if z["id"] == zid][0]
    sprawdz(z["stan"] == "wstrzymane" or not z["potwierdzenie_wazne"], "wstrz.gcode nie ma waznego potwierdzenia: %s" % z)
    k.cmd("anuluj", id=zid)
    return "uzbroj i potwierdz w trakcie druku -> 409; 40 s po koncu druku nic nie wystartowalo, noc.gcode w kolejce"


TESTY = [
    t01_upload_start_wylaczona,
    t02_upload_bez_startu_wylaczona,
    t03_upload_start_brak_filamentu_wylaczona,
    t04_start_wlaczona_brak_filamentu,
    t05_auto_wylaczenie,
    t06_auto_wylaczenie_blokada_pauzy,
    t07_filtr_czujnika,
    t08_pauza_bez_petli,
    t09_pauza_reczna_brak_drugiej,
    t10_kolejka_wydrukowane,
    t11_uzbrajanie_walidacja,
    t12_regula_pustego_stolu,
    t13_dwa_zadania,
    t14_restart,
    t15_licznik_mesha,
    t16_api_klucz_aplikacji,
    t17_webhook_tresc,
    t18_blad_czujnika,
    t20_czasy_w_ustawieniach,
    t19_przypadek1_zaladuj,
    t20b_przypadek2_druk_ruszyl,
    t21_przypadek3_zajeta,
    t22_przypadek4_start_nieudany,
    t23_inne_zrodla_bez_zmian,
    t24_restart_w_trakcie_druku,
    t25_kill9_w_trakcie_druku,
    t26_restart_bez_druku,
    t27_blokada_stolu_stany,
    t28_scenariusz_2231_niemozliwy,
]


def ustaw_webhook(k):
    r = k.post(
        "/api/settings",
        json={
            "plugins": {
                "d3d_drukarka": {
                    "ha_powiadomienia": True,
                    "ha_webhook": "http://127.0.0.1:8765/api/webhook/test",
                    # 1.1.0: czasy z ustawien - minimalne dozwolone; w trybie SKROC "minuta" bezczynnosci = 1 s
                    "czas_po_wlaczeniu_s": 5,
                    "limit_operational_s": 30,
                    "bezczynnosc_min": 8,
                },
                "classicwebcam": {"snapshot": "http://127.0.0.1:8765/snapshot.jpg"},
            }
        },
    )
    r.raise_for_status()
    # domyslne polaczenie (jak "Set as default connection settings" w interfejsie WWW, ktory wysyla
    # naglowek wersji API 2.0 - bez niego OctoPrint 2.0.2 uzywa starego formatu i zapisuje puste parametry)
    r = k.post(
        "/api/connection",
        json={"command": "connect", "connector": "serial", "parameters": {"port": "VIRTUAL", "baudrate": 250000}, "save": True},
        headers={"X-OctoPrint-Api-Version": "2.0.0"},
    )
    r.raise_for_status()
    time.sleep(3)
    k.post("/api/connection", json={"command": "disconnect"})
    time.sleep(2)


def przygotuj():
    """Czysty start: dane wtyczki i pliki z poprzednich przebiegow; webhook HA i kamera testowa."""
    for p in (DANE, UPLOADS):
        if os.path.isdir(p):
            shutil.rmtree(p)
    serwer_ha = http.server.HTTPServer(("127.0.0.1", 8765), HakHA)
    threading.Thread(target=serwer_ha.serve_forever, daemon=True).start()
    return serwer_ha


def main():
    wybrane = sys.argv[1:]
    serwer_ha = przygotuj()
    Serwer.start()
    k = Klient()
    ustaw_webhook(k)
    utworz_klucze(k)
    try:
        for t in TESTY:
            if wybrane and not any(t.__name__.startswith(w) for w in wybrane):
                continue
            t0 = time.time()
            try:
                wynik = t(k)
                if isinstance(wynik, tuple):
                    wynik, k = wynik
                WYNIKI.append((t.__name__, "OK", wynik, time.time() - t0))
                print("OK    %s (%.0f s): %s" % (t.__name__, time.time() - t0, wynik), flush=True)
            except Exception as e:
                WYNIKI.append((t.__name__, "BLAD", "%s" % e, time.time() - t0))
                print("BLAD  %s: %s" % (t.__name__, e), flush=True)
                traceback.print_exc()
                if Serwer.proc is None:
                    Serwer.start()
                k = Klient()
    finally:
        Serwer.stop()
        serwer_ha.shutdown()
    with open(srodowisko.plik_wyniku("wyniki_integracja.json"), "w") as f:
        json.dump([{"test": n, "wynik": w, "opis": o, "czas_s": round(c, 1)} for n, w, o, c in WYNIKI], f, ensure_ascii=False, indent=1)
    bledy = [w for w in WYNIKI if w[1] != "OK"]
    print("\nPODSUMOWANIE: %d OK, %d BLAD" % (len(WYNIKI) - len(bledy), len(bledy)))
    return 1 if bledy else 0


if __name__ == "__main__":
    sys.exit(main())
