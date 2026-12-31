from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pymupdf as fitz
from PIL import Image

from api.modelo.vectores import modelo_de_vectores, vectorizar_si_disponible
from api.nucleo.config import obtener_configuracion
from pipeline.contratos import extraer as extraer_clausulas
from pipeline.contratos import huella as huella_archivo
from pipeline.ocr import LineaOCR, leer

RAIZ = Path(__file__).resolve().parents[1]
CARPETA = RAIZ / "datos" / "documentos"
_NUMERADA = re.compile(r"^\s*((?:\d+\.)*\d+\.?)\s+(.+?)\s*$")
_RANGO = re.compile(r"(?<!\d)(\d{1,3})\s*°?\s*c?\s*(?:a|[-–])\s*(\d{1,3})\s*°?\s*c?", re.I)
_CODIGO_VERSION_FECHA = re.compile(r"^(?:código|versión|fecha)\b", re.I)
_PIE_DOCUMENTO = re.compile(r"^.+\s·\s[A-Z]{2,}(?:-[A-Z0-9]+)+\s·\sDocumento sintético$", re.I)
_NUMERO_PAGINA = re.compile(r"^página\s+\d+(?:\s+de\s+\d+)?$", re.I)


@dataclass(frozen=True)
class Pagina:
    numero: int
    metodo: str
    texto: str
    confianza: float
    tabla: list[list[str]] = field(default_factory=list)
    lineas: list[LineaOCR] = field(default_factory=list)
    detalle: dict[str, Any] = field(default_factory=dict)
    png: bytes = b""


@dataclass(frozen=True)
class Fragmento:
    pagina: int
    seccion: str
    tema: str
    texto: str
    parametros: dict[str, Any]


@dataclass(frozen=True)
class Extraccion:
    paginas: list[Pagina]
    fragmentos: list[Fragmento]


def _sha(datos: bytes) -> str:
    return hashlib.sha256(datos).hexdigest()


def _ruta_registro(ruta: Path) -> str:
    try:
        return str(ruta.resolve().relative_to(RAIZ.resolve()))
    except ValueError:
        return str(ruta.resolve())


def _normalizar_simbolos(texto: str) -> tuple[str, list[dict[str, str]]]:
    cambios: list[dict[str, str]] = []

    def sustituir(match: re.Match[str]) -> str:
        antes = match.group(0)
        despues = re.sub(r"(?:º|°|℃|(?<=\d)[oO](?=\s*[cC]))", "°", antes)
        if despues != antes:
            cambios.append({"antes": antes, "despues": despues})
        return despues

    normalizado = re.sub(r"\d\s*(?:º\s*[cC]?|°\s*[cC]?|℃|[oO]\s*[cC])", sustituir, texto)
    return normalizado, cambios


def _linea_texto(linea: dict[str, Any]) -> tuple[str, float, bool, float]:
    spans = linea.get("spans", [])
    texto = "".join(str(span.get("text", "")) for span in spans).strip()
    tamanos = [float(span.get("size", 0)) for span in spans]
    negrita = any(int(span.get("flags", 0)) & 16 for span in spans)
    return texto, max(tamanos, default=0.0), negrita, float(linea.get("bbox", [0, 0, 0, 0])[1])


def _es_encabezado(texto: str, tamano: float, negrita: bool, cuerpo: float) -> bool:
    if not texto:
        return False
    numerada = _NUMERADA.match(texto)
    return bool(numerada or (negrita and (tamano >= cuerpo + 0.4 or len(texto) <= 100)))


def _tabla_pdf(pagina: fitz.Page) -> list[list[str]]:
    try:
        tablas = pagina.find_tables().tables
    except (AttributeError, RuntimeError, ValueError):
        return []
    for tabla in tablas:
        filas = [[str(celda or "").strip() for celda in fila] for fila in tabla.extract()]
        if any(any(celda for celda in fila) for fila in filas):
            return filas
    return []


def _paginas_pdf(ruta: Path, titulo: str | None = None) -> list[Pagina]:
    salida: list[Pagina] = []
    with fitz.open(ruta) as archivo:
        for numero, pagina in enumerate(archivo, 1):
            texto = pagina.get_text("text").strip()
            pix = pagina.get_pixmap(matrix=fitz.Matrix(2, 2), alpha=False)
            if len(texto) > 40:
                salida.append(Pagina(numero, "texto", texto, 1.0, _tabla_pdf(pagina), png=pix.tobytes("png")))
                continue
            import io

            resultado = leer(Image.open(io.BytesIO(pix.tobytes("png"))))
            texto_ocr, cambios_locales = _normalizar_simbolos(resultado.texto)
            lineas_ocr = [linea for linea in resultado.lineas if not _es_paratexto(linea.texto, titulo)]
            texto_ocr = "\n".join(linea for linea in texto_ocr.splitlines() if not _es_paratexto(linea, titulo))
            cambios = list(resultado.detalle.get("normalizaciones", [])) + cambios_locales
            salida.append(
                Pagina(
                    numero,
                    "ocr",
                    texto_ocr,
                    resultado.confianza,
                    resultado.tabla,
                    lineas_ocr,
                    {**resultado.detalle, "normalizaciones": cambios},
                    pix.tobytes("png"),
                )
            )
    return salida


_TEMAS = (
    ("devolucion", ("devolu",)),
    ("garantia", ("garant",)),
    ("embalaje", ("embalaje", "empaque")),
    ("conservacion", ("conservaci", "temperatura", "congel", "refriger")),
)


def _tema(encabezado: str, cuerpo: str, tema_base: str | None = None) -> tuple[str, dict[str, Any]]:
    """El encabezado manda: «7.2 Devoluciones» trata de devoluciones aunque mencione productos refrigerados."""

    def primero(texto: str) -> str | None:
        return next((tema for tema, raices in _TEMAS if any(raiz in texto.casefold() for raiz in raices)), None)

    tema = primero(encabezado) or tema_base or primero(cuerpo) or "otro"
    parametros: dict[str, Any] = {"tema": tema}
    if tema in {"devolucion", "garantia", "embalaje"}:
        plazo = re.search(r"\b(\d+)\s*(d[ií]as|meses)\b", cuerpo.casefold())
        if plazo:
            parametros.update(plazo=int(plazo.group(1)), unidad="meses" if plazo.group(2) == "meses" else "dias")
        if re.search(r"desde la recepci[oó]n", cuerpo, re.I):
            parametros["desde"] = "recepcion"
    return tema, parametros


def _es_paratexto(texto: str, titulo: str | None = None) -> bool:
    linea = " ".join(texto.split())
    return (
        not linea
        or (titulo is not None and linea.casefold() == titulo.casefold())
        or linea.casefold() in {"nova industrial", "documento sintético"}
        or bool(_CODIGO_VERSION_FECHA.match(linea))
        or bool(_PIE_DOCUMENTO.match(linea))
        or bool(_NUMERO_PAGINA.match(linea))
    )


def _secciones_pdf(pagina: fitz.Page, titulo: str | None = None) -> list[tuple[str, str]]:
    datos = pagina.get_text("dict")
    lineas: list[tuple[str, float, bool, float]] = []
    for bloque in datos.get("blocks", []):
        for linea in bloque.get("lines", []):
            elemento = _linea_texto(linea)
            if elemento[0] and not _es_paratexto(elemento[0], titulo):
                lineas.append(elemento)
    tamanos_cuerpo = [tam for texto, tam, negrita, _ in lineas if texto and not negrita]
    cuerpo = sorted(tamanos_cuerpo)[len(tamanos_cuerpo) // 2] if tamanos_cuerpo else 0
    cortes = [
        (i, texto, _NUMERADA.match(texto))
        for i, (texto, tam, negrita, _) in enumerate(lineas)
        if _es_encabezado(texto, tam, negrita, cuerpo)
    ]
    cortes = [
        (i, texto, match)
        for i, texto, match in cortes
        if not (i == 0 and (len(texto) > 100 or (not match and lineas[i][1] >= cuerpo + 4)))
    ]
    if not cortes:
        return [("Contenido", " ".join(texto for texto, *_ in lineas))]
    salida = []
    for indice, (inicio, encabezado, match) in enumerate(cortes):
        fin = cortes[indice + 1][0] if indice + 1 < len(cortes) else len(lineas)
        nombre = f"{match.group(1)} {match.group(2)}" if match else encabezado
        inicio_cuerpo = inicio + 1
        cuerpo_txt = " ".join(lineas[i][0] for i in range(inicio_cuerpo, fin))
        if cuerpo_txt:
            salida.append((nombre.strip(), cuerpo_txt.strip()))
    return salida


def _secciones_ocr(pagina: Pagina, titulo: str | None = None) -> list[tuple[str, str]]:
    lineas = sorted(
        (linea for linea in pagina.lineas if not _es_paratexto(linea.texto, titulo)),
        key=lambda linea: (linea.y, linea.x),
    )
    margen = max((linea.x + linea.ancho for linea in lineas), default=1) * 0.16
    cortes: list[tuple[int, str]] = []
    for indice, linea in enumerate(lineas):
        texto = linea.texto.strip()
        numerada = _NUMERADA.match(texto)
        anterior = lineas[indice - 1] if indice else None
        salto = anterior is None or linea.y - (anterior.y + anterior.alto) > max(16, linea.alto * 0.9)
        posicion = linea.x <= margen and linea.y > 180
        if numerada or (posicion and salto and 2 <= len(texto) <= 90):
            cortes.append((indice, texto))
    salida = []
    for posicion, (inicio, encabezado) in enumerate(cortes):
        fin = cortes[posicion + 1][0] if posicion + 1 < len(cortes) else len(lineas)
        cuerpo = " ".join(linea.texto.strip() for linea in lineas[inicio + 1 : fin] if linea.texto.strip())
        if cuerpo:
            salida.append((encabezado, cuerpo))
    return salida or ([("Contenido", pagina.texto)] if pagina.texto else [])


def _tema_principal(meta: dict[str, Any]) -> str | None:
    titulo = str(meta.get("titulo", "")).casefold()
    if meta.get("tipo") != "politica":
        return None
    return "devolucion" if "devolu" in titulo else "garantia" if "garant" in titulo else None


def _es_la_tabla(texto: str, celdas: list[str]) -> bool:
    """Un párrafo que solo menciona un dato de la tabla se conserva; la tabla repetida como texto, no."""
    resto = texto
    for celda in sorted(celdas, key=len, reverse=True):
        resto = resto.replace(celda, " ")
    return len(resto.split()) < 0.4 * len(texto.split())


def _fragmentos_pagina(
    pagina: Pagina, pagina_pdf: fitz.Page, titulo: str, tipo: str, codigo: str, tema_principal: str | None
) -> list[Fragmento]:
    secciones = _secciones_pdf(pagina_pdf, titulo) if pagina.metodo == "texto" else []
    if pagina.tabla:
        etiqueta = next(
            (
                linea.strip()
                for linea in pagina.texto.splitlines()
                if re.search(r"tabla|condiciones|característica|especificación", linea, re.I)
            ),
            "Tabla",
        )
        tabla_txt = "\n".join(" | ".join(celda for celda in fila if celda) for fila in pagina.tabla)
        celdas = [celda for fila in pagina.tabla for celda in fila if celda]
        secciones = [(seccion, texto) for seccion, texto in secciones if not _es_la_tabla(texto, celdas)]
        if pagina.metodo == "ocr":
            tabla_txt = f"{pagina.texto}\n{tabla_txt}".strip()
        secciones.append((etiqueta, tabla_txt))
    elif pagina.metodo == "ocr":
        secciones = _secciones_ocr(pagina, titulo)
    prefijo = f"{titulo} · {codigo}"
    salida = []
    for seccion, cuerpo in secciones:
        tema, parametros = _tema(seccion, cuerpo, tema_principal if tipo == "politica" else None)
        if pagina.metodo == "ocr":
            parametros["revisar"] = any(
                linea.confianza < 0.85 and re.search(r"\d|°|\b(?:ml|días|meses)\b", linea.texto, re.I)
                for linea in pagina.lineas
            )
        salida.append(Fragmento(pagina.numero, seccion, tema, f"{prefijo} · {seccion}\n{cuerpo}", parametros))
    return salida


def extraer(ruta_pdf: Path, meta: dict[str, Any]) -> Extraccion:
    ruta = Path(ruta_pdf)
    titulo = str(meta.get("titulo", "Documento"))
    paginas = _paginas_pdf(ruta, titulo)
    fragmentos: list[Fragmento] = []
    with fitz.open(ruta) as archivo:
        for pagina in paginas:
            tipo = str(meta.get("tipo", ""))
            codigo = str(meta.get("sku") if tipo == "ficha" and meta.get("sku") else meta.get("id", "documento"))
            fragmentos.extend(
                _fragmentos_pagina(pagina, archivo[pagina.numero - 1], titulo, tipo, codigo, _tema_principal(meta))
            )
    return Extraccion(paginas, fragmentos)


def validar(extraccion: Extraccion, cadena_frio: bool) -> list[str]:
    if not cadena_frio:
        return []
    motivos = []
    filas = [fila for pagina in extraccion.paginas for fila in pagina.tabla]
    temperaturas = [" ".join(fila) for fila in filas if re.search(r"temperatura.*almacenamiento", " ".join(fila), re.I)]
    rangos = [_RANGO.search(fila) for fila in temperaturas]
    if not any(rango and int(rango[1]) < int(rango[2]) for rango in rangos):
        motivos.append("No se encontró un rango de temperatura de almacenamiento con dos valores en orden.")
    return motivos


def _leer_manifiesto() -> list[dict[str, Any]]:
    ruta = CARPETA / "manifiesto.json"
    if not ruta.is_file():
        raise FileNotFoundError(f"No existe el manifiesto de documentos: {ruta}")
    manifiesto = json.loads(ruta.read_text(encoding="utf-8"))
    return manifiesto["documentos"] if isinstance(manifiesto, dict) else manifiesto


def _nombre_imagen(id_version: str, numero: int) -> str:
    return f"{id_version}-p{numero}.png"


def _guardar_imagenes(id_version: str, paginas: list[Pagina]) -> None:
    carpeta = obtener_configuracion().datos_dir / "imagenes"
    carpeta.mkdir(parents=True, exist_ok=True)
    for pagina in paginas:
        ruta = carpeta / _nombre_imagen(id_version, pagina.numero)
        if not ruta.is_file():
            ruta.write_bytes(pagina.png)


def completar_vectores(con: Any) -> int:
    cfg, modelo = obtener_configuracion(), modelo_de_vectores()
    if modelo is None or (cfg.vectores_externos and cfg.residencia != "aprobada"):
        return 0
    filas = con.execute(
        "SELECT id_fragmento,texto FROM fragmento WHERE embedding IS NULL "
        "OR embedding_modelo IS DISTINCT FROM %s ORDER BY id_fragmento",
        (modelo,),
    ).fetchall()
    hechos = 0
    for inicio in range(0, len(filas), 32):
        lote = filas[inicio : inicio + 32]
        vectores = vectorizar_si_disponible([fila["texto"] for fila in lote])
        if vectores is None:
            break
        for fila, vector in zip(lote, vectores, strict=True):
            literal = "[" + ",".join(f"{x:.8f}" for x in vector) + "]"
            con.execute(
                "UPDATE fragmento SET embedding=%s::vector, embedding_modelo=%s WHERE id_fragmento=%s",
                (literal, modelo, fila["id_fragmento"]),
            )
        hechos += len(lote)
    return hechos


def _registrar_documento(con: Any, meta: dict[str, Any]) -> None:
    """La audiencia se aplica siempre, aunque el archivo no haya cambiado."""
    con.execute(
        "INSERT INTO documento(id_documento,tipo,titulo,sku,audiencia) VALUES(%s,%s,%s,%s,%s) "
        "ON CONFLICT(id_documento) DO UPDATE SET titulo=EXCLUDED.titulo,sku=EXCLUDED.sku,audiencia=EXCLUDED.audiencia",
        (str(meta["id"]), meta["tipo"], meta["titulo"], meta.get("sku"), meta.get("audiencia", "agentes")),
    )


def _publicar(
    con: Any, meta: dict[str, Any], ruta_pdf: Path, ruta_original: Path, extraccion: Extraccion
) -> dict[str, Any]:
    doc_id = str(meta["id"])
    sha = _sha(ruta_original.read_bytes())
    sha_pdf = _sha(ruta_pdf.read_bytes())
    actual = con.execute(
        "SELECT id_version,huella,proceso->>'pdf' AS pdf FROM documento_version WHERE id_documento=%s AND version=%s",
        (doc_id, int(meta.get("version", 1))),
    ).fetchone()
    if actual and (actual["huella"], actual["pdf"]) == (sha, sha_pdf):
        _guardar_imagenes(actual["id_version"], extraccion.paginas)
        _registrar_documento(con, meta)
        con.execute(
            "UPDATE documento_version SET vigente=false WHERE id_documento=%s AND id_version<>%s",
            (doc_id, actual["id_version"]),
        )
        con.execute("UPDATE documento_version SET vigente=true WHERE id_version=%s", (actual["id_version"],))
        return {"id_documento": doc_id, "estado": "sin_cambios", "huella": sha}
    _registrar_documento(con, meta)
    version = int(meta.get("version", 1))
    id_version = (
        f"{doc_id}-v{version}-{_sha((sha + sha_pdf).encode())[:12]}"  # si cambia el PDF, cambian también sus imágenes
    )
    con.execute("UPDATE documento_version SET vigente=false WHERE id_documento=%s", (doc_id,))
    if actual:
        anterior = actual["id_version"]
        con.execute("DELETE FROM documento_version WHERE id_version=%s", (anterior,))
    con.execute(
        "INSERT INTO documento_version(id_version,id_documento,version,huella,vigente,archivo_original,archivo_pdf,paginas,proceso) "
        "VALUES(%s,%s,%s,%s,true,%s,%s,%s,%s)",
        (
            id_version,
            doc_id,
            version,
            sha,
            _ruta_registro(ruta_original),
            _ruta_registro(ruta_pdf),
            len(extraccion.paginas),
            json.dumps({"etapas": ["original", "paginas", "extraccion", "fragmentos", "publicacion"], "pdf": sha_pdf}),
        ),
    )
    _guardar_imagenes(id_version, extraccion.paginas)
    for pagina in extraccion.paginas:
        detalles = {
            **pagina.detalle,
            "dudas": [
                {"texto": linea.texto, "confianza": linea.confianza}
                for linea in pagina.lineas
                if linea.confianza < 0.85 and re.search(r"\d|°|\b(?:ml|días|meses)\b", linea.texto, re.I)
            ],
        }
        con.execute(
            "INSERT INTO pagina(id_version,numero,imagen,metodo,confianza,texto,detalle) VALUES(%s,%s,%s,%s,%s,%s,%s)",
            (
                id_version,
                pagina.numero,
                _nombre_imagen(id_version, pagina.numero),
                pagina.metodo,
                pagina.confianza,
                pagina.texto,
                json.dumps(detalles, ensure_ascii=False),
            ),
        )
    for numero, fragmento in enumerate(extraccion.fragmentos, 1):
        fragment_id = f"{id_version}-p{fragmento.pagina}-f{numero}"
        con.execute(
            "INSERT INTO fragmento(id_fragmento,id_version,id_documento,pagina,seccion,tema,texto,parametros) "
            "VALUES(%s,%s,%s,%s,%s,%s,%s,%s)",
            (
                fragment_id,
                id_version,
                doc_id,
                fragmento.pagina,
                fragmento.seccion,
                fragmento.tema,
                fragmento.texto,
                json.dumps(fragmento.parametros, ensure_ascii=False),
            ),
        )
    return {"id_documento": doc_id, "estado": "publicado", "huella": sha, "paginas": len(extraccion.paginas)}


def _sin_cambios(con: Any, meta: dict[str, Any], ruta_original: Path, ruta_pdf: Path) -> dict[str, Any] | None:
    """Mismo archivo y con sus imágenes: no se repite el OCR."""
    sha = _sha(ruta_original.read_bytes())
    fila = con.execute(
        "SELECT id_version,paginas FROM documento_version WHERE id_documento=%s AND version=%s AND huella=%s "
        "AND proceso->>'pdf'=%s AND vigente",
        (meta["id"], int(meta.get("version", 1)), sha, _sha(ruta_pdf.read_bytes())),
    ).fetchone()
    if fila is None:
        return None
    _registrar_documento(con, meta)
    carpeta = obtener_configuracion().datos_dir / "imagenes"
    if not all((carpeta / _nombre_imagen(fila["id_version"], n)).is_file() for n in range(1, fila["paginas"] + 1)):
        return None
    return {"id_documento": meta["id"], "estado": "sin_cambios", "huella": sha}


def procesar_documento(con: Any, id_documento: str) -> dict[str, Any]:
    meta = next((item for item in _leer_manifiesto() if item["id"] == id_documento), None)
    if meta is None or meta["tipo"] == "contrato":
        raise ValueError("Documento no disponible para esta etapa")
    ruta_pdf = CARPETA / meta["pdf"]
    ruta_original = CARPETA / meta.get("original", meta["pdf"])
    igual = _sin_cambios(con, meta, ruta_original, ruta_pdf)
    if igual:
        return igual
    extraccion = extraer(ruta_pdf, meta)
    motivos = validar(extraccion, bool(meta.get("cadena_frio")))
    if motivos:
        raise ValueError(" ".join(motivos))
    resultado = _publicar(con, meta, ruta_pdf, ruta_original, extraccion)
    completar_vectores(con)
    return resultado


def procesar_contrato(con: Any, meta: dict[str, Any], ruta_pdf: Path) -> dict[str, Any]:
    huella = huella_archivo(ruta_pdf)
    fila = con.execute(
        "SELECT huella,id_cliente,vigente_desde::text AS desde FROM contrato WHERE id_contrato=%s", (meta["id"],)
    ).fetchone()
    if fila and (fila["huella"], fila["id_cliente"], fila["desde"]) == (
        huella,
        meta["cliente"],
        str(meta["vigente_desde"]),
    ):
        return {"id_documento": meta["id"], "estado": "sin_cambios", "huella": huella}
    clausulas = extraer_clausulas(ruta_pdf, meta["id"], meta["cliente"])
    if not clausulas:  # el contrato anterior se conserva
        raise ValueError(f"No se encontraron cláusulas numeradas en {meta['id']}.")
    con.execute("DELETE FROM contrato WHERE id_contrato=%s", (meta["id"],))
    with fitz.open(ruta_pdf) as archivo:
        cantidad_paginas = len(archivo)
    con.execute(
        "INSERT INTO contrato(id_contrato,id_cliente,titulo,version,huella,vigente_desde,vigente_hasta,archivo,paginas) "
        "VALUES(%s,%s,%s,%s,%s,%s,NULL,%s,%s)",
        (
            meta["id"],
            meta["cliente"],
            meta["titulo"],
            meta["version"],
            huella,
            meta["vigente_desde"],
            _ruta_registro(ruta_pdf),
            cantidad_paginas,
        ),
    )
    for clausula in clausulas:
        tema, parametros = _tema(clausula["titulo"], clausula["texto"])
        parametros["titulo"] = clausula["titulo"]
        if tema not in ("devolucion", "garantia"):
            tema = "otro"
        con.execute(
            "INSERT INTO clausula(id_clausula,id_contrato,id_cliente,numero,tema,pagina,texto,parametros) "
            "VALUES(%s,%s,%s,%s,%s,%s,%s,%s)",
            (
                clausula["id_clausula"],
                meta["id"],
                meta["cliente"],
                clausula["numero"],
                tema,
                clausula["pagina"],
                clausula["texto"],
                json.dumps(parametros, ensure_ascii=False),
            ),
        )
    return {
        "id_documento": meta["id"],
        "estado": "publicado",
        "huella": huella,
        "paginas": cantidad_paginas,
        "clausulas": len(clausulas),
    }


def cargar_documentos() -> list[dict[str, Any]]:
    from api.nucleo.db import sesion_ingesta

    resultados = []
    with sesion_ingesta() as con:
        for meta in _leer_manifiesto():
            ruta_pdf = CARPETA / meta["pdf"]
            if meta["tipo"] == "contrato":
                resultados.append(procesar_contrato(con, meta, ruta_pdf))
            else:
                original = CARPETA / meta.get("original", meta["pdf"])
                igual = _sin_cambios(con, meta, original, ruta_pdf)
                if igual:
                    resultados.append(igual)
                    continue
                extraccion = extraer(ruta_pdf, meta)
                motivos = validar(extraccion, bool(meta.get("cadena_frio")))
                if motivos:
                    raise ValueError(" ".join(motivos))
                resultados.append(_publicar(con, meta, ruta_pdf, original, extraccion))
        completar_vectores(con)
    return resultados
