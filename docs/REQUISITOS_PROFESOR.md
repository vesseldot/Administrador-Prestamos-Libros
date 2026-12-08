# Requisitos del proyecto final (especificación académica de referencia)

Este documento conserva las instrucciones del proyecto final que el equipo proporcionó como **especificación académica de referencia**, para contrastar con ellas la implementación y la documentación.

> **Origen.** Se transcribieron las instrucciones entregadas por el equipo los días 7 de diciembre de 2026 (fase 13 y decisiones de la etapa 1). No se incorporó al repositorio un documento original del profesor. Si existe, conviene añadirlo como `docs/requisitos/` y revisar este resumen contra él. Las ambigüedades detectadas están en la sección 4.

---

## 1. Requisitos académicos

### 1.1 Arquitectura obligatoria

- Sustituir **completamente** Redis por MongoDB. Redis no debe permanecer como dependencia, alternativa, respaldo ni mecanismo de almacenamiento.

| Componente | Responsabilidad |
|---|---|
| MongoDB | Fichas completas de libros, personas y préstamos |
| ChromaDB | **Exclusivamente** las sinopsis de los libros convertidas en embeddings y los identificadores que permiten vincularlas con MongoDB |
| Python | Lógica de negocio, validaciones, servicios, seguridad y sincronización |
| Tkinter | Interfaz gráfica |
| Open Library | Proveedor de portadas |

- El identificador `id` del libro es el vínculo entre MongoDB y ChromaDB.

### 1.2 Colección de libros

| Campo | Tipo |
|---|---|
| `id` | string |
| `isbn` | string |
| `titulo` | string |
| `autor` | string |
| `anio` | **int** |
| `editorial` | string |
| `genero` | string |
| `tema` | string |
| `idioma` | string |
| `pasta` | string |
| `paginas` | **int** |
| `calificacion` | **float** |
| `disponible` | **bool** |

La sinopsis se utiliza en ChromaDB para la representación vectorial, no como un segundo documento semántico independiente.

### 1.3 Colección de personas

Debe incluir todos los campos indicados por el profesor, respetando sus tipos y validaciones:

| Campo | Tipo indicado |
|---|---|
| `nombre` | string |
| `apellido_paterno` | string |
| `apellido_materno` | string |
| `fecha_nacimiento` | **string con formato `YYYY-MM-DD`** (no convertir a BSON `date` sin autorización del profesor) |
| `genero` | string |
| `correo` | string |
| `telefono` | **string** |
| `calle_numero` | string |
| `colonia` | string |
| `ciudad` | string |
| `estado` | string |
| `codigo_postal` | **string** |
| `ocupacion` | string |
| `tipo_usuario` | string |
| `acepta_aviso_privacidad` | bool |

### 1.4 Préstamos

Una estructura que permita:
- identificar a la persona;
- registrar uno o varios libros, con un límite de **tres libros por persona**;
- registrar las fechas;
- identificar devoluciones parciales;
- mantener el estado del préstamo;
- consultar los préstamos activos;
- relacionar personas y libros.

### 1.5 Requisitos técnicos de MongoDB

- **Validación con `$jsonSchema`** para las colecciones de libros y personas, creada o actualizada desde Python con PyMongo, sin depender de configuración manual en MongoDB Compass.
- **Transacciones** en el registro de préstamos:
  1. comprobar que la persona existe;
  2. comprobar que los libros existen y están disponibles;
  3. verificar el límite de tres libros;
  4. marcar los libros como no disponibles;
  5. registrar el préstamo;
  6. confirmar todo junto o revertirlo.
- **Al menos tres índices justificados**, demostrando su uso con `explain("executionStats")`.
- **Agregación con `$lookup`** para obtener las personas con préstamos activos.
- Conjunto de datos de al menos **30 libros**.

### 1.6 Sincronización entre MongoDB y ChromaDB

Contemplar el alta, la actualización, la actualización de la sinopsis, la eliminación y la búsqueda semántica, con mecanismos que eviten registros huérfanos e inconsistencias silenciosas, dado que no existe una transacción distribuida entre ambas bases.

### 1.7 Modelo de embeddings

Probar un modelo **distinto al visto en clase** que:
- admita sinopsis de **más de 128 tokens**;
- funcione bien en **español**;
- sea de libre elección;
- tenga una **justificación técnica**.

### 1.8 Seguridad

Investigar e implementar el **cifrado de los datos personales** almacenados en MongoDB.

### 1.9 Distribución de datos e imágenes

| Elemento | Ubicación | Cifrado |
|---|---|---|
| Ficha del libro | MongoDB | Según sensibilidad |
| Sinopsis | ChromaDB | No |
| Embedding | ChromaDB | No |
| Identificador del libro | MongoDB y ChromaDB | No |
| Referencia de portada | MongoDB | No |
| Imagen de portada | Open Library / caché justificada | No |
| Datos personales | MongoDB | Sí, según diseño |
| Fotografía personal | MongoDB | Sí |
| Referencias personales | Nunca en ChromaDB | No aplica |

---

## 2. Decisiones del equipo que complementan los requisitos

| Tema | Decisión |
|---|---|
| Modelo | **BGE-M3 ya se evaluó** frente a Qwen3 con las mismas 60 consultas: precisión en primer lugar, *recall*, relevancia, español, sinopsis de más de 128 tokens, latencia, memoria, dimensión y longitud real de entrada. Los resultados están en `docs/migracion/ETAPA2_MONGODB.md`, sección 5. **Qwen3-Embedding-0.6B**, cargado en media precisión (float16) en GPU, **sigue como modelo activo provisional**: no se reconvierten sus pesos ni se reconstruye ChromaDB. **BGE-M3 permanece como alternativa evaluada**, fuera del gestor de modelos de producción. La selección definitiva debe ser un modelo distinto al usado en clase |
| Cifrado | No reducir la protección actual (13 de 15 campos cifrados). Validación semántica en Python **antes** de cifrar, y `$jsonSchema` para la estructura, los campos obligatorios y los tipos BSON. Si hay incompatibilidad con las validaciones del profesor, presentar la solución antes de debilitar un campo. Mantener AES-256-GCM si la auditoría lo confirma |
| Datos de Redis | Conservar la posibilidad de recuperarlos. No eliminar, sobrescribir ni inicializar Redis. Respaldo independiente. No migrar registros automáticamente sin conocer su contenido. Mantener separados los datos ficticios de la demostración |
| MongoDB | **MongoDB Community como servicio nativo de Windows**, con *replica set* local para las transacciones. Docker como alternativa opcional. Procedimientos para Windows y para los sistemas de los colaboradores. No hacer cambios globales, instalaciones ni cambios de servicios sin avisar antes de lo que se va a ejecutar |
| Arquitectura | Mantener la separación entre interfaz, servicios y acceso a datos. La interfaz sigue usando la API pública del servicio; los cambios de contrato se coordinan con @miasmee. Documentar la interpretación de «ficha completa del libro» frente a la ubicación de la sinopsis sin cambiar la distribución en silencio |
| Portadas | Conservar Open Library: consulta por ISBN u otro identificador; referencias y metadatos en MongoDB; sin cifrar; nunca en ChromaDB; visibles en el catálogo y la búsqueda; caché para no repetir solicitudes; imagen predeterminada si no hay portada o el servicio falla; respetar los límites y condiciones de uso; no guardar binarios en MongoDB sin justificación técnica |
| Fotografías personales | Captura remota con el teléfono mediante un código QR temporal, una página web móvil (`getUserMedia`, Canvas y `toBlob`), envío por HTTPS, validación, eliminación de EXIF y cifrado, en una colección independiente de MongoDB. Es **una fase posterior** a la migración principal y no se presentará como terminada sin probar el flujo real |
| Privacidad de las fotografías | Sin guardar en la galería; sin servicios externos de imágenes; sin almacenamiento deliberado en el navegador; limpiar los recursos y detener la cámara; HTTPS; tokens temporales de un solo uso; ningún identificador personal en el QR; validar el tipo real y el tamaño; cifrar antes de guardar; acceso restringido; fotografía opcional; aviso de privacidad y consentimiento; **sin reconocimiento facial**. No se afirmará que el navegador garantiza que la imagen nunca pase por almacenamiento temporal |
| Infraestructura de captura | Evaluar HTTPS en la red local y los certificados para móviles. Sin túneles ni servicios de terceros que transmitan datos personales sin evaluación previa |
| Sincronización | Patrón *outbox* con una colección operacional `chroma_outbox`, que no es de negocio ni guarda fotografías, datos personales ni portadas. Conservar el diagnóstico de huérfanos; sustituir la importación automática por detección, reporte y limpieza segura |
| Demostración y pruebas | Conservar `python demo_interfaz.py` con datos ficticios en memoria, sin MongoDB real ni modelo semántico; **no** sirve como evidencia de transacciones ni validaciones. Pruebas de integración con MongoDB real en *replica set* y ChromaDB de pruebas aislado. `explain()` con datos suficientes, sintéticos si hace falta y en una base independiente; sin forzar índices para presentarlos como elección natural del optimizador |
| Git | Rama `feature/mongodb-chroma-migration` a partir del commit estable. No actualizar, reescribir ni publicar ramas remotas automáticamente; no descartar cambios; no hacer commits sin revisar su contenido; no publicar en GitHub |

---

## 3. Lista de comprobación

Se completará durante la migración. Ningún requisito se marca como cumplido sin una prueba que lo demuestre.

| Requisito | Estado |
|---|---|
| Redis eliminado por completo | Pendiente (etapa 14) |
| Colecciones `libros`, `personas` y `prestamos` con los tipos indicados | **En curso.** Creadas en la base `biblioteca` (vacías, esquema versión 2) con los tipos del profesor y probadas contra el servidor real (`docs/migracion/ETAPA3_MONGODB.md`). `id` es único; el ISBN se puede repetir entre ejemplares (D8, sección 4). La aplicación todavía usa Redis y no se migró ningún dato |
| `$jsonSchema` de libros y personas creado desde Python | **Hecho en la capa MongoDB.** `esquemas_mongo.preparar_base` lo crea o actualiza con `collMod`, sin Compass. También valida `prestamos`. 30 casos de documentos inválidos rechazados por el servidor con código 121. Falta que la aplicación arranque sobre MongoDB (etapa 5) |
| Transacción de préstamo con los 6 pasos | Pendiente (etapa 9). Ya existen las primitivas con sesión, probadas en una transacción real (aborto sin cambios y conflicto concurrente) |
| Al menos 3 índices con `explain("executionStats")` | **Pendiente (etapa 10).** Ya existen 5 índices: 4 únicos de identidad (`libros.id`, `personas.id`, `personas.correo_hash` y `prestamos.id`) y `libros.isbn_normalizado`, normal por D8. Una prueba con `explain()` (plan elegido, sin `executionStats`) y `$indexStats` confirma que las consultas por esos campos los usan. Faltan los índices de rendimiento y la demostración con `executionStats` |
| Agregación `$lookup` de personas con préstamos activos | Pendiente |
| Al menos 30 libros | Disponible (200 libros de ejemplo) |
| ChromaDB solo con sinopsis vectorizadas e identificadores | Pendiente (hoy guarda 12 campos como metadatos) |
| Sincronización sin huérfanos ni inconsistencias silenciosas | Pendiente |
| Modelo distinto al de clase, de más de 128 tokens y en español, con justificación | Pendiente. BGE-M3 ya se evaluó. Qwen3 es el modelo activo provisional y BGE-M3 la alternativa evaluada. Falta identificar el modelo usado en clase |
| Cifrado de los datos personales en MongoDB | **En curso.** `GestorPersonasMongo` guarda los 13 campos cifrados con el AES-256-GCM existente. El servidor rechaza un dato en claro (prueba real). La aplicación todavía guarda las personas en Redis |
| Portadas desde Open Library con referencia en MongoDB | Pendiente (hoy existen como archivos locales) |
| Fotografías personales cifradas en MongoDB | Planificado como fase posterior |

---

## 4. Aspectos que conviene confirmar con el profesor

1. **«Ficha completa del libro» frente a la sinopsis.** La lista de campos de la colección de libros no incluye la sinopsis, y la sinopsis se asigna a ChromaDB. La interpretación adoptada es que la ficha en MongoDB tiene los 13 campos listados y que la sinopsis vive en ChromaDB. Ver `docs/PLAN_MIGRACION_MONGODB.md`, sección 5.2.
2. **Tipos de los campos cifrados.** Los campos personales cifrados se guardan como **string** (texto cifrado en base64 con el prefijo `v2:`). El tipo BSON coincide con el indicado, pero MongoDB no puede comprobar el formato del contenido descifrado (por ejemplo, `YYYY-MM-DD` o 10 dígitos): ese formato se valida en Python antes de cifrar.
3. **Campos técnicos adicionales.** Por ejemplo, las fechas de alta, `isbn_normalizado`, `correo_hash` y el contador de préstamos activos de la persona. Se recomienda permitirlos fuera de la lista del profesor. Ninguno se expone en los diccionarios que usa la interfaz, salvo las fechas.
4. **Modelo visto en clase.** Sigue **pendiente de identificar** en el material del profesor. El cuaderno `pruebagpu.ipynb`, donde aparecen Qwen3 y MiniLM, fue un experimento propio del equipo y no material de clase, así que no sirve como evidencia. BGE-M3 ya se evaluó (`docs/migracion/ETAPA2_MONGODB.md`, sección 5). Qwen3 sigue como modelo activo provisional y BGE-M3 como alternativa evaluada, hasta saber cuál cumple el requisito de ser distinto al de clase.
5. **ISBN e identificador del ejemplar (decisión D8, adoptada el 7 de diciembre de 2026).** La lista del profesor incluye `id` e `isbn`. Se interpreta que `id` identifica el **registro del ejemplar** y el ISBN la **edición**, así que dos ejemplares del mismo libro pueden compartir ISBN. Por eso:
   - solo `id` tiene índice único;
   - `isbn` se guarda exactamente como se escribió (con guiones), sin cambiar el formato que muestra la interfaz;
   - el campo auxiliar `isbn_normalizado` (sin guiones ni espacios, calculado y validado en Python y exigido por el `$jsonSchema`) tiene un índice normal para buscar y comparar.

   Si el profesor esperara un ISBN único, bastaría con volver a crear ese índice como único. Antes habría que resolver los ejemplares repetidos. Detalle en `docs/migracion/ETAPA3_MONGODB.md`, secciones 5.1 y 9.1.
