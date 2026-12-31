"""Pruebas de configuración y proveedores locales sin llamadas reales."""

from types import SimpleNamespace

import httpx
import pytest

from api.nucleo.config import Configuracion, obtener_configuracion


def _limpiar_entorno(monkeypatch: pytest.MonkeyPatch) -> None:
    nombres = (
        "DATABASE_URL_ADMIN",
        "NOVA_DATOS",
        "CLAVE_NOVA_APP",
        "CLAVE_NOVA_INGESTA",
        "CLAVE_SESION",
        "CODIGO_ACCESO",
        "MODELO_PROVEEDOR",
        "MODELO_URL",
        "MODELO_CLAVE",
        "MODELO_NOMBRE",
        "MODELO_TIMEOUT_LLAMADA",
        "MODELO_TIMEOUT_TURNO",
        "VECTORES_PROVEEDOR",
        "VECTORES_URL",
        "VECTORES_CLAVE",
        "VECTORES_NOMBRE",
        "VECTORES_DIMENSIONES",
        "PUERTO",
        "PUERTO_CRM",
        "DIRECCION",
        "CRM_URL",
        "CRM_CLAVE",
        "LIMITE_TURNOS_DIA",
        "LIMITE_TURNOS_MINUTO",
        "RESIDENCIA",
        "PERMITIR_SIN_PROTECCION",
        "GEMINI_CLAVE",
        "GEMINI_MODELO",
        "NVIDIA_CLAVE",
        "NVIDIA_MODELO",
    )
    for nombre in nombres:
        monkeypatch.delenv(nombre, raising=False)
    obtener_configuracion.cache_clear()


def test_local_usa_plazos_largos_y_no_exige_residencia(monkeypatch: pytest.MonkeyPatch) -> None:
    _limpiar_entorno(monkeypatch)
    monkeypatch.setenv("MODELO_PROVEEDOR", "local")
    monkeypatch.setenv("MODELO_URL", "http://127.0.0.1:19001/v1")
    monkeypatch.setenv("RESIDENCIA", "no_aprobada")
    cfg = Configuracion()
    assert (cfg.modelo_timeout_llamada, cfg.modelo_timeout_turno) == (60, 90)
    assert cfg.modelo_clave == ""
    assert cfg.residencia == "no_aprobada"


@pytest.mark.parametrize("url", ["", "https://api.example.com/v1", "http://8.8.8.8/v1"])
def test_local_rechaza_url_ausente_o_externa(monkeypatch: pytest.MonkeyPatch, url: str) -> None:
    _limpiar_entorno(monkeypatch)
    monkeypatch.setenv("MODELO_PROVEEDOR", "local")
    monkeypatch.setenv("MODELO_URL", url)
    with pytest.raises(ValueError, match="MODELO_URL"):
        Configuracion()


def test_variables_vacias_usan_predeterminados_y_vectores_heredan_modelo(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _limpiar_entorno(monkeypatch)
    monkeypatch.setenv("MODELO_PROVEEDOR", "local")
    monkeypatch.setenv("MODELO_URL", "http://localhost:19002/v1")
    monkeypatch.setenv("MODELO_CLAVE", "clave-local")
    monkeypatch.setenv("VECTORES_PROVEEDOR", "")
    monkeypatch.setenv("VECTORES_URL", "")
    monkeypatch.setenv("VECTORES_CLAVE", "")
    monkeypatch.setenv("VECTORES_DIMENSIONES", "")
    monkeypatch.setenv("MODELO_TIMEOUT_LLAMADA", "")
    cfg = Configuracion()
    assert cfg.vectores_proveedor == "local"
    assert cfg.vectores_url == cfg.modelo_url
    assert cfg.vectores_clave == cfg.modelo_clave
    assert cfg.vectores_dimensiones == 1024
    assert cfg.modelo_timeout_llamada == 60


def test_timeout_estandar_y_override(monkeypatch: pytest.MonkeyPatch) -> None:
    _limpiar_entorno(monkeypatch)
    cfg = Configuracion()
    assert (cfg.modelo_timeout_llamada, cfg.modelo_timeout_turno) == (12, 25)
    monkeypatch.setenv("MODELO_TIMEOUT_LLAMADA", "4.5")
    monkeypatch.setenv("MODELO_TIMEOUT_TURNO", "8")
    cfg = Configuracion()
    assert (cfg.modelo_timeout_llamada, cfg.modelo_timeout_turno) == (4.5, 8)


def test_vectores_local_exige_url_local(monkeypatch: pytest.MonkeyPatch) -> None:
    _limpiar_entorno(monkeypatch)
    monkeypatch.setenv("MODELO_PROVEEDOR", "falso")
    monkeypatch.setenv("VECTORES_PROVEEDOR", "local")
    monkeypatch.setenv("VECTORES_URL", "https://api.example.com/v1")
    with pytest.raises(ValueError, match="VECTORES_URL"):
        Configuracion()


def test_vectores_local_no_envia_dimensions_y_valida_tamano(monkeypatch: pytest.MonkeyPatch) -> None:
    _limpiar_entorno(monkeypatch)
    monkeypatch.setenv("MODELO_PROVEEDOR", "falso")
    monkeypatch.setenv("VECTORES_PROVEEDOR", "local")
    monkeypatch.setenv("VECTORES_URL", "http://127.0.0.1:19003/v1")
    monkeypatch.setenv("VECTORES_DIMENSIONES", "4")
    llamadas: list[dict[str, object]] = []

    class Cliente:
        def __init__(self, **kwargs: object) -> None:
            llamadas.append(kwargs)
            self.embeddings = self

        def create(self, **kwargs: object) -> object:
            llamadas.append(kwargs)
            return SimpleNamespace(data=[SimpleNamespace(embedding=[0.1, 0.2, 0.3])])

    monkeypatch.setattr("api.modelo.vectores.OpenAI", Cliente)
    from api.modelo.vectores import vectorizar

    with pytest.raises(ValueError, match="3 dimensiones.*4"):
        vectorizar(["texto"])
    assert llamadas[0]["api_key"] == "local"
    assert "dimensions" not in llamadas[1]


def test_vector_externo_exige_residencia_aprobada_para_pregunta(monkeypatch: pytest.MonkeyPatch) -> None:
    _limpiar_entorno(monkeypatch)
    monkeypatch.setenv("MODELO_PROVEEDOR", "falso")
    monkeypatch.setenv("VECTORES_PROVEEDOR", "openai")
    monkeypatch.setenv("RESIDENCIA", "no_aprobada")
    from api.modelo.vectores import vectorizar

    with pytest.raises(ValueError, match="RESIDENCIA=aprobada"):
        vectorizar(["texto"], es_pregunta=True)


@pytest.mark.parametrize(
    ("proveedor", "esperado"), [("local", True), ("falso", True), ("ninguno", True), ("openai", False)]
)
def test_busqueda_solo_bloquea_vectores_externos_sin_residencia(
    monkeypatch: pytest.MonkeyPatch,
    proveedor: str,
    esperado: bool,
) -> None:
    _limpiar_entorno(monkeypatch)
    monkeypatch.setenv("MODELO_PROVEEDOR", "falso")
    monkeypatch.setenv("VECTORES_PROVEEDOR", proveedor)
    if proveedor == "local":
        monkeypatch.setenv("VECTORES_URL", "http://127.0.0.1:19004/v1")
    from api.asistente import herramientas

    capturado: list[bool] = []
    monkeypatch.setattr(herramientas, "buscar", lambda *args, **kwargs: capturado.append(kwargs["con_vector"]) or [])
    herramientas._buscar_documentos(None, {"consulta": "consulta"}, {"clientes_visibles": []}, "no_aprobada", False)
    assert capturado == [esperado]


def test_ninguno_no_impide_busqueda_por_palabras(monkeypatch: pytest.MonkeyPatch) -> None:
    _limpiar_entorno(monkeypatch)
    monkeypatch.setenv("MODELO_PROVEEDOR", "falso")
    monkeypatch.setenv("VECTORES_PROVEEDOR", "ninguno")
    from api.modelo.vectores import vectorizar

    assert vectorizar(["consulta"]) == [None]


def test_cambiar_de_proveedor_es_cambiar_una_variable(monkeypatch: pytest.MonkeyPatch) -> None:
    _limpiar_entorno(monkeypatch)
    for nombre, valor in {
        "MODELO_URL": "http://127.0.0.1:18084/v1",
        "MODELO_NOMBRE": "local",
        "GEMINI_CLAVE": " clave-g ",
        "NVIDIA_CLAVE": "clave-n",
        "VECTORES_PROVEEDOR": "ninguno",
    }.items():
        monkeypatch.setenv(nombre, valor)
    monkeypatch.setenv("MODELO_PROVEEDOR", "gemini")
    gemini = Configuracion()
    monkeypatch.setenv("MODELO_PROVEEDOR", "nvidia")
    nvidia = Configuracion()
    assert (gemini.modelo_nombre, gemini.modelo_clave) == ("gemini-3.5-flash-lite", "clave-g")
    assert (nvidia.modelo_nombre, nvidia.modelo_clave) == ("z-ai/glm-5.3-flash", "clave-n")
    assert "googleapis.com" in gemini.modelo_url and "nvidia.com" in nvidia.modelo_url
    assert gemini.modelo_externo and nvidia.modelo_externo


def test_vectores_de_gemini_distinguen_pregunta_y_documento() -> None:
    from api.modelo.vectores import _con_prefijo

    assert _con_prefijo(["caja rota"], True) == ["task: question answering | query: caja rota"]
    assert _con_prefijo(["Embalaje"], False) == ["title: none | text: Embalaje"]


def test_sin_clave_no_se_envia_la_de_otro_proveedor(monkeypatch: pytest.MonkeyPatch) -> None:
    from openai import OpenAIError

    from api.modelo import vectores

    _limpiar_entorno(monkeypatch)
    monkeypatch.setenv("OPENAI_API_KEY", "clave-ajena")
    monkeypatch.setenv("MODELO_PROVEEDOR", "gemini")
    monkeypatch.setenv("RESIDENCIA", "aprobada")
    monkeypatch.setattr(vectores, "OpenAI", lambda **_: pytest.fail("se preparó un envío sin clave propia"))
    with pytest.raises(OpenAIError, match="gemini"):
        vectores.vectorizar(["documento"])


def test_el_archivo_de_ejemplo_sin_cambios_deja_los_valores_por_defecto(monkeypatch: pytest.MonkeyPatch) -> None:
    from pathlib import Path

    from api.nucleo import config

    ejemplo = Path(__file__).resolve().parents[1] / ".env.example"
    entorno: dict[str, str] = {}  # aparte del real, para que un fallo no imprima claves del equipo
    monkeypatch.setattr(config, "ARCHIVO_ENV", ejemplo)
    monkeypatch.setattr(config, "os", SimpleNamespace(environ=entorno, getenv=entorno.get))
    cfg = Configuracion()
    assert (cfg.modelo_proveedor, cfg.modelo_nombre, cfg.modelo_clave) == ("gemini", "gemini-3.5-flash-lite", "")
    assert cfg.crm_clave == "nova-crm-demo"
    vacias_o_comentarios = [n for n in entorno if n.startswith("#") or n in {"CRM_CLAVE", "CRM_SQLITE", "GEMINI_CLAVE"}]
    assert vacias_o_comentarios == []


@pytest.mark.parametrize(
    ("cuota", "momentaneo"),
    [
        ("GenerateRequestsPerDayPerProjectPerModel-FreeTier", False),
        ("GenerateRequestsPerMinutePerProjectPerModel-FreeTier", True),
    ],
)
def test_el_cupo_diario_agotado_no_se_reintenta(cuota: str, momentaneo: bool) -> None:
    from openai import RateLimitError

    from api.modelo.chat import _es_momentaneo

    respuesta = httpx.Response(
        429, json=[{"error": {"details": [{"quotaId": cuota}]}}], request=httpx.Request("POST", "http://modelo")
    )
    assert _es_momentaneo(RateLimitError("Error code: 429", response=respuesta, body=None)) is momentaneo
