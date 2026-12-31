import re
import unicodedata
from functools import lru_cache
from typing import Any

_VARIANTES = {"a": "aá", "e": "eé", "i": "ií", "o": "oó", "u": "uúü", "n": "nñ"}


@lru_cache(maxsize=512)
def patron(nombre: str) -> re.Pattern[str]:
    base = "".join(c for c in unicodedata.normalize("NFD", nombre) if not unicodedata.combining(c)).casefold()
    piezas = [
        r"\s+" if c.isspace() else f"[{_VARIANTES[c]}]" if c in _VARIANTES else re.escape(c)
        for c in " ".join(base.split())
    ]
    return re.compile(r"(?<!\w)" + "".join(piezas) + r"(?!\w)", re.I)


def restaurar(texto: str, conversacion: dict[str, Any]) -> str:
    """Repone lo que se ocultó a la IA: el CRM y la pantalla necesitan el dato real."""
    for marca, valor in sorted(conversacion.get("ocultos", {}).items(), key=lambda par: -len(par[0])):
        texto = texto.replace(marca, valor)
    activo = next((n for n, i in conversacion["clientes_visibles"] if i == conversacion["id_cliente"]), None)
    return texto.replace("CLIENTE_ACTIVO", activo) if activo else texto
