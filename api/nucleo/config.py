import hashlib
import hmac
import ipaddress
import os
import re
import secrets
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlparse

from api.modelo.proveedores import EXTERNOS

ARCHIVO_ENV = Path(__file__).resolve().parents[2] / ".env"


def _env(nombre: str, predeterminado: str = "") -> str:
    valor = os.getenv(nombre, "").strip()
    return valor or predeterminado


def _es_host_local(url: str) -> bool:
    try:
        host = urlparse(url).hostname
        if host == "localhost":
            return True
        direccion = ipaddress.ip_address(host or "")
        return direccion.is_loopback or direccion.is_private
    except ValueError:
        return False


def _validar_url_local(url: str, nombre: str) -> None:
    partes = urlparse(url)
    if partes.scheme not in {"http", "https"} or not partes.netloc or not _es_host_local(url):
        raise ValueError(f"{nombre} debe usar localhost, una IP loopback o una IP privada literal.")


class Configuracion:
    def __init__(self) -> None:
        if ARCHIVO_ENV.is_file():
            for linea in ARCHIVO_ENV.read_text(encoding="utf-8").splitlines():
                clave, separador, valor = linea.partition("=")
                clave, valor = clave.strip(), re.sub(r"\s+#.*$", "", valor).strip().strip('"').strip("'")
                # Una línea vacía no se copia: el CRM simulado la leería como un valor y no como «por defecto».
                if separador and not clave.startswith("#") and clave and valor and not os.environ.get(clave):
                    os.environ[clave] = valor
        raiz = Path(__file__).resolve().parents[2]
        self.database_url_admin = _env("DATABASE_URL_ADMIN")
        self.datos_dir = Path(_env("NOVA_DATOS", str(raiz / ".datos"))).expanduser().resolve()
        self.clave_sesion = _env("CLAVE_SESION") or secrets.token_urlsafe(32)
        self.clave_nova_app = _env("CLAVE_NOVA_APP") or self._derivar_clave("nova_app")
        self.clave_nova_ingesta = _env("CLAVE_NOVA_INGESTA") or self._derivar_clave("nova_ingesta")
        self.codigo_acceso = _env("CODIGO_ACCESO")
        self.modelo_proveedor = _env("MODELO_PROVEEDOR", "ninguno")
        externo = EXTERNOS.get(self.modelo_proveedor)
        propio = self.modelo_proveedor in {"gemini", "nvidia"}
        self.modelo_url = externo.url if propio else _env("MODELO_URL")
        self.modelo_clave = _env(externo.variable_clave if externo else "MODELO_CLAVE")
        self.modelo_nombre = _env(externo.variable_modelo, externo.modelo) if externo else _env("MODELO_NOMBRE")
        self.modelo_timeout_llamada = float(
            _env(
                "MODELO_TIMEOUT_LLAMADA",
                str(externo.espera_llamada if externo else 60 if self.modelo_proveedor == "local" else 12),
            )
        )
        self.modelo_timeout_turno = float(
            _env(
                "MODELO_TIMEOUT_TURNO",
                str(externo.espera_turno if externo else 90 if self.modelo_proveedor == "local" else 25),
            )
        )
        self.vectores_proveedor = _env("VECTORES_PROVEEDOR", self._vectores_por_defecto())
        self._leer_vectores()
        self.puerto = int(_env("PUERTO", "8100"))
        self.puerto_crm = int(_env("PUERTO_CRM", "8101"))
        self.direccion = _env("DIRECCION", "127.0.0.1")
        self.crm_url = _env("CRM_URL") or f"http://127.0.0.1:{self.puerto_crm}"
        self.crm_clave = _env("CRM_CLAVE", "nova-crm-demo")
        self.limite_turnos_dia = int(_env("LIMITE_TURNOS_DIA", "200"))
        self.limite_turnos_minuto = int(_env("LIMITE_TURNOS_MINUTO", "10"))
        self.residencia = _env("RESIDENCIA", "no_aprobada")
        self._validar()

    def _vectores_por_defecto(self) -> str:
        externo = EXTERNOS.get(self.modelo_proveedor)
        return "ninguno" if externo and externo.vectores is None else self.modelo_proveedor

    def _leer_vectores(self) -> None:
        externo = EXTERNOS.get(self.vectores_proveedor)
        mismo = self.vectores_proveedor == self.modelo_proveedor
        if self.vectores_proveedor == "gemini":
            self.vectores_url = externo.url
            self.vectores_clave = _env(externo.variable_clave)
            self.vectores_nombre = externo.vectores
        else:
            self.vectores_url = _env("VECTORES_URL", self.modelo_url if mismo else "")
            self.vectores_clave = _env("VECTORES_CLAVE", self.modelo_clave if mismo else "")
            self.vectores_nombre = _env("VECTORES_NOMBRE", "text-embedding-3-large")
        self.vectores_dimensiones = int(_env("VECTORES_DIMENSIONES", "1024"))

    @property
    def modelo_externo(self) -> bool:
        return self.modelo_proveedor in EXTERNOS

    @property
    def vectores_externos(self) -> bool:
        return self.vectores_proveedor in EXTERNOS

    @property
    def motivo_sin_ia(self) -> str | None:
        if self.modelo_proveedor == "ninguno":
            return "proveedor_sin_modelo"
        if self.modelo_externo and self.residencia != "aprobada":
            return "residencia_no_aprobada"
        return "clave_ausente" if self.modelo_externo and not self.modelo_clave else None

    @property
    def es_local(self) -> bool:
        return self.direccion in {"127.0.0.1", "localhost"}

    def _validar(self) -> None:
        if self.modelo_proveedor not in {*EXTERNOS, "local", "falso", "ninguno"}:
            raise ValueError("MODELO_PROVEEDOR debe ser gemini, nvidia, openai, local, falso o ninguno.")
        con_vectores = {nombre for nombre, externo in EXTERNOS.items() if externo.vectores}
        if self.vectores_proveedor not in {*con_vectores, "local", "falso", "ninguno"}:
            raise ValueError("VECTORES_PROVEEDOR debe ser gemini, openai, local, falso o ninguno.")
        if self.modelo_proveedor == "local":
            if not self.modelo_url:
                raise ValueError("MODELO_URL es obligatoria para MODELO_PROVEEDOR=local.")
            _validar_url_local(self.modelo_url, "MODELO_URL")
        if self.vectores_proveedor == "local":
            if not self.vectores_url:
                raise ValueError("VECTORES_URL es obligatoria para VECTORES_PROVEEDOR=local.")
            _validar_url_local(self.vectores_url, "VECTORES_URL")
        if not self.es_local and _env("PERMITIR_SIN_PROTECCION") != "1":
            if not self.codigo_acceso or not _env("CLAVE_SESION"):
                raise ValueError("Para publicar la demo define CODIGO_ACCESO y CLAVE_SESION.")
            if len(self.codigo_acceso) < 12:
                raise ValueError("Para publicar la demo, CODIGO_ACCESO debe tener al menos 12 caracteres.")
            if self.modelo_proveedor == "falso":
                raise ValueError("El proveedor falso es solo para pruebas locales.")
        if self.residencia not in {"aprobada", "no_aprobada"}:
            raise ValueError("RESIDENCIA debe ser aprobada o no_aprobada.")

    def _derivar_clave(self, rol: str) -> str:
        material = f"nova:{rol}:v1".encode("utf-8")
        return hmac.new(self.clave_sesion.encode("utf-8"), material, hashlib.sha256).hexdigest()


@lru_cache(maxsize=1)
def obtener_configuracion() -> Configuracion:
    return Configuracion()
