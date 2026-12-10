# jaiv:solo-fuente
# de la sesión al estado visible: clasificar() y sus reglas
from jaiv.transcripts import termina_en_pregunta
from jaiv.procesos import corriendo
from jaiv.arbol import estado_worker, ultimo_turno
from jaiv.comun import (
    ERROR_ATENCION_S, ESPERA_LARGA, ESPERA_MAX_S, ESTILOS, MODOS_QUE_PREGUNTAN, SPINNER, TICK_S, dur,
)
# jaiv:fin
ATENCION = {"te pregunta", "plan: espera OK", "¿permiso?", "te necesita", "pregunta", "bloqueado", "error"}
GRUPO_COLOR = {0: "33", 1: "36", 2: "35", 3: "32", 4: "90"}  # atención, trabajando, espera input, terminado, quieto


def respuesta_worker(sid):
    ult = ultimo_turno(sid) or {}
    so = ult.get("structured_output")
    r = (so.get("respuesta") if isinstance(so, dict) else None) or ult.get("result")
    return r if isinstance(r, str) else ""


def pide_permiso(est, modo):
    return est.endswith("(¿permiso?)") and modo in MODOS_QUE_PREGUNTAN


def estado_visual(it, ahora):
    """La clave de ESTILOS con que se dibuja la sesión."""
    est, s = it["est"], it["s"]
    if it["alarmas"]:
        return "alarma"
    if est in ("error", "bloqueado", "error de API"):
        return "fallida"
    if est in ("te pregunta", "pregunta", "plan: espera OK") or est.startswith("te necesita") or pide_permiso(est, s.modo):
        return "necesita"
    if est.startswith("durmiendo"):
        return "durmiendo"
    if est == "interrumpida (Esc)" or est.endswith("sin resultado"):
        return "detenida"
    if it["grupo"] == 3:
        return "terminada"
    if s.fase in ("pensando", "herramienta") and it["grupo"] in (0, 1):
        return "trabajando"
    return {1: "esperando", 2: "espera"}.get(it["grupo"], "quieta")


def glifo_de(it, ahora):
    """(glifo, código SGR) del estado de la sesión; el peso va dentro del código."""
    clave = estado_visual(it, ahora)
    glifo, color, peso = ESTILOS[clave]
    if clave == "terminada" and ahora - it["s"].mtime > it["s"].umbral("terminada_gris_s"):  # lo ya entregado se apaga
        color, peso = "90", ""
    return glifo or SPINNER[int(ahora / TICK_S) % len(SPINNER)], f"{peso};{color}" if peso else color


def clasificar(seg, sid, worker, procesos, subs_vivos, ahora, lanzado=0.0, subs_mtime=0.0, proc=None):
    """→ (texto de estado, grupo, alarmas[]). subs_mtime: última escritura de sus subagentes vivos. proc: el
    <config>/sessions/<pid>.json de su proceso vivo, si lo hay; manda sobre lo que se deduce del transcript."""
    est, grupo, alarmas = desde_transcript(seg, sid, worker, procesos, subs_vivos, ahora, lanzado, subs_mtime)
    return segun_proceso(est, grupo, alarmas, seg, proc, ahora)


def en_reposo(seg, alarmas, quieto):
    """Terminó su turno: espera tu input solo si su último mensaje te pregunta algo; si no, está en reposo."""
    if termina_en_pregunta(seg.texto_entero):
        return "espera tu input", (0 if alarmas else 2 if quieto < 900 else 4), alarmas
    return "en reposo", (0 if alarmas else 4), alarmas


def segun_proceso(est, grupo, alarmas, seg, proc, ahora):
    """El status del proceso vivo: waiting te necesita (waitingFor dice qué), idle terminó su turno, busy trabaja y shell es
    un idle con shells en segundo plano (trabaja solo si el transcript dice que corre algo)."""
    status = proc.get("status") if proc else None
    trabajando = est.startswith("ejecutando") or est == "pensando"
    reposo = est in ("espera tu input", "en reposo")
    if status == "waiting":
        if est in ("te pregunta", "plan: espera OK"):  # esas dicen más que el aviso genérico
            return est, grupo, alarmas
        return f"te necesita · {proc.get('waitingFor') or 'input'}", 0, alarmas
    if status == "idle" and trabajando:  # lo que parecía un permiso o un cuelgue ya terminó
        return en_reposo(seg, [a for a in alarmas if a != "¿colgado?"], ahora - seg.mtime)
    if status == "shell" and est == "en reposo":  # shell = idle con shells en segundo plano: no es trabajar
        return "en reposo · shell en 2º plano", grupo, alarmas
    if status in ("shell", "busy") and (trabajando or (reposo and status == "busy")):  # un comando largo no es un permiso
        est = est.removesuffix(" (¿permiso?)") if trabajando else "pensando"
        return est, (0 if alarmas else 1), alarmas
    return est, grupo, alarmas


def desde_transcript(seg, sid, worker, procesos, subs_vivos, ahora, lanzado=0.0, subs_mtime=0.0):
    """→ (texto de estado, grupo, alarmas[]) según lo que dice el transcript."""
    quieto = ahora - seg.mtime
    alarmas = [f"LOOP×{seg.loop}"] if seg.loop else []
    if seg.frac_ctx > seg.umbral("ctx_alto") and seg.fase != "vacía" and seg.entry != "sdk-cli":  # un headless no se compacta a mano
        alarmas.append("compactar")
    if worker and not corriendo(sid, procesos):
        est = estado_worker(sid, procesos, lanzado)
        alarmas = [a for a in alarmas if a != "compactar"]  # un worker cerrado no se va a compactar
        return est, (0 if est in ATENCION or alarmas else 4 if est.endswith("sin resultado") else 3), alarmas
    if seg.fase == "vacía":
        return "abierta, sin turnos", 4, alarmas
    if seg.fase == "interrumpida":
        return "interrumpida (Esc)", (0 if alarmas else 2 if quieto < 900 else 4), alarmas
    if seg.fase == "error_final":
        return "error de API", (0 if alarmas or quieto < ERROR_ATENCION_S else 4), alarmas
    if seg.fase == "api_error":
        return "error de API, reintentando", (0 if quieto > 60 else 1), alarmas
    nombres = sorted(set(seg.pendientes.values()) - {None}) if seg.fase == "herramienta" else []
    espera_subs = f"espera {subs_vivos} subagente{'s' if subs_vivos > 1 else ''}"
    if seg.fase == "herramienta" and subs_vivos and {"Agent", "Task"} & set(nombres) \
            and not {"AskUserQuestion", "ExitPlanMode"} & set(nombres):
        # el padre no escribe mientras su subagente trabaja: la quietud es la del subagente
        est, quieto = espera_subs, ahora - max(seg.mtime, subs_mtime)
    elif seg.fase == "herramienta":
        if "AskUserQuestion" in nombres:
            return "te pregunta", 0, alarmas
        if "ExitPlanMode" in nombres:
            return "plan: espera OK", 0, alarmas
        est = "ejecutando " + (", ".join(nombres) or "herramienta")
        if quieto < ESPERA_MAX_S and any(ESPERA_LARGA.search(cmd) for cmd in seg.pend_cmd.values()):
            est += " · espera larga" + (f" · sondeando ×{seg.sondeo}" if seg.sondeo else "")
            return est, (0 if alarmas else 1), alarmas
        maximos = [inp["timeout"] / 1000 for _, inp, _ in seg.pend_info.values() if isinstance(inp.get("timeout"), (int, float))]
        if maximos and quieto < max(maximos) + 30:  # el comando declaró cuánto puede tardar y sigue dentro
            return est + f" · máx {dur(max(maximos))}", (0 if alarmas else 1), alarmas
        if quieto > 60 and seg.entry != "sdk-cli" and seg.modo != "bypassPermissions":
            est += " (¿permiso?)"
    elif seg.fase == "pensando":
        est = "pensando"
    elif subs_vivos:
        est, quieto = espera_subs, ahora - max(seg.mtime, subs_mtime)
    elif seg.entry == "sdk-cli":
        return "terminado", (0 if alarmas else 3), alarmas
    elif seg.bg_vivas(ahora):  # terminó el turno, pero espera a sus tareas en segundo plano, no a ti
        n = seg.bg_vivas(ahora)
        return f"espera {n} tarea{'s' if n > 1 else ''} en segundo plano", (0 if alarmas else 1), alarmas
    elif (falta := seg.despierta(ahora)) is not None:  # un /loop entre vueltas no te espera a ti
        return f"durmiendo (/loop) · despierta en {dur(falta)}", (0 if alarmas else 4), alarmas
    else:
        return en_reposo(seg, alarmas, quieto)
    if quieto > seg.umbral("stall_s"):
        alarmas.append("¿colgado?")
    return est, (0 if alarmas or pide_permiso(est, seg.modo) else 1), alarmas


def motivos(it):
    """Motivos estables (sin tiempos ni contadores) para avisar una sola vez."""
    m = set()
    base = it["est"].split(" (")[0].split(" ·")[0]
    if base in ATENCION or base.startswith("error de API"):
        m.add(base)
    if pide_permiso(it["est"], it["s"].modo):
        m.add("¿permiso?")
    for a in it["alarmas"]:
        m.add("loop" if a.startswith("LOOP") else "compactar el contexto" if a == "compactar" else a)
    for n in it["s"].prs:
        m.add(f"abrió PR #{n}")
    return m


