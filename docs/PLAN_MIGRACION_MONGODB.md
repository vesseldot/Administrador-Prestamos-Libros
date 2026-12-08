# Plan de migración de Redis a MongoDB

**Fase 13: auditoría y planificación.** Este documento es una **propuesta**. Nada de lo que describe está implementado: el código, los datos, ChromaDB y el modelo de embeddings siguen exactamente como en el commit `de0918f`.

| Dato | Valor |
|---|---|
| Fecha | 7 de diciembre de 2026 |
| Versión auditada | `de0918f` (`main`, `develop` y `feature/portadas` en GitHub) |
| Objetivo | Sustituir Redis por MongoDB **por completo**, conservar las funcionalidades y dejar ChromaDB solo como motor de búsqueda semántica |
| Estado | Aprobado con ajustes el 7 de diciembre de 2026 (sección 0). Etapa 1 completada: `docs/migracion/ETAPA1_PREPARACION.md`. Especificación de referencia: `docs/REQUISITOS_PROFESOR.md` |

---

## 0. Decisiones aprobadas (7 de diciembre de 2026)

Estas decisiones **prevalecen** sobre las propuestas originales de las secciones siguientes, que ya se corrigieron donde había contradicción.

| Tema | Decisión |
|---|---|
| Modelo | **BGE-M3 ya se evaluó** frente a Qwen3 con las mismas 60 consultas: precisión, *recall*, español, sinopsis de más de 128 tokens, latencia, memoria, dimensión y longitud real (`docs/migracion/ETAPA2_MONGODB.md`, sección 5). **Qwen3-Embedding-0.6B** (float16 en GPU) **sigue como modelo activo provisional**: no se reconvierten sus pesos ni se reconstruye ChromaDB. BGE-M3 queda como alternativa evaluada. La selección definitiva debe ser un modelo distinto al usado en clase, que sigue pendiente de identificar (sección 12) |
| Cifrado | Se mantienen **cifrados los 13 campos** actuales con AES-256-GCM (auditado: `docs/migracion/ETAPA1_PREPARACION.md`, sección 4). El texto cifrado se guarda como **string** (`v2:` + base64), lo que respeta los tipos del profesor. Validación semántica en Python antes de cifrar y `$jsonSchema` para la estructura, los campos obligatorios y los tipos |
| Redis | Conservar la posibilidad de recuperar sus datos: no se elimina, sobrescribe ni inicializa. Hay respaldo independiente y no se migra nada automáticamente. La aplicación final no dependerá de Redis |
| MongoDB | **Community 9.0.8 como servicio nativo de Windows** (`MongoDB-Biblioteca`), instalado y verificado en la etapa 2. Escucha solo en `127.0.0.1:27018`, con *replica set* `rs0` y autenticación con `keyFile` (sección 5.1). El contenedor `mongodb` del puerto 27017 es ajeno al proyecto y no se toca. Docker como alternativa opcional. Cualquier instalación o cambio de servicio se anuncia antes de ejecutarlo |
| Tipos | `anio` int, `paginas` int, `calificacion` float, `disponible` bool, `telefono` string, `codigo_postal` string y `fecha_nacimiento` string `YYYY-MM-DD` (no se convierte a `date` sin autorización del profesor) |
| Arquitectura | Separación por capas intacta y API pública de servicios; los cambios de contrato se coordinan con @miasmee. Libros, personas y préstamos en MongoDB; sinopsis vectorizadas e ids en ChromaDB; portadas desde Open Library; fotografías personales cifradas en MongoDB (fase posterior) |
| Sinopsis | Se aplica la interpretación de la sección 5.2: la ficha en MongoDB tiene los 13 campos de la tabla del profesor y la sinopsis vive en ChromaDB. No se cambiará sin acuerdo |
| Sincronización | *Outbox* en la colección operacional **`chroma_outbox`** (sección 11.4). Los huérfanos se detectan, se reportan y se limpian de forma segura; no se importan |
| Demostración | `python demo_interfaz.py` sigue funcionando **en memoria**, sin MongoDB ni modelo. No sirve como evidencia de transacciones ni validaciones |
| Pruebas | MongoDB real en *replica set* para la integración y ChromaDB aislado para la sincronización. `explain()` con datos suficientes, sintéticos si hace falta, sin forzar índices |
| Portadas | Open Library con **caché local**; en MongoDB, solo las referencias y metadatos (sin binarios); imagen predeterminada cuando no hay portada (sección 14.1) |
| Fotografías personales | Captura remota con QR desde el teléfono, en una **fase posterior** e independiente (etapa 17), con sus propias pruebas de seguridad |
| Git | Rama `feature/mongodb-chroma-migration` desde `de0918f`. Nada se publica ni se confirma sin revisión |

---

## 1. Resumen ejecutivo

- **Alcance del cambio.** Redis aparece en 13 archivos Python, 4 de ellos dedicados (`db_redis.py`, `db_catalogo.py`, `db_personas.py`, `db_prestamos.py`, unas 700 líneas). También aparece en las pruebas, en `docker-compose.yml`, `requirements.txt`, `.env.example`, la interfaz y más de 20 documentos. La lógica de negocio y la API que usa la interfaz están bien aisladas: la migración se concentra en la capa de datos y en `servicios.py`.
- **Arquitectura propuesta.**
  - MongoDB guarda las colecciones `libros`, `personas` y `prestamos`, con validación JSON Schema creada desde Python.
  - Los préstamos usan transacciones multidocumento.
  - Hay índices únicos y compuestos, y una agregación `$lookup` para las personas con préstamos activos.
  - ChromaDB guarda **solo** `id`, sinopsis y vector.
- **Sincronización.** Se propone el patrón *transactional outbox*. Cada cambio de MongoDB registra en la misma transacción la operación pendiente para ChromaDB, y la aplicación la aplica y la reintenta hasta que se completa. Así no quedan registros huérfanos ni inconsistencias silenciosas.
- **Modelo de embeddings.** Qwen3-Embedding-0.6B cumple los requisitos (contexto de 32 768 tokens, multilingüe, Apache-2.0) y ya se midió en el proyecto: 90 % de acierto en primer lugar. Como no consta qué modelo se vio en clase, se evaluó **BAAI/bge-m3** (8192 tokens, 1024 dimensiones, MIT) con el mismo conjunto de consultas. **Actualización (etapa 2):**
  - Qwen3 sigue como modelo activo provisional y BGE-M3 como alternativa evaluada.
  - `pruebagpu.ipynb`, donde aparece Qwen3, fue un experimento propio del equipo y no material de clase.
  - Falta identificar el modelo de clase para cerrar la selección.
- **Seguridad.** Se conserva el cifrado AES-256-GCM de los 13 campos personales, guardando el texto cifrado como string (`v2:` + base64). Así se respetan los tipos del profesor sin dejar ningún campo en claro. El cifrado explícito de MongoDB (CSFLE) se documenta como alternativa investigada.
- **Requisitos de entorno.**
  - Al redactar el plan, MongoDB **no estaba instalado** y había que configurarlo como *replica set*, porque las transacciones no funcionan en un servidor independiente. **Actualización (etapa 2):** se instaló como servicio nativo en `127.0.0.1:27018` con `rs0` y se verificaron transacciones reales (sección 5.1).
  - Al redactar el plan, `pymongo` no estaba instalado. **Actualización (etapa 2):** PyMongo 4.20.2 funciona en el entorno virtual; todavía no figura en `requirements.txt`.
  - `mongomock` no admite transacciones, así que las pruebas necesitarán un MongoDB real.
- **Plan.** 16 etapas pequeñas y verificables (sección 17). Redis convive con MongoDB hasta la etapa 14, donde se elimina por completo.

---

## 2. Diagnóstico de la arquitectura actual

### 2.1 Estado de Git

| Elemento | Situación |
|---|---|
| Rama actual | `feature/portadas`, sin cambios pendientes |
| GitHub | `main`, `develop` y `feature/portadas` en `de0918f`. Ramas de colaboradores ya integradas: `mejoras-interfaz-visual` (PR #2) y `memoria-modelos` (PR #3) |
| Trabajo pendiente de colaboradores | Ninguno: no hay commits en GitHub posteriores a `de0918f` |
| Ramas locales desactualizadas | `main` (en `d081657`) y `develop` (en `9624f94`). Hay que actualizarlas antes de crear la rama de migración |
| *Stash* | Vacío |

### 2.2 Estructura y tamaño

55 archivos Python versionados (10 029 líneas), 15 archivos de pruebas (167 pruebas) y la documentación en `docs/`.

```mermaid
flowchart LR
    UI["Interfaz Tkinter<br/>ui/ (7 vistas)"] -->|API pública| SV["servicios.py<br/>ServicioBiblioteca"]
    SV --> RD["db_catalogo · db_personas<br/>db_prestamos · db_redis"]
    SV --> CR["db_libros<br/>GestorLibros"]
    SV --> PO["portadas.py"]
    CR --> MO["modelos · gestor_modelos"]
    RD --> R[("Redis<br/>base 2, prefijo bib:")]
    CR --> C[("ChromaDB<br/>chroma_db/")]
    PO --> F[("portadas/<br/>archivos JPEG")]
```

### 2.3 Entorno verificado el 7 de diciembre de 2026

| Componente | Situación |
|---|---|
| Python | 3.14.6 en `../.venv` |
| Redis | No respondía (Docker Desktop detenido). El 23 de noviembre la base 2 tenía 419 llaves `bib:` |
| MongoDB | **No instalado** al hacer este diagnóstico: no había `mongod` ni `mongosh` en el `PATH`, ni servicio de Windows ni carpeta en `C:\Program Files\MongoDB`. *Actualización:* instalado en la etapa 2 (sección 5.1) |
| PyMongo | No instalado al hacer este diagnóstico. Última versión publicada: 4.20.2. *Actualización:* 4.20.2 instalado en `../.venv` en la etapa 2 |
| Docker | CLI 29.9.2 instalado |
| ChromaDB real | 2 colecciones de 200 documentos (Qwen3 de 1024 dimensiones y MiniLM de 384), ambas **sin** la revisión del modelo anotada |
| GPU | NVIDIA RTX 4060 Laptop |

### 2.4 Fortalezas que conviene conservar

- La interfaz solo usa la API pública de `ServicioBiblioteca`, y `tests/test_arquitectura.py` lo verifica. Si la API conserva su forma, la interfaz apenas cambia.
- Las reglas de negocio y las validaciones viven en Python (`validaciones.py`, `servicios.py`), no en la base de datos.
- El cifrado de los datos personales (`seguridad.py`) es independiente del motor de almacenamiento.
- ChromaDB, el modelo y su descarga (`db_libros.py`, `modelos.py`, `gestor_modelos.py`) no dependen de Redis.

---

## 3. Inventario de Redis

### 3.1 Dependencias, configuración e instalación

| Elemento | Ubicación | Responsabilidad actual | Sustituto en MongoDB |
|---|---|---|---|
| `redis>=5.0` | `requirements.txt` | Cliente de Redis | `pymongo` (4.20.2 probado en la etapa 2; se añade a `requirements.txt` en la etapa 3) |
| `fakeredis>=2.23` | `requirements.txt` | Redis en memoria para pruebas y demostración | Pruebas: MongoDB real en *replica set* con base temporal. Demostración: datos ficticios en memoria, sin MongoDB (D9) |
| `REDIS_HOST`, `REDIS_PORT`, `REDIS_DB`, `REDIS_PASSWORD`, `REDIS_USUARIO`, `REDIS_SSL`, `REDIS_PREFIJO`, `REDIS_TIMEOUT` | `config.py`, `.env.example` | Conexión, espacio de nombres y tiempo de espera | `MONGODB_URI` (incluye host, puerto, usuario, TLS y `replicaSet`), `MONGODB_DB` y `MONGODB_TIMEOUT` |
| `REDIS_BIND` | `docker-compose.yml` | Interfaz donde publica el contenedor | `MONGODB_BIND` |
| Servicio `redis:8-alpine` | `docker-compose.yml` | Redis opcional con AOF | Servicio `mongo` con *replica set* de un nodo |
| Validación de `REDIS_PREFIJO` | `config.validar()` | Que el prefijo termine en `:` | Validación de `MONGODB_DB` y de la URI |
| Instrucciones | README, `docs/INSTALACION.md`, `docs/MANTENIMIENTO.md` | Instalar y diagnosticar Redis | Instalar MongoDB y configurar el *replica set* |

### 3.2 Llaves y estructuras de datos

Todas las llaves llevan el prefijo `bib:` y se construyen en `db_redis.Llaves`.

| Llave | Tipo | Contenido | Operaciones | Sustituto en MongoDB |
|---|---|---|---|---|
| `libro:{id}` | HASH | 12 campos de la ficha, `disponible`, fechas | `HSET`, `HGETALL`, `HGET` | Documento de `libros` |
| `libros` | SET | Ids de todos los libros | `SADD`, `SREM`, `SMEMBERS`, `SCARD` | La propia colección (`find`, `count_documents`) |
| `idx:isbn:{isbn}` | STRING | Id del libro dueño del ISBN | `GET`, `SET`, `DEL` (en transacción) | Índice **normal** `{isbn_normalizado: 1}`: con D8 varios ejemplares comparten ISBN, así que no hay «dueño» único |
| `libro:{id}:prestamo_activo` | STRING | Préstamo activo del libro | `SET`, `EXISTS`, `DEL` | Consulta sobre `prestamos` con índice multiclave `libros.libro_id` |
| `persona:{id}` | HASH | 13 campos cifrados, `tipo_usuario`, `correo_hash`, consentimiento, fechas | `HSET`, `HGETALL`, `HSETNX` | Documento de `personas` |
| `personas` | SET | Ids de personas | `SADD`, `SREM`, `SMEMBERS`, `SCARD` | La propia colección |
| `persona:contador` | STRING | Último número de persona | `INCR` | Colección `contadores` con `find_one_and_update` + `$inc` |
| `idx:correo:{hmac}` | STRING | Id de la persona dueña del correo | `SET NX`, `EXISTS`, `DEL` | Índice **único** `{correo_hash: 1}` |
| `persona:{id}:prestamos_activos` | SET | Préstamos activos de la persona | `SADD`, `SREM`, `SCARD` | Contador `prestamos_activos` en la persona más la consulta a `prestamos` |
| `persona:{id}:historial` | ZSET | Préstamos de la persona por fecha | `ZADD`, `ZREVRANGE` | `prestamos.find({persona_id}).sort(fecha_prestamo, -1)` |
| `prestamo:contador` | STRING | Último número de préstamo | `INCRBY` | Colección `contadores` |
| `prestamo:{id}` | HASH | Préstamo de **un** libro | `HSET`, `HGETALL` | Documento de `prestamos` con varios libros (sección 6) |
| `prestamos:activos` | SET | Préstamos activos | `SADD`, `SREM`, `SMEMBERS` | Consulta `estado ∈ {activo, parcial}` con índice |
| `prestamos:todos` | ZSET | Todos los préstamos por fecha | `ZADD`, `ZREVRANGE`, `ZCARD` | Consulta ordenada y `count_documents` |
| `personas_con_prestamo` | SET | Personas con algún préstamo activo | `SADD`, `SREM`, `SMEMBERS` | Agregación `$lookup` (sección 10) |
| `actividad` | LIST | Últimos 100 eventos en JSON | `LPUSH`, `LTRIM`, `LRANGE` | Colección *capped* `actividad` (máximo 100 documentos) |
| `sync:pendientes` | SET | Libros pendientes de sincronizar con Chroma | `SADD`, `SREM`, `SMEMBERS`, `SCARD` | Colección `chroma_outbox` (sección 11) |
| `meta:esquema` | STRING | Versión del esquema | `SETNX` | Colección `meta` |

### 3.3 Módulos, clases y funciones

| Módulo | Elementos | Responsabilidad | Qué hacer |
|---|---|---|---|
| `db_redis.py` (150 líneas) | `conectar_redis`, `preparar_base`, `Llaves`, `RegistroActividad`, `ErrorBaseOcupada`, `marca_tiempo` | Conexión, comprobación de la base, nombres de llaves, bitácora | Sustituir por un módulo de MongoDB: conexión, comprobación de la base, esquemas, índices, contadores y bitácora |
| `db_catalogo.py` (143) | `CatalogoRedis`: `guardar` (`WATCH` sobre id e ISBN), `guardar_lote`, `obtener`, `obtener_varios`, `listar`, `eliminar`, `restaurar`, `dueno_isbn`, `contar_disponibles` | Libros en Redis | Reescribir contra `libros`, conservando los nombres de los métodos para no tocar `servicios.py` más de lo necesario |
| `db_personas.py` (218) | `GestorPersonas`: `registrar` (`INCR` + `SET NX`), `actualizar`, `obtener`, `listar`, `buscar`, `eliminar`, `exportar_datos`, `migrar_cifrado_heredado`; `PersonaNoEncontrada` | Personas cifradas | Reescribir el almacenamiento; el cifrado y las validaciones se conservan |
| `db_prestamos.py` (196) | `GestorPrestamos`: `prestar` y `devolver` (transacciones `WATCH/MULTI`), `activos_de`, `historial_de`, `activo_de_libro`, `activos`, `recientes`, `contar_*`, `personas_con_prestamo`, `cupo_disponible` | Préstamos con historial | Reescribir con transacciones de MongoDB y el nuevo modelo de préstamo |
| `servicios.py` | `crear` (conecta Redis), `_marcar_pendiente`, `estadisticas` (`sync_pendientes`), `revisar_sincronizacion`, `reparar_sincronizacion`, `importar_huerfanos`, `descripcion_conexion`, `redis_disponible`, `info_sistema` (`SCAN`, `INFO`), `describir_error` (errores de Redis) | Coordinación y API | Adaptar. `redis_disponible` pasa a `base_disponible` (cambio de API; ver D14) |
| `main.py` | Captura `redis.AuthenticationError`, `ConnectionError` y `TimeoutError`; mensajes de arranque; registro «Redis db N» | Arranque | Errores de PyMongo y mensajes de MongoDB |
| `verificar.py` | Comprobación de conexión y de llaves ajenas | Diagnóstico | Comprobación de MongoDB, del *replica set* y de los esquemas |
| `demo_interfaz.py` | `fakeredis.FakeRedis`, prefijo `demo:` | Demostración sin servicios | Repositorios en memoria con datos ficticios, sin MongoDB ni modelo; no sirve como evidencia de transacciones (D9) |

### 3.4 Operaciones atómicas que hay que reproducir

| Garantía actual | Mecanismo en Redis | Mecanismo en MongoDB |
|---|---|---|
| ISBN único | `WATCH` sobre `libro:{id}` e `idx:isbn` | **No se reproduce (D8):** el ISBN identifica la edición y puede repetirse entre ejemplares. Lo único es `id` (índice único; `DuplicateKeyError` se traduce a `ValueError`) |
| Correo único | `SET NX` sobre el índice ciego | Índice único sobre `correo_hash` |
| Ids consecutivos | `INCR` y `INCRBY` | `find_one_and_update({"_id": "persona"}, {"$inc": {"valor": 1}}, upsert=True)` |
| Préstamo todo o nada, límite de 3 y un libro sin dos préstamos | `WATCH` sobre la persona, sus activos, los libros y sus marcadores, más `MULTI/EXEC` | Transacción multidocumento con escrituras condicionales (sección 7) |
| Devolución atómica | `WATCH` + `MULTI/EXEC` | Transacción multidocumento |
| Bitácora acotada | `LPUSH` + `LTRIM` | Colección *capped* |

### 3.5 Interfaz

| Archivo | Dependencia |
|---|---|
| `ui/app.py` | Indicador «● Redis conectado» (`servicio.redis_disponible()`), categoría de error `redis`, mensaje «Revisando sincronización Redis ↔ Chroma» |
| `ui/vistas/configuracion.py` | Tarjeta «Redis ↔ ChromaDB», botón «Importar documentos huérfanos», textos «Libros en Redis…», filas de Sistema con `redis_host`, `redis_port`, `redis_db`, `redis_version`, `prefijo`, `llaves_propias` y `esquema` |
| `ui/vistas/libros.py` | Mensajes «Libro actualizado en Redis y ChromaDB» y «Se borrará de Redis…» |

La interfaz pertenece a @miasmee (CODEOWNERS): sus cambios se coordinan con ella (D14).

### 3.6 Pruebas, scripts y documentación

- **Pruebas:**
  - Sustituyen Redis o dependen de él: `conftest.py` (fixture `redis_falso` con fakeredis), `test_demo.py`, `test_integracion_real.py` (Redis real con prefijo `prueba_integracion:`), `test_config.py` (variables `REDIS_*`) y `test_api_interfaz.py` (excepciones de Redis).
  - Leen o alteran directamente las estructuras de Redis: `test_personas.py` (`hgetall` y `hset` para comprobar el cifrado y simular una alteración) y `test_prestamos.py` (cambia `fecha_limite` con `hset`).
  - `test_arquitectura.py` prohíbe `redis` y `fakeredis` en la interfaz; esa regla deberá cambiarse por `pymongo`.
- **Integración continua:** el paso «Ejecutar pruebas (sin Redis…)» de `.github/workflows/pruebas.yml`.
- **Documentación con menciones a Redis:**
  - `docs/GUIA_ESTUDIO_PROYECTO.md` (99), `ANALISIS_PROYECTO.md` (50), `docs/GUIA_TECNICA_COLABORADORES.md` (47);
  - `docs/ARQUITECTURA.md` e `INTEGRACION.md` (34 cada uno), `docs/INSTALACION.md` (29), `docs/FLUJOS_DATOS.md` (27), `PRUEBAS.md` (23), `docs/MANTENIMIENTO.md` (21);
  - con menos menciones: el README, `docs/SEGURIDAD.md`, el informe de limpieza, `GITHUB_PUBLICACION.md`, `CONTRIBUTING.md`, `docs/CONTRIBUCION.md`, `docs/MODELO_SEMANTICO.md` y las plantillas de `.github/`.

---

## 4. Inventario de ChromaDB

| Elemento | Situación actual |
|---|---|
| Cliente | `chromadb.PersistentClient(path=BIBLIOTECA_CHROMA_PATH)`, por defecto `chroma_db/`, con telemetría desactivada |
| Colecciones | Una por modelo, `libros_<clave>`. Hoy hay dos reales: `libros_qwen3_embedding_0_6b` y `libros_paraphrase_multilingual_minilm_l12_v2`, de 200 documentos cada una |
| Configuración | Distancia coseno (HNSW) y `embedding_function=None`: los vectores los calcula la aplicación |
| `ids` | El `id` del libro (por ejemplo `libro07`), el mismo que en Redis |
| `documents` | La sinopsis, **único lugar donde se guarda** |
| `metadatas` | Copia de 12 campos de la ficha: `isbn`, `titulo`, `autor`, `anio`, `editorial`, `genero`, `tema`, `idioma`, `pasta`, `paginas`, `calificacion` y `disponible` |
| `embeddings` | 1024 dimensiones con Qwen3 y 384 con MiniLM |
| Metadatos de colección | `modelo` y `dimensiones`. Las colecciones nuevas anotan además `revision`, pero las dos existentes no la tienen |
| Operaciones (`GestorLibros`) | `agregar` (`upsert` por lotes), `actualizar`, `actualizar_metadatos`, `eliminar`, `obtener`, `obtener_varios`, `restaurar`, `buscar` (`query`), `ids`, `todos`, `contar`, `cambiar_modelo` con memoria por modelo |
| Relación con Redis | Comparten el `id`. Redis manda sobre la ficha y la disponibilidad, y Chroma recibe una copia de los metadatos. La sincronización compara ids y metadatos. `importar_huerfanos` reconstruye fichas a partir de los metadatos de Chroma |

### 4.1 Qué se conserva y qué se adapta

| Parte | Decisión | Motivo |
|---|---|---|
| Una colección por modelo, coseno, `embedding_function=None` | Se conserva | No depende de Redis |
| `ids` = `id` del libro | Se conserva | Es el vínculo exigido con MongoDB |
| `documents` = sinopsis | Se conserva | La especificación pide que Chroma guarde la sinopsis |
| `metadatas` por documento | **Se eliminan** | La especificación exige que Chroma guarde **solo** la sinopsis vectorizada y el identificador |
| `actualizar_metadatos` | Desaparece | Ya no habrá metadatos que mantener; un cambio de ficha deja de tocar Chroma |
| `revisar_sincronizacion` | Se adapta | Comparará ids y operaciones pendientes, no metadatos |
| `importar_huerfanos` | Se sustituye | Sin metadatos no se puede reconstruir una ficha desde Chroma; los huérfanos solo se podrán eliminar, tras confirmación |
| Memoria por modelo (`_sincronizar_coleccion`) | Se adapta | Hoy actualiza metadatos de los vectores reutilizados; ese paso desaparece |
| Metadatos de colección (`modelo`, `dimensiones`, `revision`) | Se conservan | Describen la colección, no los libros. Si se interpreta la regla de forma estricta, pueden pasar a la colección `meta` de MongoDB (D2) |
| Datos reales | Migración única | Rehacer las colecciones sin metadatos. Las colecciones existentes recalcularán sus vectores una vez porque no tienen la revisión anotada |

---

## 5. Diseño de MongoDB

### 5.1 Despliegue

- **MongoDB Community Server 9.0.8**, instalado en la etapa 2, con mongosh 2.14.3. Base de datos dedicada, `biblioteca` por defecto (`MONGODB_DB`).
- **Replica set obligatorio**, aunque sea de un solo nodo (`rs0`), porque las transacciones no funcionan en un servidor independiente ([documentación de MongoDB](https://www.mongodb.com/docs/manual/core/transactions-production-consideration/)). En desarrollo basta un nodo; la documentación recomienda varios para producción.
- **Configuración efectiva (etapa 2):**

  | Parámetro | Valor |
  |---|---|
  | Servicio de Windows | `MongoDB-Biblioteca`, inicio automático, cuenta `NT AUTHORITY\NETWORK SERVICE` |
  | Dirección y puerto | `127.0.0.1:27018` (solo este equipo). El 27017 pertenece al contenedor `mongodb`, ajeno al proyecto, que no se toca (D15) |
  | *Replica set* | `rs0`, con un miembro `127.0.0.1:27018` en estado PRIMARY |
  | Autenticación | `authorization: enabled` y `keyFile`. Usuarios `app_biblioteca` (`readWrite` en `biblioteca` y en la base desechable de verificación) y `admin_biblioteca` (`root`). Credenciales en `secrets/mongodb_biblioteca.json`, excluido de Git |
  | Archivos | Binarios en `C:\Program Files\MongoDB\`. Datos, registro, `mongod.cfg` y `keyfile` en `C:\ProgramData\MongoDB-Biblioteca\` |
  | Verificación | `migracion/verificar_mongodb.py`: 15 de 15 comprobaciones, con transacciones confirmadas, abortadas y con error sin cambios parciales |

- **Conexión:** `MONGODB_URI`, por ejemplo `mongodb://127.0.0.1:27018/biblioteca?replicaSet=rs0&authSource=admin`. El usuario y la contraseña de `app_biblioteca` nunca se escriben en Git. La preferencia de lectura es `primary`, obligatoria dentro de las transacciones. La aplicación empieza a usarla en la etapa 3.
  - **Implementado en la etapa 3:** no se crearon `MONGODB_URI` ni `MONGODB_DB`. Host, puerto, *replica set*, base y usuarios se leen del archivo de credenciales que ya existía (`secrets/mongodb_biblioteca.json`), y la contraseña se pasa a PyMongo como argumento, nunca dentro de una URI. Solo se añadió `MONGODB_TIMEOUT` (`db_mongo.py`, `docs/migracion/ETAPA3_MONGODB.md`, sección 2).
- **Protección de datos ajenos** (sustituye al prefijo y a `ErrorBaseOcupada`): al arrancar, si la base contiene colecciones y no tiene el documento `meta` de la aplicación, la aplicación se niega a usarla.
- **Instalación en Windows:**
  - **Servicio nativo (opción ejecutada):** ZIP oficial con su huella SHA-256 verificada (no el MSI, que crea un servicio en 27017), servicio propio y `mongod.cfg` con `net.bindIp: 127.0.0.1`, `net.port: 27018`, `replication.replSetName: rs0` y `security`. El *replica set* y los usuarios se crean con `migracion/inicializar_mongodb.py`. El procedimiento completo está en `docs/migracion/ETAPA2_MONGODB.md`.
  - **Docker (alternativa opcional):** `mongo` con `--replSet rs0` en el `docker-compose.yml`, que sustituye al de Redis, con un paso de inicialización. Se publicaría solo en `127.0.0.1` y en un puerto que no choque con los contenedores existentes.

### 5.2 Colección `libros`

| Campo | Tipo BSON | Reglas (las mismas que `validar_libro`) |
|---|---|---|
| `id` | string | Patrón `^[A-Za-z0-9_-]{1,40}$`, único. Es el vínculo con ChromaDB |
| `isbn` | string | ISBN-10 o ISBN-13 **tal como se escribió** (con guiones o espacios). El dígito de control se valida en Python. *Propuesta original: normalizado y único; cambió con D8* |
| `isbn_normalizado` | string | Auxiliar calculado y validado en Python (sin guiones ni espacios), con índice **normal, no único** (D8). No se expone en la API |
| `titulo`, `autor` | string | 1 a 200 caracteres |
| `anio` | int | De 1 al año próximo |
| `editorial` | string | 1 a 120 caracteres |
| `genero` | string | 1 a 60 caracteres, en minúsculas |
| `tema` | string | 1 a 80 caracteres |
| `idioma` | string | `^[a-z]{2,3}$` |
| `pasta` | string | `blanda`, `dura` o `digital` |
| `paginas` | int | Mayor que 0 |
| `calificacion` | double | De 0 a 5 |
| `disponible` | bool | Si el libro puede prestarse (`false` mientras está prestado o si se marcó como no disponible) |
| `fecha_alta`, `fecha_actualizacion` | date | Campos técnicos opcionales, como hoy |

**¿Sinopsis también en MongoDB? (decisión D2).**

| Opción | Ventajas | Inconvenientes |
|---|---|---|
| **A. Solo en ChromaDB** (recomendada) | Cumple literalmente la especificación (Chroma guarda la sinopsis; la lista de campos del profesor no la incluye); no hay dos copias que sincronizar; es como funciona hoy, y la memoria por modelo obtiene las sinopsis de las colecciones de Chroma | Si se pierde la carpeta de Chroma, se pierden las sinopsis. Se mitiga con respaldos de `chroma_db/`, con la recuperación desde otra colección de modelo y con los CSV de origen |
| B. También en MongoDB | MongoDB tendría la ficha íntegra y permitiría reconstruir cualquier colección de Chroma | Duplica el texto, añade una sincronización más y se aparta de la frase «la sinopsis se utilizará en Chroma, no como un segundo documento» |

Con la opción A, la sinopsis solo vive en MongoDB **de forma temporal**: dentro de una operación pendiente de `chroma_outbox` (sección 11) mientras ChromaDB no la confirma.

**Otras decisiones (D8):**
- Usar un campo `id` con índice único y dejar `_id` como `ObjectId`. Coincide con la lista del profesor y hace visible el índice único.
- Guardar el ISBN normalizado. Hoy se guarda con guiones y se normaliza solo para comprobar la unicidad.

> **D8 confirmada el 7 de diciembre de 2026 y aplicada en la etapa 3 (esquema versión 2).** `id` con índice único y `_id` como `ObjectId`, como se recomendaba. Para el ISBN hay dos campos:
> - `isbn` conserva **exactamente** la representación recibida (los 200 libros de ejemplo lo tienen con guiones) y no cambia el formato que usa la interfaz;
> - `isbn_normalizado` es un campo auxiliar sin guiones ni espacios. Lo calcula y valida Python, lo exige el `$jsonSchema` y no se expone en la API.
>
> **El índice de `isbn_normalizado` no es único:** el ISBN identifica una **edición** y `id` identifica el **ejemplar**, así que varios ejemplares pueden compartir ISBN.
>
> La versión 1 del esquema había creado un índice único. `preparar_base` crea el índice normal y después retira ese índice único, sin borrar documentos y de forma idempotente. Detalle en `docs/migracion/ETAPA3_MONGODB.md`, secciones 5.1 y 9.1.

```json
{
  "id": "libro07", "isbn": "9788499890944", "titulo": "1984", "autor": "George Orwell", "anio": 1949,
  "editorial": "Debolsillo", "genero": "distopia", "tema": "vigilancia", "idioma": "es", "pasta": "blanda",
  "paginas": 352, "calificacion": 4.6, "disponible": false,
  "fecha_alta": {"$date": "2026-11-19T10:00:00Z"}, "fecha_actualizacion": {"$date": "2026-11-19T10:00:00Z"}
}
```

### 5.3 Colección `personas`

Incluye los 15 campos que pide el profesor, con las reglas actuales de `validar_persona`:

| Campo | Regla actual (validada en Python antes de cifrar) | Almacenamiento (decisión aprobada) |
|---|---|---|
| `nombre`, `apellido_paterno` | Obligatorios, máximo 80 caracteres | Cifrado (string `v2:…`) |
| `apellido_materno` | Opcional, máximo 80 | Cifrado |
| `fecha_nacimiento` | `AAAA-MM-DD`, edad de 0 a 120 años | Cifrado |
| `genero` | Lista cerrada (5 valores) | Cifrado |
| `correo` | Formato de correo, único | Cifrado, más `correo_hash` (HMAC-SHA256) con índice único |
| `telefono` | 10 dígitos | Cifrado |
| `calle_numero`, `colonia` | Máximo 120 y 80 caracteres | Cifrados |
| `ciudad` | Máximo 80 | Cifrado |
| `estado` | Lista de las 32 entidades | Cifrado |
| `codigo_postal` | 5 dígitos | Cifrado |
| `ocupacion` | Lista cerrada (4 valores) | Cifrado |
| `tipo_usuario` | Lista cerrada (3 valores) | En claro, con `enum` (como hoy) |
| `acepta_aviso_privacidad` | Debe ser verdadero | En claro, `bool` con `enum: [true]` |

Campos técnicos: `id` (`P0001`, único), `correo_hash`, `fecha_aviso`, `fecha_registro`, `fecha_actualizacion` y `prestamos_activos` (int de 0 a 3; ver la sección 7).

> **Se mantienen cifrados los 13 campos que hoy se cifran.** El texto cifrado es un string, así que su tipo BSON coincide con el indicado por el profesor (`telefono`, `codigo_postal` y `fecha_nacimiento` como string). El formato interno (`YYYY-MM-DD`, 10 dígitos, 5 dígitos y listas cerradas) se valida en Python antes de cifrar, porque MongoDB no puede inspeccionar un valor cifrado. La tabla completa de qué valida cada capa está en `docs/migracion/ETAPA1_PREPARACION.md`, sección 4.3.

### 5.4 Colección `prestamos`

**Propuesta: un documento por operación de préstamo, con los libros como lista de elementos.**

```json
{
  "id": "PR000012", "persona_id": "P0003",
  "fecha_prestamo": {"$date": "2026-12-07T17:20:00Z"}, "fecha_limite": {"$date": "2026-12-21T00:00:00Z"},
  "estado": "parcial",
  "libros": [
    {"libro_id": "libro07", "titulo": "1984", "autor": "George Orwell", "estado": "devuelto",
     "fecha_devolucion": {"$date": "2026-12-10T12:00:00Z"}},
    {"libro_id": "libro10", "titulo": "Dune", "autor": "Frank Herbert", "estado": "activo", "fecha_devolucion": null}
  ]
}
```

- **Estado del préstamo:** `activo` (ningún libro devuelto), `parcial` (algunos devueltos) o `devuelto` (todos). Cada elemento tiene su propio estado y su propia fecha de devolución, lo que permite las devoluciones parciales.
- **Vencido:** se calcula al leer (`fecha_limite` anterior a hoy y elementos activos), como hoy.
- **Título y autor** se copian en el elemento para que el historial se conserve aunque el libro se elimine. Es lo que hace hoy el HASH `prestamo:{id}`.
- **Límite de 3 libros:** se controla con el contador `personas.prestamos_activos`, actualizado dentro de la transacción. Contar con una consulta no basta: dos transacciones concurrentes podrían leer el mismo total y ambas aceptarse (ver la sección 7).

| Alternativa | Por qué no se recomienda |
|---|---|
| Un documento por libro prestado (como en Redis) | No representa «un préstamo de varios libros» ni su estado conjunto, que es lo que pide el profesor |
| Préstamos incrustados en la persona | Mezcla datos cifrados y no cifrados en un documento que crece sin límite, y complica la agregación por libro |

**Compatibilidad con la interfaz (D14).** Hoy la API devuelve una fila por libro prestado (`id`, `libro_id`, `titulo`, fechas, `estado`) y la interfaz devuelve libros por `prestamo_ids`. Para no rehacer las vistas, la API puede seguir devolviendo una fila por elemento, con un identificador compuesto `PR000012:libro10`.

### 5.5 Colecciones auxiliares

| Colección | Uso |
|---|---|
| `contadores` | `{_id: "persona" \| "prestamo", valor: int}` para generar `P0001` y `PR000001` |
| `actividad` | *Capped*, con un máximo de 100 documentos, para la bitácora del Dashboard |
| `chroma_outbox` | Colección **operacional** de operaciones pendientes hacia ChromaDB (sección 11.4); no es de negocio |
| `meta` | Marca de la aplicación, versión del esquema y, si se decide, metadatos de las colecciones de Chroma |
| `portadas` | Referencias y metadatos de las portadas de Open Library, sin imágenes (sección 14.1) |

---

## 6. Validación con JSON Schema

Los esquemas se crean y actualizan **desde Python** al arrancar (`preparar_base`), sin configurar nada a mano en Compass:

```python
def aplicar_esquema(db, nombre, esquema):
    if nombre not in db.list_collection_names():
        db.create_collection(nombre, validator={"$jsonSchema": esquema},
                             validationLevel="strict", validationAction="error")
    else:
        db.command("collMod", nombre, validator={"$jsonSchema": esquema},
                   validationLevel="strict", validationAction="error")
```

### 6.1 Esquema de `libros`

```python
ESQUEMA_LIBROS = {
    "bsonType": "object",
    "required": ["id", "isbn", "titulo", "autor", "anio", "editorial", "genero", "tema",
                 "idioma", "pasta", "paginas", "calificacion", "disponible"],
    "properties": {
        "id": {"bsonType": "string", "pattern": "^[A-Za-z0-9_-]{1,40}$"},
        "isbn": {"bsonType": "string", "pattern": "^([0-9]{9}[0-9X]|[0-9]{13})$"},
        "titulo": {"bsonType": "string", "minLength": 1, "maxLength": 200},
        "autor": {"bsonType": "string", "minLength": 1, "maxLength": 200},
        "anio": {"bsonType": "int", "minimum": 1},
        "editorial": {"bsonType": "string", "minLength": 1, "maxLength": 120},
        "genero": {"bsonType": "string", "minLength": 1, "maxLength": 60},
        "tema": {"bsonType": "string", "minLength": 1, "maxLength": 80},
        "idioma": {"bsonType": "string", "pattern": "^[a-z]{2,3}$"},
        "pasta": {"enum": ["blanda", "dura", "digital"]},
        "paginas": {"bsonType": "int", "minimum": 1},
        "calificacion": {"bsonType": "double", "minimum": 0, "maximum": 5},
        "disponible": {"bsonType": "bool"},
        "fecha_alta": {"bsonType": "date"},
        "fecha_actualizacion": {"bsonType": "date"},
    },
}
```

- **Esquema implementado (etapa 3):** difiere de este boceto en el ISBN (D8). `isbn` acepta el formato con guiones y se añade `isbn_normalizado` (obligatorio, `^([0-9]{9}[0-9X]|[0-9]{13})$`, índice normal). Detalle en `docs/migracion/ETAPA3_MONGODB.md`, sección 5.1.
- **Lo que el esquema no puede validar,** como el dígito de control del ISBN o que el año no pase del año próximo, se sigue validando en Python. El esquema es la **segunda línea de defensa**.
- **Tipos numéricos:** PyMongo guarda los `int` de Python como `int` de 32 bits si caben, y `validar_libro` ya convierte `calificacion` a `float`. Un `4` entero en `calificacion` fallaría con `bsonType: "double"`, así que el repositorio convertirá siempre a `float`.
- **Campos adicionales:** se recomienda permitir los campos técnicos y no usar `additionalProperties: false`, para que añadir uno no obligue a cambiar el esquema y a migrar los datos.

### 6.2 Esquema de `personas` (13 campos cifrados como string)

```python
CIFRADO = {"bsonType": "string", "pattern": "^v2:[A-Za-z0-9_-]+=*$"}   # rechaza un valor guardado en claro
ESQUEMA_PERSONAS = {
    "bsonType": "object",
    "required": ["id", "nombre", "apellido_paterno", "apellido_materno", "fecha_nacimiento", "genero", "correo",
                 "telefono", "calle_numero", "colonia", "ciudad", "estado", "codigo_postal", "ocupacion",
                 "tipo_usuario", "acepta_aviso_privacidad", "correo_hash", "fecha_aviso", "prestamos_activos"],
    "properties": {
        "id": {"bsonType": "string", "pattern": "^P[0-9]{4,}$"},
        "nombre": CIFRADO, "apellido_paterno": CIFRADO, "apellido_materno": CIFRADO,
        "fecha_nacimiento": CIFRADO, "genero": CIFRADO, "correo": CIFRADO, "telefono": CIFRADO,
        "calle_numero": CIFRADO, "colonia": CIFRADO, "ciudad": CIFRADO, "estado": CIFRADO,
        "codigo_postal": CIFRADO, "ocupacion": CIFRADO,
        "tipo_usuario": {"enum": ["Alumno", "Profesor", "Externo"]},
        "acepta_aviso_privacidad": {"bsonType": "bool", "enum": [True]},
        "correo_hash": {"bsonType": "string", "pattern": "^[0-9a-f]{64}$"},
        "fecha_aviso": {"bsonType": "string"},
        "prestamos_activos": {"bsonType": "int", "minimum": 0, "maximum": 3},
    },
}
```

- Los campos opcionales del formulario (`apellido_materno`, `calle_numero`, `colonia` y `ciudad`) también se cifran cuando están vacíos. Así son siempre obligatorios en el esquema y no revelan si el dato existe.
- La lista `enum` de `tipo_usuario` se genera desde `validaciones.TIPOS_USUARIO`.
- El tipo de las fechas técnicas (string ISO, como hoy, o `date`) se fijará en la etapa 3; `fecha_nacimiento` sigue siendo string por instrucción del profesor.
  - **Fijado en la etapa 3:** las fechas técnicas son `date` de MongoDB (UTC). Los repositorios las devuelven a la interfaz como texto ISO en hora local, igual que con Redis.

### 6.3 Esquema de `prestamos` (opcional, recomendado)

Exigiría `id`, `persona_id` y `fecha_prestamo`; `fecha_limite` de tipo `date`; `estado` en `{activo, parcial, devuelto}`; y una lista `libros` de 1 a 3 elementos, cada uno con `libro_id`, `titulo` y `estado` en `{activo, devuelto}`.

### 6.4 Comportamiento ante documentos inválidos

- Con `validationAction: "error"`, una inserción o actualización inválida se rechaza con `WriteError` (código 121, `DocumentValidationFailure`), y `errInfo` detalla la regla incumplida.
- `describir_error` la mostrará como «Datos rechazados por el esquema de MongoDB» y registrará el detalle técnico en `biblioteca.log`, sin datos personales. Como Python valida antes, este error indicaría un fallo de programación, no un dato del usuario.
- Con `validationLevel: "strict"`, el esquema se aplica a todas las inserciones y actualizaciones. Los documentos existentes que no lo cumplan seguirán ahí hasta que se modifiquen, así que la migración de datos los validará antes de importarlos.

---

## 7. Transacciones

### 7.1 Registro de un préstamo

```python
def prestar(self, persona_id, libro_ids):
    ids = list(dict.fromkeys(libro_ids))           # sin repetidos; de 1 a 3 libros (validado antes)
    with self.cliente.start_session() as sesion:
        return sesion.with_transaction(lambda s: self._prestar(s, persona_id, ids),
                                       read_concern=ReadConcern("snapshot"),
                                       write_concern=WriteConcern("majority"),
                                       read_preference=ReadPreference.PRIMARY)

def _prestar(self, s, persona_id, ids):
    # 1 y 3: la persona existe y tiene cupo. La escritura condicional reserva el cupo.
    persona = self.personas.find_one_and_update(
        {"id": persona_id, "prestamos_activos": {"$lte": 3 - len(ids)}},
        {"$inc": {"prestamos_activos": len(ids)}}, session=s)
    if persona is None:
        raise ValueError(...)                       # no existe o no tiene cupo (se distingue con una lectura)
    # 2 y 4: cada libro existe y está disponible; se marca no disponible en la misma operación.
    libros = []
    for libro_id in ids:
        libro = self.libros.find_one_and_update({"id": libro_id, "disponible": True},
                                                {"$set": {"disponible": False}}, session=s)
        if libro is None:
            raise ValueError(...)                   # no existe o no está disponible
        libros.append(libro)
    # 5: se registra el préstamo.
    numero = self._siguiente("prestamo", s)
    self.prestamos.insert_one({...}, session=s)
    # 6: with_transaction confirma; cualquier excepción revierte todo.
```

- **Atomicidad:** si cualquier paso lanza una excepción, `with_transaction` aborta y no queda ningún cambio, ni el cupo ni la disponibilidad ni el préstamo.
- **Concurrencia:** dos préstamos simultáneos del mismo libro escriben el mismo documento. MongoDB detecta el conflicto (`WriteConflict`, etiqueta `TransientTransactionError`) y `with_transaction` reintenta; en el reintento, el libro ya no está disponible y el préstamo se rechaza. Lo mismo ocurre con el contador de la persona, lo que impide superar el límite de 3 aunque se registren dos préstamos a la vez.
- **Por qué un contador y no un `count_documents`:** el aislamiento por instantánea no impide que dos transacciones cuenten el mismo total y sigan adelante si no escriben un documento común. El contador obliga a ese documento común.
- **Libros «no disponibles» frente a «prestados»:** `disponible: false` cubre ambos casos, como hoy. El estado visible («Prestado» o «No disponible») se deriva de si existe un elemento activo en `prestamos`.

### 7.2 Devolución parcial o total

En una transacción:
1. Se comprueba que los elementos indicados estén activos para esa persona.
2. Se marca cada elemento como `devuelto` con su fecha, usando el filtro posicional `libros.$[e]` con `array_filters`.
3. Se recalcula el `estado` del préstamo (`parcial` o `devuelto`).
4. Se pone `disponible: true` en cada libro que siga existiendo.
5. Se descuenta `prestamos_activos` en la persona.

### 7.3 Requisitos y limitaciones

| Tema | Detalle |
|---|---|
| Replica set | Imprescindible. En un servidor independiente, `start_session().with_transaction` falla |
| Preferencia de lectura | `primary` dentro de la transacción |
| Tiempo máximo | 60 s por defecto (`transactionLifetimeLimitSeconds`). Las transacciones del préstamo duran milisegundos |
| Reintentos | `with_transaction` reintenta los errores transitorios y los de confirmación con resultado desconocido. La función de la transacción no debe tener efectos fuera de MongoDB, como escribir en Chroma o en la bitácora antes de confirmar |
| Desarrollo en Windows | Hecho en la etapa 2: servicio con `replSetName: rs0` e inicialización única con `migracion/inicializar_mongodb.py` |
| Pruebas | `mongomock` no implementa sesiones ni transacciones (lanza `NotImplementedError` salvo que se ignoren), así que las pruebas de préstamos necesitan un MongoDB real (D9) |

---

## 8. Índices

| # | Colección | Índice | Tipo | Consulta real que acelera |
|---|---|---|---|---|
| I1 | `libros` | `{id: 1}` | Único | Ficha (`obtener_libro`), préstamo, y completar los resultados de Chroma con `{id: {$in: ids}}` |
| I2 | `libros` | `{isbn_normalizado: 1}` | **Normal** (D8) | Buscar los ejemplares de una edición con el ISBN escrito de cualquier forma. **Ya existe** desde la etapa 3. Ya no rechaza duplicados: el ISBN identifica la edición, no el ejemplar |
| I3 | `libros` | `{genero: 1, anio: 1}` | Compuesto | Filtrar el catálogo por género con rango u orden por año |
| I4 | `libros` | `{disponible: 1, genero: 1}` | Compuesto | Contar disponibles para el Dashboard y filtrar «Disponible» por género |
| I5 | `personas` | `{id: 1}` | Único | Ficha, préstamos y lado foráneo del `$lookup` |
| I6 | `personas` | `{correo_hash: 1}` | Único | Correo único sin guardarlo en claro |
| I7 | `prestamos` | `{id: 1}` | Único | Devoluciones |
| I8 | `prestamos` | `{persona_id: 1, estado: 1}` | Compuesto | Préstamos activos e historial de una persona |
| I9 | `prestamos` | `{"libros.libro_id": 1, "libros.estado": 1}` | Compuesto multiclave | Saber si un libro está prestado y a quién |
| I10 | `prestamos` | `{estado: 1, fecha_limite: 1}` | Compuesto | Activos, vencidos y próximos vencimientos del Dashboard, y entrada de la agregación |
| I11 | `chroma_outbox` | `{libro_id: 1}` | Único | Una sola operación pendiente por libro: la más reciente sustituye a la anterior |

**Cómo se demostrarán (etapa 10).** Un script `demostrar_indices.py` ejecutará cada consulta con `db.command("explain", {...}, verbosity="executionStats")` y mostrará:
- la etapa ganadora (`IXSCAN` frente a `COLLSCAN`);
- `totalKeysExamined`, `totalDocsExamined`, `nReturned` y `executionTimeMillis`.

Después repetirá la consulta forzando un recorrido completo con `hint({"$natural": 1})` para comparar. **No hay resultados todavía:** se registrarán en `PRUEBAS.md` cuando se ejecute. Con 200 libros la diferencia de tiempo será mínima, así que la prueba se centrará en los documentos examinados y en la etapa del plan. Si se quiere una diferencia medible, puede repetirse con un catálogo sintético más grande en una base de pruebas.

---

## 9. Interfaz y funcionalidades que dependen de la ficha en MongoDB

- **Catálogo:** hoy se cargan los 200 libros y se filtran en Python (`filtrar_catalogo`). Se propone que los filtros de género, idioma, estado y año se resuelvan en MongoDB con los índices I3 e I4, y que la búsqueda por texto siga en Python (sin acentos ni mayúsculas) o use un índice de texto (decisión menor en la etapa 4).
- **Búsqueda semántica con «solo disponibles»:** ChromaDB devuelve candidatos y MongoDB los completa con `find({id: {$in: ids}, disponible: true})` (índice I1), conservando el orden de similitud.

---

## 10. Agregación: personas con préstamos activos

```python
PIPELINE_PERSONAS_CON_PRESTAMOS = [
    {"$match": {"estado": {"$in": ["activo", "parcial"]}}},              # usa el índice I10
    {"$unwind": "$libros"},
    {"$match": {"libros.estado": "activo"}},                              # solo los libros aún prestados
    {"$group": {"_id": "$persona_id",
                "libros": {"$push": {"prestamo_id": "$id", "libro_id": "$libros.libro_id",
                                     "titulo": "$libros.titulo", "fecha_prestamo": "$fecha_prestamo",
                                     "fecha_limite": "$fecha_limite"}},
                "total": {"$sum": 1},
                "proximo_vencimiento": {"$min": "$fecha_limite"}}},
    {"$lookup": {"from": "personas", "localField": "_id", "foreignField": "id", "as": "persona"}},  # índice I5
    {"$unwind": "$persona"},                                              # descarta préstamos sin persona
    {"$project": {"_id": 0, "persona_id": "$_id", "libros": 1, "total": 1, "proximo_vencimiento": 1,
                  "persona.nombre": 1, "persona.apellido_paterno": 1, "persona.apellido_materno": 1,
                  "persona.correo": 1, "persona.telefono": 1, "persona.tipo_usuario": 1}},
    {"$sort": {"proximo_vencimiento": 1}},
]
```

- **Sin duplicados:** `$group` por `persona_id` produce un documento por persona, aunque tenga varios préstamos o varios libros.
- **Sin documentos incorrectos:**
  - el segundo `$match` excluye los libros devueltos de un préstamo `parcial`;
  - `$unwind` sin `preserveNullAndEmptyArrays` descarta los préstamos cuya persona no existe. Esos casos indican una inconsistencia y se informarán aparte en la revisión de integridad, en lugar de mostrarse.
- **Datos cifrados:** MongoDB devuelve los campos personales cifrados. Python los descifra con su contexto (`persona:{id}:{campo}`) y la interfaz los enmascara, como hoy. La agregación nunca ve el texto en claro.
- **Alternativa equivalente:** partir de `personas` con un `$lookup` con *pipeline* (`let` + `$match` sobre `persona_id` y el estado). Se elige la primera porque filtra primero por el índice de préstamos activos, que son pocos.

---

## 11. Sincronización entre MongoDB y ChromaDB

### 11.1 Principios

1. **MongoDB es la fuente de verdad de las fichas; ChromaDB es un índice derivado.** No existe una transacción distribuida entre ambos.
2. **Primero MongoDB, después ChromaDB.** Cada cambio que afecta al índice registra, **en la misma transacción de MongoDB**, una operación pendiente en `chroma_outbox` (patrón *transactional outbox*).
3. **Las operaciones de Chroma son idempotentes** (`upsert` y `delete` por id): repetirlas es seguro.
4. **Ninguna inconsistencia es silenciosa.** Las operaciones pendientes se muestran en el Dashboard y en Configuración, y se reintentan al arrancar y bajo demanda.

```text
chroma_outbox: {libro_id, operacion: "upsert" | "eliminar", sinopsis (solo en upsert),
                     intentos, ultimo_error, creada, actualizada}
```

### 11.2 Flujos

```mermaid
sequenceDiagram
    participant S as Servicio
    participant M as Modelo
    participant DB as MongoDB
    participant C as ChromaDB
    S->>S: validar (Python)
    S->>M: embeber sinopsis
    Note over S,M: si el modelo no está disponible,<br/>se rechaza sin escribir nada
    S->>DB: transacción: insertar libro + operación pendiente (upsert, sinopsis)
    S->>C: upsert(id, sinopsis, vector)
    S->>DB: borrar la operación pendiente
    Note over S,C: si Chroma falla, la operación queda pendiente<br/>y se reintenta; el libro no se pierde
```

| Flujo | Pasos |
|---|---|
| **Alta** | Validar → calcular el vector (sin escribir nada; si el modelo falta, se informa como hoy) → transacción en MongoDB: libro + operación `upsert` con la sinopsis → `upsert` en Chroma → borrar la operación |
| **Actualización sin cambio de sinopsis** | Solo MongoDB. Como Chroma ya no guarda metadatos, **no hay nada que sincronizar** |
| **Actualización de la sinopsis** | Calcular el vector nuevo → transacción: ficha (`fecha_actualizacion`) + operación `upsert` con la sinopsis nueva → `upsert` en Chroma → borrar la operación. Mientras haya una operación pendiente, la ficha muestra la sinopsis nueva y la señala como «pendiente de indexar» |
| **Eliminación** | Comprobar que no está prestado → transacción: borrar el libro (y su portada, si D5) + operación `eliminar` → `delete` en Chroma → borrar la operación |
| **Búsqueda** | Vector de la consulta → `query` en Chroma → `find({id: {$in: ids}})` en MongoDB → se descartan los ids sin ficha o con eliminación pendiente, se cuentan y se registran como aviso |
| **Cambio de modelo** | Igual que hoy (memoria por modelo), pero sin metadatos. Las sinopsis se leen de la colección activa, aplicando antes las operaciones pendientes |
| **Importación por lote** | Igual que el alta, por lotes: transacción con los libros válidos y sus operaciones → `upsert` por lotes → borrar las operaciones |

### 11.3 Escenarios de fallo

| Escenario | Cómo se detecta | Cómo se recupera |
|---|---|---|
| MongoDB guarda el libro y Chroma falla | La operación `upsert` sigue en `chroma_outbox` | Reintento automático al arrancar y desde Configuración. El libro aparece en el catálogo como «pendiente de indexar» |
| Chroma recibe un documento y MongoDB falla | No puede ocurrir: Chroma solo se escribe **después** de confirmar en MongoDB. Si MongoDB falla al borrar la operación, esta se reintenta y el `upsert` repetido es inocuo | — |
| Se actualiza la sinopsis y no el vector | La operación `upsert` sigue pendiente | Reintento. Mientras tanto la búsqueda usa el vector anterior y la ficha lo indica |
| Se elimina de MongoDB y permanece en Chroma | La operación `eliminar` sigue pendiente; además, la búsqueda descarta ids sin ficha | Reintento del `delete` |
| La aplicación se cierra entre MongoDB y Chroma | La operación quedó confirmada junto con el cambio | Se procesa en el siguiente arranque |
| El modelo no está disponible | Error antes de escribir nada | El usuario descarga el modelo; las operaciones pendientes se aplican después |
| Libros sin vector y sin operación (datos antiguos o borrado manual de `chroma_db/`) | `revisar_sincronizacion` compara ids | Se busca la sinopsis en otra colección de modelo (memoria por modelo) y, si no existe, se pide al usuario |
| Vectores sin ficha y sin operación (huérfanos) | `revisar_sincronizacion` | Se listan y se pueden eliminar tras confirmación. Sin metadatos en Chroma ya no se pueden «importar» |

### 11.4 Colección operacional `chroma_outbox`

| Campo | Contenido |
|---|---|
| `libro_id` | Id del libro (índice único: una operación pendiente por libro, la más reciente sustituye a la anterior) |
| `operacion` | `upsert` o `eliminar` |
| `sinopsis` | Solo en `upsert`, mientras ChromaDB no confirme. Es el único dato que contiene: **nunca** fotografías, datos personales ni portadas |
| `modelo` | Clave del modelo con el que debe calcularse el vector |
| `estado` | `pendiente` → `en_proceso` → `completada`, o `fallida` tras agotar los reintentos |
| `intentos`, `ultimo_error`, `proximo_intento` | Reintentos con espera creciente (por ejemplo, 1, 5 y 30 minutos) y un máximo configurable; el error no contiene datos personales |
| `creada`, `actualizada` | Marcas de tiempo |

- **Limpieza:** las operaciones completadas se borran en cuanto ChromaDB confirma. Las fallidas se conservan para el diagnóstico en Configuración hasta que se reintentan o se descartan manualmente.
- **Procesamiento:** al arrancar (en segundo plano), tras cada alta, edición o eliminación, y desde Configuración.
- **Diagnóstico de huérfanos:** ids de ChromaDB sin ficha en MongoDB y sin operación pendiente. Se **detectan y reportan**, y se limpian solo con confirmación del operador. Como ChromaDB ya no guarda metadatos, no se reconstruyen fichas a partir de él.

---

## 12. Modelo de embeddings

### 12.1 Requisitos del profesor y modelo actual

El profesor pide un modelo **distinto al visto en clase**, que admita **sinopsis de más de 128 tokens**, funcione bien en **español**, sea de libre elección y tenga **justificación técnica**.

| Requisito | Qwen3-Embedding-0.6B (actual) | Evidencia |
|---|---|---|
| Más de 128 tokens | Sí: `max_position_embeddings` = 32 768; la aplicación limita a 512 | `config.json` de la revisión `97b0c614` en la caché local |
| Español | Sí: modelo multilingüe; 90 % de Hit@1 y MRR de 0.944 en 60 consultas sobre los 200 libros (en español e inglés) | `PRUEBAS.md`, medido con `evaluar_busqueda.py` |
| Licencia | Apache-2.0 | `modelos.MODELOS` |
| Recursos | 1024 dimensiones; ~1.2 GB en disco; 1.12 GB de VRAM cargado (pico de 1.74 GB al indexar); 44 ms por consulta en GPU | `PRUEBAS.md` |
| Distinto al visto en clase | **Por confirmar (D1)** | El modelo de clase sigue pendiente de identificar en el material del profesor. El cuaderno `pruebagpu.ipynb` (Qwen3-Embedding-0.6B, Qwen3-Embedding-4B y paraphrase-multilingual-MiniLM-L12-v2) fue un experimento propio del equipo, no material de clase, y no cuenta como evidencia |

**Las sinopsis actuales casi no ponen a prueba el límite:** tienen entre 26 y 92 palabras y la más larga ocupa 147 tokens con el tokenizador de Qwen. MiniLM (límite de 128) solo recorta una de las 75 originales. Para demostrar el requisito de forma convincente, se recomienda añadir a los datos de ejemplo varias sinopsis largas (300 a 600 tokens) y comprobar con «Revisar sinopsis que se cortan» que no se recortan.

### 12.2 Alternativas compatibles con ChromaDB

Todas se usan con `sentence-transformers` y `embedding_function=None`, como hoy.

| Modelo | Tokens máx. | Dimensiones | Licencia | Español | ¿Medido en el proyecto? |
|---|---:|---:|---|---|---|
| **Qwen/Qwen3-Embedding-0.6B** | 32 768 | 1024 | Apache-2.0 | Multilingüe | **Sí**: Hit@1 90 %, Hit@3 100 % |
| **BAAI/bge-m3** | 8192 | 1024 | MIT | Multilingüe | **Sí, en la etapa 2**, de forma aislada: Hit@1 95 % y MRR 0.971 con las mismas 60 consultas (`docs/migracion/ETAPA2_MONGODB.md`, sección 5) ([ficha de NVIDIA](https://build.nvidia.com/baai/bge-m3/modelcard), [Hugging Face](https://huggingface.co/BAAI/bge-m3)) |
| intfloat/multilingual-e5-base | 512 | 768 | MIT | Multilingüe | No; está en el catálogo de la aplicación |
| intfloat/multilingual-e5-small | 512 | 384 | MIT | Multilingüe | No; está en el catálogo |
| hiiamsid/sentence_similarity_spanish_es | 512 | 768 | Apache-2.0 | Solo español | No; está en el catálogo |
| paraphrase-multilingual-MiniLM-L12-v2 | **128** | 384 | Apache-2.0 | Multilingüe | Sí: Hit@1 82 %. **No cumple** el requisito de longitud |

Los datos de los modelos no medidos proceden de su documentación (o de `modelos.MODELOS` en los del catálogo) y **no son resultados del proyecto**.

### 12.3 Recomendación

> **Estado (7 de diciembre de 2026):**
> - BGE-M3 ya se midió de forma aislada, sin añadirlo a `modelos.MODELOS`, con las mismas 60 consultas, sinopsis largas, latencia y memoria (`docs/migracion/ETAPA2_MONGODB.md`, sección 5).
> - Qwen3-Embedding-0.6B sigue como modelo activo **provisional**, con su revisión, pesos, float16 en GPU, 1024 dimensiones y 512 tokens sin cambios. La colección de ChromaDB no se reconstruye.
> - BGE-M3 queda como alternativa evaluada.
> - La recomendación siguiente se aplicará cuando se identifique el modelo de clase.

- **Si el modelo visto en clase fue MiniLM:** mantener **Qwen3-Embedding-0.6B**. Cumple todos los requisitos, ya está integrado con revisión fija y es el único medido con buen resultado. No hay que reindexar.
- **Si el modelo visto en clase fue Qwen3:** usar **BAAI/bge-m3**. Admite 8192 tokens, es multilingüe y tiene licencia MIT. Antes de adoptarlo hay que:
  1. añadirlo a `modelos.MODELOS` con revisión fija;
  2. descargarlo (con unos 568 M de parámetros, el tamaño será parecido al de Qwen3; se medirá al descargarlo);
  3. medirlo con `evaluar_busqueda.py` sobre las mismas 60 consultas;
  4. comprobar la memoria con `comparar_modelos.py`.

  La decisión debe tomarse **con esos datos**, no por la documentación.
- **Riesgos de sustituir el modelo:**
  - hay que recalcular todos los vectores (la memoria por modelo lo hace una sola vez);
  - un modelo con otra dimensión exige otra colección (ya está así);
  - la calidad puede bajar;
  - bge-m3 sin GPU puede ser lento (no medido).

---

## 13. Seguridad

### 13.1 Situación actual

- Cifrado AES-256-GCM por campo con contexto `persona:{id}:{campo}`.
- Llaves derivadas con HKDF de una llave maestra (`BIBLIOTECA_AES_KEY` o `secrets/biblioteca_aes.key`).
- Índice ciego HMAC del correo.
- Contraseña de operador con scrypt, espera tras 5 fallos y bloqueo por inactividad.
- Enmascaramiento en las listas, funciones ARCO y registro sin datos personales.
- Secretos excluidos de Git, con el escaneo de secretos de GitHub activo.

### 13.2 Adaptación a MongoDB

| Tema | Propuesta |
|---|---|
| **Cifrado de datos personales** | **Opción A (aprobada):** conservar el cifrado de `seguridad.py` y guardar el resultado como texto `v2:…` en base64 (BSON string), lo que respeta los tipos del profesor. El esquema comprueba `bsonType: "string"` y el patrón `^v2:`. Ventajas: ya está probado (11 pruebas), funciona en MongoDB Community sin componentes extra y permite migrar los datos tal cual, porque el contexto `persona:{id}:{campo}` no cambia |
| Alternativa investigada | **Opción B: cifrado explícito de MongoDB (CSFLE) con `pymongo[encryption]`.** Está disponible en Community; el cifrado **automático** requiere Enterprise o Atlas ([documentación de MongoDB](https://www.mongodb.com/docs/manual/core/csfle/fundamentals/manual-encryption/), [PyMongo](https://pymongo.readthedocs.io/en/4.14.1/examples/encryption.html)). Permite cifrado determinista para buscar el correo por igualdad, en lugar del HMAC. Costes: nueva dependencia (`pymongocrypt`), una colección de bóveda de llaves y una llave maestra local de 96 bytes que custodiar. Decisión D4 |
| Gestión de llaves | Igual que hoy: la llave maestra fuera de Git, con HKDF para la llave de datos y la del índice. La rotación sigue sin estar implementada (pendiente conocido) |
| Credenciales de MongoDB | `MONGODB_URI` en `.env` (excluido de Git). Usuario propio de la aplicación, `app_biblioteca`, con rol `readWrite` solo sobre su base y sobre la base desechable de verificación. Servicio escuchando solo en `127.0.0.1:27018`. **Probado en la etapa 2:** el control de acceso con `keyFile` funciona y una conexión anónima no puede leer datos (código 13, `Unauthorized`). Las credenciales están en `secrets/mongodb_biblioteca.json`, excluido de Git |
| Cifrado en tránsito | TLS opcional en la URI (`tls=true`), como hoy `REDIS_SSL` |
| Aviso de privacidad | Se conserva. Si se adopta la opción híbrida de D3 o se añaden fotografías, el texto debe actualizarse |
| Control de acceso de la aplicación | Sin cambios |
| Recuperación | Sin la llave maestra los datos no se pueden recuperar, igual que hoy. Respaldo de `secrets/` y de MongoDB (`mongodump`), documentado por separado |

**Obligaciones legales frente a medidas técnicas.** El proyecto implementa medidas técnicas alineadas con los principios de protección de datos: cifrado, minimización, consentimiento y funciones ARCO. **No constituye una evaluación de cumplimiento de la LFPDPPP:** el aviso de privacidad integral, la figura del responsable, los procedimientos internos y la valoración de los datos sensibles requieren una revisión legal fuera del alcance del software.

---

## 14. Fotografías

**Ninguna imagen se guarda en ChromaDB.** La arquitectura exige que contenga solo sinopsis vectorizadas e identificadores.

### 14.1 Portadas de libros (decisión aprobada)

- **Proveedor:** Open Library se conserva. La consulta se hace por ISBN, con el título y el autor como respaldo, como hoy.
- **En MongoDB:** solo las **referencias y metadatos**, en una colección `portadas` separada de `libros`, para no alterar la ficha del profesor:
  ```text
  {libro_id (único), proveedor: "openlibrary" | "operador", cover_id, url, estado: "encontrada" | "sin_portada",
   consultada, actualizada, archivo_cache}
  ```
  No se guardan binarios en MongoDB: no hay una justificación técnica, porque la imagen se puede volver a obtener del proveedor y la caché local evita repetir descargas.
- **Caché local:** la carpeta `portadas/` (excluida de Git) guarda las imágenes ya descargadas y normalizadas. Antes de consultar Open Library se comprueba la caché y la referencia en MongoDB.
- **Caché negativa:** si un libro no tiene portada, se registra `estado: "sin_portada"` con la fecha y no se vuelve a consultar hasta pasado un plazo configurable. Hoy esto no existe: cada descarga en lote vuelve a preguntar por los libros sin portada.
- **Imagen predeterminada:** cuando no hay portada o el servicio no está disponible, la interfaz muestra una imagen predeterminada en el catálogo y en la búsqueda (hoy muestra el texto «Sin portada»).
- **Límites de Open Library:** 1 s de pausa entre peticiones, un reintento, un identificador de cliente genérico y descarga de la imagen por id de portada. Sin cifrado: las portadas no son datos personales. Nunca en ChromaDB.
- **Imagen elegida por el operador:** la función actual «Elegir imagen…» se conserva como caché local con `proveedor: "operador"`.

### 14.2 Fotografías personales (fase posterior: etapa 17)

- **Flujo:** captura remota con el teléfono. Tkinter pide una sesión de captura al backend, que genera un token aleatorio, temporal y de un solo uso, y la aplicación muestra un código QR.
  - El QR contiene solo la URL HTTPS y el token, **nunca** el id ni el nombre de la persona.
  - En el teléfono, la página pide la cámara con `getUserMedia()`, captura con Canvas y `toBlob()` y permite revisar y confirmar.
  - La imagen viaja por HTTPS al backend, que valida el tipo real con Pillow y el tamaño, la vuelve a codificar (eliminando EXIF) y la cifra con AES-256-GCM, contexto `persona:{id}:foto`.
  - Se guarda en la colección independiente `fotos_personas`.
- **Almacenamiento:** normalizada (por ejemplo, a 800×800 JPEG), una foto ocupa del orden de cientos de KB, muy por debajo del límite de 16 MB por documento. Por eso basta un campo **BSON Binary**; GridFS solo se justificaría para originales de más de 16 MB, que no se conservarán.
- **Separación:** nunca en ChromaDB, sin campos compartidos con `portadas`, nunca en listados ni registros. Acceso solo para el operador autenticado; se exporta con ARCO y se borra con la cancelación.
- **HTTPS en la red local:** `getUserMedia()` exige un contexto seguro. Se evaluarán dos opciones:
  - una autoridad de certificación local (por ejemplo, con *mkcert*) cuyo certificado se instala en el teléfono;
  - un certificado autofirmado aceptado manualmente.

  Además, el puerto del servidor de captura requerirá una regla del firewall de Windows en la red privada. Es un cambio del sistema que se anunciará antes. Sin túneles ni servicios de terceros.
- **Privacidad:** fotografía opcional, aviso y consentimiento específicos, sin reconocimiento facial y sin guardar en la galería ni en el almacenamiento del navegador. Se limpian los recursos y se detiene la cámara. **No se puede garantizar** que el navegador no use almacenamiento temporal propio; la aplicación solo evita guardarla deliberadamente.
- **Estado:** planificada. No se presentará como terminada hasta probar el flujo real entre el teléfono y la aplicación de escritorio.

---

## 15. Matriz de funcionalidades

Riesgo: **A** alto, **M** medio, **B** bajo.

| Funcionalidad | Estado actual | Cambio requerido | Módulos afectados | Pruebas necesarias | Riesgo |
|---|---|---|---|---|---|
| Indicadores del Dashboard | Redis (conjuntos y conteos) | Consultas e índice I10 | `servicios.estadisticas`, `db_prestamos` | Valores con datos conocidos | M |
| Actividad reciente | LIST acotada | Colección *capped* | Módulo de MongoDB | Límite de 100 y orden | B |
| Próximos vencimientos | Préstamos activos ordenados | Consulta `estado` + `fecha_limite` | `db_prestamos`, `ui/vistas/dashboard.py` (sin cambios si la API se mantiene) | Orden y vencidos | B |
| Catálogo con filtros y orden natural | Redis + filtro en Python | MongoDB; filtros opcionalmente en la base | `db_catalogo`, `servicios.filtrar_catalogo` | Filtros, orden e índices | M |
| Ficha del libro con sinopsis | Redis + Chroma | MongoDB + Chroma (+ operación pendiente) | `servicios.obtener_libro` | Ficha con y sin operación pendiente | M |
| Alta de libro | Chroma → Redis con compensación | MongoDB + *outbox* → Chroma | `servicios`, `db_catalogo`, `db_libros` | Alta, duplicados y fallos simulados | **A** |
| Importación por lote | Igual que el alta, por lotes | Igual, con transacción por lote | `servicios.importar_lote` | Reporte por fila y fallos | M |
| Edición de libro | Chroma (vector y metadatos) + Redis | Solo MongoDB, o MongoDB + *outbox* si cambia la sinopsis | `servicios.actualizar_libro` | Con y sin cambio de sinopsis | M |
| Eliminación de libro | Chroma + Redis con copia para restaurar | MongoDB + *outbox* | `servicios.eliminar_libro` | Prestado, fallo de Chroma | M |
| Buscar similares | Sinopsis de Chroma | Sin cambios | — | Regresión | B |
| Búsqueda semántica y «solo disponibles» | Chroma + Redis | Chroma + MongoDB `$in` | `servicios.buscar_libros` | Orden, huérfanos e índices | M |
| Validación del ISBN | Python + índice Redis | Python (dígito de control y `isbn_normalizado`) + `$jsonSchema`; sin unicidad (D8) | `validaciones`, `db_catalogo` | Ejemplares de una misma edición | B |
| Portadas | Archivos | Archivos o colección `portadas` (D5) | `portadas.py`, `servicios` | Las 27 actuales, adaptadas | M |
| Alta de persona con aviso de privacidad | HASH cifrado + `SET NX` | Documento con 13 campos cifrados (string `v2:`) + índice único | `db_personas`, `seguridad` | Cifrado, duplicados y esquema | **A** |
| Búsqueda de personas | Descifrado en Python | Igual; los filtros en claro (D3) pueden ir a la base | `db_personas.buscar` | Sin búsqueda por correo ni teléfono | M |
| Rectificación | `HSET` + índice del correo | `update_one` + índice único | `db_personas.actualizar` | Fecha de consentimiento conservada | M |
| Ficha y exportación ARCO | HASH + historial ZSET | Documento + consulta de préstamos | `db_personas.exportar_datos` | Contenido de la exportación | B |
| Cancelación | Bloqueada con préstamos | Igual, y en transacción si hay foto | `db_personas.eliminar` | Bloqueo y borrado del índice | B |
| Detección de datos alterados | Error de AES-GCM | Igual | `seguridad` | Prueba equivalente sobre el documento | B |
| Migración del cifrado heredado (Fernet) | Redis | Se decide si se conserva (no hay datos Fernet) | `db_personas` | — | B |
| Préstamo de 1 a 3 libros | Transacción `WATCH` | Transacción de MongoDB + contador | `db_prestamos` | Límite, todo o nada y **concurrencia** | **A** |
| Devolución de uno, varios o todos | `WATCH/MULTI` | Transacción con `array_filters` | `db_prestamos` | Parcial, total y estados | **A** |
| Historial | ZSET | Consulta ordenada (I8) | `db_prestamos` | Orden y conservación | B |
| Personas con préstamos | Conjuntos + Python | Agregación `$lookup` | `servicios.personas_con_prestamos` | Sin duplicados ni personas inexistentes | M |
| Revelar el contacto 20 s | Interfaz | Sin cambios | — | Regresión de la interfaz | B |
| Modelo: descarga, tokens y cortes | Independiente de Redis | Sin cambios | — | Regresión | B |
| Cambio de modelo con memoria | Chroma con metadatos | Sin metadatos | `db_libros` | Las 8 pruebas actuales, adaptadas | M |
| Revisar y reparar la sincronización | Metadatos + `sync:pendientes` | Ids + `chroma_outbox` | `servicios`, `ui/vistas/configuracion.py` | Escenarios de la sección 11.3 | **A** |
| Importar huérfanos | Reconstruye fichas desde los metadatos de Chroma | **Se sustituye** por «eliminar huérfanos» (con confirmación) | `servicios`, interfaz | Confirmación | M |
| Configuración › Sistema | Datos de Redis | Datos de MongoDB (versión, *replica set*, colecciones, índices) | `servicios.info_sistema`, interfaz | Claves de la API | B |
| Datos de ejemplo | CSV → Redis + Chroma | CSV → MongoDB + Chroma | `servicios` | 200 libros | B |
| Acceso del operador y bloqueo | Archivos de secretos | Sin cambios | — | Regresión | B |
| Modo de demostración | fakeredis + Chroma en memoria | Datos ficticios en memoria, sin MongoDB ni modelo (D9) | `demo_interfaz.py` | `test_demo` adaptado: arranca sin MongoDB | M |
| Diagnóstico (`verificar.py`) | Redis | MongoDB y *replica set* | `verificar.py` | Manual | B |
| Pruebas automáticas en GitHub | Sin servicios | Contenedor de MongoDB con *replica set* en el flujo | `.github/workflows/pruebas.yml` | Ejecución en GitHub | M |

---

## 16. Estructura propuesta

Se conserva la convención actual de módulos planos `db_*.py` para no romper importaciones ni la documentación más de lo necesario.

| Módulo | Destino | Detalle |
|---|---|---|
| `config.py` | Adaptar | Variables `MONGODB_*`; se eliminan las `REDIS_*` en la etapa 14 |
| `db_redis.py` | **Eliminar** (etapa 14) | Lo sustituye `db_mongo.py` |
| `db_mongo.py` | **Nuevo** | Conexión, comprobación de la base, esquemas (`aplicar_esquema`), índices, `contadores`, bitácora (`RegistroActividad`) y `meta` |
| `db_catalogo.py` | Reescribir | `CatalogoMongo`, con los mismos métodos que `CatalogoRedis` |
| `db_personas.py` | Reescribir el almacenamiento | `GestorPersonas` conserva su API; el cifrado no cambia |
| `db_prestamos.py` | Reescribir | Transacciones y nuevo modelo de préstamo |
| `db_libros.py` | Adaptar | Sin `metadatas`; se elimina `actualizar_metadatos` |
| `sincronizacion.py` | **Nuevo** | Procesamiento de `chroma_outbox`, revisión y reparación |
| `servicios.py` | Adaptar | Orden MongoDB → Chroma con *outbox*, agregación, información del sistema y errores de PyMongo |
| `seguridad.py` | Conservar (+ ajuste) | Funciones para `bytes` en lugar de texto `v2:`; contexto de la foto si D6 |
| `validaciones.py` | Conservar | Fuente de las listas `enum` de los esquemas |
| `modelos.py`, `gestor_modelos.py`, `modelo_simulado.py` | Conservar | bge-m3 se añadiría al catálogo solo si se decide (D1) |
| `portadas.py` | Adaptar si D5 | Almacenamiento en la colección `portadas` |
| `ui/` | Adaptar textos y la vista de sincronización | Coordinado con @miasmee |
| `main.py`, `verificar.py`, `demo_interfaz.py` | Adaptar | Errores, diagnóstico y demostración |
| `demostrar_indices.py` | **Nuevo** | Planes `explain("executionStats")` |
| `exportar_redis.py` / `importar_datos.py` | **Nuevos** (temporal / permanente) | Migración de los datos reales (D10) |
| `docker-compose.yml` | Reemplazar | MongoDB con *replica set* |
| `tests/` | Adaptar | Fixture de MongoDB real con base temporal; pruebas nuevas de transacciones, esquemas, índices, agregación y sincronización |

---

## 17. Plan de migración por etapas

Cada etapa termina con las pruebas superadas y un commit en la rama de migración. Nada se publica sin autorización.

### Etapa 1. Preparación de la rama y respaldo
- **Objetivo:** partir de una base conocida y poder volver atrás.
- **Archivos:** ninguno del código.
- **Cambios:**
  - actualizar las ramas locales `main` y `develop`;
  - crear `feature/migracion-mongodb` desde `develop`;
  - etiquetar `de0918f` como `v1.0-redis`;
  - respaldar `chroma_db/`, `secrets/`, `portadas/` y los datos de Redis (`BGSAVE`).
- **Dependencias:** Redis en marcha para el respaldo.
- **Pruebas:** 167 pruebas en verde en el punto de partida.
- **Aceptación:** la rama existe, la etiqueta apunta a `de0918f` y los respaldos se pueden leer.
- **Riesgos:** ninguno relevante.

### Etapa 2. Configuración de MongoDB
- **Objetivo:** tener MongoDB con *replica set* y PyMongo funcionando.
- **Archivos:** `requirements.txt`, `config.py`, `.env.example`, `docker-compose.yml`, `verificar.py`.
- **Cambios:**
  - instalar MongoDB Community como **servicio nativo de Windows** (Docker como alternativa), resolviendo antes el conflicto del puerto 27017 (D15), y PyMongo, comprobando su compatibilidad con Python 3.14. Los comandos se presentan antes de ejecutarlos (`docs/migracion/ETAPA1_PREPARACION.md`, sección 7.1);
  - variables `MONGODB_URI`, `MONGODB_DB` y `MONGODB_TIMEOUT`;
  - en `verificar.py`, comprobar la conexión, el *replica set* y la versión.
- **Dependencias:** etapa 1.
- **Pruebas:**
  - `test_config` con las variables nuevas;
  - una transacción vacía de prueba;
  - **comprobar con datos reales** el requisito de `keyFile` con autenticación.
- **Aceptación:** `verificar.py` informa de MongoDB y de `rs0`, y una transacción se confirma.
- **Riesgos:** la configuración del *replica set* en Windows y el puerto 27017 ocupado.
- **Estado (7 de diciembre de 2026):**
  - **Ejecutada la parte de infraestructura:** servicio nativo en `127.0.0.1:27018` (el contenedor del 27017 no se tocó), `rs0`, autenticación con `keyFile` y PyMongo 4.20.2 con extensión C en Python 3.14.6.
  - La verificación con `migracion/verificar_mongodb.py` dio 15 de 15 correctas, con transacciones reales confirmadas, abortadas y con error sin cambios parciales.
  - Los cambios en la aplicación (`requirements.txt`, `config.py`, `.env.example`, `docker-compose.yml` y `verificar.py`) pasan a la etapa 3, que es la que empieza a usar MongoDB desde el código.
  - El informe está en `docs/migracion/ETAPA2_MONGODB.md`.

### Etapa 3. Esquemas y colecciones
- **Objetivo:** que las colecciones se creen solas con su validación.
- **Archivos:** `db_mongo.py` (nuevo).
- **Cambios:** `preparar_base`, `aplicar_esquema` para libros, personas y préstamos, `meta`, colección *capped* de actividad, `contadores` y la protección ante bases ajenas.
- **Dependencias:** etapa 2.
- **Pruebas:**
  - creación y actualización (`collMod`) idempotentes;
  - un documento válido se inserta;
  - cada regla incumplida devuelve el código 121;
  - una base ajena se rechaza.
- **Aceptación:** arrancar dos veces no cambia nada y los esquemas aparecen en `listCollections`.
- **Riesgos:** diferencias de tipos (`int` frente a `double`).
- **Estado (7 de diciembre de 2026): hecha**, junto con la etapa 4 (`docs/migracion/ETAPA3_MONGODB.md` y `docs/migracion/INFORME_ETAPA3_MONGODB.md`):
  - `db_mongo.py` (conexión) y `esquemas_mongo.py` (colecciones, validadores e índices de identidad), con el script de administración `migracion/preparar_mongodb.py`;
  - la base `biblioteca` quedó preparada y vacía: dos ejecuciones, la segunda sin cambios;
  - 57 pruebas contra el servidor real en la base desechable, todas correctas;
  - **D8 confirmada:** el esquema pasó a la versión 2 (índice de `isbn_normalizado` normal, no único), sin borrar documentos; la segunda ejecución no cambia nada. Con 5 pruebas nuevas, son 62 de integración, todas correctas;
  - la colección *capped* de actividad, `chroma_outbox` y `portadas` quedan para sus etapas (10, 6 y 12).

### Etapa 4. Repositorios
- **Objetivo:** reproducir la API de `CatalogoRedis`, `GestorPersonas` y `GestorPrestamos` sobre MongoDB.
- **Archivos:** `db_catalogo.py`, `db_personas.py`, `db_prestamos.py` (versiones MongoDB en paralelo a las de Redis).
- **Cambios:** CRUD, contadores, traducción de `DuplicateKeyError` y conversión de fechas.
- **Dependencias:** etapa 3.
- **Pruebas:** las pruebas actuales de los gestores, ejecutadas contra MongoDB.
- **Aceptación:** mismo comportamiento observable que con Redis.
- **Riesgos:** diferencias sutiles, como el orden natural o los tipos devueltos.
- **Estado (7 de diciembre de 2026): hecha en paralelo a Redis.**
  - Repositorios: `db_catalogo_mongo.py` (`CatalogoMongo`), `db_personas_mongo.py` (`GestorPersonasMongo`) y `db_prestamos_mongo.py` (`GestorPrestamosMongo`, primitivas con sesión).
  - Dos pruebas comparan la salida con `CatalogoRedis` y `GestorPersonas`: mismas claves, valores y tipos.
  - `ServicioBiblioteca` todavía no los usa: el cambio de repositorio es de la etapa 5 y siguientes.

### Etapa 5. Migración de libros
- **Objetivo:** que el catálogo viva en MongoDB.
- **Archivos:** `servicios.py`, `importar_datos.py`.
- **Cambios:** el servicio usa `CatalogoMongo` y se importan los 200 libros de ejemplo, o los reales si D10.
- **Dependencias:** etapa 4.
- **Pruebas:** `test_libros` adaptado e importación por lote.
- **Aceptación:** catálogo, ficha y filtros iguales que antes.
- **Riesgos y cambios por D8:**
  - `ServicioBiblioteca` rechaza hoy un ISBN repetido en el alta, la importación por lote, la edición y la importación de huérfanos (`dueno_isbn`). Debe dejar de hacerlo y seguir rechazando el `id` repetido.
  - Hay que ajustar las pruebas de `test_libros` que esperan ese rechazo.
  - `isbn` se sigue mostrando tal como se escribió.

### Etapa 6. Adaptación de ChromaDB y sincronización
- **Objetivo:** Chroma solo con `id`, sinopsis y vector, y el patrón *outbox*.
- **Archivos:** `db_libros.py`, `sincronizacion.py`, `servicios.py`.
- **Cambios:**
  - quitar `metadatas` y `actualizar_metadatos`;
  - `chroma_outbox`, `procesar_pendientes`, `revisar_sincronizacion` y «eliminar huérfanos»;
  - rehacer las colecciones existentes sin metadatos.
- **Dependencias:** etapa 5.
- **Pruebas:**
  - cada escenario de la sección 11.3, con fallos simulados de Chroma;
  - búsqueda;
  - memoria por modelo.
- **Aceptación:** ninguna colección tiene metadatos por documento y toda inconsistencia queda visible.
- **Riesgos:** perder sinopsis al rehacer las colecciones. Mitigación: respaldo de la etapa 1 y migración que verifique los recuentos.

### Etapa 7. Migración de personas
- **Objetivo:** personas en MongoDB, cifradas.
- **Archivos:** `db_personas.py`, `seguridad.py`, `importar_datos.py`.
- **Cambios:**
  - los 13 campos cifrados se guardan como string `v2:…` (sin cambios en el cifrado);
  - índice único del correo;
  - importación de los datos cifrados existentes (mismo contexto, convirtiendo base64 a bytes).
- **Dependencias:** etapas 3 y 4, y la decisión D3.
- **Pruebas:**
  - `test_personas` adaptado: no hay texto en claro y una alteración se detecta;
  - el esquema rechaza un dato sin cifrar;
  - correo duplicado.
- **Aceptación:** todas las personas importadas se descifran correctamente.
- **Riesgos:** usar una llave distinta en la importación (los datos quedarían ilegibles). Mitigación: verificar que se descifran antes de confirmar.

### Etapa 8. Migración de préstamos
- **Objetivo:** historial y préstamos activos en el nuevo modelo.
- **Archivos:** `db_prestamos.py`, `importar_datos.py`.
- **Cambios:** convertir cada `prestamo:{id}` de Redis (un libro) en elementos agrupados por persona y fecha, y calcular los contadores `prestamos_activos`.
- **Dependencias:** etapas 5 y 7.
- **Pruebas:** recuentos antes y después, y el estado de cada libro.
- **Aceptación:** mismo número de préstamos activos e históricos, y disponibilidad coherente.
- **Riesgos:** cómo agrupar los préstamos antiguos (por persona y marca de tiempo).

### Etapa 9. Transacciones
- **Objetivo:** préstamo y devolución con transacciones de MongoDB.
- **Archivos:** `db_prestamos.py`.
- **Cambios:** `with_transaction`, contador de cupo, `array_filters` y recálculo de estados.
- **Dependencias:** etapa 8.
- **Pruebas:**
  - todo o nada;
  - límite de 3;
  - **dos hilos prestando el mismo libro y superando el cupo a la vez**;
  - devolución parcial y total.
- **Aceptación:** ninguna prueba de concurrencia deja un estado inválido.
- **Riesgos:** reintentos con efectos fuera de la transacción.

### Etapa 10. Índices y agregaciones
- **Objetivo:** los índices de la sección 8 y la agregación de la sección 10.
- **Archivos:** `db_mongo.py`, `servicios.py`, `demostrar_indices.py`.
- **Cambios:** crear los índices al arrancar, `personas_con_prestamos` con `$lookup` y el script de `explain`.
- **Dependencias:** etapa 9.
- **Pruebas:**
  - la agregación no duplica ni incluye personas inexistentes;
  - `explain` muestra `IXSCAN` en las consultas previstas.
- **Aceptación:** resultados reales de `explain` registrados en `PRUEBAS.md`.
- **Riesgos:** que el planificador elija `COLLSCAN` con pocos datos. Se documentará tal cual.

### Etapa 11. Seguridad y cifrado
- **Objetivo:** cerrar la adaptación de la seguridad.
- **Archivos:** `seguridad.py`, `config.py`, `docs/SEGURIDAD.md`.
- **Cambios:**
  - usuario de MongoDB con el mínimo privilegio y URI en `.env`;
  - TLS opcional;
  - si D4 = B, prototipo de CSFLE explícito;
  - aviso de privacidad actualizado.
- **Dependencias:** etapa 7.
- **Pruebas:** autenticación incorrecta con un mensaje claro y ningún secreto en Git ni en los registros.
- **Aceptación:** revisión de secretos sin hallazgos.
- **Riesgos:** la configuración de `keyFile`.

### Etapa 12. Portadas: referencias en MongoDB y caché
- **Objetivo:** referencias y metadatos de las portadas en MongoDB, con la caché local y la caché negativa (sección 14.1).
- **Archivos:** `portadas.py`, `servicios.py`, `db_personas.py`.
- **Cambios:** colección `portadas` (sin binarios), registro de las 31 portadas actuales en caché e imagen predeterminada en la interfaz (coordinado con @miasmee).
- **Dependencias:** etapas 5 y 7.
- **Pruebas:** las 27 pruebas de portadas adaptadas, la caché negativa, el servicio no disponible y que ChromaDB no contenga referencias a imágenes.
- **Aceptación:** las portadas existentes siguen viéndose.
- **Riesgos:** el tamaño de las imágenes. Mitigación: normalización obligatoria.

### Etapa 13. Adaptación de la interfaz
- **Objetivo:** textos, indicador de conexión y vista de sincronización.
- **Archivos:** `ui/app.py`, `ui/vistas/configuracion.py`, `ui/vistas/libros.py` (coordinado con @miasmee).
- **Cambios:**
  - «● MongoDB conectado»;
  - tarjeta «MongoDB ↔ ChromaDB»;
  - «Eliminar huérfanos»;
  - indicación de «pendiente de indexar»;
  - filas de Sistema.
- **Dependencias:** etapas 6, 9 y 10.
- **Pruebas:** `test_interfaz` y `test_arquitectura` (que pasará a prohibir `pymongo` en `ui/`).
- **Aceptación:** capturas sin recortes.
- **Riesgos:** cambios en la API (`redis_disponible`).

### Etapa 14. Eliminación completa de Redis
- **Objetivo:** que no quede rastro de Redis como dependencia ni como alternativa.
- **Archivos:**
  - `db_redis.py` y las versiones Redis de los gestores;
  - `requirements.txt` (`redis`, `fakeredis`) y `config.py` (`REDIS_*`);
  - `.env.example`, `docker-compose.yml` y las pruebas;
  - `exportar_redis.py`, que se queda solo en la etiqueta `v1.0-redis`.
- **Cambios:** borrar el código de Redis y comprobar con `grep -ri redis` que solo quedan menciones históricas aprobadas (D12).
- **Dependencias:** etapas 1 a 13.
- **Pruebas:** la batería completa sin `redis` instalado en un entorno virtual nuevo.
- **Aceptación:**
  - `pip uninstall redis fakeredis` no rompe nada;
  - ninguna importación de `redis`;
  - la aplicación arranca solo con MongoDB y ChromaDB.
- **Riesgos:** menciones olvidadas en la documentación.

### Etapa 15. Pruebas integrales
- **Objetivo:** validar el conjunto con servicios reales.
- **Archivos:** `tests/`, `.github/workflows/pruebas.yml`.
- **Cambios:**
  - fixture con base temporal en MongoDB real;
  - integración real (MongoDB + Chroma + modelo);
  - GitHub Actions con un contenedor de MongoDB iniciado como *replica set*.
- **Dependencias:** etapa 14.
- **Pruebas:** la batería completa en local y en GitHub, más una revisión visual.
- **Aceptación:** todo en verde en ambos entornos.
- **Riesgos:** el tiempo de arranque del contenedor en CI.

### Etapa 16. Documentación y entregables
- **Objetivo:** que la documentación describa la versión con MongoDB.
- **Archivos:** README, `INTEGRACION.md`, `PRUEBAS.md`, todo `docs/`, los PDF y el reporte de Word.
- **Cambios:**
  - arquitectura, instalación de MongoDB, esquemas, índices con sus `explain` reales, transacciones, sincronización y seguridad;
  - documentos históricos según D12.
- **Dependencias:** etapa 15.
- **Pruebas:** enlaces, búsqueda de secretos y regeneración de los PDF.
- **Aceptación:** ninguna instrucción que mencione Redis como requisito.
- **Riesgos:** desfase entre la documentación y el código.

### Etapa 17. Captura remota de fotografías personales (fase posterior)
- **Objetivo:** el flujo de la sección 14.2, de extremo a extremo.
- **Requisito previo:** las etapas 1 a 16 terminadas y verificadas (transacciones, esquemas, índices, agregaciones y cifrado).
- **Archivos:** servidor HTTPS de captura (por definir), página móvil, `db_personas.py` o un módulo propio para `fotos_personas`, `seguridad.py` (contexto de la foto) y la ficha de persona en `ui/` (coordinado con @miasmee).
- **Infraestructura:** certificado local de confianza en el teléfono y regla del firewall en la red privada, anunciados antes de aplicarlos.
- **Pruebas de seguridad:** token de un solo uso y caducado; el QR no revela ningún id; tipo de archivo real; límite de tamaño; EXIF eliminado; foto cifrada en reposo; acceso solo autenticado; borrado con la cancelación; ninguna foto en ChromaDB ni en registros.
- **Aceptación:** prueba real con al menos un teléfono Android y, si es posible, un iPhone, con evidencia documentada.
- **Riesgos:** los certificados en los móviles y las diferencias entre navegadores.

---

## 18. Riesgos y decisiones pendientes

### 18.1 Decisiones

> **Estado al 7 de diciembre de 2026 (actualizado tras la etapa 2).**
> - Quedan resueltas en la sección 0: D2, D3, D4, D5, D6, D7, D9, D11, D13 y D14.
> - **D15** se resolvió con el servicio nativo en `127.0.0.1:27018`.
> - **D8** se confirmó el 7 de diciembre de 2026 y está aplicada en MongoDB (esquema versión 2):
>   - `id` con índice único;
>   - `isbn` tal como se escribió;
>   - `isbn_normalizado` auxiliar con índice **normal, no único**, porque el ISBN identifica la edición y `id` el ejemplar (sección 5.2);
>   - falta quitar del servicio el rechazo del ISBN repetido en la etapa 5.
> - Siguen abiertas:
>   - **D1:** BGE-M3 ya se evaluó, pero falta identificar el modelo de clase;
>   - **D10:** migrar o no las 2 personas y los 6 préstamos de Redis, que no se migran sin autorización;
>   - **D12:** documentos históricos.

| # | Decisión | Opciones | Recomendación |
|---|---|---|---|
| **D1** | ¿Qué modelo se vio en clase? | MiniLM · Qwen3 · otro | Si fue MiniLM, mantener Qwen3. Si fue Qwen3, usar bge-m3, que ya se evaluó en la etapa 2. **Abierta:** el modelo de clase sigue sin identificar (`pruebagpu.ipynb` fue un experimento propio). Qwen3 es activo provisional y BGE-M3 la alternativa evaluada |
| **D2** | ¿Sinopsis también en MongoDB? ¿Metadatos de colección de Chroma? | A: solo en Chroma · B: también en MongoDB | **A**, con los metadatos técnicos de colección en Chroma |
| **D3** | ¿Qué campos de persona se cifran? | Los 13 como hoy · híbrido (9 cifrados y 4 categóricos en claro) | **Híbrido**, si el profesor espera que el esquema valide tipos y listas; si no, los 13 |
| **D4** | ¿Mecanismo de cifrado? | A: AES-256-GCM de la aplicación · B: CSFLE explícito | **A**, documentando B como investigado |
| **D5** | ¿Portadas en MongoDB? | Referencias y metadatos en MongoDB y caché local de imágenes · binarios en MongoDB | **Resuelta:** referencias en MongoDB y caché local, sin binarios (sección 14.1) |
| **D6** | ¿Fotografías personales? | No · sí, cifradas | **No**, salvo que haya una finalidad clara |
| **D7** | ¿Modelo de préstamo? | Documento con lista de libros · un documento por libro | Documento con lista de libros |
| **D8** | Identificadores e ISBN | `id` con índice único · `_id` = id; ISBN normalizado o con guiones | **Resuelta:** `id` + índice único; `isbn` como se escribió y `isbn_normalizado` auxiliar con índice **normal, no único** (el ISBN identifica la edición; `id`, el ejemplar). Aplicada en la etapa 3 (esquema versión 2) |
| **D9** | Pruebas y modo de demostración sin fakeredis | MongoDB real con base temporal · mongomock (sin transacciones) | **Resuelta:** pruebas con MongoDB real en *replica set*; demostración en memoria, sin MongoDB ni modelo |
| **D10** | ¿Migrar los datos reales de Redis? | Exportar e importar · empezar con los datos de ejemplo | Depende de si esos datos tienen valor; con Redis encendido mediré cuántas personas y préstamos hay |
| **D11** | ¿Cómo instalar MongoDB? | Servicio de Windows · Docker | **Resuelta:** servicio nativo de Windows; Docker como alternativa opcional |
| **D12** | Documentos históricos (`ANALISIS_PROYECTO.md`, informe de limpieza) | Conservar con una nota de «versión con Redis» · moverlos a `docs/historial/` | Moverlos a `docs/historial/` con una nota |
| **D13** | Requisitos exactos del profesor | — | Necesito el documento del proyecto final para comprobar tipos, validaciones y entregables (por ejemplo, si `fecha_nacimiento` debe ser `date`) |
| **D15** | Puerto 27017 ocupado por el contenedor `mongodb` ajeno al proyecto | Detenerlo mientras se trabaja · servicio nativo en otro puerto (27018) · reutilizarlo | **Resuelta:** servicio nativo en `127.0.0.1:27018`. El contenedor del 27017 no se modifica, detiene ni elimina |
| **D14** | Cambios en la API que usa la interfaz | Mantener la forma de la API · rediseñarla | **Mantenerla** (filas por libro prestado, `base_disponible` en lugar de `redis_disponible`) y coordinarlo con @miasmee |

### 18.2 Riesgos

| Riesgo | Probabilidad | Impacto | Mitigación |
|---|---|---|---|
| El *replica set* no queda bien configurado en Windows | Baja: ya está configurado y verificado (etapa 2) | Alto: sin transacciones | Docker como alternativa y `migracion/verificar_mongodb.py`. Queda por confirmar que `rs0` vuelve como PRIMARY tras reiniciar el equipo |
| Errores de concurrencia en préstamos | Media | Alto | Contador con escritura condicional y pruebas con hilos |
| Pérdida de sinopsis al quitar los metadatos de Chroma | Baja | Alto | Respaldo previo y verificación de recuentos |
| Datos cifrados ilegibles tras la importación | Baja | Alto | Comprobar el descifrado antes de confirmar y conservar el respaldo de `secrets/` |
| Pruebas más lentas o que requieren servicios | Alta | Medio | Bases temporales y contenedor en CI |
| PyMongo o `pymongocrypt` sin soporte para Python 3.14 | Baja para PyMongo: 4.20.2 con extensión C funciona en 3.14.6 (etapa 2). `pymongocrypt` no se probó ni se usa (D4 = A) | Medio | Volver a comprobarlo si se adopta CSFLE |
| Cambios en la interfaz sin coordinar | Media | Medio | API estable y revisión de @miasmee |
| Documentación desactualizada | Alta | Medio | Etapa 16 y búsqueda de `redis` |
| Demostración más difícil para el profesor (requiere MongoDB) | Alta | Medio | `docker-compose.yml` listo y guía de instalación |

---

## 19. Fuentes consultadas

- MongoDB, consideraciones de producción de las transacciones: <https://www.mongodb.com/docs/manual/core/transactions-production-consideration/>
- MongoDB, foro sobre transacciones en servidores independientes: <https://www.mongodb.com/community/forums/t/why-are-transactions-not-supported-for-standalone/276482>
- MongoDB, cifrado explícito (CSFLE): <https://www.mongodb.com/docs/manual/core/csfle/fundamentals/manual-encryption/>
- PyMongo, cifrado en uso: <https://pymongo.readthedocs.io/en/4.14.1/examples/encryption.html>
- PyMongo, transacciones: <https://www.mongodb.com/docs/languages/python/pymongo-driver/current/crud/transactions/>
- mongomock, funciones no implementadas (sesiones): <https://sources.debian.org/src/python-mongomock/4.3.0-3/tests/test__not_implemented.py>
- BAAI/bge-m3: <https://huggingface.co/BAAI/bge-m3> y <https://build.nvidia.com/baai/bge-m3/modelcard>
- Datos propios del proyecto: `PRUEBAS.md`, `modelos.MODELOS`, la configuración local del modelo Qwen3 y la inspección del código en `de0918f`.
