# Etapa 1: preparación de la migración a MongoDB

| Dato | Valor |
|---|---|
| Fecha | 7 de diciembre de 2026 |
| Rama de trabajo | `feature/mongodb-chroma-migration` (solo local, sin seguimiento remoto) |
| Base | `de0918f`, el mismo commit que `main`, `develop` y `feature/portadas` en GitHub |
| Alcance | Preparación, verificación, respaldo e inventario. **No** se modificaron colecciones, datos, ChromaDB, el modelo, Redis ni servicios del sistema. No hay commits ni publicaciones |

---

## 1. Rama y verificación del repositorio

- **Referencias remotas inspeccionadas** (`git fetch --prune`). `de0918f` contiene las ramas de los colaboradores `mejoras-interfaz-visual` (`e9883c7`, PR #2) y `memoria-modelos` (`0dac852`, PR #3). No hay commits en GitHub posteriores a `de0918f`.
- **Ramas locales desactualizadas:** `main` (`d081657`) y `develop` (`9624f94`). **No se actualizaron**, por la instrucción de no tocar ramas automáticamente. No afectan a la rama de trabajo.
- **Integridad:** `git fsck --no-dangling` sin errores.
- **Línea base de pruebas** en la rama nueva, antes de cualquier cambio: **166 superadas y 1 omitida** (la integración real, que requiere `BIBLIOTECA_PRUEBAS_REALES=1`). `compileall` sin errores.

## 2. Respaldos

Ubicación: `respaldos/etapa1_2026-12-07/`, **excluida de Git** (se añadió `respaldos/` a `.gitignore` antes de crearla).

| Contenido | Archivo | Verificación |
|---|---|---|
| Redis: exportación lógica de las llaves `bib:*` de la base 2 (tipo, valor y TTL) | `redis/bib_db2_exportacion.json` | 419 llaves = `DBSIZE` del servidor |
| Redis: instantánea binaria del contenedor `redis` (`docker cp redis:/data/dump.rdb`) | `redis/dump.rdb` | Cabecera `REDIS0015` válida |
| ChromaDB (las 2 colecciones) | `chroma_db/` | 9 archivos idénticos al original (SHA-256); la copia se abre con 200 + 200 documentos |
| Portadas | `portadas/` | 62 archivos idénticos (31 portadas con sus metadatos) |
| Modelo activo | `modelo_activo.txt` | Copia directa |
| Git: todas las ramas y referencias | `git/biblioteca.bundle` | `git bundle verify` válido; 12 referencias |
| Script usado | `respaldar_etapa1.py` | — |
| Manifiesto con tamaño y SHA-256 de cada archivo | `MANIFIESTO.json` | 76 archivos, 11.2 MB |

**Redis no se modificó.** El respaldo solo leyó datos: no ejecutó `BGSAVE`, `FLUSH` ni escrituras. Después del respaldo, Redis conserva sus 419 llaves, la misma marca del último guardado (`rdb_last_save_time` 1796624171), 0 cambios sin guardar y ningún `BGSAVE` en curso.

**La llave AES no se copió.** Guardarla junto a los datos cifrados anularía la protección. El manifiesto registra solo una huella parcial (SHA-256, 16 caracteres) para comprobar más adelante que se usa la misma llave. **Conviene guardar `secrets/biblioteca_aes.key` por separado**, por ejemplo en un gestor de contraseñas.

**Restauración (documentada, no ejecutada).** El `dump.rdb` puede cargarse en un Redis vacío copiándolo a su directorio de datos antes de arrancarlo. La exportación JSON permite leer los registros sin Redis. La importación a MongoDB **no** será automática: requiere decidir antes qué registros se migran (sección 3).

**Riesgo detectado.** El contenedor `redis` **no tiene volumen montado**: sus datos viven en la capa del contenedor y se perderían si alguien lo elimina. El respaldo protege el estado actual. No se cambió la configuración del contenedor.

## 3. Datos existentes

### 3.1 Redis (base 2, prefijo `bib:`, servidor 8.10.1)

Inventario sin descifrar ni mostrar datos personales:

| Dato | Cantidad | Observación |
|---|---:|---|
| Libros (`libro:{id}` + `idx:isbn`) | 200 | Los 200 libros de ejemplo, todos disponibles |
| Personas | 2 | Ambas «Alumno», registradas entre el 20 y el 23 de noviembre de 2026, cifradas con AES-GCM (`v2:`); **ninguna** con cifrado heredado Fernet |
| Préstamos | 6 | Todos **devueltos**; ninguno activo |
| Eventos de actividad | 18 | — |
| Sincronizaciones pendientes | 0 | — |
| Llaves sin prefijo `bib:` en la base 2 | 0 | — |

**Decisión pendiente (D10):** si esas 2 personas y sus 6 préstamos son datos de prueba del equipo o datos reales que deban migrarse. No se migrará nada automáticamente.

**Datos de demostración:** el modo `demo_interfaz.py` usa `fakeredis` en memoria con el prefijo `demo:` y nunca escribe en Redis. Los datos ficticios están separados de los reales.

### 3.2 ChromaDB

| Colección | Documentos | Dimensión | Metadatos por documento | Revisión anotada |
|---|---:|---:|---|---|
| `libros_qwen3_embedding_0_6b` | 200 | 1024 | 12 campos de la ficha | No |
| `libros_paraphrase_multilingual_minilm_l12_v2` | 200 | 384 | 12 campos de la ficha | No |

Los metadatos por documento deberán eliminarse (requisito 1.1).

### 3.3 Contenedores de Docker observados

| Contenedor | Imagen | Estado | Puertos | Relación con el proyecto |
|---|---|---|---|---|
| `redis` | `redis` | En ejecución | `0.0.0.0:6379` | Redis de la aplicación (base 2) |
| `mongodb` | `mongodb/mongodb-community-server:9.0-ubi9-slim` | En ejecución, creado el 9 de noviembre de 2026 | `0.0.0.0:27017` | **Ajeno al proyecto** (no se tocó). Es un servidor independiente, sin *replica set* |
| `redis-server`, `infallible_dhawan` | `redis:latest` | Detenidos | — | No usados |

- **Conflicto de puerto:** el contenedor `mongodb` ocupa el **27017**, el puerto por defecto de un MongoDB nativo. Hay que decidir (D15) entre detenerlo mientras se trabaja, instalar el servicio nativo en otro puerto (por ejemplo, 27018) o reutilizarlo. Reutilizarlo exigiría convertirlo en *replica set* y no es la opción preferida.
- **Exposición en la red local:** `redis` (sin contraseña) y `mongodb` escuchan en todas las interfaces (`0.0.0.0`). Si el firewall de Windows lo permite, son accesibles desde la red. Se recomienda publicar solo en `127.0.0.1`. No se cambió nada.

## 4. Auditoría del cifrado

### 4.1 Campos de persona

| Campo | Cómo se guarda hoy |
|---|---|
| `nombre`, `apellido_paterno`, `apellido_materno`, `fecha_nacimiento`, `genero`, `correo`, `telefono`, `calle_numero`, `colonia`, `ciudad`, `estado`, `codigo_postal`, `ocupacion` | **Cifrados (13)**: AES-256-GCM, texto `v2:` + base64 URL-safe |
| `tipo_usuario` | En claro |
| `acepta_aviso_privacidad` | En claro (`"1"`) |
| Campos técnicos: `id`, `correo_hash` (HMAC-SHA256), `fecha_aviso`, `fecha_registro`, `fecha_actualizacion` | En claro |

### 4.2 Revisión de la implementación (`seguridad.py`)

| Aspecto | Hallazgo | Valoración |
|---|---|---|
| Algoritmo | `AESGCM` de `cryptography` 50.0.2 con llave de 32 bytes | Correcto |
| Llave | Maestra de 256 bits de `secrets.token_bytes`; derivación HKDF-SHA256 con etiquetas distintas para datos (`biblioteca/datos-personales/v2`) y para el índice (`biblioteca/indice-correo/v2`) | Correcto: separa los usos de la llave. `salt=None` es aceptable con una llave maestra aleatoria |
| *Nonce* | 12 bytes de `os.urandom` por cada cifrado | Correcto (tamaño recomendado para GCM); el volumen del proyecto está muy lejos de los límites de un *nonce* aleatorio |
| Datos asociados | `persona:{id}:{campo}` | Correcto: impide mover un valor cifrado a otro registro o a otro campo |
| Integridad | `InvalidTag` → `ErrorCifrado` | Correcto; una alteración se detecta |
| Formato | Prefijo de versión `v2:` | Correcto: permite migrar el esquema en el futuro |
| Índice del correo | HMAC-SHA256 del correo normalizado con una llave derivada propia | Correcto. Revela qué registros comparten correo, y solo se usa para la unicidad |
| Archivo de la llave | Se crea con modo `0o600` | En Windows ese modo **no restringe** los permisos NTFS; conviene documentar cómo limitarlos con `icacls` |
| Longitud | El texto cifrado revela la longitud aproximada del original | Limitación inherente; aceptable para este uso |
| Rotación de llaves | No implementada | Pendiente conocido |

**Conclusión:** la implementación es correcta y **se conserva AES-256-GCM**.

### 4.3 Compatibilidad con los tipos del profesor

El texto cifrado es una **cadena** (`v2:` + base64 URL-safe), así que puede guardarse como BSON **string**. Así:
- `telefono`, `codigo_postal` y `fecha_nacimiento` se guardan con el tipo **string** que pide el profesor, sin debilitar el cifrado;
- **ningún campo cifrado pasa a estar en claro**: se mantienen los 13.

Esto sustituye la propuesta anterior del plan (guardar `binData` y dejar 4 campos en claro).

| Restricción | Dónde se valida |
|---|---|
| Campo obligatorio presente | Python y `$jsonSchema` (`required`) |
| Tipo BSON (string, int, double, bool) | Python (conversión) y `$jsonSchema` (`bsonType`) |
| Que un campo personal esté cifrado | `$jsonSchema`: `pattern: "^v2:[A-Za-z0-9_-]+=*$"` (rechaza un valor en claro por error) |
| Formato `YYYY-MM-DD` y edad de 0 a 120 años | **Solo Python**, antes de cifrar |
| Teléfono de 10 dígitos y código postal de 5 | **Solo Python**, antes de cifrar |
| Formato del correo y unicidad | Python antes de cifrar; unicidad atómica con un índice único sobre `correo_hash` |
| Listas cerradas de `genero`, `estado` y `ocupacion` | **Solo Python**, antes de cifrar |
| Lista cerrada de `tipo_usuario` | Python y `$jsonSchema` (`enum`), porque está en claro |
| `acepta_aviso_privacidad` verdadero | Python y `$jsonSchema` (`bsonType: bool`, `enum: [true]`) |
| Longitudes máximas | **Solo Python**, antes de cifrar |

**Limitación:** MongoDB no puede comprobar el formato ni la lista de valores de un campo cifrado. Si el profesor exigiera que MongoDB validara directamente, por ejemplo, el patrón de `fecha_nacimiento` o el `enum` de `estado`, habría que dejar ese campo en claro. Esa decisión se le presentaría al equipo antes de tomarla.

## 5. Dependencias

| Paquete | Versión instalada | Futuro |
|---|---|---|
| chromadb | 1.5.9 | Se conserva |
| sentence-transformers / transformers / torch | 6.1.0 / 5.20.2 / 2.14.1+cu130 | Se conservan |
| huggingface_hub | 1.33.0 | Se conserva |
| cryptography | 50.0.2 | Se conserva |
| pillow | 12.3.0 | Se conserva (portadas y fotos) |
| python-dotenv, numpy | 1.2.4, 2.5.3 | Se conservan |
| pytest | 9.2.0 | Se conserva |
| **redis** | 8.1.0 | **Se elimina** en la etapa 14 |
| **fakeredis** | 2.40.0 | **Se elimina** en la etapa 14 |
| **pymongo** | No instalado (última versión publicada: 4.20.2) | **Se añade** en la etapa 2; compatibilidad con Python 3.14 por comprobar |
| Demostración en memoria | — | Por decidir: repositorios en memoria propios o `mongomock` (D9). `mongomock` no admite transacciones, lo cual es aceptable porque la demostración no sirve como evidencia |
| `qrcode` y servidor HTTPS para la captura | — | Solo en la fase posterior de fotografías |
| pypdf, websocket-client | 7.1.1, 1.9.2 | Solo para generar los PDF de la documentación (`docs/herramientas/requisitos.txt`) |

## 6. Inventario de archivos (92 versionados)

| Destino | Archivos |
|---|---|
| **Se conservan sin cambios previstos** | `LICENSE`, `.gitattributes`, `.github/CODEOWNERS`, `.github/ISSUE_TEMPLATE/config.yml`, `.github/ISSUE_TEMPLATE/reporte_error.md`, `modelos.py`, `modelo_simulado.py`, `validaciones.py`, `gestionar_secretos.py`, `ui/tareas.py`, `ui/tema.py`, `ui/iconos.py`, `ui/fondos.py`, `ui/descarga_modelo.py`, `ui/acceso.py`, `ui/vistas/{__init__,base,busqueda,dashboard,personas,personas_prestamos,prestamos}.py`, `ui/__init__.py`, `tests/test_validaciones.py`, `tests/test_animaciones.py`, `datos/*` (4 archivos), `docs/herramientas/*` |
| **Se adaptan** | `config.py`, `servicios.py`, `db_libros.py` (sin metadatos), `db_catalogo.py`, `db_personas.py`, `db_prestamos.py`, `seguridad.py` (ajustes menores), `portadas.py` (referencias en MongoDB y caché), `gestor_modelos.py` (si se adopta BGE-M3 con pesos `.bin`), `evaluar_busqueda.py`, `comparar_modelos.py`, `main.py`, `verificar.py`, `demo_interfaz.py`, `gestionar_modelos.py` (revisión), `ui/app.py`, `ui/componentes.py`, `ui/vistas/configuracion.py`, `ui/vistas/libros.py`, `requirements.txt`, `.env.example`, `.gitignore`, `docker-compose.yml` (MongoDB como alternativa), `.github/workflows/pruebas.yml`, `.github/pull_request_template.md`, `.github/ISSUE_TEMPLATE/nueva_funcionalidad.md`, `tests/conftest.py`, `tests/test_{api_interfaz,arquitectura,config,demo,integracion_real,interfaz,libros,memoria_modelos,personas,portadas,prestamos,seguridad,gestor_modelos}.py` |
| **Se eliminan** (etapa 14) | `db_redis.py` y las dependencias `redis` y `fakeredis` |
| **Nuevos** | `db_mongo.py`, `chroma_outbox` (lógica de sincronización), `demostrar_indices.py`, herramientas de migración de datos y pruebas de transacciones, esquemas, índices, agregación y sincronización |
| **Documentación que se actualiza** (etapa 16) | `README.md`, `INTEGRACION.md`, `PRUEBAS.md`, `CONTRIBUTING.md`, `GITHUB_PUBLICACION.md`, `docs/*.md` y los PDF |
| **Documentación histórica** | `ANALISIS_PROYECTO.md` y `docs/INFORME_LIMPIEZA_Y_DOCUMENTACION.md` (D12) |

Los nombres de los módulos nuevos se confirmarán al implementarlos.

## 7. Preparación de las etapas siguientes

### 7.1 Instalación de MongoDB (etapa 2, **no ejecutada**)

> **Nota de actualización (7 de diciembre de 2026).** Esta sección se conserva como registro de lo que se planeó durante la etapa 1. La configuración que finalmente se ejecutó corresponde a la **etapa 2** (`docs/migracion/ETAPA2_MONGODB.md`):
> - MongoDB Community 9.0.8, instalado desde el ZIP oficial con su huella verificada (no con el MSI);
> - servicio de Windows propio, `MongoDB-Biblioteca`;
> - escucha solo en **`127.0.0.1:27018`**, con *replica set* **`rs0`** y autenticación con `keyFile`;
> - el contenedor `mongodb` del puerto 27017 no se tocó (D15).

Comandos que se propondrán para tu aprobación antes de ejecutarlos.

**Windows (servicio nativo, preferido):**
1. Descargar e instalar *MongoDB Community Server* (MSI) desde <https://www.mongodb.com/try/download/community>, con la opción «Install MongoD as a Service», y *mongosh* desde <https://www.mongodb.com/try/download/shell>. Es una instalación del sistema: requiere permisos de administrador y tu autorización.
2. Resolver el conflicto del puerto 27017 (D15).
3. Añadir a `C:\Program Files\MongoDB\Server\<versión>\bin\mongod.cfg`:
   ```yaml
   net:
     bindIp: 127.0.0.1
     port: 27017        # o 27018 si se mantiene el contenedor actual
   replication:
     replSetName: rs0
   ```
4. Reiniciar el servicio (PowerShell como administrador): `Restart-Service MongoDB`.
5. Inicializar el *replica set* una sola vez:
   `mongosh --port 27017 --eval "rs.initiate({_id: 'rs0', members: [{_id: 0, host: 'localhost:27017'}]})"`
6. Comprobar: `mongosh --eval "rs.status().ok"` debe devolver 1.

**Linux (Ubuntu o Debian):** instalar desde el repositorio oficial de MongoDB (`mongodb-org`); en `/etc/mongod.conf`, añadir `replication: {replSetName: rs0}`; luego `sudo systemctl restart mongod` y `rs.initiate()`.

**macOS:** `brew tap mongodb/brew` y `brew install mongodb-community`; añadir `replication` en el `mongod.conf` de Homebrew; luego `brew services restart mongodb-community` y `rs.initiate()`.

**Docker (alternativa opcional):** un contenedor `mongo` propio del proyecto con `--replSet rs0 --bind_ip_all`, publicado solo en `127.0.0.1`, y `rs.initiate()` con `docker exec`. Irá en `docker-compose.yml`.

Las versiones exactas y las rutas se confirmarán al instalar; esta guía se probará en Windows antes de documentarla como definitiva.

### 7.2 Evaluación de BGE-M3 (antes de decidir el modelo)

**Datos del modelo obtenidos de Hugging Face (solo metadatos):**
- revisión actual `5617a9f61b028005a4858fdac845db406aefb181`, licencia MIT;
- pesos **solo** en `pytorch_model.bin` (2271 MB, formato *pickle*), sin `model.safetensors`;
- incluye la configuración de `sentence-transformers` (`modules.json`, `1_Pooling`, `sentence_bert_config.json`) y el tokenizador (`sentencepiece.bpe.model`, `tokenizer.json`).

**Implicaciones:**
- Descarga de unos 2.3 GB.
- `gestor_modelos.py` excluye hoy `*.bin`. Para evaluarlo hay dos opciones: un script de evaluación independiente que descargue la revisión fijada a una carpeta propia, o adaptar el gestor para permitir el `.bin` de este modelo.
- Los archivos *pickle* pueden ejecutar código al cargarse. Con torch 2.14, `transformers` los carga con `weights_only=True`, lo que mitiga el riesgo. Se comprobará al cargarlo.

**Método propuesto:**
- Las 60 consultas de `datos/consultas_evaluacion.json` sobre los 200 libros, con el mismo procedimiento que Qwen3.
- **Métricas:** Hit@1/3/5/10, MRR y *recall* por categoría (paráfrasis, discriminación, conceptual, inglés y técnica).
- **Sinopsis largas:** con el tokenizador de cada modelo se contarán las sinopsis de más de 128 tokens. Como las actuales llegan como mucho a unos 147 tokens con Qwen, se preparará un conjunto adicional de sinopsis largas (300 a 600 tokens) para comprobar que no se recortan y medir su recuperación.
- **Recursos:** latencia media y percentil 95 por consulta en GPU (y en CPU si es viable), tiempo de indexado, VRAM máxima y RAM.
- **Capacidad declarada frente a la usada:** dimensión y longitud máxima real (configuración y tokenizador, frente a `max_seq_length` en la aplicación).
- **Criterio de decisión:** adoptar BGE-M3 si iguala o mejora a Qwen3 en Hit@1 y MRR sobre el conjunto en español y no recorta las sinopsis largas, con un consumo compatible con una GPU de 8 GB. Si no los cumple, documentar las alternativas y justificar la decisión.

## 8. Cambios realizados en esta etapa

| Archivo | Cambio |
|---|---|
| `.gitignore` | Se añadió `respaldos/` |
| `docs/PLAN_MIGRACION_MONGODB.md` | Plan de la fase 13, actualizado con las decisiones aprobadas |
| `docs/REQUISITOS_PROFESOR.md` | Nuevo: especificación académica de referencia |
| `docs/migracion/ETAPA1_PREPARACION.md` | Nuevo: este informe |
| `respaldos/etapa1_2026-12-07/` | Respaldo local (no versionado) |

Ningún archivo de código, prueba, dato, base de datos, colección de ChromaDB ni servicio cambió.

## 9. Decisiones pendientes para empezar la etapa 2

> **Nota de actualización (7 de diciembre de 2026).** La tabla refleja lo que estaba pendiente al cerrar la etapa 1. Después:
> - **D15** se resolvió con el servicio nativo en el puerto 27018;
> - la instalación de MongoDB y la evaluación de BGE-M3 se autorizaron y se ejecutaron en la etapa 2;
> - **D10** sigue abierta: las 2 personas y los 6 préstamos no se migran sin autorización.

| # | Pregunta |
|---|---|
| D10 | ¿Las 2 personas y los 6 préstamos de Redis son de prueba o hay que migrarlos? |
| D15 | El contenedor `mongodb` ocupa el puerto 27017: ¿se detiene, se usa otro puerto para el servicio nativo, o es un servidor que necesitas mantener (por ejemplo, para clase)? |
| — | Autorización para instalar MongoDB Community y *mongosh* como servicio de Windows y editar `mongod.cfg` (sección 7.1) |
| — | Autorización para descargar BGE-M3 (unos 2.3 GB) y ejecutar la evaluación (sección 7.2) |
| — | ¿Revisas estos cambios para confirmarlos en un commit local de la rama de migración? |
