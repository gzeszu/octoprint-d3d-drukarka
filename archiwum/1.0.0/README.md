# D3D Drukarka (OctoPrint 2.0.2)

Wtyczka OctoPrint dla jednej drukarki (Ender 3 V2 użytkownika, projekt Druk 3d). Zastępuje PSU Control + PSU Control - RPi.GPIO, Filament Sensor Simplified i Print Scheduler.

- Zasilanie: przekaźnik BCM 4 (aktywny niski), przycisk na pasku, wspólna ścieżka startu (włącz → 15 s → połącz → Operational ≤ 60 s → filament → start), automatyczne wyłączenie po 30 min bez druku przy < 40 °C.
- Czujnik filamentu: BCM 22 przez lgpio, odczyt co 0,5 s, zmiana po 4 zgodnych odczytach, pauza OctoPrint przy końcu filamentu, ochrona przed pętlą pauz.
- Kolejka: folder `kolejka`, zakładka „Kolejka”, start teraz / o godzinie / koniec o godzinie, reguła pustego stołu, przeniesienie do `wydrukowane`.
- Licznik mesha (próg 20, zerowanie przez `G29 P1`), webhook HA, API dla HA.

Stałe (piny, czasy, temperatury, filtr, akcja końca filamentu, próg) — na początku `octoprint_d3d_drukarka/__init__.py`.
Instrukcja: `instrukcja-wdrozenia-wtyczki.md`. Specyfikacja: `wtyczka-psu-czujnik-v2.md` (projekt Druk 3d).

Licencja: AGPLv3. Wzory (pomysły): kantlivelong/OctoPrint-PSUControl, jescholl/OctoPrint-PSUControl (AGPLv3), LuckyX182/Filament_sensor_simplified, jneilliii/OctoPrint-PrintScheduler. Kod napisany od nowa, bez kopiowania fragmentów.
