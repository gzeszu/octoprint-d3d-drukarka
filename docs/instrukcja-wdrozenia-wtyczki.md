# Instrukcja wdrożenia: wtyczka „D3D Drukarka” 1.2.3 + synchronizacja G-code

Wersja: 2026-12-18 (dla wtyczki 1.2.3) · zlecenia D3D-20261202-1020, D3D-20261203-1645, D3D-20261203-2231, D3D-20261204-1113, D3D-20261218-1625 · przygotował: Claude Code (CC) na claude-server
Dotyczy: Raspberry Pi 3 z OctoPi 1.1.0 (Raspbian 12 Bookworm, jądro 6.6.51, Python 3.11.2, OctoPrint 2.0.2 w `~/oprint`), Ender 3 V2.
Pi: użytkownik `gzeszu`, adres `<adres-IP-Pi>`.

| Wersja instrukcji | Zmiana |
|---|---|
| 2026-12-02 | pierwsza wersja (wtyczka 1.0.0) |
| 2026-12-03 | wtyczka 1.1.0: czasy w ustawieniach (test 5 bez edycji pliku), okienko „plik zapisany bez startu” z przyciskiem „Przenieś do kolejki”; użytkownik `gzeszu` i adres Pi; polecenia z `$USER`/`$HOME`; uwaga o odczycie podciągania na Pi 3; sprawdzenie, że restart OctoPrint nie wyłącza drukarki |
| 2026-12-03b | wtyczka 1.2.0: pliki ze slicera (klucze aplikacji „Orca”, „Cura”) same trafiają do `kolejka`, gdy nie wystartują; udany wydruk prosto ze slicera → `wydrukowane`; przyciski „Przenieś do kolejki”/„Zostaw” usunięte; A1 pkt 6 (nazwy kluczy), R1 nowy opis, testy R3 i R4 |
| 2026-12-04 | wtyczka 1.2.1: druk przerwany bez zakończenia (zanik prądu, restart lub awaria OctoPrint w trakcie druku) → wszystkie zadania uzbrojone wstrzymane, okienko „Druk przerwany – sprawdź stół”, webhook `druk_przerwany` (A9, A10); test R5; wiersz w części D; aktualizacja z 1.2.0 w A5 |
| 2026-12-04b | wtyczka 1.2.2: potwierdzenie pustego stołu i uzbrajanie zablokowane w trakcie druku (przyciski w zakładce Kolejka nieaktywne, API → HTTP 409); A5 (plik 1.2.2), opis w A8 i test R6, A10 (409 i warunki, pole `blokada_stolu`), część D |
| 2026-12-18 | wtyczka 1.2.3: aktualizacje przez **Software Update** z GitHub Releases; A5 = instalacja „…from URL” prosto z GitHuba (zip z `gcode-cc` jako droga zapasowa A5z); nowy krok A5a (aktualizacje); część D |

Skąd brać wtyczkę:
- **GitHub (droga główna, od 1.2.3)** — repozytorium `gzeszu/octoprint-d3d-drukarka`, zakładka Releases; plik `d3d_drukarka.zip` przy każdej wersji. Adres najnowszej wersji (do kroku A5): `https://github.com/gzeszu/octoprint-d3d-drukarka/releases/latest/download/d3d_drukarka.zip`. Działa, gdy repozytorium jest **publiczne**.
- **Dysk (droga zapasowa)** — folder `AI/wspolne/druk/gcode-cc`:
  - `d3d_drukarka-1.2.3.zip` — wtyczka (ta sama zawartość co `d3d_drukarka.zip` z GitHuba); starszych wersji nie instaluj (1.2.3 zawiera wszystkie wcześniejsze zmiany),
  - `sync-gcode-pi.zip` — skrypt synchronizacji Dysk → Pi + timer systemd (bez zmian względem 2026-12-02),
  - ten plik.

Sumy kontrolne sha256 są w odpowiedzi CC (ODP) w skrzynce. Plik z Dysku sprawdzisz w PowerShellu na Windows:
```
Get-FileHash .\d3d_drukarka-1.2.3.zip -Algorithm SHA256
Get-FileHash .\sync-gcode-pi.zip -Algorithm SHA256
```
Wynik musi być identyczny z sumą w ODP (wielkość liter nie ma znaczenia).

Słowa z GitHuba:
- **Release (wydanie)** — opublikowana wersja w repozytorium (np. `v1.2.3`) z dołączonym plikiem `d3d_drukarka.zip`. Tworzy ją automat GitHub Actions po wypchnięciu tagu wersji.
- **Software Update** — wbudowana wtyczka OctoPrint, która sprawdza, czy są nowe wersje OctoPrint i wtyczek, i instaluje je jednym kliknięciem.

Słowniczek:
- **SSH** — zdalny terminal na Pi: z PowerShella `ssh gzeszu@<adres-IP-Pi>`.
- **`$USER`, `$HOME`** — w terminalu Pi to Twoja nazwa użytkownika (`gzeszu`) i Twój folder domowy (`/home/gzeszu`); polecenia z nimi działają bez przepisywania nazw. `~` to też folder domowy.
- **venv** — wydzielony folder z Pythonem i bibliotekami OctoPrint (`~/oprint`).
- **GPIO / BCM** — piny Raspberry Pi; BCM to numeracja „chipowa” (przekaźnik BCM 4, czujnik BCM 22).
- **lgpio** — biblioteka do obsługi GPIO, działa na nowym jądrze (stare RPi.GPIO dawało „Failed to add edge detection”).
- **timer systemd** — systemowy harmonogram (jak cron), uruchamia skrypt co 5 minut.

---

## Część A — wtyczka

Rób część A, gdy drukarka nic nie drukuje.

### A1. Kontrola Pi przed instalacją (SSH)

Zaloguj się z PowerShella:
```
ssh gzeszu@<adres-IP-Pi>
```

1. **Strefa czasowa** (zadania „start o godzinie” liczą czas z zegara Pi) — sprawdzone 2026-12-02: `Europe/Warsaw`, zegar zsynchronizowany. Kontrola przed wdrożeniem:
   ```
   timedatectl
   ```
   Szukasz `Time zone: Europe/Warsaw` i `System clock synchronized: yes`. Jeśli strefa byłaby inna: `sudo timedatectl set-timezone Europe/Warsaw` i po instalacji wtyczki restart OctoPrint (krok A5).
2. **Grupa gpio** (wtyczka czyta `/dev/gpiochip0`) — sprawdzone 2026-12-02: `gzeszu` jest w grupie `gpio`. Kontrola: `groups` → na liście `gpio`.
3. **Czujnik — pin 22** (test 1 ze specyfikacji). Na Raspberry Pi 3 polecenie `pinctrl get` **zawsze** pokazuje w kolumnie podciągania `--` — rejestru podciągania na tym układzie nie da się odczytać. O stanie czujnika mówi tylko ostatnia kolumna `lo` / `hi`. Przed testem włącz podciąganie (wtyczka i tak robi to sama; ustawienie znika po restarcie Pi):
   ```
   pinctrl set 22 ip pu
   pinctrl get 22
   ```
   Z włożonym filamentem: `22: ip    -- | lo`. Bez filamentu (albo z rozwartą krańcówką): `22: ip    -- | hi`. Sprawdzone 2026-12-02: z filamentem `lo`; odczyt bez filamentu — do zrobienia. Jeśli bez filamentu nadal jest `lo`, przerwij wdrożenie i sprawdź połączenie krańcówki z pinem 22 (fizycznie pin 15 złącza) i z masą.
4. **Przekaźnik — pin 4:**
   ```
   pinctrl get 4
   ```
   Przy wyłączonej drukarce: `4: op -- -- | hi` (przekaźnik aktywny stanem niskim, `hi` = wyłączony) — sprawdzone 2026-12-02.
5. **Pin przekaźnika po restarcie OctoPrint** (czy jądro zostawia wyjście w ostatnim stanie, gdy OctoPrint się zamyka):
   ```
   cat /sys/module/pinctrl_bcm2835/parameters/persist_gpio_outputs
   ```
   Oczekiwane: `Y`. Jeśli pojawi się „No such file”, sprawdź w logu jądra:
   ```
   sudo dmesg | grep -i "GPIO_OUT persistence"
   ```
   Oczekiwane: `GPIO_OUT persistence: yes`. Wtedy restart OctoPrint (także w trakcie druku) nie wyłącza drukarki. Jeśli jest `N` / `no` — zatrzymaj się i zgłoś to w projekcie Druk 3d (rozwiązanie jest w ODP CC, sekcja o jądrze).
6. **Klucze aplikacji slicerów** (od 1.2.0 wtyczka rozpoznaje po nich pliki ze slicera): OctoPrint → Settings → **Application Keys** → lista „Manage application keys”. Muszą tam być klucze o nazwach aplikacji dokładnie `Orca` i `Cura` (wielkość liter nie ma znaczenia), na Twoim koncie, i to te same klucze, które wpisane są w Orce i Curze. Jeśli Orca używa klucza o innej nazwie (np. „OrcaSlicer”) albo globalnego klucza API — wygeneruj w OctoPrint klucz o nazwie `Orca` i wklej go w Orce (ustawienia drukarki → host OctoPrint → API key). Inaczej pliki z Orki będą traktowane jak „z innego źródła” (bez przenoszenia).

### A2. Kopia ustawień OctoPrint
OctoPrint → ikona klucza (Settings) → **Backup & Restore** → **Create backup now** → pobierz plik `.zip` na Windows.

### A3. Port drukarki jako domyślny (przy włączonej drukarce, jeszcze ze starymi wtyczkami)
Wtyczka łączy się z drukarką ustawieniami zapisanymi jako domyślne. OctoPrint 2.0 zapisuje je w chwili kliknięcia **Connect**, dlatego zrób to teraz, gdy drukarkę jeszcze włączasz starą wtyczką PSU Control:
1. Włącz drukarkę (jak dotąd) i — jeśli jest połączona — kliknij **Disconnect** w panelu Connection.
2. W panelu Connection (lewa kolumna): Serial Port `/dev/ttyUSB0`, Baudrate `250000`, zaznacz **Set as default connection settings**, kliknij **Connect**.
3. Sprawdzenie (SSH):
   ```
   grep -A4 printerConnection ~/.octoprint/config.yaml
   ```
   Oczekiwane: `port: /dev/ttyUSB0` i `baudrate: 250000` pod `preferred:` → `parameters:`.

### A4. Wyłączenie starych wtyczek (nie odinstalowujesz)
Settings → **Plugin Manager**. Przy każdej z wtyczek kliknij przełącznik (ikona włącz/wyłącz), żeby była **wyłączona**:
- PSU Control,
- PSU Control - RPi.GPIO,
- Filament Sensor Simplified,
- Print Scheduler.

Nie klikaj kosza (odinstalowania) — zostają do ewentualnego powrotu. OctoPrint poprosi o restart — zrobisz go po kroku A5.

### A5. Instalacja wtyczki z adresu URL (GitHub)
1. OctoPrint → Settings → **Plugin Manager** → **+ Get More…** → sekcja **…from URL** → wklej adres:
   ```
   https://github.com/gzeszu/octoprint-d3d-drukarka/releases/latest/download/d3d_drukarka.zip
   ```
   → **Install**. (`latest` = zawsze najnowsza opublikowana wersja; GitHub sam przekieruje do pliku wersji, np. `v1.2.3`.)
2. Poczekaj na komunikat o udanej instalacji. Instalator sam pobiera bibliotekę **lgpio** (konkretny plik dla Pi 3 / Python 3.11 z PyPI, z kontrolą sumy) — Pi potrzebuje do tego internetu.
3. **Restart OctoPrint**: menu **System** (w OctoPrint 2.0 w stopce strony, na dole po prawej) → **Restart OctoPrint**. Uwaga: ikona ⏻ w górnym pasku to po restarcie przycisk zasilania drukarki z nowej wtyczki, nie menu systemowe.
4. Sprawdzenie: Settings → Plugin Manager → przy „D3D Drukarka” wersja **1.2.3** (albo nowsza).

Jeśli instalacja z adresu kończy się błędem `404` — repozytorium nie jest jeszcze publiczne albo nie ma jeszcze żadnego wydania; użyj drogi zapasowej A5z.

### A5z. Droga zapasowa: instalacja z pliku z Dysku
1. Skopiuj `d3d_drukarka-1.2.3.zip` z folderu `gcode-cc` na Windows i sprawdź sumę (początek instrukcji).
2. OctoPrint → Settings → **Plugin Manager** → **+ Get More…** → sekcja **…from an uploaded file** → **Browse…** → wybierz `d3d_drukarka-1.2.3.zip` → **Install**.
3. Dalej jak A5 pkt 2–4.

Jeśli starsza wersja wtyczki jest już zainstalowana: A5 albo A5z instaluje nową na miejsce starszej, potem restart; kroków A1–A4 nie powtarzasz. Dane wtyczki (zadania, licznik mesha, okienka) zostają. Aktualizuj, gdy nic nie drukuje.

### A5a. Aktualizacje przez Software Update (od 1.2.3)
Od wersji 1.2.3 wtyczka zgłasza się do wbudowanej wtyczki **Software Update**: OctoPrint sam sprawdza na GitHubie, czy jest nowsze wydanie.
1. Gdy jest nowa wersja, OctoPrint pokazuje powiadomienie „Update Available” z pozycją **D3D Drukarka** (wersja zainstalowana → nowa). Ręcznie: Settings → **Software Update** → przycisk odświeżania (**Check for updates**, ikona strzałek).
2. Kliknij **Update now** (w powiadomieniu albo w Settings → Software Update) i potwierdź. OctoPrint pobiera `d3d_drukarka.zip` z wydania na GitHubie i instaluje go.
3. Po komunikacie o udanej aktualizacji — **Restart OctoPrint** (menu System), jeśli OctoPrint nie zrobi go sam.
4. Sprawdzenie: Settings → Plugin Manager → nowa wersja przy „D3D Drukarka”.

Uwagi:
- Aktualizuj, gdy nic nie drukuje — w trakcie druku OctoPrint odkłada aktualizację do końca wydruku.
- Software Update widzi tylko opublikowane wydania (nie szkice i nie wersje testowe „pre-release”) i działa tylko przy **publicznym** repozytorium.
- Gdy GitHub jest niedostępny, aktualizację zrobisz drogą zapasową A5z (plik `d3d_drukarka-<wersja>.zip` w `gcode-cc`).

### A6. Sprawdzenie lgpio (jedna komenda, SSH)
```
~/oprint/bin/python -c "import lgpio; h=lgpio.gpiochip_open(0); print('lgpio OK', lgpio.gpio_get_chip_info(h))"
```
Oczekiwane: `lgpio OK (0, 54, 'gpiochip0', 'pinctrl-bcm2835')` (liczby mogą się nieco różnić).

**Tylko jeśli** pojawi się błąd (np. `No module named 'lgpio'` albo `liblgpio.so.1: cannot open shared object file` — oznacza, że w venv była już starsza wersja z piwheels), wpisz jedną komendę i potem zrestartuj OctoPrint:
```
~/oprint/bin/pip install --force-reinstall --no-deps "https://files.pythonhosted.org/packages/78/4e/5721ae44b29e4fe9175f68c881694e3713066590739a7c87f8cee2835c25/lgpio-0.2.2.0-cp311-cp311-linux_armv7l.whl#sha256=5b3c403e1fba9c17d178f1bde102726c548fc5c4fc1ccf5ec3e18f3c08e07e04"
```

### A7. Sprawdzenie po restarcie
- Na górnym pasku OctoPrint jest nowy element: ikona **⏻** (zielona = zasilanie włączone, szara = wyłączone, czerwona = błąd GPIO), **kropka filamentu** (zielona = jest, pomarańczowa = brak, czerwona = błąd czujnika) i — gdy pora na mesh — etykieta **mesh**.
- Jest zakładka **Kolejka** (przy wąskim oknie — w menu ☰ obok zakładek).
- Settings → **D3D Drukarka**:
  - sekcja **Czasy**: 15 s / 60 s / 30 min (wartości domyślne),
  - **Test czujnika**: z filamentem `Pin 22: lo (filament jest)`, bez — `hi (brak filamentu)`; „GPIO: lgpio”.
- Log (SSH):
  ```
  grep d3d_drukarka ~/.octoprint/logs/octoprint.log | tail -n 20
  ```
  Oczekiwana linia: `GPIO (lgpio): przekaznik BCM 4 (aktywny niski), czujnik BCM 22; zasilanie na starcie: …`. Nie może być linii `GPIO niedostepne`.

### A8. Testy na drukarce (specyfikacja sekcja 14, w tej kolejności)
1. `pinctrl get 22` z filamentem i bez → `lo` / `hi`; kropka filamentu na pasku zgodna.
2. Kliknij ⏻ przy wyłączonej drukarce → przekaźnik klika, po ok. **15 s** (ustawienie „Czekanie po włączeniu zasilania”) OctoPrint sam się łączy. Kliknij ⏻ ponownie → okienko „Wyłączyć drukarkę?” → **Wyłącz** → rozłączenie i wyłączenie.
3. Drukarka wyłączona → w Orca „Wyślij i drukuj” → **jedno** wysłanie wystarcza: włączenie, 15 s, połączenie, start. Jeśli pojawi się okienko „Start nieudany – plik w kolejce … nie osiągnęła stanu Operational” — plik jest już w folderze `kolejka`; zwiększ w ustawieniach „Czekanie po włączeniu” albo „Limit na Operational” i powtórz (np. „Start teraz” w zakładce Kolejka).
4. Drukarka włączona przyciskiem → wysłanie z Orca → zwykły start.
5. Wyłączenie po bezczynności: Settings → D3D Drukarka → **Wyłączenie po bezczynności** = `5` → **Save** (działa od razu, bez restartu). Drukarka włączona, nic nie drukuje → po 5 min wyłącza się, ale dopiero gdy dysza i stół < 40 °C; w pauzie nie wyłącza. Po teście ustaw z powrotem `30` → **Save**.
6. Wyjmij filament przy wyłączonej/bezczynnej drukarce i wyślij druk z Orki → brak startu, czerwone okienko „Start nieudany – plik w kolejce” z przyczyną „brak filamentu”; plik jest w folderze `kolejka`.
7. Wyjmij filament w trakcie druku (kostka) → po ok. 2 s pauza OctoPrint → Twój skrypt „After print job is paused” (`M76`) → pauza firmware, okienko. Wznowienie przez „Reheat” / „PurgeMore” / „Continue”. Sprawdź, czy w pauzie masz dostęp do Load w menu drukarki. Jeśli wznowisz bez filamentu — wtyczka pauzuje jeszcze raz (tylko raz), potem już tylko okienko (ochrona przed pętlą).
8. Pauza `@pause` z Orca → wyjęcie filamentu w tej pauzie nie wywołuje drugiej pauzy.
9. Kolejka: wgraj plik do folderu `kolejka` (Upload przy otwartym folderze albo przenieś) → zakładka Kolejka → **Start teraz** → po wydruku plik jest w folderze `wydrukowane`.
10. **Start o godzinie** (za kilka minut), drukarka wyłączona → zdjęcie z kamery → **Stół pusty — uzbrój** → o tej godzinie włączenie i start.
11. Reguła pustego stołu: uzbrój zadanie, przed jego godziną wydrukuj coś z Orca → zadanie **wstrzymane** (okienko „Zadanie wstrzymane”); **Potwierdź pusty stół** → start.
12. Licznik mesha (Settings → D3D Drukarka): wydruk zwiększa licznik; skrypt Bed Visualizer (`G29 P1`) zeruje.

Dodatkowe testy wersji 1.1.0 i 1.2.0:

Jak wtyczka 1.2.0 traktuje pliki ze slicera (klucze `Orca` i `Cura`):

| Wysłanie ze slicera | Co się dzieje z plikiem | Okienko w OctoPrint | Webhook |
|---|---|---|---|
| „Załaduj” (bez startu), dowolny stan drukarki | → `kolejka` | „Dodany do kolejki” | — |
| „Wyślij i drukuj”, druk ruszył | zostaje w głównym folderze; po **udanym** wydruku → `wydrukowane` (anulowany zostaje) | — | jak zwykle (`druk_rozpoczety`, `druk_zakonczony`) |
| „Wyślij i drukuj”, drukarka drukuje / pauza / trwa uruchamianie innego druku | → `kolejka` | „Druk w toku – dodany do kolejki” | `upload_bez_startu` |
| „Wyślij i drukuj”, start nieudany (brak filamentu, błąd czujnika, brak „Operational”) | → `kolejka` | „Start nieudany – plik w kolejce” z przyczyną | `filament_brak_start` albo `start_nieudany` |

W `kolejka` przy powtórzonej nazwie plik dostaje dopisek daty i godziny (np. `kubek_20261203-171224.gcode`). Nic nie jest uzbrajane — start z kolejki jak dotąd (Start teraz albo uzbrojenie z potwierdzeniem stołu). Okienka zostają do kliknięcia **Zamknij** (widać je też po późniejszym otwarciu OctoPrint). Pliki wysłane ze strony WWW OctoPrint, innym kluczem albo przez synchronizację z Dysku — bez zmian.

- **R1. Wysłanie z Orki w trakcie druku.** Coś drukuje → w Orca „Wyślij i drukuj” inny plik → obecny druk trwa, plik trafia do `kolejka`, pojawia się okienko „Druk w toku – dodany do kolejki” z nazwą pliku i przyczyną „drukarka zajęta (Printing)” → **Zamknij**.
- **R2. Restart OctoPrint przy włączonej drukarce.** Drukarka włączona (⏻ zielona), nic nie drukuje → menu System → Restart OctoPrint → drukarka **nie gaśnie** (przekaźnik nie klika); po restarcie ⏻ nadal zielona, a w logu `zasilanie na starcie: wlaczone`. Kontrola SSH w trakcie restartu: `pinctrl get 4` → `op … | lo`.
- **R3. „Załaduj” z Orki.** W Orca wyślij plik przyciskiem „Załaduj” (upload bez drukowania) → plik jest w folderze `kolejka` (nie w głównym), okienko „Dodany do kolejki” → **Zamknij**. Drukarka się nie włącza.
- **R4. Wydruk prosto z Orki.** „Wyślij i drukuj” (np. mała kostka) → w trakcie druku plik jest w głównym folderze → po zakończeniu wydruku plik jest w folderze `wydrukowane`. Dla porównania: druk anulowany zostaje w głównym folderze.

Druk przerwany bez zakończenia (od 1.2.1):

Wtyczka zapisuje w swoich danych znacznik „druk w toku” w chwili startu każdego druku (także z Orki i spoza kolejki) i kasuje go, gdy OctoPrint zgłosi koniec druku: udany, nieudany albo anulowany. Jeśli OctoPrint zostanie zamknięty w trakcie druku (zanik prądu w domu, restart OctoPrint lub Pi, zawieszenie, zabicie procesu), takiego zgłoszenia nie ma i znacznik zostaje. Przy następnym starcie wtyczka:
- **wstrzymuje wszystkie zadania uzbrojone** — także te z godziną startu w przyszłości; przyczyna w zakładce Kolejka: „druk przerwany bez zakończenia - sprawdź stół i potwierdź pusty stół”. Każde trzeba potwierdzić od nowa (**Potwierdź pusty stół**),
- pokazuje czerwone **okienko „Druk przerwany – sprawdź stół”** z nazwą pliku, godziną startu przerwanego druku, godziną wykrycia i listą wstrzymanych zadań. Okienko zostaje (także po zamknięciu i ponownym otwarciu OctoPrint), aż klikniesz **Zamknij**,
- wysyła webhook `druk_przerwany` (A9),
- przerwany plik prosto z Orki **nie** trafi później do `wydrukowane` (zostaje w głównym folderze).

Dane wtyczki są zapisywane na kartę od razu przy starcie druku (z wymuszeniem zapisu), więc znacznik przetrwa zanik prądu już w pierwszych sekundach druku.

- **R5. Restart OctoPrint w trakcie druku.** Uzbrój zadanie z kolejki na godzinę za co najmniej 30 min (**Start o godzinie** → **Stół pusty — uzbrój**) → wydrukuj małą kostkę → w trakcie druku menu System → **Restart OctoPrint** (druk się przerywa) → po restarcie: okienko „Druk przerwany – sprawdź stół” z nazwą kostki, zadanie w zakładce Kolejka **wstrzymane**, a jeśli webhook HA jest włączony — w HA zdarzenie `druk_przerwany`. **Zamknij** okienko; zadanie **Anuluj** albo **Potwierdź pusty stół** po zdjęciu wydruku.
  Uwaga: po restarcie OctoPrint drukarka zostaje włączona (R2), a grzałki są gorące — firmware wyłączy je sam po 10 min bez ruchu (`M86`); szybciej: połącz się i ustaw temperatury na 0 albo wyłącz drukarkę przyciskiem ⏻ (przycisk wyłącza od razu, bez czekania na ostygnięcie). Nie testuj tego wyłączeniem prądu.

Potwierdzenie stołu w trakcie druku (od 1.2.2):

Potwierdzić pusty stół (czyli uzbroić zadanie albo potwierdzić wstrzymane) można tylko wtedy, gdy nic nie drukuje. Blokada obowiązuje, gdy:
- drukarka jest w stanie Starting, Printing, Pausing, Paused, Resuming, Cancelling albo Finishing (końcówka druku),
- wtyczka właśnie uruchamia druk (włącza zasilanie, czeka, łączy się — „Start w toku” w zakładce),
- w danych wtyczki jest znacznik „druk w toku” (od startu druku do jego zakończenia).

W tym czasie w zakładce **Kolejka**:
- na górze jest żółty pasek „Trwa druk — potwierdzenie pustego stołu i uzbrajanie zadań są zablokowane do końca druku (…)”, w nawiasie przyczyna (np. „drukarka: Printing”),
- przyciski **Start o godzinie**, **Koniec o godzinie**, **Stół pusty — uzbrój** i **Potwierdź pusty stół** są szare (nieaktywne); po najechaniu myszą podpowiedź „Niedostępne: trwa druk – stół nie jest pusty (…). Potwierdzisz stół po zakończeniu druku.”,
- **Start teraz** zachowuje się jak dotąd (zablokowany, gdy trwa uruchamianie druku); **Anuluj**, **Usuń z kolejki** i zamykanie okienek działają normalnie.

Po zakończeniu druku (udany, anulowany albo nieudany) pasek znika i przyciski same stają się aktywne — bez odświeżania strony. To samo sprawdza API: HA dostaje HTTP 409 (A10). Zadanie na noc uzbrajasz więc po zdjęciu wydruku, nie w trakcie.

- **R6. Próba potwierdzenia stołu w trakcie druku.** Wgraj plik do `kolejka` → wydrukuj małą kostkę → w trakcie druku zakładka **Kolejka**: żółty pasek „Trwa druk — …”, przyciski **Start o godzinie** / **Koniec o godzinie** szare, podpowiedź po najechaniu myszą. Po zakończeniu kostki pasek znika, przyciski są aktywne → zdejmij kostkę → **Start o godzinie** → **Stół pusty — uzbrój** działa. (Jeśli HA jest już podłączony: wywołanie `uzbroj` w trakcie druku zwraca HTTP 409 „trwa druk – stół nie jest pusty …”.)

### A9. Powiadomienia do Home Assistant (etap 3, opcjonalnie)
Settings → D3D Drukarka → zaznacz „Wysyłaj zdarzenia na webhook HA” i wklej adres webhooka z HA. Adres zawiera tajny identyfikator — nie zapisuj go w plikach projektu ani w skrzynce. Zdarzenia: `filament_brak_start`, `filament_brak_druk`, `start_nieudany`, `zadanie_uzbrojone`, `zadanie_wstrzymane`, `druk_rozpoczety`, `druk_zakonczony`, `druk_anulowany`, `mesh_przypomnienie`, od 1.1.0 także `upload_bez_startu`, od 1.2.1 także `druk_przerwany`. Treść każdego zdarzenia (JSON):
```
{"zdarzenie": "upload_bez_startu", "plik": "kubek.gcode", "czas": "2026-12-03T15:09:07+01:00", "przyczyna": "drukarka zajęta (Printing)"}
```
`druk_przerwany` (od 1.2.1) — wysyłany przy starcie OctoPrint, gdy poprzedni druk nie został zakończony (opis przy teście R5). Ma trzy dodatkowe pola: `czas_startu` (start przerwanego druku), `czas_wykrycia` (chwila wykrycia przy starcie OctoPrint; `czas` to chwila wysłania — przy ponownej próbie późniejsza) i `wstrzymane_zadania` (liczba). Po zaniku prądu sieć Pi może jeszcze nie działać — wtyczka próbuje wysłać to zdarzenie do 4 razy co 15 s. Przykład:
```
{"zdarzenie": "druk_przerwany", "plik": "kostka.gcode", "czas": "2026-12-04T07:12:40+01:00", "przyczyna": "OctoPrint zamknięty w trakcie druku (restart, awaria lub zanik prądu); start 2026-12-04T02:05:11+01:00; wstrzymane zadania: 1", "czas_startu": "2026-12-04T02:05:11+01:00", "czas_wykrycia": "2026-12-04T07:12:40+01:00", "wstrzymane_zadania": 1}
```

### A10. API wtyczki (dla HA i skilla „puść do druku”, etap 3)
Adres: `http://<adres-IP-Pi>/api/plugin/d3d_drukarka`, nagłówek `X-Api-Key: <klucz aplikacji HomeAssistant>`.
- `GET` — stan (zasilanie, stan drukarki, filament, licznik mesha, zadania, czasy z zakresami, otwarte okienka `powiadomienia` z `id`, nazwy kluczy slicera) + lista kolejki (plik, czas, filament, adres miniatury).
- Od 1.2.1, po druku przerwanym bez zakończenia (R5): zadania mają w `GET` stan `wstrzymane` i przyczynę zaczynającą się od „druk przerwany”, a w `powiadomienia` jest okienko o tytule „Druk przerwany – sprawdź stół” (`poziom`: `error`, `plik`: przerwany plik). HA zamyka je komendą `zamknij_powiadomienie`, a zadanie przywraca komendą `potwierdz`. Zdarzenie webhooka: `druk_przerwany` (A9).
- `GET ?zdjecie=1` — bieżące zdjęcie z kamery OctoPrint (dla zakładki; HA bierze zdjęcie ze swojej encji kamery).
- `POST` z JSON:
  - `{"command": "wlacz"}`, `{"command": "wylacz"}` (wyłącz → HTTP 409 w druku i pauzie),
  - `{"command": "uzbroj", "plik": "kostka.gcode", "tryb": "teraz" | "start_o" | "koniec_o", "czas": "2026-12-03T06:30", "stol_pusty_potwierdzony": true}` — bez `stol_pusty_potwierdzony: true` odrzucenie (HTTP 400); czas bez strefy = czas Pi,
  - `{"command": "potwierdz", "id": "<id zadania>", "czas": "…" (opcjonalnie; brak = teraz), "stol_pusty_potwierdzony": true}`,
  - od 1.2.2 `uzbroj` i `potwierdz` (każdy tryb, także `teraz`) w trakcie druku → **HTTP 409** z `{"error": "trwa druk – stół nie jest pusty (…)"}`; w nawiasie: `drukarka: <stan>` (Starting, Printing, Pausing, Paused, Resuming, Cancelling, Finishing), `trwa uruchamianie druku: <plik>` (ścieżka startu wtyczki) albo `niezakończony druk: <plik>` (znacznik „druk w toku”). Zadania się nie zmieniają. Blokada jest sprawdzana przed innymi warunkami, więc w trakcie druku 409 przychodzi nawet przy błędnych danych. `GET` ma pole `blokada_stolu`: `null`, gdy wolno potwierdzać, albo ten sam tekst — HA może po nim ukryć przycisk potwierdzenia,
  - `{"command": "anuluj", "id": "<id zadania>"}`,
  - `{"command": "zamknij_powiadomienie", "id": "<id okienka z GET>"}` (od 1.2.0 po `id`; komenda `przenies_do_kolejki` z 1.1.0 usunięta — przenoszenie jest automatyczne),
  - `{"command": "start_teraz", "plik": "…"}` (bez potwierdzenia — tylko gdy ktoś jest przy drukarce), `{"command": "usun_z_kolejki", "plik": "…"}`, `{"command": "zeruj_mesh"}`, `{"command": "test_czujnika"}`.
- Czasy zmienia się standardowym API ustawień OctoPrint: `POST /api/settings` z `{"plugins": {"d3d_drukarka": {"czas_po_wlaczeniu_s": 15, "limit_operational_s": 60, "bezczynnosc_min": 30}}}`. Wartość spoza zakresu (5–60 s, 30–180 s, 5–240 min) albo niecałkowita → HTTP 400 i nic się nie zapisuje.

---

## Część B — synchronizacja Dysk → Pi (po przejściu testów 1–8)

Skrypt co 5 minut sprawdza folder `gcode-cc` na Dysku i nowe pliki `.gcode` dodaje do folderu `kolejka` w OctoPrint. Na Dysku nic nie zmienia. Plik już pobrany nie jest pobierany drugi raz.

### B1. rclone na Pi
```
rclone version
```
Jeśli „command not found”: `sudo apt update && sudo apt install -y rclone`.

### B2. Czy remote już istnieje?
```
rclone listremotes
```
Jeśli jest remote, którego wcześniej używałeś/aś do `gcode-cc` (ten sam klient OAuth co claude-server), sprawdź go: `rclone lsf <nazwa>:` — ma pokazać pliki G-code zapisane przez CC. Jeśli działa: wpisz jego nazwę w `config.ini` (krok B5, pole `remote`) i przejdź do B4.

### B3. Nowy remote `gdrive-gcode` (tylko jeśli B2 nic nie dało)
Potrzebujesz **Client ID** i **Client secret** klienta OAuth z projektu Google Cloud „rclone-claude-server” (Google Cloud Console → APIs & Services → Credentials → OAuth 2.0 Client IDs). Wpisujesz je **tylko w terminalu Pi** — nie do czatu, skrzynki ani plików. Nie twórz nowego klienta ani nowego klucza.

1. W PowerShellu na Windows otwórz SSH z „tunelem” (przekierowaniem portu dla logowania Google):
   ```
   ssh -L 53682:127.0.0.1:53682 gzeszu@<adres-IP-Pi>
   ```
2. Na Pi:
   ```
   rclone config
   ```
   Odpowiadasz kolejno:
   - `n` (New remote) → name: `gdrive-gcode`
   - Storage: wpisz `drive` (Google Drive)
   - client_id: wklej Client ID → Enter
   - client_secret: wklej Client secret → Enter
   - scope: wpisz `drive.file` → Enter (dostęp tylko do plików utworzonych przez ten klient)
   - service_account_file: Enter (puste)
   - Edit advanced config? `n`
   - Use web browser to automatically authenticate? `y`
   - rclone pokaże link `http://127.0.0.1:53682/auth?state=…` — skopiuj go do przeglądarki **na Windows** (działa dzięki tunelowi), zaloguj się na konto Google z Dyskiem, zezwól. Jeśli Google pokaże „Ta aplikacja nie została zweryfikowana” — to Twój własny klient: „Zaawansowane” → „Przejdź do …”.
   - po „Success” w przeglądarce: Configure this as a Shared Drive? `n` → Keep this remote? `y` → `q` (wyjście).
3. Ustaw folder startowy na `gcode-cc` (to tylko ID folderu, nie tajne):
   ```
   rclone config update gdrive-gcode root_folder_id 1qPG75Wz_c3iwfx5rKd35bPc84yBJCdTr
   ```
4. Test:
   ```
   rclone lsf gdrive-gcode:
   ```
   Ma pokazać pliki G-code zapisane przez CC (pliki wgrane ręcznie lub konektorem nie będą widoczne — tak działa zakres `drive.file`).

Token logowania zapisuje się sam w `$HOME/.config/rclone/rclone.conf` na Pi — nie kopiuj tego pliku nigdzie.
Jeśli kiedyś skrypt zgłosi `invalid_grant` / wygasłą autoryzację: powtórz tunel z punktu 1 i wpisz `rclone config reconnect gdrive-gcode:`.

### B4. Klucz API OctoPrint dla skryptu
1. OctoPrint → Settings → **Application Keys** → pole „Application identifier”: `d3d-sync` → **Generate** → skopiuj klucz.
2. Na Pi:
   ```
   mkdir -p "$HOME/.config/d3d-sync"
   nano "$HOME/.config/d3d-sync/octoprint-api-key"
   ```
   Wklej klucz (prawy klik w PowerShellu), zapisz: Ctrl+O, Enter, Ctrl+X. Potem:
   ```
   chmod 600 "$HOME/.config/d3d-sync/octoprint-api-key"
   ```
   (skrypt odmówi pracy, jeśli plik będzie czytelny dla innych).

### B5. Pliki skryptu
1. Skopiuj `sync-gcode-pi.zip` z Windows na Pi (PowerShell, w folderze z plikiem):
   ```
   scp .\sync-gcode-pi.zip gzeszu@<adres-IP-Pi>:~/
   ```
2. Na Pi:
   ```
   mkdir -p "$HOME/d3d-sync"
   python3 -m zipfile -e "$HOME/sync-gcode-pi.zip" "$HOME/d3d-sync/"
   cp "$HOME/d3d-sync/config.ini.przyklad" "$HOME/.config/d3d-sync/config.ini"
   ```
   Jeśli w B2 użyłeś/aś istniejącego remote'u o innej nazwie — `nano "$HOME/.config/d3d-sync/config.ini"` i popraw linię `remote = …:`.
3. Test konfiguracji (nic nie pobiera):
   ```
   python3 "$HOME/d3d-sync/d3d-sync-gcode.py" --sprawdz
   ```
   Oczekiwane: wersja rclone, lista plików z `gcode-cc`, `OctoPrint: HTTP 200 …`, `folder 'kolejka' istnieje`.
4. **Pierwsze uruchomienie — bez zalewania kolejki starymi plikami.** Wszystko, co już jest w `gcode-cc`, oznacz jako pobrane:
   ```
   python3 "$HOME/d3d-sync/d3d-sync-gcode.py" --oznacz-istniejace
   ```
   (Jeśli jakiś obecny plik chcesz w kolejce — wgraj go ręcznie do folderu `kolejka`.)

### B6. Timer systemd (co 5 minut)
Plik `.service` jest przygotowany dla użytkownika `pi`. Najpierw podmień użytkownika, grupę i folder domowy na Twoje (polecenie samo wstawi `gzeszu` i `/home/gzeszu`):
```
sed -i "s/^User=pi$/User=$USER/; s/^Group=pi$/Group=$(id -gn)/; s#/home/pi/#$HOME/#" "$HOME/d3d-sync/d3d-sync-gcode.service"
grep -E "^(User|Group|ExecStart)=" "$HOME/d3d-sync/d3d-sync-gcode.service"
```
Oczekiwane:
```
User=gzeszu
Group=gzeszu
ExecStart=/usr/bin/python3 -I /home/gzeszu/d3d-sync/d3d-sync-gcode.py
```
Potem instalacja i start timera:
```
sudo cp "$HOME/d3d-sync/d3d-sync-gcode.service" "$HOME/d3d-sync/d3d-sync-gcode.timer" /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now d3d-sync-gcode.timer
```
Sprawdzenie:
```
systemctl list-timers d3d-sync-gcode.timer
journalctl -u d3d-sync-gcode.service -n 20 --no-pager
```
Test 13 ze specyfikacji: CC zapisuje plik do `gcode-cc` → najpóźniej po 5 min jest w folderze `kolejka` (w logu: `Dodano do kolejki: …`).

Wyłączenie synchronizacji: `sudo systemctl disable --now d3d-sync-gcode.timer`.

---

## Część C — powrót do starych wtyczek
1. Settings → Plugin Manager → **wyłącz** „D3D Drukarka”.
2. **Włącz** PSU Control, PSU Control - RPi.GPIO, Filament Sensor Simplified, Print Scheduler.
3. Restart OctoPrint.
4. (opcjonalnie) `sudo systemctl disable --now d3d-sync-gcode.timer`.
W razie problemów — przywróć kopię z kroku A2 (Backup & Restore → Restore).

## Część D — gdy coś nie działa
| Objaw | Co sprawdzić |
|---|---|
| Ikona ⏻ czerwona, w logu `GPIO niedostepne` | krok A6 (lgpio), `groups` (grupa `gpio`), czy stare wtyczki są wyłączone i był restart |
| Po włączeniu brak połączenia | krok A3 (domyślny port i prędkość); w okienku „Start nieudany” jest przyczyna; ustawienia „Czekanie po włączeniu” i „Limit na Operational” |
| Druk nie startuje, okienko „Brak filamentu” | kropka filamentu na pasku, Test czujnika (`lo` = jest) |
| Wysłałem z Orki, a druk nie ruszył | okienko „Druk w toku – dodany do kolejki” albo „Start nieudany – plik w kolejce”: plik jest w `kolejka`, przyczyna w okienku |
| Plik z Orki nie trafia do kolejki / nie przechodzi do `wydrukowane` | A1 pkt 6: nazwa klucza aplikacji w OctoPrint musi być `Orca` (albo `Cura`) i to ten klucz musi być wpisany w slicerze |
| Zadanie „wstrzymane” | po potwierdzeniu stołu był inny druk albo restart po godzinie startu — potwierdź pusty stół ponownie |
| Przyciski „Start o godzinie” / „Potwierdź pusty stół” szare, żółty pasek „Trwa druk” | trwa druk, pauza albo uruchamianie druku (przyczyna w pasku) — potwierdzisz stół po zakończeniu; jeśli nic nie drukuje, a pasek nie znika: odśwież stronę, sprawdź stan drukarki w panelu State |
| HA dostaje HTTP 409 „trwa druk – stół nie jest pusty” | jak wyżej — uzbrojenie dopiero po zakończeniu druku i zdjęciu wydruku |
| Okienko „Druk przerwany – sprawdź stół” po starcie OctoPrint | poprzedni druk nie został zakończony (zanik prądu, restart, awaria); zdejmij niedokończony wydruk, potwierdź zadania od nowa, **Zamknij** okienko; przyczyna zamknięcia: `grep -i "shutting down\|Starting OctoPrint" ~/.octoprint/logs/octoprint.log \| tail` |
| Nie da się zapisać czasu w ustawieniach | wartość spoza zakresu (5–60 s, 30–180 s, 5–240 min) — popraw i „Save” |
| Synchronizacja nic nie dodaje | `python3 "$HOME/d3d-sync/d3d-sync-gcode.py" --sprawdz`, `journalctl -u d3d-sync-gcode.service` |
| Instalacja z adresu URL (A5): błąd `404` / `HTTP error` | repozytorium nie jest publiczne albo brak wydania — droga zapasowa A5z; Pi musi mieć internet |
| Software Update nie pokazuje D3D Drukarka albo „Unknown” / błąd sprawdzania | wtyczka starsza niż 1.2.3 (zainstaluj 1.2.3 przez A5/A5z); repozytorium nie jest publiczne; limit zapytań GitHuba (60 na godzinę z jednego adresu) — spróbuj za godzinę; log: `grep -i "d3d_drukarka\|github" ~/.octoprint/logs/octoprint.log \| tail` |
| `invalid_grant` w logu synchronizacji | B3 → `rclone config reconnect gdrive-gcode:` (z tunelem SSH) |
