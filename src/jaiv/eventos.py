# jaiv:solo-fuente
# el modelo de eventos: lo que ocurre en una sesión, sin texto ni argumentos
import hashlib
from dataclasses import dataclass
# jaiv:fin
@dataclass(frozen=True, slots=True)
class Evento:
    """Un hecho de una sesión. Solo trae nombres, contadores, horas y estados: nunca el texto de un mensaje, un argumento
    ni una salida. event_id sale de una clave natural, así que leer dos veces lo mismo da los mismos ids."""
    event_id: str
    ts: float            # epoch del evento según la fuente
    provider: str
    account: str | None
    session_id: str
    event_type: str      # session_start prompt response tool_call tool_result turn_end interrupted api_error compaction waiting_input final_state
    tool: str | None = None      # nombre de la herramienta; nunca sus argumentos
    call_id: str | None = None   # une tool_call con tool_result
    status: str | None = None    # ok | error | denied | interrupted | pending; en final_state, el estado del worker (terminado | pregunta | bloqueado)
    model: str | None = None
    tok_in: int | None = None
    tok_cache_read: int | None = None
    tok_cache_write: int | None = None
    tok_out: int | None = None
    ctx: int | None = None       # contexto usado tras la respuesta
    dur_ms: int | None = None
    category: str | None = None  # edit | read | shell | web | agent | other


@dataclass(frozen=True, slots=True)
class Relacion:
    """El padre de una sesión y de dónde se sabe. origin: native | registry | env | process | agent_view."""
    provider: str
    child_session_id: str
    parent_provider: str
    parent_session_id: str
    origin: str
    confidence: str      # high | medium | low


# de dónde se supo quién es el padre y cuánto se confía: lo declarado (carpeta subagents/, padres.tsv) es seguro; el entorno y la
# vista de agentes, probables; el árbol de procesos, lo último (un claude ancestro no siempre es quien lo lanzó)
CONFIANZA = {"native": "high", "registry": "high", "agent_view": "medium", "env": "medium", "process": "low"}


def id_evento(*partes):
    """sha256 (truncado) de la clave natural de un evento: proveedor, sesión y lo que lo distingue dentro de ella."""
    return hashlib.sha256("|".join(map(str, partes)).encode()).hexdigest()[:32]
