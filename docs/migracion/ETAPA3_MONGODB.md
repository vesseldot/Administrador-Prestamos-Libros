# Etapa 3: capa documental MongoDB con PyMongo

**Rama:** `feature/mongodb-chroma-migration`.
**Fecha:** 7 de diciembre de 2026.

Los comandos se ejecutan desde la raíz del repositorio, con el entorno virtual del proyecto activado (`docs/INSTALACION.md`).

**Estado de la etapa:**

| Parte | Estado |
|---|---|
| Configuración centralizada de PyMongo (`db_mongo.py`) | Hecha. Conexión autenticada al primario de `rs0` comprobada con una consulta real |
| Colecciones, validadores `$jsonSchema` e índices de identidad (`esquemas_mongo.py`) | Hecha. Base `biblioteca` preparada y vacía, en la **versión 2 del esquema** (D8); la segunda ejecución no cambia nada |
| Decisión D8 (ISBN) | **Confirmada y aplicada.** `isbn` tal como se escribió más `isbn_normalizado` auxiliar con índice **normal, no único**: el ISBN identifica la edición y `id` el ejemplar (secciones 5.1 y 9.1) |
| Repositorios de libros, personas y préstamos | Hechos, en paralelo a los de Redis. `ServicioBiblioteca` todavía no los usa |
| Pruebas | 18 unitarias (17 de MongoDB y 1 de configuración; corren también en CI) y 62 de integración contra el servidor real (las 57 de la etapa y 5 de D8), todas correctas. La suite anterior sigue en 276 correctas y 1 omitida |

**Qué no hace esta etapa:**
- no migra datos de Redis ni cambia la aplicación, que sigue funcionando con Redis;
- no toca ChromaDB, Qwen3, la dimensión de los embeddings ni la búsqueda semántica;
- no modifica la interfaz, la API de `ServicioBiblioteca`, las credenciales, el servicio de Windows ni los contenedores antiguos;
- no amplía ningún permiso de MongoDB.

---

## 1. Arquitectura de conexión

```mermaid
flowchart LR
    UI["ui/ (Tkinter)"] --> SV["servicios.py<br/>ServicioBiblioteca"]
    SV --> RD["Repositorios Redis<br/>(en uso)"]
    SV -. "etapa 5 y siguientes" .-> RM
    subgraph RM["Repositorios MongoDB (etapa 3, aún sin usar)"]
        CM["db_catalogo_mongo<br/>CatalogoMongo"]
        PM["db_personas_mongo<br/>GestorPersonasMongo"]
        PR["db_prestamos_mongo<br/>GestorPrestamosMongo"]
    end
    RM --> DB["db_mongo<br/>conexión, errores,<br/>transacciones, fechas"]
    ES["esquemas_mongo<br/>validadores e índices"] --> DB
    CLI["migracion/preparar_mongodb.py"] --> ES
    DB --> MG[("MongoDB 9.0.8<br/>rs0 · 127.0.0.1:27018")]
```

La línea discontinua indica lo que **todavía no existe**: el servicio sigue usando los repositorios de Redis. La interfaz no importa ningún módulo de MongoDB, y `tests/test_arquitectura.py` lo comprueba: `pymongo`, `bson` y los cinco módulos nuevos están en la lista de módulos prohibidos para `ui/`.

| Módulo | Responsabilidad |
|---|---|
| `db_mongo.py` | Lee la configuración, crea el cliente, verifica el *replica set* y el primario, comprueba la disponibilidad y cierra la conexión. También traduce los errores de PyMongo, ejecuta transacciones (`en_transaccion`), genera contadores y convierte fechas |
| `esquemas_mongo.py` | Define los validadores e índices. `preparar_base` aplica cambios (rol admin); `comprobar_esquema` y `exigir_esquema` solo leen (rol app) |
| `db_catalogo_mongo.py` | Libros: misma interfaz que `CatalogoRedis`, más filtros y actualización parcial |
| `db_personas_mongo.py` | Personas: misma interfaz que `GestorPersonas`, con el cifrado existente, más el cupo de préstamos |
| `db_prestamos_mongo.py` | Préstamos: primitivas de acceso a datos con sesión, consultas y conteos |
| `migracion/preparar_mongodb.py` | Script de administración: prepara la base o la revisa (`--comprobar`) |

---

## 2. Configuración

**No se inventaron variables nuevas para la conexión.** Los datos ya estaban en el archivo que creó `migracion/inicializar_mongodb.py` en la etapa 2. `config.py` solo añade su ruta y un tiempo de espera:

| Valor | Origen | Por defecto |
|---|---|---|
| `config.ARCHIVO_CREDENCIALES_MONGODB` | `BIBLIOTECA_DIR_SECRETOS` + `mongodb_biblioteca.json` | `secrets/mongodb_biblioteca.json` (excluido de Git) |
| `config.MONGODB_TIMEOUT_SEGUNDOS` | `MONGODB_TIMEOUT` (1 a 60) | 5 |

Claves del archivo de credenciales (los valores secretos no se muestran): `host`, `puerto`, `replica_set`, `base`, `auth_source`, `creado`, `app.usuario`, `app.contrasena`, `admin.usuario` y `admin.contrasena`.

**Por qué no hay `MONGODB_URI` ni `MONGODB_DB`.** El plan las proponía, pero una URI con usuario y contraseña dejaría la contraseña en `.env`, y el archivo de credenciales ya tenía todos los datos. `cargar_configuracion` lee el rol pedido y PyMongo recibe usuario y contraseña **como argumentos, no dentro de una URI**. `uri_sin_credenciales()` existe solo para documentar el destino.

Opciones del cliente (`crear_cliente`):

| Opción | Valor | Motivo |
|---|---|---|
| `replicaSet` | `rs0` | Las transacciones exigen *replica set*; si el servidor no pertenece a él, la conexión falla |
| `authSource` | `admin` | Los usuarios se crearon en `admin` |
| `readPreference` | `primary` | Obligatoria dentro de transacciones; lecturas consistentes |
| `w` | `majority` | Una escritura confirmada no se pierde por una elección |
| `retryWrites`, `retryReads` | `True` | Reintento automático ante fallos de red transitorios |
| `serverSelectionTimeoutMS`, `connectTimeoutMS` | `MONGODB_TIMEOUT` × 1000 | Error claro en segundos si el servicio está detenido |
| `tz_aware` | `True` | Las fechas se leen con zona UTC |
| `appname` | `biblioteca` | Identifica las conexiones en el registro del servidor |

Uso:

```python
from db_mongo import ConexionMongo
from db_catalogo_mongo import CatalogoMongo

with ConexionMongo() as conexion:        # rol "app" y la base del archivo de credenciales
    conexion.verificar()                 # replica set, primario y una consulta autenticada
    catalogo = CatalogoMongo(conexion.db)
```

`ConexionMongo` cierra el cliente al salir del `with` o con `cerrar()`; cerrarla dos veces no falla. Si se usa cerrada, lanza `ErrorConexionMongo`. Ni `repr()` de la configuración ni el de la conexión muestran la contraseña (`contrasena` tiene `repr=False`).

---

## 3. Autenticación y permisos

| Usuario | Roles (comprobados con `connectionStatus`) | Uso en esta etapa |
|---|---|---|
| `app_biblioteca` | `readWrite` en `biblioteca` y en `biblioteca_verificacion` | Toda la operación normal: lecturas, altas, cambios y bajas. También `comprobar_esquema` |
| `admin_biblioteca` | `root` en `admin` | Solo `preparar_base` (crear colecciones, `collMod`, `createIndex`) y, en las pruebas, simular estados anteriores del esquema |

La prueba `test_00_permisos_de_los_usuarios` comprueba antes que nada que `app_biblioteca`:
- **tiene** `find`, `insert`, `update`, `remove`, `createCollection` y `createIndex` en las dos bases;
- **no tiene** `collMod`, `bypassDocumentValidation`, `dropDatabase` ni `createUser`.

Consecuencias:
- La aplicación no puede cambiar ni desactivar un validador. Lo comprueban las pruebas: `collMod` y `bypass_document_validation=True` como app devuelven el código 13.
- Por eso los validadores los aplica el administrador con un script aparte, y la aplicación solo **revisa** que estén.
- **No se modificó ningún rol.** La base de pruebas ya estaba autorizada para `app_biblioteca` desde la etapa 2.

Traducción de errores (`db_mongo.traducir_error` y `operacion_mongo`):

| Error de PyMongo | Excepción de la capa | Mensaje |
|---|---|---|
| Código 18 (autenticación) | `ErrorAutenticacionMongo` | Usuario y archivo a revisar; sin la contraseña |
| Código 13 (sin permiso) | `ErrorPermisoMongo` | Usuario que no tiene permiso |
| `ConnectionFailure` (incluye el tiempo de espera) | `ErrorConexionMongo` | Destino, segundos y qué revisar (servicio y nombre del *replica set*) |
| Código 121 (esquema) | `DocumentoRechazado` | Colección y **nombres** de los campos, nunca los valores |
| 11000 (llave duplicada) | `ValueError` en los repositorios | «Ya existe un libro con id…», «Ese correo ya está registrado» |
| Etiqueta `TransientTransactionError` o `UnknownTransactionCommitResult` | Se relanza sin cambios | `with_transaction` necesita el error original para reintentar |

Todas heredan de `ErrorMongo`.

---

## 4. Base de datos y colecciones

| Base | Uso |
|---|---|
| `biblioteca` | Base del proyecto, la del archivo de credenciales. **Preparada y vacía** (sección 4.3) |
| `biblioteca_verificacion` | Base desechable de la etapa 2, ya autorizada para `app_biblioteca`. La usan las pruebas de integración; al terminar se borran sus colecciones y la base desaparece, como espera `migracion/verificar_mongodb.py` |

No se creó ninguna otra base.

| Colección | Contenido |
|---|---|
| `libros` | Ficha del libro: los 13 campos del profesor, más `isbn_normalizado`, `fecha_alta` y `fecha_actualizacion`. Sin sinopsis |
| `personas` | Los 15 campos del profesor (13 cifrados), más `correo_hash`, fechas técnicas y `prestamos_activos` |
| `prestamos` | Un documento por operación de préstamo, con 1 a 3 libros, cada uno con su estado |
| `contadores` | `{_id: "persona" \| "prestamo", valor}` para generar `P0001` y `PR000001` |
| `meta` | Marca de la aplicación: `{_id: "aplicacion", aplicacion: "biblioteca", version_esquema: 2, creada, actualizada}`. La versión 1 fue la inicial de la etapa; la 2 aplica D8 |

### 4.1 Protección ante bases ajenas

Sustituye al prefijo `bib:` y a `ErrorBaseOcupada` de Redis. `preparar_base` acepta una base:
- **vacía**, que primero marca con el documento `meta`;
- o una base que **ya tiene** ese documento con `aplicacion: "biblioteca"`.

Si la base tiene colecciones y no tiene la marca, lanza `BaseAjena` sin escribir nada. La marca se escribe **antes** de crear las demás colecciones: si el proceso se interrumpe a mitad, el siguiente intento reconoce la base como propia y termina el trabajo.

### 4.2 `preparar_base`: primero revisa, después escribe

1. **Revisión previa (sin escribir):**
   - base ajena;
   - versión de esquema más nueva que el código;
   - documentos existentes que **no cumplirían** el validador nuevo (`count_documents({"$nor": [{"$jsonSchema": …}]})`);
   - índices con el mismo nombre sobre otros campos;
   - índices sobre el mismo campo con **otra opción `unique`** que no creó la aplicación (por ejemplo, un índice único sobre `isbn_normalizado` en una base que ya está en la versión 2);
   - **valores repetidos o ausentes** en los campos que llevarán índice único (agregación `$group`; se informa cuántos, no cuáles).

   Si hay cualquier problema, lanza `ErrorEsquema` con la lista y **no cambia nada**. Nunca borra documentos ni colecciones para poder continuar, ni toca índices ajenos.
2. **Colecciones:** crea las que faltan con su validador. En las existentes, compara el validador guardado con el del código (JSON canónico) y solo si difiere aplica `collMod`.
3. **Índices:** crea los que faltan (únicos los de identidad, normal el de `isbn_normalizado`). Después **retira** los índices de una versión anterior del esquema que ya no corresponden. Hoy solo hay uno: `isbn_normalizado_unico` de la versión 1 (sección 9.1).
4. **`meta`:** solo se actualiza si algo cambió o si la versión guardada es anterior.

El informe de cada colección es `creada`, `actualizada` o `sin_cambios`. El de cada índice es `creado`, `retirado` o `sin_cambios`.

### 4.3 Ejecución sobre la base del proyecto

```text
python migracion/preparar_mongodb.py --comprobar   # antes: "falta" en las 5 colecciones (código 1)
python migracion/preparar_mongodb.py               # 5 colecciones creadas, 5 índices creados, meta creada
python migracion/preparar_mongodb.py               # todo "sin_cambios": "la base ya estaba preparada"
python migracion/preparar_mongodb.py --comprobar   # las 5 "correcta" (código 0)
```

Esa primera preparación dejó la base en la versión 1 del esquema. Tras confirmar D8 se pasó a la versión 2 con el mismo script (sección 9.1):

```text
python migracion/preparar_mongodb.py --comprobar   # código 1: versión 1, validador de libros distinto,
                                                   # falta el índice normal y sobra el único
python migracion/preparar_mongodb.py               # libros "actualizada"; libros.isbn_normalizado "creado";
                                                   # libros.isbn_normalizado_unico "retirado"; meta versión 2
python migracion/preparar_mongodb.py               # todo "sin_cambios": "la base ya estaba preparada"
python migracion/preparar_mongodb.py --comprobar   # las 5 "correcta", versión de esquema 2 (código 0)
```

Estado resultante de `biblioteca`, leído con `app_biblioteca`. La fecha `creada` de `meta` se conservó; solo cambiaron `version_esquema` y `actualizada`:

| Colección | Documentos | Validación | Campos obligatorios | Índices |
|---|---|---|---|---|
| `libros` | 0 | `strict` / `error` | 16 | `_id_`, `id_unico` (único), `isbn_normalizado` (normal) |
| `personas` | 0 | `strict` / `error` | 21 | `_id_`, `id_unico`, `correo_hash_unico` |
| `prestamos` | 0 | `strict` / `error` | 6 | `_id_`, `id_unico` |
| `contadores` | 0 | `strict` / `error` | 2 | `_id_` |
| `meta` | 1 | `strict` / `error` | 5 | `_id_` |

`--base biblioteca_verificacion` permite ensayar en la base desechable. El script rechaza cualquier otra base (código 2).

---

## 5. Validadores `$jsonSchema`

Todas las colecciones usan `validationLevel: "strict"` (se valida toda inserción y actualización) y `validationAction: "error"` (el documento inválido se rechaza con `WriteError` código 121).

**No se usa `additionalProperties: false`:** así un campo técnico nuevo no obliga a migrar los datos. A cambio, los campos que **no deben** existir se prohíben de forma explícita con `{"not": {}}`, que ningún valor cumple.

### 5.1 `libros`

| Campo | Tipo BSON | Regla del esquema |
|---|---|---|
| `id` | string | `^[A-Za-z0-9_-]{1,40}$` (la misma de `validaciones.RE_ID_LIBRO`), índice único. Identifica el ejemplar y es el vínculo con ChromaDB |
| `isbn` | string | Como lo escribió el operador: dígitos, `X`, guiones o espacios, de 10 a 20 caracteres |
| `isbn_normalizado` | string | Obligatorio, `^([0-9]{9}[0-9X]\|[0-9]{13})$`, índice **normal (no único)** |
| `titulo`, `autor` | string | 1 a 200 caracteres |
| `editorial` | string | 1 a 120 |
| `genero` | string | 1 a 60 (Python lo guarda en minúsculas) |
| `tema` | string | 1 a 80 |
| `idioma` | string | `^[a-z]{2,3}$` |
| `pasta` | string | `enum`: `blanda`, `dura`, `digital` |
| `anio` | int | ≥ 1 |
| `paginas` | int | ≥ 1 |
| `calificacion` | double | 0 a 5 |
| `disponible` | bool | — |
| `fecha_alta`, `fecha_actualizacion` | date | Obligatorias (las pone el repositorio) |
| `sinopsis` | — | **Prohibida** (decisión D2: una sola copia, en ChromaDB) |

**ISBN (decisión D8, confirmada).** Hay dos campos:
- **`isbn`** conserva **exactamente** lo que se recibió, con guiones o espacios. Es el formato de los 200 libros de ejemplo y el que muestra la interfaz; no cambia.
- **`isbn_normalizado`** es un campo auxiliar sin guiones ni espacios y con la `X` en mayúscula. Sirve para buscar y comparar: `978-0-306-40615-7`, `9780306406157` y `978 0 306 40615 7` dan el mismo valor.

**El índice de `isbn_normalizado` no es único.** El ISBN identifica una **edición** y `id` identifica el **registro del ejemplar**: la biblioteca puede tener varios ejemplares de la misma edición, cada uno con su `id`. Solo `id` tiene índice único.

Reparto de responsabilidades:
- **Python calcula y valida** el auxiliar en `db_catalogo_mongo.calcular_isbn_normalizado`. Exige tres cosas:
  - que el ISBN original cumpla el mismo patrón que el validador del servidor;
  - que el dígito de control sea correcto (`isbn_valido`, que MongoDB no puede comprobar);
  - que el resultado tenga la forma de 10 o 13 caracteres.

  Si algo falla, lanza `ValueError("ISBN inválido…")` antes de escribir. Por ejemplo, rechaza un tabulador dentro del ISBN, que `normalizar_isbn` habría quitado sin avisar.
- **El `$jsonSchema`** lo exige (`required`) y comprueba su patrón. Además, lleva una `description` que documenta en la propia base el sentido de `id`, `isbn` e `isbn_normalizado`.
- **La API no lo expone.** `PROYECCION` lo excluye de todas las lecturas (`obtener`, `obtener_varios`, `listar`, `filtrar`, `buscar_por_isbn`, `actualizar`, `cambiar_disponibilidad`). Los diccionarios que consume la interfaz tienen las mismas claves que los de `CatalogoRedis`.
- **Consultas por ISBN:**
  - `ids_por_isbn(isbn)` da los ids de los ejemplares de una edición;
  - `buscar_por_isbn(isbn)` da sus fichas;
  - las dos aceptan el ISBN con o sin guiones y devuelven los resultados en orden natural;
  - `dueno_isbn` se conserva por compatibilidad con `CatalogoRedis` y regresa el primer ejemplar.

### 5.2 `personas`

| Campo | Tipo BSON | Regla del esquema |
|---|---|---|
| `id` | string | `^P[0-9]{4,}$`, índice único |
| 13 campos cifrados | string | `^v2:[A-Za-z0-9_-]{38,}={0,2}$` (sección 7) |
| `tipo_usuario` | string | `enum`: `Alumno`, `Profesor`, `Externo` (de `validaciones.TIPOS_USUARIO`) |
| `acepta_aviso_privacidad` | bool | `enum: [true]` |
| `correo_hash` | string | `^[0-9a-f]{64}$` (HMAC-SHA256), índice único |
| `fecha_aviso`, `fecha_registro`, `fecha_actualizacion` | date | Obligatorias |
| `prestamos_activos` | int | 0 a 3 (`config.MAX_LIBROS_POR_PERSONA`) |
| `edad`, `nombre_completo` | — | **Prohibidos:** se calculan al leer; guardarlos dejaría datos personales en claro |

### 5.3 `prestamos`

| Campo | Tipo BSON | Regla del esquema |
|---|---|---|
| `id` | string | `^PR[0-9]{6,}$`, índice único |
| `persona_id` | string | `^P[0-9]{4,}$` |
| `fecha_prestamo`, `fecha_limite` | date | — |
| `estado` | string | `activo`, `parcial` o `devuelto` |
| `libros` | array | De 1 a 3 elementos |
| `libros[].libro_id` | string | Patrón del id de libro |
| `libros[].titulo`, `libros[].autor` | string | 1 a 200 (copiados para conservar el historial si el libro se elimina) |
| `libros[].estado` | string | `activo` o `devuelto` |
| `libros[].fecha_devolucion` | date o null | `oneOf`: un elemento activo no tiene fecha y uno devuelto sí |

### 5.4 `contadores` y `meta`

- `contadores`: `_id` en `{persona, prestamo}` y `valor` int o long ≥ 1.
- `meta`: `_id: "aplicacion"`, `aplicacion: "biblioteca"`, `version_esquema` int ≥ 1, `creada` y `actualizada` de tipo date.

### 5.5 Lo que el esquema no valida

Lo valida Python antes de guardar:
- dígito de control del ISBN;
- año no posterior al próximo;
- formato de correo, teléfono, código postal y fecha de nacimiento;
- listas de género, estado y ocupación de la persona;
- coherencia entre el `estado` del préstamo y los de sus libros (la calcula MongoDB en la misma actualización, sección 8.3).

---

## 6. Tipos BSON

| Python | BSON | Devuelto por la API |
|---|---|---|
| `str` | string | `str` |
| `int` (cabe en 32 bits) | int | `int` |
| `float` | double | `float` |
| `bool` | bool | `bool` |
| `datetime` con zona | date (UTC, milisegundos) | Texto ISO **en hora local** (`AAAA-MM-DDTHH:MM:SS`), como `db_redis.marca_tiempo` |
| `None` | null | `""` en `fecha_devolucion`, como con Redis |

Detalles:
- **`calificacion`:** un `4` entero sería `int` y el esquema lo rechaza. `validar_libro` lo convierte siempre a `float` (`4.0`), y una prueba confirma el rechazo de un `4` insertado directamente.
- **`fecha_nacimiento`** sigue siendo string `AAAA-MM-DD` (instrucción del profesor). Además se guarda cifrada.
- **`fecha_limite`** es un día del calendario: se guarda como date a las 00:00 UTC y se devuelve como `AAAA-MM-DD` sin convertir de zona, para que no cambie de día. El día se calcula en hora local, como con Redis.
- **Milisegundos:** MongoDB guarda milisegundos. `ahora_utc()` trunca los microsegundos para que lo escrito y lo leído coincidan.

---

## 7. Cifrado de personas

Se reutiliza **sin cambios** el cifrado auditado en la etapa 1 (`seguridad.Cifrador`): AES-256-GCM por campo, llave derivada con HKDF y datos asociados (AAD) `persona:{id}:{campo}`.

- **Token:** `v2:` + base64 urlsafe de nonce (12 bytes) + texto cifrado + etiqueta (16 bytes). Un valor vacío ocupa 28 bytes, es decir, 38 caracteres más `==`. De ahí el patrón `^v2:[A-Za-z0-9_-]{38,}={0,2}$`.
- **Campos opcionales vacíos** (`apellido_materno`, `calle_numero`, `colonia`, `ciudad`) también se cifran, así que el esquema los exige siempre sin revelar si el dato existe.
- **Tokens heredados de Fernet** (sin `v2:`) se rechazan. Si en la migración aparece alguno, debe volver a cifrarse antes con `GestorPersonas.migrar_cifrado_heredado`, que ya existe.
- **Correo único sin guardarlo en claro:** `correo_hash` (HMAC-SHA256 del correo normalizado) con índice único.

Qué valida cada capa:

| Comprobación | Python, antes de cifrar (`validar_persona`) | MongoDB (`$jsonSchema`) | Cifrado (AAD) |
|---|---|---|---|
| Nombre y apellido paterno obligatorios; longitudes | Sí | — | — |
| Fecha `AAAA-MM-DD` y edad de 0 a 120 | Sí | — | — |
| Correo, teléfono de 10 dígitos, CP de 5 dígitos | Sí | — | — |
| Género, estado y ocupación de su lista | Sí | — | — |
| `tipo_usuario` de su lista | Sí | Sí (`enum`) | — |
| Aviso de privacidad aceptado | Sí | Sí (`bool`, `enum: [true]`) | — |
| Los 13 campos existen y están cifrados (ningún dato en claro) | — | Sí (patrón `v2:`) | — |
| Correo no repetido | — | Sí (índice único de `correo_hash`) | — |
| Un valor no se copió de otra persona u otro campo | — | — | Sí (falla el descifrado) |
| Edad y nombre completo no se guardan | — | Sí (prohibidos) | — |

**Sin datos personales en registros ni errores:**
- `operacion_mongo` relanza los errores de escritura **sin encadenar el original** (`from None`). El texto de PyMongo puede incluir el valor rechazado (`errInfo.consideredValue`) o el documento entero (`op`).
- Al registro solo van la colección y los nombres de los campos.
- Los mensajes de los repositorios usan identificadores, nunca nombres ni correos.
- Lo comprueban una prueba unitaria y otra de integración, con `caplog`: el teléfono rechazado no aparece en el mensaje ni en el registro.

---

## 8. Repositorios

Las firmas y los diccionarios devueltos coinciden con los repositorios de Redis, para que el cambio de la etapa 5 no altere la API de `ServicioBiblioteca` ni las vistas. Dos pruebas guardan el mismo libro y la misma persona en Redis (fakeredis) y en MongoDB y comparan la salida: mismas claves, mismos valores y mismos tipos, salvo las fechas.

### 8.1 `CatalogoMongo` (libros)

| Operación pedida | Método | Nota |
|---|---|---|
| Insertar libro | `insertar(libro, session=None)` | Valida con `validar_libro`, convierte tipos, rechaza id o ISBN repetidos (`ValueError`) |
| Recuperar por identificador | `obtener(id)`, `existe(id)` | `None` si no existe |
| Consultar varios identificadores | `obtener_varios(ids)` | `{id: libro}`; para completar los resultados de ChromaDB |
| Obtener catálogo | `listar()`, `ids()`, `contar()` | Orden natural (`libro9` < `libro10`), como Redis |
| Filtrar por género, año y disponibilidad | `filtrar(genero, anio, anio_desde, anio_hasta, disponible)` | Combinables; el género sin distinguir mayúsculas |
| Actualizar metadatos | `actualizar(id, cambios)`, `guardar(libro, nuevo=False)` | Parcial o completa; el `id` no cambia (vínculo con ChromaDB); conserva `fecha_alta` |
| Eliminar libro | `eliminar(id)`, `eliminar_lote(ids)` | El índice libera el ISBN |
| Compatibilidad con Redis | `guardar`, `guardar_lote`, `restaurar`, `dueno_isbn`, `contar_disponibles` | `guardar_lote` es todo o nada (transacción) |
| Primitiva del préstamo | `cambiar_disponibilidad(id, disponible, solo_si, session)` | Escritura condicional; devuelve el libro anterior o `None` |

La búsqueda semántica **sigue siendo de ChromaDB**: el repositorio no hace búsquedas de texto.

### 8.2 `GestorPersonasMongo` (personas)

| Operación | Método | Nota |
|---|---|---|
| Registrar persona | `registrar(datos)` | Valida, cifra e inserta. El contador y la inserción van en una transacción: un correo repetido no consume número |
| Recuperar / consultar por id | `obtener(id)`, `existe(id)` | Descifra; calcula `edad` y `nombre_completo`; `num_prestamos` = `prestamos_activos` |
| Consultar catálogo | `listar(ids, solo_con_prestamos, tipo_usuario)`, `ids()`, `contar()`, `buscar(texto, …)` | `buscar` descifra en memoria (los campos cifrados no se pueden consultar). `tipo_usuario`, que está en claro, se filtra en MongoDB |
| Actualizar información | `actualizar(id, datos)` | Rectificación ARCO: vuelve a cifrar con nonces nuevos; conserva `fecha_registro` y `fecha_aviso` |
| Cancelación ARCO | `eliminar(id)` | Borrado condicional a `prestamos_activos: 0`; el historial conserva solo el id |
| Acceso ARCO | `exportar_datos(id, prestamos)` | Igual que con Redis |
| Cupo de préstamos | `cupo_disponible`, `reservar_cupo(id, n, session)`, `liberar_cupo(id, n, session)` | Escritura condicional sobre el contador: dos préstamos simultáneos no superan el límite |

### 8.3 `GestorPrestamosMongo` (préstamos)

La coordinación completa del préstamo y la devolución corresponde a la etapa 9 (transacciones), como pidió la especificación. Esta etapa deja las **primitivas**, todas con `session`:

| Método | Qué hace |
|---|---|
| `insertar(persona_id, libros, session)` | Guarda el documento del préstamo (1 a 3 libros distintos) con `fecha_limite` = hoy + `DIAS_PRESTAMO`. Solo datos: no reserva cupo ni cambia la disponibilidad |
| `marcar_devueltos(prestamo_id, libro_ids=None, session)` | Devolución parcial o total: `libros.$[e]` con `array_filters` solo en los elementos activos indicados y, en la misma transacción, una actualización con tubería que recalcula `estado` |
| `activos_de`, `historial_de`, `activo_de_libro`, `activos`, `recientes`, `obtener`, `obtener_documento` | Consultas |
| `contar_activos`, `contar_activos_de`, `contar_total`, `personas_con_prestamo` | Conteos con agregación y `distinct` |

**Filas compatibles con la interfaz (D14).** Cada libro prestado se devuelve como una fila con los mismos campos que con Redis:
- `id`, `persona_id`, `libro_id`, `titulo`, `autor`, `fecha_prestamo`, `fecha_limite`, `fecha_devolucion`, `estado`, `vencido` y `estado_visible`;
- más `prestamo_id` y `estado_prestamo`.

El `id` de la fila es compuesto, `PR000012:libro10`. `agrupar_por_prestamo` convierte la lista de filas que devuelve la interfaz en `{préstamo: [libros]}`.

**Cómo se componen en una transacción** (lo que hacen las pruebas; el servicio lo hará en la etapa 9):

```python
def prestar(sesion):
    personas.reservar_cupo(persona_id, len(ids), session=sesion)              # límite de 3, condicional
    libros = [catalogo.cambiar_disponibilidad(i, False, solo_si=True, session=sesion) for i in ids]
    if None in libros:
        raise ValueError("Algún libro no existe o no está disponible.")      # aborta todo
    return prestamos.insertar(persona_id, libros, session=sesion)

filas = db_mongo.en_transaccion(db, prestar)   # snapshot, mayoría, primario; reintenta errores transitorios
```

`operacion_mongo` deja pasar sin traducir los errores con etiqueta de transacción. Si los tradujera, `with_transaction` no podría reintentar un `WriteConflict`.

---

## 9. Índices

Los indispensables para la integridad de los identificadores, más el de búsqueda por ISBN (D8):

| Colección | Índice | Campo | Tipo | Justificación |
|---|---|---|---|---|
| `libros` | `id_unico` | `id` | Único | Identificador del ejemplar y vínculo con ChromaDB |
| `libros` | `isbn_normalizado` | `isbn_normalizado` | **Normal** | Buscar los ejemplares de una edición, con el ISBN escrito con o sin guiones. No es único: varios ejemplares comparten ISBN (D8) |
| `personas` | `id_unico` | `id` | Único | Identificador de la persona |
| `personas` | `correo_hash_unico` | `correo_hash` | Único | Correo único sin guardarlo en claro |
| `prestamos` | `id_unico` | `id` | Único | Identificador del préstamo (devoluciones) |

- Antes de crear los únicos, `preparar_base` busca valores repetidos o ausentes y conflictos con índices existentes, y se detiene si los hay (prueba `test_05_duplicados_impiden_crear_indices_unicos`).
- **Uso comprobado con `explain()`** en la prueba `test_08_las_consultas_por_identificador_e_isbn_usan_sus_indices`:
  - las búsquedas por `id` (en las tres colecciones) y por `correo_hash` usan su índice único con la etapa `EXPRESS_IXSCAN`, la ruta rápida de MongoDB 9 para la igualdad sobre un índice único;
  - la búsqueda por `isbn_normalizado` usa `IXSCAN` sobre `isbn_normalizado`;
  - ninguna hace `COLLSCAN`;
  - además, `$indexStats` (leído con el administrador, porque `readWrite` no incluye ese privilegio) muestra que `ids_por_isbn` y `obtener` del repositorio incrementan los accesos de `isbn_normalizado` e `id_unico`.
- `contadores` y `meta` usan el índice `_id_` que MongoDB crea siempre. `listIndexes` no le pone `unique`, pero `_id` es único por definición.
- **No se crearon** los índices de rendimiento del plan (I3, I4 e I8 a I10) ni el de `chroma_outbox` (I11). Se crearán en la etapa 10, después de medir las consultas reales con `explain("executionStats")`.
- **«Un libro, un préstamo activo» no es un índice.** Un índice único parcial sobre `libros.libro_id` no sirve: el filtro parcial evalúa el documento, no el elemento, y un préstamo `parcial` con ese libro ya devuelto bloquearía un préstamo nuevo. Lo garantiza la escritura condicional `disponible: true → false` dentro de la transacción. La prueba de concurrencia lo comprueba: dos préstamos simultáneos del mismo libro, uno confirmado y otro rechazado tras el reintento. El préstamo se hace por `id` (ejemplar), así que dos ejemplares de la misma edición se prestan por separado.

### 9.1 Migración del índice de ISBN (versión 1 → 2 del esquema)

La versión 1 creó `isbn_normalizado_unico` (único). D8 exige un índice normal. Antes de implementar el cambio se comprobó en la base desechable cómo se comporta MongoDB 9.0.8:
- **`collMod` no puede quitar `unique`.** Responde `BadValue: Cannot make index non-unique`, así que no se puede convertir el índice en su sitio.
- **Admite dos índices sobre la misma clave**, uno único y otro normal, con nombres distintos.
- Un índice creado sin `unique` no guarda esa opción en `listIndexes`.

Por eso `preparar_base` hace lo siguiente, en este orden:
1. **Revisa** que la base sea de la aplicación (documento `meta`) y que nada impida el cambio.
2. **Crea** el índice normal `isbn_normalizado`.
3. **Retira** `isbn_normalizado_unico` con `dropIndexes`. Así el campo nunca se queda sin índice. `dropIndexes` solo elimina la estructura del índice: **no borra ni modifica documentos** (lo comprueba la prueba de migración).
4. **Actualiza** `meta` a la versión 2, al final. Si el proceso se corta antes, el siguiente intento lo termina.

**Solo se retira el índice propio, y solo si coincide exactamente.** `INDICES_RETIRADOS` lo describe con nombre, campo, opción `unique` y versión en que se retiró. Se retira solo si la base marca una versión anterior (1) y los tres primeros datos coinciden. En cualquier otro caso no se toca:
- si una base que ya está en la versión 2 tiene un índice único sobre `isbn_normalizado`, no lo creó esta aplicación;
- `preparar_base` se detiene con `ErrorEsquema` y no cambia nada;
- `comprobar_esquema` informa que ese índice impide repetir el valor;
- lo comprueba `test_05_d8_un_indice_unico_que_no_es_de_la_version_1_no_se_retira`.

**Idempotencia.** La segunda ejecución informa `sin_cambios` en todo. Sobre la base del proyecto se ejecutó dos veces (sección 4.3), y la prueba `test_05_d8_migracion_v1_a_v2_idempotente_sin_borrar_documentos` lo repite con datos:
- simula exactamente el estado de la versión 1 con 5 libros, 1 persona y su contador;
- comprueba que con el índice viejo un segundo ejemplar de la misma edición falla;
- migra y verifica que **todos los documentos quedan idénticos**;
- comprueba que una segunda ejecución no cambia nada y que el segundo ejemplar ya se acepta.

---

## 10. Pruebas

```powershell
python -m pytest tests -q                                            # suite completa; las de MongoDB real se omiten
$env:BIBLIOTECA_PRUEBAS_MONGODB = "1"
python -m pytest tests/test_mongo_integracion.py -v                  # contra el servicio real, base desechable
Remove-Item Env:BIBLIOTECA_PRUEBAS_MONGODB
```

| Archivo | Pruebas | Necesita MongoDB | Qué cubre |
|---|---|---|---|
| `tests/test_mongo_unidad.py` | 17 | No (corre en CI) | Carga de credenciales y errores claros; contraseña ausente de `repr`, URI y errores; cierre; el script rechaza una base ajena; patrón `v2:` frente a tokens reales de `Cifrador`; campos cifrados iguales a los de `db_personas`; `enum` y longitudes iguales a los de `validaciones`; índices de identidad únicos e índice de ISBN normal (D8); cálculo y validación de `isbn_normalizado` en Python; errores traducidos sin datos personales; errores transitorios intactos; fechas; tipos BSON del libro; filas de préstamo |
| `tests/test_config.py` | +1 | No | `MONGODB_TIMEOUT` y la ruta del archivo de credenciales |
| `tests/test_arquitectura.py` | (ampliada) | No | `ui/` no puede importar `pymongo`, `bson` ni los módulos de MongoDB |
| `tests/test_mongo_integracion.py` | 62 | **Sí** (`BIBLIOTECA_PRUEBAS_MONGODB=1`) | Los 15 puntos pedidos, permisos, 30 documentos inválidos, índices y su uso, D8 (ejemplares de una edición y migración del índice), paridad con Redis y transacciones reales |

Pruebas de la decisión D8:

| Prueba | Qué comprueba |
|---|---|
| `test_indices_de_identidad_y_de_isbn_no_unico` (unitaria) | `INDICES` con su tipo: `id` y `correo_hash` únicos, `isbn_normalizado` normal; el único índice retirable es `isbn_normalizado_unico` de la versión 1; el `$jsonSchema` exige el campo auxiliar |
| `test_isbn_normalizado_se_calcula_y_valida_en_python` (unitaria) | Cuatro escrituras del mismo ISBN dan el mismo auxiliar; la `X` final pasa a mayúscula; se rechazan el dígito de control erróneo, el ISBN incompleto o vacío, un tabulador, un guion bajo y un prefijo «ISBN»; cada documento conserva su `isbn` original |
| `test_06_indices_unicos_rechazan_identificadores_repetidos` | **Se conserva:** `id` repetido rechazado en `libros` (aunque cambie el ISBN), `personas` y `prestamos`, y `correo_hash` repetido rechazado (código 11000) |
| `test_06_d8_dos_ejemplares_con_el_mismo_isbn_normalizado_se_aceptan` | **Pedida:** dos libros con `id` distinto y el mismo ISBN normalizado, insertados directamente con PyMongo, se aceptan los dos y cada uno conserva su `isbn` |
| `test_07_d8_ejemplares_de_la_misma_edicion` | Lo mismo con el repositorio: alta, lote y actualización con un ISBN repetido se aceptan; el `id` repetido se rechaza; `ids_por_isbn`, `buscar_por_isbn` y `dueno_isbn`; **ningún diccionario de la API expone `isbn_normalizado`** |
| `test_05_d8_migracion_v1_a_v2_idempotente_sin_borrar_documentos` | Migración real de la versión 1 a la 2 con datos: documentos idénticos, índice creado y retirado, segunda ejecución sin cambios |
| `test_05_d8_un_indice_unico_que_no_es_de_la_version_1_no_se_retira` | Un índice único ajeno no se borra: `ErrorEsquema` sin cambios |
| `test_08_las_consultas_por_identificador_e_isbn_usan_sus_indices` | `explain()` y `$indexStats` de los cinco índices (sección 9) |

Además se ajustaron tres pruebas que esperaban el rechazo del ISBN repetido:
- en `test_07_insercion_de_libros` se quitó ese caso, que ahora cubre `test_07_d8_…`;
- en `test_10_actualizacion_de_metadatos`, pasar `libro01` a la edición de `libro02` ahora se acepta;
- `test_11_eliminacion` solo cambió un comentario.

Correspondencia con los 15 puntos pedidos:

| # | Punto | Pruebas |
|---|---|---|
| 1 | Conexión autenticada | `test_01_02_conexion_autenticada_y_replica_set`, `test_01_credencial_incorrecta_y_servidor_inaccesible` |
| 2 | Identificación del *replica set* | `test_01_02_…` (`setName`, primario, `isWritablePrimary`) |
| 3 | Inicialización idempotente | `test_03_04_05_inicializacion_idempotente` (segunda ejecución sin cambios y `meta` intacta) |
| 4 | Creación de colecciones | `test_03_04_05_…` |
| 5 | Aplicación de validadores | `test_03_04_05_…`, `test_05_collmod_…`, `test_05_documentos_incompatibles_…`, `test_05_duplicados_…`, `test_05_base_ajena_…`, `test_05_d8_migracion_…`, `test_05_d8_un_indice_unico_…`, `test_05_la_aplicacion_no_puede_…` |
| 6 | Rechazo de documentos inválidos | `test_06_rechazo_de_documentos_invalidos` (30 casos, inserción directa con PyMongo), `test_06_documentos_validos_y_actualizaciones_validadas`, `test_06_el_rechazo_no_filtra_datos_personales`, `test_06_indices_unicos_…`, `test_06_d8_dos_ejemplares_…` |
| 7 | Inserción de libros | `test_07_insercion_de_libros` (tipos, ISBN, id duplicado, lote todo o nada), `test_07_d8_ejemplares_de_la_misma_edicion` |
| 8 | Recuperación por identificador | `test_08_recuperacion_por_identificador`, `test_08_misma_estructura_que_catalogo_redis`, `test_08_las_consultas_por_identificador_e_isbn_usan_sus_indices` |
| 9 | Consultas y filtros | `test_09_catalogo_y_filtros` |
| 10 | Actualización | `test_10_actualizacion_de_metadatos` |
| 11 | Eliminación | `test_11_eliminacion` |
| 12 | Inserción y recuperación de personas | `test_12_insercion_y_recuperacion_de_personas`, `test_12_misma_estructura_que_gestor_de_personas_redis`, `test_12_actualizacion_cupo_y_cancelacion` |
| 13 | Protección de campos cifrados | `test_13_proteccion_de_campos_cifrados` (patrón, sin texto en claro, rechazo del servidor, AAD, otra llave) |
| 14 | Recuperación de documentos | `test_14_prestamos_y_recuperacion_de_documentos`, `test_14_primitivas_dentro_de_una_transaccion`, `test_14_transacciones_concurrentes_…` |
| 15 | Cierre de conexiones | `test_15_cierre_de_conexiones` |
| — | Permisos (antes que nada) y limpieza | `test_00_permisos_de_los_usuarios`, `test_99_limpieza_sin_tocar_la_base_del_proyecto` |

Casos del punto 6:
- `libros` (11): `anio` y `paginas` como texto; `calificacion` entera, como texto o fuera de rango; `disponible` como texto; falta `titulo`; `pasta` fuera de la lista; `isbn_normalizado` con guiones; `id` con espacios; `sinopsis` presente.
- `personas` (12): `telefono` y `correo` sin cifrar; token heredado de Fernet; falta `nombre`; `tipo_usuario` inválido; aviso en `false` o como texto; `edad` y `nombre_completo` guardados; `prestamos_activos` = 4; `correo_hash` que no es HMAC; `fecha_registro` como texto.
- `prestamos` (7): sin libros; cuatro libros; estado desconocido; `fecha_limite` como texto; libro devuelto sin fecha; libro activo con fecha; `persona_id` sin formato.

Cada caso comprueba el código 121, que el campo culpable aparezca en `errInfo` y que la colección siga vacía.

**Resultados (7 de diciembre de 2026):**
- **Primera entrega (versión 1 del esquema): 57 de 57 correctas** en unos 9 s. La primera ejecución dio 56 de 57: la prueba esperaba `validator: {}` y MongoDB 9.0.8 elimina la clave al aplicar `collMod` con un validador vacío. Se corrigió la aserción, no el código (sección 11).
- **Tras D8 (versión 2):**
  - **unitarias de MongoDB: 17 de 17 correctas**;
  - **integración contra el servidor real: 62 de 62 correctas** en unos 10 s, es decir, las 57 anteriores (cuatro ajustadas a D8) más 5 nuevas;
  - **suite completa sin la variable: 294 correctas y 63 omitidas** (las 62 de MongoDB real y la de Redis real);
  - **suite completa con `BIBLIOTECA_PRUEBAS_MONGODB=1`: 356 correctas y 1 omitida** (la de Redis y el modelo reales, que exige `BIBLIOTECA_PRUEBAS_REALES=1` y no se activó);
  - las 276 pruebas anteriores a la etapa siguen correctas.
- **`migracion/verificar_mongodb.py`** después de migrar `biblioteca` a la versión 2: **11 OK, 0 AVISO, 0 FALLA**. Se ejecutó sin `--referencia`, así que no se revisó el entorno local. La base desechable no quedó.
- La última prueba compara la base `biblioteca` antes y después de la suite: no cambió.
- **Redis y ChromaDB intactos tras D8** (comprobación de solo lectura, sin abrir Chroma ni iniciar Redis):
  - los 9 archivos de `chroma_db/` son idénticos por SHA-256 al respaldo de la etapa 1, sin archivos nuevos ni faltantes, y su última modificación es anterior a la etapa;
  - `modelo_activo.txt` es idéntico;
  - el contenedor `redis` sigue detenido, con la misma identidad, imagen e inicio y fin que la referencia posterior al reinicio;
  - una copia de su `dump.rdb` tiene la misma huella (`b0dab43d…`);
  - nada escucha en el puerto 6379.

---

## 11. Errores frecuentes

| Síntoma | Causa | Solución |
|---|---|---|
| `ModuleNotFoundError: No module named 'pymongo'` | Se usó otro intérprete (por ejemplo, Anaconda) en lugar del entorno virtual | Activar el entorno del proyecto e instalar con `pip install -r requirements.txt` |
| `ErrorConfiguracionMongo: No existe el archivo de credenciales…` | Falta `secrets/mongodb_biblioteca.json` | Crearlo una sola vez con `python migracion/inicializar_mongodb.py` (etapa 2) |
| `ErrorConexionMongo: No se pudo comunicar con MongoDB en 127.0.0.1:27018…` | Servicio detenido, puerto distinto o nombre de *replica set* incorrecto | `Get-Service MongoDB-Biblioteca`; revisar `replica_set` en el archivo |
| `ErrorAutenticacionMongo` | Contraseña cambiada o archivo de otra instalación | Revisar el archivo de credenciales (sin mostrarlo) |
| `ErrorPermisoMongo: Preparar la base requiere el usuario administrador…` | Se llamó a `preparar_base` con `app_biblioteca` y había que aplicar `collMod` | `python migracion/preparar_mongodb.py` (usa el administrador) |
| `ErrorEsquema: La base '…' no está preparada` | Faltan colecciones, validadores o índices | `python migracion/preparar_mongodb.py` |
| `BaseAjena` | La base tiene colecciones sin la marca `meta` de la aplicación | Elegir una base vacía. No se borra nada automáticamente |
| `ErrorEsquema: N documento(s) existentes no cumplen el nuevo esquema` | Datos anteriores incompatibles con el validador | Revisarlos y corregirlos a mano; `preparar_base` no los borra |
| `ErrorEsquema: … valor(es) de 'id' están repetidos o ausentes` | Hay identificadores duplicados antes de crear el índice único | Resolver los duplicados; no se crean índices sobre datos inconsistentes |
| `DocumentoRechazado (campos: …)` | Un documento llegó a MongoDB sin pasar por la validación de Python: fallo de programación | Revisar el código que escribió; el registro solo muestra los nombres de campo |
| `ValueError: Ya existe un libro con id…` / `Ese correo ya está registrado` | Índice único | Mensaje para el usuario; no es un fallo. Un ISBN repetido **no** es error en MongoDB (D8) |
| `--comprobar`: `libros.isbn_normalizado tiene un índice único (…) que impide repetir el valor` | La base sigue en la versión 1, o alguien creó a mano un índice único sobre ese campo | Versión 1: `python migracion/preparar_mongodb.py` lo migra. Versión 2: revisar ese índice a mano; el script no lo borra |
| `ErrorEsquema: … ya existe un índice único sobre 'isbn_normalizado' que no creó esta versión` | Lo mismo, en una base que ya está en la versión 2 | Revisión manual; `preparar_base` no toca índices ajenos |
| `listCollections` ya no muestra `validator` tras `collMod validator={}` | MongoDB 9 trata el validador vacío como «sin validador» | Comportamiento del servidor; `preparar_base` lo detecta como validador distinto |

---

## 12. Limitaciones

- **La aplicación sigue con Redis.** Los repositorios MongoDB existen y están probados, pero `ServicioBiblioteca` no los usa. El cambio es de la etapa 5 (libros) y siguientes.
- **Transacción completa del préstamo y la devolución:** etapa 9. Por ahora hay primitivas con sesión, una transacción real de prueba (confirmada y abortada) y una prueba de concurrencia.
- **Fuera de esta etapa:**
  - la bitácora de actividad (colección *capped*) sigue en Redis;
  - `chroma_outbox` y `portadas` no existen todavía (etapas 6 y 12);
  - los repositorios MongoDB no registran actividad.
- **Índices de rendimiento y `explain`:** etapa 10.
- **Ningún dato migrado** (D10). `biblioteca` está vacía salvo el documento `meta`.
- **Búsqueda de personas:** descifra todas en memoria, igual que con Redis, porque los campos cifrados no se pueden consultar. Es aceptable para el tamaño de la biblioteca.
- **D8 aplicada en MongoDB, pendiente en el servicio (etapa 5).** `ServicioBiblioteca` sigue con Redis y **todavía rechaza un ISBN repetido**, porque `CatalogoRedis` guarda `idx:isbn:{isbn}` con un solo dueño. El rechazo está en cuatro sitios, con `dueno_isbn`:
  - `_comprobar_unicidad` (alta);
  - `importar_lote` (también rechaza el ISBN repetido dentro del archivo);
  - `actualizar_libro`;
  - `importar_huerfanos`.

  Cuando el catálogo pase a `CatalogoMongo`, hay que quitar esa regla (el `id` repetido se sigue rechazando) y ajustar `tests/test_libros.py`: `test_alta_rechaza_duplicados_de_id_e_isbn`, la importación por lote y `test_actualizar_cambia_indice_de_isbn`. No se hizo ahora para no alterar la API ni el comportamiento de `ServicioBiblioteca` antes de su integración.
- **Pendientes de etapa 2 que no se hicieron:** el informe de MongoDB en `verificar.py` y el servicio MongoDB en `docker-compose.yml`. Se dejaron para la integración, porque la aplicación aún no usa MongoDB y un aviso en `verificar.py` confundiría.
- **Replica set de un nodo:** permite transacciones, pero no tiene alta disponibilidad. Es suficiente para el desarrollo local.
