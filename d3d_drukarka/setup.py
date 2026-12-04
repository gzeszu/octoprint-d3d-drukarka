# -*- coding: utf-8 -*-
"""Instalacja wtyczki D3D Drukarka (Plugin Manager -> Install from file -> ten .zip)."""

from setuptools import setup

# lgpio: kolo z PyPI dla Pi 3 (armv7l, Python 3.11) jest samowystarczalne (zawiera biblioteke C,
# wymaga tylko libc). Kolo z piwheels o tej samej nazwie wymaga systemowej liblgpio.so.1,
# dlatego wskazujemy konkretny plik z PyPI z suma sha256. Na innych komputerach (testy)
# lgpio nie jest instalowane - wtyczka dziala wtedy tylko w trybie symulacji.
LGPIO_ARMV7_PY311 = (
    "lgpio @ https://files.pythonhosted.org/packages/78/4e/5721ae44b29e4fe9175f68c881694e3713066590739a7c87f8cee2835c25/"
    "lgpio-0.2.2.0-cp311-cp311-linux_armv7l.whl"
    "#sha256=5b3c403e1fba9c17d178f1bde102726c548fc5c4fc1ccf5ec3e18f3c08e07e04"
    " ; platform_machine == 'armv7l' and python_version == '3.11'"
)

setup(
    name="OctoPrint-D3dDrukarka",
    version="1.2.1",
    description="Zasilanie (przekaznik), czujnik filamentu i kolejka dla Ender 3 V2 (projekt Druk 3d)",
    license="AGPLv3",
    packages=["octoprint_d3d_drukarka"],
    package_data={
        "octoprint_d3d_drukarka": [
            "templates/*.jinja2",
            "static/js/*.js",
            "static/css/*.css",
        ]
    },
    zip_safe=False,
    python_requires=">=3.9,<4",
    install_requires=[LGPIO_ARMV7_PY311],
    entry_points={"octoprint.plugin": ["d3d_drukarka = octoprint_d3d_drukarka"]},
)
