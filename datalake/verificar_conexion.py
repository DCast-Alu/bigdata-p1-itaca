#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Verifica la conexión con MinIO desde Python (Bloque 3, práctica 06).

Pasos del enunciado:
  1. Lista los buckets.
  2. Escribe el objeto de prueba ``raw/test/hola.txt`` en el bucket ``datalake``.
  3. Lo vuelve a leer y muestra su contenido.

Después se borra el objeto de prueba, como pide el enunciado:
    docker compose run --rm mc rm local/datalake/raw/test/hola.txt

Uso:
    python datalake/verificar_conexion.py

Termina con código 0 si todo va bien y 1 si algo falla.
"""

from __future__ import annotations

import logging
import sys

from botocore.exceptions import BotoCoreError, ClientError

from comun import BUCKET, ErrorDataLake, comprobar_bucket, configurar_logging, crear_cliente

CLAVE_PRUEBA = "raw/test/hola.txt"
TEXTO_PRUEBA = "Hola desde el Data Lake del P1 (ITACA)"

logger = logging.getLogger("verificar_conexion")


def main() -> int:
    configurar_logging()
    try:
        s3 = crear_cliente()
        comprobar_bucket(s3)

        buckets = [b["Name"] for b in s3.list_buckets()["Buckets"]]
        logger.info("Buckets: %s", buckets)

        s3.put_object(Bucket=BUCKET, Key=CLAVE_PRUEBA, Body=TEXTO_PRUEBA.encode("utf-8"))
        logger.info("Escrito s3://%s/%s", BUCKET, CLAVE_PRUEBA)

        leido = s3.get_object(Bucket=BUCKET, Key=CLAVE_PRUEBA)["Body"].read().decode("utf-8")
        logger.info("Leído de vuelta: %r", leido)

        if leido != TEXTO_PRUEBA:
            logger.error("El contenido leído no coincide con el escrito")
            return 1
        logger.info("Conexión verificada: lectura y escritura correctas")
        return 0
    except ErrorDataLake as exc:
        logger.error("%s", exc)
    except (ClientError, BotoCoreError) as exc:
        logger.error("Error de MinIO: %s", exc)
    except KeyboardInterrupt:
        logger.warning("Interrumpido por el usuario")
        return 130
    return 1


if __name__ == "__main__":
    sys.exit(main())
