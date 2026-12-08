# Administrador de biblioteca con MongoDB y Chroma

Proyecto final de Bases de Datos NoSQL. Aplicación de escritorio en Python y Tkinter para administrar el catálogo, las personas y los préstamos, con búsqueda semántica de libros.

## 1. Modelo de embeddings

**Elegido:** `Qwen/Qwen3-Embedding-0.6B` (licencia Apache-2.0, gratuito, se ejecuta en el propio equipo). **Visto en clase:** `paraphrase-multilingual-MiniLM-L12-v2`.

| Característica | Qwen3-Embedding-0.6B | MiniLM-L12-v2 (clase) |
|---|---|---|
| Dimensiones del vector | 1024 | 384 |
| Tokens máximos por texto | 512 configurados | 128 |
| Idiomas | Multilingüe, buen desempeño en español | Multilingüe |
| Consultas | Admiten una instrucción de la tarea | Sin instrucción |
| Descarga | ~1.2 GB | ~500 MB |

**Por qué se eligió:**

- Cumple el requisito de admitir sinopsis de más de 128 tokens. En el acervo de prueba hay sinopsis de hasta 147 tokens: Qwen3 las lee completas y el modelo de clase corta la más larga.
- Recupera mejor en español, también cuando la consulta describe la trama con otras palabras.
- Es local: las sinopsis y las consultas no se envían a ningún servicio externo.

**Comparación medida.** 200 libros y 60 consultas con la respuesta correcta anotada (`datos/consultas_evaluacion.json`); se reproduce con `python evaluar_busqueda.py`. *Hit@k* es el porcentaje de consultas con el libro correcto entre los k primeros resultados; *MRR* promedia el inverso de la posición del correcto (1.000 sería perfecto).

| Modelo | Hit@1 | Hit@3 | Hit@5 | Hit@10 | MRR |
|---|---:|---:|---:|---:|---:|
| **Qwen3-0.6B** (el que usa la aplicación) | **90 %** | **100 %** | **100 %** | **100 %** | **0.944** |
| MiniLM-L12-v2 (clase) | 82 % | 92 % | 95 % | 95 % | 0.864 |

| Hit@1 por tipo de consulta | Paráfrasis (26) | Discriminación (18) | Conceptual (10) | Inglés (4) | Técnica (2) |
|---|---:|---:|---:|---:|---:|
| Qwen3-0.6B | 77 % | 100 % | 100 % | 100 % | 100 % |
| MiniLM-L12-v2 | 73 % | 89 % | 80 % | 100 % | 100 % |

Qwen3 no puso el libro correcto en primer lugar en 6 consultas, pero en todas quedó entre los 3 primeros. El modelo de clase falló 11, y en 3 de ellas el libro ni siquiera apareció entre los 10 primeros (por ejemplo, «dos familias de un pueblo vasco separadas por un atentado»).

**Costo.** Qwen3 es bastante más pesado:

| Equipo | Modelo | Indexar 200 libros | Por consulta | Memoria de video |
|---|---|---:|---:|---:|
| Solo CPU (Linux) | Qwen3 / MiniLM | 221 s / 4 s | 526 ms / 18 ms | — |
| GPU RTX 4060 Laptop (Windows) | Qwen3 / MiniLM | 1.6 s / 0.4 s | 44 ms / 12 ms | 1.74 / 0.51 GB |

Se aceptó porque la carga por lote se hace una vez y, aun sin GPU, cada consulta responde en menos de un segundo. En un equipo modesto el modelo se puede cambiar desde Configuración; cada modelo usa su propia colección de Chroma y nunca se mezclan vectores.

## 2. Cifrado de datos personales

**Método:** AES-256-GCM aplicado desde la aplicación, **campo por campo**, antes de enviar el documento a MongoDB (`seguridad.py`, `db_personas.py`).

- **Qué se cifra:** los 13 datos personales (nombre, apellidos, fecha de nacimiento, género, correo, teléfono, calle y número, colonia, ciudad, estado, código postal y ocupación) y la **fotografía**.
- **Qué queda en claro:** el identificador (`P0001`), `tipo_usuario` (se usa para filtrar y no identifica a nadie), la aceptación del aviso y las fechas de registro. La edad no se guarda: se calcula.
- **Formato:** `v2:` + base64(nonce ‖ texto cifrado ‖ etiqueta). Cada valor lleva un nonce aleatorio de 96 bits, así que dos valores iguales producen cifrados distintos.
- **Datos asociados (AAD):** `persona:{id}:{campo}`. Si alguien copia un valor cifrado a otra persona o a otro campo, el descifrado falla y la interfaz marca el registro.
- **Fotografía:** se elige un archivo, se valida, se reduce a un máximo de 400×500 píxeles y se vuelve a codificar como JPEG, con lo que se eliminan los metadatos EXIF (como la ubicación). Se cifra con el mismo método y se guarda como `binData` en el documento de la persona. Solo se descifra en memoria para mostrarla. No se aplica reconocimiento facial.
- **Llaves:** una llave maestra de 256 bits fuera de la base (variable `BIBLIOTECA_AES_KEY` o archivo `secrets/biblioteca_aes.key`, excluido de Git). Con HKDF-SHA256 se derivan dos llaves independientes: una para cifrar y otra para el índice del correo.
- **Correos repetidos:** como el cifrado cambia en cada escritura, no se puede buscar sobre él. Se guarda además un **HMAC-SHA256** del correo normalizado (`correo_hash`), con índice único.

**Por qué este método:**

| Alternativa | Motivo para no usarla |
|---|---|
| Guardar un hash de los datos | No se puede recuperar el dato; hace falta mostrarlo y rectificarlo. |
| Fernet (AES-128-CBC + HMAC) | Llave más corta y no permite ligar el cifrado a un registro y campo (sin AAD). |
| Cifrado del disco o de la base completa | Quien consulta la base ve todo en claro. El motor cifrado de MongoDB es de la edición Enterprise. |
| Cifrado a nivel de campo de MongoDB (CSFLE) | La modalidad automática exige Enterprise o Atlas; la explícita añade bibliotecas y un almacén de llaves que este alcance no necesita. |

GCM es un cifrado **autenticado**: además de ocultar el dato, detecta si fue alterado. Al cifrar en la aplicación, MongoDB, sus respaldos y sus bitácoras solo ven texto cifrado.

**Medidas relacionadas con la LFPDPPP:** el aviso de privacidad se muestra **antes** de abrir el formulario; sin aceptarlo no se captura nada y el esquema solo admite `acepta_aviso_privacidad: true`. El operador entra con contraseña (guardada con scrypt), hay bloqueo por inactividad, los datos se muestran parcialmente ocultos, la bitácora guarda solo identificadores y se pueden ejercer los derechos de acceso, rectificación y cancelación desde la interfaz.

**Límites:** si se pierde la llave, los datos no se pueden recuperar; quien obtenga la llave y la base puede descifrarlos. Estas son medidas técnicas y por sí solas no acreditan el cumplimiento legal, que requiere también medidas administrativas y físicas.

## 3. Qué vive en cada base y por qué

| Base | Contenido | Motivo |
|---|---|---|
| **MongoDB** `libros` | Ficha completa: id, isbn, título, autor, año, editorial, género, tema, idioma, pasta, páginas, calificación, disponible | Se consulta por clave exacta, se filtra, se ordena y se relaciona. |
| **MongoDB** `personas`, `prestamos` | Datos cifrados y préstamos activos y devueltos | Relaciones (`$lookup`) y transacciones. |
| **MongoDB** `portadas` | Imagen de portada de cada libro | Binarios ligados por id; no participan en la búsqueda. |
| **MongoDB** `actividad`, `contadores`, `sync_pendientes` | Bitácora, consecutivos y sincronizaciones por revisar | Apoyo al funcionamiento. |
| **Chroma** | Vector de la sinopsis, el texto de la sinopsis como documento y `{id}` como único metadato | Búsqueda por cercanía de significado. |

MongoDB resuelve preguntas exactas ("libros de ciencia ficción de 2011 disponibles"); Chroma resuelve preguntas por parecido ("un astronauta que sobrevive solo en otro planeta"). El **id** es el puente: la consulta se convierte en vector, Chroma devuelve ids ordenados por similitud y MongoDB entrega las fichas de esos ids con `find({"_id": {"$in": ids}})`, respetando el orden de Chroma. Los datos personales nunca llegan a Chroma. La sinopsis existe **solo** en Chroma, para no duplicarla.

**Esquemas y tipos.** Las colecciones se crean desde el programa, no desde el manejador, con validación `$jsonSchema` estricta en `libros`, `personas` y `prestamos` (`db_mongo.py`). `anio` y `paginas` son `int`, `calificacion` es `double` y `disponible` es `bool`; no se admiten campos extra, y en `personas` los datos personales solo se aceptan si empiezan por `v2:`. Un documento mal formado lo rechaza la base aunque la interfaz falle.

**Sincronización.** Chroma no participa en las transacciones de MongoDB, así que se usa **compensación**:

| Operación | Orden | Si falla el segundo paso |
|---|---|---|
| Alta (manual o por lote) | Chroma → MongoDB | Se borra lo agregado en Chroma. |
| Actualización | Chroma (solo si cambió la sinopsis) → MongoDB | Se restaura la copia anterior del vector. |
| Borrado (se impide si está prestado) | Chroma → MongoDB | Se restaura el documento en Chroma. |

Si la compensación también falla, el id se anota en `sync_pendientes`. La pestaña **MongoDB ↔ ChromaDB** compara los ids de ambas bases y repara los pendientes.

**Préstamos en transacción** (`db_prestamos.py`). En una sola transacción se comprueba el límite de 3 libros, se marca cada libro como no disponible (solo si seguía disponible) y se inserta el préstamo: o se hace todo o nada. Se escribe también en el documento de la persona, para que dos préstamos simultáneos entren en conflicto y no se salten el límite. Esto exige un *replica set*; el README explica cómo levantarlo.

## 4. Índices y evidencia con explain()

Además del índice `_id` que MongoDB crea siempre, la aplicación crea siete:

| Índice | Colección y claves | Consulta que atiende |
|---|---|---|
| `ux_libros_isbn` (único) | libros: `isbn_normalizado` | Rechazar ISBN repetidos en alta, lote y edición. |
| `ix_libros_genero_anio` | libros: `genero, anio` | Filtro por género y por género + año. |
| `ix_libros_anio` | libros: `anio` | Filtro solo por año (el compuesto no sirve sin el género). |
| `ux_personas_correo` (único) | personas: `correo_hash` | Rechazar correos repetidos sin descifrar. |
| `ix_prestamos_persona_estado` | prestamos: `persona_id, estado` | Préstamos de una persona, límite de 3 y `$lookup`. |
| `ux_prestamos_libro_activo` (único, parcial: `estado = activo`) | prestamos: `libro_id` | Saber quién tiene un libro e impedir dos préstamos activos. |
| `ix_prestamos_estado` | prestamos: `estado, persona_id, fecha_prestamo` | Lista de préstamos activos, ya ordenada. |

No se indexa `disponible`: solo tiene dos valores y casi todos los libros están disponibles, así que el índice apenas descartaría documentos.

**Evidencia.** `python demostrar_indices.py` crea una base temporal con 200 libros, 300 personas ficticias y 2060 préstamos, ejecuta `explain("executionStats")` sin índices y con ellos, y borra la base. Con `--planes` muestra los planes completos. Resultado en MongoDB 9.0.8 (*claves / docs* = entradas de índice y documentos examinados):

| Consulta | Antes: plan | Antes | Después: índice usado | Después | Devueltos |
|---|---|---:|---|---:|---:|
| ISBN repetido | COLLSCAN | 0 / 200 | `ux_libros_isbn` (EXPRESS_IXSCAN) | 1 / 1 | 1 |
| Catálogo por género | COLLSCAN | 0 / 200 | `ix_libros_genero_anio` (IXSCAN) | 42 / 42 | 42 |
| Por género y año | COLLSCAN | 0 / 200 | `ix_libros_genero_anio` (IXSCAN) | 1 / 1 | 1 |
| Catálogo por año | COLLSCAN | 0 / 200 | `ix_libros_anio` (IXSCAN) | 2 / 2 | 2 |
| Correo repetido | COLLSCAN | 0 / 300 | `ux_personas_correo` (EXPRESS_IXSCAN) | 1 / 1 | 1 |
| Préstamos de una persona | COLLSCAN | 0 / 2060 | `ix_prestamos_persona_estado` (IXSCAN) | 2 / 2 | 2 |
| ¿Quién tiene el libro? | COLLSCAN | 0 / 2060 | `ux_prestamos_libro_activo` (IXSCAN) | 1 / 1 | 1 |
| Préstamos activos ordenados | SORT + COLLSCAN | 0 / 2060 | `ix_prestamos_estado` (IXSCAN) | 60 / 60 | 60 |
| Personas con préstamos | `$lookup` sin índice | 0 / 618000 | `ix_prestamos_persona_estado` | 60 / 60 | 300 |

**Lectura de los resultados.** `COLLSCAN` recorre toda la colección; `IXSCAN` va directo por el índice y `EXPRESS_IXSCAN` es su vía rápida para igualdad exacta. Con índices, los documentos examinados coinciden con los devueltos. En el `$lookup`, sin índice se recorrían los 2060 préstamos por cada una de las 300 personas (618 000 documentos); con índice se leen solo los 60 préstamos activos. En la última fila, "devueltos" son las 300 personas que salen del `$lookup`, antes de descartar las que no tienen préstamos.
