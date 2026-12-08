# Aviso de coordinación: rama `feature/mongodb-chroma-migration`

> Borrador preparado el 8 de diciembre de 2026 para miasmee y NoJumper1. **No se ha enviado.** Se guarda en la rama como referencia para la coordinación.

Hola, miasmee y NoJumper1:

Les escribo para avisarles de lo que acabo de publicar y para proponer cómo seguimos antes de tocar `main` o `develop`.

## 1. Qué se publicó

La rama `feature/mongodb-chroma-migration` ya está en `vesseldot/Administrador-Prestamos-Libros`. Parte de `de0918f`, el mismo commit en el que siguen `main` y `develop`.

Contiene:

- **La capa documental MongoDB**, que funciona en paralelo con Redis: `db_mongo.py`, `esquemas_mongo.py`, `db_catalogo_mongo.py`, `db_personas_mongo.py` y `db_prestamos_mongo.py`, más los scripts de `migracion/` para preparar y verificar el servidor.
- **Documentación de la migración**: etapas 1 a 3 en `docs/migracion/` y el análisis de la rama `proyecto-final-mongodb` en [`ANALISIS_RAMA_COMPANERO.md`](ANALISIS_RAMA_COMPANERO.md).
- **Tres mejoras tomadas de `proyecto-final-mongodb`**, adaptadas a nuestra rama:
  - `evaluar_busqueda.py` toma el título de la lista de libros, no de los metadatos de Chroma;
  - el aviso de privacidad se acepta antes de abrir el formulario de registro;
  - el filtro del catálogo solo captura `ValueError`.
- **10 pruebas nuevas** en `tests/test_interfaz.py` para el aviso de privacidad y el filtro.
- **Requisito mínimo de Python 3.11**, porque PyMongo 4.20.2 no se publica para 3.10.
  - Lo indica la documentación y lo exige `verificar.py` (commit `a0ecf1d`): rechaza 3.10 y acepta 3.11 o superior.
  - Lo cubren 13 pruebas nuevas en `tests/test_verificar.py`.
  - Con Python 3.11.9 real solo se comprobó esa verificación de versión; la suite completa todavía no se ha ejecutado con 3.11.

## 2. Qué no cambia todavía

- **La migración no sustituye a Redis.** La aplicación (`main.py`, `servicios.py` y `ui/`) no importa la capa MongoDB y sigue trabajando con Redis y ChromaDB, igual que en `main`.
- `tests/test_arquitectura.py` impide que la interfaz importe directamente `pymongo` o los módulos `*_mongo`.
- No se migraron datos.
- No cambian ChromaDB, Qwen3 ni la colección vectorial.
- Redis se mantiene hasta la etapa del plan en la que se retire de forma acordada.

## 3. Conflictos con `proyecto-final-mongodb`

Simulé la fusión sin modificar ninguna rama (`git merge-tree` contra `96de3e6`, el último commit publicado de esa rama). El resultado:

- **Conflictos textuales** en siete archivos:
  - `db_mongo.py`: son dos módulos distintos con el mismo nombre;
  - `requirements.txt`;
  - `tests/test_arquitectura.py`;
  - `tests/test_config.py`;
  - `tests/test_interfaz.py`;
  - `ui/vistas/libros.py`;
  - `ui/vistas/personas.py`.
- **Mezcla silenciosa** en `config.py` y `.env.example`. Git no avisaría y quedarían dos configuraciones de MongoDB a la vez:
  - 27017 sin autenticación;
  - 27018 con credenciales.
- **`evaluar_busqueda.py`** quedaría con el cálculo de los títulos duplicado. El de `proyecto-final-mongodb` queda dentro de la medición del tiempo.
- **`proyecto-final-mongodb` elimina `db_redis.py` y la dependencia `redis`**, que la aplicación todavía necesita.

El detalle, con la clasificación de cada cambio, está en [`ANALISIS_RAMA_COMPANERO.md`](ANALISIS_RAMA_COMPANERO.md).

## 4. Lo que propongo acordar

- **Ninguna de las dos ramas se fusiona en `main` ni en `develop`** hasta que coordinemos la integración. Esto vale tanto para `feature/mongodb-chroma-migration` como para `proyecto-final-mongodb`.
  - Hoy `main` y `develop` aceptan *push* directo, así que esto depende de que lo respetemos los tres.
- Mientras dure la revisión, nadie reescribe la historia de esas ramas (sin `rebase` ni `push --force`).
- **NoJumper1:** ¿puedes revisar el análisis?
  - Las tres partes que ya incorporé están adaptadas, no copiadas.
  - Propongo que hablemos qué más se puede aprovechar y cómo, antes de mover nada.
- **miasmee:** los cambios en `ui/vistas/personas.py`, `ui/vistas/libros.py` y `tests/test_interfaz.py` son los que revisaste y aprobaste. La rama no toca ningún otro archivo de `ui/`.

## 5. Integración continua

El flujo de pruebas (`.github/workflows/pruebas.yml`) solo se ejecuta con *push* o *pull request* hacia `main` o `develop`, así que **esta rama todavía no ha pasado por CI**.

En Windows (Python 3.14.6) la suite segura da **317 correctas y 63 omitidas**, tanto en el repositorio como en un clon limpio con el mismo código. Lo que falta validar está en [`INFORME_COMPATIBILIDAD_CI.md`](INFORME_COMPATIBILIDAD_CI.md).

Quedo atento a sus comentarios.

vesseldot
