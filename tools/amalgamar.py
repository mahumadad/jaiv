#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Genera `jaiv` (un solo archivo) concatenando los módulos de src/jaiv/ en el orden de MODULOS.

  python3 tools/amalgamar.py            escribe jaiv
  python3 tools/amalgamar.py --check    no escribe: sale con 1 si jaiv no es lo que sale de src/jaiv/

Un módulo puede llevar bloques `# jaiv:solo-fuente` … `# jaiv:fin` (los imports entre módulos y de la stdlib que
el linter necesita): la amalgama los quita, porque en el archivo único todo comparte un solo espacio de nombres.
Lo demás se copia byte a byte.
"""
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
# El orden es el de la amalgama: lo que se usa al definir (constantes, el docstring) va antes que quien lo usa.
MODULOS = [
    "__init__.py",
    "textos.py",
    "config.py",
    "identidad.py",
    "transcripts.py",
    "procesos.py",
    "arbol.py",
    "avisos.py",
    "comun.py",
    "eventos.py",
    "fuentes/base.py",
    "fuentes/claude.py",
    "ui.py",
    "estados.py",
    "tarjetas.py",
    "uso.py",
    "prs.py",
    "resumenes.py",
    "memoria.py",
    "agentes.py",
    "maquinas.py",
    "hooks.py",
    "historial.py",
    "panel.py",
    "acciones.py",
    "entrada.py",
    "cli.py",
]
INICIO, FIN = "# jaiv:solo-fuente", "# jaiv:fin"


def sin_solo_fuente(texto, nombre):
    salida, dentro = [], False
    for n, linea in enumerate(texto.splitlines(keepends=True), 1):
        marca = linea.rstrip("\r\n")
        if marca == INICIO and not dentro:
            dentro = True
        elif marca == FIN and dentro:
            dentro = False
        elif marca in (INICIO, FIN):
            sys.exit(f"{nombre}:{n}: {marca!r} {'anidado' if dentro else 'sin su apertura'}")
        elif not dentro:
            salida.append(linea)
    if dentro:
        sys.exit(f"{nombre}: falta {FIN!r}")
    return "".join(salida)


def amalgamar(raiz=RAIZ, modulos=MODULOS):
    src = raiz / "src/jaiv"
    return "".join(sin_solo_fuente(open(src / m, encoding="utf-8", newline="").read(), m) for m in modulos)


def main(argv):
    if argv not in ([], ["--check"]):
        sys.exit(__doc__)
    destino = RAIZ / "jaiv"
    texto = amalgamar().encode("utf-8")
    if argv:
        if not destino.exists() or destino.read_bytes() != texto:
            print("jaiv no está al día con src/jaiv/: corre `python3 tools/amalgamar.py` y commitea el resultado", file=sys.stderr)
            return 1
        return 0
    nuevo = not destino.exists()
    destino.write_bytes(texto)
    if nuevo:
        destino.chmod(0o755)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
