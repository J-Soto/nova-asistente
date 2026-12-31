"""Lee los documentos y deja la base lista. Al publicar se corre una vez, donde sí hay memoria para el OCR."""

from api.nucleo.db import cerrar_pools, preparar_base
from pipeline.documentos import cargar_documentos
from pipeline.erp import cargar_erp

if __name__ == "__main__":
    preparar_base()
    try:
        cargar_erp()
        for documento in cargar_documentos():
            print(documento["id_documento"], documento["estado"])
    finally:
        cerrar_pools()
