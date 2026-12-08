# Análisis de la rama `proyecto-final-mongodb` (NoJumper1)

Fecha del análisis: 2026-12-07. Rama analizada: `origin/proyecto-final-mongodb`. Rama de referencia: `feature/mongodb-chroma-migration` (HEAD `aeb5116` más el trabajo de la FASE 15 aún sin commit).

**Alcance.** Este análisis es solo de lectura. No se cambió de rama, no se fusionó, no se hizo *cherry-pick*, no se copiaron archivos ni se modificó código, dependencias, servicios, MongoDB, Redis, ChromaDB ni Qwen3. Solo se ejecutaron estas operaciones:

- `git fetch origin`, que actualizó las referencias remotas;
- `git show`, `git diff` y `git log`;
- `git merge-tree --write-tree`, que solo escribe objetos sueltos en `.git/objects` y no toca el índice ni el árbol de trabajo;
- `git merge-file -p` sobre copias en una carpeta temporal fuera del repositorio.

**No se ejecutó ninguna prueba de la rama del compañero.** Todo lo que se dice de sus pruebas proviene de leer su código. El motivo está en la sección 13: necesitan un MongoDB en `localhost:27017`, que en este equipo es el contenedor ajeno `mongodb`.

**Protección.** Antes del análisis se guardaron la huella SHA-256 y una copia ZIP de los 18 archivos de la FASE 15 en la carpeta temporal de la sesión. Al terminar, los 18 archivos siguen idénticos a esa huella. La rama sigue siendo `feature/mongodb-chroma-migration` y no hay *stash*.

---

## 1. Identificación de la rama

| Dato | Valor |
|---|---|
| Nombre | `proyecto-final-mongodb` (remota `origin/proyecto-final-mongodb`) |
| Autor | NoJumper1 |
| Fecha | 2026-12-07 21:04:43 −0600 |
| Último commit | `96de3e6` «Proyecto final: migración a MongoDB y Chroma» |
| Commits nuevos | 1 (solo `96de3e6`) |
| Base | `de0918f`, que es la punta de `origin/main`, `origin/develop` y `origin/feature/portadas` |
| Relación con `main` / `develop` | 1 commit por delante y 0 por detrás |
| Relación con nuestra rama | El ancestro común es `de0918f`. Nuestra rama lleva 4 commits propios (`34da0cb`, `4db8d33`, `6addfdf`, `aeb5116`) y la suya, 1 |
| ¿Conoce nuestra migración? | **No.** `feature/mongodb-chroma-migration` no está publicada en `origin` (`git ls-remote` no la muestra). La rama del compañero es un **desarrollo independiente** de la misma migración, hecho desde `de0918f` |

## 2. Commits

| Commit | Autor | Resumen | Tamaño |
|---|---|---|---|
| `96de3e6` | NoJumper1 | MongoDB sustituye a Redis. Esquemas `$jsonSchema` e índices desde Python. Consultas con `find` y `$lookup`. Préstamos transaccionales. Chroma guarda solo la sinopsis, el vector y el id. Datos personales y fotografía cifrados con AES-256-GCM. Portadas en MongoDB. La interfaz se conserva y añade un campo de fotografía y un filtro por año. Incluye `demostrar_indices.py`, el README actualizado y un documento del proyecto | 44 archivos, +1863 / −1231 |

Es un único commit grande que mezcla varias cosas: la infraestructura, la persistencia, los servicios, la interfaz, las pruebas, el CI y la documentación. Por eso **no se puede incorporar parcialmente con `cherry-pick`**: cualquier incorporación tendría que ser por archivo o por fragmento, adaptándolo.

## 3. Archivos nuevos

| Archivo | Qué hace realmente |
|---|---|
| `db_mongo.py` | Contiene la conexión, los esquemas, los índices y la preparación de la base (detalle en la sección 7). **Tiene el mismo nombre que nuestro `db_mongo.py`**, que aún no tiene commit, pero un contenido incompatible |
| `demostrar_indices.py` | Crea una base temporal y siembra en ella 200 libros, 300 personas y 2 060 préstamos. Después ejecuta `explain()` sobre las mismas consultas, antes y después de crear los índices, e imprime una tabla Markdown. Al terminar borra la base (`drop_database`) |
| `docs/DOCUMENTO_PROYECTO.md` / `.pdf` | Documento de entrega que describe **su** diseño (129 líneas y un PDF de 181 KB). El PDF no se revisó en detalle |

Además **elimina `db_redis.py`**.

## 4. Archivos modificados

| Grupo | Archivos |
|---|---|
| Persistencia | `db_catalogo.py` (de `CatalogoRedis` a `CatalogoMongo`), `db_personas.py`, `db_prestamos.py`, `db_libros.py` (Chroma), `portadas.py` |
| Servicio | `servicios.py` |
| Configuración e infraestructura | `config.py`, `.env.example`, `requirements.txt`, `docker-compose.yml`, `.gitignore`, `.github/workflows/pruebas.yml` |
| Seguridad y validación | `seguridad.py`, `validaciones.py`, `gestionar_secretos.py` |
| Herramientas | `main.py`, `verificar.py`, `demo_interfaz.py`, `evaluar_busqueda.py` |
| Interfaz | `ui/app.py`, `ui/componentes.py`, `ui/vistas/configuracion.py`, `ui/vistas/libros.py`, `ui/vistas/personas.py` |
| Pruebas | `tests/conftest.py`, `test_api_interfaz.py`, `test_arquitectura.py`, `test_config.py`, `test_demo.py`, `test_integracion_real.py`, `test_interfaz.py`, `test_libros.py`, `test_memoria_modelos.py`, `test_personas.py`, `test_portadas.py`, `test_prestamos.py`, `test_seguridad.py` |
| Documentación | `README.md`, `INTEGRACION.md` |

## 5. Funcionalidades

| Funcionalidad | Estado en su rama | Comentario |
|---|---|---|
| MongoDB como única base de negocio | Implementada; Redis se elimina | Contradice nuestra regla de mantener Redis hasta la etapa 14 |
| Préstamos transaccionales | Implementada | El diseño es bueno: lectura *snapshot*, escritura por mayoría y `$inc` en la persona para serializar. Usa un documento por libro |
| Índice parcial único «un préstamo activo por libro» | Implementada | Buena idea; nuestro modelo D7/D14 exige adaptarla |
| `$lookup` para personas con préstamos | Implementada (`consulta_con_prestamos()`) | Es un requisito del profesor que tenemos pendiente |
| Filtro por año en el catálogo | Implementada (interfaz y servicio) | Cambia la firma de `filtrar_catalogo` |
| Filtrado del catálogo en MongoDB (`find` con `$in` / `$nin`) | Implementada | Deja de filtrar en Python la lista que recibe |
| Fotografía de persona cifrada | Implementada: se elige un archivo y se guarda como `Binary` cifrado con AAD `persona:{id}:fotografia` | Nuestro plan la deja para la etapa 17, con captura remota |
| Aviso de privacidad aceptado **antes** de capturar datos | Implementada (`mostrar_aviso(pedir_aceptacion=True)`) | Mejora de cumplimiento de la LFPDPPP que no depende del backend |
| Chroma solo con `{id}` en metadatos | Implementada | Coincide con nuestra etapa 6, pero no limpia los metadatos antiguos |
| Recalcular el embedding solo si cambia la sinopsis | Implementada en `actualizar_libro` | Mejora útil |
| Portadas como binario en MongoDB | Implementada (colección `portadas`, `Binary`) | Contradice D5 |
| `demostrar_indices.py` con `explain()` | Implementada | Coincide con nuestra etapa 10, sobre su propio esquema |
| Migrar el cifrado Fernet heredado | **Eliminada** | Contradice D10 |
| Importar documentos huérfanos | **Eliminada**; ahora solo se informan | Encaja con REQUISITOS §137 («detección, reporte y limpieza segura»), pero se perdería sin un sustituto |
| Demo sin servidores (fakeredis) | **Sustituida** por una base temporal en un MongoDB real | Contradice REQUISITOS §138 («demo con datos en memoria, sin MongoDB real») |
| Protección contra una base ajena | **Eliminada**; se quita la prueba `test_base_con_llaves_ajenas_se_rechaza` | Nosotros la tenemos con el documento meta |

## 6. Interfaz (frontend)

**Cumple la regla de arquitectura.** Se buscó con `git grep` en `ui/` de la rama del compañero y ninguna vista importa `pymongo`, `bson`, `db_*`, `redis`, `chromadb`, `portadas` ni `PIL`. La interfaz sigue hablando solo con `ServicioBiblioteca`. Su `tests/test_arquitectura.py` también añade `pymongo`, `bson`, `gridfs` y `db_mongo` a `MODULOS_PROHIBIDOS`, la misma idea que la nuestra.

| Vista o componente | Cambio | ¿Qué método del servicio necesita? | ¿Es compatible con nuestra API actual? |
|---|---|---|---|
| `ui/componentes.py` · `CampoFoto` y el tipo `"foto"` en `Formulario` | Selector de fotografía con vista previa, «Quitar foto» y mensaje de error | `vista_previa_foto(ruta, ancho, alto)` y el valor `QUITAR_FOTOGRAFIA` | No: esos métodos no existen en nuestra API. El componente en sí es genérico y reutilizable |
| `ui/vistas/personas.py` · `mostrar_aviso(padre, pedir_aceptacion=False)` | En el alta, el aviso se muestra y se acepta **antes** de abrir el formulario | Ninguno nuevo | **Sí.** No depende del backend. Preselecciona `acepta_aviso_privacidad=True` en el formulario después de que se acepta |
| `ui/vistas/personas.py` · foto en el formulario y en la ficha ARCO | Se muestra la foto descifrada; si no supera la verificación, se informa | `foto_persona(...)`, `vista_previa_foto(...)` y la clave `tiene_fotografia` | No por ahora |
| `ui/vistas/libros.py` · combo «Año» | Filtro por año; ajusta el ancho de los combos | `filtrar_catalogo(texto, genero, anio, idioma, estado)`, que **ya no recibe `libros`** | **No.** El orden posicional cambia. Con nuestra firma actual el texto llegaría como `libros` |
| `ui/vistas/libros.py` · `try/except` en `_filtrar` | Con un año no numérico se informa el error en lugar de fallar | — | Sí, como idea |
| `ui/app.py` | La etiqueta pasa de «● Redis» a «● MongoDB», `_actualizar_mongo` y el mensaje de sincronización | `mongo_disponible()` | No. Además, hoy la aplicación **sigue usando Redis**: rotular «MongoDB conectado» sería falso hasta el cambio de backend |
| `ui/vistas/configuracion.py` | Textos MongoDB ↔ Chroma. Quita «Importar huérfanos» y «Migrar cifrado heredado». Añade la fila «Fotografías» y las filas «Colecciones» e «Índices propios» en la información del sistema. Mejora el mensaje de reparación (huérfanos conservados) | `info_sistema()` con las claves `mongo_*`, `estado_seguridad()["fotografias"]`, `estado_portadas()["almacen"]` | No. Quita funciones que exigimos conservar (D10) y depende de claves nuevas |

**Dependencias directas de repositorios: ninguna.** El modo demostración de la interfaz deja de funcionar sin servidor: su `demo_interfaz.py` exige MongoDB encendido. Es una regresión para el trabajo de interfaz de miasmee, que hoy puede abrir la demo sin ningún servicio.

**Conclusión.** Las mejoras visuales tienen valor y **deben conservarse**: el aviso previo, `CampoFoto`, la ficha con foto, el filtro por año y el manejo del error en `_filtrar`. Casi todas necesitan métodos del servicio que nuestra API aún no tiene, así que se incorporan **adaptándolas** cuando exista el backend correspondiente, no se descartan. La única que puede entrar ya, sin tocar el backend, es el aviso de privacidad previo (sección 16).

## 7. Backend

### `db_mongo.py` (suyo)

- **Conexión:** `conectar_mongo(uri)` usa `config.MONGO_URI`, que por defecto es `mongodb://localhost:27017/?directConnection=true`, **sin autenticación**. En este equipo esa dirección es el contenedor ajeno `mongodb`.
- **Preparación:** `preparar_base(db)` crea las colecciones y ejecuta `collMod` **siempre, en cada arranque** de `ServicioBiblioteca.crear`, de `verificar.py` y de las pruebas.
  - Necesita el privilegio `collMod`, que nuestro usuario `app_biblioteca` no tiene, a propósito (mínimo privilegio).
  - No comprueba si la base es ajena ni si hay documentos incompatibles con el validador.
- **Esquemas:**
  - `_id` es el id de negocio y se usa `additionalProperties: false`;
  - las fechas son cadenas ISO (patrón `_FECHA_HORA`);
  - el patrón de cifrado `^v2:[A-Za-z0-9_\-]+=*$` es más laxo que el nuestro, que valida la longitud mínima nonce+tag;
  - en personas añade `fotografia` (binData) y `operaciones_prestamo`;
  - en préstamos usa **un documento por libro**.
- **Índices:**
  - `ux_libros_isbn` es **ÚNICO** sobre `isbn_normalizado` (contradice D8);
  - `ix_libros_genero_anio` y `ix_libros_anio`;
  - `ux_personas_correo`;
  - `ix_prestamos_persona_estado`, `ux_prestamos_libro_activo` (único y parcial por `estado: "activo"`) e `ix_prestamos_estado`.
- **Colecciones adicionales:** `portadas`, `actividad` (normal, recortada con `delete_many`), `contadores` y `sync_pendientes`.

### Repositorios

- **`db_catalogo.py` · `CatalogoMongo`:**
  - `_id` es el id del libro;
  - un ISBN repetido lanza `ValueError`;
  - `guardar_lote` funciona en transacción;
  - no traduce los errores de PyMongo.
- **`db_personas.py` · `GestorPersonas(db, cifrador, actividad)`:**
  - cada campo se cifra con AES-GCM y un AAD por campo;
  - la foto se guarda como `Binary(cifrar_bytes(...))`;
  - `registrar` **no es transaccional** (comprueba antes el hash del correo y confía en el índice único);
  - `con_prestamos()` usa `$lookup`;
  - `eliminar` funciona en transacción;
  - **se eliminaron** `migrar_cifrado_heredado` y `contar_cifrado_heredado`.
- **`db_prestamos.py` · `GestorPrestamos`:**
  - `prestar` funciona en transacción: `$inc operaciones_prestamo` en la persona para serializar, conteo de los préstamos activos, `find_one_and_update` condicional sobre `disponible: true` e ids `PR…` desde un contador dentro de la sesión;
  - el índice parcial único impide dos préstamos activos del mismo libro;
  - `devolver` también es transaccional;
  - las fechas son cadenas.
- **`db_libros.py` (Chroma):**
  - los metadatos pasan a ser solo `{"id"}`;
  - `actualizar` siempre recalcula el embedding;
  - `buscar(texto, cantidad)` pierde el parámetro de filtro `where`;
  - `obtener_varios` pasa a `sinopsis_de(ids)`;
  - `_sincronizar_coleccion` **ya no actualiza los metadatos de documentos reutilizados**, así que en una colección existente quedarían los 12 campos antiguos.
- **`portadas.py`:**
  - `AlmacenPortadas` guarda la imagen normalizada como `Binary` en la colección `portadas`, con una versión `time_ns`;
  - añade `foto_normalizada` (400×500) y `png_ajustado`.
- **`seguridad.py`:**
  - quita `cargar_llave_legada`, Fernet y `es_heredado`;
  - añade `cifrar_bytes` / `descifrar_bytes`;
  - el aviso de privacidad menciona la fotografía.

### `servicios.py`

- **Constructor:** cambia a `(db, catalogo, indice, personas, prestamos, actividad, acceso, portadas, cliente_portadas)`, y `crear(db=None, …)` conecta, verifica el replica set y ejecuta `preparar_base`.
- **Cambios de la API pública:**
  - `filtrar_catalogo(texto, genero, anio, idioma, estado)` ya no recibe `libros`;
  - `redis_disponible` pasa a `mongo_disponible`;
  - `info_sistema` usa las claves `mongo_*`, `colecciones` e `indices`;
  - `estado_seguridad` devuelve `fotografias` en lugar de `cifrado_heredado` / `llave_legada`;
  - se eliminan `contar_cifrado_heredado`, `migrar_cifrado_heredado` e `importar_huerfanos`;
  - `reparar_sincronizacion()` pierde `progreso`;
  - `InformeSincronizacion` pierde `metadatos_distintos`;
  - se añaden `foto_persona` y `vista_previa_foto`.
- **Comportamiento:**
  - `prestar` y `devolver` ya no sincronizan metadatos con Chroma;
  - `actualizar_libro` recalcula el embedding solo si cambia la sinopsis;
  - `describir_error` reconoce `ConnectionFailure`, `ErrorReplicaSet` y los códigos `OperationFailure` 13, 18 y 121.
- **El rechazo de ISBN repetido se mantiene**, igual que en la rama actual. D8 sigue pendiente también allí.

## 8. Dependencias

| Archivo | Cambio | Efecto en nuestro proyecto |
|---|---|---|
| `requirements.txt` | Quita `redis` y `fakeredis`; añade `pymongo>=4.10` | La aplicación actual dejaría de instalarse con lo que necesita (Redis sigue en uso hasta la etapa 14). `>=4.10` es más laxo que nuestra versión verificada `>=4.20.2,<5` |
| `docker-compose.yml` | Sustituye `biblioteca-redis` por `biblioteca-mongo` (`mongo:9`, rs0) en `127.0.0.1:27017`, **sin autenticación**, con un *healthcheck* que ejecuta `rs.initiate` | En este equipo el 27017 ya lo ocupa el contenedor ajeno `mongodb`. Nosotros usamos el servicio nativo `MongoDB-Biblioteca` en el 27018 con keyFile y usuarios |
| `.github/workflows/pruebas.yml` | Arranca MongoDB con Docker y ejecuta **toda** la suite contra él (Python 3.12) | Nuestro CI actual no necesita servicios externos |
| README | «Python 3.10 o superior» | PyMongo 4.20.2 exige Python ≥ 3.11 |

No añade dependencias superfluas. Elimina una que nosotros todavía necesitamos (`redis`).

## 9. Comparación arquitectónica

| Aspecto | Nuestra migración | Rama del compañero |
|---|---|---|
| Estrategia | **Capa paralela**: Redis sigue operativo y MongoDB se integra por etapas | **Sustitución en sitio**: se reescriben `db_*.py` y se borra `db_redis.py` |
| Servidor | Servicio nativo en 127.0.0.1:27018, rs0, keyFile y usuarios con rol | `localhost:27017` sin autenticación (Docker) |
| Credenciales | `secrets/mongodb_biblioteca.json`, separando `app_biblioteca` y `admin_biblioteca` | URI en `.env` sin usuario |
| Preparación de la base | Script administrativo `migracion/preparar_mongodb.py`; `collMod` solo si el validador cambió; protección de base ajena con el documento meta | `preparar_base` en cada arranque con el usuario de la aplicación; sin protección |
| Identificador | Campo `id` de negocio y `_id` ObjectId | `_id` = id de negocio |
| Fechas | Fechas BSON (UTC) | Cadenas ISO |
| ISBN | `isbn` original + `isbn_normalizado` con índice **no único** (D8) | Índice **único** |
| Préstamos | Un documento con 1–3 libros (D7) y una fila compuesta para la interfaz (D14) | Un documento por libro |
| Portadas | Referencia en MongoDB + caché local, sin binarios (D5) | Binario en la colección `portadas` |
| Cifrado heredado | Se conserva el lector Fernet hasta re-cifrar (D10) | Se elimina |
| Errores | `traducir_error` / `operacion_mongo`, sin datos personales en los mensajes | `describir_error` en el servicio; los repositorios no traducen |
| Chroma | Metadatos completos por ahora (la etapa 6 los reducirá) | Solo `{id}` |

Las dos son **arquitecturas válidas pero incompatibles en el modelo de datos**: fechas, `_id`, préstamos, portadas e ISBN. No se pueden combinar archivo por archivo sin elegir un modelo, y el nuestro ya está confirmado por las decisiones D5, D7, D8, D10 y D14.

## 10. Compatibilidad con MongoDB (nuestro entorno)

Evaluación de los 10 puntos solicitados:

1. **Arquitectura compatible:** no. Es una sustitución en sitio con otro modelo de datos (sección 9).
2. **Dependencia de Redis:** la elimina por completo, también `requirements` y `docker-compose`. Contradice la regla «no eliminar Redis».
3. **Tkinter accediendo a bases directamente:** no; se verificó con `git grep`.
4. **Contratos del servicio:** cambian siete métodos o claves públicas (sección 7) y se eliminan tres.
5. **Firmas usadas por las vistas:** cambia `filtrar_catalogo` (orden posicional) y se renombra `redis_disponible`. Su interfaz está ajustada a su servicio, no al nuestro.
6. **Dependencias innecesarias:** ninguna nueva superflua; quita una que todavía necesitamos.
7. **Duplicación:** habría dos `CatalogoMongo` (el suyo en `db_catalogo.py` y el nuestro en `db_catalogo_mongo.py`), dos `preparar_base`, dos esquemas y dos `db_mongo.py`.
8. **Interferencia con la migración:**
   - su URI por defecto apunta al contenedor ajeno del 27017;
   - `preparar_base` cambiaría con `collMod` cualquier base que se le indique;
   - con nuestras credenciales de aplicación fallaría por permisos (`collMod` no autorizado), y con las de administrador rompería el principio de mínimo privilegio.
9. **Cambios de validación y seguridad:** el patrón de cifrado es más laxo; quita la protección de base ajena; los repositorios no traducen errores; elimina el lector Fernet. Por otro lado, añade el cifrado de binarios, y está bien hecho: AAD por campo y prefijo de versión.
10. **Trabajo de miasmee:** su branch modifica los cinco archivos de `ui/`, donde miasmee es CODEOWNER. Los cambios son coherentes con su propia API, pero la demo deja de funcionar sin un servidor MongoDB, lo que afecta al flujo de trabajo de interfaz.

## 11. Compatibilidad con ChromaDB y Qwen3

- **No toca el modelo:** sigue siendo Qwen3-Embedding-0.6B con la misma dimensión. `test_memoria_modelos.py` solo cambia una línea.
- **Cambia el contenido de los metadatos** (solo `{id}`) y `buscar` pierde el filtro `where`. Aplicado sobre nuestra `chroma_db/` real tendría dos efectos:
  - los documentos existentes conservarían los 12 campos antiguos, porque `_sincronizar_coleccion` ya no los reescribe;
  - las altas y ediciones nuevas escribirían solo `{id}`, de modo que **la colección quedaría con metadatos mixtos**.
- **No debe ejecutarse contra `chroma_db/`** mientras rija la restricción de no modificar ChromaDB.
- La idea de dejar en Chroma solo el id **coincide con nuestra etapa 6**, pero allí la planeamos con una reescritura controlada y verificada de los metadatos.
- `evaluar_busqueda.py` obtiene los títulos de la lista de libros en lugar de los metadatos de Chroma. Es correcto si los metadatos se reducen, e independiente del backend.

## 12. Compatibilidad con la API de servicios

| Método o clave | Nuestra API (`HEAD`) | Su rama | Impacto en la interfaz |
|---|---|---|---|
| `filtrar_catalogo` | `(libros, texto, genero, idioma, estado)` | `(texto, genero, anio, idioma, estado)` | Ruptura posicional |
| `redis_disponible` | Existe | Se renombra a `mongo_disponible` | `ui/app.py` |
| `info_sistema` | `redis_*`, `prefijo`, `llaves_propias`, `esquema` | `mongo_*`, `colecciones`, `indices` | Configuración |
| `estado_seguridad` | `origen_llave`, `cifrado_heredado`, `llave_legada` | `origen_llave`, `fotografias` | Configuración |
| `estado_portadas` | `carpeta` | `almacen` | Configuración |
| `contar_cifrado_heredado`, `migrar_cifrado_heredado` | Existen | Eliminados | Configuración |
| `importar_huerfanos` | Existe | Eliminado | Configuración |
| `reparar_sincronizacion` | `(progreso=None)` | `()` | Compatible si no se pasa `progreso` |
| `InformeSincronizacion.metadatos_distintos` | Existe | Eliminado | Configuración |
| `foto_persona`, `vista_previa_foto` | No existen | Nuevos | Personas |
| `crear(...)` | `crear(r=…, indice, …)` | `crear(db=…, indice, …)` | `main.py` y la demo |

Nuestra regla vigente es «no alterar los contratos del frontend». Cualquier adopción debe ser **aditiva**: parámetros nuevos opcionales y por palabra clave, alias de los métodos renombrados, y claves nuevas además de las existentes.

## 13. Pruebas y cobertura

**Recuento estático** (definiciones `def test_` contadas con `git grep`, sin ejecutar):

| | Base `de0918f` | Nuestro `HEAD` | Nuestro árbol de trabajo (FASE 15) | Rama del compañero |
|---|---|---|---|---|
| Definiciones `def test_` | 125 | 185 | 236 | 131 |

**Cómo funcionan sus pruebas** (leído, no ejecutado):

- **Usan un MongoDB real.** `conftest.cliente_mongo` se conecta a `BIBLIOTECA_PRUEBAS_MONGO_URI` o, si no está definida, a `config.MONGO_URI`, que por defecto es `localhost:27017`. Si no hay replica set, se omiten las pruebas; en CI fallan.
- **Crean y borran bases.** Cada prueba usa una base `biblioteca_prueba_<uuid>` y la borra con `drop_database`. `test_demo` y `test_integracion_real` hacen lo mismo con `biblioteca_demo_*` y `biblioteca_integracion_*`.
- **Chroma:** usan un `PersistentClient` en `tmp_path` con un modelo simulado.
- **Sin red:** Open Library se anula con `monkeypatch`.

**Motivo para no ejecutarlas.** En este equipo, `localhost:27017` es el contenedor ajeno `mongodb`. Ejecutarlas crearía y borraría bases en un servicio compartido que no debemos tocar. Con nuestro servicio del 27018 y `app_biblioteca` fallarían por permisos (crear y borrar bases, `collMod`). **No se ejecutó ninguna.**

**Pruebas nuevas o reescritas con valor:**

- `test_la_transaccion_revierte_todo_si_falla_a_la_mitad` y `test_el_limite_se_respeta_con_operaciones_simultaneas` (préstamos);
- `test_fotografia_se_guarda_cifrada_y_se_puede_reemplazar_o_quitar`, `test_archivo_que_no_es_imagen_no_registra_a_la_persona` y `test_el_esquema_rechaza_datos_en_claro_y_tipos_incorrectos` (personas);
- `test_preparar_la_base_es_repetible`;
- `test_cifrado_de_archivos_binarios` (seguridad).

**Pruebas que se pierden:**

- `test_base_con_llaves_ajenas_se_rechaza`;
- `test_lectura_de_datos_heredados_fernet`;
- las de migración de cifrado y de importación de huérfanos.

**¿Encajan en nuestra suite?** No directamente. Las ideas de concurrencia, *rollback*, fotografía y rechazo del esquema deben **reescribirse** sobre nuestros repositorios. Irían en `tests/test_mongo_integracion.py`, que usa solo `biblioteca_verificacion` con `BIBLIOTECA_PRUEBAS_MONGODB=1` y se omite sin esa variable.

## 14. Conflictos

**Archivos que tocan ambas ramas:**

- con nuestros commits: solo `.gitignore` (se fusiona sin conflicto);
- con nuestro trabajo sin commit: `.env.example`, `config.py`, `requirements.txt`, `tests/test_arquitectura.py` y `tests/test_config.py`, además de `db_mongo.py`, que es nuevo en ambas ramas.

**Simulación** (con `git merge-tree` para los commits y `git merge-file -p --diff3` por archivo para el trabajo sin commit, todo fuera del árbol de trabajo):

| Archivo | Resultado textual | Resultado real |
|---|---|---|
| `requirements.txt` | 2 conflictos | Ellos quitan `redis` y nosotros conservamos `redis` y fijamos `pymongo>=4.20.2,<5` |
| `tests/test_arquitectura.py` | 1 conflicto | Solo el mensaje del `assert` |
| `tests/test_config.py` | 1 conflicto | La lista `VARIABLES`: `REDIS_*` + `MONGODB_TIMEOUT` frente a `MONGO_URI` / `MONGO_DB` / `MONGO_TIMEOUT` |
| `db_mongo.py` | Conflicto *add/add* del archivo completo | Dos módulos distintos con el mismo nombre |
| `config.py` | **Sin conflicto textual** | **Conflicto semántico silencioso.** Desaparecen los `REDIS_*` y quedan **dos configuraciones de MongoDB a la vez**: `MONGO_URI` (27017 sin autenticación) y `ARCHIVO_CREDENCIALES_MONGODB` (27018 con credenciales). Git no avisaría |
| `.env.example` | **Sin conflicto textual** | Igual: `MONGO_URI` / `MONGO_PUERTO=27017` conviven con `MONGODB_TIMEOUT` y se pierden las variables de Redis |
| `servicios.py`, `db_catalogo.py`, `db_personas.py`, `db_prestamos.py`, `db_libros.py`, `portadas.py`, `seguridad.py`, `ui/*`, pruebas | Se aplicarían **sin conflicto**, porque nosotros no los tocamos | Redis desaparecería y el servicio pasaría a su modelo de datos |

**Qué haría un `git merge` directo hoy:** Git **se negaría**. `.env.example`, `config.py`, `requirements.txt`, `tests/test_arquitectura.py` y `tests/test_config.py` tienen cambios locales, y `db_mongo.py` sin seguimiento sería sobrescrito. El peligro real es intentar «desbloquearlo» con `stash`, `checkout --` o `reset`, que **podrían borrar la FASE 15**.

**Si primero se hiciera commit de la FASE 15 y luego la fusión:**

- habría 4 conflictos textuales que resolver;
- `config.py` y `.env.example` quedarían mezclados en silencio;
- Redis se eliminaría (`db_redis.py`, `requirements`, `docker-compose`);
- el servicio y la interfaz pasarían a su modelo de datos;
- coexistirían dos capas MongoDB incompatibles;
- se violarían D5, D7, D8, D10 y D14 y la regla de no eliminar Redis.

## 15. Riesgos

| Riesgo | Gravedad | Causa |
|---|---|---|
| Escribir en el contenedor ajeno `mongodb` | **Alta** | URI por defecto `localhost:27017`. La demo, `verificar.py`, `demostrar_indices.py` y las pruebas crean, modifican o borran bases ahí |
| Pérdida de la FASE 15 | **Alta** | Mismo nombre `db_mongo.py` y archivos modificados en común; un intento de fusión «forzada» la borraría |
| Eliminación prematura de Redis | Alta | La rama borra `db_redis.py` y la dependencia |
| Datos Fernet heredados ilegibles | Alta | Se quita el lector Fernet (D10) |
| Mezcla silenciosa de configuración | Media | `config.py` y `.env.example` se fusionan sin conflicto textual |
| Privilegios excesivos | Media | `collMod` en cada arranque obliga a dar a la aplicación permisos de administración de la base |
| Metadatos mixtos en Chroma | Media | Se reducen a `{id}` solo en las escrituras nuevas |
| Ruptura de contratos con la interfaz | Media | `filtrar_catalogo`, `redis_disponible`, `info_sistema` y los métodos eliminados |
| Demo inutilizable sin servidor | Media | Contradice REQUISITOS §138 y el flujo de trabajo de la interfaz |
| Portadas binarias en la base | Baja / media | Contradice D5 y aumenta el tamaño de la base y de los respaldos |
| Doble esfuerzo y documentación contradictoria | Media | `docs/DOCUMENTO_PROYECTO.md` describe un diseño distinto del aprobado |

## 16. Clasificación A / B / C / D

- **A**: incorporar directamente.
- **B**: incorporar con adaptación.
- **C**: conservar para más adelante.
- **D**: no incorporar.

| Cambio | Clase | Justificación |
|---|---|---|
| Aviso de privacidad aceptado antes de capturar (`mostrar_aviso(pedir_aceptacion=True)` + uso en `alta`) | **A** | Es solo de interfaz, usa la API actual y mejora el cumplimiento de la LFPDPPP. Requiere el visto bueno de miasmee (CODEOWNER de `ui/`) |
| `try/except` alrededor de `filtrar_catalogo` en `_filtrar` | **A** (como idea) | Evita que la vista falle con valores inválidos. Se aplica a la llamada actual |
| `evaluar_busqueda.py`: títulos tomados de la lista de libros | **A** | Es independiente del backend y prepara la etapa 6 |
| Filtro por año (combo en `libros.py` + filtrado en el servicio) | **B** | Añadir `anio=""` **opcional y por palabra clave** a nuestro `filtrar_catalogo(libros, …)`, sin cambiar el orden. La vista lo llamaría con `anio=` |
| `CampoFoto`, tipo `"foto"` en `Formulario` y foto en la ficha ARCO | **B / C** | El componente es valioso. Necesita `vista_previa_foto` / `foto_persona` y el campo `fotografia` en **nuestro** esquema de personas. Se incorpora cuando se implemente la fotografía (etapa 11 o 17, según se decida) |
| `seguridad.cifrar_bytes` / `descifrar_bytes` | **B** | Está bien diseñado (prefijo `v2:` y AAD). Se añadiría sin quitar Fernet ni `es_heredado` |
| `foto_normalizada` / `png_ajustado` (`portadas.py`) | **B** | Utilidades de imagen reutilizables para la fotografía; separarlas del almacén binario |
| Préstamo transaccional (`$inc` en la persona, `find_one_and_update` condicional, contador en la sesión) | **B** | Excelente patrón para las etapas 8–9; hay que adaptarlo a un documento con 1–3 libros (D7/D14) y a fechas BSON |
| Índice parcial único de un préstamo activo por libro | **B** | Idea valiosa para la etapa 10. En nuestro modelo, con devoluciones parciales por libro, hay que diseñar el filtro o garantizarlo por transacción |
| `$lookup` de personas con préstamos | **B** | Es un requisito del profesor pendiente. Adaptarlo al pipeline que ya prevé nuestro plan (§10, partiendo de los préstamos activos con el índice I5) |
| Recalcular el embedding solo si cambia la sinopsis | **B** | Mejora para la etapa 5 sin cambiar contratos |
| `describir_error` con `ConnectionFailure` y los códigos 13, 18 y 121 | **B** | Combinar con nuestra `traducir_error`, sin exponer datos personales |
| Mensaje de reparación sobre los huérfanos conservados (`configuracion.py`) | **B** | Mejora de texto; mantener a la vez el botón de importación hasta que exista la limpieza segura |
| Pruebas de concurrencia, *rollback*, fotografía y rechazo del esquema | **B** | Reescribirlas sobre nuestros repositorios en `test_mongo_integracion.py`, solo contra `biblioteca_verificacion` |
| Chroma solo con `{id}` (`db_libros.py`) | **C** | Es nuestra etapa 6, con una migración controlada de los metadatos; no ahora, por la restricción sobre ChromaDB |
| `demostrar_indices.py` | **C** | Etapa 10. Reescribirlo para nuestro esquema (`id`, fechas BSON, nuestros índices) y una base desechable autorizada, con `executionStats` |
| Rótulos «MongoDB» en `app.py` y `configuracion.py`, y `mongo_disponible` | **C** | Etapas 13–14. Hoy serían falsos porque la aplicación usa Redis. Más adelante, añadir `mongo_disponible` como alias sin quitar `redis_disponible` hasta la etapa 14 |
| Filas «Colecciones» e «Índices» en la información del sistema | **C** | Añadir claves nuevas a `info_sistema` sin quitar las actuales cuando el servicio use MongoDB |
| Actualizaciones de `INTEGRACION.md` / `README.md` | **C** | Útiles como borrador para la etapa 16; hoy describen su diseño, no el nuestro |
| `docs/DOCUMENTO_PROYECTO.md` / `.pdf` | **C** | Puede servir de referencia de redacción, pero contradice decisiones aprobadas (D5, D7, D8, D10) |
| `db_mongo.py` (suyo) | **D** | Choca por nombre con el nuestro; `collMod` en cada arranque; sin autenticación ni protección de base ajena; otro modelo de datos |
| `db_catalogo.py`, `db_personas.py`, `db_prestamos.py` reescritos | **D** (como archivos) | Duplican nuestros repositorios con otro modelo (`_id`, fechas en texto, un préstamo por libro, ISBN único) y eliminan Redis. Sus ideas ya están recogidas en B |
| Eliminar `db_redis.py` | **D** | Contradice la regla «no eliminar Redis» hasta la etapa 14 |
| `config.py` y `.env.example` (`MONGO_URI`, `MONGO_PUERTO`) | **D** | Modelo de configuración incompatible con `secrets/mongodb_biblioteca.json`; el valor por defecto apunta al contenedor ajeno sin autenticación |
| `requirements.txt` | **D** | Quita `redis`, que se sigue necesitando; la versión de PyMongo es más laxa que la verificada |
| `docker-compose.yml` | **D** | Puerto 27017 ocupado por el contenedor ajeno, sin autenticación; nuestro MongoDB es un servicio nativo. Podría reconsiderarse más adelante como opción para compañeros sin MongoDB, con autenticación y otro puerto |
| Workflow de CI con MongoDB en Docker | **D** ahora / **C** después | Exige el compose anterior; habría que replantearlo cuando la suite de integración esté lista |
| `demo_interfaz.py` sobre un MongoDB real | **D** | Contradice REQUISITOS §138 (demo en memoria, sin servidor) y borraría bases en el servidor configurado |
| Portadas binarias en MongoDB (`AlmacenPortadas`) | **D** | Contradice D5 |
| Eliminar el lector Fernet y la migración de cifrado heredado (servicio e interfaz) | **D** | Contradice D10 y la regla de no eliminar funcionalidades |
| Eliminar `importar_huerfanos` sin sustituto | **D** | Se conserva hasta implementar la detección y la limpieza segura (REQUISITOS §137) |
| Índice único sobre `isbn_normalizado` | **D** | Contradice D8, confirmada |
| Patrón `_CIFRADO` más laxo y supresión de la protección de base ajena | **D** | Debilitan la validación y la seguridad que ya tenemos |

## 17. Recomendación

**No fusionar la rama**, ni ahora ni después de hacer commit de la FASE 15. Tampoco usar `cherry-pick`: su único commit lo cambia todo a la vez. La rama es una migración paralela con otro modelo de datos y no un complemento de la nuestra.

**Orden recomendado**, siempre por fragmentos, reescritos en nuestra rama y con su autorización en cada paso:

1. **Primero, asegurar lo nuestro:** commit de la FASE 15, que sigue pendiente de su autorización. Así el trabajo queda protegido antes de cualquier integración. Conviene también publicar la rama de migración, o al menos comunicar su existencia al equipo, para evitar más trabajo duplicado.
2. **Coordinar con NoJumper1 y miasmee.** Compartirles este análisis y las decisiones D5, D7, D8, D10 y D14, y acordar que el trabajo de MongoDB continúe sobre `feature/mongodb-chroma-migration`.
3. **Clase A, sin tocar el backend:** el aviso de privacidad previo en `ui/vistas/personas.py`, el `try/except` en `_filtrar` y el ajuste de `evaluar_busqueda.py`. Antes de tocar `ui/`, hay que coordinarlo con miasmee como CODEOWNER.
4. **Clase B junto a su etapa:**
   - **etapa 5:** filtro por año aditivo (`anio=` por palabra clave) y recálculo del embedding solo al cambiar la sinopsis;
   - **etapas 8–9:** patrón transaccional de préstamos y sus pruebas de concurrencia y *rollback*;
   - **etapa 10:** índice parcial adaptado y `$lookup`;
   - **etapa 11:** `cifrar_bytes` / `descifrar_bytes`, sin retirar Fernet;
   - **fotografía:** `CampoFoto`, la ficha con foto, `foto_normalizada` y sus pruebas.
5. **Clase C en su etapa:** Chroma solo con id (etapa 6), `demostrar_indices.py` adaptado (etapa 10), rótulos MongoDB y alias `mongo_disponible` (etapas 13–14), y la documentación (etapa 16).
6. **Nunca:** su `db_mongo.py`, la configuración `MONGO_URI` / 27017, el `docker-compose`, la demo sobre servidor, las portadas binarias, el índice ISBN único ni la eliminación de Redis o de Fernet.

**Pruebas después de cada incorporación:**

- `tests/test_arquitectura.py` y `tests/test_api_interfaz.py` (contratos);
- la suite de unidad completa sin servicios;
- `tests/test_interfaz.py` si se toca `ui/`;
- `tests/test_mongo_integracion.py` con `BIBLIOTECA_PRUEBAS_MONGODB=1`, solo contra `biblioteca_verificacion`;
- la verificación de solo lectura de que `chroma_db/`, el modelo activo y el Redis detenido siguen intactos;
- `python demo_interfaz.py` para comprobar que la demo sigue sin pedir servidores.

---

## Tabla final

| Archivo o módulo | Cambio del compañero | Clasificación | Acción recomendada |
|---|---|---|---|
| `ui/vistas/personas.py` (`mostrar_aviso`, `alta`) | Aviso de privacidad aceptado antes de capturar | A | Incorporar el fragmento, coordinado con miasmee |
| `ui/vistas/libros.py` (`_filtrar`) | `try/except` y `manejar_error` | A | Incorporar sobre la firma actual |
| `evaluar_busqueda.py` | Títulos desde la lista de libros | A | Incorporar el fragmento |
| `ui/vistas/libros.py` (combo Año) + `servicios.filtrar_catalogo` | Filtro por año; la firma cambia | B | `anio=""` opcional por palabra clave; conservar `libros` |
| `ui/componentes.py` (`CampoFoto`, tipo `"foto"`) | Selector de fotografía | B / C | Incorporar cuando exista la fotografía en nuestro backend |
| `ui/vistas/personas.py` (foto en el formulario y la ficha) | Foto descifrada en la ficha ARCO | B / C | Igual que el anterior |
| `seguridad.py` (`cifrar_bytes` / `descifrar_bytes`) | Cifrado de binarios | B | Añadir sin quitar Fernet |
| `seguridad.py` (quitar Fernet) | Elimina el lector heredado | D | No incorporar (D10) |
| `db_prestamos.py` | Préstamo transaccional, un documento por libro | B (patrón) / D (archivo) | Adaptar el patrón a D7/D14 en las etapas 8–9 |
| `db_mongo.py` (`ux_prestamos_libro_activo`) | Índice parcial único | B | Rediseñarlo para nuestro modelo en la etapa 10 |
| `db_personas.py` (`consulta_con_prestamos`) | `$lookup` | B | Adaptarlo al pipeline del plan §10 |
| `db_personas.py` (resto) | Repositorio de personas con `_id` y foto | D (archivo) | No incorporar; ideas en B |
| `db_catalogo.py` | `CatalogoMongo` con `_id` e ISBN único | D | No incorporar (D8 y duplicación) |
| `db_mongo.py` (suyo) | Conexión sin autenticación, `collMod` en cada arranque | D | No incorporar; choca con el nuestro |
| `db_redis.py` | Eliminado | D | Conservar hasta la etapa 14 |
| `db_libros.py` | Chroma solo `{id}`; `buscar` sin `where` | C | Etapa 6, con migración controlada |
| `servicios.py` (recálculo del embedding solo si cambia la sinopsis) | Optimización | B | Etapa 5 |
| `servicios.py` (`describir_error` Mongo) | Nuevos casos de error | B | Combinar con `traducir_error` |
| `servicios.py` (API: renombres y métodos eliminados) | Rompe contratos | D / C | Solo cambios aditivos y alias en las etapas 13–14 |
| `servicios.py` (`foto_persona`, `vista_previa_foto`) | Nuevos métodos | B / C | Implementar sobre nuestros repositorios cuando toque la fotografía |
| `portadas.py` (`AlmacenPortadas` binario) | Portadas en MongoDB | D | No incorporar (D5) |
| `portadas.py` (`foto_normalizada`, `png_ajustado`) | Utilidades de imagen | B | Extraer para la fotografía |
| `ui/app.py` | Rótulos MongoDB y `mongo_disponible` | C | Etapas 13–14 |
| `ui/vistas/configuracion.py` (sin migración de cifrado ni importar huérfanos) | Quita funciones | D | Conservar las funciones |
| `ui/vistas/configuracion.py` (mensaje de reparación, filas de colecciones e índices) | Mejora informativa | B / C | Mensaje ahora; las filas tras la integración |
| `config.py` / `.env.example` | `MONGO_URI` / `MONGO_PUERTO` en 27017; quita Redis | D | No incorporar (conflicto semántico silencioso) |
| `requirements.txt` | Quita `redis`; `pymongo>=4.10` | D | Mantener el nuestro |
| `docker-compose.yml` | `mongo:9` en 27017 sin autenticación | D | No incorporar; quizá más adelante como opción con autenticación y otro puerto |
| `.github/workflows/pruebas.yml` | CI con MongoDB en Docker | D / C | Replantear cuando exista la suite de integración |
| `demo_interfaz.py` | Demo sobre un MongoDB real con `drop_database` | D | Mantener la demo en memoria (REQUISITOS §138) |
| `verificar.py` | Verifica MongoDB y ejecuta `preparar_base` | D | Ya tenemos el verificador de la migración |
| `demostrar_indices.py` | `explain()` antes y después de crear los índices | C | Adaptarlo en la etapa 10 |
| `validaciones.py` (`QUITAR_FOTOGRAFIA`) | Constante para quitar la foto | B / C | Con la fotografía |
| `gestionar_secretos.py` | Quita la línea de la llave heredada | D | Conservar (D10) |
| `main.py` | Arranque con PyMongo | C | Etapa 14 |
| `tests/` (concurrencia, *rollback*, foto, esquema) | Pruebas nuevas | B | Reescribirlas en `test_mongo_integracion.py` |
| `tests/` (conftest con MongoDB en 27017 y `drop_database`) | Infraestructura de pruebas | D | No incorporar; no ejecutar en este equipo |
| `README.md`, `INTEGRACION.md` | Documentación de su diseño | C | Borrador para la etapa 16 |
| `docs/DOCUMENTO_PROYECTO.md` / `.pdf` | Documento de entrega | C | Referencia de redacción; contradice decisiones aprobadas |
| `.gitignore` | Entradas de Redis cambiadas por las de Mongo | C | Revisarlo en la etapa 14 (se fusiona limpio) |
