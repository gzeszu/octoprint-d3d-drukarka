# -*- coding: utf-8 -*-
"""Lokalny test workflow .github/workflows/wydanie.yml (bez GitHuba, nic nie jest publikowane).

Uruchomienie (z katalogu repo; potrzebny PyYAML - jest w venv OctoPrinta):
    D3D_ZLECENIE=<ID> ~/AI/test/srodowisko/octoprint-2.0.2/venv/bin/python -I testy/test_wydanie.py

Sprawdza statycznie: wyzwalacz tylko tagi vX.Y.Z, uprawnienia tylko contents: write, brak sekretów
(tylko github.token), brak --draft/--prerelease. Potem wykonuje kroki `run:` w kopii repo (w katalogu
wyników) tak jak runner (bash -e, GITHUB_REF_NAME, GITHUB_ENV), z atrapą programu gh:
 w1  tag = v<wersja z setup.py> -> sukces, gh release create <tag> dist/d3d_drukarka.zip (bez szkicu
     i prerelease), d3d_drukarka.zip identyczny z dist/d3d_drukarka-<wersja>.zip z pakuj.py,
 w2  tag niezgodny z wersją -> przerwanie na kroku zgodności, gh nie jest wywołany.
Wynik: <wyniki>/testy/wydanie.json
"""

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import srodowisko  # noqa: E402
import yaml  # noqa: E402

REPO = srodowisko.REPO
WORKFLOW = os.path.join(REPO, ".github", "workflows", "wydanie.yml")
KATALOG = os.path.join(srodowisko.WYNIKI, "test-wydanie")
WYNIKI = []


def ok(nazwa, warunek, opis):
    WYNIKI.append({"test": nazwa, "ok": bool(warunek), "opis": opis})
    print(("OK   " if warunek else "BLAD ") + nazwa + ": " + opis)
    if not warunek:
        raise AssertionError(nazwa + ": " + opis)


def sha(p):
    with open(p, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def wersja():
    with open(os.path.join(REPO, "d3d_drukarka", "setup.py"), encoding="utf-8") as f:
        return re.search(r'version="([^"]+)"', f.read()).group(1)


def uruchom_workflow(wf, tag, nazwa):
    """Kopia repo (bez .git, dist) + kroki run: po kolei. Zwraca (kod, nr_kroku, wywolania_gh, katalog)."""
    kat = os.path.join(KATALOG, nazwa)
    shutil.rmtree(kat, ignore_errors=True)
    shutil.copytree(REPO, os.path.join(kat, "repo"),
                    ignore=shutil.ignore_patterns(".git", "dist", "__pycache__", "*.pyc", "build", "*.egg-info"))
    bin_ = os.path.join(kat, "bin")
    os.makedirs(bin_)
    gh_log = os.path.join(kat, "gh.log")
    with open(os.path.join(bin_, "gh"), "w") as f:
        f.write('#!/bin/sh\nprintf "%%s\\n" "$@" > "%s.$$"\ncat "%s.$$" >> "%s"; echo "---" >> "%s"\n'
                'test -n "$GH_TOKEN" || { echo "brak GH_TOKEN" >&2; exit 4; }\n' % (gh_log, gh_log, gh_log, gh_log))
    os.chmod(os.path.join(bin_, "gh"), 0o755)
    github_env = os.path.join(kat, "github_env")
    open(github_env, "w").close()
    env = {"PATH": bin_ + ":/usr/bin:/bin", "HOME": kat, "GITHUB_REF_NAME": tag, "GITHUB_REF": "refs/tags/" + tag,
           "GITHUB_ENV": github_env, "LANG": "C.UTF-8"}
    kroki = wf["jobs"]["wydanie"]["steps"]
    for nr, krok in enumerate(kroki):
        if "run" not in krok:
            continue
        e = dict(env)
        with open(github_env) as f:
            for linia in f:
                if "=" in linia:
                    k, v = linia.rstrip("\n").split("=", 1)
                    e[k] = v
        for k, v in (krok.get("env") or {}).items():
            e[k] = "atrapa-tokenu" if "github.token" in str(v) else str(v)
        r = subprocess.run(["bash", "-e", "-c", krok["run"]], cwd=os.path.join(kat, "repo"), env=e,
                           capture_output=True, text=True)
        with open(os.path.join(kat, "krok-%d.log" % nr), "w") as f:
            f.write(r.stdout + r.stderr)
        if r.returncode != 0:
            return r.returncode, nr, _gh(gh_log), kat, r.stdout + r.stderr
    return 0, None, _gh(gh_log), kat, ""


def _gh(gh_log):
    if not os.path.exists(gh_log):
        return []
    with open(gh_log) as f:
        return [b.strip().split("\n") for b in f.read().split("---") if b.strip()]


def main():
    os.makedirs(KATALOG, exist_ok=True)
    with open(WORKFLOW, encoding="utf-8") as f:
        tekst = f.read()
    wf = yaml.safe_load(tekst)
    na = wf.get("on", wf.get(True))  # PyYAML czyta klucz "on" jako True
    ok("s1_wyzwalacz", list(na.keys()) == ["push"] and na["push"] == {"tags": ["v[0-9]+.[0-9]+.[0-9]+"]},
       "tylko push tagu vX.Y.Z: %s" % na)
    ok("s2_uprawnienia", wf.get("permissions") == {"contents": "write"}
       and all("permissions" not in j for j in wf["jobs"].values()), "permissions: %s" % wf.get("permissions"))
    ok("s3_bez_sekretow", "secrets." not in tekst and tekst.count("github.token") == 1,
       "brak secrets.*, jedyny token: wbudowany github.token")
    ok("s4_nie_szkic_nie_prerelease", "--draft" not in tekst and "--prerelease" not in tekst, "brak --draft i --prerelease")

    w = wersja()
    subprocess.run([sys.executable, "-I", os.path.join(REPO, "pakuj.py")], check=True, capture_output=True)
    ref = os.path.join(REPO, "dist", "d3d_drukarka-%s.zip" % w)

    kod, krok, gh, kat, _ = uruchom_workflow(wf, "v" + w, "w1-zgodny")
    zal = os.path.join(kat, "repo", "dist", "d3d_drukarka.zip")
    ok("w1_sukces", kod == 0, "tag v%s: kod %s" % (w, kod))
    ok("w1_gh_release", len(gh) == 1 and gh[0][:4] == ["release", "create", "v" + w, "dist/d3d_drukarka.zip"]
       and "--draft" not in gh[0] and "--prerelease" not in gh[0] and "--verify-tag" in gh[0],
       "gh %s" % " ".join(gh[0]) if gh else "gh nie wywołany")
    ok("w1_zalacznik", os.path.exists(zal) and sha(zal) == sha(ref),
       "d3d_drukarka.zip = dist/d3d_drukarka-%s.zip z pakuj.py (sha256 %s)" % (w, sha(ref)))
    notatki = os.path.join(kat, "repo", "notatki.md")
    with open(notatki, encoding="utf-8") as f:
        tresc_notatek = f.read()
    ok("w1_notatki", tresc_notatek.startswith(w + ":"), "notatki wydania z d3d_drukarka/README.md: %s…" % tresc_notatek[:60])

    kod, krok, gh, kat, wyj = uruchom_workflow(wf, "v9.9.9", "w2-niezgodny")
    nazwa_kroku = wf["jobs"]["wydanie"]["steps"][krok]["name"] if krok is not None else None
    ok("w2_przerwanie", kod != 0 and nazwa_kroku == "Zgodnosc tagu z wersja wtyczki" and not gh
       and "nie zgadza sie" in wyj,
       "tag v9.9.9 przy wersji %s: kod %s, krok '%s', gh wywołany: %s" % (w, kod, nazwa_kroku, bool(gh)))

    with open(srodowisko.plik_wyniku("wydanie.json"), "w", encoding="utf-8") as f:
        json.dump({"wersja": w, "wyniki": WYNIKI}, f, ensure_ascii=False, indent=1)
    print("\nWSZYSTKIE OK (%d)" % len(WYNIKI))


if __name__ == "__main__":
    main()
