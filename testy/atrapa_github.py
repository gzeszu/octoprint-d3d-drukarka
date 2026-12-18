# -*- coding: utf-8 -*-
"""Lokalna atrapa GitHuba (API Releases + pobieranie załączników) dla testów aktualizacji.

Działa jako serwer pośredniczący HTTPS (proxy, metoda CONNECT) na 127.0.0.1:<port>:
- połączenia do github.com i api.github.com są przechwytywane: atrapa przedstawia się certyfikatem
  podpisanym przez testowy urząd (CA) utworzony w katalogu wyników i odpowiada sama,
- połączenia do innych hostów (np. pypi.org - pip pobiera setuptools do budowania paczki)
  są przekazywane bez zmian do prawdziwego serwera (tunel).
OctoPrint i pip dostają: HTTPS_PROXY=http://127.0.0.1:<port>, REQUESTS_CA_BUNDLE / PIP_CERT =
systemowe CA + testowe CA. Dzięki temu test używa dokładnie tych adresów, które są w wtyczce
(api.github.com/repos/.../releases, github.com/.../releases/download/{tag}/d3d_drukarka.zip),
bez zmian w OctoPrincie i bez publikowania czegokolwiek.

Obsługiwane ścieżki (repo gzeszu/octoprint-d3d-drukarka):
  GET api.github.com/repos/<user>/<repo>/releases                       -> lista wydań (Atrapa.wydania)
  GET github.com/<user>/<repo>/releases/download/<tag>/d3d_drukarka.zip  -> plik z Atrapa.pliki[tag]
  GET github.com/<user>/<repo>/releases/latest/download/d3d_drukarka.zip -> 302 do najnowszego wydania
Każde żądanie trafia do Atrapa.log.
"""

import http.server
import json
import os
import select
import socket
import socketserver
import ssl
import subprocess
import threading

PRZECHWYTYWANE = {"github.com", "api.github.com"}
SYSTEMOWE_CA = "/etc/ssl/certs/ca-certificates.crt"


def utworz_certyfikaty(katalog):
    """Testowe CA + certyfikat dla github.com/api.github.com (openssl). Zwraca (cert, klucz, pakiet_ca)."""
    os.makedirs(katalog, exist_ok=True)
    ca_k, ca_c = os.path.join(katalog, "ca.key"), os.path.join(katalog, "ca.pem")
    s_k, s_csr, s_c = (os.path.join(katalog, n) for n in ("serwer.key", "serwer.csr", "serwer.pem"))
    ext = os.path.join(katalog, "serwer.ext")
    pakiet = os.path.join(katalog, "pakiet-ca.pem")
    if not os.path.exists(pakiet):
        run = lambda *a: subprocess.run(["openssl", *a], check=True, capture_output=True)  # noqa: E731
        run("req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2", "-subj", "/CN=Atrapa GitHub CA (test D3D)",
            "-keyout", ca_k, "-out", ca_c)
        run("req", "-newkey", "rsa:2048", "-nodes", "-subj", "/CN=github.com", "-keyout", s_k, "-out", s_csr)
        with open(ext, "w") as f:
            f.write("subjectAltName=DNS:github.com,DNS:api.github.com\nextendedKeyUsage=serverAuth\n")
        run("x509", "-req", "-in", s_csr, "-CA", ca_c, "-CAkey", ca_k, "-CAcreateserial", "-days", "2",
            "-extfile", ext, "-out", s_c)
        with open(pakiet, "w") as f:
            with open(SYSTEMOWE_CA) as sys_ca:
                f.write(sys_ca.read())
            with open(ca_c) as c:
                f.write("\n" + c.read())
    return s_c, s_k, pakiet


class Atrapa:
    user = "gzeszu"
    repo = "octoprint-d3d-drukarka"
    wydania = []      # lista słowników jak w API GitHuba
    pliki = {}        # tag -> ścieżka lokalnego d3d_drukarka.zip
    log = []          # (host, metoda, ścieżka, kod)
    _serwer = None
    port = None

    @classmethod
    def wydanie(cls, tag, draft=False, prerelease=False, opublikowane="2026-12-18T12:00:00Z"):
        return {
            "name": "D3D Drukarka %s" % tag.lstrip("v"),
            "tag_name": tag,
            "html_url": "https://github.com/%s/%s/releases/tag/%s" % (cls.user, cls.repo, tag),
            "draft": draft,
            "prerelease": prerelease,
            "published_at": opublikowane,
            "target_commitish": "main",
            "body": "test",
        }

    @classmethod
    def start(cls, katalog_certow, port=0):
        cert, klucz, pakiet = utworz_certyfikaty(katalog_certow)
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(cert, klucz)
        _Obsluga.ctx = ctx
        cls._serwer = _Serwer(("127.0.0.1", port), _Obsluga)
        cls.port = cls._serwer.server_address[1]
        threading.Thread(target=cls._serwer.serve_forever, daemon=True).start()
        return {
            "HTTPS_PROXY": "http://127.0.0.1:%d" % cls.port,
            "https_proxy": "http://127.0.0.1:%d" % cls.port,
            "NO_PROXY": "127.0.0.1,localhost",
            "no_proxy": "127.0.0.1,localhost",
            "REQUESTS_CA_BUNDLE": pakiet,
            "PIP_CERT": pakiet,
            "SSL_CERT_FILE": pakiet,
        }

    @classmethod
    def stop(cls):
        if cls._serwer:
            cls._serwer.shutdown()
            cls._serwer.server_close()
            cls._serwer = None


class _Serwer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def _tunel(a, b):
    socks = [a, b]
    try:
        while True:
            r, _, x = select.select(socks, [], socks, 60)
            if x or not r:
                return
            for s in r:
                dane = s.recv(65536)
                if not dane:
                    return
                (b if s is a else a).sendall(dane)
    except OSError:
        return


class _Obsluga(http.server.BaseHTTPRequestHandler):
    ctx = None
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def do_CONNECT(self):
        host, _, port = self.path.partition(":")
        port = int(port or 443)
        if host not in PRZECHWYTYWANE:
            try:
                zdalny = socket.create_connection((host, port), timeout=30)
            except OSError:
                self.send_error(502)
                return
            self.send_response(200, "Connection Established")
            self.end_headers()
            _tunel(self.connection, zdalny)
            zdalny.close()
            self.close_connection = True
            return
        self.send_response(200, "Connection Established")
        self.end_headers()
        try:
            tls = self.ctx.wrap_socket(self.connection, server_side=True)
        except (ssl.SSLError, OSError):
            self.close_connection = True
            return
        _Github(tls, self.client_address, self.server, host)
        self.close_connection = True


class _Github(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def __init__(self, sock, adres, serwer, host):
        self.host = host
        super().__init__(sock, adres, serwer)

    def log_message(self, *a):
        pass

    def _wyslij(self, kod, tresc=b"", typ="application/json", naglowki=None):
        Atrapa.log.append((self.host, self.command, self.path, kod))
        self.send_response(kod)
        self.send_header("Content-Type", typ)
        self.send_header("Content-Length", str(len(tresc)))
        for k, v in (naglowki or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(tresc)

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        sciezka = self.path.split("?", 1)[0]
        baza = "/%s/%s" % (Atrapa.user, Atrapa.repo)
        if self.host == "api.github.com" and sciezka == "/repos%s/releases" % baza:
            tresc = json.dumps(Atrapa.wydania).encode()
            return self._wyslij(200, tresc, naglowki={"X-RateLimit-Limit": "60", "X-RateLimit-Remaining": "59"})
        if self.host == "github.com" and sciezka == baza + "/releases/latest/download/d3d_drukarka.zip":
            opublikowane = [w for w in Atrapa.wydania if not w["draft"] and not w["prerelease"]]
            if not opublikowane:
                return self._wyslij(404, b"Not Found", "text/plain")
            tag = max(opublikowane, key=lambda w: w["published_at"])["tag_name"]
            cel = "https://github.com%s/releases/download/%s/d3d_drukarka.zip" % (baza, tag)
            return self._wyslij(302, b"", "text/html", {"Location": cel})
        pref = baza + "/releases/download/"
        if self.host == "github.com" and sciezka.startswith(pref) and sciezka.endswith("/d3d_drukarka.zip"):
            tag = sciezka[len(pref):-len("/d3d_drukarka.zip")]
            plik = Atrapa.pliki.get(tag)
            if plik and any(w["tag_name"] == tag and not w["draft"] for w in Atrapa.wydania):
                with open(plik, "rb") as f:
                    return self._wyslij(200, f.read(), "application/zip")
        return self._wyslij(404, json.dumps({"message": "Not Found"}).encode())
