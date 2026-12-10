# jaiv:solo-fuente
# Memoria: RAM y swap de esta máquina
import re, subprocess, threading, time
from jaiv.textos import t
from jaiv.prs import CLAUDE_ARGS, MEMINFO, MEM_CADA_S, MEM_MIN, MEM_SWAP_MAX, SID_ARGS
# jaiv:fin
class Memoria:
    """RAM de la máquina y de los procesos de Claude, leída en un hilo para no frenar el panel."""
    COMANDOS = {"total": ["sysctl", "-n", "hw.memsize"], "vm": ["vm_stat"],
                "presion": ["sysctl", "-n", "kern.memorystatus_vm_pressure_level"],
                "swap": ["sysctl", "-n", "vm.swapusage"], "ps": ["ps", "-axwwo", "pid=,ppid=,rss=,args="],
                "cola": ["pgrep", "-f", "mem-gate.sh hook"]}

    def __init__(self, conf=None):
        conf = conf or {}
        self.datos, self.ultimo, self.hilo, self.medido = {}, 0.0, None, False
        self.activo, self.hay_cola = conf.get("mem_activo", True), conf.get("hay_cola", True)
        if conf.get("mem_cola"):
            self.COMANDOS = self.COMANDOS | {"cola": conf["mem_cola"]}

    def tick(self):
        if self.activo and time.time() - self.ultimo >= MEM_CADA_S and not (self.hilo and self.hilo.is_alive()):
            self.ultimo = time.time()
            self.hilo = threading.Thread(target=self._medir, daemon=True)
            self.hilo.start()

    def esperar(self, max_s=5):
        self.tick()
        if self.hilo:
            self.hilo.join(max_s)

    def _medir(self):
        salidas = {}
        for k, cmd in self.COMANDOS.items():
            try:
                salidas[k] = subprocess.run(cmd, capture_output=True, text=True, errors="replace", timeout=5).stdout
            except (OSError, subprocess.TimeoutExpired):
                salidas[k] = ""
        self.datos = self._leer(salidas) or self._leer_linux(salidas)
        self.medido = True

    @staticmethod
    def _leer(sal):
        """Salidas de COMANDOS → GB; {} si no se pudo medir."""
        pagina = re.search(r"page size of (\d+)", sal["vm"])
        usado = re.search(r"used = ([\d.]+)M", sal["swap"])
        if not (pagina and usado and sal["total"].strip().isdigit() and sal["presion"].strip().isdigit()):
            return {}
        # misma fórmula que ~/.claude/hooks/mem-gate.sh
        paginas = sum(int(n) for n in re.findall(r"Pages (?:free|inactive|speculative|purgeable):\s+(\d+)", sal["vm"]))
        procesos = Memoria._procesos(sal["ps"])
        return {"total": int(sal["total"]) / 2**30, "disponible": paginas * int(pagina[1]) / 2**30,
                "presion": int(sal["presion"]), "swap": float(usado[1]) / 1024, "procesos": procesos,
                "claude": sum(r for r, _, _ in procesos), "cola": len(sal["cola"].split())}

    @staticmethod
    def _procesos(ps):
        """[(GB, pid, sid)] de cada claude, con lo que lanzó."""
        filas = {}  # pid → (ppid, rss, args)
        for ln in ps.splitlines():
            p = ln.split(None, 3)
            if len(p) == 4:
                filas[int(p[0])] = (int(p[1]), int(p[2]), p[3])
        claudes = {pid: 0 for pid, (_, _, args) in filas.items() if CLAUDE_ARGS.match(args)}
        for pid, (_, rss, _) in filas.items():  # MCP, tests y node cuentan para el claude que los lanzó
            vistos = set()
            while pid in filas and pid not in claudes and pid not in vistos:
                vistos.add(pid)
                pid = filas[pid][0]
            if pid in claudes:
                claudes[pid] += rss
        procesos = []
        for pid, rss in claudes.items():
            sid = SID_ARGS.search(filas[pid][2])
            procesos.append((rss / 1048576, pid, sid[1] if sid else None))
        return sorted(procesos, reverse=True)

    @staticmethod
    def _leer_linux(sal):
        try:
            kb = {k: int(v) for k, v in re.findall(r"^(\w+):\s+(\d+) kB", MEMINFO.read_text(), re.M)}
            total, libre = kb["MemTotal"], kb["MemAvailable"]
        except (OSError, KeyError):
            return {}
        procesos = Memoria._procesos(sal["ps"])
        return {"total": total / 1048576, "disponible": libre / 1048576, "presion": 1,  # sin equivalente al kernel de macOS
                "swap": (kb.get("SwapTotal", 0) - kb.get("SwapFree", 0)) / 1048576, "procesos": procesos,
                "claude": sum(r for r, _, _ in procesos), "cola": len(sal["cola"].split())}

    def eventos(self):
        """Avisos únicos: presión del kernel, swap al límite de mem-gate y poca memoria disponible."""
        d, ev = self.datos, {}
        if not d:
            return ev
        libre = t("mem.ev_libre", x=d["disponible"])
        if d["presion"] >= 4:
            ev["mem:critica"] = t("mem.ev_critica", libre=libre)
        elif d["presion"] >= 2:
            ev["mem:warn"] = t("mem.ev_warn", libre=libre)
        if d["swap"] >= MEM_SWAP_MAX:
            ev["mem:swap"] = t("mem.ev_swap", x=d["swap"])
        if d["disponible"] < MEM_MIN:
            ev["mem:disponible"] = t("mem.ev_disp", libre=libre)
        return ev


