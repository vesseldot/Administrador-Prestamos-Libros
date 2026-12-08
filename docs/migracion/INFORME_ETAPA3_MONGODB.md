# Informe de la etapa 3: capa documental MongoDB

**Rama:** `feature/mongodb-chroma-migration` (sin commits nuevos ni publicación).
**Fecha:** 7 de diciembre de 2026.
**Documentación técnica completa:** `docs/migracion/ETAPA3_MONGODB.md`.

## Resumen

Se construyó la capa documental MongoDB con PyMongo, **en paralelo** a la de Redis:
- conexión centralizada;
- colecciones `libros`, `personas` y `prestamos` con validadores `$jsonSchema` creados desde Python;
- índices únicos de los identificadores y un índice normal de ISBN;
- repositorios con la misma interfaz que los de Redis.

Después de la revisión se confirmó y aplicó la **decisión D8** (sección 7.1). Hay dos campos de ISBN:
- `isbn` conserva lo que se escribió;
- `isbn_normalizado` es auxiliar y su índice **no es único**, porque el ISBN identifica la edición y `id` el ejemplar.

El esquema pasó a la versión 2 sin borrar documentos.

La base del proyecto `biblioteca` quedó preparada en la versión 2 y **vacía**. La aplicación sigue funcionando con Redis. ChromaDB, Qwen3, la interfaz y la API de `ServicioBiblioteca` no cambiaron.

---

## 1. Archivos creados

| Archivo | Contenido |
|---|---|
| `db_mongo.py` | Configuración y conexión (`ConexionMongo`), excepciones, traducción de errores sin secretos ni datos personales, `en_transaccion`, contadores y conversión de fechas |
| `esquemas_mongo.py` | Validadores `$jsonSchema`, índices (únicos los de identidad, normal el de ISBN) y retiro controlado del índice de la versión 1, `preparar_base` (admin, idempotente), `comprobar_esquema` y `exigir_esquema` (solo lectura) |
| `db_catalogo_mongo.py` | `CatalogoMongo`: libros; `calcular_isbn_normalizado` |
| `db_personas_mongo.py` | `GestorPersonasMongo`: personas cifradas y cupo de préstamos |
| `db_prestamos_mongo.py` | `GestorPrestamosMongo`: primitivas y consultas de préstamos |
| `migracion/preparar_mongodb.py` | Script de administración: preparar o revisar (`--comprobar`) la base |
| `tests/test_mongo_unidad.py` | 17 pruebas sin servidor (corren en CI) |
| `tests/test_mongo_integracion.py` | 62 pruebas contra el MongoDB real (`BIBLIOTECA_PRUEBAS_MONGODB=1`): 57 de la entrega inicial y 5 de D8 |
| `docs/migracion/ETAPA3_MONGODB.md` | Documentación técnica de la etapa |
| `docs/migracion/INFORME_ETAPA3_MONGODB.md` | Este informe |

## 2. Archivos modificados

| Archivo | Cambio |
|---|---|
| `config.py` | `ARCHIVO_CREDENCIALES_MONGODB` (dentro de `BIBLIOTECA_DIR_SECRETOS`) y `MONGODB_TIMEOUT_SEGUNDOS` |
| `.env.example` | Sección de MongoDB: las credenciales van en el archivo de secretos, no en `.env`; `MONGODB_TIMEOUT=5` |
| `requirements.txt` | `pymongo>=4.20.2,<5` (versión verificada 4.20.2, que exige Python ≥ 3.11) |
| `tests/test_config.py` | Prueba de `MONGODB_TIMEOUT` y de la ruta del archivo de credenciales |
| `tests/test_arquitectura.py` | `ui/` no puede importar `pymongo`, `bson`, `gridfs` ni los cinco módulos nuevos |
| `PRUEBAS.md` | Sección 3.1 con las pruebas de MongoDB |
| `docs/PLAN_MIGRACION_MONGODB.md` | Estado de las etapas 3 y 4, D8 confirmada (ISBN auxiliar con índice normal), tipo de las fechas técnicas y conexión sin `MONGODB_URI` |
| `docs/REQUISITOS_PROFESOR.md` | Lista de comprobación: colecciones y cifrado «en curso», `$jsonSchema` «hecho en la capa MongoDB», índices con D8 |

No se modificaron:
- `servicios.py`, la interfaz (`ui/`), los repositorios de Redis ni `seguridad.py`;
- ChromaDB, los modelos, los respaldos, las credenciales, el servicio de Windows ni los contenedores.

## 3. Configuración de PyMongo

- **Credenciales:** se leen de `secrets/mongodb_biblioteca.json`, el archivo de la etapa 2, excluido de Git. No se crearon `MONGODB_URI` ni `MONGODB_DB`, para no poner la contraseña en `.env`.
- **Usuario y contraseña** se pasan como argumentos de `MongoClient`, nunca en una URI. No aparecen en `repr()`, en los mensajes de error ni en el registro (comprobado con pruebas).
- **Cliente:**
  - `replicaSet=rs0` y `authSource=admin`;
  - lectura del primario y escritura por mayoría;
  - reintentos de lectura y escritura;
  - `tz_aware=True`;
  - tiempo de espera de `MONGODB_TIMEOUT` segundos (5 por defecto).
- **Roles:**
  - `app_biblioteca` (`readWrite`) para toda la operación normal;
  - `admin_biblioteca` (`root`) solo para `preparar_base`.
- **Permisos:** no se amplió ninguno. `app_biblioteca` ya podía usar la base desechable `biblioteca_verificacion` desde la etapa 2.

## 4. Colecciones

| Colección | Documentos en `biblioteca` | Uso |
|---|---|---|
| `libros` | 0 | Los 13 campos del profesor, más `isbn_normalizado`, `fecha_alta` y `fecha_actualizacion`. Sin sinopsis (D2) |
| `personas` | 0 | Los 15 campos del profesor (13 cifrados), más `correo_hash`, fechas técnicas y `prestamos_activos` |
| `prestamos` | 0 | Una operación con 1 a 3 libros y un estado por libro |
| `contadores` | 0 | Generadores de `P0001` y `PR000001` |
| `meta` | 1 | Marca de la aplicación y versión de esquema 2 (protección ante bases ajenas) |

Ejecución sobre `biblioteca` en la entrega inicial (versión 1):
- `--comprobar` antes: faltaban las 5 colecciones;
- primera preparación: 5 colecciones creadas, 5 índices creados y `meta` creada;
- segunda preparación: todo «sin_cambios»;
- `--comprobar` después: las 5 correctas.

Migración a la versión 2 (D8), con el mismo script:
- `--comprobar` antes, código 1, con cuatro avisos:
  - versión 1;
  - validador de `libros` distinto;
  - falta el índice normal;
  - el índice único impide repetir el ISBN.
- Primera preparación:
  - `libros` «actualizada» (el validador añade descripciones);
  - `libros.isbn_normalizado` «creado»;
  - `libros.isbn_normalizado_unico` «retirado»;
  - `meta` en la versión 2;
  - el resto «sin_cambios».
- Segunda preparación: todo «sin_cambios».
- `--comprobar` después: las 5 correctas, versión 2. La fecha `creada` de `meta` se conservó.

## 5. Validadores

- **Configuración:** `validationLevel: "strict"` y `validationAction: "error"` en las 5 colecciones. Se crean con `create_collection` y se actualizan con `collMod` solo si difieren. No se borra ningún documento para instalarlos: si hay datos incompatibles, `preparar_base` se detiene y lo informa.
- **Tipos del profesor:** `anio` y `paginas` int, `calificacion` double de 0 a 5, `disponible` bool, `pasta` en `enum`, `idioma` con patrón y longitudes iguales a las de `validaciones.py`.
- **`personas`:**
  - los 13 campos cifrados deben tener la forma `^v2:[A-Za-z0-9_-]{38,}={0,2}$`, lo que rechaza datos en claro y tokens heredados de Fernet;
  - `tipo_usuario` en `enum` y `acepta_aviso_privacidad` bool con `enum: [true]`;
  - `correo_hash` HMAC de 64 caracteres hexadecimales;
  - `prestamos_activos` de 0 a 3.
- **`prestamos`:** de 1 a 3 libros, estados en `enum` y `oneOf` para la coherencia entre el estado y la fecha de devolución de cada libro.
- **Campos prohibidos:** `sinopsis` en libros, y `edad` y `nombre_completo` en personas (se calculan; guardarlos dejaría datos en claro).
- **Validación en Python** (`validaciones.py`, antes de cifrar): el contenido que el esquema no puede comprobar, como el dígito de control del ISBN, el año máximo, el formato del correo, el teléfono, el código postal, la fecha de nacimiento y las listas cerradas.
- **`isbn_normalizado`** lo calcula y valida Python (`calcular_isbn_normalizado`) con las mismas reglas que el esquema, más el dígito de control. El `$jsonSchema` lo exige, comprueba su patrón y documenta con `description` el sentido de `id`, `isbn` e `isbn_normalizado`.

## 6. Repositorios

| Repositorio | Operaciones |
|---|---|
| `CatalogoMongo` | Insertar; recuperar por id; varios ids; catálogo en orden natural; filtrar por género, año exacto o rango y disponibilidad; actualizar metadatos (parcial o completo); eliminar; ejemplares de una edición (`ids_por_isbn`, `buscar_por_isbn`). Además, la compatibilidad con `CatalogoRedis` (`guardar`, `guardar_lote` todo o nada, `restaurar`, `dueno_isbn` —el primer ejemplar—, `contar_disponibles`) y `cambiar_disponibilidad` condicional para el préstamo |
| `GestorPersonasMongo` | Registrar (validar, cifrar e insertar con contador en una transacción); recuperar y descifrar; catálogo, lista y búsqueda; rectificar; cancelar si no hay préstamos; exportar (ARCO); cupo de préstamos (`reservar_cupo` y `liberar_cupo` condicionales) |
| `GestorPrestamosMongo` | `insertar`, `marcar_devueltos` (`array_filters` y estado recalculado con una tubería), préstamos activos, historial, préstamo activo de un libro, recientes, conteos y personas con préstamo. Una fila por libro con id compuesto `PR000012:libro10` (D14) |

- **Paridad con Redis:** dos pruebas comparan la salida con `CatalogoRedis` y `GestorPersonas`: mismas claves, valores y tipos. Una prueba de D8 comprueba además que ninguna lectura del catálogo expone `isbn_normalizado` ni `_id`.
- **Transacciones:** todas las escrituras aceptan `session` para componerse en la transacción completa de la etapa 9.

## 7. Índices

Únicos, para la integridad de los identificadores:
- `libros.id`;
- `personas.id`, `personas.correo_hash`;
- `prestamos.id`.

Normal (no único), para buscar los ejemplares de una edición: `libros.isbn_normalizado` (D8).

Antes de crear un índice único se buscan valores repetidos o ausentes y conflictos con índices existentes. Una prueba con `explain()` comprueba que las búsquedas por `id`, `correo_hash` e `isbn_normalizado` usan su índice (`EXPRESS_IXSCAN` o `IXSCAN`, nunca `COLLSCAN`). `$indexStats` confirma los accesos desde el repositorio. Los índices de rendimiento (I3, I4, I8 a I11) y su `explain("executionStats")` quedan para la etapa 10, como se pidió.

### 7.1 Decisión D8: ISBN

- **Qué se decidió:** `isbn` conserva exactamente la representación recibida, con guiones. `isbn_normalizado` es un campo auxiliar sin guiones ni espacios, calculado en Python, para búsquedas y comparaciones.
- **Por qué el índice de ISBN no es único:** el ISBN identifica una edición y `id` el registro del ejemplar. Con un índice único, la biblioteca no podría registrar dos ejemplares del mismo libro.
- **Qué protege cada capa:**
  - `id` mantiene su índice único;
  - Python calcula y valida el auxiliar antes de escribir;
  - el `$jsonSchema` lo exige y comprueba su forma;
  - la API no lo devuelve.
- **Cómo se migró:**
  - MongoDB 9.0.8 no permite quitar `unique` con `collMod` («Cannot make index non-unique»), pero sí admite dos índices sobre la misma clave;
  - por eso `preparar_base` crea primero el índice normal y **después** retira el único de la versión 1;
  - solo lo retira si coincide exactamente en nombre, campo y opción `unique`, y si la base marca la versión 1;
  - `dropIndexes` no toca documentos;
  - un índice único que no sea el de la versión 1 no se borra: la preparación se detiene sin cambios.
- **Idempotencia:** la segunda ejecución no cambia nada. Se comprobó sobre `biblioteca` y en una prueba con datos.
- **Pendiente:** `ServicioBiblioteca` (con Redis) sigue rechazando un ISBN repetido. Esa regla se quitará al integrar el catálogo con MongoDB en la etapa 5, junto con `tests/test_libros.py` (sección 11).

## 8. Pruebas ejecutadas

| Ejecución | Resultado |
|---|---|
| Prueba de humo de la conexión, con el usuario de la aplicación | Primario `127.0.0.1:27018` de `rs0` y consulta autenticada correctos. Contraseña incorrecta → `ErrorAutenticacionMongo` sin la contraseña en el mensaje. Puerto sin servidor → `ErrorConexionMongo` |
| Ensayo de `preparar_base` en la base desechable | Creación, segunda ejecución sin cambios, `collMod` rechazado al usuario de la aplicación (13) y documento incompleto rechazado (121). Base desechable eliminada al terminar |
| `tests/test_mongo_integracion.py` (servidor real), entrega inicial | **57 de 57 correctas** (unos 9 s) |
| Experimento de D8 en la base desechable | `collMod` no puede quitar `unique`; un índice único y uno normal pueden convivir sobre la misma clave; `explain` muestra `EXPRESS_IXSCAN` (único) e `IXSCAN` (normal). Colección temporal eliminada |
| `tests/test_mongo_integracion.py` (servidor real), tras D8 | **62 de 62 correctas** (unos 10 s) |
| `tests/test_mongo_unidad.py`, `test_config.py`, `test_arquitectura.py`, tras D8 | 59 de 59 correctas (17 de ellas de MongoDB) |
| Suite completa sin la variable de MongoDB, tras D8 | **294 correctas y 63 omitidas** (las 62 de MongoDB real y la de Redis real) |
| Suite completa con `BIBLIOTECA_PRUEBAS_MONGODB=1`, tras D8 | **356 correctas y 1 omitida** (la de Redis y el modelo reales) |
| Suite anterior a la etapa | **276 correctas y 1 omitida**, igual que al cerrar la etapa 2 |
| `migracion/verificar_mongodb.py`, después de migrar `biblioteca` a la versión 2 | 11 OK, 0 AVISO, 0 FALLA (sin `--referencia`: no revisa el entorno local) |
| Redis y ChromaDB tras D8 (solo lectura) | `chroma_db/`: 9 de 9 archivos idénticos por SHA-256 al respaldo de la etapa 1. `modelo_activo.txt` idéntico. Contenedor `redis` detenido, con la misma identidad y fechas que la referencia; copia de `dump.rdb` con la misma huella. Nada escucha en 6379 |
| Revisión de secretos en los 18 archivos cambiados | Sin contraseñas, llaves, hashes del operador, URI con credenciales ni correos personales |
| `git diff --check` | Sin errores de espacios |

## 9. Resultados

Los 15 puntos pedidos se cubren con pruebas contra el servidor real (tabla de correspondencia en `ETAPA3_MONGODB.md`, sección 10). Además:
- los permisos se revisan antes que nada;
- 30 documentos inválidos insertados directamente con PyMongo se rechazan con el código 121 y el campo culpable;
- un error de esquema no filtra el dato rechazado ni al mensaje ni al registro;
- un valor cifrado copiado a otra persona no se descifra (AAD);
- una transacción real que falla después de escribir no deja ningún cambio (ni el contador);
- dos préstamos simultáneos del mismo libro terminan con uno confirmado y otro rechazado, después de que `with_transaction` reintentó el conflicto;
- la base `biblioteca` del proyecto es igual antes y después de las pruebas;
- **D8:**
  - dos libros con `id` distinto y el mismo ISBN normalizado se aceptan, tanto insertados directamente con PyMongo como con el repositorio (alta, lote y actualización);
  - un `id` repetido se sigue rechazando en las tres colecciones;
  - la migración de la versión 1 a la 2 deja todos los documentos idénticos y es idempotente;
  - un índice único ajeno sobre el ISBN no se borra.

## 10. Errores encontrados

| Error | Causa | Resolución |
|---|---|---|
| `ModuleNotFoundError: pymongo` en la primera prueba de humo | Se usó el `python` de Anaconda en lugar del entorno virtual del proyecto | Se ejecutó con el intérprete del entorno virtual. No fue un fallo del código |
| 56 de 57 en la primera ejecución de integración | La prueba esperaba `validator: {}` tras `collMod validator={}`; MongoDB 9.0.8 elimina la clave | Se corrigió la aserción de la prueba; el comportamiento verificado (detenerse sin cambiar ni borrar nada) era correcto |
| Base marcada como «ajena» tras una preparación interrumpida *(revisión antes de ejecutar)* | El documento `meta` se escribía al final | Se escribe primero, con un solo insert que crea colección y documento |
| Reintentos bloqueados dentro de una transacción ajena *(revisión antes de ejecutar)* | Traducir un `WriteConflict` a `ErrorMongo` impedía que `with_transaction` lo reconociera | Los errores con etiqueta de transacción se relanzan sin traducir. Lo comprueban una prueba unitaria y la de concurrencia |
| Posible fuga de datos personales en trazas *(revisión antes de ejecutar)* | El error de PyMongo incluye el valor rechazado (`consideredValue`) o el documento (`op`) | Los errores de escritura se relanzan sin encadenar el original y solo se registran los nombres de campo |
| Posible bloqueo de la prueba de concurrencia *(revisión antes de ejecutar)* | La barrera se colocaba después de la escritura que provoca el reintento | La barrera va antes de escribir y solo en el primer intento |

## 11. Limitaciones

- **La aplicación no usa todavía MongoDB.** `ServicioBiblioteca` sigue con Redis.
- **Ningún dato migrado** (D10).
- **Transacción completa** del préstamo y la devolución: etapa 9.
- **Fuera de esta etapa:**
  - la bitácora de actividad sigue en Redis;
  - `chroma_outbox` y `portadas` no existen todavía.
- **Índices de rendimiento y `explain`:** etapa 10.
- **Búsqueda de personas:** descifra en memoria, como con Redis.
- **D8 aplicada en MongoDB, pendiente en el servicio.** `ServicioBiblioteca` sigue con Redis, que guarda un solo dueño por ISBN, y rechaza un ISBN repetido en cuatro sitios con `dueno_isbn`:
  - el alta;
  - la importación por lote;
  - la edición;
  - la importación de huérfanos.

  Se quitará en la etapa 5, al pasar el catálogo a MongoDB, junto con las pruebas correspondientes de `tests/test_libros.py`.
- **Pendientes heredados de la etapa 2:** `verificar.py` y `docker-compose.yml` no se actualizaron.
- **Replica set de un nodo:** sin alta disponibilidad, suficiente para el desarrollo.

## 12. Pendientes para la siguiente etapa

1. **Etapa 5:** que `ServicioBiblioteca` use `CatalogoMongo`, con `exigir_esquema` al arrancar, e importar los 200 libros de ejemplo sin cambiar la API de la interfaz (`base_disponible` en lugar de `redis_disponible`, coordinado con @miasmee). Con D8, el servicio deja de rechazar ISBN repetidos y sigue rechazando `id` repetidos.
2. **Etapa 6:** ChromaDB solo con sinopsis e identificadores, con sincronización mediante `chroma_outbox`.
3. **Etapas 7 y 8:** personas y préstamos sobre MongoDB. Migrar los datos de Redis solo si se autoriza (D10). Volver a cifrar antes cualquier token heredado de Fernet.
4. **Etapa 9:** transacción del préstamo con los 6 pasos y devolución parcial o total, usando las primitivas y sus pruebas de concurrencia.
5. **Etapa 10:** índices de rendimiento con `explain("executionStats")`, agregación `$lookup` de personas con préstamos activos y colección *capped* de actividad.
6. **Etapa 2 heredada:** informe de MongoDB en `verificar.py` y, como alternativa, el servicio en `docker-compose.yml`.
7. **Decisiones:** resolver D1 (modelo visto en clase) y D12 (documentos históricos). D8 quedó confirmada y aplicada.
