# octoprint-d3d-drukarka

Wtyczka OctoPrint **D3D Drukarka** (zasilanie przez przekaźnik, czujnik filamentu, kolejka z regułą pustego stołu, licznik mesha, webhook Home Assistant) dla Ender 3 V2 na Raspberry Pi z OctoPi, oraz skrypt synchronizacji G-code z Dysku Google na Pi. Projekt Druk 3d (D3D); kod utrzymuje Claude Code (CC) na claude-server.

| Folder / plik | Zawartość |
|---|---|
| `d3d_drukarka/` | wtyczka (opis zmian wersji: `d3d_drukarka/README.md`) |
| `sync-gcode-pi/` | skrypt synchronizacji Dysk → Pi + timer systemd |
| `pakuj.py` | budowanie paczek `.zip` do `dist/` |
| `docs/instrukcja-wdrozenia-wtyczki.md` | instrukcja wdrożenia; zamiast adresu IP Pi znacznik `<adres-IP-Pi>` |
| `publikuj_instrukcje.py` | wersja instrukcji dla użytkownika (z adresem Pi z `lokalne.ini`) do `dist/` |
| `.gitleaks.toml` | reguły skanu tajnych danych |

Instalacja na Pi: z paczki `.zip` (OctoPrint → Plugin Manager → „…from an uploaded file”), według instrukcji wdrożenia w folderze `gcode-cc` na Dysku. Paczki `.zip`, pliki `.gcode`, `.3mf` i środowiska testowe nie trafiają do repo (`.gitignore`).

## Budowanie paczki

```
python3 -I pakuj.py
```
Tworzy `dist/d3d_drukarka-<wersja>.zip` (wersja z `d3d_drukarka/setup.py`) i `dist/sync-gcode-pi.zip` oraz wypisuje ich sumy sha256. Paczka jest powtarzalna: ta sama treść daje ten sam plik i tę samą sumę. Paczkę po tagu wersji zapisuje się do `gcode-cc`.

## Testy

Środowisko (CLAUDE.md v9): `~/AI/test/srodowisko/octoprint-2.0.2/venv` (OctoPrint 2.0.2) i wzorzec testowego OctoPrinta `…/octoprint-test-wzor` — inne miejsca przez `D3D_VENV`, `D3D_WZORZEC` (opis w `testy/srodowisko.py`). Wyniki, logi, zrzuty i kopia robocza wzorca idą do folderu zlecenia (`D3D_ZLECENIE=<ID>` → `~/AI/test/zlecenia/<ID>/`, albo `D3D_WYNIKI=<katalog>`), nigdy do repo. Z katalogu repo:
```
python3 -I pakuj.py
export D3D_ZLECENIE=<ID>; PY=~/AI/test/srodowisko/octoprint-2.0.2/venv/bin/python
$PY -I testy/instaluj_zip.py <wersja>        # paczka z dist/ przez Plugin Manager
$PY -I testy/test_integracja.py              # albo wybrane: ... t24 t25
$PY -I testy/test_blokada_stany.py
$PY -I testy/test_ui.py; $PY -I testy/test_ui_przerwany.py; $PY -I testy/test_ui_blokada.py
$PY -I testy/test_sync.py
~/AI/test/srodowisko/octoprint-2.0.2/venv/bin/vermin --target=3.11- --no-tips --eval-annotations d3d_drukarka/octoprint_d3d_drukarka/
```

## Publikacja instrukcji wdrożenia

W repo instrukcja nie zawiera adresów sieci domowej. Adres IP Pi jest w pliku `lokalne.ini` (tylko na claude-server, w `.gitignore`):
```
[pi]
adres_ip = <adres IP Pi>
```
```
python3 -I publikuj_instrukcje.py
rclone copy dist/instrukcja-wdrozenia-wtyczki.md gdrive-zapis:
```
Pierwsze polecenie tworzy `dist/instrukcja-wdrozenia-wtyczki.md` (znacznik `<adres-IP-Pi>` zastąpiony adresem) i wypisuje sumę sha256; drugie wysyła ją do folderu `gcode-cc`.

## Skan tajnych danych (gitleaks 8.16.0, pakiet Ubuntu)

Zawsze z `--redact` (znalezione wartości są ukryte). Konfiguracja `.gitleaks.toml` z katalogu repo wczytuje się sama.

| Kiedy | Polecenie (z katalogu repo) |
|---|---|
| przed każdym commitem — zmiany przygotowane do commita (robi to też hook `.git/hooks/pre-commit`) | `gitleaks protect --staged --redact -v` |
| przed każdym pushem — cała historia | `gitleaks detect --redact -v` |
| sam katalog roboczy, bez historii git | `gitleaks detect --no-git --redact -v` |

W gitleaks 8.19 i nowszych odpowiedniki to `gitleaks git --staged --redact -v` i `gitleaks git --redact -v` — przy aktualizacji sprawdź `gitleaks --help`.

Trafienie: nie commitujesz i nie pushujesz; zgłaszasz plik i numer linii, bez znalezionej wartości.

Hook `.git/hooks/pre-commit` (nie jest częścią repo — zakłada się go w każdym klonie):
```
#!/bin/sh
# gitleaks: skan zmian przygotowanych do commita
exec gitleaks protect --staged --redact -v
```

## Licencja
AGPLv3 (wtyczka — `d3d_drukarka/README.md`).
