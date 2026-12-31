from __future__ import annotations

import hashlib
import io
import json
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
import pymupdf as fitz
from docx import Document
from PIL import Image, ImageFilter
from reportlab.lib.pagesizes import letter
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfgen import canvas

RAIZ = Path(__file__).resolve().parent / "documentos"
MARCA = "Documento sintético"
EMPRESA = "Nova Industrial"
FECHA = "30 de diciembre de 2026"

CONTENIDO: dict[str, dict[str, Any]] = {
    "FT-001": {
        "tipo": "ficha",
        "titulo": "Ficha técnica · Guantes de nitrilo talla M",
        "sku": "INS-001",
        "version": 1,
        "paginas": [
            [
                (
                    "Identificación",
                    "Guantes de nitrilo talla M, caja de 100 unidades. El producto está destinado a tareas de exploración y manejo general. El material es nitrilo sintético sin polvo, con superficie texturizada en dedos para facilitar el agarre de instrumental seco. La presentación se conserva en su empaque original hasta el momento de uso.",
                ),
                (
                    "Uso",
                    "Dispositivo de protección para exploración de un solo uso. Antes de colocarlo, el usuario revisa que el empaque individual esté íntegro y que la talla corresponda a la persona. No reutilizar. Si se observa una perforación, decoloración o contaminación visible, separar la unidad y seguir el procedimiento interno de manejo de residuos.",
                ),
                (
                    "Conservación",
                    "Mantener en un lugar seco y protegido de la luz directa. Guardar las cajas sobre una superficie limpia, lejos de fuentes de calor y de sustancias que puedan dañar el material. Registrar el lote al recibir el producto y conservar la etiqueta exterior para facilitar la trazabilidad durante el almacenamiento y la distribución.",
                ),
            ]
        ],
    },
    "FT-002": {
        "tipo": "ficha",
        "titulo": "Ficha técnica · Solución tampón refrigerada 500 ml",
        "sku": "INS-002",
        "version": 1,
        "cadena_frio": True,
        "paginas": [
            [
                (
                    "Identificación",
                    "Solución tampón refrigerada, presentación de 500 ml. Preparación para uso de laboratorio, identificada con código INS-002 y lote impreso en el envase. Cada unidad se entrega sellada y acompañada por la información necesaria para recepción, almacenamiento y control de existencias.",
                ),
                (
                    "Uso",
                    "Preparación para uso de laboratorio. No ingerir. Antes de abrir, revisar que el sello permanezca íntegro y que el envase no tenga fugas. La solución se utiliza de acuerdo con el procedimiento del laboratorio y se registra el lote en el control de consumo. No mezclar con otros productos dentro del envase original.",
                ),
            ],
            [
                (
                    "Condiciones de conservación",
                    "La siguiente tabla reúne las condiciones que deben verificarse durante la recepción, el almacenamiento y el uso. El personal registra la lectura disponible y conserva la etiqueta del lote junto con el control de existencias. Si el envase presenta daño, se separa de las unidades disponibles para uso y se documenta la observación para su revisión. La comprobación se relaciona con el número de lote para mantener el historial de cada unidad. La temperatura de la solución se compara con la condición indicada en la tabla y se conserva la lectura original en el registro de recepción.",
                )
            ],
        ],
        "tabla": [
            ("Condición", "Especificación"),
            ("Temperatura de almacenamiento", "2 °C a 8 °C"),
            ("Temperatura máxima durante el transporte", "8 °C"),
            ("Congelación", "No congelar"),
            ("Vida útil", "24 meses"),
            ("Uso tras abrir", "30 días"),
        ],
    },
    "FT-003": {
        "tipo": "ficha",
        "titulo": "Ficha técnica · Jeringa de 5 ml",
        "sku": "INS-003",
        "version": 1,
        "paginas": [
            [
                (
                    "Identificación",
                    "Jeringa estéril de 5 ml, caja de 100 unidades, código de producto INS-003. Cada unidad se entrega protegida para conservar la integridad del empaque antes de su apertura. El número de lote se encuentra en la etiqueta de la caja y permite registrar la recepción y el movimiento de existencias.",
                ),
                (
                    "Uso",
                    "Dispositivo de un solo uso para procedimientos de laboratorio y manejo de muestras conforme al protocolo aplicable. No reutilizar. Antes de abrir, verificar que el empaque no presente perforaciones ni humedad. Después del uso, disponer del dispositivo según las reglas internas de bioseguridad y registrar cualquier incidente observado.",
                ),
                (
                    "Especificaciones",
                    "La tabla resume la capacidad y la presentación comercial del dispositivo. La revisión de estos datos ayuda a distinguir el producto al recibirlo y a seleccionar la unidad correcta para el procedimiento previsto. La caja debe permanecer identificada con su código y lote durante el almacenamiento.",
                ),
            ]
        ],
        "tabla": [("Característica", "Especificación"), ("Capacidad", "5 ml"), ("Presentación", "Caja de 100")],
    },
    "POL-DEV": {
        "tipo": "politica",
        "titulo": "Política de devoluciones",
        "version": 3,
        "paginas": [
            [
                (
                    "3. Plazo",
                    "Se aceptan devoluciones dentro de los 30 días naturales desde la recepción. La fecha se comprueba con el registro de entrega asociado al pedido. La solicitud debe identificar el producto, su lote y el motivo comunicado por el cliente para que el equipo pueda revisar el expediente correspondiente.",
                ),
                (
                    "4. Condiciones",
                    "El empaque debe estar cerrado y el lote legible. El equipo conserva la evidencia disponible, confirma la identidad del producto y deja constancia del estado observado. La recepción de una solicitud no constituye por sí misma una aprobación de devolución.",
                ),
                (
                    "5. Exclusiones",
                    "Se excluyen los productos de cadena de frío. El personal conserva la trazabilidad de la consulta y dirige cualquier situación dudosa a la revisión responsable. La comunicación al cliente se limita a los datos que aparecen en el expediente y no anticipa una decisión que aún no haya sido confirmada.",
                ),
            ]
        ],
    },
    "POL-GAR": {
        "tipo": "politica",
        "titulo": "Política de garantía",
        "version": 2,
        "paginas": [
            [
                (
                    "2. Cobertura",
                    "La garantía cubre defectos de fabricación durante 12 meses desde la recepción. La solicitud debe identificar el producto, el lote y la fecha registrada de entrega. El equipo revisa la información disponible y conserva evidencia suficiente para que la evaluación se pueda repetir sin depender de una descripción informal.",
                ),
                (
                    "4. Embalaje",
                    "El daño en el embalaje se reporta en 5 días naturales. Se recomienda conservar fotografías y datos de recepción que permitan asociar el reporte con el pedido correspondiente. La evaluación distingue entre el estado del empaque y el funcionamiento del producto, y registra cualquier información que falte antes de emitir una conclusión. El equipo deja constancia de la evidencia revisada y comunica si requiere información adicional para continuar con el análisis del caso.",
                ),
            ]
        ],
    },
    "CT-001": {
        "tipo": "contrato",
        "titulo": "Contrato de suministro · Farmacia del Valle",
        "cliente": "C-001",
        "version": 1,
        "vigente_desde": "2026-01-01",
        "paginas": [
            [
                (
                    "1. Partes",
                    "Nova Industrial y Farmacia del Valle acuerdan documentar las condiciones de suministro indicadas en este instrumento. La identificación de las partes se conserva junto con el expediente comercial y las constancias de recepción. Las comunicaciones relacionadas se vinculan al pedido y al producto mencionado para mantener una secuencia verificable.",
                ),
                (
                    "2. Objeto",
                    "El acuerdo describe la entrega de los productos que aparezcan en pedidos confirmados por ambas partes. Las fichas técnicas vigentes complementan la identificación y el manejo de cada producto. Cualquier diferencia entre el pedido y la recepción se registra con el código, lote y evidencia disponible.",
                ),
                (
                    "3. Recepción",
                    "La recepción se documenta con la fecha informada en el expediente. El personal revisa la integridad visible del empaque y anota las observaciones relevantes. La constancia de recepción sirve para localizar el pedido, pero no sustituye la evaluación de una reclamación ni confirma por sí sola que una solicitud proceda.",
                ),
            ],
            [
                (
                    "4. Trazabilidad",
                    "Cada consulta debe incluir la referencia del pedido y, cuando esté disponible, el lote del producto. Farmacia del Valle conserva los comprobantes que haya recibido y Nova Industrial mantiene el registro correspondiente. Si un dato no se encuentra en el expediente, se identifica como pendiente para evitar completar el registro con una suposición.",
                ),
                (
                    "5. Productos refrigerados",
                    "Los productos sujetos a conservación refrigerada se manejan conforme a la ficha técnica aplicable. La condición observada durante el transporte se registra junto con su fuente. Las partes revisan la información disponible antes de determinar el tratamiento de cualquier incidencia relacionada con conservación o entrega.",
                ),
                (
                    "7.2 Devoluciones",
                    "La devolución de productos no refrigerados se acepta hasta 45 días naturales desde la recepción. Se mantienen las demás condiciones de la política. La solicitud debe permitir identificar el producto y su lote, y la revisión conserva la evidencia de entrega y el estado comunicado por Farmacia del Valle.",
                ),
            ],
            [
                (
                    "8. Comunicaciones",
                    "Las comunicaciones sobre el acuerdo se vinculan al expediente del cliente. Cada parte conserva la información que sustenta la solicitud y distingue con claridad entre una consulta recibida y una decisión confirmada. Los datos personales y comerciales se manejan únicamente por los canales autorizados para el proceso.",
                ),
                (
                    "9. Cierre",
                    "Las disposiciones restantes del acuerdo continúan vigentes según el expediente y los documentos que lo complementan. Las partes pueden registrar aclaraciones por escrito para mantener una lectura consistente de las condiciones aplicables. Toda versión posterior debe quedar identificada con su fecha y huella documental. El personal conserva la copia consultada y relaciona cualquier actualización con las referencias del cliente, el pedido y el producto involucrado. La revisión identifica quién aportó cada dato y mantiene separadas las observaciones iniciales de los acuerdos posteriores. Así, una persona que consulte el expediente puede reconstruir la decisión con las fuentes archivadas y los registros vigentes.",
                ),
            ],
        ],
    },
    "CT-002": {
        "tipo": "contrato",
        "titulo": "Contrato de suministro · Clínica Sierra",
        "cliente": "C-002",
        "version": 1,
        "vigente_desde": "2026-01-01",
        "paginas": [
            [
                (
                    "1. Partes",
                    "Nova Industrial y Clínica Sierra documentan en este instrumento las condiciones de suministro asociadas al expediente comercial. Los nombres y códigos de las partes se conservan en los registros de recepción y consulta. Las comunicaciones del proceso deben identificar el pedido relacionado para que la revisión pueda recuperar el contexto original.",
                ),
                (
                    "2. Objeto",
                    "El acuerdo comprende los productos incluidos en pedidos confirmados. La ficha técnica vigente describe sus características y condiciones de manejo. Cuando se detecta una diferencia entre el producto solicitado y el recibido, el equipo conserva el dato observado y la evidencia disponible antes de actualizar el expediente.",
                ),
                (
                    "3. Recepción",
                    "La fecha y el estado de recepción se consultan en el registro del pedido. Clínica Sierra conserva los comprobantes correspondientes y comunica cualquier observación con la referencia del producto. El registro diferencia un reporte inicial de una conclusión y deja visible la información que aún requiere revisión.",
                ),
            ],
            [
                (
                    "4. Trazabilidad",
                    "Las solicitudes identifican el pedido y, si está disponible, el lote del producto. Nova Industrial mantiene la información asociada al expediente y registra las fuentes que sustentan cada actualización. Si falta un dato, el equipo lo deja señalado para confirmación en vez de completarlo mediante una inferencia.",
                ),
                (
                    "5. Garantía",
                    "La solicitud de garantía debe identificar el producto, el lote y la fecha de recepción que conste en el expediente. Las partes conservan evidencia sobre el estado del producto y el motivo reportado. La revisión comprueba primero los datos disponibles y registra cualquier elemento que deba evaluarse con mayor detalle.",
                ),
                (
                    "5.1 Garantía",
                    "La garantía se amplía a 24 meses. Esta cláusula no modifica las devoluciones. Clínica Sierra conserva la constancia de recepción y los datos del lote asociados a la solicitud para facilitar la evaluación del expediente y distinguir la cobertura contractual de otras condiciones aplicables.",
                ),
            ],
            [
                (
                    "6. Conservación",
                    "Los productos con condiciones especiales se manejan de acuerdo con la ficha técnica aplicable. La condición observada se registra con la hora y la fuente disponible, sin sustituir datos que no aparezcan en el expediente. Las partes comparten la información necesaria para aclarar incidencias de transporte o almacenamiento.",
                ),
                (
                    "7. Comunicaciones",
                    "Cada comunicación relacionada con este acuerdo se vincula al expediente de Clínica Sierra. Las partes conservan el intercambio que respalda una solicitud y diferencian las respuestas informativas de las decisiones confirmadas. Los canales utilizados deben permitir identificar la fecha y el asunto de la consulta.",
                ),
                (
                    "8. Cierre",
                    "Las disposiciones restantes continúan vigentes según el expediente y sus documentos complementarios. Una aclaración posterior debe identificar el acuerdo al que corresponde y conservar su fecha. La presente versión permite consultar de forma ordenada los datos y las condiciones registrados por ambas partes.",
                ),
            ],
        ],
    },
}


def _envolver(texto: str, fuente: str, tamano: int, ancho: float) -> list[str]:
    palabras = texto.split()
    lineas: list[str] = []
    actual = ""
    for palabra in palabras:
        prueba = f"{actual} {palabra}".strip()
        if actual and stringWidth(prueba, fuente, tamano) > ancho:
            lineas.append(actual)
            actual = palabra
        else:
            actual = prueba
    if actual:
        lineas.append(actual)
    return lineas


def _encabezado(pdf: canvas.Canvas, doc_id: str, doc: dict[str, Any]) -> float:
    pdf.setFillColorRGB(0.10, 0.22, 0.34)
    pdf.setFont("Helvetica-Bold", 17)
    pdf.drawString(48, 748, EMPRESA)
    pdf.setFillColorRGB(0, 0, 0)
    pdf.setFont("Helvetica-Bold", 12)
    pdf.drawString(48, 725, doc["titulo"])
    pdf.setFont("Helvetica", 8)
    pdf.drawString(48, 709, f"Código: {doc_id}    Versión: {doc['version']}    Fecha: {FECHA}")
    pdf.drawString(48, 695, MARCA)
    pdf.setStrokeColorRGB(0.55, 0.65, 0.72)
    pdf.line(48, 686, 564, 686)
    pdf.setStrokeColorRGB(0, 0, 0)
    return 663.0


def _parrafo(
    pdf: canvas.Canvas, texto: str, x: float, y: float, ancho: float, tamano: int = 9, interlineado: int = 12
) -> float:
    pdf.setFont("Helvetica", tamano)
    for linea in _envolver(texto, "Helvetica", tamano, ancho):
        pdf.drawString(x, y, linea)
        y -= interlineado
    return y


def _tabla(pdf: canvas.Canvas, filas: list[tuple[str, str]], x: float, y: float, ancho: float) -> float:
    col1 = ancho * 0.58
    for indice, (izq, der) in enumerate(filas):
        alto = 25
        pdf.setFillColorRGB(0.86, 0.91, 0.95) if indice == 0 else pdf.setFillColorRGB(1, 1, 1)
        pdf.rect(x, y - alto, ancho, alto, fill=1, stroke=1)
        pdf.line(x + col1, y - alto, x + col1, y)
        pdf.setFillColorRGB(0, 0, 0)
        fuente = "Helvetica-Bold" if indice == 0 else "Helvetica"
        pdf.setFont(fuente, 8)
        pdf.drawString(x + 6, y - 16, izq)
        pdf.drawString(x + col1 + 6, y - 16, der)
        y -= alto
    return y


def _pie(pdf: canvas.Canvas, doc_id: str, pagina: int, total: int) -> None:
    pdf.setFont("Helvetica", 8)
    pdf.setFillColorRGB(0.25, 0.32, 0.38)
    pdf.drawString(48, 28, f"{EMPRESA} · {doc_id} · Documento sintético")
    pdf.drawRightString(564, 28, f"Página {pagina} de {total}")
    pdf.setFillColorRGB(0, 0, 0)


def _render_paginas(doc_id: str, doc: dict[str, Any], destino: Path) -> Path:
    salida = destino / f"{doc_id.lower()}.pdf"
    pdf = canvas.Canvas(str(salida), pagesize=letter, invariant=1, pageCompression=1)
    pdf.setTitle(doc["titulo"])
    pdf.setAuthor(EMPRESA)
    total = len(doc["paginas"])
    for numero, secciones in enumerate(doc["paginas"], 1):
        y = _encabezado(pdf, doc_id, doc)
        for encabezado, texto in secciones:
            pdf.setFont("Helvetica-Bold", 10)
            pdf.drawString(48, y, encabezado)
            y -= 15
            y = _parrafo(pdf, texto, 48, y, 516, 9, 12) - 9
            if doc_id == "FT-003" and encabezado == "Especificaciones":
                y = _tabla(pdf, doc["tabla"], 48, y, 516) - 10
            if doc_id == "FT-002" and numero == 2 and encabezado == "Condiciones de conservación":
                y = _tabla(pdf, doc["tabla"], 48, y, 516) - 10
        _pie(pdf, doc_id, numero, total)
        pdf.showPage()
    pdf.save()
    if doc_id == "FT-002":
        _rasterizar_ft002(salida)
    return salida


def _rasterizar_ft002(ruta: Path) -> None:
    with fitz.open(ruta) as original:
        imagenes: list[Image.Image] = []
        for indice, pagina in enumerate(original):
            pix = pagina.get_pixmap(matrix=fitz.Matrix(200 / 72, 200 / 72), alpha=False)
            im = Image.open(io.BytesIO(pix.tobytes("png"))).convert("RGB")
            im = im.rotate(1.2, resample=Image.Resampling.BICUBIC, expand=False, fillcolor="white")
            pixels = np.asarray(im, dtype=np.int16)
            ruido = np.random.default_rng(20261230 + indice).normal(0, 1.2, pixels.shape[:2])[:, :, None]
            im = Image.fromarray(np.clip(pixels + ruido, 0, 255).astype("uint8"), mode="RGB")
            imagenes.append(im.filter(ImageFilter.GaussianBlur(radius=0.22)))
    temporal = ruta.with_suffix(".rasterizado.pdf")
    salida = canvas.Canvas(str(temporal), pagesize=letter, invariant=1, pageCompression=1)
    salida.setTitle("Ficha técnica · Solución tampón refrigerada 500 ml")
    salida.setAuthor(EMPRESA)
    for im in imagenes:
        buffer = io.BytesIO()
        im.save(buffer, format="PNG", optimize=False)
        buffer.seek(0)
        salida.drawImage(ImageReader(buffer), 0, 0, width=612, height=792)
        salida.showPage()
    salida.save()
    temporal.replace(ruta)


def _word(doc_id: str, doc: dict[str, Any], destino: Path) -> Path:
    documento = Document()
    documento.core_properties.created = datetime(2026, 1, 1, tzinfo=timezone.utc)
    documento.core_properties.modified = datetime(2026, 1, 1, tzinfo=timezone.utc)
    documento.add_heading(doc["titulo"], 0)
    documento.add_paragraph(f"{EMPRESA} · {doc_id} · Versión {doc['version']} · {FECHA} · {MARCA}")
    for pagina in doc["paginas"]:
        for encabezado, texto in pagina:
            documento.add_heading(encabezado, level=2)
            documento.add_paragraph(texto)
    ruta = destino / f"{doc_id.lower()}.docx"
    temporal = ruta.with_suffix(".temporal.docx")
    documento.save(temporal)
    with (
        zipfile.ZipFile(temporal, "r") as fuente,
        zipfile.ZipFile(ruta, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as salida,
    ):
        for nombre in sorted(fuente.namelist()):
            info = zipfile.ZipInfo(nombre, date_time=(2026, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o600 << 16
            salida.writestr(info, fuente.read(nombre))
    temporal.unlink()
    return ruta


def _palabras(texto: str) -> int:
    return len(texto.split())


def generar(destino: Path | None = None) -> list[dict[str, str]]:
    carpeta = Path(destino or RAIZ)
    carpeta.mkdir(parents=True, exist_ok=True)
    fuente_sha = hashlib.sha256(json.dumps(CONTENIDO, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()
    ruta_manifiesto = carpeta / "manifiesto.json"
    if ruta_manifiesto.is_file():
        try:
            existente = json.loads(ruta_manifiesto.read_text(encoding="utf-8"))
            completos = existente.get("fuente_sha256") == fuente_sha and all(
                (carpeta / meta["pdf"]).is_file()
                and hashlib.sha256((carpeta / meta["pdf"]).read_bytes()).hexdigest() == meta["huellas"]["pdf"]
                and (carpeta / meta["original"]).is_file()
                and hashlib.sha256((carpeta / meta["original"]).read_bytes()).hexdigest() == meta["huellas"]["original"]
                for meta in existente["documentos"]
            )
            if completos:
                return [
                    {
                        "id": meta["id"],
                        "pdf": str(carpeta / meta["pdf"]),
                        "word": str(carpeta / meta["original"]) if meta["tipo"] == "politica" else "",
                    }
                    for meta in existente["documentos"]
                ]
        except (KeyError, TypeError, ValueError, OSError):
            pass
    manifiesto: list[dict[str, Any]] = []
    for doc_id, doc in CONTENIDO.items():
        pdf = _render_paginas(doc_id, doc, carpeta)
        word = _word(doc_id, doc, carpeta) if doc["tipo"] == "politica" else None
        original = word or pdf
        for secciones in doc["paginas"]:
            texto_pagina = " ".join([encabezado + " " + texto for encabezado, texto in secciones])
            if doc_id in ("FT-002", "FT-003") and doc.get("tabla"):
                texto_pagina += " " + " ".join(" ".join(fila) for fila in doc["tabla"])
            if not 120 <= _palabras(texto_pagina) <= 250:
                raise ValueError(
                    f"La página de {doc_id} tiene {_palabras(texto_pagina)} palabras; se requieren entre 120 y 250."
                )
        manifiesto.append(
            {
                "id": doc_id,
                "tipo": doc["tipo"],
                "titulo": doc["titulo"],
                "sku": doc.get("sku"),
                "cliente": doc.get("cliente"),
                "version": doc["version"],
                "audiencia": "todos" if doc["tipo"] == "ficha" else "agentes",
                "vigente_desde": doc.get("vigente_desde"),
                "cadena_frio": bool(doc.get("cadena_frio")),
                "paginas": len(doc["paginas"]),
                "pdf": pdf.name,
                "original": original.name,
                "huellas": {
                    "pdf": hashlib.sha256(pdf.read_bytes()).hexdigest(),
                    "original": hashlib.sha256(original.read_bytes()).hexdigest(),
                },
            }
        )
    ruta_manifiesto.write_text(
        json.dumps({"fuente_sha256": fuente_sha, "documentos": manifiesto}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return [
        {
            "id": meta["id"],
            "pdf": str(carpeta / meta["pdf"]),
            "word": str(carpeta / meta["original"]) if meta["tipo"] == "politica" else "",
        }
        for meta in manifiesto
    ]


if __name__ == "__main__":
    for elemento in generar():
        print(f"{elemento['id']}: {elemento['pdf']}")
