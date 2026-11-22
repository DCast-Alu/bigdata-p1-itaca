#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Verificación de la carga en MongoDB. Práctica «Carga en MongoDB e InfluxDB», parte A.

Hace las comprobaciones del paso 4 de la página 10 sobre la base ``itaca``:

1. Recuentos: cada colección tiene tantos documentos como registros se
   ingestaron en el Bloque 1 (los JSON más recientes de ``data/raw``).
2. Calificaciones de un curso (equivalente a
   ``db.calificaciones.find({curso: "2ºDAM"}).limit(5)``). En ITACA ``curso`` es
   un código numérico (p. ej. "3306169702") y no existe ningún "2ºDAM": el curso
   se resuelve en ``cursos_planos`` por ciclo y Primero/Segundo, y luego se
   buscan sus calificaciones. Se muestra también qué índice usa la consulta.
3. Nota media por grupo en la 2ª evaluación (la agregación del apartado 04):
   ``$lookup`` de calificaciones a alumnos por ``nia + anyo``.
4. Índices: existen los del modelo (ver README).

Requiere haber ejecutado antes cargar_mongodb.py, aplanar_cursos.py y
modulos_con_curso.py. No modifica la base: solo consulta.

Uso:
    python etl/verificar_mongodb.py              # año más reciente
    python etl/verificar_mongodb.py --anyo 2024
"""

from __future__ import annotations

import argparse
import json
import logging
from typing import Dict, List, Optional

from pymongo.database import Database

from cargar_mongodb import (DIRECTORIO_RAW, colecciones_vacias, configurar_logging,
                            ejecutar_con_mongo, fichero_mas_reciente)

logger = logging.getLogger("verificar_mongodb")

# Colección de MongoDB → tabla de raw de la que sale (Bloque 1).
ORIGEN_RAW = {
    "alumnos": "alumnos",
    "calificaciones": "calificaciones",
    "contenidos": "contenidos",
    "modulos": "contenidos",      # un módulo por contenido
    "cursos": "cursos",
}

# Índices que deben existir (por nombre) en cada colección.
INDICES_ESPERADOS = {
    "alumnos": ["nia_anyo_curso_activa", "nia_1_anyo_1"],
    "calificaciones": ["curso_1_anyo_1_evaluacion_1", "nia_1"],
    "contenidos": ["modulo_1_anyo_1_curso_1"],
    "modulos": ["modulo_1_anyo_1_curso_1"],
    "cursos": ["codigo_1_anyo_1"],
}

# Curso de la consulta de ejemplo del enunciado ("2ºDAM").
CICLO_EJEMPLO = "^DESARROLLO DE APLICACIONES MULTIPLATAFORMA"
PRIMSEG_EJEMPLO = "Segundo"


# --- 1. Recuentos ---------------------------------------------------------------

def registros_raw(tabla: str) -> Optional[int]:
    """Nº de registros de ``tabla`` en los JSON más recientes de raw (todos los cursos)."""
    total = 0
    try:
        for carpeta in sorted(p for p in DIRECTORIO_RAW.iterdir() if p.is_dir()):
            total += len(json.loads(fichero_mas_reciente(carpeta, tabla)
                                    .read_text(encoding="utf-8")))
    except (OSError, ValueError) as exc:
        logger.warning("No se pueden contar los registros raw de %s: %s", tabla, exc)
        return None
    return total


def verificar_recuentos(db: Database) -> bool:
    correcto = True
    cache: Dict[str, Optional[int]] = {}
    for coleccion, tabla in ORIGEN_RAW.items():
        if tabla not in cache:
            cache[tabla] = registros_raw(tabla)
        esperados = cache[tabla]
        documentos = db[coleccion].count_documents({})
        if esperados is None:
            logger.warning("  %-15s %7d documentos (sin recuento raw para comparar)",
                           coleccion, documentos)
        elif documentos == esperados:
            logger.info("  %-15s %7d documentos = %d registros raw (%s)",
                        coleccion, documentos, esperados, tabla)
        else:
            correcto = False
            logger.error("  %-15s %7d documentos, pero raw tiene %d registros (%s)",
                         coleccion, documentos, esperados, tabla)
    return correcto


# --- 2. Calificaciones de un curso ---------------------------------------------------

def codigos_curso(db: Database, anyo: str, ciclo: str, primseg: str) -> List[Dict]:
    """Cursos de ``cursos_planos`` de ese año, ciclo (regex) y Primero/Segundo."""
    return list(db.cursos_planos.find(
        {"anyo": anyo, "ciclo": {"$regex": ciclo}, "primseg": primseg},
        {"_id": 0, "curso_codigo": 1, "ciclo": 1, "curso_abreviatura": 1}))


def verificar_calificaciones_curso(db: Database, anyo: str) -> bool:
    cursos = codigos_curso(db, anyo, CICLO_EJEMPLO, PRIMSEG_EJEMPLO)
    if not cursos:
        logger.error("No hay ningún curso «%s DAM» en %s", PRIMSEG_EJEMPLO, anyo)
        return False
    codigos = [c["curso_codigo"] for c in cursos]
    for c in cursos:
        logger.info("  2º DAM en %s → curso %s (%s)", anyo, c["curso_codigo"], c["ciclo"])

    filtro = {"curso": {"$in": codigos}, "anyo": anyo}
    total = db.calificaciones.count_documents(filtro)
    muestra = list(db.calificaciones.find(filtro, {"_id": 0}).limit(5))
    if not muestra:
        logger.error("Los cursos de 2º DAM de %s no tienen calificaciones", anyo)
        return False
    logger.info("  db.calificaciones.find({curso: {$in: %s}, anyo: '%s'}).limit(5) "
                "→ %d calificaciones en total; primeras 5:", codigos, anyo, total)
    for doc in muestra:
        logger.info("    %s", doc)

    plan = db.calificaciones.find(filtro).explain().get("queryPlanner", {})
    logger.info("  Índice usado por la consulta: %s", indice_usado(plan.get("winningPlan", {})))
    return True


def indice_usado(plan: Dict) -> str:
    """Nombre del índice del plan ganador (o COLLSCAN si no usa ninguno)."""
    while plan:
        if plan.get("stage") == "IXSCAN":
            return plan.get("indexName", "?")
        if plan.get("stage") == "COLLSCAN":
            return "ninguno (COLLSCAN)"
        plan = plan.get("inputStage") or (plan.get("inputStages") or [{}])[0]
    return "desconocido"


# --- 3. Nota media por grupo (agregación del apartado 04) ---------------------------

def pipeline_nota_media_grupo(anyo: Optional[str]) -> List[Dict]:
    """Nota media de todos los módulos en la 2ª evaluación por grupo.

    El grupo está en ``alumnos``: se cruza por ``nia + anyo`` (no por curso: un
    alumno puede tener notas de módulos de otro curso, p. ej. pendientes) y, si
    tiene varias matrículas ese año, se toma la activa ("M" antes que "B").
    """
    filtro: Dict = {"evaluacion": "2ª", "nota": {"$ne": None}}
    if anyo:
        filtro["anyo"] = anyo
    return [
        {"$match": filtro},
        {"$lookup": {
            "from": "alumnos",
            "let": {"nia": "$nia", "anyo": "$anyo"},
            "pipeline": [
                {"$match": {"$expr": {"$and": [
                    {"$eq": ["$nia", "$$nia"]},
                    {"$eq": ["$anyo", "$$anyo"]},
                ]}}},
                {"$sort": {"estado_matricula": -1}},   # "M" antes que "B"
                {"$limit": 1},
                {"$project": {"_id": 0, "grupo": 1}},
            ],
            "as": "alumno",
        }},
        {"$unwind": "$alumno"},
        {"$group": {
            "_id": {"anyo": "$anyo", "grupo": "$alumno.grupo"},
            "nota_media": {"$avg": "$nota"},
            "calificaciones": {"$sum": 1},
            "alumnos": {"$addToSet": "$nia"},
        }},
        {"$project": {
            "_id": 0,
            "anyo": "$_id.anyo",
            "grupo": "$_id.grupo",
            "nota_media": {"$round": ["$nota_media", 2]},
            "calificaciones": 1,
            "alumnos": {"$size": "$alumnos"},
        }},
        {"$sort": {"anyo": 1, "grupo": 1}},
    ]


def verificar_nota_media_grupo(db: Database, anyo: str) -> bool:
    grupos = list(db.calificaciones.aggregate(pipeline_nota_media_grupo(anyo)))
    if not grupos:
        logger.error("La agregación no devuelve ningún grupo en %s", anyo)
        return False
    logger.info("  Nota media en la 2ª evaluación de %s: %d grupos", anyo, len(grupos))
    logger.info("    %-14s %6s %7s %8s", "grupo", "media", "notas", "alumnos")
    for g in grupos:
        logger.info("    %-14s %6.2f %7d %8d", g["grupo"] or "(sin grupo)",
                    g["nota_media"], g["calificaciones"], g["alumnos"])
    return True


# --- 4. Índices --------------------------------------------------------------------

def verificar_indices(db: Database) -> bool:
    correcto = True
    for coleccion, esperados in INDICES_ESPERADOS.items():
        existentes = {i["name"]: i for i in db[coleccion].list_indexes()}
        for nombre in esperados:
            if nombre not in existentes:
                correcto = False
                logger.error("  %-15s falta el índice %s", coleccion, nombre)
                continue
            indice = existentes[nombre]
            extra = []
            if indice.get("unique"):
                extra.append("único")
            if indice.get("partialFilterExpression"):
                extra.append(f"parcial {dict(indice['partialFilterExpression'])}")
            logger.info("  %-15s %-30s %s", coleccion, nombre, ", ".join(extra))
    return correcto


# --- Programa principal --------------------------------------------------------

def main() -> int:
    parser = argparse.ArgumentParser(description="Verificación de la carga en MongoDB.")
    parser.add_argument("--anyo", help="Año de las consultas de ejemplo "
                                       "(por defecto, el más reciente).")
    args = parser.parse_args()
    configurar_logging()

    def tarea(db: Database) -> bool:
        vacias = colecciones_vacias(db, list(ORIGEN_RAW) + ["cursos_planos"])
        if vacias:
            logger.error("Colecciones vacías (%s): ejecuta antes cargar_mongodb.py, "
                         "aplanar_cursos.py y modulos_con_curso.py", ", ".join(vacias))
            return False
        anyo = args.anyo or max(db.calificaciones.distinct("anyo"))

        resultados = {}
        logger.info("1 · Recuentos (MongoDB frente a raw del Bloque 1)")
        resultados["recuentos"] = verificar_recuentos(db)
        logger.info("2 · Calificaciones de 2º DAM (equivale a find({curso: \"2ºDAM\"}))")
        resultados["curso"] = verificar_calificaciones_curso(db, anyo)
        logger.info("3 · Nota media por grupo en la 2ª evaluación (apartado 04)")
        resultados["nota_media"] = verificar_nota_media_grupo(db, anyo)
        logger.info("4 · Índices")
        resultados["indices"] = verificar_indices(db)

        fallidas = [k for k, ok in resultados.items() if not ok]
        if fallidas:
            logger.error("Verificación con fallos: %s", ", ".join(fallidas))
            return False
        logger.info("Verificación correcta: %d de %d comprobaciones superadas",
                    len(resultados), len(resultados))
        return True

    return ejecutar_con_mongo(tarea, logger)


if __name__ == "__main__":
    raise SystemExit(main())
