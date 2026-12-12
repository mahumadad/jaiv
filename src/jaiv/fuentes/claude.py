# jaiv:solo-fuente
# Seguidor: el estado vivo de un transcript de Claude Code
import collections, json, re, time
from dataclasses import replace
from pathlib import Path
from jaiv.textos import t
from jaiv.eventos import CONFIANZA, Evento, Relacion, id_evento
from jaiv.fuentes.base import RefSesion
from jaiv.identidad import filas_registro, proyectos
from jaiv.transcripts import BG_MAX_S, BG_QUIETO_S, corto, resumen_herramienta, texto_crudo, texto_usuario
from jaiv.comun import (
    BG_LANZADA, CACHE_MIN_USOS, DENEGADO, DESPIERTAN, EDITA, ESPERA_HUMANA_MAX_S, ESPERA_LARGA, FRICCION_DENEGADO,
    MODOS_QUE_PREGUNTAN, PERMISO_MIN_S, RUIDO, SONDEO_S, TOK_FRANJA_S, VENTANAS, VENTANAS_CONFIG, VENTANA_DEFECTO,
    VENTANA_GRANDE, anota_ventana, ts_epoch, umbral, ventana_mayor, ventanas_vistas,
)
# jaiv:fin
CATEGORIAS = {"Read": "read", "Glob": "read", "Grep": "read", "Bash": "shell", "WebFetch": "web", "WebSearch": "web",
              "Agent": "agent", "Task": "agent"}
EVENTOS_MAX = 2000  # eventos sin drenar por seguidor: al pasarlo se suelta el más viejo y se cuenta en eventos_perdidos
# Líneas que no pueden aportar un evento (el almacén las salta sin parsear su cuerpo): las de tipo propio de Claude Code que no son
# user, assistant, system ni session-owner (empiezan por {"type": "x"), y las attachment, que llevan "attachment" como tercera clave.
SIN_EVENTOS = re.compile(rb'\{\s*"type"\s*:\s*"(?!(?:user|assistant|system|session-owner)")|'
                         rb'\{"parentUuid":(?:null|"[^"]*"),"isSidechain":(?:true|false),"attachment":')
ESTADOS_WORKER = ("terminado", "pregunta", "bloqueado")  # lo único que de un StructuredOutput llega a un evento


def categoria_de(herramienta):
    return "edit" if herramienta in EDITA else CATEGORIAS.get(herramienta, "other")


class Seguidor:
    """Lee un transcript de forma incremental (solo lo nuevo en cada vuelta) y deduce su fase."""
    proveedor = "anthropic"
    prefiltrar = False        # el almacén lo activa al indexar: no parsea las SIN_EVENTOS (de ellas el panel saca el título, el costo, etc.)
    eventos_max = EVENTOS_MAX  # el almacén lo sube al indexar, porque drena cada tramo de bytes

    def __init__(self, ruta):
        self.ruta, self.offset, self.resto = ruta, 0, b""
        self.cuenta, self.modelo, self.cwd, self.entry, self.rama = None, "?", "", "", ""
        self.version = ""  # la de Claude Code que escribió el transcript
        self.cwd_inicial = ""  # donde empezó la sesión: de ahí sale su proyecto, aunque luego baje a una subcarpeta
        self.input, self.texto, self.ultima, self.titulo = "", "", "", ""
        self.n_tools, self.racha, self.prev, self.loop_txt = 0, 0, None, ""
        self.pendientes = {}  # tool_use_id → nombre de la herramienta sin resultado aún
        self.pend_cmd = {}    # tool_use_id → comando de Bash pendiente
        self.fase = "vacía"   # vacía | pensando | herramienta | fin | interrumpida | api_error | error_final
        self.mtime = 0.0
        self.ctx, self.out, self.compactaciones = 0, 0, 0
        self.tok = {"in": 0, "cr": 0, "cc": 0, "out": 0}     # tokens de la sesión entera (message.usage): entrada, caché leída, caché escrita, salida
        self._uuids = set()                                  # hash de los uuid ya leídos: una entrada repetida no cuenta dos veces
        self._tok_msg = (None, (0, 0, 0, 0))                 # id de la respuesta en curso y lo ya contado de ella
        self.tok_franja = collections.Counter()              # franja de TOK_FRANJA_S → tokens
        self.api_reintentos, self.api_fallos = 0, 0          # system.api_error (se reintenta) y assistant.isApiErrorMessage (el turno murió)
        self.ctx_fin = collections.deque(maxlen=6)           # el contexto al final de cada turno: de ahí sale cuánto crece por turno
        self.t_fin, self.espera_humana, self.n_esperas = 0.0, 0.0, 0  # fin del último turno; segundos acumulados esperando un pedido tuyo
        self.modo, self.effort, self.costo, self.inicio = "", "", None, 0.0
        self.nacio = 0.0  # la primera hora del transcript; inicio puede cambiar con cost-state y esto no
        self.mas, self.menos, self.prs = 0, 0, []
        self.t_turno, self.t_tool, self.accion = 0.0, 0.0, ""
        self.pregunta = ""                                   # texto de un AskUserQuestion pendiente
        self.texto_entero = ""                               # último mensaje sin cortar: lo que te está pidiendo
        self.archivos = collections.OrderedDict()            # archivos editados → veces
        self.fallos = collections.deque(maxlen=8)            # (ts, herramienta) con is_error
        self.n_fallos = 0                                    # todos, no solo los que caben en la cola
        self.t_tools = collections.deque(maxlen=400)         # timestamps de llamadas (sparkline)
        self.recientes = collections.deque(maxlen=5)         # nombres de las últimas herramientas
        self.nodos = collections.deque(maxlen=200)           # grafo: dicts {ts, tipo, texto, id, fin, error}
        self.prompts = collections.deque(maxlen=20)          # (ts, texto completo) de cada pedido
        self.razon = collections.deque(maxlen=30)            # (ts, texto) del razonamiento visible
        self.razon_oculta = 0                                # bloques de razonamiento sin texto (solo firma)
        self.n_finales = 0                                   # respuestas finales (StructuredOutput) vistas
        self.primer = ""                                     # primer pedido sin recortar (para el título)
        self.bg = {}                                         # id de tarea en segundo plano → cuándo se lanzó
        self.pr_repo = {}                                    # número de PR → repo
        self.pr_url, self.pr_ts = {}, {}                     # número de PR → URL y cuándo se abrió
        self.pend_info = {}                                  # tool_use_id → (nombre, input, ts) en curso
        self.ult_info = None                                 # (nombre, input, ts) de la última herramienta
        self._por_id = {}
        self.vivo = False                                    # tiene un proceso vivo (<config>/sessions/<pid>.json): lo fija recolectar
        self.cuenta_u = None                                 # la cuenta de la sesión (sin «?»): de ella salen sus umbrales
        self.ctx_hist = collections.deque()                  # (ts, contexto) de cada respuesta de la ventana, desde la última compactación
        self.comp = collections.Counter()                    # bytes desde la última compactación: herramientas, lecturas, prompts, respuestas
        self.n_usos, self.compact_ts = 0, []                 # respuestas con usage; cuándo se compactó
        self.t_trabajo, self.t_pregunta, self.t_permiso, self._esp_turno, self._turno_contado, self._esp_fin = 0.0, 0.0, 0.0, 0.0, 0.0, 0.0
        self.n_preguntas, self.n_denegados, self.fallos_tool = 0, 0, collections.Counter()
        self._por_entregar = {}   # event_id → Evento aún sin drenar; una respuesta que sigue creciendo reemplaza a la anterior
        self.eventos_perdidos = 0  # los que el tope (EVENTOS_MAX) soltó sin que nadie los drenara
        self._linea, self._uid = 0, ""  # dónde empieza la línea que se lee y cómo se llama su entrada en los eventos (uuid u offset)
        self._iniciada = False    # ya emitió session_start
        self._final_ids = set()   # tool_use_id de StructuredOutput: su resultado no es un tool_result

    def umbral(self, nombre):
        return umbral(nombre, self.cuenta_u)

    def actualizar(self, mapa, tope=None):
        """Lee lo nuevo del transcript; con `tope`, a lo más esos bytes (el almacén indexa por tramos para drenar entre uno y otro)."""
        try:
            st = self.ruta.stat()
        except OSError:
            return
        if st.st_size < self.offset:  # reescrito: empezar de cero
            self.__init__(self.ruta)
        self.mtime = st.st_mtime
        if st.st_size == self.offset:
            return
        with self.ruta.open("rb") as fh:
            fh.seek(self.offset)
            datos = self.resto + fh.read(tope)
            self.offset = fh.tell()
        lineas = datos.split(b"\n")
        self.resto = lineas.pop()
        pos = self.offset - len(datos)  # dónde empieza la primera línea completa
        for ln in lineas:
            self._linea, pos = pos, pos + len(ln) + 1
            if self.prefiltrar and SIN_EVENTOS.match(ln):
                continue
            try:
                self._entrada(json.loads(ln), mapa)
            except (ValueError, AttributeError, TypeError):
                continue

    def retomar(self, offset):
        """Sigue leyendo desde `offset` (el comienzo de una línea) sin haber leído lo anterior: la sesión ya se anunció, no se repite session_start."""
        self.offset, self._iniciada = offset, True

    def _nodo(self, ts, tipo, texto, tid=None, espera=False):
        n = {"ts": ts or self.mtime, "tipo": tipo, "texto": texto, "id": tid, "fin": None, "error": False, "espera": espera}
        self.nodos.append(n)
        if tid:
            self._por_id[tid] = n
            if len(self._por_id) > 400:
                self._por_id.pop(next(iter(self._por_id)))
        return n

    def _emite(self, tipo, ts, bloque="", **campos):
        """Anota un evento de la entrada que se lee. La clave natural es su uuid (o su posición en el archivo si no lo trae) y el
        bloque dentro de ella; nunca lleva texto: solo nombres, ids, contadores y estados."""
        eid = id_evento(self.proveedor, self.ruta.stem, self._uid, tipo, bloque)
        self._guarda(eid, Evento(eid, ts or self.mtime, self.proveedor, None, self.ruta.stem, tipo, **campos))

    def _guarda(self, eid, evento):
        self._por_entregar[eid] = evento
        if len(self._por_entregar) > self.eventos_max:
            del self._por_entregar[next(iter(self._por_entregar))]
            self.eventos_perdidos += 1

    def _respuesta(self, ts, msg, contadores):
        """Una respuesta llega en varias líneas con el mismo message.id: queda un response con los contadores mayores."""
        eid = id_evento(self.proveedor, self.ruta.stem, msg.get("id") or self._uid, "response")
        antes = self._por_entregar.get(eid)
        n = tuple(max(a, b or 0) for a, b in zip(contadores, (antes.tok_in, antes.tok_cache_read, antes.tok_cache_write, antes.tok_out))) \
            if antes else contadores
        modelo = msg.get("model")
        self._guarda(eid, Evento(eid, antes.ts if antes else ts or self.mtime, self.proveedor, None, self.ruta.stem, "response",
                                 model=modelo if isinstance(modelo, str) and not modelo.startswith("<") else None,
                                 tok_in=n[0], tok_cache_read=n[1], tok_cache_write=n[2], tok_out=n[3], ctx=sum(n[:3])))

    def drenar_eventos(self):
        """Los eventos desde la última vez, en orden, con la cuenta que el panel fijó a esta sesión; la lista queda vacía.
        Contrato para el almacén: un mismo event_id puede volver en un drenado posterior con contadores mayores (una respuesta
        sigue creciendo), así que debe guardarlo con UPSERT tomando el máximo de cada contador, no con INSERT OR IGNORE."""
        cuenta = self.cuenta_u or None
        eventos = [replace(e, account=cuenta) for e in self._por_entregar.values()]
        self._por_entregar.clear()
        return eventos

    def devolver_eventos(self, eventos):
        """Lo que el almacén no pudo guardar vuelve a la cola, delante de lo que haya llegado entre tanto (que, de un mismo evento, manda)."""
        self._por_entregar = {e.event_id: e for e in eventos} | self._por_entregar

    @property
    def eventos(self):
        return [(n["ts"], n["tipo"], n["texto"]) for n in self.nodos]

    def _entrada(self, e, mapa):
        uid = e.get("uuid")
        if isinstance(uid, str):  # al retomar una sesión Claude Code vuelve a escribir su historia con los mismos uuid
            if hash(uid) in self._uuids:
                return
            self._uuids.add(hash(uid))
        self._uid = uid if isinstance(uid, str) else f"@{self._linea}"
        tipo_e = e.get("type")
        ts = ts_epoch(e.get("timestamp"))
        if ts and not self.inicio:
            self.inicio = ts
        if ts and not self.nacio:
            self.nacio = ts
        if tipo_e == "session-owner":
            self.cuenta = mapa.get(e.get("accountUuid"))
        elif tipo_e == "ai-title":
            self.titulo = e.get("aiTitle") or self.titulo
        elif tipo_e == "permission-mode":
            self.modo = e.get("permissionMode") or self.modo
        elif tipo_e == "cost-state":
            self.costo = e.get("totalCostUSD", self.costo)
            self.mas, self.menos = e.get("totalLinesAdded") or 0, e.get("totalLinesRemoved") or 0
            if e.get("startTime"):
                self.inicio = e["startTime"] / 1000
        elif tipo_e == "pr-link":
            if e.get("prNumber") and e["prNumber"] not in self.prs:
                self.prs.append(e["prNumber"])
                self.pr_repo[e["prNumber"]] = (e.get("prRepository") or "").split("/")[-1]
                self.pr_url[e["prNumber"]] = e.get("prUrl") or ""
                self.pr_ts[e["prNumber"]] = ts or self.mtime
                self._nodo(ts, "⇪", t("nodo.pr", n=e["prNumber"]))["pr"] = e["prNumber"]
        elif tipo_e == "system":
            sub = e.get("subtype")
            if sub == "api_error":
                self.api_reintentos += 1
                self.fase = "api_error"
                self._emite("api_error", ts, status="error")
                self._nodo(ts, "!", t("est.api"))
            elif sub == "compact_boundary":
                self.compactaciones += 1
                self._emite("compaction", ts)
                self.compact_ts.append(ts or self.mtime)
                self.ctx_fin.clear()  # el contexto vuelve a empezar: el ritmo de antes ya no sirve
                self.ctx_hist.clear()
                self.comp.clear()
                meta = e.get("compactMetadata") if isinstance(e.get("compactMetadata"), dict) else {}
                if meta.get("trigger") == "auto" and isinstance(meta.get("preTokens"), int):
                    anota_ventana(self.modelo, meta["preTokens"])
                self._nodo(ts, "~", t("nodo.compacto"))
            elif sub == "turn_duration" and not self.pendientes and self.fase not in ("vacía", "error_final"):
                self._cierra_turno(ts)
        elif tipo_e == "attachment":  # a mitad de turno el fin de una tarea no llega como "user", sino por aquí
            self._terminadas((e.get("attachment") or {}).get("prompt"))
        elif tipo_e == "queue-operation":
            self._terminadas(e.get("content"))
        if tipo_e not in ("user", "assistant"):
            return
        if not self._iniciada:
            self._iniciada = True
            self._emite("session_start", ts)
        self.cwd = e.get("cwd") or self.cwd
        self.cwd_inicial = self.cwd_inicial or self.cwd
        self.entry = e.get("entrypoint") or self.entry
        self.version = e.get("version") or self.version
        self.rama = e.get("gitBranch") or self.rama
        self.modo = e.get("permissionMode") or self.modo
        msg = e.get("message") or {}
        content = msg.get("content")
        if tipo_e == "user":
            self._terminadas(content)
            if isinstance(content, list) and any(isinstance(b, dict) and b.get("type") == "tool_result" for b in content):
                ids = set()
                for i, b in enumerate(content):
                    if isinstance(b, dict) and b.get("type") == "tool_result":
                        ids.add(b.get("tool_use_id"))
                        info = self.pend_info.get(b.get("tool_use_id"))
                        # solo el resultado de lo que se lanzó en segundo plano: la frase citada en otro lado no es una tarea
                        lanzada = info and info[1].get("run_in_background") and BG_LANZADA.match(texto_crudo([b]))
                        if lanzada:
                            self.bg[lanzada[1]] = ts or time.time()
                        crudo = texto_crudo([b])
                        if crudo:
                            self.comp["lecturas" if info and info[0] == "Read" else "herramientas"] += len(crudo.encode())
                        if info and ts:
                            self._espera_de(info, ts)
                        n = self._por_id.get(b.get("tool_use_id"))
                        if b.get("tool_use_id") not in self._final_ids:
                            estado = "denied" if b.get("is_error") and DENEGADO.search(crudo) else "error" if b.get("is_error") else "ok"
                            self._emite("tool_result", ts, i, tool=info[0] if info else None, call_id=b.get("tool_use_id"), status=estado,
                                        dur_ms=int((ts - n["t0"]) * 1000) if ts and n and n.get("t0") and ts >= n["t0"] else None,
                                        category=categoria_de(info[0]) if info else None)
                        if n:
                            n["fin"], n["error"] = ts or time.time(), bool(b.get("is_error"))
                            n["medido"] = bool(ts and n.get("t0"))
                            n["salida"] = hash(texto_crudo([b]))  # si lo que responde cambia, el comando avanza
                            if n["medido"] and ts - n["t0"] > SONDEO_S:
                                n["lento"] = n["comando"]
                            if n["error"]:
                                self.fallos.append((n["fin"], n["texto"]))
                                self.n_fallos += 1
                                if DENEGADO.search(crudo):
                                    self.n_denegados += 1
                                else:
                                    self.fallos_tool[info[0] if info else "?"] += 1
                if ids & self.pendientes.keys():  # el resultado de StructuredOutput no reabre una sesión cerrada
                    for i in ids:
                        if self.pendientes.pop(i, None) == "AskUserQuestion":
                            self.pregunta = ""
                        self.pend_info.pop(i, None)
                        self.pend_cmd.pop(i, None)
                    self.fase = "herramienta" if self.pendientes else "pensando"
                return
            txt = texto_usuario(content)
            if not txt:
                if self.fase in ("fin", "interrumpida", "error_final") and not e.get("isMeta") \
                        and texto_crudo(content).lstrip().startswith(DESPIERTAN):
                    self.fase, self.t_turno, self.t_fin = "pensando", ts or time.time(), 0.0  # se despertó solo: nadie lo hizo esperar
                    self._esp_turno = 0.0
                return
            if e.get("isCompactSummary"):  # el resumen que deja una compactación está en el contexto, pero no es un pedido tuyo
                self.comp["resumen"] += len(txt.encode())
                return
            if e.get("isMeta") or txt.startswith("[structured-output-enforce]"):
                self.fase, self.t_fin = "pensando", 0.0  # recordatorio interno: el modelo sigue, pero no es un pedido tuyo
                return
            if self.fase in ("pensando", "herramienta"):  # un turno que no cierra (interrupción, mensaje encolado) no pierde lo trabajado
                self._cuenta_turno(ts)
            self.pendientes.clear()
            self.pend_cmd.clear()
            self.pend_info.clear()
            self.pregunta = self.texto_entero = ""
            if txt.startswith("[Request interrupted"):
                self.fase, self.t_fin = "interrumpida", 0.0
                self._nodo(ts, "⏹", "interrumpida")
                self._emite("interrupted", ts, status="interrupted")
                return
            if self.t_fin and ts and 0 < ts - self.t_fin <= ESPERA_HUMANA_MAX_S:
                self.espera_humana += ts - self.t_fin
                self.n_esperas += 1
            self.t_fin = 0.0
            self.input = self.input or corto(txt, 300)
            self.primer = self.primer or txt[:2000]
            self.prompts.append((ts or self.mtime, txt[:8000]))
            self._emite("prompt", ts)
            self.comp["prompts"] += len(txt.encode())
            self.fase, self.t_turno, self._esp_turno = "pensando", ts or time.time(), 0.0
            self.racha = 0  # repetir una herramienta porque lo pediste de nuevo no es un loop
            self._nodo(ts, "»", corto(txt, 200))
            return
        self.effort = e.get("effort") or self.effort
        modelo = msg.get("model") or ""
        if modelo and not modelo.startswith("<"):
            self.modelo = modelo.replace("claude-", "")
        u = msg.get("usage") or {}
        if u:
            self.ctx = (u.get("input_tokens") or 0) + (u.get("cache_read_input_tokens") or 0) + (u.get("cache_creation_input_tokens") or 0)
            # una respuesta llega en varias entradas con el mismo id y su usage crece: se cuenta lo que sube, no cada entrada
            nuevo = tuple(u.get(k) or 0 for k in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens", "output_tokens"))
            mid, visto = self._tok_msg
            self.n_usos += not (mid and mid == msg.get("id"))
            visto = visto if mid and mid == msg.get("id") else (0, 0, 0, 0)
            sube = tuple(max(0, n - v) for n, v in zip(nuevo, visto))
            self._tok_msg = (msg.get("id"), tuple(max(n, v) for n, v in zip(nuevo, visto)))
            for k, d in zip(self.tok, sube):
                self.tok[k] += d
            self._respuesta(ts, msg, self._tok_msg[1])
            self.out = self.tok["out"]
            if ts and any(sube):
                self.tok_franja[int(ts // TOK_FRANJA_S)] += sum(sube)
            if ts:
                self.ctx_hist.append((ts, self.ctx))
                while ts - self.ctx_hist[0][0] > ventana_mayor("ventana_ctx_s"):  # lo que no entra en ninguna ventana no se guarda
                    self.ctx_hist.popleft()
        cierre = False
        for i, b in enumerate(content if isinstance(content, list) else ()):
            if b.get("type") == "text" and (b.get("text") or "").strip() not in ("", RUIDO):
                self.texto = corto(b["text"], 300)
                self.texto_entero = b["text"].strip()[:8000]
                self.comp["respuestas"] += len(b["text"].encode())
                self._nodo(ts, "«", corto(b["text"], 200))
            elif b.get("type") in ("thinking", "redacted_thinking"):
                razon = (b.get("thinking") or "").strip()
                if razon:
                    self.razon.append((ts or self.mtime, razon[:6000]))
                    self._nodo(ts, "∴", corto(razon, 200))
                else:
                    self.razon_oculta += 1  # Claude Code guarda solo la firma cifrada
            elif b.get("type") == "tool_use" and b.get("name") == "StructuredOutput":
                cierre = True  # respuesta final de un headless (delegate): no es trabajo pendiente
                self._final_ids.add(b.get("id"))
                estado = b["input"].get("estado") if isinstance(b.get("input"), dict) else None
                self._emite("final_state", ts, i, status=estado if estado in ESTADOS_WORKER else None)
                self._nodo(ts, "✓", t("nodo.final"))["k"] = self.n_finales  # orden absoluto, no el de la cola
                self.n_finales += 1
            elif b.get("type") == "tool_use":
                nombre = b.get("name")
                inp = b.get("input") if isinstance(b.get("input"), dict) else {}
                self.n_tools += 1
                self.t_tools.append(ts or time.time())
                self.recientes.append(nombre)
                firma = (nombre, json.dumps(inp, sort_keys=True))
                self.racha = self.racha + 1 if firma == self.prev else 1
                self.prev = firma
                self.ultima = resumen_herramienta(nombre, inp)
                if self.racha >= 2:
                    self.loop_txt = self.ultima
                legible = inp.get("description") or ""
                self.accion = f"{nombre}: {legible}" if legible else self.ultima
                if nombre in EDITA and inp.get("file_path"):
                    f = inp["file_path"]
                    self.archivos[f] = self.archivos.pop(f, 0) + 1
                if nombre == "AskUserQuestion":
                    self.n_preguntas += 1
                    qs = inp.get("questions") or []
                    if qs and isinstance(qs[0], dict):
                        ops = " / ".join(o.get("label", "") for o in qs[0].get("options") or [] if isinstance(o, dict))
                        self.pregunta = f"{qs[0].get('question', '')}  [{ops}]"
                        self.accion = f"{nombre}: {qs[0].get('question', '')}"
                if nombre == "TaskStop":  # una tarea detenida a mano no manda aviso
                    self.bg.pop(str(inp.get("task_id") or inp.get("shell_id")), None)
                self.pendientes[b.get("id")] = nombre
                self.pend_info[b.get("id")] = self.ult_info = (nombre, inp, ts or time.time())
                if "command" in inp:
                    self.pend_cmd[b.get("id")] = str(inp["command"])
                self.t_tool = ts or time.time()
                tipo = "⤷" if nombre in ("Agent", "Task") else "$"
                paso = self._nodo(ts, tipo, self.accion, b.get("id"), espera=bool(ESPERA_LARGA.search(str(inp.get("command", "")))))
                paso["fondo"] = nombre == "Bash" and bool(inp.get("run_in_background"))
                paso["t0"], paso["comando"] = ts, "command" in inp  # t0: 0 si el transcript no trae la hora
                maximo = inp.get("timeout")  # declarar un máximo largo no prueba que espere: lo prueba haber tardado
                paso["declara"] = paso["comando"] and isinstance(maximo, (int, float)) and maximo > SONDEO_S * 1000
                self._emite("tool_call", ts, i, tool=nombre, call_id=b.get("id"), category=categoria_de(nombre))
                if nombre in ("AskUserQuestion", "ExitPlanMode"):
                    self._emite("waiting_input", ts, i, tool=nombre, call_id=b.get("id"), status="pending")
        stop = msg.get("stop_reason")
        if e.get("isApiErrorMessage"):  # el turno murió: lo que estuviera pendiente ya no llega
            self.api_fallos += 1
            self._emite("api_error", ts, status="error")
            self.pendientes.clear()
            self.pend_cmd.clear()
            self.pend_info.clear()
            self.fase = "error_final"
        elif self.pendientes:
            self.fase = "herramienta"
        elif cierre or stop in ("end_turn", "stop_sequence", "max_tokens", "refusal"):
            self._cierra_turno(ts)
        elif self.fase in ("vacía", "api_error", "error_final", "interrumpida", "fin"):
            self.fase = "pensando"

    @property
    def loop(self):
        return self.racha if self.racha >= self.umbral("loop_min") and not self._es_sondeo() else 0

    @property
    def casi_loop(self):
        """La herramienta idéntica repetida una vez (2.ª vez) sin llegar aún al LOOP; las esperas repetidas no cuentan."""
        return self.racha if 2 <= self.racha < self.umbral("loop_min") and not self._es_sondeo() else 0

    @property
    def sondeo(self):
        """Mismo comando de espera o lento repetido sin errores: consulta periódica (CI), no un loop."""
        return self.racha if self.racha >= self.umbral("loop_min") and self._es_sondeo() else 0

    def _es_sondeo(self):
        racha = [n for n in self.nodos if n["tipo"] in ("$", "⤷")][-self.racha:]
        if any(n["error"] for n in racha):
            return False
        avanza = len({n.get("salida") for n in racha if n["fin"] is not None}) > 1  # respuestas distintas: hay progreso
        # con un máximo largo declarado: sondeo si tardó, si no se sabe cuánto tardó o si avanza; rápido y siempre igual, loop
        sondea = [bool(n.get("espera") or n.get("lento") or (n.get("declara") and n["fin"] is not None
                                                             and (avanza or not n.get("medido")))) for n in racha]
        # el que está en curso todavía no tiene duración: se juzga por los anteriores
        return any(sondea) and all(s or n["fin"] is None for s, n in zip(sondea, racha))

    def _cierra_turno(self, ts):
        if self.fase != "fin":  # el fin llega dos veces (respuesta y turn_duration): un solo turn_end
            self._emite("turn_end", ts, dur_ms=int((ts - self.t_turno) * 1000) if ts and self.t_turno and ts >= self.t_turno else None)
        self.fase, self.t_fin = "fin", ts or self.t_fin
        self._cuenta_turno(ts)

    def _cuenta_turno(self, ts):
        """Suma al trabajo el turno que termina en ts, sin sus esperas; un mismo turno se cuenta una vez (el fin llega dos veces)."""
        if self.t_turno and self.t_turno != self._turno_contado and ts and ts > self.t_turno:
            self._turno_contado = self.t_turno
            self.t_trabajo += max(0.0, ts - self.t_turno - self._esp_turno)
        if self.ctx and (not self.ctx_fin or self.ctx_fin[-1] != self.ctx):  # el fin llega dos veces (respuesta y turn_duration)
            self.ctx_fin.append(self.ctx)

    @property
    def ritmo_ctx(self):
        """(tokens que crece el contexto por turno, turnos hasta llenar la ventana) según los últimos turnos; None sin dos."""
        subidas = [b - a for a, b in zip(self.ctx_fin, list(self.ctx_fin)[1:]) if b > a]
        if not subidas:
            return None
        por_turno = sum(subidas) / len(subidas)
        return por_turno, max(0.0, (self.ventana_ctx - self.ctx) / por_turno)

    def vel_ctx(self, ahora):
        """(tokens por minuto que crece el contexto en la ventana, minutos hasta llenarla); None sin dos respuestas
        separadas por un minuto o más, o con el contexto sin crecer."""
        desde = ahora - self.umbral("ventana_ctx_s")
        puntos = [p for p in self.ctx_hist if p[0] >= desde]
        if len(puntos) < 2 or puntos[-1][0] - puntos[0][0] < 60 or puntos[-1][1] <= puntos[0][1]:
            return None
        por_min = (puntos[-1][1] - puntos[0][1]) / (puntos[-1][0] - puntos[0][0]) * 60
        return por_min, max(0.0, (self.ventana_ctx - self.ctx) / por_min)

    @property
    def ratio_cache(self):
        """Parte de la caché que se leyó (leída / leída + creada); None si la sesión no usó caché."""
        total = self.tok["cr"] + self.tok["cc"]
        return self.tok["cr"] / total if total else None

    @property
    def recrea_cache(self):
        """Con unas cuantas respuestas y poca caché leída: recrea la caché en vez de aprovecharla."""
        return self.n_usos >= CACHE_MIN_USOS and self.ratio_cache is not None and self.ratio_cache < self.umbral("cache_bajo")

    def _espera_de(self, info, ts):
        """Una herramienta que ya devolvió su resultado: si es una pregunta tuya o (de las que piden permiso, con la sesión
        en un modo que pregunta y sin haber declarado cuánto puede tardar) estuvo parada más de PERMISO_MIN_S, esa espera
        no fue trabajo del modelo."""
        nombre, inp, t0 = info
        espera = min(ts - t0, ESPERA_HUMANA_MAX_S)
        if espera <= 0:
            return
        suma = max(0.0, ts - max(t0, self._esp_fin))  # herramientas en paralelo esperan lo mismo a la vez: se cuenta una vez
        self._esp_fin = max(self._esp_fin, ts)
        if nombre in ("AskUserQuestion", "ExitPlanMode"):
            self.t_pregunta += suma
        elif espera >= PERMISO_MIN_S and self.modo in MODOS_QUE_PREGUNTAN and self.entry != "sdk-cli" \
                and nombre not in ("Agent", "Task") and not inp.get("run_in_background") \
                and not (isinstance(inp.get("timeout"), (int, float)) and inp["timeout"] > SONDEO_S * 1000) \
                and not ESPERA_LARGA.search(str(inp.get("command", ""))):
            self.t_permiso += suma
        else:
            return
        self._esp_turno += suma

    def tiempos(self, ahora):
        """(trabajando, esperándote, esperando un permiso) en segundos: lo trabajado cuenta los turnos sin esas esperas."""
        trabajo, esperando = self.t_trabajo, self.espera_humana + self.t_pregunta
        if self.fase in ("pensando", "herramienta") and self.t_turno:
            fin = ahora if self.vivo else min(ahora, self.mtime + self.umbral("stall_s"))  # sin proceso, dejó de trabajar al dejar de escribir
            preguntas = [t0 for nombre, _, t0 in self.pend_info.values() if nombre in ("AskUserQuestion", "ExitPlanMode")]
            if preguntas:  # desde que te pregunta, el tramo es tuyo
                fin = min(fin, min(preguntas))
                esperando += min(ahora - min(preguntas), ESPERA_HUMANA_MAX_S)
            trabajo += max(0.0, fin - self.t_turno - self._esp_turno)
        return trabajo, esperando, self.t_permiso

    def compact_por_hora(self, ahora):
        return sum(1 for t_ in self.compact_ts if ahora - t_ < 3600)

    def thrashing(self, ahora):
        """Compactó dos veces con menos de THRASH_S entre una y otra (se llenó enseguida), la última hace menos de una hora."""
        return len(self.compact_ts) >= 2 and ahora - self.compact_ts[-1] < 3600 \
            and self.compact_ts[-1] - self.compact_ts[-2] < self.umbral("thrash_s")

    @property
    def friccion(self):
        """Cuánto te estorbó la sesión: tus preguntas, los permisos que denegaste (pesan más) y los errores de herramientas."""
        return self.n_preguntas + FRICCION_DENEGADO * self.n_denegados + sum(self.fallos_tool.values())

    def _terminadas(self, content):
        for bg in re.findall(r"<task-id>(\w+)</task-id>", texto_crudo(content)):
            self.bg.pop(bg, None)

    def bg_vivas(self, ahora):
        """Tareas en segundo plano lanzadas hace menos de BG_MAX_S que todavía no avisaron que terminaron."""
        if ahora - self.mtime >= BG_QUIETO_S:
            return 0
        return sum(1 for t in self.bg.values() if ahora - t < BG_MAX_S)

    def despierta(self, ahora):
        """Segundos que faltan para que despierte, si lo último que hizo fue dormirse con ScheduleWakeup (un /loop); si no, None."""
        if self.fase != "fin" or not self.ult_info or self.ult_info[0] != "ScheduleWakeup":
            return None
        demora = self.ult_info[1].get("delaySeconds")
        if isinstance(demora, bool) or not isinstance(demora, (int, float)):
            return None
        falta = self.ult_info[2] + demora - ahora
        return falta if falta > 0 else None

    def tokens_desde(self, desde):
        """Tokens de la sesión (los cuatro tipos) desde el instante `desde`, a franjas de TOK_FRANJA_S."""
        return sum(n for franja, n in self.tok_franja.items() if (franja + 1) * TOK_FRANJA_S > desde)

    @property
    def ventana_declarada(self):
        return self.modelo in VENTANAS_CONFIG

    @property
    def ventana_ctx(self):
        if self.ventana_declarada:  # lo que dijiste tú manda sobre lo medido
            return VENTANAS_CONFIG[self.modelo]
        visto = ventanas_vistas().get(self.modelo)
        if visto and self.ctx <= visto:  # con más contexto que eso, lo visto era de otra ventana
            return visto
        estimada = VENTANAS.get(self.modelo, VENTANA_DEFECTO)
        return estimada if self.ctx <= estimada else max(VENTANA_GRANDE, self.ctx)  # nunca menos de lo que ya se vio

    @property
    def frac_ctx(self):
        return self.ctx / self.ventana_ctx


def es_subagente(ref):
    return Path(ref.locator).parent.name == "subagents"


class FuenteClaude:
    """Las sesiones de Claude Code: <config>/projects/*/<id>.jsonl y, de cada una, sus subagentes (<id>/subagents/agent-*.jsonl)."""
    provider = "anthropic"

    def disponible(self):
        return any(p.is_dir() for p in proyectos())

    def descubrir(self, desde_ts, vivos=()):
        """Los transcripts escritos después de desde_ts y, aunque lleven más sin escribir (un worker esperando un CI), los de las
        sesiones de `vivos`: ids con un claude vivo."""
        refs = []
        for d in (d for p in proyectos() if p.is_dir() for d in p.iterdir()):
            if not d.is_dir():
                continue
            for patron in ("*.jsonl", "*/subagents/agent-*.jsonl"):
                for f in d.glob(patron):
                    try:
                        mtime = f.stat().st_mtime
                    except OSError:
                        continue
                    if mtime > desde_ts:
                        refs.append(RefSesion(self.provider, None, f.stem, str(f), mtime))
        ya = {r.session_id for r in refs}
        for sid in set(vivos) - ya:
            for f in (f for p in proyectos() for f in p.glob(f"*/{sid}.jsonl")):
                try:
                    refs.append(RefSesion(self.provider, None, f.stem, str(f), f.stat().st_mtime))
                except OSError:
                    continue
        return refs

    def seguidor(self, ref):
        return Seguidor(Path(ref.locator))

    def relaciones(self, refs):
        """Quién lanzó a quién según Claude Code (la carpeta de subagentes de cada ref que se le da) y según el lanzador (padres.tsv).
        Un subagente se llama como en el panel y el JSON (sin «agent-»). Un reply no cambia de quién cuelga un worker y sin-padre no
        es una sesión."""
        registro = {hijo: padre for _, padre, hijo, rol, *_ in filas_registro() if rol != "reply"}
        return [Relacion(self.provider, r.session_id.removeprefix("agent-"), self.provider, Path(r.locator).parent.parent.name,
                         "native", CONFIANZA["native"])
                for r in refs if es_subagente(r)] + \
               [Relacion(self.provider, hijo, self.provider, padre, "registry", CONFIANZA["registry"])
                for hijo, padre in registro.items() if padre != "sin-padre"]

    def uso(self, account):
        return None  # los límites del plan los lee Uso con /usage

