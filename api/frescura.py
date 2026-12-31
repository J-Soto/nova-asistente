from __future__ import annotations

from datetime import datetime, timedelta, timezone

AVISAR = timedelta(minutes=30)
NO_AFIRMAR = timedelta(hours=4)


def frescura(corte: datetime) -> str:
    """Pasados 30 minutos se avisa; pasadas 4 horas ya no se afirma el estado del pedido."""
    edad = datetime.now(timezone.utc) - corte
    return "vencida" if edad > NO_AFIRMAR else "atrasada" if edad > AVISAR else "reciente"
