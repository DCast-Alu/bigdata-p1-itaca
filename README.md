# Proyecto 1 · Ingesta de datos ITACA

## Descripción y objetivo

Este proyecto ingesta los datos académicos de ITACA (alumnado, cursos, módulos y calificaciones) a partir de sus exportaciones XML. Los deja anonimizados en la zona `raw` del proyecto para procesarlos y visualizarlos en los bloques siguientes.

- **Bloque 1:** ingesta de los XML a JSON anonimizado. Está escrita en Python y solo usa la biblioteca estándar (`xml.etree.ElementTree`, `json`, `hashlib` y `logging`).
- **Bloque 2:** carga de la zona raw en MongoDB y construcción de un modelo documental mixto, pensado para los indicadores del dashboard (apartado 04 «Modelado en MongoDB» y parte A de la práctica «Carga en MongoDB e InfluxDB»). Usa `pymongo`.
- **Bloque 3:** Data Lake en MinIO (S3) con zonas `raw` y `trusted` particionadas por año, compartido con el Proyecto 4 (apartado 05 «Zonas y particionado», práctica 06 «Despliegue de MinIO» y parte A de la práctica 07 «Data Lake de P1 y P4»). Usa `boto3`, `pandas` y `pyarrow`. Sobre él, un **lakehouse con Apache Iceberg**: la tabla `calificaciones` de trusted pasa a ser una tabla Iceberg con upsert, time travel y evolución de esquema (práctica 08 «Lakehouse con Iceberg»). Usa `pyiceberg` con un catálogo SQL (SQLite).

## Arquitectura

```mermaid
graph LR
    A["ITACA<br/>exportaciones XML<br/>data/exportaciones/&lt;curso&gt;/"] --> B["Ingesta (Bloque 1)<br/>ingesta/ingesta_itaca_xml.py<br/>(campos del paso 3 + NIA anonimizado)"]
    B --> C["Zona raw<br/>data/raw/&lt;curso&gt;/&lt;tabla&gt;_&lt;fecha&gt;.json"]
    C --> D["Carga (Bloque 2)<br/>etl/cargar_mongodb.py"]
    D --> E[("MongoDB · base itaca<br/>alumnos · calificaciones<br/>contenidos · cursos")]
    E --> F1["7.1 · etl/aplanar_cursos.py"]
    F1 --> G1[("cursos_planos")]
    G1 --> F2["7.2 · etl/modulos_con_curso.py"]
    E --> F2
    F2 --> G2[("modulos")]
    G2 --> V["Verificación<br/>etl/verificar_mongodb.py"]
    G2 --> H[Procesamiento / indicadores]
    H --> I[Dashboard]
    C --> S["Subida a raw (Bloque 3)<br/>datalake/subir_raw.py"]
    subgraph MINIO["MinIO · bucket datalake (compartido con el P4)"]
        R[("raw/itaca/&lt;tabla&gt;/anyo=&lt;Anyo&gt;/<br/>&lt;tabla&gt;_&lt;fecha&gt;.json")]
        T[("trusted/itaca/&lt;tabla&gt;/anyo=&lt;Anyo&gt;/<br/>part-00000.parquet")]
        RF[("refined/itaca/…<br/>(Bloque 4, Spark)")]
        LK[("lakehouse/itaca/calificaciones/<br/>data/*.parquet + metadata/<br/>(tabla Iceberg)")]
    end
    S --> R
    R --> GT["datalake/generar_trusted.py<br/>JSON → Parquet"]
    GT --> T
    T -.-> RF
    T -->|"anyo=2025"| CT["Lakehouse (Bloque 3, práctica 08)<br/>lakehouse/crear_tabla.py<br/>corregir_nota.py · historial.py<br/>evolucionar_esquema.py"]
    CT --> LK
    CT <--> CAT[("Catálogo SQL<br/>lakehouse/catalogo.db<br/>(SQLite, local)")]
```

MongoDB, mongo-express y MinIO se ejecutan en Docker con [`docker-compose.yml`](docker-compose.yml). El catálogo de Iceberg es un fichero SQLite local; los datos y metadatos de la tabla están en MinIO.

## Fuentes de datos

| | |
|---|---|
| **Origen** | ITACA (Conselleria d'Educació). Exportaciones XML del centro; en la práctica, el dataset de ejemplo del docente, que tiene la misma estructura. |
| **Mecanismo de acceso** | Ficheros XML exportados desde ITACA y copiados a `data/exportaciones/<curso>/`. No hace falta conexión ni credenciales. Los XML **no se suben a Git**. |
| **Cobertura** | Cinco cursos académicos: `2021-22` a `2025-26`. |
| **Frecuencia** | Cargas *batch* puntuales: una exportación por curso académico, que se repite cuando hay cambios (por ejemplo, al cerrar cada evaluación). Cada XML indica su fecha en el atributo `fechaExportacion` de la cabecera. |

Cada XML tiene una cabecera `<centro codigo=… denominacion=… curso="2025" fechaExportacion=…>` y, dentro, un contenedor con un nodo por registro. Los datos van en los atributos de cada nodo. El atributo `curso` de la cabecera (el año de inicio del curso) se guarda como **`Anyo`** en todas las tablas.

Tablas y campos que se ingestan:

| Tabla | Fichero | Campos extraídos |
|---|---|---|
| Alumnos | `alumnos.xml` | `Anyo, NIA, sexo, nacionalidad, provincia, municipio, ensenanza, curso, grupo, turno, linea, modalidad, repite, estado_matricula, tipo_matricula, fecha_matricula, fecha_ingreso_centro` |
| Cursos | `cursos.xml` | `Anyo, codigo, nombre_cas, nombre_val, abreviatura, ensenanza, padre` |
| Contenidos (módulos) | `contenidos.xml` | `Anyo, codigo, nombre_cas, nombre_val, ensenanza, curso` |
| Calificaciones | `calificaciones.xml` | `Anyo, evaluacion, alumno, ensenanza, curso, contenido, bloque_contenido, nota_numerica, tipo_nota` |

El XML de alumnos trae además datos personales: nombre, apellidos, fecha de nacimiento, documento, teléfonos, correos, SIP, expediente, código postal, localidad… **Esos campos no se extraen nunca.** La exportación incluye también `grupos.xml`. No se ingesta, pero se lee para validar que los grupos de los alumnos existen.

Relaciones entre tablas (por curso):

- `calificaciones.alumno` → `alumnos.NIA`
- `calificaciones.(contenido, curso)` → `contenidos.(codigo, curso)`

## Ingesta y anonimización

El script [`ingesta/ingesta_itaca_xml.py`](ingesta/ingesta_itaca_xml.py) recorre cada carpeta de curso, lee las cuatro tablas y escribe un JSON por tabla:

```bash
python ingesta/ingesta_itaca_xml.py
# o con rutas explícitas
python ingesta/ingesta_itaca_xml.py --entrada data/exportaciones --salida data/raw
```

```text
data/raw/
├── 2021-22/
│   ├── alumnos_2026-11-18.json
│   ├── calificaciones_2026-11-18.json
│   ├── contenidos_2026-11-18.json
│   └── cursos_2026-11-18.json
├── ...
└── 2025-26/
    └── ...
```

Cada fichero es una lista de objetos con los campos de la tabla anterior. La fecha del nombre es la de la ingesta, así se distinguen las distintas cargas.

**Anonimización del NIA.** El NIA se sustituye por un SHA-256 truncado a 10 caracteres, la función indicada en el enunciado:

```python
def anonimizar_nia(nia: str) -> str:
    return hashlib.sha256(str(nia).encode()).hexdigest()[:10]
```

Se aplica a `alumnos.NIA` y a `calificaciones.alumno` con la misma función, y el resultado se guarda en caché para que cada NIA se calcule una sola vez. Así las dos tablas siguen relacionadas sin guardar el NIA original. Además, en `alumnos` solo se guardan campos no identificativos.

**Buenas prácticas del script:**

- Registro con `logging` (nivel INFO): qué fichero se procesa, cuántos registros se guardan, avisos y errores.
- Cada XML se lee dentro de un `try/except` (`FileNotFoundError`, `ET.ParseError`, `ValueError`, `OSError`). Si un fichero falla, se registra cuál es y se sigue con el resto. El script termina con código 1 si hubo errores.
- Validación al final (paso 5):
  - todo `alumno` de calificaciones existe en alumnos;
  - todo `contenido` de calificaciones existe en contenidos;
  - todo `grupo` de alumnos existe en `grupos.xml` (los alumnos sin grupo asignado, 54 en total, se cuentan aparte);
  - ningún JSON de salida contiene campos identificativos ni NIA reales.
- Los datos de ITACA (`data/exportaciones/`, `data/raw/`) están en `.gitignore`.

**Limitación conocida:** el hash no lleva sal y el NIA tiene 8 dígitos, así que alguien con tiempo podría revertirlo por fuerza bruta. Para datos reales sería mejor un HMAC con una clave secreta guardada fuera del repositorio. Aquí se usa la función del enunciado para mantener la compatibilidad.

## Almacenamiento en MongoDB

### Puesta en marcha

1. Crear un fichero `.env` en la raíz con la contraseña de MongoDB (está en `.gitignore`):
   ```bash
   MONGO_PASSWORD=<contraseña>
   ```
   Opcionalmente, `MONGO_USER` (por defecto `admin`) y `MONGO_HOST` (por defecto `localhost:27017`).
2. Arrancar los contenedores:
   ```bash
   docker compose up -d     # MongoDB 7 (puerto 27017), mongo-express (http://localhost:8081) y MinIO (Bloque 3)
   docker compose down      # parar; los datos se conservan en el volumen mongo-data
   ```
   Los dos servicios tienen `restart: unless-stopped`: si un contenedor se cae, Docker lo vuelve a arrancar.
3. Instalar las dependencias (`pip install -r requirements.txt`) y ejecutar, en este orden:
   ```bash
   python ingesta/ingesta_itaca_xml.py   # Bloque 1: XML → data/raw
   python etl/cargar_mongodb.py          # raw → alumnos, calificaciones, contenidos, cursos
   python etl/aplanar_cursos.py          # 7.1 → cursos_planos
   python etl/modulos_con_curso.py       # 7.2 → modulos (+ validación del cruce con calificaciones)
   python etl/verificar_mongodb.py       # verificación de la práctica (no modifica nada)
   ```
   `cargar_mongodb.py` acepta una lista de cursos (`python etl/cargar_mongodb.py 2025-26`) y `verificar_mongodb.py` un año (`--anyo 2024`). Los scripts vacían y regeneran sus colecciones, así que se pueden repetir sin duplicar datos. Si se ejecutan en otro orden, avisan de qué hay que lanzar antes.

### Modelo de datos

Se sigue el modelo mixto del enunciado. `calificaciones` es la colección grande y referencia a las demás. `modulos` **embebe** los datos aplanados de su curso (familia, grado, ciclo…), porque es una relación 1:1 y estable que siempre se consulta junta. `alumnos` va aparte, con un documento por matrícula.

```mermaid
erDiagram
    ALUMNOS ||--o{ CALIFICACIONES : "nia + anyo"
    MODULOS ||--o{ CALIFICACIONES : "modulo + anyo + curso"
    ALUMNOS {
        string nia "SHA-256[:10]"
        string anyo
        string curso
        string grupo
        string turno "D / S"
        string estado_matricula "M activa / B baja"
        string otros "sexo, nacionalidad, repite..."
    }
    CALIFICACIONES {
        string nia
        string anyo
        string curso
        string modulo
        int nota "null si no hay nota"
        string evaluacion "1ª, 2ª, FI, EX..."
    }
    MODULOS {
        string anyo
        string curso
        string modulo
        string nombre_modulo
        string ciclo "embebido"
        string primseg "embebido"
        string grado "embebido"
        string familia "embebido"
        array turno "Diurno / Semipresencial"
    }
```

| Colección | Origen | Documentos | Índices |
|---|---|---:|---|
| `alumnos` | `cargar_alumnos()` | 7 193 | `(nia, anyo, curso)` único y parcial (solo `estado_matricula: "M"`); `(nia, anyo)` |
| `calificaciones` | `cargar_calificaciones()` | 106 814 | `(curso, anyo, evaluacion)` y `nia` |
| `contenidos` | `cargar_contenidos()` | 1 688 | `(modulo, anyo, curso)` único |
| `cursos` | `cargar_cursos()` | 413 | `(codigo, anyo)` único |
| `cursos_planos` | `etl/aplanar_cursos.py` (7.1) | 203 | — (colección intermedia) |
| `modulos` | `etl/modulos_con_curso.py` (7.2) | 1 688 | `(modulo, anyo, curso)` único |

`contenidos`, `cursos` y `cursos_planos` son colecciones de trabajo a partir de las que se construye `modulos`. El modelo final para los indicadores son **tres colecciones: `alumnos`, `calificaciones` y `modulos`** (las «3 colecciones» de la práctica).

Transformaciones de la carga respecto a raw:

- Nombres de campo del enunciado: `NIA`/`alumno` → `nia`, `Anyo` → `anyo`, `contenido`/`codigo` → `modulo`, `nombre_cas` → `nombre_modulo`.
- `nota_numerica` (texto) → `nota` (entero, o `null` si viene vacía), para poder filtrar con `$lt: 5` o calcular medias.
- `evaluacion` `"01"`/`"02"` → `"1ª"`/`"2ª"`, como en los ejemplos del enunciado. Los demás códigos de ITACA (FI, EX…) se dejan igual.
- En `alumnos` no hay `fecha_nac` ni ningún otro dato personal, aunque aparezca en el ejemplo del enunciado: esos campos nunca llegan a raw (ver Bloque 1).

### Índices y su justificación

Cada índice responde a una consulta concreta del modelo o a una regla de integridad. Todos se crean en `cargar_mongodb.py`, menos el de `modulos`, que crea `modulos_con_curso.py` al generar la colección. `verificar_mongodb.py` comprueba que existen.

| Colección | Índice | Tipo | Para qué |
|---|---|---|---|
| `calificaciones` | `(curso, anyo, evaluacion)` | compuesto | Los indicadores filtran por curso, año y evaluación (por ejemplo, los suspensos de la 1ª evaluación de un curso). El orden permite usar también solo `curso` o `curso + anyo`. Comprobado con `explain()`: la consulta de verificación por curso y año lo usa (`IXSCAN` sobre `curso_1_anyo_1_evaluacion_1`) |
| `calificaciones` | `nia` | simple | Búsquedas de las notas de un alumno y cruces por alumno |
| `alumnos` | `(nia, anyo, curso)` con `estado_matricula: "M"` | único y parcial | **Integridad:** como mucho una matrícula activa por alumno, año y curso (ver «Adaptaciones») |
| `alumnos` | `(nia, anyo)` | compuesto | El del enunciado, sin `unique`. Lo usa el `$lookup` de `calificaciones` a `alumnos` para sacar el grupo, que no filtra por estado y no puede apoyarse en el índice parcial. Con él, la nota media por grupo pasa de unos 15 s a menos de 1 s |
| `contenidos` | `(modulo, anyo, curso)` | único | Integridad: un contenido por módulo, curso y año. Es el del enunciado |
| `modulos` | `(modulo, anyo, curso)` | único | Integridad y rendimiento del cruce `calificaciones` → `modulos` por esos tres campos |
| `cursos` | `(codigo, anyo)` | único | Integridad del catálogo. Lo usan los `$lookup` `padre` → `codigo` del aplanado |

El enunciado tiene una incoherencia: el apartado 04 define el índice único sobre `contenidos` y la práctica de la página 10 lo pide sobre `modulos`. Se crean los dos.

### Aplanado de cursos (7.1) y modelo mixto (7.2)

En `cursos` cada nodo apunta a su padre (`padre` → `codigo`): **Familia > Grado > Ciclo > Primero/Segundo**. `etl/aplanar_cursos.py` usa la agregación del enunciado: parte de los cursos Primero/Segundo y sube de abajo arriba con tres `$lookup` de la colección sobre sí misma. Cada `$lookup` devuelve un array, que el `$unwind` convierte en objeto. El resultado va a `cursos_planos` con `$out`.

`etl/modulos_con_curso.py` parte de `contenidos` y, con un `$lookup` de dos campos más `$unwind` y `$replaceRoot`/`$mergeObjects`, embebe en cada módulo los datos de su curso aplanado. Después calcula `turno` y guarda el resultado en `modulos` con `$out`. Ejemplo de documento:

```json
{
  "anyo": "2025", "curso": "3315802123", "modulo": "5021",
  "nombre_modulo": "Incidentes de ciberseguridad",
  "familia": "INFORMÁTICA Y COMUNICACIONES", "grado": "CURSO ESPECIALIZACIÓN",
  "ciclo": "CIBERSEGURIDAD EN ENTORNOS DE LAS TECNOLOGÍAS DE LA INFORMACIÓN (LFP)",
  "ciclo_abreviatura": "A2514S", "primseg": "Primero", "curso_abreviatura": "1CES",
  "turno": ["Diurno", "Semipresencial"]
}
```

### Adaptaciones respecto al enunciado

El código del enunciado es una plantilla. Estos son los cambios y su motivo:

| Enunciado | Implementación | Motivo |
|---|---|---|
| Un solo curso académico | Los cinco (`anyo` de `"2021"` a `"2025"`), con `anyo` también en `cursos_planos` | Permite comparar años en el dashboard. Los códigos de curso no se repiten entre años |
| Índice único `alumnos (nia, anyo)` | Único y **parcial** `(nia, anyo, curso)` con `estado_matricula: "M"`, más `(nia, anyo)` sin `unique` | El índice del enunciado es imposible con los datos reales: 114 alumnos tienen varias matrículas en el mismo año (normalmente una de baja, `B`, junto a la activa), y 7 de ellos tienen dos matrículas activas en cursos distintos. Así se conservan todas las matrículas y se garantiza que no haya dos **activas** por alumno, año y curso |
| Lookup 7.2 por `curso` + `grado = ensenanza` | Por `curso` + `anyo` | `grado` es un nombre (`"GRADO MEDIO"`) y `ensenanza` un código (`"5"`, igual en todos los ciclos): nunca coinciden y el lookup no encontraría nada. Se mantiene la forma (`let` con dos campos, `$unwind`, `$replaceRoot`/`$mergeObjects`) |
| `turno` en `modulos` | Array calculado con los turnos de las matrículas activas del curso | Ver el apartado siguiente |
| `fecha_nac` en `alumnos` | No se carga | Es un dato personal (corrección de la P1) |
| Credenciales en el código | `.env` | No subir contraseñas a Git |
| `db.calificaciones.find({curso: "2ºDAM"})` | El curso se resuelve en `cursos_planos` (ciclo «Desarrollo de Aplicaciones Multiplataforma», `primseg: "Segundo"`) y se buscan sus calificaciones por código | En ITACA `curso` es un código numérico (`"3306169702"`) y no existe ningún `"2ºDAM"`; la abreviatura es un genérico `2CFS`. En 2025 hay además dos cursos de 2º DAM (el normal y el LFP). Ver «Verificación» |
| Ficheros `modulos_2026-07-15.json`… | Los `<tabla>_<fecha>.json` del Bloque 1 (el más reciente de cada curso) | La P1 genera `contenidos`, no `modulos`, y la fecha la pone la ingesta |

**El campo `turno`.** Un módulo no tiene turno propio: lo tiene el grupo, y el mismo curso se imparte a la vez en grupos diurnos y semipresenciales (61 de los 169 cursos con alumnos activos). Ni `contenidos` ni `cursos` traen el turno, y la P1 no ingesta `grupos`. La solución es calcularlo en el propio pipeline de `modulos`: un `$lookup` a `alumnos` por `curso + anyo` con `estado_matricula: "M"`, los turnos distintos y su traducción (`D` → `"Diurno"`, `S` → `"Semipresencial"`, como confirman los nombres de los grupos «… SEMI»). El turno del alumno coincide con el de su grupo en 7 137 de 7 139 casos. Resultado:

| `turno` | Módulos |
|---|---:|
| `["Diurno"]` | 806 |
| `["Diurno", "Semipresencial"]` | 521 |
| `["Semipresencial"]` | 76 |
| `[]` (cursos sin alumnos activos ese año, casi todo tutorías y cursos no ofertados) | 285 |

Ventajas del array: se conserva el nombre de campo del enunciado y un documento por `(modulo, anyo, curso)`, así que el índice único sigue valiendo, y `find({turno: "Semipresencial"})` busca dentro del array. Se descartaron dos alternativas:

- sacar el turno de los alumnos con nota en el módulo: deja 424 módulos sin turno y mezcla alumnos de otros cursos con módulos pendientes;
- crear un documento por módulo y turno: rompe el índice único y complica el cruce con `calificaciones`.

Los vacíos se dejan como `[]`, sin inventar un valor.

### Validación y tolerancia a errores

Cada script de modelado valida su resultado antes de terminar:

1. `aplanar_cursos.py`: `cursos_planos` tiene un documento por cada curso Primero/Segundo (203). Un `$unwind` descarta sin avisar los cursos a los que les falta un nivel de la jerarquía, y así no pasa desapercibido.
2. `modulos_con_curso.py`: `modulos` tiene un documento por cada contenido (1 688) y ninguno se queda sin datos de curso. Además, cada una de las 106 814 calificaciones encuentra exactamente un módulo por `modulo + anyo + curso`, que es el cruce que usarán los indicadores.

Los scripts se probaron provocando los fallos típicos (sobre una copia de raw y una base de pruebas):

| Situación | Comportamiento |
|---|---|
| MongoDB parado o contraseña incorrecta | Mensaje claro («¿Está arrancado? Prueba con: docker compose up -d» / «revisa .env») y fin con código 1 |
| Fichero raw ausente o JSON corrupto | Se registra cuál falla y la carga sigue con el resto de ficheros |
| Registro incompleto dentro de un JSON | Se descarta solo ese registro, con aviso, y se carga el resto del fichero |
| Valores duplicados en un índice único | Se indica qué clave choca y se crean los demás índices |
| Carga incompleta antes de modelar | La validación lo detecta (p. ej. «265 módulos no tienen datos de curso») y el script se detiene. Como `$out` reemplaza la colección de forma atómica, si una agregación falla se conserva la versión anterior |
| Scripts en otro orden (p. ej. `modulos_con_curso.py` sin `cursos_planos`) | Avisa de qué script hay que ejecutar antes y termina con código 1 |
| Pérdida de conexión o Ctrl+C a mitad | Mensaje indicando que hay que volver a ejecutar el script |

Todos los mensajes van por `logging`. Los scripts terminan con código 0 si todo fue bien, 1 si hubo cualquier error y 130 si se interrumpen con Ctrl+C. La gestión de errores de conexión está en una sola función (`ejecutar_con_mongo()` de `cargar_mongodb.py`), que comparten los cuatro scripts.

### Verificación (práctica «Carga en MongoDB e InfluxDB», paso 4)

`etl/verificar_mongodb.py` hace las comprobaciones que pide la práctica, sin modificar la base:

| Comprobación | Resultado (2025) |
|---|---|
| Nº de documentos por colección = registros ingestados en el Bloque 1 | ✅ alumnos 7 193, calificaciones 106 814, contenidos 1 688, `modulos` 1 688 (uno por contenido), cursos 413 |
| Calificaciones de 2º DAM (equivalente a `find({curso: "2ºDAM"}).limit(5)`) | ✅ 2 cursos (normal y LFP), 478 calificaciones, primeras 5 mostradas; la consulta usa el índice `curso_1_anyo_1_evaluacion_1` |
| Nota media por grupo en la 2ª evaluación (agregación del apartado 04) | ✅ se ejecuta sin errores: 53 grupos |
| Índices del modelo | ✅ los 7 índices existen |

La agregación de nota media por grupo cruza `calificaciones` con `alumnos` por `nia + anyo`, no por curso: 1 992 calificaciones son de un curso en el que el alumno no tiene matrícula ese año (por ejemplo, módulos pendientes de 1º). Si el alumno tiene varias matrículas ese año, se toma la activa.

## Data Lake en MinIO (Bloque 3)

### Puesta en marcha

1. Añadir a `.env` la contraseña de MinIO (mínimo 8 caracteres; la misma que en el P4). En [`.env.example`](.env.example) están las variables que hacen falta:
   ```bash
   MINIO_PASSWORD=<contraseña>
   ```
2. Arrancar MinIO y crear el bucket:
   ```bash
   docker compose up -d minio                                  # API S3 :9000, consola http://localhost:9001 (usuario admin)
   docker compose run --rm mc admin info local                 # comprobar que responde
   docker compose run --rm mc mb --ignore-existing local/datalake
   docker compose run --rm mc mb --ignore-existing local/datalake/raw
   ```
3. Ejecutar, en este orden:
   ```bash
   python datalake/verificar_conexion.py    # práctica 06: lista buckets, escribe y lee raw/test/hola.txt
   docker compose run --rm mc rm local/datalake/raw/test/hola.txt
   python datalake/subir_raw.py --dry-run   # qué se subiría
   python datalake/subir_raw.py             # data/raw → s3://datalake/raw/itaca/
   python datalake/generar_trusted.py       # raw (desde MinIO) → s3://datalake/trusted/itaca/ en Parquet
   docker compose run --rm mc tree local/datalake
   ```

**Un solo MinIO para el P1 y el P4.** El Data Lake es único: el contenedor (`bigdata-minio`), el volumen (`bigdata-minio-data`) y la red (`bigdata-net`) tienen nombre fijo y el servicio está definido igual en los dos `docker-compose.yml`. El P1 escribe en `raw/itaca/` y `trusted/itaca/`, y el P4 en `raw/urbano/`. Si MinIO ya se arrancó desde el otro proyecto, `docker compose up -d minio` da un conflicto de nombre: es lo esperado, porque ya está corriendo con los mismos datos. Compose avisa además de que la red y el volumen «no se crearon para este proyecto»; no se marcan como `external` para que cualquiera de los dos proyectos pueda crearlos si se arranca primero.

**Cliente `mc`.** Se usa como servicio del compose (`profiles: ["herramientas"]`, no arranca con `up`). El alias `local` se define con la variable `MC_HOST_local`, que lee la contraseña de `.env`, así que no hace falta `mc alias set` y la contraseña no se guarda en ningún fichero. Para escribir los comandos como en el enunciado se puede definir en la shell `mc() { docker compose run --rm mc "$@"; }`.

### Diseño de zonas y particionado (apartado 05, mini-ejercicio)

Diseño para la tabla `calificaciones`. Las otras tres tablas siguen el mismo patrón:

| Zona | Ruta en el bucket `datalake` | Formato | Partición | Quién la genera | Motivo |
|---|---|---|---|---|---|
| raw | `raw/itaca/calificaciones/anyo=2021/calificaciones_2026-11-18.json` | JSON, tal cual sale de la ingesta | `anyo` | `datalake/subir_raw.py` | Copia fiel e inmutable de la fuente: si cambia la lógica, se reprocesa desde aquí |
| trusted | `trusted/itaca/calificaciones/anyo=2021/part-00000.parquet` | Parquet (snappy) | `anyo` | `datalake/generar_trusted.py` (ahora solo cambia el formato; la limpieza la hará Spark en el Bloque 4) | Misma granularidad que raw, en formato columnar y comprimido |
| refined | `refined/itaca/nota_media_por_grupo_modulo/part-00000.parquet` | Parquet | ninguna (o `anyo` si crece) | Spark, Bloque 4 (solo diseño) | Agregado pequeño (un registro por grupo, módulo y año) para el dashboard; particionarlo daría ficheros diminutos |

**Por qué `anyo`.** Los datos de ITACA son por curso académico y todas las consultas previstas (indicadores por curso, comparación entre años, nota media por grupo y módulo) filtran por curso. Con `anyo` Spark solo lee la carpeta del curso que se pide (*partition pruning*), y cada partición tiene un tamaño razonable (un fichero por tabla y año, de 14 KB a 6 MB en JSON).

**Por qué no `fecha`.** El P4 sí particiona por `fecha=AAAA-MM-DD`, porque su recolector captura cada hora y sus consultas son diarias. En el P1 los datos llegan una vez por curso: particionar por fecha (de matrícula o de evaluación) repartiría cada curso en cientos de ficheros diminutos (*small files problem*) y no ayudaría a las consultas, que no filtran por día.

**Valor de `anyo`.** Es el campo `Anyo` del propio dato, el año de inicio del curso que viene en la cabecera del XML: `anyo=2021` es el curso 2021-22 y `anyo=2025` el 2025-26. El apartado 05 escribe `anyo=2025-2026`, pero se ha preferido el valor del dato por dos motivos:

- la partición coincide con la columna `Anyo` del Parquet, y el script comprueba que todos los registros del fichero la tienen igual y que cuadra con la carpeta del curso;
- en el Bloque 4, Spark no distingue mayúsculas en los nombres de columna, así que la partición `anyo` y la columna `Anyo` se tratan como la misma. Con `anyo=2021-2022` tendrían valores distintos.

**Árbol de zonas y particiones** (`docker compose run --rm mc tree local/datalake/raw/itaca local/datalake/trusted/itaca`, resumido):

```
datalake/
├─ raw/
│  ├─ itaca/                                   ← P1 (este proyecto)
│  │  ├─ alumnos/        anyo=2021 … anyo=2025/alumnos_2026-11-18.json
│  │  ├─ calificaciones/ anyo=2021 … anyo=2025/calificaciones_2026-11-18.json
│  │  ├─ contenidos/     anyo=2021 … anyo=2025/contenidos_2026-11-18.json
│  │  └─ cursos/         anyo=2021 … anyo=2025/cursos_2026-11-18.json
│  └─ urbano/                                  ← P4 (particionado por fecha=AAAA-MM-DD)
├─ trusted/
│  └─ itaca/
│     ├─ alumnos/        anyo=2021 … anyo=2025/part-00000.parquet
│     ├─ calificaciones/ anyo=2021 … anyo=2025/part-00000.parquet
│     ├─ contenidos/     anyo=2021 … anyo=2025/part-00000.parquet
│     └─ cursos/         anyo=2021 … anyo=2025/part-00000.parquet
├─ refined/                                    ← Bloque 4 (Spark)
└─ lakehouse/
   └─ itaca/calificaciones/  data/ + metadata/  ← tabla Iceberg (práctica 08)
```

### Scripts

| Script | Práctica | Qué hace |
|---|---|---|
| [`datalake/comun.py`](datalake/comun.py) | — | Cliente boto3 (`endpoint_url`, usuario `admin`, contraseña de `.env`, `signature_version="s3v4"`, `region_name="us-east-1"`) y comprobación del bucket con mensajes claros |
| [`datalake/verificar_conexion.py`](datalake/verificar_conexion.py) | 06 | Lista los buckets, escribe `raw/test/hola.txt` y lo lee de vuelta |
| [`datalake/subir_raw.py`](datalake/subir_raw.py) | 07 A, paso 1 | Sube `data/raw/<curso>/<tabla>_<fecha>.json` a `raw/itaca/<tabla>/anyo=<Anyo>/` sin modificarlo (`upload_file`). Si el objeto ya está y es idéntico (tamaño y MD5), lo salta; si existe con otro contenido, **no lo sobrescribe**. Opción `--dry-run` |
| [`datalake/generar_trusted.py`](datalake/generar_trusted.py) | 07 A, paso 2 | Lee cada JSON **desde la zona raw de MinIO**, lo convierte a Parquet con pandas + pyarrow y lo escribe en `trusted/itaca/<tabla>/anyo=<Anyo>/part-00000.parquet`. Sin limpieza. Relee cada Parquet para validarlo y saca la comparativa de tamaños. Repetirlo sobrescribe solo trusted |

### Adaptaciones respecto al enunciado

| Enunciado | Implementación | Motivo |
|---|---|---|
| Imagen `minio/minio:latest` | `pgsty/minio:RELEASE.2026-08-04T00-00-00Z` | MinIO retiró `minio/minio` y `minio/mc` de Docker Hub en septiembre de 2026 y quay.io exige autenticación, así que `latest` ya no se puede descargar. `pgsty/minio` es el fork comunitario del mismo código (AGPLv3), con versión fijada; acepta las mismas variables (`MINIO_ROOT_USER`, `MINIO_ROOT_PASSWORD`) y el mismo `command` |
| `mc` instalado en el equipo y `mc alias set local …` | Servicio `mc` del compose (`pgsty/mc:RELEASE.2026-11-12T00-00-00Z`) con `MC_HOST_local` | El binario oficial ya no se puede descargar (dl.min.io responde 410). Así no se instala nada y la contraseña no queda guardada en `~/.mc` |
| `anyo=2025-2026` (ejemplo del apartado 05) | `anyo=2025` (campo `Anyo` del dato) | Ver «Valor de `anyo`» |
| Tablas `modulos`, `grupos` y `horas` en el árbol del apartado 05 | `alumnos`, `calificaciones`, `contenidos` y `cursos` | Son las cuatro tablas que genera la ingesta del Bloque 1 (paso 3 de la P1); `contenidos` hace el papel de `modulos` |
| `calificaciones.parquet` (árbol del apartado 05) | `part-00000.parquet` | Es el nombre que usan Spark y el ejemplo del P4 en trusted; así el Bloque 4 puede escribir en las mismas rutas sin cambiar la convención |
| Anonimizar en una zona posterior | Los datos ya llegan anonimizados a raw | El apartado 05 lo admite como excepción cuando los datos sensibles no pueden estar ni en raw. Es el caso del NIA y los datos personales del alumnado (corrección de la P1) |

### Validación y tolerancia a errores

Todos los scripts usan `logging`, capturan las excepciones concretas (`ClientError`, `ConnectionError` de botocore, `S3UploadFailedError`, `OSError`, `ValueError`/`JSONDecodeError`, `ArrowException`) y terminan con código 0 si todo fue bien, 1 si hubo cualquier error y 130 con Ctrl+C. Un fichero que falla se registra y se sigue con el resto.

**Pruebas de fallo.** Se provocó cada fallo y se comprobaron el mensaje y el código de salida. Los que tocan datos se hicieron sobre una copia de `data/raw` en otra carpeta, nunca sobre los datos reales ni escribiendo en el bucket:

| Caso | Cómo se provocó | Resultado |
|---|---|---|
| Falta la contraseña | Sin `MINIO_PASSWORD` en `.env` | «Falta MINIO_PASSWORD. Añádela a …/.env (ver .env.example)», código 1 |
| Contraseña incorrecta | `MINIO_PASSWORD=incorrecta123` | «MinIO rechaza las credenciales: revisa MINIO_PASSWORD en .env», código 1 |
| MinIO parado | `docker stop bigdata-minio` | «No se puede conectar con MinIO en http://localhost:9000. ¿Está arrancado? → docker compose up -d minio», código 1 (en `subir_raw.py` y en `generar_trusted.py`) |
| MinIO inaccesible | `MINIO_ENDPOINT=http://localhost:9999` | El mismo mensaje, código 1 |
| No hay datos de entrada | Carpeta `data/raw` inexistente | «No existe …/data/raw. Ejecuta antes la ingesta del Bloque 1», código 1 |
| Fichero modificado con el mismo nombre que uno de raw | Copia de `cursos_2026-11-18.json` de 2025-26 con un valor cambiado | No se sobrescribe: «ya existe en raw con otro contenido. La zona raw es inmutable», código 1 |
| JSON roto | `contenidos` cortado a 500 bytes | «no se sube: Expecting property name…»; se sigue con el resto, código 1 |
| `Anyo` que no cuadra con la carpeta | `alumnos` de 2025-26 copiado en la carpeta 2024-25 | «Anyo=2025 no coincide con la carpeta del curso (2024)»; no se sube, código 1 |
| Faltan tablas en un curso | Carpeta de curso con solo algunas tablas | Aviso con las tablas que faltan |
| Fallo de MinIO a mitad de una subida | Simulado: `upload_file` lanza `S3UploadFailedError` | Se registra ese fichero y se sigue, código 1; no queda nada a medias en raw |
| Fallo de pyarrow en una partición | Simulado: la conversión de `cursos anyo=2021` lanza `ArrowTypeError` | Se registra esa partición y se convierten las otras 4, código 1 |

**Repetibilidad.** Si se repite `subir_raw.py`, salen 0 subidos y 20 saltados, con código 0: ni se duplica ni se sobrescribe nada. Si se repite `generar_trusted.py`, se sobrescriben los mismos 20 Parquet (siguen siendo 20 objetos) y raw no se toca.

**Validación del resultado.**

- Los 20 Parquet de trusted se compararon **valor a valor** con sus JSON de origen y son idénticos: mismas filas, mismas columnas y mismos valores, todos como texto.
- `generar_trusted.py` relee cada Parquet de MinIO nada más escribirlo y comprueba sus filas y columnas.
- `subir_raw.py` comprueba que todos los registros de un fichero tienen el mismo `Anyo` y que coincide con su carpeta.

**Cadena completa y entorno.**

- Ejecutada desde cero en orden (`verificar_conexion.py` → `subir_raw.py` → `generar_trusted.py`), los tres scripts terminan con código 0.
- `requirements.txt` se instaló en un entorno virtual nuevo (Python 3.9.6) sin conflictos (`pip check`). Esta prueba destapó un error: `python-dateutil==3.0.0` chocaba con botocore, que exige una versión menor que la 3. Se corrigió fijando la 2.9.0.post0 y las dependencias de boto3.
- El Bloque 2 sigue funcionando con la red nueva `bigdata-net`: `etl/verificar_mongodb.py` pasa 4 de 4 comprobaciones.

## Lakehouse con Iceberg (Bloque 3, práctica 08)

La tabla `calificaciones` del curso 2025-26 (`trusted/itaca/calificaciones/anyo=2025/`) se convierte en una tabla **Apache Iceberg**, `itaca.calificaciones`. Sobre ella se simula la corrección de una nota tras una reclamación (upsert), se recupera la nota anterior (time travel) y se añade una columna sin reescribir los datos (evolución de esquema).

### Puesta en marcha

Con MinIO arrancado y la zona trusted generada (ver «Data Lake en MinIO»):

```bash
pip install -r requirements.txt               # incluye pyiceberg[sql-sqlite,pyarrow]==0.10.0
python lakehouse/catalogo.py                  # paso 1: catálogo y namespace itaca
python lakehouse/crear_tabla.py               # paso 2: tabla desde el Parquet de trusted (snapshot inicial)
python lakehouse/consultar.py                 # paso 3: calificaciones del alumno de la reclamación
python lakehouse/corregir_nota.py             # paso 4: upsert 8 → 9
python lakehouse/historial.py                 # paso 5: snapshots y time travel
python lakehouse/evolucionar_esquema.py       # paso 6: columna revisada
python lakehouse/crear_tabla.py --recrear     # para repetir la práctica desde cero
```

**Catálogo.** `SqlCatalog("itaca_catalog")` con `uri=sqlite:///lakehouse/catalogo.db` y `warehouse=s3://datalake/lakehouse/`. El SQLite solo guarda, por cada tabla, la ruta de su `metadata.json` actual; todo lo demás (esquema, snapshots, manifiestos y Parquet) está en MinIO:

```
datalake/lakehouse/itaca/calificaciones/
├─ data/        Parquet de datos (el original y los que escribe cada cambio)
└─ metadata/    NNNNN-<uuid>.metadata.json (una versión por cada cambio de la tabla),
                snap-<id>-….avro (lista de manifiestos de cada snapshot) y <uuid>-mN.avro (manifiestos)
```

`catalogo.db` no se versiona (`.gitignore`): es un estado local, como el volumen de MinIO. Si se pierde, `crear_tabla.py --recrear` borra los ficheros de la tabla en `lakehouse/` y la vuelve a crear desde trusted. Es válido para practicar en local; en el Bloque 4 habrá que pasar a un catálogo compartido (REST o Hive Metastore) para que Spark vea la misma tabla.

### Scripts

| Script | Paso | Qué hace |
|---|---|---|
| [`lakehouse/catalogo.py`](lakehouse/catalogo.py) | 1 | Abre el catálogo y crea el namespace `itaca`. Antes comprueba MinIO con `datalake/comun.py`, para que «MinIO parado» o «contraseña mal» den un mensaje claro y no un error de red de pyarrow. Define la clave del upsert y la calificación que se corrige |
| [`lakehouse/crear_tabla.py`](lakehouse/crear_tabla.py) | 2 | Lee el Parquet de trusted de MinIO, crea la tabla con su esquema y hace `append` (snapshot inicial). Comprueba que la tabla devuelve las mismas filas y columnas que el Parquet. Si la tabla ya tiene datos no los vuelve a añadir; `--recrear` empieza de cero |
| [`lakehouse/consultar.py`](lakehouse/consultar.py) | 3 | `load_table` + `scan(row_filter=…)` con las calificaciones de un alumno (`--alumno`) en el snapshot actual o en otro (`--snapshot`) |
| [`lakehouse/corregir_nota.py`](lakehouse/corregir_nota.py) | 4 | `upsert(correccion, join_cols=CLAVE)` de la calificación reclamada, de 8 a 9, con su `tipo_nota`. Comprueba antes que la clave es única y después que hay 1 fila actualizada, 0 insertadas y el mismo total |
| [`lakehouse/historial.py`](lakehouse/historial.py) | 5 | Recorre `tabla.history()` con la operación y las cifras de cada snapshot, y consulta la calificación en el snapshot inicial (`scan(snapshot_id=…)`) y en el actual. Falla si la nota no ha cambiado |
| [`lakehouse/evolucionar_esquema.py`](lakehouse/evolucionar_esquema.py) | 6 | `update_schema().add_column("revisada", BooleanType(), required=False)`. Mide el tiempo y comprueba que los ficheros de datos y el snapshot son los mismos antes y después, y que la columna sale nula |

### Adaptaciones respecto al enunciado

| Enunciado | Implementación | Motivo |
|---|---|---|
| Columnas `nia`, `anyo`, `curso`, `modulo`, `nota`, `evaluacion` | `alumno`, `Anyo`, `curso`, `contenido`, `nota_numerica`, `evaluacion` (+ `ensenanza`, `bloque_contenido`, `tipo_nota`) | Son las columnas reales de la exportación de ITACA que llevan raw y trusted desde el Bloque 1. `alumno` es el NIA seudonimizado y `contenido` hace el papel de `modulo` |
| `join_cols=["nia", "anyo", "curso", "modulo", "evaluacion"]` | `["Anyo", "alumno", "curso", "contenido", "evaluacion"]` | La misma clave con los nombres reales |
| Alumno `a1b2c3d4e5`, `2ºDAM`, `M07`, 1.ª evaluación, nota 8.5 → 9.0 | Alumno `867dc5ba44`, curso `3306170521`, módulo `028100`, evaluación `01`, nota `8` → `9` | El ejemplo del enunciado no existe en los datos. Se eligió una calificación real con un 8 en la 1.ª evaluación cuya clave es única. En ITACA las notas son enteras |
| `nota` numérica (`9.0`) | `nota_numerica` como texto (`"9"`) | En trusted todas las columnas son texto (no se tipa hasta Spark, Bloque 4). Iceberg exige que la fila de corrección tenga el mismo esquema que la tabla |
| Solo se cambia la nota | Se cambian `nota_numerica` y `tipo_nota` | `tipo_nota` es el código ITACA de la nota (146988244 = 8, 146988217 = 9). Si solo se cambiara la nota, la fila quedaría incoherente. El código se saca de los propios datos |
| Partición `anyo=2025-2026`, fichero `calificaciones.parquet` | `anyo=2025/part-00000.parquet` | Es la convención de la zona trusted (ver «Data Lake → Adaptaciones») |
| Descarga a `/tmp/calificaciones.parquet` | Se lee en memoria (`get_object` + `pa.BufferReader`) | No deja ficheros temporales y funciona igual en cualquier sistema |
| `pip install "pyiceberg[sql-sqlite,pyarrow,s3fs]"` | `pyiceberg[sql-sqlite,pyarrow]==0.10.0`, sin `s3fs` | pyiceberg accede a S3 a través de pyarrow (`PyArrowFileIO`), así que `s3fs` no hace falta. Además, `s3fs` trae `aiobotocore`, que fija su propia versión de `botocore` y chocaría con la de `boto3` |
| `create_table_if_not_exists` | `table_exists` → `load_table` o `create_table` | `create_table_if_not_exists` escribe un `metadata.json` antes de descubrir que la tabla existe, y deja un fichero huérfano en MinIO en cada ejecución (comprobado) |

**Duplicados de trusted.** La clave `Anyo + alumno + curso + contenido + evaluacion` no es única en trusted: 494 filas de 2025-26 la comparten con otra, porque trusted aún no se limpia (Bloque 4). Un upsert sobre una clave repetida fundiría esas filas en una, así que `corregir_nota.py` se niega si la clave no identifica exactamente una fila. Cuando Spark quite los duplicados, la clave será única.

### Validación y tolerancia a errores

Igual que en el Data Lake: `logging`, excepciones concretas (`NoSuchTableError`, `CommitFailedException`, `ClientError`/`BotoCoreError` de MinIO, `OSError` de pyarrow y `SQLAlchemyError` del catálogo) y códigos de salida 0, 1 y 130.

| Caso | Cómo se provocó | Resultado |
|---|---|---|
| Contraseña incorrecta | `MINIO_PASSWORD=incorrecta` en los cinco scripts | «MinIO rechaza las credenciales: revisa MINIO_PASSWORD en .env», código 1 |
| MinIO parado | `docker stop bigdata-minio` | «No se puede conectar con MinIO en http://localhost:9000. ¿Está arrancado?», código 1 |
| La tabla no existe | `catalogo.db` movido a otra carpeta | «No existe la tabla itaca.calificaciones. Créala con: python lakehouse/crear_tabla.py», código 1 (consultar, corregir, historial y esquema) |
| No hay trusted de ese año | `crear_tabla.py --anyo 1999` | «No existe s3://datalake/trusted/…/anyo=1999/part-00000.parquet. Genera antes la zona trusted», código 1 |
| Snapshot inexistente | `consultar.py --snapshot 123` | «La tabla no tiene el snapshot 123», código 1 |
| Clave repetida en trusted | Corrección de una calificación duplicada (alumno `014ce3bf84`, módulo `0437`, evaluación `02`) | «La clave (…) tiene 2 filas en la tabla; tiene que ser exactamente 1», código 1, sin tocar la tabla |

**Repetibilidad.**

- Al repetir `crear_tabla.py`, no se vuelven a cargar las filas y avisa: «ya existe con 25944 filas… no se vuelve a cargar para no duplicar».
- Al repetir `corregir_nota.py`, dice «La nota ya está corregida (9); no se hace nada» y no crea ningún snapshot.
- Al repetir `evolucionar_esquema.py`, ve que la columna ya existe y solo comprueba.
- La cadena completa desde cero (`crear_tabla.py --recrear` → `corregir_nota.py` → `historial.py` → `evolucionar_esquema.py`) termina con código 0.

**Entorno.** `requirements.txt` (con pyiceberg y sus dependencias fijadas) se instaló en un entorno virtual nuevo con Python 3.9.6: `pip check` sin conflictos y `historial.py` con código 0.

## Bitácora de prácticas

### Bloque 1 · P1: Ingesta de datos ITACA (XML)

**Proceso seguido**

1. Análisis de los XML: estructura `<centro>` → contenedor → nodos con atributos. Se identificaron los campos de cada tabla y las relaciones entre ellas (ver «Fuentes de datos»).
2. Script `ingesta/ingesta_itaca_xml.py`: extrae los campos del paso 3, toma `Anyo` de la cabecera, anonimiza el NIA y guarda `data/raw/<curso>/<tabla>_<fecha>.json`.
3. Ejecución sobre los cinco cursos y validación de claves y de datos identificativos.

**Resultado** (ejecución del 18/11/2026; 20 ficheros, 0 errores):

| Curso | alumnos | cursos | contenidos | calificaciones |
|---|---:|---:|---:|---:|
| 2021-22 | 1 341 | 70 | 265 | 18 906 |
| 2022-23 | 1 411 | 71 | 278 | 20 324 |
| 2023-24 | 1 445 | 68 | 260 | 19 130 |
| 2024-25 | 1 465 | 94 | 372 | 22 510 |
| 2025-26 | 1 531 | 110 | 513 | 25 944 |

Salida del script (resumida):

```text
INFO    Procesando curso 2021-22
INFO    Guardado data/raw/2021-22/alumnos_2026-11-18.json (1341 registros)
INFO    Guardado data/raw/2021-22/cursos_2026-11-18.json (70 registros)
INFO    Guardado data/raw/2021-22/contenidos_2026-11-18.json (265 registros)
INFO    Guardado data/raw/2021-22/calificaciones_2026-11-18.json (18906 registros)
INFO    2021-22: claves coherentes (alumnos y contenidos de calificaciones existen)
INFO    2021-22: todos los grupos de alumnos existen en grupos.xml (0 alumnos sin grupo asignado)
...
WARNING 2023-24: 188 calificaciones (9 alumnos distintos) referencian alumnos que no están en alumnos
...
INFO    Comprobado: ningún fichero de salida contiene datos identificativos ni NIA reales
INFO    Ingesta terminada: 20 ficheros generados, 0 errores, 1 avisos
```

Ejemplo de registro de `alumnos` (NIA anonimizado, sin datos personales):

```json
{"Anyo": "2025", "NIA": "0d5788cc76", "sexo": "M", "nacionalidad": "804", "provincia": "46",
 "municipio": "213", "ensenanza": "5", "curso": "3306169702", "grupo": "2CFSR", "turno": "S",
 "linea": "1", "modalidad": "COM", "repite": "2", "estado_matricula": "M", "tipo_matricula": "",
 "fecha_matricula": "10/07/2025", "fecha_ingreso_centro": "01/09/2024"}
```

**Decisiones tomadas**

- **Anonimización:** además de hashear el NIA, en `alumnos` solo se guardan los campos del paso 3. Así ningún dato identificativo directo (nombre, apellidos, documento, contacto…) llega a `raw`. Una primera versión guardaba `nombre`, y eso anulaba la anonimización; se corrigió tras la revisión del profesor.
- **`Anyo`:** se toma del atributo `curso` de la cabecera del XML (por ejemplo `2025`), no del nombre de la carpeta.
- **Un JSON por tabla y por curso**, con la fecha de ingesta en el nombre del fichero.
- **Incidencia en los datos de origen:** en 2023-24 hay 188 calificaciones (de 9 alumnos) cuyo alumno no aparece en `alumnos.xml`. Se mantienen en `raw`, que debe reflejar la fuente tal cual, y el script lo avisa con un *warning*. Se tratarán en la fase de procesamiento.

### Bloque 2 · Modelado y carga en MongoDB (apartado 04 y práctica «Carga en MongoDB e InfluxDB», parte A)

**Proceso seguido**

1. Docker con MongoDB 7 y mongo-express (`docker-compose.yml`), con la contraseña en `.env`.
2. Análisis de los datos para elegir el modelo: la jerarquía de cursos está completa en los cinco años, todos los contenidos cuelgan de un curso Primero/Segundo y los códigos de curso no se repiten entre años. Al revisar los datos aparecieron los problemas del índice de `alumnos` y del `turno`, que se consultaron con el profesor.
3. `etl/cargar_mongodb.py`: carga de raw con las funciones del enunciado (`cargar_contenidos()`, `cargar_alumnos()`, `cargar_calificaciones()`) y `cargar_cursos()`, más los índices.
4. `etl/aplanar_cursos.py` (7.1) y `etl/modulos_con_curso.py` (7.2), con los nombres de los entregables de la práctica, y validación del cruce con `calificaciones`.
5. `etl/verificar_mongodb.py`: verificación del paso 4 de la práctica y justificación de los índices.
6. Pruebas de robustez provocando los fallos típicos (ver «Validación y tolerancia a errores»).

**Resultado de la carga** (cinco cursos, 0 errores):

![Salida de etl/cargar_mongodb.py](docs/img/b2-carga-mongodb.png)

**Aplanado de cursos (7.1):** 203 cursos Primero/Segundo con su ciclo, grado y familia:

![Salida de etl/aplanar_cursos.py](docs/img/b2-aplanar-cursos.png)

**Modelo mixto (7.2):** 1 688 módulos con el curso embebido, el reparto de turnos y las 106 814 calificaciones cruzadas con su módulo:

![Salida de etl/modulos_con_curso.py](docs/img/b2-modulos-con-curso.png)

**Verificación de la práctica:** recuentos, calificaciones de 2º DAM con el índice que usa, nota media por grupo e índices:

![Salida de etl/verificar_mongodb.py](docs/img/b2-verificacion.png)

**Calificaciones de 2º DAM en mongo-express**, la consulta de verificación con datos:

![Calificaciones de 2º DAM en mongo-express](docs/img/b2-verificacion-mongo-express.png)

**Documento de `modulos` en mongo-express**, con los datos del curso embebidos y `turno` como array:

![Documento de modulos en mongo-express](docs/img/b2-modulos.png)

**Índices de `alumnos`** (`db.alumnos.getIndexes()` en mongosh): el único parcial y el `(nia, anyo)`. Se probó que el parcial rechaza una segunda matrícula activa del mismo alumno, año y curso, y que admite una de baja:

![Índices de alumnos](docs/img/b2-indices.png)

**Decisiones tomadas**

- **Cinco cursos académicos**, no uno, para poder comparar años en el dashboard.
- **Índice de `alumnos` único y parcial** sobre las matrículas activas, en lugar del `(nia, anyo)` único del enunciado, que los datos no permiten. El profesor dejó elegir la solución; se escogió la que conserva todas las matrículas (también las bajas, útiles para la limpieza de datos) y a la vez garantiza la unicidad de las activas.
- **`turno` como array calculado en Mongo.** El profesor lo planteó como una complicación puesta adrede para resolverla nosotros. Ver «El campo `turno`».
- **Lookup 7.2 por `curso + anyo`**, porque el del enunciado compara campos de distinto tipo.
- **Un script por entregable**, con los nombres de la práctica: `cargar_mongodb.py`, `aplanar_cursos.py` y `modulos_con_curso.py`, más `verificar_mongodb.py` para la verificación. En una primera versión el 7.1 y el 7.2 iban juntos; se separaron para seguir la lista de entregables.
- **Índice `(nia, anyo)` además del parcial**, porque el cruce de calificaciones con alumnos lo necesita (ver «Índices y su justificación»).

**Dudas abiertas** (consultadas con el profesor, sin respuesta todavía). No afectan al modelo, pero sí a los indicadores:

- Qué significan los códigos de evaluación distintos de `01`/`02` (FI, EX, FO, PO, P1…).
- Si la nota 0 significa «no presentado». En la 2ª evaluación de 2025 son el 15 % de las notas. Si es así, habría que excluirlas de las medias.

### Bloque 3 · Data Lake en MinIO (apartado 05, práctica 06 y práctica 07, parte A)

**Proceso seguido**

1. Diseño de zonas y particionado de `calificaciones` (mini-ejercicio del apartado 05). Ver «Diseño de zonas y particionado».
2. Despliegue de MinIO en Docker (práctica 06) con volumen persistente y la contraseña en `.env`. Como la imagen del enunciado ya no existe, se usa el fork `pgsty/minio` con versión fijada (ver «Adaptaciones»).
3. Creación del bucket `datalake` y verificación desde Python con `datalake/verificar_conexion.py`.
4. Subida de la zona raw (`datalake/subir_raw.py`): 20 ficheros, 4 tablas × 5 cursos, particionados por `anyo`.
5. Generación de la zona trusted en Parquet (`datalake/generar_trusted.py`), leyendo desde MinIO.
6. Pruebas de idempotencia y de fallos (ver «Validación y tolerancia a errores»).

**Data Lake desplegado.** Consola web de MinIO (http://localhost:9001) con el bucket `datalake` y el objeto de prueba de `verificar_conexion.py`, que después se borró con `mc rm`:

![Bucket datalake en la consola de MinIO](docs/img/b3-minio-bucket.png)

**Verificación de la conexión desde Python** (práctica 06): lista los buckets, escribe `raw/test/hola.txt` y lo lee de vuelta:

![Salida de datalake/verificar_conexion.py](docs/img/b3-verificar-conexion.png)

**Subida a raw.** Primera ejecución: 20 subidos. La segunda, en la captura, demuestra que se puede repetir sin duplicar ni sobrescribir: 0 subidos y 20 saltados.

![Segunda ejecución de datalake/subir_raw.py](docs/img/b3-subir-raw.png)

| Tabla | 2021 | 2022 | 2023 | 2024 | 2025 | Total registros |
|---|---:|---:|---:|---:|---:|---:|
| alumnos | 1 341 | 1 411 | 1 445 | 1 465 | 1 531 | 7 193 |
| cursos | 70 | 71 | 68 | 94 | 110 | 413 |
| contenidos | 265 | 278 | 260 | 372 | 513 | 1 688 |
| calificaciones | 18 906 | 20 324 | 19 130 | 22 510 | 25 944 | 106 814 |

**Zona trusted.** 20 Parquet, uno por tabla y año, con las mismas filas y columnas que el JSON:

![Salida de datalake/generar_trusted.py](docs/img/b3-generar-trusted.png)

**Árbol de las zonas del P1** (`docker compose run --rm mc tree local/datalake/raw/itaca local/datalake/trusted/itaca`): las cuatro tablas con sus cinco particiones `anyo=` en raw y en trusted. Las líneas verdes del principio son de `mc`, que crea su configuración en cada contenedor nuevo:

![mc tree del Data Lake](docs/img/b3-mc-tree-p1.png)

**Comparativa de tamaño raw (JSON) frente a trusted (Parquet)**, en bytes (salida de `generar_trusted.py`, coincide con `mc du --depth 3`):

| Tabla | raw · JSON | trusted · Parquet | Reducción |
|---|---:|---:|---:|
| alumnos | 3 096 284 | 178 318 | −94,2 % |
| cursos | 86 736 | 38 985 | −55,1 % |
| contenidos | 353 844 | 65 313 | −81,5 % |
| calificaciones | 25 481 376 | 400 889 | −98,4 % |
| **Total** | **29 018 240** (27,7 MiB) | **683 505** (667 KiB) | **−97,6 %** |

El Parquet ocupa unas 42 veces menos sin perder un solo dato. Hay tres motivos:

- **El JSON repite los nombres de campo en cada registro** y lleva la sangría de `indent=2`. En `calificaciones` de 2025, los valores son solo el 17,5 % del fichero; el resto son nombres de campo, comillas y espacios. Parquet guarda el esquema una sola vez.
- **Almacenamiento por columnas con codificación por diccionario y RLE.** Las columnas de `calificaciones` tienen muy pocos valores distintos: `Anyo` es constante, y `evaluacion`, `ensenanza`, `tipo_nota` y `curso` se repiten miles de veces. Parquet guarda cada valor distinto una vez y luego solo índices, y además comprime con snappy. Por eso es la tabla que más se reduce (−98,4 %).
- **`cursos` es la que menos se reduce** (−55 %): tiene pocas filas (70–110 por año) y nombres de ciclo largos y casi todos distintos, así que el diccionario ayuda poco, y la cabecera y los metadatos de cada Parquet (unos pocos KB) pesan mucho en un fichero tan pequeño.

En la práctica, Spark leerá en el Bloque 4 menos de 1 MB en lugar de casi 28 MB y, al ser columnar, solo las columnas que use.

**Zona raw del P4 y tabla de huecos.** El mismo bucket guarda la zona `raw/urbano/` del Proyecto 4, particionada por `fecha=AAAA-MM-DD` (ver «Por qué no `fecha`»). La tabla de huecos de su recogida está en el README del P4: [bigdata-p4-valencia · Huecos de la recogida](https://github.com/DCast-Alu/bigdata-p4-valencia#huecos-de-la-recogida).

**Decisiones tomadas**

- **Imagen `pgsty/minio` con versión fijada** en lugar de `minio/minio:latest`, que ya no se puede descargar (ver «Adaptaciones»).
- **`anyo=<Anyo>` (2021…2025)** en lugar de `anyo=2021-2022`, para que la partición coincida con la columna del dato.
- **Un único MinIO compartido con el P4**: mismo contenedor, volumen, red y bucket, con un prefijo por proyecto (`itaca` y `urbano`).
- **La zona raw no se sobrescribe nunca**: la idempotencia se comprueba con el tamaño y el MD5 (el ETag de MinIO, subiendo sin *multipart*). Si un fichero local cambia con el mismo nombre, se avisa y no se sube.
- **trusted solo cambia el formato.** No se limpian duplicados, nulos ni tipos, como pide el enunciado: las columnas siguen siendo texto igual que en raw, y las 188 calificaciones huérfanas de 2023-24 siguen ahí. Eso lo hará Spark en el Bloque 4.
- **Si una partición de raw tiene varias ingestas** (`<tabla>_<fecha>.json` con fechas distintas), `generar_trusted.py` usa la más reciente y lo avisa, para no duplicar filas en trusted. Ahora hay una sola por partición.
- **Versionado del bucket desactivado**: el P4 regenera su registro y el P1 regenera trusted; con versionado se acumularían versiones de todo. La inmutabilidad de raw la garantizan los scripts.

#### Lakehouse con Iceberg (práctica 08)

**Proceso seguido**

1. Catálogo SQL de pyiceberg (SQLite local) con el *warehouse* en `s3://datalake/lakehouse/` y namespace `itaca` (`lakehouse/catalogo.py`).
2. Tabla `itaca.calificaciones` creada desde `trusted/itaca/calificaciones/anyo=2025/part-00000.parquet`: 25 944 filas y 9 columnas, todas texto (`lakehouse/crear_tabla.py`).
3. Consulta de las 21 calificaciones del alumno de la reclamación (`lakehouse/consultar.py`).
4. Corrección de la nota con un upsert: módulo `028100`, 1.ª evaluación, de 8 a 9 (`lakehouse/corregir_nota.py`).
5. Historial de snapshots y time travel a la versión anterior (`lakehouse/historial.py`).
6. Columna `revisada` añadida sin reescribir datos (`lakehouse/evolucionar_esquema.py`).
7. Pruebas de fallo y de repetición (ver «Lakehouse → Validación y tolerancia a errores»).

**Creación de la tabla.** El esquema se copia del Parquet de trusted y el `append` genera el snapshot inicial:

![Salida de lakehouse/crear_tabla.py](docs/img/b3-iceberg-crear-tabla.png)

**Corrección de la nota (upsert).** Una fila actualizada, ninguna insertada y el mismo total de filas:

![Salida de lakehouse/corregir_nota.py](docs/img/b3-iceberg-corregir-nota.png)

**Historial de snapshots** (salida de `historial.py`):

| # | Snapshot | Operación | Filas añadidas / borradas | Ficheros de datos | Total |
|---|---|---|---|---|---|
| 0 | `8971310702581415387` | `append` (carga inicial) | +25 944 / −0 | +1 / −0 | 25 944 filas en 1 fichero |
| 1 | `6614188370079059028` | `overwrite` (upsert, parte 1) | +25 943 / −25 944 | +1 / −1 | 25 943 filas en 1 fichero |
| 2 | `3876437357567682216` | `append` (upsert, parte 2) | +1 / −0 | +1 / −0 | 25 944 filas en 2 ficheros |

Un upsert de una sola fila genera **dos snapshots**. pyiceberg trabaja en modo *copy-on-write*: el `overwrite` reescribe el Parquet sin la fila antigua (25 943 filas) y el `append` añade un Parquet nuevo con la fila corregida. Los dos se confirman en la misma transacción, así que ningún lector ve nunca la tabla con 25 943 filas. El Parquet original no se borra: el snapshot 0 lo sigue usando, y por eso el time travel funciona. Hasta que se haga un `expire_snapshots`, el historial ocupa el espacio de las dos versiones (≈ 95 KB más).

**Time travel: la nota antes y después de la corrección.** En el snapshot inicial es un 8 (`tipo_nota` 146988244) y en el actual, un 9 (146988217):

![Time travel con lakehouse/historial.py](docs/img/b3-iceberg-historial.png)

**Evolución de esquema.** La columna `revisada` se añade en 0,043 s. El snapshot actual y los dos ficheros de datos son los mismos antes y después: solo se ha escrito un `metadata.json` nuevo con el esquema ampliado. Las 25 944 filas devuelven `revisada` nula, porque sus Parquet no tienen esa columna e Iceberg relaciona las columnas por id de campo (`10: revisada`), no por posición:

![Salida de lakehouse/evolucionar_esquema.py](docs/img/b3-iceberg-esquema.png)

**Ficheros de la tabla en MinIO** (`docker compose run --rm mc tree --files local/datalake/lakehouse`): 3 Parquet en `data/` (el original, el reescrito sin la fila y el de la fila corregida) y en `metadata/` un `metadata.json` por cada cambio (creación, carga, upsert y esquema), con sus manifiestos. Las líneas verdes del principio son de `mc`, que crea su configuración en cada contenedor nuevo:

![Ficheros de la tabla Iceberg en MinIO](docs/img/b3-iceberg-mc-tree.png)

**Reflexión: el mismo caso solo con ficheros Parquet sueltos.** Corregir una nota en `trusted/itaca/calificaciones/anyo=2025/part-00000.parquet` sin Iceberg obligaría a:

- **Reescribir el fichero entero a mano**: leer las 25 944 filas, cambiar una y volver a escribirlas. Es el mismo trabajo que hace el `overwrite` de Iceberg, pero sin ninguna garantía.
- **Renunciar a la atomicidad.** Mientras se sobrescribe el objeto, un lector (Spark, el dashboard) puede leer el fichero viejo o fallar. Si la partición tuviera varios ficheros, podría ver una mezcla de versiones. Iceberg cambia de versión con un único puntero en el catálogo: o todo o nada.
- **Montar la trazabilidad por nuestra cuenta.** Para saber cuál era la nota antes de la reclamación habría que copiar el fichero viejo con otro nombre (`part-00000_2026-12-03.parquet`…) y llevar un registro aparte de qué copia corresponde a cada cambio, cuándo y por qué. El versionado del bucket guardaría versiones de cada objeto, pero no de la tabla entera: con varios ficheros no sabríamos qué versiones de cada uno iban juntas. Iceberg da todo eso con `history()` y `scan(snapshot_id=…)`, con la fecha y la operación de cada cambio.
- **Gestionar los cambios de esquema.** Añadir `revisada` supondría reescribir todos los Parquet con la columna nueva, o dejar ficheros con esquemas distintos y fiarse de que cada lector los fusione bien (`mergeSchema` en Spark). En Iceberg es un cambio de metadatos de milisegundos.
- **Evitar choques entre procesos.** Si dos procesos corrigen notas a la vez, el último que escribe borra el cambio del otro sin avisar. Iceberg detecta el conflicto al confirmar (`CommitFailedException`) y el script lo captura.

Con unos 25 000 registros, reescribir un fichero es barato. Lo que de verdad cuesta es la trazabilidad, la consistencia para los lectores y la gestión del esquema, y eso es justo lo que aporta la capa de tabla de Iceberg sobre los mismos Parquet.

**Decisiones tomadas**

- **Columnas y clave reales de ITACA** en lugar de las del ejemplo (ver «Lakehouse → Adaptaciones»), y una calificación real para la reclamación.
- **Se corrige también `tipo_nota`**, que en ITACA codifica la nota.
- **No se corrige una clave repetida**: trusted todavía tiene duplicados y un upsert los fundiría.
- **Scripts idempotentes**: repetir `crear_tabla.py` no duplica filas, repetir `corregir_nota.py` no crea snapshots y `--recrear` deja la tabla como recién creada, sin ficheros huérfanos.
- **El catálogo SQLite no se versiona**: se regenera desde trusted. En el Bloque 4 se pasará a un catálogo compartido para leer la misma tabla desde Spark.
- **Solo el curso 2025-26**, como pide el enunciado. `crear_tabla.py --anyo` permite cargar otro año de trusted.
