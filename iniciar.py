import logging
import os
import signal
import threading
import time
from typing import Callable
from urllib.error import URLError
from urllib.request import urlopen

from api.nucleo.config import obtener_configuracion
from api.nucleo.db import cerrar_pools, preparar_base
from pipeline.documentos import cargar_documentos
from pipeline.erp import cargar_erp

logger = logging.getLogger(__name__)
CADA_CUANTO_COPIAR = 15 * 60


def _copiar_erp() -> None:
    try:
        cargar_erp()
    except Exception:
        logger.exception("Falló la copia del ERP. Se conserva la anterior, con su hora.")


def _precalentar_modelo_local() -> None:
    """Pide una respuesta mínima para cargar el modelo local mientras la API ya está lista."""
    configuracion = obtener_configuracion()
    try:
        from api.modelo.chat import _cliente

        _cliente().responses.create(
            model=configuracion.modelo_nombre,
            input="Responde únicamente OK.",
            max_output_tokens=1,
            store=False,
        )
        logger.info("Modelo local precargado en memoria.")
    except Exception:
        logger.warning("No se pudo precargar el modelo local. La API seguirá disponible.")


def _esperar_respuesta(nombre: str, url: str, proceso_vivo: Callable[[], bool], timeout: float = 30) -> None:
    limite = time.monotonic() + timeout
    ultimo_error = "sin respuesta"
    while time.monotonic() < limite:
        if not proceso_vivo():
            raise RuntimeError(f"{nombre} terminó durante el arranque.")
        try:
            with urlopen(url, timeout=0.5) as respuesta:
                if respuesta.status < 500:
                    return
                ultimo_error = f"HTTP {respuesta.status}"
        except (OSError, URLError) as error:
            ultimo_error = str(error)
        time.sleep(0.1)
    raise TimeoutError(f"{nombre} no respondió en {timeout:g} s: {ultimo_error}.")


def main() -> int:
    configuracion = obtener_configuracion()
    configuracion.datos_dir.mkdir(parents=True, exist_ok=True)
    if not os.environ.get("CRM_SQLITE"):
        os.environ["CRM_SQLITE"] = str(configuracion.datos_dir / "crm.sqlite")
    preparar_base()
    print(f"ERP: {cargar_erp()}")
    cargar_documentos()
    import uvicorn

    servidor_crm = uvicorn.Server(
        uvicorn.Config("dynamics_simulado.app:app", host="127.0.0.1", port=configuracion.puerto_crm)
    )
    hilo_crm = threading.Thread(target=servidor_crm.run, name="nova-crm", daemon=True)
    servidor_api = uvicorn.Server(
        uvicorn.Config("api.principal:app", host=configuracion.direccion, port=configuracion.puerto, reload=False)
    )
    hilo_api = threading.Thread(target=servidor_api.run, name="nova-api", daemon=True)
    cierre = threading.Event()
    signal.signal(signal.SIGINT, lambda *_: cierre.set())
    signal.signal(signal.SIGTERM, lambda *_: cierre.set())
    if hasattr(signal, "SIGBREAK"):
        signal.signal(signal.SIGBREAK, lambda *_: cierre.set())
    try:
        hilo_crm.start()
        _esperar_respuesta(
            "CRM",
            f"{configuracion.crm_url.rstrip('/')}/openapi.json",
            lambda: hilo_crm.is_alive() and not servidor_crm.should_exit,
        )
        hilo_api.start()
        _esperar_respuesta(
            "API",
            f"http://127.0.0.1:{configuracion.puerto}/api/salud",
            lambda: hilo_api.is_alive() and not servidor_api.should_exit,
        )
        print("CRM y API listos.")
        if configuracion.modelo_proveedor == "local":
            threading.Thread(target=_precalentar_modelo_local, name="nova-precalentar-modelo", daemon=True).start()
        proxima_copia = time.monotonic() + CADA_CUANTO_COPIAR
        while hilo_api.is_alive() and not cierre.wait(0.2):
            if time.monotonic() >= proxima_copia:
                _copiar_erp()
                proxima_copia = time.monotonic() + CADA_CUANTO_COPIAR
            if not hilo_crm.is_alive():
                raise RuntimeError("El CRM terminó mientras la API seguía activa.")
        if not cierre.is_set():
            raise RuntimeError("La API terminó sin que nadie pidiera cerrar.")
    except KeyboardInterrupt:
        print("Cierre solicitado.")
    finally:
        servidor_api.should_exit = True
        servidor_crm.should_exit = True
        for hilo, servidor in ((hilo_api, servidor_api), (hilo_crm, servidor_crm)):
            if hilo.ident is None:  # el arranque falló antes de encenderlo
                continue
            hilo.join(timeout=10)
            if hilo.is_alive():
                servidor.force_exit = True
                hilo.join(timeout=5)
        cerrar_pools()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
