#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Genera la zona trusted del P1 (ITACA) en Parquet (Bloque 3, práctica 07, parte A, paso 2).

Lee la zona raw **desde MinIO** (no del disco local):
    s3://datalake/raw/itaca/<tabla>/anyo=<Anyo>/<tabla>_<fecha>.json
y escribe, con el mismo particionado:
    s3://datalake/trusted/itaca/<tabla>/anyo=<Anyo>/part-00000.parquet

Solo cambia el formato (JSON → Parquet con pandas + pyarrow, compresión snappy).
Como pide el enunciado, aquí NO se limpia nada (ni duplicados, ni nulos, ni tipos):
eso lo hará Spark en el Bloque 4. Las columnas quedan como texto, igual que en raw.
Si pyarrow no pudiera convertir una columna por tipos mezclados, se fuerza a
``string`` y se avisa.

Si en una partición de raw hay varias ingestas (``<tabla>_<fecha>.json`` con fechas
distintas), se usa la más reciente y se avisa, para no duplicar filas en trusted.

La zona raw nunca se modifica. Repetir el script sobrescribe solo los Parquet de
trusted, así que es idempotente. Tras escribir cada Parquet se vuelve a leer de
MinIO y se comprueba que tiene las mismas filas y columnas que el JSON.

Uso:
    python datalake/generar_trusted.py                         # todas las tablas
    python datalake/generar_trusted.py --tablas calificaciones # solo algunas

Termina con código 0 si todo va bien y 1 si hubo algún error.
"""

from __future__ import annotations

import argparse
import io
import json
import logging
import re
import sys
from collections import defaultdict
from typing import Dict, List, Optional, Tuple

import pandas as pd
import pyarrow as pa
from botocore.exceptions import BotoCoreError, ClientError

from comun import (BUCKET, PROYECTO, ErrorDataLake, comprobar_bucket, configurar_logging,
                   crear_cliente)

TABLAS = ["alumnos", "cursos", "calificaciones", "contenidos"]
PREFIJO_RAW = f"raw/{PROYECTO}/"
PATRON_CLAVE_RAW = re.compile(
    rf"^raw/{PROYECTO}/(?P<tabla>[a-z]+)/anyo=(?P<anyo>\d{{4}})/"
    r"(?P=tabla)_(?P<fecha>\d{4}-\d{2}-\d{2})\.json$")
NOMBRE_PARQUET = "part-00000.parquet"

logger = logging.getLogger("generar_trusted")


def listar_raw(s3, tablas: List[str]) -> Dict[Tuple[str, str], str]:
    """Devuelve {(tabla, anyo): clave_raw} con la ingesta más reciente de cada partición."""
    candidatos: Dict[Tuple[str, str], List[Tuple[str, str]]] = defaultdict(list)
    paginador = s3.get_paginator("list_objects_v2")
    for pagina in paginador.paginate(Bucket=BUCKET, Prefix=PREFIJO_RAW):
        for objeto in pagina.get("Contents", []):
            m = PATRON_CLAVE_RAW.match(objeto["Key"])
            if not m:
                logger.warning("Objeto de raw ignorado (ruta no esperada): %s", objeto["Key"])
                continue
            if m.group("tabla") in tablas:
                candidatos[(m.group("tabla"), m.group("anyo"))].append(
                    (m.group("fecha"), objeto["Key"]))

    elegidos = {}
    for particion, lista in sorted(candidatos.items()):
        lista.sort()
        if len(lista) > 1:
            logger.warning("%s anyo=%s tiene %d ingestas; se usa la más reciente (%s)",
                           particion[0], particion[1], len(lista), lista[-1][0])
        elegidos[particion] = lista[-1][1]
    return elegidos


def a_parquet(df: pd.DataFrame, nombre: str) -> bytes:
    """Convierte el DataFrame a Parquet en memoria; si hay tipos mezclados, pasa todo a string."""
    buffer = io.BytesIO()
    try:
        df.to_parquet(buffer, engine="pyarrow", compression="snappy", index=False)
    except (pa.ArrowTypeError, pa.ArrowInvalid) as exc:
        logger.warning("  %s: tipos mezclados (%s); se fuerzan todas las columnas a string",
                       nombre, exc)
        buffer = io.BytesIO()
        df.astype("string").to_parquet(buffer, engine="pyarrow", compression="snappy",
                                       index=False)
    return buffer.getvalue()


def convertir(s3, tabla: str, anyo: str, clave_raw: str) -> Tuple[int, int]:
    """Convierte una partición de raw a trusted. Devuelve (bytes JSON, bytes Parquet)."""
    objeto = s3.get_object(Bucket=BUCKET, Key=clave_raw)
    contenido = objeto["Body"].read()
    registros = json.loads(contenido.decode("utf-8"))
    if not isinstance(registros, list) or not registros:
        raise ValueError("el JSON no es una lista de registros o está vacío")

    df = pd.DataFrame.from_records(registros)
    datos = a_parquet(df, clave_raw)

    clave_trusted = f"trusted/{PROYECTO}/{tabla}/anyo={anyo}/{NOMBRE_PARQUET}"
    s3.put_object(Bucket=BUCKET, Key=clave_trusted, Body=datos,
                  ContentType="application/vnd.apache.parquet")

    # Validación: se relee el Parquet de MinIO y se compara con el JSON de origen.
    releido = pd.read_parquet(io.BytesIO(
        s3.get_object(Bucket=BUCKET, Key=clave_trusted)["Body"].read()))
    if len(releido) != len(df) or list(releido.columns) != list(df.columns):
        raise ValueError(f"el Parquet releído no cuadra: {len(releido)} filas / "
                         f"{len(releido.columns)} columnas frente a {len(df)} / {len(df.columns)}")

    logger.info("  %s anyo=%s: %d filas, %d columnas | JSON %s → Parquet %s (%.1f %%)",
                tabla, anyo, len(df), len(df.columns), f"{len(contenido):,}", f"{len(datos):,}",
                100 * len(datos) / len(contenido))
    return len(contenido), len(datos)


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Genera trusted/itaca/ en Parquet desde raw/itaca/")
    parser.add_argument("--tablas", nargs="+", choices=TABLAS, default=TABLAS,
                        help="tablas a convertir (por defecto, las cuatro)")
    args = parser.parse_args(argv)
    configurar_logging()

    errores = 0
    totales: Dict[str, List[int]] = defaultdict(lambda: [0, 0])
    try:
        s3 = crear_cliente()
        comprobar_bucket(s3)
        particiones = listar_raw(s3, args.tablas)
        if not particiones:
            logger.error("No hay nada en s3://%s/%s. Ejecuta antes datalake/subir_raw.py",
                         BUCKET, PREFIJO_RAW)
            return 1
        logger.info("%d particiones de raw a convertir", len(particiones))

        for (tabla, anyo), clave in particiones.items():
            try:
                tam_json, tam_parquet = convertir(s3, tabla, anyo, clave)
                totales[tabla][0] += tam_json
                totales[tabla][1] += tam_parquet
            except (ValueError, OSError, pa.ArrowException) as exc:  # JSON roto, error de pyarrow, Parquet que no cuadra
                logger.error("  ! %s anyo=%s no se convierte (%s): %s", tabla, anyo, clave, exc)
                errores += 1
            except ClientError as exc:
                logger.error("  ! error de MinIO con %s: %s", clave, exc)
                errores += 1
    except ErrorDataLake as exc:
        logger.error("%s", exc)
        return 1
    except BotoCoreError as exc:
        logger.error("Se ha perdido la conexión con MinIO: %s", exc)
        return 1
    except KeyboardInterrupt:
        logger.warning("Interrumpido por el usuario. Raw no se ha tocado; "
                       "repite el script para regenerar trusted.")
        return 130

    logger.info("Resumen por tabla (raw JSON → trusted Parquet):")
    for tabla in TABLAS:
        if tabla in totales:
            j, p = totales[tabla]
            logger.info("  %-15s %12s → %12s bytes  (-%.1f %%)", tabla, f"{j:,}", f"{p:,}",
                        100 * (1 - p / j))
    j = sum(v[0] for v in totales.values())
    p = sum(v[1] for v in totales.values())
    if j:
        logger.info("  %-15s %12s → %12s bytes  (-%.1f %%)", "TOTAL", f"{j:,}", f"{p:,}",
                    100 * (1 - p / j))
    logger.info("%d particiones convertidas, %d errores", len(particiones) - errores, errores)
    return 1 if errores else 0


if __name__ == "__main__":
    sys.exit(main())
