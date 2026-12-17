# jaiv:solo-fuente
# teclas y mouse: accion() y entrada()
import os, re, signal, time
from jaiv import COSTO_MOSTRAR
from jaiv.textos import t
from jaiv.transcripts import corto
from jaiv.comun import AGRUPADOS
from jaiv.ui import est_ui, tipo_ui
from jaiv.tarjetas import NAVEGABLES, ORDENES, SALTABLES, VISTAS, ZOOMS, titulo_de
from jaiv.acciones import (
    SI, abrir, abrir_rapida, comando_resume, copiar, detener_doble, inicio_de, pids_worker, responder_opcion,
    solo_lectura, worker_ocupado,
)
# jaiv:fin
def accion(p, tecla, fd=None):
    if tecla in ("r", "x", "b") and solo_lectura(p):
        return
    it = p.elegida() if tecla in ("c", "y", "w") else p.fijada()
    if not it:
        p.aviso = t("a.elige_largo")
        return
    quien = f"«{corto(titulo_de(it), 60)}» ({tipo_ui(it['tipo'])} · {it['sid'][:8]})"
    sid = it["sid"]
    if tecla == "c":
        p.aviso = t("a.copiado", x=it["sid"]) if copiar(it["sid"]) else t("a.sin_portapapeles", x=it["sid"])
    elif tecla == "y":
        if "maquina" in it or it["tipo"].startswith("⤷"):
            p.aviso = t("a.retomar")
            return
        cmd = comando_resume(p, it)
        p.aviso = t("a.copiado", x=cmd) if copiar(cmd) else t("a.sin_portapapeles", x=cmd)
    elif tecla == "w":
        s = it["s"]
        url = next((s.pr_url[n] for n in reversed(s.prs) if s.pr_url.get(n)), "")
        if not re.fullmatch(r"https://\S+", url):
            p.aviso = t("a.sin_pr")
            return
        p.aviso = t("a.abierto", x=url) if abrir(url) else t("a.no_navegador", x=url)
    elif tecla == "b":
        brief = p.brief_de(it)
        if not brief:
            p.aviso = t("a.sin_brief")
            return
        ocupado = t("a.ocupado_q", quien=quien)
        if worker_ocupado(p, it):
            p.aviso = ocupado
            return

        def relanzar(ok):
            if solo_lectura(p):  # la pregunta pudo estar abierta mientras la config pasaba a solo lectura
                return
            if ok.lower() not in SI:
                p.aviso = t("a.nada_enviado")
            elif worker_ocupado(p, it):
                p.aviso = ocupado
            else:
                p.lanzar_reply(it, brief)
        p.preguntar(t("a.relanzar", quien=quien, brief=corto(brief, 200)), relanzar, fd)
    elif tecla == "r":
        if not it["worker"]:
            p.aviso = t("a.solo_responder")
            return
        ocupado = t("a.ocupado_q", quien=quien)
        corre = (lambda: it["corriendo"]) if "maquina" in it else (lambda: bool(pids_worker(sid)))  # la otra máquina lo vuelve a mirar
        if sid in p.replies or corre():  # dos claude sobre la misma sesión se pisan el transcript
            p.aviso = ocupado
            return
        pide = f"{est_ui(it['est'])}: {corto(it['final'], 300)}\n" if it["final"] else ""

        def confirmar(msg):
            if not msg:
                p.aviso = t("a.cancelada")
                return

            def enviar(ok):  # Enter solo envía; lo que sea que escribas que no sea «si» cancela
                if solo_lectura(p):
                    return
                if ok and ok.lower() not in SI:
                    p.aviso = t("a.nada_enviado")
                elif corre():
                    p.aviso = ocupado
                else:
                    p.lanzar_reply(it, msg)
            p.preguntar(t("a.enviar", msg=corto(msg, 200), quien=quien), enviar, fd)
        p.preguntar(t("a.no_corre", quien=quien, pide=pide), confirmar, fd)
    elif tecla == "x" and "maquina" in it:
        if not (it["worker"] and it["corriendo"]):
            p.aviso = t("a.solo_detener")
            return

        def detener_remoto(ok):
            if solo_lectura(p):
                return
            if ok.lower() not in SI:
                p.aviso = t("a.no_detuvo")
            else:
                p.lanzar_ssh(it, ["jaiv", "detener", sid], p.detenciones, "detener")
        p.preguntar(t("a.detener_remoto", quien=quien, maquina=it["maquina"]), detener_remoto, fd)
    elif tecla == "x":
        pids = pids_worker(sid) if it["worker"] else []
        if not pids:
            p.aviso = t("a.solo_detener")
            return
        if len(pids) > 1:
            p.aviso = t("a.hay_pids", n=len(pids), sid=sid[:8], pids=", ".join(map(str, pids)))
            return
        pid = pids[0]
        inicio = inicio_de(pid)
        if not inicio:  # "" == "" dejaría pasar un pid reusado
            p.aviso = t("a.sin_inicio", pid=pid)
            return

        def detener(ok):
            if solo_lectura(p):
                return
            if ok.lower() not in SI:
                p.aviso = t("a.no_detuvo")
            elif pids_worker(sid) != [pid] or inicio_de(pid) != inicio:  # la pregunta pudo estar abierta horas: el pid pudo reusarse
                p.aviso = t("a.ya_no_pid", sid=sid[:8], pid=pid)
            else:
                try:
                    os.kill(pid, signal.SIGTERM)
                except OSError as error:
                    p.aviso = t("a.no_pude_detener", pid=pid, error=error.strerror or error)
                else:
                    p.aviso = t("a.detenido", sid=sid[:8], pid=pid)
        p.preguntar(t("a.detener_pid", quien=quien, pid=pid), detener, fd)


MOUSE_RE = re.compile(r"\x1b\[<(\d+);(\d+);(\d+)([Mm])")
MOUSE_PARTIDO = re.compile(rb"\x1b\[<[0-9;]*$")
TECLA_ESPECIAL = re.compile(r"\x1b(?:\[[0-9;<]*[A-Za-z~]|O[A-Za-z])")  # flechas, mouse, F1…: no son texto ni Esc


def leer_mouse(k):
    """→ (botón, x, y, 'M' presionar | 'm' soltar) o None. Acepta SGR (1006) y el formato clásico X10."""
    m = MOUSE_RE.match(k)
    if m:
        return int(m[1]), int(m[2]), int(m[3]), m[4]
    if k.startswith("\x1b[M") and len(k) >= 6:
        b = ord(k[3]) - 32
        return (0, ord(k[4]) - 32, ord(k[5]) - 32, "m") if b & 3 == 3 and b < 64 else (b, ord(k[4]) - 32, ord(k[5]) - 32, "M")
    return None


def entrada(p, k, fd=None):
    """Procesa una tecla o un evento de mouse; devuelve False si hay que salir."""
    if p.prompt:
        p.hubo_mouse = p.hubo_mouse or bool(leer_mouse(k))
        p.teclear(k)
        return True
    p.aviso = ""
    if k != "x":
        p.armado = None  # cualquier otra tecla deshace la primera pulsación de x
    n = len(p.orden) if VISTAS[p.vista] in NAVEGABLES else 0
    m = leer_mouse(k)
    if m:
        boton, x, y, tipo = m
        z = p.zona(x, y) if (tipo == "M" and boton == 0) else None
        if z:
            if z in tuple("123456789"):
                p.rapida = False  # un click en la bandeja salta al asunto: con la vista rápida abierta, el número sería una opción
            k, m = z, None  # click en un botón o pestaña: se trata como su tecla
        p.hubo_mouse = True
    if m:
        if tipo == "M":
            p.cerrar_salto()
        if tipo == "M" and boton == 0:
            if p.detalle:
                lateral = p.en(x, y)  # en el detalle, las únicas tarjetas con zona son las de la columna lateral
                if lateral is not None:
                    p.detalle = p.sel_sid = p.lateral[lateral]["sid"]
                    p.tab, p.scroll = 0, 0
                    p.ultimo_click = (0.0, None)
                    return True
                if time.time() - p.ultimo_click[0] < 0.4:
                    p.detalle = None
                p.ultimo_click = (time.time(), None)
                return True
            i = p.en(x, y)
            if i is not None:
                if p.ultimo_click[1] == i and time.time() - p.ultimo_click[0] < 0.4:
                    if VISTAS[p.vista] == "avisos":
                        p.abrir_aviso(i)
                    else:
                        p.detalle = p.orden[i]["sid"]
                p.elegir(i)
                p.ultimo_click = (time.time(), i)
        elif tipo == "M" and boton in (64, 65) and not p.detalle and VISTAS[p.vista] == "avisos":
            p.sel = max(0, min(len(p.avisos) - 1, p.sel + (1 if boton == 65 else -1)))
        elif tipo == "M" and boton in (64, 65) and p.detalle:  # rueda dentro del detalle: desplazar
            p.scroll = max(0, p.scroll + (3 if boton == 65 else -3))
        elif tipo == "M" and boton in (64, 65):  # rueda
            p.elegir(max(0, min(n - 1, p.vertical(1 if boton == 65 else -1))))
        return True
    if p.ayuda:  # cualquier tecla cierra la ayuda; q además sale
        p.ayuda = False
        return k not in ("q", "Q")
    if p.salto is not None:
        if k == "\x1b":
            p.cerrar_salto()
            return True
        if p.salto and k in (p.salto, "\r", "\n"):
            p.detalle, p.scroll = p.salto_sid, 0
            p.cerrar_salto()
            return True
        if k in p.etiquetas:
            p.salto, p.salto_sid, p.aviso = k, p.etiquetas[k], t("aviso.salto")
            p.sel_sid = p.salto_sid
            p.sel = next((i for i, it in enumerate(p.orden) if it["sid"] == p.salto_sid), p.sel)
            return True
        p.cerrar_salto()  # cualquier otra tecla sale del salto y hace lo suyo
    if k in ("q", "Q"):
        return False
    elif k == ";" and not p.detalle and VISTAS[p.vista] in SALTABLES:
        p.salto, p.aviso = "", t("aviso.salto")
    elif k == "?":
        p.ayuda = True
    elif k == "u":
        sid = next((a[3] for a in p.avisos if a[3]), None)
        if sid:
            p.abrir_agente(sid)
        else:
            p.aviso = t("sin_avisos_agentes")
    elif not p.detalle and VISTAS[p.vista] == "avisos" and k in ("\x1b[B", "j", "\x1b[A", "k"):
        p.sel = max(0, min(len(p.avisos) - 1, p.sel + (1 if k in ("\x1b[B", "j") else -1)))
    elif not p.detalle and VISTAS[p.vista] == "avisos" and k in ("\n", "\r"):
        p.abrir_aviso(p.sel)
    elif p.detalle and k in ("\t", "v", "\x1b[C", "l"):
        p.tab, p.scroll = (p.tab + 1) % len(p.tabs()), 0
    elif p.detalle and k in ("\x1b[D", "h"):
        p.tab, p.scroll = (p.tab - 1) % len(p.tabs()), 0
    elif p.rapida and not p.detalle and VISTAS[p.vista] == "tarjetas" and len(k) == 1 and k in "123456789":
        responder_opcion(p, int(k))
    elif not p.detalle and k in "123456789" and len(k) == 1:
        p.saltar(int(k))
    elif p.detalle and k in [str(i + 1) for i in range(len(p.tabs()))]:
        p.tab, p.scroll = int(k) - 1, 0
    elif p.detalle and k in ("\x1b[B", "j"):
        p.scroll += 3
    elif p.detalle and k in ("\x1b[A", "k"):
        p.scroll = max(0, p.scroll - 3)
    elif not p.detalle and VISTAS[p.vista] == "cuentas" and k in ("\x1b[B", "j", "\x1b[A", "k"):
        p.cuenta_i = max(0, min(len(p.setup["cuentas"]) - 1, p.cuenta_i + (1 if k in ("\x1b[B", "j") else -1)))
    elif k == "\x1b[C":
        p.elegir(min(n - 1, p.sel + 1))
    elif k in ("\x1b[D", "h"):
        p.elegir(max(0, p.sel - 1))
    elif k in ("\x1b[B", "j"):
        p.elegir(min(n - 1, p.vertical(1)))
    elif k in ("\x1b[A", "k"):
        p.elegir(max(0, p.vertical(-1)))
    elif k in ("\n", "\r"):
        if p.detalle:
            p.detalle = None
        else:
            it = p.elegida()
            if it:
                p.sel_sid = it["sid"]
            p.detalle, p.scroll = (it["sid"] if it else None), 0
    elif k == "\x1b" and p.rapida and not p.detalle:
        p.rapida = False
    elif k == "\x1b":
        p.detalle = None
    elif k == "v":
        it = p.elegida()
        if it:
            p.sel_sid = it["sid"]
        p.detalle, p.tab, p.scroll = (it["sid"] if it else None), 0, 0
    elif k == "f":
        p.filtro, p.sel, p.sel_sid = (p.filtro + 1) % len(p.filtros()), 0, None
    elif k == "o":
        p.orden_i = p.orden_activo_i()
        while True:
            p.orden_i = (p.orden_i + 1) % len(ORDENES)
            nombre = ORDENES[p.orden_i][0]
            if not (nombre == "costo" and not COSTO_MOSTRAR or nombre == "lanzamiento" and VISTAS[p.vista] != "tarjetas"):
                break  # un orden por un dato que no se ve, o el de la grilla fuera de ella, no sirve
        p.sel, p.sel_sid = 0, None
    elif k == "g":
        p.agrupar, p.sel, p.sel_sid = not p.agrupar, 0, None
    elif k == "d" and not p.detalle and VISTAS[p.vista] == "tarjetas":
        p.agrupar_por, p.agrupar = AGRUPADOS[(AGRUPADOS.index(p.agrupar_por) + 1) % len(AGRUPADOS)], False
        p.guardar_preferencias()
    elif k in (" ", "i") and p.rapida and not p.detalle:
        p.rapida = False
    elif (k == "i" or k == " " and (p.agrupar or not p.agrupar_por)) and not p.detalle and VISTAS[p.vista] == "tarjetas":
        abrir_rapida(p)  # en el agrupado Espacio sigue plegando: ahí la vista rápida es i
    elif k == " " and not p.detalle and VISTAS[p.vista] == "tarjetas" and p.agrupar_por and not p.agrupar:
        if p.plegados:
            p.plegados = set()
        else:  # plegar todos menos el grupo de la tarjeta elegida
            it, grupos = p.fijada() or p.elegida(), p.grupos(p.visibles())
            propio = next((g[0] for g in grupos if it and any(x["sid"] == it["sid"] for x in g[3])), None)
            p.plegados = {g[0] for g in grupos} - {propio}
        p.guardar_preferencias()
    elif k.startswith("\x00g:") and p.agrupar_por:
        p.plegados ^= {k[3:]}
        p.guardar_preferencias()
    elif k in ("+", "-") and not p.detalle and VISTAS[p.vista] == "tarjetas" and not p.agrupar:
        p.ver_todas = k == "+"
    elif k == "*" and not p.detalle and VISTAS[p.vista] in NAVEGABLES:
        it = p.fijada()
        if not it:
            p.aviso = t("a.elige")
        else:
            suelta = it["sid"] in p.fijadas
            p.fijadas = [x for x in p.fijadas if x != it["sid"]] if suelta else p.fijadas + [it["sid"]]
            p.aviso = t("fijar.soltada" if suelta else "fijar.fijada", x=corto(titulo_de(it), 60))
            p.guardar_preferencias()
    elif k == "e" and not p.detalle and VISTAS[p.vista] in NAVEGABLES:
        it = p.fijada()
        if not it:
            p.aviso = t("a.elige")
        else:
            def renombrar(nombre):
                if nombre:
                    p.nombres[it["sid"]] = nombre
                else:
                    p.nombres.pop(it["sid"], None)
                it["alias"] = nombre
                p.guardar_preferencias()
            p.preguntar(t("prompt.nombre", x=corto(titulo_de(it), 60)), renombrar, fd)
    elif k == "z":
        p.compacto, p.sel, p.sel_sid, p.z_usado = not p.compacto, 0, None, True
    elif k == "s":
        p.dividida = not p.dividida
    elif k == "t":
        p.vista, p.detalle = (p.vista + 1) % len(VISTAS), None
    elif k == "a":
        p.vista, p.detalle = VISTAS.index("cuentas"), None
    elif k == "m":
        p.vista, p.detalle, p.sel, p.sel_sid = VISTAS.index("mapa"), None, 0, None
    elif k == "l":
        p.vista, p.detalle, p.sel, p.sel_sid = VISTAS.index("carriles"), None, 0, None
    elif k == "n":
        p.vista, p.detalle, p.scroll, p.sel, p.sel_sid = VISTAS.index("avisos"), None, 0, 0, None
    elif k in ("+", "-") and not p.detalle and VISTAS[p.vista] == "carriles":
        p.tomar_zoom_guardado()
        p.zoom, p.dia = max(0, min(len(ZOOMS) - 1, p.zoom + (1 if k == "-" else -1))), False
        p.guardar_preferencias()
        p.recolectar()
    elif k == "D" and not p.detalle and VISTAS[p.vista] == "carriles":
        p.dia = not p.dia
        p.recolectar()
    elif k == "p":
        p.vista, p.detalle, p.sel, p.sel_sid = VISTAS.index("prs"), None, 0, None
    elif k == "/":
        def buscar(q):
            p.busqueda, p.sel, p.sel_sid = q, 0, None
        p.preguntar(t("prompt.buscar"), buscar, fd)
    elif k == "x" and p.rapida and not p.detalle and VISTAS[p.vista] == "tarjetas":
        detener_doble(p)
    elif k in ("c", "r", "x", "y", "w", "b"):
        accion(p, k, fd)
    return True


