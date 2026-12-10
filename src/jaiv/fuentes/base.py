# jaiv:solo-fuente
# el contrato de una fuente de sesiones (Claude Code hoy; después otros proveedores)
from dataclasses import dataclass
from typing import Protocol
# jaiv:fin
@dataclass(frozen=True)
class RefSesion:
    """Una sesión que una fuente encontró, antes de leerla."""
    provider: str            # "anthropic"
    account: str | None      # nombre de la [[cuenta]]; None si la fuente no lo sabe
    session_id: str
    locator: str             # ruta del transcript
    mtime: float


class Fuente(Protocol):
    provider: str

    def disponible(self) -> bool:
        """¿Hay algo que leer? Sin carpeta ni base es False; nunca una excepción."""

    def descubrir(self, desde_ts: float, vivos=()) -> list[RefSesion]:
        """Las sesiones tocadas después de desde_ts y, aunque no, las de `vivos` (ids con un proceso vivo)."""

    def seguidor(self, ref: RefSesion):
        """El estado vivo de una sesión: el contrato que lee Panel."""

    def relaciones(self, refs: list[RefSesion]) -> list:
        """Padre-hijo que el propio proveedor declara."""

    def uso(self, account: str) -> dict | None:
        """Los límites del plan, si la fuente los trae."""
