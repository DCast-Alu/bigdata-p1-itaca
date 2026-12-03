#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Catálogo Iceberg del P1 (Bloque 3, práctica 08, paso 1).

Catálogo SQL (SQLite local, ``lakehouse/catalogo.db``) con los datos y metadatos de
las tablas en MinIO, bajo ``s3://datalake/lakehouse/``. No hace falta ningún
servicio más: pyiceberg lee y escribe en MinIO a través de pyarrow.

El fichero ``catalogo.db`` solo guarda el puntero de cada tabla a su último
``metadata.json`` (que está en MinIO). No se versiona: si se borra, se regenera
con ``python lakehouse/crear_tabla.py --recrear``.

Lo usan crear_tabla.py, consultar.py, corregir_nota.py, historial.py y
evolucionar_esquema.py. Ejecutado directamente, crea el namespace y lista sus tablas.

La contraseña de MinIO se lee de MINIO_PASSWORD en ``.env`` (no se versiona). El
endpoint se puede cambiar con MINIO_ENDPOINT (por defecto ``http://localhost:9000``).
"""

from __future__ import annotations

import logging
import os
import sys
from pathlib import Path
from typing import Optional

from pyiceberg.catalog.sql import SqlCatalog
from pyiceberg.expressions import And, BooleanExpression, EqualTo

RAIZ_PROYECTO = Path(__file__).resolve().parents[1]
# Se reutiliza el cliente boto3 y la comprobación del bucket del Data Lake (Bloque 3).
sys.path.insert(0, str(RAIZ_PROYECTO / "datalake"))
from comun import (BUCKET, ENDPOINT_POR_DEFECTO, USUARIO_MINIO,  # noqa: E402
                   ErrorDataLake, comprobar_bucket, configurar_logging, crear_cliente)

NOMBRE_CATALOGO = "itaca_catalog"
FICHERO_CATALOGO = RAIZ_PROYECTO / "lakehouse" / "catalogo.db"
WAREHOUSE = f"s3://{BUCKET}/lakehouse/"
NAMESPACE = "itaca"
TABLA = f"{NAMESPACE}.calificaciones"

# Clave que identifica una calificación en ITACA (equivale al ON de un MERGE INTO).
# El enunciado usa nia/anyo/curso/modulo/evaluacion; aquí son las columnas reales
# del XML de ITACA que ya llevan raw y trusted.
CLAVE = ["Anyo", "alumno", "curso", "contenido", "evaluacion"]

# Calificación que se corrige en la práctica (alumno seudonimizado en el Bloque 1).
# Elegida porque su clave es única en trusted y tiene un 8 en la 1.ª evaluación.
FILA_CORREGIDA = {
    "Anyo": "2025",
    "alumno": "867dc5ba44",
    "curso": "3306170521",
    "contenido": "028100",
    "evaluacion": "01",
}
NOTA_CORREGIDA = "9"   # antes "8" (las notas de ITACA son texto en raw y trusted)

__all__ = ["BUCKET", "CLAVE", "FILA_CORREGIDA", "NOTA_CORREGIDA", "TABLA", "ErrorDataLake",
           "configurar_logging", "crear_cliente", "filtro_fila", "obtener_catalogo"]

logger = logging.getLogger("catalogo")


def obtener_catalogo() -> SqlCatalog:
    """Comprueba MinIO, abre el catálogo y crea el namespace ``itaca`` si no existe.

    Lanza ErrorDataLake si falta la contraseña o MinIO no responde.
    """
    # crear_cliente() carga .env y falla con un mensaje claro si falta MINIO_PASSWORD;
    # comprobar_bucket() traduce «MinIO apagado» y «contraseña mala» a ErrorDataLake.
    # Así no llegan a pyiceberg/pyarrow, cuyos errores de red son poco legibles.
    comprobar_bucket(crear_cliente())

    catalogo = SqlCatalog(
        NOMBRE_CATALOGO,
        **{
            "uri": f"sqlite:///{FICHERO_CATALOGO}",
            "warehouse": WAREHOUSE,
            "s3.endpoint": os.getenv("MINIO_ENDPOINT", ENDPOINT_POR_DEFECTO),
            "s3.access-key-id": USUARIO_MINIO,
            "s3.secret-access-key": os.environ["MINIO_PASSWORD"],  # ya validada en crear_cliente
            "s3.region": "us-east-1",
        },
    )
    catalogo.create_namespace_if_not_exists(NAMESPACE)
    return catalogo


def filtro_fila(fila: Optional[dict] = None) -> BooleanExpression:
    """Filtro de Iceberg (row_filter) para la calificación de FILA_CORREGIDA."""
    fila = fila or FILA_CORREGIDA
    condiciones = [EqualTo(col, fila[col]) for col in CLAVE]
    expresion = condiciones[0]
    for condicion in condiciones[1:]:
        expresion = And(expresion, condicion)
    return expresion


def main() -> int:
    configurar_logging()
    try:
        catalogo = obtener_catalogo()
    except ErrorDataLake as exc:
        logger.error("%s", exc)
        return 1
    logger.info("Catálogo %s → %s (warehouse %s)", NOMBRE_CATALOGO, FICHERO_CATALOGO, WAREHOUSE)
    logger.info("Namespaces: %s", catalogo.list_namespaces())
    logger.info("Tablas de '%s': %s", NAMESPACE, catalogo.list_tables(NAMESPACE))
    return 0


if __name__ == "__main__":
    sys.exit(main())
