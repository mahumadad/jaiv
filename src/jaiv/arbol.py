# jaiv:solo-fuente
# estado de un worker y `jaiv arbol` (render)
import json, time
from pathlib import Path
from jaiv import AVISO_COLGADO_MAX, SUB_TERMINADOS, c
from jaiv.textos import t
from jaiv.config import cuentas, setup
from jaiv.identidad import Identidad, ruta_run
from jaiv.transcripts import corto, en_curso, leer_padres, subagentes, ubicar
from jaiv.procesos import corriendo
from jaiv.comun import umbral
from jaiv.fuentes.claude import Seguidor
from jaiv.ui import est_ui
# jaiv:fin
def estado_worker(sid, procesos, lanzado=0.0):
    """lanzado: cuándo se le encargó el último turno (padres.tsv). delegate solo guarda en runs/ los turnos que
    terminan, así que uno que muere dejaría a la vista el resultado anterior."""
    if corriendo(sid, procesos):
        return "corriendo"
    ult = ultimo_turno(sid)
    if ult is None:
        return "sin resultado"
    try:
        escrito = ruta_run(f"{sid}.jsonl").stat().st_mtime
    except OSError:
        return "sin resultado"
    return "turno sin resultado" if lanzado > escrito else estado_turno(ult)


def ultimo_turno(sid):
    """Última fila de runs/<sid>.jsonl, o None si no la hay o no es un objeto."""
    try:
        ult = json.loads(ruta_run(f"{sid}.jsonl").read_text().splitlines()[-1])
    except (OSError, ValueError, IndexError):
        return None
    return ult if isinstance(ult, dict) else None


def estado_turno(turno):
    if turno.get("is_error"):
        return "error"
    so = turno.get("structured_output")
    est = so.get("estado") if isinstance(so, dict) else None
    return est if isinstance(est, str) and est else "terminado"


COLOR = {"corriendo": "36", "activo": "36", "terminado": "32", "pregunta": "33",
         "bloqueado": "31", "error": "31", "sin resultado": "90", "turno sin resultado": "90", "inactivo": "90"}
ALERTA = ("pregunta", "bloqueado", "error")


def edad(ts):
    s = int(time.time() - ts)
    return f"{s}s" if s < 60 else f"{s // 60}m" if s < 3600 else f"{s // 3600}h{s % 3600 // 60:02d}m"


def cabecera(sid, info, estado, extra, eventos, nombre):
    """Línea de una sesión; agrega a eventos lo que merece aviso."""
    quieto = time.time() - info["mtime"]
    est = c(COLOR.get(estado, "0"), est_ui(estado))
    if estado == "corriendo" and quieto > umbral("stall_s", (info["cuenta"] or "").rstrip("?")):
        est += c("31", t("est.colgado"))
        if quieto < AVISO_COLGADO_MAX:
            eventos.append((f"{sid}:colgado", t("arbol.sin_actividad", nombre=nombre, edad=edad(info["mtime"]))))
    if estado in ALERTA:
        eventos.append((f"{sid}:{estado}", f"{nombre}: {est_ui(estado)}"))
    loop = ""
    if info["loop"]:
        loop = c("1;31", f" LOOP×{info['loop']}")
        eventos.append((f"{sid}:loop", t("arbol.repite", nombre=nombre, n=info["loop"], ultima=info["ultima"])))
    return (f"{c('1', sid[:8])} {extra}[{info['cuenta']}·{info['modelo']}] {est} "
            f"{t('arbol.hace', edad=edad(info['mtime']))} · {info['n_tools']} tools{loop}")


def render(horas, segs=None):
    """Devuelve (texto, eventos); eventos = [(clave única, mensaje)].
    segs: ruta → Seguidor ya leídos (los del panel); sin él, se lee todo de cero."""
    segs = {} if segs is None else segs
    conf = setup()
    filas = leer_padres(horas)
    if not filas:
        return t("arbol.sin_delegaciones", horas=horas, ruta=ruta_run("padres.tsv")), []
    hijos, meta = {}, {}
    for r in sorted(filas, key=lambda r: r["rol"] == "reply"):  # un reply no cambia de quién cuelga el worker
        if r["rol"] != "reply" or r["hijo"] not in meta:
            lst = hijos.setdefault(r["padre"], [])
            if r["hijo"] not in lst:
                lst.append(r["hijo"])
        m = meta.setdefault(r["hijo"], {"rol": r["rol"], "dir": r["dir"], "replies": 0})
        if r["rol"] == "reply":
            m["replies"] += 1
    rutas = ubicar((set(hijos) | set(meta)) - {"sin-padre"})
    mapa = cuentas(conf["cuentas"])
    procesos = en_curso()
    quien = Identidad(procesos, conf["cuentas"], [tuple(r.values()) for r in filas])
    out, eventos, vistos = [], [], set()

    def analizar(ruta, cuenta=None):
        s = segs.get(ruta)
        if s is None:
            s = segs[ruta] = Seguidor(ruta)
        s.actualizar(mapa)
        cuenta = cuenta or quien.de(ruta.stem, s)
        s.cuenta_u = cuenta.rstrip("?")
        return {"cuenta": cuenta, "modelo": s.modelo, "input": corto(s.input) if s.input else "",
                "ultima": s.ultima, "loop": s.loop, "n_tools": s.n_tools, "mtime": s.mtime}

    def detalle(pref, info):
        if info["input"]:
            out.append(f"{pref}   {c('90', '▸ ' + info['input'])}")
        if info["ultima"]:
            out.append(f"{pref}   {c('90', '⚙ ' + info['ultima'])}")

    def nodo_sub(s, cuenta, pref, ultimo):
        mt = s["meta"]
        rama, cont = ("└─ " if ultimo else "├─ "), ("   " if ultimo else "│  ")
        info = analizar(s["ruta"], cuenta) if s["ruta"] else \
            {"cuenta": cuenta, "modelo": "?", "input": "", "ultima": "", "loop": 0, "n_tools": 0, "mtime": s["mtime"]}
        if mt.get("model"):
            info["modelo"] = mt["model"].replace("claude-", "")
        estado = "terminado" if mt.get("finished") else "corriendo"
        nombre = t("arbol.nombre_sub", tipo=mt.get("agentType", "?"))
        extra = c("33", f"⤷ {mt.get('agentType', '?')} ") + c("90", f"{corto(mt.get('description', ''), 40)} ")
        out.append(f"{pref}{rama}{cabecera(s['id'], info, estado, extra, eventos, nombre)}")
        if not mt.get("description"):
            detalle(pref + cont, info)
        elif info["ultima"] and estado == "corriendo":
            out.append(f"{pref}{cont}   {c('90', '⚙ ' + info['ultima'])}")

    def nodo(sid, pref, ultimo, raiz):
        if sid in vistos:
            return
        vistos.add(sid)
        rama = "" if raiz else ("└─ " if ultimo else "├─ ")
        cont = "" if raiz else ("   " if ultimo else "│  ")
        info, subs = None, []
        if sid == "sin-padre":
            out.append(c("1", t("arbol.fuera")))
        elif sid not in rutas:
            out.append(f"{pref}{rama}{t('arbol.no_transcript', sid=sid[:8])}")
        else:
            info = analizar(rutas[sid])
            subs = subagentes(rutas[sid])
            if raiz:
                estado = "activo" if time.time() - info["mtime"] < 120 else "inactivo"
                extra, nombre = c("35", t("arbol.orquestador")), t("arbol.nombre_orq", sid=sid[:8])
            else:
                m = meta[sid]
                estado = estado_worker(sid, procesos, max(r["ts"] for r in filas if r["hijo"] == sid))
                rp = f" ↺{m['replies']}" if m["replies"] else ""
                extra = c("34", f"{m['rol']}{rp} ") + c("90", f"{Path(m['dir']).name} ")
                nombre = f"worker {m['rol']} {sid[:8]}"
            out.append(f"{pref}{rama}{cabecera(sid, info, estado, extra, eventos, nombre)}")
            detalle(pref + cont, info)
        # hijos: subagentes en curso + los últimos terminados, luego workers de delegate
        vivos = [s for s in subs if not s["meta"].get("finished")]
        hechos = [s for s in subs if s["meta"].get("finished")]
        mostrar, ocultos = vivos + hechos[:SUB_TERMINADOS], len(hechos[SUB_TERMINADOS:])
        ws = hijos.get(sid, [])
        total = len(mostrar) + (1 if ocultos else 0) + len(ws)
        k = 0
        for s in mostrar:
            k += 1
            nodo_sub(s, info["cuenta"], pref + cont, k == total)
        if ocultos:
            k += 1
            out.append(f"{pref}{cont}{'└─ ' if k == total else '├─ '}{c('90', t('arbol.mas_terminados', n=ocultos))}")
        for h in ws:
            k += 1
            nodo(h, pref + cont, k == total, False)

    raices = [p for p in hijos if p not in meta]
    raices.sort(key=lambda p: max(r["ts"] for r in filas if r["padre"] == p), reverse=True)
    for r in raices:
        nodo(r, "", True, True)
        out.append("")
    return "\n".join(out).rstrip(), eventos


