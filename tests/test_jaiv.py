"""Tests de jAIv. Corren desde la raíz del repo con: python3 -m unittest discover -s tests

Usan transcripts armados en carpetas temporales: no leen tus sesiones reales ni ejecutan /usage.
"""
import contextlib, dataclasses, fcntl, hashlib, importlib.util, io, json, os, re, shutil, sqlite3, stat, subprocess, sys, tempfile, time, types, unittest, uuid
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
SCRIPT = os.environ.get("JAIV_SCRIPT", str(REPO / "jaiv"))
sys.path.insert(0, str(REPO / "tools"))
import ansi2svg, demo  # noqa: E402
ANSI = re.compile(r"\x1b\[[0-9;]*m")


def cargar():
    m = types.ModuleType("jaiv")
    exec(compile(open(SCRIPT).read(), SCRIPT, "exec"), m.__dict__)
    return m


os.environ.pop("NO_COLOR", None)  # el entorno de quien corre los tests no cambia la paleta
os.environ["LANG"] = "es_CL.UTF-8"  # los textos esperados son los de español, sea cual sea el idioma de quien corre los tests
os.environ.pop("LC_ALL", None), os.environ.pop("LC_MESSAGES", None)
m = cargar()


def sin_color(s):
    return ANSI.sub("", s)


def user(texto, **extra):
    return {"type": "user", "entrypoint": extra.pop("entry", "cli"), "cwd": "/r/repo",
            "message": {"content": texto}, "timestamp": extra.pop("ts", None), **extra}


def resultado(tid, error=False):
    return {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": tid, "is_error": error}]}}


def tool(tid, nombre, inp=None, entry="cli", ctx=None):
    msg = {"model": "claude-opus-5-5", "stop_reason": "tool_use", "id": f"msg-{tid}",
           "content": [{"type": "tool_use", "id": tid, "name": nombre, "input": inp or {}}]}
    if ctx:
        msg["usage"] = {"input_tokens": ctx, "output_tokens": 10}
    return {"type": "assistant", "entrypoint": entry, "message": msg}


def texto(t, stop="end_turn", entry="cli", thinking=None):
    content = []
    if thinking is not None:
        content.append({"type": "thinking", "thinking": thinking, "signature": "x"})
    content.append({"type": "text", "text": t})
    return {"type": "assistant", "entrypoint": entry, "message": {"model": "claude-opus-5-5", "stop_reason": stop, "content": content}}


def con_uso(mid, ts, inp=0, cr=0, cc=0, out=0, stop="end_turn", entry="cli", **extra):
    """Respuesta del asistente con su usage real (los cuatro contadores) y hora."""
    return {"type": "assistant", "entrypoint": entry, "timestamp": ts, **extra,
            "message": {"id": mid, "model": "claude-opus-5-5", "stop_reason": stop, "content": [{"type": "text", "text": "ok"}],
                        "usage": {"input_tokens": inp, "cache_read_input_tokens": cr, "cache_creation_input_tokens": cc,
                                  "output_tokens": out}}}


def iso(epoch):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(epoch))


def resultado_con(tid, texto_="", error=False, ts=None):
    """Resultado de una herramienta con su contenido (y hora, si importa)."""
    e = {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": tid, "is_error": error, "content": texto_}]}}
    return e | {"timestamp": ts} if ts else e


def en(entrada, ts):
    return entrada | {"timestamp": ts}


SOLO_MACOS_PS_E = unittest.skipUnless(sys.platform == "darwin", "el entorno de un proceso se lee con `ps -E`, que solo tiene macOS")
CON_ZSH = unittest.skipUnless(shutil.which("zsh"), "sin zsh")
PATH_DE_DELEGATE = f"{os.environ['PATH']}:/opt/homebrew/bin"  # el que usa la prueba de delegate
CON_DELEGATE = unittest.skipUnless(all(shutil.which(x, path=PATH_DE_DELEGATE) for x in ("zsh", "jq", "uuidgen")), "delegate necesita zsh, jq y uuidgen")

TRANSCRIPTS = REPO / "tests" / "fixtures" / "transcripts"  # sintéticos, con el formato de los transcripts de Claude Code
T = 1767607200.0  # 2026-01-05T10:00:00Z: la hora de la primera línea de cada fixture
CENTINELA_TEXTO = "SENTINELA"  # los fixtures lo llevan en prompts, razonamiento, argumentos, salidas y respuestas: no debe salir en ningún evento

class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.proj = self.tmp / "projects" / "-r-repo"
        self.proj.mkdir(parents=True)
        self.runs = self.tmp / "runs"
        self.runs.mkdir()
        m.PROJECTS, m.RUNS = self.tmp / "projects", self.runs
        m.ESTADO = self.tmp / "estado"  # nunca el ~/.local/state real
        m.CONFIG = self.tmp / "config.toml"  # ni tu config.toml
        self._en_curso = m.en_curso
        m.en_curso = lambda: ""
        self._entorno = getattr(m, "procesos_con_entorno", None)
        m.procesos_con_entorno = lambda: ""  # ni los claude reales de esta máquina
        self._vivos = getattr(m, "procesos_vivos", None)
        m.procesos_vivos = lambda: {}  # ni su árbol de procesos
        self._gh = m.GH
        m.GH = "gh-que-no-existe-en-tests"  # ni el gh real: un PR de prueba no se consulta en GitHub
        # ni tus cuentas ni tu claude: dos cuentas con sesión iniciada en un HOME propio (las de ConCuentas) y un claude por cuenta que no hace nada
        home = self.tmp / "home"
        for carpeta, uid, identidad in ((".claude", UUID_P, home / ".claude.json"), (".claudedelegate", UUID_S, None)):
            (home / carpeta).mkdir(parents=True)
            (identidad or home / carpeta / ".claude.json").write_text(json.dumps({"oauthAccount": {"accountUuid": uid}}))
        self.addCleanup(setattr, m, "HOME", m.HOME)
        m.HOME = home
        (self.tmp / "claude-bin").mkdir()
        for nombre in ("claude", "claudedelegate"):
            (self.tmp / "claude-bin" / nombre).write_text("#!/bin/sh\nexit 0\n")
            (self.tmp / "claude-bin" / nombre).chmod(0o755)
        self.addCleanup(os.environ.__setitem__, "PATH", os.environ["PATH"])
        os.environ["PATH"] = f"{self.tmp / 'claude-bin'}:{os.environ['PATH']}"

    def tearDown(self):
        m.en_curso = self._en_curso
        m.procesos_con_entorno = self._entorno
        m.procesos_vivos = self._vivos
        m.GH = self._gh
        shutil.rmtree(self.tmp)

    def sesion(self, sid, entradas, edad_s=0):
        f = self.proj / f"{sid}.jsonl"
        f.write_text("".join(json.dumps(e) + "\n" for e in entradas))
        if edad_s:
            t = time.time() - edad_s
            os.utime(f, (t, t))
        return f

    def seguir(self, sid, entradas, edad_s=0):
        s = m.Seguidor(self.sesion(sid, entradas, edad_s))
        s.actualizar({})
        return s

    def fixture(self, nombre, subagente=False):
        """Copia el fixture a la carpeta de proyectos con su última hora como mtime; devuelve (seguidor ya leído, ruta)."""
        if subagente:
            f = self.proj / "99999999-9999-4999-8999-999999999999" / "subagents" / "agent-a1b2c3.jsonl"
            f.parent.mkdir(parents=True)
        else:
            f = self.proj / f"{nombre}.jsonl"
        shutil.copy(TRANSCRIPTS / f"{nombre}.jsonl", f)
        fin = max(m.ts_epoch(json.loads(ln)["timestamp"]) for ln in f.read_text().splitlines() if '"timestamp"' in ln)
        os.utime(f, (fin, fin))
        s = m.Seguidor(f)
        s.actualizar({})
        return s, f

    SESIONES = {"interactiva": "11111111-1111-4111-8111-111111111111", "headless": "22222222-2222-4222-8222-222222222222",
                "interrumpida": "33333333-3333-4333-8333-333333333333", "compactada": "44444444-4444-4444-8444-444444444444"}

    def carpeta_con_los_cinco_casos(self):
        """Los cuatro transcripts y el subagente de la interactiva, recién escritos."""
        for nombre, sid in self.SESIONES.items():
            shutil.copy(TRANSCRIPTS / f"{nombre}.jsonl", self.proj / f"{sid}.jsonl")
        subs = self.proj / self.SESIONES["interactiva"] / "subagents"
        subs.mkdir(parents=True)
        shutil.copy(TRANSCRIPTS / "subagente.jsonl", subs / "agent-a1b2c3.jsonl")
        shutil.copy(TRANSCRIPTS / "subagente.meta.json", subs / "agent-a1b2c3.meta.json")
        for f in self.proj.rglob("*.jsonl"):
            os.utime(f, (time.time() - 120,) * 2)

    def estado(self, s, sid="s1", worker=False, subs=0):
        return m.clasificar(s, sid, worker, m.en_curso(), subs, time.time())


class Fases(Base):
    def test_solo_comandos_locales_es_sesion_sin_turnos(self):
        s = self.seguir("s1", [user("<command-name>/agents</command-name>")])
        self.assertEqual(self.estado(s)[0], "abierta, sin turnos")

    def test_pedido_sin_respuesta_es_pensando(self):
        self.assertEqual(self.estado(self.seguir("s1", [user("haz X")]))[0], "pensando")

    def test_herramienta_sin_resultado_es_ejecutando(self):
        s = self.seguir("s1", [user("haz X"), tool("t1", "Read", {"file_path": "/a"})])
        self.assertEqual(self.estado(s)[0], "ejecutando Read")

    def test_fin_de_turno_interactivo_queda_en_reposo_y_solo_espera_input_si_pregunta(self):
        for cierre, esperado in (("listo", "en reposo"), ("Encontré dos opciones.\n¿Cuál prefieres?", "espera tu input")):
            with self.subTest(cierre):
                s = self.seguir("s1", [user("haz X"), tool("t1", "Read"), resultado("t1"), texto(cierre)])
                self.assertEqual(self.estado(s)[0], esperado)

    def test_headless_que_termina_es_terminado(self):
        s = self.seguir("s1", [user("haz X", entry="sdk-cli"), texto("listo", entry="sdk-cli")])
        self.assertEqual(self.estado(s)[0], "terminado")

    def test_structured_output_cierra_aunque_llegue_su_resultado(self):
        s = self.seguir("s1", [user("haz X", entry="sdk-cli"), tool("t9", "StructuredOutput", {"estado": "terminado"}, entry="sdk-cli"),
                              resultado("t9")])
        self.assertEqual(s.fase, "fin")

    def test_interrupcion_con_esc(self):
        s = self.seguir("s1", [user("haz X"), {"type": "user", "message": {"content": [{"type": "text", "text": "[Request interrupted by user]"}]}}])
        self.assertEqual(self.estado(s)[0], "interrumpida (Esc)")

    def test_error_de_api(self):
        s = self.seguir("s1", [user("haz X"), {"type": "system", "subtype": "api_error"}])
        self.assertEqual(self.estado(s)[0], "error de API, reintentando")

    def test_turn_duration_cierra_el_turno(self):
        s = self.seguir("s1", [user("haz X"), {"type": "system", "subtype": "turn_duration"}])
        self.assertEqual(s.fase, "fin")


class Clasificacion(Base):
    def test_pregunta_pendiente_muestra_pregunta_y_opciones(self):
        q = {"questions": [{"question": "¿Despliego?", "options": [{"label": "Sí"}, {"label": "No"}]}]}
        s = self.seguir("s1", [user("x"), tool("q1", "AskUserQuestion", q)])
        est, grupo, _ = self.estado(s)
        self.assertEqual((est, grupo), ("te pregunta", 0))
        self.assertIn("¿Despliego?", s.pregunta)
        self.assertIn("Sí / No", s.pregunta)

    def test_plan_espera_ok(self):
        s = self.seguir("s1", [user("x"), tool("p1", "ExitPlanMode")])
        self.assertEqual(self.estado(s)[0], "plan: espera OK")

    def test_espera_larga_no_es_colgado(self):
        s = self.seguir("s1", [user("x"), tool("b1", "Bash", {"command": "gh run watch 123"})], edad_s=900)
        est, _, alarmas = self.estado(s)
        self.assertIn("espera larga", est)
        self.assertNotIn("¿colgado?", alarmas)

    def test_herramienta_quieta_mucho_rato_es_colgado(self):
        s = self.seguir("s1", [user("x"), tool("b1", "Bash", {"command": "npm test"})], edad_s=m.STALL_S + 60)
        self.assertIn("¿colgado?", self.estado(s)[2])

    def test_interactiva_quieta_mas_de_un_minuto_sugiere_permiso(self):
        s = self.seguir("s1", [user("x"), tool("b1", "Bash", {"command": "npm test"})], edad_s=90)
        self.assertIn("(¿permiso?)", self.estado(s)[0])

    def test_tres_llamadas_identicas_son_loop(self):
        ent = [user("x")]
        for k in range(3):
            ent += [tool(f"t{k}", "Bash", {"command": "ls"}), resultado(f"t{k}")]
        s = self.seguir("s1", ent)
        self.assertEqual(s.loop, 3)
        self.assertIn("LOOP×3", self.estado(s)[2])

    def test_dos_llamadas_identicas_no_son_loop(self):
        ent = [user("x"), tool("t1", "Bash", {"command": "ls"}), resultado("t1"), tool("t2", "Bash", {"command": "ls"}), resultado("t2")]
        self.assertEqual(self.seguir("s1", ent).loop, 0)

    def test_contexto_alto_pide_compactar(self):
        s = self.seguir("s1", [user("x"), tool("t1", "Read", ctx=900_000)])
        self.assertIn("compactar", self.estado(s)[2])

    def test_contexto_normal_no_pide_compactar(self):
        s = self.seguir("s1", [user("x"), tool("t1", "Read", ctx=300_000)])
        self.assertNotIn("compactar", self.estado(s)[2])

    def test_ventana_de_contexto_por_modelo(self):
        s = m.Seguidor(Path("/nada"))
        s.modelo = "fable-5-2"
        self.assertEqual(s.ventana_ctx, 200_000)
        s.modelo = "opus-5-5"
        self.assertEqual(s.ventana_ctx, 1_000_000)


class Lectura(Base):
    def test_lectura_incremental_solo_lee_lo_nuevo(self):
        f = self.sesion("s1", [user("x"), tool("t1", "Bash", {"command": "ls"})])
        s = m.Seguidor(f)
        s.actualizar({})
        self.assertEqual(s.fase, "herramienta")
        with f.open("a") as fh:
            fh.write(json.dumps(resultado("t1")) + "\n" + json.dumps(texto("ok")) + "\n")
        s.actualizar({})
        self.assertEqual(s.fase, "fin")
        self.assertEqual(s.n_tools, 1)

    def test_archivo_reescrito_reinicia_la_lectura(self):
        f = self.sesion("s1", [user("x"), tool("t1", "Bash"), tool("t2", "Read")])
        s = m.Seguidor(f)
        s.actualizar({})
        f.write_text(json.dumps(user("y")) + "\n")
        s.actualizar({})
        self.assertEqual((s.n_tools, s.fase), (0, "pensando"))

    def test_metadatos_titulo_modo_costo_y_pr(self):
        s = self.seguir("s1", [
            {"type": "ai-title", "aiTitle": "Arreglar login"},
            {"type": "permission-mode", "permissionMode": "bypassPermissions"},
            {"type": "cost-state", "totalCostUSD": 1.25, "totalLinesAdded": 10, "totalLinesRemoved": 2, "startTime": 1_000_000},
            {"type": "pr-link", "prNumber": 42},
            user("x")])
        self.assertEqual((s.titulo, s.modo, s.costo, s.mas, s.menos, s.prs), ("Arreglar login", "bypassPermissions", 1.25, 10, 2, [42]))

    def test_razonamiento_visible_y_oculto(self):
        s = self.seguir("s1", [user("x"), texto("a", thinking="pienso esto"), texto("b", thinking="")])
        self.assertEqual([t for _, t in s.razon], ["pienso esto"])
        self.assertEqual(s.razon_oculta, 1)

    def test_comando_en_curso_y_archivos_editados(self):
        s = self.seguir("s1", [user("x"), tool("e1", "Edit", {"file_path": "/r/a.py"}), resultado("e1"),
                              tool("b1", "Bash", {"command": "pytest", "description": "Correr tests"})])
        self.assertEqual(list(s.archivos), ["/r/a.py"])
        self.assertEqual(s.accion, "Bash: Correr tests")
        self.assertIn("b1", s.pend_info)

    def test_fallo_de_herramienta_queda_registrado(self):
        s = self.seguir("s1", [user("x"), tool("b1", "Bash", {"command": "false"}), resultado("b1", error=True)])
        self.assertEqual(len(s.fallos), 1)

    def test_acumula_los_cuatro_tipos_de_tokens_sin_contar_dos_veces_una_respuesta(self):
        # una respuesta llega en varias entradas con el mismo id y su usage crece: cuenta lo último, no la suma
        s = self.seguir("s1", [user("x"), con_uso("m1", hace(50), inp=10, cr=1000, cc=200, out=5, stop="tool_use"),
                              con_uso("m1", hace(49), inp=10, cr=1000, cc=200, out=40, stop="tool_use"),
                              con_uso("m2", hace(10), inp=3, cr=2000, cc=0, out=60)])
        self.assertEqual(s.tok, {"in": 13, "cr": 3000, "cc": 200, "out": 100})
        self.assertEqual(s.out, 100)
        self.assertEqual(sum(s.tok.values()), 3313)

    def test_al_retomar_una_sesion_la_historia_re_copiada_no_se_cuenta_otra_vez(self):
        base = time.time() - 3600
        historia = [user("a", ts=iso(base)), con_uso("m1", iso(base + 10), cr=1000, out=50),
                    {"type": "system", "subtype": "api_error", "timestamp": iso(base + 20)},
                    {**con_uso("m2", iso(base + 30), out=7), "isApiErrorMessage": True},
                    user("b", ts=iso(base + 330)), con_uso("m3", iso(base + 340), inp=10, out=70)]
        historia = [{**e, "uuid": f"u{k}"} for k, e in enumerate(historia)]
        f = self.sesion("s1", historia)
        s = m.Seguidor(f)
        s.actualizar({})
        esperado = (dict(s.tok), s.api_reintentos, s.api_fallos, s.espera_humana, s.n_esperas, s.tokens_desde(0))
        self.assertEqual(esperado[1:5], (1, 1, 320, 1))
        with f.open("a") as fh:  # al retomar, Claude Code vuelve a escribir la historia con los mismos uuid e id
            fh.write("".join(json.dumps(e) + "\n" for e in historia))
        s.actualizar({})
        self.assertEqual((dict(s.tok), s.api_reintentos, s.api_fallos, s.espera_humana, s.n_esperas, s.tokens_desde(0)), esperado)

    def test_tokens_por_franja_de_tiempo_para_sumar_las_ultimas_24_horas(self):
        s = self.seguir("s1", [user("x"), con_uso("m1", hace(30 * 3600), cr=1000, out=1), con_uso("m2", hace(3600), cr=500, out=2),
                              con_uso("m3", hace(60), inp=7)])
        self.assertEqual(s.tokens_desde(time.time() - 24 * 3600), 509)
        self.assertEqual(s.tokens_desde(0), 1510)

    def test_una_franja_que_termina_justo_en_el_limite_ya_no_cuenta(self):
        base = 1_700_000_100  # múltiplo de 300: la franja va de base a base + 300
        s = self.seguir("s1", [user("x"), con_uso("m1", iso(base + 10), out=500)])
        self.assertEqual((s.tokens_desde(base + 299), s.tokens_desde(base + 300)), (500, 0))

    def test_errores_de_api_distinguen_reintento_y_fallo_final(self):
        s = self.seguir("s1", [user("x"), {"type": "system", "subtype": "api_error", "retryAttempt": 1, "maxRetries": 10},
                              {"type": "system", "subtype": "api_error", "retryAttempt": 2, "maxRetries": 10},
                              {**con_uso("m1", hace(5)), "isApiErrorMessage": True, "apiErrorStatus": 429}])
        self.assertEqual((s.api_reintentos, s.api_fallos), (2, 1))
        self.assertEqual(s.fase, "error_final")

    def test_espera_humana_va_del_fin_de_turno_al_siguiente_pedido(self):
        base = time.time() - 4 * 3600
        s = self.seguir("s1", [user("a", ts=iso(base)), con_uso("m1", iso(base + 10)),
                              user("b", ts=iso(base + 310)), con_uso("m2", iso(base + 320)),
                              user("c", ts=iso(base + 320 + 100)), con_uso("m3", iso(base + 430))])
        self.assertEqual((s.espera_humana, s.n_esperas), (400, 2))  # 300 + 100: el primer turno no esperó a nadie

    def test_un_aviso_que_despierta_al_modelo_corta_la_espera_aunque_aun_no_termine_otro_turno(self):
        base = time.time() - 3600
        s = self.seguir("s1", [user("a", ts=iso(base)), con_uso("m1", iso(base + 10)),
                              user("<task-notification><task-id>t1</task-id></task-notification>", ts=iso(base + 500)),
                              tool("t2", "Bash", {"command": "ls"}), user("b", ts=iso(base + 600))])
        self.assertEqual((s.espera_humana, s.n_esperas), (0, 0))  # entre el fin y tu pedido el modelo trabajó: nadie esperaba

    def test_la_espera_humana_excluye_la_noche_y_lo_que_no_es_un_pedido_tuyo(self):
        base = time.time() - 20 * 3600
        s = self.seguir("s1", [user("a", ts=iso(base)), con_uso("m1", iso(base + 10)),
                              # un aviso de tarea en segundo plano despierta al modelo: nadie le escribió
                              user("<task-notification><task-id>t1</task-id></task-notification>", ts=iso(base + 500)),
                              con_uso("m2", iso(base + 510)),
                              user("b", ts=iso(base + 510 + 3 * 3600)), con_uso("m3", iso(base + 3 * 3600 + 520)),
                              {"type": "system", "subtype": "turn_duration", "timestamp": iso(base + 3 * 3600 + 530), "durationMs": 20},
                              user("c", ts=iso(base + 3 * 3600 + 530 + 60))])
        self.assertEqual((s.espera_humana, s.n_esperas), (60, 1))  # 3 h pasan de 2 h; el aviso no cuenta como pedido


# Lo que Panel, snapshot() y las vistas leen de un Seguidor: los valores que casi todos los fixtures comparten; cada caso
# declara los que cambian. Los decimales van redondeados a 4 y las listas como tuplas.
CONTRATO_BASE = {
    "api_fallos": 0,
    "api_reintentos": 0,
    "archivos": {},
    "bg": {},
    "casi_loop": 0,
    "compactaciones": 0,
    "costo": None,
    "cuenta_u": None,
    "cwd": "/work/app",
    "cwd_inicial": "/work/app",
    "effort": "",
    "entry": "cli",
    "espera_humana": 0.0,
    "fallos": (),
    "fallos_tool": {},
    "fase": "fin",
    "friccion": 0,
    "inicio": T,
    "loop": 0,
    "loop_txt": "",
    "mas": 0,
    "menos": 0,
    "modelo": "opus-5-5",
    "modo": "",
    "n_denegados": 0,
    "n_esperas": 0,
    "n_fallos": 0,
    "n_finales": 0,
    "n_preguntas": 0,
    "n_tools": 1,
    "nacio": T,
    "pend_cmd": {},
    "pend_info": {},
    "pendientes": {},
    "pr_repo": {},
    "pr_ts": {},
    "pr_url": {},
    "pregunta": "",
    "prs": (),
    "racha": 1,
    "rama": "feature/parser",
    "razon": (),
    "razon_oculta": 0,
    "recrea_cache": False,
    "ritmo_ctx": None,
    "sondeo": 0,
    "t_tool": T + 2,
    "t_tools": (T + 2,),
    "t_turno": T,
    "titulo": "",
    "ventana_ctx": 1000000,
    "ventana_declarada": False,
    "vivo": False,
    "bg_vivas": 0,
    "compact_por_hora": 0,
    "despierta": None,
    "thrashing": False,
    "vel_ctx": None,
    "umbral_loop": 3,
}

REDONDO = lambda v: round(v, 4) if isinstance(v, float) else tuple(map(REDONDO, v)) if isinstance(v, (tuple, list)) else v


class ContratoDelSeguidor(Base):
    """Lo que el resto del programa lee de un Seguidor, medido sobre transcripts sintéticos con el formato real de Claude Code."""

    ATRIBUTOS = ("accion api_fallos api_reintentos archivos bg casi_loop comp compactaciones costo ctx cuenta_u cwd cwd_inicial "
                 "effort entry espera_humana fallos fallos_tool fase friccion frac_ctx inicio input loop loop_txt mas menos modelo "
                 "modo mtime n_denegados n_esperas n_fallos n_finales n_preguntas n_tools n_usos nacio nodos out pend_cmd pend_info "
                 "pendientes pr_repo pr_ts pr_url pregunta primer prompts prs racha rama ratio_cache razon razon_oculta recientes "
                 "recrea_cache ritmo_ctx sondeo t_fin t_tool t_tools t_turno texto texto_entero titulo tok ultima ult_info "
                 "ventana_ctx ventana_declarada vivo").split()

    def contrato(self, s, ahora):
        """Todos los atributos del contrato, con los métodos ya evaluados en `ahora`."""
        d = {k: getattr(s, k) for k in self.ATRIBUTOS}
        d |= {"bg_vivas": s.bg_vivas(ahora), "compact_por_hora": s.compact_por_hora(ahora), "despierta": s.despierta(ahora),
              "thrashing": s.thrashing(ahora), "tokens_desde": s.tokens_desde(0), "vel_ctx": s.vel_ctx(ahora),
              "tiempos": s.tiempos(ahora), "umbral_loop": s.umbral("loop_min")}
        for k in ("tok", "archivos", "fallos_tool", "comp", "pr_repo", "pr_url", "pr_ts", "bg", "pend_info", "pendientes", "pend_cmd"):
            d[k] = dict(d[k])
        for k in ("fallos", "recientes", "razon", "prompts", "t_tools"):
            d[k] = list(d[k])
        d["nodos"] = [(n["tipo"], n["texto"], n["error"], n["fin"] is not None) for n in d["nodos"]]
        return {k: REDONDO(v) for k, v in d.items()}

    def comparar(self, s, ahora, esperado):
        self.assertEqual(self.contrato(s, ahora), {k: REDONDO(v) for k, v in {**CONTRATO_BASE, **esperado}.items()})

    def test_sesion_interactiva_con_lectura_edicion_con_error_y_respuesta(self):
        s, f = self.fixture("interactiva")
        self.comparar(s, f.stat().st_mtime + 10, {
            "accion": "Bash: Run the tests",
            "archivos": {"/work/app/src/parser.py": 1},
            "comp": {"herramientas": 44, "lecturas": 34, "prompts": 35, "respuestas": 43},
            "costo": 0.42,
            "ctx": 5485,
            "fallos": ((T + 7, "Edit: /work/app/src/parser.py"),),
            "fallos_tool": {"Edit": 1},
            "friccion": 1,
            "frac_ctx": 0.0055,
            "inicio": T - 5,
            "input": "SENTINELA-prompt: arregla el parser",
            "mas": 12,
            "menos": 3,
            "modo": "default",
            "mtime": T + 18,
            "n_fallos": 1,
            "n_tools": 3,
            "n_usos": 4,
            "nodos": (("»", "SENTINELA-prompt: arregla el parser", False, False), ("∴", "SENTINELA-razon: veo el archivo", False, False),
 ("$", "Read: /work/app/src/parser.py", False, True), ("$", "Edit: /work/app/src/parser.py", True, True),
 ("$", "Bash: Run the tests", False, True), ("«", "SENTINELA-respuesta: listo, los tests pasan", False, False),
 ("⇪", "abrió PR #7", False, False)),
            "out": 175,
            "pr_repo": {7: "app"},
            "pr_ts": {7: T + 18},
            "pr_url": {7: "https://github.com/acme/app/pull/7"},
            "primer": "SENTINELA-prompt: arregla el parser",
            "prompts": ((T, "SENTINELA-prompt: arregla el parser"),),
            "prs": (7,),
            "ratio_cache": 0.7413,
            "razon": ((T + 2, "SENTINELA-razon: veo el archivo"),),
            "recientes": ("Read", "Edit", "Bash"),
            "t_fin": T + 17,
            "t_tool": T + 9,
            "t_tools": (T + 3, T + 6, T + 9),
            "texto": "SENTINELA-respuesta: listo, los tests pasan",
            "texto_entero": "SENTINELA-respuesta: listo, los tests pasan",
            "titulo": "Arreglar el parser",
            "tok": {"cc": 5480, "cr": 15700, "in": 16, "out": 175},
            "ultima": "Bash: pytest -q",
            "ult_info": ("Bash", {"command": "pytest -q", "description": "Run the tests"}, T + 9),
            "tokens_desde": 21371,
            "tiempos": (16.0, 0.0, 0.0),
        })

    def test_sesion_headless_con_salida_estructurada(self):
        s, f = self.fixture("headless")
        self.comparar(s, f.stat().st_mtime + 10, {
            "accion": "Bash: pytest -q",
            "comp": {"herramientas": 47, "prompts": 42},
            "ctx": 4064,
            "entry": "sdk-cli",
            "frac_ctx": 0.0041,
            "input": "SENTINELA-brief: corre los tests y reporta",
            "mtime": T + 8,
            "n_finales": 1,
            "n_usos": 2,
            "nodos": (("»", "SENTINELA-brief: corre los tests y reporta", False, False), ("$", "Bash: pytest -q", False, True),
 ("✓", "respuesta final", False, False)),
            "out": 60,
            "primer": "SENTINELA-brief: corre los tests y reporta",
            "prompts": ((T, "SENTINELA-brief: corre los tests y reporta"),),
            "ratio_cache": 0.4963,
            "recientes": ("Bash",),
            "t_fin": T + 7,
            "texto": "",
            "texto_entero": "",
            "tok": {"cc": 4060, "cr": 4000, "in": 7, "out": 60},
            "ultima": "Bash: pytest -q",
            "ult_info": ("Bash", {"command": "pytest -q"}, T + 2),
            "tokens_desde": 8127,
            "tiempos": (7.0, 0.0, 0.0),
        })

    def test_subagente_leido_desde_su_carpeta_subagents(self):
        s, f = self.fixture("subagente", subagente=True)
        self.comparar(s, f.stat().st_mtime + 10, {
            "accion": 'Grep: parse\\(',
            "comp": {"herramientas": 23, "prompts": 27, "respuestas": 16},
            "ctx": 2103,
            "frac_ctx": 0.0021,
            "input": "Busca dónde se usa parse()",
            "mtime": T + 5,
            "n_usos": 2,
            "nodos": (("»", "Busca dónde se usa parse()", False, False), ("$", "Grep: parse\\(", False, True), ("«", "Se usa en cli.py", False, False)),
            "out": 27,
            "primer": "Busca dónde se usa parse()",
            "prompts": ((T, "Busca dónde se usa parse()"),),
            "ratio_cache": 0.4878,
            "recientes": ("Grep",),
            "t_fin": T + 5,
            "texto": "Se usa en cli.py",
            "texto_entero": "Se usa en cli.py",
            "tok": {"cc": 2100, "cr": 2000, "in": 6, "out": 27},
            "ultima": 'Grep: parse\\(',
            "ult_info": ("Grep", {"pattern": "parse\\("}, T + 2),
            "tokens_desde": 4133,
            "tiempos": (5.0, 0.0, 0.0),
        })

    def test_sesion_interrumpida_por_el_usuario(self):
        s, f = self.fixture("interrumpida")
        self.comparar(s, f.stat().st_mtime + 10, {
            "accion": "Bash: make all",
            "comp": {"prompts": 32},
            "ctx": 3003,
            "fase": "interrumpida",
            "frac_ctx": 0.003,
            "input": "SENTINELA-prompt: corre el build",
            "mtime": T + 9,
            "n_usos": 1,
            "nodos": (("»", "SENTINELA-prompt: corre el build", False, False), ("$", "Bash: make all", False, False),
 ("⏹", "interrumpida", False, False)),
            "out": 20,
            "primer": "SENTINELA-prompt: corre el build",
            "prompts": ((T, "SENTINELA-prompt: corre el build"),),
            "ratio_cache": 0.0,
            "recientes": ("Bash",),
            "t_fin": 0.0,
            "texto": "",
            "texto_entero": "",
            "tok": {"cc": 3000, "cr": 0, "in": 3, "out": 20},
            "ultima": "Bash: make all",
            "ult_info": ("Bash", {"command": "make all"}, T + 2),
            "tokens_desde": 3023,
            "tiempos": (9.0, 0.0, 0.0),
        })

    def test_sesion_con_compactacion(self):
        s, f = self.fixture("compactada")
        self.comparar(s, f.stat().st_mtime + 10, {
            "accion": "",
            "comp": {"prompts": 9, "respuestas": 23, "resumen": 58},
            "compactaciones": 1,
            "ctx": 20010,
            "espera_humana": 76.0,
            "frac_ctx": 0.1053,
            "input": "Revisa todo el repo",
            "mtime": T + 82,
            "n_esperas": 2,
            "n_tools": 0,
            "n_usos": 3,
            "nodos": (("»", "Revisa todo el repo", False, False), ("«", "Empiezo", False, False), ("»", "Sigue con los módulos", False, False),
 ("«", "Voy por la mitad", False, False), ("~", "compactó el contexto", False, False), ("»", "Continúa", False, False),
 ("«", "Retomo desde el resumen", False, False)),
            "out": 2000,
            "primer": "Revisa todo el repo",
            "prompts": ((T, "Revisa todo el repo"), (T + 60, "Sigue con los módulos"), (T + 80, "Continúa")),
            "racha": 0,
            "ratio_cache": 0.7,
            "recientes": (),
            "t_fin": T + 82,
            "t_tool": 0.0,
            "t_tools": (),
            "t_turno": T + 80,
            "texto": "Retomo desde el resumen",
            "texto_entero": "Retomo desde el resumen",
            "tok": {"cc": 108000, "cr": 252000, "in": 30, "out": 2000},
            "ultima": "",
            "ult_info": None,
            "ventana_ctx": 190000,
            "compact_por_hora": 1,
            "tokens_desde": 362030,
            "tiempos": (6.0, 76.0, 0.0),
        })


    def test_panel_arma_una_fila_por_sesion_y_por_subagente_con_lo_que_lee_de_cada_seguidor(self):
        self.carpeta_con_los_cinco_casos()
        items = {it["sid"]: it for it in m.Panel(30).recolectar()}
        raiz = self.SESIONES["interactiva"]
        campos = ("est", "grupo", "tipo", "subs", "padre", "worker", "alarmas", "dir", "final", "cuenta", "extra", "fam", "fam_n", "prof", "raiz")
        esperado = {
            raiz: ("espera 1 subagente", 1, "terminal", 1, None, False, [], "/work/app", "", "?", False, raiz, 2, 0, raiz),
            self.SESIONES["headless"]: ("terminado", 3, "headless", 0, None, False, [], "/work/app", "", "?", False, None, 1, 0, self.SESIONES["headless"]),
            self.SESIONES["interrumpida"]: ("interrumpida (Esc)", 2, "terminal", 0, None, False, [], "/work/app", "", "?", False, None, 1, 0,
                                            self.SESIONES["interrumpida"]),
            self.SESIONES["compactada"]: ("en reposo", 4, "terminal", 0, None, False, [], "/work/app", "", "?", False, None, 1, 0,
                                          self.SESIONES["compactada"]),
            "a1b2c3": ("terminando", 1, "⤷ Explore", 0, raiz, False, [], "", "", "?", False, raiz, 2, 1, raiz),
        }
        self.assertEqual({sid: tuple(it[c_] for c_ in campos) for sid, it in items.items()}, esperado)
        for sid, it in items.items():
            with self.subTest(sid=sid):
                self.assertIsInstance(it["s"], m.Seguidor)
                self.assertEqual((it["s"].cwd, it["s"].rama), ("/work/app", "feature/parser"))

    def test_snapshot_publica_los_campos_del_esquema_de_cada_sesion(self):
        self.carpeta_con_los_cinco_casos()
        panel = m.Panel(30)
        panel.recolectar()
        snap = m.snapshot(panel)
        self.assertEqual((snap["version"], sorted(snap)), (1, ["cuentas", "sesiones", "ts", "version"]))
        raiz = self.SESIONES["interactiva"]
        campos = ("id nombre cwd rama cuenta tipo estado grupo alarmas padre familia worker corriendo pregunta final accion actividad "
                  "inicio modelo ctx costo prs modo").split()
        self.assertEqual(len(snap["sesiones"]), 5)
        for sesion in snap["sesiones"]:
            self.assertLessEqual(set(campos), set(sesion))
        filas = {s["id"]: {k: s[k] for k in campos if k not in ("actividad", "inicio")} for s in snap["sesiones"]}
        self.assertEqual(filas[raiz], {
            "id": raiz, "nombre": "Arreglar el parser", "cwd": "/work/app", "rama": "feature/parser", "cuenta": "?", "tipo": "terminal",
            "estado": "espera 1 subagente", "grupo": 1, "alarmas": [], "padre": None, "familia": raiz, "worker": False, "corriendo": False,
            "pregunta": None, "final": "", "accion": "Bash: Run the tests", "modelo": "opus-5-5", "ctx": 5485, "costo": 0.42, "prs": [7],
            "modo": "default"})
        self.assertEqual(filas["a1b2c3"], {
            "id": "a1b2c3", "nombre": "Buscar usos de parse", "cwd": "/work/app", "rama": "feature/parser", "cuenta": "?", "tipo": "⤷ Explore",
            "estado": "terminando", "grupo": 1, "alarmas": [], "padre": raiz, "familia": raiz, "worker": False, "corriendo": False,
            "pregunta": None, "final": "", "accion": "Grep: parse\\(", "modelo": "opus-5-5", "ctx": 2103, "costo": None, "prs": [],
            "modo": "default"})
        self.assertEqual({sid: (s["tipo"], s["estado"], s["ctx"]) for sid, s in filas.items() if sid != raiz and sid != "a1b2c3"},
                         {self.SESIONES["headless"]: ("headless", "terminado", 4064),
                          self.SESIONES["interrumpida"]: ("terminal", "interrumpida (Esc)", 3003),
                          self.SESIONES["compactada"]: ("terminal", "en reposo", 20010)})

    # ── eventos: drenar_eventos() ──
    INICIO = [("session_start", None, None, None), ("prompt", None, None, None)]
    RESPUESTA, FIN_DE_TURNO = ("response", None, None, None), ("turn_end", None, None, None)

    @staticmethod
    def secuencia(eventos):
        return [(e.event_type, e.tool, e.call_id, e.status) for e in eventos]

    def test_drenar_eventos_entrega_la_secuencia_de_cada_transcript_y_despues_queda_vacio(self):
        R, FIN = self.RESPUESTA, self.FIN_DE_TURNO
        esperado = {
            "interactiva": [*self.INICIO, R, ("tool_call", "Read", "toolu_01", None), ("tool_result", "Read", "toolu_01", "ok"), R,
                            ("tool_call", "Edit", "toolu_02", None), ("tool_result", "Edit", "toolu_02", "error"), R,
                            ("tool_call", "Bash", "toolu_03", None), ("tool_result", "Bash", "toolu_03", "ok"), R, FIN],
            "headless": [*self.INICIO, R, ("tool_call", "Bash", "toolu_h1", None), ("tool_result", "Bash", "toolu_h1", "ok"), R,
                         ("final_state", None, None, "terminado"), FIN],
            "interrumpida": [*self.INICIO, R, ("tool_call", "Bash", "toolu_i1", None), ("interrupted", None, None, "interrupted")],
            "compactada": [*self.INICIO, R, FIN, ("prompt", None, None, None), R, FIN, ("compaction", None, None, None),
                           ("prompt", None, None, None), R, FIN],
            "subagente": [*self.INICIO, R, ("tool_call", "Grep", "toolu_s1", None), ("tool_result", "Grep", "toolu_s1", "ok"), R, FIN],
        }
        for nombre, secuencia in esperado.items():
            with self.subTest(nombre):
                s, _ = self.fixture(nombre, subagente=nombre == "subagente")
                eventos = s.drenar_eventos()
                self.assertEqual(self.secuencia(eventos), secuencia)
                self.assertEqual(len({e.event_id for e in eventos}), len(eventos))  # ningún id se repite
                self.assertEqual(s.drenar_eventos(), [])

    def test_un_prompt_emite_un_evento_prompt_con_su_hora_y_la_sesion(self):
        s, f = self.fixture("interactiva")
        (prompt,) = [e for e in s.drenar_eventos() if e.event_type == "prompt"]
        self.assertEqual((prompt.ts, prompt.provider, prompt.session_id, prompt.account), (T, "anthropic", f.stem, None))
        self.assertEqual((prompt.tool, prompt.call_id, prompt.status, prompt.model, prompt.tok_out), (None,) * 5)

    def test_tool_use_y_tool_result_con_error_comparten_call_id_y_el_resultado_trae_la_duracion(self):
        s, _ = self.fixture("interactiva")
        por_id = {(e.event_type, e.call_id): e for e in s.drenar_eventos() if e.call_id}
        llamada, resultado = por_id["tool_call", "toolu_02"], por_id["tool_result", "toolu_02"]
        self.assertEqual((llamada.tool, llamada.category, llamada.ts, llamada.status), ("Edit", "edit", T + 6, None))
        self.assertEqual((resultado.tool, resultado.category, resultado.ts, resultado.status, resultado.dur_ms),
                         ("Edit", "edit", T + 7, "error", 1000))
        self.assertEqual(por_id["tool_result", "toolu_01"].status, "ok")

    def test_una_respuesta_repetida_con_el_mismo_message_id_es_un_solo_response_con_los_contadores_mayores(self):
        s, _ = self.fixture("interactiva")
        respuestas = [e for e in s.drenar_eventos() if e.event_type == "response"]
        self.assertEqual(len(respuestas), 4)  # msg_01 viene en dos líneas
        medidos = [(e.model, e.tok_in, e.tok_cache_read, e.tok_cache_write, e.tok_out, e.ctx) for e in respuestas]
        self.assertEqual(medidos, [("claude-opus-5-5", 3, 0, 5000, 45, 5003), ("claude-opus-5-5", 4, 5000, 300, 60, 5304),
                                   ("claude-opus-5-5", 4, 5300, 100, 30, 5404), ("claude-opus-5-5", 5, 5400, 80, 40, 5485)])

    def test_una_linea_repetida_con_contadores_menores_no_baja_los_de_la_respuesta_aunque_otra_se_haya_colado_en_medio(self):
        s = self.seguir("s1", [user("x", ts=iso(T)), con_uso("m1", iso(T + 1), inp=3, cr=100, cc=5000, out=45),
                               con_uso("m2", iso(T + 2), inp=1, out=5), con_uso("m1", iso(T + 3), inp=2, cr=100, cc=4000, out=20)])
        respuestas = {e.event_id: e for e in s.drenar_eventos() if e.event_type == "response"}
        self.assertEqual(sorted((e.tok_in, e.tok_cache_read, e.tok_cache_write, e.tok_out, e.ctx) for e in respuestas.values()),
                         [(1, 0, 0, 5, 1), (3, 100, 5000, 45, 5103)])

    def test_la_respuesta_que_sigue_creciendo_despues_de_drenar_vuelve_con_el_mismo_id_y_los_contadores_mayores(self):
        f = self.sesion("s1", [user("x", ts=iso(T)), con_uso("m1", iso(T + 1), inp=3, cc=5000, out=20)])
        s = m.Seguidor(f)
        s.actualizar({})
        antes = [e for e in s.drenar_eventos() if e.event_type == "response"]
        with f.open("a") as fh:
            fh.write(json.dumps(con_uso("m1", iso(T + 2), inp=3, cc=5000, out=45)) + "\n")
        s.actualizar({})
        despues = s.drenar_eventos()
        self.assertEqual([(e.event_id, e.tok_out) for e in despues], [(antes[0].event_id, 45)])
        self.assertEqual(antes[0].tok_out, 20)

    def test_un_transcript_reanudado_que_recopia_la_historia_no_duplica_eventos_ni_cambia_sus_ids(self):
        s, f = self.fixture("interactiva")
        originales = s.drenar_eventos()
        lineas = f.read_text().splitlines(keepends=True)
        nueva = {"type": "user", "uuid": "ff000000-0000-4000-8000-000000000001", "timestamp": iso(T + 100), "entrypoint": "cli",
                 "message": {"role": "user", "content": "una cosa más"}}
        f.write_text("".join(lineas) + "".join(lineas[:12]) + json.dumps(nueva) + "\n")
        reanudado = m.Seguidor(f)
        reanudado.actualizar({})
        eventos = reanudado.drenar_eventos()
        self.assertEqual([e.event_id for e in eventos[:len(originales)]], [e.event_id for e in originales])
        self.assertEqual(self.secuencia(eventos[len(originales):]), [("prompt", None, None, None)])

    def test_una_entrada_sin_uuid_se_identifica_por_su_posicion_en_el_archivo_y_con_uuid_no_depende_de_ella(self):
        entradas = [user("hola", ts=iso(T)), user("hola", ts=iso(T)), user("hola", ts=iso(T))]  # mismo contenido, distinto offset
        f = self.sesion("s1", entradas)
        completo = m.Seguidor(f)
        completo.actualizar({})
        ids = [e.event_id for e in completo.drenar_eventos() if e.event_type == "prompt"]
        self.assertEqual(len(set(ids)), 3)
        lineas = f.read_text().splitlines(keepends=True)
        g = self.proj / "s2.jsonl"  # la lectura a pedazos (con una línea a medias) ve las mismas posiciones
        g.write_text(lineas[0] + lineas[1][:10])
        incremental = m.Seguidor(g)
        incremental.actualizar({})
        g.write_text("".join(lineas[:2]) + lineas[2][:20])
        incremental.actualizar({})
        g.write_text("".join(lineas))
        incremental.actualizar({})
        otra = m.Seguidor(self.proj / "s2.jsonl")
        otra.actualizar({})
        self.assertEqual([e.event_id for e in otra.drenar_eventos() if e.event_type == "prompt"],
                         [e.event_id for e in incremental.drenar_eventos() if e.event_type == "prompt"])
        s, h = self.fixture("interactiva")
        con_uuid = [e.event_id for e in s.drenar_eventos()]
        h.write_text(json.dumps({"type": "ai-title", "aiTitle": "otro"}) + "\n" + h.read_text())  # todo corre un poco más abajo
        desplazado = m.Seguidor(h)
        desplazado.actualizar({})
        self.assertEqual([e.event_id for e in desplazado.drenar_eventos()], con_uuid)

    def test_ningun_evento_lleva_texto_ni_argumentos(self):
        campos = [fld.name for fld in dataclasses.fields(m.Evento)]
        self.assertEqual(campos, ["event_id", "ts", "provider", "account", "session_id", "event_type", "tool", "call_id", "status",
                                  "model", "tok_in", "tok_cache_read", "tok_cache_write", "tok_out", "ctx", "dur_ms", "category"])
        total = 0
        for nombre in ("interactiva", "headless", "interrumpida", "compactada"):
            with self.subTest(nombre):
                s, f = self.fixture(nombre)
                self.assertIn(CENTINELA_TEXTO, f.read_text())  # el fixture lo lleva en el prompt, la respuesta, un argumento o una salida
                eventos = s.drenar_eventos()
                total += len(eventos)
                self.assertEqual([e for e in eventos if CENTINELA_TEXTO in repr(e)], [])
        self.assertGreater(total, 20)

    def test_api_error_pregunta_y_estado_final_emiten_su_evento_sin_texto(self):
        pregunta = {"questions": [{"question": "SENTINELA-pregunta ¿sigo?", "options": [{"label": "SENTINELA-si"}]}]}
        error_final = {"type": "assistant", "isApiErrorMessage": True, "message": {"content": [{"type": "text", "text": "SENTINELA-api"}]}}
        s = self.seguir("s1", [user("x", ts=iso(T)), {"type": "system", "subtype": "api_error", "timestamp": iso(T + 1)},
                               tool("q1", "AskUserQuestion", pregunta), resultado("q1"), error_final,
                               user("otra", ts=iso(T + 5)), tool("f1", "StructuredOutput", {"estado": "bloqueado", "respuesta": "SENTINELA-r"}),
                               user("otra", ts=iso(T + 9)), tool("f2", "StructuredOutput", {"estado": "SENTINELA-libre"})])
        eventos = s.drenar_eventos()
        self.assertEqual(self.secuencia(eventos), [
            *self.INICIO, ("api_error", None, None, "error"), ("tool_call", "AskUserQuestion", "q1", None),
            ("waiting_input", "AskUserQuestion", "q1", "pending"), ("tool_result", "AskUserQuestion", "q1", "ok"),
            ("api_error", None, None, "error"), ("prompt", None, None, None), ("final_state", None, None, "bloqueado"), ("turn_end", None, None, None),
            ("prompt", None, None, None), ("final_state", None, None, None), ("turn_end", None, None, None)])
        self.assertEqual([e for e in eventos if CENTINELA_TEXTO in repr(e)], [])

    def test_un_permiso_denegado_es_denied_y_cualquier_otro_error_es_error(self):
        s = self.seguir("s1", [user("x"), tool("t1", "Bash", {"command": "rm x"}),
                               resultado_con("t1", "The user doesn't want to proceed with this tool use. The tool use was rejected.", error=True),
                               tool("t2", "Bash", {"command": "false"}), resultado_con("t2", "exit 1", error=True)])
        self.assertEqual([e.status for e in s.drenar_eventos() if e.event_type == "tool_result"], ["denied", "error"])

    def test_pedir_que_apruebes_el_plan_tambien_es_esperar_tu_respuesta(self):
        s = self.seguir("s1", [user("x"), tool("p1", "ExitPlanMode", {"plan": "SENTINELA-plan"})])
        self.assertEqual(self.secuencia([e for e in s.drenar_eventos() if e.event_type == "waiting_input"]),
                         [("waiting_input", "ExitPlanMode", "p1", "pending")])

    def test_los_eventos_sin_drenar_tienen_tope_y_se_cuenta_lo_descartado(self):
        extra = 100
        s = self.seguir("s1", [user("x", ts=iso(T)), *[tool(f"t{i}", "Read") for i in range(m.EVENTOS_MAX + extra)]])
        self.assertEqual(s.eventos_perdidos, 2 + extra)  # session_start, prompt y 100 tool_call de más: los más viejos
        eventos = s.drenar_eventos()
        self.assertEqual((len(eventos), eventos[-1].call_id), (m.EVENTOS_MAX, f"t{m.EVENTOS_MAX + extra - 1}"))
        self.assertEqual(eventos[0].call_id, f"t{extra}")  # el más viejo que queda
        self.assertEqual(s.drenar_eventos(), [])

    def test_leer_por_tramos_de_bytes_da_el_mismo_estado_y_los_mismos_eventos_que_de_una_vez(self):
        for nombre in ("interactiva", "compactada"):
            with self.subTest(nombre):
                entero, f = self.fixture(nombre)
                por_tramos = m.Seguidor(f)
                while por_tramos.offset < f.stat().st_size:
                    antes = por_tramos.offset
                    por_tramos.actualizar({}, tope=100)
                    self.assertLessEqual(por_tramos.offset - antes, 100)
                ahora = f.stat().st_mtime + 10
                self.assertEqual(self.contrato(por_tramos, ahora), self.contrato(entero, ahora))
                self.assertEqual(por_tramos.drenar_eventos(), entero.drenar_eventos())

    def test_los_eventos_y_las_relaciones_no_llevan_diccionario_por_instancia(self):
        self.assertEqual((hasattr(m.Evento, "__slots__"), hasattr(m.Relacion, "__slots__")), (True, True))

    def test_cada_herramienta_cae_en_su_categoria(self):
        nombres = {"Read": "read", "Glob": "read", "Grep": "read", "Edit": "edit", "Write": "edit", "MultiEdit": "edit",
                   "NotebookEdit": "edit", "Bash": "shell", "WebFetch": "web", "WebSearch": "web", "Agent": "agent", "Task": "agent",
                   "mcp__servidor__consulta": "other", "TodoWrite": "other"}
        s = self.seguir("s1", [user("x", ts=iso(T)), *[tool(f"t{i}", n) for i, n in enumerate(nombres)]])
        self.assertEqual({e.tool: e.category for e in s.drenar_eventos() if e.event_type == "tool_call"}, nombres)

    def test_los_eventos_llevan_la_cuenta_que_el_panel_fijo_despues_de_leer(self):
        for cuenta, esperada in (("delegate", "delegate"), ("", None), (None, None)):
            with self.subTest(cuenta=cuenta):
                s, _ = self.fixture("headless")
                s.cuenta_u = cuenta
                self.assertEqual({e.account for e in s.drenar_eventos()}, {esperada})


class FuentesDeSesiones(Base):
    """La lista de fuentes por la que el panel descubre sesiones: hoy solo Claude Code."""

    def test_la_fuente_de_claude_descubre_sesiones_y_subagentes_recientes_como_referencias(self):
        self.carpeta_con_los_cinco_casos()
        fuente = m.FuenteClaude()
        self.assertEqual((fuente.provider, fuente.disponible()), ("anthropic", True))
        refs = fuente.descubrir(time.time() - 600)
        self.assertEqual(sorted(r.session_id for r in refs), sorted([*self.SESIONES.values(), "agent-a1b2c3"]))
        for r in refs:
            self.assertIsInstance(r, m.RefSesion)
            self.assertEqual((r.provider, r.account, Path(r.locator).stem, r.mtime), ("anthropic", None, r.session_id, Path(r.locator).stat().st_mtime))
        self.assertEqual(fuente.descubrir(time.time()), [])  # nada más nuevo que ahora

    def test_un_transcript_viejo_se_descubre_solo_si_su_proceso_sigue_vivo(self):
        f = self.sesion(RAIZ, [user("x")], edad_s=3 * 86400)
        fuente = m.FuenteClaude()
        desde = time.time() - 600
        self.assertEqual(fuente.descubrir(desde), [])
        self.assertEqual([r.locator for r in fuente.descubrir(desde, vivos={RAIZ})], [str(f)])
        self.assertEqual(fuente.descubrir(desde, vivos={"otra-sesion"}), [])

    def test_sin_carpeta_de_proyectos_la_fuente_no_esta_disponible_y_el_refresco_sigue(self):
        m.PROJECTS = self.tmp / "no-existe"
        fuente = m.FuenteClaude()
        self.assertEqual((fuente.disponible(), fuente.descubrir(0)), (False, []))
        p = m.Panel(30)
        self.assertEqual(p.recolectar(), [])
        self.assertEqual(p.recolectar(), [])

    def test_el_panel_solo_ve_lo_que_descubren_sus_fuentes(self):
        self.carpeta_con_los_cinco_casos()
        solo = self.SESIONES["headless"]

        class SoloUna(m.FuenteClaude):
            def descubrir(self, desde_ts, vivos=()):
                return [r for r in super().descubrir(desde_ts, vivos) if r.session_id == solo]
        p = m.Panel(30)
        p.fuentes = [SoloUna()]
        self.assertEqual([it["sid"] for it in p.recolectar()], [solo])
        p.fuentes = []
        self.assertEqual(p.recolectar(), [])

    def test_una_fuente_no_disponible_no_se_consulta_y_las_demas_siguen(self):
        self.carpeta_con_los_cinco_casos()

        class Ausente:
            provider = "otro"
            consultas = 0

            def disponible(self):
                return False

            def descubrir(self, desde_ts, vivos=()):
                Ausente.consultas += 1
                raise AssertionError("no debería consultarse")
        p = m.Panel(30)
        p.fuentes = [Ausente(), *p.fuentes]
        self.assertEqual(len(p.recolectar()), 5)
        self.assertEqual(Ausente.consultas, 0)

    def test_la_fuente_declara_sus_relaciones_nativas_y_las_del_registro_con_confianza_alta(self):
        self.carpeta_con_los_cinco_casos()
        raiz, headless, interrumpida = (self.SESIONES[n] for n in ("interactiva", "headless", "interrumpida"))
        (self.runs / "padres.tsv").write_text(
            f"{hace(100)}\t{raiz}\t{headless}\timplementar\t/r\n{hace(90)}\t{interrumpida}\t{headless}\treply\t/r\n"
            f"{hace(80)}\tsin-padre\t{interrumpida}\timplementar\t/r\n")  # un reply no es una relación, sin-padre no es nadie
        fuente = m.FuenteClaude()
        refs = fuente.descubrir(time.time() - 600)
        self.assertEqual(sorted(fuente.relaciones(refs), key=lambda r: r.child_session_id), [
            m.Relacion("anthropic", headless, "anthropic", raiz, "registry", "high"),
            m.Relacion("anthropic", "a1b2c3", "anthropic", raiz, "native", "high")])
        self.assertEqual([r.child_session_id for r in fuente.relaciones([])], [headless])  # lo nativo sale de las refs que se le dan

    def test_cada_relacion_se_une_con_un_item_y_con_una_sesion_del_json_por_su_id(self):
        self.carpeta_con_los_cinco_casos()
        p = m.Panel(30)
        p.recolectar()
        fuente = m.FuenteClaude()
        hijos = {r.child_session_id for r in fuente.relaciones(fuente.descubrir(time.time() - 600))}
        self.assertEqual(hijos, {"a1b2c3"})
        self.assertLessEqual(hijos, {it["sid"] for it in p.items})
        self.assertLessEqual(hijos, {s["id"] for s in m.snapshot(p)["sesiones"]})

    def test_cada_origen_de_una_relacion_tiene_su_confianza(self):
        self.assertEqual(m.CONFIANZA, {"native": "high", "registry": "high", "agent_view": "medium", "env": "medium", "process": "low"})

    def test_cada_item_y_cada_sesion_del_json_trae_su_proveedor(self):
        self.carpeta_con_los_cinco_casos()
        p = m.Panel(30)
        items = p.recolectar()
        self.assertEqual({it["proveedor"] for it in items}, {"anthropic"})
        self.assertEqual({it["s"].proveedor for it in items}, {"anthropic"})
        sesiones = m.snapshot(p)["sesiones"]
        self.assertEqual((len(sesiones), {s["proveedor"] for s in sesiones}), (5, {"anthropic"}))
        self.assertEqual(m.snapshot(p)["version"], 1)  # aditivo: el esquema no cambia de versión

    def test_el_subagente_cuelga_de_su_sesion_con_origen_native_y_el_resto_sin_padre_no_tiene_origen(self):
        self.carpeta_con_los_cinco_casos()
        p = m.Panel(30)
        items = {it["sid"]: it for it in p.recolectar()}
        self.assertEqual({sid: it["padre_origen"] for sid, it in items.items()},
                         {"a1b2c3": "native", **{sid: None for sid in self.SESIONES.values()}})
        self.assertEqual({s["id"]: s["padre_origen"] for s in m.snapshot(p)["sesiones"]}, {sid: it["padre_origen"] for sid, it in items.items()})

    def test_un_archivo_ilegible_tambien_trae_su_proveedor(self):
        self.sesion(RAIZ, [user("x")])
        p = m.Panel(30)
        with mock.patch.object(m, "clasificar", side_effect=ValueError("roto")):
            (it,) = p.recolectar()
        self.assertEqual((it["est"], it["proveedor"]), ("ilegible", "anthropic"))


class Recoleccion(Base):
    def test_familias_worker_y_subagente(self):
        raiz, hijo = "a" * 8 + "-0000-0000-0000-000000000000", "b" * 8 + "-0000-0000-0000-000000000000"
        self.sesion(raiz, [user("orquesta")])
        self.sesion(hijo, [user("tarea", entry="sdk-cli")])
        (self.runs / "padres.tsv").write_text(f"2026-12-08T10:00:00Z\t{raiz}\t{hijo}\timplementar\t/r\n")
        sub = self.proj / raiz / "subagents"
        sub.mkdir(parents=True)
        (sub / "agent-cafe.jsonl").write_text(json.dumps(user("busca")) + "\n")
        (sub / "agent-cafe.meta.json").write_text(json.dumps({"agentType": "Explore", "description": "buscar"}))
        p = m.Panel(30)
        its = {it["sid"]: it for it in p.recolectar()}
        self.assertEqual(its[hijo]["padre"], raiz)
        self.assertEqual(its["cafe"]["padre"], raiz)
        self.assertEqual({its[x]["fam"] for x in (raiz, hijo, "cafe")}, {raiz})
        self.assertEqual(its[hijo]["tipo"], "worker implementar")

    def test_subagente_que_cierra_su_turno_esta_terminando_y_no_en_reposo(self):
        self.sesion(RAIZ, [user("orquesta")])
        sub = self.proj / RAIZ / "subagents"
        sub.mkdir(parents=True)
        (sub / "agent-cafe.jsonl").write_text("".join(json.dumps(e) + "\n" for e in (user("busca"), texto("encontré tres usos"))))
        (sub / "agent-cafe.meta.json").write_text(json.dumps({"agentType": "Explore", "description": "buscar"}))
        its = {it["sid"]: it for it in m.Panel(30).recolectar()}
        self.assertEqual((its["cafe"]["est"], its["cafe"]["grupo"]), ("terminando", 1))

    def test_proceso_vivo_se_muestra_aunque_no_escriba_hace_rato(self):
        sid = "c" * 8 + "-0000-0000-0000-000000000000"
        self.sesion(sid, [user("espera CI", entry="sdk-cli")], edad_s=3 * 3600)
        m.en_curso = lambda: f"claude -p hola --session-id {sid}"
        self.assertIn(sid, {it["sid"] for it in m.Panel(30).recolectar()})

    def test_sesion_vieja_sin_proceso_queda_fuera(self):
        self.sesion("d" * 8 + "-0000-0000-0000-000000000000", [user("viejo")], edad_s=3 * 3600)
        self.assertEqual(m.Panel(30).recolectar(), [])


class Avisos(Base):
    def test_motivos_no_cambian_con_el_tiempo(self):
        f = self.sesion("s1", [user("x"), tool("b1", "Bash", {"command": "npm test"})], edad_s=m.STALL_S + 60)
        s = m.Seguidor(f)
        s.actualizar({})
        it = lambda: dict(zip(("est", "grupo", "alarmas"), self.estado(s)), s=s)
        primero = m.motivos(it())
        os.utime(f, (time.time() - m.STALL_S - 400,) * 2)
        s.actualizar({})
        self.assertEqual(m.motivos(it()), primero)
        self.assertIn("¿colgado?", primero)

    def test_loop_que_sigue_creciendo_avisa_una_sola_vez(self):
        ent = [user("x")]
        claves = []
        for k in range(5):
            ent += [tool(f"t{k}", "Bash", {"command": "ls"}), resultado(f"t{k}")]
            s = self.seguir("s1", ent)
            if k >= 2:
                claves.append(m.motivos(dict(zip(("est", "grupo", "alarmas"), self.estado(s)), s=s)))
        self.assertEqual(claves, [{"loop"}] * 3)

    def test_pr_y_compactar_son_motivos(self):
        s = self.seguir("s1", [{"type": "pr-link", "prNumber": 7}, user("x"), tool("t1", "Read", ctx=950_000)])
        mot = m.motivos(dict(zip(("est", "grupo", "alarmas"), self.estado(s)), s=s))
        self.assertIn("abrió PR #7", mot)
        self.assertIn("compactar el contexto", mot)


class SenalesQueEnganaban(Base):
    """Errores encontrados por el análisis de UI/UX (2026-12-08): cada señal falsa tiene su test."""

    def sondeo(self, errores=False, n=4):
        ent = [user("espera CI", entry="sdk-cli")]
        for k in range(n):
            ent += [tool(f"t{k}", "Bash", {"command": "for i in $(seq 1 19); do sleep 30; done; gh pr checks 12"}, entry="sdk-cli"),
                    resultado(f"t{k}", error=errores)]
        return ent

    def test_sondeo_de_ci_no_es_loop(self):
        s = self.seguir("s1", self.sondeo())
        est, _, alarmas = self.estado(s)
        self.assertFalse(any(a.startswith("LOOP") for a in alarmas))
        self.assertEqual(s.loop, 0)
        self.assertEqual(s.sondeo, 4)

    def test_sondeo_que_falla_sigue_siendo_loop(self):
        s = self.seguir("s1", self.sondeo(errores=True))
        self.assertIn("LOOP×4", self.estado(s)[2])

    def test_bash_dentro_de_su_tiempo_maximo_no_es_colgado(self):
        s = self.seguir("s1", [user("x"), tool("b1", "Bash", {"command": "npm run test:lentos", "timeout": 600000})], edad_s=400)
        self.assertNotIn("¿colgado?", self.estado(s)[2])

    def test_bash_pasado_su_tiempo_maximo_es_colgado(self):
        s = self.seguir("s1", [user("x"), tool("b1", "Bash", {"command": "npm run test:lentos", "timeout": 120000})], edad_s=400)
        self.assertIn("¿colgado?", self.estado(s)[2])

    def test_respuesta_vieja_no_tapa_a_un_worker_que_corre(self):
        raiz, hijo = "a" * 8 + "-0000-0000-0000-000000000000", "b" * 8 + "-0000-0000-0000-000000000000"
        self.sesion(raiz, [user("orquesta")])
        ent = [user("tarea", entry="sdk-cli")] + [tool(f"t{k}", "Bash", {"command": "ls"}, entry="sdk-cli") for k in range(3)]
        self.sesion(hijo, ent)
        (self.runs / "padres.tsv").write_text(f"2026-12-08T10:00:00Z\t{raiz}\t{hijo}\timplementar\t/r\n")
        (self.runs / f"{hijo}.jsonl").write_text(json.dumps({"structured_output": {"estado": "terminado", "respuesta": "turno anterior"}}) + "\n")
        m.en_curso = lambda: f"claude -p sigue --resume {hijo}"
        it = next(x for x in m.Panel(30).recolectar() if x["sid"] == hijo)
        self.assertEqual(it["final"], "")

    def test_espera_terminada_se_sigue_viendo_como_espera_en_carriles(self):
        s = self.seguir("s1", [user("x"), tool("b1", "Bash", {"command": "sleep 120"}), resultado("b1")])
        self.assertTrue(s.nodos[-1]["espera"])

    def test_carril_dibuja_espera_terminada_como_espera(self):
        iso = lambda seg: time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - seg))
        self.sesion("s1", [user("x", ts=iso(600)),
                           tool("b1", "Bash", {"command": "sleep 300"}) | {"timestamp": iso(590)},
                           resultado("b1") | {"timestamp": iso(290)}, texto("ok") | {"timestamp": iso(280)}])
        p = m.Panel(30)
        p.recolectar()
        carril = sin_color(next(l for l in p.dib_carriles(p.items, 170, 40, False, time.time()) if "s1" in l))
        self.assertIn("▒", carril)
        self.assertNotIn("█", carril)

    def test_mensajes_internos_no_son_pedidos(self):
        s = self.seguir("s1", [user("tarea real", entry="sdk-cli"),
                              user("[structured-output-enforce] You MUST call the StructuredOutput tool", entry="sdk-cli")])
        self.assertEqual([t for _, t in s.prompts], ["tarea real"])

    def test_conversacion_estado_por_orden_absoluto_en_sesiones_largas(self):
        raiz, hijo = "a" * 8 + "-0000-0000-0000-000000000000", "b" * 8 + "-0000-0000-0000-000000000000"
        self.sesion(raiz, [user("orquesta")])
        relleno = [texto(f"paso {k}", stop=None, entry="sdk-cli") for k in range(230)]
        ent = ([user("tarea", entry="sdk-cli"), tool("f1", "StructuredOutput", {}, entry="sdk-cli")] + relleno
               + [user("sigue", entry="sdk-cli"), tool("f2", "StructuredOutput", {}, entry="sdk-cli") | {"timestamp": "2026-12-08T11:00:00Z"}])
        self.sesion(hijo, ent)
        (self.runs / "padres.tsv").write_text(f"2026-12-08T10:00:00Z\t{raiz}\t{hijo}\timplementar\t/r\n")
        (self.runs / f"{hijo}.jsonl").write_text("".join(json.dumps({"structured_output": {"estado": e}}) + "\n" for e in ("pregunta", "terminado")))
        p = m.Panel(30)
        p.recolectar()
        txt = sin_color("\n".join(p.dib_conversacion(next(x for x in p.items if x["sid"] == raiz), 160, 40, time.time())))
        self.assertIn("terminado", txt)
        self.assertNotIn("pregunta", txt)

    def test_compactar_no_aplica_a_headless(self):
        s = self.seguir("s1", [user("x", entry="sdk-cli"), tool("t1", "Read", entry="sdk-cli", ctx=950_000)])
        self.assertNotIn("compactar", self.estado(s)[2])

    def test_cabecera_no_pasa_el_ancho(self):
        self.sesion("f" * 8 + "-0000-0000-0000-000000000000", [user("x")])
        p = m.Panel(30)
        p.uso.datos = {"principal": m.Uso._leer(Uso.SALIDA, 0), "delegate": m.Uso._leer(Uso.SALIDA, 0)}
        p.recolectar()
        for W in (80, 100, 120):
            cab, uso = p.pantalla(W, 40)[:2]
            self.assertLessEqual(len(sin_color(cab)), W, W)
            self.assertLessEqual(len(sin_color(uso)), W, W)

    def test_notificacion_con_el_nombre_jaiv(self):
        llamadas = []
        original = m.subprocess.run
        m.subprocess.run = lambda args, **kw: llamadas.append(args)
        try:
            m.notificar("hola")
        finally:
            m.subprocess.run = original
        self.assertIn("jAIv", " ".join(llamadas[0]))


RAIZ, HIJO = "a" * 8 + "-0000-0000-0000-000000000000", "b" * 8 + "-0000-0000-0000-000000000000"


class Identidad(Base):
    """A3 del análisis de UI/UX: que cada agente se reconozca por nombre, repo y rol."""

    def test_titulo_sin_prefijos_de_brief(self):
        casos = {
            "Eres el maker de F2b de E3 núcleo. Tu brief completo está en…": "maker de F2b de E3 núcleo",
            "TAREA P16: llevar a la rama beta el fix. Después corre tests": "llevar a la rama beta el fix",
            "Tarea: frente 2, OLA 0, PR 0.3\nmás detalle": "frente 2, OLA 0, PR 0.3",
            "arregla el login": "arregla el login",
        }
        for pedido, esperado in casos.items():
            s = self.seguir("s1", [user(pedido)])
            self.assertEqual(m.titulo_de({"s": s, "desc": ""}), esperado, pedido)

    def test_ai_title_gana_y_subagente_usa_su_descripcion(self):
        s = self.seguir("s1", [{"type": "ai-title", "aiTitle": "Arreglar login"}, user("Eres el maker de X")])
        self.assertEqual(m.titulo_de({"s": s, "desc": ""}), "Arreglar login")
        self.assertEqual(m.titulo_de({"s": self.seguir("s2", [user("x")]), "desc": "buscar el test"}), "buscar el test")

    def test_repo_de_un_worktree(self):
        self.assertEqual(m.repo_de("/home/alice/code/acme-api.wt/fix-login"), "acme-api")
        self.assertEqual(m.repo_de("/home/alice/code/acme-api"), "acme-api")

    def familia(self):
        self.sesion(RAIZ, [{"type": "ai-title", "aiTitle": "Handoff setup"}, user("orquesta"), texto("listo")])
        self.sesion(HIJO, [{"type": "session-owner", "accountUuid": "x"}, user("Eres el maker de F2b. Más", entry="sdk-cli"),
                           {"type": "pr-link", "prNumber": 1592, "prRepository": "acme/acme-api"},
                           tool("b1", "Bash", {"command": "ls"}, entry="sdk-cli")])
        (self.runs / "padres.tsv").write_text(f"2026-12-08T10:00:00Z\t{RAIZ}\t{HIJO}\timplementar\t/r\n")
        p = m.Panel(30)
        p.recolectar()
        return p, {it["sid"]: it for it in p.items}

    def test_tarjeta_de_worker_con_nombre_rol_familia_y_pr(self):
        p, its = self.familia()
        color, titulo, lineas, _ = p.lineas_de(its[HIJO], time.time())
        texto_tarjeta = "\n".join(t for t, _ in lineas)
        self.assertEqual(titulo, "maker de F2b")
        self.assertTrue(lineas[0][0].startswith("repo"), lineas[0][0])  # cwd de prueba: /r/repo
        self.assertIn(HIJO[:8], lineas[0][0])
        self.assertNotIn("bypass", lineas[0][0])
        self.assertIn("↳ de «Handoff setup»", texto_tarjeta)
        self.assertIn("#1592 acme-api", texto_tarjeta)
        self.assertEqual(p.borde_derecho(its[HIJO]), "implementar · opus")

    def test_worker_cerrado_sin_respuesta_no_cuenta_como_entrega(self):
        p, its = self.familia()  # sin proceso vivo ni resultado en runs/
        _, _, lineas, _ = p.lineas_de(its[RAIZ], time.time())
        texto_tarjeta = "\n".join(t for t, _ in lineas)
        self.assertIn("1 sin resultado", texto_tarjeta)
        self.assertNotIn("entregaron", texto_tarjeta)

    def test_orquestador_resume_a_sus_hijos(self):
        m.en_curso = lambda: f"claude -p tarea --session-id {HIJO}"  # el worker está corriendo
        p, its = self.familia()
        _, _, lineas, _ = p.lineas_de(its[RAIZ], time.time())
        self.assertIn("orquesta 1: 1 trabajando", "\n".join(t for t, _ in lineas))


class Bandeja(Base):
    """A1 del análisis de UI/UX: qué te necesita, una línea por asunto, con salto directo."""

    def panel(self, uso=None):
        p = m.Panel(30)
        p.uso.datos = uso or {}
        p.recolectar()
        return p

    def test_sin_pendientes_la_bandeja_esta_vacia(self):
        self.sesion("s1", [user("x"), tool("t1", "Read")])
        self.assertEqual(self.panel().bandeja(), [])

    def test_pregunta_pendiente_entra_con_su_texto(self):
        q = {"questions": [{"question": "¿Despliego?", "options": [{"label": "Sí"}]}]}
        self.sesion("s1", [user("x"), tool("q1", "AskUserQuestion", q)])
        (entrada,) = self.panel().bandeja()
        self.assertIn("te pregunta", entrada["texto"])
        self.assertIn("¿Despliego?", entrada["texto"])
        self.assertEqual(entrada["sid"], "s1")

    def test_worker_bloqueado_entra_con_su_respuesta_y_sugiere_responder(self):
        self.sesion(RAIZ, [user("orquesta"), tool("t1", "Read")])
        self.sesion(HIJO, [user("tarea", entry="sdk-cli"), tool("so", "StructuredOutput", {}, entry="sdk-cli")])
        (self.runs / "padres.tsv").write_text(f"2026-12-08T10:00:00Z\t{RAIZ}\t{HIJO}\timplementar\t/r\n")
        (self.runs / f"{HIJO}.jsonl").write_text(json.dumps({"structured_output": {"estado": "bloqueado", "respuesta": "No sé el resultado del CI"}}) + "\n")
        (entrada,) = self.panel().bandeja()
        self.assertIn("bloqueado", entrada["texto"])
        self.assertIn("No sé el resultado del CI", entrada["texto"])
        self.assertEqual(entrada["tecla"], "r responder")

    def test_orquestador_en_reposo_con_workers_entregados_no_entra_en_la_bandeja(self):
        self.sesion(RAIZ, [user("orquesta"), texto("listo")])
        self.sesion(HIJO, [user("tarea", entry="sdk-cli"), tool("so", "StructuredOutput", {}, entry="sdk-cli")])
        (self.runs / "padres.tsv").write_text(f"2026-12-08T10:00:00Z\t{RAIZ}\t{HIJO}\timplementar\t/r\n")
        (self.runs / f"{HIJO}.jsonl").write_text(json.dumps({"structured_output": {"estado": "terminado", "respuesta": "ok"}}) + "\n")
        self.assertEqual(self.panel().bandeja(), [])

    def test_cuenta_agotada_con_lectura_vieja_dice_de_hace_cuanto_es_en_la_linea_de_uso(self):
        for edad_s, dice in ((30, False), (1200, True)):
            linea = sin_color(self.panel(uso={"principal": m.Uso._leer(Uso.SALIDA, time.time() - edad_s)}).linea_uso(250))
            self.assertIn("AGOTADA", linea)
            self.assertEqual("hace 20m" in linea, dice, edad_s)

    def estado_en_tarjeta(self, entradas):
        self.sesion("s1", entradas)
        p = self.panel()
        return sin_color(p.lineas_de(p.items[0], time.time())[2][1][0])

    def detalle_de(self, entradas):
        self.sesion("s1", entradas)
        p = self.panel()
        p.detalle = "s1"
        return p, "\n".join(sin_color(l) for l in p.dib_detalle(120, 40, time.time()))

    def test_el_detalle_dice_cuanto_te_esperó_y_cuantas_veces_y_las_tarjetas_no(self):
        base = time.time() - 3600
        p, txt = self.detalle_de([user("a", ts=iso(base)), con_uso("m1", iso(base + 10)), user("b", ts=iso(base + 190)),
                                  con_uso("m2", iso(base + 200)), user("c", ts=iso(base + 380)), con_uso("m3", iso(base + 390))])
        self.assertIn("esperándote 6m · 2 veces", txt)
        self.assertNotIn("esperándote", "\n".join(t for t, _ in p.lineas_de(p.items[0], time.time())[2]))
        p, txt = self.detalle_de([user("a", ts=iso(base)), con_uso("m1", iso(base + 10)), user("b", ts=iso(base + 70)), con_uso("m2", iso(base + 80))])
        self.assertIn("esperándote 1m · 1 vez", txt)

    def test_sin_esperas_el_detalle_no_dice_nada(self):
        _, txt = self.detalle_de([user("a"), tool("t1", "Read")])
        self.assertNotIn("esperándote", txt)

    def test_el_detalle_dice_con_que_version_de_claude_code_corre_la_sesion(self):
        _, txt = self.detalle_de([{**user("a"), "version": "2.1.200"}, tool("t1", "Read")])
        self.assertIn("claude 2.1.200", txt)
        _, txt = self.detalle_de([user("a"), tool("t1", "Read")])  # un transcript sin versión no inventa una
        self.assertNotIn("claude 2", txt)

    def test_la_tarjeta_dice_desde_cuando_te_espera(self):
        q = {"questions": [{"question": "¿Despliego?", "options": [{"label": "Sí"}]}]}
        casos = {"fin de turno con pregunta": [user("x"), {**texto("¿Sigo?"), "timestamp": hace(180)}],
                 "pregunta": [user("x"), {**tool("q1", "AskUserQuestion", q), "timestamp": hace(300)}]}
        for nombre, entradas in casos.items():
            with self.subTest(nombre):
                linea = self.estado_en_tarjeta(entradas)
                self.assertRegex(linea, r"· esperando [35]m$")
                self.assertNotIn("hace", linea)

    def test_tras_contestar_la_tarjeta_ya_no_dice_que_esperas(self):
        self.sesion("s1", [user("x"), {**texto("¿Sigo?"), "timestamp": hace(180)}])
        p = self.panel()
        self.assertIn("esperando", sin_color(p.lineas_de(p.items[0], time.time())[2][1][0]))
        p.replies["s1"] = (None, None)  # ya contestaste: el proceso todavía no se ve
        self.assertNotIn("esperando", sin_color(p.lineas_de(p.items[0], time.time())[2][1][0]))

    def test_lo_que_trabaja_no_dice_que_espera(self):
        linea = self.estado_en_tarjeta([user("x"), {**tool("t1", "Read"), "timestamp": hace(180)}])
        self.assertIn("hace", linea)
        self.assertNotIn("esperando", linea)

    def test_salud_aparte_de_la_bandeja(self):
        ent = [user("x")]
        for k in range(3):
            ent += [tool(f"t{k}", "Bash", {"command": "ls"}), resultado(f"t{k}")]
        self.sesion("s1", ent + [tool("t9", "Read", ctx=900_000)])
        p = self.panel()
        self.assertEqual(p.bandeja(), [])
        self.assertIn("s1", p.salud())

    def test_tecla_numero_salta_al_asunto(self):
        self.sesion("s1", [user("x"), tool("q1", "AskUserQuestion", {"questions": [{"question": "¿?"}]})])
        p = self.panel()
        p.saltar(1)
        self.assertEqual(p.detalle, "s1")

    def test_bandeja_se_dibuja_arriba_y_el_click_de_tarjetas_sigue_funcionando(self):
        self.sesion("s1", [user("x"), tool("q1", "AskUserQuestion", {"questions": [{"question": "¿Despliego?"}]})])
        self.sesion("s2", [user("y"), tool("t1", "Read")])
        p = self.panel()
        lineas = [sin_color(l) for l in p.pantalla(170, 50)]
        self.assertIn("TE NECESITAN (1)", lineas[2])
        self.assertIn("1", {t for *_, t in p.zonas})
        x0, x1, y0, y1, i = p.rects[0]
        self.assertTrue(sin_color(p.pantalla(170, 50)[y0 - 1]).startswith("╭"))

    def preguntas(self, esperas):
        """sid → (hace cuántos segundos preguntó, hace cuántos escribió el archivo)."""
        q = {"questions": [{"question": "¿Despliego?", "options": [{"label": "Sí"}]}]}
        for sid, (espera_s, mtime_s) in esperas.items():
            self.sesion(sid, [user("x"), {**tool("q1", "AskUserQuestion", q), "timestamp": hace(espera_s)}], edad_s=mtime_s)

    def test_la_bandeja_titula_cuantos_te_necesitan_y_hace_cuanto_el_mas_antiguo(self):
        self.preguntas({"s1": (300, 10), "s2": (720, 60)})
        lineas = [sin_color(l) for l in self.panel().pantalla(170, 50)]
        self.assertIn("TE NECESITAN (2) · más antigua 12m", lineas[2])

    def test_sin_nadie_que_te_necesite_no_hay_bandeja(self):
        self.sesion("s1", [user("x"), tool("t1", "Read")])
        lineas = [sin_color(l) for l in self.panel().pantalla(170, 50)]
        self.assertFalse(any("TE NECESITAN" in l or "más antigua" in l for l in lineas))

    def test_dentro_de_la_bandeja_va_primero_la_espera_mas_vieja_y_la_grilla_no_se_reordena(self):
        self.preguntas({"s1": (300, 10), "s2": (720, 60)})  # s2 espera más, pero s1 escribió más hace poco
        p = self.panel()
        p.orden_i = [n for n, _ in m.ORDENES].index("estado")  # por estado: el de nacimiento coincidiría con el de la bandeja y no probaría nada
        lineas = [sin_color(l) for l in p.pantalla(170, 50)]
        self.assertEqual([e["sid"] for e in p.bandeja()], ["s2", "s1"])
        self.assertIn("s2", lineas[3])
        self.assertIn("s1", lineas[4])
        self.assertEqual([it["sid"] for it in p.orden], ["s1", "s2"])  # las tarjetas, en su orden de siempre


class SegundoPlano(Base):
    """Un orquestador que terminó su turno con tareas en segundo plano espera a sus workers, no a ti."""

    def lanzar(self, tid, bg, hace_s=60):
        iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - hace_s))
        return [tool(tid, "Bash", {"command": "delegate implementar x", "run_in_background": True}),
                {"type": "user", "timestamp": iso, "message": {"content": [
                    {"type": "tool_result", "tool_use_id": tid, "content": f"Command running in background with ID: {bg}. Output is being written to: /tmp/x"}]}}]

    def aviso(self, bg):
        return user(f"<task-notification>\n<task-id>{bg}</task-id>\n<status>completed</status>\n</task-notification>")

    def test_turno_terminado_con_tareas_pendientes_no_espera_input(self):
        s = self.seguir("s1", [user("orquesta")] + self.lanzar("t1", "bkk111") + [texto("lancé al worker")])
        est, grupo, _ = self.estado(s)
        self.assertEqual(est, "espera 1 tarea en segundo plano")
        self.assertEqual(grupo, 1)

    def test_cuando_avisan_todas_vuelve_al_reposo(self):
        s = self.seguir("s1", [user("orquesta")] + self.lanzar("t1", "bkk111") + [texto("lancé"), self.aviso("bkk111"),
                                                                                  texto("listo, te cuento")])
        self.assertEqual(self.estado(s)[0], "en reposo")

    def test_tarea_vieja_sin_aviso_no_cuenta(self):
        s = self.seguir("s1", [user("orquesta")] + self.lanzar("t1", "bkk111", hace_s=7 * 3600) + [texto("lancé")])
        self.assertEqual(self.estado(s)[0], "en reposo")

    def test_no_entra_en_la_bandeja(self):
        self.sesion("s1", [user("orquesta")] + self.lanzar("t1", "bkk111") + [texto("lancé")])
        p = m.Panel(30)
        p.recolectar()
        self.assertEqual(p.bandeja(), [])

    def test_aviso_encolado_a_mitad_de_turno_tambien_descuenta(self):
        xml = "<task-notification>\n<task-id>bkk111</task-id>\n<status>completed</status>\n</task-notification>"
        formas = {"attachment": {"type": "attachment", "attachment": {"type": "queued_command", "prompt": xml, "commandMode": "task-notification"}},
                  "queue-operation": {"type": "queue-operation", "operation": "enqueue", "content": xml}}
        for forma, entrada in formas.items():
            s = self.seguir(f"s-{forma}", [user("orquesta")] + self.lanzar("t1", "bkk111") + [entrada, texto("listo")])
            self.assertEqual(self.estado(s)[0], "en reposo", forma)

    def test_la_frase_citada_no_crea_una_tarea(self):
        frase = "Command running in background with ID: bkk111. Output is being written to: /tmp/x"
        cita = lambda tid, nombre, inp: [tool(tid, nombre, inp), {"type": "user", "message": {"content": [
            {"type": "tool_result", "tool_use_id": tid, "content": frase}]}}]
        casos = {"un Read que la trae": [user("lee")] + cita("r1", "Read", {"file_path": "/t.py"}),
                 "un Bash en primer plano que la imprime": [user("busca")] + cita("b1", "Bash", {"command": "grep -r x"}),
                 "un pedido que la menciona": [user(f"¿por qué dice «{frase}»?")],
                 "a mitad de la salida de un Bash en segundo plano": [user("x"), tool("b2", "Bash", {"command": "y", "run_in_background": True}), {
                     "type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "b2", "content": "log: " + frase}]}}]}
        for caso, entradas in casos.items():
            s = self.seguir("s1", entradas + [texto("listo")])
            self.assertEqual(self.estado(s)[0], "en reposo", caso)
            (self.proj / "s1.jsonl").unlink()

    def test_tarea_detenida_con_taskstop_no_cuenta(self):
        s = self.seguir("s1", [user("orquesta")] + self.lanzar("t1", "bkk111")
                        + [tool("k1", "TaskStop", {"task_id": "bkk111"}), resultado("k1"), texto("la detuve")])
        self.assertEqual(self.estado(s)[0], "en reposo")

    def test_sesion_quieta_mas_de_una_hora_ya_no_espera_la_tarea(self):
        ent = [user("orquesta")] + self.lanzar("t1", "bkk111", hace_s=4000) + [texto("lancé")]
        self.assertEqual(self.estado(self.seguir("s1", ent, edad_s=3700))[0], "en reposo")
        self.assertEqual(self.estado(self.seguir("s2", ent, edad_s=3500))[0], "espera 1 tarea en segundo plano")


class Uso(unittest.TestCase):
    SALIDA = ("You are currently using your subscription\n\n"
              "Current week (all models): 100% used · resets Dec 9 at 10:59pm (America/Santiago)\n"
              "Current week (Fable): 27% used · resets Dec 9 at 8:59am (America/Santiago)\n\n"
              "Last 24h · 10419 requests · 217 sessions\n")

    def test_lee_limites_y_reinicio(self):
        d = m.Uso._leer(self.SALIDA, 0)
        self.assertEqual(d["limites"], [("semana", 100, "Dec 9 10:59pm"), ("Fable", 27, "Dec 9 8:59am")])
        self.assertIn("10419 requests", d["extra"])

    def test_lee_el_limite_semanal_con_el_dia_de_la_semana_intercalado(self):
        # Claude Code (dic-2026) agrega «· day N of 7» antes del reinicio; sin esto el panel solo mostraba Fable
        salida = ("Current week (all models): 36% used · day 3 of 7 · resets Dec 16 at 11pm (America/Santiago)\n"
                  "Current week (Fable): 0% used · resets Dec 16 at 11pm (America/Santiago)\n")
        self.assertEqual(m.Uso._leer(salida, 0)["limites"], [("semana", 36, "Dec 16 11pm"), ("Fable", 0, "Dec 16 11pm")])

    def test_avisos_al_90_y_100(self):
        u = m.Uso()
        u.datos["principal"] = m.Uso._leer(self.SALIDA, 0)
        claves = set(u.eventos())
        self.assertEqual(claves, {"uso:principal:semana:90", "uso:principal:semana:100"})


class UsoEnSegundoPlano(Base):
    """/usage de mentira: ningún test lanza claude."""

    def setUp(self):
        super().setUp()
        self.salida, self.lanzados, self.matados, self.error = None, [], 0, None  # salida None: no termina
        prueba = self

        class Proceso:
            def __init__(self, args, **kw):
                if prueba.error:
                    raise prueba.error
                prueba.lanzados.append((args, kw))
                self.fin, self.stdout = prueba.salida is not None, io.StringIO(prueba.salida or "")

            def poll(self):
                return 0 if self.fin else None

            def kill(self):
                prueba.matados += 1
                self.fin = True

            def wait(self, timeout=None):
                return 0
        self.addCleanup(setattr, m.subprocess, "Popen", m.subprocess.Popen)
        m.subprocess.Popen = Proceso

    def test_cada_cuenta_sin_la_config_de_otra_y_sin_guardar_sesion(self):
        ajenas = ("CLAUDE_CONFIG_DIR", "CLAUDECODE", "CLAUDE_CODE_SESSION_ID")
        for k in ajenas:
            antes = os.environ.get(k)
            self.addCleanup(lambda k=k, v=antes: os.environ.pop(k, None) if v is None else os.environ.update({k: v}))
            os.environ[k] = "x"
        m.CONFIG.write_text(f'[[cuenta]]\nconfig_dir = "{self.tmp}/a"\ncomando = ["claude"]\n'
                            f'[[cuenta]]\nconfig_dir = "{self.tmp}/b"\ncomando = ["claudedelegate"]\n')
        m.Uso().tick()
        self.assertEqual([Path(a[0]).name for a, _ in self.lanzados], ["claude", "claudedelegate"])
        for args, kw in self.lanzados:
            self.assertEqual(args[1:], ["-p", "--no-session-persistence", "/usage"])
            self.assertEqual([k for k in ajenas if k in kw["env"]], [])

    def test_el_que_no_termina_se_mata_a_los_60s_y_se_reintenta(self):
        u = m.Uso()
        u.tick()
        u.ultimo -= 55
        u.tick()
        self.assertEqual((len(u.procs), self.matados), (2, 0))
        u.ultimo -= 10
        u.tick()
        self.assertEqual((u.procs, self.matados), ({}, 2))
        self.assertEqual(u.datos["principal"]["limites"], [])
        u.ultimo -= m.USO_CADA_S
        u.tick()
        self.assertEqual(len(self.lanzados), 4)

    def test_si_no_arranca_no_se_queda_en_leyendo(self):
        self.error = OSError("no está")
        p = m.Panel(30)
        p.uso.tick()
        self.assertIn("principal: sin datos de uso", sin_color(p.linea_uso(200)))

    def test_una_lectura_fallida_no_borra_la_buena(self):
        self.salida = Uso.SALIDA
        u = m.Uso()
        u.tick()
        u.tick()
        buena = u.datos["principal"]
        self.salida, u.ultimo = "error de red", u.ultimo - m.USO_CADA_S
        u.tick()
        u.tick()
        self.assertEqual(u.datos["principal"], buena)

    def test_el_dato_de_mas_de_10_minutos_muestra_su_edad(self):
        p = m.Panel(30)
        for hace_s, esperado in ((60, False), (720, True)):
            p.uso.datos = {"principal": {"ts": time.time() - hace_s, "limites": [("semana", 40, "")], "extra": ""}}
            p.vista = m.VISTAS.index("cuentas")
            for texto_ in (sin_color(p.linea_uso(200)), sin_color("\n".join(p.dib_cuentas(200, 60)))):
                self.assertEqual("hace 12m" in texto_, esperado, (hace_s, texto_))

    def test_cerrar_mata_los_que_quedaban(self):
        u = m.Uso()
        u.tick()
        u.cerrar()
        self.assertEqual((u.procs, self.matados), ({}, 2))


class Mouse(unittest.TestCase):
    def test_sgr(self):
        self.assertEqual(m.leer_mouse("\x1b[<0;12;7M"), (0, 12, 7, "M"))
        self.assertEqual(m.leer_mouse("\x1b[<65;3;4M"), (65, 3, 4, "M"))

    def test_x10_y_soltar(self):
        self.assertEqual(m.leer_mouse("\x1b[M" + chr(32) + chr(44) + chr(39)), (0, 12, 7, "M"))
        self.assertEqual(m.leer_mouse("\x1b[M" + chr(35) + chr(44) + chr(39))[3], "m")

    def test_x10_columna_mayor_que_95_leida_en_latin1(self):
        crudo = b"\x1b[M " + bytes([32 + 120, 32 + 40])
        self.assertEqual(m.leer_mouse(crudo.decode("latin-1")), (0, 120, 40, "M"))

    def test_teclas_no_son_mouse(self):
        self.assertIsNone(m.leer_mouse("q"))
        self.assertIsNone(m.leer_mouse("\x1b[A"))


class Pantalla(Base):
    def poblar(self, n=7):
        for k in range(n):
            self.sesion(f"{k:08x}-0000-0000-0000-000000000000",
                        [{"type": "ai-title", "aiTitle": f"Tarea número {k} con un título largo de verdad"},
                         user(f"pedido {k}"), tool(f"t{k}", "Bash", {"command": "ls", "description": "Listar"})])
        p = m.Panel(30)
        p.uso.datos = {"principal": m.Uso._leer(Uso.SALIDA, 0), "delegate": m.Uso._leer(Uso.SALIDA, 0)}
        p.recolectar()
        return p

    def anchos(self, lineas):
        return {len(sin_color(l)) for l in lineas if "╭" in l or "│" in l or "╰" in l}

    def test_tarjetas_del_mismo_ancho(self):
        p = self.poblar()
        for W in (100, 170):
            for compacto in (False, True):
                p.compacto = compacto
                cuerpo = p.pantalla(W, 200, interactivo=False)[2:]
                cols = max(1, W // p._minw())
                w = W // cols
                filas = [l for l in cuerpo if "╭" in l or "│" in l or "╰" in l]
                self.assertTrue(filas)
                for l in filas:
                    self.assertEqual(len(sin_color(l)) % w, 0, (W, compacto, sin_color(l)))

    def test_botones_y_pestanas_clickeables(self):
        p = self.poblar(2)
        p.pantalla(170, 50)
        x0, _, y, _ = next(z for z in p.zonas if z[3] == "\r")
        self.assertEqual(p.zona(x0, y), "\r")
        self.assertIn("q", {t for *_, t in p.zonas})
        p.detalle = p.items[0]["sid"]
        p.pantalla(170, 50)
        teclas = {t for *_, t in p.zonas}
        self.assertTrue({"1", "2", "3", "4", "5"} <= teclas)
        self.assertNotIn("6", teclas)  # sin texto de razonamiento no hay sexta pestaña

    def test_barra_en_dos_filas_no_corta_tarjetas(self):
        p = self.poblar(9)
        for W, H in ((100, 40), (170, 50)):
            lineas = p.pantalla(W, H)
            self.assertLessEqual(len(lineas), H)
            filas_pie = len(p.filas_pie(W))
            cuerpo = [sin_color(l) for l in lineas[2:len(lineas) - filas_pie]]
            abiertas = sum(l.count("╭") for l in cuerpo)
            cerradas = sum(l.count("╰") for l in cuerpo)
            self.assertEqual(abiertas, cerradas, (W, H))

    def test_click_en_tarjeta_la_encuentra(self):
        p = self.poblar(3)
        p.pantalla(170, 60)
        x0, x1, y0, y1, i = p.rects[1]
        self.assertEqual(p.en(x0 + 2, y0 + 1), i)

    def test_mapa_y_carriles_dibujan_todas_las_sesiones(self):
        p = self.poblar(3)
        for vista in ("mapa", "carriles"):
            p.vista = m.VISTAS.index(vista)
            txt = sin_color("\n".join(p.pantalla(170, 80, interactivo=False)))
            for it in p.items:
                self.assertIn(it["sid"][:8], txt, vista)

    def test_cuentas_muestra_barras_de_uso(self):
        p = self.poblar(1)
        p.vista = m.VISTAS.index("cuentas")
        txt = sin_color("\n".join(p.pantalla(170, 80, interactivo=False)))
        self.assertIn("━━ principal", txt)
        self.assertIn("100%", txt)

    def test_detalle_muestra_prompt_y_comando_completos(self):
        p = self.poblar(1)
        p.detalle = p.items[0]["sid"]
        p.tab = m.TABS.index("prompt")
        self.assertIn("pedido 0", sin_color("\n".join(p.pantalla(170, 60, interactivo=False))))
        p.tab = m.TABS.index("comando")
        txt = sin_color("\n".join(p.pantalla(170, 60, interactivo=False)))
        self.assertIn("descripción: Listar", txt)
        self.assertIn("$ ls", txt)

    def test_feed_de_actividad_lo_ultimo_arriba(self):
        self.sesion("e" * 8 + "-0000-0000-0000-000000000000", [
            user("uno", ts="2026-12-08T10:00:00Z"), texto("dos", stop=None) | {"timestamp": "2026-12-08T10:05:00Z"}])
        p = m.Panel(30)
        p.recolectar()
        lineas = [sin_color(l) for l in p.dib_actividad(p.items, 170, 10)]
        self.assertTrue(lineas[0].startswith(time.strftime("%H:%M", time.localtime(m.ts_epoch("2026-12-08T10:05:00Z")))))


def reset_en(segundos):
    """Texto de reinicio como el de /usage, a `segundos` desde ahora."""
    return time.strftime("%b %d %I:%M%p", time.localtime(time.time() + segundos))


class ContextoCostoUso(Base):
    """M6 y A4: ventana estimada, qué hacer con el contexto alto, costo a precio API y uso por límite."""

    def tarjeta_de(self, entrada, ctx, compacto=False, W=56):
        self.sesion("s1", [user("x", entry=entrada), tool("t1", "Read", entry=entrada, ctx=ctx)])
        p = m.Panel(30)
        p.recolectar()
        p.compacto = compacto
        return p.items[0], sin_color("\n".join(p.card(p.items[0], W, 0, False, time.time())))

    def test_ventana_se_muestra_como_estimacion(self):
        _, t = self.tarjeta_de("cli", 300_000)
        self.assertIn("300k/≈1M", t)
        self.assertEqual(m.ventana_txt(200_000), "≈200k")

    def test_contexto_alto_interactivo_dice_compacta_ahora_con_alarma(self):
        for compacto in (False, True):
            it, t = self.tarjeta_de("cli", 900_000, compacto, W=50)
            self.assertIn("· compacta ahora", t, compacto)
            self.assertIn("compactar", it["alarmas"])

    def test_contexto_alto_headless_sugiere_relevo_sin_alarma(self):
        for compacto in (False, True):
            it, t = self.tarjeta_de("sdk-cli", 900_000, compacto, W=50)
            self.assertIn("· pídele cierre o relévalo", t, compacto)
            self.assertNotIn("compacta ahora", t)
            self.assertNotIn("compactar", it["alarmas"])

    def compacta(self, pre, trigger="auto"):
        return {"type": "system", "subtype": "compact_boundary", "timestamp": hace(30),
                "compactMetadata": {"trigger": trigger, "preTokens": pre, "postTokens": 12000, "durationMs": 1000}}

    def test_una_compactacion_automatica_ensena_la_ventana_del_modelo_y_queda_guardada(self):
        s = self.seguir("s1", [user("x"), con_uso("m1", hace(60), inp=150_000), self.compacta(190_000)])
        self.assertEqual(s.ventana_ctx, 190_000)
        self.assertEqual(json.loads((m.ESTADO / "ventanas.json").read_text()), {"opus-5-5": 190_000})
        otra = self.seguir("s2", [user("y"), con_uso("m2", hace(20), inp=100_000)])  # sin compactar nunca: usa lo que se vio
        self.assertEqual(otra.ventana_ctx, 190_000)
        m._ventanas.clear()  # otro jAIv, o este tras reabrir: lo lee del archivo
        self.assertEqual(self.seguir("s3", [user("z"), con_uso("m3", hace(10), inp=1000)]).ventana_ctx, 190_000)

    def test_la_compactacion_manual_no_dice_nada_de_la_ventana(self):
        s = self.seguir("s1", [user("x"), con_uso("m1", hace(60), inp=150_000), self.compacta(359_793, "manual")])
        self.assertEqual(s.ventana_ctx, 1_000_000)
        self.assertFalse((m.ESTADO / "ventanas.json").exists())

    def test_la_ventana_observada_solo_sube_y_no_vale_si_el_contexto_ya_la_pasa(self):
        base = [user("x"), con_uso("m1", hace(60), inp=150_000)]
        self.assertEqual(self.seguir("a", base + [self.compacta(190_000)]).ventana_ctx, 190_000)
        self.assertEqual(self.seguir("b", base + [self.compacta(150_000)]).ventana_ctx, 190_000)
        self.assertEqual(self.seguir("c", base + [self.compacta(250_000)]).ventana_ctx, 250_000)
        grande = self.seguir("d", [user("x"), con_uso("m1", hace(60), inp=600_000)])  # de otra ventana: la tabla
        self.assertEqual((grande.ventana_ctx, grande.frac_ctx), (1_000_000, 0.6))

    def turnos(self, *contextos):
        return [e for k, ctx in enumerate(contextos) for e in (user(f"p{k}", ts=hace(1000 - 10 * k)), con_uso(f"m{k}", hace(995 - 10 * k), inp=ctx))]

    def test_ritmo_de_llenado_con_lo_que_crece_el_contexto_por_turno(self):
        m.anota_ventana("opus-5-5", 300_000)  # lo que ya vio una compactación automática
        s = self.seguir("s1", self.turnos(100_000, 140_000, 180_000, 220_000))
        por_turno, turnos = s.ritmo_ctx
        self.assertEqual((por_turno, round(turnos, 1)), (40_000, 2.0))

    def test_una_bajada_de_contexto_no_resta_al_ritmo(self):
        m.anota_ventana("opus-5-5", 300_000)
        s = self.seguir("s1", self.turnos(100_000, 140_000, 120_000, 160_000))  # +40k, -20k sin compactar, +40k
        self.assertEqual(s.ritmo_ctx[0], 40_000)

    def test_sin_dos_turnos_no_hay_ritmo_y_una_compactacion_lo_reinicia(self):
        self.assertIsNone(self.seguir("a", self.turnos(100_000)).ritmo_ctx)
        s = self.seguir("b", self.turnos(100_000, 140_000) + [self.compacta(300_000, "manual")] + self.turnos(30_000))
        self.assertIsNone(s.ritmo_ctx)

    def test_la_tarjeta_pasada_la_zona_ambar_dice_cuanto_crece_y_en_cuantos_turnos_se_llena(self):
        m.anota_ventana("opus-5-5", 300_000)
        self.sesion("s1", self.turnos(100_000, 140_000, 180_000, 220_000, 260_000))
        p = m.Panel(30)
        p.recolectar()
        texto_ = sin_color("\n".join(p.card(p.items[0], 70, 0, False, time.time())))
        self.assertIn("260k/≈300k", texto_)
        self.assertIn("260k/≈300k · +40k/turno · ~1 turno · compacta ahora", texto_)

    def test_lejos_de_llenarse_la_tarjeta_no_habla_del_ritmo(self):
        self.sesion("s1", self.turnos(100_000, 140_000))
        p = m.Panel(30)
        p.recolectar()
        self.assertNotIn("/turno", "\n".join(t for t, _ in p.lineas_de(p.items[0], time.time())[2]))

    def test_el_tiempo_para_llenarse_se_dice_en_singular_y_menos_de_uno(self):
        for ctx, esperado in ((260_000, "~1 turno"), (275_000, "~1 turno"), (290_000, "<1 turno"), (220_000, "~2 turnos")):
            with self.subTest(ctx=ctx):
                m.anota_ventana("opus-5-5", 300_000)
                self.sesion("s1", self.turnos(ctx - 80_000, ctx - 40_000, ctx))
                p = m.Panel(30)
                p.recolectar()
                self.assertIn(f"+40k/turno · {esperado}", "\n".join(t for t, _ in p.lineas_de(p.items[0], time.time())[2]))

    def test_contexto_normal_no_aconseja_nada(self):
        _, t = self.tarjeta_de("cli", 300_000)
        self.assertNotIn("compacta", t)
        self.assertNotIn("relévalo", t)

    def test_un_subagente_con_contexto_alto_no_recibe_consejo(self):
        self.sesion(RAIZ, [user("orquesta", entry="sdk-cli")])
        sub = self.proj / RAIZ / "subagents"
        sub.mkdir(parents=True)
        (sub / "agent-cafe.jsonl").write_text("".join(json.dumps(e) + "\n" for e in (
            user("busca", entry="sdk-cli"), tool("t1", "Read", entry="sdk-cli", ctx=900_000))))
        p = m.Panel(30)
        p.recolectar()
        it = next(x for x in p.items if x["sid"] == "cafe")
        self.assertEqual(p.consejo_ctx(it), "")

    def test_cabecera_muestra_el_costo_como_precio_api(self):
        self.sesion("s1", [{"type": "cost-state", "totalCostUSD": 57.17}, user("x")])
        p = m.Panel(30)
        p.recolectar()
        cab = sin_color(p.cabecera(p.items, 250))
        self.assertIn("≈$57 API", cab)
        self.assertNotIn("57.17", cab)

    def test_el_gasto_por_hora_nunca_es_negativo_cuando_la_suma_baja(self):
        for caso in ("la sesión sale de la lectura", "el costo de una sesión vuelve a empezar"):
            with self.subTest(caso):
                self.sesion("s1", [{"type": "cost-state", "totalCostUSD": 50.0}, user("x")])
                otra = self.sesion("s2", [{"type": "cost-state", "totalCostUSD": 50.0}, user("y")])
                p = m.Panel(30)
                p.recolectar()
                antes = list(p.hist_costo)
                p.hist_costo.clear()
                p.hist_costo.extend((t_ - 300, v) for t_, v in antes)  # la primera lectura es de hace 5 minutos
                if caso.startswith("la sesión"):
                    otra.unlink()
                else:
                    otra.write_text(json.dumps({"type": "cost-state", "totalCostUSD": 1.0}) + "\n" + json.dumps(user("y")) + "\n")
                p.recolectar()
                cab = sin_color(p.cabecera(p.items, 250))
                self.assertRegex(cab, r"≈\$\d+ API \(\+0\.00/h\)")  # nadie gastó: tasa cero, nunca con signo menos

    def tasa_tras(self, antes, despues, segundos=300):
        """Cabecera tras un cambio en las sesiones: antes {sid: costo} se lee hace `segundos`, despues se aplica ahora."""
        for sid, costo in antes.items():
            self.sesion(sid, [{"type": "cost-state", "totalCostUSD": costo}, user(sid)])
        p = m.Panel(30)
        p.recolectar()
        lecturas = list(p.hist_costo)
        p.hist_costo.clear()
        p.hist_costo.extend((t_ - segundos, v) for t_, v in lecturas)
        for sid, costo in despues.items():
            f = self.proj / f"{sid}.jsonl"
            if costo is None:
                f.unlink()
            elif f.exists():
                with f.open("a") as fh:
                    fh.write(json.dumps({"type": "cost-state", "totalCostUSD": costo}) + "\n")
            else:
                self.sesion(sid, [{"type": "cost-state", "totalCostUSD": costo}, user(sid)])
        p.recolectar()
        return sin_color(p.cabecera(p.items, 250))

    def test_una_sesion_que_aparece_con_costo_acumulado_no_sube_la_tasa(self):
        cab = self.tasa_tras({"s1": 10.0}, {"s2": 50.0})  # una retomada, o una remota que llega por ssh
        self.assertRegex(cab, r"≈\$60 API \(\+0\.00/h\)")

    def test_si_una_sesion_sale_mientras_otra_gasta_la_tasa_cuenta_lo_gastado(self):
        cab = self.tasa_tras({"s1": 10.0, "s2": 50.0}, {"s1": 20.0, "s2": None})  # $10 en 5 minutos
        self.assertRegex(cab, r"≈\$20 API \(\+(119|120)\.\d\d/h\)")

    def test_una_sesion_que_aparece_y_gasta_cuenta_desde_su_segunda_lectura(self):
        self.sesion("s1", [{"type": "cost-state", "totalCostUSD": 10.0}, user("x")])
        p = m.Panel(30)
        p.recolectar()
        ahora = time.time()
        p.hist_costo.clear()
        p.hist_costo.extend([(ahora - 400, {"s1": 10.0}), (ahora - 200, {"s1": 10.0, "s2": 50.0}), (ahora - 1, {"s1": 10.0, "s2": 60.0})])
        self.assertRegex(sin_color(p.cabecera(p.items, 250)), r"≈\$70 API \(\+(89|90)\.\d\d/h\)")  # $10 de s2, medidos en ~400 s

    def linea_uso(self, limites, W=250):
        p = m.Panel(30)
        p.uso.datos = {"principal": {"ts": 0, "limites": limites, "extra": ""}}
        return p.linea_uso(W)

    def test_cada_limite_con_su_reinicio(self):
        a, b = reset_en(3600), reset_en(7200)
        linea = sin_color(self.linea_uso([("semana", 62, a), ("Fable", 27, b)]))
        self.assertIn(f"62% (reinicia {a})", linea)
        self.assertIn(f"27% (reinicia {b})", linea)

    def test_limite_agotado_se_distingue_y_dice_cuanto_falta(self):
        tty, m.TTY = m.TTY, True
        try:
            cruda = self.linea_uso([("semana", 100, reset_en(2 * 3600 + 90)), ("Fable", 27, reset_en(60))])
        finally:
            m.TTY = tty
        self.assertIn("\x1b[7;1;31mAGOTADA\x1b[0m", cruda)
        self.assertRegex(sin_color(cruda), r"en 2h0[01]")
        self.assertEqual(sin_color(cruda).count("AGOTADA"), 1)

    def test_agotada_sigue_visible_a_80_columnas(self):
        linea = sin_color(self.linea_uso([("semana", 100, reset_en(7290)), ("Fable", 27, reset_en(60))], W=80))
        self.assertRegex(linea, r"AGOTADA en 2h0[01]")
        self.assertLessEqual(len(linea), 80)


def compacta_en(segundos, trigger="auto", pre=190_000):
    return {"type": "system", "subtype": "compact_boundary", "timestamp": hace(segundos),
            "compactMetadata": {"trigger": trigger, "preTokens": pre, "postTokens": 12000, "durationMs": 1000}}


class MetricasDeSesion(Base):
    """Velocidad y composición del contexto, caché, tiempo de pared, compactaciones, fricción, casi-loop y coste sin datos."""

    def panel(self, entradas, sid="s1"):
        self.sesion(sid, entradas)
        p = m.Panel(30)
        p.recolectar()
        return p

    def detalle(self, entradas, W=170):
        p = self.panel(entradas)
        p.detalle = "s1"
        return "\n".join(sin_color(l) for l in p.pantalla(W, 60, interactivo=False))

    def tarjeta(self, entradas, W=90):
        p = self.panel(entradas)
        s1 = next(it for it in p.items if it["sid"] == "s1")  # con otras sesiones de la prueba, el empate de hora decide quién va primero
        return sin_color("\n".join(p.card(s1, W, 0, False, time.time())))

    # 1. velocidad de contexto
    def crece(self, *puntos):
        """Un turno por punto (segundos atrás, contexto)."""
        return [user("x")] + [con_uso(f"m{k}", hace(seg), inp=ctx, stop="tool_use") for k, (seg, ctx) in enumerate(puntos)]

    def test_velocidad_de_contexto_en_los_ultimos_10_minutos_y_minutos_hasta_compactar(self):
        m.anota_ventana("opus-5-5", 300_000)
        s = self.seguir("s1", self.crece((500, 100_000), (200, 160_000)))
        tokens_min, minutos = s.vel_ctx(time.time())
        self.assertAlmostEqual(tokens_min, 12_000, delta=150)
        self.assertAlmostEqual(minutos, 140_000 / 12_000, delta=0.3)

    def test_un_punto_de_hace_mas_de_la_ventana_no_cuenta_en_la_velocidad(self):
        s = self.seguir("s1", self.crece((1500, 10_000), (500, 100_000), (200, 160_000)))
        self.assertAlmostEqual(s.vel_ctx(time.time())[0], 12_000, delta=150)  # con el de 1500 s saldría ~7k

    def test_sin_dos_puntos_separados_un_minuto_o_sin_crecer_no_hay_velocidad(self):
        for caso, puntos in (("uno", [(100, 100_000)]), ("pegados", [(100, 100_000), (70, 160_000)]),
                             ("bajando", [(500, 160_000), (200, 100_000)]), ("viejos", [(5000, 100_000), (4000, 160_000)])):
            with self.subTest(caso):
                self.assertIsNone(self.seguir(f"s-{caso}", self.crece(*puntos)).vel_ctx(time.time()))

    def test_una_compactacion_reinicia_la_velocidad(self):
        s = self.seguir("s1", self.crece((500, 100_000), (400, 160_000)) + [compacta_en(300, "manual"), con_uso("m9", hace(100), inp=30_000)])
        self.assertIsNone(s.vel_ctx(time.time()))
        crece_tras = self.seguir("s2", self.crece((500, 10_000)) + [compacta_en(400, "manual"), con_uso("m9", hace(100), inp=60_000)])
        self.assertIsNone(crece_tras.vel_ctx(time.time()))  # lo de antes de compactar no cuenta, aunque sea lo que haría crecer la recta

    def test_la_tarjeta_dice_cuanto_crece_por_minuto_y_en_cuanto_compacta(self):
        m.anota_ventana("opus-5-5", 300_000)
        self.assertIn("160k/≈300k · +12k/min · compacta en ~12 min", self.tarjeta(self.crece((500, 100_000), (200, 160_000)), W=100))

    def test_si_la_tarjeta_ya_dice_los_turnos_para_llenarse_no_repite_con_la_velocidad(self):
        m.anota_ventana("opus-5-5", 300_000)
        ent = [user("x"), con_uso("m0", hace(500), inp=100_000), con_uso("m1", hace(200), inp=160_000)]  # dos fines de turno: hay ritmo por turno
        tarjeta = self.tarjeta(ent, W=100)
        self.assertIn("+60k/turno", tarjeta)
        self.assertNotIn("/min", tarjeta)

    def test_con_menos_de_la_mitad_de_la_ventana_la_tarjeta_no_dice_la_velocidad(self):
        m.anota_ventana("opus-5-5", 300_000)
        ent = self.crece((500, 100_000), (200, 130_000))  # 6k/min, se llenaría en ~28 min, pero va en 43 %
        self.assertAlmostEqual(self.seguir("s1", ent).vel_ctx(time.time())[0], 6_000, delta=100)
        self.assertNotIn("/min", self.tarjeta(ent, W=100))

    def test_si_se_llenaria_en_mas_de_una_hora_la_tarjeta_no_dice_los_minutos(self):
        ent = self.crece((500, 600_000), (200, 601_000))  # 200 tokens/min contra 400k libres
        self.assertAlmostEqual(self.seguir("s1", ent).vel_ctx(time.time())[0], 200, delta=5)
        self.assertNotIn("/min", self.tarjeta(ent, W=100))

    def test_lejos_de_llenarse_la_tarjeta_no_habla_de_la_velocidad(self):
        self.assertNotIn("/min", self.tarjeta(self.crece((500, 100_000), (200, 160_000)), W=100))  # 160k de 1M

    # 2. composición del contexto
    def conversacion(self):
        return [user("p" * 600), tool("t1", "Read", {"file_path": "/a"}), resultado_con("t1", "r" * 6000),
                tool("t2", "Bash", {"command": "ls"}), resultado_con("t2", "b" * 3000), texto("y" * 400)]

    def test_composicion_del_contexto_por_bytes_desde_la_ultima_compactacion(self):
        s = self.seguir("s1", self.conversacion())
        self.assertEqual(dict(s.comp), {"lecturas": 6000, "herramientas": 3000, "prompts": 600, "respuestas": 400})
        d = self.detalle(self.conversacion())
        self.assertIn("contexto: herramientas 30% · lecturas 60% · prompts 6% · respuestas 4%", d)

    def test_una_compactacion_vacia_la_composicion(self):
        s = self.seguir("s1", self.conversacion() + [compacta_en(5), user("q" * 100)])
        self.assertEqual(dict(s.comp), {"prompts": 100})

    # 3. caché
    def con_cache(self, cr, cc, n=4):
        return [user("x")] + [con_uso(f"m{k}", hace(100 - k), cr=cr, cc=cc) for k in range(n)]

    def test_ratio_de_cache_leida_contra_creada_en_el_detalle(self):
        s = self.seguir("s1", self.con_cache(9000, 1000))
        self.assertEqual(s.ratio_cache, 0.9)
        self.assertIn("caché 90% leída", self.detalle(self.con_cache(9000, 1000)))

    def test_una_respuesta_en_varias_entradas_cuenta_una_vez_para_decidir_si_recrea_cache(self):
        s = self.seguir("s1", [user("x")] + [con_uso("m0", hace(100 - k), cr=1000, cc=9000) for k in range(6)])
        self.assertEqual((s.n_usos, s.recrea_cache), (1, False))

    def test_la_tarjeta_marca_tenue_solo_a_la_que_recrea_cache(self):
        self.assertIn("caché 10%", self.tarjeta(self.con_cache(1000, 9000)))
        self.assertNotIn("caché", self.tarjeta(self.con_cache(9000, 1000)))
        self.assertNotIn("caché", self.tarjeta(self.con_cache(1000, 9000, n=3)))  # con tres respuestas aún no dice nada

    # 4. tiempo de pared
    def jornada(self, modo="default"):
        b = time.time() - 3000
        return b, [{"type": "permission-mode", "permissionMode": modo},
                   user("haz X", ts=iso(b)), en(tool("e1", "Edit", {"file_path": "/r/a.py"}), iso(b + 10)),
                   resultado_con("e1", "ok", ts=iso(b + 100)), en(texto("listo"), iso(b + 110)),
                   user("sigue", ts=iso(b + 410)),
                   en(tool("q1", "AskUserQuestion", {"questions": [{"question": "¿A?", "options": [{"label": "x"}]}]}), iso(b + 420)),
                   resultado_con("q1", "ok", ts=iso(b + 450)), en(texto("fin"), iso(b + 460))]

    def test_el_tiempo_se_reparte_en_trabajando_esperandote_y_permiso(self):
        b, ent = self.jornada()
        self.assertEqual(self.seguir("s1", ent).tiempos(b + 500), (40, 330, 90))  # 330 = 300 entre turnos + 30 de la pregunta
        self.assertEqual(self.seguir("s2", self.jornada("bypassPermissions")[1]).tiempos(b + 500), (130, 330, 0))

    def test_lo_que_tarda_pero_no_es_un_permiso_se_cuenta_como_trabajo(self):
        casos = (("rapida", "Edit", {"file_path": "/a"}, 10), ("maximo declarado", "Bash", {"command": "npm test", "timeout": 300000}, 120),
                 ("subagente", "Agent", {"description": "busca"}, 120), ("segundo plano", "Bash", {"command": "npm test", "run_in_background": True}, 120),
                 ("espera larga", "Bash", {"command": "sleep 100"}, 120))
        for caso, nombre, inp, tarda in casos:
            with self.subTest(caso):
                b = time.time() - 3000
                ent = [{"type": "permission-mode", "permissionMode": "default"}, user("x", ts=iso(b)), en(tool("t1", nombre, inp), iso(b + 10)),
                       resultado_con("t1", "ok", ts=iso(b + 10 + tarda)), en(texto("listo"), iso(b + 20 + tarda))]
                self.assertEqual(self.seguir(f"s-{caso}", ent).tiempos(b + 500), (20 + tarda, 0, 0))

    def test_un_comando_parado_en_un_modo_que_pregunta_cuenta_como_permiso_y_en_bypass_o_headless_no(self):
        b = time.time() - 3000
        for modo, entry, permiso in (("default", "cli", 120), ("acceptEdits", "cli", 120), ("bypassPermissions", "cli", 0), ("default", "sdk-cli", 0)):
            with self.subTest(modo=modo, entry=entry):
                ent = [{"type": "permission-mode", "permissionMode": modo}, user("x", ts=iso(b), entry=entry),
                       en(tool("t1", "Bash", {"command": "rm x"}, entry=entry), iso(b + 10)), resultado_con("t1", "ok", ts=iso(b + 130)),
                       en(texto("listo", entry=entry), iso(b + 140))]
                self.assertEqual(self.seguir(f"s-{modo}-{entry}", ent).tiempos(b + 500)[2], permiso)

    def test_el_fin_de_turno_que_llega_dos_veces_cuenta_una(self):
        b, ent = self.jornada()
        cierre = en({"type": "system", "subtype": "turn_duration"}, iso(b + 110))
        ent.insert(5, cierre)  # justo tras la primera respuesta final
        self.assertEqual(self.seguir("s1", ent).tiempos(b + 500), (40, 330, 90))

    def test_herramientas_en_paralelo_cuentan_el_permiso_una_vez(self):
        b = time.time() - 3000
        ent = [{"type": "permission-mode", "permissionMode": "default"}, user("x", ts=iso(b)),
               *[en(tool(f"b{k}", "Bash", {"command": f"rm {k}"}), iso(b + 10)) for k in range(3)],
               *[resultado_con(f"b{k}", "ok", ts=iso(b + 130)) for k in range(3)], en(texto("listo"), iso(b + 140))]
        self.assertEqual(self.seguir("s1", ent).tiempos(b + 500), (20, 0, 120))

    INTERRUPCION = {"type": "user", "message": {"content": [{"type": "text", "text": "[Request interrupted by user]"}]}}

    def test_un_turno_interrumpido_o_pisado_por_otro_pedido_conserva_lo_trabajado(self):
        b = time.time() - 3000
        casos = (("interrumpido", [user("x", ts=iso(b)), en(self.INTERRUPCION, iso(b + 300)), user("otra", ts=iso(b + 400)),
                                   en(texto("listo"), iso(b + 410))], 310),
                 ("con una herramienta en curso", [user("x", ts=iso(b)), en(tool("t1", "Bash", {"command": "npm test"}), iso(b + 10)),
                                                   en(self.INTERRUPCION, iso(b + 300)), user("otra", ts=iso(b + 400)), en(texto("listo"), iso(b + 410))], 310),
                 ("pedido encolado", [user("x", ts=iso(b)), user("y", ts=iso(b + 100)), en(texto("listo"), iso(b + 150))], 150))
        for caso, ent, trabajo in casos:
            with self.subTest(caso):
                self.assertEqual(self.seguir(f"s-{caso[:4]}", ent).tiempos(b + 500), (trabajo, 0, 0))

    def resumen_en_medio(self):
        b = time.time() - 3000
        return b, [user("x", ts=iso(b)), en(tool("t1", "Read", {"file_path": "/a"}), iso(b + 10)), resultado_con("t1", "ok", ts=iso(b + 20)),
                   en(compacta_en(0, "manual"), iso(b + 300)), user("R" * 500, ts=iso(b + 301), isCompactSummary=True),
                   en(texto("listo"), iso(b + 700))]

    def test_el_resumen_de_una_compactacion_no_es_un_pedido_ni_abre_un_turno(self):
        b, ent = self.resumen_en_medio()
        s = self.seguir("s1", ent)
        self.assertEqual((len(s.prompts), s.input, dict(s.comp)), (1, "x", {"resumen": 500, "respuestas": 5}))
        self.assertEqual(s.tiempos(b + 800), (700, 0, 0))
        self.assertIn("resumen 100%", self.detalle(ent[:5]))  # hasta el resumen: es todo el contexto

    def test_con_una_pregunta_pendiente_ese_tramo_es_esperandote_y_no_trabajo(self):
        ahora = time.time()
        ent = [user("x", ts=iso(ahora - 600)), en(tool("q1", "AskUserQuestion", {"questions": [{"question": "¿A?", "options": [{"label": "x"}]}]}),
                                                  iso(ahora - 590))]
        trabajando, esperando, _ = self.seguir("s1", ent).tiempos(ahora)
        self.assertAlmostEqual(trabajando, 10, delta=3)
        self.assertAlmostEqual(esperando, 590, delta=3)

    def test_una_sesion_que_dejo_de_escribir_no_sigue_trabajando(self):
        ahora = time.time()
        ent = [user("x", ts=iso(ahora - 1600)), en(tool("b1", "Bash", {"command": "npm test"}), iso(ahora - 1500))]
        s = self.seguir("s1", ent, edad_s=1500)  # su proceso murió: 100 s de trabajo más lo que tarda en darse por colgada
        self.assertAlmostEqual(s.tiempos(ahora)[0], 100 + m.STALL_S, delta=5)

    FRASES_DENEGADO = ("The user doesn't want to proceed with this tool use. The tool use was rejected",
                       "The user doesn't want to take this action right now. STOP what you are doing and wait for the user to tell you how to proceed.",
                       "Permission to use Bash has been denied.",
                       "Permission for this action was denied by the Claude Code auto mode classifier. Reason: Blocked by classifier.",
                       "Permission for this command was denied by a built-in Claude Code safety check, not by the user.",
                       "Auto mode could not evaluate this action and is blocking it for safety")

    def test_cada_frase_de_denegacion_cuenta_como_denegado_y_no_como_error(self):
        for k, frase in enumerate(self.FRASES_DENEGADO):
            with self.subTest(frase[:50]):
                s = self.seguir(f"s{k}", [user("x"), tool("d1", "Bash", {"command": "rm x"}), resultado_con("d1", frase, error=True)])
                self.assertEqual((s.n_denegados, dict(s.fallos_tool)), (1, {}))

    def test_un_clasificador_que_no_pudo_responder_es_un_error_y_no_una_denegacion(self):
        s = self.seguir("s1", [user("x"), tool("d1", "Bash", {"command": "ls"}),
                              resultado_con("d1", "Error: claude-opus-5-5 is temporarily unavailable, so auto mode cannot determine the safety of Bash right now.",
                                            error=True)])
        self.assertEqual((s.n_denegados, dict(s.fallos_tool)), (0, {"Bash": 1}))

    def test_el_costo_de_un_subagente_no_saca_a_la_cabecera_de_n_d(self):
        self.sesion(RAIZ, [user("x")])
        sub = self.proj / RAIZ / "subagents"
        sub.mkdir(parents=True)
        (sub / "agent-cafe.jsonl").write_text("".join(json.dumps(e) + "\n" for e in (
            {"type": "cost-state", "totalCostUSD": 2.0}, user("busca", entry="sdk-cli"), tool("t1", "Read", entry="sdk-cli"))))
        p = m.Panel(30)
        p.recolectar()
        self.assertIn("cafe", [it["sid"] for it in p.items])
        self.assertIn("API n/d", sin_color(p.cabecera(p.items, 250)))

    def test_velocidad_solo_en_una_sesion_activa(self):
        m.anota_ventana("opus-5-5", 300_000)
        activa = self.crece((500, 100_000), (200, 160_000))
        self.assertIn("compacta en ~12 min", self.detalle(activa))
        quieta = activa + [texto("listo")]
        self.assertNotIn("/min", self.tarjeta(quieta, W=100))
        self.assertNotIn("compacta en", self.detalle(quieta))

    def test_el_turno_en_curso_cuenta_como_trabajando_hasta_ahora(self):
        b = time.time() - 100
        s = self.seguir("s1", [user("x", ts=iso(b))])
        self.assertAlmostEqual(s.tiempos(time.time())[0], 100, delta=3)

    def test_el_detalle_dice_el_reparto_del_tiempo(self):
        b, ent = self.jornada()
        self.assertIn("tiempo: trabajando 40s · esperándote 5m · permiso 1m", self.detalle(ent))

    # 5. compactaciones
    def test_compactaciones_por_hora_y_thrashing_si_se_llena_enseguida(self):
        s = self.seguir("s1", [user("x"), con_uso("m1", hace(1300), inp=100_000), compacta_en(1200), con_uso("m2", hace(900), inp=150_000),
                               compacta_en(600)])
        self.assertEqual(s.compact_por_hora(time.time()), 2)
        self.assertTrue(s.thrashing(time.time()))
        t_ = self.tarjeta([user("x"), compacta_en(1200), compacta_en(600)])
        self.assertIn("2 compact. · thrashing", t_)
        self.assertIn("compactaciones: 2 (2/h) · thrashing", self.detalle([user("x"), compacta_en(1200), compacta_en(600)]))

    def test_compactar_de_vez_en_cuando_o_hace_mucho_no_es_thrashing(self):
        for caso, ent in (("espaciadas", [compacta_en(5000), compacta_en(300)]), ("viejas", [compacta_en(9000), compacta_en(8700)]),
                          ("una", [compacta_en(300)])):
            with self.subTest(caso):
                s = self.seguir(f"s-{caso}", [user("x")] + ent)
                self.assertFalse(s.thrashing(time.time()))
                self.assertNotIn("thrashing", self.tarjeta([user("x")] + ent))
        self.assertEqual(self.seguir("s", [user("x"), compacta_en(5000), compacta_en(300)]).compact_por_hora(time.time()), 1)

    # 8. fricción
    def test_friccion_de_la_sesion_con_preguntas_denegados_y_errores(self):
        pregunta = lambda k: tool(f"q{k}", "AskUserQuestion", {"questions": [{"question": "¿A?", "options": [{"label": "x"}]}]})
        ent = [user("x"), cost_state(12, 3), pregunta(1), resultado_con("q1", "ok"), pregunta(2), resultado_con("q2", "ok"),
               tool("d1", "Bash", {"command": "rm x"}),
               resultado_con("d1", "The user doesn't want to proceed with this tool use. The tool use was rejected", error=True),
               tool("d2", "Edit", {"file_path": "/a"}), resultado_con("d2", "Permission to use Edit has been denied.", error=True),
               tool("f1", "Bash", {"command": "false"}), resultado_con("f1", "exit 1", error=True),
               tool("f2", "Read", {"file_path": "/a"}), resultado_con("f2", "no existe", error=True)]
        s = self.seguir("s1", ent)
        self.assertEqual((s.n_preguntas, s.n_denegados, dict(s.fallos_tool)), (2, 2, {"Bash": 1, "Read": 1}))
        self.assertEqual(s.friccion, 2 + 3 * 2 + 2)
        self.assertIn("fricción 10: preguntas 2 · denegados 2 · errores 2 · churn +12/−3", self.detalle(ent))

    def test_sin_friccion_ni_churn_el_detalle_no_dice_nada(self):
        d = self.detalle([user("x"), tool("t1", "Read", {"file_path": "/a"}), resultado_con("t1", "ok")])
        self.assertNotIn("fricción", d)
        self.assertNotIn("churn", d)

    # 9. casi-loop
    def repite(self, n, nombre="Read", inp=None):
        inp = inp or {"file_path": "/a"}
        return [user("x")] + [e for k in range(n) for e in (tool(f"t{k}", nombre, inp), resultado(f"t{k}"))]

    def test_la_segunda_repeticion_es_casi_loop_y_la_tercera_loop(self):
        casi = self.seguir("a", self.repite(2))
        self.assertEqual((casi.casi_loop, casi.loop), (2, 0))
        self.assertIn("casi-loop ×2", self.tarjeta(self.repite(2)))
        loop = self.seguir("b", self.repite(3))
        self.assertEqual((loop.casi_loop, loop.loop), (0, 3))
        self.assertNotIn("casi-loop", self.tarjeta(self.repite(3)))
        self.assertEqual(self.seguir("c", self.repite(1)).casi_loop, 0)

    def test_una_sesion_que_ya_termino_no_muestra_casi_loop(self):
        self.assertNotIn("casi-loop", self.tarjeta(self.repite(2) + [texto("listo")]))

    def test_una_espera_repetida_no_es_casi_loop(self):
        self.assertEqual(self.seguir("s", self.repite(2, "Bash", {"command": "sleep 90 && gh pr checks 1"})).casi_loop, 0)

    def test_las_metricas_nuevas_salen_en_ingles(self):
        self.addCleanup(setattr, m, "IDIOMA", None)
        m.CONFIG.write_text('idioma = "en"\n')  # Panel() fija el idioma desde la config
        self.assertIn("time: working 40s · waiting for you 5m · permission 1m", self.detalle(self.jornada()[1]))
        self.assertIn("near-loop ×2", self.tarjeta(self.repite(2)))
        p = self.panel([user("x")])
        self.assertIn("API n/a", sin_color(p.cabecera(p.items, 250)))

    # 7. coste sin datos
    def test_sin_datos_de_costo_la_cabecera_dice_nd_y_no_cero(self):
        p = self.panel([user("x")])
        cab = sin_color(p.cabecera(p.items, 250))
        self.assertIn("API n/d", cab)
        self.assertNotIn("$0", cab)

    def test_con_un_costo_real_de_cero_la_cabecera_dice_cero(self):
        p = self.panel([{"type": "cost-state", "totalCostUSD": 0.0}, user("x")])
        self.assertIn("≈$0 API", sin_color(p.cabecera(p.items, 250)))


def cost_state(mas, menos, total=1.0):
    return {"type": "cost-state", "totalCostUSD": total, "totalLinesAdded": mas, "totalLinesRemoved": menos}


SID_MEM = "12345678-aaaa-bbbb-cccc-1234567890ab"
GB_EN_KB = 1048576


def salidas_memoria(libres=65536, presion=1, swap_mb=4497.56, cola="", ps=None):
    """Salidas de los comandos de memoria, con el formato real de macOS (páginas de 16 KB)."""
    return {
        "total": "17179869184\n",
        "vm": ("Mach Virtual Memory Statistics: (page size of 16384 bytes)\n"
               f"Pages free:                                {libres}.\n"
               "Pages active:                            256927.\n"
               "Pages inactive:                           65536.\n"
               "Pages speculative:                        32768.\n"
               "Pages wired down:                        374601.\n"
               "Pages purgeable:                          32768.\n"),
        "presion": f"{presion}\n",
        "swap": f"total = 12288.00M  used = {swap_mb:.2f}M  free = 1646.44M  (encrypted)\n",
        "ps": ps if ps is not None else (
            f"  101 1 {GB_EN_KB} claude -p una tarea larga --session-id {SID_MEM}\n"
            f"  102 1 {GB_EN_KB // 2} claude --resume {SID_MEM}\n"
            f"  103 1 {GB_EN_KB // 4} /home/alice/Library/Application Support/Claude/claude-code/2.1/claude --output-format x\n"
            "  104 1 102400 claude\n"
            "  105 1 51200 claude --dangerously-skip-permissions\n"
            "  106 1 20480 /usr/local/bin/claude\n"
            "  200 1 900000 /bin/zsh -c source /home/alice/.claudedelegate/snapshot.sh && claude -p hola\n"
            "  201 1 900000 /Applications/Claude.app/Contents/Helpers/chrome-native-host x\n"
            "  202 1 900000 /opt/homebrew/bin/mongod --dbpath /private/tmp/claude-501/x\n"
            "  203 1 900000 tail -f /tmp/claude\n"),
        "cola": cola,
    }


class MemoriaRAM(Base):
    def panel(self, **kw):
        p = m.Panel(30)
        p.memoria.datos = m.Memoria._leer(salidas_memoria(**kw))
        p.recolectar()
        return p

    def test_lee_total_disponible_presion_swap_y_cola(self):
        d = m.Memoria._leer(salidas_memoria(presion=2, cola="4001\n4002\n"))
        self.assertEqual(d["total"], 16.0)
        self.assertEqual(d["disponible"], 3.0)  # free + inactive + speculative + purgeable, como mem-gate
        self.assertEqual(d["presion"], 2)
        self.assertAlmostEqual(d["swap"], 4497.56 / 1024)
        self.assertEqual(d["cola"], 2)

    def test_solo_suma_los_procesos_que_corren_claude(self):
        d = m.Memoria._leer(salidas_memoria())
        self.assertEqual([pid for _, pid, _ in d["procesos"]], [101, 102, 103, 104, 105, 106])
        self.assertAlmostEqual(d["claude"], (GB_EN_KB + GB_EN_KB // 2 + GB_EN_KB // 4 + 102400 + 51200 + 20480) / GB_EN_KB)
        self.assertEqual([sid for _, _, sid in d["procesos"]][:3], [SID_MEM, SID_MEM, None])

    def test_suma_a_cada_claude_lo_que_lanzo(self):
        d = m.Memoria._leer(salidas_memoria(ps=(
            f"  10 1 {GB_EN_KB} claude --resume {SID_MEM}\n"
            f"  11 10 {GB_EN_KB} /bin/zsh -c npm test\n"
            f"  12 11 {GB_EN_KB} node vitest\n"
            f"  13 10 {GB_EN_KB // 2} claude -p sub\n"
            f"  14 13 {GB_EN_KB // 2} node mcp.js\n"
            f"  20 1 {GB_EN_KB} node ajeno.js\n")))
        self.assertEqual([(rss, pid) for rss, pid, _ in d["procesos"]], [(3.0, 10), (1.0, 13)])
        self.assertEqual(d["claude"], 4.0)

    def test_salidas_vacias_no_dan_datos(self):
        self.assertEqual(m.Memoria._leer({k: "" for k in salidas_memoria()}), {})

    def test_mide_en_segundo_plano_y_no_repite_antes_de_10s(self):
        salidas, llamadas = salidas_memoria(), []
        claves = {tuple(cmd): k for k, cmd in m.Memoria.COMANDOS.items()}

        def falso(cmd, **kw):
            llamadas.append(cmd)
            return types.SimpleNamespace(stdout=salidas[claves[tuple(cmd)]])
        original, m.subprocess.run = m.subprocess.run, falso
        try:
            mem = m.Memoria()
            mem.esperar()
            mem.esperar()
        finally:
            m.subprocess.run = original
        self.assertEqual(len(llamadas), 6)
        self.assertEqual(mem.datos["disponible"], 3.0)

    def test_cabecera_muestra_memoria_y_la_recorta_si_no_cabe(self):
        self.sesion("s1", [user("x")])
        p = self.panel(cola="1\n")
        ancha = sin_color(p.cabecera(p.items, 250))
        self.assertIn("RAM 3.0/16G libre · claude 1.9G · cola 1", ancha)
        angosta = sin_color(p.cabecera(p.items, 80))
        self.assertNotIn("RAM", angosta)
        self.assertLessEqual(len(angosta), 80)

    def test_cuentas_lista_los_5_procesos_mas_grandes_con_su_sesion(self):
        self.sesion(SID_MEM, [{"type": "ai-title", "aiTitle": "Arreglar login"}, user("x")])
        p = self.panel()
        p.vista = m.VISTAS.index("cuentas")
        txt = sin_color("\n".join(p.pantalla(170, 80, interactivo=False)))
        self.assertIn("━━ memoria", txt)
        self.assertIn("presión normal", txt)
        filas = [l for l in txt.splitlines() if l.strip().startswith("pid ")]
        self.assertEqual([l.split()[1] for l in filas], ["101", "102", "103", "104", "105"])
        self.assertIn("12345678 Arreglar login", filas[0])

    def test_avisos_de_presion_swap_y_poco_disponible(self):
        mem = m.Memoria()
        casos = [({}, set()),
                 ({"presion": 2}, {"mem:warn"}),
                 ({"presion": 4}, {"mem:critica"}),
                 ({"swap_mb": 8 * 1024}, {"mem:swap"}),
                 ({"swap_mb": 8 * 1024 - 10}, set()),
                 ({"libres": 0}, set())]  # quedan 2 GB
        for kw, claves in casos:
            mem.datos = m.Memoria._leer(salidas_memoria(**kw))
            self.assertEqual(set(mem.eventos()), claves, kw)
        mem.datos["disponible"] = 0.9
        self.assertEqual(set(mem.eventos()), {"mem:disponible"})


class AvisosConCriterio(Base):
    """M7: sonido solo para lo que te necesita, nombre humano e historial en pantalla."""

    def setUp(self):
        super().setUp()
        self.notificados = []
        self._notificar = m.notificar
        m.notificar = lambda msg, sonido=False, sid=None: self.notificados.append((msg, sonido))

    def tearDown(self):
        m.notificar = self._notificar
        super().tearDown()

    def comando_de_notificar(self, *args):
        llamadas = []
        original, m.subprocess.run = m.subprocess.run, lambda a, **kw: llamadas.append(a)
        try:
            self._notificar(*args)
        finally:
            m.subprocess.run = original
        return " ".join(llamadas[0])

    def test_notificar_suena_solo_si_se_pide(self):
        self.assertIn('sound name "Glass"', self.comando_de_notificar("hola", True))
        self.assertNotIn("sound", self.comando_de_notificar("hola", False))

    def test_el_historial_distingue_la_severidad_con_glifo_y_color(self):
        casos = ((True, "Revisar: te pregunta", 2, "♪ ", "1;33"), (False, "Revisar: loop", 1, "▲ ", "33"),
                 (False, "Cuenta work: 5h al 92% (reinicia 3pm)", 1, "▲ ", "33"), (False, "Revisar: abrió PR #4", 0, "  ", "0"))
        self.assertEqual([m.severidad(msg, sonido) for sonido, msg, *_ in casos], [nivel for *_, nivel, _, _ in casos])
        tty, m.TTY = m.TTY, True
        self.addCleanup(setattr, m, "TTY", tty)
        p = m.Panel(30)
        for sonido, msg, *_ in casos:
            p.avisos.appendleft((time.time(), msg, sonido, None))
        p.vista = m.VISTAS.index("avisos")
        filas = p.pantalla(120, 30)
        for _, msg, _, prefijo, color in casos:
            fila = next(l for l in filas if msg in sin_color(l))
            self.assertIn(prefijo + msg, sin_color(fila))
            self.assertIn(f"\x1b[{color}m", fila)

    def worker(self, estado):
        self.sesion(RAIZ, [user("orquesta"), tool("t1", "Read")])
        self.sesion(HIJO, [user("Eres el maker de F2b. Más", entry="sdk-cli"), tool("so", "StructuredOutput", {}, entry="sdk-cli")])
        (self.runs / "padres.tsv").write_text(f"2026-12-08T10:00:00Z\t{RAIZ}\t{HIJO}\timplementar\t/r\n")
        (self.runs / f"{HIJO}.jsonl").write_text(json.dumps({"structured_output": {"estado": estado}}) + "\n")

    def eventos(self, **uso):
        p = m.Panel(30)
        p.recolectar()
        p.uso.datos = uso
        return p.eventos_aviso()

    def test_texto_con_nombre_humano_y_sonido_para_worker_que_te_necesita(self):
        for estado in ("pregunta", "bloqueado", "error"):
            self.worker(estado)
            self.assertEqual(self.eventos()[f"{HIJO}:{estado}"], (f"maker de F2b: {estado}", True))

    def test_pregunta_y_plan_suenan(self):
        self.sesion("s1", [user("x"), tool("q1", "AskUserQuestion", {"questions": [{"question": "¿?"}]})])
        self.sesion("s2", [user("y"), tool("p1", "ExitPlanMode")])
        ev = self.eventos()
        self.assertTrue(ev["s1:te pregunta"][1])
        self.assertTrue(ev["s2:plan: espera OK"][1])

    def test_pr_contexto_loop_y_colgado_no_suenan(self):
        ent = [user("x"), {"type": "pr-link", "prNumber": 7}]
        for k in range(3):
            ent += [tool(f"t{k}", "Bash", {"command": "ls"}, ctx=900_000), resultado(f"t{k}")]
        self.sesion("s1", ent)
        self.sesion("s2", [user("x"), tool("b1", "Bash", {"command": "npm test"})], edad_s=m.STALL_S + 60)
        ev = self.eventos()
        for clave in ("s1:abrió PR #7", "s1:compactar el contexto", "s1:loop", "s2:¿colgado?"):
            self.assertFalse(ev[clave][1], clave)

    def test_cuenta_agotada_suena_y_el_90_no(self):
        ev = self.eventos(principal=m.Uso._leer(Uso.SALIDA, 0))
        self.assertTrue(ev["uso:principal:semana:100"][1])
        self.assertFalse(ev["uso:principal:semana:90"][1])

    def test_memoria_critica_suena_y_warn_no(self):
        p = m.Panel(30)
        for kw, clave, suena in (({"presion": 4}, "mem:critica", True), ({"swap_mb": 9000}, "mem:swap", True),
                                 ({"presion": 2}, "mem:warn", False)):
            p.memoria.datos = m.Memoria._leer(salidas_memoria(**kw))
            self.assertEqual(p.eventos_aviso()[clave][1], suena, clave)

    def test_avisa_una_vez_despues_de_armar_y_guarda_historial(self):
        self.sesion("s1", [user("x"), {"type": "pr-link", "prNumber": 1}])
        p = m.Panel(30)
        p.recolectar()
        p.avisar()  # arma los de los agentes; los del uso, cuando llegue
        p.uso.datos = {"principal": {"ts": 0, "limites": [], "extra": ""}}
        p.avisar()  # arma: lo que ya estaba no se avisa
        self.assertEqual((self.notificados, list(p.avisos)), ([], []))
        self.sesion("s2", [{"type": "ai-title", "aiTitle": "Segunda"}, user("x"), {"type": "pr-link", "prNumber": 2}])
        p.recolectar()
        p.avisar()
        p.avisar()
        self.assertEqual(self.notificados, [("Segunda: abrió PR #2", False)])
        self.assertEqual([msg for _, msg, _, _ in p.avisos], ["Segunda: abrió PR #2"])

    def pasar(self, p):
        p.recolectar()
        p.avisar()

    def test_la_segunda_pregunta_del_mismo_agente_vuelve_a_avisar(self):
        q = {"questions": [{"question": "¿Despliego?"}]}
        pregunta = [user("x"), tool("q1", "AskUserQuestion", q)]
        sigue = pregunta + [resultado("q1"), texto("hecho")]
        p = m.Panel(30)
        p.avisados = set()
        for entradas in (pregunta, pregunta, sigue, sigue + [tool("q2", "AskUserQuestion", q)]):
            self.sesion("s1", entradas)
            self.pasar(p)
        self.assertEqual(self.notificados, [("x: te pregunta", True)] * 2)

    def test_el_mismo_worker_vuelve_a_preguntar_despues_del_reply(self):
        self.worker("pregunta")
        p = m.Panel(30)
        p.avisados = set()
        self.pasar(p)
        m.en_curso = lambda: f"claude -p sigue --resume {HIJO}"
        self.pasar(p)
        m.en_curso = lambda: ""
        self.pasar(p)
        self.assertEqual([msg for msg, _ in self.notificados if msg.endswith("pregunta")], ["maker de F2b: pregunta"] * 2)

    def test_un_pr_ya_avisado_no_se_repite_si_la_sesion_sale_y_vuelve(self):
        f = self.sesion("s1", [user("x"), {"type": "pr-link", "prNumber": 7}])
        p = m.Panel(30)
        p.avisados = set()
        self.pasar(p)
        os.utime(f, (time.time() - 3 * 3600,) * 2)
        self.pasar(p)  # fuera de la ventana
        os.utime(f)
        self.pasar(p)
        self.assertEqual(self.notificados, [("x: abrió PR #7", False)])

    def test_una_medicion_fallida_de_memoria_no_repite_el_aviso(self):
        p = m.Panel(30)
        p.avisados = set()
        for datos in (m.Memoria._leer(salidas_memoria(presion=4)), {}, m.Memoria._leer(salidas_memoria(presion=4))):
            p.memoria.datos = datos
            p.avisar()
        self.assertEqual(len(self.notificados), 1)

    def test_sin_uso_leido_los_avisos_de_agentes_salen_igual(self):
        p = m.Panel(30)
        self.pasar(p)
        self.sesion("s1", [user("x"), tool("q1", "AskUserQuestion", {"questions": [{"question": "¿?"}]})])
        self.pasar(p)
        self.assertEqual(self.notificados, [("x: te pregunta", True)])

    def test_uso_y_memoria_se_arman_cuando_llega_su_primera_lectura(self):
        limite = lambda pct: {"ts": 0, "limites": [("semana", pct, "")], "extra": ""}
        dirs = [self.tmp / "a", self.tmp / "b"]
        m.CONFIG.write_text("".join(f'[[cuenta]]\nnombre = "{n}"\nconfig_dir = "{d}"\n' for n, d in zip(("principal", "delegate"), dirs)))
        p = m.Panel(30)
        p.avisar()  # al abrir no hay uso ni memoria
        p.uso.datos = {"principal": {"ts": 0, "limites": [], "extra": ""}}  # lectura fallida: no arma
        p.avisar()
        p.uso.datos, p.memoria.datos = {"principal": limite(95)}, m.Memoria._leer(salidas_memoria(presion=2))
        p.avisar()  # lo que ya estaba al abrir no se avisa
        self.assertEqual(self.notificados, [])
        p.uso.datos = {"principal": limite(100), "delegate": limite(95)}
        p.memoria.datos = m.Memoria._leer(salidas_memoria(presion=4))
        p.avisar()  # lo nuevo de lo ya armado, sí; la otra cuenta llega recién y se arma
        self.assertEqual(sorted(msg.split(":")[0] for msg, _ in self.notificados), ["Cuenta principal", "Memoria"])

    def test_historial_guarda_100_con_lo_mas_nuevo_arriba(self):
        p = m.Panel(30)
        p.avisados = set()
        for k in range(105):
            p.uso.datos = {f"c{k}": {"ts": 0, "limites": [("semana", 95, "")], "extra": ""}}
            p.avisar()
        self.assertEqual(len(p.avisos), 100)
        self.assertIn("c104", p.avisos[0][1])
        self.assertIn("c5", p.avisos[-1][1])

    def test_tecla_n_abre_el_historial_y_se_desplaza(self):
        p = m.Panel(30)
        for k in range(60):
            p.avisos.appendleft((m.ts_epoch("2026-12-08T10:00:00Z") + k * 60, f"aviso {k:02d}", False, None))
        self.assertTrue(m.entrada(p, "n"))
        self.assertEqual(m.VISTAS[p.vista], "avisos")
        pantalla = lambda: [sin_color(l) for l in p.pantalla(120, 30)]
        hora = time.strftime("%H:%M:%S", time.localtime(m.ts_epoch("2026-12-08T10:00:00Z") + 59 * 60))
        primero = next(l for l in pantalla() if "aviso " in l)
        self.assertIn(hora, primero)
        self.assertIn("aviso 59", primero)
        self.assertNotIn("aviso 00", "\n".join(pantalla()))
        for _ in range(60):
            m.entrada(p, "\x1b[B")
        self.assertIn("aviso 00", "\n".join(pantalla()))

    def test_arbol_en_vivo_suena_solo_para_estados_que_te_necesitan(self):
        vueltas = [("", []), ("", [("a:bloqueado", "worker bloqueado"), ("b:loop", "worker repite")])]

        def dormir(_):
            if not vueltas:
                raise KeyboardInterrupt
        render, sleep, escribir = m.render, m.time.sleep, m.sys.stdout
        m.render, m.time.sleep, m.sys.stdout = (lambda h: vueltas.pop(0)), dormir, io.StringIO()
        try:
            m.main(["arbol", "-w"])
        finally:
            m.render, m.time.sleep, m.sys.stdout = render, sleep, escribir
        self.assertEqual(self.notificados, [("worker bloqueado", True), ("worker repite", False)])


def pr(numero, iso, repo="acme/app"):
    return {"type": "pr-link", "prNumber": numero, "prRepository": repo, "timestamp": iso,
            "prUrl": f"https://github.com/{repo}/pull/{numero}"}


class VistaPRs(Base):
    """M2: los PR de los agentes visibles como lista propia."""

    def panel(self):
        self.sesion("s1", [{"type": "ai-title", "aiTitle": "maker bot"}, user("x"),
                           pr(1592, "2026-12-08T17:21:00Z"), pr(1500, "2026-12-08T09:00:00Z"), tool("t1", "Read")])
        self.sesion("s2", [{"type": "ai-title", "aiTitle": "port API"}, user("y"),
                           pr(88, "2026-12-08T17:10:00Z", "acme/app-ui"), texto("listo")])
        p = m.Panel(30)
        p.recolectar()
        m.entrada(p, "p")
        self.assertEqual(m.VISTAS[p.vista], "prs")
        return p

    def filas(self, p, W=170, H=40):
        return [l for l in (sin_color(x) for x in p.pantalla(W, H)) if re.search(r"#\d+ ", l)]

    def test_guarda_url_y_hora_del_pr(self):
        s = self.seguir("s1", [pr(7, "2026-12-08T10:00:00Z"), pr(7, "2026-12-08T11:00:00Z"), user("x")])
        self.assertEqual(s.pr_url[7], "https://github.com/acme/app/pull/7")
        self.assertEqual(s.pr_ts[7], m.ts_epoch("2026-12-08T10:00:00Z"))

    def test_lista_con_repo_titulo_hora_estado_y_url_lo_nuevo_arriba(self):
        p = self.panel()
        self.assertEqual(m.VISTAS[p.vista], "prs")
        filas = self.filas(p)
        self.assertEqual([re.search(r"#(\d+)", l)[1] for l in filas], ["1592", "88", "1500"])
        hora = time.strftime("%H:%M", time.localtime(m.ts_epoch("2026-12-08T17:10:00Z")))
        for esperado in (hora, "#88", "app-ui", "port API", "en reposo",
                         "https://github.com/acme/app-ui/pull/88"):
            self.assertIn(esperado, filas[1])
        for W in (80, 100):
            angostas = [sin_color(l) for l in p.dib_prs(p.visibles(), W, 40, True)]
            self.assertTrue(all(len(l) <= W for l in angostas), W)
            self.assertNotIn("http", "".join(angostas), W)  # una URL cortada no sirve: entera o nada

    def test_respeta_el_filtro_y_la_busqueda(self):
        p = self.panel()
        p.busqueda = "port"
        self.assertEqual(len(self.filas(p)), 1)

    def test_enter_abre_el_detalle_del_agente_elegido(self):
        p = self.panel()
        p.pantalla(170, 40)
        m.entrada(p, "\x1b[B")
        m.entrada(p, "\r")
        self.assertEqual(p.detalle, "s2")

    def test_doble_click_abre_el_detalle(self):
        p = self.panel()
        lineas = [sin_color(l) for l in p.pantalla(170, 40)]
        y = next(k for k, l in enumerate(lineas, 1) if "#88 " in l)
        m.entrada(p, f"\x1b[<0;20;{y}M")
        self.assertIsNone(p.detalle)
        m.entrada(p, f"\x1b[<0;20;{y}M")
        self.assertEqual(p.detalle, "s2")

    def test_sin_prs(self):
        p = m.Panel(30)
        m.entrada(p, "p")
        self.assertIn("Sin PRs", sin_color("\n".join(p.pantalla(120, 30))))


def hace(segundos):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - segundos))


class Carriles(Base):
    """M5: zoom, número de PR junto a ⇪ y spinner en quien sigue trabajando."""

    def panel(self):
        p = m.Panel(30)
        p.recolectar()
        m.entrada(p, "l")
        return p

    def dibujo(self, p, ahora=None, W=170):
        return [sin_color(l) for l in p.dib_carriles(p.items, W, 40, False, ahora or time.time())]

    def fila(self, p, sid="s1"):
        return next(l for l in self.dibujo(p) if sid[:8] in l)

    def test_mas_y_menos_cambian_la_ventana_y_el_eje(self):
        self.sesion("s1", [user("x", ts=hace(45 * 60)), texto("ok") | {"timestamp": hace(44 * 60)}])
        p = self.panel()
        ahora = time.time()
        hhmm = lambda minutos: time.strftime("%H:%M", time.localtime(ahora - minutos * 60))

        def mirar(ventana, marca, pedido_visible):
            out = self.dibujo(p, ahora)
            self.assertTrue(out[0].startswith(f"ventana {ventana}"), out[0])
            self.assertIn(hhmm(marca), out[0], ventana)
            self.assertEqual("»" in next(l for l in out if "s1" in l), pedido_visible, ventana)

        mirar("30 min", 25, False)
        m.entrada(p, "-")
        mirar("2 h", 105, True)
        m.entrada(p, "-")
        mirar("8 h", 420, True)
        m.entrada(p, "-")  # no hay más lejos
        mirar("8 h", 420, True)
        for _ in range(3):
            m.entrada(p, "+")
        mirar("30 min", 25, False)

    def test_mas_y_menos_solo_actuan_en_carriles(self):
        p = m.Panel(30)
        m.entrada(p, "-")
        self.assertEqual(p.zoom, 0)

    def test_D_muestra_la_jornada_de_24_h_con_cada_familia_junta_y_mas_o_menos_la_cierra(self):
        self.sesion(RAIZ, [user("orquesta", ts=hace(10 * 3600)), texto("ok") | {"timestamp": hace(10 * 3600 - 60)}], edad_s=10 * 3600)
        self.sesion(HIJO, [user("tarea", ts=hace(9 * 3600), entry="sdk-cli"), texto("ok", entry="sdk-cli") | {"timestamp": hace(9 * 3600 - 60)}], edad_s=9 * 3600)
        self.sesion("s2", [user("suelta", ts=hace(9 * 3600 + 30)), texto("ok") | {"timestamp": hace(9 * 3600 + 20)}], edad_s=9 * 3600 + 20)
        (self.runs / "padres.tsv").write_text(f"2026-12-08T10:00:00Z\t{RAIZ}\t{HIJO}\timplementar\t/r\n")
        p = self.panel()
        self.assertEqual(p.items, [])  # 30 min: nada de hace 10 h
        m.entrada(p, "D")
        out = self.dibujo(p)
        self.assertTrue(out[0].startswith("ventana día"), out[0])
        filas = out[2:5]  # tras el eje: una fila por agente (la leyenda va después)
        self.assertEqual([bool(l.strip()) for l in out[2:6]], [True, True, True, False])
        self.assertEqual([k for k, l in enumerate(filas) if RAIZ[:8] in l or HIJO[:8] in l], [0, 1])  # la familia, junta
        m.entrada(p, "-")
        self.assertTrue(self.dibujo(p)[0].startswith("ventana 2 h"))

    def test_D_solo_actua_en_carriles(self):
        p = m.Panel(30)
        m.entrada(p, "D")
        self.assertFalse(p.dia)

    def test_numero_de_pr_junto_a_la_marca_si_hay_espacio(self):
        self.sesion("s1", [user("x", ts=hace(1500)), pr(1592, hace(900)), texto("ok") | {"timestamp": hace(1400)}])
        self.assertIn("⇪#1592", self.fila(self.panel()))

    def test_sin_espacio_queda_solo_la_marca(self):
        self.sesion("s1", [user("x", ts=hace(1500)), pr(1592, hace(900)),
                           tool("b1", "Bash", {"command": "npm test"}) | {"timestamp": hace(880)}])
        fila = self.fila(self.panel())
        self.assertIn("⇪█", fila)
        self.assertNotIn("1592", fila)

    def test_pr_recien_abierto_en_el_borde_no_desborda(self):
        self.sesion("s1", [user("x", ts=hace(600)), pr(1592, hace(1))])
        p = self.panel()
        fila = self.fila(p)
        self.assertNotIn("1592", fila)
        self.assertLessEqual(len(fila), 170)

    def test_spinner_en_agente_con_alarma_que_sigue_trabajando(self):
        ent = [user("x")]
        for k in range(3):
            ent += [tool(f"t{k}", "Bash", {"command": "ls"}), resultado(f"t{k}")]
        self.sesion("s1", ent + [tool("t3", "Bash", {"command": "ls"})])
        p = self.panel()
        self.assertIn("LOOP×4", p.items[0]["alarmas"])
        self.assertIn(self.fila(p)[-1], m.SPINNER)

    def test_worker_cerrado_con_alarma_no_gira(self):
        self.sesion(RAIZ, [user("orquesta")])
        self.sesion(HIJO, [user("tarea", entry="sdk-cli")]
                    + [tool(f"t{k}", "Bash", {"command": "ls"}, entry="sdk-cli") for k in range(3)])
        (self.runs / "padres.tsv").write_text(f"2026-12-08T10:00:00Z\t{RAIZ}\t{HIJO}\timplementar\t/r\n")
        p = self.panel()
        it = next(x for x in p.items if x["sid"] == HIJO)
        self.assertEqual((it["grupo"], bool(it["alarmas"])), (0, True))
        self.assertNotIn(self.fila(p, HIJO)[-1], m.SPINNER)


    def a_las(self, hora, minuto=0):
        """El último HH:MM local de las últimas 24 h: el reloj que se le inyecta al dibujo."""
        y, mes, dia = time.localtime()[:3]
        t = time.mktime((y, mes, dia, hora, minuto, 0, 0, 0, -1))
        return t if t <= time.time() else time.mktime((y, mes, dia - 1, hora, minuto, 0, 0, 0, -1))

    def carril_a(self, ahora, zoom, antes_s=300):
        """El carril de un agente que actuó antes_s antes de `ahora`: (celdas del carril, columna de un instante)."""
        t0 = ahora - antes_s
        self.sesion("s1", [user("x", ts=iso(t0)), texto("ok") | {"timestamp": iso(ahora - 30)}], edad_s=time.time() - ahora + 30)
        p = m.Panel(60 * 24 * 2)
        p.recolectar()
        m.entrada(p, "l")
        p.zoom = zoom
        carril = next(l for l in self.dibujo(p, ahora) if "s1" in l)[-135:]  # 170 de ancho menos 34 de etiqueta y un espacio
        minutos = m.ZOOMS[zoom][0]
        return carril, lambda t: int((t - (ahora - minutos * 60)) / (minutos * 60 / len(carril)))

    def test_la_regla_de_ahora_cierra_el_carril_donde_no_hay_nada_mas(self):
        self.sesion("agente01", [user("x", ts=hace(1500)), texto("ok") | {"timestamp": hace(1400)}], edad_s=1400)
        self.sesion("agente02", [user("y"), tool("t1", "Bash", {"command": "ls"})])
        ent = [user("tarea", ts=hace(900), entry="sdk-cli")]
        for k in range(3):  # un worker con alarma de loop sigue «vivo» aunque ya no haga nada: línea de vida hasta el borde
            ent += [en(tool(f"t{k}", "Bash", {"command": "ls"}, entry="sdk-cli"), hace(800 - k)), resultado_con(f"t{k}", ts=hace(790 - k))]
        self.sesion(RAIZ, [user("orquesta", ts=hace(1000)), texto("ok") | {"timestamp": hace(990)}], edad_s=990)
        self.sesion(HIJO, ent + [texto("ok", entry="sdk-cli") | {"timestamp": hace(700)}], edad_s=700)
        (self.runs / "padres.tsv").write_text(f"2026-12-08T10:00:00Z\t{RAIZ}\t{HIJO}\timplementar\t/r\n")
        p = self.panel()
        self.assertEqual(next(x for x in p.items if x["sid"] == HIJO)["grupo"], 0)
        self.assertEqual(len(self.fila(p, "agente01")), 170)  # sin blancos finales: la regla es la última columna
        self.assertEqual(self.fila(p, "agente01")[-1], "│")  # terminado: nada llega al borde
        self.assertEqual(self.fila(p, HIJO)[-1], "│")  # vivo sin actividad: la línea de vida no tapa la regla
        self.assertIn(self.fila(p, "agente02")[-1], m.SPINNER)  # trabajando: manda el spinner

    def test_el_horario_nocturno_se_sombrea_de_22_a_07_solo_donde_el_carril_esta_vacio(self):
        ahora = self.a_las(9)
        carril, col = self.carril_a(ahora, 2)  # 8 h: 01:00 a 09:00
        k = col(ahora - 2 * 3600)  # las 07:00
        self.assertEqual(set(carril[:k - 2]), {"·"})
        self.assertNotIn("·", carril[k + 2:])
        self.assertIn("»", carril)  # lo que hay en el carril no se tapa
        ahora = self.a_las(23, 30)
        carril, col = self.carril_a(ahora, 1)  # 2 h: 21:30 a 23:30
        k = col(ahora - 90 * 60)  # las 22:00
        self.assertNotIn("·", carril[:k - 2])
        self.assertEqual(set(carril[k + 2:col(ahora - 300) - 2]), {"·"})

    def test_de_dia_no_hay_sombreado_y_de_madrugada_cubre_todo_lo_vacio(self):
        carril, _ = self.carril_a(self.a_las(12), 0)
        self.assertNotIn("·", carril)
        carril, _ = self.carril_a(self.a_las(3), 0)
        self.assertNotIn(" ", carril)
        self.assertLessEqual(set(carril), set("·»─▄│"))  # lo vacío, sombreado; lo demás, intacto
        self.assertTrue({"»", "─"} <= set(carril))

    def guardado(self):
        return json.loads((m.ESTADO / "panel.json").read_text())

    def abrir_carriles(self, p):
        m.entrada(p, "l")
        return [sin_color(l) for l in p.pantalla(170, 40)]

    def test_el_zoom_se_guarda_y_un_panel_nuevo_lo_usa_al_abrir_carriles_no_antes(self):
        self.sesion("s1", [user("x", ts=hace(3 * 3600)), texto("ok") | {"timestamp": hace(3 * 3600 - 60)}], edad_s=3 * 3600)
        p = self.panel()
        m.entrada(p, "-")
        m.entrada(p, "-")
        self.assertEqual(self.guardado()["zoom"], 2)
        self.assertEqual([f for f in os.listdir(m.ESTADO) if f.startswith("panel")], ["panel.json"])  # escritura atómica: sin restos
        otro = m.Panel(30)
        otro.recolectar()
        self.assertEqual(otro.items, [])  # las tarjetas no se ensanchan: el zoom es de carriles
        self.assertTrue(any(l.startswith("ventana 8 h") for l in self.abrir_carriles(otro)))
        self.assertEqual(len(otro.items), 1)

    def test_un_zoom_ausente_o_roto_es_el_de_siempre(self):
        m.ESTADO.mkdir(parents=True)
        for contenido in (None, "{no es json", "[2]", '{"zoom": 3}', '{"zoom": 9}', '{"zoom": -1}', '{"zoom": "2"}', '{"zoom": true}', '{"zoom": 1.5}'):
            with self.subTest(contenido):
                (m.ESTADO / "panel.json").unlink(missing_ok=True)
                if contenido:
                    (m.ESTADO / "panel.json").write_text(contenido)
                self.assertTrue(any(l.startswith("ventana 30 min") for l in self.abrir_carriles(m.Panel(30))))

    def test_mas_o_menos_parten_del_zoom_guardado_aunque_no_se_haya_dibujado_carriles(self):
        m.ESTADO.mkdir(parents=True)
        (m.ESTADO / "panel.json").write_text('{"zoom": 2}')
        p = m.Panel(30)
        m.entrada(p, "l")
        m.entrada(p, "+")
        self.assertEqual((p.zoom, self.guardado()["zoom"]), (1, 1))

    def test_guardar_otra_preferencia_no_pierde_el_zoom_que_aun_no_se_aplico(self):
        m.ESTADO.mkdir(parents=True)
        (m.ESTADO / "panel.json").write_text('{"zoom": 2}')
        m.entrada(m.Panel(30), "d")  # agrupar guarda panel.json
        self.assertEqual(self.guardado()["zoom"], 2)


class DetalleCorto(Base):
    """M3: cabecera de 3 líneas, pestañas nuevas, sin ruido y con el segundo plano marcado."""

    def panel(self, entradas, sid="s1"):
        self.sesion(sid, entradas)
        p = m.Panel(30)
        p.recolectar()
        p.detalle = sid
        return p

    def ver(self, p, pestaña=None, W=170):
        if pestaña:
            p.tab = m.TABS.index(pestaña)
        return [sin_color(l) for l in p.pantalla(W, 60, interactivo=False)]

    def completa(self):
        ent = [{"type": "ai-title", "aiTitle": "Arreglar login"}, {"type": "permission-mode", "permissionMode": "bypassPermissions"},
               pr(1592, hace(60)), user("x") | {"gitBranch": "fix/login"}, tool("e1", "Edit", {"file_path": "/r/a.py"}), resultado("e1")]
        for k in range(10):
            ent += [tool(f"b{k}", "Bash", {"command": f"false {k}", "description": f"Falla {k}"}), resultado(f"b{k}", error=True)]
        return self.panel(ent + [tool("e2", "Write", {"file_path": "/r/b.py"}, ctx=300_000)])

    def agentes(self, n=3):
        """n agentes de edades distintas: el orden de la grilla no es el de creación."""
        for k in range(n):
            self.sesion(f"s{k}", [{"type": "ai-title", "aiTitle": f"Tarea {chr(65 + k)}"}, user(f"x{k}"), texto("ok")], edad_s=60 * (n - k))
        p = m.Panel(30)
        p.recolectar()
        return p

    def lateral(self, p, W=200, H=50):
        return [sin_color(l) for l in p.pantalla(W, H)]

    def tarjetas(self, lineas):
        return [x for l in lineas for x in re.findall(r"╭. (s\d+) Tarea", l)]

    def test_con_160_columnas_o_mas_el_detalle_lleva_tarjetas_compactas_a_la_derecha_y_con_menos_no(self):
        p = self.agentes()
        p.detalle = "s1"
        for W, hay in ((120, False), (159, False), (160, True), (200, True)):
            lineas = self.lateral(p, W)
            self.assertEqual(self.tarjetas(lineas) != [], hay, W)
            self.assertTrue(all(m.ancho(l) <= W for l in lineas), W)
            self.assertTrue(all(l.endswith("╮") for l in lineas if "╭" in l), W)  # la columna llega entera al borde derecho
            self.assertTrue(lineas[2].startswith("Tarea B"), W)  # el detalle sigue a la izquierda
        self.assertEqual(sorted(self.tarjetas(self.lateral(p, 200))), ["s0", "s1", "s2"])

    def test_la_columna_lateral_sigue_el_orden_de_la_grilla_en_cada_modo(self):
        p = self.agentes(5)
        p.orden_i = [n for n, _ in m.ORDENES].index("estado")  # por estado: el de nacimiento sería el de creación y no probaría nada
        for modo in ("", "estado", "directorio", "familias"):
            with self.subTest(modo):
                p.detalle, p.agrupar, p.agrupar_por = None, modo == "familias", "" if modo == "familias" else modo
                p.pantalla(200, 60)
                grilla = [it["sid"] for it in p.orden]
                self.assertEqual(len(grilla), 5)
                p.detalle = "s2"
                self.assertEqual(self.tarjetas(self.lateral(p, 200, 60)), grilla)
        p.detalle, p.agrupar, p.agrupar_por = None, False, ""
        p.pantalla(200, 60)
        self.assertNotEqual([it["sid"] for it in p.orden], sorted(it["sid"] for it in p.orden))  # no es el orden de creación

    def test_la_tarjeta_del_agente_abierto_va_resaltada_y_solo_esa(self):
        p = self.agentes()
        p.detalle = "s1"
        tty, m.TTY = m.TTY, True
        try:
            resaltadas = [sin_color(l) for l in p.pantalla(200, 50) if "\x1b[1;97m╭" in l]
        finally:
            m.TTY = tty
        self.assertEqual(len(resaltadas), 1)
        self.assertIn("s1 Tarea B", resaltadas[0])

    def test_click_en_una_tarjeta_lateral_abre_ese_agente_sin_cerrar_el_detalle_y_las_teclas_siguen(self):
        p = self.agentes()
        p.detalle, p.tab = "s1", 2
        lineas = self.lateral(p)
        p.scroll = 7  # el dibujo lo acota al texto que hay: se fija después
        y = next(k for k, l in enumerate(lineas, 1) if "s0 Tarea A" in l)
        m.entrada(p, f"\x1b[<0;20;{y}M")  # un click en el texto del detalle no cambia de agente
        self.assertEqual(p.detalle, "s1")
        p.ultimo_click = (0.0, None)
        m.entrada(p, f"\x1b[<0;190;{y}M")
        self.assertEqual((p.detalle, p.tab, p.sel_sid, p.scroll), ("s0", 0, "s0", 0))
        m.entrada(p, f"\x1b[<0;190;{y}M")  # dos clicks seguidos no son el doble click que cierra
        self.assertEqual(p.detalle, "s0")
        m.entrada(p, f"\x1b[<0;20;{y}M")  # ni el primer click en el texto, justo después de uno lateral
        self.assertEqual(p.detalle, "s0")
        p.pantalla(200, 50)
        m.entrada(p, "2")
        self.assertEqual(m.TABS[p.tab], "turnos")
        m.entrada(p, "\x1b")
        self.assertIsNone(p.detalle)

    def test_con_mas_agentes_de_los_que_caben_el_abierto_se_ve_y_la_ventana_no_salta_al_hacer_click(self):
        p = self.agentes(12)
        p.pantalla(200, 30)
        ultimo = p.orden[-1]["sid"]
        p.detalle = ultimo
        lineas = self.lateral(p, 200, 30)
        visibles = self.tarjetas(lineas)
        self.assertIn(ultimo, visibles)
        self.assertLess(len(visibles), 12)
        self.assertTrue(any(re.search(rf"agentes \d+–12 de 12", l) for l in lineas))
        y = next(k for k, l in enumerate(lineas, 1) if f"{visibles[0]} Tarea" in l)
        m.entrada(p, f"\x1b[<0;190;{y}M")
        self.assertEqual(p.detalle, visibles[0])
        self.assertEqual(self.tarjetas(self.lateral(p, 200, 30)), visibles)
        p = self.agentes(12)  # abierto uno de los primeros: la columna parte de la primera tarjeta y no se mueve al elegir otra
        p.pantalla(200, 30)
        grilla = [it["sid"] for it in p.orden]
        p.detalle = grilla[2]
        lineas = self.lateral(p, 200, 30)
        primeras = self.tarjetas(lineas)
        self.assertEqual(primeras, grilla[:len(primeras)])
        y = next(k for k, l in enumerate(lineas, 1) if f"{grilla[3]} Tarea" in l)
        m.entrada(p, f"\x1b[<0;190;{y}M")
        self.assertEqual((p.detalle, self.tarjetas(self.lateral(p, 200, 30))), (grilla[3], primeras))

    def test_las_terminadas_viejas_plegadas_en_la_grilla_tampoco_van_en_la_columna_lateral(self):
        self.sesion("s0", [{"type": "ai-title", "aiTitle": "Tarea A"}, user("x"), texto("ok")], edad_s=60)
        self.sesion("s1", [{"type": "ai-title", "aiTitle": "Tarea B"}, user("x", entry="sdk-cli"), texto("ok", entry="sdk-cli")],
                    edad_s=m.TERMINADA_PLIEGA_S + 300)
        p = m.Panel(30)
        p.recolectar()
        p.pantalla(200, 50)
        self.assertEqual([it["sid"] for it in p.orden], ["s0"])
        p.detalle = "s0"
        self.assertEqual(self.tarjetas(self.lateral(p)), ["s0"])

    def test_abrir_un_aviso_y_volver_con_la_columna_lateral_deja_elegido_el_mismo_aviso(self):
        p = self.agentes(5)
        p.pantalla(200, 50)
        for k, sid in enumerate(["s4", "s3", "s0", "s2", "s1"]):  # en otro orden que el de la grilla
            p.avisos.appendleft((time.time() - k, f"aviso de {sid}", False, sid))
        m.entrada(p, "n")
        p.pantalla(200, 50)
        for _ in range(3):
            m.entrada(p, "j")
        p.orden.reverse()  # distinto del de la columna lateral
        elegido, orden = p.avisos[p.sel][1], list(p.orden)
        m.entrada(p, "\r")
        self.assertIsNotNone(p.detalle)
        p.pantalla(200, 50)
        m.entrada(p, "\x1b")
        p.pantalla(200, 50)
        self.assertEqual((p.avisos[p.sel][1], p.orden), (elegido, orden))

    def test_el_agente_abierto_desde_otro_lado_sale_en_la_columna_aunque_este_plegado_en_la_grilla(self):
        self.sesion("s0", [{"type": "ai-title", "aiTitle": "Tarea A"}, user("x"), texto("ok")], edad_s=60)
        self.sesion("s1", [{"type": "ai-title", "aiTitle": "Tarea B"}, user("x", entry="sdk-cli"), texto("ok", entry="sdk-cli")],
                    edad_s=m.TERMINADA_PLIEGA_S + 300)
        p = m.Panel(30)
        p.recolectar()
        p.detalle, p.sel_sid = "s1", "s0"
        self.assertEqual(sorted(self.tarjetas(self.lateral(p))), ["s0", "s1"])

    def test_con_todos_los_grupos_plegados_un_click_en_el_detalle_no_despliega_ni_guarda_nada(self):
        p = self.agentes(3)
        p.agrupar_por = "estado"
        p.plegados = {f"estado:{g}" for g in range(5)}
        p.detalle = "s1"
        self.lateral(p)
        self.assertEqual([z for z in p.zonas if z[3].startswith("\x00g:")], [])
        m.entrada(p, "\x1b[<0;20;3M")
        self.assertEqual(p.plegados, {f"estado:{g}" for g in range(5)})
        self.assertFalse((m.ESTADO / "panel.json").exists())

    def test_la_columna_lateral_no_desalinea_el_detalle_con_textos_largos(self):
        largo = "palabra larguísima " * 30
        self.sesion("s0", [{"type": "ai-title", "aiTitle": largo}, user(largo), texto(largo, thinking=largo),
                           tool("b1", "Bash", {"command": largo, "description": largo + "\nsegunda"}), resultado("b1", error=True),
                           tool("q1", "AskUserQuestion", {"questions": [{"question": largo}]})])
        self.sesion("s1", [{"type": "ai-title", "aiTitle": "Tarea B"}, user("x"), texto("ok")])
        p = m.Panel(30)
        p.recolectar()
        p.detalle = "s0"
        for W in (160, 200):
            for k, nombre in enumerate(p.tabs()):
                p.tab = k
                lineas = self.lateral(p, W)
                self.assertTrue(any("╭" in l for l in lineas), (W, nombre))
                self.assertTrue(all(l.endswith(("╮", "│", "╯")) for l in lineas if "╭" in l or "╰" in l), (W, nombre))
                self.assertTrue(all(m.ancho(l) == W for l in lineas if l.rstrip().endswith(("╮", "╯"))), (W, nombre))

    def test_ninguna_linea_del_detalle_pasa_su_ancho_ni_con_razonamiento_largo_ni_con_turnos_fallidos(self):
        # con la columna lateral, lo que pasa del ancho del detalle empuja las tarjetas de la derecha
        largo = "razonamiento sin cortar " * 20
        ent = []
        for k in range(3):
            ent += [user(f"pedido {k} " * 10), texto("ok", thinking=largo), tool(f"b{k}", "Bash", {"command": "false"}),
                    resultado(f"b{k}", error=True)]
        p = self.panel(ent)
        ahora = time.time()
        for W in (m.LATERAL_MIN_W - m.LATERAL_W - 1, 200 - m.LATERAL_W - 1):  # el ancho que le deja la columna lateral
            for k, nombre in enumerate(p.tabs()):
                with self.subTest(W=W, pestaña=nombre):
                    p.tab = k
                    lineas = [sin_color(l) for l in p.dib_detalle(W, 60, ahora)]
                    self.assertTrue(any(l.strip() for l in lineas))
                    self.assertEqual([l for l in lineas if m.ancho(l) > W], [])

    def test_cabecera_de_tres_lineas_y_pestanas(self):
        lineas = self.ver(self.completa())
        self.assertEqual(lineas[2], "Arreglar login")
        for esperado in ("estado: ejecutando Write", "runtime:", "turno", "modo bypass", "opus-5-5", "ctx 30%"):
            self.assertIn(esperado, lineas[3])
        self.assertEqual(lineas[4], "repo · fix/login · ? · s1 · archivos 2 · fallos 10 · PR #1592")
        self.assertEqual(lineas[5].split(), ["1", "pasos", "2", "turnos", "3", "conversación", "4", "prompt", "5", "comando"])
        self.assertTrue(lineas[6].startswith("───"))

    def test_ninguna_linea_de_cabecera_pasa_el_ancho(self):
        lineas = self.ver(self.completa(), W=80)
        self.assertTrue(all(len(l) <= 80 for l in lineas[2:5]), lineas[2:5])

    def test_pasos_lleva_archivos_y_fallos_arriba(self):
        lineas = self.ver(self.completa(), "pasos")[7:]
        self.assertTrue(lineas[0].startswith("archivos editados: b.py, a.py"), lineas[0])
        self.assertTrue(lineas[1].startswith("fallaron: "), lineas[1])
        self.assertIn("◆", lineas[2] + lineas[3])

    def test_turnos_tiene_el_ciclo_en_una_linea_y_la_tabla(self):
        lineas = self.ver(self.completa(), "turnos")[7:]
        ciclo = lineas[0]
        for esperado in ("pensar → [actuar · Write", "→ observar", "herramientas/min", "sin loop"):
            self.assertIn(esperado, ciclo)
        self.assertEqual(lineas[1].strip(), "turnos:")
        self.assertIn("12 vueltas", lineas[2])
        self.assertIn("10 fallos", lineas[2])

    def test_turnos_avisa_sondeo_y_loop_sin_pasar_el_ancho(self):
        largo = "for i in $(seq 1 19); do sleep 30; done; gh pr checks 12 " + "x" * 200
        for errores, esperado in ((False, "sondeo ×3"), (True, "LOOP ×3")):
            ent = [user("espera CI")]
            for k in range(3):
                ent += [tool(f"t{k}", "Bash", {"command": largo}), resultado(f"t{k}", error=errores)]
            ciclo = self.ver(self.panel(ent), "turnos", W=100)[7]
            self.assertIn(esperado, ciclo)
            self.assertLessEqual(len(ciclo), 100)

    def test_razonamiento_solo_si_hay_texto(self):
        p = self.panel([user("x"), texto("a", thinking="pienso esto")])
        self.assertIn("6 razonamiento", next(l for l in self.ver(p) if "1 pasos" in l))
        p = self.panel([user("x"), texto("a", thinking="")], sid="s2")
        self.assertNotIn("razonamiento", next(l for l in self.ver(p) if "1 pasos" in l))

    def test_teclas_siguen_el_orden_y_el_tab_solo_recorre_las_visibles(self):
        p = self.panel([user("x"), tool("t1", "Read")])
        for tecla, nombre in zip("12345", ("pasos", "turnos", "conversación", "prompt", "comando")):
            m.entrada(p, tecla)
            self.assertEqual(m.TABS[p.tab], nombre)
        m.entrada(p, "6")  # no existe
        self.assertEqual(m.TABS[p.tab], "comando")
        m.entrada(p, "\t")
        self.assertEqual(m.TABS[p.tab], "pasos")
        m.entrada(p, "\x1b[D")
        self.assertEqual(m.TABS[p.tab], "comando")

    def test_pestana_que_no_existe_en_otro_agente_no_rompe(self):
        p = self.panel([user("x"), tool("t1", "Read")])
        p.tab = m.TABS.index("razonamiento")
        self.assertIn("5 comando", self.ver(p)[5])
        self.assertEqual(m.TABS[p.tab], "comando")

    def test_no_response_requested_no_es_un_paso(self):
        s = self.seguir("s1", [user("x"), texto("listo"), texto("No response requested.")])
        self.assertEqual([t for _, tipo, t in s.eventos if tipo == "«"], ["listo"])
        self.assertEqual((s.texto, s.fase), ("listo", "fin"))

    def test_bash_en_segundo_plano_se_marca(self):
        p = self.panel([user("x"), tool("b1", "Bash", {"command": "npm run dev", "run_in_background": True,
                                                       "description": "Levantar " + "el servidor " * 20}),
                        resultado("b1"), tool("b2", "Bash", {"command": "ls", "description": "Listar"}), resultado("b2")])
        for W in (100, 170):
            lineas = self.ver(p, "pasos", W=W)
            fondo = next(l for l in lineas if "Levantar" in l)
            self.assertIn("⇢ en segundo plano", fondo)
            self.assertNotIn("✓", fondo)
            self.assertLessEqual(len(fondo), W)
            self.assertIn("✓ 0s", next(l for l in lineas if "Listar" in l))


class TecladoPrimero(Base):
    """A5: salto por letra, aviso de mouse, compacto automático, barra de una fila y ayuda."""

    def poblar(self, n=3):
        for k in range(n):
            self.sesion(f"{k:08x}-0000-0000-0000-000000000000",
                        [{"type": "ai-title", "aiTitle": f"Tarea número {k}"}, user(f"pedido {k}"), tool(f"t{k}", "Read")])
        p = m.Panel(30)
        p.recolectar()
        return p

    def ver(self, p, W=170, H=60):
        return [sin_color(l) for l in p.pantalla(W, H)]

    def etiquetas(self, p, vista):
        """letra → sid8, leído de lo que se ve en pantalla."""
        lineas = self.ver(p)
        halladas = {}
        for y, l in enumerate(lineas):
            if vista == "tarjetas":
                for letra, k in re.findall(r"╭([a-z]) Tarea número (\d)", l):
                    halladas[letra] = f"{int(k):08x}"
            elif vista == "mapa":
                for x in re.finditer(r"╭([a-z])─", l):
                    halladas[x[1]] = re.search(r"[0-9a-f]{8}", lineas[y + 1][x.start():x.start() + 28])[0]
            else:
                x = re.match(r"([a-z]) .*?([0-9a-f]{8}) ", l)
                if x:
                    halladas[x[1]] = x[2]
        return halladas

    def casos(self):
        p = self.poblar()
        for vista, agrupar in (("tarjetas", False), ("tarjetas", True), ("mapa", False), ("carriles", False)):
            p.vista, p.agrupar, p.detalle, p.sel = m.VISTAS.index(vista), agrupar, None, 0
            yield p, vista

    def test_salto_etiqueta_cada_elemento_y_repetir_la_letra_abre(self):
        for p, vista in self.casos():
            self.assertEqual(self.etiquetas(p, vista), {}, vista)
            m.entrada(p, ";")
            vistas = self.etiquetas(p, vista)
            self.assertEqual(sorted(vistas), ["a", "b", "c"], vista)
            self.assertEqual(len(set(vistas.values())), 3, vista)
            m.entrada(p, "b")
            self.assertIsNone(p.detalle, vista)
            self.assertEqual(p.elegida()["sid"][:8], vistas["b"], vista)
            self.ver(p)
            m.entrada(p, "b")
            self.assertEqual(p.detalle[:8], vistas["b"], vista)
            p.detalle = None
            self.assertEqual(self.etiquetas(p, vista), {}, vista)

    def test_salto_enter_abre_y_esc_sale(self):
        p = self.poblar()
        self.ver(p)
        m.entrada(p, ";")
        vistas = self.etiquetas(p, "tarjetas")
        m.entrada(p, "c")
        m.entrada(p, "\r")
        self.assertEqual(p.detalle[:8], vistas["c"])
        p.detalle = None
        m.entrada(p, ";")
        self.ver(p)
        m.entrada(p, "a")
        m.entrada(p, "\x1b")
        self.assertIsNone(p.detalle)
        self.assertEqual(self.etiquetas(p, "tarjetas"), {})

    def test_la_letra_sigue_a_su_agente_aunque_cambie_el_orden(self):
        p = self.poblar()
        m.entrada(p, ";")
        antes = self.etiquetas(p, "tarjetas")
        p.orden_i = [n for n, _ in m.ORDENES].index("recientes")
        for it in p.items:  # la tarjeta «a» pasa a ser la más antigua: se va al final
            it["s"].mtime = 1000 if it["sid"][:8] == antes["a"] else 2000
        self.assertEqual(p.visibles()[-1]["sid"][:8], antes["a"])
        self.assertEqual(self.etiquetas(p, "tarjetas"), antes)
        m.entrada(p, "a")
        self.ver(p)
        self.assertEqual(p.elegida()["sid"][:8], antes["a"])

    def test_otra_tecla_sale_del_salto_y_hace_lo_suyo(self):
        p = self.poblar()
        m.entrada(p, ";")
        self.ver(p)
        m.entrada(p, "m")
        self.assertEqual(m.VISTAS[p.vista], "mapa")
        self.assertEqual(self.etiquetas(p, "mapa"), {})

    def test_un_click_sale_del_salto(self):
        p = self.poblar()
        m.entrada(p, ";")
        self.ver(p)
        x0, _, y0, _, _ = p.rects[1]
        m.entrada(p, f"\x1b[<0;{x0 + 2};{y0 + 1}M")
        self.assertEqual(self.etiquetas(p, "tarjetas"), {})
        self.assertEqual(p.sel, 1)

    def test_aviso_de_mouse_a_los_30s_una_sola_vez(self):
        p = m.Panel(30)
        p.revisar_mouse(p.abierto + 29)
        self.assertEqual(p.aviso, "")
        p.revisar_mouse(p.abierto + 31)
        self.assertEqual(p.aviso, "¿Sin click? En Terminal.app: Visualización → Permitir informe del ratón (⌘R)")
        self.assertIn("¿Sin click?", "\n".join(self.ver(p, 100, 30)))
        m.entrada(p, "j")
        p.revisar_mouse(p.abierto + 90)
        self.assertEqual(p.aviso, "")

    def test_sin_aviso_si_ya_llego_el_mouse(self):
        p = m.Panel(30)
        m.entrada(p, "\x1b[<65;3;4M")
        p.revisar_mouse(p.abierto + 31)
        self.assertEqual(p.aviso, "")

    def test_compacto_automatico_cuando_caben_menos_de_4(self):
        p = self.poblar()
        self.ver(p, 100, 24)  # 2 columnas × 1 fila
        self.assertTrue(p.compacto)
        self.ver(p, 170, 50)
        self.assertFalse(p.compacto)
        p.pantalla(100, 24, interactivo=False)  # --una respeta lo pedido con -z
        self.assertFalse(p.compacto)

    def test_z_manda_sobre_el_compacto_automatico(self):
        p = self.poblar()
        self.ver(p, 100, 24)
        m.entrada(p, "z")
        self.ver(p, 100, 24)
        self.assertFalse(p.compacto)
        m.entrada(p, "z")
        self.ver(p, 170, 50)
        self.assertTrue(p.compacto)

    def test_barra_de_una_fila_con_lo_frecuente(self):
        p = self.poblar()
        for W in (80, 100, 170):
            self.assertEqual(len(p.filas_pie(W)), 1, W)
            barra = self.ver(p, W, 40)[-1]
            for boton in ("detalle", "mapa", "carriles", "prs", "avisos", "salto", "ayuda", "salir"):
                self.assertIn(boton, barra, W)
            self.assertLessEqual(len(barra), W)
            self.assertEqual({t for *_, y, t in p.zonas if y == len(self.ver(p, W, 40))}, {"\r", "m", "l", "p", "n", ";", "?", "q"})

    def test_ayuda_lista_todas_las_teclas_y_cualquiera_la_cierra(self):
        p = self.poblar()
        self.ver(p)
        x0, _, y, _ = next(z for z in p.zonas if z[3] == "?")
        m.entrada(p, f"\x1b[<0;{x0};{y}M")
        m.entrada(p, f"\x1b[<0;{x0};{y}m")  # soltar el botón no la cierra
        txt = "\n".join(self.ver(p, 80, 24))
        for tecla in ("Enter", "Esc", "Tab", ";", "1-9", "1-6", "v", "m", "l", "p", "n", "a", "t", "+", "-",
                      "g", "z", "s", "o", "f", "/", "r", "x", "c", "?", "q"):
            self.assertIn(tecla, txt.split(), tecla)
        self.assertTrue(all(len(l) <= 80 for l in self.ver(p, 80, 24)))
        self.assertTrue(m.entrada(p, "m"))  # solo cierra
        self.assertEqual(m.VISTAS[p.vista], "tarjetas")
        self.assertNotIn("rotar", "\n".join(self.ver(p)))
        m.entrada(p, "?")
        self.assertFalse(m.entrada(p, "q"))


class BucleEnVivo(Base):
    def test_el_bucle_mide_avisa_revisa_el_mouse_y_atiende_teclas(self):
        llamadas, teclas, salida = [], [b"n", b"q"], io.StringIO()
        anota = lambda nombre: lambda *a: llamadas.append(nombre)
        cambios = [(m, "TTY", True), (m.sys, "stdin", types.SimpleNamespace(isatty=lambda: True, fileno=lambda: 0)),
                   (m.sys, "stdout", salida), (m.termios, "tcgetattr", lambda fd: None),
                   (m.termios, "tcsetattr", lambda *a: None), (m.tty, "setcbreak", lambda fd: None),
                   (m.select, "select", lambda *a: ([0], [], [])), (m.os, "read", lambda fd, n: teclas.pop(0)),
                   (m.Uso, "tick", anota("uso")), (m.Memoria, "tick", anota("memoria")), (m.Agentes, "tick", lambda *a: None),
                   (m.Panel, "avisar", anota("avisar")), (m.Panel, "revisar_mouse", anota("mouse")),
                   (m.Panel, "atender_salto", anota("salto"))]
        originales = [(obj, nombre, getattr(obj, nombre)) for obj, nombre, _ in cambios]
        try:
            for obj, nombre, valor in cambios:
                setattr(obj, nombre, valor)
            m.panel([])
        finally:
            for obj, nombre, valor in originales:
                setattr(obj, nombre, valor)
        self.assertEqual(set(llamadas), {"uso", "memoria", "avisar", "mouse", "salto"})
        self.assertIn(f"\x1b]2;jAIv-{os.getpid()}\x07", salida.getvalue())  # título único por instancia
        self.assertIn("Sin avisos", salida.getvalue())
        self.assertEqual(teclas, [])


class BucleAlSalir(Base):
    def correr(self, trozos):
        """El bucle real con la terminal de mentira; cada trozo es lo que devuelve un os.read."""
        self.modos, self.salida, self.cerrados, self.revisados, vistas = [], io.StringIO(), [], [], []

        def leer(fd, n):
            trozo = trozos.pop(0)
            if isinstance(trozo, BaseException):
                raise trozo
            return trozo
        original = m.entrada
        cambios = [(m, "TTY", True), (m.sys, "stdin", types.SimpleNamespace(isatty=lambda: True, fileno=lambda: 0)),
                   (m.sys, "stdout", self.salida), (m.termios, "tcgetattr", lambda fd: "como estaba"),
                   (m.termios, "tcsetattr", lambda fd, cuando, modo: self.modos.append(modo)),
                   (m.tty, "setcbreak", lambda fd: None), (m.select, "select", lambda *a: ([0], [], [])),
                   (m.os, "read", leer), (m.Uso, "tick", lambda u: None), (m.Uso, "cerrar", lambda u: self.cerrados.append(1)),
                   (m, "SALTAR", self.tmp / "saltar"), (m.Panel, "revisar_replies", lambda p: self.revisados.append(1)),
                   (m.Memoria, "tick", lambda s: None), (m.Agentes, "tick", lambda *a: None), (m, "notificar", lambda *a: None),
                   (m, "entrada", lambda p, k, *a: (original(p, k, *a), vistas.append(m.VISTAS[p.vista]))[0])]
        originales = [(obj, nombre, getattr(obj, nombre)) for obj, nombre, _ in cambios]
        try:
            for obj, nombre, valor in cambios:
                setattr(obj, nombre, valor)
            m.panel([])
        finally:
            for obj, nombre, valor in originales:
                setattr(obj, nombre, valor)
        return vistas

    def test_restaura_la_terminal_aunque_el_bucle_reviente(self):
        with self.assertRaises(RuntimeError):
            self.correr([RuntimeError("boom")])
        self.assertEqual(self.modos, ["como estaba"])
        self.assertIn(m.MOUSE_OFF, self.salida.getvalue())
        self.assertIn("\033[?25h", self.salida.getvalue())
        self.assertEqual(self.cerrados, [1])

    def test_con_la_pregunta_abierta_sigue_refrescando_y_avisando(self):
        vistas, paneles = [], []

        def bloquea(*a):
            raise AssertionError("input() detiene el bucle")
        m.input = bloquea
        self.addCleanup(delattr, m, "input")
        for nombre, valor in (("REFRESCO_S", 0),):
            self.addCleanup(setattr, m, nombre, getattr(m, nombre))
            setattr(m, nombre, valor)
        self.addCleanup(setattr, m.termios, "tcflush", m.termios.tcflush)
        m.termios.tcflush = lambda *a: None
        self.addCleanup(setattr, m.Panel, "avisar", m.Panel.avisar)

        def avisar(p):
            paneles.append(p)
            vistas.append(p.prompt and p.prompt[1])
        m.Panel.avisar = avisar
        enie = "ñ".encode()
        self.correr([b"/", b"a", enie[:1], enie[1:], b"o", b"\r", b"q"])
        self.assertEqual(vistas, [None, "", "a", "a", "añ", "año", None])
        self.assertEqual(paneles[-1].busqueda, "año")

    def test_el_titulo_de_la_pestana_cuenta_a_los_que_te_esperan_y_se_restaura_al_salir(self):
        q = {"questions": [{"question": "¿Despliego?", "options": [{"label": "Sí"}]}]}
        self.sesion("s1", [user("x"), tool("q1", "AskUserQuestion", q)])
        self.sesion("s2", [user("x"), tool("q2", "AskUserQuestion", q)])
        self.correr([b"q"])
        salida = self.salida.getvalue()
        self.assertIn(f"\x1b]0;2 te esperan · jAIv-{os.getpid()}\x07", salida)
        self.assertTrue(salida.endswith("\x1b]0;\x07\x1b]2;\x07\x1b[?25h\x1b[2J\x1b[H"), repr(salida[-40:]))

    def test_el_titulo_se_escribe_solo_cuando_cambia_no_en_cada_cuadro(self):
        self.sesion("s1", [user("x"), tool("q1", "AskUserQuestion", {"questions": [{"question": "¿Despliego?"}]})])
        self.correr([b"j", b"j", b"j", b"q"])
        self.assertEqual(self.salida.getvalue().count(f"\x1b]0;1 te espera · jAIv-{os.getpid()}\x07"), 1)

    def test_sin_nadie_esperando_el_titulo_no_cambia_ni_dice_cero(self):
        self.sesion("s1", [user("x"), tool("t1", "Read")])
        self.correr([b"q"])
        self.assertNotIn("te esper", self.salida.getvalue())

    def test_el_titulo_va_en_singular_con_uno_y_sin_numero_con_ninguno(self):
        self.assertEqual(m.titulo_pestana(1), f"1 te espera · jAIv-{os.getpid()}")
        self.assertEqual(m.titulo_pestana(3), f"3 te esperan · jAIv-{os.getpid()}")
        self.assertEqual(m.titulo_pestana(0), f"jAIv-{os.getpid()}")  # el id único del que depende el click en una notificación

    def test_el_bucle_revisa_los_replies(self):
        self.correr([b"q"])
        self.assertEqual((self.revisados, self.cerrados), ([1], [1]))

    def test_la_captura_de_una_vez_tambien_cierra_usage(self):
        cerrados = []
        cambios = [(m.Uso, "esperar", lambda u: None), (m.Uso, "cerrar", lambda u: cerrados.append(1)),
                   (m.Memoria, "esperar", lambda mem: None), (m.sys, "stdout", io.StringIO())]
        originales = [(obj, nombre, getattr(obj, nombre)) for obj, nombre, _ in cambios]
        try:
            for obj, nombre, valor in cambios:
                setattr(obj, nombre, valor)
            m.panel(["--una"])
        finally:
            for obj, nombre, valor in originales:
                setattr(obj, nombre, valor)
        self.assertEqual(cerrados, [1])

    def test_un_evento_de_mouse_partido_no_se_lee_como_tecla(self):
        vistas = self.correr([b"\x1b[<32;10;5", b"m", b"q"])
        self.assertEqual(vistas, ["tarjetas", "tarjetas"])


class RespuestaEnElDetalle(Base):
    def panel(self, estado, respuesta, vivo=False):
        self.sesion(RAIZ, [user("orquesta")])
        self.sesion(HIJO, [user("tarea", entry="sdk-cli"), tool("so", "StructuredOutput", {}, entry="sdk-cli")])
        (self.runs / "padres.tsv").write_text(f"2026-12-08T10:00:00Z\t{RAIZ}\t{HIJO}\timplementar\t/r\n")
        (self.runs / f"{HIJO}.jsonl").write_text(json.dumps({"structured_output": {"estado": estado, "respuesta": respuesta}}) + "\n")
        if vivo:
            m.en_curso = lambda: f"claude -p sigue --resume {HIJO}"
        p = m.Panel(30)
        p.recolectar()
        p.detalle = HIJO
        return p

    def test_respuesta_completa_y_envuelta_arriba_de_pasos_en_su_color(self):
        respuesta = "Primera línea. " + "palabra " * 30 + "\nÚltima: FIN"
        for estado, color in (("bloqueado", "31"), ("error", "31"), ("terminado", "32")):
            p = self.panel(estado, respuesta)
            tty, m.TTY = m.TTY, True
            try:
                crudas = p.pantalla(80, 60, interactivo=False)
            finally:
                m.TTY = tty
            cuerpo = [sin_color(l) for l in crudas][7:]
            self.assertTrue(cuerpo[0].startswith("Primera línea."), (estado, cuerpo[0]))
            fin = next(k for k, l in enumerate(cuerpo) if l == "Última: FIN")
            self.assertEqual(" ".join(cuerpo[:fin + 1]).split(), respuesta.split(), estado)
            self.assertTrue(crudas[7].startswith(f"\x1b[{color}m"), (estado, crudas[7]))
            self.assertTrue(any("◆" in l for l in cuerpo[fin + 1:]), estado)

    def test_respuesta_larga_se_lee_entera_desplazando(self):
        p = self.panel("bloqueado", "\n".join(f"punto {k:02d}" for k in range(60)))
        vistas = set()
        for _ in range(40):
            txt = "\n".join(sin_color(l) for l in p.pantalla(100, 30))
            vistas |= set(re.findall(r"punto \d\d", txt))
            m.entrada(p, "\x1b[B")
        self.assertEqual(len(vistas), 60)
        self.assertIn("◆", txt)  # al final del desplazamiento quedan los pasos

    def test_worker_que_corre_no_muestra_la_respuesta_vieja(self):
        p = self.panel("terminado", "turno anterior", vivo=True)
        self.assertNotIn("turno anterior", sin_color("\n".join(p.pantalla(120, 40, interactivo=False))))


class ZoomAmpliaAgentes(Base):
    def poblar(self):
        for sid, edad in (("a1", 60), ("b1", 45 * 60), ("c1", 5 * 3600), ("d1", 10 * 3600)):
            self.sesion(sid, [user("x"), {"type": "pr-link", "prNumber": 7},
                              {"type": "cost-state", "totalCostUSD": 10}], edad_s=edad)

    def sids(self, p):
        return {it["sid"] for it in p.items}

    def test_zoom_amplia_la_ventana_y_volver_la_restaura(self):
        self.poblar()
        p = m.Panel(30)
        p.recolectar()
        m.entrada(p, "l")
        for tecla, esperado in (("", {"a1"}), ("-", {"a1", "b1"}), ("-", {"a1", "b1", "c1"}), ("+", {"a1", "b1"}), ("+", {"a1"})):
            if tecla:
                m.entrada(p, tecla)
            self.assertEqual(self.sids(p), esperado, tecla)  # se ve al instante, sin esperar el refresco

    def test_la_ventana_es_el_maximo_entre_m_y_el_zoom(self):
        self.poblar()
        p = m.Panel(360)
        p.zoom = 1
        p.recolectar()
        self.assertEqual(self.sids(p), {"a1", "b1", "c1"})
        p = m.Panel(10)
        p.recolectar()
        self.assertEqual(self.sids(p), {"a1"})

    def test_lo_que_aparece_solo_por_el_zoom_no_avisa_ni_mueve_el_gasto(self):
        self.poblar()
        p = m.Panel(30)
        p.recolectar()
        antes = (set(p.eventos_aviso()), p.hist_costo[-1][1])
        p.zoom = 2
        p.recolectar()
        self.assertEqual(len(p.items), 3)
        self.assertEqual((set(p.eventos_aviso()), p.hist_costo[-1][1]), antes)


class NadaPasaElAncho(Base):
    def poblar(self):
        largo = "palabra larguísima " * 30
        self.sesion(RAIZ, [{"type": "ai-title", "aiTitle": largo}, user(largo), texto(largo, thinking=largo),
                           pr(1592, hace(60), "organizacion/repositorio-con-un-nombre-muy-largo"),
                           tool("b1", "Bash", {"command": largo, "description": largo + "\nsegunda"}), resultado("b1", error=True),
                           tool("q1", "AskUserQuestion", {"questions": [{"question": largo}]})])
        self.sesion(HIJO, [user(largo, entry="sdk-cli"), tool("so", "StructuredOutput", {"respuesta": largo}, entry="sdk-cli")])
        (self.runs / "padres.tsv").write_text(f"{hace(100)}\t{RAIZ}\t{HIJO}\timplementar\t/r\n")
        (self.runs / f"{HIJO}.jsonl").write_text(json.dumps({"structured_output": {"estado": "bloqueado", "respuesta": largo}}) + "\n")
        p = m.Panel(30)
        p.uso.datos = {"principal": m.Uso._leer(Uso.SALIDA, 0), "delegate": m.Uso._leer(Uso.SALIDA, 0)}
        p.memoria.datos = m.Memoria._leer(salidas_memoria())
        p.avisos.appendleft((0, largo, True, None))
        p.recolectar()
        return p

    def test_ninguna_vista_supera_el_ancho(self):
        p = self.poblar()
        tty, m.TTY = m.TTY, True  # con códigos ANSI, como en la terminal
        try:
            for W in (80, 100, 170):
                def mirar(que):
                    lineas = p.pantalla(W, 50)
                    for l in lineas:
                        self.assertNotIn("\n", l, (que, W))
                        self.assertLessEqual(m.ancho(sin_color(l)), W, (que, W, sin_color(l)))
                for vista in m.VISTAS:
                    p.vista, p.detalle, p.ayuda = m.VISTAS.index(vista), None, False
                    mirar(vista)
                p.ayuda = True
                mirar("ayuda")
                p.ayuda = False
                for sid in (RAIZ, HIJO):
                    p.detalle = sid
                    for k, nombre in enumerate(p.tabs()):
                        p.tab = k
                        mirar(nombre)
        finally:
            m.TTY = tty

    def test_recortar_cuenta_solo_lo_visible_y_cierra_el_color(self):
        corta = "\x1b[31mhola\x1b[0m"
        self.assertEqual(m.recortar(corta, 4), corta)
        self.assertEqual(m.recortar("\x1b[31mabcdef\x1b[0m", 4), "\x1b[31mabc…\x1b[0m")
        self.assertEqual(m.recortar("ab漢漢", 4), "ab…\x1b[0m")


SID_A, SID_B = "aaaa1111-2222-3333-4444-555566667777", "bbbb1111-2222-3333-4444-555566667777"
GONE = "ese agente ya no está en la ventana"


class NotificacionLlevaAlAgente(Base):
    def setUp(self):
        super().setUp()
        self._saltar, self._which, self._run, self._popen = m.SALTAR, m.shutil.which, m.subprocess.run, m.subprocess.Popen
        m.SALTAR = self.tmp / "estado con espacio" / "jaiv-saltar"
        self.terminal("Apple_Terminal")
        self.en_ssh()  # que correr los tests por ssh no cambie el camino que se prueba

    def terminal(self, programa):
        antes = os.environ.get("TERM_PROGRAM")
        self.addCleanup(lambda: os.environ.pop("TERM_PROGRAM", None) if antes is None else os.environ.update(TERM_PROGRAM=antes))
        os.environ["TERM_PROGRAM"] = programa

    def en_ssh(self, **variables):
        """Las variables de una sesión ssh: solo las que pases (ninguna = fuera de ssh)."""
        antes = {k: os.environ.pop(k, None) for k in ("SSH_CONNECTION", "SSH_TTY")}

        def restaurar():
            for k, v in antes.items():
                os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
        self.addCleanup(restaurar)
        os.environ.update(variables)

    def tearDown(self):
        m.SALTAR, m.shutil.which, m.subprocess.run, m.subprocess.Popen = self._saltar, self._which, self._run, self._popen
        super().tearDown()

    def llamada(self, *args, instalado=True, salida=None):
        """Captura los argumentos con que se lanza el aviso. terminal-notifier va por Popen (no espera el click);
        osascript, por run. salida: código con que 'termina' terminal-notifier (None = sigue esperando el click)."""
        llamadas = []

        class Proceso:
            def __init__(self, a, **kw):
                llamadas.append(a)

            def wait(self, timeout=None):
                if salida is None:
                    raise m.subprocess.TimeoutExpired("terminal-notifier", timeout)
                return salida
        m.shutil.which = lambda n: "/x/terminal-notifier" if instalado and n == "terminal-notifier" else None
        def run(a, **kw):  # run espera a que termine: terminal-notifier por aquí congelaría el panel
            if str(a[0]).endswith("terminal-notifier"):
                raise AssertionError("terminal-notifier lanzado con run: bloquea hasta el click")
            llamadas.append(a)
        m.subprocess.run = run
        m.subprocess.Popen = Proceso
        hilo = m.notificar(*args)
        if hilo:
            hilo.join(5)  # el que decide el respaldo
        m.subprocess.run, m.subprocess.Popen = self._run, self._popen
        return llamadas[0] if len(llamadas) == 1 else llamadas

    def opcion(self, a, nombre):
        return a[a.index(nombre) + 1]

    def test_con_sid_usa_terminal_notifier(self):
        a = self.llamada("maker: bloqueado", True, SID_A)
        self.assertEqual(a[0], "/x/terminal-notifier")
        self.assertEqual([self.opcion(a, o) for o in ("-title", "-message", "-sound", "-group")],
                         ["jAIv", "maker: bloqueado", "Glass", f"jaiv-{SID_A}"])  # un grupo por agente: no se pisan
        self.assertNotIn("-sound", self.llamada("x", False, SID_A))
        self.assertEqual(self.opcion(self.llamada("[wip] x", False, SID_A), "-message"), "\\[wip] x")

    def test_el_comando_escribe_el_sid_y_trae_la_ventana_de_jaiv(self):
        cmd = self.opcion(self.llamada("x", False, SID_A), "-execute")
        escribir, ventana = cmd.split(" && /usr/bin/osascript ")
        self._run(["/bin/sh", "-c", escribir], check=True)  # de verdad, en una carpeta temporal
        self.assertEqual(self.pedido().read_text(), SID_A)
        for parte in ('tell application "Terminal"', "activate", f'first window whose name contains "jAIv-{os.getpid()}"'):
            self.assertIn(parte, ventana)

    def test_en_otra_terminal_no_abre_terminal_app(self):
        for programa, esperado in (("iTerm.app", "/usr/bin/open -a iTerm"), ("ghostty", "/usr/bin/open -a Ghostty"), ("tmux", "")):
            self.terminal(programa)
            cmd = self.opcion(self.llamada("x", False, SID_A), "-execute")
            self.assertNotIn("osascript", cmd, programa)
            self.assertIn(esperado, cmd, programa)

    def test_un_pedido_viejo_no_abre_nada_al_arrancar(self):
        p = self.panel()
        self.pedido().parent.mkdir(parents=True, exist_ok=True)
        self.pedido().write_text(SID_A)
        os.utime(self.pedido(), (time.time() - 60,) * 2)
        p.atender_salto()
        self.assertEqual((p.detalle, p.aviso, self.pedido().exists()), (None, "", False))

    def test_el_pedido_para_otro_jaiv_no_se_consume(self):
        p = self.panel()
        ajeno = m.SALTAR.with_name(f"{m.SALTAR.name}-1")
        ajeno.parent.mkdir(parents=True, exist_ok=True)
        ajeno.write_text(SID_A)
        p.atender_salto()
        self.assertEqual((p.detalle, ajeno.exists()), (None, True))

    def test_sin_permiso_de_notificaciones_cae_al_aviso_de_siempre(self):
        lanzados = self.llamada("x", False, SID_A, salida=3)  # macOS lo rechaza: terminal-notifier sale con 3
        self.assertEqual([a[0] for a in lanzados], ["/x/terminal-notifier", "osascript"])

    def test_aviso_que_espera_el_click_no_lanza_respaldo(self):
        self.assertEqual(self.llamada("x", False, SID_A)[0], "/x/terminal-notifier")

    def test_sid_raro_va_sin_execute(self):
        for sid in ("s1", "ab'; touch /tmp/x; '", "ab cd", "$(id)", "ABC", "ab\n"):
            a = self.llamada("x", False, sid)
            self.assertEqual(a[0], "/x/terminal-notifier", sid)
            self.assertNotIn("-execute", a, sid)

    def test_sin_sid_o_sin_terminal_notifier_usa_osascript(self):
        for args, instalado in ((("x", True), True), (("x", True, None), True), (("x", True, SID_A), False)):
            a = self.llamada(*args, instalado=instalado)
            self.assertEqual(a[0], "osascript")
            self.assertIn('with title "jAIv"', " ".join(a))

    def test_en_una_sesion_ssh_avisa_con_campana_y_osc_9_sin_terminal_notifier(self):
        for variable in ("SSH_TTY", "SSH_CONNECTION"):
            with self.subTest(variable):
                self.en_ssh(**{variable: "x"})
                salida = io.StringIO()
                with mock.patch.object(m.sys, "stdout", salida):
                    llamadas = self.llamada("maker: bloqueado", True, SID_A)
                self.assertEqual(llamadas, [])  # ni terminal-notifier ni osascript
                self.assertEqual(salida.getvalue(), "\a\033]9;maker: bloqueado\a")  # con sonido: campana y OSC 9

    def test_en_ssh_sin_sonido_solo_va_el_osc_9(self):
        self.en_ssh(SSH_TTY="x")
        salida = io.StringIO()
        with mock.patch.object(m.sys, "stdout", salida):
            self.llamada("maker: colgado", False, SID_A)
        self.assertEqual(salida.getvalue(), "\033]9;maker: colgado\a")

    def test_en_ssh_el_sonido_de_la_config_apaga_la_campana_de_los_avisos_del_panel(self):
        self.en_ssh(SSH_TTY="x")
        for config, campana in (("", 1), ("[avisos]\nsonido = false\n", 0)):
            with self.subTest(config=config):
                m.CONFIG.write_text(config)
                p = self.panel()
                p.avisados = set()
                p.uso.datos = {"principal": {"ts": 0, "limites": [("semana", 100, "")], "extra": ""}}  # un aviso con sonido
                salida = io.StringIO()
                with mock.patch.object(m.sys, "stdout", salida):
                    p.avisar()
                self.assertEqual((salida.getvalue().count("\033]9;"), salida.getvalue().count("\a") - 1), (1, campana))

    def test_en_ssh_un_mensaje_con_caracteres_de_control_no_cierra_el_osc_antes_de_tiempo(self):
        self.en_ssh(SSH_TTY="x")
        salida = io.StringIO()
        with mock.patch.object(m.sys, "stdout", salida):
            self.llamada("hola\x1b]0;x\x07\nfin", False, SID_A)
        self.assertEqual((salida.getvalue().count("\x1b"), salida.getvalue().count("\a")), (1, 1))  # sin sonido: solo el cierre del OSC

    def panel(self):
        self.sesion(SID_A, [{"type": "ai-title", "aiTitle": "Agente A"}, user("x")])
        self.sesion(SID_B, [{"type": "ai-title", "aiTitle": "Agente B"}, user("y")])
        p = m.Panel(30)
        p.recolectar()
        return p

    def test_avisar_pasa_el_sid_y_lo_guarda(self):
        vistos, original = [], m.notificar
        m.notificar = lambda msg, sonido=False, sid=None: vistos.append(sid)
        try:
            p = self.panel()
            p.avisados = set()
            self.sesion(SID_A, [user("x"), {"type": "pr-link", "prNumber": 3}])
            p.recolectar()
            p.uso.datos = {"principal": {"ts": 0, "limites": [("semana", 95, "")], "extra": ""}}
            p.avisar()
        finally:
            m.notificar = original
        self.assertEqual(vistos, [SID_A, None])
        self.assertEqual(sorted(str(a[3]) for a in p.avisos), sorted([SID_A, "None"]))

    def pedir(self, p, sid):
        self.pedido().parent.mkdir(parents=True, exist_ok=True)
        self.pedido().write_text(sid)
        p.atender_salto()

    def pedido(self):
        """Cada jAIv abierto lee su propio pedido."""
        return m.SALTAR.with_name(f"{m.SALTAR.name}-{os.getpid()}")

    def test_el_pedido_de_salto_abre_el_detalle_y_se_borra(self):
        p = self.panel()
        p.atender_salto()  # sin archivo no pasa nada
        self.assertEqual((p.detalle, p.aviso), (None, ""))
        p.ayuda, p.tab = True, 3
        self.pedir(p, SID_B)
        self.assertEqual((p.detalle, p.tab, p.ayuda), (SID_B, 0, False))
        self.assertFalse(self.pedido().exists())

    def test_pedido_de_un_agente_que_salio(self):
        p = self.panel()
        self.pedir(p, "cccc")
        self.assertEqual((p.detalle, p.aviso), (None, GONE))
        self.assertFalse(self.pedido().exists())

    def con_avisos(self):
        p = self.panel()
        for sid, msg in ((SID_A, "de A"), (SID_B, "de B"), ("cccc", "de uno que salió"), (None, "de la cuenta")):
            p.avisos.appendleft((0, msg, False, sid))  # quedan: cuenta, salió, B, A
        m.entrada(p, "n")
        p.pantalla(120, 30)
        return p

    def elegir(self, p, bajadas):
        for _ in range(bajadas):
            m.entrada(p, "\x1b[B")
        p.pantalla(120, 30)
        m.entrada(p, "\r")

    def test_flechas_y_enter_en_avisos(self):
        for bajadas, detalle, vista in ((0, None, "cuentas"), (2, SID_B, "avisos"), (3, SID_A, "avisos"), (9, SID_A, "avisos")):
            p = self.con_avisos()
            self.elegir(p, bajadas)
            self.assertEqual((p.detalle, m.VISTAS[p.vista]), (detalle, vista), bajadas)
        p = self.con_avisos()
        self.elegir(p, 1)
        self.assertEqual((p.detalle, p.aviso), (None, GONE))

    def test_doble_click_en_un_aviso(self):
        p = self.con_avisos()
        y = next(k for k, l in enumerate(p.pantalla(120, 30), 1) if "de B" in sin_color(l))
        m.entrada(p, f"\x1b[<0;20;{y}M")
        self.assertIsNone(p.detalle)
        m.entrada(p, f"\x1b[<0;20;{y}M")
        self.assertEqual(p.detalle, SID_B)

    def test_un_aviso_nuevo_no_mueve_la_eleccion(self):
        original, m.notificar = m.notificar, lambda *a: None
        try:
            p = self.con_avisos()
            m.entrada(p, "\x1b[B")
            m.entrada(p, "\x1b[B")  # «de B»
            p.avisados = set()
            p.uso.datos = {"principal": {"ts": 0, "limites": [("semana", 95, "")], "extra": ""}}
            p.items = []
            p.avisar()
        finally:
            m.notificar = original
        self.assertEqual(list(p.avisos)[p.sel][1], "de B")

    def test_u_abre_el_ultimo_aviso_con_agente_y_esta_en_la_ayuda(self):
        p = self.panel()
        m.entrada(p, "u")
        self.assertIsNone(p.detalle)
        self.assertIn("avisos", p.aviso)
        p.avisos.appendleft((0, "de A", False, SID_A))
        p.avisos.appendleft((0, "de B", False, SID_B))
        p.avisos.appendleft((0, "de la cuenta", False, None))
        m.entrada(p, "u")
        self.assertEqual(p.detalle, SID_B)
        m.entrada(p, "?")
        self.assertRegex(sin_color("\n".join(p.pantalla(100, 30))), r"(?m)^  u +.*último aviso")


HIJO2 = "c" * 8 + "-0000-0000-0000-000000000000"
# pids sobre el máximo de macOS (99998): aunque un kill se escapara del simulacro, no le llega a nadie
PID, PID2 = 400001, 400002


def claude_de(sid, pid=PID, prompt="tarea", cola=" --effort high --model sonnet"):
    return f"{pid} claude -p {prompt} --output-format json --resume {sid}{cola}\n"


class AccionesSobreWorkers(Base):
    """r y x: tocan procesos reales, así que aquí ps, os.kill, Popen y las preguntas son de mentira."""

    def setUp(self):
        super().setUp()
        self.ps, self.respuestas, self.preguntas, self.lanzados, self.muertos = "", [], [], [], []
        self.rc, self.error_popen, self.error_kill, self.al_preguntar = None, None, None, lambda n: None
        prueba = self

        class Proceso:
            def __init__(self, args, **kw):
                if prueba.error_popen:
                    raise prueba.error_popen
                prueba.lanzados.append((args, kw))

            def poll(self):
                return prueba.rc

        def run(args, **kw):
            assert args[0] == "ps", args  # nada más puede salir de estas acciones
            return types.SimpleNamespace(stdout=prueba.ps)

        def kill(pid, sig):
            if prueba.error_kill:
                raise prueba.error_kill
            prueba.muertos.append((pid, sig))
        for obj, nombre, falso in ((m.subprocess, "Popen", Proceso), (m.subprocess, "run", run),
                                   (m.os, "kill", kill)):
            self.addCleanup(setattr, obj, nombre, getattr(obj, nombre))
            setattr(obj, nombre, falso)
        m.en_curso = lambda: "".join(l.split(" ", 1)[1] + "\n" for l in prueba.ps.splitlines())
        self.sesion(RAIZ, [{"type": "ai-title", "aiTitle": "Orquestador"}, user("orquesta"), texto("listo")], edad_s=60)
        for sid, titulo, edad_s in ((HIJO, "Maker uno", 10), (HIJO2, "Maker dos", 20)):
            self.sesion(sid, [{"type": "ai-title", "aiTitle": titulo}, user("tarea", entry="sdk-cli"),
                              tool("so", "StructuredOutput", {}, entry="sdk-cli")], edad_s=edad_s)
            (self.runs / f"{sid}.jsonl").write_text(json.dumps(
                {"structured_output": {"estado": "pregunta", "respuesta": f"¿A o B, {titulo}?"}}) + "\n")
        (self.runs / "padres.tsv").write_text("".join(
            f"2026-12-08T10:00:00Z\t{RAIZ}\t{sid}\timplementar\t/r/{sid[:1]}\n" for sid in (HIJO, HIJO2)))
        self.p = m.Panel(30)
        self.p.orden_i = [n for n, _ in m.ORDENES].index("estado")  # estos tests eligen por posición, con el orden por estado
        self.refrescar()

    def refrescar(self):
        self.p.recolectar()
        self.p.pantalla(120, 50)

    def elegir(self, sid):
        """Como el usuario: con las flechas, hasta la tarjeta de ese agente."""
        i = next(k for k, it in enumerate(self.p.orden) if it["sid"] == sid)
        for tecla in ["\x1b[C"] * i or ["\x1b[C", "\x1b[D"]:
            m.entrada(self.p, tecla)
        self.p.pantalla(120, 50)

    def tecla(self, k, sid=HIJO, respuestas=()):
        if sid:
            self.elegir(sid)
        self.respuestas = list(respuestas)
        m.entrada(self.p, k)
        while self.p.prompt:
            self.preguntas.append(self.p.prompt[0])
            self.al_preguntar(len(self.preguntas))
            respuesta = self.respuestas.pop(0) if self.respuestas else ""
            if respuesta:
                m.entrada(self.p, respuesta)
            m.entrada(self.p, "\r")

    # ── x ──
    def test_x_sin_confirmar_no_detiene(self):
        self.ps = claude_de(HIJO)
        for respuesta in ("", "no", "s"):
            self.tecla("x", respuestas=[respuesta])
        self.assertEqual((len(self.preguntas), self.muertos), (3, []))

    def test_x_confirmado_manda_sigterm_a_ese_worker(self):
        self.ps = claude_de(HIJO2, PID2) + claude_de(HIJO)
        for respuesta in ("si", "Sí"):
            self.tecla("x", respuestas=[respuesta])
        self.assertEqual(self.muertos, [(PID, m.signal.SIGTERM)] * 2)

    def test_x_solo_acepta_la_palabra_completa_de_confirmar(self):
        self.ps = claude_de(HIJO)
        for respuesta in ("y", "Y", "s", "n"):
            self.tecla("x", respuestas=[respuesta])
        self.assertEqual(self.muertos, [])
        self.tecla("x", respuestas=["yes"])
        self.assertEqual(len(self.muertos), 1)

    def test_x_sobre_quien_no_es_worker_no_hace_nada(self):
        self.ps = claude_de(RAIZ)
        self.tecla("x", RAIZ, ["si"])
        self.assertEqual((self.preguntas, self.muertos), ([], []))

    def test_x_solo_acepta_el_claude_de_esa_sesion(self):
        """Ni un grep, ni otro claude, ni un shell o un agente que citen el id, ni un id parecido."""
        casos = {"grep": f"{PID} grep -- --resume {HIJO}\n",
                 "otro worker": claude_de(HIJO2),
                 "agente que lo cita en su prompt": claude_de(HIJO2, prompt=f"revisa claude --resume {HIJO} y dime"),
                 "claude -p sin flag propio": f"{PID} claude -p revisa claude --resume {HIJO} y dime por qué\n",
                 "shell que lo relanza": f"{PID} /bin/zsh -c source /home/alice/.claude/s.sh && claudedelegate --resume {HIJO}\n",
                 "id más largo": claude_de(HIJO + "-bis")}
        for caso, ps in casos.items():
            self.ps = ps
            self.tecla("x", respuestas=["si"])
            self.assertEqual((self.preguntas, self.muertos), ([], []), caso)

    def test_x_detiene_al_worker_y_no_a_quien_lo_cita(self):
        self.ps = claude_de(HIJO2, PID, prompt=f"mira --resume {HIJO} ") + claude_de(HIJO, PID2)
        self.tecla("x", respuestas=["si"])
        self.assertEqual(self.muertos, [(PID2, m.signal.SIGTERM)])

    def test_x_con_dos_procesos_de_la_misma_sesion_no_detiene_ninguno(self):
        self.ps = claude_de(HIJO) + claude_de(HIJO, PID2)
        self.tecla("x", respuestas=["si"])
        self.assertEqual(self.muertos, [])
        self.assertIn("no detengo", self.p.aviso)

    def test_x_vuelve_a_verificar_el_pid_despues_del_si(self):
        for despues in ("", claude_de(HIJO, PID2), claude_de(HIJO2)):  # terminó · otro pid · pid reusado
            self.ps = claude_de(HIJO)
            self.preguntas, self.al_preguntar = [], lambda n, d=despues: setattr(self, "ps", d)
            self.tecla("x", respuestas=["si"])
            self.assertEqual((len(self.preguntas), self.muertos), (1, []), despues)
            self.assertIn("no se detuvo", self.p.aviso.lower(), despues)

    def test_x_no_se_cae_si_el_proceso_ya_no_existe_al_matarlo(self):
        self.ps = claude_de(HIJO)
        for error in (ProcessLookupError(3, "No such process"), PermissionError(1, "Operation not permitted")):
            self.error_kill = error
            self.tecla("x", respuestas=["si"])
            self.assertIn("No se pudo detener", self.p.aviso)

    # ── r ──
    def test_r_sobre_quien_no_es_worker_no_envia(self):
        self.tecla("r", RAIZ, ["hola", "si"])
        self.assertEqual((self.preguntas, self.lanzados), ([], []))

    def test_r_con_enter_vacio_no_envia(self):
        self.tecla("r", respuestas=["", "si"])
        self.assertEqual((len(self.preguntas), self.lanzados), (1, []))

    def test_r_envia_al_worker_elegido_en_su_carpeta(self):
        self.tecla("r", respuestas=["usa B", "si"])
        (args, kw), = self.lanzados
        self.assertEqual(args, ["delegate", "reply", HIJO, "-C", "/r/b", "usa B"])
        self.assertTrue(kw["start_new_session"])
        self.assertEqual(kw["env"]["CLAUDE_CODE_SESSION_ID"], RAIZ)  # el árbol lo cuelga de su orquestador

    def test_r_pide_confirmacion_diciendo_a_quien(self):
        for respuesta in ("no", "s"):
            self.preguntas = []
            self.tecla("r", respuestas=["usa B", respuesta])
            primera, segunda = self.preguntas
            for parte in ("Maker uno", "implementar", HIJO[:8], "¿A o B, Maker uno?", "no está corriendo"):
                self.assertIn(parte, primera)
            for parte in ("usa B", "Maker uno", "Enter", "Esc"):
                self.assertIn(parte, segunda)
            self.assertNotIn("'si'", segunda)
        self.assertEqual(self.lanzados, [])

    def test_r_enter_solo_confirma_y_envia(self):
        self.tecla("r", respuestas=["usa B", ""])
        (args, _), = self.lanzados
        self.assertEqual(args, ["delegate", "reply", HIJO, "-C", "/r/b", "usa B"])

    def test_r_esc_cancela_en_el_mensaje_y_en_la_confirmacion(self):
        for pasos in (["\x1b"], ["usa B", "\r", "\x1b"]):
            self.elegir(HIJO)
            m.entrada(self.p, "r")
            for k in pasos:
                self.assertTrue(self.p.prompt)
                m.entrada(self.p, k)
            self.assertEqual((self.p.prompt, self.lanzados, self.p.aviso), (None, [], "Cancelado."))

    def test_r_no_responde_a_un_worker_que_corre(self):
        self.ps = claude_de(HIJO)
        self.tecla("r", respuestas=["usa B", "si"])
        self.assertEqual((self.preguntas, self.lanzados), ([], []))
        self.assertIn("sigue trabajando", self.p.aviso)

    def test_r_no_envia_si_el_worker_arranco_mientras_escribias(self):
        self.al_preguntar = lambda n: setattr(self, "ps", claude_de(HIJO)) if n == 2 else None
        self.tecla("r", respuestas=["usa B", "si"])
        self.assertEqual(self.lanzados, [])

    def test_r_un_mensaje_que_empieza_con_guion_no_es_una_opcion(self):
        self.tecla("r", respuestas=["--no toques nada", "si"])
        mensaje = self.lanzados[0][0][-1]
        self.assertEqual((mensaje[:1], mensaje.strip()), (" ", "--no toques nada"))

    def test_r_si_delegate_no_arranca_avisa_sin_caerse(self):
        self.error_popen = FileNotFoundError(2, "No such file", "delegate")
        self.tecla("r", respuestas=["usa B", "si"])
        self.assertIn("No se pudo lanzar delegate", self.p.aviso)

    def test_r_avisa_si_el_reply_falla_y_no_manda_otro_encima(self):
        self.tecla("r", respuestas=["usa B", "si"])
        self.tecla("r", respuestas=["otra vez", "si"])  # el primero sigue en curso
        self.assertEqual(len(self.lanzados), 1)
        self.p.aviso = ""
        self.p.revisar_replies()
        self.assertEqual(self.p.aviso, "")
        self.rc = 1
        self.p.revisar_replies()
        self.assertIn("falló", self.p.aviso)
        self.assertIn(f"reply-{HIJO}.log", self.p.aviso)

    def test_r_un_reply_que_sale_bien_no_avisa_falla(self):
        self.tecla("r", respuestas=["usa B", "si"])
        self.rc, self.p.aviso = 0, ""
        self.p.revisar_replies()
        self.assertEqual(self.p.aviso, "")
        self.tecla("r", respuestas=["otra", "si"])
        self.assertEqual(len(self.lanzados), 2)

    # ── la selección es de un agente, no de una posición ──
    def test_el_orden_cambia_y_r_y_x_siguen_en_el_agente_elegido(self):
        self.elegir(HIJO)
        os.utime(self.proj / f"{HIJO2}.jsonl")  # escribe: pasa a ser el primero
        self.refrescar()
        self.assertEqual(self.p.orden[0]["sid"], HIJO2)
        self.tecla("r", None, ["usa B", "si"])
        self.assertEqual(self.lanzados[0][0][2], HIJO)
        self.lanzados, self.rc = [], 0
        self.p.revisar_replies()
        self.ps = claude_de(HIJO2, PID2) + claude_de(HIJO)
        self.tecla("x", None, ["si"])
        self.assertEqual(self.muertos, [(PID, m.signal.SIGTERM)])

    def test_sin_elegir_r_y_x_no_actuan_sobre_la_primera_tarjeta(self):
        self.ps = claude_de(HIJO2)
        for k in ("r", "x"):
            self.tecla(k, None, ["usa B", "si"])
            self.assertIn("Elige", self.p.aviso)
        self.assertEqual((self.preguntas, self.lanzados, self.muertos), ([], [], []))

    def test_si_el_elegido_sale_de_la_vista_no_pasa_a_otro(self):
        self.elegir(HIJO)
        os.utime(self.proj / f"{HIJO}.jsonl", (time.time() - 3 * 3600,) * 2)
        self.refrescar()
        self.tecla("r", None, ["usa B", "si"])
        self.assertEqual((self.preguntas, self.lanzados), ([], []))

    def test_el_resaltado_del_mapa_sigue_al_elegido(self):
        m.TTY, antes = True, m.TTY
        self.addCleanup(setattr, m, "TTY", antes)
        for sid in (RAIZ, HIJO, HIJO2):
            (self.proj / f"{sid}.jsonl").unlink()
        (self.runs / "padres.tsv").unlink()
        self.sesion("s1", [user("uno"), tool("t1", "Read")], edad_s=10)
        self.sesion("s2", [user("dos"), tool("t2", "Read")], edad_s=20)
        self.p = p = m.Panel(30)
        p.vista = m.VISTAS.index("mapa")
        self.refrescar()
        self.elegir("s1")
        os.utime(self.proj / "s2.jsonl")
        p.recolectar()
        cuadro = "\n".join(p.pantalla(120, 50))  # el primer cuadro tras reordenarse: el que ves al teclear
        self.assertEqual(p.orden[0]["sid"], "s2")
        self.assertEqual(re.findall(r"\x1b\[1;97m│\x1b\[0m\x1b\[[0-9;]*m\S (s\d)", cuadro), ["s1"])

    def test_si_un_filtro_oculta_al_elegido_r_no_actua_sobre_el(self):
        self.p.filtro = next(i for i, (n, _) in enumerate(m.FILTROS) if n == "atención")
        self.refrescar()
        self.elegir(HIJO)
        (self.runs / f"{HIJO}.jsonl").write_text(json.dumps({"structured_output": {"estado": "terminado"}}) + "\n")
        self.refrescar()  # ya no está en «atención»
        self.tecla("r", None, ["usa B", "si"])
        self.assertEqual((self.preguntas, self.lanzados), ([], []))

    def test_click_y_salto_tambien_fijan_al_agente(self):
        def click():
            x0, _, y0, _, _ = next(r for r in self.p.rects if self.p.orden[r[4]]["sid"] == HIJO)
            m.entrada(self.p, f"\x1b[<0;{x0 + 1};{y0 + 1}M")

        def salto():
            m.entrada(self.p, ";")
            self.p.pantalla(120, 50)
            m.entrada(self.p, next(l for l, sid in self.p.etiquetas.items() if sid == HIJO))
            self.p.pantalla(120, 50)
            m.entrada(self.p, "\x1b")
        for elegir in (click, salto):
            self.p.sel, self.p.sel_sid, self.lanzados, self.p.replies = 0, None, [], {}
            self.refrescar()
            elegir()
            os.utime(self.proj / f"{HIJO2}.jsonl")
            self.refrescar()
            self.tecla("r", None, ["usa B", "si"])
            self.assertEqual([a[2] for a, _ in self.lanzados], [HIJO], elegir.__name__)
            os.utime(self.proj / f"{HIJO}.jsonl")

    def test_la_seleccion_sigue_al_agente_en_cada_vista(self):
        for sid in (RAIZ, HIJO, HIJO2):
            (self.proj / f"{sid}.jsonl").unlink()
        (self.runs / "padres.tsv").unlink()
        iso = lambda hace_s: time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - hace_s))
        for vista, agrupar in (("tarjetas", False), ("tarjetas", True), ("mapa", False), ("carriles", False), ("prs", False)):
            uno = [user("uno"), pr(1, iso(100)), tool("t1", "Read")]
            dos = [user("dos"), pr(2, iso(200)), tool("t2", "Read")]
            self.sesion("s1", uno, edad_s=10)
            self.sesion("s2", dos, edad_s=20)
            self.p = p = m.Panel(30)
            p.vista, p.agrupar = m.VISTAS.index(vista), agrupar
            self.refrescar()
            self.elegir("s1")
            self.sesion("s2", dos + [pr(3, iso(5))])  # escribe y abre otro PR: pasa adelante
            self.refrescar()
            self.assertEqual(p.orden[0]["sid"], "s2", (vista, agrupar))
            self.assertEqual((p.elegida()["sid"], p.fijada()["sid"]), ("s1", "s1"), (vista, agrupar))

    # ── vista rápida (Espacio), opciones numeradas, detener con doble pulsación y relanzar el brief ──
    OPCIONES = "¿Cuál uso?\n1) Opción A\n2) Opción B\n3) Opción C"

    def con_opciones(self, sid=HIJO, texto_=OPCIONES):
        (self.runs / f"{sid}.jsonl").write_text(json.dumps({"structured_output": {"estado": "pregunta", "respuesta": texto_}}) + "\n")
        self.refrescar()

    def rapida(self, sid=HIJO):
        """Elige esa tarjeta con las flechas, abre la vista rápida con Espacio y devuelve lo que se ve."""
        self.elegir(sid)
        m.entrada(self.p, " ")
        return "\n".join(sin_color(l) for l in self.p.pantalla(120, 50))

    def test_espacio_abre_la_vista_rapida_con_la_pregunta_y_sus_opciones_numeradas(self):
        self.con_opciones()
        txt = self.rapida()
        self.assertTrue(self.p.rapida)
        self.assertIn("Vista rápida", txt)
        for esperado in ("¿Cuál uso?", "1  Opción A", "2  Opción B", "3  Opción C"):
            self.assertIn(esperado, txt)
        m.entrada(self.p, " ")
        self.assertFalse(self.p.rapida)
        self.assertNotIn("Vista rápida", "\n".join(sin_color(l) for l in self.p.pantalla(120, 50)))

    def test_la_vista_rapida_muestra_el_resultado_y_los_pr_cuando_no_hay_pregunta(self):
        (self.runs / f"{HIJO}.jsonl").write_text(json.dumps({"structured_output": {"estado": "terminado", "respuesta": "Migré la tabla de pagos"}}) + "\n")
        self.sesion(HIJO, [user("tarea", entry="sdk-cli"), pr(7, hace(100), "acme/app"), tool("so", "StructuredOutput", {}, entry="sdk-cli")], edad_s=10)
        self.p.seg.clear()  # el transcript se reescribió entero: que se lea de cero
        self.refrescar()
        txt = self.rapida()
        self.assertIn("Resultado", txt)
        self.assertIn("Migré la tabla de pagos", txt)
        self.assertRegex(txt, r"PR #7 app")

    def test_con_la_vista_rapida_abierta_1_2_y_3_envian_cada_una_su_opcion(self):
        self.con_opciones()
        self.rapida()
        for tecla, esperada in (("1", "Opción A"), ("2", "Opción B"), ("3", "Opción C")):
            m.entrada(self.p, tecla)
            self.assertEqual(self.lanzados[-1][0], ["delegate", "reply", HIJO, "-C", f"/r/{HIJO[:1]}", esperada])
            self.rc = 0  # terminó el reply: la siguiente opción puede salir
            self.p.revisar_replies()
            self.rc = None
        self.assertEqual(len(self.lanzados), 3)

    def test_un_click_en_la_bandeja_con_la_vista_rapida_abierta_salta_al_asunto_y_no_envia_nada(self):
        self.con_opciones()
        self.rapida()
        x, _, y, _ = next(z for z in self.p.zonas if z[3] == "1")
        m.entrada(self.p, f"\x1b[<0;{x + 2};{y}M")
        self.assertEqual(self.lanzados, [])
        self.assertIsNotNone(self.p.detalle)
        self.assertFalse(self.p.rapida)

    def test_una_opcion_no_sale_con_el_worker_vivo_ni_dos_veces_seguidas(self):
        self.con_opciones()
        self.rapida()
        self.ps = claude_de(HIJO)
        m.entrada(self.p, "1")
        self.assertEqual(self.lanzados, [])
        self.assertIn("sigue trabajando", self.p.aviso)
        self.ps = ""
        m.entrada(self.p, "1")
        m.entrada(self.p, "2")  # el reply anterior sigue en curso
        self.assertEqual([a[0][-1] for a in self.lanzados], ["Opción A"])

    def test_las_vinetas_no_son_opciones_numeradas(self):
        self.con_opciones(HIJO, "¿Qué hago?\n- revisar\n* probar\n• otra\na) algo")
        txt = self.rapida()
        for falso in ("1  revisar", "1  algo", "2  probar"):
            self.assertNotIn(falso, txt)
        m.entrada(self.p, "1")
        self.assertEqual(self.lanzados, [])
        self.assertIn("no tiene la opción", self.p.aviso)

    def test_las_opciones_son_solo_las_del_ultimo_bloque_numerado(self):
        self.con_opciones(HIJO, "Pasos hechos:\n1) uno\n2) dos\n3) tres\n\nElige:\n1) A\n2) B")
        txt = self.rapida()
        self.assertIn("1  A", txt)
        self.assertNotIn("3  tres", txt)
        m.entrada(self.p, "2")
        self.assertEqual(self.lanzados[-1][0][-1], "B")

    def test_las_opciones_de_un_askuserquestion_son_las_de_su_ultima_pregunta_numeradas_en_orden(self):
        qs = {"questions": [{"question": "¿Despliego?", "options": [{"label": "Sí"}, {"label": "No"}]},
                            {"question": "¿A qué ambiente?", "options": [{"label": "beta"}, {"label": "prod"}, {"label": "stg"}]}]}
        self.sesion("s9", [user("x"), tool("q1", "AskUserQuestion", qs)], edad_s=5)
        self.refrescar()
        txt = self.rapida("s9")
        self.assertEqual(re.findall(r"(?m)^\s+(\d)  (beta|prod|stg|Sí|No)\s*$", txt), [("1", "beta"), ("2", "prod"), ("3", "stg")])

    def test_b_no_relanza_mientras_el_reply_anterior_sigue_en_curso(self):
        self.tecla("b", HIJO, ["si"])
        self.tecla("b", HIJO, ["si"])
        self.assertEqual(len(self.lanzados), 1)
        self.assertEqual(len(self.preguntas), 1)

    def test_b_vuelve_a_validar_al_confirmar(self):
        self.al_preguntar = lambda n: setattr(self, "ps", claude_de(HIJO))  # mientras contestabas «si», el worker arrancó
        self.tecla("b", HIJO, ["si"])
        self.assertEqual(self.lanzados, [])
        self.assertIn("sigue trabajando", self.p.aviso)

    def test_una_opcion_que_no_existe_no_envia_nada(self):
        self.con_opciones()
        self.rapida()
        m.entrada(self.p, "7")
        self.assertEqual(self.lanzados, [])
        self.assertIn("opción", self.p.aviso.lower())

    def test_las_opciones_de_una_sesion_que_no_es_worker_no_se_envian_desde_aqui(self):
        q = {"questions": [{"question": "¿Despliego?", "options": [{"label": "Sí"}, {"label": "No"}]}]}
        self.sesion("s9", [user("x"), tool("q1", "AskUserQuestion", q)], edad_s=5)
        self.refrescar()
        txt = self.rapida("s9")
        self.assertIn("1  Sí", txt)
        m.entrada(self.p, "1")
        self.assertEqual(self.lanzados, [])
        self.assertIn("ventana", self.p.aviso)

    def test_con_la_vista_rapida_las_flechas_cambian_de_sesion(self):
        self.con_opciones(HIJO, "¿Cuál uso?\n1) Opción A")
        self.con_opciones(HIJO2, "¿Y el nombre?\n1) Nombre uno")
        antes = self.rapida(HIJO)
        m.entrada(self.p, "\x1b[C")  # en el orden de la grilla, la siguiente es la de HIJO2
        despues = "\n".join(sin_color(l) for l in self.p.pantalla(120, 50))
        self.assertTrue(self.p.rapida)
        self.assertEqual(self.p.elegida()["sid"], HIJO2)
        self.assertIn("¿Cuál uso?", antes)
        self.assertIn("¿Y el nombre?", despues)
        self.assertIn("1  Nombre uno", despues)  # las opciones del panel son ya las de la otra sesión
        self.assertNotIn("1  Opción A", despues)

    def test_en_el_agrupado_por_estado_espacio_sigue_plegando_e_i_abre_la_vista_rapida(self):
        self.p.agrupar_por = "estado"
        self.refrescar()
        self.elegir(HIJO)
        m.entrada(self.p, " ")
        self.assertFalse(self.p.rapida)
        m.entrada(self.p, "i")
        self.assertTrue(self.p.rapida)

    def test_x_en_la_vista_rapida_solo_detiene_con_la_segunda_pulsacion_dentro_de_2_s(self):
        self.ps = claude_de(HIJO)
        self.rapida()
        m.entrada(self.p, "x")
        self.assertEqual(self.muertos, [])
        self.assertIn("otra vez", self.p.aviso)
        m.entrada(self.p, "x")
        self.assertEqual(self.muertos, [(PID, m.signal.SIGTERM)])

    def test_x_tardia_solo_vuelve_a_pedir_confirmacion(self):
        self.ps = claude_de(HIJO)
        self.rapida()
        t0 = time.time()
        m.entrada(self.p, "x")
        with mock.patch.object(m.time, "time", return_value=t0 + 2.5):
            m.entrada(self.p, "x")
        self.assertEqual(self.muertos, [])
        self.assertIn("otra vez", self.p.aviso)

    def test_x_con_otra_tecla_en_medio_solo_vuelve_a_pedir_confirmacion(self):
        self.ps = claude_de(HIJO)
        self.rapida()
        for tecla in ("x", "s", "x"):  # s no cambia la selección: lo que desarma es la tecla de en medio
            m.entrada(self.p, tecla)
        self.assertEqual(self.muertos, [])

    def test_b_relanza_el_ultimo_brief_de_un_worker_del_registro(self):
        txt = self.rapida(HIJO)
        self.assertIn("b relanzar brief", txt)
        self.tecla("b", HIJO, ["si"])
        self.assertEqual(len(self.preguntas), 1)
        self.assertEqual(self.lanzados[-1][0], ["delegate", "reply", HIJO, "-C", f"/r/{HIJO[:1]}", "tarea"])

    def test_b_relanza_el_brief_original_no_un_reply_posterior(self):
        self.sesion(HIJO, [user("primer encargo", entry="sdk-cli"), texto("hecho", entry="sdk-cli"), user("segundo encargo", entry="sdk-cli"),
                           tool("so", "StructuredOutput", {}, entry="sdk-cli")], edad_s=10)
        self.p.seg.clear()
        self.refrescar()
        self.tecla("b", HIJO, ["si"])
        self.assertEqual(self.lanzados[-1][0][-1], "primer encargo")

    def test_b_sin_confirmar_no_relanza_nada(self):
        for respuesta in ("no", ""):  # Enter solo no basta: b pide la palabra entera
            self.tecla("b", HIJO, [respuesta])
        self.assertEqual(self.lanzados, [])

    def test_b_no_aparece_si_la_sesion_no_es_de_un_delegador_o_no_tiene_brief_en_su_log(self):
        HIJO3 = "d" * 8 + "-0000-0000-0000-000000000000"
        self.sesion(HIJO3, [tool("so", "StructuredOutput", {}, entry="sdk-cli")], edad_s=15)  # sin ningún pedido en su transcript
        with (self.runs / "padres.tsv").open("a") as f:
            f.write(f"2026-12-08T10:00:00Z\t{RAIZ}\t{HIJO3}\timplementar\t/r/d\n")
        self.refrescar()
        for sid in (RAIZ, HIJO3):
            with self.subTest(sid):
                self.assertNotIn("b relanzar", self.rapida(sid))
                self.p.rapida = False
                self.tecla("b", sid, ["si"])
                self.assertEqual((self.preguntas, self.lanzados), ([], []))
                self.assertIn("brief", self.p.aviso)


    # ── solo lectura: [acciones] activas = false ──
    def con_acciones(self, activas):
        m.CONFIG.write_text(f"[acciones]\nactivas = {str(activas).lower()}\n")
        self.p = m.Panel(30)
        self.p.orden_i = [n for n, _ in m.ORDENES].index("estado")
        self.refrescar()

    def hecho(self):
        return bool(self.lanzados or self.muertos)

    def test_en_solo_lectura_r_x_b_y_las_opciones_numeradas_no_lanzan_proceso_ni_senal(self):
        casos = {"r": ("", ["hola", "si"], None), "b": ("", ["si"], None), "x": (claude_de(HIJO), ["si"], None),
                 "1": ("", [], "1"), "x x": (claude_de(HIJO), [], "xx")}
        for nombre, (ps, respuestas, rapida) in casos.items():
            for activas in (True, False):
                with self.subTest(tecla=nombre, activas=activas):
                    self.ps = ps
                    self.con_acciones(activas)
                    self.con_opciones()
                    self.preguntas.clear(), self.lanzados.clear(), self.muertos.clear()
                    if rapida:
                        self.rapida()
                        for k in ("x", "x") if rapida == "xx" else (rapida,):
                            m.entrada(self.p, k)
                    else:
                        self.tecla(nombre, HIJO, respuestas)
                    self.assertEqual((self.hecho(), "solo lectura" in self.p.aviso.lower()), (activas, not activas))
                    self.assertEqual(bool(self.preguntas), activas and not rapida)  # en solo lectura ni siquiera pregunta

    def test_una_config_mala_en_otra_parte_no_vuelve_a_encender_las_acciones(self):
        m.CONFIG.write_text('[acciones]\nactivas = false\n[uso]\ncada_s = "mucho"\n')
        self.assertFalse(m.setup()["acciones"])
        m.CONFIG.write_text('[acciones]\nactivas = "no"\n')
        conf = m.setup()
        self.assertEqual((conf["acciones"], "[acciones]" in conf["error"] or "activas" in conf["error"]), (False, True))

    def test_con_la_config_rota_o_invalida_las_acciones_fallan_cerradas_salvo_activas_true(self):
        casos = {"sin archivo: el default las enciende": (None, True, False),
                 "TOML roto tras activas = false": ("[acciones]\nactivas = false\n[uso\n", False, True),
                 "TOML roto aunque diga activas = true": ("[acciones]\nactivas = true\n[uso\n", False, True),
                 'activas = "false"': ('[acciones]\nactivas = "false"\n', False, True),
                 "acciones = false en el nivel superior": ("acciones = false\n", False, True),
                 "activas = 0": ("[acciones]\nactivas = 0\n", False, True),
                 "activas = 1": ("[acciones]\nactivas = 1\n", False, True),
                 "error en otra parte sin decir activas": ('[uso]\ncada_s = "mucho"\n', False, True),
                 "error en otra parte con activas = true": ('[acciones]\nactivas = true\n[uso]\ncada_s = "mucho"\n', True, True),
                 "config válida sin [acciones]": ("[costo]\nmostrar = false\n", True, False)}
        for caso, (texto_, acciones, con_error) in casos.items():
            with self.subTest(caso):
                m.CONFIG.unlink(missing_ok=True)
                if texto_ is not None:
                    m.CONFIG.write_text(texto_)
                conf = m.setup()
                self.assertEqual((conf["acciones"], bool(conf["error"])), (acciones, con_error))

    def test_con_las_acciones_apagadas_por_una_config_mala_el_aviso_de_la_config_y_la_tecla_dicen_por_que(self):
        m.CONFIG.write_text("[acciones]\nactivas = false\n[uso\n")
        conf = m.setup()
        self.assertRegex(conf["error"], r"(?s)No pude leer la config.*acciones.*apagadas")  # el aviso de la config dice qué pasó y por qué
        self.p = m.Panel(30)
        self.refrescar()
        self.ps = claude_de(HIJO)
        self.tecla("x", respuestas=["si"])
        self.assertEqual((self.preguntas, self.muertos, self.lanzados), ([], [], []))
        self.assertRegex(self.p.aviso, r"(?s)solo lectura.*(config|activas = true)")
        m.CONFIG.write_text('[acciones]\nactivas = "false"\n')  # legible pero inválida: también lo dice
        self.assertRegex(m.setup()["error"], r"(?s)activas debe ser true o false.*acciones.*apagadas")
        m.CONFIG.write_text('[acciones]\nactivas = true\n[uso]\ncada_s = "mucho"\n')  # con activas = true siguen encendidas: no dice lo contrario
        self.assertNotIn("apagadas", m.setup()["error"])

    def test_una_pregunta_ya_abierta_no_actua_si_antes_del_si_se_apagaron_las_acciones(self):
        casos = {"r": ("", ["hola", "si"], 2), "b": ("", ["si"], 1), "x": (claude_de(HIJO), ["si"], 1)}  # (ps, respuestas, pregunta tras la que se apaga)
        for nombre, (ps, respuestas, apagar_en) in casos.items():
            with self.subTest(tecla=nombre):
                self.ps = ps
                self.con_acciones(True)
                self.preguntas.clear(), self.lanzados.clear(), self.muertos.clear()

                def apagar(n):
                    if n == apagar_en:
                        m.CONFIG.write_text("[acciones]\nactivas = false\n")
                        self.p.recargar_setup()  # lo que el panel hace cada minuto
                self.al_preguntar = apagar
                self.tecla(nombre, HIJO, respuestas)
                self.assertEqual(len(self.preguntas), apagar_en)  # la pregunta sí estuvo abierta
                self.assertFalse(self.p.setup["acciones"])
                self.assertEqual((self.hecho(), "solo lectura" in self.p.aviso.lower()), (False, True))

    def test_en_solo_lectura_el_detalle_y_la_vista_rapida_no_ofrecen_r_x_ni_b(self):
        ofrecido = {}
        for activas in (True, False):
            self.con_acciones(activas)
            self.con_opciones()
            bandeja = "\n".join(sin_color(l) for l in self.p.pantalla(120, 50))
            rapida = self.rapida()
            m.entrada(self.p, " ")
            self.elegir(HIJO)
            m.entrada(self.p, "\r")
            detalle = "\n".join(sin_color(l) for l in self.p.pantalla(120, 50))
            m.entrada(self.p, "\x1b")
            m.entrada(self.p, "?")
            ayuda = "\n".join(sin_color(l) for l in self.p.pantalla(120, 50))
            m.entrada(self.p, "\x1b")
            ofrecido[activas] = [tok in rapida for tok in ("1-3 responder", "r escribir", "x x detener", "b relanzar brief")] \
                + ["r responder · x detener" in detalle, bool(re.search(r"r responder +x detener", detalle)),  # el pie y los botones
                   "r responder" in bandeja, "responder (Enter envía) o detener" in ayuda, "→ r responder" in detalle]
        self.assertEqual(ofrecido, {True: [True] * 9, False: [False] * 9})


class LineaDeEdicion(Base):
    """La pregunta de r, x y / se escribe dentro del bucle: el panel no se detiene."""

    def abrir(self):
        self.sesion("s1", [user("uno"), tool("t1", "Read")])
        p = m.Panel(30)
        p.recolectar()
        m.entrada(p, "/")
        return p

    def teclear(self, p, *teclas):
        for k in teclas:
            self.assertTrue(m.entrada(p, k))

    def test_escribe_borra_y_confirma_con_enter(self):
        p = self.abrir()
        self.teclear(p, "q", "?", "x", "\x7f", "\x08", " s1 ", "\r")
        self.assertEqual((p.busqueda, p.prompt), ("q s1", None))

    def test_esc_cancela_y_deja_lo_que_habia(self):
        p = self.abrir()
        p.busqueda = "antes"
        self.teclear(p, "otra", "\x1b")
        self.assertEqual((p.busqueda, p.prompt, p.aviso), ("antes", None, "Cancelado."))

    def test_flechas_y_mouse_no_escriben_ni_cancelan(self):
        p = self.abrir()
        self.teclear(p, "a", "\x1b[A", "\x1b[<0;5;5M", "\x1b[<0;5;5m", "\x1b[M !!", "\t", "b", "\r")
        self.assertEqual(p.busqueda, "ab")

    def test_lo_que_viene_despues_del_enter_se_descarta(self):
        p = self.abrir()
        self.teclear(p, "uno\rsi\r")
        self.assertEqual((p.busqueda, p.prompt), ("uno", None))

    def test_al_abrir_descarta_lo_tecleado_antes(self):
        vaciados = []
        self.addCleanup(setattr, m.termios, "tcflush", m.termios.tcflush)
        m.termios.tcflush = lambda fd, cola: vaciados.append((fd, cola))
        m.Panel(30).preguntar("¿?", lambda r: None, 7)
        self.assertEqual(vaciados, [(7, m.termios.TCIFLUSH)])

    def test_se_dibuja_en_la_ultima_fila_con_el_panel_arriba(self):
        p = self.abrir()
        self.teclear(p, "hola")
        lineas = [sin_color(l) for l in p.pantalla(100, 30)]
        self.assertEqual(len(lineas), 30)
        self.assertRegex(lineas[-1], r"Buscar .*: hola█$")
        self.assertIn("agentes", lineas[0])
        self.assertIn("uno", "\n".join(lineas[:-1]))
        self.teclear(p, "x" * 300 + "FIN")
        ultima = sin_color(p.pantalla(60, 30)[-1])
        self.assertTrue(ultima.startswith("…") and ultima.endswith("FIN█"), ultima)
        self.assertLessEqual(len(ultima), 60)

    def test_un_aviso_que_llega_no_se_borra_al_seguir_escribiendo(self):
        p = self.abrir()
        p.aviso = "El reply a abc falló"
        self.teclear(p, "a")
        self.assertIn("falló", "\n".join(sin_color(l) for l in p.pantalla(100, 30)))


class ProcesosDeVerdad(unittest.TestCase):
    """La frontera ps sin simular: un proceso propio e inofensivo que solo espera que le cierren la entrada."""

    def test_reconoce_su_proceso_en_el_ps_real(self):
        sid = str(uuid.uuid4())
        p = subprocess.Popen(["claude", "-c", "read x", "un prompt\nde dos líneas", "--resume", sid, "--model", "x"],
                             executable="/bin/sh", stdin=subprocess.PIPE)
        try:
            for _ in range(50):
                if m.pids_worker(sid):
                    break
                time.sleep(0.05)
            self.assertEqual(m.pids_worker(sid), [p.pid])
            self.assertEqual(m.estado_worker(sid, m.en_curso()), "corriendo")
        finally:
            p.stdin.close()
            p.wait(timeout=5)


    def test_inicio_de_un_proceso_vivo_sale_de_ps_con_lstart_en_el_locale_c(self):
        p = subprocess.Popen(["claude", "-c", "read x"], executable="/bin/sh", stdin=subprocess.PIPE)
        try:
            with mock.patch.object(m.subprocess, "run", wraps=m.subprocess.run) as run:
                inicio = m.inicio_de(p.pid)
            self.assertEqual(run.call_args.kwargs["env"]["LC_ALL"], "C")
            self.assertRegex(inicio, r"^[A-Z][a-z]{2} [A-Z][a-z]{2} +\d{1,2} \d\d:\d\d:\d\d \d{4}$")
            self.assertEqual(m.inicio_de(p.pid), inicio)
        finally:
            p.stdin.close()
            p.wait(timeout=5)
        self.assertEqual(m.inicio_de(p.pid), "")  # un pid que ya no existe no tiene hora de inicio


class DetenerConProcesosDeVerdad(Base):
    """La tecla x sobre procesos reales con el ps real: la hora de inicio de la confirmación es la del proceso que se vio al preguntar."""

    def setUp(self):
        super().setUp()
        m.en_curso = self._en_curso  # el ps de verdad
        self.sesion(HIJO, [{"type": "ai-title", "aiTitle": "Maker"}, user("tarea", entry="sdk-cli"),
                           tool("so", "StructuredOutput", {}, entry="sdk-cli")], edad_s=10)
        (self.runs / f"{HIJO}.jsonl").write_text(json.dumps({"structured_output": {"estado": "pregunta", "respuesta": "¿A o B?"}}) + "\n")
        (self.runs / "padres.tsv").write_text(f"2026-12-08T10:00:00Z\t{RAIZ}\t{HIJO}\timplementar\t/r/b\n")
        self.p = m.Panel(30)

    def claude(self):
        """Un proceso propio e inofensivo que ps ve como el claude de HIJO; solo espera que le cierren la entrada."""
        p = subprocess.Popen(["claude", "-c", "read x", "tarea", "--resume", HIJO, "--model", "x"], executable="/bin/sh",
                             stdin=subprocess.PIPE)
        self.addCleanup(lambda: (p.stdin.close(), p.wait(timeout=10)))
        for _ in range(100):
            if p.pid in m.pids_worker(HIJO):
                return p
            time.sleep(0.05)
        self.fail("ps no ve el proceso")

    def x_con(self, durante_la_pregunta):
        """Pulsa x sobre HIJO, hace lo dado con la pregunta abierta y contesta «si»."""
        self.p.recolectar()
        self.p.pantalla(120, 50)
        m.entrada(self.p, "\x1b[C")
        m.entrada(self.p, "\x1b[D")
        self.p.pantalla(120, 50)
        m.entrada(self.p, "x")
        self.assertTrue(self.p.prompt)
        durante_la_pregunta()
        m.entrada(self.p, "si")
        m.entrada(self.p, "\r")

    def test_x_no_detiene_al_proceso_que_reemplazo_al_visto_al_preguntar_aunque_tenga_los_mismos_argumentos(self):
        uno = self.claude()
        otro = []

        def reemplazar():
            uno.stdin.close()
            uno.wait(timeout=10)
            otro.append(self.claude())
        self.x_con(reemplazar)
        self.assertIsNone(otro[0].poll())  # el nuevo sigue vivo: nadie le mandó SIGTERM
        self.assertIn("no se detuvo", self.p.aviso.lower())

    def test_x_no_detiene_si_con_la_pregunta_abierta_aparece_otro_proceso_de_la_misma_sesion(self):
        uno = self.claude()
        otro = []
        self.x_con(lambda: otro.append(self.claude()))  # el visto sigue vivo con la misma hora de inicio
        self.assertEqual((uno.poll(), otro[0].poll()), (None, None))
        self.assertIn("no se detuvo", self.p.aviso.lower())

    def test_x_no_detiene_si_el_pid_ahora_tiene_otra_hora_de_inicio(self):
        """El reuso de pid no se puede provocar en un ps real: el pid se queda con el proceso original y `ps` contesta,
        solo para -o lstart=, con la hora de inicio (real) de otro proceso lanzado después."""
        uno = self.claude()
        time.sleep(1.1)  # lstart tiene resolución de un segundo
        posterior = subprocess.Popen(["sleep", "30"])
        self.addCleanup(lambda: (posterior.kill(), posterior.wait(timeout=10)))
        real = shutil.which("ps")
        desvio = self.tmp / "desvio"
        (self.tmp / "ps-desvio").mkdir()
        ps = self.tmp / "ps-desvio" / "ps"
        ps.write_text(f'#!/bin/sh\nif [ "$1 $2" = "-o lstart=" ] && [ -f "{desvio}" ]; then exec "{real}" -o lstart= -p {posterior.pid}; fi\nexec "{real}" "$@"\n')
        ps.chmod(0o755)
        os.environ["PATH"] = f"{self.tmp / 'ps-desvio'}:{os.environ['PATH']}"  # Base devuelve el PATH al terminar
        self.x_con(desvio.touch)
        self.assertIsNone(uno.poll())
        self.assertIn("no se detuvo", self.p.aviso.lower())
        desvio.unlink()
        self.x_con(lambda: None)  # con su hora de siempre, sí
        self.assertEqual(uno.wait(timeout=10), -m.signal.SIGTERM)

    def test_x_se_niega_si_ps_no_da_la_hora_de_inicio_al_preguntar(self):
        uno = self.claude()
        real = shutil.which("ps")
        (self.tmp / "ps-sin-lstart").mkdir()
        ps = self.tmp / "ps-sin-lstart" / "ps"
        ps.write_text(f'#!/bin/sh\nif [ "$1 $2" = "-o lstart=" ]; then exit 0; fi\nexec "{real}" "$@"\n')  # un ps sin lstart: no imprime nada
        ps.chmod(0o755)
        os.environ["PATH"] = f"{self.tmp / 'ps-sin-lstart'}:{os.environ['PATH']}"
        self.p.recolectar()
        self.p.pantalla(120, 50)
        m.entrada(self.p, "\x1b[C")
        m.entrada(self.p, "\x1b[D")
        self.p.pantalla(120, 50)
        m.entrada(self.p, "x")
        self.assertIsNone(self.p.prompt)  # ni siquiera pregunta
        self.assertIn("hora de inicio", self.p.aviso)
        self.assertIsNone(uno.poll())


class TurnoSinResultado(Base):
    """delegate solo guarda en runs/ los turnos que terminan: uno que muere no puede dejar el estado anterior."""

    def worker(self, fila_hace_s, ps=""):
        iso = lambda hace_s: time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - hace_s))
        self.sesion(RAIZ, [user("orquesta"), tool("t1", "Read")])
        self.sesion(HIJO, [user("tarea", entry="sdk-cli"), tool("so", "StructuredOutput", {}, entry="sdk-cli")])
        (self.runs / "padres.tsv").write_text(f"{iso(7200)}\t{RAIZ}\t{HIJO}\timplementar\t/r\n{iso(fila_hace_s)}\t{RAIZ}\t{HIJO}\treply\t/r\n")
        f = self.runs / f"{HIJO}.jsonl"
        f.write_text(json.dumps({"structured_output": {"estado": "pregunta", "respuesta": "¿A o B?"}}) + "\n")
        os.utime(f, (time.time() - 3600,) * 2)
        m.en_curso = lambda: ps
        p = m.Panel(30)
        p.recolectar()
        return p, next(it for it in p.items if it["sid"] == HIJO)

    def test_reply_posterior_sin_resultado_no_repite_la_pregunta_vieja(self):
        p, it = self.worker(60)
        self.assertEqual((it["est"], it["final"]), ("turno sin resultado", ""))
        self.assertNotIn(HIJO, [e["sid"] for e in p.bandeja()])
        self.assertIn("turno sin resultado", m.render(24)[0])

    def test_con_alarma_tampoco_muestra_la_respuesta_vieja(self):
        self.worker(60)
        self.sesion(HIJO, [user("tarea", entry="sdk-cli")] + [tool(f"t{k}", "Bash", {"command": "ls"}, entry="sdk-cli")
                                                             for k in range(3)])
        p = m.Panel(30)
        p.recolectar()
        it = next(x for x in p.items if x["sid"] == HIJO)
        self.assertEqual((it["grupo"], it["est"], it["final"]), (0, "turno sin resultado", ""))

    def test_con_resultado_posterior_o_proceso_vivo_sigue_como_siempre(self):
        self.assertEqual(self.worker(5000)[1]["est"], "pregunta")
        self.assertEqual(self.worker(60, f"claude -p sigue --resume {HIJO}")[1]["est"], "terminado")  # la fase de su transcript


class RecorteBarato(Base):
    """El dibujo corre cuatro veces por segundo: recortar un texto largo no puede costar su largo al cuadrado."""

    def test_ajustar_deja_el_ancho_exacto(self):
        casos = (("abc", 5, "abc  "), ("abcdef", 4, "abc…"), ("abcd", 4, "abcd"), ("a😀b漢c", 5, "abc  "),
                 ("é" * 5, 3, "éé…"), ("a\tb\nc", 6, "a b c "), ("abc", 0, "…"))
        for texto_, w, esperado in casos:
            self.assertEqual(m.ajustar(texto_, w), esperado, (texto_, w))

    def test_ajustar_solo_recorre_lo_que_cabe(self):
        miradas, real = [0], m.unicodedata

        def contar(f):
            def g(ch):
                miradas[0] += 1
                return f(ch)
            return g
        m.unicodedata = types.SimpleNamespace(combining=contar(real.combining), east_asian_width=contar(real.east_asian_width))
        self.addCleanup(setattr, m, "unicodedata", real)
        self.assertEqual(m.ajustar("x" * 3000, 50), "x" * 49 + "…")
        self.assertLess(miradas[0], 500)

    def test_la_tarjeta_no_arrastra_la_respuesta_entera(self):
        self.sesion("s1", [user("x"), tool("t1", "Read")])
        p = m.Panel(30)
        p.recolectar()
        _, _, lineas, _ = p.lineas_de(p.items[0] | {"final": "palabra " * 2000}, time.time())
        self.assertTrue(lineas[2][0].startswith("✓ palabra"))
        self.assertLessEqual(len(lineas[2][0]), 402)


class SubagenteEnPrimerPlano(Base):
    """Mientras un Agent trabaja, el transcript del padre no se escribe: la quietud es la del subagente."""

    def padre(self, entradas, edad_padre, edad_sub):
        self.sesion(RAIZ, entradas, edad_s=edad_padre)
        sub = self.proj / RAIZ / "subagents"
        sub.mkdir(parents=True, exist_ok=True)
        f = sub / "agent-cafe.jsonl"
        f.write_text(json.dumps(user("busca")) + "\n")
        os.utime(f, (time.time() - edad_sub,) * 2)
        (sub / "agent-cafe.meta.json").write_text(json.dumps({"agentType": "Explore"}))
        p = m.Panel(30)
        p.recolectar()
        return next(it for it in p.items if it["sid"] == RAIZ)

    def test_padre_quieto_con_subagente_activo_no_esta_colgado(self):
        for nombre in ("Agent", "Task"):
            it = self.padre([user("x"), tool("a1", nombre, {"description": "buscar"})], m.STALL_S + 60, 5)
            self.assertEqual((it["est"], it["grupo"], it["alarmas"]), ("espera 1 subagente", 1, []), nombre)

    def test_con_el_turno_cerrado_tampoco(self):
        it = self.padre([user("x"), texto("lancé al subagente")], m.STALL_S + 60, 5)
        self.assertEqual((it["est"], it["alarmas"]), ("espera 1 subagente", []))

    def test_si_el_subagente_tambien_esta_quieto_si_es_colgado(self):
        it = self.padre([user("x"), tool("a1", "Agent")], m.STALL_S + 60, m.STALL_S + 60)
        self.assertIn("¿colgado?", it["alarmas"])

    def test_un_bash_quieto_no_se_disculpa_con_un_subagente_ajeno(self):
        it = self.padre([user("x"), tool("b1", "Bash", {"command": "npm test"})], m.STALL_S + 60, 5)
        self.assertIn("¿colgado?", it["alarmas"])


class EstadosQueEnganan(Base):
    """Hallazgo 9 de la revisión adversarial."""

    def interno(self, texto_, **extra):
        return self.seguir("s1", [user("x"), texto("listo"), user(texto_, **extra)])

    def test_mensaje_que_despierta_al_modelo_reabre_el_turno(self):
        for texto_ in ("<command-message>revisar</command-message>\n<command-name>/revisar</command-name>",
                       "<task-notification>\n<task-id>b1</task-id>\n</task-notification>", "<bash-input>ls</bash-input>",
                       "<ci-monitor-event>falló</ci-monitor-event>", "<system-reminder>sigue</system-reminder>"):
            self.assertEqual(self.estado(self.interno(texto_))[0], "pensando", texto_)
            (self.proj / "s1.jsonl").unlink()

    def test_un_comando_local_no_lo_reabre(self):
        for texto_, extra in (("<command-name>/model</command-name>", {}), ("<local-command-stdout>ok</local-command-stdout>", {}),
                              ("<system-reminder>nota</system-reminder>", {"isMeta": True})):
            self.assertEqual(self.estado(self.interno(texto_, **extra))[0], "en reposo", texto_)
            (self.proj / "s1.jsonl").unlink()

    def test_el_modelo_que_sigue_escribiendo_reabre_el_turno(self):
        s = self.seguir("s1", [user("x"), texto("listo"), texto("espera, falta algo", stop=None)])
        self.assertEqual(self.estado(s)[0], "pensando")

    def bash(self, comando, edad_s, modo=None, entry="cli", **inp):
        previo = [{"type": "permission-mode", "permissionMode": modo}] if modo else []
        return self.seguir("s1", previo + [user("x", entry=entry), tool("b1", "Bash", {"command": comando, **inp}, entry=entry)],
                           edad_s=edad_s)

    def test_espera_larga_solo_si_la_palabra_es_el_comando(self):
        for comando in ('git commit -m "wait for CI"', "npm run test:watch", "cat docs/sleep.md", 'delegate reply x "espera until"'):
            self.assertNotIn("espera larga", self.estado(self.bash(comando, 400))[0], comando)
            self.assertIn("¿colgado?", self.estado(self.bash(comando, 400))[2], comando)
        for comando in ("sleep 30", "npm test && sleep 5", "while true; do sleep 1; done", "until curl -s x; do :; done",
                        "gh run watch 1", "gh pr checks 12 --watch", "cd /r\nwait"):
            self.assertIn("espera larga", self.estado(self.bash(comando, 400))[0], comando)

    def test_la_espera_larga_tiene_tope(self):
        est, _, alarmas = self.estado(self.bash("sleep 30", 1300))
        self.assertNotIn("espera larga", est)
        self.assertIn("¿colgado?", alarmas)

    def test_en_bypass_nunca_es_un_permiso(self):
        self.assertEqual(self.estado(self.bash("npm test", 90, "bypassPermissions"))[:2], ("ejecutando Bash", 1))

    def test_un_headless_no_pide_permiso(self):
        self.assertEqual(self.estado(self.bash("npm test", 90, entry="sdk-cli"))[0], "ejecutando Bash")

    def test_en_los_modos_que_preguntan_entra_en_te_necesitan_y_suena(self):
        for modo, necesita in (("default", True), ("acceptEdits", True), ("plan", True), ("auto", False)):
            self.bash("npm test", 90, modo)
            p = m.Panel(30)
            p.recolectar()
            self.assertEqual([e["sid"] for e in p.bandeja()], ["s1"] if necesita else [], modo)
            self.assertEqual(p.items[0]["grupo"], 0 if necesita else 1, modo)
            self.assertEqual(p.eventos_aviso().get("s1:¿permiso?", ("", False))[1], necesita, modo)
            (self.proj / "s1.jsonl").unlink()

    def test_repetir_el_pedido_no_es_un_loop(self):
        ent = []
        for k in range(3):
            ent += [user("corre los tests"), tool(f"t{k}", "Bash", {"command": "npm test"}), resultado(f"t{k}"), texto("verde")]
        s = self.seguir("s1", ent)
        self.assertEqual((s.loop, self.estado(s)[2]), (0, []))

    def test_worker_cerrado_sin_resultado_no_cuenta_como_terminado(self):
        self.sesion(RAIZ, [user("orquesta"), tool("t1", "Read")])
        self.sesion(HIJO, [user("tarea", entry="sdk-cli"), tool("b1", "Bash", {"command": "ls"}, entry="sdk-cli")])
        (self.runs / "padres.tsv").write_text(f"2026-12-08T10:00:00Z\t{RAIZ}\t{HIJO}\timplementar\t/r\n")
        p = m.Panel(30)
        p.recolectar()
        self.assertEqual(next(it for it in p.items if it["sid"] == HIJO)["grupo"], 4)
        self.assertIn("terminados 0", sin_color(p.cabecera(p.items, 250)))


class PedidoTrasBloquesInternos(Base):
    AVISO = "<system-reminder>\nreglas\n</system-reminder>"

    def bloques(self, *textos):
        return user([{"type": "text", "text": t} for t in textos])

    def test_el_texto_despues_de_los_bloques_es_el_pedido(self):
        for entrada in (self.bloques(self.AVISO, "arregla el login"), user(f"{self.AVISO}\n{self.AVISO}\narregla el login"),
                        self.bloques('<cross-session-message from="x">hola</cross-session-message>\narregla el login'),
                        self.bloques(self.AVISO, "arregla el login", self.AVISO)):
            s = self.seguir("s1", [entrada])
            self.assertEqual(([t for _, t in s.prompts], s.input, s.fase), (["arregla el login"], "arregla el login", "pensando"), entrada)
            self.assertEqual(m.titulo_de({"s": s, "desc": ""}), "arregla el login")
            (self.proj / "s1.jsonl").unlink()

    def test_varios_bloques_de_texto_se_registran_juntos(self):
        s = self.seguir("s1", [self.bloques(self.AVISO, "mira esto", "y arréglalo")])
        self.assertEqual([t for _, t in s.prompts], ["mira esto\ny arréglalo"])

    def test_reinicia_el_loop(self):
        ent = []
        for k in range(3):
            ent += [self.bloques(self.AVISO, "corre los tests"), tool(f"t{k}", "Bash", {"command": "npm test"}), resultado(f"t{k}")]
        self.assertEqual(self.seguir("s1", ent).loop, 0)

    def test_solo_bloques_internos_no_es_un_pedido(self):
        for entrada in (user(self.AVISO), self.bloques(self.AVISO, "<task-notification><task-id>b1</task-id></task-notification>"),
                        user("<command-name>/model</command-name>\n<command-message>model</command-message>\n<command-args>x</command-args>"),
                        user("<system-reminder>sin cerrar y texto"), user(f"{self.AVISO}<etiqueta-nueva>x</etiqueta-nueva>")):
            s = self.seguir("s1", [entrada])
            self.assertEqual((list(s.prompts), s.input), ([], ""), entrada)
            (self.proj / "s1.jsonl").unlink()

    def test_lo_pegado_es_tuyo_y_citar_la_etiqueta_no_la_borra(self):
        pegado = '<pasted_content id="ab">\nel log del error\n</pasted_content id="ab">'
        s = self.seguir("s1", [self.bloques(self.AVISO, pegado), user(f"explica {self.AVISO} por favor")])
        self.assertEqual([t for _, t in s.prompts], ["el log del error", f"explica {self.AVISO} por favor"])


class ArchivosRaros(Base):
    """Hallazgo 11: un archivo raro no puede tumbar el panel (ni volver a tumbarlo al reabrir)."""

    def montar(self):
        self.sesion(RAIZ, [user("orquesta"), tool("t1", "Read")])
        self.sesion(HIJO, [user("tarea", entry="sdk-cli"), tool("so", "StructuredOutput", {}, entry="sdk-cli")])
        (self.runs / "padres.tsv").write_text(f"{time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())}\t{RAIZ}\t{HIJO}\timplementar\t/r\n")
        os.utime(self.runs / "padres.tsv")

    def dibujar(self):
        p = m.Panel(30)
        p.recolectar()
        for vista in ("tarjetas", "árbol"):
            p.vista = m.VISTAS.index(vista)
            p.pantalla(150, 40)
        p.eventos_aviso()
        return p, {it["sid"]: it for it in p.items}

    def test_ultima_linea_de_runs_con_forma_rara(self):
        self.montar()
        for linea in ("[1, 2]", '"x"', '{"structured_output": {"estado": null}}', '{"structured_output": [1]}',
                      '{"structured_output": {"estado": "terminado", "respuesta": 5}}'):
            f = self.runs / f"{HIJO}.jsonl"
            f.write_text(linea + "\n")
            os.utime(f, (time.time() + 5,) * 2)
            _, its = self.dibujar()
            self.assertIn(its[HIJO]["est"], ("sin resultado", "terminado"), linea)
            self.assertEqual(its[HIJO]["final"], "", linea)

    def test_padres_tsv_con_fecha_invalida(self):
        self.montar()
        with (self.runs / "padres.tsv").open("a") as fh:
            fh.write(f"ayer\t{RAIZ}\t{HIJO}\treply\t/r\n")
        self.assertIn(HIJO[:8], m.render(24)[0])
        self.dibujar()

    def test_meta_de_subagente_que_es_una_lista(self):
        self.montar()
        sub = self.proj / RAIZ / "subagents"
        sub.mkdir(parents=True)
        (sub / "agent-cafe.jsonl").write_text(json.dumps(user("busca")) + "\n")
        (sub / "agent-cafe.meta.json").write_text("[1, 2]")
        _, its = self.dibujar()
        self.assertIn("cafe", its)
        self.assertIn("cafe"[:4], m.render(24)[0])

    def test_lo_que_no_se_puede_leer_se_marca_y_el_resto_sigue(self):
        self.montar()
        original = m.clasificar

        def romper(seg, sid, *a, **kw):
            if sid == HIJO:
                raise KeyError("dato raro")
            return original(seg, sid, *a, **kw)
        m.clasificar = romper
        self.addCleanup(setattr, m, "clasificar", original)
        _, its = self.dibujar()
        self.assertEqual((its[HIJO]["est"], its[HIJO]["grupo"]), ("ilegible", 4))
        self.assertIn("KeyError", its[HIJO]["desc"])
        self.assertEqual(its[RAIZ]["est"], "ejecutando Read")

    def test_un_subagente_ilegible_tampoco_tumba_el_panel(self):
        self.montar()
        sub = self.proj / RAIZ / "subagents"
        sub.mkdir(parents=True)
        (sub / "agent-cafe.jsonl").write_text(json.dumps(user("busca")) + "\n")
        (sub / "agent-cafe.meta.json").write_text(json.dumps({"model": 5}))
        p, its = self.dibujar()  # incluida la vista árbol, que lee por su cuenta
        self.assertEqual((its["cafe"]["est"], its["cafe"]["padre"]), ("ilegible", RAIZ))
        p.vista = m.VISTAS.index("árbol")
        self.assertIn("árbol ilegible", sin_color("\n".join(p.pantalla(150, 40))))

    def test_una_linea_rara_en_un_transcript_no_tumba_la_vista_arbol(self):
        self.montar()
        with (self.proj / f"{HIJO}.jsonl").open("a") as fh:
            fh.write("123\n")
        self.dibujar()


class ReplyNoCambiaElPadre(Base):
    def montar(self, padre_del_reply):
        self.sesion(RAIZ, [user("orquesta"), tool("t1", "Read")])
        self.sesion(HIJO, [user("tarea", entry="sdk-cli"), tool("so", "StructuredOutput", {}, entry="sdk-cli")])
        ahora = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - 60))
        (self.runs / "padres.tsv").write_text(f"{ahora}\t{RAIZ}\t{HIJO}\timplementar\t/r\n"
                                             f"{ahora}\t{padre_del_reply}\t{HIJO}\treply\t/otra\n")
        p = m.Panel(30)
        p.recolectar()
        return p, {it["sid"]: it for it in p.items}

    def test_el_worker_sigue_colgando_de_quien_lo_lanzo(self):
        for padre in ("sin-padre", HIJO2):
            p, its = self.montar(padre)
            self.assertEqual((its[HIJO]["padre"], its[HIJO]["tipo"], its[HIJO]["dir"]), (RAIZ, "worker implementar", "/r"), padre)
            arbol = m.render(24)[0]
            self.assertNotIn("fuera de Claude", arbol, padre)
            self.assertIn("implementar ↺1", arbol, padre)

    def test_el_reply_hecho_fuera_aparece_en_la_conversacion(self):
        p, its = self.montar("sin-padre")
        self.assertIn("reply", sin_color("\n".join(p.dib_conversacion(its[RAIZ], 160, 40, time.time()))))


class EstadosSinVigilancia(Base):
    """Fallas introducidas que la suite dejaba pasar (sección «Calidad de la suite» de la revisión)."""

    def worker(self, *turnos):
        self.sesion(RAIZ, [user("orquesta"), tool("t1", "Read")])
        self.sesion(HIJO, [user("tarea", entry="sdk-cli"), tool("so", "StructuredOutput", {}, entry="sdk-cli")])
        (self.runs / "padres.tsv").write_text(f"2026-12-08T10:00:00Z\t{RAIZ}\t{HIJO}\timplementar\t/r\n")
        (self.runs / f"{HIJO}.jsonl").write_text("".join(json.dumps(t) + "\n" for t in turnos))
        p = m.Panel(30)
        p.recolectar()
        return p, next(it for it in p.items if it["sid"] == HIJO)

    def test_is_error_es_error_y_entra_en_la_bandeja(self):
        p, it = self.worker({"is_error": True, "result": "se cayó"})
        self.assertEqual((it["est"], it["grupo"]), ("error", 0))
        self.assertEqual([e["sid"] for e in p.bandeja()], [HIJO])

    def test_manda_el_ultimo_turno(self):
        _, it = self.worker({"structured_output": {"estado": "pregunta", "respuesta": "vieja"}},
                            {"structured_output": {"estado": "terminado", "respuesta": "nueva"}})
        self.assertEqual((it["est"], it["final"]), ("terminado", "nueva"))

    def test_error_de_api_que_persiste_pasa_a_atencion(self):
        s = self.seguir("s1", [user("x"), {"type": "system", "subtype": "api_error"}], edad_s=90)
        self.assertEqual(self.estado(s)[:2], ("error de API, reintentando", 0))

    def test_un_pedido_nuevo_olvida_las_herramientas_sin_resultado(self):
        s = self.seguir("s1", [user("x"), tool("t1", "Bash", {"command": "ls"}), user("deja eso, haz otra cosa")])
        self.assertEqual((s.pendientes, s.pend_info, self.estado(s)[0]), ({}, {}, "pensando"))

    def test_la_sesion_quieta_hace_mas_de_15_minutos_no_te_necesita(self):
        self.sesion("s1", [user("x"), texto("listo")], edad_s=1000)
        p = m.Panel(30)
        p.recolectar()
        self.assertEqual((p.items[0]["grupo"], p.bandeja()), (4, []))

    def test_la_linea_a_medias_se_completa_en_la_lectura_siguiente(self):
        f = self.sesion("s1", [user("x")])
        entrada = json.dumps(tool("t1", "Read")) + "\n"
        s = m.Seguidor(f)
        s.actualizar({})
        with f.open("a") as fh:
            fh.write(entrada[:30])
        s.actualizar({})
        with f.open("a") as fh:
            fh.write(entrada[30:])
        s.actualizar({})
        self.assertEqual((s.n_tools, s.fase), (1, "herramienta"))


class AnchosAbsurdos(Base):
    def test_mapa_y_conversacion_no_revientan_en_terminales_diminutas(self):
        self.sesion(RAIZ, [user("orquesta"), tool("t1", "Read")])
        self.sesion(HIJO, [user("tarea", entry="sdk-cli")])
        (self.runs / "padres.tsv").write_text(f"2026-12-08T10:00:00Z\t{RAIZ}\t{HIJO}\timplementar\t/r\n")
        p = m.Panel(30)
        p.recolectar()
        for W in (1, 8, 14):
            p.vista, p.detalle = m.VISTAS.index("mapa"), None
            self.assertTrue(all(len(sin_color(l)) <= W for l in p.pantalla(W, 30)), W)
            p.detalle, p.tab = RAIZ, m.TABS.index("conversación")
            self.assertTrue(all(len(sin_color(l)) <= W for l in p.pantalla(W, 30)), W)


class Conversacion(Base):
    def test_brief_reply_y_resultado_entre_orquestador_y_worker(self):
        raiz, hijo = "a" * 8 + "-0000-0000-0000-000000000000", "b" * 8 + "-0000-0000-0000-000000000000"
        self.sesion(raiz, [user("orquesta")])
        self.sesion(hijo, [user("tarea", entry="sdk-cli"),
                           tool("so", "StructuredOutput", {"estado": "pregunta"}, entry="sdk-cli") | {"timestamp": "2026-12-08T10:05:00Z"}])
        (self.runs / "padres.tsv").write_text(f"2026-12-08T10:00:00Z\t{raiz}\t{hijo}\timplementar\t/r\n"
                                              f"2026-12-08T10:06:00Z\t{raiz}\t{hijo}\treply\t/r\n")
        (self.runs / f"{hijo}.jsonl").write_text(json.dumps({"is_error": False, "structured_output": {"estado": "pregunta"}}) + "\n")
        p = m.Panel(30)
        p.recolectar()
        it = next(x for x in p.items if x["sid"] == raiz)
        txt = sin_color("\n".join(p.dib_conversacion(it, 160, 40, time.time())))
        self.assertIn("brief implementar", txt)
        self.assertIn("pregunta", txt)
        self.assertIn("reply", txt)


class VistaArbol(Base):
    """4.2: la vista árbol del panel no relee los transcripts en cada cuadro."""

    def montar(self):
        self.sesion(RAIZ, [user("orquesta"), tool("t1", "Read")])
        self.sesion(HIJO, [user("tarea", entry="sdk-cli"), tool("b1", "Bash", {"command": "ls"}, entry="sdk-cli")])
        self.sesion(HIJO2, [user("tarea vieja", entry="sdk-cli"), texto("ok", entry="sdk-cli")], edad_s=3 * 3600)
        (self.runs / "padres.tsv").write_text("".join(
            f"{hace(100)}\t{RAIZ}\t{h}\timplementar\t/r\n" for h in (HIJO, HIJO2)))
        p = m.Panel(30)
        p.recolectar()
        p.vista = m.VISTAS.index("árbol")
        return p

    def abiertos(self):
        """Nombres de los transcripts que se abren de verdad desde aquí."""
        vistos, original = [], Path.open

        def abrir(ruta, *a, **kw):
            if ruta.parent == self.proj and ruta.suffix == ".jsonl":
                vistos.append(ruta.stem)
            return original(ruta, *a, **kw)
        Path.open = abrir
        self.addCleanup(setattr, Path, "open", original)
        return vistos

    def cuadro(self, p):
        return sin_color("\n".join(p.pantalla(150, 60, interactivo=False)))

    def test_el_segundo_cuadro_no_abre_ningun_transcript(self):
        p = self.montar()
        primero = self.cuadro(p)
        for sid in (RAIZ, HIJO, HIJO2):
            self.assertIn(sid[:8], primero)
        abiertos, consultas = self.abiertos(), []
        m.en_curso = lambda: consultas.append(1) or ""
        self.assertEqual(self.cuadro(p).splitlines()[2:], primero.splitlines()[2:])
        self.assertEqual((abiertos, consultas), ([], []))  # ni transcripts ni ps: el cuadro estaba guardado

    def test_tras_refrescar_solo_lee_lo_que_cambio(self):
        p = self.montar()
        self.cuadro(p)
        with (self.proj / f"{HIJO}.jsonl").open("a") as fh:
            fh.write(json.dumps(resultado("b1")) + "\n" + json.dumps(tool("b2", "Bash", {"command": "comando-nuevo"}, entry="sdk-cli")) + "\n")
        abiertos = self.abiertos()
        p.recolectar()
        self.assertIn("comando-nuevo", self.cuadro(p))
        self.assertEqual(abiertos, [HIJO])


class Degradaciones(Base):
    """4.3 y 5.4: lo que falte en la máquina no tumba el panel. PATH vacío de verdad, sin simular subprocess."""

    def setUp(self):
        super().setUp()
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        antes = os.environ["PATH"]
        self.addCleanup(os.environ.__setitem__, "PATH", antes)
        os.environ["PATH"] = str(self.bin)

    def programa(self, nombre, cuerpo):
        f = self.bin / nombre
        f.write_text("#!/bin/sh\n" + cuerpo + "\n")
        f.chmod(0o755)
        return f

    def test_sin_osascript_el_aviso_no_revienta(self):
        for args in (("hola",), ("hola", True), ("hola", False, "ab12")):
            m.notificar(*args)

    def test_sin_osascript_el_respaldo_de_terminal_notifier_tampoco(self):
        self.programa("terminal-notifier", "exit 3")
        fallos, original = [], m.threading.excepthook
        m.threading.excepthook = fallos.append
        self.addCleanup(setattr, m.threading, "excepthook", original)
        m.notificar("hola", False, "ab12").join(10)
        self.assertEqual(fallos, [])

    def test_sin_pbcopy_c_muestra_el_id_en_el_aviso(self):
        self.sesion("s1", [user("x"), tool("t1", "Read")])
        p = m.Panel(30)
        p.recolectar()
        p.detalle = "s1"
        self.assertTrue(m.entrada(p, "c"))
        self.assertIn("s1", p.aviso)
        self.assertNotIn("Copiado", p.aviso)


class SondeoConScript(Base):
    """4.4: esperar un CI con un script propio (sin sleep ni --watch en el comando) no es un loop."""

    def pasos(self, n=3, timeout=None, segundos=None, error=False, pendiente=False):
        inp = {"command": "python3 -I /tmp/esperar_ci.py"} | ({"timeout": timeout} if timeout else {})
        t0 = time.time() - 3000
        iso = lambda t: time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t))
        ent = [user("espera CI", entry="sdk-cli")]
        for k in range(n):
            inicio = {"timestamp": iso(t0 + 700 * k)} if segundos is not None else {}
            fin = {"timestamp": iso(t0 + 700 * k + segundos)} if segundos is not None else {}
            ent.append(tool(f"t{k}", "Bash", inp, entry="sdk-cli") | inicio)
            if not (pendiente and k == n - 1):
                ent.append(resultado(f"t{k}", error=error) | fin)
        return ent

    def medir(self, ent, edad_s=0):
        s = self.seguir("s1", ent, edad_s)
        return s.loop, s.sondeo, any(a.startswith("LOOP") for a in self.estado(s)[2])

    def test_timeout_largo_declarado_es_sondeo(self):
        self.assertEqual(self.medir(self.pasos(timeout=600_000)), (0, 3, False))
        self.assertEqual(self.medir(self.pasos(timeout=61_000)), (0, 3, False))
        self.assertEqual(self.medir(self.pasos(timeout=60_000)), (3, 0, True))

    def test_paso_que_duro_mas_de_un_minuto_es_sondeo(self):
        self.assertEqual(self.medir(self.pasos(segundos=61)), (0, 3, False))
        self.assertEqual(self.medir(self.pasos(segundos=59)), (3, 0, True))

    def test_el_que_esta_en_curso_se_juzga_por_los_anteriores(self):
        self.assertEqual(self.medir(self.pasos(segundos=300, pendiente=True)), (0, 3, False))
        self.assertEqual(self.medir(self.pasos(segundos=5, pendiente=True)), (3, 0, True))

    def test_con_errores_sigue_siendo_loop(self):
        self.assertEqual(self.medir(self.pasos(timeout=600_000, error=True)), (3, 0, True))
        self.assertEqual(self.medir(self.pasos(segundos=300, error=True)), (3, 0, True))

    def test_uno_corto_entre_los_largos_es_loop(self):
        ent = self.pasos(segundos=300)
        ent[2] = resultado("t0") | {"timestamp": ent[1]["timestamp"]}
        self.assertEqual(self.medir(ent), (3, 0, True))

    def test_sin_hora_en_el_transcript_no_se_inventa_la_duracion(self):
        self.assertEqual(self.medir(self.pasos(), edad_s=900), (3, 0, True))

    def con_salidas(self, salidas, segundos, timeout=120_000, comando="git status"):
        """El mismo comando repetido con la hora de cada paso y lo que respondió cada vez."""
        iso = lambda t: time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t))
        t0, ent = time.time() - 3000, [user("arregla esto", entry="sdk-cli")]
        for k, salida in enumerate(salidas):
            inp = {"command": comando} | ({"timeout": timeout} if timeout else {})
            ent += [tool(f"t{k}", "Bash", inp, entry="sdk-cli") | {"timestamp": iso(t0 + 700 * k)},
                    resultado(f"t{k}") | {"timestamp": iso(t0 + 700 * k + segundos)}]
            ent[-1]["message"]["content"][0]["content"] = salida
        return ent

    def test_un_timeout_alto_declarado_no_esconde_un_loop_real(self):
        igual = ["On branch main\nnothing to commit"] * 5
        self.assertEqual(self.medir(self.con_salidas(igual, segundos=2)), (5, 0, True))
        self.assertEqual(self.medir(self.con_salidas(igual, segundos=2, timeout=None)), (5, 0, True))

    def test_un_comando_rapido_con_timeout_alto_pero_resultados_distintos_avanza(self):
        distintos = [f"{k}/5 checks listos" for k in range(5)]
        self.assertEqual(self.medir(self.con_salidas(distintos, segundos=2)), (0, 5, False))

    def test_repetir_otra_herramienta_lenta_sigue_siendo_loop(self):
        ent = [user("x")]
        for k in range(3):
            ent += [tool(f"a{k}", "Agent", {"prompt": "busca"}) | {"timestamp": f"2026-12-08T1{k}:00:00Z"},
                    resultado(f"a{k}") | {"timestamp": f"2026-12-08T1{k}:30:00Z"}]
        self.assertEqual(self.seguir("s1", ent).loop, 3)
        ent = [user("x")]
        for k in range(3):
            ent += [tool(f"o{k}", "TaskOutput", {"task_id": "b1", "timeout": 600_000}), resultado(f"o{k}")]
        self.assertEqual(self.seguir("s2", ent).loop, 3)


class UsoGuardado(Base):
    """4.5: la última lectura de /usage se reutiliza 5 minutos y cada lectura queda en la historia."""

    def setUp(self):
        super().setUp()
        self.salida, self.lanzados = Uso.SALIDA, []
        prueba = self

        class Proceso:
            def __init__(self, args, **kw):
                prueba.lanzados.append((args, kw))
                self.stdout = io.StringIO(prueba.salida)

            def poll(self):
                return 0

            def kill(self):
                pass

            def wait(self, timeout=None):
                return 0
        self.addCleanup(setattr, m.subprocess, "Popen", m.subprocess.Popen)
        m.subprocess.Popen = Proceso

    def leer(self):
        u = m.Uso()
        u.tick()
        u.tick()
        return u

    def envejecer(self, segundos):
        f = m.ESTADO / "uso.json"
        d = json.loads(f.read_text())
        for v in d.values():
            v["ts"] -= segundos
        f.write_text(json.dumps(d))

    def test_uso_json_y_su_historia_quedan_en_0600_dentro_de_una_carpeta_0700(self):
        self.leer()
        archivos = {f.name: stat.S_IMODE(f.stat().st_mode) for f in m.ESTADO.iterdir()}
        self.assertEqual(archivos, {"uso.json": 0o600, "uso.tsv": 0o600})
        self.assertEqual(stat.S_IMODE(m.ESTADO.stat().st_mode), 0o700)

    def test_otra_instancia_reutiliza_la_lectura_reciente_sin_lanzar_usage(self):
        leido = self.leer().datos["principal"]["limites"]
        self.envejecer(240)
        self.lanzados.clear()
        u = m.Uso()
        u.cargar()
        u.tick()
        self.assertEqual((self.lanzados, u.datos["principal"]["limites"]), ([], leido))
        u.ultimo -= 70  # se cumplen los 5 minutos desde la lectura: vuelve a leer
        u.tick()
        self.assertTrue(self.lanzados)

    def test_una_lectura_de_mas_de_5_minutos_no_se_reutiliza(self):
        self.leer()
        self.envejecer(301)
        self.lanzados.clear()
        u = m.Uso()
        u.cargar()
        self.assertEqual(u.datos, {})
        u.tick()
        self.assertTrue(self.lanzados)

    def test_historia_de_lecturas_y_una_fallida_no_la_toca(self):
        u = self.leer()
        filas = [l.split("\t") for l in (m.ESTADO / "uso.tsv").read_text().splitlines()]
        mias = [f[1:] for f in filas if f[1] == "principal"]
        self.assertEqual(mias, [["principal", "semana", "100", "Dec 9 10:59pm"], ["principal", "Fable", "27", "Dec 9 8:59am"]])
        self.assertLess(abs(m.ts_epoch(filas[0][0]) - time.time()), 60)
        antes = (m.ESTADO / "uso.json").read_text(), (m.ESTADO / "uso.tsv").read_text()
        self.salida, u.ultimo = "error de red", u.ultimo - m.USO_CADA_S
        u.tick()
        u.tick()
        self.assertEqual(((m.ESTADO / "uso.json").read_text(), (m.ESTADO / "uso.tsv").read_text()), antes)
        self.salida, u.ultimo = Uso.SALIDA, u.ultimo - m.USO_CADA_S
        u.tick()
        u.tick()
        self.assertEqual((m.ESTADO / "uso.tsv").read_text().count("\tprincipal\t"), 2 * len(mias))  # los refrescos van de a una

    def test_estado_que_no_se_puede_escribir_no_tumba_nada(self):
        m.ESTADO.parent.mkdir(parents=True, exist_ok=True)
        m.ESTADO.write_text("soy un archivo, no una carpeta")
        u = self.leer()
        u.cargar()
        self.assertTrue(u.datos["principal"]["limites"])

    def una(self, *argv):
        salida = io.StringIO()
        for obj, nombre, valor in ((m.Memoria, "esperar", lambda mem: None), (m.Agentes, "esperar", lambda ag, cuentas: None), (m.sys, "stdout", salida)):
            original = getattr(obj, nombre)
            setattr(obj, nombre, valor)
            self.addCleanup(setattr, obj, nombre, original)
        m.panel(["--una", *argv])
        texto_ = sin_color(salida.getvalue())
        salida.seek(0)
        salida.truncate()
        return texto_

    def test_una_captura_con_lectura_reciente_no_espera_a_usage(self):
        self.leer()
        self.lanzados.clear()
        self.assertIn("100%", self.una().replace("AGOTADA", "100%"))
        self.assertEqual(self.lanzados, [])

    def test_sin_uso_el_panel_en_vivo_tampoco_lanza(self):
        u = m.Uso()
        u.activo = False
        u.tick()
        self.assertEqual(self.lanzados, [])

    def test_sin_uso_no_lanza_nada_y_no_promete_una_lectura(self):
        for argv in (("--sin-uso",), ("--sin-uso", "-a")):
            texto_ = self.una(*argv)
            self.assertEqual(self.lanzados, [], argv)
            self.assertNotIn("leyendo", texto_, argv)
            self.assertIn("sin datos de uso", texto_, argv)


UUID_P, UUID_S = "uuid-principal", "uuid-delegate"


class ConCuentas(Base):
    """Un HOME de mentira con dos cuentas de verdad en disco: nada se lee de las tuyas."""

    def setUp(self):
        super().setUp()
        self.home = self.tmp / "home"
        self.addCleanup(setattr, m, "HOME", m.HOME)
        m.HOME = self.home
        self.p_dir = self.cuenta(".claude", UUID_P, self.home / ".claude.json")
        self.s_dir = self.cuenta(".claudedelegate", UUID_S)

    def cuenta(self, carpeta, uid, identidad=None, **oauth):
        d = self.home / carpeta
        d.mkdir(parents=True, exist_ok=True)
        (identidad or d / ".claude.json").write_text(json.dumps({"oauthAccount": {"accountUuid": uid, **oauth}}))
        return d

    def viva(self, d, sid, pid=4242):
        (d / "sessions").mkdir(exist_ok=True)
        (d / "sessions" / f"{pid}.json").write_text(json.dumps({"sessionId": sid, "pid": pid, "status": "busy"}))

    def cuentas_de(self):
        p = m.Panel(30)
        return p, {it["sid"]: it["cuenta"] for it in p.recolectar()}


def dueno(uid):
    return {"type": "session-owner", "accountUuid": uid}


def datos_sesion_real(sid, pid, **extra):
    """sessions/<pid>.json con las 19 claves que escribe Claude Code 2.1.x (valores inventados)."""
    return {"pid": pid, "sessionId": sid, "cwd": "/r/repo", "startedAt": 1_786_000_000_000, "procStart": "Tue Dec  9 00:00:00 2026",
            "version": "2.1.337", "peerProtocol": 1, "peerFeatures": ["notify_idle"], "kind": "interactive", "entrypoint": "cli",
            "pidDomain": "darwin", "asksForConvertedSkills": False, "messagingSocketPath": "/tmp/claude-sock/x.sock",
            "name": "sesion de prueba", "nameSource": "derived", "nameSince": 1_786_000_100_000, "status": "busy",
            "updatedAt": int(time.time() * 1000), "statusUpdatedAt": int(time.time() * 1000)} | extra


def escribir_sesion_real(f, sid, pid, residuo=False, **extra):
    """Como el archivo real. Con residuo=True imita cómo Claude Code lo reescribe: una versión más corta encima de una
    más larga (que traía waitingFor), sin truncar; queda basura detrás del objeto y el archivo ya no es JSON."""
    f.parent.mkdir(exist_ok=True)
    plano = lambda d: json.dumps(d, separators=(",", ":"))
    f.write_text(plano(datos_sesion_real(sid, pid, **extra) | ({"statusUpdatedAt": 17_860_002_000_000, "waitingFor": "input needed"} if residuo else {})))
    if residuo:
        with f.open("r+") as fh:
            fh.write(plano(datos_sesion_real(sid, pid, **extra)))
    return f


def pid_muerto():
    p = subprocess.Popen(["true"])
    p.wait()
    return p.pid


class IdentidadDeCuenta(ConCuentas):
    """4.1: la cuenta se lee de donde conste; nunca «principal por ausencia»."""

    def test_sin_ningun_dato_es_signo_de_pregunta(self):
        self.sesion(RAIZ, [user("x")])
        self.assertEqual(self.cuentas_de()[1], {RAIZ: "?"})

    def test_session_owner_conocido(self):
        self.sesion(RAIZ, [dueno(UUID_P), user("x")])
        self.sesion(HIJO, [dueno(UUID_S), user("x")])
        self.assertEqual(self.cuentas_de()[1], {RAIZ: "principal", HIJO: "delegate"})

    def test_sin_session_owner_manda_el_archivo_de_sesion_viva(self):
        self.sesion(RAIZ, [user("x")])
        self.viva(self.s_dir, RAIZ)
        self.assertEqual(self.cuentas_de()[1], {RAIZ: "delegate"})

    def test_uuid_desconocido_baja_al_siguiente_nivel(self):
        self.sesion(RAIZ, [dueno("de-otro-login"), user("x")])
        self.sesion(HIJO, [dueno("de-otro-login"), user("x")])
        self.viva(self.s_dir, RAIZ)
        self.assertEqual(self.cuentas_de()[1], {RAIZ: "delegate", HIJO: "?"})

    def test_session_owner_gana_al_archivo_de_sesion(self):
        self.sesion(RAIZ, [dueno(UUID_P), user("x")])
        self.viva(self.s_dir, RAIZ)
        self.assertEqual(self.cuentas_de()[1], {RAIZ: "principal"})

    @SOLO_MACOS_PS_E
    def test_la_config_del_proceso_vivo_de_verdad(self):
        sids = {str(uuid.uuid4()): str(self.s_dir), str(uuid.uuid4()): None}  # sin la variable: ~/.claude
        for sid, carpeta in sids.items():
            self.sesion(sid, [user("x")])
            env = {k: v for k, v in os.environ.items() if k != "CLAUDE_CONFIG_DIR"}
            # un binario propio: SIP esconde el entorno de /bin/sh (el de claude sí se ve)
            app = Path(sys.base_prefix) / "Resources/Python.app/Contents/MacOS/Python"
            p = subprocess.Popen(["claude", "-c", "import sys; sys.stdin.read()", "--resume", sid],
                                 executable=str(app if app.exists() else sys.executable), stdin=subprocess.PIPE,
                                 env=env | ({"CLAUDE_CONFIG_DIR": carpeta} if carpeta else {}))
            self.addCleanup(p.wait, 5)
            self.addCleanup(p.stdin.close)
        m.en_curso, m.procesos_con_entorno = self._en_curso, self._entorno
        for _ in range(50):
            if all(sid in m.en_curso() for sid in sids):
                break
            time.sleep(0.05)
        vistas = self.cuentas_de()[1]
        self.assertEqual([vistas[s] for s in sids], ["delegate", "principal"])

    def test_el_subagente_hereda_y_el_arbol_dice_lo_mismo(self):
        self.sesion(RAIZ, [user("orquesta")])
        self.sesion(HIJO, [user("tarea", entry="sdk-cli")])
        (self.runs / "padres.tsv").write_text(f"{hace(100)}\t{RAIZ}\t{HIJO}\timplementar\t/r\n")
        sub = self.proj / RAIZ / "subagents"
        sub.mkdir(parents=True)
        (sub / "agent-cafe.jsonl").write_text(json.dumps(user("busca")) + "\n")
        (sub / "agent-cafe.meta.json").write_text(json.dumps({"agentType": "Explore"}))
        self.viva(self.s_dir, RAIZ)
        self.assertEqual(self.cuentas_de()[1], {RAIZ: "delegate", HIJO: "?", "cafe": "delegate"})
        arbol = sin_color(m.render(24)[0])
        self.assertIn("[delegate·", arbol)
        self.assertNotIn("principal", arbol)

    def test_archivo_de_sesion_como_lo_escribe_claude_code_con_o_sin_residuo(self):
        for residuo in (False, True):
            with self.subTest(residuo=residuo):
                self.sesion(RAIZ, [user("x")])
                f = escribir_sesion_real(self.s_dir / "sessions" / "81990.json", RAIZ, 81990, residuo=residuo)
                self.assertEqual(len(json.JSONDecoder().raw_decode(f.read_text())[0]), 19)
                if residuo:
                    self.assertRaises(ValueError, json.loads, f.read_text())  # el archivo real ya no es JSON
                self.assertEqual(self.cuentas_de()[1], {RAIZ: "delegate"})

    CENTINELA = "valor-centinela-7f3a91"

    def ps_falso(self, procesos):
        """Un `ps` en el PATH que contesta como el de macOS (con -E, el entorno va tras los argumentos).
        procesos: (pid, ppid, args, entorno)."""
        carpeta = self.tmp / "ps-falso"
        carpeta.mkdir()
        salidas = {"-axo args": [a for _, _, a, _ in procesos],
                   "-axo pid=,args=": [f"{p} {a}" for p, _, a, _ in procesos],
                   "-axww -o pid=,ppid=,args=": [f"{p} {pp} {a}" for p, pp, a, _ in procesos],
                   "-axEww -o pid=,args=": [f"{p} {a} {e}" for p, _, a, e in procesos],
                   "-axEww -o args=": [f"{a} {e}" for _, _, a, e in procesos]}
        casos = ""
        for i, (pedido, lineas) in enumerate(salidas.items()):
            (carpeta / f"{i}.txt").write_text("".join(ln + "\n" for ln in lineas))
            casos += f"  '{pedido}') cat '{carpeta}/{i}.txt';;\n"
        (carpeta / "ps").write_text(f'#!/bin/sh\ncase "$*" in\n{casos}esac\n')
        (carpeta / "ps").chmod(0o755)
        os.environ["PATH"] = f"{carpeta}:{os.environ['PATH']}"  # Base devuelve el PATH al terminar

    def test_el_entorno_ajeno_no_se_retiene_ni_llega_a_ninguna_salida_ni_archivo(self):
        entorno = f"HOME={self.home} SECRETO_X={self.CENTINELA}"
        self.ps_falso([(5001, 1, f"claude -p tarea --session-id {RAIZ}",
                        f"{entorno}-claude CLAUDE_CONFIG_DIR={self.s_dir} CLAUDE_CODE_SESSION_ID={HIJO} TOKEN_Y={self.CENTINELA}-despues"),
                       (5002, 1, "/usr/bin/sleep 600", f"{entorno}-ajeno")])
        m.en_curso, m.procesos_con_entorno, m.procesos_vivos = self._en_curso, self._entorno, self._vivos  # el ps de verdad (el falso)
        s = self.seguir(RAIZ, [user("x")])
        ident = m.Identidad(m.en_curso(), m.setup()["cuentas"], [])
        self.assertEqual(ident.de(RAIZ, s), "delegate")  # el entorno se siguió usando para la cuenta
        self.assertNotIn(self.CENTINELA, repr(vars(ident)))
        self.assertNotIn(self.CENTINELA, repr(m.procesos_vivos()))
        (self.p_dir / "projects/-r-repo").mkdir(parents=True)
        (self.p_dir / "projects/-r-repo" / f"{RAIZ}.jsonl").write_text(json.dumps(user("x")) + "\n")
        for args in (["--json"], ["--una", "--sin-uso"], ["doctor"]):
            with self.subTest(args=args):
                r = subprocess.run([sys.executable, "-I", SCRIPT, *args], capture_output=True, text=True, timeout=60,
                                   stdin=subprocess.DEVNULL, env={"HOME": str(self.home), "PATH": os.environ["PATH"]})
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertNotIn(self.CENTINELA, r.stdout + r.stderr)
        archivos = [f for f in (self.home / ".local/state/jaiv").rglob("*") if f.is_file()]
        self.assertTrue(archivos)  # algo se escribió: la búsqueda no es sobre una carpeta vacía
        for f in archivos:
            self.assertNotIn(self.CENTINELA, f.read_text(errors="replace"), f.name)

    def test_un_refresco_pide_ps_a_lo_mas_dos_veces_y_las_cuentas_y_los_padres_salen_igual(self):
        entorno = lambda sid: f"HOME={self.home} CLAUDE_CONFIG_DIR={self.s_dir} CLAUDE_CODE_SESSION_ID={sid} TERM=x"
        procesos = [(5001, 1, f"claude -p tarea --session-id {RAIZ}", entorno("otra")),  # con archivo de sesión: se pregunta por su pid
                    (5002, 1, f"claude -p tarea --resume {HIJO}", entorno(RAIZ)),  # sin él: la cuenta y el padre salen de su entorno
                    (5003, 1, "/usr/bin/sleep 600", "HOME=/h")]  # su pid quedó en el archivo de HIJO2: un pid reciclado no es un claude
        carpeta, log = self.tmp / "ps-que-cuenta", self.tmp / "llamadas-a-ps"
        carpeta.mkdir()
        salidas = {"-axo args": [a for _, _, a, _ in procesos],
                   "-axww -o pid=,ppid=,args=": [f"{p} {pp} {a}" for p, pp, a, _ in procesos],
                   "-axEww -o pid=,args=": [f"{p} {a} {e}" for p, _, a, e in procesos],
                   "-axEww -o args=": [f"{a} {e}" for _, _, a, e in procesos],
                   "-ww -o pid=,args= -p 5001,5003": [f"5001 {procesos[0][2]}", f"5003 {procesos[2][2]}"]}
        casos = ""
        for i, (pedido, lineas) in enumerate(salidas.items()):
            (carpeta / f"{i}.txt").write_text("".join(ln + "\n" for ln in lineas))
            casos += f"  '{pedido}') cat '{carpeta}/{i}.txt';;\n"
        (carpeta / "ps").write_text(f'#!/bin/sh\necho "$*" >> "{log}"\ncase "$*" in\n{casos}esac\n')
        (carpeta / "ps").chmod(0o755)
        os.environ["PATH"] = f"{carpeta}:{os.environ['PATH']}"  # Base devuelve el PATH al terminar
        m.en_curso, m.procesos_con_entorno, m.procesos_vivos = self._en_curso, self._entorno, self._vivos  # el ps de verdad (el falso)
        self.sesion(RAIZ, [user("orquesta")])
        self.sesion(HIJO, [user("trabaja", entry="sdk-cli")])
        escribir_sesion_real(self.s_dir / "sessions" / "5001.json", RAIZ, 5001)
        self.sesion(HIJO2, [user("otra")])
        escribir_sesion_real(self.s_dir / "sessions" / "5003.json", HIJO2, 5003)
        panel = m.Panel(30)
        log.write_text("")  # el panel puede mirar ps al abrir: aquí solo cuenta el refresco
        items = {it["sid"]: it for it in panel.recolectar()}
        llamadas = log.read_text().splitlines()
        self.assertLessEqual(len(llamadas), 2, llamadas)
        self.assertEqual((items[RAIZ]["cuenta"], items[HIJO]["cuenta"], items[HIJO]["padre"], items[HIJO]["padre_origen"]),
                         ("delegate", "delegate", RAIZ, "env"))
        self.assertEqual((items[RAIZ]["s"].vivo, items[HIJO2]["s"].vivo), (True, False))
        self.assertIsNone(m.Foto.actual)  # la foto es de un refresco: el siguiente pide la suya
        log.write_text("")
        panel.recolectar()
        self.assertTrue(1 <= len(log.read_text().splitlines()) <= 2)

    def ps_de_una_forma(self, pedido, salida):
        """Un `ps` en el PATH que solo contesta a una forma de pedirlo (las demás no imprimen nada)."""
        carpeta = self.tmp / "ps-una-forma"
        carpeta.mkdir(exist_ok=True)
        (carpeta / "salida.txt").write_text(salida)
        (carpeta / "ps").write_text(f'#!/bin/sh\ncase "$*" in\n  \'{pedido}\') cat \'{carpeta}/salida.txt\';;\nesac\n')
        (carpeta / "ps").chmod(0o755)
        os.environ["PATH"] = f"{carpeta}:{os.environ['PATH']}"  # Base devuelve el PATH al terminar

    def test_si_la_foto_del_refresco_viene_vacia_en_curso_y_procesos_con_entorno_preguntan_a_ps(self):
        for pedido, leer, lectura in (("-axo args", self._en_curso, f"claude -p x --resume {RAIZ}\n"),
                                      ("-axEww -o args=", self._entorno, f"claude -p x --resume {RAIZ} HOME=/h\n")):
            with self.subTest(pedido):
                self.ps_de_una_forma(pedido, lectura)
                with m.Foto():  # la foto pide `-axww …` y `-axEww -o pid=,args=`: este ps no las conoce, así que viene vacía
                    self.assertEqual(leer().strip(), lectura.strip())

    def test_el_valor_de_una_variable_de_nombre_raro_tras_claude_config_dir_no_se_retiene(self):
        token = f"npm_config_//reg.example/:_authToken={self.CENTINELA}"  # no es un identificador: el corte por «NOMBRE=» no la ve
        self.ps_falso([(5001, 1, f"claude -p tarea --session-id {RAIZ}",
                        f"HOME={self.home} CLAUDE_CONFIG_DIR={self.s_dir} {token} PATH=/bin")])
        m.en_curso, m.procesos_con_entorno, m.procesos_vivos = self._en_curso, self._entorno, self._vivos
        s = self.seguir(RAIZ, [user("x")])
        ident = m.Identidad(m.en_curso(), m.setup()["cuentas"], [])
        cuenta = ident.de(RAIZ, s)
        self.assertNotIn(self.CENTINELA, repr(vars(ident)))
        self.assertEqual(cuenta, "delegate")  # la cuenta se resuelve igual

    def de_proceso(self, sid, args, env=None, home=None):
        """La cuenta que sale de un claude vivo con esa línea de comandos y ese entorno (None: el entorno no se ve)."""
        self.sesion(sid, [user("x")])
        m.en_curso = lambda: args
        m.procesos_con_entorno = lambda: args + (f" HOME={home or self.home} {env}" if env is not None else "")
        return self.cuentas_de()[1][sid]

    def test_el_entorno_se_busca_solo_en_el_entorno_no_en_el_prompt(self):
        args = f"claude -p revisa por qué CLAUDE_CONFIG_DIR={self.s_dir} no carga --session-id {RAIZ} --model opus"
        self.assertEqual(self.de_proceso(RAIZ, args, "PATH=/usr/bin"), "principal")

    def test_un_proceso_que_cita_el_id_en_su_prompt_no_es_de_esa_sesion(self):
        args = f"claude -p mira por qué se colgó claude --resume {RAIZ} y dime --session-id {HIJO}"
        self.assertEqual(self.de_proceso(RAIZ, args, f"CLAUDE_CONFIG_DIR={self.s_dir}"), "?")

    def test_config_dir_con_barra_final_o_por_un_enlace(self):
        args = f"claude --session-id {RAIZ}"
        enlace = self.home / "enlace"
        enlace.symlink_to(self.s_dir)
        for valor in (f"{self.s_dir}/", str(enlace), str(self.s_dir)):
            self.assertEqual(self.de_proceso(RAIZ, args, f"CLAUDE_CONFIG_DIR={valor} PATH=/usr/bin"), "delegate", valor)

    def test_sin_entorno_visible_no_se_adivina_que_es_la_principal(self):
        self.assertEqual(self.de_proceso(RAIZ, f"claude --session-id {RAIZ}", None), "?")
        self.sesion(HIJO, [user("x")])  # un entorno que no trae ni HOME está cortado: tampoco dice nada
        args = f"claude --session-id {HIJO}"
        m.en_curso, m.procesos_con_entorno = (lambda: args), (lambda: args + " PATH=/usr/bin")
        self.assertEqual(self.cuentas_de()[1][HIJO], "?")

    def test_dos_archivos_con_el_mismo_id_gana_el_del_proceso_vivo_y_despues_el_mas_nuevo(self):
        self.sesion(RAIZ, [user("x")])
        muerto = pid_muerto()
        for vivo_en, otro in ((self.p_dir, self.s_dir), (self.s_dir, self.p_dir)):  # gane quien gane no es el orden de la lista
            escribir_sesion_real(vivo_en / "sessions" / f"{os.getpid()}.json", RAIZ, os.getpid())
            escribir_sesion_real(otro / "sessions" / f"{muerto}.json", RAIZ, muerto, updatedAt=1_786_999_999_999)
            esperado = "principal" if vivo_en == self.p_dir else "delegate"
            self.assertEqual(self.cuentas_de()[1], {RAIZ: esperado}, vivo_en.name)
            shutil.rmtree(self.p_dir / "sessions")
            shutil.rmtree(self.s_dir / "sessions")
        for dueña, otra, esperado in ((self.p_dir, self.s_dir, "principal"), (self.s_dir, self.p_dir, "delegate")):
            otro_muerto = pid_muerto()
            escribir_sesion_real(dueña / "sessions" / f"{muerto}.json", RAIZ, muerto, updatedAt=1_786_000_300_000)
            escribir_sesion_real(otra / "sessions" / f"{otro_muerto}.json", RAIZ, otro_muerto, updatedAt=1_786_000_100_000)
            self.assertEqual(self.cuentas_de()[1], {RAIZ: esperado}, "el más nuevo")
            shutil.rmtree(self.p_dir / "sessions")
            shutil.rmtree(self.s_dir / "sessions")


def error_final(tipo="rate_limit", texto_="You've hit your session limit"):
    return {"type": "assistant", "isApiErrorMessage": True, "error": tipo,
            "message": {"model": "<synthetic>", "stop_reason": "stop_sequence", "content": [{"type": "text", "text": texto_}]}}


class ErrorDeApiFinal(Base):
    """4.6: el error con el que termina un turno (isApiErrorMessage) no es «terminado» ni «espera tu input»."""

    def test_en_atencion_15_minutos_y_despues_quieto(self):
        for entry in ("cli", "sdk-cli"):
            for edad_s, grupo in ((0, 0), (880, 0), (920, 4)):
                s = self.seguir("s1", [user("x", entry=entry), error_final()], edad_s)
                self.assertEqual(self.estado(s)[:2], ("error de API", grupo), (entry, edad_s))

    def test_lo_que_le_sigue_no_lo_tapa_pero_el_trabajo_si(self):
        cierre = {"type": "system", "subtype": "turn_duration"}
        casos = {"fin de turno": ([cierre], "error de API"), "pedido nuevo": ([user("otra vez")], "pensando"),
                 "aviso que despierta": ([user("<task-notification><task-id>b1</task-id></task-notification>")], "pensando"),
                 "vuelve a escribir": ([texto("ya", stop=None)], "pensando"),
                 "herramienta": ([tool("t9", "Read")], "ejecutando Read")}
        for caso, (despues, esperado) in casos.items():
            s = self.seguir("s1", [user("x"), error_final()] + despues)
            self.assertEqual(self.estado(s)[0], esperado, caso)

    def test_avisa_y_no_deja_herramientas_colgando(self):
        self.sesion("s1", [user("x"), tool("t1", "Read"), error_final()])
        p = m.Panel(30)
        p.recolectar()
        self.assertEqual((p.items[0]["est"], p.items[0]["s"].pendientes), ("error de API", {}))
        self.assertIn("s1:error de API", p.eventos_aviso())


class Maquina(ConCuentas):
    """HOME, config.toml, PATH y carpetas de proyectos de mentira, todo en disco."""

    def setUp(self):
        super().setUp()
        m.PROJECTS = m.RUNS = None  # se descubren desde las cuentas
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        antes = os.environ["PATH"]
        self.addCleanup(os.environ.__setitem__, "PATH", antes)
        os.environ["PATH"] = f"{self.bin}:/bin:/usr/bin"
        for nombre in ("claude", "claudedelegate"):
            self.programa(nombre)
        (self.p_dir / "projects").mkdir()
        (self.s_dir / "projects").symlink_to(self.p_dir / "projects")
        self.proj = self.p_dir / "projects" / "-r-repo"
        self.proj.mkdir()
        self.runs = self.s_dir / "runs"
        self.runs.mkdir()

    def programa(self, nombre, cuerpo="exit 0"):
        f = self.bin / nombre
        f.write_text("#!/bin/sh\n" + cuerpo + "\n")
        f.chmod(0o755)

    def config(self, texto_):
        m.CONFIG.write_text(texto_)

    def tres(self, **extra):
        """Una tercera cuenta con su ejecutable."""
        self.programa("claudetrabajo")
        return self.cuenta(".claudetrabajo", "uuid-trabajo", **extra)

    def nombres(self):
        return [c_["nombre"] for c_ in m.setup()["cuentas"]]


class EstadoSegunProceso(Maquina):
    """Una sesión con proceso vivo dice su estado en <config>/sessions/<pid>.json (status, waitingFor): eso manda. Solo
    waiting te necesita; idle queda en reposo y shell trabaja. Sin archivo vivo vale la heurística de siempre."""
    LISTO = [user("haz X"), tool("t1", "Read"), resultado("t1"), texto("listo")]
    PREGUNTANDO = [user("haz X"), tool("t1", "Read"), resultado("t1"), texto("Encontré dos opciones.\n¿Cuál prefieres?")]
    COMANDO_LARGO = [{"type": "permission-mode", "permissionMode": "default"}, user("haz X"),
                     tool("t1", "Bash", {"command": "make build"})]  # sin resultado hace > 60 s: parece un permiso

    def vivo(self):
        """El pid de un proceso de verdad que ps ve como un claude; nombra el archivo de sesión."""
        proceso = subprocess.Popen(["claude", "-c", "read x"], executable="/bin/sh", stdin=subprocess.PIPE)
        self.addCleanup(lambda: (proceso.stdin.close(), proceso.wait(timeout=10)))
        return proceso.pid

    def ajeno(self):
        """El pid de un proceso de verdad que no es claude (un pid reciclado)."""
        proceso = subprocess.Popen(["sleep", "60"])
        self.addCleanup(lambda: (proceso.kill(), proceso.wait(timeout=10)))
        return proceso.pid

    def con_archivo(self, sid, status, entradas, edad_s=10, pid=None, **extra):
        self.sesion(sid, entradas, edad_s=edad_s)
        pid = pid or self.vivo()
        escribir_sesion_real(self.p_dir / "sessions" / f"{pid}.json", sid, pid, status=status, **extra)
        return pid

    def item(self, sid="s1"):
        p = m.Panel(30)
        p.recolectar()
        return p, p._por_sid[sid]

    def test_un_comando_largo_con_proceso_vivo_sigue_sumando_trabajo_y_sin_proceso_se_acota(self):
        ahora = time.time()
        largo = [user("haz X", ts=iso(ahora - 1600)), en(tool("t1", "Bash", {"command": "make build"}), iso(ahora - 1500))]
        self.con_archivo("s1", "busy", largo, edad_s=1500)
        self.sesion("s2", largo, edad_s=1500)  # sin archivo de proceso: cerrada
        p, vivo = self.item("s1")
        self.assertAlmostEqual(vivo["s"].tiempos(ahora)[0], 1600, delta=5)  # nada lo corta mientras su proceso viva
        self.assertAlmostEqual(p._por_sid["s2"]["s"].tiempos(ahora)[0], 100 + m.STALL_S, delta=5)

    def test_waiting_con_permission_prompt_te_necesita_y_va_a_la_bandeja_y_a_los_avisos(self):
        self.con_archivo("s1", "waiting", [user("haz X"), tool("t1", "Bash", {"command": "rm x"})], waitingFor="permission prompt")
        p, it = self.item()
        self.assertEqual((it["est"], it["grupo"]), ("te necesita · permission prompt", 0))
        self.assertEqual([e["sid"] for e in p.bandeja()], ["s1"])
        self.assertTrue(p.eventos_aviso()["s1:te necesita"][1])  # con sonido

    def test_waiting_sin_waitingfor_dice_input(self):
        self.con_archivo("s1", "waiting", self.LISTO)
        self.assertEqual(self.item()[1]["est"], "te necesita · input")

    def test_waiting_en_una_pregunta_o_un_plan_sigue_diciendo_cual_es(self):
        casos = {"te pregunta": tool("q1", "AskUserQuestion", {"questions": [{"question": "¿Despliego?"}]}),
                 "plan: espera OK": tool("q1", "ExitPlanMode", {"plan": "1. cambiar X"})}
        for esperado, pendiente in casos.items():
            with self.subTest(esperado):
                self.con_archivo("s1", "waiting", [user("haz X"), pendiente], waitingFor="dialog open")
                p, it = self.item()
                self.assertEqual((it["est"], it["grupo"]), (esperado, 0))
                self.assertEqual([e["sid"] for e in p.bandeja()], ["s1"])

    def test_idle_queda_en_reposo_fuera_de_la_bandeja_y_sin_aviso(self):
        self.con_archivo("s1", "idle", self.LISTO)
        p, it = self.item()
        self.assertEqual((it["est"], it["grupo"], m.estado_visual(it, time.time())), ("en reposo", 4, "quieta"))
        self.assertEqual(p.bandeja(), [])
        self.assertEqual([k for k in p.eventos_aviso() if k.startswith("s1:")], [])

    def test_idle_cuya_ultima_frase_es_una_pregunta_espera_tu_input_pero_tampoco_va_a_la_bandeja(self):
        self.con_archivo("s1", "idle", self.PREGUNTANDO)
        p, it = self.item()
        self.assertEqual((it["est"], it["grupo"]), ("espera tu input", 2))
        self.assertEqual(p.bandeja(), [])
        self.assertEqual([k for k in p.eventos_aviso() if k.startswith("s1:")], [])

    def test_shell_trabaja_aunque_el_comando_lleve_mas_de_un_minuto(self):
        self.con_archivo("s1", "shell", self.COMANDO_LARGO, edad_s=120)
        p, it = self.item()
        self.assertEqual((it["est"], it["grupo"]), ("ejecutando Bash", 1))
        self.assertEqual(p.bandeja(), [])
        self.assertEqual([k for k in p.eventos_aviso() if k.startswith("s1:")], [])

    def test_shell_con_el_turno_cerrado_es_un_reposo_con_shells_en_segundo_plano(self):
        self.con_archivo("s1", "shell", self.LISTO)
        p, it = self.item()
        self.assertEqual((it["est"], it["grupo"]), ("en reposo · shell en 2º plano", 4))
        self.assertEqual(p.bandeja(), [])
        self.addCleanup(setattr, m, "IDIOMA", None)
        m.IDIOMA = "en"
        self.assertEqual(m.est_ui("en reposo · shell en 2º plano"), "idle · shell in background")

    def test_shell_con_el_turno_cerrado_en_una_pregunta_sigue_esperando_tu_input(self):
        self.con_archivo("s1", "shell", self.PREGUNTANDO)
        p, it = self.item()
        self.assertEqual((it["est"], it["grupo"], p.bandeja()), ("espera tu input", 2, []))

    def test_busy_trabaja_y_un_comando_largo_no_se_toma_por_permiso(self):
        self.con_archivo("s1", "busy", self.COMANDO_LARGO, edad_s=120)
        p, it = self.item()
        self.assertEqual((it["est"], it["grupo"]), ("ejecutando Bash", 1))
        self.assertEqual(p.bandeja(), [])

    def test_busy_con_el_turno_ya_cerrado_en_el_transcript_sigue_trabajando(self):
        self.con_archivo("s1", "busy", self.LISTO)
        p, it = self.item()
        self.assertEqual((it["est"], it["grupo"]), ("pensando", 1))
        self.assertEqual(p.bandeja(), [])

    def test_idle_con_un_comando_largo_pendiente_en_el_transcript_ya_no_pide_permiso(self):
        self.con_archivo("s1", "idle", self.COMANDO_LARGO, edad_s=400)  # tampoco está colgado: terminó
        p, it = self.item()
        self.assertEqual((it["est"], it["grupo"], it["alarmas"]), ("en reposo", 4, []))
        self.assertEqual(p.bandeja(), [])

    def test_un_status_desconocido_se_ignora_y_vale_el_aviso_del_hook(self):
        self.con_archivo("s1", "starting", self.LISTO)
        (self.tmp / "estado").mkdir(exist_ok=True)
        (self.tmp / "estado" / "eventos.jsonl").write_text(json.dumps(
            {"ts": time.time(), "sid": "s1", "evento": "Notification", "tipo": "permission_prompt"}) + "\n")
        self.assertEqual(self.item()[1]["est"], "te necesita · permission prompt")

    def test_con_dos_archivos_vivos_de_la_misma_sesion_manda_el_mas_nuevo(self):
        self.con_archivo("s1", "waiting", self.LISTO, waitingFor="permission prompt", updatedAt=1_786_000_100_000)
        pid = self.vivo()
        escribir_sesion_real(self.s_dir / "sessions" / f"{pid}.json", "s1", pid, status="idle", updatedAt=1_786_000_200_000)
        self.assertEqual(self.item()[1]["est"], "en reposo")

    def test_un_archivo_sin_pid_usa_el_del_nombre_del_archivo(self):
        self.sesion("s1", self.LISTO, edad_s=10)
        pid = self.vivo()
        datos = datos_sesion_real("s1", pid, status="waiting", waitingFor="permission prompt")
        del datos["pid"]
        (self.p_dir / "sessions").mkdir(exist_ok=True)
        (self.p_dir / "sessions" / f"{pid}.json").write_text(json.dumps(datos))
        self.assertEqual(self.item()[1]["est"], "te necesita · permission prompt")

    def test_sin_archivo_un_comando_largo_sigue_pareciendo_permiso(self):
        self.sesion("s1", self.COMANDO_LARGO, edad_s=120)
        p, it = self.item()
        self.assertEqual((it["est"], it["grupo"]), ("ejecutando Bash (¿permiso?)", 0))
        self.assertEqual([e["sid"] for e in p.bandeja()], ["s1"])

    def test_sin_archivo_el_ultimo_mensaje_cualquiera_es_reposo_y_una_pregunta_real_espera_tu_input(self):
        for entradas, esperado in ((self.LISTO, ("en reposo", 4)), (self.PREGUNTANDO, ("espera tu input", 2))):
            with self.subTest(esperado):
                self.sesion("s1", entradas, edad_s=10)
                p, it = self.item()
                self.assertEqual((it["est"], it["grupo"]), esperado)
                self.assertEqual(p.bandeja(), [])

    def test_un_archivo_de_proceso_muerto_no_cuenta_como_archivo(self):
        self.con_archivo("s1", "waiting", self.LISTO, pid=pid_muerto(), waitingFor="permission prompt")
        p, it = self.item()
        self.assertEqual((it["est"], it["grupo"]), ("en reposo", 4))
        self.assertEqual(p.bandeja(), [])

    def aviso_del_hook(self, hace_s):
        (self.tmp / "estado").mkdir(exist_ok=True)
        (self.tmp / "estado" / "eventos.jsonl").write_text(json.dumps(
            {"ts": time.time() - hace_s, "sid": "s1", "evento": "Notification", "tipo": "permission_prompt"}) + "\n")

    def test_el_archivo_mas_nuevo_que_el_aviso_de_permiso_del_hook_manda(self):
        self.con_archivo("s1", "idle", self.LISTO, edad_s=200)
        self.aviso_del_hook(hace_s=60)
        p, it = self.item()
        self.assertEqual((it["est"], p.bandeja()), ("en reposo", []))

    def test_un_aviso_del_hook_mas_nuevo_que_el_archivo_manda_sobre_el_archivo(self):
        self.con_archivo("s1", "idle", self.LISTO, edad_s=200, statusUpdatedAt=int((time.time() - 120) * 1000))
        self.aviso_del_hook(hace_s=60)
        p, it = self.item()
        self.assertEqual(it["est"], "te necesita · permission prompt")
        self.assertEqual([e["sid"] for e in p.bandeja()], ["s1"])

    def test_una_lectura_del_agent_view_en_waiting_mas_nueva_que_el_archivo_manda(self):
        self.con_archivo("s1", "idle", self.LISTO, edad_s=200, statusUpdatedAt=int((time.time() - 120) * 1000))
        p = m.Panel(30)
        p.agentes.datos = {"s1": (time.time(), {"status": "waiting", "waitingFor": "permission prompt"})}
        p.recolectar()
        self.assertEqual(p._por_sid["s1"]["est"], "te necesita · permission prompt")

    def test_un_busy_de_hace_horas_con_turnos_cerrados_despues_ya_no_manda(self):
        self.con_archivo("s1", "busy", self.PREGUNTANDO, statusUpdatedAt=int((time.time() - 14 * 3600) * 1000))
        p, it = self.item()
        self.assertEqual((it["est"], it["grupo"]), ("espera tu input", 2))

    def test_un_shell_de_hace_horas_con_el_turno_cerrado_despues_ya_no_manda(self):
        self.con_archivo("s1", "shell", self.LISTO, statusUpdatedAt=int((time.time() - 3600) * 1000))
        self.assertEqual(self.item()[1]["est"], "en reposo")

    def test_un_busy_de_hace_horas_no_esconde_un_permiso_que_avisa_el_hook(self):
        self.con_archivo("s1", "busy", self.COMANDO_LARGO, edad_s=120, statusUpdatedAt=int((time.time() - 14 * 3600) * 1000))
        self.aviso_del_hook(hace_s=0)
        p, it = self.item()
        self.assertEqual(it["est"], "te necesita · permission prompt")
        self.assertEqual([e["sid"] for e in p.bandeja()], ["s1"])

    def test_un_waiting_con_escrituras_posteriores_ya_no_manda(self):
        self.con_archivo("s1", "waiting", self.LISTO, edad_s=10, waitingFor="permission prompt",
                         statusUpdatedAt=int((time.time() - 3600) * 1000))
        p, it = self.item()
        self.assertEqual((it["est"], p.bandeja()), ("en reposo", []))

    def test_un_idle_vencido_sin_otra_evidencia_sigue_valiendo(self):
        self.con_archivo("s1", "idle", self.COMANDO_LARGO, edad_s=120, statusUpdatedAt=int((time.time() - 3600) * 1000))
        self.assertEqual(self.item()[1]["est"], "en reposo")

    def test_el_archivo_idle_con_residuo_detras_del_objeto_se_lee(self):
        self.con_archivo("s1", "idle", self.COMANDO_LARGO, edad_s=120, residuo=True)
        p, it = self.item()
        self.assertEqual((it["est"], p.bandeja()), ("en reposo", []))

    def test_un_archivo_sin_statusupdatedat_se_toma_por_vigente(self):
        self.sesion("s1", self.LISTO, edad_s=10)
        pid = self.vivo()
        datos = datos_sesion_real("s1", pid, status="waiting", waitingFor="permission prompt")
        del datos["statusUpdatedAt"]
        (self.p_dir / "sessions").mkdir(exist_ok=True)
        (self.p_dir / "sessions" / f"{pid}.json").write_text(json.dumps(datos))
        self.assertEqual(self.item()[1]["est"], "te necesita · permission prompt")

    def test_sin_ps_solo_se_sabe_si_el_pid_existe(self):
        muerto = pid_muerto()
        os.environ["PATH"] = str(self.bin)  # sin ps (el de Maquina lo restaura al terminar)
        self.con_archivo("s1", "waiting", self.LISTO, waitingFor="permission prompt")
        self.assertEqual(self.item()[1]["est"], "te necesita · permission prompt")
        self.con_archivo("s2", "waiting", self.LISTO, pid=muerto, waitingFor="permission prompt")
        self.assertEqual(self.item("s2")[1]["est"], "en reposo")

    def test_un_pid_reciclado_que_ya_no_es_claude_no_cuenta_como_archivo(self):
        self.con_archivo("s1", "waiting", self.LISTO, pid=self.ajeno(), waitingFor="permission prompt")
        p, it = self.item()
        self.assertEqual((it["est"], p.bandeja()), ("en reposo", []))

    def test_cuenta_agotada_sale_de_la_bandeja_y_la_linea_de_uso_avisa_una_sola_vez(self):
        avisos = []
        p = m.Panel(30)
        with mock.patch.object(m, "notificar", lambda msg, sonido=False, sid=None: avisos.append(msg)):
            p.recolectar()
            p.avisar()  # arma los agentes
            p.uso.datos = {"principal": m.Uso._leer(Uso.SALIDA.replace("100%", "40%"), time.time())}
            p.avisar()  # arma el uso
            p.uso.datos = {"principal": m.Uso._leer(Uso.SALIDA, time.time())}
            p.avisar()
            p.avisar()
        self.assertEqual(p.bandeja(), [])
        self.assertEqual(len(avisos), 1, avisos)
        self.assertIn("100%", avisos[0])
        self.assertIn("AGOTADA", sin_color(p.pantalla(170, 50)[1]))

    def test_la_cuenta_agotada_no_cuenta_en_te_necesitan(self):
        self.con_archivo("s1", "waiting", self.LISTO, waitingFor="permission prompt")
        p = m.Panel(30)
        p.uso.datos = {"principal": m.Uso._leer(Uso.SALIDA, time.time())}
        p.recolectar()
        self.assertEqual([e["sid"] for e in p.bandeja()], ["s1"])
        self.assertIn("TE NECESITAN (1)", sin_color("\n".join(p.pantalla(170, 50))))

    def test_una_y_json_muestran_los_mismos_estados(self):
        self.con_archivo("s1", "waiting", [user("haz X"), tool("t1", "Bash", {"command": "rm x"})], waitingFor="permission prompt")
        self.con_archivo("s2", "idle", self.LISTO)
        self.con_archivo("s3", "shell", self.COMANDO_LARGO, edad_s=120)
        self.programa("ps", 'if [ "$1" = "-ww" ]; then exec /bin/ps "$@"; fi')  # ni los claude de esta máquina; solo el -p de un pid
        for sid, titulo in (("s1", "Pide permiso"), ("s2", "Reposa"), ("s3", "Corre un build")):
            with (self.proj / f"{sid}.jsonl").open("a") as f:
                f.write(json.dumps({"type": "ai-title", "aiTitle": titulo}) + "\n")
        env = {"HOME": str(self.home), "PATH": f"{self.bin}:/usr/bin:/bin", "LANG": "es_CL.UTF-8",
               "ARBOL_PROJECTS": str(self.proj.parent), "ARBOL_RUNS": str(self.runs)}
        corre = lambda *args: subprocess.run([sys.executable, "-I", SCRIPT, *args], capture_output=True, text=True, env=env, timeout=60)
        js = {s["id"]: (s["estado"], s["grupo"]) for s in json.loads(corre("--json").stdout)["sesiones"]}
        self.assertEqual(js, {"s1": ("te necesita · permission prompt", 0), "s2": ("en reposo", 4), "s3": ("ejecutando Bash", 1)})
        una = sin_color(corre("--una", "--sin-uso").stdout)
        self.assertIn("TE NECESITAN (1)", una)
        self.assertIn("1  s1 Pide permiso · te necesita · permission prompt", una)
        self.assertIn("· en reposo · hace", una)
        self.assertIn("ejecutando Bash · hace", una)
        self.assertNotIn("¿permiso?", una)

    def test_en_ingles_el_reposo_se_llama_idle(self):
        self.con_archivo("s1", "idle", self.LISTO)
        self.addCleanup(setattr, m, "IDIOMA", None)
        for idioma, esperado in (("en", "idle"), ("es", "en reposo")):
            with self.subTest(idioma):
                self.config(f'idioma = "{idioma}"\n')
                self.assertIn(f"· {esperado} · ", sin_color("\n".join(self.item()[0].pantalla(170, 50))))
                self.assertEqual(m.est_ui("en reposo"), esperado)


class CuentasYConfig(Maquina):
    """5.1: modelo de cuenta, config.toml, autodetección y varias carpetas sin duplicados."""

    def test_autodeteccion_sin_config(self):
        self.tres()
        (self.home / ".claude-server-commander").mkdir()
        self.cuenta(".claude-sin-ejecutable", "uuid-x")
        self.assertEqual(self.nombres(), ["principal", "sin-ejecutable", "delegate", "trabajo"])
        comandos = {c_["nombre"]: c_["comando"] for c_ in m.setup()["cuentas"]}
        self.assertEqual(comandos, {"principal": ["claude"], "delegate": ["claudedelegate"], "trabajo": ["claudetrabajo"],
                                    "sin-ejecutable": None})

    def test_la_config_dir_de_un_claude_vivo_suma_su_cuenta(self):
        aparte = self.tmp / "otra carpeta"
        aparte.mkdir()
        (aparte / ".claude.json").write_text(json.dumps({"oauthAccount": {"accountUuid": "uuid-aparte"}}))
        m.procesos_con_entorno = lambda: f"claude -p x HOME=/h CLAUDE_CONFIG_DIR={aparte} TERM=x\n"
        self.assertEqual(self.nombres(), ["principal", "delegate", "otra carpeta"])

    def test_config_con_alias_color_y_comando(self):
        self.config('[[cuenta]]\nnombre = "principal"\nalias = "oficina"\nconfig_dir = "~/.claude"\ncolor = "naranja"\n'
                    f'[[cuenta]]\nconfig_dir = "{self.s_dir}"\ncomando = ["claude", "--otro"]\n')
        a, b = m.setup()["cuentas"]
        self.assertEqual((a["nombre"], a["comando"], a["color"], a["letra"]), ("oficina", ["claude"], "38;5;208", "O"))
        self.assertEqual((b["nombre"], b["comando"], b["dir"]), ("delegate", ["claude", "--otro"], self.s_dir))
        self.sesion(RAIZ, [dueno(UUID_P), user("x")])
        self.assertEqual(self.cuentas_de()[1], {RAIZ: "oficina"})

    def test_el_correo_solo_se_muestra_si_esta_en_la_config(self):
        self.cuenta(".claude", UUID_P, self.home / ".claude.json", emailAddress="alice@example.com")
        self.sesion(RAIZ, [dueno(UUID_P), user("x")])
        p = self.cuentas_de()[0]
        for vista in ("tarjetas", "cuentas", "carriles"):
            p.vista = m.VISTAS.index(vista)
            self.assertNotIn("example.com", sin_color("\n".join(p.pantalla(170, 80))), vista)
        self.config('[[cuenta]]\nalias = "alice@example.com"\nconfig_dir = "~/.claude"\n')
        self.assertEqual(self.cuentas_de()[1], {RAIZ: "alice@example.com"})

    def test_config_ilegible_no_tumba_nada(self):
        self.config("[[cuenta]\nroto")
        self.assertEqual(self.nombres(), ["principal", "delegate"])
        self.assertIn("config", m.setup()["error"])

    @unittest.skipIf(os.geteuid() == 0, "root lee cualquier archivo: sin permisos que negar")
    def test_una_config_que_existe_pero_no_se_puede_leer_falla_cerrada_igual_que_una_rota(self):
        self.config("[acciones]\nactivas = true\n")
        m.CONFIG.chmod(0)
        conf = m.setup()
        self.assertEqual(conf["acciones"], False)
        self.assertRegex(conf["error"], r"(?s)No pude leer la config.*acciones.*apagadas")
        self.assertEqual(self.nombres(), ["principal", "delegate"])  # lo demás sigue con la autodetección

    def test_si_la_carpeta_de_la_config_es_un_archivo_no_hay_config_y_las_acciones_siguen_encendidas(self):
        (self.tmp / "archivo").write_text("x")
        m.CONFIG = self.tmp / "archivo" / "config.toml"
        conf = m.setup()
        self.assertEqual((conf["acciones"], conf["error"]), (True, ""))

    def test_sin_archivo_de_config_las_acciones_siguen_encendidas(self):
        self.assertFalse(m.CONFIG.exists())
        conf = m.setup()
        self.assertEqual((conf["acciones"], conf["error"]), (True, ""))

    def test_sin_tomllib_la_config_va_en_json(self):
        self.addCleanup(setattr, m, "tomllib", m.tomllib)
        m.tomllib = None
        m.CONFIG.with_suffix(".json").write_text(json.dumps({"cuenta": [{"config_dir": "~/.claude", "alias": "en-json"}]}))
        self.assertEqual(self.nombres(), ["en-json"])

    def test_proyectos_compartidos_se_leen_una_vez(self):
        self.sesion(RAIZ, [user("x")])
        self.assertEqual([it["sid"] for it in m.Panel(30).recolectar()], [RAIZ])
        self.assertEqual(self.cuentas_de()[1], {RAIZ: "?"})  # la carpeta es de dos cuentas: no dice nada

    def test_proyectos_propios_se_ven_y_dicen_de_que_cuenta_son(self):
        (self.s_dir / "projects").unlink()
        otra = self.s_dir / "projects" / "-r-otro"
        otra.mkdir(parents=True)
        self.sesion(RAIZ, [user("x")])
        (otra / f"{HIJO}.jsonl").write_text(json.dumps(user("y")) + "\n")
        self.assertEqual(self.cuentas_de()[1], {RAIZ: "principal?", HIJO: "delegate?"})

    def test_dos_registros_de_delegacion_forman_familias(self):
        otro = self.p_dir / "runs"
        otro.mkdir()
        nieto = HIJO.replace("b", "d")
        for sid in (RAIZ, HIJO, HIJO2, nieto):
            self.sesion(sid, [user("x", entry="sdk-cli")])
        (self.runs / "padres.tsv").write_text(f"{hace(100)}\t{RAIZ}\t{HIJO}\timplementar\t/r\n")
        (otro / "padres.tsv").write_text(f"{hace(100)}\t{RAIZ}\t{HIJO2}\tchecker\t/r\n")
        (otro / f"{HIJO2}.jsonl").write_text(json.dumps({"structured_output": {"estado": "bloqueado"}}) + "\n")
        (self.runs / f"{HIJO}.jsonl").write_text(json.dumps({"structured_output": {"estado": "pregunta"}}) + "\n")
        its = {it["sid"]: it for it in m.Panel(30).recolectar()}
        self.assertEqual((its[HIJO]["padre"], its[HIJO2]["padre"], its[HIJO2]["est"]), (RAIZ, RAIZ, "bloqueado"))
        self.assertEqual(its[HIJO]["est"], "pregunta")  # cada uno en su registro
        arbol = m.render(24)[0]
        self.assertIn("checker", arbol)
        self.assertIn("implementar", arbol)

    def test_un_login_nuevo_no_deja_sin_cuenta_las_sesiones_viejas(self):
        self.sesion(RAIZ, [dueno(UUID_S), user("x")])
        self.assertEqual(self.cuentas_de()[1], {RAIZ: "delegate"})
        self.cuenta(".claudedelegate", "uuid-nuevo")
        self.sesion(HIJO, [dueno("uuid-nuevo"), user("x")])
        self.assertEqual(self.cuentas_de()[1], {RAIZ: "delegate", HIJO: "delegate"})

    def test_estado_guardado_con_el_tipo_equivocado_no_tumba_el_panel(self):
        ahora = time.time()
        buena = {"ts": ahora - 30, "limites": [["semana", 40, "x"]], "extra": ""}
        malos = {"cuentas.json": ["[]", '"hola"', '{"u9": ["x"]}', '{"u9": 5}'],
                 "uso.json": [json.dumps({"principal": 5, "delegate": buena}),
                              json.dumps({"ts": ahora, "limites": [["semana", 40, "x"]]}),  # el formato de una sola cuenta
                              json.dumps({"principal": {"limites": [["semana", 50, "x"]]}, "delegate": buena}),
                              json.dumps({"principal": {"ts": str(ahora), "limites": [["semana", 50, "x"]]}, "delegate": buena}),
                              json.dumps({"principal": {"ts": ahora, "limites": [["semana", 50]]}, "delegate": buena}),
                              json.dumps({"principal": {"ts": ahora, "limites": [["semana", "50", "x"]]}, "delegate": buena}),
                              json.dumps({"principal": {"ts": ahora, "limites": "no"}, "delegate": buena})]}
        for archivo, contenidos in malos.items():
            for contenido in contenidos:
                with self.subTest(archivo=archivo, contenido=contenido[:60]):
                    m.ESTADO.mkdir(parents=True, exist_ok=True)
                    (m.ESTADO / archivo).write_text(contenido)
                    p = m.Panel(30)
                    p.uso.cargar()
                    p.recolectar()
                    p.avisar()
                    self.assertTrue(p.pantalla(120, 40))
                    if '"delegate"' in contenido:  # lo bueno que venía al lado se conserva
                        self.assertEqual({n: d["limites"] for n, d in p.uso.datos.items()}, {"delegate": [("semana", 40, "x")]})

    def test_config_con_el_tipo_equivocado_cae_a_la_autodeteccion_con_mensaje(self):
        base = '[[cuenta]]\nconfig_dir = "~/.claude"\n'
        casos = {"color lista": base + 'color = ["azul"]\n', "comando número": base + "comando = 5\n",
                 "comando con un número": base + 'comando = ["claude", 3]\n', "comilla sin cerrar": base + "comando = \"claude 'x\"\n",
                 "cada_s texto": base + '[uso]\ncada_s = "300"\n', "registro número": base + "[delegador]\nregistro = 5\n",
                 "responder texto": base + '[delegador]\nresponder = "delegate reply"\n', "nombre número": base + "nombre = 7\n",
                 "cola número": base + "[memoria]\ncola = 5\n", "sin config_dir": '[[cuenta]]\nnombre = "x"\n'}
        for caso, texto_ in casos.items():
            with self.subTest(caso):
                self.config(texto_)
                conf = m.setup()
                self.assertIn("No pude leer la config", conf["error"])
                self.assertEqual([c_["nombre"] for c_ in conf["cuentas"]], ["principal", "delegate"])
                self.assertIn("No pude leer la config", m.Panel(30).aviso)

    def test_config_con_error_guardada_con_el_panel_abierto_no_lo_cierra(self):
        p = m.Panel(30)
        self.assertEqual(p.aviso, "")
        self.config('[[cuenta]]\nconfig_dir = "~/.claude"\ncolor = ["azul"]\n')
        p.setup["ts"] = 0
        p.recolectar()
        self.assertIn("No pude leer la config", p.aviso)
        with mock.patch.object(m, "setup", side_effect=RuntimeError("algo no previsto")):
            p.setup["ts"] = 0
            p.recolectar()
        self.assertEqual([c_["nombre"] for c_ in p.setup["cuentas"]], ["principal", "delegate"])

    def test_mas_de_36_cuentas_no_se_quedan_sin_letra(self):
        self.config("".join(f'[[cuenta]]\nconfig_dir = "~/c{i}"\nnombre = "c{i}"\n' for i in range(40)))
        self.assertEqual(len(m.setup()["cuentas"]), 40)

    def test_nombres_repetidos_se_distinguen(self):
        self.config(f'[[cuenta]]\nalias = "x"\nconfig_dir = "~/.claude"\n[[cuenta]]\nalias = "x"\nconfig_dir = "{self.s_dir}"\n')
        self.assertEqual(self.nombres(), ["x", "x-2"])

    def test_un_nombre_que_termina_en_signo_de_pregunta_no_se_confunde_con_una_cuenta_inferida(self):
        for nombre, esperado in (("yo?", "yo"), ("?", "principal")):
            self.config(f'[[cuenta]]\nnombre = "{nombre}"\nconfig_dir = "~/.claude"\n')
            self.assertEqual(self.nombres(), [esperado])

    def test_comando_con_argumentos_se_separa(self):
        self.config('[[cuenta]]\nconfig_dir = "~/.claude"\ncomando = "claude --otro -x"\n')
        self.assertEqual(m.setup()["cuentas"][0]["comando"], ["claude", "--otro", "-x"])

    def test_el_registro_de_delegacion_puede_estar_fuera_de_las_cuentas(self):
        otro = self.tmp / "otro-registro"
        otro.mkdir()
        (otro / "padres.tsv").write_text(f"{hace(100)}\t{RAIZ}\t{HIJO}\timplementar\t/r\n")
        self.assertEqual((m.setup()["delegador"], m.filas_registro()), (False, []))
        self.config(f'[delegador]\nregistro = "{otro}"\n')
        conf = m.setup()
        self.assertEqual((conf["delegador"], m.registros(), [f[2] for f in m.filas_registro()]), (True, [otro], [HIJO]))

    def test_el_error_de_la_config_se_ve_en_el_panel_desde_que_abre(self):
        self.config("[[cuenta]\nroto")
        self.assertIn("config", m.Panel(30).aviso)

    def test_maquinas_de_la_config_con_sus_valores_por_defecto(self):
        self.assertEqual(m.setup()["maquinas"], [])
        self.config('[[maquina]]\nssh = "user@srv.example"\n[[maquina]]\nnombre = "nas"\nssh = "root@nas.example"\ncada_s = 10\n'
                    '[[maquina]]\nssh = "solo-host"\ncada_s = 0.5\n')
        conf = m.setup()
        self.assertEqual(conf["error"], "")
        self.assertEqual(conf["maquinas"], [{"nombre": "srv.example", "ssh": "user@srv.example", "cada_s": 30},
                                            {"nombre": "nas", "ssh": "root@nas.example", "cada_s": 10},
                                            {"nombre": "solo-host", "ssh": "solo-host", "cada_s": 0.5}])

    def test_maquina_con_el_tipo_equivocado_se_ignora_sola_y_la_config_sigue(self):
        cuenta = '[[cuenta]]\nconfig_dir = "~/.claude"\nalias = "mia"\n'
        buena = '[[maquina]]\nnombre = "ok"\nssh = "user@ok.example"\n'
        base = '[[maquina]]\nssh = "user@srv.example"\n'
        casos = {"ssh número": '[[maquina]]\nssh = 5\n', "sin ssh": '[[maquina]]\nnombre = "x"\n', "ssh vacío": '[[maquina]]\nssh = " "\n',
                 "nombre número": base + "nombre = 7\n", "cada_s texto": base + 'cada_s = "30"\n', "cada_s cero": base + "cada_s = 0\n",
                 "cada_s negativo": base + "cada_s = -5\n", "cada_s booleano": base + "cada_s = true\n"}
        for caso, texto_ in casos.items():
            with self.subTest(caso):
                self.config(cuenta + buena + texto_)
                conf = m.setup()
                self.assertEqual(conf["error"], "")
                self.assertEqual([c_["nombre"] for c_ in conf["cuentas"]], ["mia"])  # la cuenta sigue activa
                self.assertEqual([x["nombre"] for x in conf["maquinas"]], ["ok"])  # la buena también
                (aviso,) = conf["avisos"]
                self.assertIn("[[maquina]]", aviso)
                self.assertIn("ignoro", aviso)
                self.assertIn("[[maquina]]", m.Panel(30).aviso)
        self.config(cuenta + buena + base + 'nombre = "ok"\n')  # repetido: se queda la primera
        conf = m.setup()
        self.assertEqual(([x["ssh"] for x in conf["maquinas"]], len(conf["avisos"])), (["user@ok.example"], 1))
        for texto_ in ("maquina = 5\n", 'maquina = ["srv"]\n', '[maquina]\nssh = "user@x"\n'):  # no es una lista de tablas
            self.config(texto_ + cuenta)
            conf = m.setup()
            self.assertEqual((conf["error"], conf["maquinas"], len(conf["avisos"])), ("", [], 1), texto_)
            self.assertEqual([c_["nombre"] for c_ in conf["cuentas"]], ["mia"])

    # ── [costo] mostrar ──
    def test_costo_mostrar_solo_acepta_true_o_false(self):
        for valor in ('"no"', "0", "[]"):
            with self.subTest(valor):
                self.config(f"[costo]\nmostrar = {valor}\n")
                self.assertIn("[costo] mostrar", m.setup()["error"])
                self.assertTrue(m.COSTO_MOSTRAR)  # solo un false de verdad lo apaga
        self.config("[costo]\nmostrar = false\n")
        self.assertEqual(m.setup()["error"], "")

    def test_una_y_json_de_otro_proceso_sin_costo_en_dinero(self):
        self.programa("ps", 'if [ "$1" = "-ww" ]; then exec /bin/ps "$@"; fi')  # ni los claude de esta máquina
        self.sesion("s1", [{"type": "ai-title", "aiTitle": "Con gasto"}, {"type": "cost-state", "totalCostUSD": 57.17}, user("x"),
                           con_uso("u1", hace(5), out=900), tool("t1", "Read")])
        (self.home / ".config/jaiv").mkdir(parents=True)
        env = {"HOME": str(self.home), "PATH": f"{self.bin}:/usr/bin:/bin", "LANG": "es_CL.UTF-8",
               "ARBOL_PROJECTS": str(self.proj.parent), "ARBOL_RUNS": str(self.runs)}
        corre = lambda *args: subprocess.run([sys.executable, "-I", SCRIPT, *args], capture_output=True, text=True, env=env, timeout=60).stdout
        invalida = '[costo]\nmostrar = false\n[uso]\ncada_s = "x"\n'  # un error en otra sección no puede devolver los importes
        for config, hay in (("", True), ("[costo]\nmostrar = false\n", False), (invalida, False)):
            with self.subTest(config=config):
                (self.home / ".config/jaiv/config.toml").write_text(config)
                una, js = sin_color(corre("--una", "--sin-uso")), corre("--json")
                (sesion,) = json.loads(js)["sesiones"]
                self.assertIn("Con gasto", una)
                self.assertIn("tok", una)  # los tokens siguen
                self.assertEqual(("$" in una, "API" in una, sesion["costo"]), (hay, hay, 57.17 if hay else None))
                self.assertEqual("57.17" in js, hay)

    def test_con_costo_apagado_el_orden_no_pasa_por_costo(self):
        self.sesion("s1", [user("x"), tool("t1", "Read")])
        for config, hay in (("", True), ("[costo]\nmostrar = false\n", False)):
            with self.subTest(config=config):
                self.config(config)
                p = m.Panel(30)
                p.recolectar()
                self.assertEqual(m.ORDENES[p.orden_i][0], "lanzamiento")  # el de salida
                vistos = []
                for _ in m.ORDENES:
                    m.entrada(p, "o")
                    vistos.append(m.ORDENES[p.orden_i][0])
                self.assertEqual("costo" in vistos, hay, vistos)
                self.assertIn("estado", vistos)

    def test_fuera_de_la_grilla_o_salta_lanzamiento_y_el_primer_toque_se_nota(self):
        self.sesion("s1", [user("x"), tool("t1", "Read")])
        p = m.Panel(30)
        p.recolectar()
        for vista, esperados in (("mapa", ["costo", "contexto", "recientes", "más largas", "estado", "costo"]),
                                 ("tarjetas", ["estado", "costo", "contexto", "recientes", "más largas", "lanzamiento"])):
            with self.subTest(vista):
                p.vista, p.orden_i = m.VISTAS.index(vista), 0
                vistos = []
                for _ in esperados:
                    m.entrada(p, "o")
                    vistos.append(p.orden_activo()[0])
                    self.assertEqual(p.orden_i == 0, vista == "tarjetas" and vistos[-1] == "lanzamiento")  # el de la grilla no se queda puesto fuera de ella
                self.assertEqual(vistos, esperados)

    # ── encabezado de cuentas: marca del proveedor, nombre y plan ──
    def planes(self, principal="Ultra", delegate="Ultra", **oauth):
        """Cada cuenta con su .claude.json de verdad; la principal vive en ~/.claude.json."""
        plan = lambda v: {} if v is None else {"planDisplayName": v}
        self.cuenta(".claude", UUID_P, self.home / ".claude.json", **plan(principal), **oauth)
        self.cuenta(".claudedelegate", UUID_S, **plan(delegate), **oauth)

    def test_el_encabezado_de_cuentas_dice_marca_nombre_y_plan_y_cabe_en_80_columnas(self):
        self.planes()
        p = m.Panel(30)
        esperado = "✻ principal · Claude Ultra   ✻ delegate · Claude Ultra"
        self.assertEqual([sin_color(l) for l in p.lineas_cuentas(80)], [esperado])
        pantalla = [sin_color(l) for l in p.pantalla(80, 40, interactivo=False)]
        self.assertEqual(pantalla[2], esperado)  # justo bajo la línea de uso
        self.assertTrue(all(m.ancho(l) <= 80 for l in pantalla))
        tty, m.TTY = m.TTY, True
        try:
            self.assertIn("\x1b[38;5;173m✻", p.lineas_cuentas(80)[0])  # el naranjo de Claude, como texto
        finally:
            m.TTY = tty

    def test_sin_ningun_plan_legible_no_hay_encabezado_de_cuentas(self):
        self.planes(principal=None, delegate="")
        p = m.Panel(30)
        self.assertEqual(p.lineas_cuentas(120), [])
        p.pantalla(120, 30, interactivo=False)
        self.assertEqual(p._y0, 3)  # las tarjetas siguen empezando bajo las dos líneas de siempre

    def test_el_plan_sale_del_claude_json_de_su_cuenta_y_la_principal_usa_el_de_home(self):
        self.planes(principal="Ultra", delegate="Pro")
        (self.home / ".claude" / ".claude.json").write_text(json.dumps({"oauthAccount": {"planDisplayName": "Señuelo"}}))
        linea = sin_color(m.Panel(30).lineas_cuentas(120)[0])
        self.assertEqual(linea, "✻ principal · Claude Ultra   ✻ delegate · Claude Pro")

    def test_sin_plan_legible_no_se_inventa_ninguno(self):
        for plan in (None, "", "   ", 5, ["Ultra"], "Ul\x1b[31mtra"):
            with self.subTest(plan=plan):
                self.planes(delegate=plan)
                linea = sin_color(m.Panel(30).lineas_cuentas(120)[0])
                self.assertEqual(linea, "✻ principal · Claude Ultra   ✻ delegate")

    def test_el_encabezado_no_muestra_nunca_correo_ni_nombre_real(self):
        privados = ("ana@example.com", "Ana Ejemplo", "Ana E.")
        self.planes(emailAddress=privados[0], fullName=privados[1], displayName=privados[2])
        p = m.Panel(30)
        p.recolectar()
        pantallas = []
        for vista in range(len(m.VISTAS)):
            p.vista = vista
            pantallas.append("\n".join(sin_color(l) for l in p.pantalla(170, 50)))
        texto_ = "\n".join(pantallas)
        self.assertIn("Claude Ultra", texto_)
        for dato in privados:
            self.assertNotIn(dato, texto_)

    def test_con_varias_cuentas_que_no_caben_en_una_linea_va_una_por_linea(self):
        self.planes()
        self.tres(planDisplayName="Ultra")
        p = m.Panel(30)
        unidas = ["✻ principal · Claude Ultra   ✻ delegate · Claude Ultra   ✻ trabajo · Claude Ultra"]
        self.assertEqual([sin_color(l) for l in p.lineas_cuentas(100)], unidas)
        lineas = [sin_color(l) for l in p.lineas_cuentas(80)]
        self.assertEqual(lineas, [f"✻ {n} · Claude Ultra" for n in ("principal", "delegate", "trabajo")])
        self.assertEqual([sin_color(l) for l in p.lineas_cuentas(20)], [m.ajustar(l, 20).rstrip() for l in lineas])
        justo = m.ancho(unidas[0])
        self.assertEqual(len(p.lineas_cuentas(justo)), 1)  # cabe exacta
        self.assertEqual(len(p.lineas_cuentas(justo - 1)), 3)

    def test_las_filas_de_las_tarjetas_siguen_bien_con_las_lineas_de_cuentas(self):
        self.planes()
        self.tres(planDisplayName="Ultra")
        for k in range(3):
            self.sesion(f"{k:08x}-0000-0000-0000-000000000000", [{"type": "ai-title", "aiTitle": f"Tarea {k}"}, user("x"), tool(f"t{k}", "Read")])
        p = m.Panel(30)
        p.recolectar()
        pantalla = [sin_color(l) for l in p.pantalla(80, 40)]
        self.assertTrue(p.rects)
        for x0, x1, y0, y1, i in p.rects:
            self.assertIn("╭", pantalla[y0 - 1])  # la fila 1 es la primera línea
            self.assertIn("╰", pantalla[y1 - 1])

    def test_con_encabezado_de_cuentas_la_bandeja_y_el_pie_siguen_en_su_fila(self):
        q = {"questions": [{"question": "¿Despliego?", "options": [{"label": "Sí"}]}]}
        self.planes()
        self.tres(planDisplayName="Ultra")  # 80 columnas: una línea por cuenta
        for k in range(12):
            self.sesion(f"{k:08x}-0000-0000-0000-000000000000", [{"type": "ai-title", "aiTitle": f"Tarea {k}"}, user("x"),
                                                                 tool("q1", "AskUserQuestion", q) if k == 0 else tool(f"t{k}", "Read")])
        p = m.Panel(30)
        p.recolectar()
        for alto in range(24, 39):  # con más alto cabe todo y no hay aviso
            with self.subTest(alto=alto):
                pantalla = [sin_color(l) for l in p.pantalla(80, alto)]
                (y,) = [y for x0, x1, y, t_ in p.zonas if t_ == "1"]  # la zona de click del primer asunto de la bandeja
                self.assertIn("te pregunta", pantalla[y - 1])
                self.assertRegex(pantalla[-2], r"tarjetas \d+–\d+ de 12")  # lo que no cabe se avisa justo sobre la barra, no se corta
                self.assertIn("q salir", pantalla[-1])

    def test_el_orden_de_la_cabecera_es_el_que_se_aplica_en_esa_vista(self):
        self.sesion("s1", [user("x"), tool("t1", "Read")])
        p = m.Panel(30)
        p.recolectar()
        for vista, esperado in (("tarjetas", "orden lanzamiento"), ("mapa", "orden estado")):  # el mapa no estrena el orden estable
            p.vista = m.VISTAS.index(vista)
            self.assertIn(esperado, sin_color(p.cabecera(p.visibles(), 250)))

    def test_la_tabla_de_cuentas_no_se_cae_ni_deja_pasar_escapes_con_un_plan_raro(self):
        self.programa("ps", 'if [ "$1" = "-ww" ]; then exec /bin/ps "$@"; fi')
        env = {"HOME": str(self.home), "PATH": f"{self.bin}:/usr/bin:/bin", "LANG": "es_CL.UTF-8",
               "ARBOL_PROJECTS": str(self.proj.parent), "ARBOL_RUNS": str(self.runs)}
        for plan, esperado in ((5, "—"), (True, "—"), (["Ultra"], "—"), ("Ul\x1b[31mtra", "—"), ("Ultra", "Ultra")):
            with self.subTest(plan=plan):
                self.planes(principal=plan, delegate="Ultra")
                p = m.Panel(30)
                p.recolectar()
                p.vista = m.VISTAS.index("cuentas")
                tabla = "\n".join(p.pantalla(170, 50))
                fila = next(l for l in sin_color(tabla).splitlines() if l.startswith(" P "))
                self.assertIn(esperado, fila)
                self.assertNotIn("\x1b", tabla)  # sin terminal no se pinta nada: un ESC sería el del plan
                una = subprocess.run([sys.executable, "-I", SCRIPT, "--una", "--sin-uso", "-a"], capture_output=True, text=True, env=env, timeout=60)
                self.assertEqual(una.returncode, 0, una.stderr)
                self.assertNotIn("\x1b", una.stdout)
                self.assertIn(esperado, una.stdout)

    def test_con_varias_cuentas_el_encabezado_no_se_come_las_tarjetas(self):
        self.planes()
        self.tres(planDisplayName="Ultra")
        self.cuenta(".claudeotra", "uuid-otra", planDisplayName="Ultra")
        self.programa("claudeotra")
        for k in range(4):
            self.sesion(f"{k:08x}-0000-0000-0000-000000000000", [{"type": "ai-title", "aiTitle": f"Tarea {k}"}, user("x"), tool(f"t{k}", "Read")])
        p = m.Panel(30)
        p.recolectar()
        self.assertEqual(len(p.setup["cuentas"]), 4)
        self.assertEqual(len(p.lineas_cuentas(40, 100)), 4)  # con altura de sobra, una por cuenta
        for alto in (6, 8):
            with self.subTest(alto=alto):
                pantalla = [sin_color(l) for l in p.pantalla(40, alto)]
                self.assertTrue(any("╭" in l for l in pantalla), pantalla)
                (resumen,) = p.lineas_cuentas(40, alto)
                self.assertIn("+", sin_color(resumen))
                self.assertLessEqual(m.ancho(sin_color(resumen)), 40)
        (angosta,) = p.lineas_cuentas(12, 8)  # ni una cuenta cabe: se recorta
        self.assertLessEqual(m.ancho(sin_color(angosta)), 12)

    def test_proveedor_por_cuenta_marca_y_plan(self):
        self.planes()
        self.config(f'[[cuenta]]\nconfig_dir = "~/.claude"\n[[cuenta]]\nconfig_dir = "{self.s_dir}"\nproveedor = "otro"\n')
        self.assertEqual([x["proveedor"] for x in m.setup()["cuentas"]], ["anthropic", "otro"])
        linea = sin_color(m.Panel(30).lineas_cuentas(120)[0])
        self.assertEqual(linea, "✻ principal · Claude Ultra   ● delegate · Ultra")  # el prefijo «Claude» es solo de Anthropic
        self.config('[[cuenta]]\nconfig_dir = "~/.claude"\nproveedor = 5\n')
        self.assertIn("proveedor", m.setup()["error"])


class ProcesoFalso:
    """/usage de mentira: anota el ejecutable y devuelve la salida pedida."""
    def __init__(self, prueba, args, kw):
        prueba.lanzados.append(Path(args[0]).name)
        self.stdout = io.StringIO(prueba.salida)

    def poll(self):
        return 0

    def kill(self):
        pass

    def wait(self, timeout=None):
        return 0


class UsoPorCuenta(Maquina):
    """5.2: un comando por cuenta, lecturas escalonadas, filtros y avisos salidos de las cuentas."""

    def setUp(self):
        super().setUp()
        self.salida, self.lanzados = Uso.SALIDA, []
        self.addCleanup(setattr, m.subprocess, "Popen", m.subprocess.Popen)
        m.subprocess.Popen = lambda args, **kw: ProcesoFalso(self, args, kw)

    def pasar(self, u, segundos=0):
        u.ultimo -= segundos
        del self.lanzados[:]
        u.tick()
        lanzados = list(self.lanzados)
        u.tick()  # recoge
        return lanzados

    def test_sin_lectura_todas_juntas_y_despues_de_a_una_por_minuto(self):
        self.tres()
        u = m.Uso()
        self.assertEqual(self.pasar(u), ["claude", "claudedelegate", "claudetrabajo"])
        self.assertEqual(self.pasar(u, 290), [])
        self.assertEqual(self.pasar(u, 15), ["claude"])
        self.assertEqual(self.pasar(u, 30), [])
        self.assertEqual(self.pasar(u, 31), ["claudedelegate"])
        self.assertEqual(self.pasar(u, 61), ["claudetrabajo"])
        self.assertEqual(self.pasar(u, 61), [])

    def historia(self, *lecturas, cuenta="principal", limite="semana", reset="Dec 20 9am"):
        """Escribe uso.tsv como lo deja jAIv: (hace cuántos segundos, porcentaje) de cada lectura."""
        m.ESTADO.mkdir(parents=True, exist_ok=True)
        with (m.ESTADO / "uso.tsv").open("a") as fh:
            fh.write("".join(f"{iso(time.time() - hace_s)}\t{cuenta}\t{limite}\t{pct}\t{reset}\n" for hace_s, pct in lecturas))

    def test_proyecta_cuando_llega_a_100_con_el_ritmo_de_la_historia(self):
        self.historia((7200, 60), (3600, 66), (0, 72))
        ritmo, falta = m.Uso().proyeccion("principal", "semana")
        self.assertAlmostEqual(ritmo, 6.0, places=1)  # 12 puntos en 2 h
        self.assertAlmostEqual(falta, 28 / 6 * 3600, delta=5)

    def test_sin_dos_lecturas_que_suban_no_hay_proyeccion(self):
        for nombre, lecturas in {"una sola": [(0, 72)], "plana": [(7200, 72), (0, 72)], "muy juntas": [(60, 70), (0, 72)],
                                 "ya agotada": [(7200, 98), (0, 100)]}.items():
            with self.subTest(nombre):
                shutil.rmtree(m.ESTADO, ignore_errors=True)
                self.historia(*lecturas)
                self.assertIsNone(m.Uso().proyeccion("principal", "semana"))

    def test_tras_un_reinicio_del_limite_solo_cuenta_la_ventana_nueva(self):
        self.historia((4 * 3600, 90), (3 * 3600, 95), (3600, 5), (0, 8))  # el 95 → 5 es el reinicio
        ritmo, _ = m.Uso().proyeccion("principal", "semana")
        self.assertAlmostEqual(ritmo, 3.0, places=1)

    def test_cada_cuenta_y_cada_limite_tienen_su_historia(self):
        self.historia((7200, 60), (0, 72))
        self.historia((7200, 10), (0, 40), limite="5h")
        self.historia((7200, 1), (0, 2), cuenta="delegate")
        u = m.Uso()
        self.assertAlmostEqual(u.proyeccion("principal", "5h")[0], 15.0, places=1)
        self.assertAlmostEqual(u.proyeccion("delegate", "semana")[0], 0.5, places=1)
        self.assertIsNone(u.proyeccion("principal", "Fable"))

    def test_si_el_limite_se_reinicio_con_el_panel_cerrado_solo_cuenta_la_ventana_nueva(self):
        def solo_la_hora(segundos):  # «6pm», como lo escribe /usage: la hora entera, a `segundos` desde ahora
            h = time.localtime(time.time() + segundos).tm_hour
            return f"{h % 12 or 12}{'am' if h < 12 else 'pm'}"
        casos = {"con fecha": (reset_en(-3 * 3600), reset_en(4.5 * 3600)), "solo la hora": (solo_la_hora(-5 * 3600), solo_la_hora(5 * 3600))}
        for nombre, (viejo, nuevo) in casos.items():
            with self.subTest(nombre):
                shutil.rmtree(m.ESTADO, ignore_errors=True)
                self.historia((5.5 * 3600, 3), limite="5h", reset=viejo)  # antes del reinicio; el % nuevo ya no baja
                self.historia((1800, 15), (0, 20), limite="5h", reset=nuevo)
                ritmo, falta = m.Uso().proyeccion("principal", "5h")
                self.assertAlmostEqual(ritmo, 10.0, places=1)
                self.assertAlmostEqual(falta / 3600, 8.0, delta=0.05)

    def test_el_ritmo_usa_solo_las_ultimas_6_horas_de_la_ventana(self):
        self.historia((20 * 3600, 10), (7 * 3600, 11), (2 * 3600, 60), (0, 72), reset=reset_en(48 * 3600))
        self.assertAlmostEqual(m.Uso().proyeccion("principal", "semana")[0], 6.0, places=1)  # no los 3 %/h de toda la semana

    def test_el_texto_del_reinicio_redondeado_distinto_no_corta_la_ventana(self):
        self.historia((7200, 50), reset="Dec 16 8:59am")
        self.historia((3600, 66), (0, 72), reset="Dec 16 9am")
        self.assertAlmostEqual(m.Uso().proyeccion("principal", "semana")[0], 11.0, places=1)  # los tres puntos, no solo los dos últimos

    def linea(self, reinicio_s, W=250):
        self.historia((7200, 60), (3600, 66), (0, 72), reset=reset_en(reinicio_s))
        p = m.Panel(30)
        p.uso.datos = {"principal": {"ts": time.time(), "limites": [("semana", 72, reset_en(reinicio_s))], "extra": ""}}
        return sin_color(p.linea_uso(W))

    def test_la_linea_de_uso_muestra_ritmo_y_cuando_llega_con_aviso_si_es_antes_del_reinicio(self):
        antes = self.linea(10 * 3600)
        self.assertRegex(antes, r"semana .*72% .*\+6 %/h · 100 % en ~4h(?:39|40) ⚠ antes del reinicio")
        despues = self.linea(2 * 3600)
        self.assertRegex(despues, r"\+6 %/h · 100 % en ~4h(?:39|40)")
        self.assertNotIn("⚠", despues)

    def test_angosta_la_linea_conserva_el_aviso_de_que_se_acaba_antes_del_reinicio(self):
        self.assertIn("⚠", self.linea(10 * 3600, W=75))

    def test_la_vista_de_cuentas_detalla_la_proyeccion(self):
        self.historia((7200, 60), (3600, 66), (0, 72), reset=reset_en(10 * 3600))
        p = m.Panel(30)
        p.uso.datos = {"principal": {"ts": time.time(), "limites": [("semana", 72, reset_en(10 * 3600))], "extra": ""}}
        txt = "\n".join(sin_color(l) for l in p.dib_cuentas(200, 60))
        self.assertRegex(txt, r"semana .*72%.*\+6 %/h · 100 % en ~4h(?:39|40) ⚠ antes del reinicio \(en 9h")

    def test_la_vista_de_cuentas_dice_nd_si_ninguna_sesion_trae_costo(self):
        for entradas, esperado, ausente in (([dueno(UUID_P), user("x")], "n/d en la ventana", "$0.00"),
                                            ([dueno(UUID_P), {"type": "cost-state", "totalCostUSD": 1.5}, user("x")], "$1.50 en la ventana", "n/d")):
            with self.subTest(esperado):
                self.sesion("s1", entradas)
                p = m.Panel(30)
                p.recolectar()
                txt = "\n".join(sin_color(l) for l in p.dib_cuentas(200, 60))
                self.assertIn(esperado, txt)
                self.assertNotIn(ausente, txt)

    def test_el_costo_de_un_subagente_no_se_suma_al_de_la_cuenta(self):
        self.sesion(RAIZ, [dueno(UUID_P), {"type": "cost-state", "totalCostUSD": 1.5}, user("x")])
        sub = self.proj / RAIZ / "subagents"
        sub.mkdir(parents=True)
        (sub / "agent-cafe.jsonl").write_text("".join(json.dumps(e) + "\n" for e in (
            {"type": "cost-state", "totalCostUSD": 2.0}, user("busca", entry="sdk-cli"), tool("t1", "Read", entry="sdk-cli"))))
        p = m.Panel(30)
        p.recolectar()
        self.assertIn("$1.50 en la ventana", "\n".join(sin_color(l) for l in p.dib_cuentas(200, 60)))

    def test_sin_ejecutable_no_se_lanza_ni_se_promete(self):
        self.cuenta(".claudefalta", "uuid-f")
        p = m.Panel(30)
        p.uso.tick()
        p.uso.tick()
        self.assertEqual(self.lanzados, ["claude", "claudedelegate"])
        self.assertNotIn("falta", sin_color(p.linea_uso(250)))

    def test_cada_s_y_activo_de_la_config(self):
        self.config("[uso]\ncada_s = 1000\n")
        u = m.Uso()
        self.pasar(u)
        self.assertEqual(self.pasar(u, 900), [])
        self.assertEqual(self.pasar(u, 101), ["claude"])
        self.config("[uso]\nactivo = false\n")
        self.assertEqual(self.pasar(m.Uso()), [])

    def test_filtros_por_cuenta(self):
        self.tres()
        self.sesion(RAIZ, [dueno(UUID_P), user("x")])
        self.sesion(HIJO, [dueno("uuid-trabajo"), user("y")])
        p = self.cuentas_de()[0]
        nombres = [n for n, _ in p.filtros()]
        self.assertEqual(nombres[3:], ["cuenta principal", "cuenta delegate", "cuenta trabajo"])
        for _ in range(len(nombres) - 1):
            m.entrada(p, "f")
        self.assertEqual([it["sid"] for it in p.visibles()], [HIJO])
        self.assertIn("cuenta trabajo", sin_color(p.cabecera(p.visibles(), 250)))
        m.entrada(p, "f")
        self.assertEqual(len(p.visibles()), 2)

    def test_los_avisos_de_una_tercera_cuenta_se_arman_con_su_primera_lectura(self):
        self.tres()
        avisados, original = [], m.notificar
        m.notificar = lambda msg, sonido=False, sid=None: avisados.append(msg)
        self.addCleanup(setattr, m, "notificar", original)
        p = m.Panel(30)
        p.avisar()
        p.uso.datos = {"trabajo": {"ts": 0, "limites": [("semana", 95, "")], "extra": ""}}
        p.avisar()
        self.assertEqual(avisados, [])

    def simular(self, u, segundos, paso=5, desde=0):
        """Avanza un reloj de mentira. → (lanzamientos por ejecutable, la lectura más vieja que se vio desde `desde`)."""
        ahora, vieja, lanz = [time.time()], 0, {}
        inicio = ahora[0]
        with mock.patch.object(m.time, "time", lambda: ahora[0]):
            for _ in range(0, segundos, paso):
                u.tick()
                ahora[0] += paso
                if ahora[0] - inicio >= desde:
                    vieja = max([vieja] + [ahora[0] - d["ts"] for d in u.datos.values()])
        for n in self.lanzados:
            lanz[n] = lanz.get(n, 0) + 1
        return lanz, vieja

    def test_con_cada_s_corto_todas_las_cuentas_se_refrescan(self):
        self.tres()
        for cada in (60, 30):
            with self.subTest(cada_s=cada):
                self.config(f"[uso]\ncada_s = {cada}\n")
                del self.lanzados[:]
                lanz, _ = self.simular(m.Uso(), 3600)
                self.assertEqual(sorted(lanz), ["claude", "claudedelegate", "claudetrabajo"])
                self.assertGreaterEqual(min(lanz.values()), 15)
                self.assertLessEqual(max(lanz.values()) - min(lanz.values()), 1)

    def test_con_seis_cuentas_ninguna_lectura_llega_a_verse_vieja(self):
        for k in range(3, 7):
            self.cuenta(f".claudex{k}", f"uuid-x{k}")
            self.programa(f"claudex{k}")
        u = m.Uso()
        self.assertEqual(len(u.comandos), 6)
        lanz, vieja = self.simular(u, 3600, desde=1200)  # el primer ciclo, de arranque, sale junto
        self.assertGreaterEqual(min(lanz.values()), 9)
        self.assertLess(vieja, m.USO_VIEJO_S)

    def avisados(self):
        vistos, original = [], m.notificar
        m.notificar = lambda msg, sonido=False, sid=None: vistos.append((msg, sonido))
        self.addCleanup(setattr, m, "notificar", original)
        return vistos

    def test_llegar_a_100_avisa_una_sola_vez_y_con_sonido(self):
        vistos = self.avisados()
        limite = lambda pct: {"ts": 0, "limites": [("semana", pct, "Dec 9 10:59pm")], "extra": ""}
        for secuencia, esperado in (((10, 85, 100), [True]), ((10, 95, 100), [False, True])):
            with self.subTest(secuencia):
                del vistos[:]
                p = m.Panel(30)
                for pct in secuencia:
                    p.uso.datos = {"principal": limite(pct)}
                    p.avisar()
                self.assertEqual([s for _, s in vistos], esperado)
                self.assertEqual(len(p.avisos), len(esperado))

    def configurar_alias(self, alias):
        self.config(f'[[cuenta]]\nalias = "{alias}"\nconfig_dir = "~/.claude"\n[[cuenta]]\nconfig_dir = "{self.s_dir}"\n')

    def test_renombrar_una_cuenta_con_el_panel_abierto_conserva_su_uso_y_sus_avisos(self):
        vistos = self.avisados()
        self.sesion(RAIZ, [dueno(UUID_P), user("x")])
        p = m.Panel(30)
        p.uso.tick()
        p.uso.tick()
        p.recolectar()
        p.avisar()  # arma lo que ya estaba al abrir
        self.assertEqual(p.items[0]["cuenta"], "principal")
        self.configurar_alias("alice")
        p.setup["ts"] = 0
        p.recolectar()
        p.avisar()
        self.assertEqual(p.items[0]["cuenta"], "alice")  # los transcripts ya leídos también
        linea = sin_color(p.linea_uso(250))
        self.assertIn("alice", linea)
        self.assertNotIn("leyendo", linea)
        self.assertNotIn("principal", linea)
        self.assertEqual(sorted(p.uso.comandos), ["alice", "delegate"])
        self.assertEqual(linea.count("AGOTADA"), 2)  # el uso de las dos cuentas se conserva
        self.assertEqual(vistos, [])
        u = m.Uso()  # y al reabrir, lo guardado se lee por la carpeta
        u.cargar()
        self.assertEqual(sorted(u.datos), ["alice", "delegate"])

    def test_una_cuenta_agregada_con_el_panel_abierto_se_lee(self):
        vistos = self.avisados()
        p = m.Panel(30)
        p.uso.tick()
        p.uso.tick()
        p.recolectar()
        p.avisar()  # arma lo que ya había
        self.tres()
        p.setup["ts"] = 0
        p.recolectar()
        self.assertEqual(sorted(p.uso.comandos), ["delegate", "principal", "trabajo"])
        self.assertEqual(self.pasar(p.uso, 61), ["claudetrabajo"])
        p.uso.datos["trabajo"] = {"ts": 0, "limites": [("semana", 95, "")], "extra": ""}
        p.avisar()  # y la lectura que ya traía la cuenta nueva no avisa
        self.assertEqual(vistos, [])

    def test_apagar_el_uso_a_mano_sobrevive_al_relevo_de_la_config(self):
        p = m.Panel(30)
        p.uso.activo = False  # lo que hace --sin-uso
        p.setup["ts"] = 0
        p.recolectar()
        self.assertFalse(p.uso.activo)

    def test_el_uso_guardado_va_por_carpeta_y_lo_guardado_bajo_el_nombre_viejo_se_migra(self):
        ahora = time.time()
        lectura = lambda pct: {"ts": ahora - 30, "limites": [["semana", pct, "x"]], "extra": ""}
        m.ESTADO.mkdir()
        (m.ESTADO / "uso.json").write_text(json.dumps({"principal": lectura(40), "delegate": lectura(7)}))
        self.configurar_alias("alice")
        u = m.Uso()
        u.cargar()
        self.assertEqual({n: d["limites"][0][1] for n, d in u.datos.items()}, {"alice": 40, "delegate": 7})
        self.pasar(u, 400)
        guardado = json.loads((m.ESTADO / "uso.json").read_text())
        self.assertEqual(sorted(guardado), sorted([str(self.p_dir.resolve()), str(self.s_dir.resolve())]))
        filas = [l.split("\t") for l in (m.ESTADO / "uso.tsv").read_text().splitlines()]
        self.assertEqual({f[1] for f in filas}, {"principal"})  # la historia no se parte por el alias

    def test_la_historia_de_uso_no_crece_sin_tope(self):
        m.ESTADO.mkdir()
        (m.ESTADO / "uso.tsv").write_text("x" * 2000)
        with mock.patch.object(m, "USO_HISTORIA_MAX_B", 1000):
            self.pasar(m.Uso())
        self.assertLess((m.ESTADO / "uso.tsv").stat().st_size, 1000)
        self.assertEqual((m.ESTADO / "uso.tsv.1").stat().st_size, 2000)


class MarcaYVistas(Maquina):
    """5.3: letra y color por cuenta; línea de uso y vista cuentas para N."""

    def poblar(self):
        self.tres(planDisplayName="Pro")
        self.cuenta(".claude", UUID_P, self.home / ".claude.json", planDisplayName="Max 20x")
        self.sesion(RAIZ, [{"type": "ai-title", "aiTitle": "Orquestador"}, dueno(UUID_P), user("x"), texto("listo")])
        self.sesion(HIJO, [dueno(UUID_S), user("y", entry="sdk-cli"), tool("t1", "Read", entry="sdk-cli")])
        self.sesion(HIJO2, [user("z")])
        (self.runs / "padres.tsv").write_text(f"{hace(100)}\t{RAIZ}\t{HIJO}\timplementar\t/r\n")
        m.en_curso = lambda: f"claude -p x --session-id {HIJO}"
        p = self.cuentas_de()[0]
        lim = lambda *l: {"ts": time.time(), "limites": list(l), "extra": ""}
        p.uso.datos = {"principal": lim(("semana", 100, reset_en(7290)), ("5h", 2, "")),
                       "delegate": lim(("semana", 74, "Dec 9 9am"), ("5h", 31, "")),
                       "trabajo": lim(("semana", 3, ""), ("5h", 12, ""))}
        return p

    def test_marca_en_tarjeta_carriles_y_mapa(self):
        p = self.poblar()
        its = {it["sid"]: it for it in p.items}
        for compacto in (False, True):
            p.compacto = compacto
            techo = sin_color(p.card(its[HIJO], 60, 0, False, time.time())[0])
            self.assertTrue(techo.endswith(" D ╮"), techo)
            self.assertEqual(len(techo), 60)
        caja = [sin_color(l) for l in p.caja(its[RAIZ], 28, time.time(), False, {})]
        self.assertTrue(caja[0].endswith(" P ╮"), caja[0])
        self.assertEqual(len(caja[0]), 28)
        carriles = [sin_color(l) for l in p.dib_carriles(p.items, 170, 40, False, time.time())]
        self.assertIn(" D ", next(l for l in carriles if HIJO[:8] in l))

    def test_color_de_cuenta_no_es_un_color_de_estado(self):
        self.tres()
        colores = [c_["color"] for c_ in m.setup()["cuentas"]]
        self.assertEqual(len(set(colores)), 3)
        self.assertFalse(set(colores) & {"33", "36", "35", "32", "31", "90"})

    def test_con_mas_de_dos_cuentas_la_linea_de_uso_dice_solo_lo_peor(self):
        linea = sin_color(self.poblar().linea_uso(200))
        self.assertRegex(linea, r"^uso  P AGOTADA en 2h0[01] · D semana 74% · T 5h 12%$")

    def con_tokens(self):
        """Principal gastó 600k en una sesión de ahora; delegate, 1k ahora y 50k hace 3 h (fuera de la ventana de 30 min) y
        otros 900k hace 30 h (fuera de las 24 h)."""
        self.sesion(RAIZ, [dueno(UUID_P), user("x"), con_uso("m1", hace(60), cr=500_000, out=100_000)])
        self.sesion(HIJO, [dueno(UUID_S), user("y"), con_uso("m0", hace(30 * 3600), out=900_000), con_uso("m2", hace(30), inp=1_000)])
        self.sesion(HIJO2, [dueno(UUID_S), user("z", ts=hace(3 * 3600)), con_uso("m3", hace(3 * 3600), out=50_000)], edad_s=3 * 3600)
        self.sesion("d" * 8 + "-0000-0000-0000-000000000000", [dueno(UUID_S), user("w"), con_uso("m4", hace(30 * 3600), out=900_000)], edad_s=30 * 3600)
        p = m.Panel(30)
        p.recolectar()
        p.vista = m.VISTAS.index("cuentas")
        return p

    def test_la_tabla_suma_los_tokens_de_las_ultimas_24_horas_por_cuenta_incluso_de_sesiones_fuera_de_la_ventana(self):
        p = self.con_tokens()
        p.una = True  # la captura de una vez lee todo sin presupuesto
        txt = [sin_color(l) for l in p.pantalla(170, 80, interactivo=False)]
        self.assertRegex(next(l for l in txt if l.startswith(" P ")), r"600k$")
        self.assertRegex(next(l for l in txt if l.startswith(" D ")), r"51k$")
        self.assertTrue(any("tokens 24 h 600k" in l for l in txt), txt)  # el detalle de la elegida (principal)

    def test_con_presupuesto_la_carga_avanza_por_cuadros_y_mientras_tanto_lo_dice(self):
        p = self.con_tokens()
        p.presupuesto24 = 0
        por_cuenta, completo = p.tokens_24h(presupuesto=0)
        self.assertFalse(completo)
        fila = lambda: next(sin_color(l) for l in p.tabla_cuentas() if l.startswith(" D "))
        self.assertTrue(fila().endswith("…"), fila())
        for _ in range(10):
            por_cuenta, completo = p.tokens_24h(presupuesto=0)
        self.assertTrue(completo)
        self.assertEqual((por_cuenta["principal"], por_cuenta["delegate"]), (600_000, 51_000))
        self.assertTrue(fila().endswith("51k"), fila())

    def test_la_captura_de_una_vez_lee_todo_aunque_el_presupuesto_sea_cero(self):
        self.con_tokens()
        self.addCleanup(setattr, m, "TOKENS_PRESUPUESTO_S", m.TOKENS_PRESUPUESTO_S)
        m.TOKENS_PRESUPUESTO_S = 0
        salida = io.StringIO()
        cambios = [(m.Memoria, "esperar", lambda mem: None), (m.Agentes, "esperar", lambda ag, c_: None), (m.sys, "stdout", salida)]
        originales = [(obj, nombre, getattr(obj, nombre)) for obj, nombre, _ in cambios]
        try:
            for obj, nombre, valor in cambios:
                setattr(obj, nombre, valor)
            m.panel(["--una", "--sin-uso", "-a"])
        finally:
            for obj, nombre, valor in originales:
                setattr(obj, nombre, valor)
        txt = sin_color(salida.getvalue())
        self.assertRegex(next(l for l in txt.splitlines() if l.startswith(" D ")), r"51k$")

    def test_la_vista_de_cuentas_lee_las_24_horas_una_sola_vez_por_cuadro(self):
        p = self.con_tokens()
        llamadas = []
        original = p.tokens_24h
        p.tokens_24h = lambda *a, **k: (llamadas.append(1), original(*a, **k))[1]
        p.pantalla(170, 80, interactivo=False)
        self.assertEqual(len(llamadas), 1)
        p.pantalla(170, 80, interactivo=False)
        self.assertEqual(len(llamadas), 2)  # un cuadro nuevo vuelve a mirar

    def test_los_tokens_de_un_subagente_van_a_la_cuenta_de_su_sesion(self):
        p = self.con_tokens()
        sub = self.proj / RAIZ / "subagents"
        sub.mkdir(parents=True)
        (sub / "agent-cafe.jsonl").write_text(json.dumps(con_uso("s1", hace(20), out=10_000)) + "\n")
        p.recolectar()
        self.assertEqual(p.tokens_24h(presupuesto=None)[0]["principal"], 610_000)

    def test_lo_que_se_escribe_despues_entra_en_la_siguiente_pasada(self):
        p = self.con_tokens()
        p.tokens_24h(presupuesto=None)
        with (self.proj / f"{RAIZ}.jsonl").open("a") as fh:
            fh.write(json.dumps(con_uso("m9", hace(1), out=400_000)) + "\n")
        p._lista24 = (0.0, [])  # vence el reconocimiento de archivos (cada 60 s)
        por_cuenta, _ = p.tokens_24h(presupuesto=None)
        self.assertEqual(por_cuenta["principal"], 1_000_000)

    def test_tabla_de_cuentas_con_detalle_de_la_elegida(self):
        p = self.poblar()
        p.vista = m.VISTAS.index("cuentas")
        ver = lambda: [sin_color(l) for l in p.pantalla(170, 80, interactivo=False)]
        txt = ver()
        fila = lambda n: next(l for l in txt if l.startswith(f" {n} "))
        self.assertRegex(fila("P"), r"principal +Max 20x +AGOTADA 100%")
        self.assertRegex(fila("D"), r"delegate +— +74% +31% +Dec 9 9am +1 / 0 / 0")
        self.assertIn("trabajo", fila("T"))
        self.assertRegex(fila("?"), r"sin cuenta +1 / 0 / 0")  # HIJO2: sin datos de cuenta y pensando
        self.assertIn("cruces: principal orquesta 1 en delegate", "\n".join(txt))
        self.assertIn("tokens 24 h", "\n".join(txt))
        self.assertTrue(any(l.startswith("━━ principal") for l in txt))
        self.assertFalse(any(l.startswith("━━ delegate") for l in txt))
        m.entrada(p, "\x1b[B")
        txt = ver()
        self.assertTrue(any(l.startswith("━━ delegate") for l in txt))
        self.assertFalse(any(l.startswith("━━ principal") for l in txt))
        for k in ("j", "j", "j", "k"):
            m.entrada(p, k)
        txt = ver()
        self.assertTrue(any(l.startswith("━━ delegate") for l in txt))
        for W in (80, 120):
            self.assertTrue(all(len(sin_color(l)) <= W for l in p.pantalla(W, 60)), W)


class DoctorYDegradaciones(Maquina):
    """5.4: jaiv doctor, primer arranque y qué pasa cuando falta algo."""

    def main(self, argv, tty=False, respuestas=()):
        salida, preguntas, paneles, pendientes = io.StringIO(), [], [], list(respuestas)

        def preguntar(texto_=""):
            preguntas.append(texto_)
            return pendientes.pop(0) if pendientes else ""
        cambios = [(m.sys, "stdout", salida), (m.sys, "stdin", types.SimpleNamespace(isatty=lambda: tty)), (m, "TTY", tty),
                   (m, "panel", paneles.append)]
        originales = [(o, n, getattr(o, n)) for o, n, _ in cambios]
        m.input = preguntar
        try:
            for o, n, v in cambios:
                setattr(o, n, v)
            m.main(argv)
        finally:
            for o, n, v in originales:
                setattr(o, n, v)
            del m.input
        return sin_color(salida.getvalue()), preguntas, paneles

    def test_doctor_informa_sin_preguntar_si_no_hay_terminal(self):
        self.cuenta(".claude", UUID_P, self.home / ".claude.json", emailAddress="alice@example.com")
        self.cuenta(".claudefalta", "uuid-f")
        (self.runs / "padres.tsv").write_text(f"{hace(100)}\t{RAIZ}\t{HIJO}\timplementar\t/r\n")
        self.sesion(RAIZ, [user("x")])
        txt, preguntas, _ = self.main(["doctor"])
        self.assertEqual(preguntas, [])
        self.assertRegex(txt, r"cuentas detectadas +3")
        self.assertRegex(txt, r"\.claude +✓ sesión iniciada · projects propio \(1 transcripts\)")
        self.assertRegex(txt, r"\.claudedelegate +✓ sesión iniciada · projects → \S+/\.claude/projects \(compartido\)")
        self.assertIn("sin uso: no está claudefalta en el PATH", txt)
        self.assertIn('alias = "alice@example.com"', txt)  # sugerencia
        self.assertRegex(txt, r"delegador +✓ .*padres\.tsv \(1 workers\)")
        for pieza in ("Python", "claude en el PATH", "avisos", "memoria", "portapapeles"):
            self.assertIn(pieza, txt)
        self.assertFalse(m.CONFIG.exists())

    def test_doctor_dice_la_version_de_claude_code_mas_nueva_que_vio_y_hasta_cual_esta_probado(self):
        txt, _, _ = self.main(["doctor"])
        self.assertRegex(txt, rf"Claude Code +visto —, probado hasta {re.escape(m.CLAUDE_PROBADO)}")  # sin sesiones leídas
        self.sesion(RAIZ, [{**user("x"), "version": "2.1.99"}])
        self.sesion(HIJO, [{**user("y"), "version": "2.1.340"}])  # la más nueva por número, no por orden alfabético
        txt, _, _ = self.main(["doctor"])
        self.assertRegex(txt, rf"Claude Code +visto 2\.1\.340, probado hasta {re.escape(m.CLAUDE_PROBADO)}")

    def test_doctor_dice_si_las_acciones_estan_activas_o_en_solo_lectura(self):
        txt, _, _ = self.main(["doctor"])
        self.assertRegex(txt, r"acciones \(r, x, b\) +✓ activas")
        m.CONFIG.write_text("[acciones]\nactivas = false\n")
        txt, _, _ = self.main(["doctor"])
        self.assertRegex(txt, r"acciones \(r, x, b\) +solo lectura")
        m.CONFIG.write_text('[acciones]\nactivas = "no"\n')
        txt, _, _ = self.main(["doctor"])
        self.assertIn("[acciones] activas debe ser true o false", txt)

    def test_doctor_dice_que_las_acciones_estan_apagadas_porque_la_config_no_se_pudo_leer(self):
        m.CONFIG.write_text("[acciones]\nactivas = true\n[uso\n")
        txt, _, _ = self.main(["doctor"])
        self.assertRegex(txt, r"acciones \(r, x, b\) +solo lectura \(la config")
        self.assertRegex(txt, r"(?s)No pude leer la config.*acciones.*apagadas")
        m.CONFIG.write_text("[acciones]\nactivas = true\n[uso]\ncada_s = \"mucho\"\n")  # inválida en otra parte pero con activas = true
        txt, _, _ = self.main(["doctor"])
        self.assertRegex(txt, r"acciones \(r, x, b\) +✓ activas")

    def test_doctor_dice_si_hay_gh_para_el_estado_de_los_pr(self):
        m.GH = "gh-que-no-existe-en-tests"
        txt, _, _ = self.main(["doctor"])
        self.assertRegex(txt, r"gh \(estado de PR\) +no está: los PR salen sin estado")
        self.programa("gh-de-prueba")
        m.GH = "gh-de-prueba"
        txt, _, _ = self.main(["doctor"])
        self.assertRegex(txt, r"gh \(estado de PR\) +✓ \S+/gh-de-prueba")

    def test_doctor_en_ingles_pregunta_y_n_y_acepta_y_o_yes(self):
        for respuesta, guarda in (("y", True), ("yes", True), ("n", False)):
            with self.subTest(respuesta=respuesta):
                m.CONFIG.unlink(missing_ok=True)
                with mock.patch.dict(os.environ, {"LANG": "en_US.UTF-8"}):
                    _, preguntas, _ = self.main(["doctor"], tty=True, respuestas=[respuesta])
                self.assertIn("[y/n]", preguntas[0])
                self.assertEqual(m.CONFIG.exists(), guarda)

    def test_doctor_guarda_una_config_que_se_lee_igual(self):
        antes = m.setup()["cuentas"]
        self.cuenta(".claude", UUID_P, self.home / ".claude.json", emailAddress="alice@example.com")
        self.main(["doctor"], tty=True, respuestas=["n"])
        self.assertFalse(m.CONFIG.exists())
        _, preguntas, _ = self.main(["doctor"], tty=True, respuestas=["s"])
        self.assertIn("[s/n]", preguntas[0])
        self.assertEqual(m.setup()["error"], "")
        self.assertEqual(m.setup()["cuentas"], antes)  # el correo queda comentado: no cambia el nombre

    def test_doctor_avisa_de_bypass_sin_guard_y_no_si_hay_PreToolUse(self):
        self.sesion(RAIZ, [dueno(UUID_P), user("x"), {"type": "permission-mode", "permissionMode": "bypassPermissions"}])
        txt, _, _ = self.main(["doctor"])
        self.assertRegex(txt, r"⚠ bypass sin guard +aaaaaaaa")
        (self.p_dir / "settings.json").write_text(json.dumps({"hooks": {"PreToolUse": [{"hooks": [{"type": "command", "command": "true"}]}]}}))
        txt, _, _ = self.main(["doctor"])
        self.assertNotIn("⚠", txt)
        self.assertRegex(txt, r"guard \(PreToolUse\): ✓")

    def test_doctor_muestra_el_snippet_del_hook_hasta_que_esta_activo(self):
        txt, _, _ = self.main(["doctor"])
        self.assertRegex(txt, r"hook de avisos +no activado")
        for pieza in ('"Notification"', '"Stop"', '"command": "jaiv hook"'):
            self.assertIn(pieza, txt)
        self.assertFalse((self.p_dir / "settings.json").exists())  # jAIv no toca tus settings
        (self.s_dir / "settings.local.json").write_text(json.dumps(
            {"hooks": {"Notification": [{"hooks": [{"type": "command", "command": "jaiv hook"}]}]}}))
        txt, _, _ = self.main(["doctor"])
        self.assertRegex(txt, r"hook de avisos +✓ .*settings\.local\.json")
        self.assertNotIn('"command": "jaiv hook"', txt)

    def test_primer_arranque_una_sola_vez_y_nunca_en_la_captura(self):
        txt, preguntas, paneles = self.main(["--una"], tty=True)
        self.assertEqual((preguntas, paneles), ([], [["--una"]]))
        self.assertNotIn("primer arranque", txt)
        txt, preguntas, paneles = self.main([], tty=True, respuestas=["n", ""])
        self.assertIn("primer arranque", txt)
        self.assertEqual((len(preguntas), paneles), (2, [[]]))
        txt, preguntas, paneles = self.main([], tty=True)
        self.assertEqual((txt, preguntas, paneles), ("", [], [[]]))

    def test_con_config_o_sin_terminal_no_hay_primer_arranque(self):
        self.assertEqual(self.main([])[1], [])
        self.config("")
        self.assertEqual(self.main([], tty=True)[1], [])

    def solo_en_path(self, *nombres):
        os.environ["PATH"] = str(self.bin)
        for n in nombres:
            lee = "" if n == "notify-send" else f'; /bin/cat >> "{self.tmp}/llamada"'  # solo el portapapeles lee la entrada
            self.programa(n, f'echo {n} "$@" > "{self.tmp}/llamada"{lee}')

    def test_aviso_cae_a_notify_send_y_despues_a_la_campana(self):
        self.solo_en_path("notify-send")
        m.avisar_osascript("-hola")
        self.assertIn("notify-send -- jAIv -hola", (self.tmp / "llamada").read_text())
        (self.bin / "notify-send").unlink()
        salida = io.StringIO()
        self.addCleanup(setattr, m.sys, "stdout", m.sys.stdout)
        self.addCleanup(setattr, m, "TTY", m.TTY)
        m.sys.stdout, m.TTY = salida, True
        m.avisar_osascript("hola")
        self.assertEqual(salida.getvalue(), "\a")

    def test_c_usa_wl_copy_o_xclip(self):
        self.sesion("s1", [user("x"), tool("t1", "Read")])
        p = m.Panel(30)
        p.recolectar()
        p.detalle = "s1"
        for nombre in ("wl-copy", "xclip"):
            self.solo_en_path(nombre)
            m.entrada(p, "c")
            llamada = (self.tmp / "llamada").read_text()
            self.assertTrue(llamada.startswith(nombre) and llamada.endswith("s1"), llamada)
            self.assertEqual(p.aviso, "Copiado: s1")
            (self.bin / nombre).unlink()
        self.programa("xclip", "exit 1")  # sin pantalla: falla
        m.entrada(p, "c")
        self.assertIn("copia a mano: s1", p.aviso)

    def test_memoria_que_no_se_puede_medir_se_oculta(self):
        self.addCleanup(setattr, m, "MEMINFO", m.MEMINFO)
        m.MEMINFO = self.tmp / "no-hay"
        self.solo_en_path()
        p = m.Panel(30)
        self.assertIn("midiendo", sin_color("\n".join(p.dib_memoria(120))))  # aún no se intentó
        p.memoria.esperar()
        self.assertEqual(p.dib_memoria(120), [])
        self.assertEqual(p.pieza_memoria(), [])

    def test_memoria_en_linux(self):
        self.addCleanup(setattr, m, "MEMINFO", m.MEMINFO)
        m.MEMINFO = self.tmp / "meminfo"
        m.MEMINFO.write_text("MemTotal:       16777216 kB\nMemAvailable:    4194304 kB\n"
                             "SwapTotal:       2097152 kB\nSwapFree:        1048576 kB\n")
        self.solo_en_path()
        self.programa("ps", "echo '100 1 1048576 claude --resume 12345678-aaaa-bbbb-cccc-1234567890ab'")
        mem = m.Memoria()
        mem.esperar()
        d = mem.datos
        self.assertEqual((d["total"], d["disponible"], d["swap"], d["presion"], d["claude"]), (16.0, 4.0, 1.0, 1, 1.0))

    def medida(self):
        p = m.Panel(30)
        p.memoria.datos = m.Memoria._leer(salidas_memoria())
        return sin_color("\n".join(p.dib_memoria(200)))

    def test_la_cola_solo_si_hay_mem_gate(self):
        self.assertNotIn("mem-gate", self.medida())
        (self.p_dir / "hooks").mkdir()
        (self.p_dir / "hooks/mem-gate.sh").write_text("")
        self.assertIn("0 en la cola de mem-gate", self.medida())

    def test_memoria_apagada_en_la_config(self):
        self.config("[memoria]\nactivo = false\n")
        p = m.Panel(30)
        p.memoria.tick()
        p.memoria.esperar()
        self.assertEqual((p.memoria.hilo, p.memoria.datos, p.dib_memoria(120)), (None, {}, []))

    def test_sin_delegador_no_hay_r_ni_x(self):
        self.sesion("s1", [user("x")])
        for con in (False, True):
            if con:
                (self.runs / "padres.tsv").write_text("")
            p = m.Panel(30)
            p.recolectar()
            p.detalle = "s1"
            teclas = {t for fila in p.filas_pie(200) for _, t in fila}
            self.assertEqual({"r", "x"} <= teclas, con)
            self.assertEqual({"r", "x"} & teclas, {"r", "x"} if con else set())
            p.detalle, p.ayuda = None, True
            ayuda = sin_color("\n".join(p.pantalla(120, 50)))
            self.assertEqual("responder (Enter envía) o detener" in ayuda, con)
            self.assertIn("copiar el id", ayuda)

    def test_el_comando_de_responder_sale_de_la_config(self):
        self.config(f'[delegador]\nregistro = "{self.runs}"\nresponder = ["otro", "{{sid}}", "--en={{dir}}", "{{mensaje}}"]\n')
        lanzados = []
        self.addCleanup(setattr, m.subprocess, "Popen", m.subprocess.Popen)
        m.subprocess.Popen = lambda args, **kw: lanzados.append(args) or types.SimpleNamespace(poll=lambda: None)
        m.Panel(30).lanzar_reply({"sid": HIJO, "padre": None, "dir": "/r"}, "usa {sid} B")
        self.assertEqual(lanzados, [["otro", HIJO, "--en=/r", "usa {sid} B"]])

    def test_uso_que_falla_dos_veces_se_oculta_y_se_dice_una_vez(self):
        self.salida, self.lanzados = "no subscription", []
        self.addCleanup(setattr, m.subprocess, "Popen", m.subprocess.Popen)
        m.subprocess.Popen = lambda args, **kw: ProcesoFalso(self, args, kw)
        p = m.Panel(30)
        p.uso.tick()
        p.uso.tick()
        self.assertIn("principal: sin datos de uso", sin_color(p.linea_uso(200)))
        p.uso.ultimo -= m.USO_CADA_S
        p.uso.tick()
        p.uso.tick()
        self.assertNotIn("principal", sin_color(p.linea_uso(200)))
        self.assertIn("sin datos de /usage", p.aviso)
        p.aviso = ""
        p.linea_uso(200)
        self.assertEqual(p.aviso, "")

    def test_dos_cuentas_sin_datos_en_el_mismo_cuadro_se_nombran_las_dos(self):
        self.salida, self.lanzados = "no subscription", []
        self.addCleanup(setattr, m.subprocess, "Popen", m.subprocess.Popen)
        m.subprocess.Popen = lambda args, **kw: ProcesoFalso(self, args, kw)
        p = m.Panel(30)
        for _ in range(2):
            p.uso.tick()
            p.uso.tick()
            p.uso.ultimo -= m.USO_CADA_S
        p.linea_uso(200)
        self.assertIn("principal", p.aviso)
        self.assertIn("delegate", p.aviso)

    def test_doctor_no_ofrece_sobrescribir_una_config_que_ya_existe(self):
        self.config('[[cuenta]]\nconfig_dir = "~/.claude"\n')
        antes = m.CONFIG.read_text()
        _, preguntas, _ = self.main(["doctor"], tty=True, respuestas=["s"])
        self.assertEqual((preguntas, m.CONFIG.read_text()), ([], antes))

    def test_ctrl_c_en_doctor_o_en_el_primer_arranque_sale_sin_traceback_ni_panel(self):
        paneles = []
        for argv in (["doctor"], []):
            with self.subTest(argv):
                with mock.patch("builtins.input", side_effect=KeyboardInterrupt), \
                        mock.patch.object(m.sys, "stdin", types.SimpleNamespace(isatty=lambda: True)), \
                        mock.patch.object(m.sys, "stdout", io.StringIO()), mock.patch.object(m, "TTY", True), \
                        mock.patch.object(m, "panel", paneles.append):
                    try:
                        m.main(argv)
                    except KeyboardInterrupt:
                        self.fail("Ctrl-C sale con traceback")
                self.assertEqual(paneles, [])
                self.assertFalse(m.CONFIG.exists())

    def test_los_seguidores_de_transcripts_viejos_se_sueltan(self):
        f = self.sesion("s1", [user("x"), texto("hola")])
        p = m.Panel(30)
        p.recolectar()
        self.assertIn(f.resolve(), p.seg)
        os.utime(f, (time.time() - 3 * 86400,) * 2)
        p.recolectar()
        self.assertNotIn(f.resolve(), p.seg)

    def test_con_una_sola_cuenta_no_hay_etiqueta_ni_filtros(self):
        shutil.rmtree(self.s_dir)
        self.runs.mkdir(parents=True)
        self.sesion(RAIZ, [dueno(UUID_P), user("x")])
        p = self.cuentas_de()[0]
        self.assertEqual(len(p.filtros()), 3)
        _, _, lineas, _ = p.lineas_de(p.items[0], time.time())
        self.assertNotIn("principal", lineas[0][0])
        self.assertIn(RAIZ[:8], lineas[0][0])
        self.assertNotIn(" P ", sin_color(p.card(p.items[0], 60, 0, False, time.time())[0]))

    def test_avisos_apagados_o_sin_sonido(self):
        vistos, original = [], m.notificar
        m.notificar = lambda msg, sonido=False, sid=None: vistos.append(sonido)
        self.addCleanup(setattr, m, "notificar", original)
        for ajuste, esperado in (("activo = false", []), ("sonido = false", [False]), ("", [True])):
            self.config(f"[avisos]\n{ajuste}\n")
            vistos.clear()
            p = m.Panel(30)
            p.avisados = set()
            self.sesion("s1", [user("x"), tool("q1", "AskUserQuestion", {"questions": [{"question": "¿?"}]})])
            p.recolectar()
            p.avisar()
            self.assertEqual((vistos, len(p.avisos)), (esperado, 1), ajuste)


DELEGATE = os.environ.get("JAIV_DELEGATE", str(REPO / "examples/delegate"))


class UmbralesYVentanas(Maquina):
    """[umbrales] (global y por cuenta) y [ventanas] (modelo → tokens) en config.toml: lo que no vale avisa en el doctor y usa el default."""

    def setUp(self):
        super().setUp()
        self.addCleanup(lambda: (setattr(m, "UMBRALES", {}), setattr(m, "VENTANAS_CONFIG", {})))

    def cuentas(self, global_="", principal="", cuenta2=""):
        return (global_ + f'\n[[cuenta]]\nnombre = "principal"\nconfig_dir = "{self.p_dir}"\n{principal}\n'
                f'[[cuenta]]\nnombre = "cuenta2"\nconfig_dir = "{self.s_dir}"\n{cuenta2}\n')

    def items(self, **sesiones):
        """sid → item, con cada sesión de su dueño: nombre → (cuenta, entradas, edad_s)."""
        for sid, (uid, entradas, edad_s) in sesiones.items():
            self.sesion(sid, [dueno(uid), *entradas], edad_s)
        p = m.Panel(30)
        self.p = p
        return {it["sid"]: it for it in p.recolectar()}

    def repite(self, n):
        return [user("x")] + [e for k in range(n) for e in (tool(f"t{k}", "Read", {"file_path": "/a"}), resultado(f"t{k}"))]

    def avisos(self):
        return m.setup()["avisos"]

    # ventanas de contexto
    def modelo(self, nombre, ctx=100_000):
        e = con_uso("m1", hace(10), inp=ctx)
        e["message"]["model"] = nombre
        return [user("x"), e]

    def test_un_modelo_sin_dato_usa_200k_estimado_y_los_medidos_su_tabla(self):
        for modelo, esperado in (("claude-foo-9", "/≈200k"), ("claude-opus-5-5", "/≈1M"), ("claude-opus-4-8", "/≈1M"),
                                 ("claude-sonnet-5-5", "/≈1M"), ("claude-fable-5-2", "/≈200k")):
            with self.subTest(modelo):
                self.config("")
                self.sesion("s1", self.modelo(modelo))
                p = m.Panel(30)
                p.recolectar()
                self.assertIn(esperado, sin_color("\n".join(p.card(p.items[0], 70, 0, False, time.time()))))

    def test_la_ventana_de_config_manda_se_dice_sin_aproximado_y_acepta_el_prefijo_claude(self):
        for clave in ("foo-9", "claude-foo-9"):
            with self.subTest(clave):
                self.config(f'[ventanas]\n"{clave}" = 500000\n')
                self.sesion("s1", self.modelo("claude-foo-9"))
                p = m.Panel(30)
                p.recolectar()
                tarjeta = sin_color("\n".join(p.card(p.items[0], 70, 0, False, time.time())))
                self.assertIn("100k/500k", tarjeta)
                self.assertNotIn("≈500k", tarjeta)

    def test_los_modelos_reales_miden_su_ventana_y_nunca_menos_que_el_contexto_visto(self):
        casos = (("claude-opus-5", 300_000, "/≈1M"), ("claude-fable-5", 300_000, "/≈1M"), ("claude-fable-5-1", 300_000, "/≈1M"),
                 ("claude-sonnet-5", 300_000, "/≈1M"), ("claude-opus-4-7", 300_000, "/≈1M"), ("claude-opus-4-6", 150_000, "/≈200k"),
                 ("claude-haiku-5-5", 349_000, "/≈1M"), ("claude-foo-9", 250_000, "/≈1M"),  # estos dos, fuera de la tabla
                 *((modelo, 150_000, "/≈1M") for modelo in ("claude-opus-5", "claude-fable-5", "claude-fable-5-1", "claude-sonnet-5", "claude-opus-4-7")))  # la tabla
        self.config("")
        for modelo, ctx, esperado in casos:
            with self.subTest(modelo):
                self.sesion("s1", self.modelo(modelo, ctx))
                p = m.Panel(30)
                p.recolectar()
                self.assertIn(esperado, sin_color("\n".join(p.card(p.items[0], 70, 0, False, time.time()))))
                self.assertNotIn("compactar", p.items[0]["alarmas"])

    def test_con_mas_contexto_que_un_millon_la_ventana_es_el_contexto_visto(self):
        self.config("")
        self.sesion("s1", self.modelo("claude-foo-9", 1_200_000))
        p = m.Panel(30)
        p.recolectar()
        self.assertIn("/≈1.2M", sin_color("\n".join(p.card(p.items[0], 70, 0, False, time.time()))))

    def test_el_historial_de_costo_guarda_lo_que_pide_ventana_costo_s(self):
        self.config(self.cuentas("[umbrales]\nventana_costo_s = 3600\n"))
        self.sesion("s1", [cost_state(0, 0, 6.0), user("x")])
        p = m.Panel(30)
        ahora = time.time()
        p.hist_costo.extend([(ahora - 7000, 0.0)] + [(ahora - 3000 + k * 3, float(k)) for k in range(1000)])
        p.recolectar()
        self.assertGreater(len(p.hist_costo), 900)  # más que los 400 de antes
        self.assertGreaterEqual(min(t_ for t_, _ in p.hist_costo), ahora - 3600)  # y lo más viejo que la ventana, fuera

    def test_el_contexto_recuerda_lo_que_pide_ventana_ctx_s(self):
        self.config(self.cuentas("[umbrales]\nventana_ctx_s = 3600\n"))
        m.setup()
        ent = [user("x")] + [con_uso(f"m{k}", hace(3590 - 12 * k), inp=50_000 if k < 100 else 51_000 + 1000 * (k - 100), stop="tool_use")
                             for k in range(300)]
        self.assertAlmostEqual(self.seguir("s1", ent).vel_ctx(time.time())[0], 200_000 / 3588 * 60, delta=200)  # con 200 respuestas daría 5000

    def test_un_subagente_usa_los_umbrales_de_la_cuenta_de_su_padre(self):
        self.config(self.cuentas(cuenta2="umbrales = {stall_s = 100}"))
        for padre, uid in (("pa", UUID_P), ("pb", UUID_S)):
            self.sesion(padre, [dueno(uid), user("x")], 200)
            sub = self.proj / padre / "subagents"
            sub.mkdir(parents=True)
            f = sub / f"agent-s{padre[1]}.jsonl"
            f.write_text("".join(json.dumps(e) + "\n" for e in (user("busca", entry="sdk-cli"), tool("t1", "Bash", {"command": "npm test"}, entry="sdk-cli"))))
            os.utime(f, (time.time() - 200,) * 2)
        p = m.Panel(30)
        its = {it["sid"]: it for it in p.recolectar()}
        self.assertNotIn("¿colgado?", its["sa"]["alarmas"])
        self.assertIn("¿colgado?", its["sb"]["alarmas"])

    def test_el_trabajo_de_una_sesion_muerta_se_acota_con_el_stall_s_de_su_cuenta(self):
        self.config(self.cuentas(cuenta2="umbrales = {stall_s = 100}"))
        ahora = time.time()
        for sid, uid in (("sa", UUID_P), ("sb", UUID_S)):
            self.sesion(sid, [dueno(uid), user("x", ts=iso(ahora - 1600)), en(tool("b1", "Bash", {"command": "npm test"}), iso(ahora - 1500))], 1500)
        its = {it["sid"]: it for it in m.Panel(30).recolectar()}
        self.assertAlmostEqual(its["sa"]["s"].tiempos(ahora)[0], 100 + m.STALL_S, delta=5)
        self.assertAlmostEqual(its["sb"]["s"].tiempos(ahora)[0], 100 + 100, delta=5)

    def test_la_ventana_de_config_gana_a_la_que_aprendio_una_compactacion(self):
        m.anota_ventana("opus-5-5", 190_000)
        self.config('[ventanas]\nopus-5-5 = 400000\n')
        s = self.seguir("s1", self.modelo("claude-opus-5-5"))
        m.setup()
        self.assertEqual(s.ventana_ctx, 400_000)

    def test_una_ventana_invalida_avisa_y_se_ignora(self):
        self.config('[ventanas]\nfoo-9 = "grande"\nbar-1 = -5\nbaz-2 = true\nok-3 = 300000\n')
        avisos = self.avisos()
        for modelo in ("foo-9", "bar-1", "baz-2"):
            self.assertTrue(any(f"[ventanas] {modelo}" in a for a in avisos), (modelo, avisos))
        self.assertEqual(m.VENTANAS_CONFIG, {"ok-3": 300_000})
        txt, _, _ = DoctorYDegradaciones.main(self, ["doctor"])
        self.assertRegex(txt, r"⚠ config.*\[ventanas\] foo-9")

    # umbrales
    def test_sin_seccion_los_umbrales_son_los_de_siempre(self):
        self.config(self.cuentas())
        self.assertEqual(self.avisos(), [])
        self.assertEqual((m.umbral("loop_min"), m.umbral("ctx_alto"), m.umbral("stall_s")), (m.LOOP_MIN, m.CTX_ALTO, m.STALL_S))

    def test_un_umbral_global_vale_para_todas_las_cuentas_y_el_de_la_cuenta_manda(self):
        self.config(self.cuentas("[umbrales]\nloop_min = 4\n", cuenta2="umbrales = {loop_min = 6}"))
        its = self.items(a=(UUID_P, self.repite(5), 0), b=(UUID_S, self.repite(5), 0), c=(UUID_P, self.repite(3), 0))
        self.assertIn("LOOP×5", its["a"]["alarmas"])  # global 4
        self.assertNotIn("LOOP×5", its["b"]["alarmas"])  # cuenta2: 6
        self.assertEqual(its["c"]["alarmas"], [])  # 3 < 4

    def test_la_subtabla_de_la_cuenta_equivale_a_la_inline(self):
        self.config(self.cuentas(cuenta2="[cuenta.umbrales]\nloop_min = 6\n"))
        its = self.items(a=(UUID_P, self.repite(4), 0), b=(UUID_S, self.repite(4), 0))
        self.assertIn("LOOP×4", its["a"]["alarmas"])
        self.assertNotIn("LOOP×4", its["b"]["alarmas"])

    def test_ctx_alto_cambia_cuando_pide_compactar(self):
        self.config(self.cuentas("[umbrales]\nctx_alto = 0.5\n", cuenta2="umbrales = {ctx_alto = 0.9}"))
        grande = [user("x"), tool("t1", "Read", ctx=600_000)]
        its = self.items(a=(UUID_P, grande, 0), b=(UUID_S, grande, 0))
        self.assertIn("compactar", its["a"]["alarmas"])
        self.assertNotIn("compactar", its["b"]["alarmas"])

    def test_stall_s_cambia_cuando_un_comando_sin_escribir_es_colgado(self):
        self.config(self.cuentas(cuenta2="umbrales = {stall_s = 100}"))
        colgada = [user("x"), tool("b1", "Bash", {"command": "npm test"})]
        its = self.items(a=(UUID_P, colgada, 200), b=(UUID_S, colgada, 200))
        self.assertNotIn("¿colgado?", its["a"]["alarmas"])
        self.assertIn("¿colgado?", its["b"]["alarmas"])

    def test_terminada_gris_y_pliega_se_leen_de_la_cuenta(self):
        self.config(self.cuentas(cuenta2="umbrales = {terminada_gris_s = 30, terminada_pliega_s = 60}"))
        fin = [user("x", entry="sdk-cli"), texto("listo", entry="sdk-cli")]
        its = self.items(a=(UUID_P, fin, 120), b=(UUID_S, fin, 120))
        ahora = time.time()
        self.assertEqual((m.glifo_de(its["a"], ahora)[1], self.p.plegada(its["a"], ahora)), ("32", False))
        self.assertEqual((m.glifo_de(its["b"], ahora)[1], self.p.plegada(its["b"], ahora)), ("90", True))

    def test_ventana_ctx_s_cambia_cuanto_mira_atras_la_velocidad_del_contexto(self):
        self.config(self.cuentas(cuenta2="umbrales = {ventana_ctx_s = 250}"))
        puntos = [user("x"), con_uso("m0", hace(500), inp=100_000), con_uso("m1", hace(200), inp=160_000), con_uso("m2", hace(100), inp=190_000)]
        its = self.items(a=(UUID_P, puntos, 0), b=(UUID_S, puntos, 0))
        self.assertAlmostEqual(its["a"]["s"].vel_ctx(time.time())[0], 13_500, delta=300)  # (190-100)k en 400 s
        self.assertAlmostEqual(its["b"]["s"].vel_ctx(time.time())[0], 18_000, delta=300)  # (190-160)k en 100 s

    def test_thrash_s_y_cache_bajo_se_leen_de_la_cuenta(self):
        self.config(self.cuentas(cuenta2="umbrales = {thrash_s = 300, cache_bajo = 0.8}"))
        ent = [user("x")] + [con_uso(f"m{k}", hace(2000 - 100 * k), cr=7000, cc=3000) for k in range(4)] + [compacta_en(1200), compacta_en(600)]
        its = self.items(a=(UUID_P, ent, 0), b=(UUID_S, ent, 0))
        ahora = time.time()
        self.assertEqual((its["a"]["s"].thrashing(ahora), its["a"]["s"].recrea_cache), (True, False))
        self.assertEqual((its["b"]["s"].thrashing(ahora), its["b"]["s"].recrea_cache), (False, True))  # 600 s > 300; 70% < 80%

    def test_ventana_costo_s_cambia_cuanto_mira_atras_el_gasto_por_hora(self):
        for ventana, esperado in ((None, r"\(\+4[23]\.\d\d/h\)"), (200, r"\(\+(29\.9\d|30\.0\d)/h\)")):
            with self.subTest(ventana):
                self.config(self.cuentas("" if ventana is None else f"[umbrales]\nventana_costo_s = {ventana}\n"))
                self.sesion("s1", [{"type": "cost-state", "totalCostUSD": 6.0}, user("x")])
                p = m.Panel(30)
                p.recolectar()
                ahora = time.time()
                p.hist_costo.clear()
                p.hist_costo.extend([(ahora - 500, {"s1": 0.0}), (ahora - 120, {"s1": 5.0}), (ahora - 1, {"s1": 6.0})])
                self.assertRegex(sin_color(p.cabecera(p.items, 250)), esperado)

    def test_un_valor_invalido_avisa_en_el_doctor_y_usa_el_default(self):
        self.config(self.cuentas('[umbrales]\nloop_min = "tres"\nctx_alto = 2\nstall_s = -1\ncache_bajo = true\nthrash_s = 0\nfoo = 1\n',
                                 cuenta2="umbrales = {ventana_ctx_s = 'x', ventana_costo_s = 100}"))
        avisos = self.avisos()
        for clave in ("loop_min", "ctx_alto", "stall_s", "cache_bajo", "thrash_s", "foo"):
            self.assertTrue(any(f"[umbrales] {clave}" in a for a in avisos), (clave, avisos))
        self.assertTrue(any("cuenta2" in a and "ventana_ctx_s" in a for a in avisos), avisos)
        self.assertTrue(any("cuenta2" in a and "ventana_costo_s" in a and "global" in a for a in avisos), avisos)
        self.assertEqual((m.umbral("loop_min"), m.umbral("ctx_alto"), m.umbral("stall_s"), m.umbral("cache_bajo"), m.umbral("thrash_s")),
                         (m.LOOP_MIN, m.CTX_ALTO, m.STALL_S, m.CACHE_BAJO, m.THRASH_S))
        self.assertEqual(m.umbral("ventana_ctx_s", "cuenta2"), m.VENTANA_CTX_S)
        txt, _, _ = DoctorYDegradaciones.main(self, ["doctor"])
        self.assertRegex(txt, r"⚠ config.*\[umbrales\] loop_min")
        self.assertRegex(txt, r"⚠ config.*cuenta2.*ventana_ctx_s")

    def test_un_valor_valido_junto_a_uno_invalido_se_conserva(self):
        self.config(self.cuentas("[umbrales]\nloop_min = 5\nctx_alto = 7\n"))
        self.avisos()
        self.assertEqual((m.umbral("loop_min"), m.umbral("ctx_alto")), (5, m.CTX_ALTO))

    def test_un_loop_min_de_uno_no_vale(self):
        self.config(self.cuentas("[umbrales]\nloop_min = 1\n"))
        self.assertTrue(any("[umbrales] loop_min" in a for a in self.avisos()))
        self.assertEqual(m.umbral("loop_min"), m.LOOP_MIN)

    def test_umbrales_que_no_es_tabla_avisa(self):
        self.config(self.cuentas(cuenta2='umbrales = "mucho"'))
        self.assertTrue(any("cuenta2" in a and "umbrales" in a for a in self.avisos()))

    def test_los_umbrales_y_las_ventanas_estan_en_el_readme_y_la_man_page(self):
        for archivo in ("README.md", "man/jaiv.1"):
            texto_ = (REPO / archivo).read_text().replace("\\-", "-")
            for clave in (*m.UMBRALES_DEF, "[umbrales]", "[ventanas]"):
                with self.subTest(archivo=archivo, clave=clave):
                    self.assertIn(clave, texto_)


class SextaColumna(Maquina):
    """5.5: padres.tsv puede traer la carpeta de config de la cuenta del worker."""

    def test_con_seis_columnas_dice_la_cuenta_y_con_cinco_sigue_valiendo(self):
        for sid in (RAIZ, HIJO, HIJO2):
            self.sesion(sid, [user("x", entry="sdk-cli")])
        (self.runs / "padres.tsv").write_text(f"{hace(100)}\t{RAIZ}\t{HIJO}\timplementar\t/r\t{self.s_dir}\n"
                                              f"{hace(100)}\t{RAIZ}\t{HIJO2}\tchecker\t/r\n")
        its = {it["sid"]: it for it in m.Panel(30).recolectar()}
        self.assertEqual([(its[s]["cuenta"], its[s]["padre"], its[s]["dir"]) for s in (HIJO, HIJO2)],
                         [("delegate", RAIZ, "/r"), ("?", RAIZ, "/r")])
        self.assertRegex(sin_color(m.render(24)[0]), r"bbbbbbbb implementar r \[delegate·")

    @CON_DELEGATE
    def test_delegate_escribe_la_sexta_columna(self):
        self.programa("claude", """echo '{"session_id":"abc","structured_output":{"estado":"terminado","respuesta":"ok"}}'""")
        env = os.environ | {"HOME": str(self.home), "DELEGATE_CONFIG_DIR": str(self.s_dir), "PATH": f"{self.bin}:{PATH_DE_DELEGATE}"}
        r = subprocess.run([DELEGATE, "explorar", "-C", str(self.tmp), "hola"], capture_output=True, text=True, env=env, timeout=60)
        self.assertIn("ESTADO: terminado", r.stdout, r.stderr)
        (fila,) = (self.runs / "padres.tsv").read_text().splitlines()
        self.assertEqual(fila.split("\t")[3:], ["explorar", str(self.tmp), str(self.s_dir)])


class FamiliasArbol(Base):
    """Vista familias (g): cada agente debajo de quien lo lanzó, nunca encadenado con su vecino."""

    def armar(self, workers=(), subs=(), solos=(), extra=None):
        """workers y subs: (nombre, padre), en el orden en que deben verse los hermanos. «orq» es la raíz.
        extra: nombre → entradas que se agregan al transcript de esa sesión."""
        sids = {"orq": RAIZ, "sin-padre": "sin-padre"}
        nombres = (["orq"] if any(p != "sin-padre" for _, p in workers) else []) + [n for n, _ in workers] + list(solos)
        for edad, n in enumerate(nombres, 1):
            sids.setdefault(n, f"{edad:08x}-1111-0000-0000-000000000000")
            self.sesion(sids[n], [{"type": "ai-title", "aiTitle": n}, user("x")] + (extra or {}).get(n, []), edad_s=edad)
        (self.runs / "padres.tsv").write_text("".join(
            f"{hace(100)}\t{sids[p]}\t{sids[n]}\timplementar\t/r\n" for n, p in workers))
        for n, dueño in subs:
            carpeta = self.proj / sids[dueño] / "subagents"
            carpeta.mkdir(parents=True, exist_ok=True)
            (carpeta / f"agent-{n}.jsonl").write_text(json.dumps(user("busca")) + "\n")
            (carpeta / f"agent-{n}.meta.json").write_text(json.dumps({"agentType": "Explore", "description": n}))
        m.en_curso = lambda: "\n".join(f"claude -p x --session-id {s}" for s in sids.values())
        p = m.Panel(30)
        p.recolectar()
        p.agrupar = True
        return p

    def dibujar(self, p, W=200, H=500, ocultos=()):
        """Dibuja y comprueba que cada rect sea justo la tarjeta de su agente. nombre → (x, fila, alto)."""
        its = [it for it in p.visibles() if m.titulo_de(it) not in ocultos]
        lineas = [sin_color(l) for l in p.dib_familias(its, W, H, True, time.time())]
        cajas = {}
        for x0, x1, y0, y1, i in p.rects:
            n = m.titulo_de(p.orden[i])
            bloque = [l[x0 - 1:x1] for l in lineas[y0 - p._y0:y1 - p._y0 + 1]]
            self.assertRegex(bloque[0], rf"^╭.* {n} .*╮$")
            self.assertRegex(bloque[-1], r"^╰─+╯$")
            self.assertLessEqual(x1, W)
            cajas[n] = (x0, y0 - p._y0, y1 - y0 + 1)
        return lineas, cajas

    def rama(self, lineas, caja):
        """Lo que hay a la izquierda de la tarjeta en su fila del medio."""
        x, y, h = caja
        return lineas[y + h // 2][:x - 1]

    def test_una_relacion_medium_o_low_marca_la_tarjeta_si_la_fila_se_comparte_con_una_high_y_las_filas_no_cambian(self):
        sid = lambda edad: f"{edad:08x}-1111-0000-0000-000000000000"  # armar() las crea por edad: orq 1, A 2, P 3, E 4
        m.procesos_vivos = lambda: {100: (1, f"claude --session-id {RAIZ}", None), 101: (100, f"claude --session-id {sid(3)}", None),
                                    102: (1, f"claude --session-id {sid(4)}", RAIZ)}  # P cuelga por el árbol de procesos, E por su entorno
        p = self.armar(workers=[("A", "orq")], solos=["P", "E"])  # A cuelga de padres.tsv
        self.assertEqual({it["sid"]: it["padre_origen"] for it in p.items}, {RAIZ: None, sid(2): "registry", sid(3): "process", sid(4): "env"})
        lineas, cajas = self.dibujar(p)
        primera = min("APE", key=lambda n: cajas[n][0])  # el conector de una fila va a la izquierda de su primera tarjeta
        self.assertEqual(self.rama(lineas, cajas[primera]), " └─▶ ")  # hay una high en la fila: el conector no dice ≈
        self.assertEqual(len({cajas[n][1] for n in "APE"}), 1)  # la confianza no parte filas
        self.assertEqual(sum(l.count("≈ ") for l in lineas), 2)  # solo las tarjetas de P y E, no la de A

    def test_si_toda_la_fila_es_medium_o_low_el_conector_lleva_la_tilde_y_la_fila_es_la_misma_de_siempre(self):
        sid = lambda edad: f"{edad:08x}-1111-0000-0000-000000000000"  # armar() crea P 1 y E 2; el orquestador lo creamos aquí
        self.sesion(RAIZ, [{"type": "ai-title", "aiTitle": "orq"}, user("x")], edad_s=5)
        m.procesos_vivos = lambda: {100: (1, f"claude --session-id {RAIZ}", None), 101: (100, f"claude --session-id {sid(1)}", None),
                                    102: (1, f"claude --session-id {sid(2)}", RAIZ)}
        p = self.armar(solos=["P", "E"])
        lineas, cajas = self.dibujar(p)
        self.assertEqual(self.rama(lineas, cajas[min("PE", key=lambda n: cajas[n][0])]), " └≈▶ ")
        self.assertEqual(len({cajas[n][1] for n in "PE"}), 1)
        self.assertEqual(sum(l.count("≈ ") for l in lineas), 0)  # la fila ya lo dice: las tarjetas no repiten la marca

    def test_dos_hijos_cuelgan_del_padre_sin_encadenarse(self):
        lineas, cajas = self.dibujar(self.armar([("A", "orq"), ("B", "orq")]))
        (xo, yo, h), (xa, ya, _), (xb, yb, _) = cajas["orq"], cajas["A"], cajas["B"]
        self.assertEqual((xo, xa, ya, yb), (1, 6, yo + h, yo + h))
        self.assertEqual(self.rama(lineas, cajas["A"]), " └─▶ ")
        self.assertEqual(sum(l.count("─▶") for l in lineas), 1)  # ninguna flecha de A hacia B
        ancho_a = (xb - xa) - 1
        self.assertEqual(lineas[ya + h // 2][xa - 1 + ancho_a:xb - 1], " ")

    def test_cada_nivel_va_debajo_de_su_padre(self):
        p = self.armar([("A", "orq"), ("B", "orq")], subs=[("S", "A")])
        lineas, cajas = self.dibujar(p)
        self.assertEqual([m.titulo_de(it) for it in p.orden], ["orq", "A", "S", "B"])
        self.assertEqual([cajas[n][0] for n in ("orq", "A", "S", "B")], [1, 6, 11, 6])
        h = cajas["orq"][2]
        self.assertEqual([cajas[n][1] for n in ("orq", "A", "S", "B")], [1, 1 + h, 1 + 2 * h, 1 + 3 * h])
        self.assertEqual([self.rama(lineas, cajas[n]) for n in ("A", "S", "B")], [" ├─▶ ", " │    └─▶ ", " └─▶ "])
        ys, yb = cajas["S"][1], cajas["B"][1]
        self.assertEqual((lineas[ys][:10], lineas[ys + h - 1][:10]), (" │    │   ", " │        "))
        self.assertEqual((lineas[yb][:5], lineas[yb + h - 1][:5]), (" │   ", "     "))
        self.assertFalse(any(l.startswith("familias: filas") for l in lineas))  # cabe todo: sin indicador
        self.dibujar(p, 70)  # angosto: la tarjeta de cada nivel se achica para no salirse
        p.dib_familias(p.visibles()[::-1], 200, 500, True, time.time())  # los hermanos van por estado y recencia
        self.assertEqual([m.titulo_de(it) for it in p.orden], ["orq", "A", "S", "B"])

    def test_el_nieto_queda_bajo_su_padre_y_no_bajo_el_hermano(self):
        for subs, workers in (((), [("A", "orq"), ("B", "orq"), ("N", "B")]), ([("N", "B")], [("A", "orq"), ("B", "orq")])):
            with self.subTest(subagente=bool(subs)):
                shutil.rmtree(self.proj)
                self.proj.mkdir()
                p = self.armar(workers, subs=subs)
                lineas, cajas = self.dibujar(p)
                self.assertEqual([m.titulo_de(it) for it in p.orden], ["orq", "A", "B", "N"])
                self.assertEqual([self.rama(lineas, cajas[n]) for n in ("A", "B", "N")], [" ├─▶ ", " └─▶ ", "      └─▶ "])

    def test_los_hermanos_pasan_a_la_fila_siguiente_si_no_caben(self):
        p = self.armar([("A", "orq"), ("B", "orq"), ("C", "orq")])
        for W, compacto, filas, ramas in ((200, False, [3], [" └─▶ "]), (120, False, [2, 1], [" ├─▶ ", " └─▶ "]),
                                          (70, False, [1, 1, 1], [" ├─▶ ", " ├─▶ ", " └─▶ "]),
                                          (100, True, [2, 1], [" ├─▶ ", " └─▶ "])):
            with self.subTest(W=W, compacto=compacto):
                p.compacto = compacto
                lineas, cajas = self.dibujar(p, W)
                por_fila = {}
                for n in "ABC":
                    por_fila.setdefault(cajas[n][1], []).append(n)
                self.assertEqual([len(v) for v in por_fila.values()], filas)
                primeras = [cajas[v[0]] for v in por_fila.values()]
                self.assertEqual([self.rama(lineas, c) for c in primeras], ramas)
                h = cajas["A"][2]
                tronco = [l[1] for l in lineas[cajas["A"][1]:primeras[-1][1] + h // 2 + 1]]
                self.assertLessEqual(set(tronco), set("│├└"))  # la vertical no se corta entre filas

    def economia(self, orq, a, b, W=200):
        """Familia con orquestador y dos workers (A abre un PR): los tokens de cada uno, en cualquier mezcla de tipos."""
        p = self.armar([("A", "orq"), ("B", "orq")], extra={
            "orq": [con_uso("o1", hace(50), cr=orq - 1000, out=1000)],
            "A": [con_uso("a1", hace(50), inp=a), pr(7, hace(40))], "B": [con_uso("b1", hace(50), out=b)]})
        return p, [sin_color(l) for l in p.dib_familias(p.visibles(), W, 500, True, time.time())]

    def test_titulo_de_familia_dice_tokens_reparto_entre_orquestador_y_workers_y_prs(self):
        _, lineas = self.economia(800_000, 150_000, 50_000)
        self.assertEqual(lineas[0], "■ familia de aaaaaaaa · 3 agentes · 1.0M tokens · orquestador 80 % / workers 20 % · 1 PR")

    def test_titulo_de_familia_suma_el_costo_de_los_miembros_que_lo_reportan(self):
        p = self.armar([("A", "orq"), ("B", "orq")], extra={
            "orq": [{"type": "cost-state", "totalCostUSD": 12.4}, con_uso("o1", hace(50), out=900)],
            "A": [{"type": "cost-state", "totalCostUSD": 3.2}, con_uso("a1", hace(50), out=100)]})
        titulo = sin_color(p.dib_familias(p.visibles(), 200, 500, True, time.time())[0])
        self.assertEqual(titulo, "■ familia de aaaaaaaa · 3 agentes · 1k tokens · ≈$16 · orquestador 90 % / workers 10 %")

    def test_el_reparto_se_pinta_ambar_solo_si_el_orquestador_pasa_del_60_por_ciento(self):
        tty, m.TTY = m.TTY, True
        try:
            for orq, ambar in ((700_000, True), (600_000, False), (300_000, False)):
                with self.subTest(orquestador=orq):
                    p, _ = self.economia(orq, (1_000_000 - orq) // 2, (1_000_000 - orq) // 2)
                    titulo = p.dib_familias(p.visibles(), 200, 500, True, time.time())[0]
                    self.assertEqual("\x1b[33morquestador" in titulo, ambar, titulo)
                    linea = p.lineas_de(p._por_sid[RAIZ], time.time())[2][-1]
                    self.assertEqual(linea[1] == "33", ambar, linea)
        finally:
            m.TTY = tty

    def test_la_tarjeta_del_orquestador_resume_sus_tokens_y_su_parte(self):
        p, _ = self.economia(800_000, 150_000, 50_000)
        texto_, _ = p.lineas_de(p._por_sid[RAIZ], time.time())[2][-1]
        self.assertEqual(texto_, "orquesta 2: 0 trabajando · 2 quietos · 1.0M tok · orq 80 %")
        hijo = p.lineas_de(next(it for it in p.items if it["sid"] != RAIZ), time.time())[2][-1][0]
        self.assertNotIn("tok", hijo)  # el hijo solo dice de quién viene

    def test_la_cabecera_suma_tokens_pr_y_parte_del_orquestador_de_las_familias(self):
        p, _ = self.economia(800_000, 150_000, 50_000)
        self.assertIn("1.0M tok · orq 80 % · 1 PR", sin_color(p.cabecera(p.visibles(), 250)))

    def test_la_cabecera_pinta_ambar_el_reparto_solo_sobre_el_umbral(self):
        tty, m.TTY = m.TTY, True
        try:
            for orq, ambar in ((800_000, True), (400_000, False)):
                with self.subTest(orquestador=orq):
                    p, _ = self.economia(orq, (1_000_000 - orq) // 2, (1_000_000 - orq) // 2)
                    self.assertEqual("\x1b[33m1.0M tok" in p.cabecera(p.visibles(), 250), ambar)
        finally:
            m.TTY = tty

    def test_el_costo_de_la_familia_no_cuenta_el_de_un_subagente(self):
        p = self.armar([("A", "orq")], subs=[("S", "orq")], extra={"orq": [{"type": "cost-state", "totalCostUSD": 10}, con_uso("o1", hace(50), out=1000)]})
        (self.proj / RAIZ / "subagents" / "agent-S.jsonl").write_text(
            "".join(json.dumps(e) + "\n" for e in (user("busca"), {"type": "cost-state", "totalCostUSD": 7})))
        p.recolectar()
        titulo = sin_color(p.dib_familias(p.visibles(), 200, 500, True, time.time())[0])
        self.assertIn("≈$10", titulo)

    def test_con_costo_apagado_ninguna_vista_muestra_dinero(self):
        extra = {"orq": [{"type": "cost-state", "totalCostUSD": 12.4}, con_uso("o1", hace(50), out=900)],
                 "A": [{"type": "cost-state", "totalCostUSD": 3.2}, con_uso("a1", hace(50), out=100),
                       tool("b1", "Bash", {"command": "ls"})]}  # su prompt «$ » no es dinero
        for config, hay in (("", True), ("[costo]\nmostrar = false\n", False)):
            with self.subTest(config=config):
                m.CONFIG.write_text(config)
                p = self.armar([("A", "orq"), ("B", "orq")], extra=extra)
                pantallas = []
                ver = lambda: pantallas.append("\n".join(sin_color(l) for l in p.pantalla(200, 60)))
                for vista in range(len(m.VISTAS)):
                    p.vista = vista
                    for agrupar, compacto in ((False, False), (True, False), (False, True)):
                        p.agrupar, p.compacto = agrupar, compacto
                        ver()
                p.vista, p.agrupar, p.compacto = 0, False, False
                for it in p.items:
                    p.abrir_agente(it["sid"])
                    for p.tab in range(len(p.tabs())):
                        ver()
                texto_ = "\n".join(pantallas)
                self.assertEqual((bool(re.search(r"≈\$|\$\d", texto_)), "API" in texto_), (hay, hay))
                self.assertIn("$ ls", texto_)  # el prompt del comando sigue y no cuenta
                self.assertIn("1k tok", texto_)  # los tokens siguen

    def test_sin_tokens_no_hay_nada_que_mostrar(self):
        p = self.armar([("A", "orq"), ("B", "orq")])
        lineas = [sin_color(l) for l in p.dib_familias(p.visibles(), 200, 500, True, time.time())]
        self.assertEqual(lineas[0], "■ familia de aaaaaaaa · 3 agentes")
        self.assertNotIn("tok", sin_color(p.cabecera(p.visibles(), 250)))

    def salud(self, extra_orq=(), calls_a=(), turnos_a=(), replies=0, calls_b=()):
        sa, sb = "00000002-1111-0000-0000-000000000000", "00000003-1111-0000-0000-000000000000"
        p = self.armar([("A", "orq"), ("B", "orq")], extra={"orq": list(extra_orq), "A": list(calls_a), "B": list(calls_b)})
        (self.runs / f"{sa}.jsonl").write_text("".join(json.dumps({"structured_output": {"estado": e}}) + "\n" for e in turnos_a))
        with (self.runs / "padres.tsv").open("a") as fh:
            fh.write(f"{hace(50)}\t{RAIZ}\t{sa}\treply\t/r\n" * replies)
        p.recolectar()
        return [sin_color(l) for l in p.dib_familias(p.visibles(), 200, 500, True, time.time())]

    def test_bajo_el_titulo_van_los_fallos_de_herramienta_y_los_turnos_que_volvieron_con_pregunta_o_bloqueo(self):
        llamadas = [e for k in range(4) for e in (tool(f"t{k}", "Bash", {"command": "x"}), resultado(f"t{k}", error=k == 0))]
        lineas = self.salud(extra_orq=[{"type": "system", "subtype": "api_error"}, {"type": "system", "subtype": "api_error"},
                                       {**con_uso("e1", hace(5)), "isApiErrorMessage": True}],
                            calls_a=llamadas, turnos_a=["terminado", "pregunta", "bloqueado", "terminado"], replies=1)
        self.assertEqual(lineas[1], "  fallos de herramienta 25 % · 50 % de los turnos volvió con pregunta o bloqueo · "
                                    "0,5 replies por worker · 1 error de API (2 reintentos)")
        self.assertTrue(lineas[2].startswith("╭"))

    def test_la_linea_de_salud_sale_en_ingles_con_punto_decimal(self):
        m.CONFIG.write_text('idioma = "en"\n')
        self.addCleanup(setattr, m, "IDIOMA", None)
        llamadas = [e for k in range(4) for e in (tool(f"t{k}", "Bash", {"command": "x"}), resultado(f"t{k}", error=k == 0))]
        lineas = self.salud(extra_orq=[{"type": "system", "subtype": "api_error"}, {"type": "system", "subtype": "api_error"},
                                       {**con_uso("e1", hace(5)), "isApiErrorMessage": True}],
                            calls_a=llamadas, turnos_a=["terminado", "pregunta", "bloqueado", "terminado"], replies=1)
        self.assertEqual(lineas[1], "  tool failures 25 % · 50 % of the turns came back with a question or a block · "
                                    "0.5 replies per worker · 1 API error (2 retries)")

    def test_los_reintentos_de_api_se_muestran_aunque_ningun_turno_haya_muerto(self):
        lineas = self.salud(extra_orq=[{"type": "system", "subtype": "api_error"}, {"type": "system", "subtype": "api_error"}])
        self.assertEqual(lineas[1], "  0,0 replies por worker · 2 reintentos de API")

    def test_sin_nada_que_decir_de_fallos_el_titulo_no_trae_segunda_linea(self):
        lineas = self.salud()
        self.assertTrue(lineas[1].startswith("╭"), lineas[1])

    def test_las_filas_con_segunda_linea_de_titulo_siguen_cabiendo_y_con_su_zona_de_click(self):
        llamadas = [tool("t0", "Bash", {"command": "x"}), resultado("t0", error=True)]
        p = self.armar([("A", "orq")], extra={"A": llamadas})
        its = p.visibles()
        for H in (14, 30):
            lineas = p.dib_familias(its, 200, H, True, time.time())
            self.assertLessEqual(len(lineas), H)
            for x0, x1, y0, y1, i in p.rects:
                self.assertEqual(sin_color(lineas[y0 - p._y0])[x0 - 1], "╭", (H, y0))

    def test_sin_familia_al_final_y_sin_conectores(self):
        p = self.armar([("A", "orq")], solos=["uno", "dos"])
        lineas, cajas = self.dibujar(p)
        self.assertEqual([m.titulo_de(it) for it in p.orden], ["orq", "A", "uno", "dos"])
        y = lineas.index("sin familia")
        self.assertEqual((cajas["uno"][:2], cajas["dos"][1]), ((1, y + 1), y + 1))
        self.assertNotIn("─▶", "".join(lineas[y:]))

    def test_padre_oculto_no_inventa_otro(self):
        p = self.armar([("A", "orq"), ("B", "orq")], subs=[("S", "A")])
        lineas, cajas = self.dibujar(p, ocultos=["orq"])  # A y B siguen colgando del orquestador del título
        self.assertIn("■ familia de aaaaaaaa", lineas[0])
        self.assertEqual([self.rama(lineas, cajas[n]) for n in ("A", "S", "B")], [" ├─▶ ", " │    └─▶ ", " └─▶ "])
        lineas, cajas = self.dibujar(p, ocultos=["A"])  # S no es hijo de orq: va sin flecha
        self.assertEqual((cajas["S"][0], self.rama(lineas, cajas["S"]), self.rama(lineas, cajas["B"])), (1, "", " └─▶ "))
        self.assertEqual(sorted(cajas), ["B", "S", "orq"])
        lineas, cajas = self.dibujar(p, ocultos=["orq", "A"])  # el suelto va después: no parece padre de B
        self.assertEqual(([m.titulo_de(it) for it in p.orden], self.rama(lineas, cajas["B"])), (["B", "S"], " └─▶ "))
        self.assertEqual(p.dib_familias([], 200, 500, True, time.time()), [])  # un filtro sin nadie

    def test_lanzados_fuera_de_claude_no_comparten_padre(self):
        lineas, cajas = self.dibujar(self.armar([("A", "sin-padre"), ("B", "sin-padre")]))
        self.assertEqual((cajas["A"][0], cajas["A"][1]), (1, cajas["B"][1]))
        self.assertNotIn("─▶", "".join(lineas))

    def test_conectores_en_el_color_de_la_familia(self):
        p = self.armar([("A", "orq"), ("B", "orq")])
        self.addCleanup(setattr, m, "TTY", m.TTY)
        m.TTY = True
        crudo = p.dib_familias(p.visibles(), 70, 500, True, time.time())
        col = f"\x1b[{m.color_familia(RAIZ)}m"
        for marca in ("├─▶", "└─▶", "│   "):
            self.assertTrue(any(f"{col} {marca}" in l for l in crudo), marca)

    def test_scroll_deja_visible_lo_elegido_y_cuenta_las_filas(self):
        p = self.armar([("A", "orq"), ("B", "orq"), ("C", "orq")], solos=["uno"])
        lineas, cajas = self.dibujar(p, 70, 30)
        self.assertEqual((sorted(cajas), lineas[-1]), (["A", "orq"], "familias: filas 1–2 de 5"))
        p.elegir(3)
        lineas, cajas = self.dibujar(p, 70, 30)
        self.assertEqual((sorted(cajas), lineas[-1]), (["B", "C"], "familias: filas 3–4 de 5"))
        self.assertTrue(lineas[0].endswith("(sigue)"), lineas[0])
        for H in (20, 26, 28, 29, 37, 40, 41):
            for i in range(5):
                with self.subTest(H=H, sel=i):
                    p.sel_sid = None
                    p.elegir(i)
                    lineas, cajas = self.dibujar(p, 70, H)
                    self.assertIn(m.titulo_de(p.orden[i]), cajas)
                    self.assertLessEqual(len(lineas) - 1, max(12, H - 4))

    def test_flechas_arriba_y_abajo_saltan_de_fila_dibujada(self):
        p = self.armar([("A", "orq"), ("B", "orq")], solos=["uno", "dos", "tres"])
        self.dibujar(p)

        def tras(tecla):
            m.entrada(p, tecla)
            return m.titulo_de(p.elegida())
        abajo, arriba, derecha = "\x1b[B", "\x1b[A", "\x1b[C"
        self.assertEqual([tras(k) for k in (abajo, derecha, abajo, arriba)], ["A", "B", "dos", "B"])
        self.assertEqual([tras(k) for k in (arriba, arriba)], ["orq", "orq"])
        rueda = lambda boton: f"\x1b[<{boton};1;1M"
        self.assertEqual([tras(rueda(65)) for _ in range(4)], ["A", "uno", "uno", "uno"])
        self.assertEqual(tras(rueda(64)), "A")
        p.agrupar, p.sel, p.sel_sid = False, 0, None  # sin g, ↓ vuelve a saltar una fila de la grilla
        p.dib_grilla(p.visibles(), 200, 500, True, time.time())
        m.entrada(p, abajo)
        self.assertEqual((p.sel, p._cols), (4, 4))

    def test_una_fila_con_el_padre_igual_al_hijo_no_hace_desaparecer_la_familia(self):
        for sid, nombre in ((RAIZ, "orq"), (HIJO, "A")):
            self.sesion(sid, [{"type": "ai-title", "aiTitle": nombre}, user("x")])
        (self.runs / "padres.tsv").write_text(f"{hace(100)}\t{RAIZ}\t{RAIZ}\timplementar\t/r\n"
                                              f"{hace(90)}\t{RAIZ}\t{HIJO}\timplementar\t/r\n")
        p = m.Panel(30)
        p.recolectar()
        p.agrupar = True
        lineas, cajas = self.dibujar(p)
        self.assertEqual((sorted(cajas), cajas["orq"][0], cajas["A"][0]), (["A", "orq"], 1, 6))
        self.assertIn("■ familia de aaaaaaaa", lineas[0])
        self.assertIn("orq", sin_color(m.render(24)[0]))

    def test_lanzados_fuera_de_claude_no_son_una_familia_llamada_sin_padre(self):
        p = self.armar([("A", "sin-padre"), ("B", "sin-padre")])
        self.assertEqual([it["fam"] for it in p.items], [None, None])
        lineas, _ = self.dibujar(p)
        self.assertNotIn("familia de sin-padr", "\n".join(lineas))
        self.assertIn("↳ lanzado fuera de Claude", "\n".join(lineas))
        p.vista = m.VISTAS.index("mapa")
        self.assertNotIn("sin-padr", sin_color("\n".join(p.pantalla(170, 60))))

    def test_ninguna_zona_de_click_queda_bajo_el_pie(self):
        p = self.armar([("A", "orq"), ("B", "orq"), ("C", "orq")], solos=["uno", "dos"])
        pie = set("mlpn;?q") | {"\r"}
        p.z_usado = True  # sin esto, con poco alto el panel pasa solo a tarjetas compactas
        for H in range(8, 40):
            for sel in range(5):
                with self.subTest(H=H, sel=sel):
                    p.sel_sid, p.sel = None, sel
                    lineas = p.pantalla(70, H)
                    primera_del_pie = min(y for _, _, y, tecla in p.zonas if tecla in pie)
                    self.assertTrue(all(y1 < primera_del_pie for _, _, _, y1, _ in p.rects), (p.rects, primera_del_pie, len(lineas)))
        p.prompt = ["¿Qué buscas?", "", lambda texto_: None]  # con la línea de edición abierta ocupa el lugar del pie
        for H in range(8, 40):
            with self.subTest(H=H, prompt=True):
                lineas = p.pantalla(70, H)
                primera_del_prompt = len(lineas) - len(p.dib_prompt(70)) + 1
                self.assertTrue(all(y1 < primera_del_prompt for _, _, _, y1, _ in p.rects), (p.rects, primera_del_prompt))

    # ── orden estable: la posición no dice el estado, lo dice la tarjeta ──
    # el id de cada uno va al revés de su hora: ordenar por id, por nombre o por actividad no puede dar el mismo resultado
    NOMBRES = {2: "O1", 1: "O2", 3: "A1", 4: "B1", 6: "A2", 5: "B2", 8: "S1", 7: "S2"}

    def mundo_estable(self):
        """O1 (empezó hace 3000 s) con B1 y A1; O2 (2000 s) con A2 y B2; S1 y S2 sin familia. B1 se lanzó antes que A1."""
        sid = {n: f"{k:08x}-1111-0000-0000-000000000000" for k, n in self.NOMBRES.items()}
        self.sid = sid
        empezo = {"O1": 3000, "O2": 2000, "S1": 2500, "S2": 1000, "B1": 2900, "A1": 2800, "A2": 1900, "B2": 1800}
        transcripto = empezo | {"A1": 2000, "B1": 1000, "A2": 500, "B2": 900}  # el transcript de un worker empieza después y en otro orden
        for n, hace_s in transcripto.items():
            self.sesion(sid[n], [{"type": "ai-title", "aiTitle": n}, user("x", ts=hace(hace_s), entry="sdk-cli" if n[0] in "AB" else "cli")], edad_s=10)
        padre = {"B1": "O1", "A1": "O1", "A2": "O2", "B2": "O2"}
        self.filas = [f"{hace(empezo[n])}\t{sid[padre[n]]}\t{sid[n]}\timplementar\t/r\n" for n in ("A2", "B1", "B2", "A1")]
        (self.runs / "padres.tsv").write_text("".join(self.filas))
        p = m.Panel(30)
        p.recolectar()
        p.agrupar = True
        return p

    def orden_visto(self, p):
        p.recolectar()
        p.dib_familias(p.visibles(), 200, 500, True, time.time())
        return [m.titulo_de(it) for it in p.orden]

    def test_el_orden_no_cambia_con_el_estado_ni_con_la_actividad(self):
        p = self.mundo_estable()
        esperado = ["O1", "B1", "A1", "O2", "A2", "B2", "S1", "S2"]
        self.assertEqual(self.orden_visto(p), esperado)
        sid, ahora = self.sid, time.time()
        for n, estado in (("A2", "pregunta"), ("B1", "bloqueado"), ("A1", "terminado")):
            (self.runs / f"{sid[n]}.jsonl").write_text(json.dumps({"structured_output": {"estado": estado, "respuesta": "x"}}) + "\n")
        self.sesion(sid["O2"], [{"type": "ai-title", "aiTitle": "O2"}, user("x", ts=hace(2000)),
                                tool("q1", "AskUserQuestion", {"questions": [{"question": "¿?"}]})])
        for k, n in enumerate(("S2", "B2", "O1", "A1", "S1", "A2", "B1", "O2")):  # el último en escribir cambia a cada vuelta
            f = self.proj / f"{sid[n]}.jsonl"
            os.utime(f, (ahora - 100 + k * 10,) * 2)
        with (self.runs / "padres.tsv").open("a") as fh:  # un reply no cambia cuándo se lanzó
            fh.write(f"{hace(1)}\t{sid['O1']}\t{sid['B1']}\treply\t/r\n")
        self.assertEqual(self.orden_visto(p), esperado)
        self.assertLessEqual({"te pregunta", "pregunta", "bloqueado"}, {it["est"] for it in p.items})  # los estados sí cambiaron

    def test_workers_lanzados_en_el_mismo_segundo_van_en_el_orden_del_registro(self):
        sids = [f"{k:08x}-1111-0000-0000-000000000000" for k in (3, 1, 2)]
        self.sesion(RAIZ, [{"type": "ai-title", "aiTitle": "orq"}, user("x", ts=hace(500))])
        for s, n in zip(sids, "ZXY"):
            self.sesion(s, [{"type": "ai-title", "aiTitle": n}, user("x", ts=hace(100), entry="sdk-cli")])
        ahora = hace(200)
        (self.runs / "padres.tsv").write_text("".join(f"{ahora}\t{RAIZ}\t{s}\timplementar\t/r\n" for s in sids))
        p = m.Panel(30)
        p.agrupar = True
        self.assertEqual(self.orden_visto(p), ["orq", "Z", "X", "Y"])

    def test_familias_de_solo_subagentes_van_por_cuando_empezo_el_orquestador(self):
        sid = {n: f"{k:08x}-1111-0000-0000-000000000000" for k, n in ((2, "viejo"), (1, "nuevo"))}
        for n, hace_s in (("viejo", 3000), ("nuevo", 1000)):
            self.sesion(sid[n], [{"type": "ai-title", "aiTitle": n}, user("x", ts=hace(hace_s))], edad_s=5 if n == "viejo" else 50)
            carpeta = self.proj / sid[n] / "subagents"
            carpeta.mkdir(parents=True)
            (carpeta / f"agent-{n[0]}.jsonl").write_text(json.dumps(user("busca", ts=hace(hace_s - 10))) + "\n")
            (carpeta / f"agent-{n[0]}.meta.json").write_text(json.dumps({"agentType": "Explore", "description": n[0]}))
        p = m.Panel(30)
        p.agrupar = True
        self.assertEqual(self.orden_visto(p), ["viejo", "v", "nuevo", "n"])

    def test_un_agente_que_fue_familia_no_salta_al_final_cuando_termina_su_subagente(self):
        p = self.mundo_estable()
        sub = self.proj / self.sid["S1"] / "subagents"
        sub.mkdir(parents=True)
        (sub / "agent-x.jsonl").write_text(json.dumps(user("busca")) + "\n")
        meta = sub / "agent-x.meta.json"
        meta.write_text(json.dumps({"agentType": "Explore", "description": "x"}))
        con_sub = self.orden_visto(p)
        self.assertEqual(con_sub, ["O1", "B1", "A1", "S1", "x", "O2", "A2", "B2", "S2"])
        meta.write_text(json.dumps({"agentType": "Explore", "finished": True}))
        self.assertEqual(self.orden_visto(p), ["O1", "B1", "A1", "S1", "O2", "A2", "B2", "S2"])


class PreguntaVisible(Base):
    """Si alguien espera tu respuesta, el detalle empieza por la pregunta entera y la tarjeta lo dice."""
    LARGA = "Primera línea. " + "palabra " * 60 + "\nÚltima: FIN"

    def worker(self, estado="pregunta", respuesta=LARGA, vivo=False, reply=False):
        self.sesion(HIJO, [user("tarea", entry="sdk-cli"), texto("ok", entry="sdk-cli")])
        filas = f"{hace(100)}\t{RAIZ}\t{HIJO}\timplementar\t/r\n"
        (self.runs / f"{HIJO}.jsonl").write_text(json.dumps({"structured_output": {"estado": estado, "respuesta": respuesta}}) + "\n")
        if reply:  # encargado después de ese resultado
            filas += f"{hace(-100)}\t{RAIZ}\t{HIJO}\treply\t/r\n"
        (self.runs / "padres.tsv").write_text(filas)
        m.en_curso = lambda: f"claude -p sigue --resume {HIJO}" if vivo else ""
        return self.abrir(HIJO)

    def abrir(self, sid):
        p = m.Panel(30)
        p.recolectar()
        p.detalle = sid
        return p

    def ver(self, p, W=80, H=60, **kw):
        return [sin_color(l).rstrip() for l in p.pantalla(W, H, **(kw or {"interactivo": False}))]

    def bloque(self, lineas):
        """(texto de la pregunta, indicación): lo que va entre el título del bloque y la línea en blanco."""
        self.assertEqual(lineas[2], "Espera tu respuesta")
        fin = lineas.index("", 3 + next(k for k, l in enumerate(lineas[3:]) if l.startswith("→")))
        self.assertLess(fin, next(k for k, l in enumerate(lineas) if "1 pasos" in l))
        return " ".join(lineas[3:fin - 1]).split(), lineas[fin - 1]

    def tarjeta(self, p):
        p.detalle = None
        return "\n".join(self.ver(p, 120, 60))

    def test_worker_que_pregunta_la_muestra_entera_arriba_y_dice_como_contestar(self):
        p = self.worker()
        lineas = self.ver(p)
        palabras, pista = self.bloque(lineas)
        self.assertEqual((palabras, pista), (self.LARGA.split(), "→ r responder"))
        self.assertEqual(sum(l.count("Última: FIN") for l in lineas), 1)  # no se repite en pasos
        self.addCleanup(setattr, m, "TTY", m.TTY)
        m.TTY = True
        crudas = p.pantalla(80, 60, interactivo=False)[2:5]
        self.assertEqual([l.split("m")[0] for l in crudas], ["\x1b[7;1;33", "\x1b[1;33", "\x1b[1;33"])
        m.TTY = False
        tarjeta = self.tarjeta(p)
        self.assertIn("? falta tu respuesta · pregunta", tarjeta)
        self.assertIn("? Primera línea.", tarjeta)
        p.compacto = True
        self.assertIn("? falta tu respuesta", "\n".join(self.ver(p, 120, 60)))

    def test_sesion_que_espera_tu_input_manda_a_su_ventana(self):
        larga = self.LARGA + "\n¿Cuál prefieres?"
        self.sesion("s1", [user("x"), texto(larga)])
        p = self.abrir("s1")
        palabras, pista = self.bloque(self.ver(p))
        self.assertEqual((palabras, pista), (larga.split(), "→ contéstala en su ventana"))
        self.assertIn("? falta tu respuesta · espera tu input", self.tarjeta(p))

    def test_askuserquestion_muestra_todas_las_preguntas_y_opciones(self):
        qs = [{"question": "¿Despliego?", "options": [{"label": "Sí"}, {"label": "No"}]},
              {"question": "¿A qué ambiente?", "options": [{"label": "beta"}]}]
        self.sesion("s1", [user("x"), tool("q1", "AskUserQuestion", {"questions": qs})])
        palabras, pista = self.bloque(self.ver(self.abrir("s1")))
        self.assertEqual(" ".join(palabras), "¿Despliego? - Sí - No ¿A qué ambiente? - beta")
        self.assertEqual(pista, "→ contéstala en su ventana")

    def test_no_aparece_si_no_falta_respuesta(self):
        for caso in ({"estado": "terminado"}, {"estado": "bloqueado"}, {"vivo": True}, {"reply": True}, {"recien": True}):
            with self.subTest(**caso):
                recien = caso.pop("recien", False)
                p = self.worker(**caso)
                if recien:  # lanzado desde el panel y todavía sin proceso a la vista
                    p.replies[HIJO] = (None, None)
                self.assertNotIn("Espera tu respuesta", "\n".join(self.ver(p)))
                self.assertNotIn("falta tu respuesta", self.tarjeta(p))

    def test_no_aparece_tras_un_turno_nuevo(self):
        self.sesion("s1", [user("x"), texto("¿A o B?"), user("A")])
        p = self.abrir("s1")
        self.assertNotIn("Espera tu respuesta", "\n".join(self.ver(p)))
        self.assertNotIn("falta tu respuesta", self.tarjeta(p))
        self.sesion("s2", [user("x"), texto("¿A o B?"), user("A"), {"type": "system", "subtype": "turn_duration"}])
        self.assertNotIn("Espera tu respuesta", "\n".join(self.ver(self.abrir("s2"))))  # la pregunta vieja no vuelve

    def test_pregunta_muy_larga_se_desplaza_y_despues_sigue_la_pestaña(self):
        self.worker(respuesta="\n".join(f"punto {k:02d}" for k in range(60)))
        self.sesion(HIJO, [user("\n".join(f"pedido {k:02d}" for k in range(40)), entry="sdk-cli"), texto("ok", entry="sdk-cli")])
        p = self.abrir(HIJO)
        p.tab = m.TABS.index("prompt")
        vistas = set()
        for vuelta in range(60):
            lineas = self.ver(p, 100, 30, interactivo=True)
            txt = "\n".join(lineas)
            if not vuelta:
                self.assertIn("punto 00", txt)
                self.assertIn("de 60 · ↑↓ desplazar", txt)
                fila = next(k for k, l in enumerate(lineas, 1) if "1 pasos" in l)  # el click en pestañas sigue ahí
                self.assertIn(fila, [y for _, _, y, k in p.zonas if k == "1"])
            self.assertIn("→ r responder", txt)
            vistas |= set(re.findall(r"(?:punto|pedido) \d\d", txt))
            m.entrada(p, "\x1b[B")
        self.assertEqual(len(vistas), 100)
        for _ in range(60):
            m.entrada(p, "\x1b[A")
        self.assertIn("punto 00", "\n".join(self.ver(p, 100, 30, interactivo=True)))

    def con_sesion(self, entradas, edad_s=20):
        self.sesion("s1", entradas, edad_s=edad_s)
        return self.abrir("s1")

    def test_un_turno_terminado_sin_pregunta_no_pide_respuesta(self):
        casos = {"listo": ([user("x"), texto("Listo, hecho.")], 20),
                 "listo hace 3 h": ([user("x"), texto("Listo, hecho.")], 3 * 3600),
                 "solo relleno": ([user("x"), tool("t1", "Bash", {"command": "ls"}), resultado("t1"), texto("No response requested.")], 20),
                 "pregunta ya contestada": ([user("x"), texto("¿A o B?"), user("A"), texto("Listo, hecho.")], 20),
                 "pregunta y después una respuesta": ([user("x"), texto("¿Por qué falló? Porque la clave expiró.")], 20),
                 "pregunta dentro de un bloque de código": ([user("x"), texto("Corre esto:\n```\nls foo?\n```")], 20),
                 "interrumpida": ([user("x"), texto("¿A o B?"), user("[Request interrupted by user]")], 20),
                 "contestada y sin respuesta todavía": ([user("x"), texto("¿A o B?"), user("A"), {"type": "system", "subtype": "turn_duration"}], 20),
                 "bloque de código sin cerrar": ([user("x"), texto("Corre esto:\n```\nls foo?")], 20)}
        for caso, (entradas, edad_s) in casos.items():
            with self.subTest(caso):
                p = self.con_sesion(entradas, edad_s)
                self.assertNotIn("Espera tu respuesta", "\n".join(self.ver(p)))
                self.assertNotIn("falta tu respuesta", self.tarjeta(p))

    def test_un_ultimo_mensaje_que_termina_en_pregunta_si_la_pide(self):
        casos = ["¿Sigo con A o con B?", "Terminé lo de X. ¿Hago también Y?", "¿Cuál prefieres?\n- A\n- B",
                 "¿Cuál prefieres?\n\n1. Opción A\n2. Opción B", "**¿Despliego a beta?**", "¿Despliego? (recomiendo que sí)",
                 "Which one do you prefer?", "¿Sigo?  \n"]
        for texto_ in casos:
            with self.subTest(texto_):
                p = self.con_sesion([user("x"), texto(texto_)])
                palabras, pista = self.bloque(self.ver(p))
                self.assertEqual((palabras, pista), (texto_.split(), "→ contéstala en su ventana"))
                self.assertIn("? falta tu respuesta · espera tu input", self.tarjeta(p))

    def test_plan_que_espera_tu_ok_lleva_el_plan_y_la_marca(self):
        plan = "1. Cambiar X\n2. Correr los tests"
        p = self.con_sesion([user("x"), tool("p1", "ExitPlanMode", {"plan": plan})])
        self.assertEqual(self.bloque(self.ver(p)), (plan.split(), "→ contéstala en su ventana"))
        self.assertIn("? falta tu respuesta · plan: espera OK", self.tarjeta(p))

    def test_la_pista_no_ofrece_r_si_no_hay_delegador(self):
        p = self.worker()
        p.setup["delegador"] = False
        self.assertEqual(self.bloque(self.ver(p))[1], "→ contéstala en su ventana")

    def test_en_la_pestaña_pasos_la_pregunta_larga_se_desplaza_sin_quedarse_pegada(self):
        self.worker(respuesta="\n".join(f"punto {k:02d}" for k in range(60)))
        for tab in ("pasos", "turnos", "conversación"):  # ninguna se desplaza sola
            with self.subTest(tab):
                p = self.abrir(HIJO)
                p.tab = m.TABS.index(tab)
                dibujar = lambda: "\n".join(self.ver(p, 100, 30, interactivo=True))
                primera = lambda: min(int(n) for n in re.findall(r"punto (\d\d)", dibujar()))
                for _ in range(40):
                    m.entrada(p, "\x1b[B")
                    dibujar()
                abajo = primera()
                self.assertGreater(abajo, 20)
                m.entrada(p, "\x1b[A")
                self.assertLess(primera(), abajo)


def python_con_nombre():
    """Un Python al que se le puede poner nombre de proceso: en macOS el python3 del PATH se relanza como Python.app y
    ps deja de mostrar «claude». (Un binario del sistema como /bin/sh no sirve: ps no muestra su entorno.)"""
    directo = Path(sys.prefix) / "Resources/Python.app/Contents/MacOS/Python"
    return str(directo if directo.exists() else sys.executable)


class PadreDeProceso(Maquina):
    """Un claude sin padres.tsv: su padre sale del árbol de procesos o del CLAUDE_CODE_SESSION_ID de su entorno.
    Procesos reales y ps de verdad, que nacen huérfanos para que ningún claude de esta máquina sea su ancestro."""

    def setUp(self):
        super().setUp()
        m.procesos_vivos = self._vivos
        self.scripts = self.tmp / "scripts"
        self.scripts.mkdir()
        py, espera = python_con_nombre(), self.scripts / "espera.py"
        espera.write_text("import time\ntime.sleep(20)\n")
        (self.scripts / "lanzador.py").write_text(
            "import subprocess, sys\n"
            f"subprocess.Popen(['claude', '-I', sys.argv[1], *sys.argv[2:]], executable={py!r}, start_new_session=True)\n")
        # el padre lanza a su hijo a través de un intermedio que no es claude (como el Bash de una sesión);
        # argumentos: id del hijo y el CLAUDE_CODE_SESSION_ID que lleva el hijo en su entorno
        (self.scripts / "intermedio.py").write_text(
            "import os, subprocess, sys, time\n"
            f"subprocess.Popen(['claude', '-I', {str(espera)!r}, '--resume', sys.argv[1]], executable={py!r},\n"
            "                 env={**os.environ, 'CLAUDE_CODE_SESSION_ID': sys.argv[2]})\n"
            "time.sleep(20)\n")
        (self.scripts / "padre.py").write_text(
            "import subprocess, sys, time\n"
            f"subprocess.Popen([{sys.executable!r}, '-I', {str(self.scripts / 'intermedio.py')!r}, sys.argv[1], sys.argv[2]])\n"
            "time.sleep(20)\n")
        self.addCleanup(self.matar)

    def propios(self):
        ps = subprocess.run(["ps", "-axww", "-o", "pid=,args="], capture_output=True, text=True).stdout
        return [(int(ln.split(None, 1)[0]), ln) for ln in ps.splitlines() if str(self.scripts) in ln]

    def matar(self):
        for pid, _ in self.propios():
            try:
                os.kill(pid, 15)
            except OSError:
                pass

    def lanzar(self, script, *args, **entorno):
        env = {k: v for k, v in os.environ.items() if k != "CLAUDE_CODE_SESSION_ID"} | entorno
        subprocess.run([sys.executable, "-I", str(self.scripts / "lanzador.py"), str(self.scripts / script), *args], env=env, check=True)

    def esperar(self, *sids):
        for _ in range(100):
            if all(any(sid in ln for _, ln in self.propios()) for sid in sids):
                return
            time.sleep(0.05)
        self.fail(f"no aparecieron los procesos de {sids}: {self.propios()}")

    def items(self):
        return {it["sid"]: it for it in m.Panel(30).recolectar()}

    def test_el_hijo_de_un_claude_cuelga_de_el_por_el_arbol(self):
        self.sesion(RAIZ, [user("orquesta")])
        self.sesion(HIJO, [user("trabaja", entry="sdk-cli")])
        self.lanzar("padre.py", HIJO, HIJO2, "--resume", RAIZ)  # el entorno del hijo apunta a otra sesión: manda el árbol
        self.esperar("espera.py")  # el hijo, que nace después que su padre (la línea del padre ya trae ambos ids)
        its = self.items()
        self.assertEqual((its[HIJO]["padre"], its[HIJO]["fam"], its[RAIZ]["fam"], its[RAIZ]["padre"]), (RAIZ, RAIZ, RAIZ, None))
        self.assertEqual((its[HIJO]["worker"], its[HIJO]["tipo"]), (False, "headless"))  # sin padres.tsv no hay resultados de delegate

    @SOLO_MACOS_PS_E
    def test_el_hijo_con_session_id_en_el_entorno_cuelga_de_esa_sesion(self):
        self.sesion(RAIZ, [user("orquesta")])
        self.sesion(HIJO, [user("trabaja", entry="sdk-cli")])
        self.lanzar("espera.py", "--resume", HIJO, CLAUDE_CODE_SESSION_ID=RAIZ)
        self.esperar(HIJO)
        its = self.items()
        self.assertEqual((its[HIJO]["padre"], its[HIJO]["fam"]), (RAIZ, RAIZ))

    @SOLO_MACOS_PS_E
    def test_el_id_del_hijo_sale_de_sessions_pid_json_si_no_trae_flag(self):
        self.sesion(RAIZ, [user("orquesta")])
        self.sesion(HIJO, [user("trabaja", entry="sdk-cli")])
        self.lanzar("espera.py", CLAUDE_CODE_SESSION_ID=RAIZ)
        self.esperar("espera.py")
        (pid, _), = self.propios()
        self.viva(self.s_dir, HIJO, pid=pid)
        self.assertEqual(self.items()[HIJO]["padre"], RAIZ)

    def test_el_origen_del_padre_dice_de_donde_se_supo_y_viaja_en_el_json(self):
        self.sesion(RAIZ, [user("orquesta")])
        self.sesion(HIJO, [user("trabaja", entry="sdk-cli")])
        self.lanzar("padre.py", HIJO, HIJO2, "--resume", RAIZ)
        self.esperar("espera.py")
        p = m.Panel(30)
        items = {it["sid"]: it for it in p.recolectar()}
        self.assertEqual((items[HIJO]["padre"], items[HIJO]["padre_origen"], items[RAIZ]["padre_origen"]), (RAIZ, "process", None))
        self.assertEqual({s["id"]: s["padre_origen"] for s in m.snapshot(p)["sesiones"]}, {HIJO: "process", RAIZ: None})

    @SOLO_MACOS_PS_E
    def test_el_padre_que_sale_del_entorno_tiene_origen_env(self):
        self.sesion(RAIZ, [user("orquesta")])
        self.sesion(HIJO, [user("trabaja", entry="sdk-cli")])
        self.lanzar("espera.py", "--resume", HIJO, CLAUDE_CODE_SESSION_ID=RAIZ)
        self.esperar(HIJO)
        self.assertEqual(self.items()[HIJO]["padre_origen"], "env")

    def test_el_padre_de_padres_tsv_tiene_origen_registry_aunque_el_proceso_diga_otro(self):
        self.sesion(RAIZ, [user("orquesta")])
        self.sesion(HIJO2, [user("otro orquestador")])
        self.sesion(HIJO, [user("trabaja", entry="sdk-cli")])
        (self.runs / "padres.tsv").write_text(f"{hace(100)}\t{HIJO2}\t{HIJO}\timplementar\t/r\n")
        self.lanzar("padre.py", HIJO, HIJO2, "--resume", RAIZ)
        self.esperar("espera.py")
        it = self.items()[HIJO]
        self.assertEqual((it["padre"], it["padre_origen"]), (HIJO2, "registry"))

    def test_padres_tsv_gana_sobre_el_proceso(self):
        self.sesion(RAIZ, [user("orquesta")])
        self.sesion(HIJO2, [user("otro orquestador")])
        self.sesion(HIJO, [user("trabaja", entry="sdk-cli")])
        (self.runs / "padres.tsv").write_text(f"{hace(100)}\t{HIJO2}\t{HIJO}\timplementar\t/r\n")
        self.lanzar("espera.py", "--resume", HIJO, CLAUDE_CODE_SESSION_ID=RAIZ)
        self.esperar(HIJO)
        it = self.items()[HIJO]
        self.assertEqual((it["padre"], it["worker"]), (HIJO2, True))

    def test_si_padres_tsv_y_el_proceso_dicen_el_mismo_padre_el_origen_es_el_registro(self):
        self.sesion(RAIZ, [user("orquesta")])
        self.sesion(HIJO, [user("trabaja", entry="sdk-cli")])
        (self.runs / "padres.tsv").write_text(f"{hace(100)}\t{RAIZ}\t{HIJO}\timplementar\t/r\n")
        self.lanzar("padre.py", HIJO, HIJO2, "--resume", RAIZ)
        self.esperar("espera.py")
        it = self.items()[HIJO]
        self.assertEqual((it["padre"], it["padre_origen"]), (RAIZ, "registry"))

    def test_sin_ancestro_ni_entorno_no_se_inventa_un_padre(self):
        self.sesion(RAIZ, [user("orquesta")])
        self.sesion(HIJO, [user("trabaja", entry="sdk-cli")])
        self.lanzar("espera.py", "--resume", HIJO)
        self.esperar(HIJO)
        its = self.items()
        self.assertEqual((its[HIJO]["padre"], its[HIJO]["fam"]), (None, None))

    def test_un_prompt_que_cita_la_variable_no_es_su_entorno(self):
        self.sesion(RAIZ, [user("orquesta")])
        self.sesion(HIJO, [user("trabaja", entry="sdk-cli")])
        self.lanzar("espera.py", f"CLAUDE_CODE_SESSION_ID={RAIZ}", "--resume", HIJO)
        self.esperar(HIJO)
        self.assertIsNone(self.items()[HIJO]["padre"])

    def test_un_claude_con_el_mismo_id_que_su_ancestro_no_cuelga_de_si_mismo(self):
        self.sesion(RAIZ, [user("trabaja", entry="sdk-cli")])
        self.lanzar("padre.py", RAIZ, RAIZ, "--resume", RAIZ)
        self.esperar("espera.py")  # el hijo, que nace después que su padre
        self.assertIsNone(self.items()[RAIZ]["padre"])

    def test_el_id_de_los_argumentos_ignora_lo_que_cita_el_prompt(self):
        sid = "cccccccc-0000-0000-0000-000000000000"
        for args, esperado in ((f"claude -p x --output-format json --resume {sid} --model sonnet", sid),
                               (f"claude -p mira --resume {sid} y sigue con otra cosa", None),
                               (f"claude -p cita --resume {RAIZ} y luego --session-id {sid}", sid),
                               ("claude -p sin ids", None), ("claude --resume un-nombre", None)):
            with self.subTest(args=args):
                self.assertEqual(m.sid_de_args(args), esperado)

    def test_una_sesion_no_es_su_propio_padre(self):
        self.sesion(HIJO, [user("trabaja", entry="sdk-cli")])
        self.lanzar("espera.py", "--resume", HIJO, CLAUDE_CODE_SESSION_ID=HIJO)
        self.esperar(HIJO)
        self.assertIsNone(self.items()[HIJO]["padre"])


FIXTURE_AGENTES = REPO / "tests" / "fixtures" / "agents.json"  # salida de `claude agents --json`, anonimizada
OCUPADO, ESPERA_PERMISO, QUIETO = (f"11110000-aaaa-4000-8000-00000000000{n}" for n in (1, 2, 3))


class VistaDeAgentes(Maquina):
    """`claude agents --json` como fuente de estado y nombre. Un `claude` falso en el PATH imprime el fixture."""

    def setUp(self):
        super().setUp()
        self.log = self.tmp / "llamadas"
        self.bueno = (f'echo "$CLAUDE_CONFIG_DIR|$*" >> "{self.log}"\n'
                      f'if [ "$1 $2" = "agents --json" ]; then cat "{FIXTURE_AGENTES}"; else exit 0; fi')
        self.falso(self.bueno)
        self.sesion(OCUPADO, [user("trabaja"), tool("t1", "Read")])
        self.sesion(ESPERA_PERMISO, [user("trabaja")])
        self.sesion(QUIETO, [user("x"), texto("listo")])

    def falso(self, cuerpo):
        self.programa("claude", cuerpo)

    def panel(self):
        p = m.Panel(30)
        p.agentes.esperar(p.setup["cuentas"])
        p.recolectar()
        return p

    def estados(self, p):
        return {it["sid"]: (it["est"], it["grupo"]) for it in p.items}

    def test_waiting_del_agent_view_marca_te_necesita_y_lo_demas_no_cambia(self):
        p = self.panel()
        est = self.estados(p)
        self.assertEqual(est[ESPERA_PERMISO], ("te necesita · permission prompt", 0))
        self.assertEqual(est[OCUPADO], ("ejecutando Read", 1))
        self.assertEqual(est[QUIETO], ("en reposo", 4))
        self.assertTrue(any(ESPERA_PERMISO[:8] in e["texto"] for e in p.bandeja()))

    def test_el_nombre_del_agent_view_es_el_ultimo_recurso_para_titular(self):
        self.sesion(OCUPADO, [{"type": "ai-title", "aiTitle": "Arreglar el login"}, user("trabaja")])
        self.sesion(QUIETO, [{"type": "permission-mode", "permissionMode": "default"}])  # sin pedido ni título
        titulos = {it["sid"]: m.titulo_de(it) for it in self.panel().items}
        self.assertEqual(titulos, {OCUPADO: "Arreglar el login", ESPERA_PERMISO: "trabaja", QUIETO: "api-3c"})  # ai-title > pedido > name

    def test_un_nombre_que_no_es_texto_no_se_usa(self):
        self.sesion(QUIETO, [{"type": "permission-mode", "permissionMode": "default"}])
        self.falso(f'echo \'[{{"sessionId": "{QUIETO}", "name": 5, "status": "idle"}}]\'')
        it = self.panel()._por_sid[QUIETO]
        self.assertEqual(m.titulo_de(it), QUIETO[:8])

    def test_una_lectura_vieja_del_agent_view_ya_no_marca(self):
        os.utime(self.proj / f"{ESPERA_PERMISO}.jsonl", (time.time() - 120, time.time() - 120))  # más vieja que la lectura vieja
        p = self.panel()
        self.assertEqual(self.estados(p)[ESPERA_PERMISO][1], 0)
        p.agentes.datos = {k: (ts - m.AGENTES_VIGENCIA_S - 5, f) for k, (ts, f) in p.agentes.datos.items()}
        p.recolectar()
        self.assertEqual(self.estados(p)[ESPERA_PERMISO], ("pensando", 1))

    def aviso_del_hook(self, sid, hace_s=5):
        m.ESTADO.mkdir(parents=True, exist_ok=True)
        with (m.ESTADO / "eventos.jsonl").open("a") as f:
            f.write(json.dumps({"ts": time.time() - hace_s, "sid": sid, "evento": "Notification", "tipo": "permission_prompt"}) + "\n")

    def test_un_aviso_del_hook_no_se_pega_si_el_agent_view_ya_la_vio_trabajando(self):
        f = self.proj / f"{OCUPADO}.jsonl"
        os.utime(f, (time.time() - 20, time.time() - 20))
        self.aviso_del_hook(OCUPADO)  # el agent view dice busy y leyó después del aviso
        self.assertEqual(self.estados(self.panel())[OCUPADO], ("ejecutando Read", 1))

    def test_el_agent_view_que_sigue_diciendo_waiting_mantiene_el_aviso(self):
        os.utime(self.proj / f"{ESPERA_PERMISO}.jsonl", (time.time() - 60, time.time() - 60))
        self.aviso_del_hook(ESPERA_PERMISO)
        self.assertEqual(self.estados(self.panel())[ESPERA_PERMISO][1], 0)

    def test_lo_consulta_una_vez_por_cuenta_con_su_carpeta_y_no_mas_seguido_que_el_intervalo(self):
        p = self.panel()
        cuentas = p.setup["cuentas"]
        p.agentes.esperar(cuentas)  # dentro del intervalo: no vuelve a lanzar nada
        llamadas = self.log.read_text().splitlines()
        self.assertEqual(sorted(llamadas), sorted(["|agents --json", f"{self.s_dir}|agents --json"]))
        p.agentes.ultimo = 0.0  # pasó el intervalo
        p.agentes.esperar(cuentas)
        self.assertEqual(len(self.log.read_text().splitlines()), 4)

    def test_la_lectura_vieja_no_pisa_una_sesion_que_ya_avanzo(self):
        p = self.panel()
        f = self.sesion(ESPERA_PERMISO, [user("trabaja"), tool("t2", "Bash"), resultado("t2")])
        os.utime(f, (time.time() + 30, time.time() + 30))
        p.recolectar()
        self.assertEqual(self.estados(p)[ESPERA_PERMISO][0], "pensando")

    def test_una_lectura_que_falla_no_borra_la_buena_de_esa_cuenta(self):
        self.addCleanup(setattr, m, "AGENTES_MAX_S", m.AGENTES_MAX_S)
        m.AGENTES_MAX_S = 0.3
        for nombre, cuerpo in (("sale con error", "exit 2"), ("no es JSON", 'echo "no soy json"'), ("tarda", "exec sleep 5")):
            with self.subTest(nombre):
                self.falso(self.bueno)
                p = self.panel()
                self.falso(cuerpo)
                p.agentes.ultimo = 0.0
                p.agentes.esperar(p.setup["cuentas"])
                p.recolectar()
                self.assertEqual(self.estados(p)[ESPERA_PERMISO], ("te necesita · permission prompt", 0))

    def degradado(self, p):
        self.assertEqual(p.agentes.datos, {})
        self.assertEqual(self.estados(p)[ESPERA_PERMISO], ("pensando", 1))

    def test_sin_claude_agents_nada_se_rompe(self):
        for nombre, cuerpo in (("el subcomando no existe", 'echo "error: unknown command agents" >&2; exit 2'),
                               ("salida que no es JSON", 'echo "no soy json"'),
                               ("JSON que no es una lista", 'echo \'{"agents": []}\''),
                               ("filas sin sessionId", 'echo \'[{"pid": 1}, 3, "x"]\''),
                               ("nada", "exit 0")):
            with self.subTest(nombre):
                self.falso(cuerpo)
                self.degradado(self.panel())

    def test_sin_claude_en_el_path_tampoco(self):
        (self.bin / "claude").unlink()
        self.degradado(self.panel())

    def test_un_comando_que_tarda_se_corta_y_se_degrada(self):
        self.falso("exec sleep 5")
        self.addCleanup(setattr, m, "AGENTES_MAX_S", m.AGENTES_MAX_S)
        m.AGENTES_MAX_S = 0.3
        t0 = time.time()
        self.degradado(self.panel())
        self.assertLess(time.time() - t0, 4)


class BypassSinGuard(Maquina):
    """Una sesión en bypassPermissions sin ningún hook PreToolUse que declare su cuenta o su proyecto."""
    PRE = {"hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": "true"}]}]}}

    def setUp(self):
        super().setUp()
        self.cwd = self.tmp / "proyecto"
        (self.cwd / ".claude").mkdir(parents=True)

    def bypass(self, modo="bypassPermissions", owner=UUID_P):
        self.sesion(RAIZ, [dueno(owner), user("x", cwd=str(self.cwd)), {"type": "permission-mode", "permissionMode": modo}])
        p = m.Panel(30)
        p.recolectar()
        return p, p._por_sid[RAIZ]

    def escribir(self, f, datos):
        f.write_text(datos if isinstance(datos, str) else json.dumps(datos))

    def test_bypass_sin_ningun_hook_alarma_en_tarjeta_y_salud(self):
        p, it = self.bypass()
        self.assertIn("bypass sin guard", it["alarmas"])
        self.assertIn("bypass sin guard", sin_color("\n".join(l for l, _ in p.lineas_de(it, time.time())[2])))
        self.assertIn(f"{RAIZ[:8]} bypass sin guard", p.salud())

    def test_un_PreToolUse_en_cualquiera_de_los_cuatro_archivos_quita_la_alarma(self):
        for donde in (self.p_dir / "settings.json", self.p_dir / "settings.local.json",
                      self.cwd / ".claude" / "settings.json", self.cwd / ".claude" / "settings.local.json"):
            with self.subTest(donde=donde.relative_to(self.tmp).as_posix()):
                self.escribir(donde, self.PRE)
                _, it = self.bypass()
                self.assertNotIn("bypass sin guard", it["alarmas"])
                donde.unlink()

    def test_lo_que_no_es_un_PreToolUse_declarado_no_cuenta(self):
        casos = {"otro evento": {"hooks": {"Stop": [{"hooks": []}]}}, "lista vacía": {"hooks": {"PreToolUse": []}},
                 "sin hooks": {"permissions": {}}, "JSON roto": "{no es json", "no es un objeto": "[1, 2]"}
        for nombre, datos in casos.items():
            with self.subTest(nombre):
                self.escribir(self.p_dir / "settings.json", datos)
                self.assertIn("bypass sin guard", self.bypass()[1]["alarmas"])

    def test_el_proyecto_es_donde_empezo_la_sesion_aunque_luego_baje_a_una_subcarpeta(self):
        self.escribir(self.cwd / ".claude" / "settings.json", self.PRE)
        sub = self.cwd / "pkg"
        sub.mkdir()
        self.sesion(RAIZ, [dueno(UUID_P), user("x", cwd=str(self.cwd)), {"type": "permission-mode", "permissionMode": "bypassPermissions"},
                           user("y", cwd=str(sub))])
        p = m.Panel(30)
        p.recolectar()
        self.assertNotIn("bypass sin guard", p._por_sid[RAIZ]["alarmas"])

    def test_el_guard_de_otra_cuenta_no_cubre_a_esta(self):
        self.escribir(self.s_dir / "settings.json", self.PRE)
        self.assertIn("bypass sin guard", self.bypass()[1]["alarmas"])
        self.assertNotIn("bypass sin guard", self.bypass(owner=UUID_S)[1]["alarmas"])

    def test_sin_bypass_o_sin_saber_la_cuenta_no_hay_alarma(self):
        for nombre, kw in (("modo default", {"modo": "default"}), ("cuenta desconocida", {"owner": "uuid-nadie"})):
            with self.subTest(nombre):
                self.assertNotIn("bypass sin guard", self.bypass(**kw)[1]["alarmas"])

    def test_no_escribe_nada_en_tus_settings(self):
        self.escribir(self.p_dir / "settings.json", self.PRE)
        antes = (self.p_dir / "settings.json").read_text()
        self.bypass()
        self.assertEqual((self.p_dir / "settings.json").read_text(), antes)
        self.assertEqual(sorted(f.name for f in self.cwd.glob(".claude/*")), [])


class PermisosDelEstado(Base):
    """Ahí viven logs de ssh, eventos y resúmenes: solo su dueño los lee (carpeta 0700, archivos 0600), también si la
    carpeta ya existía abierta."""

    ARCHIVOS = ("eventos.jsonl", "cuentas.json", "ventanas.json", "resumen.json", "panel.json", "ssh-detener-<id>.log",
                "reply-<id>.pid", "primer-arranque")

    def escritores(self, estado):
        """Qué escribe cada archivo de ESTADO; cada uno deja el suyo en `estado`."""
        bin_ = self.tmp / "claude-bin"
        (bin_ / "ssh").write_text("#!/bin/sh\nexit 0\n")
        (bin_ / "delegate").write_text("#!/bin/sh\nexit 0\n")
        for f in ("ssh", "delegate"):
            (bin_ / f).chmod(0o755)
        (self.runs / "padres.tsv").write_text(f"2026-12-08T10:00:00Z\t{RAIZ}\t{HIJO}\timplementar\t/r\n")
        resumenes = m.Resumenes({"cuentas": []})
        resumenes.datos = {HIJO: {"mtime": 1.0, "t": 2.0, "texto": "x"}}

        def panel():
            p = m.Panel(30)
            p.setup["maquinas"] = [{"nombre": "srv", "ssh": "u@srv.example", "cada_s": 30}]
            return p

        def por_ssh():
            p = panel()
            p.lanzar_ssh({"sid": HIJO, "maquina": "srv"}, ["jaiv", "detener", HIJO], p.detenciones, "detener")
            p.detenciones[HIJO][0].wait(timeout=10)

        def responder():
            lanzados, real = [], m.subprocess.Popen
            with contextlib.redirect_stdout(io.StringIO()), \
                    mock.patch.object(m.subprocess, "Popen", side_effect=lambda *a, **k: lanzados.append(real(*a, **k)) or lanzados[-1]):
                self.assertEqual(m.responder_cmd(HIJO, "hola"), 0)
            for proc in lanzados:  # el delegate de mentira sale solo: se recoge para no dejarlo suelto
                proc.wait(timeout=10)

        def primer_arranque():
            with mock.patch.object(m, "TTY", True), mock.patch.object(m.sys, "stdin", types.SimpleNamespace(isatty=lambda: True)), \
                    mock.patch.object(m, "doctor"), mock.patch("builtins.input", return_value=""):
                m.primer_arranque()
        return {"eventos.jsonl": lambda: subprocess.run(
                    [sys.executable, "-I", SCRIPT, "hook"], input=json.dumps({"session_id": RAIZ, "hook_event_name": "Stop"}).encode(),
                    check=True, env={"HOME": str(estado.parents[2]), "PATH": os.environ["PATH"]}),
                "cuentas.json": lambda: m.cuentas(m.setup()["cuentas"]),
                "ventanas.json": lambda: m.anota_ventana("opus-5-5", 300_000),
                "resumen.json": resumenes.guardar,
                "panel.json": lambda: panel().guardar_preferencias(),
                "ssh-detener-<id>.log": por_ssh,
                "reply-<id>.pid": responder,
                "primer-arranque": primer_arranque}

    def modos(self, estado):
        return {f.relative_to(estado).as_posix(): stat.S_IMODE(f.stat().st_mode) for f in estado.rglob("*")} \
            | {".": stat.S_IMODE(estado.stat().st_mode)}

    def test_carpeta_nueva_0700_y_archivos_0600_y_una_carpeta_abierta_se_corrige(self):
        for nombre in self.ARCHIVOS:
            for abierta in (False, True):
                with self.subTest(archivo=nombre, carpeta_abierta=abierta):
                    estado = self.tmp / f"{abierta}-{nombre.replace('<', '').replace('>', '')}/.local/state/jaiv"
                    m.ESTADO = estado
                    if abierta:
                        estado.mkdir(parents=True)
                        estado.chmod(0o755)
                    self.escritores(estado)[nombre]()
                    modos = self.modos(estado)
                    self.assertGreater(len(modos), 1)  # el escritor dejó algo
                    self.assertEqual(modos.pop("."), 0o700)
                    self.assertEqual(set(modos.values()), {0o600}, modos)

    def test_un_archivo_que_ya_existia_abierto_vuelve_a_0600_al_reescribirse(self):
        m.ESTADO = self.tmp / "estado"
        m.ESTADO.mkdir()
        for nombre in ("ventanas.json", "panel.json"):
            (m.ESTADO / nombre).write_text("{}")
            (m.ESTADO / nombre).chmod(0o644)
        m.anota_ventana("opus-5-5", 300_000)
        p = m.Panel(30)
        p.guardar_preferencias()
        self.assertEqual({n: stat.S_IMODE((m.ESTADO / n).stat().st_mode) for n in ("ventanas.json", "panel.json")},
                         {"ventanas.json": 0o600, "panel.json": 0o600})


class HookDeEventos(Base):
    """`jaiv hook`: el JSON de un hook de Claude Code entra por stdin y queda una línea en eventos.jsonl.
    Se ejecuta el script de verdad, con un HOME de mentira."""

    def setUp(self):
        super().setUp()
        self.home = self.tmp / "hook-home"
        self.home.mkdir()
        self.archivo = self.home / ".local/state/jaiv/eventos.jsonl"

    def hook(self, stdin, home=None):
        return subprocess.run([sys.executable, "-I", SCRIPT, "hook"], input=stdin if isinstance(stdin, bytes) else stdin.encode(),
                              capture_output=True, env={"HOME": str(home or self.home), "PATH": os.environ["PATH"]})

    def lineas(self):
        return [json.loads(ln) for ln in self.archivo.read_text().splitlines()] if self.archivo.exists() else []

    def test_notification_valida_deja_una_linea_y_sale_0(self):
        r = self.hook(json.dumps({"session_id": RAIZ, "transcript_path": "/x.jsonl", "cwd": "/r", "permission_mode": "default",
                                  "hook_event_name": "Notification", "message": "Claude needs your permission to use Bash",
                                  "title": "Permission needed", "notification_type": "permission_prompt"}))
        self.assertEqual((r.returncode, r.stdout), (0, b""))
        (ev,) = self.lineas()
        self.assertEqual((ev["sid"], ev["evento"], ev["tipo"]), (RAIZ, "Notification", "permission_prompt"))
        self.assertLess(abs(ev["ts"] - time.time()), 30)

    def test_stop_tambien_se_anota_y_agrega_al_final(self):
        self.hook(json.dumps({"session_id": RAIZ, "hook_event_name": "Notification", "notification_type": "idle_prompt"}))
        self.hook(json.dumps({"session_id": HIJO, "hook_event_name": "Stop", "stop_hook_active": False}))
        self.assertEqual([(e["sid"], e["evento"]) for e in self.lineas()], [(RAIZ, "Notification"), (HIJO, "Stop")])

    def test_lo_que_no_sirve_sale_0_y_no_escribe(self):
        casos = {"vacío": "", "no es JSON": "{roto", "una lista": "[1]", "un número": "3", "sin session_id": '{"hook_event_name": "Stop"}',
                 "session_id no es texto": '{"session_id": 5, "hook_event_name": "Stop"}',
                 "evento que no vigilamos": json.dumps({"session_id": RAIZ, "hook_event_name": "PreToolUse"}),
                 "bytes que no son UTF-8": b"\xff\xfe\x00"}
        for nombre, entrada in casos.items():
            with self.subTest(nombre):
                r = self.hook(entrada)
                self.assertEqual((r.returncode, r.stdout), (0, b""), r.stderr)
                self.assertEqual(self.lineas(), [])

    def test_si_no_puede_escribir_igual_sale_0(self):
        roto = self.tmp / "no-es-una-carpeta"
        roto.write_text("x")  # HOME es un archivo: no se puede crear ~/.local/state
        r = self.hook(json.dumps({"session_id": RAIZ, "hook_event_name": "Stop"}), home=roto)
        self.assertEqual((r.returncode, r.stdout), (0, b""))


    def evento(self, sid, ts=None):
        return json.dumps({"ts": ts or time.time(), "sid": sid, "evento": "Notification", "tipo": "permission_prompt"}) + "\n"

    def test_pasado_el_tope_eventos_rota_a_un_1_y_los_recientes_se_siguen_leyendo(self):
        m.ESTADO = self.archivo.parent
        m.ESTADO.mkdir(parents=True)
        relleno = json.dumps({"ts": 1.0, "sid": HIJO2, "evento": "Stop", "tipo": None}) + "\n"
        self.archivo.write_text(relleno * (1_100_000 // len(relleno)) + self.evento(RAIZ))  # el aviso reciente, al final
        self.hook(json.dumps({"session_id": HIJO, "hook_event_name": "Notification", "notification_type": "permission_prompt"}))
        anterior = self.archivo.with_name("eventos.jsonl.1")
        self.assertLess(self.archivo.stat().st_size, 1000)
        self.assertGreater(anterior.stat().st_size, 1_000_000)
        self.assertEqual(sorted(m.eventos_hook()), sorted([RAIZ, HIJO]))  # el de antes de rotar y el de después

    def test_si_la_rotacion_falla_el_evento_se_escribe_igual(self):
        self.archivo.parent.mkdir(parents=True)
        relleno = json.dumps({"ts": 1.0, "sid": HIJO2, "evento": "Stop", "tipo": None}) + "\n"
        self.archivo.write_text(relleno * (1_100_000 // len(relleno)))
        (self.archivo.with_name("eventos.jsonl.1") / "ocupado").mkdir(parents=True)  # el replace no puede pisar una carpeta con cosas
        r = self.hook(json.dumps({"session_id": RAIZ, "hook_event_name": "Stop"}))
        self.assertEqual(r.returncode, 0)
        self.assertEqual(self.lineas()[-1]["sid"], RAIZ)

    def test_hooks_concurrentes_en_el_tope_no_pierden_ningun_evento(self):
        self.archivo.parent.mkdir(parents=True)
        relleno = json.dumps({"ts": 1.0, "sid": HIJO2, "evento": "Stop", "tipo": None}) + "\n"
        for ronda in range(3):
            self.archivo.write_text(relleno * (1_100_000 // len(relleno)))  # justo pasado el tope: el primero rota y los demás compiten
            self.archivo.with_name("eventos.jsonl.1").unlink(missing_ok=True)
            sids = [f"{ronda:02d}{n:02d}0000-0000-4000-8000-000000000000" for n in range(40)]
            procesos = [subprocess.Popen([sys.executable, "-I", SCRIPT, "hook"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                         env={"HOME": str(self.home), "PATH": os.environ["PATH"]}) for _ in sids]
            time.sleep(1)  # todos arrancados y esperando su stdin: así salen a la vez
            for proceso, sid in zip(procesos, sids):
                proceso.stdin.write(json.dumps({"session_id": sid, "hook_event_name": "Stop"}).encode())
                proceso.stdin.close()
            for proceso in procesos:
                proceso.wait(timeout=30)
                proceso.stdout.close()
            guardados = {json.loads(ln)["sid"] for f in (self.archivo, self.archivo.with_name("eventos.jsonl.1"))
                         if f.exists() for ln in f.read_text().splitlines()}
            self.assertEqual(set(sids) - guardados, set(), f"ronda {ronda}")

    def test_un_hook_que_vio_el_archivo_grande_no_rota_el_nuevo_que_otro_ya_dejo(self):
        """Dos hooks ven el archivo grande; el primero rota. El segundo, que esperaba, no debe volver a rotar: pisaría el .1
        (con los eventos que llegaron entre medio) por un archivo chico."""
        self.archivo.parent.mkdir(parents=True)
        relleno = json.dumps({"ts": 1.0, "sid": HIJO2, "evento": "Stop", "tipo": None}) + "\n"
        self.archivo.write_text(relleno * (1_100_000 // len(relleno)))
        with (self.archivo.parent / "eventos.lock").open("a") as candado:
            fcntl.flock(candado, fcntl.LOCK_EX)  # el hook que está rotando
            segundo = subprocess.Popen([sys.executable, "-I", SCRIPT, "hook"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                       env={"HOME": str(self.home), "PATH": os.environ["PATH"]})
            segundo.stdin.write(json.dumps({"session_id": HIJO, "hook_event_name": "Stop"}).encode())
            segundo.stdin.close()
            time.sleep(1)
            self.assertIsNone(segundo.poll())  # espera su turno
            self.archivo.rename(self.archivo.with_name("eventos.jsonl.1"))  # el primero terminó de rotar
            self.archivo.write_text(self.evento(RAIZ))
        segundo.wait(timeout=30)
        segundo.stdout.close()
        self.assertGreater(self.archivo.with_name("eventos.jsonl.1").stat().st_size, 1_000_000)  # el .1 grande sigue ahí
        self.assertEqual([e["sid"] for e in self.lineas()], [RAIZ, HIJO])

    def test_bajo_el_tope_eventos_no_rota(self):
        self.archivo.parent.mkdir(parents=True)
        self.archivo.write_text(self.evento(RAIZ) * 3)
        self.hook(json.dumps({"session_id": HIJO, "hook_event_name": "Stop"}))
        self.assertFalse(self.archivo.with_name("eventos.jsonl.1").exists())
        self.assertEqual(len(self.lineas()), 4)

    def test_el_hook_deja_la_carpeta_de_estado_en_0700_y_eventos_en_0600_tambien_si_existian_abiertos(self):
        self.archivo.parent.mkdir(parents=True)
        self.archivo.parent.chmod(0o755)
        self.archivo.write_text("")
        self.archivo.chmod(0o644)
        self.hook(json.dumps({"session_id": RAIZ, "hook_event_name": "Stop"}))
        self.assertEqual((stat.S_IMODE(self.archivo.parent.stat().st_mode), stat.S_IMODE(self.archivo.stat().st_mode)), (0o700, 0o600))


class TeNecesitaPorEvento(Base):
    """El hook Notification marca la tarjeta «te necesita» al instante, hasta que la sesión sigue o el aviso caduca."""

    def setUp(self):
        super().setUp()
        self.home = self.tmp / "hook-home"
        self.home.mkdir()
        m.ESTADO = self.home / ".local/state/jaiv"

    def hook(self, sid, evento="Notification", tipo="permission_prompt"):
        datos = {"session_id": sid, "hook_event_name": evento, **({"notification_type": tipo} if evento == "Notification" else {})}
        subprocess.run([sys.executable, "-I", SCRIPT, "hook"], input=json.dumps(datos), text=True, check=True,
                       env={"HOME": str(self.home), "PATH": os.environ["PATH"]})

    def anotar(self, sid, ts, evento="Notification", tipo="permission_prompt"):
        m.ESTADO.mkdir(parents=True, exist_ok=True)
        with (m.ESTADO / "eventos.jsonl").open("a") as f:
            f.write(json.dumps({"ts": ts, "sid": sid, "evento": evento, "tipo": tipo}) + "\n")

    def item(self, sid=RAIZ):
        p = m.Panel(30)
        p.recolectar()
        return p, p._por_sid[sid]

    def test_permiso_pendiente_es_te_necesita_y_va_a_la_bandeja_y_a_los_avisos(self):
        self.sesion(RAIZ, [user("trabaja")], edad_s=30)
        self.hook(RAIZ)
        p, it = self.item()
        self.assertEqual((it["est"], it["grupo"]), ("te necesita · permission prompt", 0))
        self.assertTrue(any(RAIZ[:8] in e["texto"] and "te necesita" in e["texto"] for e in p.bandeja()))
        self.assertEqual(p.eventos_aviso()[f"{RAIZ}:te necesita"][1], True)  # con sonido

    def test_los_demas_tipos_de_aviso_que_piden_algo_tambien(self):
        self.sesion(RAIZ, [user("trabaja")], edad_s=30)
        for tipo in ("agent_needs_input", "elicitation_dialog", "worker_permission_prompt"):
            with self.subTest(tipo):
                self.anotar(RAIZ, time.time(), tipo=tipo)
                self.assertTrue(self.item()[1]["est"].startswith("te necesita"))

    def test_sigue_igual_si_el_evento_no_pide_nada_o_ya_no_aplica(self):
        self.sesion(RAIZ, [user("trabaja")], edad_s=30)
        ahora = time.time()
        casos = {"idle_prompt": [(ahora, "Notification", "idle_prompt")],
                 "un Stop posterior": [(ahora - 10, "Notification", "permission_prompt"), (ahora - 5, "Stop", None)],
                 "un idle posterior": [(ahora - 10, "Notification", "permission_prompt"), (ahora - 5, "Notification", "idle_prompt")],
                 "evento de otra sesión": None}
        for nombre, evs in casos.items():
            with self.subTest(nombre):
                if (m.ESTADO / "eventos.jsonl").exists():
                    (m.ESTADO / "eventos.jsonl").unlink()
                for ts, evento, tipo in evs or ():
                    self.anotar(RAIZ, ts, evento, tipo)
                if evs is None:
                    self.anotar(HIJO, ahora)
                self.assertEqual(self.item()[1]["est"], "pensando")

    def test_un_aviso_de_mas_de_una_hora_ya_no_marca_aunque_la_sesion_siga_viva_y_callada(self):
        self.sesion(RAIZ, [user("trabaja")], edad_s=m.EVENTO_MAX_S + 600)
        m.en_curso = lambda: f"claude -p tarea --resume {RAIZ}\n"  # sigue viva, así que sale aunque lleve horas sin escribir
        self.anotar(RAIZ, time.time() - m.EVENTO_MAX_S + 300)  # a cinco minutos de caducar: todavía vale
        self.assertTrue(self.item()[1]["est"].startswith("te necesita"))
        self.anotar(RAIZ, time.time() - m.EVENTO_MAX_S - 300, tipo="agent_needs_input")  # el último de la sesión, ya caducado
        self.assertEqual(self.item()[1]["est"], "pensando")

    def test_un_subagente_que_escribe_despues_del_aviso_tambien_cuenta_como_seguir(self):
        self.sesion(RAIZ, [user("trabaja"), tool("a1", "Agent")], edad_s=60)
        carpeta = self.proj / RAIZ / "subagents"
        carpeta.mkdir(parents=True)
        (carpeta / "agent-x.jsonl").write_text(json.dumps(user("busca")) + "\n")
        (carpeta / "agent-x.meta.json").write_text(json.dumps({"agentType": "Explore", "description": "x"}))
        self.anotar(RAIZ, time.time() - 30)
        self.assertEqual(self.item()[1]["est"], "espera 1 subagente")

    def test_si_la_sesion_siguio_escribiendo_despues_el_aviso_ya_no_vale(self):
        f = self.sesion(RAIZ, [user("trabaja")])
        self.anotar(RAIZ, time.time())
        self.assertTrue(self.item()[1]["est"].startswith("te necesita"))
        os.utime(f, (time.time() + 30, time.time() + 30))
        self.assertEqual(self.item()[1]["est"], "pensando")

    def test_una_pregunta_de_la_herramienta_gana_al_aviso_generico(self):
        q = {"questions": [{"question": "¿Sigo?", "options": [{"label": "Sí"}]}]}
        self.sesion(RAIZ, [user("x"), tool("q1", "AskUserQuestion", q)], edad_s=30)
        self.anotar(RAIZ, time.time())
        self.assertEqual(self.item()[1]["est"], "te pregunta")

    def test_un_archivo_de_eventos_con_basura_no_tumba_el_panel(self):
        self.sesion(RAIZ, [user("trabaja")], edad_s=30)
        m.ESTADO.mkdir(parents=True)
        (m.ESTADO / "eventos.jsonl").write_bytes(b'{"ts": 1, "sid"\n\xff\xfe\n[1]\n{"ts": "x", "sid": 3}\n')
        self.anotar(RAIZ, time.time())
        self.assertTrue(self.item()[1]["est"].startswith("te necesita"))

    def test_solo_lee_el_final_de_un_archivo_enorme(self):
        self.sesion(RAIZ, [user("trabaja")], edad_s=30)
        m.ESTADO.mkdir(parents=True)
        ruido = json.dumps({"ts": time.time(), "sid": HIJO, "evento": "Stop", "tipo": None}) + "\n"
        (m.ESTADO / "eventos.jsonl").write_text(ruido * (3 * m.EVENTOS_LEE_B // len(ruido)))
        self.anotar(RAIZ, time.time())
        self.assertTrue(self.item()[1]["est"].startswith("te necesita"))


R1, R2, R3 = (f"{x * 8}-0000-0000-0000-000000000000" for x in "cde")
PREGUNTA = {"questions": [{"question": "¿Sigo?", "options": [{"label": "Sí"}]}]}


class MaquinasPorSsh(Maquina):
    """Otras máquinas de mentira: cada host tiene su HOME en disco y un `ssh` en el PATH que ejecuta el comando remoto aquí,
    con ese HOME y como lo haría sshd (sh -c). El `jaiv` remoto es el mismo script (JAIV_SCRIPT). Anota cómo lo llaman."""
    HOST = "user@srv.example"

    def setUp(self):
        super().setUp()
        self.rbin, self.modos, self.homes, self.log = (self.tmp / n for n in ("rbin", "modos", "remotos", "ssh.log"))
        for d in (self.rbin, self.modos, self.homes):
            d.mkdir()
        self.programa("ssh", f"""printf '%s\\n' "$@" >> "{self.log}"; echo -- >> "{self.log}"
if [ /dev/fd/0 -ef /dev/null ]; then echo devnull >> "{self.tmp}/stdin.log"; else echo otro >> "{self.tmp}/stdin.log"; fi
while [ "$1" = "-o" ]; do shift 2; done
host="$1"; shift
case "$(cat "{self.modos}/$host" 2>/dev/null)" in
  falla) echo "ssh: connect to host $host port 22: Connection refused" >&2; exit 255;;
  cuelga) echo $$ > "{self.modos}/pid"; exec sleep 30;;
  salida) cat "{self.modos}/salida"; exit 0;;
  esc) printf 'boom\\033]0;x\\007 fin\\n' >&2; exit 255;;
esac
HOME="{self.homes}/$host" ARBOL_PROJECTS="{self.homes}/$host/.claude/projects" ARBOL_RUNS="{self.homes}/$host/.claude/runs" PATH="{self.rbin}:$PATH" exec /bin/sh -c "$*" """)
        for nombre, cuerpo in (("jaiv", f'exec "{sys.executable}" -I "{SCRIPT}" "$@"'),
                               ("delegate", f'echo $$ >> "{self.tmp}/delegate.calls"; printf \'%s\\n\' "$@" > "{self.tmp}/delegate.args"; echo "$CLAUDE_CODE_SESSION_ID" > "{self.tmp}/delegate.padre"; [ -f "{self.tmp}/delegate.duerme" ] && exec sleep 20')):
            (self.rbin / nombre).write_text("#!/bin/sh\n" + cuerpo + "\n")
            (self.rbin / nombre).chmod(0o755)
        self.addCleanup(setattr, m, "MAQUINA_MAX_S", m.MAQUINA_MAX_S)
        m.MAQUINA_MAX_S = 60  # holgado: con la suite en paralelo un python remoto puede tardar; los tests de cuelgue fijan el suyo

    # ── el otro lado ──
    def remoto(self, host=HOST):
        d = self.homes / host / ".claude"
        (d / "projects/-r-repo").mkdir(parents=True, exist_ok=True)
        (d / "runs").mkdir(exist_ok=True)
        return d

    def sesion_en(self, sid, entradas, host=HOST, edad_s=0):
        f = self.remoto(host) / "projects/-r-repo" / f"{sid}.jsonl"
        f.write_text("".join(json.dumps(e) + "\n" for e in entradas))
        if edad_s:
            os.utime(f, (time.time() - edad_s,) * 2)

    def worker_en(self, sid, host=HOST, estado="pregunta", carpeta="/r/b"):
        self.sesion_en(sid, [{"type": "ai-title", "aiTitle": "Worker remoto"}, user("tarea", entry="sdk-cli"),
                             tool("so", "StructuredOutput", {}, entry="sdk-cli")], host, 10)
        (self.remoto(host) / "runs" / f"{sid}.jsonl").write_text(json.dumps(
            {"structured_output": {"estado": estado, "respuesta": "¿A o B?"}}) + "\n")
        with (self.remoto(host) / "runs/padres.tsv").open("a") as f:
            f.write(f"2026-12-08T10:00:00Z\t{RAIZ}\t{sid}\timplementar\t{carpeta}\n")

    def modo(self, modo, host=HOST):
        (self.modos / host).write_text(modo)

    def cli(self, *args, host=HOST):
        """El jaiv de esa máquina, como proceso de verdad."""
        env = {**os.environ, "HOME": str(self.homes / host), "PATH": f"{self.rbin}:{os.environ['PATH']}",
               "ARBOL_PROJECTS": str(self.remoto(host) / "projects"), "ARBOL_RUNS": str(self.remoto(host) / "runs")}  # que no entren tus sesiones reales
        return subprocess.run([sys.executable, "-I", SCRIPT, *args], capture_output=True, text=True, env=env, timeout=60)

    def claude_corriendo(self, sid):
        """Un proceso de verdad que ps ve como el claude de esa sesión; solo espera que le cierren la entrada."""
        p = subprocess.Popen(["claude", "-c", "read x", "tarea", "--resume", sid, "--model", "x"], executable="/bin/sh",
                             stdin=subprocess.PIPE)
        self.addCleanup(lambda: (p.stdin.close(), p.wait(timeout=10)))
        for _ in range(100):
            if m.pids_worker(sid):
                return p
            time.sleep(0.05)
        self.fail("ps no ve el proceso")

    # ── este lado ──
    def maquinas(self, *lista, cada_s=30):
        self.config("".join(f'[[maquina]]\nnombre = "{n}"\nssh = "{h}"\ncada_s = {cada_s}\n' for n, h in lista))

    def panel(self, *lista, cada_s=30):
        self.maquinas(*(lista or (("srv", self.HOST),)), cada_s=cada_s)
        p = m.Panel(30)
        self.addCleanup(p.maquinas.cerrar)
        return self.leer(p)

    def leer(self, p):
        p.maquinas.esperar()
        p.recolectar()
        return p

    def pantalla(self, p, W=170, H=50):
        return sin_color("\n".join(p.pantalla(W, H)))

    def invocaciones(self):
        try:
            texto_ = self.log.read_text()
        except FileNotFoundError:
            return []
        return [bloque.splitlines() for bloque in texto_.split("--\n") if bloque.strip()]

    def acciones(self):
        """Los comandos remotos de las invocaciones que no son la lectura periódica."""
        return [a[-1] for a in self.invocaciones() if a[-1] != "jaiv --json"]

    def doctor(self):
        salida = io.StringIO()
        with mock.patch.object(m.sys, "stdout", salida), mock.patch.object(m.sys, "stdin", types.SimpleNamespace(isatty=lambda: False)):
            m.doctor()
        return sin_color(salida.getvalue())

    # ── jaiv --json ──
    def test_json_trae_version_sesiones_familia_pregunta_y_uso_sin_lanzar_usage(self):
        for cuenta in ("claude", "claudedelegate"):
            self.programa(cuenta, f'echo "$@" >> "{self.tmp}/claude.log"')
        self.sesion(RAIZ, [{"type": "ai-title", "aiTitle": "Orquestador"}, user("x"), tool("q1", "AskUserQuestion", PREGUNTA)])
        self.sesion(HIJO, [{"type": "ai-title", "aiTitle": "Worker uno"}, user("tarea", entry="sdk-cli"),
                           tool("so", "StructuredOutput", {}, entry="sdk-cli")], edad_s=10)
        (self.runs / f"{HIJO}.jsonl").write_text(json.dumps({"structured_output": {"estado": "pregunta", "respuesta": "¿A o B?"}}) + "\n")
        (self.runs / "padres.tsv").write_text(f"2026-12-08T10:00:00Z\t{RAIZ}\t{HIJO}\timplementar\t/r/b\n")
        estado = self.home / ".local/state/jaiv"
        estado.mkdir(parents=True)
        lectura = {"ts": time.time(), "limites": [["semana", 40, "Dec 12"]], "extra": ""}
        (estado / "uso.json").write_text(json.dumps({str(self.p_dir.resolve()): lectura}))
        r = subprocess.run([sys.executable, "-I", SCRIPT, "--json"], capture_output=True, text=True, env={**os.environ, "HOME": str(self.home)})
        self.assertEqual(r.returncode, 0, r.stderr)
        d = json.loads(r.stdout)  # nada más que el JSON en la salida
        self.assertEqual(d["version"], 1)
        self.assertIsInstance(d["ts"], float)
        por_id = {s["id"]: s for s in d["sesiones"]}
        orq, hijo = por_id[RAIZ], por_id[HIJO]
        self.assertEqual((orq["nombre"], orq["cwd"], orq["estado"], orq["grupo"], orq["worker"], orq["padre"]),
                         ("Orquestador", "/r/repo", "te pregunta", 0, False, None))
        self.assertIn("¿Sigo?", orq["pregunta"])
        self.assertEqual((hijo["padre"], hijo["worker"], hijo["corriendo"], hijo["estado"], hijo["pregunta"]),
                         (RAIZ, True, False, "pregunta", "¿A o B?"))
        self.assertEqual((orq["familia"], hijo["familia"]), (RAIZ, RAIZ))
        cuentas = {x["nombre"]: x["uso"] for x in d["cuentas"]}
        self.assertEqual(cuentas["principal"], {"ts": lectura["ts"], "limites": [{"nombre": "semana", "pct": 40, "reinicia": "Dec 12"}], "extra": ""})
        self.assertIsNone(cuentas["delegate"])
        llamadas = (self.tmp / "claude.log").read_text() if (self.tmp / "claude.log").exists() else ""
        self.assertNotIn("/usage", llamadas)

    # ── máquinas en el panel ──
    def test_la_maquina_configurada_aparece_fusionada_con_su_marca_y_se_lee_con_el_ssh_pedido(self):
        m.ESTADO = self.tmp / "estado con espacio"  # con espacios, ControlPath necesita comillas o ssh aborta
        self.sesion(RAIZ, [{"type": "ai-title", "aiTitle": "Trabajo local"}, user("x")])
        self.sesion_en(R1, [{"type": "ai-title", "aiTitle": "Tarea remota"}, user("x"), tool("q1", "AskUserQuestion", PREGUNTA)])
        p = self.panel()
        its = {it["sid"]: it for it in p.items}
        self.assertEqual((its[RAIZ].get("maquina"), its[R1]["maquina"], its[R1]["est"]), (None, "srv", "te pregunta"))
        txt = self.pantalla(p)
        self.assertIn("srv: Tarea remota", txt)
        self.assertIn("Trabajo local", txt)
        self.assertNotIn("srv: Trabajo local", txt)
        self.assertIn("¿Sigo?", txt)  # la pregunta pendiente de la otra máquina se ve aquí
        self.assertEqual(self.invocaciones()[0], ["-o", "BatchMode=yes", "-o", "ConnectTimeout=5", "-o", "ControlMaster=auto",
                                                  "-o", f'ControlPath="{m.ESTADO}/ssh-%C"', "-o", "ControlPersist=60",
                                                  self.HOST, "jaiv --json"])

    def test_cada_maquina_va_en_su_bloque_despues_de_las_locales_y_nada_se_mueve_al_cambiar_de_estado(self):
        a, b = "user@a.example", "user@b.example"
        for sid, ts in ((RAIZ, "2026-12-09T09:00:00Z"), (HIJO, "2026-12-09T09:01:00Z")):
            self.sesion(sid, [user("x", ts=ts), texto("listo")])
        self.sesion_en(R1, [user("x", ts="2026-12-09T09:05:00Z"), texto("listo")], a)
        self.sesion_en(R2, [user("x", ts="2026-12-09T09:06:00Z"), texto("listo")], a)
        self.sesion_en(R3, [user("x", ts="2026-12-09T09:04:00Z"), texto("listo")], b)
        p = self.panel(("a", a), ("b", b))
        orden = lambda: [it["sid"] for it in p.visibles()]
        self.assertEqual((set(orden()[:2]), orden()[2:]), ({RAIZ, HIJO}, [R1, R2, R3]))
        for o in range(len(m.ORDENES)):  # con cualquier orden elegido
            p.orden_i = o
            self.assertEqual(orden()[2:], [R1, R2, R3], m.ORDENES[o][0])
        p.orden_i = 0
        self.sesion_en(R2, [user("x", ts="2026-12-09T09:06:00Z"), tool("q1", "AskUserQuestion", PREGUNTA)], a)  # R2 pasa a pedirte algo
        p.maquinas.refrescar("a")
        self.leer(p)
        self.assertEqual({it["sid"]: it["grupo"] for it in p.items}[R2], 0)
        self.assertEqual(orden()[2:], [R1, R2, R3])

    def test_una_maquina_que_falla_queda_gris_con_el_motivo_y_el_panel_sigue(self):
        self.sesion(RAIZ, [{"type": "ai-title", "aiTitle": "Trabajo local"}, user("x")])
        self.modo("falla")
        p = self.panel()
        txt = self.pantalla(p)
        self.assertIn("máquina srv: sin conexión (ssh: connect to host", txt)
        self.assertIn("Connection refused", txt)
        self.assertIn("Trabajo local", txt)
        self.assertEqual([it["sid"] for it in p.items], [RAIZ])
        # la línea es gris, no de alarma
        self.addCleanup(setattr, m, "TTY", m.TTY)
        m.TTY = True
        self.assertIn("\033[90m", next(l for l in p.pantalla(170, 50) if "máquina srv" in sin_color(l)))
        p.maquinas.tick()
        self.assertEqual(len(self.invocaciones()), 1)  # sin reintento inmediato

    def test_reintenta_con_backoff_y_se_recupera_sola(self):
        self.modo("falla")
        p = self.panel(cada_s=0.5)
        lecturas = lambda: len(self.invocaciones())
        self.assertEqual(lecturas(), 1)
        for espera, esperado in ((1.2, 2), (1.2, 2), (1.2, 3)):  # tras 1 fallo espera 1 s; tras 2, 2 s (sobra margen si la máquina va lenta)
            time.sleep(espera)
            p.maquinas.esperar()
            self.assertEqual(lecturas(), esperado)
        (self.modos / self.HOST).unlink()
        self.sesion_en(R1, [{"type": "ai-title", "aiTitle": "Vuelve"}, user("x")])
        p.maquinas.refrescar("srv")  # el tercer fallo espera 4 s: no se espera, se adelanta
        self.leer(p)
        self.assertEqual([it["sid"] for it in p.items], [R1])
        self.assertNotIn("sin conexión", self.pantalla(p))

    def test_la_espera_entre_reintentos_tiene_tope(self):
        self.addCleanup(setattr, m, "MAQUINA_ESPERA_MAX_S", m.MAQUINA_ESPERA_MAX_S)
        m.MAQUINA_ESPERA_MAX_S = 0.6  # sin tope, tras el 1.er fallo esperaría 1 s y tras el 2.º, 2 s
        self.modo("falla")
        p = self.panel(cada_s=0.5)
        for esperado in (2, 3):
            time.sleep(0.8)
            p.maquinas.esperar()
            self.assertEqual(len(self.invocaciones()), esperado)

    def test_un_ssh_que_cuelga_se_corta_en_el_timeout_sin_frenar_el_panel(self):
        self.sesion(RAIZ, [{"type": "ai-title", "aiTitle": "Trabajo local"}, user("x")])
        self.modo("cuelga")
        m.MAQUINA_MAX_S = 3
        self.maquinas(("srv", self.HOST))
        p = m.Panel(30)
        self.addCleanup(p.maquinas.cerrar)
        t0 = time.monotonic()
        p.maquinas.tick()
        p.recolectar()
        txt = self.pantalla(p)
        self.assertLess(time.monotonic() - t0, 2.5)  # lanzar y dibujar no esperan al ssh (que cuelga 3 s)
        self.assertIsNone(p.maquinas.estado["srv"]["proc"].poll())  # y el ssh seguía colgado mientras se dibujaba
        self.assertIn("Trabajo local", txt)
        p.maquinas.esperar()
        self.assertLess(time.monotonic() - t0, 10)
        self.assertIn("máquina srv: sin conexión (sin respuesta en 3 s)", self.pantalla(p))
        pid = int((self.modos / "pid").read_text())
        with self.assertRaises(ProcessLookupError):
            os.kill(pid, 0)  # el ssh colgado ya no está

    def test_respuestas_que_no_sirven_dejan_la_maquina_gris(self):
        casos = {"no es JSON": ("hola", "respuesta que no es JSON"),
                 "versión futura": (json.dumps({"version": 2, "sesiones": []}), "versión 2 no soportada"),
                 "sin versión": (json.dumps({"sesiones": []}), "versión None no soportada"),
                 "sin sesiones": ('{"version": 1}', "respuesta inesperada"), "una lista": ("[]", "respuesta inesperada")}
        for caso, (salida, motivo) in casos.items():
            with self.subTest(caso):
                (self.modos / "salida").write_text(salida)
                self.modo("salida")
                p = self.panel()
                self.assertIn(f"máquina srv: sin conexión ({motivo})", self.pantalla(p))
                self.assertEqual(p.items, [])

    def test_de_una_respuesta_mezclada_se_usa_lo_bueno_y_sin_caracteres_de_control(self):
        bueno = {"id": "s1", "estado": "espera tu input", "grupo": 2, "nombre": "Bueno", "cwd": "/r/x", "tipo": "terminal", "cuenta": "principal"}
        raro = {"id": "s9", "estado": "ok\x1b[31m", "nombre": "con \x1b]0;pwn\x07 escape", "grupo": 99, "cwd": 5, "alarmas": "no", "ctx": "mucho"}
        (self.modos / "salida").write_text(json.dumps({"version": 1, "ts": 0, "cuentas": [], "sesiones": [bueno, "x", {"id": 5, "estado": "x"}, raro]}))
        self.modo("salida")
        p = self.panel()
        its = {it["sid"]: it for it in p.items}
        self.assertEqual(set(its), {"s1", "s9"})
        self.assertEqual((its["s9"]["grupo"], its["s9"]["alarmas"], its["s9"]["s"].ctx), (4, [], 0))
        for ancho_, alto in ((170, 50), (60, 30)):
            for compacto in (False, True):
                p.compacto = compacto
                crudo = "\n".join(p.pantalla(ancho_, alto))
                self.assertNotIn("\x1b]", crudo)
                self.assertNotIn("\x07", crudo)

    def test_lo_que_ya_estaba_en_otra_maquina_no_se_avisa_al_llegar_pero_lo_nuevo_si(self):
        avisos = []
        self.addCleanup(setattr, m, "notificar", m.notificar)
        m.notificar = lambda msg, sonido=False, sid=None: avisos.append((msg, sid))
        self.sesion_en(R1, [{"type": "ai-title", "aiTitle": "Tarea remota"}, user("x"), tool("q1", "AskUserQuestion", PREGUNTA)])
        self.maquinas(("srv", self.HOST))
        p = m.Panel(30)
        self.addCleanup(p.maquinas.cerrar)
        p.recolectar()
        p.avisar()  # arma sin datos remotos todavía
        self.leer(p)
        p.avisar()
        self.assertEqual(avisos, [])
        self.sesion_en(R2, [{"type": "ai-title", "aiTitle": "Otra"}, user("x"), tool("q2", "AskUserQuestion", PREGUNTA)])
        p.maquinas.refrescar("srv")
        self.leer(p)
        p.avisar()
        self.assertEqual(avisos, [("srv: Otra: te pregunta", R2)])

    def test_todas_las_vistas_dibujan_con_sesiones_de_otra_maquina(self):
        self.sesion(RAIZ, [user("x"), texto("listo")])
        self.worker_en(R1)
        self.sesion_en(R2, [{"type": "ai-title", "aiTitle": "Sesión remota"}, user("x"), texto("listo")])
        p = self.panel()
        for vista, nombre in enumerate(m.VISTAS):
            for compacto, agrupar in ((False, False), (True, False), (False, True)):
                p.vista, p.compacto, p.agrupar = vista, compacto, agrupar
                with self.subTest(nombre, compacto=compacto, agrupar=agrupar):
                    self.assertTrue(p.pantalla(120, 40))
        p.vista, p.compacto, p.agrupar = 0, False, False
        for sid in (R1, R2):
            p.detalle = sid
            for tab in range(len(p.tabs())):
                p.tab = tab
                with self.subTest(detalle=sid, tab=tab):
                    self.assertTrue(p.pantalla(120, 40))

    def test_una_captura_espera_a_las_maquinas_y_las_muestra(self):
        self.sesion_en(R1, [{"type": "ai-title", "aiTitle": "Tarea remota"}, user("x")])
        self.maquinas(("srv", self.HOST))
        salida = io.StringIO()
        with mock.patch.object(m.sys, "stdout", salida):
            m.panel(["--una", "--sin-uso"])
        self.assertIn("srv: Tarea remota", sin_color(salida.getvalue()))

    # ── responder y detener ──
    def tecla(self, p, k, sid, respuestas=()):
        p.pantalla(170, 50)
        i = next(n for n, it in enumerate(p.orden) if it["sid"] == sid)
        for tecla in ["\x1b[C"] * i or ["\x1b[C", "\x1b[D"]:
            m.entrada(p, tecla)
        p.pantalla(170, 50)
        pendientes = list(respuestas)
        m.entrada(p, k)
        while p.prompt:
            r = pendientes.pop(0) if pendientes else ""
            if r:
                m.entrada(p, r)
            m.entrada(p, "\r")

    def esperar_fin(self, p, tabla):
        for _ in range(200):
            p.revisar_replies()
            if not tabla:
                return
            time.sleep(0.05)
        self.fail("el ssh no terminó")

    def test_r_sobre_un_worker_remoto_lanza_el_reply_alla_con_el_mensaje_intacto(self):
        self.worker_en(R1)
        p = self.panel()
        mensaje = f'usa B; touch {self.tmp}/pwned "x" $HOME'
        self.tecla(p, "r", R1, [mensaje, "si"])
        self.esperar_fin(p, p.replies)
        for _ in range(100):  # el reply sale desprendido de ssh
            if (self.tmp / "delegate.padre").exists():
                break
            time.sleep(0.05)
        self.assertEqual((self.tmp / "delegate.args").read_text().splitlines(), ["reply", R1, "-C", "/r/b", mensaje])
        self.assertEqual((self.tmp / "delegate.padre").read_text().strip(), RAIZ)
        self.assertFalse((self.tmp / "pwned").exists())
        (accion,) = [a for a in self.invocaciones() if a[-1] != "jaiv --json"]
        self.assertEqual((accion[-2], accion[-1].split()[:3], "BatchMode=yes" in accion, "ControlPersist=60" in accion),
                         (self.HOST, ["jaiv", "responder", R1], True, True))
        self.assertNotIn("falló", p.aviso)
        lecturas = lambda: [a for a in self.invocaciones() if a[-1] == "jaiv --json"]
        antes = len(lecturas())
        p.maquinas.esperar()  # tras responder, la máquina se relee ya, sin esperar sus cada_s
        self.assertEqual(len(lecturas()), antes + 1)

    def test_r_no_envia_a_un_worker_remoto_que_esta_corriendo(self):
        self.worker_en(R1, estado="corriendo")
        self.claude_corriendo(R1)
        p = self.panel()
        self.tecla(p, "r", R1, ["hola", "si"])
        self.assertIn("sigue trabajando", p.aviso)
        self.assertEqual(self.acciones(), [])

    def test_x_sobre_un_worker_remoto_lo_detiene_alla_solo_si_confirmas(self):
        self.worker_en(R1, estado="corriendo")
        proceso = self.claude_corriendo(R1)
        p = self.panel()
        self.assertTrue(p.items[0]["corriendo"])
        for respuesta in ("", "no", "s"):
            self.tecla(p, "x", R1, [respuesta])
        self.assertEqual((self.acciones(), proceso.poll()), ([], None))
        self.tecla(p, "x", R1, ["si"])
        self.esperar_fin(p, p.detenciones)
        self.assertEqual(proceso.wait(timeout=10), -m.signal.SIGTERM)
        self.assertEqual(self.acciones(), [f"jaiv detener {R1}"])
        self.assertIn("detenido", p.aviso)

    def test_x_remoto_con_la_pregunta_abierta_no_detiene_si_antes_del_si_se_apagaron_las_acciones(self):
        self.worker_en(R1, estado="corriendo")
        proceso = self.claude_corriendo(R1)
        p = self.panel()
        p.pantalla(170, 50)
        i = next(n for n, it in enumerate(p.orden) if it["sid"] == R1)
        for tecla in ["\x1b[C"] * i or ["\x1b[C", "\x1b[D"]:
            m.entrada(p, tecla)
        p.pantalla(170, 50)
        m.entrada(p, "x")
        self.assertTrue(p.prompt)  # la pregunta está abierta
        m.CONFIG.write_text(m.CONFIG.read_text() + "[acciones]\nactivas = false\n")
        p.recargar_setup()  # lo que el panel hace cada minuto
        m.entrada(p, "si")
        m.entrada(p, "\r")
        self.assertEqual((self.acciones(), proceso.poll(), p.detenciones), ([], None, {}))
        self.assertIn("solo lectura", p.aviso.lower())

    def test_x_remoto_no_acepta_y_y_el_aviso_nombra_la_accion_en_el_idioma_de_la_pantalla(self):
        self.worker_en(R1, estado="corriendo")
        proceso = self.claude_corriendo(R1)
        self.maquinas(("srv", self.HOST))
        m.CONFIG.write_text('idioma = "en"\n' + m.CONFIG.read_text())
        self.addCleanup(setattr, m, "IDIOMA", None)
        p = m.Panel(30)
        self.addCleanup(p.maquinas.cerrar)
        self.leer(p)
        self.tecla(p, "x", R1, ["y"])
        self.assertEqual((self.acciones(), proceso.poll()), ([], None))
        self.tecla(p, "x", R1, ["yes"])
        self.assertIn(f"(stop {R1[:8]})", p.aviso)
        self.assertNotIn("(detener", p.aviso)  # el interno queda solo en el nombre del log
        self.tecla(p, "x", R1, ["yes"])  # el anterior sigue sin revisar
        self.assertIn(f"already a stop of {R1[:8]} in progress", p.aviso)
        self.esperar_fin(p, p.detenciones)
        self.assertEqual(self.acciones(), [f"jaiv detener {R1}"])

    def test_x_y_r_sobre_lo_que_no_es_un_worker_remoto_no_lanzan_nada(self):
        self.worker_en(R1)  # un worker que no corre
        self.sesion_en(R2, [user("x"), texto("listo")])
        p = self.panel()
        self.tecla(p, "x", R1, ["si"])
        self.assertIn("Detener solo funciona", p.aviso)
        self.tecla(p, "r", R2, ["hola", "si"])
        self.assertIn("Responder solo funciona", p.aviso)
        self.assertEqual(self.acciones(), [])

    def test_responder_remoto_solo_actua_sobre_workers_registrados_y_parados(self):
        self.worker_en(R1)
        r = self.cli("responder", R1, "hola")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        for _ in range(100):
            if (self.tmp / "delegate.args").exists():
                break
            time.sleep(0.05)
        self.assertEqual((self.tmp / "delegate.args").read_text().splitlines()[:2], ["reply", R1])
        (self.tmp / "delegate.args").unlink()
        self.assertNotEqual(self.cli("responder", R2, "hola").returncode, 0)  # no está en el registro
        self.claude_corriendo(R1)
        r = self.cli("responder", R1, "hola")
        self.assertNotEqual(r.returncode, 0)  # corriendo: dos claude sobre una sesión se pisan el transcript
        self.assertIn("sigue trabajando", r.stdout)
        time.sleep(0.3)
        self.assertFalse((self.tmp / "delegate.args").exists())

    def test_detener_remoto_mata_a_un_solo_proceso_de_un_worker_registrado(self):
        self.worker_en(R1)
        uno = self.claude_corriendo(R1)
        otro = subprocess.Popen(["claude", "-c", "read x", "tarea", "--resume", R1, "--model", "y"], executable="/bin/sh", stdin=subprocess.PIPE)
        self.addCleanup(lambda: (otro.stdin.close(), otro.wait(timeout=10)))
        for _ in range(100):
            if len(m.pids_worker(R1)) == 2:
                break
            time.sleep(0.05)
        r = self.cli("detener", R1)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("no detengo ninguno", r.stdout)
        self.assertEqual((uno.poll(), otro.poll()), (None, None))
        otro.stdin.close()
        otro.wait(timeout=10)
        self.assertNotEqual(self.cli("detener", R2).returncode, 0)  # R2 no es worker registrado
        r = self.cli("detener", R1)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(uno.wait(timeout=10), -m.signal.SIGTERM)

    def test_con_las_acciones_apagadas_responder_y_detener_salen_con_1_sin_lanzar_ni_senalar_nada(self):
        self.worker_en(R1)
        self.worker_en(R2)
        corriendo = self.claude_corriendo(R1)
        config = self.homes / self.HOST / ".config/jaiv/config.toml"
        config.parent.mkdir(parents=True)
        config.write_text("[acciones]\nactivas = false\n")
        detener, responder = self.cli("detener", R1), self.cli("responder", R2, "hola")
        time.sleep(0.3)
        self.assertEqual((detener.returncode, responder.returncode), (1, 1))
        self.assertIn("solo lectura", detener.stdout.lower())
        self.assertIn("solo lectura", responder.stdout.lower())
        self.assertEqual((corriendo.poll(), (self.tmp / "delegate.args").exists()), (None, False))
        config.write_text("[acciones]\nactivas = true\n")  # con las acciones encendidas los mismos comandos sí actúan
        self.assertEqual((self.cli("detener", R1).returncode, self.cli("responder", R2, "hola").returncode), (0, 0))
        self.assertEqual(corriendo.wait(timeout=10), -m.signal.SIGTERM)

    def test_con_la_config_rota_responder_y_detener_tambien_salen_con_1_sin_actuar(self):
        self.worker_en(R1)
        self.worker_en(R2)
        corriendo = self.claude_corriendo(R1)
        config = self.homes / self.HOST / ".config/jaiv/config.toml"
        config.parent.mkdir(parents=True)
        config.write_text("[acciones]\nactivas = false\n[uso\n")
        detener, responder = self.cli("detener", R1), self.cli("responder", R2, "hola")
        time.sleep(0.3)
        self.assertEqual((detener.returncode, responder.returncode), (1, 1))
        self.assertEqual((corriendo.poll(), (self.tmp / "delegate.args").exists()), (None, False))
        config.write_text("[acciones]\nactivas = true\n[uso\n")  # roto pero declarando activas = true
        self.assertEqual(self.cli("detener", R1).returncode, 1)  # tampoco: con el TOML roto no se puede leer
        config.write_text("[acciones]\nactivas = true\n[uso]\ncada_s = \"mucho\"\n")
        self.assertEqual(self.cli("detener", R1).returncode, 0)
        self.assertEqual(corriendo.wait(timeout=10), -m.signal.SIGTERM)

    def test_detener_remoto_no_toca_un_claude_que_no_es_worker_registrado(self):
        self.sesion_en(R2, [user("x"), texto("listo")])
        proceso = self.claude_corriendo(R2)
        self.assertNotEqual(self.cli("detener", R2).returncode, 0)
        self.assertIsNone(proceso.poll())


    # ── guardas de la revisión ──
    def stdin_de_verdad(self):
        """Que el stdin de este proceso no sea /dev/null: así se ve si los ssh lo cierran ellos."""
        r, w = os.pipe()
        viejo = os.dup(0)
        os.dup2(r, 0)

        def volver():
            os.dup2(viejo, 0)
            for fd in (r, w, viejo):
                os.close(fd)
        self.addCleanup(volver)

    def test_ningun_ssh_lee_el_stdin_del_panel(self):
        self.stdin_de_verdad()
        self.worker_en(R1)
        self.worker_en(R2, estado="corriendo")
        self.claude_corriendo(R2)
        p = self.panel()
        self.tecla(p, "r", R1, ["hola", "si"])
        self.esperar_fin(p, p.replies)
        self.tecla(p, "x", R2, ["si"])
        self.esperar_fin(p, p.detenciones)
        self.doctor()  # y la prueba de doctor
        llamadas = (self.tmp / "stdin.log").read_text().split()
        self.assertGreaterEqual(len(llamadas), 4)  # lectura, reply, detener y doctor
        self.assertEqual(set(llamadas), {"devnull"})

    def test_un_snapshot_con_nan_infinitos_o_numeros_enormes_no_tumba_el_panel(self):
        (self.modos / "salida").write_text('{"version": 1, "sesiones": [{"id": "s1", "estado": "ok", "grupo": 1, "ctx": NaN, "costo": Infinity, '
                                           '"actividad": 1e300, "inicio": -Infinity, "prs": [1, true, 2.5]}]}')
        self.modo("salida")
        p = self.panel()
        (it,) = p.items
        self.assertEqual((it["s"].ctx, it["s"].costo, it["s"].mtime, it["s"].inicio, it["s"].prs), (0, None, 0, 0, [1]))
        self.assertTrue(self.pantalla(p))

    def test_pregunta_y_final_de_otra_maquina_se_limpian_pero_conservan_sus_saltos_de_linea(self):
        sucio = "¿A o B?\x1b]0;pwn\x07\nsegunda línea\x1b[31m"
        (self.modos / "salida").write_text(json.dumps({"version": 1, "sesiones": [
            {"id": "s9", "estado": "pregunta", "grupo": 0, "worker": True, "pregunta": sucio, "final": sucio}]}))
        self.modo("salida")
        p = self.panel()
        (it,) = p.items
        limpio_ = "¿A o B?]0;pwn\nsegunda línea[31m"
        self.assertEqual((it["pregunta"], it["final"]), (limpio_, limpio_))
        p.detalle = "s9"
        self.assertNotIn("\x1b]", "\n".join(p.pantalla(120, 40)))
        self.assertNotIn("\x07", "\n".join(p.pantalla(120, 40)))

    def test_por_responder_de_una_sesion_remota_es_la_pregunta_que_mando_la_otra_maquina(self):
        self.sesion_en(R1, [user("x"), tool("q1", "AskUserQuestion", PREGUNTA)])
        self.sesion_en(R2, [user("x"), texto("listo")])
        p = self.panel()
        its = {it["sid"]: it for it in p.items}
        self.assertIn("¿Sigo?", p.por_responder(its[R1]))
        self.assertIsNone(p.por_responder(its[R2]))
        p.replies[R1] = (None, None)  # ya contestaste y el proceso todavía no se ve
        self.assertIsNone(p.por_responder(its[R1]))

    def test_el_motivo_de_ssh_se_limpia_de_escapes(self):
        self.modo("esc")
        p = self.panel()
        crudo = "\n".join(p.pantalla(170, 50))
        self.assertNotIn("\x1b]", crudo)
        self.assertNotIn("\x07", crudo)
        self.assertIn("máquina srv: sin conexión (boom]0;x fin)", sin_color(crudo))

    def test_una_maquina_quitada_de_la_config_pierde_sus_tarjetas(self):
        otra = "user@otra.example"
        self.sesion_en(R1, [{"type": "ai-title", "aiTitle": "Se queda"}, user("x")])
        self.sesion_en(R2, [{"type": "ai-title", "aiTitle": "Se va"}, user("x")], otra)
        p = self.panel(("srv", self.HOST), ("otra", otra))
        self.assertEqual({it["sid"] for it in p.items}, {R1, R2})
        self.maquinas(("srv", self.HOST))
        p.setup["ts"] = 0
        p.recolectar()
        self.assertEqual({it["sid"] for it in p.items}, {R1})
        self.assertNotIn("Se va", self.pantalla(p))

    def test_una_maquina_quitada_de_la_config_deja_de_tener_su_ssh_vivo(self):
        self.modo("cuelga")
        p = self.panel_sin_esperar(("srv", self.HOST))
        for _ in range(100):
            if (self.modos / "pid").exists():
                break
            time.sleep(0.05)
        pid = int((self.modos / "pid").read_text())
        os.kill(pid, 0)  # sigue vivo
        self.config("")
        p.setup["ts"] = 0
        p.recolectar()
        with self.assertRaises(ProcessLookupError):
            os.kill(pid, 0)

    def panel_sin_esperar(self, *lista):
        self.maquinas(*lista)
        p = m.Panel(30)
        self.addCleanup(p.maquinas.cerrar)
        p.maquinas.tick()
        return p

    def test_dos_replies_remotos_seguidos_no_lanzan_dos_delegate_a_la_vez(self):
        self.worker_en(R1)
        (self.tmp / "delegate.duerme").write_text("")  # el delegate tarda en arrancar claude: no hay proceso claude todavía

        def matar_delegates():
            llamadas = self.tmp / "delegate.calls"
            for pid in llamadas.read_text().split() if llamadas.exists() else []:
                try:
                    os.kill(int(pid), 9)
                except OSError:
                    pass
        self.addCleanup(matar_delegates)
        primero = self.cli("responder", R1, "respuesta 1")
        self.assertEqual(primero.returncode, 0, primero.stdout + primero.stderr)
        for _ in range(100):
            if (self.tmp / "delegate.calls").exists():
                break
            time.sleep(0.05)
        segundo = self.cli("responder", R1, "respuesta 2")
        self.assertNotEqual(segundo.returncode, 0)
        self.assertIn("sigue trabajando", segundo.stdout)
        time.sleep(0.3)
        self.assertEqual(len((self.tmp / "delegate.calls").read_text().split()), 1)  # el segundo no lanzó nada
        self.assertEqual((self.tmp / "delegate.args").read_text().splitlines()[-1], "respuesta 1")

    def test_responder_vuelve_a_andar_cuando_el_reply_anterior_ya_termino(self):
        self.worker_en(R1)
        self.assertEqual(self.cli("responder", R1, "uno").returncode, 0)
        for _ in range(100):
            if (self.tmp / "delegate.padre").exists():
                break
            time.sleep(0.05)
        time.sleep(0.3)  # termina solo: no duerme
        self.assertEqual(self.cli("responder", R1, "dos").returncode, 0)

    def test_responder_y_detener_con_argumentos_incorrectos_dicen_el_uso_y_salen_con_2(self):
        for args in (("responder", R1), ("responder",), ("detener",), ("detener", R1, "de más")):
            with self.subTest(args=args):
                r = self.cli(*args)
                self.assertEqual(r.returncode, 2)
                self.assertIn("uso: jaiv", r.stderr)
                self.assertNotIn("agentes", r.stdout)  # no cayó al panel

    def test_dos_x_seguidas_sobre_la_misma_remota_no_pisan_la_primera(self):
        self.worker_en(R1, estado="corriendo")
        self.claude_corriendo(R1)
        p = self.panel()
        self.tecla(p, "x", R1, ["si"])
        primera = p.detenciones[R1]
        self.tecla(p, "x", R1, ["si"])
        self.assertIs(p.detenciones[R1], primera)
        self.assertIn("en curso", p.aviso)
        self.esperar_fin(p, p.detenciones)
        self.assertEqual(len([a for a in self.acciones() if a.startswith("jaiv detener")]), 1)

    # ── doctor ──
    def test_doctor_lista_y_prueba_cada_maquina(self):
        self.sesion_en(R1, [user("x")])
        self.maquinas(("srv", self.HOST), ("caida", "user@caida.example"))
        self.modo("falla", "user@caida.example")
        txt = self.doctor()
        self.assertRegex(txt, r"máquinas +2")
        self.assertRegex(txt, rf"(?m)^ +srv +{self.HOST} · ✓ 1 sesión$")
        self.assertRegex(txt, r"(?m)^ +caida +user@caida\.example · ✗ .*Connection refused")
        for invocacion in self.invocaciones():
            self.assertIn("BatchMode=yes", invocacion)
            self.assertIn("ConnectTimeout=5", invocacion)

    def test_doctor_no_se_cuelga_con_una_maquina_que_no_contesta(self):
        self.modo("cuelga")
        m.MAQUINA_MAX_S = 1.5
        self.maquinas(("srv", self.HOST))
        t0 = time.monotonic()
        txt = self.doctor()
        self.assertLess(time.monotonic() - t0, 10)
        self.assertRegex(txt, r"srv .* ✗ sin respuesta en 1\.5 s")

    def test_doctor_con_una_maquina_mal_escrita_lo_dice_y_no_falla(self):
        self.config('[[maquina]]\nssh = 5\n[[maquina]]\nnombre = "ok"\nssh = "user@srv.example"\n')
        txt = self.doctor()
        self.assertRegex(txt, r"⚠ config +\[\[maquina\]\].*ignoro")
        self.assertRegex(txt, r"máquinas +1")  # la bien escrita se prueba igual
        self.assertRegex(txt, rf"(?m)^ +ok +{self.HOST} · ")


class FiltrosNombresYFijadas(Maquina):
    """Búsqueda con prefijos a: s: n: o:, nombre local de cada agente y agentes fijados arriba; lo local persiste."""

    S1, S2, S3 = "11111111-0000-0000-0000-000000000000", "22222222-0000-0000-0000-000000000000", "33333333-0000-0000-0000-000000000000"

    def poblar(self):
        q = {"questions": [{"question": "¿Despliego?", "options": [{"label": "Sí"}]}]}
        self.sesion(self.S1, [{"type": "ai-title", "aiTitle": "Arreglar login"}, dueno(UUID_P), user("x", cwd="/w/app"), texto("¿Sigo con el login?")], edad_s=30)
        self.sesion(self.S2, [{"type": "ai-title", "aiTitle": "Migrar base"}, dueno(UUID_S), user("x", cwd="/w/api"), tool("t1", "Read", {"file_path": "/a"})], edad_s=20)
        self.sesion(self.S3, [{"type": "ai-title", "aiTitle": "Revisar PR"}, dueno(UUID_P), user("x", cwd="/w/app"), tool("q1", "AskUserQuestion", q)], edad_s=10)
        p = m.Panel(30)
        p.recolectar()
        return p

    def test_el_orden_por_defecto_es_el_de_nacimiento_y_un_cambio_de_estado_no_mueve_la_tarjeta(self):
        q = {"questions": [{"question": "¿Despliego?", "options": [{"label": "Sí"}]}]}
        nace = lambda s: iso(time.time() - s)
        self.sesion(self.S1, [user("x", ts=nace(2000)), texto("¿Sigo con el login?")], edad_s=30)
        self.sesion(self.S2, [user("x", ts=nace(1000)), tool("t1", "Read", {"file_path": "/a"})], edad_s=20)
        s3 = self.sesion(self.S3, [user("x", ts=nace(3000)), tool("q1", "AskUserQuestion", q)], edad_s=10)
        p = m.Panel(30)
        p.recolectar()
        orden = lambda: [it["sid"] for it in p.visibles()]
        grupos = lambda: {it["sid"][0]: it["grupo"] for it in p.items}
        self.assertEqual(orden(), [self.S3, self.S1, self.S2])  # nacieron en ese orden; el estado sería S3, S2, S1
        self.assertIn("orden lanzamiento", sin_color(p.cabecera(p.visibles(), 250)))
        antes = grupos()
        with s3.open("a") as f:  # S3 termina su turno; S2 pide algo y pasa a atención
            f.write(json.dumps(resultado("q1")) + "\n" + json.dumps(texto("listo")) + "\n")
        with (self.proj / f"{self.S2}.jsonl").open("a") as f:
            f.write(json.dumps(tool("q2", "AskUserQuestion", q)) + "\n")
        p.recolectar()
        self.assertNotEqual(grupos(), antes)
        self.assertEqual(orden(), [self.S3, self.S1, self.S2])
        m.entrada(p, "o")  # «estado» sigue disponible con o
        self.assertIn("orden estado", sin_color(p.cabecera(p.visibles(), 250)))
        self.assertEqual(sorted(orden()), sorted([self.S1, self.S2, self.S3]))
        self.assertEqual(orden(), [it["sid"] for it in sorted(p.items, key=lambda it: (it["grupo"], -it["s"].mtime))])
        m.entrada(p, "o"), m.entrada(p, "o"), m.entrada(p, "o"), m.entrada(p, "o")
        self.assertEqual(orden(), [self.S3, self.S1, self.S2])  # y la vuelta termina otra vez en el de salida

    def test_una_sesion_sin_hora_en_sus_primeras_entradas_no_salta_cuando_la_trae(self):
        a, b = "aaaaaaaa-0000-0000-0000-000000000000", "bbbbbbbb-0000-0000-0000-000000000000"
        fa = self.sesion(a, [{"type": "ai-title", "aiTitle": "Sin hora"}, user("x")], edad_s=5)
        self.sesion(b, [user("x", ts=iso(time.time() - 3000)), texto("listo")], edad_s=10)
        p = m.Panel(30)
        p.recolectar()
        orden = lambda: [it["sid"] for it in p.visibles()]
        self.assertEqual(orden(), [b, a])  # la que no trae hora cuenta desde que se vio
        with fa.open("a") as f:
            f.write(json.dumps(texto("hola") | {"timestamp": iso(time.time() - 4000)}) + "\n")  # y trae una hora anterior a la de b
        p.recolectar()
        self.assertEqual(orden(), [b, a])

    def busca(self, p, consulta):
        p.busqueda = consulta
        return sorted(it["sid"][0] for it in p.visibles())

    def test_cada_prefijo_filtra_su_campo(self):
        p = self.poblar()
        casos = {"a:delegate": "2", "a:princ": "13", "s:input": "1", "s:ejecutando": "2", "s:pregunta": "3", "n:login": "1",
                 "n:revisar": "3", "o:api": "2", "o:app": "13", "N:LOGIN": "1"}
        for consulta, esperados in casos.items():
            with self.subTest(consulta):
                self.assertEqual("".join(self.busca(p, consulta)), esperados)

    def test_los_prefijos_se_combinan_y_el_resto_es_la_busqueda_de_siempre(self):
        p = self.poblar()
        self.assertEqual(self.busca(p, "a:principal o:app s:input"), ["1"])
        self.assertEqual(self.busca(p, "a:principal revisar"), ["3"])
        self.assertEqual(self.busca(p, "a:delegate n:login"), [])
        self.assertEqual(self.busca(p, "Migrar base"), ["2"])  # sin prefijos: el texto entero, con espacios
        self.assertEqual(self.busca(p, "x:foo"), [])  # un prefijo que no existe es texto

    def test_s_tambien_acepta_el_nombre_del_grupo_de_estado(self):
        p = self.poblar()
        self.assertEqual(self.busca(p, "s:atención"), ["3"])
        self.assertEqual(self.busca(p, "s:trabajando"), ["2"])

    def test_la_ayuda_explica_cada_prefijo(self):
        p = m.Panel(30)
        p.ayuda = True
        txt = "\n".join(sin_color(l) for l in p.pantalla(120, 40))
        for prefijo, significado in (("a:", "cuenta"), ("s:", "estado"), ("n:", "nombre"), ("o:", "origen")):
            self.assertRegex(txt, rf"{prefijo}.*{significado}")

    def teclear(self, p, *teclas):
        for k in teclas:
            m.entrada(p, k)

    def test_renombrar_cambia_el_titulo_se_busca_por_el_y_persiste(self):
        p = self.poblar()
        p.pantalla(170, 40)
        p.elegir(next(i for i, it in enumerate(p.orden) if it["sid"] == self.S2))
        self.teclear(p, "e", *"Base de pagos", "\r")
        it = p._por_sid[self.S2]
        self.assertEqual(m.titulo_de(it), "Base de pagos")
        self.assertIn("Base de pagos", sin_color("\n".join(p.card(it, 60, 0, False, time.time()))))
        self.assertEqual(self.busca(p, "n:pagos"), ["2"])
        otro = m.Panel(30)
        otro.recolectar()
        self.assertEqual(m.titulo_de(otro._por_sid[self.S2]), "Base de pagos")  # lo local se guardó
        self.assertEqual(json.loads((m.ESTADO / "panel.json").read_text())["nombres"], {self.S2: "Base de pagos"})

    def test_un_nombre_vacio_restaura_el_original(self):
        p = self.poblar()
        p.pantalla(170, 40)
        p.elegir(0)
        sid = p.orden[0]["sid"]
        original = m.titulo_de(p._por_sid[sid])
        self.teclear(p, "e", *"otro", "\r")
        self.assertEqual(m.titulo_de(p._por_sid[sid]), "otro")
        self.teclear(p, "e", "\r")
        self.assertEqual(m.titulo_de(p._por_sid[sid]), original)
        self.assertEqual(json.loads((m.ESTADO / "panel.json").read_text())["nombres"], {})

    def test_fijar_sube_al_agente_y_no_se_mueve_aunque_cambie_de_estado(self):
        p = self.poblar()
        p.orden_i = [n for n, _ in m.ORDENES].index("estado")  # por estado: con el de nacimiento S1 ya estaría arriba y fijarlo no probaría nada
        self.assertEqual([it["sid"][0] for it in p.visibles()], ["3", "2", "1"])  # orden por estado y actividad
        p.pantalla(170, 40)
        p.elegir(next(i for i, it in enumerate(p.orden) if it["sid"] == self.S1))
        self.teclear(p, "*")
        self.assertEqual([it["sid"][0] for it in p.visibles()], ["1", "3", "2"])
        self.sesion(self.S1, [{"type": "ai-title", "aiTitle": "Arreglar login"}, dueno(UUID_P), user("x", cwd="/w/app"), texto("listo"),
                              user("sigue"), tool("t9", "Read", {"file_path": "/a"})])
        p.recolectar()
        self.assertEqual(p.visibles()[0]["sid"], self.S1)  # cambió de estado, y sigue arriba
        self.assertIn("★", sin_color("\n".join(p.card(p._por_sid[self.S1], 60, 0, False, time.time()))))
        nuevo = m.Panel(30)
        nuevo.recolectar()
        self.assertEqual(nuevo.visibles()[0]["sid"], self.S1)
        p.pantalla(170, 40)
        p.elegir(0)
        self.teclear(p, "*")
        self.assertEqual(p.fijadas, [])
        self.assertEqual(p.visibles()[0]["sid"], self.S3)  # soltada: vuelve el orden de siempre

    def test_las_fijadas_van_en_el_orden_en_que_se_fijaron(self):
        p = self.poblar()
        for sid in (self.S1, self.S3):
            p.pantalla(170, 40)
            p.elegir(next(i for i, it in enumerate(p.orden) if it["sid"] == sid))
            self.teclear(p, "*")
        self.assertEqual([it["sid"][0] for it in p.visibles()], ["1", "3", "2"])

    def test_un_estado_ilegible_no_tumba_el_panel(self):
        m.ESTADO.mkdir(parents=True, exist_ok=True)
        (m.ESTADO / "panel.json").write_text("{no es json")
        p = self.poblar()
        self.assertEqual((p.fijadas, p.nombres, p.agrupar_por), ([], {}, ""))
        (m.ESTADO / "panel.json").write_text(json.dumps({"fijadas": "x", "nombres": [1], "agrupar_por": 5, "plegados": 3}))
        self.assertEqual((m.Panel(30).fijadas, m.Panel(30).nombres, m.Panel(30).agrupar_por), ([], {}, ""))

    def ver(self, p, H=80):
        return [sin_color(l) for l in p.pantalla(170, H)]

    def titulos(self, lineas):
        """Encabezados de grupo y tarjetas, en el orden en que se dibujan."""
        out = []
        for l in lineas:
            out += re.findall(r"^([▾▸] .*?)\s*$", l) + re.findall(r"╭─ ★? ?(Arreglar login|Migrar base|Revisar PR) ", l)
            out += re.findall(r"^(  … \d+ más.*?)\s*$", l)
        return out

    def test_d_rota_sin_agrupar_por_estado_por_carpeta_y_lo_elegido_persiste(self):
        p = self.poblar()
        vistos = [p.agrupar_por]
        for _ in range(3):
            m.entrada(p, "d")
            vistos.append(p.agrupar_por)
        self.assertEqual(vistos, ["", "estado", "directorio", ""])
        m.entrada(p, "d")
        self.assertEqual(json.loads((m.ESTADO / "panel.json").read_text())["agrupar_por"], "estado")
        otro = m.Panel(30)
        self.assertEqual(otro.agrupar_por, "estado")

    def test_por_estado_cada_tarjeta_va_bajo_el_titulo_de_su_grupo_con_su_conteo(self):
        p = self.poblar()
        m.entrada(p, "d")
        self.assertEqual(self.titulos(self.ver(p)), ["▾ te necesitan (1)", "Revisar PR", "▾ trabajando (1)", "Migrar base",
                                                     "▾ esperan tu input (1)", "Arreglar login"])

    def test_por_estado_la_tarjeta_cambia_de_grupo_cuando_cambia_de_estado(self):
        p = self.poblar()
        m.entrada(p, "d")
        self.sesion(self.S2, [{"type": "ai-title", "aiTitle": "Migrar base"}, dueno(UUID_S), user("x", cwd="/w/api"), texto("listo", entry="sdk-cli")])
        p.recolectar()
        self.assertEqual(self.titulos(self.ver(p))[2:4], ["▾ esperan tu input (1)", "Arreglar login"])
        self.assertEqual(self.titulos(self.ver(p))[-2:], ["▾ terminadas (1)", "Migrar base"])

    def test_por_estado_el_orden_dentro_del_grupo_es_el_de_nacimiento_no_el_de_actividad(self):
        for nombre, nace, edad_s in (("Vieja", 600, 100), ("Nueva", 300, 10)):  # la nueva escribió más hace poco
            self.sesion(f"{nombre[0].lower()}0000000-0000-0000-0000-000000000000",
                        [{"type": "ai-title", "aiTitle": nombre}, dueno(UUID_P), user("x", ts=hace(nace)), tool("t1", "Read", {"file_path": "/a"})], edad_s=edad_s)
        p = m.Panel(30)
        p.recolectar()
        m.entrada(p, "d")
        lineas = self.ver(p)
        y = next(k for k, l in enumerate(lineas) if l.startswith("▾ trabajando (2)"))
        fila = lineas[y + 1]
        self.assertLess(fila.index(" Vieja "), fila.index(" Nueva "))

    def test_por_carpeta_el_orden_es_estable_aunque_cambie_el_estado(self):
        p = self.poblar()
        m.entrada(p, "d")
        m.entrada(p, "d")
        antes = self.titulos(self.ver(p))
        self.assertEqual(antes, ["▾ /w/api (1)", "Migrar base", "▾ /w/app (2)", "Arreglar login", "Revisar PR"])
        self.sesion(self.S3, [{"type": "ai-title", "aiTitle": "Revisar PR"}, dueno(UUID_P), user("x", cwd="/w/app"), texto("ya")])
        self.sesion(self.S1, [{"type": "ai-title", "aiTitle": "Arreglar login"}, dueno(UUID_P), user("x", cwd="/w/app"), tool("t2", "Read", {"file_path": "/a"})])
        p.recolectar()
        self.assertEqual(self.titulos(self.ver(p)), antes)

    def test_cada_zona_de_click_cae_sobre_su_tarjeta_en_vista_agrupada(self):
        p = self.poblar()
        for modo in ("estado", "directorio"):
            p.agrupar_por = modo
            lineas = self.ver(p)
            for x0, x1, y0, y1, i in p.rects:
                titulo = m.titulo_de(p.orden[i])
                self.assertIn(f" {titulo} ", lineas[y0 - 1][x0 - 1:x1], (modo, titulo))

    def test_espacio_pliega_los_grupos_menos_el_de_la_tarjeta_elegida_y_vuelve_a_desplegar(self):
        p = self.poblar()
        m.entrada(p, "d")
        self.ver(p)
        p.elegir(next(i for i, it in enumerate(p.orden) if it["sid"] == self.S2))
        m.entrada(p, " ")
        self.assertEqual(self.titulos(self.ver(p)), ["▸ te necesitan (1)", "▾ trabajando (1)", "Migrar base", "▸ esperan tu input (1)"])
        self.assertEqual(p.elegida()["sid"], self.S2)
        self.assertEqual(sorted(json.loads((m.ESTADO / "panel.json").read_text())["plegados"]), ["estado:0", "estado:2"])
        m.entrada(p, " ")
        self.assertEqual(len([t for t in self.titulos(self.ver(p)) if t.startswith("▾")]), 3)

    def test_un_click_en_el_titulo_pliega_o_despliega_ese_grupo(self):
        p = self.poblar()
        m.entrada(p, "d")
        lineas = self.ver(p)
        y = next(k for k, l in enumerate(lineas, 1) if l.startswith("▾ trabajando"))
        m.entrada(p, f"\x1b[<0;3;{y}M")
        self.assertEqual(p.plegados, {"estado:1"})
        self.assertIn("▸ trabajando (1)", self.titulos(self.ver(p)))
        m.entrada(p, f"\x1b[<0;3;{y}M")
        self.assertEqual(p.plegados, set())

    def terminadas(self, n):
        for k in range(n):
            self.sesion(f"{k + 4:08x}-0000-0000-0000-000000000000", [{"type": "ai-title", "aiTitle": f"Hecha {k}"}, user("x", entry="sdk-cli", cwd="/w/z"),
                                                                       texto("ok", entry="sdk-cli")], edad_s=100 + k)
        p = m.Panel(30)
        p.recolectar()
        m.entrada(p, "d")
        return p

    def test_las_terminadas_muestran_pocas_y_un_mas_que_se_abre_con_mas_y_se_cierra_con_menos(self):
        p = self.terminadas(6)
        lineas = self.ver(p, 120)
        self.assertIn("▾ terminadas (6)", lineas)
        self.assertEqual(len(re.findall(r"╭─ Hecha \d", "\n".join(lineas))), 4)
        self.assertTrue(any(l.startswith("  … 2 más") for l in lineas))
        m.entrada(p, "+")
        lineas = self.ver(p, 120)
        self.assertEqual(len(re.findall(r"╭─ Hecha \d", "\n".join(lineas))), 6)
        self.assertFalse(any("… " in l and "más" in l for l in lineas))
        m.entrada(p, "-")
        self.assertTrue(any(l.startswith("  … 2 más") for l in self.ver(p, 120)))

    def test_un_click_en_el_mas_muestra_todas(self):
        p = self.terminadas(6)
        y = next(k for k, l in enumerate(self.ver(p, 120), 1) if l.startswith("  … 2 más"))
        m.entrada(p, f"\x1b[<0;4;{y}M")
        self.assertEqual(len(re.findall(r"╭─ Hecha \d", "\n".join(self.ver(p, 120)))), 6)

    def test_las_fijadas_forman_su_propio_grupo_arriba_al_agrupar(self):
        p = self.poblar()
        m.entrada(p, "d")
        self.ver(p)
        p.elegir(next(i for i, it in enumerate(p.orden) if it["sid"] == self.S1))
        m.entrada(p, "*")
        self.assertEqual(self.titulos(self.ver(p))[:2], ["▾ ★ fijadas (1)", "Arreglar login"])
        self.assertNotIn("▾ esperan tu input (1)", self.titulos(self.ver(p)))

    def test_navegar_en_vista_agrupada_baja_por_filas_sin_perder_la_seleccion(self):
        p = self.poblar()
        m.entrada(p, "d")
        self.ver(p)
        visto = []
        for _ in range(3):
            visto.append(p.orden[p.sel]["sid"][0])
            m.entrada(p, "j")
            self.ver(p)
        self.assertEqual(visto, ["3", "2", "1"])
        m.entrada(p, "\r")
        self.assertEqual(p.detalle, self.S1)

    def test_un_agrupado_con_poco_alto_sigue_mostrando_la_tarjeta_elegida(self):
        p = self.poblar()
        m.entrada(p, "d")
        for _ in range(2):
            p.pantalla(170, 22)  # como en el bucle: se dibuja entre una tecla y la siguiente
            m.entrada(p, "j")
        self.assertIn("11111111 Arreglar login", "\n".join(sin_color(l) for l in p.pantalla(170, 22)))


class EstadoDePRs(Base):
    """Estado de los PR con `gh pr view` (gh falso en el PATH): opcional, con caché y como mucho cada 60 s por PR."""

    RESPUESTAS = {
        1: {"state": "OPEN", "reviewDecision": "", "statusCheckRollup": [{"status": "COMPLETED", "conclusion": "FAILURE"}]},
        2: {"state": "OPEN", "reviewDecision": "", "statusCheckRollup": [{"status": "IN_PROGRESS", "conclusion": ""},
                                                                         {"status": "COMPLETED", "conclusion": "SUCCESS"}]},
        3: {"state": "MERGED", "reviewDecision": "APPROVED", "statusCheckRollup": []},
        4: {"state": "OPEN", "reviewDecision": "REVIEW_REQUIRED", "statusCheckRollup": [{"status": "COMPLETED", "conclusion": "SUCCESS"},
                                                                                       {"state": "SUCCESS"}]},
        5: {"state": "OPEN", "reviewDecision": "APPROVED", "statusCheckRollup": [{"status": "COMPLETED", "conclusion": "SKIPPED"}]},
        6: {"state": "OPEN", "reviewDecision": "CHANGES_REQUESTED", "statusCheckRollup": []},
        8: {"state": "CLOSED", "reviewDecision": "", "statusCheckRollup": []},
        9: {"state": "OPEN", "reviewDecision": "", "statusCheckRollup": [{"state": "PENDING"}]},
    }
    ESPERADO = {1: "fallando", 2: "esperando CI", 3: "mergeado", 4: "listo para revisar", 5: "aprobado", 6: "cambios pedidos",
                7: None, 8: "cerrado", 9: "esperando CI"}

    def setUp(self):
        super().setUp()
        self.gh = self.tmp / "gh-datos"
        self.gh.mkdir()
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        (self.bin / "gh").write_text(
            '#!/bin/sh\necho "$@" >> "$GH_DATOS/llamadas.log"\nn=${3##*/}\n'
            '[ -f "$GH_DATOS/$n.json" ] || { echo "no encontrado" >&2; exit 1; }\ncat "$GH_DATOS/$n.json"\n')
        (self.bin / "gh").chmod(0o755)
        for n, d in self.RESPUESTAS.items():
            (self.gh / f"{n}.json").write_text(json.dumps(d))
        for nombre, valor in (("PATH", f"{self.bin}:{os.environ['PATH']}"), ("GH_DATOS", str(self.gh))):
            self.addCleanup(lambda k=nombre, v=os.environ.get(nombre): os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v))
            os.environ[nombre] = valor
        m.GH = "gh"
        self.sesion("s1", [{"type": "ai-title", "aiTitle": "maker bot"}, user("x")] + [pr(n, hace(100 - n)) for n in range(1, 10)] + [tool("t1", "Read")])
        self.p = m.Panel(30)
        self.p.recolectar()
        self.addCleanup(self.p.prs.cerrar)

    def llamadas(self):
        f = self.gh / "llamadas.log"
        return f.read_text().splitlines() if f.exists() else []

    def estados(self):
        return {n: self.p.prs.estado(f"https://github.com/acme/app/pull/{n}") for n in range(1, 10)}

    def test_cada_pr_queda_en_su_estado_y_un_gh_que_falla_no_dice_nada(self):
        self.p.prs.esperar(self.p.urls_pr())
        self.assertEqual(self.estados(), self.ESPERADO)

    def detalle(self, p):
        p.detalle = p.items[0]["sid"]
        return "\n".join(sin_color(l) for l in p.pantalla(170, 60, interactivo=False))

    def test_el_agente_cuenta_sus_pr_mergeados_cerrados_sin_merge_y_abiertos(self):
        self.assertIsNone(self.p.prs_de(self.p.items[0]))  # aún sin ningún estado leído
        self.assertNotIn("PRs:", self.detalle(self.p))
        self.p.prs.esperar(self.p.urls_pr())
        self.assertEqual(self.p.prs_de(self.p.items[0]), (1, 1, 6))  # el 7 no se pudo leer: no cuenta como nada
        self.assertIn("PRs: mergeados 1 · cerrados sin merge 1 · abiertos 6", self.detalle(self.p))

    def test_sin_gh_no_se_muestra_el_reparto_de_pr(self):
        m.GH = "gh-que-no-existe-en-tests"
        p = m.Panel(30)
        p.recolectar()
        p.prs.esperar(p.urls_pr())
        self.assertIsNone(p.prs_de(p.items[0]))
        self.assertNotIn("PRs:", self.detalle(p))

    def test_con_checks_fallando_y_corriendo_a_la_vez_manda_el_fallo(self):
        d = {"state": "OPEN", "reviewDecision": "APPROVED",
             "statusCheckRollup": [{"status": "IN_PROGRESS", "conclusion": ""}, {"status": "COMPLETED", "conclusion": "FAILURE"}]}
        self.assertEqual(m.estado_pr(d), "fallando")
        d["statusCheckRollup"] = [{"state": "PENDING"}, {"state": "ERROR"}]
        self.assertEqual(m.estado_pr(d), "fallando")

    def test_un_borrador_no_esta_listo_para_revisar_y_un_check_esperado_es_espera(self):
        ok = [{"status": "COMPLETED", "conclusion": "SUCCESS"}]
        self.assertEqual(m.estado_pr({"state": "OPEN", "isDraft": True, "reviewDecision": "REVIEW_REQUIRED", "statusCheckRollup": ok}), "borrador")
        self.assertEqual(m.estado_pr({"state": "OPEN", "isDraft": False, "reviewDecision": "REVIEW_REQUIRED", "statusCheckRollup": ok}),
                         "listo para revisar")
        self.assertEqual(m.estado_pr({"state": "OPEN", "isDraft": True, "statusCheckRollup": [{"conclusion": "FAILURE"}]}), "fallando")
        self.assertEqual(m.estado_pr({"state": "MERGED", "isDraft": True, "statusCheckRollup": []}), "mergeado")
        self.assertEqual(m.estado_pr({"state": "OPEN", "statusCheckRollup": [{"state": "EXPECTED"}]}), "esperando CI")
        self.assertIn("borrador", m.PR_COLOR)

    def test_pide_solo_los_campos_que_usa_y_con_la_url_entera(self):
        self.p.prs.esperar(self.p.urls_pr())
        self.assertIn("pr view https://github.com/acme/app/pull/4 --json state,statusCheckRollup,reviewDecision,isDraft", self.llamadas())

    def test_no_repite_un_pr_antes_de_60_s_y_uno_cerrado_o_mergeado_nunca(self):
        urls = self.p.urls_pr()
        self.p.prs.esperar(urls)
        self.p.prs.tick(urls)
        self.assertEqual(len(self.llamadas()), 9)
        for u in urls:
            ts, est = self.p.prs.datos[u]
            self.p.prs.datos[u] = (ts - 61, est)
        self.p.prs.esperar(urls)
        self.assertEqual(len(self.llamadas()), 9 + 9 - 2)  # el mergeado (3) y el cerrado (8) no se vuelven a pedir

    def test_un_gh_que_falla_se_reintenta_a_los_60_s_y_conserva_lo_ultimo_que_supo(self):
        urls = self.p.urls_pr()
        self.p.prs.esperar(urls)
        self.assertEqual(self.p.prs.estado("https://github.com/acme/app/pull/4"), "listo para revisar")
        (self.gh / "4.json").unlink()
        u = "https://github.com/acme/app/pull/4"
        self.p.prs.datos[u] = (self.p.prs.datos[u][0] - 61, self.p.prs.datos[u][1])
        self.p.prs.esperar(urls)
        self.assertEqual(self.p.prs.estado(u), "listo para revisar")
        self.assertEqual(sum(1 for l in self.llamadas() if "/pull/4 " in l), 2)

    def test_la_vista_de_prs_pinta_cada_estado_y_abre_con_los_listos_para_revisar(self):
        tty, m.TTY = m.TTY, True
        self.addCleanup(setattr, m, "TTY", tty)
        self.p.prs.esperar(self.p.urls_pr())
        m.entrada(self.p, "p")
        crudas = self.p.pantalla(200, 60)
        lineas = [sin_color(l) for l in crudas]
        self.assertTrue(any(l.startswith("LISTO PARA REVISAR (1)") for l in lineas), lineas)
        filas = [l for l in lineas if re.search(r"#\d ", l)]
        self.assertEqual(re.search(r"#(\d)", filas[0])[1], "4")  # el listo, primero
        for n, estado in ((1, "fallando"), (2, "esperando CI"), (3, "mergeado"), (5, "aprobado"), (6, "cambios pedidos"), (8, "cerrado")):
            fila = next(l for l in filas if f"#{n} " in l)
            self.assertIn(estado, fila)
            cruda = next(c_ for c_ in crudas if f"#{n} " in sin_color(c_))
            self.assertIn(f"\x1b[{m.PR_COLOR[estado]}m", cruda, estado)
        self.assertNotIn("None", "\n".join(lineas))

    def test_la_tarjeta_dice_como_va_su_ultimo_pr(self):
        self.p.prs.esperar(self.p.urls_pr())
        linea = self.p.lineas_de(self.p.items[0], time.time())[2][4][0]
        self.assertRegex(linea, r"#9 app · esperando CI$")

    def test_sin_gh_nada_se_consulta_y_nada_se_muestra(self):
        m.GH = "gh-que-no-existe-en-tests"
        p = m.Panel(30)
        p.recolectar()
        p.prs.esperar(p.urls_pr())
        self.assertEqual(self.llamadas(), [])
        m.entrada(p, "p")
        lineas = [sin_color(l) for l in p.pantalla(200, 60)]
        self.assertFalse(any("LISTO PARA REVISAR" in l for l in lineas))
        self.assertFalse(any(e in l for l in lineas for e in ("fallando", "esperando CI", "aprobado")))
        self.assertEqual(len([l for l in lineas if re.search(r"#\d ", l)]), 9)

    def test_una_url_rara_no_se_le_pasa_a_gh(self):
        self.p.prs.tick(["--web", "http://x", "https://github.com/acme/app/pull/4"])
        self.p.prs.esperar(["--web", "https://github.com/acme/app/pull/4"])
        self.assertEqual([l.split()[2] for l in self.llamadas()], ["https://github.com/acme/app/pull/4"])

    def test_la_captura_de_una_vez_espera_a_gh_y_cierra(self):
        salida = io.StringIO()
        cambios = [(m.Uso, "esperar", lambda u: None), (m.Memoria, "esperar", lambda mem: None), (m.Agentes, "esperar", lambda ag, c_: None),
                   (m.sys, "stdout", salida)]
        originales = [(obj, nombre, getattr(obj, nombre)) for obj, nombre, _ in cambios]
        try:
            for obj, nombre, valor in cambios:
                setattr(obj, nombre, valor)
            m.panel(["--una", "--sin-uso", "-g"])
        finally:
            for obj, nombre, valor in originales:
                setattr(obj, nombre, valor)
        self.assertEqual(len(self.llamadas()), 9)


    def test_con_un_gh_lento_la_captura_de_una_vez_no_espera_mas_de_unos_segundos(self):
        (self.bin / "gh").write_text('#!/bin/sh\necho "$@" >> "$GH_DATOS/llamadas.log"\nexec sleep 30\n')
        salida = io.StringIO()
        cambios = [(m.Uso, "esperar", lambda u: None), (m.Memoria, "esperar", lambda mem: None), (m.Agentes, "esperar", lambda ag, c_: None),
                   (m.sys, "stdout", salida)]
        originales = [(obj, nombre, getattr(obj, nombre)) for obj, nombre, _ in cambios]
        t0 = time.monotonic()
        try:
            for obj, nombre, valor in cambios:
                setattr(obj, nombre, valor)
            m.panel(["--una", "--sin-uso", "-g"])
        finally:
            for obj, nombre, valor in originales:
                setattr(obj, nombre, valor)
        self.assertLess(time.monotonic() - t0, 8)
        self.assertGreaterEqual(len(self.llamadas()), 1)
        self.assertIn("maker bot", sin_color(salida.getvalue()))  # la captura salió igual, sin estado de PR


class EstadosVisuales(Base):
    """Cada estado se dice con glifo, color y peso (y el glifo basta sin color); las terminadas envejecen y se pliegan sin mover a las demás."""

    def panel(self):
        p = m.Panel(30)
        p.recolectar()
        return p

    def con_color(self, no_color=False):
        for nombre, valor in (("TTY", True), ("NO_COLOR", no_color)):
            self.addCleanup(setattr, m, nombre, getattr(m, nombre, None))
            setattr(m, nombre, valor)

    def casos(self):
        bg = {"type": "user", "timestamp": hace(60), "message": {"content": [{"type": "tool_result", "tool_use_id": "b1",
              "content": "Command running in background with ID: bkk111. Output is being written to: /tmp/x"}]}}
        repetido = [user("x")]
        for k in range(3):
            repetido += [tool(f"r{k}", "Bash", {"command": "ls"}), resultado(f"r{k}")]
        return {
            "necesita": [user("x"), tool("q1", "AskUserQuestion", {"questions": [{"question": "¿Sigo?"}]})],
            "alarma": repetido,
            "fallida": [user("x"), error_final()],
            "trabajando": [user("x"), tool("t1", "Read")],
            "esperando": [user("orquesta"), tool("b1", "Bash", {"command": "x", "run_in_background": True}), bg, texto("lancé")],
            "terminada": [user("x", entry="sdk-cli"), texto("ok", entry="sdk-cli")],
            "detenida": [user("x"), user("[Request interrupted by user]")],
            "durmiendo": [{**user("/loop revisa el CI"), "timestamp": hace(70)},
                          {**tool("w1", "ScheduleWakeup", {"delaySeconds": 1200, "reason": "CI"}), "timestamp": hace(60)},
                          {**resultado("w1"), "timestamp": hace(55)}, {**texto("Vuelvo en 20 min"), "timestamp": hace(50)}],
            "espera": [user("x"), texto("¿Sigo?")],
            "quieta": [user("x"), texto("listo")],  # en reposo
        }

    GLIFO = {"necesita": "?", "alarma": "!", "fallida": "✗", "esperando": "◑", "espera": "○", "terminada": "✓",
             "detenida": "■", "durmiendo": "☾", "quieta": "·"}
    CODIGO = {"necesita": "1;33", "alarma": "1;31", "fallida": "1;31", "trabajando": "36", "esperando": "36", "espera": "2;35",
              "terminada": "32", "detenida": "90", "durmiendo": "2;36", "quieta": "2;90"}

    def por_estado(self):
        casos = self.casos()
        for k, entradas in enumerate(casos.values()):
            self.sesion(f"{k:08x}-0000-0000-0000-000000000000", entradas, edad_s=5)
        p = self.panel()
        p.replies[f"{list(casos).index('espera'):08x}-0000-0000-0000-000000000000"] = (None, None)  # ya contestaste: la tarjeta no pide respuesta
        return p, {nombre: p._por_sid[f"{k:08x}-0000-0000-0000-000000000000"] for k, nombre in enumerate(casos)}

    def test_dos_estados_distintos_nunca_comparten_glifo(self):
        glifos = [g for g, _, _ in m.ESTILOS.values() if g]
        self.assertEqual(len(glifos), len(set(glifos)))
        self.assertFalse(set("".join(glifos)) & set(m.SPINNER))
        self.assertTrue(all(color and peso is not None for _, color, peso in m.ESTILOS.values()))

    def test_cada_sesion_muestra_el_glifo_el_color_y_el_peso_de_su_estado(self):
        p, items = self.por_estado()
        self.con_color()
        ahora = time.time()
        for nombre, it in items.items():
            with self.subTest(nombre):
                self.assertEqual(m.estado_visual(it, ahora), nombre)
                fila = p.card(it, 70, 0, False, ahora)[2]
                glifo = sin_color(fila)[2]
                self.assertTrue(glifo in m.SPINNER if nombre == "trabajando" else glifo == self.GLIFO[nombre], (nombre, glifo))
                self.assertIn(f"\x1b[{self.CODIGO[nombre]}m", fila)

    def test_sin_color_el_glifo_sigue_distinguiendo_el_estado_y_no_sale_ningun_codigo(self):
        p, items = self.por_estado()
        self.con_color(no_color=True)
        glifos = {}
        for nombre, it in items.items():
            filas = p.card(it, 70, 0, False, time.time())
            self.assertFalse(any("\x1b" in f for f in filas), nombre)
            glifos[nombre] = sin_color(filas[2])[2]
        self.assertEqual(len({g if g not in m.SPINNER else "·spinner" for g in glifos.values()}), len(glifos))

    def test_la_terminada_pasa_de_verde_a_gris_con_el_tiempo(self):
        for sid, edad_s in (("a" * 8, 30), ("b" * 8, m.TERMINADA_GRIS_S + 60)):
            self.sesion(sid, [user("x", entry="sdk-cli"), texto("ok", entry="sdk-cli")], edad_s=edad_s)
        p = self.panel()
        self.con_color()
        filas = {sid: p.card(p._por_sid[sid], 70, 0, False, time.time())[2] for sid in ("a" * 8, "b" * 8)}
        self.assertIn("\x1b[32m", filas["a" * 8])
        self.assertIn("\x1b[90m", filas["b" * 8])
        self.assertNotIn("\x1b[32m", filas["b" * 8])

    def poblar_terminadas(self):
        viejas = m.TERMINADA_PLIEGA_S + 300
        for titulo, entradas, edad_s in (
                ("Trab", [user("x"), tool("t1", "Read")], 5), ("Idle", [user("x"), texto("¿Sigo?")], 100),
                ("Fin reciente", [user("x", entry="sdk-cli"), texto("ok", entry="sdk-cli")], 60),
                ("Fin vieja 1", [user("x", entry="sdk-cli"), texto("ok", entry="sdk-cli")], viejas),
                ("Fin vieja 2", [user("x", entry="sdk-cli"), texto("ok", entry="sdk-cli")], viejas + 60),
                ("Quieta", [user("<command-name>/agents</command-name>")], 5)):
            self.sesion(titulo.replace(" ", "-"), [{"type": "ai-title", "aiTitle": titulo}, *entradas], edad_s=edad_s)
        return self.panel()

    def test_las_terminadas_viejas_se_pliegan_en_una_linea_sin_mover_a_las_demas(self):
        p = self.poblar_terminadas()
        completo = [m.titulo_de(it) for it in p.visibles()]
        self.assertEqual(completo, ["Fin reciente", "Fin vieja 1", "Fin vieja 2", "Idle", "Quieta", "Trab"])  # nacimiento; sin hora, por id
        txt = "\n".join(sin_color(l) for l in p.pantalla(170, 80, interactivo=False))
        plegado = [m.titulo_de(it) for it in p.orden]
        self.assertEqual(plegado, [t for t in completo if not t.startswith("Fin vieja")])  # las demás, en el mismo orden
        self.assertIn("… 2 terminadas", txt)
        self.assertNotIn("Fin vieja", txt)
        m.entrada(p, "+")
        txt = "\n".join(sin_color(l) for l in p.pantalla(170, 80, interactivo=False))
        self.assertEqual([m.titulo_de(it) for it in p.orden], completo)
        self.assertNotIn("… 2 terminadas", txt)

    def test_una_terminada_fijada_no_se_pliega(self):
        p = self.poblar_terminadas()
        p.fijadas = [next(it["sid"] for it in p.items if m.titulo_de(it) == "Fin vieja 2")]
        p.pantalla(170, 80, interactivo=False)
        self.assertIn("Fin vieja 2", [m.titulo_de(it) for it in p.orden])

    def test_los_workers_que_preguntan_o_fallan_se_dibujan_como_tales(self):
        self.sesion(RAIZ, [user("orquesta"), texto("listo")])
        (self.runs / "padres.tsv").write_text("".join(f"2026-12-08T10:00:00Z\t{RAIZ}\t{k:08x}-0000-0000-0000-000000000000\timplementar\t/r\n" for k in range(4)))
        for k, estado in enumerate(("pregunta", "bloqueado", "error", "terminado")):
            sid = f"{k:08x}-0000-0000-0000-000000000000"
            self.sesion(sid, [user("tarea", entry="sdk-cli"), tool("so", "StructuredOutput", {}, entry="sdk-cli")], edad_s=5)
            (self.runs / f"{sid}.jsonl").write_text(json.dumps({"structured_output": {"estado": estado, "respuesta": "x"}}) + "\n")
        p = self.panel()
        self.assertEqual([m.estado_visual(p._por_sid[f"{k:08x}-0000-0000-0000-000000000000"], time.time()) for k in range(4)],
                         ["necesita", "fallida", "fallida", "terminada"])

    def test_la_terminada_elegida_no_se_pliega(self):
        p = self.poblar_terminadas()
        p.sel_sid = next(it["sid"] for it in p.items if m.titulo_de(it) == "Fin vieja 1")
        p.pantalla(170, 80, interactivo=False)
        self.assertIn("Fin vieja 1", [m.titulo_de(it) for it in p.orden])
        self.assertNotIn("Fin vieja 2", [m.titulo_de(it) for it in p.orden])

    def test_un_loop_cuyo_sueno_ya_vencio_vuelve_al_reposo(self):
        self.sesion("s1", [{**user("/loop revisa el CI"), "timestamp": hace(2000)},
                           {**tool("w1", "ScheduleWakeup", {"delaySeconds": 600}), "timestamp": hace(1900)},
                           {**resultado("w1"), "timestamp": hace(1890)}, {**texto("Vuelvo en 10 min"), "timestamp": hace(1880)}])
        self.assertEqual(self.panel()._por_sid["s1"]["est"], "en reposo")

    def test_un_destello_breve_marca_el_cambio_de_estado_pero_no_el_estado_con_que_abriste(self):
        self.sesion("s1", [user("x"), texto("listo")])
        p = self.panel()
        self.con_color()
        fila = lambda ahora: p.card(p._por_sid["s1"], 60, 0, False, ahora)[0]
        self.assertNotIn("\x1b[7;", fila(time.time()))
        self.sesion("s1", [user("x"), texto("listo"), user("otro"), tool("t1", "Read")])
        p.recolectar()
        self.assertIn("\x1b[7;", fila(time.time()))
        self.assertNotIn("\x1b[7;", fila(time.time() + m.DESTELLO_S + 1))

    def test_solo_las_tarjetas_que_te_necesitan_parpadean(self):
        self.sesion("q", [user("x"), tool("q1", "AskUserQuestion", {"questions": [{"question": "¿Sigo?"}]})])
        self.sesion("i", [user("x"), texto("listo")])
        p = self.panel()
        self.con_color()
        k = int(time.time() / m.PARPADEO_S)
        a, b = (k + 1) * m.PARPADEO_S + 0.01, (k + 2) * m.PARPADEO_S + 0.01
        fila = lambda sid, ahora: p.card(p._por_sid[sid], 60, 0, False, ahora)[0]
        self.assertNotEqual(fila("q", a), fila("q", b))
        self.assertEqual(fila("i", a), fila("i", b))

    def test_solo_se_redibuja_si_algo_cambio(self):
        p = m.Panel(30)
        self.assertTrue(p.hay_cambio(["a", "b"]))
        self.assertFalse(p.hay_cambio(["a", "b"]))
        self.assertTrue(p.hay_cambio(["a", "c"]))

    def test_un_loop_durmiendo_no_te_espera_ni_entra_en_la_bandeja(self):
        p, items = self.por_estado()
        dormida = items["durmiendo"]
        self.assertTrue(dormida["est"].startswith("durmiendo"))
        self.assertEqual(dormida["grupo"], 4)
        self.assertNotIn(dormida["sid"], [e["sid"] for e in p.bandeja()])


class AccionesDeLaSesion(Maquina):
    """y copia el comando para retomar la sesión y w abre su último PR: el portapapeles y el navegador son programas de verdad."""

    def setUp(self):
        super().setUp()
        self.sale = self.tmp / "sale.txt"
        self.programa("copiador", f'cat > "{self.sale}"')
        self.programa("abridor", f'echo "$@" > "{self.sale}"')
        for nombre, valor in (("PORTAPAPELES", ([str(self.bin / "copiador")],)), ("ABRIR", ([str(self.bin / "abridor")],))):
            self.addCleanup(setattr, m, nombre, getattr(m, nombre, None))
            setattr(m, nombre, valor)

    SID = "e" * 8 + "-0000-0000-0000-000000000000"

    def elegida(self, entradas):
        self.sesion(self.SID, entradas, edad_s=5)
        p = m.Panel(30)
        p.recolectar()
        p.pantalla(170, 40)
        p.elegir(0)
        return p

    def test_y_copia_el_comando_para_retomar_la_sesion_con_la_cuenta_que_la_corre(self):
        p = self.elegida([dueno(UUID_S), user("x", cwd="/w/mi app"), tool("t1", "Read")])
        m.entrada(p, "y")
        self.assertEqual(self.sale.read_text(), f"cd '/w/mi app' && claudedelegate --resume {self.SID}")
        self.assertIn("Copiado", p.aviso)

    def test_y_sin_portapapeles_dice_el_comando_en_el_aviso(self):
        m.PORTAPAPELES = ([str(self.bin / "no-existe")],)
        p = self.elegida([dueno(UUID_S), user("x", cwd="/w/app"), tool("t1", "Read")])
        m.entrada(p, "y")
        self.assertIn(f"--resume {self.SID}", p.aviso)

    def test_w_abre_el_ultimo_pr_de_la_sesion(self):
        p = self.elegida([user("x"), pr(6, hace(200)), pr(7, hace(100)), tool("t1", "Read")])
        m.entrada(p, "w")
        self.assertEqual(self.sale.read_text().strip(), "https://github.com/acme/app/pull/7")

    def test_w_no_abre_una_url_que_no_sea_https(self):
        for url in ("http://example.com/pull/7", "file:///etc/passwd", "javascript:alert(1)"):
            with self.subTest(url):
                p = self.elegida([user("x"), {"type": "pr-link", "prNumber": 7, "prRepository": "acme/app", "prUrl": url}, tool("t1", "Read")])
                m.entrada(p, "w")
                self.assertFalse(self.sale.exists())
                self.assertIn("PR", p.aviso)

    def test_w_sin_pr_no_abre_nada(self):
        p = self.elegida([user("x"), tool("t1", "Read")])
        m.entrada(p, "w")
        self.assertFalse(self.sale.exists())
        self.assertIn("PR", p.aviso)


class ResumenDeUnaLinea(Maquina):
    """Una línea por sesión con Haiku, en segundo plano: caché, como mucho cada 30 s por sesión y solo si el transcript cambió."""

    SID = "f" * 8 + "-0000-0000-0000-000000000000"
    ENTRADAS = [{"type": "ai-title", "aiTitle": "Arreglar login"}, user("arregla el login del api"), texto("Ya cambié el handler")]

    def setUp(self):
        super().setUp()
        self.llamadas = self.tmp / "llamadas.txt"
        self.entorno, self.cwds, self.stdins = self.tmp / "entorno.txt", self.tmp / "cwds.txt", self.tmp / "stdins.txt"
        self.programa("claude-resumen", f'echo "$*" >> "{self.llamadas}"\npwd >> "{self.cwds}"\ncat >> "{self.stdins}"\n'
                      f'echo "[$CLAUDE_CONFIG_DIR][$CLAUDE_CODE_SESSION_ID]" >> "{self.entorno}"\necho "Arregla el login del API"')
        self.fijar("RESUMEN_CADA_S", m.RESUMEN_CADA_S)

    def fijar(self, nombre, valor):
        self.addCleanup(setattr, m, nombre, getattr(m, nombre, None))
        setattr(m, nombre, valor)

    def configurar(self, resumen='[resumen]\ncuenta = "cuenta2"\n'):
        self.config(f'[[cuenta]]\nconfig_dir = "~/.claude"\nnombre = "cuenta2"\ncomando = ["{self.bin}/claude-resumen"]\n\n{resumen}')

    def n_llamadas(self):
        return len(self.llamadas.read_text().splitlines()) if self.llamadas.exists() else 0

    def panel(self, entradas=None):
        self.sesion(self.SID, entradas or self.ENTRADAS, edad_s=5)
        p = m.Panel(30)
        p.recolectar()
        return p

    def esperar(self, p, hasta=5):
        fin = time.time() + hasta
        while time.time() < fin:
            p.resumenes.tick(p.items)
            if not p.resumenes.procs:
                return
            time.sleep(0.05)
        self.fail("el resumen no terminó")

    def linea_de_resumen(self, p):
        return next((l for l in (sin_color(x) for x in p.card(p._por_sid[self.SID], 90, 0, False, time.time())) if l.startswith("│ ≈ ")), "")

    def test_sin_configurar_no_llama_a_nadie(self):
        p = self.panel()
        p.resumenes.tick(p.items)
        time.sleep(0.3)
        self.assertEqual((self.n_llamadas(), p.resumenes.procs), (0, {}))

    def test_apagado_o_con_una_cuenta_que_no_existe_no_llama_a_nadie(self):
        for resumen in ('[resumen]\ncuenta = "cuenta2"\nactivo = false\n', '[resumen]\ncuenta = "nadie"\n'):
            with self.subTest(resumen):
                self.configurar(resumen)
                p = self.panel()
                p.resumenes.tick(p.items)
                time.sleep(0.3)
                self.assertEqual(self.n_llamadas(), 0)

    def test_llama_con_haiku_sin_guardar_sesion_y_la_tarjeta_muestra_el_resumen(self):
        self.configurar()
        p = self.panel()
        self.esperar(p)
        (llamada,) = self.llamadas.read_text().splitlines()
        for flag in ("-p ", "--model haiku", "--no-session-persistence", "--strict-mcp-config", "--disable-slash-commands"):
            self.assertIn(flag, llamada)
        self.assertTrue(llamada.endswith("--tools "), llamada)  # sin herramientas: la lista vacía va al final (el flag toma varios valores)
        self.assertNotIn("arregla el login del api", llamada)  # el extracto no va en argv
        self.assertIn("arregla el login del api", self.stdins.read_text())  # va por stdin
        self.assertIn("≈ Arregla el login del API", self.linea_de_resumen(p))

    def test_corre_fuera_de_la_carpeta_del_panel(self):
        self.configurar()
        self.esperar(self.panel())
        cwd = Path(self.cwds.read_text().strip()).resolve()
        self.assertEqual(cwd, m.ESTADO.resolve())
        self.assertNotEqual(cwd, Path.cwd().resolve())

    def test_la_llamada_no_hereda_la_cuenta_ni_la_sesion_del_entorno_de_jaiv(self):
        for nombre in ("CLAUDE_CONFIG_DIR", "CLAUDE_CODE_SESSION_ID"):
            self.addCleanup(os.environ.pop, nombre, None)
            os.environ[nombre] = "heredado"
        self.configurar()
        self.esperar(self.panel())
        self.assertEqual(self.entorno.read_text().strip(), "[][]")

    def test_si_la_apagas_la_tarjeta_deja_de_mostrar_lo_que_habia_en_la_cache(self):
        self.configurar()
        p = self.panel()
        self.esperar(p)
        self.assertIn("≈", self.linea_de_resumen(p))
        self.configurar('[resumen]\ncuenta = "cuenta2"\nactivo = false\n')
        p2 = m.Panel(30)
        p2.recolectar()
        self.assertEqual(self.linea_de_resumen(p2), "")

    def test_dos_paneles_no_se_pisan_la_cache_en_disco(self):
        self.configurar()
        otro_sid = "e" * 8 + "-0000-0000-0000-000000000000"
        self.sesion(self.SID, self.ENTRADAS, edad_s=5)
        a = m.Panel(30)
        a.recolectar()  # solo conoce su sesión
        self.sesion(otro_sid, self.ENTRADAS, edad_s=5)
        b = m.Panel(30)
        b.recolectar()
        a.items = [it for it in a.items if it["sid"] == self.SID]
        b.items = [it for it in b.items if it["sid"] == otro_sid]
        self.esperar(a)
        self.esperar(b)
        self.assertEqual(sorted(m.Resumenes.leer()), sorted([self.SID, otro_sid]))

    def test_las_sesiones_de_otra_maquina_no_se_resumen(self):
        self.configurar()
        x = dict(sid="r" * 8 + "-0000-0000-0000-000000000000", actividad=time.time(), cwd="/w/app", rama="main", nombre="remota", accion="Read",
                 modelo="opus", ctx=10, costo=None, inicio=None, prs=[], modo="default", cuenta="c", est="espera tu input", grupo=2,
                 alarmas=[], tipo="terminal", padre=None, worker=False, final="", corriendo=False, pregunta=None)
        it = m.item_remoto("srv", 1, x)
        it["extra"], it["s"].fase = False, "fin"
        p = m.Panel(30)
        p.resumenes.tick([it])
        time.sleep(0.3)
        self.assertEqual((self.n_llamadas(), p.resumenes.procs), (0, {}))

    def test_tope_de_llamadas_por_hora_en_cada_panel(self):
        self.configurar()
        self.fijar("RESUMEN_CADA_S", 0)
        self.fijar("RESUMEN_POR_HORA", 2)
        for k in range(4):
            self.sesion(f"{k:08x}-0000-0000-0000-000000000000", self.ENTRADAS, edad_s=5 + k)
        p = m.Panel(30)
        p.recolectar()
        self.esperar(p)
        self.assertEqual(self.n_llamadas(), 2)
        self.esperar(p)
        self.assertEqual(self.n_llamadas(), 2)

    def test_reutiliza_lo_que_otro_panel_ya_resumio_con_el_mismo_transcript(self):
        self.configurar()
        otro = self.panel()  # abierto antes: no sabe nada de la caché que llegará
        a = m.Panel(30)
        a.recolectar()
        self.esperar(a)
        self.assertEqual(self.n_llamadas(), 1)
        self.fijar("RESUMEN_CADA_S", 0)
        self.esperar(otro)
        self.assertEqual(self.n_llamadas(), 1)
        self.assertIn("≈ Arregla el login del API", self.linea_de_resumen(otro))

    def test_una_cuenta_inexistente_o_sin_comando_avisa_en_setup_y_en_doctor(self):
        casos = {"nadie": '[[cuenta]]\nconfig_dir = "~/.claude"\nnombre = "cuenta2"\ncomando = ["{b}/claude-resumen"]\n\n[resumen]\ncuenta = "nadie"\n',
                 "sin_comando": '[[cuenta]]\nconfig_dir = "~/.claudesin"\nnombre = "sin_comando"\n\n[resumen]\ncuenta = "sin_comando"\n'}
        for cuenta, texto_ in casos.items():
            with self.subTest(cuenta):
                self.config(texto_.format(b=self.bin))
                conf = m.setup()
                self.assertTrue(any("[resumen]" in a and cuenta in a for a in conf["avisos"]), conf["avisos"])
                salida = io.StringIO()
                with contextlib.redirect_stdout(salida):
                    m.doctor()
                self.assertRegex(salida.getvalue(), rf"(?m)^  resumen +✗ .*{cuenta}")

    def test_doctor_dice_si_el_resumen_esta_apagado_o_listo(self):
        for texto_, esperado in (("", r"resumen +apagado"), ('[resumen]\ncuenta = "cuenta2"\n', r"resumen +✓ cuenta cuenta2")):
            with self.subTest(esperado):
                self.config(f'[[cuenta]]\nconfig_dir = "~/.claude"\nnombre = "cuenta2"\ncomando = ["{self.bin}/claude-resumen"]\n\n{texto_}')
                salida = io.StringIO()
                with contextlib.redirect_stdout(salida):
                    m.doctor()
                self.assertRegex(salida.getvalue(), rf"(?m)^  {esperado}")

    def test_los_subagentes_no_se_resumen(self):
        self.configurar()
        p = self.panel()
        sub = self.proj / self.SID / "subagents"
        sub.mkdir(parents=True)
        (sub / "agent-abc123.jsonl").write_text(json.dumps(user("busca el handler")) + "\n" + json.dumps(tool("t1", "Read")) + "\n")
        (sub / "agent-abc123.meta.json").write_text(json.dumps({"agentType": "Explore", "description": "buscar"}))
        p.recolectar()
        self.assertEqual(sorted(it["tipo"] for it in p.items), ["terminal", "⤷ Explore"])
        self.esperar(p)
        self.assertEqual(self.n_llamadas(), 1)

    def test_la_cache_evita_la_segunda_llamada_si_el_transcript_no_cambio_ni_en_otro_panel(self):
        self.configurar()
        p = self.panel()
        self.esperar(p)
        self.fijar("RESUMEN_CADA_S", 0)  # el intervalo no es lo que lo detiene: es que no cambió
        self.esperar(p)
        p2 = m.Panel(30)
        p2.recolectar()
        self.esperar(p2)
        self.assertEqual(self.n_llamadas(), 1)
        self.assertIn("≈ Arregla el login del API", self.linea_de_resumen(p2))

    def test_con_el_transcript_cambiado_espera_30_s_entre_llamadas_de_una_misma_sesion(self):
        self.assertEqual(m.RESUMEN_CADA_S, 30)
        self.configurar()
        p = self.panel()
        self.esperar(p)
        self.sesion(self.SID, self.ENTRADAS + [user("sigue"), texto("hecho")], edad_s=1)
        p.recolectar()
        self.esperar(p)
        self.assertEqual(self.n_llamadas(), 1)
        self.fijar("RESUMEN_CADA_S", 0)
        self.esperar(p)
        self.assertEqual(self.n_llamadas(), 2)

    def test_un_timeout_no_bloquea_el_redibujo_y_mata_al_proceso(self):
        self.programa("claude-resumen", f'echo "$1 $2 $3 $4" >> "{self.llamadas}"\nexec sleep 30')
        self.configurar()
        self.fijar("RESUMEN_MAX_S", 1)
        p = self.panel()
        t0 = time.monotonic()
        p.resumenes.tick(p.items)
        p.pantalla(170, 40)
        self.assertLess(time.monotonic() - t0, 0.5)
        (proceso, *_), = p.resumenes.procs.values()
        time.sleep(1.3)
        p.resumenes.tick(p.items)
        self.assertIsNotNone(proceso.poll())
        self.assertEqual((p.resumenes.procs, self.linea_de_resumen(p)), ({}, ""))
        p.resumenes.tick(p.items)
        self.assertEqual(self.n_llamadas(), 1)  # no insiste mientras el transcript siga igual

    def test_la_config_valida_la_seccion_resumen(self):
        self.configurar('[resumen]\ncuenta = 5\n')
        self.assertIn("No pude leer la config", m.setup()["error"])
        self.configurar()
        self.assertEqual(m.setup()["resumen"], {"cuenta": "cuenta2", "activo": True})


class TemaDeColor(Maquina):
    """El tema es una opción de la config; sin ella la paleta es la de siempre."""

    def setUp(self):
        super().setUp()
        self.addCleanup(setattr, m, "TEMA", getattr(m, "TEMA", {}))
        self.addCleanup(setattr, m, "TTY", m.TTY)
        m.TTY = True

    def pantalla(self, tema=None):
        self.config(f'[panel]\ntema = "{tema}"\n' if tema else "")
        self.sesion("s1", [user("x"), tool("t1", "Read")], edad_s=5)
        self.sesion("s2", [user("y"), texto("listo")], edad_s=50)
        p = m.Panel(30)
        p.recolectar()
        return "\n".join(p.pantalla(170, 40)), p

    def test_sin_tema_la_paleta_es_la_de_siempre(self):
        self.config("")
        m.setup()
        self.assertEqual(m.c("90", "x"), "\x1b[90mx\x1b[0m")

    def test_el_alto_contraste_cambia_la_paleta(self):
        base, _ = self.pantalla()
        contraste, _ = self.pantalla("contraste")
        self.assertNotEqual(base, contraste)
        self.assertNotIn("\x1b[90m", contraste)  # el gris atenuado no se lee con poco contraste
        self.assertIn("\x1b[90m", base)

    def test_el_tema_claro_cambia_lo_que_no_se_ve_sobre_fondo_blanco(self):
        self.pantalla("claro")
        self.assertNotEqual(m.c("1;97", "x"), "\x1b[1;97mx\x1b[0m")
        self.assertEqual(m.c("37", "x"), "\x1b[30mx\x1b[0m")  # el blanco no se lee sobre blanco

    def test_un_tema_desconocido_avisa_y_deja_la_paleta_de_siempre(self):
        self.config('[panel]\ntema = "neon"\n')
        conf = m.setup()
        self.assertTrue(any("neon" in a for a in conf["avisos"]))
        self.assertEqual(m.c("90", "x"), "\x1b[90mx\x1b[0m")


class Idioma(Maquina):
    """Textos en español e inglés: qué idioma se elige y que el otro no se cuele."""
    ES = re.compile(r"\b(espera|sesión|sesiones|Sin|trabajando|terminados|quietos|necesitan|cuentas|detectadas|avisos|"
                    r"memoria|portapapeles|delegador|ayuda|salir|iniciada|agentes|uso|máquinas|guardar)\b")

    def setUp(self):
        super().setUp()
        self.addCleanup(setattr, m, "IDIOMA", None)
        self.sesion("a" * 8 + "-0000-0000-0000-000000000000",
                    [{"type": "ai-title", "aiTitle": "Arreglar login"}, user("x"), texto("listo")], edad_s=100)

    def cli(self, *args, config="", **entorno):
        (self.home / ".config/jaiv").mkdir(parents=True, exist_ok=True)
        (self.home / ".config/jaiv/config.toml").write_text(config)
        self.programa("ps")  # ni los claude de esta máquina
        env = {"HOME": str(self.home), "PATH": f"{self.bin}:/usr/bin:/bin", "ARBOL_PROJECTS": str(self.proj.parent),
               "ARBOL_RUNS": str(self.runs), **entorno}
        r = subprocess.run([sys.executable, "-I", SCRIPT, *args], capture_output=True, text=True, env=env, timeout=60)
        return sin_color(r.stdout + r.stderr)

    def test_toda_clave_de_es_esta_en_en_y_los_placeholders_coinciden(self):
        es, en = m.TEXTOS["es"], m.TEXTOS["en"]
        self.assertEqual(sorted(set(es) ^ set(en)), [])
        campos = lambda txt: sorted(re.findall(r"\{(\w+)", txt))
        for clave in es:
            with self.subTest(clave=clave):
                self.assertEqual(campos(es[clave]), campos(en[clave]))

    def test_t_formatea_en_el_idioma_fijado(self):
        m.IDIOMA = "en"
        self.assertEqual(m.t("sin_avisos"), m.TEXTOS["en"]["sin_avisos"])
        m.IDIOMA = "es"
        self.assertEqual(m.t("sin_avisos"), "Sin avisos desde que abriste jAIv.")
        self.assertEqual(m.t("pr_abrio", n=7), "abrió PR #7")

    def test_una_sale_en_el_idioma_elegido(self):
        casos = [({"LANG": "en_US.UTF-8"}, "", "en"), ({"LANG": "es_CL.UTF-8"}, "", "es"), ({}, "", "es"),
                 ({"LANG": "fr_FR.UTF-8"}, "", "en"), ({"LANG": "C.UTF-8"}, "", "en"),
                 ({"LC_ALL": "en_US.UTF-8", "LANG": "es_CL.UTF-8"}, "", "en"),
                 ({"LC_MESSAGES": "en_US.UTF-8", "LANG": "es_CL.UTF-8"}, "", "en"), ({"LANG": "ES_es"}, "", "es"),
                 ({"LANG": "es_CL.UTF-8"}, 'idioma = "en"\n', "en"), ({"LANG": "en_US.UTF-8"}, 'idioma = "es"\n', "es")]
        for entorno, config, esperado in casos:
            with self.subTest(entorno=entorno, config=config):
                txt = self.cli("--una", "--sin-uso", config=config, **entorno)
                self.assertIn("Arreglar login", txt)
                self.assertIn("agentes" if esperado == "es" else "agents", txt)
                self.assertEqual(bool(self.ES.search(txt)), esperado == "es", txt)

    def test_esc_en_un_prompt_cancela_en_el_idioma_de_la_pantalla(self):
        for idioma, esperado in (("en", "Cancelled."), ("es", "Cancelado.")):
            with self.subTest(idioma=idioma):
                self.config(f'idioma = "{idioma}"\n')
                p = m.Panel(30)
                p.preguntar("x", lambda r: None, None)
                p.teclear("\x1b")
                self.assertEqual(p.aviso, esperado)

    def test_los_nombres_internos_que_se_muestran_se_traducen(self):
        m.IDIOMA = "en"
        estados_pr = {"fallando": "failing", "esperando CI": "waiting for CI", "borrador": "draft", "cambios pedidos": "changes requested",
                      "aprobado": "approved", "listo para revisar": "ready for review", "mergeado": "merged", "cerrado": "closed"}
        self.assertEqual({k: m.pr_ui(k) for k in estados_pr}, estados_pr)
        self.assertEqual((m.lim_ui("semana"), m.lim_ui("5h"), m.lim_ui("opus")), ("week", "5h", "opus"))
        self.assertEqual((m.tipo_ui("escritorio"), m.tipo_ui("headless"), m.tipo_ui("worker implementar")), ("desktop", "headless", "worker implementar"))
        self.assertEqual([m.nom(n) for n in ("tarjetas", "más largas", "atención", "cuenta work")],
                         ["cards", "longest", "attention", "account work"])

    def test_los_avisos_de_uso_y_memoria_salen_en_ingles_con_su_severidad(self):
        self.config('idioma = "en"\n')
        p = NadaPasaElAncho.poblar(self)
        p.uso.datos = {"principal": {"ts": time.time(), "extra": "", "limites": [("semana", 95, "Dec 9 11pm")]}}
        avisos_uso = list(p.uso.eventos().values())
        self.assertEqual(avisos_uso, ["Account principal: week at 95% (resets Dec 9 11pm)"])
        p.memoria.datos = {**p.memoria.datos, "presion": 4}
        critica = p.memoria.eventos()["mem:critica"]
        self.assertTrue(critica.startswith("Memory: critical pressure, "), critica)
        for msg in (*avisos_uso, critica):
            self.assertEqual(m.severidad(msg, False), 1, msg)

    def test_se_busca_por_estado_en_el_idioma_de_la_pantalla_y_tambien_en_español(self):
        self.config('idioma = "en"\n')
        p = NadaPasaElAncho.poblar(self)
        for consulta in ("s:blocked", "s:bloqueado"):
            with self.subTest(consulta=consulta):
                p.busqueda = consulta
                self.assertEqual([it["sid"] for it in p.visibles()], [HIJO])

    def test_ninguna_vista_ni_pestana_ni_la_ayuda_deja_texto_en_español_con_idioma_en(self):
        palabras = ("espera|esperan|esperando|pregunta|trabajando|necesit|hace|sesión|fallos|herramienta|estado|carriles|mapa|tarjetas|"
                    "turno|vueltas|agotada|reinicia|cuentas|atención|quietos|terminad|orquest|enjambre|familia|ventana|archivos|"
                    "desplazar|volver|responder|detener|copiar|avisos|salud|antigua|máquina|sin|todavía|elige|teclas|vista rápida|semana|escritorio|borrador|aprobado|mergeado|cerrado|fallando|cancelado|lleva|descripción|comando|pedido|caracteres|última|último|firma|enviar|buscar")
        es = re.compile(rf"\b({palabras})\b", re.I)
        self.config('idioma = "en"\n')
        self.sesion("d" * 8 + "-0000-0000-0000-000000000000", [user("x", entry="claude-desktop"), texto("ok", entry="claude-desktop")])
        p = NadaPasaElAncho.poblar(self)
        p.uso.datos["principal"]["limites"] = [("semana", 100, "Dec 9 11pm"), ("5h", 40, "")]
        vistos = []
        for vista in m.VISTAS:
            p.vista, p.detalle, p.ayuda = m.VISTAS.index(vista), None, False
            for agrupar, rapida in ((False, False), (True, False), (False, True)):
                p.agrupar, p.rapida = agrupar, rapida
                vistos.append((f"{vista} agrupar={agrupar} rapida={rapida}", "\n".join(sin_color(l) for l in p.pantalla(170, 60))))
        p.agrupar, p.rapida, p.agrupar_por = False, False, "estado"
        vistos.append(("grupos por estado", "\n".join(sin_color(l) for l in p.pantalla(170, 60))))
        p.ayuda = True
        vistos.append(("ayuda", "\n".join(sin_color(l) for l in p.pantalla(170, 60))))
        p.ayuda = False
        for sid in (RAIZ, HIJO):
            p.detalle = sid
            for k, nombre in enumerate(p.tabs()):
                p.tab = k
                vistos.append((f"detalle {sid[:4]} {nombre}", "\n".join(sin_color(l) for l in p.pantalla(170, 60))))
        self.assertIn("cards · all · sort launch · 3/3 agents", vistos[0][1])  # que de verdad se dibujó en inglés
        p.detalle = None
        p.preguntar("x", lambda r: None, None)
        p.teclear("\x1b")
        vistos.append(("Esc en un prompt", "\n".join(sin_color(l) for l in p.pantalla(170, 60))))
        for donde, txt in vistos:
            with self.subTest(donde=donde):
                self.assertEqual(sorted(set(x.lower() for x in es.findall(txt))), [], txt)

    def test_doctor_sale_en_el_idioma_elegido_y_avisa_de_un_idioma_invalido(self):
        en = self.cli("doctor", LANG="en_US.UTF-8")
        self.assertIn("accounts detected", en)
        self.assertIsNone(self.ES.search(en), en)
        self.assertIn("cuentas detectadas", self.cli("doctor", LANG="es_CL.UTF-8"))
        self.assertIn("cuentas detectadas", self.cli("doctor"))
        self.assertIn("cuentas detectadas", self.cli("doctor", config='idioma = "es"\n', LANG="en_US.UTF-8"))
        malo = self.cli("doctor", config='idioma = "fr"\n', LANG="en_US.UTF-8")
        self.assertIn("accounts detected", malo)  # usa LANG
        self.assertIn("not valid", malo)
        malo_es = self.cli("doctor", config='idioma = "fr"\n', LANG="es_CL.UTF-8")
        self.assertIn("cuentas detectadas", malo_es)
        self.assertIn("no es válido", malo_es)

    def test_la_ayuda_y_el_uso_de_los_subcomandos_salen_en_el_idioma_elegido(self):
        en, es = self.cli("--help", LANG="en_US.UTF-8"), self.cli("--help", LANG="es_CL.UTF-8")
        self.assertIn("live panel", en)
        self.assertNotIn("panel en vivo", en)
        self.assertIn("panel en vivo", es)
        self.assertIn("live panel", self.cli("--help", config='idioma = "en"\n', LANG="es_CL.UTF-8"))
        self.assertIn("panel en vivo", self.cli("--help", config='idioma = "es"\n', LANG="en_US.UTF-8"))
        self.assertIn("usage: jaiv responder <id> <text>", self.cli("responder", "x", config='idioma = "en"\n', LANG="es_CL.UTF-8"))
        self.assertIn("uso: jaiv detener <id>", self.cli("detener", config='idioma = "es"\n', LANG="en_US.UTF-8"))
        self.assertIn("usage: jaiv responder <id> <text>", self.cli("responder", "x", LANG="en_US.UTF-8"))
        self.assertIn("uso: jaiv responder <id> <texto>", self.cli("responder", "x", LANG="es_CL.UTF-8"))

    def test_los_estados_se_traducen_solo_al_mostrarlos(self):
        casos = {"espera tu input": "waiting for your input", "te pregunta": "asks you", "plan: espera OK": "plan: awaiting OK",
                 "te necesita · permission_prompt": "needs you · permission_prompt", "pensando": "thinking",
                 "ejecutando Read, Bash": "running Read, Bash", "ejecutando Bash (¿permiso?)": "running Bash (permission?)",
                 "ejecutando Bash · espera larga · sondeando ×3": "running Bash · long wait · polling ×3",
                 "ejecutando Bash · máx 5m": "running Bash · max 5m", "ejecutando herramienta": "running tool",
                 "ejecutando herramienta (¿permiso?)": "running tool (permission?)",
                 "espera 1 subagente": "waiting for 1 subagent", "espera 2 subagentes": "waiting for 2 subagents",
                 "espera 3 tareas en segundo plano": "waiting for 3 background tasks",
                 "durmiendo (/loop) · despierta en 5m": "sleeping (/loop) · wakes in 5m", "error de API, reintentando": "API error, retrying",
                 "interrumpida (Esc)": "interrupted (Esc)", "abierta, sin turnos": "open, no turns yet",
                 "turno sin resultado": "turn without result", "terminado": "done", "pregunta": "question", "bloqueado": "blocked"}
        for es, en in casos.items():
            with self.subTest(estado=es):
                m.IDIOMA = "en"
                self.assertEqual(m.est_ui(es), en)
                m.IDIOMA = "es"
                self.assertEqual(m.est_ui(es), es)
        m.IDIOMA = "en"
        self.assertEqual(m.est_ui("estado inventado por un worker"), "estado inventado por un worker")  # lo que no conoce, tal cual

    def test_las_alarmas_y_los_motivos_de_aviso_se_traducen(self):
        m.IDIOMA = "en"
        self.assertEqual([m.alarma_ui(a) for a in ("LOOP×4", "compactar", "¿colgado?", "bypass sin guard")],
                         ["LOOP×4", "compact", "stuck?", "bypass without guard"])
        self.assertEqual([m.motivo_ui(x) for x in ("te pregunta", "loop", "compactar el contexto", "abrió PR #3", "¿permiso?")],
                         ["asks you", "loop", "compact the context", "opened PR #3", "permission?"])
        m.IDIOMA = "es"
        self.assertEqual(m.motivo_ui("abrió PR #3"), "abrió PR #3")

    def test_la_severidad_de_un_aviso_no_depende_del_idioma(self):
        for idioma in ("es", "en"):
            m.IDIOMA = idioma
            for motivo in ("loop", "compactar el contexto", "¿colgado?", "error de API"):
                with self.subTest(idioma=idioma, motivo=motivo):
                    self.assertEqual(m.severidad(f"Tarea: {m.motivo_ui(motivo)}", False), 1)
            self.assertEqual(m.severidad("Tarea: " + m.motivo_ui("te pregunta"), True), 2)
            self.assertEqual(m.severidad("Tarea: " + m.motivo_ui("abrió PR #3"), False), 0)


class PanelEnPty(Maquina):
    """El panel de verdad, en un pseudo-terminal y con un HOME de mentira: arranca, abre la vista rápida y sale limpio."""

    def correr(self, teclas=(), segundos=1.6, args=(), config="", **entorno):
        import fcntl, pty, select, struct, termios
        (self.home / ".config/jaiv").mkdir(parents=True, exist_ok=True)
        (self.home / ".config/jaiv/config.toml").write_text(config)  # con config no hay primer arranque (que pregunta)
        self.programa("ps")  # sin procesos: ni los claude de esta máquina, ni sus CLAUDE_CONFIG_DIR, entran en la prueba
        env = {"HOME": str(self.home), "PATH": f"{self.bin}:/usr/bin:/bin", "TERM": "xterm-256color", "LANG": "es_CL.UTF-8",
               "LC_ALL": "es_CL.UTF-8", **entorno}
        pid, fd = pty.fork()
        if pid == 0:
            fcntl.ioctl(0, termios.TIOCSWINSZ, struct.pack("HHHH", 45, 160, 0, 0))
            os.execve(sys.executable, [sys.executable, "-I", SCRIPT, "--sin-uso", *args], env)
        salida = bytearray()

        def leer(duracion):
            fin = time.time() + duracion
            while time.time() < fin:
                if select.select([fd], [], [], 0.05)[0]:
                    try:
                        trozo = os.read(fd, 65536)
                    except OSError:
                        return
                    if not trozo:
                        return
                    salida.extend(trozo)
        leer(segundos)
        antes_de_teclas = bytes(salida)
        for tecla in teclas:
            os.write(fd, tecla.encode())
            leer(1.2)
        os.write(fd, b"q")
        fin = time.time() + 5
        estado = None
        while time.time() < fin:
            leer(0.1)
            muerto, estado = os.waitpid(pid, os.WNOHANG)
            if muerto:
                break
        else:
            os.kill(pid, 9)
            os.waitpid(pid, 0)
            self.fail("el panel no salió con q")
        os.close(fd)
        return antes_de_teclas.decode("utf-8", "replace"), bytes(salida).decode("utf-8", "replace"), os.waitstatus_to_exitcode(estado)

    def poblar(self):
        self.sesion("a" * 8 + "-0000-0000-0000-000000000000", [{"type": "ai-title", "aiTitle": "Arreglar login"}, user("x"), texto("¿Sigo?")], edad_s=100)
        self.sesion("b" * 8 + "-0000-0000-0000-000000000000", [{"type": "ai-title", "aiTitle": "Migrar base"}, user("y"), texto("hecho")], edad_s=200)

    def test_arranca_espacio_abre_la_vista_rapida_y_q_sale_limpio(self):
        self.poblar()
        antes, todo, codigo = self.correr([" "])
        self.assertIn("Arreglar login", antes)
        self.assertNotIn("Vista rápida", antes)
        self.assertIn("Vista rápida", todo)
        self.assertEqual(codigo, 0)
        self.assertIn("\x1b[?25h", todo)  # devolvió el cursor
        self.assertIn(m.MOUSE_OFF, todo)  # y apagó el mouse

    def test_solo_lectura_por_bandera_no_ofrece_ni_ejecuta_r_x_ni_b(self):
        self.poblar()
        (self.runs / "padres.tsv").write_text(f"{hace(100)}\t{HIJO}\t{RAIZ}\timplementar\t/r\n")  # la primera tarjeta es un worker
        _, con_acciones, _ = self.correr([" "])
        self.assertIn("r escribir", con_acciones)
        _, solo_lectura, codigo = self.correr([" ", "r", "x", "x", "b"], args=["--solo-lectura"])
        self.assertIn("Vista rápida", solo_lectura)
        self.assertNotIn("r escribir", solo_lectura)
        self.assertNotIn("Mensaje (Enter envía", solo_lectura)  # la pregunta de r no se abrió
        self.assertIn("solo lectura", solo_lectura.lower())
        self.assertEqual(codigo, 0)

    def test_con_sesiones_quietas_no_repinta_en_cada_tick(self):
        self.poblar()
        antes, _, _ = self.correr(segundos=2.0)
        self.assertLessEqual(antes.count("\x1b[H"), 4)  # 8 ticks de 0,25 s: solo se repinta lo que cambió (el reloj, cada segundo)

    def test_con_lang_en_la_cabecera_y_la_ayuda_salen_en_ingles(self):
        self.poblar()
        antes, todo, _ = self.correr(["?"], LANG="en_US.UTF-8", LC_ALL="en_US.UTF-8")
        self.assertIn("agents", antes)
        self.assertIn("working", antes)
        self.assertIn("move the selection", todo)
        self.assertIsNone(re.search(r"agentes|mover la selección|trabajando", todo))

    def test_con_no_color_no_sale_ningun_codigo_de_color_y_el_glifo_sigue(self):
        self.poblar()
        antes, _, _ = self.correr(segundos=1.2, NO_COLOR="1")
        self.assertIsNone(re.search(r"\x1b\[[0-9;]*m", antes))
        self.assertIn("? falta tu respuesta", antes)  # sin color, lo que te pide algo se sigue distinguiendo


    def test_con_el_historial_activo_el_panel_de_verdad_ingiere_y_con_la_config_vacia_no_crea_nada(self):
        self.poblar()
        estado = self.home / ".local/state/jaiv"
        self.correr(segundos=2.5)
        self.assertEqual([p.name for p in estado.glob("historial*")], [])
        _, _, codigo = self.correr(segundos=2.5, config="[historial]\nactivo = true\n")
        self.assertEqual(codigo, 0)
        con = sqlite3.connect(f"file:{estado / 'historial.sqlite3'}?mode=ro", uri=True)
        self.assertEqual(con.execute("SELECT count(*) FROM events WHERE event_type = 'prompt'").fetchone(), (2,))
        self.assertEqual(con.execute("SELECT count(*) FROM sessions").fetchone(), (2,))
        con.close()
        self.assertEqual({p.name: stat.S_IMODE(p.stat().st_mode) for p in estado.glob("historial*")},
                         {"historial.sqlite3": 0o600, "historial.lock": 0o600})  # al salir no quedan -wal ni -shm

    def test_el_zoom_de_carriles_sobrevive_a_otro_arranque_sin_ensanchar_las_tarjetas(self):
        self.sesion("c" * 8 + "-0000-0000-0000-000000000000", [{"type": "ai-title", "aiTitle": "Revisión antigua"}, user("z"), texto("hecho")], edad_s=3000)
        _, primera, _ = self.correr(["l", "-"])
        self.assertIn("ventana 2 h", primera)
        antes, segunda, codigo = self.correr(["l"])
        self.assertNotIn("Revisión antigua", antes)  # al abrir, las tarjetas siguen con la ventana de -m
        self.assertIn("ventana 2 h", segunda)
        self.assertIn("Revisión antigua", segunda)
        self.assertEqual(codigo, 0)


class AlmacenSQLite(Maquina):
    """El almacén de eventos (historial.sqlite3): SQLite de verdad en un HOME de mentira; nada toca tu ~/.local/state."""
    BASE = "historial.sqlite3"
    COLUMNAS = {
        "sessions": "provider session_id account project kind role cli_version first_model started_ts last_ts final_state",
        "events": "event_id ts provider account session_id event_type tool call_id status category model tok_in tok_cache_read "
                  "tok_cache_write tok_out ctx dur_ms",
        "relations": "provider child_session_id parent_provider parent_session_id origin confidence first_seen last_seen",
        "usage_limits": "ts provider account window used_pct resets_at",
        "cursors": "source_key dev ino size offset head_sha updated_ts",
    }
    # nada de esto puede aparecer en un byte de la base: está en los fixtures como prompt, razonamiento, argumento, salida o título
    PROHIBIDO = ("SENTINELA", "parser.py", "pytest", "old_string", "passed", "Arreglar el parser", "Buscar usos", "acme/app")

    def setUp(self):
        super().setUp()
        m.ESTADO = self.home / ".local/state/jaiv"
        m.CONFIG = self.home / ".config/jaiv/config.toml"
        self.programa("ps")  # sin procesos: ni los claude ni las carpetas de esta máquina entran en la prueba
        self.activar()

    def activar(self, activo=True, dias=36500):
        m.CONFIG.parent.mkdir(parents=True, exist_ok=True)
        m.CONFIG.write_text(f"[historial]\nactivo = {str(activo).lower()}\ndias = {dias}\n")

    @property
    def base(self):
        return m.ESTADO / self.BASE

    def entorno(self, **extra):
        return {"HOME": str(self.home), "PATH": f"{self.bin}:/usr/bin:/bin", "LANG": "es_CL.UTF-8", **extra}

    def cli(self, *args, **entorno):
        return subprocess.run([sys.executable, "-I", SCRIPT, *args], capture_output=True, text=True, env=self.entorno(**entorno), timeout=120)

    def historial(self, *args):
        """`jaiv historial <args>` en este proceso: (código de salida, lo que imprimió)."""
        salida = io.StringIO()
        with contextlib.redirect_stdout(salida), contextlib.redirect_stderr(salida):
            codigo = m.historial_cmd(list(args))
        return codigo, salida.getvalue()

    def consulta(self, *args):
        codigo, salida = self.historial(*args, "--json")
        self.assertEqual(codigo, 0, salida)
        return json.loads(salida)

    def indexar(self, *args):
        return self.consulta("--indexar", *args)

    def filas(self, sql, *params):
        con = sqlite3.connect(f"file:{self.base}?mode=ro", uri=True)
        try:
            return con.execute(sql, params).fetchall()
        finally:
            con.close()

    def volcado(self):
        """Todo lo que importa de la base, sin horas de observación ni cursores."""
        return {"events": self.filas("SELECT * FROM events ORDER BY event_id"),
                "sessions": self.filas("SELECT * FROM sessions ORDER BY provider, session_id"),
                "relations": self.filas("SELECT provider, child_session_id, parent_provider, parent_session_id, origin, confidence "
                                        "FROM relations ORDER BY 1, 2, 5")}

    @staticmethod
    def evento(clave, **campos):
        base = dict(ts=T, provider="anthropic", account="principal", session_id="s1", event_type="response")
        return m.Evento(campos.pop("event_id", m.id_evento("prueba", clave)), **{**base, **campos})

    @staticmethod
    def sesion_fila(sid, **campos):
        return {"provider": "anthropic", "session_id": sid, "project": "/work/app", "started_ts": T, "last_ts": T + 1, **campos}

    def abrir(self, **kw):
        h = m.Historial(**kw)
        h.abrir()
        self.addCleanup(h.cerrar)
        return h

    def con_los_cinco_casos(self):
        self.carpeta_con_los_cinco_casos()
        (self.runs / "padres.tsv").write_text(f"2026-01-05T10:00:00Z\t{RAIZ}\t{self.SESIONES['headless']}\timplementar\t/r\n")

    # ── esquema, migraciones y versión ──

    def test_el_esquema_se_crea_con_sus_tablas_columnas_indices_y_pragmas(self):
        h = self.abrir()
        self.assertEqual(h.modo, "rw")
        ejecutar = lambda sql: h.con.execute(sql).fetchall()
        self.assertEqual(ejecutar("PRAGMA user_version"), [(2,)])
        self.assertEqual(ejecutar("PRAGMA journal_mode"), [("wal",)])
        self.assertEqual((ejecutar("PRAGMA busy_timeout"), ejecutar("PRAGMA foreign_keys"), ejecutar("PRAGMA synchronous")),
                         ([(2000,)], [(1,)], [(1,)]))
        self.assertEqual({r[0] for r in ejecutar("SELECT name FROM sqlite_master WHERE type = 'table'")}, set(self.COLUMNAS))
        self.assertEqual({r[0] for r in ejecutar("SELECT name FROM sqlite_master WHERE type = 'index' AND name NOT LIKE 'sqlite_%'")},
                         {"events_session_ts", "events_ts", "events_cubriente"})
        for tabla, columnas in self.COLUMNAS.items():
            with self.subTest(tabla):
                self.assertEqual([r[1] for r in ejecutar(f"PRAGMA table_info({tabla})")], columnas.split())
        with self.assertRaises(sqlite3.IntegrityError):  # el origen y la confianza son un vocabulario cerrado
            h.con.execute("INSERT INTO relations(provider, child_session_id, parent_provider, parent_session_id, origin, confidence) "
                          "VALUES ('a', 'h', 'a', 'p', 'adivinado', 'high')")

    def test_una_migracion_v1_a_v2_de_prueba_se_aplica_una_sola_vez(self):
        self.abrir().guardar([self.evento("e1")])
        migraciones = [*m.MIGRACIONES, "ALTER TABLE events ADD COLUMN extra TEXT"]
        for vez in (1, 2):  # la segunda apertura no la repite: un ALTER repetido fallaría
            with self.subTest(vez=vez), mock.patch.object(m, "MIGRACIONES", migraciones):
                h = self.abrir()
                self.assertEqual(h.modo, "rw")
                self.assertEqual(h.con.execute("PRAGMA user_version").fetchall(), [(len(migraciones),)])
                self.assertIn("extra", [r[1] for r in h.con.execute("PRAGMA table_info(events)")])
                self.assertEqual(h.con.execute("SELECT count(*) FROM events").fetchall(), [(1,)])  # lo que había sigue ahí

    def base_de_otra_version(self, version):
        """Una base con el esquema v1 y la versión dicha, como la dejaría otro jAIv."""
        m.ESTADO.mkdir(parents=True, mode=0o700, exist_ok=True)
        con = sqlite3.connect(self.base)
        con.executescript(m.MIGRACIONES[0])
        con.execute(f"PRAGMA user_version = {version}")
        con.execute("INSERT INTO sessions(provider, session_id, project, started_ts, last_ts) VALUES ('anthropic', 'nueva', '/p', strftime('%s', 'now'), strftime('%s', 'now'))")
        con.commit()
        con.close()

    def test_una_base_de_un_jaiv_mas_nuevo_se_abre_solo_lectura_no_ingiere_y_avisa(self):
        self.base_de_otra_version(99)
        h = self.abrir()
        self.assertEqual(h.modo, "ro")
        self.assertIn("99", h.aviso)
        self.assertFalse(h.guardar([self.evento("e1")]))
        self.assertEqual(self.filas("SELECT count(*) FROM events"), [(0,)])
        self.assertEqual(self.filas("PRAGMA user_version"), [(99,)])  # ni se migra ni se baja
        self.assertEqual([r["sesion"] for r in self.consulta()], ["nueva"])  # y se sigue pudiendo leer
        p = m.Panel(30)
        p.ingiere = True
        self.carpeta_con_los_cinco_casos()
        p.recolectar()  # el panel no ingiere en una base de otra versión
        self.assertEqual(self.filas("SELECT count(*) FROM events"), [(0,)])

    def test_una_migracion_que_falla_no_borra_la_base_la_deja_en_solo_lectura_y_avisa(self):
        self.abrir().guardar([self.evento("e1")])
        with mock.patch.object(m, "MIGRACIONES", [*m.MIGRACIONES, "ALTER TABLE no_existe ADD COLUMN x TEXT"]):
            h = self.abrir()
            self.assertEqual(h.modo, "ro")
            self.assertTrue(h.aviso)
        self.assertEqual((self.filas("PRAGMA user_version"), self.filas("SELECT count(*) FROM events")), ([(len(m.MIGRACIONES),)], [(1,)]))

    # ── permisos y privacidad ──

    def test_base_wal_y_shm_son_0600_y_la_carpeta_0700_tambien_si_ya_existian_abiertas(self):
        for abierta in (False, True):
            with self.subTest(abierta=abierta):
                m.ESTADO = self.tmp / f"estado-{abierta}"
                if abierta:
                    m.ESTADO.mkdir()
                    m.ESTADO.chmod(0o755)
                    self.base.touch()
                    self.base.chmod(0o644)
                h = self.abrir()
                h.guardar([self.evento("e1")])
                self.assertTrue(h.tomar_candado())
                modos = {p.name: stat.S_IMODE(p.stat().st_mode) for p in m.ESTADO.iterdir()}
                self.assertEqual(modos, {self.BASE: 0o600, self.BASE + "-wal": 0o600, self.BASE + "-shm": 0o600, "historial.lock": 0o600})
                self.assertEqual(stat.S_IMODE(m.ESTADO.stat().st_mode), 0o700)
                h.cerrar()

    def test_centinela_ni_texto_ni_argumentos_ni_rutas_editadas_ni_entorno_llegan_a_ningun_byte_de_la_base(self):
        self.con_los_cinco_casos()
        valor_env = "SENTINELA-entorno-9f3a"
        for camino in ("indexar", "vivo"):
            with self.subTest(camino=camino):
                shutil.rmtree(m.ESTADO, ignore_errors=True)
                lector = self.abrir()  # una conexión abierta mantiene vivos el -wal y el -shm que los demás escriben
                lector.con.execute("SELECT count(*) FROM events").fetchall()
                if camino == "indexar":
                    r = self.cli("historial", "--indexar", SENTINELA_ENV=valor_env)
                    self.assertEqual(r.returncode, 0, r.stderr)
                else:
                    with mock.patch.dict(os.environ, {"SENTINELA_ENV": valor_env}):
                        p = m.Panel(30)
                        p.ingiere = True
                        p.recolectar()
                archivos = [m.ESTADO / n for n in (self.BASE, self.BASE + "-wal", self.BASE + "-shm")]
                for a in archivos:
                    self.assertTrue(a.exists(), a.name)
                self.assertGreater(lector.con.execute("SELECT count(*) FROM events").fetchone()[0], 20)
                for a in archivos:
                    for prohibido in (*self.PROHIBIDO, valor_env):
                        self.assertNotIn(prohibido.encode(), a.read_bytes(), f"{a.name}: {prohibido}")
                lector.cerrar()

    def test_lo_que_se_guarda_de_cada_sesion_es_metadato_y_el_proyecto_es_su_cwd_inicial(self):
        self.con_los_cinco_casos()
        self.indexar()
        por_sesion = {r[0]: r for r in self.filas("SELECT session_id, project, kind, role, cli_version, first_model, final_state FROM sessions")}
        self.assertEqual(set(por_sesion), {*self.SESIONES.values(), "a1b2c3"})  # el subagente sin «agent-»
        self.assertEqual({r[1] for r in por_sesion.values()}, {"/work/app"})
        self.assertEqual((por_sesion[self.SESIONES["interactiva"]][2], por_sesion[self.SESIONES["headless"]][2], por_sesion["a1b2c3"][2]),
                         ("interactive", "headless", "subagent"))
        self.assertEqual((por_sesion[self.SESIONES["headless"]][3], por_sesion["a1b2c3"][3]), ("implementar", "Explore"))
        self.assertEqual(por_sesion[self.SESIONES["headless"]][6], "terminado")
        self.assertEqual({r[5] for r in por_sesion.values()}, {"claude-opus-5-5"})

    # ── idempotencia, UPSERT y cursores ──

    def test_ingerir_dos_veces_el_mismo_transcript_deja_las_mismas_filas(self):
        self.con_los_cinco_casos()
        self.indexar()
        antes = self.volcado()
        self.assertGreater(len(antes["events"]), 20)
        con = sqlite3.connect(self.base)
        con.execute("DELETE FROM cursors")
        con.commit()
        con.close()
        self.assertGreater(self.indexar()["archivos"], 0)  # sin cursores lo relee todo (y no hay eventos nuevos que contar)
        self.assertEqual(self.volcado(), antes)

    def test_un_event_id_que_vuelve_con_contadores_mayores_se_actualiza_con_el_maximo_y_nunca_baja(self):
        h = self.abrir()
        h.guardar([self.evento("r", tok_in=10, tok_out=5, ctx=100, ts=T + 5)])
        h.guardar([self.evento("r", tok_in=7, tok_out=50, ctx=90, dur_ms=30, ts=T + 9)])
        h.guardar([self.evento("r", tok_in=None, tok_cache_read=4)])
        self.assertEqual(h.con.execute("SELECT tok_in, tok_out, ctx, dur_ms, tok_cache_read, ts, count(*) OVER () FROM events").fetchall(),
                         [(10, 50, 100, 30, 4, T, 1)])

    def test_la_cuenta_ya_conocida_de_un_evento_no_se_pierde_si_vuelve_sin_ella(self):
        h = self.abrir()
        h.guardar([self.evento("r", account="work")])
        h.guardar([self.evento("r", account=None)])
        self.assertEqual(h.con.execute("SELECT account FROM events").fetchall(), [("work",)])

    def test_indexar_por_tramos_de_bytes_chicos_da_lo_mismo_que_de_una_vez(self):
        self.con_los_cinco_casos()
        self.indexar()
        entero = self.volcado()
        self.assertEqual(self.historial("--borrar", "--todo")[0], 0)
        with mock.patch.object(m, "TRAMO_B", 300):
            self.assertEqual(self.indexar()["perdidos"], 0)
        self.assertEqual(self.volcado(), entero)  # ni un session_start repetido ni una respuesta partida de menos

    def test_un_archivo_que_crece_solo_lee_lo_nuevo_y_uno_reemplazado_o_truncado_se_relee_sin_duplicar(self):
        f = self.proj / "crece.jsonl"
        lineas = (TRANSCRIPTS / "interactiva.jsonl").read_text().splitlines(keepends=True)
        f.write_text("".join(lineas[:9]))
        self.assertGreater(self.indexar()["eventos"], 0)
        antes = self.filas("SELECT count(*) FROM events")[0][0]
        self.assertEqual(self.indexar()["eventos"], 0)  # sin cambios no lee nada
        with f.open("a") as fh:
            fh.write("".join(lineas[9:11]))
        leidos = self.indexar()["eventos"]
        self.assertTrue(0 < leidos < antes)
        self.assertEqual(self.filas("SELECT offset, size FROM cursors WHERE source_key LIKE '%crece.jsonl'"), [(f.stat().st_size,) * 2])
        n = self.filas("SELECT count(*) FROM events")[0][0]
        copia = self.tmp / "copia.jsonl"  # el mismo contenido en otro archivo (otro inodo) que ocupa su lugar
        copia.write_text(f.read_text())
        os.replace(copia, f)
        self.assertEqual((self.indexar()["archivos"], self.filas("SELECT count(*) FROM events")), (1, [(n,)]))  # se releyó entero, sin eventos nuevos
        self.assertEqual(self.filas("SELECT count(*) FROM events"), [(n,)])  # y no duplicó nada
        f.write_text("".join(lineas[:5]).replace("in000001", "xx000001"))  # más corto y con otro contenido: queda un evento nuevo
        self.indexar()
        self.assertEqual(self.filas("SELECT count(*) FROM events"), [(n + 2,)])  # session_start y prompt con otro uuid; los viejos siguen
        self.assertEqual(self.filas("SELECT offset FROM cursors WHERE source_key LIKE '%crece.jsonl'"), [(f.stat().st_size,)])
        f.write_text(f.read_text().replace("xx000001", "yy000001"))  # mismo tamaño, otro contenido
        self.indexar()
        self.assertEqual(self.filas("SELECT count(*) FROM events"), [(n + 4,)])

    # ── concurrencia ──

    CANDADO = ("import sys, types\n"
               "m = types.ModuleType('jaiv'); exec(compile(open(sys.argv[1]).read(), sys.argv[1], 'exec'), m.__dict__)\n"
               "h = m.Historial(); h.abrir(); assert h.tomar_candado()\n"
               "h.con.execute('BEGIN IMMEDIATE')\n"
               "print('listo', flush=True); sys.stdin.readline()\n")

    def test_dos_procesos_ingiriendo_a_la_vez_uno_toma_el_candado_y_el_otro_no_escribe_ni_falla(self):
        self.con_los_cinco_casos()
        a = subprocess.Popen([sys.executable, "-I", "-c", self.CANDADO, SCRIPT], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             text=True, env=self.entorno())
        self.addCleanup(a.kill)
        self.assertEqual(a.stdout.readline().strip(), "listo")  # A tiene el candado y una transacción de escritura abierta
        b = self.cli("historial", "--indexar")
        self.assertEqual(b.returncode, 1)
        self.assertIn(m.t("hist.ocupado"), b.stdout + b.stderr)
        self.assertNotIn("locked", (b.stdout + b.stderr).lower())
        self.assertEqual(self.filas("SELECT count(*) FROM events"), [(0,)])  # B no escribió nada
        lectura = self.cli("historial", "--json")  # leer sí se puede mientras otro escribe
        self.assertEqual((lectura.returncode, lectura.stdout.strip(), lectura.stderr), (0, "[]", ""))
        a.stdin.write("\n")
        a.stdin.flush()
        self.assertEqual(a.wait(timeout=20), 0)
        c = self.cli("historial", "--indexar")
        self.assertEqual(c.returncode, 0, c.stderr)
        self.assertGreater(self.filas("SELECT count(*) FROM events")[0][0], 20)

    def test_el_panel_sin_el_candado_no_drena_y_lo_que_queda_en_cola_se_guarda_cuando_lo_toma(self):
        self.carpeta_con_los_cinco_casos()
        otro = m.Historial()
        otro.abrir()
        self.addCleanup(otro.cerrar)
        self.assertTrue(otro.tomar_candado())
        p = m.Panel(30)
        p.ingiere = True
        p.recolectar()
        self.assertEqual(self.filas("SELECT count(*) FROM events"), [(0,)])
        otro.soltar_candado()
        p.recolectar()  # los seguidores conservaron sus eventos: nada se perdió por esperar
        completo = self.filas("SELECT count(*) FROM events")[0][0]
        self.assertGreater(completo, 20)
        p.recolectar()
        self.assertEqual(self.filas("SELECT count(*) FROM events"), [(completo,)])

    def test_una_base_ocupada_por_alguien_ajeno_salta_la_vuelta_sin_error_y_sin_perder_eventos(self):
        self.carpeta_con_los_cinco_casos()
        self.abrir()  # crea la base
        ajeno = sqlite3.connect(self.base, isolation_level=None)
        ajeno.execute("BEGIN IMMEDIATE")
        p = m.Panel(30)
        p.ingiere = True
        with mock.patch.object(m, "BUSY_MS", 50):
            p.recolectar()
        self.assertEqual(self.filas("SELECT count(*) FROM events"), [(0,)])
        ajeno.execute("ROLLBACK")
        ajeno.close()
        p.recolectar()
        self.assertGreater(self.filas("SELECT count(*) FROM events")[0][0], 20)

    # ── ingesta en vivo y apagado ──

    def test_el_panel_con_el_historial_activo_ingiere_y_lo_nuevo_de_un_transcript_llega_en_la_siguiente_vuelta(self):
        f = self.proj / "viva.jsonl"
        lineas = (TRANSCRIPTS / "interactiva.jsonl").read_text().splitlines(keepends=True)
        lineas = [ln.replace("aaaaaaaa-0000-4000-8000-000000000001", UUID_P) for ln in lineas]  # su session-owner, que el panel sí resuelve
        f.write_text(json.dumps(dueno(UUID_P)) + "\n" + "".join(lineas[:9]))
        p = m.Panel(30)
        p.ingiere = True
        p.recolectar()
        n = self.filas("SELECT count(*) FROM events")[0][0]
        self.assertGreater(n, 5)
        with f.open("a") as fh:
            fh.write("".join(lineas[9:]))
        p.recolectar()
        self.assertGreater(self.filas("SELECT count(*) FROM events")[0][0], n)
        self.assertEqual(self.filas("SELECT DISTINCT account FROM events"), [("principal",)])  # la que el panel le dio a la sesión

    def test_con_el_historial_apagado_o_sin_config_no_se_crea_nada_ni_con_el_panel_ni_con_indexar(self):
        self.carpeta_con_los_cinco_casos()
        for config in ("apagado", "sin config"):
            with self.subTest(config):
                if config == "apagado":
                    self.activar(False)
                else:
                    m.CONFIG.unlink()
                p = m.Panel(30)
                p.ingiere = True
                p.recolectar()
                self.assertEqual(self.historial("--indexar"), (1, m.t("hist.desactivado") + "\n"))
                self.assertEqual(self.historial("--reconstruir")[0], 1)
                self.assertEqual(self.historial("--json"), (0, "[]\n"))
                self.assertEqual([x.name for x in m.ESTADO.glob("historial*")], [])

    def test_una_y_json_no_crean_la_base_ni_el_candado_aunque_el_historial_este_activo(self):
        self.carpeta_con_los_cinco_casos()
        for args in (["--una", "--sin-uso"], ["--json", "--sin-uso"]):
            with self.subTest(args=args):
                r = self.cli(*args)
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertGreater(len(r.stdout), 50)
                self.assertEqual([x.name for x in m.ESTADO.glob("historial*")], [])

    def test_sin_sqlite_el_almacen_queda_apagado_y_doctor_lo_dice(self):
        self.carpeta_con_los_cinco_casos()
        with mock.patch.object(m, "sqlite3", None):
            p = m.Panel(30)
            p.ingiere = True
            p.recolectar()
            self.assertEqual(self.historial("--indexar"), (1, m.t("hist.sin_sqlite") + "\n"))
            self.assertIn(m.t("doc.historial_sin_sqlite"), self.doctor())
        self.assertEqual([x.name for x in m.ESTADO.glob("historial*")], [])

    def test_la_config_valida_historial_y_con_un_valor_malo_el_almacen_queda_apagado(self):
        buenos = {'[historial]\nactivo = true\ndias = 90': {"activo": True, "dias": 90}, '[historial]\nactivo = true': {"activo": True, "dias": 90},
                  '': {"activo": False, "dias": 90}}
        for texto_, esperado in buenos.items():
            with self.subTest(texto_):
                m.CONFIG.write_text(texto_)
                self.assertEqual((m.leer_config()[1], m.setup()["historial"]), ("", esperado))
        for texto_ in ('[historial]\nactivo = "si"', '[historial]\nactivo = true\ndias = 0', '[historial]\nactivo = true\ndias = "180"',
                       '[historial]\nactivo = true\ndias = true'):
            with self.subTest(texto_):
                m.CONFIG.write_text(texto_)
                self.assertNotEqual(m.leer_config()[1], "")
                self.assertEqual(m.setup()["historial"], {"activo": False, "dias": 90})

    # ── retención y borrado ──

    def test_al_abrir_borra_lo_mas_viejo_que_dias_y_como_mucho_una_vez_al_dia(self):
        ahora = time.time()
        h = self.abrir(dias=30)
        h.guardar([self.evento("viejo", ts=ahora - 40 * 86400, session_id="vieja"), self.evento("nuevo", ts=ahora - 86400, session_id="nueva")],
                  sesiones=[self.sesion_fila("vieja"), self.sesion_fila("nueva")],
                  limites=[{"ts": ahora - 40 * 86400, "provider": "anthropic", "account": "a", "window": "5h", "used_pct": 10.0},
                           {"ts": ahora - 86400, "provider": "anthropic", "account": "a", "window": "5h", "used_pct": 20.0}])
        h.cerrar()
        h = self.abrir(dias=30)  # el mismo día: no vuelve a purgar
        self.assertEqual(h.con.execute("SELECT count(*) FROM events").fetchall(), [(2,)])
        h.cerrar()
        with mock.patch.object(m.time, "time", return_value=ahora + 86400 + 60):
            h = self.abrir(dias=30)
        self.assertEqual(h.con.execute("SELECT session_id FROM events").fetchall(), [("nueva",)])
        self.assertEqual(h.con.execute("SELECT session_id FROM sessions").fetchall(), [("nueva",)])
        self.assertEqual(h.con.execute("SELECT used_pct FROM usage_limits").fetchall(), [(20.0,)])

    def test_la_purga_compacta_el_archivo_solo_si_borro_mas_de_un_cuarto(self):
        for borrar, compacta in ((260, True), (200, False)):  # de 1000 eventos
            with self.subTest(borrar=borrar):
                m.ESTADO = self.tmp / f"estado-{borrar}"
                ahora = time.time()
                h = self.abrir(dias=30)
                h.guardar([self.evento("", event_id=f"e{i:04d}", ts=ahora - (40 * 86400 if i < borrar else 86400)) for i in range(1000)])
                h.cerrar()
                with mock.patch.object(m.time, "time", return_value=ahora + 86400 + 60):
                    h = self.abrir(dias=30)
                self.assertEqual(h.con.execute("SELECT count(*) FROM events").fetchall(), [(1000 - borrar,)])
                libres = h.con.execute("PRAGMA freelist_count").fetchone()[0]
                self.assertEqual(libres == 0, compacta, libres)

    def test_borrar_antes_de_una_fecha_deja_lo_posterior_y_borrar_todo_quita_los_tres_archivos(self):
        dia = lambda n: time.mktime((2026, 1, n, 12, 0, 0, 0, 0, -1))
        h = self.abrir()
        h.guardar([self.evento("a", ts=dia(5), session_id="solo-viejo"), self.evento("b", ts=dia(5), session_id="mixta"),
                   self.evento("c", ts=dia(15), session_id="mixta")],
                  sesiones=[self.sesion_fila("solo-viejo"), self.sesion_fila("mixta")],
                  limites=[{"ts": dia(5), "provider": "anthropic", "account": "a", "window": "5h", "used_pct": 1.0},
                           {"ts": dia(15), "provider": "anthropic", "account": "a", "window": "5h", "used_pct": 2.0}])
        self.assertEqual(self.historial("--borrar")[0], 2)  # sin --antes ni --todo no borra nada
        self.assertEqual(self.historial("--borrar", "--antes", "ayer")[0], 2)
        self.assertEqual(h.con.execute("SELECT count(*) FROM events").fetchall(), [(3,)])
        self.assertEqual(self.historial("--borrar", "--antes", "2026-01-10")[0], 0)
        self.assertEqual(h.con.execute("SELECT session_id, count(*) FROM events GROUP BY 1").fetchall(), [("mixta", 1)])
        self.assertEqual(h.con.execute("SELECT session_id FROM sessions").fetchall(), [("mixta",)])
        self.assertEqual(h.con.execute("SELECT used_pct FROM usage_limits").fetchall(), [(2.0,)])
        self.assertTrue((m.ESTADO / (self.BASE + "-wal")).exists())  # con la base abierta hay -wal y -shm
        self.assertEqual(self.historial("--borrar", "--todo")[0], 0)
        self.assertEqual(sorted(x.name for x in m.ESTADO.glob("historial*")), ["historial.lock"])

    def test_reconstruir_con_un_transcript_borrado_avisa_cuantas_sesiones_se_pierden_y_deja_el_old(self):
        self.con_los_cinco_casos()
        self.indexar()
        (self.proj / f"{self.SESIONES['headless']}.jsonl").unlink()
        viejo = self.volcado()
        r = self.consulta("--reconstruir")
        self.assertEqual((r["perdidas"], r["perdidos"]), (1, 0))
        old = Path(r["old"])
        self.assertEqual(old, m.ESTADO / (self.BASE + ".old"))
        self.assertEqual(stat.S_IMODE(old.stat().st_mode), 0o600)
        self.assertEqual({s for s, *_ in self.filas("SELECT session_id FROM sessions")}, {*self.SESIONES.values(), "a1b2c3"} - {self.SESIONES["headless"]})
        con = sqlite3.connect(old)
        self.assertIn((self.SESIONES["headless"],), con.execute("SELECT session_id FROM sessions").fetchall())
        self.assertEqual(con.execute("SELECT count(*) FROM events").fetchone()[0], len(viejo["events"]))
        con.close()
        codigo, salida = self.historial("--reconstruir")  # un .old que ya existe no se pisa en silencio
        self.assertEqual(codigo, 1)
        self.assertIn(str(old), salida)

    # ── paridad y solo lectura ──

    def vivo(self, f):
        s = m.Seguidor(f)
        s.actualizar({})
        return s

    def metricas_de_la_base(self, sid):
        tok = self.filas("SELECT COALESCE(SUM(tok_in), 0), COALESCE(SUM(tok_cache_read), 0), COALESCE(SUM(tok_cache_write), 0), "
                         "COALESCE(SUM(tok_out), 0) FROM events WHERE session_id = ? AND event_type = 'response'", sid)[0]
        tools = self.filas("SELECT count(*) FROM events WHERE session_id = ? AND event_type = 'tool_call'", sid)[0][0]
        fallos = self.filas("SELECT count(*) FROM events WHERE session_id = ? AND event_type = 'tool_result' "
                            "AND status IN ('error', 'denied')", sid)[0][0]
        return {"tok": tok, "tools": tools, "fallos": fallos}

    def test_paridad_tokens_herramientas_y_fallos_de_la_base_son_los_del_estado_vivo(self):
        self.con_los_cinco_casos()
        rutas = {sid: self.proj / f"{sid}.jsonl" for sid in self.SESIONES.values()} | \
                {"a1b2c3": self.proj / self.SESIONES["interactiva"] / "subagents" / "agent-a1b2c3.jsonl"}
        for camino in ("indexar", "vivo"):
            with self.subTest(camino=camino):
                m.ESTADO = self.tmp / f"estado-{camino}"
                if camino == "indexar":
                    self.indexar()
                else:
                    p = m.Panel(30)
                    p.ingiere = True
                    p.recolectar()
                for sid, ruta in rutas.items():
                    s = self.vivo(ruta)
                    self.assertEqual(self.metricas_de_la_base(sid),
                                     {"tok": (s.tok["in"], s.tok["cr"], s.tok["cc"], s.tok["out"]), "tools": s.n_tools, "fallos": s.n_fallos}, sid)
        self.assertEqual(self.metricas_de_la_base(self.SESIONES["interactiva"])["fallos"], 1)  # la comparación no es entre ceros

    def arbol_de(self, raiz):
        return {str(p.relative_to(raiz)): (hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else None, p.stat().st_mtime_ns)
                for p in sorted(raiz.rglob("*"))}

    def test_indexar_no_toca_las_fuentes_ni_su_hash_ni_su_mtime(self):
        self.con_los_cinco_casos()
        fuentes = [self.p_dir, self.s_dir]
        antes = [self.arbol_de(f) for f in fuentes]
        self.assertGreater(len(antes[0]), 8)
        self.indexar()
        self.assertEqual([self.arbol_de(f) for f in fuentes], antes)

    # ── consultas ──

    def test_la_lista_de_sesiones_trae_duracion_modelo_tokens_estado_herramientas_y_fallos(self):
        self.con_los_cinco_casos()
        self.indexar()
        filas = {r["sesion"]: r for r in self.consulta("--desde", "2026-01-01")}
        self.assertEqual(set(filas), {*self.SESIONES.values(), "a1b2c3"})
        i = filas[self.SESIONES["interactiva"]]
        self.assertEqual({k: i[k] for k in ("proveedor", "proyecto", "tipo", "modelo", "herramientas", "fallos", "estado_final", "duracion_s")},
                         {"proveedor": "anthropic", "proyecto": "/work/app", "tipo": "interactive", "modelo": "claude-opus-5-5",
                          "herramientas": 3, "fallos": 1, "estado_final": None, "duracion_s": 16.0})
        self.assertEqual(i["tokens"], {"in": 16, "cache_leida": 15700, "cache_escrita": 5480, "out": 175})
        self.assertEqual(filas[self.SESIONES["headless"]]["estado_final"], "terminado")

    def test_los_filtros_de_la_lista_desde_proyecto_proveedor_y_cuenta(self):
        self.con_los_cinco_casos()
        f = self.proj / f"{self.SESIONES['interactiva']}.jsonl"  # su session-owner, que el panel sí resuelve
        f.write_text(f.read_text().replace("aaaaaaaa-0000-4000-8000-000000000001", UUID_P))
        self.indexar()
        cuantas = lambda *a: len(self.consulta(*(a if "--desde" in a else ("--desde", "2026-01-01", *a))))
        self.assertEqual([len(self.consulta()), cuantas(), cuantas("--desde", "2026-01-06")], [0, 5, 0])  # sin --desde: los últimos 30 días
        self.assertEqual([cuantas("--proyecto", "/work/app"), cuantas("--proyecto", "/work"), cuantas("--proyecto", "/work/ap"),
                          cuantas("--proyecto", "/otro")], [5, 5, 0, 0])
        self.assertEqual([cuantas("--proveedor", "anthropic"), cuantas("--proveedor", "codex")], [5, 0])
        self.assertEqual([cuantas("--cuenta", "principal"), cuantas("--cuenta", "otra")], [2, 0])  # la interactiva y su subagente: de las demás no se sabe

    def test_comparar_por_modelo_rol_y_proveedor_resume_tokens_duracion_fallos_estado_y_cache(self):
        self.con_los_cinco_casos()
        self.indexar()
        vivos = [self.vivo(self.proj / f"{sid}.jsonl") for sid in self.SESIONES.values()] + \
                [self.vivo(self.proj / self.SESIONES["interactiva"] / "subagents" / "agent-a1b2c3.jsonl")]
        total = sum(sum(s.tok.values()) for s in vivos)
        cr, cc = sum(s.tok["cr"] for s in vivos), sum(s.tok["cc"] for s in vivos)
        resultados = sum(1 for s in vivos for e in s.drenar_eventos() if e.event_type == "tool_result")
        fallos = sum(s.n_fallos for s in vivos)
        (modelo,) = self.consulta("--comparar", "modelo", "--dias", "36500")
        self.assertEqual((modelo["grupo"], modelo["sesiones"]), ("claude-opus-5-5", 5))
        self.assertAlmostEqual(modelo["tokens_por_sesion"], total / 5, places=2)
        self.assertAlmostEqual(modelo["tasa_fallos"], fallos / resultados, places=4)
        self.assertAlmostEqual(modelo["ratio_cache"], cr / (cr + cc), places=4)
        self.assertEqual((modelo["terminadas_pct"], modelo["bloqueadas_pct"]), (100.0, 0.0))  # solo el worker dice cómo terminó
        roles = {g["grupo"]: g["sesiones"] for g in self.consulta("--comparar", "rol", "--dias", "36500")}
        self.assertEqual(roles, {"implementar": 1, "Explore": 1, None: 3})
        self.assertEqual([(g["grupo"], g["sesiones"]) for g in self.consulta("--comparar", "proveedor", "--dias", "36500")], [("anthropic", 5)])
        self.assertEqual(self.consulta("--comparar", "modelo"), [])  # 30 días por defecto: los fixtures son de enero
        self.assertEqual(self.historial("--comparar", "color")[0], 2)

    def test_el_arbol_de_delegacion_muestra_origen_y_confianza_de_cada_arista_incluso_entre_proveedores(self):
        self.con_los_cinco_casos()
        self.indexar()
        con = sqlite3.connect(self.base)
        con.execute("INSERT INTO relations(provider, child_session_id, parent_provider, parent_session_id, origin, confidence) "
                    "VALUES ('codex', 'nieto', 'anthropic', ?, 'process', 'low')", (self.SESIONES["headless"],))
        con.commit()
        con.close()
        arbol = self.consulta("--arbol", self.SESIONES["interactiva"][:8])  # un prefijo basta
        self.assertEqual((arbol["sesion"], arbol["origen"]), (self.SESIONES["interactiva"], None))
        self.assertEqual([(h["sesion"], h["origen"], h["confianza"]) for h in arbol["hijos"]], [("a1b2c3", "native", "high")])
        # el worker de padres.tsv cuelga de RAIZ, que no tiene transcript: el árbol sube hasta ahí
        raiz = self.consulta("--arbol", self.SESIONES["headless"])
        self.assertEqual((raiz["sesion"], raiz["hijos"][0]["sesion"], raiz["hijos"][0]["origen"]), (RAIZ, self.SESIONES["headless"], "registry"))
        self.assertEqual([(n["proveedor"], n["sesion"], n["origen"], n["confianza"]) for n in raiz["hijos"][0]["hijos"]],
                         [("codex", "nieto", "process", "low")])
        codigo, texto_ = self.historial("--arbol", self.SESIONES["headless"])
        self.assertEqual(codigo, 0)
        self.assertRegex(texto_, r"nieto.*process.*low")
        self.assertEqual(self.historial("--arbol", "no-existe")[0], 1)

    def test_el_uso_del_plan_se_guarda_una_vez_por_lectura_y_se_consulta_en_el_tiempo(self):
        p = m.Panel(30)
        p.ingiere = True
        p.uso.datos = {"principal": {"ts": T, "limites": [("5h", 40, "3pm"), ("semana", 10, "Mon")], "extra": ""}}
        p.recolectar()
        p.recolectar()
        p.uso.datos["principal"] = {"ts": T + 300, "limites": [("5h", 55, "3pm")], "extra": ""}
        p.recolectar()
        self.assertEqual(self.filas("SELECT provider, account, window, ts, used_pct FROM usage_limits ORDER BY window, ts"),
                         [("anthropic", "principal", "5h", T, 40.0), ("anthropic", "principal", "5h", T + 300, 55.0),
                          ("anthropic", "principal", "semana", T, 10.0)])
        por_ventana = {r["ventana"]: r for r in self.consulta("--uso")}
        self.assertEqual({k: por_ventana["5h"][k] for k in ("cuenta", "lecturas", "ultima_pct", "maximo_pct")},
                         {"cuenta": "principal", "lecturas": 2, "ultima_pct": 55.0, "maximo_pct": 55.0})

    def test_las_consultas_salen_en_el_idioma_de_la_config_y_con_json_sin_adornos(self):
        self.con_los_cinco_casos()
        self.indexar()
        for idioma in ("es", "en"):
            with self.subTest(idioma=idioma):
                m.CONFIG.write_text(f'idioma = "{idioma}"\n[historial]\nactivo = true\ndias = 36500\n')
                m.fijar_idioma(m.leer_config()[0])
                self.addCleanup(m.fijar_idioma, {})
                codigo, texto_ = self.historial("--desde", "2026-01-01")
                self.assertEqual(codigo, 0)
                self.assertIn(m.TEXTOS[idioma]["hist.col_sesion"], texto_)
                self.assertNotIn(m.TEXTOS["en" if idioma == "es" else "es"]["hist.col_sesion"], texto_)
                self.assertIn(self.SESIONES["interactiva"][:8], texto_)
        self.assertIsInstance(json.loads(self.historial("--json")[1]), list)

    # ── doctor ──

    def doctor(self):
        salida = io.StringIO()
        with contextlib.redirect_stdout(salida), mock.patch.object(m.sys, "stdin", types.SimpleNamespace(isatty=lambda: False)):
            m.doctor()
        return sin_color(salida.getvalue())

    def test_doctor_muestra_ruta_tamano_esquema_retencion_y_ultima_ingesta(self):
        self.activar(dias=90)
        self.con_los_cinco_casos()
        self.indexar()
        linea = next(ln for ln in self.doctor().splitlines() if ln.startswith("  " + m.t("doc.historial")))
        self.assertRegex(linea, r"✓ \S*historial\.sqlite3 · \d+(\.\d+)? (B|KB|MB) · esquema v2 · retención 90 días · permisos 600/700 · última ingesta hace \d+")

    def test_doctor_con_el_historial_apagado_lo_ofrece_y_con_una_base_nueva_avisa(self):
        self.activar(False)
        self.assertIn(m.t("doc.historial_apagado"), self.doctor())
        self.assertEqual([x.name for x in m.ESTADO.glob("historial*")], [])
        self.activar()
        self.base_de_otra_version(99)
        self.assertIn(m.t("hist.version_nueva", v=99), self.doctor())

    # ── arreglos tras el checker: candado corto, cuenta, rendimiento, retención, borrado, solo lectura ──

    @staticmethod
    def iso(n):
        return f"2026-01-05T10:{n // 60:02d}:{n % 60:02d}Z"

    def transcript(self, sid, entradas, modo="w"):
        f = self.proj / f"{sid}.jsonl"
        with f.open(modo) as fh:
            fh.write("".join(json.dumps(e) + "\n" for e in entradas))
        return f

    def test_con_el_panel_abierto_indexar_y_borrar_corren_y_el_panel_sigue_ingiriendo(self):
        self.con_los_cinco_casos()
        f = self.transcript("viva", [en(user("hola"), self.iso(0))])
        p = m.Panel(30)
        p.ingiere = True
        p.recolectar()  # el panel abre la base y la deja abierta
        n = self.filas("SELECT count(*) FROM events")[0][0]
        r = self.cli("historial", "--indexar")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.cli("historial", "--borrar", "--antes", "2000-01-01").returncode, 0)
        with f.open("a") as fh:
            fh.write(json.dumps(en(texto("listo"), self.iso(9))) + "\n")
        p.recolectar()
        self.assertGreater(self.filas("SELECT count(*) FROM events")[0][0], n)
        self.assertEqual(p.aviso, "")
        self.assertFalse(p.historial._candado)  # el candado dura lo que una vuelta, no la vida del panel

    def test_con_indexar_en_curso_el_panel_salta_la_vuelta_sin_perder_eventos(self):
        self.con_los_cinco_casos()
        a = subprocess.Popen([sys.executable, "-I", "-c", self.CANDADO, SCRIPT], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             text=True, env=self.entorno())
        self.addCleanup(a.kill)
        self.assertEqual(a.stdout.readline().strip(), "listo")
        p = m.Panel(30)
        p.ingiere = True
        p.recolectar()
        self.assertEqual((self.filas("SELECT count(*) FROM events"), p.aviso), ([(0,)], ""))
        a.stdin.write("\n")
        a.stdin.flush()
        self.assertEqual(a.wait(timeout=20), 0)
        p.recolectar()
        self.assertGreater(self.filas("SELECT count(*) FROM events")[0][0], 20)

    def test_guardar_y_podar_sin_el_candado_no_escriben_si_lo_tiene_otro_y_lo_sueltan_al_terminar(self):
        otro = self.abrir()
        self.assertTrue(otro.tomar_candado())
        h = self.abrir()
        self.assertEqual((h.guardar([self.evento("e1")]), h.podar(time.time())), (False, None))
        self.assertEqual(self.filas("SELECT count(*) FROM events"), [(0,)])
        otro.soltar_candado()
        self.assertTrue(h.guardar([self.evento("e1")]))
        self.assertIsNone(h._candado)  # lo tomó por una escritura y lo soltó
        self.assertTrue(otro.tomar_candado())

    def test_una_sesion_sin_cuenta_conocida_se_guarda_sin_cuenta_aunque_projects_este_enlazado_entre_cuentas(self):
        self.transcript("sin-dueno", [en(user("hola"), self.iso(0)), en(texto("listo"), self.iso(3))])
        self.transcript("con-dueno", [dueno(UUID_S), en(user("hola"), self.iso(0)), en(texto("listo"), self.iso(3))])
        vistas = {it["sid"]: it["cuenta"] for it in m.Panel(30).recolectar()}
        self.assertEqual((vistas["sin-dueno"], vistas["con-dueno"]), ("?", "delegate"))  # el panel tampoco sabe la primera
        self.indexar()
        self.assertEqual(self.filas("SELECT session_id, account FROM sessions ORDER BY 1"), [("con-dueno", "delegate"), ("sin-dueno", None)])
        self.assertEqual(self.filas("SELECT DISTINCT account FROM events WHERE session_id = 'sin-dueno'"), [(None,)])

    def test_la_cuenta_guardada_de_cada_sesion_es_la_que_muestra_el_panel(self):
        self.con_los_cinco_casos()
        self.transcript("otra", [dueno(UUID_S), en(user("hola"), self.iso(0))])
        vistas = {it["sid"]: it["cuenta"].rstrip("?") or None for it in m.Panel(30).recolectar()}
        self.indexar()
        guardadas = dict(self.filas("SELECT session_id, account FROM sessions"))
        self.assertEqual({sid: guardadas[sid] for sid in guardadas}, {sid: vistas[sid] for sid in guardadas})
        self.assertIn("delegate", guardadas.values())

    def test_la_base_nueva_trae_el_indice_cubriente_y_una_v1_se_migra_a_v2_sin_perder_nada(self):
        self.base_de_otra_version(1)
        self.assertEqual(self.filas("PRAGMA user_version"), [(1,)])
        h = m.Historial()
        h.abrir(purgar=False)  # la purga quitaría la sesión de prueba, que no tiene eventos
        self.addCleanup(h.cerrar)
        self.assertEqual(h.con.execute("PRAGMA user_version").fetchall(), [(len(m.MIGRACIONES),)])
        self.assertEqual(len(m.MIGRACIONES), 2)
        indices = {r[0] for r in h.con.execute("SELECT name FROM sqlite_master WHERE type = 'index' AND name NOT LIKE 'sqlite_%'")}
        self.assertEqual(indices, {"events_session_ts", "events_ts", "events_cubriente"})
        self.assertEqual(h.con.execute("SELECT session_id FROM sessions").fetchall(), [("nueva",)])

    def test_la_lista_y_comparar_leen_los_eventos_solo_desde_el_indice_cubriente(self):
        h = self.abrir()
        h.guardar([self.evento("a", ts=time.time())], sesiones=[self.sesion_fila("s1", started_ts=time.time())])
        vistas = []
        h.con.set_trace_callback(vistas.append)
        m.lista_sesiones(h.con, None, None, None, None)
        m.comparar(h.con, "modelo", 30)
        h.con.set_trace_callback(None)
        consultas = [s for s in vistas if s.startswith("SELECT") and "JOIN events" in s]
        self.assertEqual(len(consultas), 2)
        for sql in consultas:
            plan = " ".join(str(r) for r in h.con.execute("EXPLAIN QUERY PLAN " + sql))
            self.assertIn("COVERING INDEX events_cubriente", plan)

    def test_la_lista_sin_desde_muestra_los_ultimos_30_dias_y_con_desde_lo_que_se_pida(self):
        ahora = time.time()
        h = self.abrir()
        h.guardar([self.evento("a", ts=ahora - 3 * 86400, session_id="reciente"), self.evento("b", ts=ahora - 60 * 86400, session_id="vieja")],
                  sesiones=[self.sesion_fila("reciente", started_ts=ahora - 3 * 86400), self.sesion_fila("vieja", started_ts=ahora - 60 * 86400)])
        self.assertEqual([r["sesion"] for r in self.consulta()], ["reciente"])
        self.assertEqual([r["sesion"] for r in self.consulta("--desde", "2000-01-01")], ["reciente", "vieja"])
        for doc in ((REPO / "README.md").read_text(), (REPO / "man/jaiv.1").read_text()):
            self.assertRegex(doc, r"30 (days|días)")

    def test_con_el_panel_abierto_la_retencion_corre_cada_dia_y_no_compacta_en_la_vuelta_de_refresco(self):
        ahora = time.time()
        self.activar(dias=30)
        self.con_los_cinco_casos()
        p = m.Panel(30)
        p.ingiere = True
        p.recolectar()
        con = sqlite3.connect(self.base)  # la mitad de los eventos pasa a ser de hace 90 días y el resto de ayer
        con.execute("UPDATE events SET ts = CASE WHEN unicode(substr(event_id, 1, 1)) % 2 = 0 THEN ? ELSE ? END", (ahora - 90 * 86400, ahora - 86400))
        con.commit()
        con.close()
        total = self.filas("SELECT count(*) FROM events")[0][0]
        p.recolectar()
        self.assertEqual(self.filas("SELECT count(*) FROM events"), [(total,)])  # el mismo día no purga
        with mock.patch.object(m.time, "time", return_value=ahora + 86400 + 60):
            p.recolectar()
        self.assertEqual(self.filas("SELECT count(*) FROM events WHERE ts < ?", ahora - 30 * 86400), [(0,)])
        self.assertLess(self.filas("SELECT count(*) FROM events")[0][0], total)
        self.assertGreater(self.filas("PRAGMA freelist_count")[0][0], 0)  # sin VACUUM: borró más de un cuarto y el archivo no se compactó

    def test_borrar_antes_compacta_siempre_y_no_deja_rastro_de_lo_borrado_en_ningun_archivo(self):
        dia = lambda n: time.mktime((2026, 1, n, 12, 0, 0, 0, 0, -1))
        h = self.abrir()
        h.guardar([self.evento(f"b{i}", ts=dia(5), session_id="SESION-BORRADA-QQQ") for i in range(200)] +
                  [self.evento(f"o{i}", ts=dia(20), session_id="otra") for i in range(2000)],
                  sesiones=[self.sesion_fila("SESION-BORRADA-QQQ", project="/ruta/SECRETA-ZZZ", started_ts=dia(5)), self.sesion_fila("otra")])
        h.cerrar()
        r = self.cli("historial", "--borrar", "--antes", "2026-01-10")  # menos del 25 %: antes no compactaba
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.filas("SELECT count(*) FROM events"), [(2000,)])
        for a in m.ESTADO.glob("historial*"):
            for rastro in (b"SESION-BORRADA-QQQ", b"SECRETA-ZZZ"):
                self.assertNotIn(rastro, a.read_bytes(), a.name)
        self.assertEqual(self.filas("PRAGMA freelist_count"), [(0,)])

    def test_borrar_todo_quita_tambien_el_old_que_dejo_reconstruir_con_su_wal_y_shm(self):
        self.con_los_cinco_casos()
        self.indexar()
        self.assertEqual(self.historial("--reconstruir")[0], 0)
        viejo = m.ESTADO / (self.BASE + ".old")
        self.assertTrue(viejo.exists())
        for sufijo in ("-wal", "-shm"):
            (m.ESTADO / (self.BASE + ".old" + sufijo)).write_text("x")
        self.assertEqual(self.cli("historial", "--borrar", "--todo").returncode, 0)
        self.assertEqual(sorted(x.name for x in m.ESTADO.glob("historial*")), ["historial.lock"])

    def test_un_tool_result_indexado_en_otra_pasada_recibe_la_herramienta_de_su_llamada(self):
        f = self.transcript("corta", [en(user("hola"), self.iso(0)), en(tool("t1", "Read"), self.iso(1))])
        self.indexar()
        self.transcript("corta", [en(resultado_con("t1", "x", error=True), self.iso(2)), en(texto("listo"), self.iso(3))], modo="a")
        self.indexar()
        self.assertEqual(self.filas("SELECT tool, category, status FROM events WHERE event_type = 'tool_result'"), [("Read", "read", "error")])
        self.assertEqual(self.filas("SELECT count(*) FROM events WHERE tool IS NULL AND event_type = 'tool_result'"), [(0,)])
        self.assertTrue(f.exists())

    def test_leer_con_historial_y_doctor_no_escriben_ni_migran_la_base(self):
        self.base_de_otra_version(1)
        antes = hashlib.sha256(self.base.read_bytes()).hexdigest()
        self.assertEqual([r["sesion"] for r in self.consulta()], ["nueva"])
        self.assertEqual(self.historial("--comparar", "modelo", "--json")[0], 0)
        self.assertIn("v1", self.doctor())
        self.assertEqual(hashlib.sha256(self.base.read_bytes()).hexdigest(), antes)
        self.assertEqual(self.filas("PRAGMA user_version"), [(1,)])  # sin candado no se migra
        self.assertEqual(sorted(x.name for x in m.ESTADO.glob("historial*")), [self.BASE])  # ni -wal, ni -shm, ni candado

    def test_podar_borra_las_relaciones_viejas_cuyo_hijo_ya_no_esta_y_deja_las_demas(self):
        ahora = time.time()
        h = self.abrir()
        h.guardar([self.evento("a", ts=ahora, session_id="vive")], sesiones=[self.sesion_fila("vive", started_ts=ahora)])
        h.con.executemany("INSERT INTO relations(provider, child_session_id, parent_provider, parent_session_id, origin, confidence, first_seen, last_seen) "
                          "VALUES ('anthropic', ?, 'anthropic', 'p', 'native', 'high', ?, ?)",
                          [("vive", 1.0, 1.0), ("muerto", 1.0, 1.0), ("reciente", ahora, ahora)])
        h.podar(ahora - 86400)
        self.assertEqual(h.con.execute("SELECT child_session_id FROM relations ORDER BY 1").fetchall(), [("reciente",), ("vive",)])

    def test_el_panel_ingiere_en_tramos_por_vuelta_y_termina_con_todo(self):
        self.con_los_cinco_casos()
        with mock.patch.object(m, "INGESTA_TOPE", 5):
            p = m.Panel(30)
            p.ingiere = True
            p.recolectar()
            primera = self.filas("SELECT count(*) FROM events")[0][0]
            self.assertTrue(0 < primera < 20, primera)
            for _ in range(30):
                p.recolectar()
        completo = self.filas("SELECT count(*) FROM events")[0][0]
        otra = self.tmp / "completo"
        m.ESTADO = otra
        q = m.Panel(30)
        q.ingiere = True
        q.recolectar()
        self.assertEqual(completo, self.filas("SELECT count(*) FROM events")[0][0])

    def test_doctor_con_una_base_corrupta_no_se_cae_y_sugiere_reconstruir(self):
        m.ESTADO.mkdir(parents=True, mode=0o700)
        self.base.write_bytes(os.urandom(5000))
        linea = next(ln for ln in self.doctor().splitlines() if ln.startswith("  " + m.t("doc.historial")))
        self.assertIn("✗", linea)
        self.assertIn("--reconstruir", linea)

    def test_doctor_muestra_los_permisos_y_avisa_si_no_son_0600_y_0700_sin_repararlos(self):
        self.con_los_cinco_casos()
        self.indexar()
        linea = lambda: next(ln for ln in self.doctor().splitlines() if ln.startswith("  " + m.t("doc.historial")))
        self.assertIn("600", linea())
        self.assertNotIn("⚠", linea())
        self.base.chmod(0o644)
        m.ESTADO.chmod(0o755)
        self.assertRegex(linea(), r"⚠.*644")
        self.assertEqual((stat.S_IMODE(self.base.stat().st_mode), stat.S_IMODE(m.ESTADO.stat().st_mode)), (0o644, 0o755))  # avisa, no repara

    def test_el_prefiltro_de_lineas_da_la_misma_base_que_sin_el_y_de_verdad_no_las_parsea(self):
        ruido = [{"type": "api-request-blob", "blob": "SENTINELA" * 50}, {"type": "file-history-snapshot", "snapshot": {}},
                 {"type": "last-prompt", "lastPrompt": "SENTINELA"}, {"type": "queue-operation", "content": "<task-id>zz</task-id>"},
                 {"parentUuid": "0" * 36, "isSidechain": False, "attachment": {"type": "hook", "content": "SENTINELA"}, "type": "attachment",
                  "uuid": "n1", "timestamp": self.iso(1)}]
        self.con_los_cinco_casos()
        for f in sorted(self.proj.rglob("*.jsonl")):
            lineas = f.read_text().splitlines(keepends=True)
            f.write_text("".join(ln + "".join(json.dumps(r) + "\n" for r in ruido) for ln in lineas))
        volcados, cargas = {}, {}
        for prefiltro in (False, True):
            shutil.rmtree(m.ESTADO, ignore_errors=True)
            cargadas = []
            real = m.json.loads
            with mock.patch.object(m, "PREFILTRAR", prefiltro), mock.patch.object(m.json, "loads", lambda b, *a, **k: cargadas.append(1) or real(b, *a, **k)):
                self.assertEqual(self.indexar()["perdidos"], 0)
            volcados[prefiltro], cargas[prefiltro] = self.volcado(), len(cargadas)
        self.assertGreater(len(volcados[True]["events"]), 20)
        self.assertEqual(volcados[True], volcados[False])
        self.assertLess(cargas[True], cargas[False] * 0.7)

    # ── segunda revisión: base reemplazada, cuenta al retomar, retención desde indexar, compactación, tramo denso ──

    def vuelta_del_panel(self, p):
        p.recolectar()

    def test_el_panel_abierto_reabre_la_base_que_borrar_todo_quito_y_sigue_ingiriendo(self):
        f = self.transcript("viva", [en(user("hola"), self.iso(0))])
        p = m.Panel(30)
        p.ingiere = True
        p.recolectar()
        self.addCleanup(lambda: p.historial and p.historial.cerrar())
        self.assertGreater(self.filas("SELECT count(*) FROM events")[0][0], 0)
        self.assertEqual(self.cli("historial", "--borrar", "--todo").returncode, 0)
        self.assertFalse(self.base.exists())
        with f.open("a") as fh:
            fh.write(json.dumps(en(texto("listo"), self.iso(9))) + "\n")
        p.recolectar()
        p.recolectar()
        self.assertEqual(self.filas("SELECT event_type FROM events WHERE event_type = 'turn_end'"), [("turn_end",)])
        self.assertEqual([r["sesion"] for r in self.consulta("--desde", "2000-01-01")], ["viva"])

    def test_borrar_todo_conserva_el_candado_mientras_borra_los_archivos(self):
        self.abrir().guardar([self.evento("e1")])
        otro, durante = m.Historial(), []
        real = Path.unlink
        def unlink(ruta, *a, **k):
            durante.append(otro.tomar_candado())  # un panel que justo reabre no puede escribir mientras se borra
            return real(ruta, *a, **k)
        with mock.patch.object(Path, "unlink", unlink):
            self.assertEqual(self.historial("--borrar", "--todo")[0], 0)
        self.assertTrue(durante)
        self.assertEqual(durante, [False] * len(durante))

    def test_el_panel_abierto_escribe_en_la_base_nueva_y_no_en_el_old_tras_reconstruir(self):
        f = self.transcript("viva", [en(user("hola"), self.iso(0))])
        p = m.Panel(30)
        p.ingiere = True
        p.recolectar()
        self.addCleanup(lambda: p.historial and p.historial.cerrar())
        self.assertEqual(self.cli("historial", "--reconstruir").returncode, 0)
        viejo = m.ESTADO / (self.BASE + ".old")
        antes = sqlite3.connect(f"file:{viejo}?mode=ro", uri=True).execute("SELECT count(*) FROM events").fetchone()
        with f.open("a") as fh:
            fh.write(json.dumps(en(texto("listo"), self.iso(9))) + "\n")
        p.recolectar()
        p.recolectar()
        despues = sqlite3.connect(f"file:{viejo}?mode=ro", uri=True).execute("SELECT count(*) FROM events").fetchone()
        self.assertEqual(despues, antes)
        self.assertEqual(self.filas("SELECT event_type FROM events WHERE event_type = 'turn_end'"), [("turn_end",)])

    def test_al_retomar_un_archivo_la_cuenta_ya_guardada_no_se_cambia_por_la_de_la_carpeta(self):
        (self.s_dir / "projects").unlink()  # delegate con su projects propio: la carpeta lo adivinaría como delegate
        proj = self.s_dir / "projects" / "-r-repo"
        proj.mkdir(parents=True)
        f = proj / "logueada.jsonl"
        f.write_text(json.dumps(dueno(UUID_P)) + "\n" + json.dumps(en(user("hola"), self.iso(0))) + "\n")
        self.indexar()
        self.assertEqual(self.filas("SELECT account FROM sessions WHERE session_id = 'logueada'"), [("principal",)])
        with f.open("a") as fh:
            fh.write(json.dumps(en(texto("listo"), self.iso(5))) + "\n")
        self.indexar()
        self.assertEqual(self.filas("SELECT account FROM sessions WHERE session_id = 'logueada'"), [("principal",)])
        self.assertEqual(self.filas("SELECT DISTINCT account FROM events WHERE session_id = 'logueada'"), [("principal",)])

    def test_indexar_aplica_la_retencion_al_abrir_y_puede_compactar(self):
        ahora = time.time()
        self.activar(dias=30)
        h = self.abrir(dias=30)
        h.guardar([self.evento(f"v{i}", ts=ahora - 90 * 86400, session_id="vieja") for i in range(300)] +
                  [self.evento("n", ts=ahora - 86400, session_id="nueva")],
                  sesiones=[self.sesion_fila("vieja"), self.sesion_fila("nueva", started_ts=ahora - 86400)])
        h.con.execute("DELETE FROM cursors WHERE source_key = 'purga'")
        h.cerrar()
        self.indexar()
        self.assertEqual(self.filas("SELECT DISTINCT session_id FROM events"), [("nueva",)])
        self.assertEqual(self.filas("PRAGMA freelist_count"), [(0,)])  # borró más de un cuarto: compactó

    def test_borrar_antes_avisa_si_no_pudo_compactar_porque_alguien_lee(self):
        dia = lambda n: time.mktime((2026, 1, n, 12, 0, 0, 0, 0, -1))
        h = self.abrir()
        h.guardar([self.evento(f"b{i}", ts=dia(5), session_id="vieja") for i in range(50)] + [self.evento("o", ts=dia(20), session_id="otra")],
                  sesiones=[self.sesion_fila("vieja"), self.sesion_fila("otra")])
        lector = sqlite3.connect(self.base, isolation_level=None)
        self.addCleanup(lector.close)
        lector.execute("BEGIN")
        lector.execute("SELECT count(*) FROM events").fetchall()  # una lectura abierta impide truncar el -wal
        codigo, salida = self.historial("--borrar", "--antes", "2026-01-10")
        self.assertIn(m.t("hist.no_compacto"), salida)
        lector.execute("ROLLBACK")
        codigo, salida = self.historial("--borrar", "--antes", "2026-01-11")
        self.assertEqual(codigo, 0)
        self.assertNotIn(m.t("hist.no_compacto"), salida)

    def test_el_total_de_eventos_de_indexar_cuenta_eventos_unicos_aunque_una_respuesta_se_parta_entre_tramos(self):
        self.con_los_cinco_casos()
        with mock.patch.object(m, "TRAMO_B", 300):
            r = self.indexar()
        self.assertEqual(r["eventos"], self.filas("SELECT count(*) FROM events")[0][0])

    def test_indexar_no_pierde_eventos_en_un_tramo_denso(self):
        lineas = [en(user("hola"), self.iso(0))]
        for i in range(3000):
            lineas += [en(tool(f"t{i}", "Read"), self.iso(1 + i)), en(resultado(f"t{i}"), self.iso(1 + i))]
        self.transcript("densa", lineas)
        r = self.indexar()
        self.assertEqual(r["perdidos"], 0)
        self.assertGreaterEqual(self.filas("SELECT count(*) FROM events WHERE session_id = 'densa'")[0][0], 6000)

    def test_quien_ya_tenia_el_candado_lo_conserva_despues_de_guardar(self):
        h = self.abrir()
        self.assertTrue(h.tomar_candado())
        h.guardar([self.evento("e1")])
        self.assertFalse(m.Historial().tomar_candado())

    def test_si_guardar_falla_con_un_error_de_sqlite_los_eventos_vuelven_a_la_cola_y_se_guardan_despues(self):
        f = self.transcript("viva", [en(user("hola"), self.iso(0))])
        p = m.Panel(30)
        p.ingiere = True
        p.recolectar()
        self.addCleanup(lambda: p.historial and p.historial.cerrar())
        base = self.filas("SELECT count(*) FROM events")[0][0]
        con = sqlite3.connect(self.base, isolation_level=None)
        con.execute("CREATE TRIGGER falla BEFORE INSERT ON events BEGIN SELECT RAISE(ABORT, 'forzado'); END")
        with f.open("a") as fh:
            fh.write(json.dumps(en(texto("listo"), self.iso(9))) + "\n")
        p.recolectar()
        self.assertIn("forzado", p.aviso)
        self.assertEqual(self.filas("SELECT count(*) FROM events"), [(base,)])
        con.execute("DROP TRIGGER falla")
        con.close()
        p.recolectar()
        self.assertEqual(self.filas("SELECT event_type FROM events WHERE event_type = 'turn_end'"), [("turn_end",)])

    # ── fallas que la suite no detectaba ──

    def test_un_indexar_con_la_ultima_linea_a_medio_escribir_no_pierde_ese_evento_en_la_siguiente_pasada(self):
        lineas = [json.dumps(e) + "\n" for e in (en(user("hola"), self.iso(0)), en(texto("listo"), self.iso(5)))]
        f = self.proj / "viva.jsonl"
        f.write_text(lineas[0] + lineas[1][:25])
        self.indexar()
        self.assertEqual(self.filas("SELECT event_type FROM events WHERE event_type = 'turn_end'"), [])
        with f.open("a") as fh:
            fh.write(lineas[1][25:])
        self.indexar()
        self.assertEqual(self.filas("SELECT event_type FROM events WHERE event_type = 'turn_end'"), [("turn_end",)])

    def test_una_migracion_de_varias_sentencias_que_falla_a_la_mitad_no_deja_nada_a_medias(self):
        self.abrir().cerrar()
        migraciones = [*m.MIGRACIONES, "CREATE TABLE parcial(x INTEGER);\nALTER TABLE no_existe ADD COLUMN y TEXT;"]
        with mock.patch.object(m, "MIGRACIONES", migraciones):
            h = self.abrir()
            self.assertEqual(h.modo, "ro")
        self.assertEqual(self.filas("SELECT name FROM sqlite_master WHERE name = 'parcial'"), [])
        self.assertEqual(self.filas("PRAGMA user_version"), [(len(m.MIGRACIONES),)])

    def test_el_arbol_sube_por_la_relacion_de_mayor_confianza_de_cada_hijo(self):
        h = self.abrir()
        h.con.executemany("INSERT INTO relations(provider, child_session_id, parent_provider, parent_session_id, origin, confidence, last_seen) "
                          "VALUES ('anthropic', 'hijo', 'anthropic', ?, ?, ?, ?)",
                          [("padre-malo", "process", "low", 100.0), ("padre-bueno", "registry", "high", 1.0)])
        self.assertEqual(self.consulta("--arbol", "hijo")["sesion"], "padre-bueno")

    def test_un_archivo_truncado_que_conserva_sus_primeros_4_kb_se_relee_entero(self):
        f = self.proj / "larga.jsonl"
        lineas = [json.dumps(en(user(f"pedido {i} " + "x" * 300, uuid=f"u{i}"), self.iso(i))) + "\n" for i in range(30)]
        f.write_text("".join(lineas))
        self.assertGreater(f.stat().st_size, 3 * m.HEAD_B)
        self.indexar()
        antes = self.filas("SELECT count(*) FROM events WHERE event_type = 'prompt'")[0][0]
        cuerpo = "".join(lineas[:20])  # misma cabeza, más corto
        with f.open("r+") as fh:
            fh.truncate(len(cuerpo))
        with f.open("a") as fh:
            fh.write(json.dumps(en(user("nuevo " + "y" * 300, uuid="unuevo"), self.iso(40))) + "\n")
        self.assertLess(f.stat().st_size, sum(map(len, lineas)))
        self.indexar()
        self.assertEqual(self.filas("SELECT count(*) FROM events WHERE event_type = 'prompt'"), [(antes + 1,)])

    def test_los_permisos_denegados_cuentan_como_fallos_en_la_lista(self):
        self.transcript("den", [en(user("hola"), self.iso(0)), en(tool("t1", "Bash"), self.iso(1)),
                                en(resultado_con("t1", "The user doesn't want to proceed with this tool use.", error=True), self.iso(2)),
                                en(tool("t2", "Read"), self.iso(3)), en(resultado_con("t2", "boom", error=True), self.iso(4)),
                                en(tool("t3", "Read"), self.iso(5)), en(resultado_con("t3", "ok"), self.iso(6))])
        self.indexar()
        self.assertEqual(self.filas("SELECT status FROM events WHERE event_type = 'tool_result' ORDER BY ts"), [("denied",), ("error",), ("ok",)])
        (fila,) = self.consulta("--desde", "2026-01-01")
        self.assertEqual((fila["herramientas"], fila["fallos"]), (3, 2))

    def test_el_proyecto_de_una_sesion_es_su_cwd_inicial_aunque_baje_a_una_subcarpeta(self):
        self.transcript("baja", [en(user("hola", cwd="/inicio"), self.iso(0)), en(user("otra", cwd="/inicio/sub"), self.iso(2))])
        self.indexar()
        self.transcript("baja", [en(user("mas", cwd="/inicio/sub/mas"), self.iso(4))], modo="a")
        self.indexar()  # el seguidor de la segunda pasada solo ve las subcarpetas: la base conserva la primera
        self.assertEqual(self.filas("SELECT project FROM sessions WHERE session_id = 'baja'"), [("/inicio",)])

    def test_el_estado_final_de_una_sesion_es_el_ultimo_que_dijo(self):
        self.transcript("worker", [en(user("haz", entry="sdk-cli"), self.iso(0)),
                                   en(tool("f1", "StructuredOutput", {"estado": "pregunta"}, entry="sdk-cli"), self.iso(2)),
                                   en(tool("f2", "StructuredOutput", {"estado": "terminado"}, entry="sdk-cli"), self.iso(5))])
        self.indexar()
        self.assertEqual(self.filas("SELECT final_state FROM sessions WHERE session_id = 'worker'"), [("terminado",)])


class Distribucion(unittest.TestCase):
    """Lo que viaja con el script al instalarlo (brew, install.sh): --version, completions y man page."""
    COMPLETIONS, MAN = REPO / "completions", REPO / "man/jaiv.1"

    @staticmethod
    def cuerpo(nombre):
        return re.search(rf"\ndef {nombre}\(.*?\n\n\n", Path(SCRIPT).read_text(), re.S).group(0)

    def subcomandos(self):
        lineas = [ln.split("  #")[0] for ln in self.cuerpo("main").splitlines() if "argv[:1]" in ln]  # sin los comentarios
        subs = set(re.findall(r'"(\w+)"', "\n".join(lineas)))
        self.assertLessEqual({"responder", "detener", "hook", "doctor", "arbol"}, subs)  # el extractor sigue viendo el despacho
        return sorted(subs)

    def banderas(self):
        banderas = set(re.findall(r'"(--?[A-Za-z][\w-]*)"', self.cuerpo("main") + self.cuerpo("panel")))
        self.assertLessEqual({"-m", "--una", "--json", "--sin-uso", "-w", "-h", "--help"}, banderas)
        return sorted(banderas | {"--version"})

    def cli(self, *args):
        with tempfile.TemporaryDirectory() as home:
            return subprocess.run([sys.executable, "-I", SCRIPT, *args], capture_output=True, text=True,
                                  env={"HOME": home, "PATH": "/usr/bin:/bin"}, timeout=60)

    def completar(self, *palabras):
        """Lo que ofrece bash con la línea `jaiv <palabras>`, en un bash de verdad."""
        prog = 'source "$1"; shift; COMP_WORDS=("$@"); COMP_CWORD=$(($#-1)); _jaiv; printf "%s\\n" "${COMPREPLY[@]}"'
        r = subprocess.run(["/bin/bash", "-c", prog, "bash", str(self.COMPLETIONS / "jaiv.bash"), "jaiv", *palabras],
                           capture_output=True, text=True, timeout=30)
        self.assertEqual((r.returncode, r.stderr), (0, ""))
        return r.stdout.split()

    def test_version_imprime_el_nombre_y_la_version_sin_abrir_nada(self):
        r = self.cli("--version")
        self.assertRegex(r.stdout, r"^jaiv \d+\.\d+\.\d+\n$")
        self.assertEqual((r.returncode, r.stderr), (0, ""))
        self.assertEqual(r.stdout, f"jaiv {m.__version__}\n")

    def test_version_se_reconoce_con_otros_argumentos_y_la_ayuda_gana(self):
        for args in (["--una", "--version"], ["-m", "5", "--version"], ["--version", "--json"]):
            with self.subTest(args=args):
                self.assertEqual(self.cli(*args).stdout, f"jaiv {m.__version__}\n")
        ayuda = self.cli("--version", "-h").stdout
        self.assertIn("panel en vivo", ayuda)  # sin LANG la ayuda sale en español
        self.assertNotIn(f"jaiv {m.__version__}", ayuda)

    def test_el_readme_y_la_man_page_dicen_que_con_la_config_mala_las_acciones_fallan_cerradas(self):
        readme, man = (REPO / "README.md").read_text(), self.MAN.read_text().replace("\\-", "-")
        self.assertIn("fails closed", readme)
        self.assertIn("fails closed", man)
        self.assertIn("activas = true", man.split("fails closed")[1])  # y cómo se mantienen encendidas

    def test_el_modo_solo_lectura_esta_en_la_ayuda_el_readme_y_la_man_page(self):
        for idioma in ("es", "en"):
            ayuda = m.TEXTOS[idioma]["ayuda"]
            for pieza in ("--solo-lectura", "[acciones]"):
                self.assertIn(pieza, ayuda, idioma)
        readme, man = (REPO / "README.md").read_text(), self.MAN.read_text().replace("\\-", "-")
        self.assertRegex(readme, r"\[acciones\]\nactivas = true")  # en la plantilla de config
        self.assertIn("jaiv --solo-lectura", readme)
        self.assertIn("[acciones]", man)
        self.assertIn("--solo-lectura", self.definiciones("OPTIONS"))

    HISTORIAL_BANDERAS = ("--desde --proyecto --proveedor --cuenta --comparar --dias --arbol --uso --indexar --reconstruir "
                          "--borrar --antes --todo --json").split()

    def test_las_completions_ofrecen_el_subcomando_historial_y_sus_banderas(self):
        for archivo in ("jaiv.zsh", "jaiv.bash"):
            texto_ = (self.COMPLETIONS / archivo).read_text()
            for palabra in ["historial", *self.HISTORIAL_BANDERAS]:
                with self.subTest(archivo=archivo, palabra=palabra):
                    self.assertRegex(texto_, rf"(?<![\w-]){re.escape(palabra)}(?![\w-])")
        self.assertEqual(self.completar("hi"), ["historial"])
        self.assertEqual(sorted(self.completar("historial", "-")), sorted(self.HISTORIAL_BANDERAS))
        self.assertEqual(sorted(self.completar("historial", "--comparar", "")), ["modelo", "proveedor", "rol"])
        self.assertEqual(self.completar("historial", "--c"), ["--comparar", "--cuenta"])
        self.assertEqual(self.completar("historial", "--arbol", ""), [])  # espera un id

    def test_la_ayuda_el_readme_y_la_man_page_explican_que_guarda_el_historial_y_que_no(self):
        readme, man = (REPO / "README.md").read_text(), self.MAN.read_text().replace("\\-", "-")
        self.assertIn("jaiv historial", m.__doc__)
        self.assertRegex(man, r"(?m)^\.B(R)? historial")
        self.assertIn("[historial]", man)
        self.assertRegex(readme, r"\[historial\]\nactivo = false")
        seccion = re.search(r"\n## History\n(.*?)\n## ", readme, re.S).group(1)
        for pieza in ("historial.sqlite3", "activo = false", "dias = 90", "jaiv historial --indexar", "--comparar", "--borrar", "0600",
                      "network", "token counts", "tool names", "never", "prompt", "argument", "environment", "per 1,000 events"):
            self.assertIn(pieza, seccion, pieza)
        privacidad = re.search(r"\n## Privacy\n(.*?)\n## ", readme, re.S).group(1)
        self.assertIn("historial.sqlite3", privacidad)  # la promesa de "no guarda nada" ya no es incondicional

    def test_las_completions_mencionan_cada_subcomando_y_cada_bandera(self):
        for archivo in ("jaiv.zsh", "jaiv.bash"):
            texto = (self.COMPLETIONS / archivo).read_text()
            for palabra in self.subcomandos() + self.banderas():
                with self.subTest(archivo=archivo, palabra=palabra):
                    self.assertRegex(texto, rf"(?<![\w-]){re.escape(palabra)}(?![\w-])")

    def test_bash_completa_subcomandos_y_banderas_en_su_lugar(self):
        propias = [b for b in self.banderas() if b != "-w"]  # -w es solo de arbol
        todo = self.completar("")
        for palabra in self.subcomandos() + propias:
            self.assertIn(palabra, todo)
        self.assertNotIn("-w", todo)
        self.assertEqual(self.completar("do"), ["doctor"])
        self.assertEqual(self.completar("--u"), ["--una"])
        self.assertEqual(self.completar("arbol", "-"), ["-w"])
        self.assertEqual(sorted(self.completar("--una", "-")), propias)
        self.assertEqual(self.completar("responder", "-"), [])
        self.assertEqual(self.completar("-m", ""), [])  # espera un número
        self.assertEqual(self.completar("arbol", "-w", ""), [])
        self.assertEqual(self.completar("arbol", "-w", "-"), [])
        self.assertEqual(self.completar("-m", "5", "--u"), ["--una"])
        r = subprocess.run(["/bin/bash", "-c", 'source "$1"; complete -p jaiv', "bash", str(self.COMPLETIONS / "jaiv.bash")],
                           capture_output=True, text=True, timeout=30)
        self.assertEqual(r.stdout.strip(), "complete -F _jaiv jaiv")

    def test_la_completion_de_bash_es_sintaxis_valida(self):
        self.assertEqual(subprocess.run(["/bin/bash", "-n", str(self.COMPLETIONS / "jaiv.bash")]).returncode, 0)

    @CON_ZSH
    def test_la_completion_de_zsh_es_sintaxis_valida(self):
        zsh = shutil.which("zsh")
        self.assertIsNotNone(zsh)
        r = subprocess.run([zsh, "-n", str(self.COMPLETIONS / "jaiv.zsh")], capture_output=True, text=True)
        self.assertEqual((r.returncode, r.stderr), (0, ""))
        self.assertTrue((self.COMPLETIONS / "jaiv.zsh").read_text().startswith("#compdef jaiv\n"))

    def definiciones(self, seccion):
        """Los términos que define esa sección de la man page: sus líneas .B/.BI/.BR, sin comillas ni escapes."""
        texto = self.MAN.read_text()
        cuerpo = re.search(rf"^\.SH {seccion}\n(.*?)(?=^\.SH |\Z)", texto, re.S | re.M).group(1)
        return "\n".join(ln for ln in cuerpo.splitlines() if ln.startswith(".B")).replace("\\-", "-").replace('"', " ")

    def zsh(self, prog, *args):
        r = subprocess.run([shutil.which("zsh"), "-f", "-c", prog, "zsh", *args], capture_output=True, text=True, timeout=30)
        self.assertEqual((r.returncode, r.stderr), (0, ""))
        return r.stdout.strip()

    @CON_ZSH
    def test_zsh_registra_la_completion_con_source_tras_compinit(self):
        prog = 'autoload -U compinit; compinit -u -D; source "$1"; print -r -- "$_comps[jaiv]"'
        self.assertEqual(self.zsh(prog, str(self.COMPLETIONS / "jaiv.zsh")), "_jaiv")

    @CON_ZSH
    def test_zsh_registra_la_completion_desde_el_fpath(self):
        with tempfile.TemporaryDirectory() as d:
            shutil.copy(self.COMPLETIONS / "jaiv.zsh", Path(d) / "_jaiv")
            prog = 'fpath=("$1" $fpath); autoload -U compinit; compinit -u -D; print -r -- "$_comps[jaiv]"'
            self.assertEqual(self.zsh(prog, d), "_jaiv")

    def tabular_en_zsh(self, linea):
        """Lo que zsh muestra al pulsar dos veces Tab tras `linea`, con la completion cargada desde el fpath y en un pty."""
        import pty, select
        with tempfile.TemporaryDirectory() as d, tempfile.TemporaryDirectory() as home:
            shutil.copy(self.COMPLETIONS / "jaiv.zsh", Path(d) / "_jaiv")
            pid, fd = pty.fork()
            if pid == 0:
                os.environ.update(HOME=home, TERM="dumb")
                os.execv(shutil.which("zsh"), ["zsh", "-f", "-i"])
            self.addCleanup(lambda: (os.close(fd), os.waitpid(pid, 0)))

            def leer(segundos):
                salida, fin = b"", time.time() + segundos
                while time.time() < fin:
                    if select.select([fd], [], [], 0.1)[0]:
                        salida += os.read(fd, 65536)
                return salida.decode(errors="replace")
            leer(1)
            os.write(fd, f'fpath=({d} $fpath); autoload -U compinit; compinit -u -D; PS1="PROMPT> "\n'.encode())
            leer(1.5)
            os.write(fd, f"{linea}\t\t".encode())
            salida = leer(2)
            os.write(fd, b"\x03exit\n")
            return salida

    @CON_ZSH
    def test_zsh_ofrece_los_subcomandos_solo_en_la_primera_posicion(self):
        primera = self.tabular_en_zsh("jaiv ")
        for sub in self.subcomandos():
            self.assertIn(sub, primera)
        segunda = self.tabular_en_zsh("jaiv --una ")
        self.assertNotIn("responder", segunda)
        self.assertNotIn("detener", segunda)

    def test_la_man_page_define_subcomandos_banderas_y_secciones_de_la_config(self):
        secciones = re.findall(r"\[\[?(\w+)\]\]?", m.TEXTOS["en"]["ayuda"].split("Accounts:")[1])  # las de la config, no [hours]
        self.assertLessEqual({"cuenta", "maquina", "uso"}, set(secciones))
        propias = [b for b in self.banderas() if b != "-w"]  # -w es de arbol
        esperado = ((self.subcomandos(), "COMMANDS"), (propias, "OPTIONS"), (secciones, "CONFIGURATION"))
        for palabras, seccion in esperado:
            definidas = self.definiciones(seccion)
            for palabra in palabras:
                with self.subTest(seccion=seccion, palabra=palabra):
                    self.assertRegex(definidas, rf"(?<![\w-])\[*{re.escape(palabra)}\]*(?![\w-])")
        arbol = next(ln for ln in self.definiciones("COMMANDS").splitlines() if re.search(r"\barbol\b", ln))
        self.assertIn("-w", arbol)  # -w es de arbol
        self.assertIn("config.toml", self.MAN.read_text())
        self.assertIn(m.__version__, next(ln for ln in self.MAN.read_text().splitlines() if ln.startswith(".TH ")))

    def seccion_man(self, nombre):
        return re.search(rf"^\.SH {nombre}\n(.*?)(?=^\.SH |\Z)", self.MAN.read_text(), re.S | re.M).group(1)

    def test_la_man_page_dice_cuando_responder_y_detener_salen_con_1(self):
        estado = self.seccion_man("EXIT STATUS")
        self.assertRegex(estado, r"responder[\s\S]*detener[\s\S]*exit with 1")
        for motivo in ("not found", "busy", "not running"):
            self.assertIn(motivo, estado)

    def test_la_man_page_describe_con_precision_banderas_terminal_y_doctor(self):
        sinopsis = self.seccion_man("SYNOPSIS").replace("\\-", "-")
        self.assertRegex(sinopsis, r"--json\n\.RB \[ -m")  # --json también lee -m
        opciones = self.seccion_man("OPTIONS")
        self.assertIn("also without a terminal", opciones)
        self.assertRegex(self.seccion_man("DESCRIPTION"), r"standard output or standard input")
        self.assertRegex(self.seccion_man("COMMANDS"), r"only if the hook is not (already )?active")

    @unittest.skipUnless(shutil.which("mandoc"), "sin mandoc")
    def test_la_man_page_pasa_el_lint_de_mandoc(self):
        r = subprocess.run(["mandoc", "-T", "lint", str(self.MAN)], capture_output=True, text=True)
        self.assertEqual((r.returncode, r.stdout, r.stderr), (0, "", ""))

    def versionados(self):
        salida = subprocess.run(["git", "ls-files", "-z"], cwd=REPO, capture_output=True, check=True).stdout
        archivos = [REPO / n for n in salida.decode().split("\0") if n]
        self.assertIn(REPO / "LICENSE", archivos)  # el listado es el del repo de verdad
        return archivos

    def test_la_licencia_es_mit_con_titular_y_ano(self):
        lineas = (REPO / "LICENSE").read_text().splitlines()
        self.assertEqual(lineas[0], "MIT License")
        self.assertRegex(lineas[2], r"^Copyright \(c\) 2026 [\w-]+$")
        self.assertIn("Permission is hereby granted, free of charge", "\n".join(lineas))

    def test_ningun_archivo_versionado_conserva_la_licencia_anterior(self):
        gnu = ("GNU " + "General Public License").encode()  # armada aquí para que este archivo no la contenga
        con_gnu = [str(a.relative_to(REPO)) for a in self.versionados() if gnu.lower() in a.read_bytes().lower()]
        self.assertEqual(con_gnu, [])

    def test_readme_y_man_page_dicen_mit(self):
        self.assertIn("License: MIT", (REPO / "README.md").read_text())
        self.assertRegex(self.seccion_man("LICENSE"), r"MIT License")

    def test_los_archivos_que_se_instalan_llevan_la_linea_spdx_mit(self):
        spdx = "SPDX-License-Identifier: MIT"
        self.assertEqual(Path(SCRIPT).read_text().splitlines()[1], f"# {spdx}")  # bajo el shebang, que sigue en la línea 1
        self.assertEqual(Path(SCRIPT).read_text().splitlines()[0], "#!/usr/bin/env -S python3 -I")
        archivos = [*sorted((REPO / "tools").glob("*.py")), REPO / "examples/delegate", REPO / "install.sh",
                    *sorted((REPO / "completions").iterdir())]
        self.assertGreaterEqual(len(archivos), 6)
        sin_linea = [a.name for a in archivos if f"# {spdx}" not in a.read_text().splitlines()[:2]]
        self.assertEqual(sin_linea, [])


class CapturasYDocumentacion(Base):
    """Lo que viaja con el repo para quien lo encuentra: SVG accesibles, demo animada, CI, spec de padres.tsv y README."""
    SVG = "{http://www.w3.org/2000/svg}"
    SHOTS, README = REPO / "docs/screenshots", REPO / "README.md"
    SPEC, CI = REPO / "docs/padres-tsv.md", REPO / ".github/workflows/tests.yml"
    IDIOMAS = (("en", "-en"), ("es", ""))

    def raiz(self, archivo):
        return ET.parse(archivo).getroot()

    def hijo(self, raiz, nombre):
        encontrados = raiz.findall(self.SVG + nombre)
        self.assertEqual(len(encontrados), 1, f"{nombre} directo bajo <svg>")
        return encontrados[0]

    def test_el_svg_lleva_title_y_desc_enlazados_y_escapados(self):
        raiz = ET.fromstring(ansi2svg.to_svg("hola", 20, 2, "jaiv", label="Cards <view> & more", desc="One card per agent."))
        titulo, desc = self.hijo(raiz, "title"), self.hijo(raiz, "desc")
        self.assertEqual((titulo.text, desc.text), ("Cards <view> & more", "One card per agent."))
        self.assertEqual(raiz.get("role"), "img")
        self.assertEqual((raiz.get("aria-labelledby"), raiz.get("aria-describedby")), (titulo.get("id"), desc.get("id")))

    def animada(self, **kw):
        cuadros = [("uno", "jaiv — uno"), ("dos", "jaiv — dos"), ("tres", "jaiv — tres")]
        return ET.fromstring(ansi2svg.to_animated_svg(cuadros, 20, 2, label="Demo", desc="Tres vistas.", **kw))

    def test_la_animacion_es_xml_con_un_grupo_por_cuadro_y_su_title_y_desc(self):
        raiz = self.animada()
        self.assertEqual((self.hijo(raiz, "title").text, self.hijo(raiz, "desc").text), ("Demo", "Tres vistas."))
        grupos = [g for g in raiz.findall(self.SVG + "g") if "f" in g.get("class", "").split()]
        self.assertEqual(len(grupos), 3)
        for grupo, palabra in zip(grupos, ("uno", "dos", "tres")):
            self.assertIn(palabra, "".join(grupo.itertext()))

    def test_la_animacion_pasa_un_cuadro_tras_otro_y_se_queda_quieta_si_se_pide_menos_movimiento(self):
        css = self.hijo(self.animada(seconds=2), "style").text
        for n in range(3):
            self.assertRegex(css, rf"@keyframes f{n}\b")
            self.assertRegex(css, rf"\.f{n}\s*\{{[^}}]*animation:\s*f{n} 6(\.0)?s ")  # 3 cuadros × 2 s
        reducido = re.search(r"@media \(prefers-reduced-motion: reduce\)\s*\{(.*)\}\s*$", css, re.S)
        self.assertIsNotNone(reducido)
        self.assertIn("animation: none", reducido[1])
        self.assertRegex(reducido[1], r"\.f0\s*\{[^}]*opacity: 1")

    def test_en_cada_instante_del_ciclo_se_ve_un_solo_cuadro_y_en_orden(self):
        css = self.hijo(self.animada(), "style").text
        def opacidad(n, pct):  # la última parada de @keyframes fN que no pasa de pct (los saltos son bruscos)
            paradas = re.search(rf"@keyframes f{n} \{{(.*?)\}} \}}", css, re.S)[1]
            vistas = [(float(p), float(o)) for p, o in re.findall(r"([\d.]+)%\{opacity:([\d.]+)\}", paradas) if float(p) <= pct]
            return vistas[-1][1]
        for pct in (0, 10, 33.3, 33.34, 50, 66.66, 66.7, 90, 100):
            self.assertEqual([opacidad(n, pct) for n in range(3)], [1.0 * (n == min(int(pct * 3 // 100), 2)) for n in range(3)], pct)

    def test_el_demo_arma_cada_svg_con_su_descripcion_y_la_animacion_con_los_cuadros_pedidos(self):
        for idioma, _ in self.IDIOMAS:
            raiz = ET.fromstring(demo.captura("map", idioma, "hola", 3, "jaiv — map"))
            self.assertEqual((self.hijo(raiz, "title").text, self.hijo(raiz, "desc").text), demo.DESCRIPCIONES["map"][idioma])
            cuadros = {n: (f"texto-{n}", f"jaiv — {n}") for n in demo.ANIMACION}
            raiz = ET.fromstring(demo.animacion(idioma, cuadros))
            self.assertEqual((self.hijo(raiz, "title").text, self.hijo(raiz, "desc").text), demo.ANIMACION_TEXTOS[idioma])
            grupos = [g for g in raiz.findall(self.SVG + "g") if "f" in g.get("class", "").split()]
            self.assertEqual(len(grupos), len(demo.ANIMACION))
            for g, n in zip(grupos, demo.ANIMACION):
                self.assertIn(f"texto-{n}", "".join(g.itertext()))

    def test_cada_captura_del_demo_se_describe_en_los_dos_idiomas(self):
        nombres = [s[0] for s in demo.SCREENSHOTS]
        self.assertEqual(sorted(demo.DESCRIPCIONES), sorted(nombres))
        for nombre, textos in demo.DESCRIPCIONES.items():
            for idioma, _ in self.IDIOMAS:
                with self.subTest(nombre, idioma=idioma):
                    titulo, desc = textos[idioma]
                    self.assertGreaterEqual(len(titulo.split()), 3)
                    self.assertGreaterEqual(len(desc.split()), 12)
            self.assertNotEqual(textos["en"], textos["es"])
        self.assertTrue(set(demo.ANIMACION) <= set(nombres))

    def test_las_capturas_del_repo_traen_el_title_y_desc_del_generador(self):
        for nombre in demo.PUBLICADAS:
            with self.subTest(nombre):
                raiz = self.raiz(self.SHOTS / f"{nombre}-en.svg")
                self.assertEqual((self.hijo(raiz, "title").text, self.hijo(raiz, "desc").text), demo.DESCRIPCIONES[nombre]["en"])

    def test_el_demo_solo_publica_en_docs_las_capturas_que_usa_el_readme(self):
        todas = [(s[0], idioma) for s in demo.SCREENSHOTS for idioma, _ in self.IDIOMAS]
        self.assertEqual(sorted(n for n, i in todas if demo.publicar(n, i)), sorted(demo.PUBLICADAS))
        self.assertTrue(all(i == "en" for n, i in todas if demo.publicar(n, i)))
        self.assertTrue(set(demo.PUBLICADAS) < {s[0] for s in demo.SCREENSHOTS})
        usadas = {Path(ruta).name for _, ruta in self.imagenes_del_readme() if ruta.startswith("docs/screenshots/")}
        self.assertTrue({f"{n}-en.png" for n in demo.PUBLICADAS} <= usadas)

    def test_docs_screenshots_no_guarda_mas_que_lo_que_el_demo_genera_o_el_readme_usa(self):
        esperados = {f"{n}-en.{ext}" for n in demo.PUBLICADAS for ext in ("svg", "png")} | {"demo.svg", "demo-en.svg"}
        enlazados = {Path(ruta).name for _, ruta in self.imagenes_del_readme() if ruta.startswith("docs/screenshots/")}
        reales = {f.name for f in self.SHOTS.iterdir()}
        self.assertEqual({n for n in reales if not n.startswith("live-")}, esperados)
        self.assertTrue(all(n.endswith(".svg") for n in reales if n.startswith("live-")))
        self.assertTrue(enlazados <= reales)

    def test_la_demo_animada_del_repo_es_xml_liviana_y_trae_todos_los_cuadros(self):
        for idioma, sufijo in self.IDIOMAS:
            with self.subTest(idioma):
                archivo = self.SHOTS / f"demo{sufijo}.svg"
                self.assertLess(archivo.stat().st_size, 1_000_000)
                raiz = self.raiz(archivo)
                self.assertEqual((self.hijo(raiz, "title").text, self.hijo(raiz, "desc").text), demo.ANIMACION_TEXTOS[idioma])
                grupos = [g for g in raiz.findall(self.SVG + "g") if "f" in g.get("class", "").split()]
                self.assertEqual(len(grupos), len(demo.ANIMACION))

    def imagenes_del_readme(self):
        texto = self.README.read_text()
        return re.findall(r"!\[([^\]]*)\]\(([^)]+)\)", texto) + [(a, s) for s, a in re.findall(r'<img src="([^"]+)" alt="([^"]*)"', texto)]

    def test_cada_imagen_del_readme_existe_y_tiene_un_alt_descriptivo_y_unico(self):
        insignia = "[![Tests](../../actions/workflows/tests.yml/badge.svg)](../../actions/workflows/tests.yml)"
        self.assertIn(insignia, self.README.read_text())  # relativa al repo: no lleva el nombre de nadie
        imagenes = [i for i in self.imagenes_del_readme() if not i[1].startswith("../../")]
        self.assertGreaterEqual(len(imagenes), 8)
        self.assertIn("docs/screenshots/demo-en.svg", [ruta for _, ruta in imagenes])
        self.assertEqual(len({alt for alt, _ in imagenes}), len(imagenes))
        for alt, ruta in imagenes:
            with self.subTest(ruta):
                self.assertTrue((REPO / ruta).is_file())
                self.assertGreaterEqual(len(alt.split()), 5, alt)

    def test_el_readme_abre_con_las_palabras_que_se_buscan_y_compara_con_herramientas_parecidas(self):
        lineas = self.README.read_text().splitlines()
        self.assertEqual(lineas[0], "# jAIv")
        primera = next(ln for ln in lineas[1:] if ln.strip())
        for palabra in ("Claude Code", "TUI dashboard", "subagents", "headless workers", "multiple accounts"):
            self.assertIn(palabra, primera)
        similares = self.README.read_text().split("\n## Similar tools\n", 1)[1].split("\n## ", 1)[0]
        for herramienta in ("claude agents", "claudectl", "ccmon"):
            self.assertIn(herramienta, similares)

    def test_el_workflow_corre_la_suite_en_python_3_11_a_3_13_sobre_ubuntu_y_macos(self):
        yml = self.CI.read_text()
        lista = lambda clave: re.findall(r"[\w.-]+", re.search(rf"^\s*{clave}:\s*\[(.*)\]\s*$", yml, re.M)[1])
        self.assertEqual(lista("python-version"), ["3.11", "3.12", "3.13"])
        self.assertEqual(lista("os"), ["ubuntu-latest", "macos-latest"])
        self.assertIn("runs-on: ${{ matrix.os }}", yml)
        self.assertIn("python-version: ${{ matrix.python-version }}", yml)
        self.assertIn("python -m unittest discover -s tests", yml)
        self.assertRegex(yml, r"(?m)^on:\n(?:  .*\n)*?  pull_request:")
        self.assertRegex(yml, r"(?m)^on:\n(?:  .*\n)*?  push:")

    def bloque_tsv(self, marca):
        """Las filas del bloque ```<marca> de la spec, con sus tabuladores."""
        texto = self.SPEC.read_text()
        bloque = re.search(rf"```{marca}\n(.*?)```", texto, re.S)
        self.assertIsNotNone(bloque, marca)
        return bloque[1].splitlines()

    def leidas(self, lineas):
        runs = self.tmp / "runs"
        runs.mkdir(exist_ok=True)
        (runs / "padres.tsv").write_text("\n".join(lineas) + "\n")
        m.RUNS = runs
        self.addCleanup(setattr, m, "RUNS", None)
        return m.filas_registro()

    def test_la_spec_de_padres_tsv_esta_enlazada_y_sus_ejemplos_los_lee_jaiv_tal_cual(self):
        self.assertIn("docs/padres-tsv.md", self.README.read_text())
        self.assertIn("padres-tsv.md", (REPO / "examples/README.md").read_text())
        validas = self.bloque_tsv("tsv")
        self.assertGreaterEqual({len(ln.split("\t")) for ln in validas}, {5, 6})
        filas = self.leidas(validas)
        self.assertEqual([(f[1], f[2], f[3], f[4], f[5]) for f in filas],
                         [tuple((ln.split("\t") + [""])[1:6]) for ln in validas])

    def test_la_spec_de_padres_tsv_dice_que_filas_ignora_jaiv(self):
        ignoradas = self.bloque_tsv("tsv ignored")
        self.assertGreaterEqual(len(ignoradas), 3)
        self.assertEqual(self.leidas(ignoradas), [])


class Amalgama(unittest.TestCase):
    """tools/amalgamar.py: `jaiv` se genera de src/jaiv/ y no se edita a mano."""
    AMALGAMAR = REPO / "tools/amalgamar.py"

    def amalgamador(self):
        spec = importlib.util.spec_from_file_location("amalgamar", self.AMALGAMAR)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod

    def correr(self, raiz, *args):
        return subprocess.run([sys.executable, "-I", str(raiz / "tools/amalgamar.py"), *args],
                              capture_output=True, text=True, cwd=raiz)

    def copia(self):
        raiz = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, raiz)
        shutil.copytree(REPO / "src", raiz / "src")
        (raiz / "tools").mkdir()
        shutil.copy(self.AMALGAMAR, raiz / "tools/amalgamar.py")
        shutil.copy(REPO / "jaiv", raiz / "jaiv")
        return raiz

    def test_la_amalgama_esta_al_dia(self):
        r = self.correr(REPO, "--check")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_check_sale_1_si_jaiv_difiere_de_la_fuente(self):
        raiz = self.copia()
        (raiz / "jaiv").write_text((raiz / "jaiv").read_text() + "# editado a mano\n")
        r = self.correr(raiz, "--check")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)

    def test_sin_argumentos_regenera_jaiv_desde_la_fuente(self):
        raiz = self.copia()
        (raiz / "jaiv").write_text("roto\n")
        r = self.correr(raiz)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual((raiz / "jaiv").read_bytes(), (REPO / "jaiv").read_bytes())
        self.assertEqual((raiz / "jaiv").stat().st_mode, (REPO / "jaiv").stat().st_mode)

    def test_la_amalgama_empieza_con_el_shebang_y_el_docstring(self):
        texto_ = self.amalgamador().amalgamar()
        self.assertTrue(texto_.startswith("#!/usr/bin/env -S python3 -I\n"))
        self.assertTrue(m.__doc__.strip().startswith("jAIv"))
        self.assertEqual(m.TEXTOS["es"]["ayuda"], m.__doc__.strip())

    def test_cada_modulo_de_la_lista_existe_y_ninguno_de_src_queda_fuera(self):
        am = self.amalgamador()
        src = REPO / "src/jaiv"
        self.assertEqual(len(am.MODULOS), len(set(am.MODULOS)))
        for nombre in am.MODULOS:
            self.assertTrue((src / nombre).is_file(), nombre)
        en_disco = {str(p.relative_to(src)) for p in src.rglob("*.py")}
        self.assertEqual(en_disco - set(am.MODULOS), set(), "un módulo de src/jaiv/ no está en MODULOS: no se amalgamaría")

    def test_la_amalgama_no_deja_imports_del_paquete_ni_marcas_de_solo_fuente(self):
        texto_ = self.amalgamador().amalgamar()
        self.assertEqual(re.findall(r"^\s*(?:from jaiv[. ]|import jaiv\b).*$", texto_, re.M), [])
        self.assertNotIn("jaiv:solo-fuente", texto_)
        self.assertNotIn("jaiv:fin", texto_)

    def test_quita_los_bloques_solo_fuente_y_deja_el_resto_tal_cual(self):
        raiz = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, raiz)
        (raiz / "src/jaiv").mkdir(parents=True)
        (raiz / "src/jaiv/a.py").write_text("A = 1\n")
        (raiz / "src/jaiv/b.py").write_text("# jaiv:solo-fuente\nfrom jaiv.a import A\n# jaiv:fin\nB = A + 1\n")
        self.assertEqual(self.amalgamador().amalgamar(raiz, ["a.py", "b.py"]), "A = 1\nB = A + 1\n")

    def test_un_bloque_solo_fuente_sin_cerrar_es_un_error(self):
        raiz = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, raiz)
        (raiz / "src/jaiv").mkdir(parents=True)
        (raiz / "src/jaiv/a.py").write_text("# jaiv:solo-fuente\nfrom jaiv.b import B\nA = B\n")
        with self.assertRaises(SystemExit):
            self.amalgamador().amalgamar(raiz, ["a.py"])

    def test_la_ci_comprueba_la_amalgama_y_git_marca_jaiv_como_generado(self):
        self.assertIn("tools/amalgamar.py --check", (REPO / ".github/workflows/tests.yml").read_text())
        self.assertIn("jaiv linguist-generated=true", (REPO / ".gitattributes").read_text().split("\n"))

    def test_architecture_md_nombra_solo_funciones_y_clases_que_existen(self):
        doc = (REPO / "ARCHITECTURE.md").read_text()
        fuente = (REPO / "jaiv").read_text()
        funciones = set(re.findall(r"`([a-z_][a-z0-9_]*)\(\)`", doc))
        clases = set(re.findall(r"`([A-Z][a-z][A-Za-z]+)`", doc))
        self.assertGreaterEqual(len(funciones), 10)
        self.assertGreaterEqual(len(clases), 5)
        for f in sorted(funciones):
            self.assertRegex(fuente, rf"(?m)^\s*def {f}\(", f)
        for c in sorted(clases):
            self.assertRegex(fuente, rf"(?m)^class {c}\b", c)
        for nombre in re.findall(r"`src/jaiv/([a-z_/]+\.py)`", doc):
            self.assertTrue((REPO / "src/jaiv" / nombre).is_file(), nombre)


if __name__ == "__main__":
    unittest.main()
