#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Modelo mixto: cada módulo con los datos de su curso → ``modulos``. Bloque 2 (7.2).

Entregable de la práctica «Carga en MongoDB e InfluxDB» (página 10).
Requiere ``etl/cargar_mongodb.py`` y después ``etl/aplanar_cursos.py``.

Cada contenido (módulo) embebe los datos de su curso aplanado con un
``$lookup`` de dos campos (``curso`` + ``anyo``) a ``cursos_planos`` y
``$unwind`` + ``$replaceRoot`` / ``$mergeObjects``. Se añade ``turno`` como
array con los turnos en que se imparte el curso, calculado a partir de las
matrículas activas. El resultado se guarda con ``$out`` en ``modulos``.

Cambios respecto al código del enunciado (ver README, Bloque 2):
- El ``$lookup`` cruza ``curso`` + ``anyo``. El del enunciado compara
  ``grado`` (un nombre, "GRADO MEDIO") con ``ensenanza`` (un código, "5"),
  que nunca coinciden.
- ``turno`` no existe en contenidos ni en cursos: lo tiene el grupo, y un mismo
  curso puede impartirse en turno diurno y semipresencial a la vez.

Al final comprueba que cada calificación encuentra su módulo, que es el cruce
que usarán los indicadores. Si un paso falla o no valida, el script lo
explica y se detiene (código 1). Como ``$out`` reemplaza la colección de forma
atómica, si la agregación falla se conserva la versión anterior.

Uso:
    python etl/modulos_con_curso.py
"""

from __future__ import annotations

import logging
from collections import Counter

from pymongo import ASCENDING
from pymongo.database import Database

from cargar_mongodb import colecciones_vacias, configurar_logging, ejecutar_con_mongo

logger = logging.getLogger("modulos_con_curso")

# Códigos de turno de ITACA (lo confirman los nombres de los grupos «... SEMI»).
TURNOS = {"D": "Diurno", "S": "Semipresencial"}

PIPELINE_MODULOS = [
    # Lookup con 2 campos: datos del curso aplanado del mismo curso y año.
    {"$lookup": {
        "from": "cursos_planos",
        "let": {"curso": "$curso", "anyo": "$anyo"},
        "pipeline": [
            {"$match": {"$expr": {"$and": [
                {"$eq": ["$curso_codigo", "$$curso"]},
                {"$eq": ["$anyo", "$$anyo"]},
            ]}}},
            {"$project": {"_id": 0, "anyo": 0, "curso_codigo": 0}},
        ],
        "as": "curso_datos",
    }},
    {"$unwind": {"path": "$curso_datos", "preserveNullAndEmptyArrays": True}},
    {"$replaceRoot": {"newRoot": {"$mergeObjects": ["$$ROOT", "$curso_datos"]}}},

    # Turnos en que se imparte el curso ese año, según las matrículas activas.
    {"$lookup": {
        "from": "alumnos",
        "let": {"curso": "$curso", "anyo": "$anyo"},
        "pipeline": [
            {"$match": {"$expr": {"$and": [
                {"$eq": ["$curso", "$$curso"]},
                {"$eq": ["$anyo", "$$anyo"]},
                {"$eq": ["$estado_matricula", "M"]},
                {"$ne": ["$turno", ""]},
            ]}}},
            {"$group": {"_id": "$turno"}},
        ],
        "as": "turnos_curso",
    }},
    {"$addFields": {"turno": {"$sortArray": {
        "input": {"$map": {
            "input": "$turnos_curso._id",
            "as": "t",
            "in": {"$switch": {
                "branches": [{"case": {"$eq": ["$$t", codigo]}, "then": nombre}
                             for codigo, nombre in TURNOS.items()],
                "default": "$$t",
            }},
        }},
        "sortBy": 1,
    }}}},

    # Documento final: campos del modelo del enunciado + abreviaturas.
    {"$project": {
        "_id": 0,
        "anyo": 1,
        "curso": 1,
        "modulo": 1,
        "nombre_modulo": 1,
        "ciclo": 1,
        "primseg": 1,
        "grado": 1,
        "familia": 1,
        "turno": 1,
        "ciclo_abreviatura": 1,
        "curso_abreviatura": 1,
    }},
    {"$out": "modulos"},
]


def crear_modulos(db: Database) -> int:
    """Crea ``modulos`` con su índice único y devuelve su nº de documentos."""
    db.contenidos.aggregate(PIPELINE_MODULOS)
    db.modulos.create_index(
        [("modulo", ASCENDING), ("anyo", ASCENDING), ("curso", ASCENDING)],
        unique=True)
    total = db.modulos.count_documents({})
    logger.info("Colección modulos creada: %d documentos (índice único "
                "modulo + anyo + curso)", total)
    return total


def validar_modulos(db: Database, total: int) -> bool:
    """Un módulo por contenido, todos con su curso, y recuento de turnos."""
    correcto = True
    esperados = db.contenidos.count_documents({})
    if total != esperados:
        correcto = False
        logger.error("modulos tiene %d documentos y contenidos %d", total, esperados)

    sin_curso = db.modulos.count_documents({"ciclo": {"$exists": False}})
    if sin_curso:
        correcto = False
        logger.error("%d módulos no tienen datos de curso (ciclo, grado, familia): "
                     "¿has ejecutado etl/aplanar_cursos.py después de la carga?",
                     sin_curso)

    if correcto:
        logger.info("Validado: los %d contenidos tienen su módulo con los datos "
                    "del curso embebidos", total)

    reparto = Counter(" + ".join(m["turno"]) or "(sin alumnos activos)"
                      for m in db.modulos.find({}, {"turno": 1}))
    for turnos, n in reparto.most_common():
        logger.info("  turno %-25s %5d módulos", turnos, n)
    return correcto


def validar_calificaciones(db: Database) -> bool:
    """Cada calificación debe encontrar exactamente un módulo (modulo + anyo + curso)."""
    pipeline = [
        {"$lookup": {
            "from": "modulos",
            "localField": "modulo",
            "foreignField": "modulo",
            "let": {"anyo": "$anyo", "curso": "$curso"},
            "pipeline": [
                {"$match": {"$expr": {"$and": [
                    {"$eq": ["$anyo", "$$anyo"]},
                    {"$eq": ["$curso", "$$curso"]},
                ]}}},
                {"$project": {"_id": 1}},
            ],
            "as": "modulo_datos",
        }},
        {"$group": {"_id": {"$size": "$modulo_datos"}, "n": {"$sum": 1}}},
    ]
    reparto = {r["_id"]: r["n"] for r in db.calificaciones.aggregate(pipeline)}
    total = sum(reparto.values())
    if set(reparto) != {1}:
        logger.error("Calificaciones según nº de módulos encontrados: %s "
                     "(se esperaba 1 para todas)", reparto)
        return False
    logger.info("Validado: las %d calificaciones encuentran su módulo "
                "(modulo + anyo + curso)", total)
    return True


def tarea(db: Database) -> bool:
    vacias = colecciones_vacias(db, ["contenidos", "alumnos", "calificaciones"])
    if vacias:
        logger.error("Colecciones vacías (%s): ejecuta antes etl/cargar_mongodb.py",
                     ", ".join(vacias))
        return False
    if colecciones_vacias(db, ["cursos_planos"]):
        logger.error("La colección cursos_planos no existe o está vacía: ejecuta "
                     "antes etl/aplanar_cursos.py")
        return False

    if not validar_modulos(db, crear_modulos(db)):
        return False
    logger.info("Verificación del modelo: calificaciones → modulos")
    if not validar_calificaciones(db):
        return False

    logger.info("Ejemplo de modulos: %s", db.modulos.find_one(
        {"turno": {"$size": 2}, "nombre_modulo": {"$not": {"$regex": "^Tutor"}}},
        {"_id": 0}, sort=[("anyo", -1)]))
    logger.info("Modelo creado correctamente")
    return True


def main() -> int:
    configurar_logging()
    return ejecutar_con_mongo(tarea, logger)


if __name__ == "__main__":
    raise SystemExit(main())
