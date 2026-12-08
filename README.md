# Administrador de Préstamos de Libros

Aplicación de escritorio en **Python + Tkinter** para administrar el catálogo, las personas y los préstamos de una biblioteca, con **búsqueda semántica** de libros por el significado de su sinopsis.

> Proyecto final de Bases de Datos NoSQL. Combina una base documental (**MongoDB**) y una vectorial (**ChromaDB**) con el modelo de embeddings **Qwen3-Embedding-0.6B**, que se ejecuta en local.

## Características

- **Catálogo**: alta manual y por lote (CSV o JSON), edición, eliminación y filtros por género, año, idioma y disponibilidad.
- **Búsqueda semántica** en lenguaje natural, con la opción «solo disponibles».
- **Portadas** guardadas en MongoDB, elegidas del equipo o buscadas en Open Library.
- **Personas**: aviso de privacidad antes de capturar, datos y **fotografía cifrados**, ficha, exportación, rectificación y cancelación.
- **Préstamos** de hasta 3 libros por persona, dentro de **transacciones**, con devoluciones parciales o totales e historial.
- **MongoDB**: colecciones con `$jsonSchema`, índices y `$lookup`, todo creado desde Python al arrancar.
- **Configuración**: modelo de embeddings, sincronización MongoDB ↔ ChromaDB, seguridad y estado del sistema.

## Arquitectura

```text
Interfaz Tkinter (ui/) ──► servicios.py ──┬─► db_catalogo · db_personas · db_prestamos · portadas ──► MongoDB
                                          └─► db_libros ──► modelos.py ──► ChromaDB
```

| Dónde | Qué guarda |
|---|---|
| **MongoDB** | Ficha completa de cada libro, personas (cifradas), préstamos, portadas y bitácora. |
| **ChromaDB** | Solo la sinopsis de cada libro con su vector, y el `id` que la liga con MongoDB. |

La justificación, el cifrado y la evidencia de los índices están en [docs/DOCUMENTO_PROYECTO.md](docs/DOCUMENTO_PROYECTO.md).

## Instalación

Requisitos: **Python 3.10 o superior** con Tkinter y **MongoDB como replica set** (con Docker, o instalado en el equipo).

### 1. Entorno de Python

```bash
python -m venv .venv
# Windows:  .\.venv\Scripts\Activate.ps1      Linux/macOS:  source .venv/bin/activate
pip install torch --index-url https://download.pytorch.org/whl/cpu   # o el índice de tu versión de CUDA
pip install -r requirements.txt
cp .env.example .env              # Windows: copy .env.example .env
```

### 2. MongoDB como replica set

Las transacciones de préstamo **no funcionan en un servidor suelto**. Elige una opción.

**Opción A: Docker (recomendada)**

```bash
docker compose up -d --wait
```

El contenedor inicia el replica set `rs0` solo y publica MongoDB únicamente en `127.0.0.1:27017`. Los datos se conservan en un volumen. Si el puerto 27017 está ocupado, cambia `MONGO_PUERTO` en `.env` y usa el mismo puerto en `MONGO_URI`.

**Opción B: MongoDB instalado en Windows** (MongoDB Community Server y MongoDB Shell)

1. Abre como administrador `C:\Program Files\MongoDB\Server\<versión>\bin\mongod.cfg` y agrega:

   ```yaml
   replication:
     replSetName: rs0
   ```

2. Reinicia el servicio: en PowerShell como administrador, `Restart-Service MongoDB`.
3. Una sola vez: `mongosh --eval "rs.initiate()"`.

**Opción C: `mongod` a mano** (Linux, macOS o Windows)

```bash
mongod --dbpath ./datos_mongo --replSet rs0 --port 27017     # déjalo abierto
mongosh --eval "rs.initiate()"                               # en otra terminal, una sola vez
```

La carpeta de `--dbpath` debe existir.

### 3. Ejecutar

```bash
python verificar.py               # diagnóstico del entorno
python main.py
```

En el primer uso:

1. Crea la contraseña del operador.
2. Acepta la descarga del modelo (~1.2 GB, una sola vez).
3. Importa libros desde **Libros › Importar lote** (`datos/libros_lote_nuevos.csv` trae 55) o carga los 200 de ejemplo desde **Configuración › Sistema**.

Las colecciones, sus esquemas y los índices se crean solos: no hay que preparar nada en `mongosh` ni en Compass.

Sin GPU, calcular los vectores tarda: los 200 libros tomaron unos 4 minutos en una CPU de portátil.

**Si vienes de la versión anterior (Redis):** borra la carpeta `chroma_db/` antes de empezar. Los datos de Redis no se migran.

**La llave de cifrado** se genera en `secrets/` (fuera de Git). Respáldala: sin ella los datos personales no se pueden recuperar. Cada instalación usa su propia llave, MongoDB y ChromaDB.

## Evidencia de los índices

```bash
python demostrar_indices.py            # explain() antes y después, en una base temporal
python demostrar_indices.py --planes   # además, los planes completos
```

## Modo de demostración

```bash
python demo_interfaz.py
```

Abre la aplicación con datos de ejemplo en una base temporal de MongoDB (se borra al cerrar) y un modelo simulado. No toca los datos reales. La contraseña es `demo1234`. Necesita MongoDB encendido. Con `--modelo-real` usa el modelo descargado y con `--sin-datos` empieza vacía.

## Pruebas

```bash
python -m pytest tests                                  # necesita MongoDB; usa bases temporales
BIBLIOTECA_PRUEBAS_REALES=1 python -m pytest tests      # + el modelo real
```

En PowerShell, la segunda línea es `$env:BIBLIOTECA_PRUEBAS_REALES="1"; python -m pytest tests`.

## Problemas frecuentes

| Mensaje o síntoma | Solución |
|---|---|
| «Sin conexión con MongoDB» | Enciende el servidor: `docker compose up -d --wait`. Revisa `MONGO_URI`. |
| «MongoDB sin replica set» | Sigue el paso 2: falta `--replSet rs0` o `rs.initiate()`. |
| El puerto 27017 está ocupado | Cambia `MONGO_PUERTO` y `MONGO_URI` en `.env`. |
| Diferencias entre MongoDB y ChromaDB | **Configuración › MongoDB ↔ ChromaDB › Revisar**. |

## Documentación

| Documento | Para qué |
|---|---|
| [docs/DOCUMENTO_PROYECTO.md](docs/DOCUMENTO_PROYECTO.md) | Documento del proyecto: modelo, cifrado, reparto de datos e índices. |
| [INTEGRACION.md](INTEGRACION.md) | Contrato de la API entre la interfaz y el backend. |
| [CONTRIBUTING.md](CONTRIBUTING.md) | Roles del equipo, ramas y normas. |

Las demás guías de `docs/`, `PRUEBAS.md`, `ANALISIS_PROYECTO.md` y `GITHUB_PUBLICACION.md` describen **la versión anterior con Redis** y se conservan solo como historial.

## Datos de ejemplo

`datos/` contiene 200 libros en tres CSV y 60 consultas etiquetadas para evaluar la búsqueda. Título, autor, año y argumento corresponden a obras reales; las sinopsis son de redacción propia. En `libros_catalogo_ampliado.csv`, el ISBN, la editorial, las páginas y la calificación son ilustrativos. El repositorio **no contiene datos personales**.

## Licencia

Código bajo licencia **MIT** (ver [LICENSE](LICENSE)), © 2026 Vessel-dot. El modelo Qwen3-Embedding-0.6B se descarga aparte desde Hugging Face y tiene licencia Apache-2.0.
