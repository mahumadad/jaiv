# jaiv:solo-fuente
# Panel: vistas e interacción
import collections, json, os, re, subprocess, termios, time
from pathlib import Path
from jaiv import COSTO_MOSTRAR, HOME, SETUP_CADA_S, c, sqlite3
from jaiv.textos import idioma, t
from jaiv.config import abrir_estado, asegurar_estado, corta_home, cuentas, escribir_estado, setup
from jaiv.identidad import (
    Identidad, archivos_de_sesion, filas_registro, pids_de_claude, proceso_vivo, ruta_run, vigente,
)
from jaiv.transcripts import corto, en_curso, limpio, termina_en_pregunta
from jaiv.procesos import Foto, corriendo, padres_con_origen, procesos_vivos
from jaiv.eventos import CONFIANZA, Relacion
from jaiv.arbol import COLOR, edad, estado_turno, render
from jaiv.avisos import SALTAR_MAX_S, notificar, ruta_saltar
from jaiv.comun import (
    AGRUPADOS, CARD_H, CARD_H_MINI, CARD_MIN_W, CARD_MIN_W_MINI, DESTELLO_S, LLENA_MAX_TURNOS, MODO_CORTO, ORQ_AMBAR,
    PARPADEO_S, SANGRIA, SPINNER, TERMINADAS_VISIBLES, TICK_S, TOKENS_PRESUPUESTO_S, VEL_MAX_MIN, dur, miles,
    minutos_txt, sparkline, umbral, ventana_txt,
)
from jaiv.fuentes.claude import FuenteClaude, Seguidor, es_subagente
from jaiv.historial import INGESTA_TOPE, Historial, fila_sesion, limites_nuevos, normalizar, rol_de
from jaiv.ui import ANSI, ajustar, alarma_ui, ancho, envolver, est_ui, lim_ui, motivo_ui, pr_ui, recortar, tipo_ui
from jaiv.estados import (
    ATENCION, GRUPO_COLOR, clasificar, estado_visual, glifo_de, motivos, pide_permiso, respuesta_worker,
)
from jaiv.tarjetas import (
    AVISO_MOUSE_S, AYUDA, BOTONES, BOTONES_DETALLE, DIA, FILTROS, LATERAL_MIN_W, LATERAL_W, LETRAS, MARCAS_PROVEEDOR,
    MARCA_GENERICA, NAVEGABLES, NOCHE, ORDENES, ORDEN_ESTADO, SALTABLES, SEVERIDAD_GLIFO, TABS, VISTAS, ZOOMS, barra,
    busqueda_con_prefijos, coincide, color_familia, marca_cuenta, nom, plan_legible, plan_visible, repo_de,
    segundos_hasta, severidad, tarjeta, titulo_de,
)
from jaiv.uso import ESTADO, Uso
from jaiv.prs import EstadoPR, MEM_MIN, MEM_SWAP_MAX, PR_COLOR, SID_ARGS
from jaiv.resumenes import Resumenes
from jaiv.memoria import Memoria
from jaiv.agentes import Agentes
from jaiv.maquinas import Maquinas, ssh_args
from jaiv.hooks import eventos_hook, hay_guard, necesita_de, partir_opciones
from jaiv.acciones import args_reply, lanzar_respuesta
from jaiv.entrada import TECLA_ESPECIAL
# jaiv:fin
class Panel:
    def __init__(self, minutos):
        self.ventana = minutos * 60
        self.seg = {}  # ruta → Seguidor
        self.items = []
        self.filtro, self.orden_i, self.vista, self.sel = 0, 0, 0, 0
        self.sel_sid = None  # agente que elegiste: la selección lo sigue aunque cambie el orden
        self.replies = {}    # sid → (proceso de delegate reply, su log)
        self.prompt = None   # [pregunta, lo escrito, qué hacer al confirmar] mientras escribes
        self.agrupar, self.compacto, self.dividida = False, False, False
        self.busqueda = ""
        self.detalle, self.detalle_grafo = None, True
        self.tab, self.scroll = 0, 0  # pestaña del detalle y desplazamiento en textos largos
        self.zoom = 0  # índice en ZOOMS
        self.lateral = []  # los agentes de la columna lateral del detalle, en el orden de la grilla
        self._lateral0 = 0  # primera tarjeta de la columna lateral del detalle: no salta mientras el abierto se vea
        self.zoom_guardado = None  # el de panel.json: pasa a zoom al abrir carriles (alejar el zoom ensancha la ventana de todas las vistas)
        self.salto, self.salto_sid, self.etiquetas = None, None, {}  # salto None: apagado; "": esperando letra
        self.ayuda, self.z_usado, self._aire = False, False, 2
        self.abierto, self.hubo_mouse, self.aviso_mouse_dado = time.time(), False, False
        self.aviso = ""
        self.avisados = None  # claves ya avisadas; None hasta armar con la primera lectura
        self.sin_armar = set()  # uso de cada cuenta y memoria que aún no llegan
        self.avisos = collections.deque(maxlen=100)  # (t, mensaje, con sonido, sid o None), lo más nuevo primero
        self.rects, self.orden, self._cols = [], [], 1
        self._filas = []  # posiciones de self.orden en cada fila de la vista familias, para ↑↓
        self.nace = {}  # sid → su lugar en el orden de lanzamiento, que no cambia mientras el panel está abierto
        self.hist_costo = collections.deque()  # (t, {sid: $}) de la ventana del gasto por hora (ventana_costo_s)
        self.setup = setup()
        self.fuentes = [FuenteClaude()]  # de dónde salen las sesiones
        self.uso, self.memoria, self.agentes = Uso(self.setup), Memoria(self.setup), Agentes()
        self.prs = EstadoPR()
        self.maquinas, self.maq_armadas = Maquinas(self.setup), set()  # máquinas ya vistas: lo que traen al llegar no se avisa
        self.detenciones = {}  # sid → (proceso de ssh jaiv detener, su log)
        self.aviso = self.setup["error"] or "; ".join(self.setup["avisos"])
        self.cuenta_i, self.uso_dicho = 0, set()  # cuenta elegida en la vista cuentas; usos ocultados ya avisados
        self._y0 = 3  # fila donde empiezan las tarjetas (2 líneas de cabecera), para el mouse
        self.zonas = []  # (x0, x1, fila, tecla) de botones y pestañas clickeables
        self.filas_padres, self.estados_runs = [], {}
        self._arbol = None  # líneas de la vista árbol; se rehacen en el primer cuadro tras cada refresco
        self.fue_familia = set()  # raíces que ya fueron familia: en la vista familias no vuelven a «sin familia» al quedarse solas
        self._por_sid = {}
        self.ultimo_click = (0.0, None)  # (cuándo, índice), para el doble click
        self.agrupar_por, self.plegados, self.fijadas, self.nombres = "", set(), [], {}  # preferencias que persisten (panel.json)
        self.presupuesto24 = TOKENS_PRESUPUESTO_S
        self._tok24 = None  # tokens_24h del cuadro en curso de la vista cuentas
        self.una = False  # la captura de una vez no tiene cuadros: lee las 24 h sin presupuesto
        self._lista24, self._visto24, self._ident24, self._mapa24 = (0.0, []), set(), None, {}
        self.ver_todas = False  # agrupado: mostrar todas las terminadas (+) o solo TERMINADAS_VISIBLES (-)
        self.dia = False  # carriles: la jornada de 24 h (tecla D) en vez del zoom
        self.cambios = {}  # sid → (clave de estado visual, desde cuándo): de ahí sale el destello al cambiar de estado
        self.rapida, self.armado = False, None  # vista rápida (Espacio) abierta; (sid, cuándo) de una x que espera su segunda pulsación
        self._cuadro = None  # el último cuadro pintado: si no cambió, no se repinta
        self.resumenes = Resumenes(self.setup)
        self.ingiere, self.historial = False, None  # solo el panel interactivo ingiere en el historial (si la config lo activa); --una y --json, nunca
        self._rel_vistas, self._uso_visto = set(), {}  # relaciones y lecturas del plan que el historial ya guardó
        self.cargar_preferencias()

    def cargar_preferencias(self):
        """panel.json de ESTADO: agrupado, grupos plegados, agentes fijados y nombres locales. Lo que no tiene la forma se ignora."""
        try:
            d = json.loads((ESTADO / "panel.json").read_text())
        except (OSError, ValueError):
            return
        if not isinstance(d, dict):
            return
        lista = lambda v: [x for x in v if isinstance(x, str)] if isinstance(v, list) else []
        if d.get("agrupar_por") in AGRUPADOS:
            self.agrupar_por = d["agrupar_por"]
        if type(d.get("zoom")) is int and 0 <= d["zoom"] < len(ZOOMS):
            self.zoom_guardado = d["zoom"]
        self.plegados, self.fijadas = set(lista(d.get("plegados"))), lista(d.get("fijadas"))
        if isinstance(d.get("nombres"), dict):
            self.nombres = {k: v for k, v in d["nombres"].items() if isinstance(k, str) and isinstance(v, str) and v}

    def guardar_preferencias(self):
        try:
            asegurar_estado()
            nuevo = ESTADO / f"panel.json.{os.getpid()}"
            escribir_estado(nuevo, json.dumps({"agrupar_por": self.agrupar_por, "plegados": sorted(self.plegados),
                                               "fijadas": self.fijadas, "nombres": self.nombres,
                                               "zoom": self.zoom if self.zoom_guardado is None else self.zoom_guardado}, ensure_ascii=False))
            os.replace(nuevo, ESTADO / "panel.json")
        except OSError:
            self.aviso = t("pref.no_guardo")

    def tomar_zoom_guardado(self):
        """Carriles arranca con el zoom de la vez anterior; True si lo tomó (hay que releer con la ventana nueva)."""
        if self.zoom_guardado is None:
            return False
        self.zoom, self.zoom_guardado = self.zoom_guardado, None
        return True

    def seguidor(self, ref, mapa):
        ruta = Path(ref.locator)
        s = self.seg.get(ruta)
        if s is None:
            s = self.seg[ruta] = next(f for f in self.fuentes if f.provider == ref.provider).seguidor(ref)
        s.actualizar(mapa)
        return s

    def _ilegible(self, f, sid, error, padre=None, proveedor=Seguidor.proveedor):
        """Lo que no se pudo interpretar se muestra como tal; el resto del panel sigue."""
        self.seg.pop(f, None)  # en la próxima vuelta se relee entero
        s = Seguidor(f)
        try:
            s.mtime = f.stat().st_mtime
        except OSError:
            pass
        return dict(sid=sid, s=s, cuenta="?", est="ilegible", grupo=4, alarmas=[], tipo="?", subs=0,
                    desc=t("ilegible", tipo=type(error).__name__, error=error), padre=padre, worker=False, dir="", final="",
                    proveedor=proveedor, padre_origen=None)

    @staticmethod
    def origen_del_padre(relaciones, padre):
        """De dónde se supo que `padre` lanzó a esta sesión: el origen más seguro entre las relaciones que lo dicen; None si ninguna."""
        rango = {"high": 2, "medium": 1, "low": 0}
        propias = [r for r in relaciones if r.parent_session_id == padre]
        return max(propias, key=lambda r: rango[r.confidence]).origin if propias else None

    def recargar_setup(self):
        """La config se relee cada minuto. Lo que ya leyó el panel sigue a su cuenta aunque cambie de nombre."""
        try:
            nuevo = setup()
        except Exception as error:  # una config que no se puede usar no cierra un panel que ya corre
            self.setup["ts"] = time.time()
            self.aviso = t("cfg.no_releida", error=error)
            return
        if nuevo["error"] != self.setup["error"]:
            self.aviso = nuevo["error"]
        elif nuevo["avisos"] != self.setup["avisos"]:
            self.aviso = "; ".join(nuevo["avisos"])
        pasa = self.uso.configurar(nuevo)
        self.maquinas.configurar(nuevo)
        self.resumenes.configurar(nuevo)
        cambios = {a: n for a, n in pasa.items() if a != n}
        if cambios:
            self.seg.clear()  # cada seguidor guarda el nombre de su cuenta: se releen con el nuevo

            def renombrar(clave):
                for a, n in cambios.items():
                    if clave == f"uso:{a}" or clave.startswith(f"uso:{a}:"):
                        return f"uso:{n}" + clave[len(f"uso:{a}"):]
                return clave
            self.avisados = None if self.avisados is None else {renombrar(k) for k in self.avisados}
            self.sin_armar = {renombrar(k) for k in self.sin_armar}
            self.uso_dicho = {cambios.get(n, n) for n in self.uso_dicho}
        if self.avisados is not None:  # la cuenta que llega se arma con su primera lectura
            self.sin_armar |= {f"uso:{x['nombre']}" for x in nuevo["cuentas"] if x["nombre"] not in pasa.values()}
        self.setup = nuevo

    def recolectar(self):
        with Foto():  # una sola lectura de ps para todo el refresco
            return self._recolectar()

    def _recolectar(self):
        if time.time() - self.setup["ts"] >= SETUP_CADA_S:
            self.recargar_setup()
        ahora, mapa, procesos = time.time(), cuentas(self.setup["cuentas"]), en_curso()
        padres, filas = {}, filas_registro()
        inferidos = padres_con_origen(procesos_vivos(), self.setup["cuentas"])  # sin padres.tsv: por proceso o por entorno
        vista, eventos, archivos = self.agentes.datos, eventos_hook(), archivos_de_sesion(self.setup["cuentas"])
        carpetas, guardas = {x["nombre"]: x["dir"] for x in self.setup["cuentas"]}, {}
        self.filas_padres = [f[:5] for f in filas]
        for _, padre, hijo, rol, carpeta in self.filas_padres:
            if rol != "reply":
                padres[hijo] = (padre, rol, carpeta)
        # alejar el zoom de carriles trae también a los que terminaron antes; en 30 min manda -m
        ventana = max(self.ventana, (DIA if self.dia else ZOOMS[self.zoom])[0] * 60) if self.zoom or self.dia else self.ventana
        # un worker headless puede pasar más que la ventana sin escribir (esperando un CI): si su
        # proceso sigue vivo, se muestra igual
        vivos = set(re.findall(r"--(?:session-id|resume) ([0-9a-f-]{36})", procesos))
        refs = [r for fuente in self.fuentes if fuente.disponible() for r in fuente.descubrir(ahora - ventana, vivos)]
        sesiones, subagentes_ = [r for r in refs if not es_subagente(r)], [r for r in refs if es_subagente(r)]
        relaciones = [r for fuente in self.fuentes if fuente.disponible()
                      for r in fuente.relaciones([r for r in refs if r.provider == fuente.provider])]
        relaciones += [Relacion(Seguidor.proveedor, hijo, Seguidor.proveedor, padre, origen, CONFIANZA[origen])
                       for hijo, (padre, origen) in inferidos.items()]
        por_hijo = collections.defaultdict(list)
        for r in relaciones:
            por_hijo[r.child_session_id].append(r)
        vivos_por_sesion, subs_mtime, subs = {}, {}, []
        for ref in subagentes_:
            f = Path(ref.locator)
            try:
                meta = json.loads(f.with_name(f.name.replace(".jsonl", ".meta.json")).read_text())
            except (OSError, ValueError):
                meta = {}
            meta = meta if isinstance(meta, dict) else {}
            if meta.get("finished"):
                continue
            padre = f.parent.parent.name
            vivos_por_sesion[padre] = vivos_por_sesion.get(padre, 0) + 1
            try:
                subs_mtime[padre] = max(f.stat().st_mtime, subs_mtime.get(padre, 0))
            except OSError:
                pass
            subs.append((ref, meta, padre))
        claudes = pids_de_claude({r.session_id: archivos[r.session_id] for r in sesiones if r.session_id in archivos})
        items, lanzado, quien = [], {}, Identidad(procesos, self.setup["cuentas"], filas)
        for ts, _, hijo, _, _ in self.filas_padres:
            lanzado[hijo] = max(ts, lanzado.get(hijo, 0))
        for ref in sesiones:
            f, sid = Path(ref.locator), ref.session_id
            try:
                s = self.seguidor(ref, mapa)
                cuenta = quien.de(sid, s)
                s.cuenta_u = cuenta.rstrip("?")
                worker = sid in padres
                proc = proceso_vivo(archivos.get(sid, ()), claudes)
                if proc and not vigente(proc, s, subs_mtime.get(sid, 0), sid, ahora, vista, eventos):
                    proc = None
                s.vivo = bool(proc)
                est, grupo, alarmas = clasificar(s, sid, worker, procesos, vivos_por_sesion.get(sid, 0), ahora,
                                                 lanzado.get(sid, 0), subs_mtime.get(sid, 0), proc)
                necesita = "" if proc else necesita_de(sid, max(s.mtime, subs_mtime.get(sid, 0)), ahora, vista, eventos)
                if necesita and est not in ("te pregunta", "plan: espera OK"):  # esas dicen más que el aviso genérico
                    est, grupo = f"te necesita · {necesita}", 0
                nombre = vista[sid][1].get("name") if sid in vista else None
                nombre = nombre if isinstance(nombre, str) else None
                carpeta_cuenta = carpetas.get(cuenta.rstrip("?"))
                if s.modo == "bypassPermissions" and carpeta_cuenta:
                    if (carpeta_cuenta, s.cwd_inicial) not in guardas:
                        guardas[carpeta_cuenta, s.cwd_inicial] = hay_guard(carpeta_cuenta, s.cwd_inicial)
                    if not guardas[carpeta_cuenta, s.cwd_inicial]:
                        alarmas = [*alarmas, "bypass sin guard"]
                if worker:
                    padre, rol, carpeta = padres[sid]
                    tipo = f"worker {rol}"
                else:
                    padre, carpeta = inferidos[sid][0] if sid in inferidos else None, s.cwd
                    tipo = {"claude-desktop": "escritorio", "cli": "terminal", "sdk-cli": "headless"}.get(s.entry, s.entry or "?")
                final = respuesta_worker(sid) if worker and grupo in (0, 3) and est != "turno sin resultado" \
                    and not corriendo(sid, procesos) else ""
                items.append(dict(sid=sid, s=s, cuenta=cuenta, est=est, grupo=grupo, alarmas=alarmas,
                                  tipo=tipo, subs=vivos_por_sesion.get(sid, 0), desc="", padre=padre,
                                  worker=worker, dir=carpeta, final=final, nombre=nombre, proveedor=ref.provider,
                                  padre_origen=self.origen_del_padre(por_hijo[sid], padre)))
            except Exception as error:  # un archivo raro no puede tumbar el panel (ni volver a tumbarlo al reabrir)
                items.append(self._ilegible(f, sid, error, proveedor=ref.provider))
        por_sid = {it["sid"]: it for it in items}
        for ref, meta, padre in subs:
            f = Path(ref.locator)
            try:
                s = self.seguidor(ref, mapa)
                if meta.get("model"):
                    s.modelo = meta["model"].replace("claude-", "")
                dueño = por_sid.get(padre)
                s.cuenta_u = (dueño["cuenta"] if dueño else "?").rstrip("?")
                if dueño:
                    s.modo = s.modo or dueño["s"].modo
                est, grupo, alarmas = clasificar(s, f.stem, False, procesos, 0, ahora)
                alarmas = [a for a in alarmas if a != "compactar"]  # un subagente vive poco: no se compacta
                if est in ("espera tu input", "en reposo", "terminado", "abierta, sin turnos"):
                    est, grupo = "terminando", (0 if alarmas else 1)
                items.append(dict(sid=f.stem.removeprefix("agent-"), s=s, cuenta=dueño["cuenta"] if dueño else "?",
                                  est=est, grupo=grupo, alarmas=alarmas, tipo=f"⤷ {meta.get('agentType', t('tipo.subagente'))}",
                                  subs=0, desc=meta.get("description", ""), padre=padre, worker=False, dir="", final="",
                                  proveedor=ref.provider, padre_origen=self.origen_del_padre(por_hijo[f.stem.removeprefix("agent-")], padre)))
            except Exception as error:
                items.append(self._ilegible(f, f.stem.removeprefix("agent-"), error, padre, ref.provider))
        vivos = set(SID_ARGS.findall(procesos))
        for it in items:  # extra: está en pantalla solo por el zoom
            it["extra"] = ahora - it["s"].mtime >= self.ventana and it["sid"] not in vivos
        for it in self.maquinas.items():  # las de otras máquinas ya vienen filtradas por su ventana
            it["extra"] = False
            items.append(it)
        padre_de = {it["sid"]: it["padre"] for it in items if it["padre"] and it["padre"] != "sin-padre"}  # sin-padre no es nadie

        def raiz(x):
            vistos = set()
            while x in padre_de and x not in vistos:
                vistos.add(x)
                x = padre_de[x]
            return x
        cuenta_fam = collections.Counter(raiz(it["sid"]) for it in items)
        for it in items:
            r = raiz(it["sid"])
            it["raiz"] = r
            it["fam"] = r if cuenta_fam[r] > 1 else None
            it["fam_n"] = cuenta_fam[r]
            it["prof"] = 0
            x = it["sid"]
            while x in padre_de and it["prof"] < 5:
                it["prof"] += 1
                x = padre_de[x]
        for it in items:
            it["alias"] = self.nombres.get(it["sid"], "")
            # el lugar en la grilla se fija la primera vez que se la ve: sin hora en sus primeras entradas cuenta desde ahí y no salta después
            it["nace"] = self.nace.setdefault(it["sid"], it["s"].nacio or ahora)
        self.items, self._arbol = items, None
        self._por_sid = {it["sid"]: it for it in items}
        self.fue_familia |= {it["fam"] for it in items if it["fam"]}
        for it in items:  # estado de cada turno de los workers, para el diagrama de conversación
            if it["worker"]:
                try:
                    turnos = (json.loads(l) for l in ruta_run(f"{it['sid']}.jsonl").read_text().splitlines() if l.strip())
                    self.estados_runs[it["sid"]] = [estado_turno(t) if isinstance(t, dict) else "resultado" for t in turnos]
                except (OSError, ValueError):
                    pass
        for it in items:  # lo que cambió de estado destella un momento; lo que ya estaba al abrir (o llega nuevo), no
            clave = estado_visual(it, ahora)
            antes = self.cambios.get(it["sid"])
            self.cambios[it["sid"]] = (clave, 0.0) if antes is None else antes if antes[0] == clave else (clave, ahora)
        self.cambios = {sid: v for sid, v in self.cambios.items() if sid in self._por_sid}
        self.hist_costo.append((ahora, {it["sid"]: it["s"].costo for it in items
                                        if it["s"].costo is not None and not (it["extra"] or it["tipo"].startswith("⤷"))}))
        while ahora - self.hist_costo[0][0] > umbral("ventana_costo_s"):  # lo que ya no entra en la ventana no se guarda
            self.hist_costo.popleft()
        for ruta in list(self.seg):  # los de la vista árbol llegan a 24 h: lo más viejo se suelta
            try:
                viejo = ahora - ruta.stat().st_mtime > max(86400, ventana)
            except OSError:
                viejo = True
            if viejo:
                del self.seg[ruta]
        self._ingerir(relaciones, {hijo: v[1] for hijo, v in padres.items()})
        return items

    def _ingerir(self, relaciones, roles):
        """Guarda en el historial lo que los seguidores acumularon desde la vuelta anterior, las relaciones y las lecturas del plan. El
        candado se toma solo por esta vuelta (así `jaiv historial --indexar` corre con el panel abierto); si lo tiene otro o la base está
        ocupada o falla, la vuelta se salta y los eventos vuelven a la cola de su seguidor. Guarda como mucho INGESTA_TOPE eventos por
        vuelta: lo que sobra espera en su seguidor a la siguiente."""
        h = self.historial
        if not (self.ingiere and sqlite3 and self.setup["historial"]["activo"]):
            if h:
                h.cerrar()
                self.historial = None
            return
        lotes, total = [], 0
        try:
            if h and h.modo and h.cambio_de_archivo():  # --borrar --todo o --reconstruir lo reemplazaron: se reabre, no se escribe en el inodo viejo
                h.cerrar()
                h = self.historial = None
            if h is None or h.modo is None:
                h = self.historial = Historial(self.setup["historial"]["dias"], compactar=False)
                h.abrir()
            if h.modo != "rw" or not h.tomar_candado():
                return
            h.purgar_si_toca()
            for s in self.seg.values():
                if total >= INGESTA_TOPE:
                    break
                eventos = s.drenar_eventos()
                if eventos:
                    total += len(eventos)
                    cuenta = s.cuenta_u or None  # la que el panel muestra; sin ella, ninguna (no se adivina por la carpeta del archivo)
                    lotes.append((s, cuenta, normalizar(s, eventos, cuenta)))
            limites = limites_nuevos(self.uso.datos, self._uso_visto)
            nuevas = set(relaciones) - self._rel_vistas
            sesiones = [fila_sesion(s, cuenta, rol_de(s, roles), eventos) for s, cuenta, eventos in lotes]
            if not (lotes or limites or nuevas):
                return
            if h.guardar([e for _, _, eventos in lotes for e in eventos], sesiones=sesiones, limites=limites,
                         relaciones=relaciones if lotes or nuevas else ()):
                self._rel_vistas |= nuevas
                self._uso_visto.update({x["account"]: x["ts"] for x in limites})
            else:
                for s, _, eventos in lotes:
                    s.devolver_eventos(eventos)
        except (sqlite3.Error, OSError) as error:  # el historial nunca frena el refresco
            for s, _, eventos in lotes:
                s.devolver_eventos(eventos)
            self.aviso = t("hist.error", error=error)
        finally:
            if self.historial:
                self.historial.soltar_candado()

    def filtros(self):
        lista = self.setup["cuentas"]
        return FILTROS + [(f"cuenta {x['nombre']}", lambda it, n=x["nombre"]: it["cuenta"].rstrip("?") == n)
                          for x in (lista if len(lista) > 1 else ())]

    def orden_activo(self):
        """El orden de salida (por nacimiento) es solo el de la grilla: el mapa y las demás vistas siguen por estado, como siempre."""
        return ORDENES[self.orden_activo_i()]

    def orden_activo_i(self):
        return ORDEN_ESTADO if self.orden_i == 0 and VISTAS[self.vista] != "tarjetas" else self.orden_i

    def visibles(self):
        self.filtro %= len(self.filtros())
        _, fn = self.filtros()[self.filtro]
        prefijos, resto = busqueda_con_prefijos(self.busqueda)
        its = [it for it in self.items if fn(it) and coincide(it, prefijos, resto)]
        its.sort(key=self.orden_activo()[1])
        # las locales primero; cada máquina en su bloque y en el orden en que las lee: el estado se ve en la tarjeta, no en la posición
        rango = {x["nombre"]: i for i, x in enumerate(self.setup["maquinas"], 1)}
        its.sort(key=lambda it: (rango.get(it["maquina"], len(rango) + 1), it["pos"]) if "maquina" in it else (0, 0))
        puestos = {sid: i for i, sid in enumerate(self.fijadas)}  # lo fijado arriba, en el orden en que se fijó; el resto como estaba
        its.sort(key=lambda it: puestos.get(it["sid"], len(puestos)))
        return its

    # ── contenido de una tarjeta ──
    @staticmethod
    def llenado(s):
        """«· +40k/turno · ~4 turnos» cuando el contexto pasa de la mitad y se llena en pocos turnos; si no, nada."""
        ritmo = s.ritmo_ctx
        if not ritmo or s.frac_ctx <= 0.5 or ritmo[1] > LLENA_MAX_TURNOS:
            return ""
        n = round(ritmo[1])
        return t("llena.pre", x=miles(int(ritmo[0]))) + (t("llena.menos1") if ritmo[1] < 0.5 else t("llena.uno") if n == 1 else t("llena.n", n=n))

    @staticmethod
    def velocidad(s, ahora, activa):
        """«· +12k/min · compacta en ~8 min» cuando el contexto pasa de la mitad y se llena en menos de una hora; si no, nada."""
        vel = s.vel_ctx(ahora)
        if not activa or not vel or s.frac_ctx <= 0.5 or vel[1] > VEL_MAX_MIN:  # una sesión quieta no crece
            return ""
        return t("vel.card", x=miles(int(vel[0])), eta=minutos_txt(vel[1]))

    def consejo_ctx(self, it):
        """Qué hacer con el contexto alto: a un headless no se le puede pedir /compact."""
        if "compactar" in it["alarmas"]:
            return t("tarj.compacta")
        s = it["s"]
        if s.entry == "sdk-cli" and s.frac_ctx > s.umbral("ctx_alto") and not it["tipo"].startswith("⤷"):
            return t("tarj.cierre")
        return ""

    def varias(self):
        return len(self.setup["cuentas"]) > 1

    def cuenta_de(self, it):
        """La cuenta (con su letra y color) de un agente, si hay varias y se sabe."""
        nombre = it["cuenta"].rstrip("?")
        return next((x for x in self.setup["cuentas"] if x["nombre"] == nombre), None) if self.varias() else None

    def urls_pr(self):
        return sorted({it["s"].pr_url[n] for it in self.items if "maquina" not in it for n in it["s"].prs if it["s"].pr_url.get(n)})

    def estado_de_pr(self, it, n):
        return self.prs.estado(it["s"].pr_url.get(n, ""))

    def prs_de(self, it):
        """(mergeados, cerrados sin merge, abiertos) de los PR del agente, según gh; None si no se sabe el estado de ninguno."""
        estados = [e for n in it["s"].prs if (e := self.estado_de_pr(it, n))]
        if not estados:
            return None
        return estados.count("mergeado"), estados.count("cerrado"), sum(e not in ("mergeado", "cerrado") for e in estados)

    def economia(self, fam):
        """Tokens y PR de una familia, y qué parte de los tokens gastó el orquestador (la raíz); None si aún no hay tokens."""
        miembros = [it for it in self.items if it["fam"] == fam and "maquina" not in it]
        tok = lambda its: sum(sum(it["s"].tok.values()) for it in its)
        total, orq = tok(miembros), tok([it for it in miembros if it["sid"] == fam])
        prs = {(it["s"].pr_repo.get(n, ""), n) for it in miembros for n in it["s"].prs}
        costo = sum(it["s"].costo or 0 for it in miembros if not it["tipo"].startswith("⤷"))  # un subagente no trae cost-state propio
        return dict(n=len(miembros), total=total, orq=orq, prs=len(prs), costo=costo, ambar=orq * 100 > total * ORQ_AMBAR)

    def salud_familia(self, fam):
        """Una línea con lo que falla en la familia: herramientas, turnos que volvieron con pregunta o bloqueo, replies, API."""
        miembros = [it for it in self.items if it["fam"] == fam and "maquina" not in it]
        workers = {it["sid"] for it in miembros if it["worker"]}
        llamadas, fallos = sum(it["s"].n_tools for it in miembros), sum(it["s"].n_fallos for it in miembros)
        turnos = [e for sid in workers for e in self.estados_runs.get(sid, [])]
        replies = sum(1 for _, _, hijo, rol, _ in self.filas_padres if rol == "reply" and hijo in workers)
        api, reintentos = sum(it["s"].api_fallos for it in miembros), sum(it["s"].api_reintentos for it in miembros)
        coma = (lambda x: x.replace(".", ",")) if idioma() == "es" else (lambda x: x)  # decimales como se escriben en cada idioma
        partes = ([t("salud.herr", p=round(fallos * 100 / llamadas))] if llamadas else []) \
            + ([t("salud.turnos", p=round(sum(e in ("pregunta", "bloqueado") for e in turnos) * 100 / len(turnos)))]
               if turnos else []) \
            + ([t("salud.replies", x=coma(f"{replies / len(workers):.1f}"))] if workers else []) \
            + ([t("salud.apin" if api > 1 else "salud.api1", n=api) + (t("salud.reint", n=reintentos) if reintentos else "")] if api
               else [t("salud.reint_api", n=reintentos)] if reintentos else [])
        return " · ".join(partes) if fallos or turnos or replies or api or reintentos else ""

    @staticmethod
    def reparto(e):
        """«orquestador 80 % / workers 20 %»; el porcentaje del orquestador, redondeado, y el resto para los workers."""
        pct = round(e["orq"] * 100 / e["total"])
        return t("reparto", p=pct, q=100 - pct)

    def pieza_tokens(self):
        """Cabecera: tokens de lo que se ve, parte del orquestador en las familias (ámbar sobre ORQ_AMBAR %) y PR abiertos."""
        its = [it for it in self.items if "maquina" not in it and not it["extra"]]
        tok = lambda xs: sum(sum(it["s"].tok.values()) for it in xs)
        total = tok(its)
        if not total:
            return []
        en_fam = [it for it in its if it["fam"]]
        de_fam, orq = tok(en_fam), tok([it for it in en_fam if it["sid"] == it["fam"]])
        prs = len({(it["s"].pr_repo.get(n, ""), n) for it in its for n in it["s"].prs})
        texto_ = f"{miles(total)} tok" + (f" · {t('orq')} {round(orq * 100 / de_fam)} %" if de_fam else "") \
            + (f" · {prs} PR" + ("s" if prs > 1 else "") if prs else "") + "  "
        return [(2, texto_, "33" if de_fam and orq * 100 > de_fam * ORQ_AMBAR else "0")]

    def borde_derecho(self, it):
        rol = tipo_ui(it["tipo"]).removeprefix("worker ")
        return f"{rol} · {it['s'].modelo.split('-')[0]}"

    def linea_familia(self, it, ahora):
        """Hijo: de qué orquestador viene. Orquestador: cómo van sus hijos."""
        if it["padre"] == "sin-padre":
            return t("fam.fuera")
        if it["padre"]:
            p = self._por_sid.get(it["padre"])
            nombre = titulo_de(p) if p else it["padre"][:8]
            return t("fam.de", x=nombre) + (f" ({p['cuenta']})" if p and self.varias() else "")
        hijos = [h for h in self.items if h["padre"] == it["sid"]]
        if not hijos:
            return ""
        sin_res = sum(1 for h in hijos if h["est"].endswith("sin resultado"))  # cerrado sin respuesta: no es una entrega
        g = collections.Counter(h["grupo"] for h in hijos if not h["est"].endswith("sin resultado"))
        partes = [t("fam.trabajando", n=g[1])] + ([t("fam.entregaron", n=g[3])] if g[3] else []) + \
                 ([t("fam.sin_res", n=sin_res)] if sin_res else []) + \
                 ([t("fam.necesitan", n=g[0])] if g[0] else []) + ([t("fam.quietos", n=g[2] + g[4])] if g[2] + g[4] else [])
        e = self.economia(it["fam"]) if it["fam"] else None
        if e and e["total"]:
            partes += [f"{miles(e['total'])} tok", f"{t('orq')} {round(e['orq'] * 100 / e['total'])} %"]
        return t("fam.orquesta", n=len(hijos)) + " · ".join(partes)

    def por_responder(self, it):
        """Lo que la sesión espera que le contestes, entero; None si no está esperando respuesta."""
        if it["sid"] in self.replies:  # ya contestaste y el proceso todavía no se ve
            return None
        if "maquina" in it:  # la otra máquina ya lo decidió
            return it["pregunta"]
        if it["worker"] and it["est"] == "pregunta":
            return it["final"]
        if it["est"] == "te pregunta":
            qs = [q for nombre, inp, _ in it["s"].pend_info.values() if nombre == "AskUserQuestion"
                  for q in inp.get("questions") or [] if isinstance(q, dict)]
            return "\n".join("\n".join([str(q.get("question", ""))] + [f"- {o.get('label', '')}" for o in q.get("options") or []
                                                                      if isinstance(o, dict)]) for q in qs)
        if it["est"] == "plan: espera OK":
            return next((str(inp.get("plan") or "") for nombre, inp, _ in it["s"].pend_info.values() if nombre == "ExitPlanMode"), "")
        if it["est"] == "espera tu input" and termina_en_pregunta(it["s"].texto_entero):  # un turno terminado no pregunta nada
            return it["s"].texto_entero
        return None

    def pregunta_y_opciones(self, it):
        """(texto de la pregunta, opciones): las de un AskUserQuestion son las de su última pregunta, numeradas en su orden; en
        el resto, las líneas numeradas del último bloque del texto. Sin pregunta pendiente, (None, [])."""
        pide = self.por_responder(it)
        if pide is None:
            return None, []
        if it["est"] == "te pregunta" and "maquina" not in it:
            qs = [q for nombre, inp, _ in it["s"].pend_info.values() if nombre == "AskUserQuestion"
                  for q in inp.get("questions") or [] if isinstance(q, dict)]
            ops = [str(o.get("label", "")) for o in (qs[-1].get("options") or [] if qs else []) if isinstance(o, dict)]
            return "\n".join(str(q.get("question", "")) for q in qs), ops[:9]
        return partir_opciones(pide) if pide else ("", [])

    def espera_de(self, it):
        """Desde cuándo (epoch) la sesión espera algo de ti; None si no te espera o ya le contestaste."""
        s, est = it["s"], it["est"]
        if it["sid"] in self.replies:
            return None
        if est in ("te pregunta", "plan: espera OK") or est.startswith("te necesita") or pide_permiso(est, s.modo):
            return s.t_tool or s.mtime
        if it["worker"] and est in ("pregunta", "bloqueado", "error"):
            return s.mtime
        return (s.t_fin or s.mtime) if est == "espera tu input" else None

    @staticmethod
    def activa(it):
        """Trabajando ahora: esperar tu respuesta no es trabajar."""
        return it["s"].fase in ("pensando", "herramienta") and it["grupo"] in (0, 1) and it["est"] not in ("te pregunta", "plan: espera OK")

    def lineas_de(self, it, ahora):
        s = it["s"]
        icono, color = glifo_de(it, ahora)
        repo = repo_de(s.cwd) if s.cwd else "?"
        lugar = repo + (f" · {s.rama}" if s.rama and s.rama != "HEAD" else "")
        alarmas = ("  " + " ".join(map(alarma_ui, it["alarmas"]))) if it["alarmas"] else ""
        activo = self.activa(it)
        if it["est"] == "te pregunta" and s.pregunta:
            hacer = (f"? {s.pregunta}", "1;33")
        elif it["final"]:
            hacer = (f"✓ {corto(it['final'], 400)}", "32")  # entera, en el detalle
        elif s.fase == "herramienta" and s.pendientes:
            hacer = (f"▶ {s.accion} · {dur(ahora - s.t_tool)}", "1")
        elif s.accion:
            hacer = (t("tarj.ultimo", x=s.accion), "90")
        else:
            hacer = ("▶ —", "90")
        if s.loop:
            medio = (t("tarj.loop", n=s.loop, x=s.loop_txt), "1;31")
        else:
            col = "1;31" if s.frac_ctx > s.umbral("ctx_alto") else "33" if s.frac_ctx > 0.6 else "90"
            aviso = self.consejo_ctx(it)  # va antes de "out" y con barra corta, para que no se corte
            medio = (f"ctx {barra(s.frac_ctx, 4 if aviso else 10)} {miles(s.ctx)}/{ventana_txt(s.ventana_ctx, not s.ventana_declarada)}"
                     f"{self.llenado(s) or self.velocidad(s, ahora, activo)}{aviso} · out {miles(s.out)}"
                     + (f" · {s.compactaciones} compact." if s.compactaciones else "")
                     + (t("tarj.thrash") if s.thrashing(ahora) else ""), col)
        ritmo = (sparkline(s.t_tools, ahora) + t("tarj.ultimas", x=" ".join(s.recientes) or "—"), "36")
        tiempos = [t("tarj.sesion", x=dur((ahora if activo else s.mtime) - s.inicio)) if s.inicio else "⏱ —"]
        if activo and s.t_turno:
            tiempos.append(t("tarj.turno", x=dur(ahora - s.t_turno)))
        if s.costo is not None and COSTO_MOSTRAR:
            tiempos.append(f"${s.costo:.2f}")
        if s.mas or s.menos:
            tiempos.append(f"+{s.mas}/−{s.menos}")
        if s.recrea_cache:
            tiempos.append(t("tarj.cache", p=round(s.ratio_cache * 100)))
        if activo and s.casi_loop:
            tiempos.append(t("tarj.casi_loop", n=s.casi_loop))
        if it["subs"]:
            tiempos.append(f"{it['subs']} subag.")
        # el pedido sobra si el título ya sale de él; su lugar lo ocupa el PR con su repo
        titulo = ("★ " if it["sid"] in self.fijadas else "") + titulo_de(it)
        if s.prs:
            est_pr = self.estado_de_pr(it, s.prs[-1])
            cuarta = ("⇪ " + "  ".join(f"#{n} {s.pr_repo.get(n, '')}".rstrip() for n in s.prs[-3:]) + (f" · {pr_ui(est_pr)}" if est_pr else ""),
                      PR_COLOR.get(est_pr, "1;32"))
        elif self.resumenes.texto(it["sid"]):
            cuarta = (f"≈ {self.resumenes.texto(it['sid'])}", "36")
        elif (s.titulo or it["desc"]) and s.input:
            cuarta = (f"» {s.input}", "90")
        else:
            cuarta = ("", "90")
        desde = self.espera_de(it)
        cuanto = t("tarj.esperando", x=dur(ahora - desde)) if desde else t("tarj.hace", x=edad(s.mtime))
        estado = (f"{icono} {est_ui(it['est'])} · {cuanto}{alarmas}", color)
        pide = self.por_responder(it)
        if pide is not None:
            estado = (t("tarj.falta", est=est_ui(it["est"]), cuanto=cuanto, alarmas=alarmas), "1;31" if it["alarmas"] else "1;33")
            if pide:
                hacer = (f"? {corto(pide, 400)}", "1;33")
        lineas = [
            (f"{lugar}\t" + (f"{it['cuenta']} · " if self.varias() else "") + it["sid"][:8], "90"),
            estado,
            hacer,
            (f"« {s.texto}" if s.texto else "« —", "0"),
            cuarta,
            medio,
            ritmo,
            (" · ".join(tiempos), "90"),
            (self.linea_familia(it, ahora), "33" if self.ambar_familia(it) else color_familia(it["fam"]) if it["fam"] else "90"),
        ]
        return color, titulo, lineas, icono

    def ambar_familia(self, it):
        """La tarjeta del orquestador se pinta ámbar si él gastó más del ORQ_AMBAR % de los tokens de su familia."""
        return bool(it["fam"] == it["sid"] and (e := self.economia(it["fam"]))["total"] and e["ambar"])

    def letra_de(self, it):
        return next((letra for letra, sid in self.etiquetas.items() if sid == it["sid"]), None)

    def cerrar_salto(self):
        self.salto, self.salto_sid, self.etiquetas = None, None, {}

    def revisar_mouse(self, ahora):
        """Una sola vez: si a los 30 s no llegó ningún evento de mouse, di cómo activarlo."""
        if not (self.hubo_mouse or self.aviso_mouse_dado) and ahora - self.abierto >= AVISO_MOUSE_S:
            self.aviso, self.aviso_mouse_dado = t("aviso.mouse"), True

    def card(self, it, w, i, interactivo, ahora, compacta=None, marca_incierta=False):
        color, titulo, lineas, icono = self.lineas_de(it, ahora)
        titulo = "≈ " + titulo if marca_incierta else titulo  # el padre de esta tarjeta es solo una suposición
        marca = c(color_familia(it["fam"]), "■") if it["fam"] else None
        letra = self.letra_de(it)
        if letra:
            marca = c("7;1;33", letra)
        parpadeo = (it["grupo"] == 0 and int(ahora / PARPADEO_S) % 2 == 0) or ahora - self.cambios.get(it["sid"], (None, 0.0))[1] < DESTELLO_S
        sel = interactivo and i == self.sel
        if self.compacto if compacta is None else compacta:
            s = it["s"]
            mini = [lineas[1],
                    lineas[2],
                    (f"ctx {barra(s.frac_ctx, 4)} {s.frac_ctx:.0%}{self.consejo_ctx(it)} · {sparkline(s.t_tools, ahora, 6)}"
                     + (f" · ${s.costo:.2f}" if s.costo is not None and COSTO_MOSTRAR else "")
                     + (f" · PR #{s.prs[-1]}" if s.prs else ""), lineas[5][1] if s.frac_ctx > 0.6 else "90")]
            return tarjeta(w, CARD_H_MINI, color, f"{it['sid'][:8]} {titulo}", marca, mini, sel, parpadeo,
                           cuenta=self.cuenta_de(it))
        return tarjeta(w, CARD_H, color, titulo, marca, lineas, sel, parpadeo, self.borde_derecho(it), self.cuenta_de(it))

    # ── vistas ──
    def gasto_por_hora(self, ahora):
        """$/h de la ventana: solo lo que gastó cada sesión entre dos lecturas seguidas. Una que entra, sale o vuelve a empezar no cuenta."""
        ventana = umbral("ventana_costo_s")
        lecturas = [(t_, v) for t_, v in self.hist_costo if ahora - t_ <= ventana]
        if not lecturas or ahora - lecturas[0][0] <= 60:
            return None
        gastado = sum(max(0.0, b[sid] - a[sid]) for (_, a), (_, b) in zip(lecturas, lecturas[1:]) for sid in b if sid in a)
        return gastado / max(1, ahora - lecturas[0][0]) * 3600

    def cabecera(self, its, W):
        ahora = time.time()
        n = {g: sum(1 for it in self.items if it["grupo"] == g) for g in GRUPO_COLOR}
        total = sum(self.hist_costo[-1][1].values()) if self.hist_costo else 0
        por_hora = self.gasto_por_hora(ahora)
        hay_costo = any(it["s"].costo is not None for it in self.items if not (it["extra"] or it["tipo"].startswith("⤷")))
        actividad = sparkline([t for it in self.items for t in it["s"].t_tools], ahora, 20)
        modos = [nom(VISTAS[self.vista]), nom(self.filtros()[self.filtro][0]), t("cab.orden", x=nom(self.orden_activo()[0]))]
        if self.agrupar:
            modos.append(t("nom.familias"))
        if self.compacto:
            modos.append(t("nom.compacto"))
        if self.busqueda:
            modos.append(t("cab.busca", q=self.busqueda))
        # (prioridad para quitar si no cabe: más alta se va primero, texto, color)
        piezas = [(0, f"{time.strftime('%H:%M:%S')} ", "0"), (3, " · ".join(modos) + " · ", "0"),
                  (0, t("cab.agentes", n=len(its), m=len(self.items)), "0"),
                  # precio de API (no gasto de la suscripción) y solo de sesiones que ya escribieron cost-state
                  *([(1, (f"≈${total:.0f} API" + (f" ({por_hora:+.2f}/h)" if por_hora is not None else "") if hay_costo else t("cab.api_nd")) + "  ", "0")]
                    if COSTO_MOSTRAR else []),
                  *self.pieza_tokens(),
                  *self.pieza_memoria(),
                  (5, actividad + "  ", "36"), (0, t("cab.necesitan", n=len(self.bandeja())), "33"), (2, t("cab.trabajando", n=n[1]), "36"),
                  (1, t("cab.input", n=n[2]), "35"), (4, t("cab.terminados", n=n[3]), "32"), (6, t("cab.quietos", n=n[4]), "90")]
        while sum(ancho(t) for _, t, _ in piezas) > W and any(p for p, _, _ in piezas):
            piezas.pop(max(range(len(piezas)), key=lambda i: piezas[i][0]))
        linea = "".join(c(col, t) for _, t, col in piezas)
        plano = "".join(t for _, t, _ in piezas)
        return linea if ancho(plano) <= W else ajustar(plano, W)

    # ── avisos ──
    def eventos_aviso(self):
        """clave única → (mensaje, con sonido). Suena lo que entra en «Te necesitan» y la memoria crítica."""
        # un aviso por agente y motivo (los motivos no llevan tiempos que cambien solos)
        ev = {f"{it['sid']}:{m}": (f"{corto(titulo_de(it), 60)}: {motivo_ui(m)}", m in ATENCION)
              for it in self.items if not it["extra"] for m in motivos(it)}
        ev.update({k: (msg, k.endswith(":100")) for k, msg in self.uso.eventos().items()})
        ev.update({k: (msg, k in ("mem:critica", "mem:swap")) for k, msg in self.memoria.eventos().items()})
        return ev

    def avisar(self):
        """Notifica cada evento nuevo (de nuevo si desaparece y vuelve) y lo guarda en el historial."""
        eventos = self.eventos_aviso()
        # lo que ya estaba al abrir no se avisa. Uso y memoria llegan más tarde y se arman con su primera lectura:
        # un /usage colgado no puede dejar mudos los avisos de los agentes
        leidas = {f"uso:{c}" for c, d in self.uso.datos.items() if d["limites"]} | ({"mem"} if self.memoria.datos else set())
        if self.avisados is None:
            self.avisados = set(eventos)
            self.sin_armar = ({f"uso:{x['nombre']}" for x in self.setup["cuentas"]} | {"mem"}) - leidas
            self.maq_armadas = self.maquinas.con_datos()
            return
        for nombre in self.maquinas.con_datos() - self.maq_armadas:  # lo que ya tenía la máquina al llegar no es noticia
            sids = self.maquinas.sids(nombre)
            self.avisados |= {k for k in eventos if k.split(":", 1)[0] in sids}
            self.maq_armadas.add(nombre)
        for fuente in self.sin_armar & leidas:
            self.avisados |= {k for k in eventos if k.startswith(fuente + ":")}
        self.sin_armar -= leidas
        # un motivo que desapareció vuelve a avisar si reaparece. Un PR abierto es un hecho, no un estado; y sin
        # medición de memoria no se sabe si desapareció
        self.avisados = {k for k in self.avisados if k in eventos or ":abrió PR #" in k
                         or (k.startswith("mem:") and not self.memoria.datos)}
        for k, (msg, sonido) in eventos.items():
            if k not in self.avisados:
                self.avisados.add(k)
                if k.startswith("uso:") and k.endswith(":90") and f"{k[:-3]}:100" in eventos and f"{k[:-3]}:100" not in self.avisados:
                    continue  # llegó al 100 % de un salto: el aviso es el del 100, el del 90 diría lo mismo
                origen = k.split(":", 1)[0]  # las claves de agente empiezan por su id
                sid = None if origen in ("uso", "mem") else origen
                self.avisos.appendleft((time.time(), msg, sonido, sid))
                if VISTAS[self.vista] == "avisos" and self.sel:
                    self.sel += 1  # lo elegido sigue elegido aunque llegue otro arriba
                if self.setup["avisos_activo"]:
                    notificar(msg, sonido and self.setup["sonido"], sid)

    def dib_avisos(self, W, H, interactivo):
        self.rects = []
        if not self.avisos:
            return [c("90", t("sin_avisos"))]
        alto = max(1, H)
        self.sel = max(0, min(self.sel, len(self.avisos) - 1))
        self.scroll = max(self.sel - alto + 1, min(self.scroll, self.sel, len(self.avisos) - alto), 0)
        out = []
        for i, (ts_, msg, sonido, _) in enumerate(list(self.avisos)[self.scroll:self.scroll + alto], self.scroll):
            glifo, color = SEVERIDAD_GLIFO[severidad(msg, sonido)]
            col = "7;1" if interactivo and i == self.sel else color
            self.rects.append((1, W, self._y0 + len(out), self._y0 + len(out), i))
            out.append(c("90", time.strftime("%H:%M:%S ", time.localtime(ts_)))
                       + c(col, ajustar(glifo + msg, W - 9).rstrip()))
        return out

    def abrir_agente(self, sid):
        if any(it["sid"] == sid for it in self.items):
            self.detalle, self.tab, self.scroll = sid, 0, 0
            self.ayuda = False
            self.cerrar_salto()
        else:
            self.aviso = t("agente_fuera")

    def abrir_aviso(self, i):
        """Enter o doble click en el historial: su agente; los de cuenta o memoria, la vista cuentas."""
        if not 0 <= i < len(self.avisos):
            return
        sid = self.avisos[i][3]
        if sid:
            self.abrir_agente(sid)
        else:
            self.vista = VISTAS.index("cuentas")

    def atender_salto(self):
        """Si el click en una notificación dejó un pedido, lo consume y abre ese agente."""
        ruta = ruta_saltar()
        try:
            vieja = time.time() - ruta.stat().st_mtime > SALTAR_MAX_S
            sid = ruta.read_text().strip()
            ruta.unlink()
        except OSError:
            return
        if not vieja:
            self.abrir_agente(sid)

    def pieza_memoria(self):
        d = self.memoria.datos
        if not d:
            return []
        txt = t("mem.pieza", a=d["disponible"], t=d["total"], c=d["claude"])
        if d["swap"] >= MEM_SWAP_MAX:
            txt += f" · swap {d['swap']:.1f}G"
        if d["cola"]:
            txt += t("mem.pieza_cola", n=d["cola"])
        col = "1;31" if d["presion"] >= 4 or d["swap"] >= MEM_SWAP_MAX else \
              "33" if d["presion"] >= 2 or d["disponible"] < MEM_MIN else "0"
        return [(2, txt + "  ", col)]

    def dib_memoria(self, W):
        d = self.memoria.datos
        if not d and (self.memoria.medido or not self.memoria.activo):
            return []  # no se puede medir (o está apagada): se oculta
        out = [c("1", t("mem.titulo") + "━" * max(0, W - 11))]
        if not d:
            return out + [c("90", t("mem.midiendo"))]
        presion = {1: t("mem.normal"), 2: t("mem.warn"), 4: t("mem.critica")}.get(d["presion"], str(d["presion"]))
        out.append(ajustar(t("mem.detalle", a=d["disponible"], t=d["total"], p=presion, s=d["swap"], c=d["claude"], n=len(d["procesos"]))
                           + (t("mem.detalle_cola", n=d["cola"]) if self.memoria.hay_cola else ""), W).rstrip())
        for rss, pid, sid in d["procesos"][:5]:
            it = self._por_sid.get(sid)
            quien = f"{sid[:8]} {titulo_de(it) if it else ''}" if sid else t("mem.sin_id")
            out.append(ajustar(f"  pid {pid:<7} {rss:5.2f} GB  {quien}", W).rstrip())
        return out

    def linea_uso(self, W):
        # de más completa a más corta: con reinicios y barras de 8, sin reinicios, barras de 4, solo porcentajes
        ahora = time.time()
        visibles, ocultas = [], []
        for x in self.setup["cuentas"]:
            n = x["nombre"]
            if not x["comando"]:
                continue
            if self.uso.fallos[n] >= 2 and not self.uso.datos.get(n, {}).get("limites"):
                if n not in self.uso_dicho:  # API key, Bedrock, sin sesión: se dice una vez y se quita
                    self.uso_dicho.add(n)
                    ocultas.append(n)
                continue
            visibles.append(x)
        if ocultas:
            self.aviso = t("uso.ocultan" if len(ocultas) > 1 else "uso.oculta1", x=", ".join(ocultas))
        if len(visibles) > 2:
            return self._uso_corto(visibles, W, ahora)
        for nivel in range(4):
            partes = []
            for cuenta in (x["nombre"] for x in visibles):
                d = self.uso.datos.get(cuenta)
                if not d and self.uso.activo:
                    partes.append(c("90", t("uso.leyendo", x=cuenta)))
                    continue
                if not d or not d["limites"]:
                    partes.append(c("90", t("uso.sin_datos", x=cuenta)))
                    continue
                segs = []
                for n, pct, reset in d["limites"]:
                    if pct >= 100:  # agotada: se ve distinto y dice cuánto falta en todos los niveles
                        falta = segundos_hasta(reset, ahora)
                        cuando = t("uso.en", x=dur(falta)) if falta else t("uso.vuelve", x=reset) if reset else ""
                        fecha = t("uso.reinicia", x=reset) if nivel == 0 and falta else ""
                        segs.append(f"{lim_ui(n)} " + c("7;1;31", t("uso.agotada")) + c("31", cuando) + c("90", fecha))
                        continue
                    col = "1;31" if pct >= 90 else "33" if pct >= 70 else "32"
                    b = "" if nivel == 3 else barra(pct / 100, 8 if nivel < 2 else 4) + " "
                    reinicio = c("90", t("uso.reinicia", x=reset)) if nivel == 0 and reset else ""
                    ritmo = self.uso.ritmo_txt(cuenta, n, reset, ahora)
                    if ritmo and nivel == 0:  # completo; más angosto, solo el aviso
                        reinicio += c("90", f" · {ritmo[0]} · {ritmo[1]}") + (c("1;33", t("uso.antes_reinicio")) if ritmo[2] else "")
                    elif ritmo and ritmo[2]:
                        reinicio += c("1;33", f" ⚠~{ritmo[1].split('~')[1]}")
                    segs.append(f"{lim_ui(n)} " + c(col, f"{b}{pct}%") + reinicio)
                partes.append(c("1", cuenta) + c("33", Uso.edad(d, ahora)) + " " + " · ".join(segs))
            linea = t("uso.etiqueta") + ("   │   " if nivel < 2 else " │ ").join(partes)
            plano = re.sub(r"\x1b\[[0-9;]*m", "", linea)
            if ancho(plano) <= W:
                return linea
        return ajustar(plano, W)

    def lineas_maquinas(self, W):
        """Una línea gris por máquina que no responde; sus tarjetas, si ya se leyó algo, quedan con esa última lectura."""
        ahora = time.time()
        return [c("90", ajustar(t("maq.caida", n=n, motivo=motivo) + (t("maq.ultima", x=dur(ahora - ts)) if ts else ""), W).rstrip())
                for n, motivo, ts in self.maquinas.caidas()]

    def lineas_cuentas(self, W, H=None):
        """Marca del proveedor, nombre y plan de cada cuenta (nunca el correo ni el nombre real). Una línea si caben; si no, una por cuenta.
        Sin ningún plan legible no hay nada que sumar a la línea de uso, que ya nombra cada cuenta: no se dibuja.
        Con alto H nunca ocupa más de H // 4 filas: si no caben, una sola línea con las que entran y «+N» por el resto."""
        if not any(plan_visible(x) for x in self.setup["cuentas"]):
            return []
        piezas = []
        for x in self.setup["cuentas"]:
            glifo, color = MARCAS_PROVEEDOR.get(x["proveedor"], MARCA_GENERICA)
            plan = plan_visible(x)
            piezas.append((c(color, glifo) + " " + c("1", x["nombre"]) + (c("90", " · " + plan) if plan else ""),
                           f"{glifo} {x['nombre']}" + (f" · {plan}" if plan else "")))
        if piezas and ancho("   ".join(plano for _, plano in piezas)) <= W:
            return ["   ".join(linea for linea, _ in piezas)]
        if H is not None and len(piezas) > max(1, H // 4):
            dentro = 1
            while dentro < len(piezas) and ancho("   ".join(p_[1] for p_ in piezas[:dentro + 1])) + ancho(f"   +{len(piezas) - dentro - 1}") <= W:
                dentro += 1
            resto = f"   +{len(piezas) - dentro}"
            plano = "   ".join(p_[1] for p_ in piezas[:dentro]) + resto
            return ["   ".join(p_[0] for p_ in piezas[:dentro]) + c("90", resto)] if ancho(plano) <= W else [ajustar(plano, W).rstrip()]
        return [linea if ancho(plano) <= W else ajustar(plano, W).rstrip() for linea, plano in piezas]

    def _uso_corto(self, visibles, W, ahora):
        """Con más de dos cuentas, solo el peor límite de cada una."""
        partes = []
        for x in visibles:
            d = self.uso.datos.get(x["nombre"])
            if not d or not d["limites"]:
                texto_ = c("90", t("uso.leyendo_corto") if not d and self.uso.activo else t("uso.sin_datos_corto"))
            else:
                n, pct, reset = max(d["limites"], key=lambda l: l[1])
                if pct >= 100:
                    falta = segundos_hasta(reset, ahora)
                    texto_ = c("7;1;31", t("uso.agotada")) + c("31", t("uso.en", x=dur(falta)) if falta else f" {reset}".rstrip())
                else:
                    texto_ = f"{lim_ui(n)} " + c("1;31" if pct >= 90 else "33" if pct >= 70 else "32", f"{pct}%")
                texto_ += c("33", Uso.edad(d, ahora))
            partes.append(c("1;" + x["color"], x["letra"]) + " " + texto_)
        return recortar(t("uso.etiqueta") + " · ".join(partes), W)

    def tokens_24h(self, presupuesto=TOKENS_PRESUPUESTO_S):
        """(cuenta → tokens de las últimas 24 h, ¿completo?). Lee con los seguidores de siempre los transcripts de las últimas
        24 h, también los que salieron de la ventana, a lo más `presupuesto` segundos por llamada (siempre uno, así avanza);
        None = sin límite. Cada 60 s se vuelve a reconocer qué archivos hay."""
        ahora = time.time()
        if ahora - self._lista24[0] >= 60:
            archivos = [r for fuente in self.fuentes if fuente.disponible() for r in fuente.descubrir(ahora - 86400)]
            self._lista24, self._visto24 = (ahora, archivos), set()
            self._ident24 = Identidad(en_curso(), self.setup["cuentas"], filas_registro())
            self._mapa24 = cuentas(self.setup["cuentas"])
        fin = None if presupuesto is None else time.perf_counter() + presupuesto
        for ref in self._lista24[1]:
            f = Path(ref.locator)
            if f in self._visto24:
                continue
            try:
                self.seguidor(ref, self._mapa24)
            except Exception:  # un archivo raro no tumba la vista
                pass
            self._visto24.add(f)
            if fin is not None and time.perf_counter() >= fin:
                break
        total = collections.Counter()
        for f in self._visto24:
            s = self.seg.get(f)
            if s is None:
                continue
            sid = f.stem.removeprefix("agent-")
            it = self._por_sid.get(sid)
            cuenta = it["cuenta"] if it else self._ident24.de(f.stem, s)
            total[cuenta.rstrip("?")] += s.tokens_desde(ahora - 86400)
        return total, len(self._visto24) >= len(self._lista24[1])

    def tabla_cuentas(self):
        """Una fila por cuenta, la fila de los agentes sin cuenta y los cruces entre cuentas."""
        lista, ahora = self.setup["cuentas"], time.time()
        w = max([10] + [len(x["nombre"]) for x in lista])
        out = [c("90", f"    {t('cu.cuenta'):{w}}  {t('cu.plan'):8}  {t('cu.semana'):12}  {'5h':4}  {t('cu.reinicia'):14}  "
                       f"{t('cu.agentes'):31}  {t('cu.orquesta'):24}  {t('cu.tokens')}")]
        tok, completo = self._tok24 or self.tokens_24h(None if self.una else self.presupuesto24)
        cuanto = lambda n: miles(n) + ("" if completo else "…")
        agentes = lambda its: (f"{sum(i['grupo'] == 1 for i in its)} / {sum(i['grupo'] == 0 for i in its)} / "
                               f"{sum(i['grupo'] == 3 for i in its)}")
        de = lambda n: [i for i in self.items if i["cuenta"].rstrip("?") == n]
        raices = [i for i in self.items if i["fam"] == i["sid"]]
        for k, x in enumerate(lista):
            d = self.uso.datos.get(x["nombre"]) or {}
            lim = {n: (pct, reset) for n, pct, reset in d.get("limites", [])}
            semana, cinco = lim.get("semana"), lim.get("5h")
            sem = "—" if not semana else f"{t('uso.agotada')} {semana[0]}%" if semana[0] >= 100 else f"{semana[0]}%"
            agotado = next((r for p, r in lim.values() if p >= 100), "")
            reinicia = agotado or (semana[1] if semana else "") or "—"
            suyas = [r["sid"] for r in raices if r["cuenta"].rstrip("?") == x["nombre"]]
            workers = sum(1 for i in self.items if i["fam"] in suyas and i["sid"] != i["fam"])
            orquesta = t("cu.familias", n=len(suyas), w=workers) if suyas else "—"
            nombre = c("7;1" if k == self.cuenta_i else "0", f"{x['nombre']:{w}}")
            out.append(f"{marca_cuenta(x)} {nombre}  {ajustar(plan_legible(x) or '—', 8)}  {ajustar(sem, 12)}  "
                       f"{ajustar(f'{cinco[0]}%' if cinco else '—', 4)}  {ajustar(reinicia, 14)}  "
                       f"{agentes(de(x['nombre'])):31}  {ajustar(orquesta, 24)}  {cuanto(tok[x['nombre']])}")
        nombres = {x["nombre"] for x in lista}
        sin = [i for i in self.items if i["cuenta"].rstrip("?") not in nombres and "maquina" not in i]
        out.append(f" ?  {t('cu.sin_cuenta'):{w}}  {'':8}  {'':12}  {'':4}  {'':14}  {agentes(sin)}")
        cruces = collections.Counter()
        for r in raices:
            origen = r["cuenta"].rstrip("?")
            for i in self.items:
                destino = i["cuenta"].rstrip("?")
                if i["fam"] == r["sid"] and origen in nombres and destino in nombres - {origen}:
                    cruces[(origen, destino)] += 1
        out.append(t("cu.cruces") + ("; ".join(t("cu.cruce", a=a, n=n, b=b) for (a, b), n in cruces.items()) or t("cu.ninguno")))
        return out + [""]

    def dib_cuentas(self, W, H):
        self._tok24 = self.tokens_24h(None if self.una else self.presupuesto24)  # una lectura por cuadro, para la tabla y el detalle
        try:
            return self._dib_cuentas(W, H)
        finally:
            self._tok24 = None

    def _dib_cuentas(self, W, H):
        lista = self.setup["cuentas"]
        self.cuenta_i = max(0, min(self.cuenta_i, len(lista) - 1))
        out = [recortar(l, W) for l in self.tabla_cuentas()]
        for x in lista[self.cuenta_i:self.cuenta_i + 1]:  # el detalle de la elegida (↑ ↓)
            cuenta = x["nombre"]
            its = [it for it in self.items if it["cuenta"].rstrip("?") == cuenta]
            d = self.uso.datos.get(cuenta)
            nombre = cuenta + Uso.edad(d, time.time())
            out.append(c("1", f"━━ {nombre} " + "━" * max(0, W - len(nombre) - 4)))
            for n, pct, reset in (d or {}).get("limites", []):
                col = "1;31" if pct >= 90 else "33" if pct >= 70 else "32"
                ritmo = self.uso.ritmo_txt(cuenta, n, reset, time.time())
                out.append(f"  {lim_ui(n):7} " + c(col, f"{barra(pct / 100, 30)} {pct:3}%") + c("90", t("cu.reinicia_det", x=reset))
                           + (c("90", f"   {ritmo[0]} · {ritmo[1]}") + (c("1;33", t("cu.antes_reinicio", x=ritmo[3])) if ritmo[2] else "")
                              if ritmo else ""))
            if not x["comando"]:
                out.append(c("90", t("cu.sin_comando")))
            elif not d:
                out.append(c("90", t("cu.leyendo") if self.uso.activo else t("cu.sin_datos")))
            g = collections.Counter(it["grupo"] for it in its)
            costos = [it["s"].costo for it in its if not it["tipo"].startswith("⤷") and it["s"].costo is not None]
            gasto = "" if not COSTO_MOSTRAR else t("cu.ventana", x=sum(costos)) if costos else t("cu.ventana_nd")
            out.append(t("cu.agentes_det", n=len(its)) + c("33", t("cu.atencion", n=g[0])) + " · " + c("36", t("cu.trabajando", n=g[1]))
                       + " · " + c("35", t("cu.input", n=g[2])) + " · " + c("32", t("cu.terminados", n=g[3])) + gasto
                       + t("cu.tok24", x=miles(self._tok24[0][cuenta])))
            # qué orquesta esta cuenta: familias cuya raíz es de esta cuenta, con sus miembros por cuenta
            raices = {it["fam"] for it in self.items if it["fam"] and it["sid"] == it["fam"] and it["cuenta"].rstrip("?") == cuenta}
            for r in sorted(raices):
                miembros = [it for it in self.items if it["fam"] == r]
                por_cuenta = collections.Counter(it["cuenta"].rstrip("?") for it in miembros if it["sid"] != r)
                raiz = next(it for it in miembros if it["sid"] == r)
                reparto = ", ".join(t("cu.reparto", n=n, k=k) for k, n in por_cuenta.items())
                out.append("  " + c(color_familia(r), "■") + t("cu.orquesta_fila", r=r[:8])
                           + ajustar(raiz["s"].titulo or raiz["s"].input, 50).rstrip() + c("90", f"  → {reparto}"))
            out.append("")
        out += self.dib_memoria(W) + [""]
        extra = next((d["extra"] for d in self.uso.datos.values() if d.get("extra")), "")
        if extra:
            out.append(c("90", t("cu.maquina") + extra))
        return out[: max(1, H)]

    def filas_pie(self, W):
        """Reparte los botones en las filas que hagan falta para que ninguno quede fuera."""
        filas, fila, x = [], [], 1
        botones = BOTONES_DETALLE if self.detalle else BOTONES
        if not self.setup["delegador"] or not self.setup["acciones"]:
            botones = [b for b in botones if b[1] not in ("r", "x")]
        botones = [(t(k), tecla) for k, tecla in botones]
        # si no caben en una fila con aire a los lados, van sin él
        self._aire = 2 if sum(ancho(e) + 3 for e, _ in botones) - 1 <= W else 0
        for etiqueta, tecla in botones:
            ancho_b = ancho(etiqueta) + self._aire
            if fila and x + ancho_b - 1 > W:
                filas.append(fila)
                fila, x = [], 1
            fila.append((etiqueta, tecla))
            x += ancho_b + 1
        return filas + ([fila] if fila else [])

    def pie(self, fila, y):
        """Una fila de botones clickeables; registra la zona de cada uno en la fila y."""
        partes, x = [], 1
        for etiqueta, tecla in fila:
            ancho_b = ancho(etiqueta) + self._aire
            self.zonas.append((x, x + ancho_b - 1, y, tecla))
            partes.append(c("7", f" {etiqueta} " if self._aire else etiqueta))
            x += ancho_b + 1
        return " ".join(partes)

    def zona(self, x, y):
        return next((t for x0, x1, yy, t in self.zonas if yy == y and x0 <= x <= x1), None)

    def _alto(self):
        return CARD_H_MINI if self.compacto else CARD_H

    def _minw(self):
        return CARD_MIN_W_MINI if self.compacto else CARD_MIN_W

    def dib_grilla(self, its, W, H, interactivo, ahora):
        h = self._alto()
        cols = max(1, W // self._minw())
        w = W // cols
        filas_caben = max(1, (H - 4) // h)
        self.seguir_sel(its)
        primera = max(0, self.sel // cols - filas_caben + 1)
        desde = primera * cols
        out, self.rects, self.orden, self._cols = [], [], its, cols
        bloque = its[desde:desde + cols * filas_caben]
        for r in range(0, len(bloque), cols):
            fila = [self.card(it, w, desde + r + k, interactivo, ahora) for k, it in enumerate(bloque[r:r + cols])]
            y0 = self._y0 + len(out)
            for k in range(len(fila)):
                self.rects.append((k * w + 1, (k + 1) * w, y0, y0 + h - 1, desde + r + k))
            for k in range(h):
                out.append("".join(card[k] for card in fila))
        if len(its) > len(bloque):
            out.append(c("90", t("grilla.rango", a=desde + 1, b=desde + len(bloque), n=len(its))))
        return out

    def grupos(self, its):
        """[(clave, título, color, agentes)] del agrupado por estado o por carpeta, con las fijadas aparte y arriba.
        Dentro de cada grupo el orden es el de nacimiento (estable): un agente cambia de lugar solo si cambia de grupo."""
        estable = lambda it: (it["s"].nacio, it["sid"])
        fijas = [it for it in its if it["sid"] in self.fijadas]
        resto = [it for it in its if it["sid"] not in self.fijadas]
        grupos = [("fijadas", t("grupo.fijadas"), "1;33", fijas)] if fijas else []
        if self.agrupar_por == "estado":
            grupos += [(f"estado:{g}", t(f"grupo.{g}"), GRUPO_COLOR[g], sorted((it for it in resto if it["grupo"] == g), key=estable))
                       for g in GRUPO_COLOR]
        else:
            por = {}
            for it in sorted(resto, key=estable):
                por.setdefault(it["s"].cwd_inicial or it["s"].cwd or "?", []).append(it)
            grupos += [(f"dir:{k}", corta_home(Path(k)) if k != "?" else t("grupo.sin_carpeta"), "1", por[k])
                       for k in sorted(por, key=lambda k: (k == "?", k))]
        return [g for g in grupos if g[3]]

    def dib_grupos(self, its, W, H, interactivo, ahora):
        """Tarjetas en rejilla bajo un título por grupo (por estado o por carpeta); los grupos se pliegan."""
        h = self._alto()
        cols = max(1, W // self._minw())
        w = W // cols
        orden, filas = [], []  # fila: ("t", clave, texto, color) | ("c", posiciones en orden) | ("m", cuántas más)
        for clave, titulo, color, miembros in self.grupos(its):
            plegado = clave in self.plegados
            filas.append(("t", clave, f"{'▸' if plegado else '▾'} {titulo} ({len(miembros)})", color))
            if plegado:
                continue
            ver = miembros if clave != "estado:3" or self.ver_todas else miembros[:TERMINADAS_VISIBLES]
            for r in range(0, len(ver), cols):
                filas.append(("c", range(len(orden), len(orden) + len(ver[r:r + cols]))))
                orden.extend(ver[r:r + cols])
            if len(ver) < len(miembros):
                filas.append(("m", len(miembros) - len(ver)))
        self.orden, self._cols, self.rects, self._filas = orden, cols, [], [f[1] for f in filas if f[0] == "c"]
        self.seguir_sel(orden)
        if not filas:
            return []
        alto = lambda a, b: sum(h if filas[n][0] == "c" else 1 for n in range(a, b + 1))
        primera = ultima = next((n for n, f in enumerate(filas) if f[0] == "c" and self.sel in f[1]), 0)
        while primera and alto(primera - 1, ultima) <= H - 4:
            primera -= 1
        while ultima + 1 < len(filas) and alto(primera, ultima + 1) <= H - 4:
            ultima += 1
        out = []
        for f in filas[primera:ultima + 1]:
            y = self._y0 + len(out)
            if f[0] == "t":
                self.zonas.append((1, W, y, "\x00g:" + f[1]))
                out.append(c(f[3], f[2]))
            elif f[0] == "m":
                self.zonas.append((1, W, y, "+"))
                out.append(c("90", t("grupo.mas", n=f[1])))
            else:
                cards = [self.card(orden[i], w, i, interactivo, ahora) for i in f[1]]
                for k, i in enumerate(f[1]):
                    self.rects.append((k * w + 1, (k + 1) * w, y, y + h - 1, i))
                out.extend("".join(card[k] for card in cards) for k in range(h))
        if (primera, ultima) != (0, len(filas) - 1):
            out.append(c("90", t("grupo.filas", a=primera + 1, b=ultima + 1, n=len(filas))))
        return out

    def dib_familias(self, its, W, H, interactivo, ahora):
        """Un árbol por familia: cada agente debajo de quien lo lanzó. Los hermanos sin hijos comparten fila."""
        h = self._alto()
        cols = max(1, (W - SANGRIA + 1) // (self._minw() + 1))
        w = (W - SANGRIA - (cols - 1)) // cols
        # el orden no depende del estado ni de la actividad (eso lo dice la tarjeta): cada familia por cuándo lanzó a su primer
        # hijo (o, si solo tiene subagentes, cuándo empezó) y cada hijo bajo su padre por cuándo se lo lanzó
        lanzado, primero = {}, {}  # hijo → (cuándo, fila de padres.tsv); padre → lo mismo, de su primer hijo
        for n, (ts, padre, hijo, rol, _) in enumerate(self.filas_padres):
            lanzado.setdefault(hijo, (ts, n))  # la primera fila manda: un reply no cambia cuándo se lanzó
            primero.setdefault(padre, (ts, n))
        nace = lambda it: (*lanzado.get(it["sid"], (it["s"].nacio, 0)), it["sid"])
        empezo = lambda fam: (*primero.get(fam, (self._por_sid[fam]["s"].nacio if fam in self._por_sid else 0.0, 0)), fam)
        fams = collections.OrderedDict()
        for it in sorted(its, key=nace):
            fams.setdefault(it["fam"] or (it["raiz"] if it["raiz"] in self.fue_familia else None), []).append(it)
        solos = fams.pop(None, [])
        fams = collections.OrderedDict(sorted(fams.items(), key=lambda f: empezo(f[0])))
        orden, filas, hijos = [], [], {}  # fila: (posiciones en orden, familia, ramas, ancho de tarjeta)

        def tender(hermanos, fam, previas):
            """previas: por cada nivel de arriba, si su vertical sigue; None = sin conector."""
            nivel = 0 if previas is None else len(previas) + 1
            ancho_c = min(w, W - SANGRIA * nivel)
            por_fila = max(1, (W - SANGRIA * nivel + 1) // (ancho_c + 1))
            grupos = []
            for it in hermanos:  # quien tiene hijos va solo en su fila, para que queden debajo de él
                if grupos and len(grupos[-1]) < por_fila and not {it["sid"], grupos[-1][-1]["sid"]} & hijos.keys():
                    grupos[-1].append(it)
                else:
                    grupos.append([it])
            for n, grupo in enumerate(grupos):
                ramas = () if previas is None else previas + (n < len(grupos) - 1,)
                filas.append((range(len(orden), len(orden) + len(grupo)), fam, ramas, ancho_c))
                orden.extend(grupo)
                if grupo[0]["sid"] in hijos:
                    tender(hijos[grupo[0]["sid"]], fam, ramas)

        for fam, miembros in fams.items():
            en_vista = {it["sid"] for it in miembros}
            hijos.clear()
            for it in miembros:
                if it["padre"] in en_vista:
                    hijos.setdefault(it["padre"], []).append(it)
            arriba = [it for it in miembros if it["padre"] not in en_vista]
            # con el orquestador oculto, sus hijos cuelgan del título (que lo nombra); "sin-padre" no es nadie
            colgados = [it for it in arriba if it["padre"] == fam]
            tender(colgados, fam, ())
            tender(sorted((it for it in arriba if it not in colgados), key=lambda it: it["sid"] != fam), fam, None)
        hijos.clear()
        tender(solos, None, None)
        self.orden, self._cols, self.rects, self._filas = orden, 1, [], [f[0] for f in filas]
        self.seguir_sel(orden)
        if not filas:
            return []

        salud = {fam: self.salud_familia(fam) for fam in {f[1] for f in filas if f[1]}}

        incierto = lambda it: CONFIANZA.get(it.get("padre_origen"), "high") != "high"

        def alto(a, b):  # las filas a..b, más el título de cada familia (y su línea de fallos si la tiene)
            return sum(h + (n == a or filas[n][1] != filas[n - 1][1]) * (1 + bool(salud.get(filas[n][1])))
                       for n in range(a, b + 1))
        primera = ultima = next((n for n, f in enumerate(filas) if self.sel in f[0]), 0)
        while primera and alto(primera - 1, ultima) <= H - 4:
            primera -= 1
        while ultima + 1 < len(filas) and alto(primera, ultima + 1) <= H - 4:
            ultima += 1
        out = []
        for n in range(primera, ultima + 1):
            celdas, fam, ramas, ancho_c = filas[n]
            col_fam = color_familia(fam) if fam else "90"
            sigue = n > 0 and fam == filas[n - 1][1]
            if n == primera or not sigue:
                if fam and not sigue:
                    e = self.economia(fam)
                    base = t("familia.titulo1" if e["n"] == 1 else "familia.titulon", f=fam[:8], n=e["n"]) + (f" · {miles(e['total'])} tokens · " + (f"≈${e['costo']:.0f} · " if e["costo"] and COSTO_MOSTRAR else "") if e["total"] else "")
                    pr = f" · {e['prs']} PR" + ("s" if e["prs"] > 1 else "") if e["prs"] else ""
                    out.append(c(col_fam, base) + (c("33" if e["ambar"] else col_fam, self.reparto(e)) if e["total"] else "")
                               + c(col_fam, pr))
                    if salud[fam]:
                        out.append(c("90", "  " + salud[fam]))
                else:
                    out.append(c(col_fam, t("familia.sigue", f=fam[:8]) if fam else t("familia.sin")))
            fila_incierta = all(incierto(orden[i]) for i in celdas)  # si solo algunas lo son, la marca va en su tarjeta
            cards = [self.card(orden[i], ancho_c, i, interactivo, ahora, marca_incierta=incierto(orden[i]) and not fila_incierta)
                     for i in celdas]
            y0 = self._y0 + len(out)
            for j, i in enumerate(celdas):
                x0 = SANGRIA * len(ramas) + j * (ancho_c + 1) + 1
                self.rects.append((x0, x0 + ancho_c - 1, y0, y0 + h - 1, i))
            for k in range(h):
                pref = "".join(" │   " if v else " " * SANGRIA for v in ramas[:-1])
                if ramas:
                    if k == h // 2:
                        flecha = "≈▶" if all(incierto(orden[i]) for i in celdas) else "─▶"  # ≈: ninguna de la fila es segura
                        pref += (" ├" if ramas[-1] else " └") + flecha + " "
                    else:
                        pref += " │   " if k < h // 2 or ramas[-1] else " " * SANGRIA
                out.append((c(col_fam, pref) if pref else "") + " ".join(card[k] for card in cards))
        if ultima - primera + 1 < len(filas):
            out.append(c("90", t("familias.filas", a=primera + 1, b=ultima + 1, n=len(filas))))
        return out

    def dib_prs(self, its, W, H, interactivo):
        """Los PR de los agentes visibles, lo más nuevo arriba."""
        filas = sorted(((it["s"].pr_ts[n], n, it) for it in its for n in it["s"].prs), key=lambda f: f[0], reverse=True)
        listo = lambda f: self.estado_de_pr(f[2], f[1]) == "listo para revisar"
        filas = [f for f in filas if listo(f)] + [f for f in filas if not listo(f)]  # sin gh no hay listos y el orden no cambia
        self.orden, self._cols, self.rects = [it for _, _, it in filas], 1, []
        self.seguir_sel(self.orden)
        if not filas:
            return [c("90", t("prs.sin"))]
        repo_w, titulo_w = min(24, max(10, W // 6)), min(36, max(12, W // 4))
        out, rects = [c("1", t("prs.titulo", n=len(filas)))], []
        n_listos = sum(1 for f in filas if listo(f))
        for idx, (ts, n, it) in enumerate(filas):
            s = it["s"]
            if n_listos and idx in (0, n_listos):
                out.append(c(PR_COLOR["listo para revisar"], t("prs.listos", n=n_listos)) if idx == 0 else c("90", t("prs.demas")))
            est_pr = self.estado_de_pr(it, n)
            fila = (f"{time.strftime('%H:%M', time.localtime(ts))}  {f'#{n}':<7}{ajustar(s.pr_repo.get(n, ''), repo_w)}  "
                    f"{ajustar(titulo_de(it), titulo_w)}  {ajustar(est_ui(it['est']), 22)}" + (f"  {ajustar(pr_ui(est_pr), 18)}" if est_pr else ""))
            url = s.pr_url.get(n, "")
            if url and ancho(fila) + 2 + len(url) <= W:  # una URL cortada no sirve: entera o nada
                fila += "  " + url
            fila = ajustar(fila, W).rstrip()
            col = "7;1" if interactivo and idx == self.sel else PR_COLOR.get(est_pr) or ("1;31" if it["alarmas"] else GRUPO_COLOR[it["grupo"]])
            rects.append((1, W, len(out), len(out), idx))
            out.append(c(col, fila))
        return self._ventana(out, rects, H)

    def dib_actividad(self, its, W, H, solo=None):
        evs = []
        for it in its:
            if solo and it["sid"] != solo:
                continue
            col = color_familia(it["fam"]) if it["fam"] else "90"
            for ts, marca, txt in it["s"].eventos:
                evs.append((ts, it, col, marca, txt))
        evs.sort(key=lambda e: e[0], reverse=True)  # lo último arriba
        evs = evs[:max(1, H)]
        out = []
        for ts, it, col, marca, txt in evs:
            hora = time.strftime("%H:%M:%S", time.localtime(ts))
            colm = "1;32" if marca == "⇪" else "31" if marca == "!" else "0"
            pref = f"{hora} " + c(col, "■") + f" {it['sid'][:8]} {ajustar(tipo_ui(it['tipo']), 18)} " + c(colm, marca) + " "
            out.append(pref + c(colm, ajustar(txt, max(10, W - 42))))
        return out or [c("90", t("act.sin"))]

    def dib_grafo(self, it, W, H, ahora):
        """Grafo del flujo de una sesión: cada pedido es un nodo y sus herramientas cuelgan como ramas."""
        s = it["s"]
        out = []
        nodos = list(s.nodos)
        for n in nodos:
            hora = time.strftime("%H:%M:%S", time.localtime(n["ts"]))
            if n["tipo"] == "»":
                out.append(c("1;35", f"◆ {hora} » ") + c("1", ajustar(n["texto"], W - 16)))
            elif n["tipo"] in ("$", "⤷"):
                if n["fin"] is None:
                    est, col = f"{SPINNER[int(ahora / TICK_S) % len(SPINNER)]} {dur(ahora - n['ts'])}", "36"
                elif n["error"]:
                    est, col = f"✗ {dur(n['fin'] - n['ts'])}", "31"
                elif n.get("fondo"):  # el resultado inmediato solo confirma que arrancó
                    est, col = t("act.fondo"), "35"
                else:
                    est, col = f"✓ {dur(n['fin'] - n['ts'])}", "32"
                rama = "├─⤷ " if n["tipo"] == "⤷" else "├─ "
                cuerpo = ajustar(n["texto"], max(10, W - 19 - max(11, ancho(est))))
                out.append(c("90", f"│  {hora} {rama}") + c("33" if n["tipo"] == "⤷" else "0", cuerpo) + " " + c(col, est))
            elif n["tipo"] == "«":
                out.append(c("90", f"│  {hora} ") + c("37", "« " + ajustar(n["texto"], W - 20)))
            else:
                colm = "1;32" if n["tipo"] == "⇪" else "31" if n["tipo"] == "!" else "33"
                out.append(c("90", f"│  {hora} ") + c(colm, ajustar(f"{n['tipo']} {n['texto']}", W - 12)))
        return out[-max(1, H):] or [c("90", t("pasos.sin"))]

    def _texto_tab(self, it, W, ahora):
        s, tab, out = it["s"], TABS[self.tab], []
        if tab == "prompt":
            if not s.prompts:
                return [c("90", t("prompt.sin"))]
            for k, (ts, txt) in enumerate(s.prompts, 1):
                out.append(c("1;35", t("prompt.pedido", k=k, hora=time.strftime("%H:%M:%S", time.localtime(ts)), n=len(txt))))
                out += envolver(txt, W - 2) + [""]
        elif tab == "comando":
            infos = list(s.pend_info.values())
            en_curso_ = bool(infos)
            titulo = t("cmd.en_curso")
            if not infos and s.ult_info:
                infos, titulo = [s.ult_info], t("cmd.ultima")
            if not infos:
                return [c("90", t("cmd.sin"))]
            for nombre, inp, ts in infos:
                out.append(c("1;36", t("cmd.lleva", nombre=nombre, titulo=titulo, x=dur(ahora - ts)) if en_curso_
                             else f"✓ {nombre} · {titulo} · {time.strftime('%H:%M:%S', time.localtime(ts))}"))
                if inp.get("description"):
                    out.append(c("1", t("cmd.descripcion")) + inp["description"])
                if "command" in inp:
                    out.append(c("90", t("cmd.comando")))
                    out += [c("33", "$ ") + l for l in envolver(str(inp["command"]), W - 4)]
                otros = {k: v for k, v in inp.items() if k not in ("command", "description")}
                if otros:
                    out.append(c("90", "input:"))
                    out += envolver(json.dumps(otros, ensure_ascii=False, indent=1)[:6000], W - 2)
                out.append("")
        elif tab == "razonamiento":
            for ts, txt in s.razon:
                out.append(c("1;34", f"∴ {time.strftime('%H:%M:%S', time.localtime(ts))}"))
                out += [c("37", l) for l in envolver(txt, W - 2)] + [""]
            if s.razon_oculta:
                out.append(c("90", t("razon.oculta", n=s.razon_oculta)))
        return out

    def lineas_metricas(self, it, ahora):
        """Las métricas de la sesión (contexto, caché, tiempo, compactaciones, fricción, PR): solo las que tienen algo que decir."""
        s, out = it["s"], []
        vel = s.vel_ctx(ahora) if self.activa(it) else None
        cache = s.ratio_cache
        out.append(" · ".join(x for x in (t("vel.det", x=miles(int(vel[0])), eta=minutos_txt(vel[1])) if vel else "",
                                          t("met.cache", p=round(cache * 100)) if cache is not None else "") if x))
        total = sum(s.comp.values())
        if total:
            partes = [t(f"met.comp_{k}", p=round(s.comp[k] * 100 / total)) for k in ("herramientas", "lecturas", "prompts", "respuestas", "resumen") if s.comp[k]]
            out.append(t("met.comp", x=" · ".join(partes)))
        trabajando, esperando, permiso = s.tiempos(ahora)
        if trabajando or esperando or permiso:
            out.append(t("met.tiempo", x=" · ".join([t("met.trabajando", x=dur(trabajando))]
                                                    + ([t("met.esperandote", x=dur(esperando))] if esperando else [])
                                                    + ([t("met.permiso", x=dur(permiso))] if permiso else []))))
        if s.compactaciones:
            out.append(t("met.compactaciones", n=s.compactaciones, h=s.compact_por_hora(ahora)) + (t("tarj.thrash") if s.thrashing(ahora) else ""))
        friccion = ([t("met.friccion", n=s.friccion, p=s.n_preguntas, d=s.n_denegados, e=sum(s.fallos_tool.values()))] if s.friccion else []) \
            + ([f"churn +{s.mas}/−{s.menos}"] if s.mas or s.menos else [])
        if friccion:
            out.append(" · ".join(friccion))
        prs = self.prs_de(it)
        if prs:
            out.append(t("met.prs", x=" · ".join(t(k, n=n) for k, n in zip(("met.pr_m", "met.pr_c", "met.pr_a"), prs) if n)))
        return [x for x in out if x]

    def dib_pasos(self, it, W, H, ahora):
        """Los pasos de la sesión, con la respuesta del worker, lo que editó y lo que falló arriba."""
        s, cab = it["s"], []
        if it["final"] and it["est"] in ("bloqueado", "error", "terminado"):  # la pregunta va arriba del detalle
            cab = [c(COLOR[it["est"]], l) for l in envolver(it["final"], W)]
        if s.archivos:
            cab.append(c("36", ajustar(t("det.editados") + ", ".join(f"{Path(f).name}×{n}" if n > 1 else Path(f).name
                                                                         for f, n in reversed(s.archivos.items())), W)))
        if s.fallos:
            cab.append(c("31", ajustar(t("det.fallaron") + " · ".join(f for _, f in list(s.fallos)[-4:]), W)))
        met = [c("90", ajustar(l, W)) for l in self.lineas_metricas(it, ahora)]  # las métricas de la sesión cierran el cuerpo
        if len(cab) + len(met) < H:
            self.scroll = 0  # no se desplaza: lo que sobre de ↓ no se guarda (el bloque de la pregunta ya tomó lo suyo)
            return cab + self.dib_grafo(it, W, H - len(cab) - len(met), ahora) + met
        return self.desplazar(cab + self.dib_grafo(it, W, len(s.nodos), ahora) + met, H)  # no cabe: todo desplazable

    def desplazar(self, texto, alto):
        """La parte visible según el scroll; si no cabe todo, la última fila dice dónde vas."""
        if len(texto) <= alto:
            self.scroll = 0
            return texto
        ver = max(1, alto - 1)
        self.scroll = max(0, min(self.scroll, len(texto) - ver))
        return texto[self.scroll:self.scroll + ver] + [
            c("90", t("det.lineas", a=self.scroll + 1, b=self.scroll + ver, n=len(texto)))]

    def tabs(self):
        """Pestañas del agente abierto: razonamiento solo si hay texto que leer."""
        it = next((x for x in self.items if x["sid"] == self.detalle), None)
        return TABS if it and it["s"].razon else TABS[:-1]

    def dib_detalle(self, W, H, ahora):
        it = next((x for x in self.items if x["sid"] == self.detalle), None)
        if not it:
            self.detalle = None
            return [c("90", t("det.salio"))]
        s = it["s"]
        color, titulo, _, _ = self.lineas_de(it, ahora)
        runtime = [t("det.sesion", x=dur((ahora if s.fase in ("pensando", "herramienta") else s.mtime) - s.inicio)) if s.inicio else ""]
        if s.fase in ("pensando", "herramienta") and s.t_turno:
            runtime.append(t("tarj.turno", x=dur(ahora - s.t_turno)))
        if s.pend_info:
            runtime.append(t("det.herramienta", x=dur(ahora - max(ts_ for _, _, ts_ in s.pend_info.values()))))
        estado = t("det.estado", x=est_ui(it["est"])) + (f"  {' '.join(map(alarma_ui, it['alarmas']))}" if it["alarmas"] else "")
        resto_estado = ("  ·  runtime: " + " · ".join(r for r in runtime if r)
                        + t("det.modo", x=MODO_CORTO.get(s.modo, s.modo or "?")) + f" · {s.modelo}"
                        + (f"·{s.effort}" if s.effort else "") + f" · ctx {s.frac_ctx:.0%}{self.consejo_ctx(it)}")
        lugar = [repo_de(s.cwd) if s.cwd else "?"] + ([s.rama] if s.rama and s.rama != "HEAD" else [])
        lugar += ([it["cuenta"]] if self.varias() else []) + [it["sid"][:8], t("det.archivos", n=len(s.archivos)), t("det.fallos", n=s.n_fallos)]
        if s.prs:
            lugar.append("PR " + " ".join(f"#{n}" for n in s.prs))
        if s.version:
            lugar.append(f"claude {s.version}")
        if s.n_esperas:
            lugar.append(t("det.esperandote", x=dur(s.espera_humana), n=s.n_esperas, veces=t("det.vez" if s.n_esperas == 1 else "det.veces")))
        estado = ajustar(estado, W).rstrip()
        bloque, saltado = [], 0
        pide = self.por_responder(it)
        if pide is not None:
            texto = envolver(pide or t("det.sin_texto"), W)
            ver = max(3, H // 2 - 3)
            if len(texto) > ver:  # ↑↓ recorre primero la pregunta y después la pestaña
                saltado = max(0, min(self.scroll, len(texto) - ver))
                total, texto = len(texto), texto[saltado:saltado + ver]
                texto.append(t("det.lineas", a=saltado + 1, b=saltado + ver, n=total))
            pista = t("det.pista_lectura") if it["worker"] and self.setup["delegador"] and not self.setup["acciones"] else \
                t("det.pista_worker") if it["worker"] and self.setup["delegador"] else t("det.pista_ventana")
            bloque = [c("7;1;33", t("det.espera"))] + [c("1;33", l) for l in texto] + [c("1;36", f"→ {pista}"), ""]
            self.scroll -= saltado
        cab = bloque + [c("1", ajustar(titulo, W).rstrip()),
               c(color, estado) + c("90", ajustar(resto_estado, max(0, W - ancho(estado))).rstrip()),
               c("90", ajustar(" · ".join(lugar), W).rstrip())]
        tabs = self.tabs()
        self.tab = min(self.tab, len(tabs) - 1)
        pestañas, x = [], 1
        for k, nombre_tab in enumerate(tabs):
            etiqueta = f" {k + 1} {t('tab.' + nombre_tab)} "
            self.zonas.append((x, x + ancho(etiqueta) - 1, len(cab) + 3, str(k + 1)))
            pestañas.append(c("7;1", etiqueta) if k == self.tab else c("90", etiqueta))
            x += ancho(etiqueta) + 2
        cab += ["  ".join(pestañas), c("90", "─" * W)]
        resto = H - len(cab) - 2
        tab = tabs[self.tab]
        if tab == "pasos":
            cuerpo = self.dib_pasos(it, W, resto, ahora)
        elif tab == "turnos":
            self.scroll = 0
            cuerpo = self.dib_turnos(it, W, resto, ahora)
        elif tab == "conversación":
            self.scroll = 0
            cuerpo = self.dib_conversacion(it, W, resto, ahora)
        else:
            cuerpo = self.desplazar(self._texto_tab(it, W, ahora), resto)
        self.scroll += saltado
        return cab + cuerpo + ["", c("90", t("det.pie", n=len(tabs))
                                 + (t("det.pie_worker") if self.setup["delegador"] and self.setup["acciones"] else "") + t("det.pie_copiar"))]

    # ── vistas de grafos: mapa del enjambre, carriles, ciclo y conversación ──
    def _hijos(self):
        hijos = collections.defaultdict(list)
        for it in self.items:
            if it["padre"]:
                hijos[it["padre"]].append(it)
        return hijos

    def icono(self, it, ahora):
        return glifo_de(it, ahora)[0]

    def caja(self, it, w, ahora, sel, hijos):
        s = it["s"]
        color = "1;31" if it["alarmas"] else GRUPO_COLOR[it["grupo"]]
        borde = "1;97" if sel else color
        subs = [x for x in hijos.get(it["sid"], []) if x["tipo"].startswith("⤷")]
        l1 = f"{self.icono(it, ahora)} {it['sid'][:8]} {self.borde_derecho(it)}"
        l2 = titulo_de(it)
        l3 = est_ui(it["est"]) + (f" · +{len(subs)} sub" if subs else "") + (f" · PR #{s.prs[-1]}" if s.prs else "")
        letra = self.letra_de(it)
        cuenta = self.cuenta_de(it)
        sello = marca_cuenta(cuenta) if cuenta else ""
        techo = (c(borde, "╭") + (c("7;1;33", letra) if letra else "")
                 + c(borde, "─" * (w - 2 - bool(letra) - (3 if cuenta else 0))) + sello + c(borde, "╮"))
        return [techo,
                c(borde, "│") + c(color, ajustar(l1, w - 2)) + c(borde, "│"),
                c(borde, "│") + ajustar(l2, w - 2) + c(borde, "│"),
                c(borde, "│") + c("90", ajustar(l3, w - 2)) + c(borde, "│"),
                c(borde, "╰" + "─" * (w - 2) + "╯")]

    def _ventana(self, out, rects, H):
        """Recorta las líneas para que la caja elegida se vea, y pasa las zonas de mouse a filas de pantalla."""
        alto = max(1, H - 4)
        y_sel = next((y0 for _, _, y0, _, i in rects if i == self.sel), 0)
        desde = max(0, min(y_sel - alto // 3, len(out) - alto))
        self.rects = [(x0, x1, self._y0 + y0 - desde, self._y0 + y1 - desde, i)
                      for x0, x1, y0, y1, i in rects if y0 >= desde and y1 < desde + alto]
        vis = out[desde:desde + alto]
        if len(out) > alto:
            vis[-1:] = [c("90", t("det.rango", a=desde + 1, b=desde + alto, n=len(out)))]
        return vis

    def dib_mapa(self, its, W, H, interactivo, ahora):
        """Mapa del enjambre: el orquestador arriba, sus hijos abajo con flechas que se animan si trabajan."""
        bw = 28
        W = max(W, bw)  # en terminales diminutas se dibuja a lo ancho de una caja; la pantalla recorta
        vis = {it["sid"] for it in its}
        hijos = self._hijos()
        por_sid = {it["sid"]: it for it in self.items}
        familias = collections.OrderedDict()
        for it in sorted(its, key=lambda x: (x["grupo"], -x["s"].mtime)):
            if it["fam"]:
                familias.setdefault(it["fam"], []).append(it)
        solos = [it for it in its if not it["fam"]]
        out, rects, self.orden = [], [], []
        marcado = self.sel_sid if self.sel_sid in vis else None  # el orden del mapa se arma mientras se dibuja
        anim = int(ahora / (TICK_S * 2)) % 2 == 0

        def poner_cajas(fila, sel_desde):
            total = len(fila) * (bw + 2) - 2
            xs = [max(0, (W - total) // 2) + j * (bw + 2) for j in range(len(fila))]
            y0 = len(out)
            cajas = []
            for j, (it, idx) in enumerate(fila):
                if it is None:  # racimo de subagentes
                    cajas.append(idx)
                    continue
                sel = interactivo and (it["sid"] == marcado if marcado else idx == self.sel)
                cajas.append(self.caja(it, bw, ahora, sel, hijos))
                rects.append((xs[j] + 1, xs[j] + bw, y0, y0 + 4, idx))
            for k in range(5):
                linea, x = "", 0
                for j, cj in enumerate(cajas):
                    linea += " " * (xs[j] - x) + cj[k]
                    x = xs[j] + bw
                out.append(linea)
            return xs

        for fam, miembros in familias.items():
            col_fam = color_familia(fam)
            out.append(c(col_fam, t("mapa.enjambre", f=fam[:8], n=len(miembros))))
            raiz = por_sid.get(fam)
            cx = W // 2
            if raiz and raiz["sid"] in vis:
                idx = len(self.orden)
                self.orden.append(raiz)
                poner_cajas([(raiz, idx)], idx)
            directos = [x for x in hijos.get(fam, []) if x["sid"] in vis]
            workers = [x for x in directos if not x["tipo"].startswith("⤷")]
            subs = [x for x in directos if x["tipo"].startswith("⤷")]
            nodos = workers + (subs if len(subs) <= 3 else [])
            racimo = subs if len(subs) > 3 else []
            elementos = []
            for x in nodos:
                elementos.append((x, len(self.orden)))
                self.orden.append(x)
            if racimo:
                g = collections.Counter(self.icono(x, ahora) for x in racimo)
                caja_r = [c("33", "╭" + "┄" * (bw - 2) + "╮"),
                          c("33", "┆") + c("33", ajustar("◉" * min(len(racimo), bw - 4) + f" {len(racimo)}", bw - 2)) + c("33", "┆"),
                          c("33", "┆") + ajustar(t("mapa.subagentes", n=len(racimo)), bw - 2) + c("33", "┆"),
                          c("33", "┆") + c("90", ajustar(" ".join(f"{n}{i}" for i, n in g.items()), bw - 2)) + c("33", "┆"),
                          c("33", "╰" + "┄" * (bw - 2) + "╯")]
                elementos.append((None, caja_r))
            por_fila = max(1, (W + 2) // (bw + 2))
            for r in range(0, len(elementos), por_fila):
                fila = elementos[r:r + por_fila]
                total = len(fila) * (bw + 2) - 2
                centros = [max(0, (W - total) // 2) + j * (bw + 2) + bw // 2 for j in range(len(fila))]
                activos = [x is not None and x["grupo"] in (0, 1) for x, _ in fila]
                bus = [" "] * W
                lo, hi = min(centros + [cx]), max(centros + [cx])
                for k in range(lo, hi + 1):
                    bus[k] = "─"
                for k in centros:
                    bus[k] = "┬"
                bus[lo] = "┌" if lo != cx or len(centros) > 1 else bus[lo]
                bus[hi] = "┐" if hi != cx or len(centros) > 1 else bus[hi]
                bus[cx] = "┴" if lo < cx < hi else ("└" if cx == hi and lo < hi else "┘" if cx == lo and lo < hi else "│")
                tronco = [" "] * W
                tronco[cx] = "│" if r == 0 else "┆"
                flechas = [" "] * W
                for k, act in zip(centros, activos):
                    flechas[k] = ("▼" if anim else "▽") if act else "▽"
                out.append(c(col_fam, "".join(tronco).rstrip()))
                out.append(c(col_fam, "".join(bus).rstrip()))
                linea = ""
                for k, ch in enumerate(flechas):
                    linea += c("1;36", ch) if ch == "▼" else c(col_fam, ch) if ch != " " else " "
                out.append(linea.rstrip())
                poner_cajas(fila, 0)
            out.append("")
        if solos:
            out.append(c("90", t("familia.sin")))
            por_fila = max(1, (W + 2) // (bw + 2))
            for r in range(0, len(solos), por_fila):
                fila = []
                for x in solos[r:r + por_fila]:
                    fila.append((x, len(self.orden)))
                    self.orden.append(x)
                poner_cajas(fila, 0)
        self._cols = 1
        self.seguir_sel(self.orden)
        return self._ventana(out, rects, H) or [c("90", t("mapa.sin"))]

    def dib_carriles(self, its, W, H, interactivo, ahora):
        """Carriles: un agente por fila en el tiempo (+/- cambia la ventana); █ trabajando, ▄ escribiendo, ─ vivo sin actividad."""
        minutos, cada, nombre_zoom = DIA if self.dia else ZOOMS[self.zoom]
        etiqueta_w = 34
        ancho_t = max(10, W - etiqueta_w - 1)
        t0 = ahora - minutos * 60
        seg_col = minutos * 60 / ancho_t
        col = lambda t: int((t - t0) / seg_col)
        # orden: cada familia junta (raíz y sus descendientes por profundidad), después los solos
        familias = collections.OrderedDict()
        for it in sorted(its, key=lambda x: (x["fam"] is None, x["prof"], -x["s"].mtime)):
            familias.setdefault(it["fam"] or f"_solo{it['sid']}", []).append(it)
        orden = [it for v in familias.values() for it in v]
        self.orden, self._cols = orden, 1
        self.seguir_sel(orden)
        # eje de tiempo
        eje = [" "] * ancho_t
        marcas = []
        for m in range(minutos, -1, -cada):
            k = min(ancho_t - 1, col(ahora - m * 60))
            etiqueta = t("car.ahora") if m == 0 else time.strftime("%H:%M", time.localtime(ahora - m * 60))
            k = max(0, min(k, ancho_t - len(etiqueta)))
            if all(e == " " for e in eje[k:k + len(etiqueta) + 1]):
                eje[k:k + len(etiqueta)] = list(etiqueta)
        out = [c("90", ajustar(t("car.ventana", x=t("car.dia") if nombre_zoom == "día" else nombre_zoom), etiqueta_w)) + " " + c("90", "".join(eje)),
               " " * etiqueta_w + " " + c("90", "".join("┬" if ch != " " and (k == 0 or eje[k - 1] == " ") else "─" for k, ch in enumerate(eje)))]
        rects = []
        colores = {"█": None, "▒": "90", "▄": "37", "─": "90", "✗": "1;31", "?": "1;33", "»": "1;35", "⇪": "1;32", "◆": "1;97", "!": "31", "∴": "34", "│": "36"}
        noche = {k for k in range(ancho_t) if not NOCHE[1] <= time.localtime(t0 + (k + 0.5) * seg_col).tm_hour < NOCHE[0]}
        for idx, it in enumerate(orden):
            s = it["s"]
            cells = [" "] * ancho_t
            ini = col(s.inicio) if s.inicio else 0
            fin_vida = col(ahora if it["grupo"] in (0, 1) else s.mtime)
            for k in range(max(0, ini), min(ancho_t, fin_vida + 1)):
                cells[k] = "─"
            for n in s.nodos:
                if n["tipo"] in ("$", "⤷"):
                    fin = n["fin"] or (ahora if n["id"] in s.pendientes else n["ts"])
                    espera = n.get("espera")  # CI, sleep: espera, no trabajo (guardado al crear el paso)
                    for k in range(max(0, col(n["ts"])), min(ancho_t, col(fin) + 1)):
                        if cells[k] in " ─▄∴":
                            cells[k] = "▒" if espera else "█"
                    if n["error"] and 0 <= col(fin) < ancho_t:
                        cells[col(fin)] = "✗"
                    if n["texto"].startswith("AskUserQuestion") and 0 <= col(n["ts"]) < ancho_t:
                        cells[col(n["ts"])] = "?"
                else:
                    k = col(n["ts"])
                    if 0 <= k < ancho_t:
                        marca = {"«": "▄", "∴": "∴", "»": "»", "⇪": "⇪", "!": "!", "✓": "✓"}.get(n["tipo"])
                        if marca and (cells[k] in " ─" or marca in "»⇪!✓"):
                            cells[k] = marca
            if it["padre"] and s.inicio and 0 <= ini < ancho_t:
                cells[ini] = "◆"  # aquí lo lanzó su orquestador
            # con alarma el agente pasa al grupo 0, pero puede seguir trabajando
            if it["grupo"] == 1 or (it["alarmas"] and s.fase in ("pensando", "herramienta")
                                    and it["est"] not in ATENCION | {"sin resultado", "turno sin resultado", "terminado"}):
                cells[-1] = SPINNER[int(ahora / TICK_S) % len(SPINNER)]
            numeros = set()  # columnas con el número de un PR, a la derecha de su ⇪ si están libres
            for n in s.nodos:
                if n["tipo"] != "⇪":
                    continue
                k, num = col(n["ts"]), f"#{n['pr']}"
                libres = range(k + 1, k + 1 + len(num))
                if 0 <= k < ancho_t - len(num) and cells[k] == "⇪" and all(cells[j] in (" ", "─") for j in libres):
                    cells[k + 1:k + 1 + len(num)] = num
                    numeros.update(libres)
            if cells[-1] in " ─":
                cells[-1] = "│"  # la regla de «ahora»: el borde derecho de la ventana; el spinner y los marcadores mandan
            col_fam = color_familia(it["fam"]) if it["fam"] else GRUPO_COLOR[it["grupo"]]
            sangria = "  " * min(it["prof"], 3) + ("└ " if it["prof"] else "")
            letra = self.letra_de(it)
            cuenta = self.cuenta_de(it)
            hueco = 3 if self.varias() else 1  # la marca de cuenta va entre el título y el id
            izquierda = ajustar(f"{sangria}{self.icono(it, ahora)} {titulo_de(it)}",
                                etiqueta_w - 8 - hueco - (2 if letra else 0))
            col_et = "7;1" if interactivo and idx == self.sel else col_fam if it["fam"] else "0"
            etiqueta = (c(col_et, izquierda) + (marca_cuenta(cuenta) if cuenta else " " * hueco)
                        + c(col_et, it["sid"][:8]))
            if letra:
                etiqueta = c("7;1;33", letra) + " " + etiqueta
            carril = "".join((c("90", "·") if j in noche else " ") if ch == " " else c("1;32" if j in numeros else colores.get(ch) or col_fam, ch)
                             for j, ch in enumerate(cells))
            rects.append((1, W, len(out), len(out), idx))
            out.append(etiqueta + " " + carril)
        out.append("")
        out.append(c("90", t("car.leyenda")))
        return self._ventana(out, rects, H)

    def dib_turnos(self, it, W, H, ahora):
        """Una línea con el ciclo pensar → actuar → observar y cómo va; debajo, un turno por pedido."""
        s = it["s"]
        fase = {"pensando": "pensar", "herramienta": "actuar"}.get(s.fase, "esperar")
        ultimo = s.nodos[-1] if s.nodos else None
        if fase == "pensar" and ultimo and ultimo["tipo"] in ("$", "⤷") and ultimo["fin"] and ahora - ultimo["fin"] < 3:
            fase = "observar"
        actuar = t("ciclo.actuar")
        if s.fase == "herramienta":
            actuar += f" · {', '.join(sorted(set(s.pendientes.values()) - {None}))} {dur(ahora - s.t_tool)}"
        piezas = []
        for n, txt in (("pensar", t("ciclo.pensar")), ("actuar", actuar), ("observar", t("ciclo.observar"))):
            piezas += [(" → " if piezas else "  ", "90"), (f"[{txt}]" if n == fase else txt, "7;1" if n == fase else "90")]
        if fase == "esperar":
            piezas.append((t("ciclo.fuera", x=est_ui(it["est"])), "1;35"))
        ritmo = sum(1 for t in s.t_tools if ahora - t <= 600) / 10
        piezas.append((t("ciclo.ritmo", x=ritmo), "0"))
        piezas.append((f"LOOP ×{s.loop}: {s.loop_txt}", "1;31") if s.loop else
                      (t("ciclo.sondeo", n=s.sondeo), "33") if s.sondeo else (t("ciclo.sin_loop"), "32"))
        linea, libre = "", W
        for txt, col in piezas:  # lo que no cabe se corta: la línea no puede envolver
            if libre > 0:
                txt = ajustar(txt, min(libre, ancho(txt)))
                linea, libre = linea + c(col, txt), libre - ancho(txt)
        out = [linea, t("ciclo.turnos")]
        # turnos: cada pedido y cuántas vueltas dio hasta terminar
        turnos, actual = [], None
        for n in s.nodos:
            if n["tipo"] == "»":
                actual = {"ts": n["ts"], "texto": n["texto"], "tools": 0, "errores": 0, "fin": n["ts"]}
                turnos.append(actual)
            elif actual and n["tipo"] in ("$", "⤷"):
                actual["tools"] += 1
                actual["errores"] += n["error"]
                actual["fin"] = n["fin"] or ahora
        for turno in turnos[-max(1, H - len(out)):]:
            hora = time.strftime("%H:%M", time.localtime(turno["ts"]))
            linea = (f"  {hora} " + c("1;35", "»") + t("ciclo.vueltas", n=turno["tools"], d=dur(turno["fin"] - turno["ts"]))
                     + (c("31", t("ciclo.fallos", n=turno["errores"])) if turno["errores"] else "") + "  ")
            out.append(linea + c("90", ajustar(turno["texto"], max(10, W - ancho(ANSI.sub("", linea))))))
        return out[:max(1, H)]

    def dib_conversacion(self, it, W, H, ahora):
        """Diagrama de secuencia de la familia: briefs, replies y resultados entre el orquestador y sus workers."""
        raiz = it["fam"] or it["sid"]
        W = max(W, 24)  # en terminales diminutas la pantalla recorta
        por_sid = {x["sid"]: x for x in self.items}
        workers = []
        for ts, padre, hijo, rol, _ in self.filas_padres:
            if padre == raiz and hijo not in workers:
                workers.append(hijo)
        # un reply hecho desde otra terminal queda como "sin-padre": igual es de esta conversación
        msgs = [(ts, raiz, hijo, "reply" if rol == "reply" else f"brief {rol}", "36")
                for ts, padre, hijo, rol, _ in self.filas_padres if padre == raiz or (rol == "reply" and hijo in workers)]
        for w_id in workers:
            x = por_sid.get(w_id)
            if not x:
                continue
            estados = self.estados_runs.get(w_id, [])
            finales = [n for n in x["s"].nodos if n["tipo"] == "✓"]
            for n in finales:
                k = n.get("k", -1)
                est = estados[k] if 0 <= k < len(estados) else "resultado"
                msgs.append((n["ts"], w_id, raiz, t("conv.resultado") if est == "resultado" else est_ui(est), "33" if est == "pregunta" else "31" if est in ("bloqueado", "error") else "32"))
        r = por_sid.get(raiz)
        if r:
            for n in r["s"].nodos:
                if n["tipo"] == "⤷":
                    msgs.append((n["ts"], raiz, "_sub", t("conv.lanza") + n["texto"].split(": ", 1)[-1], "33"))
                    if n["fin"]:
                        msgs.append((n["fin"], "_sub", raiz, t("conv.fallo") if n["error"] else t("conv.entrega"), "31" if n["error"] else "32"))
        if not msgs:
            return [c("90", t("conv.sin"))]
        cols = [raiz] + workers + (["_sub"] if any(m[1] == "_sub" or m[2] == "_sub" for m in msgs) else [])
        maxc = max(2, (W - 4) // 22)
        if len(cols) > maxc:  # quedarse con los workers más recientes
            recientes = sorted(workers, key=lambda w: max((m[0] for m in msgs if w in (m[1], m[2])), default=0))[-(maxc - 2):]
            cols = [raiz] + [w for w in workers if w in recientes] + ["_sub"]
        cw = (W - 2) // len(cols)
        centro = {cid: k * cw + cw // 2 for k, cid in enumerate(cols)}
        nombre = lambda cid: t("conv.subagentes") if cid == "_sub" else ajustar(("◆ " if cid == raiz else "") + (
            titulo_de(por_sid[cid]) if cid in por_sid else cid[:8]), max(8, (W - 2) // len(cols) - 2)).rstrip()
        cab = [" "] * W
        for cid, x in centro.items():
            n = nombre(cid)
            ini = max(0, x - len(n) // 2)
            cab[ini:ini + len(n)] = list(n)
        out = [c("1", "".join(cab).rstrip())]
        vida = [" "] * W
        for x in centro.values():
            vida[x] = "│"
        out.append(c("90", "".join(vida).rstrip()))
        for ts, de, a, texto, color in sorted(msgs, key=lambda m: m[0]):
            if de not in centro or a not in centro:
                continue
            fila = list(vida)
            x1, x2 = centro[de], centro[a]
            lo, hi = min(x1, x2), max(x1, x2)
            for k in range(lo + 1, hi):
                fila[k] = "─"
            fila[x2] = "▶" if x2 > x1 else "◀"
            etiqueta = f" {texto[:max(4, hi - lo - 10)]} {time.strftime('%H:%M', time.localtime(ts))} "
            ini = lo + 1 + max(0, (hi - lo - 1 - len(etiqueta)) // 2)
            for k, ch in enumerate(etiqueta):
                if ini + k < hi:
                    fila[ini + k] = ch
            linea = "".join(fila).rstrip()
            out.append(c("90", linea[:lo]) + c(color, linea[lo:hi + 1]) + c("90", linea[hi + 1:]))
        texto_total = out[:2] + out[2:][-max(1, H - 2):]
        return texto_total

    def bandeja(self):
        """Lo que te necesita, una entrada por asunto, por antigüedad: permiso, pregunta o plan pendiente y workers que preguntan o se bloquean."""
        asuntos = []
        for it in self.items:
            s, nombre = it["s"], f"{it['sid'][:8]} {titulo_de(it)}"
            if it["est"] in ("te pregunta", "plan: espera OK") or it["est"].startswith("te necesita") or pide_permiso(it["est"], s.modo):
                extra = f': "{corto(s.pregunta, 90)}"' if s.pregunta else ""
                asuntos.append(dict(ts=s.t_tool or s.mtime, sid=it["sid"], tecla=t("bn.ver"),
                                    texto=t("bn.est_hace", nombre=nombre, est=est_ui(it["est"]), edad=edad(s.t_tool or s.mtime), extra=extra)))
            elif it["worker"] and it["est"] in ("pregunta", "bloqueado", "error"):
                extra = f': "{corto(it["final"], 90)}"' if it["final"] else ""
                asuntos.append(dict(ts=s.mtime, sid=it["sid"], tecla=t("bn.responder" if self.setup["acciones"] else "bn.ver"),
                                    texto=t("bn.flecha_hace", nombre=nombre, est=est_ui(it["est"]), edad=edad(s.mtime), extra=extra)))
        return sorted(asuntos, key=lambda e: e["ts"])

    def salud(self):
        """Alarmas de salud (no te piden nada, pero conviene mirarlas): loop, colgado, contexto alto, bypass sin guard, sondeo largo."""
        ahora, partes = time.time(), []
        for it in self.items:
            s, sid8 = it["s"], it["sid"][:8]
            for a in it["alarmas"]:
                if a.startswith("LOOP"):
                    partes.append(t("salud.loop", sid=sid8, n=s.loop))
                elif a == "¿colgado?":
                    partes.append(t("salud.colgado", sid=sid8, edad=edad(s.mtime)))
                elif a == "compactar":
                    partes.append(t("salud.contexto", sid=sid8, p=f"{s.frac_ctx:.0%}"))
                elif a == "bypass sin guard":
                    partes.append(t("salud.sin_guard", sid=sid8))
            if s.sondeo and s.t_turno and ahora - s.t_turno > 3600:
                partes.append(t("salud.sondea", sid=sid8, x=dur(ahora - s.t_turno)))
        return " · ".join(partes)

    def saltar(self, k):
        """Tecla k (1-9) o click en la línea k de la bandeja: ir a ese asunto."""
        entradas = self.bandeja()
        if not 1 <= k <= len(entradas):
            return
        self.detalle, self.tab, self.scroll = entradas[k - 1]["sid"], 0, 0

    def dib_bandeja(self, W, y_inicio):
        entradas, sal = self.bandeja(), self.salud()
        out = []
        if entradas:
            out.append(c("1;33", t("bn.titulo", n=len(entradas)) + t("bn.antigua", x=edad(entradas[0]["ts"]))))
            for k, e in enumerate(entradas[:5], 1):
                pista = e["tecla"]
                self.zonas.append((1, W, y_inicio + len(out), str(k)))
                out.append(c("1;33", f" {k} ") + " " + ajustar(e["texto"], max(10, W - 7 - ancho(pista))) + "  " + c("90", pista))
            if len(entradas) > 5:
                out.append(c("90", t("bn.mas", n=len(entradas) - 5)))
        if sal:
            out.append(c("90", ajustar(t("bn.salud") + sal, W)))
        return out

    def dib_cuerpo(self, its, W, H, interactivo, ahora):
        """La vista actual (o el detalle), sin cabecera, bandeja ni barra."""
        vista = VISTAS[self.vista]
        if self.detalle:
            if interactivo and W >= LATERAL_MIN_W:
                return self.con_lateral(its, W, H - 2, ahora)
            return self.dib_detalle(W, H - 2, ahora)
        if vista == "tarjetas":
            dib = self.dib_familias if self.agrupar else self.dib_grupos if self.agrupar_por else self.dib_grilla
            plegadas = set() if self.agrupar or self.agrupar_por else {it["sid"] for it in its if self.plegada(it, ahora)}
            its = [it for it in its if it["sid"] not in plegadas]
            if self.rapida:
                panel = self.dib_rapida(W, max(4, min(H // 2, H - self._alto() - 5)), ahora)
                return self.con_plegadas(dib(its, W, H - len(panel) - 1, interactivo, ahora), len(plegadas), W) + [c("90", "─" * W)] + panel
            if not self.dividida:
                return self.con_plegadas(dib(its, W, H, interactivo, ahora), len(plegadas), W)
            cuerpo = self.con_plegadas(dib(its, W, max(self._alto() + 2, int(H * 0.62)), interactivo, ahora), len(plegadas), W)
            feed_h = H - len(cuerpo) - 4
            return cuerpo + [c("90", "─" * W)] + self.dib_actividad(its, W, max(1, feed_h))
        if vista == "mapa":
            return self.dib_mapa(its, W, H, interactivo, ahora)
        if vista == "carriles":
            return self.dib_carriles(its, W, H, interactivo, ahora)
        if vista == "prs":
            return self.dib_prs(its, W, H, interactivo)
        if vista == "actividad":
            return self.dib_actividad(its, W, H - 4)
        if vista == "cuentas":
            return self.dib_cuentas(W, H - 4)
        if vista == "avisos":
            return self.dib_avisos(W, H - 4, interactivo)
        if self._arbol is None:
            try:
                self._arbol = render(24, self.seg)[0].splitlines()
            except Exception as error:  # lee por su cuenta: un archivo raro tampoco tumba el panel
                self._arbol = [c("31", t("arbol.ilegible", tipo=type(error).__name__, error=error))]
        return self._arbol[: H - 3]

    def orden_de_tarjetas(self, its, ahora):
        """El orden en que la grilla (o el agrupado) pondría estas tarjetas: la dibuja de verdad, en pequeño, y deja intacto lo que el dibujo toca."""
        plegadas = set() if self.agrupar or self.agrupar_por else {it["sid"] for it in its if self.plegada(it, ahora) and it["sid"] != self.detalle}
        its = [it for it in its if it["sid"] not in plegadas]
        dib = self.dib_familias if self.agrupar else self.dib_grupos if self.agrupar_por else self.dib_grilla
        guardado = (self.orden, self._cols, list(self.rects), self._filas, list(self.zonas), self.sel, self.sel_sid)  # el dibujo agrega a rects y zonas
        try:
            dib(its, LATERAL_MIN_W, CARD_H_MINI + 4, False, ahora)
            return self.orden
        finally:
            self.orden, self._cols, self.rects, self._filas, self.zonas, self.sel, self.sel_sid = guardado

    def con_lateral(self, its, W, H, ahora):
        """El detalle con las tarjetas compactas en una columna a su derecha, en el orden de la grilla; click en una abre ese agente."""
        ancho_d = W - LATERAL_W - 1
        detalle = self.dib_detalle(ancho_d, H, ahora)
        if not self.detalle:  # el agente salió de la ventana
            return detalle
        self.lateral = self.orden_de_tarjetas(its, ahora)  # propio: la vista de fondo (avisos, PRs) conserva su orden y su selección
        abierto = next((i for i, it in enumerate(self.lateral) if it["sid"] == self.detalle), None)
        cabe = max(1, (H - 1) // CARD_H_MINI)
        if abierto is not None:
            self._lateral0 = max(min(self._lateral0, abierto), abierto - cabe + 1)
        self._lateral0 = max(0, min(self._lateral0, len(self.lateral) - cabe))
        desde = self._lateral0
        bloque = self.lateral[desde:desde + cabe]
        lado = []
        for k, it in enumerate(bloque):
            y0 = self._y0 + k * CARD_H_MINI
            self.rects.append((ancho_d + 2, W, y0, y0 + CARD_H_MINI - 1, desde + k))
            lado += self.card(it, LATERAL_W, self.sel if it["sid"] == self.detalle else -1, True, ahora, compacta=True)  # resalta al abierto
        if len(bloque) < len(self.lateral):
            lado.append(c("90", t("lat.rango", a=desde + 1, b=desde + len(bloque), n=len(self.lateral))))
        out = []
        for k in range(max(len(detalle), len(lado))):
            izq, der = detalle[k] if k < len(detalle) else "", lado[k] if k < len(lado) else ""
            out.append(izq + " " * (ancho_d + 1 - ancho(ANSI.sub("", izq))) + der if der else izq)
        return out

    def plegada(self, it, ahora):
        """Una terminada hace rato, sin fijar ni elegida, se pliega en la línea «… N terminadas» de la grilla."""
        return (not self.ver_todas and estado_visual(it, ahora) == "terminada" and ahora - it["s"].mtime > it["s"].umbral("terminada_pliega_s")
                and it["sid"] not in self.fijadas and it["sid"] != self.sel_sid)

    def con_plegadas(self, cuerpo, n, W):
        """La línea de las terminadas plegadas (clickeable) tras las tarjetas; las demás no se mueven."""
        if not n:
            return cuerpo
        self.zonas.append((1, W, self._y0 + len(cuerpo), "+"))
        return cuerpo + [c("90", t("plegadas.masn" if n > 1 else "plegadas.mas1", n=n))]

    def hay_cambio(self, lineas):
        """Si el cuadro es el mismo que el último pintado no hay nada que repintar."""
        if lineas == self._cuadro:
            return False
        self._cuadro = lineas
        return True

    def brief_de(self, it):
        """El brief original de un worker de un delegador: su primer pedido, no un reply posterior (sale de su transcript); None si no lo es o no hay."""
        if not it["worker"] or "maquina" in it:
            return None
        return it["s"].primer.strip() or None

    def dib_rapida(self, W, H, ahora):
        """El panel de Espacio: la pregunta (con opciones numeradas) o el resultado, los PR y lo que se puede hacer."""
        it = self.elegida()
        if not it:
            return [c("1;36", t("rap.titulo")), c("90", t("rap.elige"))]
        s, (glifo, col) = it["s"], glifo_de(it, ahora)
        desde = self.espera_de(it)
        cuanto = t("tarj.esperando", x=dur(ahora - desde)) if desde else t("tarj.hace", x=edad(s.mtime))
        out = [c("1;36", t("rap.titulo")) + c("90", f" · {tipo_ui(it['tipo'])} · {it['sid'][:8]}" + (f" · {it['cuenta']}" if self.varias() else "")),
               c(col, glifo) + " " + c("1", ajustar(titulo_de(it), W - 2).rstrip()),
               c("90", f"{est_ui(it['est'])} · {cuanto}")]
        cuerpo, opciones = self.pregunta_y_opciones(it)
        if cuerpo is not None:
            out += [c("1;33", t("rap.pregunta"))] + [ajustar(l, W) for l in envolver(cuerpo, W - 2)[:max(2, H // 3)]]
            out += [c("1;33", f"  {n}  ") + ajustar(o, W - 5) for n, o in enumerate(opciones, 1)]
        else:
            resultado = it["final"] or s.texto_entero or s.texto
            out += [c("1;32" if it["final"] else "1", t("rap.resultado") if it["final"] else t("rap.ultimo"))]
            out += [ajustar(l, W) for l in envolver(resultado or "—", W - 2)[:max(2, H // 3)]]
        if s.prs:
            out += [c("1;32", "PR #{} {}".format(n, s.pr_repo.get(n, "")).rstrip()) + c("90", f" · {pr_ui(self.estado_de_pr(it, n)) or t('rap.sin_estado')}") for n in s.prs[-3:]]
        if self.resumenes.texto(it["sid"]):
            out += [c("36", "≈ " + self.resumenes.texto(it["sid"]))]
        activas = self.setup["acciones"]
        acciones = ([t("rap.resp_n", n=len(opciones)) if len(opciones) > 1 else t("rap.resp1")] if activas and opciones and it["worker"] else []) \
            + ([t("rap.escribir"), t("rap.xx")] if activas and it["worker"] else []) + ([t("rap.brief")] if activas and self.brief_de(it) else []) \
            + [t("rap.resume")] + ([t("rap.pr")] if s.prs else []) + [t("rap.otra"), t("rap.cierra")]
        return out[:max(3, H - 1)] + [c("90", " · ".join(acciones))]

    def ayuda_visible(self):
        filas = [(t(k), t(d)) for k, d in AYUDA]
        if self.setup["delegador"] and self.setup["acciones"]:
            return filas
        return [("c", t("ay.d14b")) if k == "ay.k14" else fila for (k, _), fila in zip(AYUDA, filas)]

    def pantalla(self, W, H, interactivo=True):
        if interactivo and VISTAS[self.vista] == "carriles" and self.tomar_zoom_guardado():
            self.recolectar()
        ahora = time.time()
        its = self.visibles()
        self.rects, self.zonas = [], []
        H_total = H
        if interactivo:  # las vistas reservan 1 fila de barra: descontar las filas extra y el aviso
            H -= len(self.filas_pie(W)) - 1 + (1 if self.aviso else 0)
        cuentas = self.lineas_cuentas(W, H)
        caidas = self.lineas_maquinas(W)
        H -= len(cuentas) + len(caidas)
        bandeja = []
        if not self.detalle and not self.ayuda and VISTAS[self.vista] in NAVEGABLES:
            bandeja = self.dib_bandeja(W, 3 + len(cuentas) + len(caidas))
            H -= len(bandeja)
        self._y0 = 3 + len(cuentas) + len(caidas) + len(bandeja)  # las tarjetas empiezan después de cabecera, uso, cuentas, máquinas caídas y bandeja
        # compacto solo cuando caben menos de 4 tarjetas normales, salvo que ya hayas usado z
        if interactivo and not self.z_usado and not self.detalle and VISTAS[self.vista] == "tarjetas":
            alto = max(CARD_H + 2, int(H * 0.62)) if self.dividida else H
            self.compacto = max(1, W // CARD_MIN_W) * max(0, (alto - 4) // CARD_H) < 4
        if self.ayuda:
            cuerpo = [c("1", t("ayuda.titulo"))] + [c("1;36", f"  {tecla:15}") + ajustar(d, max(10, W - 17)).rstrip() for tecla, d in self.ayuda_visible()]
        else:
            cuerpo = self.dib_cuerpo(its, W, H, interactivo, ahora)
        if self.salto is not None and not self.ayuda and not self.detalle and VISTAS[self.vista] in SALTABLES:
            if not self.etiquetas:  # se fijan al abrir el modo: cada letra sigue a su agente aunque cambie el orden
                self.etiquetas = {letra: self.orden[i]["sid"] for letra, (*_, i) in zip(LETRAS, self.rects)}
            cuerpo = self.dib_cuerpo(its, W, H, interactivo, ahora)  # segunda pasada, ya con las letras
        lineas = [self.cabecera(its, W), self.linea_uso(W)] + cuentas + caidas + bandeja + cuerpo
        def acotar(visibles):  # una tarjeta cortada por el pie no puede dejar su zona de click sobre los botones
            self.rects = [(x0, x1, y0, min(y1, visibles), i) for x0, x1, y0, y1, i in self.rects if y0 <= visibles]
        if interactivo and self.prompt:
            abajo = ([c("1;33", ajustar(self.aviso, W))] if self.aviso else []) + self.dib_prompt(W)
            abajo = abajo[-H_total:]
            lineas = lineas[: H_total - len(abajo)]
            acotar(len(lineas))
            lineas += [""] * (H_total - len(abajo) - len(lineas)) + abajo
        elif interactivo:
            filas = self.filas_pie(W)
            lineas = lineas[: H_total - len(filas) - (1 if self.aviso else 0)]
            acotar(len(lineas))
            if self.aviso:
                lineas.append(c("1;33", ajustar(self.aviso, W)))
            for fila in filas:
                lineas.append(self.pie(fila, len(lineas) + 1))
        return [recortar(l, W) for l in lineas]

    def vertical(self, paso):
        """Adónde llevan ↑ (-1) y ↓ (+1). En familias las filas no miden lo mismo: misma columna de la de al lado."""
        if not (VISTAS[self.vista] == "tarjetas" and (self.agrupar or self.agrupar_por) and self._filas):
            return self.sel + paso * self._cols
        n = next((n for n, f in enumerate(self._filas) if self.sel in f), 0)
        destino = self._filas[max(0, min(len(self._filas) - 1, n + paso))]
        return destino[max(0, min(self.sel - self._filas[n][0], len(destino) - 1))]

    def seguir_sel(self, orden):
        """La selección es de un agente, no de una posición: si el orden cambió, sel va con él."""
        self.sel = max(0, min(self.sel, len(orden) - 1))
        if self.sel_sid and not (orden and orden[self.sel]["sid"] == self.sel_sid):
            i = next((i for i, it in enumerate(orden) if it["sid"] == self.sel_sid), None)
            if i is None:
                self.sel_sid = None  # ya no está a la vista: no pasa a ser otro sin que lo elijas
            else:
                self.sel = i

    def elegir(self, i):
        """Mover la selección a la posición i: queda fijada al agente que hay ahí."""
        self.sel = i
        if VISTAS[self.vista] in NAVEGABLES and 0 <= i < len(self.orden):
            self.sel_sid = self.orden[i]["sid"]

    def fijada(self):
        """Sobre quién actúan r y x: el abierto en detalle o el que elegiste; nunca «el de la posición N»."""
        if not self.detalle and VISTAS[self.vista] not in NAVEGABLES:
            return None
        return next((x for x in self.items if x["sid"] == (self.detalle or self.sel_sid)), None)

    def preguntar(self, texto, seguir, fd=None):
        """Abre una línea de edición; el bucle sigue corriendo y seguir(respuesta) se llama con Enter."""
        if fd is not None:
            termios.tcflush(fd, termios.TCIFLUSH)  # lo tecleado antes de la pregunta no cuenta como respuesta
        self.prompt = [texto, "", seguir]

    def teclear(self, k):
        if k.startswith("\x1b[M"):  # click X10: sus coordenadas no son texto
            return
        for ch in TECLA_ESPECIAL.sub("", k):
            texto, escrito, seguir = self.prompt
            if ch == "\x1b":
                self.prompt, self.aviso = None, t("cancelado")
            elif ch in "\r\n":
                self.prompt, self.aviso = None, ""
                seguir(escrito.strip())
            else:
                if ch in "\x7f\b":
                    self.prompt[1] = escrito[:-1]
                elif ch.isprintable():
                    self.prompt[1] = escrito + ch
                continue
            return  # lo que venga detrás en la misma lectura (algo pegado) se descarta

    def dib_prompt(self, W):
        """La pregunta, con lo escrito en la última fila (si no cabe, se ve el final)."""
        texto, escrito, _ = self.prompt
        filas = envolver(texto.rstrip(), W)
        ultima = f"{filas.pop()} {escrito}█"
        if ancho(ultima) > W:
            ultima = ultima[-max(1, W - 1):]
            while ancho(ultima) > max(1, W - 1):
                ultima = ultima[1:]
            ultima = "…" + ultima
        return [c("1", f) for f in filas] + [c("1;36", ultima)]

    def lanzar_reply(self, it, msg):
        sid = it["sid"]
        if "maquina" in it:
            return self.lanzar_ssh(it, ["jaiv", "responder", sid, msg], self.replies, "reply")
        args = args_reply(self.setup["responder"], sid, it["dir"] or str(HOME), msg)
        try:
            proc, log = lanzar_respuesta(args, sid, it["padre"])
        except OSError as error:
            self.aviso = t("a.no_lanzar", x=args[0], error=error)
            return
        self.replies[sid] = (proc, log)
        self.aviso = t("a.reply_lanzado", sid=sid[:8], log=log)

    def lanzar_ssh(self, it, remoto, tabla, que):
        """r y x sobre un worker de otra máquina: el mismo ssh de siempre con `jaiv responder|detener`, en segundo plano."""
        sid = it["sid"]
        if sid in tabla:  # el anterior sigue sin revisar: ni se pisa su proceso ni se trunca su log
            self.aviso = t("a.ya_hay", que=t("accion." + que), sid=sid[:8])
            return
        x = next((x for x in self.setup["maquinas"] if x["nombre"] == it["maquina"]), None)
        if not x:
            self.aviso = t("a.maquina_ya_no", x=it["maquina"])
            return
        log = ESTADO / f"ssh-{que}-{sid}.log"
        try:
            asegurar_estado()
            with abrir_estado(log) as salida:
                tabla[sid] = (subprocess.Popen(ssh_args(x["ssh"], remoto), stdin=subprocess.DEVNULL, stdout=salida,
                                               stderr=subprocess.STDOUT, start_new_session=True), log)
        except OSError as error:
            self.aviso = t("a.no_ssh", x=error.strerror or error)
            return
        self.aviso = t("a.enviado", m=it["maquina"], que=t("accion." + que), sid=sid[:8], log=log)

    def revisar_replies(self):
        for sid, (proc, log) in list(self.replies.items()):
            rc = proc.poll()
            if rc is None:
                continue
            del self.replies[sid]
            if rc:
                self.aviso = t("a.reply_fallo", sid=sid[:8], rc=rc, log=log)
            self.refrescar_maquina(sid)
        for sid, (proc, log) in list(self.detenciones.items()):
            rc = proc.poll()
            if rc is None:
                continue
            del self.detenciones[sid]
            try:
                dicho = limpio(next((ln for ln in reversed(log.read_text(errors="replace").splitlines()) if ln.strip()), ""), 200)
            except OSError:
                dicho = ""
            self.aviso = dicho or t("a.ssh_salio", rc=rc, log=log)
            self.refrescar_maquina(sid)

    def refrescar_maquina(self, sid):
        """Tras actuar sobre un worker de otra máquina, que su estado se lea ya y no en el próximo ciclo."""
        self.maquinas.refrescar(self._por_sid.get(sid, {}).get("maquina"))

    def elegida(self):
        if self.detalle:
            return next((x for x in self.items if x["sid"] == self.detalle), None)
        if VISTAS[self.vista] not in NAVEGABLES or not self.orden:
            return None
        return self.orden[min(self.sel, len(self.orden) - 1)]

    def en(self, x, y):
        return next((i for x0, x1, y0, y1, i in self.rects if x0 <= x <= x1 and y0 <= y <= y1), None)


