#!/usr/bin/env -S python3 -I
# SPDX-License-Identifier: MIT
"""jAIv (se lee "hive") — ve en vivo a todos tus agentes de Claude Code, de todas tus cuentas.

  jaiv [-m min]                 panel en vivo: una tarjeta por agente (escritorio, terminal, headless
                                y subagentes) activo en los últimos min minutos (default 30) o con
                                proceso vivo; uso del plan por cuenta; avisa lo que pide atención
  jaiv --una [-g] [-z] [-a]     una captura sin interacción (-g familias, -z compacto, -a cuentas)
  jaiv --sin-uso                no lanza /usage: muestra solo la lectura guardada si es reciente
                                (el estado de los PR se pide con gh si está en el PATH; sin gh no se muestra)
  jaiv --solo-lectura           apaga r, x, b y las opciones numeradas (igual que [acciones] activas = false)
  jaiv --json                   el estado de esta máquina en JSON (lo lee otro jAIv por ssh); no lanza /usage
  jaiv responder <id> <texto>   lo que hace la tecla r sobre un worker, sin preguntar (para otro jAIv por ssh)
  jaiv detener <id>             lo que hace la tecla x sobre un worker, sin preguntar (para otro jAIv por ssh)
  jaiv arbol [-w] [horas]       árbol orquestador → workers → subagentes (-w en vivo)
  jaiv historial [opciones]     el historial local (si lo activas con [historial]): sesiones, --comparar, --arbol, --uso, --indexar,
                                --reconstruir, --borrar; con --json sale en JSON
  jaiv doctor                   qué detecta en esta máquina; ofrece guardar ~/.config/jaiv/config.toml
  jaiv hook                     para un hook de Claude Code (Notification, Stop): anota el evento por stdin
  jaiv --version                imprime la versión

Solo lee los datos de Claude: los transcripts de cada cuenta (con sus subagentes), /usage (sin
guardar sesión), los claude vivos (ps: árbol, argumentos, CLAUDE_CODE_SESSION_ID), `claude agents --json` si
existe, los settings*.json (solo para ver si declaran hooks) y, si existen, runs/padres.tsv (fecha, padre,
hijo, rol, carpeta y, opcional, la carpeta de config del worker) con el estado final de cada worker. Escribe solo
su estado en ~/.local/state/jaiv (y ahí `jaiv hook` anota eventos.jsonl; con [historial] activo = true, historial.sqlite3, sin textos
de conversaciones) y, si dices que sí, la config. Con
[[maquina]] corre `ssh <host> jaiv --json` en segundo plano; r y x sobre sus workers corren `jaiv responder|detener` por ssh.

Cuentas: ~/.config/jaiv/config.toml (idioma = "es"|"en"; [[cuenta]] config_dir, nombre, alias, color, comando, proveedor;
[[maquina]] nombre, ssh, cada_s; [uso], [delegador], [avisos], [memoria], [acciones], [costo], [historial]); sin él, ~/.claude y las ~/.claude* con sesión
iniciada. La de una sesión sale de su session-owner, de <config>/sessions/<pid>.json, de CLAUDE_CONFIG_DIR del proceso
vivo, de padres.tsv o de una carpeta projects propia ("nombre?"); sin nada de eso, "?".
Idioma: `idioma` de la config manda; si no, LC_ALL, LC_MESSAGES o LANG (es* → español, otro valor → inglés); sin ninguno, español.
"""
import codecs, contextlib, fcntl, hashlib, json, os, re, shlex, subprocess, sys, tempfile, time
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import Protocol

try:
    import tomllib
except ImportError:  # Python < 3.11: la config va en config.json
    tomllib = None

try:
    import sqlite3
except ImportError:  # un Python sin sqlite3: el historial queda apagado y doctor lo dice
    sqlite3 = None

__version__ = "0.2.0"
HOME = Path.home()
CONFIG = HOME / ".config/jaiv/config.toml"
# None: salen de las cuentas. Las variables fijan una sola carpeta.
PROJECTS = Path(os.environ["ARBOL_PROJECTS"]) if "ARBOL_PROJECTS" in os.environ else None
RUNS = Path(os.environ["ARBOL_RUNS"]) if "ARBOL_RUNS" in os.environ else None
_PROYECTOS, _REGISTROS = [], []  # las carpetas descubiertas en el último setup()
# colores de cuenta: ninguno es un color de estado
PALETA = {"azul": "34", "naranja": "38;5;208", "violeta": "38;5;99", "oliva": "38;5;142", "cafe": "38;5;130", "rosa": "38;5;211"}
RESPONDER = ["delegate", "reply", "{sid}", "-C", "{dir}", "{mensaje}"]
SETUP_CADA_S = 60
MAQUINA_CADA_S = 30         # cada cuánto se lee una máquina por ssh, si no dice cada_s
MAQUINA_MAX_S = 15          # un ssh que tarda más se corta
MAQUINA_ESPERA_MAX_S = 300  # tope de la espera entre reintentos tras fallar
SNAPSHOT_VERSION = 1        # versión del JSON de `jaiv --json`
HISTORIAL_DIAS = 90         # [historial] dias: cuánto se conservan los eventos del historial
LOOP_MIN = 3
STALL_S = 300            # corriendo y sin escribir hace más de esto → ¿colgado?
AVISO_COLGADO_MAX = 3600  # no avisar de colgados más viejos que esto (huérfanos antiguos)
SUB_TERMINADOS = 3       # subagentes terminados que se muestran por sesión

TTY = sys.stdout.isatty()
NO_COLOR = bool(os.environ.get("NO_COLOR"))  # no-color.org: con la variable puesta no sale ningún código de color
COSTO_MOSTRAR = True  # [costo] mostrar: con false no sale ningún importe en dinero (los tokens siguen)
SOLO_LECTURA = False  # --solo-lectura (o [acciones] activas = false): r, x, b, las opciones numeradas y responder/detener se niegan
TEMA = {}  # código SGR → el que lo reemplaza en el tema elegido ([panel] tema); vacío = la paleta de siempre
def c(code, s): return f"\033[{TEMA.get(code, code)}m{s}\033[0m" if TTY and not NO_COLOR else s

