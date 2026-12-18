# D3D Drukarka (OctoPrint 2.0.2)

Wtyczka OctoPrint dla jednej drukarki (Ender 3 V2 użytkownika, projekt Druk 3d). Zastępuje PSU Control + PSU Control - RPi.GPIO, Filament Sensor Simplified i Print Scheduler.

- Zasilanie: przekaźnik BCM 4 (aktywny niski), przycisk na pasku, wspólna ścieżka startu (włącz → 15 s → połącz → Operational ≤ 60 s → filament → start), automatyczne wyłączenie po 30 min bez druku przy < 40 °C.
- Czujnik filamentu: BCM 22 przez lgpio, odczyt co 0,5 s, zmiana po 4 zgodnych odczytach, pauza OctoPrint przy końcu filamentu, ochrona przed pętlą pauz.
- Kolejka: folder `kolejka`, zakładka „Kolejka”, start teraz / o godzinie / koniec o godzinie, reguła pustego stołu, przeniesienie do `wydrukowane`.
- Licznik mesha (próg 20, zerowanie przez `G29 P1`), webhook HA, API dla HA.

1.2.3: aktualizacje przez OctoPrint → Software Update (hook `octoprint.plugin.softwareupdate.check_config`, typ `github_release`, repo `gzeszu/octoprint-d3d-drukarka`): nowa wersja = nowy GitHub Release z załącznikiem `d3d_drukarka.zip` (tworzy go GitHub Actions po tagu `vX.Y.Z`). Pierwsza instalacja: Plugin Manager → „…from URL” `https://github.com/gzeszu/octoprint-d3d-drukarka/releases/latest/download/d3d_drukarka.zip`. Druk, czujnik i kolejka bez zmian.

1.2.2: potwierdzenie pustego stołu i uzbrajanie (`potwierdz`, `uzbroj`, te same przyciski w zakładce) zablokowane w trakcie druku — HTTP 409 „trwa druk – stół nie jest pusty (…)”, gdy drukarka jest w stanie Starting/Printing/Pausing/Paused/Resuming/Cancelling/Finishing, trwa ścieżka startu wtyczki albo jest znacznik „druk w toku”; pole `blokada_stolu` w stanie (GET), przyciski nieaktywne z podpowiedzią.

1.2.1: druk przerwany bez zdarzenia końca (zanik prądu, restart lub zabicie OctoPrint w trakcie druku) — znacznik „druk w toku” w `dane.json` od `PRINT_STARTED` do `PRINT_DONE`/`FAILED`/`CANCELLED`; obecny przy starcie wtyczki → wszystkie zadania uzbrojone wstrzymane, webhook `druk_przerwany` (pola `czas_startu`, `czas_wykrycia`, `wstrzymane_zadania`), trwałe okienko „Druk przerwany – sprawdź stół”, plik traci znacznik „ze slicera”.

1.2.0: pliki ze slicera (klucze aplikacji `Orca`, `Cura` — stała `KLUCZE_SLICERA`) trafiają same do `kolejka`, gdy przyszły bez startu, przy zajętej drukarce albo przy nieudanym starcie (okienko do zamknięcia, webhooki `upload_bez_startu` / `filament_brak_start` / `start_nieudany`); udany wydruk prosto ze slicera → `wydrukowane`.

1.1.0: webhook `upload_bez_startu`; trzy czasy (czekanie po włączeniu 5–60 s, limit „Operational” 30–180 s, wyłączenie po bezczynności 5–240 min) w ustawieniach, z walidacją w API.

Pozostałe stałe (piny, temperatura 40 °C, filtr, akcja końca filamentu, próg mesha) — na początku `octoprint_d3d_drukarka/__init__.py`.
Instrukcja: `instrukcja-wdrozenia-wtyczki.md`. Specyfikacja: `wtyczka-psu-czujnik-v2.md` (projekt Druk 3d).

Licencja: AGPLv3. Wzory (pomysły): kantlivelong/OctoPrint-PSUControl, jescholl/OctoPrint-PSUControl (AGPLv3), LuckyX182/Filament_sensor_simplified, jneilliii/OctoPrint-PrintScheduler. Kod napisany od nowa, bez kopiowania fragmentów.
