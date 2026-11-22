#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Aplana la jerarquía de cursos en ``cursos_planos``. Bloque 2, apartado 04 (7.1).

Entregable de la práctica «Carga en MongoDB e InfluxDB» (página 10).
Requiere haber cargado la base con ``etl/cargar_mongodb.py``.

En ``cursos`` cada nodo apunta a su padre (``padre`` → ``codigo``):

    Familia  >  Grado  >  Ciclo  >  Primero / Segundo

La agregación del enunciado parte de los cursos Primero/Segundo y sube de
abajo arriba con tres ``$lookup`` de la colección sobre sí misma
(curso → ciclo → grado → familia). Cada ``$lookup`` devuelve un array, que el
``$unwind`` convierte en objeto. El resultado se guarda con ``$out``, que
reemplaza la colección de forma atómica: si la agregación falla, se conserva
la versión anterior.

Cambio respecto al código del enunciado: se añade ``anyo`` al ``$project``,
porque se cargan los cinco cursos académicos (ver README, Bloque 2).

Uso:
    python etl/aplanar_cursos.py
"""

from __future__ import annotations

import logging

from pymongo.database import Database

from cargar_mongodb import colecciones_vacias, configurar_logging, ejecutar_con_mongo

logger = logging.getLogger("aplanar_cursos")

FILTRO_CURSOS = {"nombre_cas": {"$regex": "^(Primero|Segundo)"}}

PIPELINE_CURSOS_PLANOS = [
    {"$match": FILTRO_CURSOS},

    {"$lookup": {"from": "cursos", "localField": "padre",
                 "foreignField": "codigo", "as": "ciclo"}},
    {"$unwind": "$ciclo"},
    {"$lookup": {"from": "cursos", "localField": "ciclo.padre",
                 "foreignField": "codigo", "as": "grado"}},
    {"$unwind": "$grado"},
    {"$lookup": {"from": "cursos", "localField": "grado.padre",
                 "foreignField": "codigo", "as": "familia"}},
    {"$unwind": "$familia"},

    {"$project": {
        "_id": 0,
        "anyo": "$anyo",
        "familia": "$familia.nombre_cas",
        "grado": "$grado.nombre_cas",
        "ciclo": "$ciclo.nombre_cas",
        "ciclo_abreviatura": "$ciclo.abreviatura",
        "primseg": {"$arrayElemAt": [{"$split": ["$nombre_cas", " "]}, 0]},
        "curso_codigo": "$codigo",
        "curso_abreviatura": "$abreviatura",
    }},
    {"$out": "cursos_planos"},
]


def aplanar_cursos(db: Database) -> int:
    """Crea ``cursos_planos`` y devuelve su nº de documentos."""
    db.cursos.aggregate(PIPELINE_CURSOS_PLANOS)
    total = db.cursos_planos.count_documents({})
    logger.info("Colección cursos_planos creada: %d documentos", total)
    return total


def validar_cursos_planos(db: Database, total: int) -> bool:
    """Todo curso Primero/Segundo debe tener ciclo, grado y familia.

    Un ``$unwind`` descarta los cursos con la cadena de padres incompleta, así
    que si falta algún nivel, ``cursos_planos`` tendrá menos documentos.
    """
    esperados = db.cursos.count_documents(FILTRO_CURSOS)
    if total != esperados:
        logger.error("cursos_planos tiene %d documentos y hay %d cursos "
                     "Primero/Segundo: a %d les falta algún nivel de la jerarquía",
                     total, esperados, esperados - total)
        return False
    logger.info("Validado: los %d cursos Primero/Segundo tienen ciclo, grado y "
                "familia", esperados)
    for anyo in sorted(db.cursos_planos.distinct("anyo")):
        logger.info("  %s: %d cursos", anyo,
                    db.cursos_planos.count_documents({"anyo": anyo}))
    return True


def tarea(db: Database) -> bool:
    if colecciones_vacias(db, ["cursos"]):
        logger.error("La colección cursos está vacía: ejecuta antes "
                     "etl/cargar_mongodb.py")
        return False
    if not validar_cursos_planos(db, aplanar_cursos(db)):
        return False
    logger.info("Ejemplo: %s", db.cursos_planos.find_one({}, {"_id": 0}))
    return True


def main() -> int:
    configurar_logging()
    return ejecutar_con_mongo(tarea, logger)


if __name__ == "__main__":
    raise SystemExit(main())
