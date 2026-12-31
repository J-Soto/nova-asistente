"""Base PostgreSQL local compartida por las pruebas de la demo."""

import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pixeltable_pgserver import PostgresServer

from api.nucleo import config

# Las pruebas no dependen del .env de quien las ejecuta.
config.ARCHIVO_ENV = Path("sin-archivo-env")


@pytest.fixture(scope="session")
def base_de_prueba(tmp_path_factory: pytest.TempPathFactory) -> dict[str, object]:
    app = Path(__file__).resolve().parents[1]
    servidor = PostgresServer(tmp_path_factory.mktemp("nova-postgres") / "pg", cleanup_mode="delete")
    servidor.start()
    os.environ["DATABASE_URL_ADMIN"] = servidor.get_uri(database="postgres")
    os.environ["MODELO_PROVEEDOR"] = "falso"
    os.environ["NOVA_DATOS"] = str(tmp_path_factory.mktemp("nova-datos"))
    # Todas comparten la base: sin esto, el orden en que corren decidiría quién agota el límite por minuto.
    os.environ["LIMITE_TURNOS_MINUTO"] = os.environ["LIMITE_TURNOS_DIA"] = "10000"
    from api.nucleo.config import obtener_configuracion
    from api.nucleo.db import cerrar_pools, preparar_base
    from pipeline.erp import cargar_erp

    obtener_configuracion.cache_clear()
    cerrar_pools()
    preparar_base()
    lote = cargar_erp()
    yield {"servidor": servidor, "lote": lote, "app": app}
    cerrar_pools()
    servidor.stop()
    os.environ.pop("DATABASE_URL_ADMIN", None)
    os.environ.pop("NOVA_DATOS", None)
    os.environ.pop("LIMITE_TURNOS_MINUTO", None)
    os.environ.pop("LIMITE_TURNOS_DIA", None)


@pytest.fixture(autouse=True)
def configuracion_intacta():
    """Cada prueba deja la configuración como la encontró, aunque la cambie directamente."""
    from api.nucleo.config import obtener_configuracion

    guardada = dict(vars(obtener_configuracion()))
    yield
    vars(obtener_configuracion()).update(guardada)


@pytest.fixture
def cliente_http(base_de_prueba: dict[str, object]):
    from api.nucleo.identidad import emitir_token
    from api.principal import app

    def crear(id_actor: str) -> TestClient:
        token = emitir_token(id_actor)
        return TestClient(app, headers={"Authorization": f"Bearer {token}"})

    return crear
