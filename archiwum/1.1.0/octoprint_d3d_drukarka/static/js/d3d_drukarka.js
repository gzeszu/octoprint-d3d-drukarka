/*
 * D3D Drukarka - pasek (zasilanie, filament, mesh), zakladka "Kolejka", ustawienia.
 */
$(function () {
    var PLUGIN = "d3d_drukarka";

    function D3dDrukarkaViewModel(parameters) {
        var self = this;
        self.settings = parameters[0];
        self.loginState = parameters[1];

        self.zasilanie = ko.observable(undefined);
        self.gpio = ko.observable(null);
        self.blad_gpio = ko.observable(null);
        self.stan_drukarki = ko.observable("");
        self.filament = ko.observable("nieznany");
        self.meshLicznik = ko.observable(0);
        self.meshProg = ko.observable(20);
        self.meshPrzypomnienie = ko.observable(false);
        self.start_w_toku = ko.observable(null);
        self.zadania = ko.observableArray([]);
        self.kolejka = ko.observableArray([]);
        self.wynikTestu = ko.observable("");
        self.zapisaneBezStartu = ko.observableArray([]);
        self.zakresyCzasow = ko.observable({});
        var okienkaBezStartu = {};  // plik -> otwarte okienko PNotify

        self.wybrany = ko.observable(null);
        self.tryb = ko.observable("start_o");
        self.czasWybrany = ko.observable("");
        self.zadanieDoPotwierdzenia = ko.observable(null);
        self.adresZdjecia = ko.observable("");

        self.tytulZasilania = ko.pureComputed(function () {
            if (self.blad_gpio()) return "GPIO niedostępne: " + self.blad_gpio();
            return self.zasilanie() ? "Drukarka włączona — kliknij, aby wyłączyć" : "Drukarka wyłączona — kliknij, aby włączyć";
        });
        self.tytulFilamentu = ko.pureComputed(function () {
            return "Filament: " + self.filament();
        });
        self.klasaFilamentu = ko.pureComputed(function () {
            return "d3d-" + self.filament();
        });
        self.opisStartu = ko.pureComputed(function () {
            var s = self.start_w_toku();
            return s ? s.plik + " — " + s.krok : "";
        });
        self.mozeStartowac = ko.pureComputed(function () {
            return !self.start_w_toku();
        });
        self.przewidywanyStart = ko.pureComputed(function () {
            var plik = self.wybrany();
            if (!plik || self.tryb() !== "koniec_o" || !self.czasWybrany()) return "";
            var wpis = _.find(self.kolejka(), function (k) { return k.plik === plik; });
            if (!wpis || !wpis.czas_s) return "";
            var start = new Date(new Date(self.czasWybrany()).getTime() - wpis.czas_s * 1000);
            return start.toLocaleString();
        });

        // ------------------------------------------------------------ stan

        self.ustawStan = function (s) {
            if (!s) return;
            self.zasilanie(s.zasilanie);
            self.gpio(s.gpio);
            self.blad_gpio(s.blad_gpio);
            self.stan_drukarki(s.stan_drukarki);
            self.filament(s.filament);
            self.meshLicznik(s.mesh.licznik);
            self.meshProg(s.mesh.prog);
            self.meshPrzypomnienie(s.mesh.przypomnienie);
            self.start_w_toku(s.start_w_toku);
            self.zadania(s.zadania || []);
            if (s.kolejka !== undefined) self.kolejka(s.kolejka);
            if (s.zakresy_czasow) self.zakresyCzasow(s.zakresy_czasow);
            self.zapisaneBezStartu(s.zapisane_bez_startu || []);
            self.pokazOkienkaBezStartu();
        };

        // ------------------------------------------------------------ plik z Orca zapisany bez startu (1.1.0)

        self.przeniesDoKolejki = function (wpis) {
            return self.komenda("przenies_do_kolejki", {plik: wpis.plik}).done(function (r) {
                new PNotify({title: "Przeniesiono do kolejki", text: _.escape(r.plik), type: "success"});
            });
        };
        self.zostawPlik = function (wpis) {
            return self.komenda("zamknij_powiadomienie", {plik: wpis.plik});
        };

        self.pokazOkienkaBezStartu = function () {
            if (!self.loginState.loggedIn()) return;
            var lista = self.zapisaneBezStartu();
            var aktualne = {};
            _.each(lista, function (wpis) {
                aktualne[wpis.plik] = true;
                if (okienkaBezStartu[wpis.plik]) return;
                okienkaBezStartu[wpis.plik] = new PNotify({
                    title: "Druk w toku – plik zapisany bez startu",
                    text: "<strong>" + _.escape(wpis.plik) + "</strong><br>" + _.escape(wpis.przyczyna) +
                        "<br><small>" + _.escape(self.formatData(wpis.czas_tekst)) + "</small>",
                    type: "notice",
                    hide: false,
                    addclass: "d3d-bez-startu",
                    buttons: {closer: false, sticker: false},
                    history: {history: false},
                    confirm: {
                        confirm: true,
                        buttons: [
                            {
                                text: "Przenieś do kolejki",
                                addClass: "btn-primary",
                                click: function (notice) {
                                    notice.remove();
                                    self.przeniesDoKolejki(wpis);
                                }
                            },
                            {
                                text: "Zostaw",
                                click: function (notice) {
                                    notice.remove();
                                    self.zostawPlik(wpis);
                                }
                            }
                        ]
                    }
                });
            });
            // okienka plikow obsluzonych gdzie indziej (inna karta, HA, start pliku) - zamknij
            _.each(_.keys(okienkaBezStartu), function (plik) {
                if (!aktualne[plik]) {
                    try { okienkaBezStartu[plik].remove(); } catch (e) {}
                    delete okienkaBezStartu[plik];
                }
            });
        };

        self.zakres = function (klucz) {
            var z = self.zakresyCzasow()[klucz];
            return z ? ("zakres " + z.min + "–" + z.max + ", domyślnie " + z.domyslnie) : "";
        };

        self.odswiez = function () {
            // loggedIn, nie isUser: isUser = czlonek grupy "users", konto tylko w "admins" by go nie mialo
            if (!self.loginState.loggedIn()) return;
            OctoPrint.simpleApiGet(PLUGIN).done(self.ustawStan);
        };

        self.komenda = function (komenda, dane) {
            return OctoPrint.simpleApiCommand(PLUGIN, komenda, dane || {})
                .fail(function (xhr) {
                    var tekst = (xhr.responseJSON && xhr.responseJSON.error) || xhr.statusText;
                    new PNotify({title: "D3D Drukarka", text: _.escape(tekst), type: "error", hide: false});
                })
                .always(self.odswiez);
        };

        // ------------------------------------------------------------ zasilanie

        self.przelaczZasilanie = function () {
            if (self.zasilanie()) {
                showConfirmationDialog({
                    title: "Wyłączyć drukarkę?",
                    message: "Zasilanie drukarki zostanie wyłączone (najpierw rozłączenie).",
                    proceed: "Wyłącz",
                    onproceed: function () { self.komenda("wylacz"); }
                });
            } else {
                self.komenda("wlacz");
            }
        };

        // ------------------------------------------------------------ kolejka

        self.formatCzas = function (s) {
            if (!s) return "-";
            var h = Math.floor(s / 3600), m = Math.round((s % 3600) / 60);
            return h + " h " + m + " min";
        };
        self.formatData = function (t) {
            if (!t) return "-";
            return new Date(t).toLocaleString();
        };

        self.startTeraz = function (wpis) {
            showConfirmationDialog({
                title: "Start teraz",
                message: "Drukować " + _.escape(wpis.nazwa) + " teraz? (jesteś przy drukarce — stół pusty)",
                proceed: "Start",
                onproceed: function () { self.komenda("start_teraz", {plik: wpis.plik}); }
            });
        };

        function domyslnyCzas(minuty) {
            var d = new Date(Date.now() + minuty * 60000);
            d.setSeconds(0, 0);
            var off = d.getTimezoneOffset() * 60000;
            return new Date(d.getTime() - off).toISOString().slice(0, 16);
        }

        self.noweZdjecie = function () {
            self.adresZdjecia(BASEURL + "api/plugin/" + PLUGIN + "?zdjecie=1&_=" + Date.now());
        };

        self.wybierz = function (wpis, tryb) {
            self.zadanieDoPotwierdzenia(null);
            self.tryb(tryb);
            self.wybrany(wpis.plik);
            self.czasWybrany(domyslnyCzas(tryb === "koniec_o" ? 60 + Math.round((wpis.czas_s || 0) / 60) : 30));
            self.noweZdjecie();
        };
        self.wybierzStartO = function (wpis) { self.wybierz(wpis, "start_o"); };
        self.wybierzKoniecO = function (wpis) { self.wybierz(wpis, "koniec_o"); };
        self.anulujWybor = function () {
            self.wybrany(null);
            self.zadanieDoPotwierdzenia(null);
        };

        self.uzbroj = function () {
            var zid = self.zadanieDoPotwierdzenia();
            if (zid) {
                self.komenda("potwierdz", {id: zid, czas: self.czasWybrany(), stol_pusty_potwierdzony: true})
                    .done(self.anulujWybor);
                return;
            }
            self.komenda("uzbroj", {
                plik: self.wybrany(),
                tryb: self.tryb(),
                czas: self.czasWybrany(),
                stol_pusty_potwierdzony: true
            }).done(self.anulujWybor);
        };

        self.usunZKolejki = function (wpis) {
            showConfirmationDialog({
                title: "Usuń z kolejki",
                message: _.escape(wpis.nazwa) + " zostanie przeniesiony do głównego folderu.",
                proceed: "Przenieś",
                onproceed: function () { self.komenda("usun_z_kolejki", {plik: wpis.plik}); }
            });
        };

        self.ponowniePotwierdz = function (z) {
            self.zadanieDoPotwierdzenia(z.id);
            self.tryb("start_o");
            self.wybrany(z.plik);
            self.czasWybrany(domyslnyCzas(5));
            self.noweZdjecie();
        };

        self.anulujZadanie = function (z) {
            self.komenda("anuluj", {id: z.id});
        };

        // ------------------------------------------------------------ ustawienia

        self.zerujMesh = function () {
            showConfirmationDialog({
                message: "Wyzerować licznik wydruków od ostatniego mesha?",
                onproceed: function () { self.komenda("zeruj_mesh"); }
            });
        };

        self.testCzujnika = function () {
            self.wynikTestu("…");
            OctoPrint.simpleApiCommand(PLUGIN, "test_czujnika", {}).done(function (r) {
                if (r.ok) {
                    self.wynikTestu("Pin " + r.pin + ": " + r.poziom + " (" + (r.poziom === "lo" ? "filament jest" : "brak filamentu") +
                        "), stan po filtrze: " + r.filament + ", GPIO: " + r.gpio);
                } else {
                    self.wynikTestu("Błąd: " + r.blad);
                }
            });
        };

        // ------------------------------------------------------------ komunikaty z serwera

        self.onDataUpdaterPluginMessage = function (plugin, data) {
            if (plugin !== PLUGIN || !data) return;
            if (data.typ === "stan") {
                var kolejka = self.kolejka();
                self.ustawStan(data.stan);
                self.kolejka(kolejka);
                // lista plikow zmienia sie rzadziej - odswiez w tle
                OctoPrint.simpleApiGet(PLUGIN).done(function (s) { self.kolejka(s.kolejka || []); });
            } else if (data.typ === "powiadomienie") {
                new PNotify({
                    title: _.escape(data.tytul),
                    text: _.escape(data.tekst),
                    type: data.poziom,
                    hide: data.poziom !== "error"
                });
            }
        };

        self.onUserLoggedIn = self.odswiez;
        self.onStartupComplete = self.odswiez;
        self.onTabChange = function (next) {
            if (next === "#tab_plugin_" + PLUGIN) self.odswiez();
        };
        self.onEventUpdatedFiles = self.odswiez;
    }

    OCTOPRINT_VIEWMODELS.push({
        construct: D3dDrukarkaViewModel,
        dependencies: ["settingsViewModel", "loginStateViewModel"],
        elements: ["#navbar_plugin_d3d_drukarka", "#tab_plugin_d3d_drukarka", "#settings_plugin_d3d_drukarka"]
    });
});
