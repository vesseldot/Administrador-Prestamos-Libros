# Informe de compatibilidad y de integración continua

**Rama:** `feature/mongodb-chroma-migration`, sobre `de0918f` (`main` y `develop`). Estado revisado hasta `a0ecf1d` (`fix(verificacion): exigir Python 3.11 o superior`), el décimo commit de la rama.

**Fecha:** 8 de diciembre de 2026, actualizado el mismo día tras `a0ecf1d`.

**Alcance:** revisión de solo lectura. No se instalaron versiones de Python, no se actualizaron paquetes globales, no se tocaron servicios ni bases de datos y no se abrió ningún *pull request*. La comprobación con Python 3.11.9 usó el intérprete que ya estaba instalado en el equipo, sin crear entornos ni instalar paquetes.

## 1. Configuración de CI

| Aspecto | Valor en `.github/workflows/pruebas.yml` |
|---|---|
| Disparadores | `push` y `pull_request` **solo** hacia `main` y `develop` |
| Sistema | `ubuntu-latest` |
| Python | 3.12 (`actions/setup-python@v5`, caché de pip) |
| Dependencias | `pip install torch --index-url …/whl/cpu` y después `pip install -r requirements.txt` |
| Pruebas | `python -m pytest tests -q`, sin Redis, sin modelo y sin interfaz gráfica |
| Servicios externos | Ninguno |
| Permisos | `contents: read` |

Las últimas ejecuciones (24 de noviembre de 2026, commit `de0918f` en `main` y `develop`) terminaron bien. `gh run list --branch feature/mongodb-chroma-migration` no devuelve ninguna ejecución, tampoco después de publicar `a0ecf1d`.

## 2. Versiones de Python

| Paquete (`requirements.txt`) | Versión instalada en el equipo de pruebas | `Requires-Python` de esa versión |
|---|---|---|
| `pymongo>=4.20.2,<5` | 4.20.2 | **>= 3.11** |
| `dnspython` (dependencia de PyMongo) | 2.9.2 | >= 3.11 |
| `numpy>=1.26` | 2.5.3 | >= 3.12, pero en 3.11 pip elige una versión anterior que cumple `>=1.26` |
| `redis`, `sentence-transformers`, `transformers`, `torch`, `huggingface_hub`, `python-dotenv`, `pillow`, `pytest` | — | >= 3.10 |
| `chromadb`, `cryptography`, `fakeredis` | — | >= 3.9 o menos |

Comprobación con `pip download pymongo==4.20.2 --only-binary=:all: --no-deps`, sin instalar nada:

| Destino | Resultado |
|---|---|
| Python 3.11, `win_amd64` | Hay rueda (`cp311-win_amd64`) |
| Python 3.12, `manylinux2014_x86_64` (como el CI) | Hay rueda (`cp312-manylinux…`) |
| Python 3.10, `win_amd64` | **No hay versión**: la última para 3.10 es 4.18.3 |

**Conclusión:** el mínimo real para `pip install -r requirements.txt` es **Python 3.11**. La documentación lo dice desde `b26656d`:

- `README.md`;
- `CONTRIBUTING.md`;
- `GITHUB_PUBLICACION.md`;
- `docs/INSTALACION.md`;
- `docs/MANTENIMIENTO.md`;
- `docs/GUIA_TECNICA_COLABORADORES.md`.

`verificar.py` lo exige desde `a0ecf1d`:

- `PYTHON_MINIMO = (3, 11)` y la función `python_compatible()`;
- rechaza 3.10 con el mensaje «Se necesita 3.11 o superior.» y acepta 3.11 o superior.

Versiones con las que se ha ejecutado:

- **3.14.6:** la suite local completa.
- **3.12:** la del CI, pero solo con el código de `main`.
- **3.11.9:** solo la comprobación de versión de `verificar.py`, con el intérprete real del equipo.
  - `python_compatible()` devuelve `True`.
  - `main()` muestra `[OK   ] Python 3.11.9`. Se ejecutó con una dependencia ausente simulada para que se detuviera antes de leer la configuración o conectarse a Redis.
  - **La suite completa no se ha ejecutado con Python 3.11**: ese intérprete no tiene instaladas las dependencias del proyecto.
  - Esta comprobación puntual **no demuestra** que el proyecto completo funcione en 3.11.
- **3.10:** no hay intérprete en el equipo. El rechazo solo está comprobado con versiones simuladas en las pruebas.

## 3. Pruebas que dependen del entorno

| Archivo | Depende de | Qué pasa sin ello |
|---|---|---|
| `test_interfaz.py` (14) | Pantalla (Tk) | Se omite completo (`skipif` sin entorno gráfico). En el CI no se ejecuta |
| `test_animaciones.py` (6) | Pantalla (Tk) para 5 de las 6 | Esas 5 se omiten tras 3 intentos de crear la ventana |
| `test_mongo_integracion.py` (62) | `BIBLIOTECA_PRUEBAS_MONGODB=1` y el servicio MongoDB nativo en `127.0.0.1:27018` | Se omite |
| `test_integracion_real.py` (1) | `BIBLIOTECA_PRUEBAS_REALES=1`, Redis y el modelo real | Se omite |
| `test_verificar_mongodb.py` | Nada externo | Se ejecuta en cualquier sistema (ver abajo) |
| `test_mongo_unidad.py` | `pymongo` instalado (lo importa al cargar el módulo) | Lo instala `requirements.txt`; no necesita servidor |
| `test_verificar.py` (13) | Nada externo: las versiones de Python se simulan | Se ejecuta en cualquier sistema |

**Sobre `test_verificar_mongodb.py`:** `migracion/verificar_mongodb.py` es una herramienta solo para Windows. Usa:

- `powershell` y `Get-CimInstance`;
- `netstat`;
- la ruta `C:\Program Files\MongoDB\mongosh…`;
- el registro de Windows.

Las pruebas no llaman a nada de eso:

- sustituyen `subprocess.run`, `ejecutar` y `ejecutar_powershell`;
- fallan si algo intenta ejecutar Docker.

Se registró cada `subprocess.run` real durante esas pruebas y las de `test_mongo_unidad.py` (127 correctas). El único proceso que se lanza es `git check-ignore`, que en el CI existe tras el *checkout*.

Al importar el módulo solo se construye la ruta de `mongosh` como `Path`, que no falla en Linux. Aun así, **nunca se han ejecutado en Linux**.

## 4. Capa MongoDB frente a la aplicación actual

- Solo importan `pymongo` o los módulos `*_mongo`:
  - los propios módulos de la capa;
  - `migracion/inicializar_mongodb.py`;
  - `migracion/preparar_mongodb.py`;
  - `migracion/verificar_mongodb.py`;
  - las pruebas `test_mongo_*` y `test_verificar_mongodb.py`.
- `main.py`, `servicios.py`, `verificar.py` y `ui/` no los importan, y `tests/test_arquitectura.py` prohíbe que la interfaz lo haga.
- `config.validar()` no exige nada de MongoDB. Si falta `secrets/mongodb_biblioteca.json`, la aplicación arranca igual.
- `.env.example` solo añade `MONGODB_TIMEOUT=5`; no hay URI con credenciales.
- La única consecuencia para quien no use MongoDB es que `pip install -r requirements.txt` instala PyMongo, y eso exige Python 3.11. Desde `a0ecf1d`, `verificar.py` lo advierte.

## 5. Pruebas ejecutadas

Todas sin `BIBLIOTECA_PRUEBAS_REALES` ni `BIBLIOTECA_PRUEBAS_MONGODB`: fakeredis, Chroma temporal y modelo simulado.

| Ejecución | Resultado |
|---|---|
| Suite completa en el repositorio con `a0ecf1d` (Windows 11, Python 3.14.6) | **317 correctas, 63 omitidas**, 2 avisos |
| Suite completa en un **clon limpio** (sin `.env`, `secrets/`, `chroma_db/` ni `modelo_activo.txt`; finales de línea LF como en Ubuntu): clon de `7d035ef` con `verificar.py` y `tests/test_verificar.py` tal como quedaron en `a0ecf1d` | **317 correctas, 63 omitidas**, 1 aviso. Ninguna prueba depende de archivos locales ignorados, y el clon quedó sin archivos nuevos |
| Antes de `a0ecf1d`, en el repositorio y en el clon limpio (medido en `b26656d`; `7d035ef` solo añade documentación) | 304 correctas, 63 omitidas, 1 aviso. La diferencia son las 13 pruebas de `test_verificar.py` |
| `tests/test_verificar.py` y `tests/test_arquitectura.py` | 50 correctas |
| Prueba de mutación: el mínimo vuelve a 3.10 en una copia fuera del repositorio | Fallan 4 de las 13 pruebas de `test_verificar.py`: detectan la regresión |

Avisos:

- **`chromadb/telemetry/opentelemetry`:** `asyncio.iscoroutinefunction` está obsoleto en Python 3.14. No es de nuestro código y aparece en todas las ejecuciones.
- **Solo en el repositorio con `a0ecf1d`:** `PytestUnraisableExceptionWarning` en `test_interfaz.py::test_flujo_completo_desde_la_interfaz`. Una variable de Tk se libera desde un hilo secundario («main thread is not in main loop»).
  - Las pruebas de `test_verificar.py` se ejecutan después y no crean objetos de Tk; solo cambian el momento en que actúa el recolector de basura.
  - Forzando `gc.collect()` en el hilo principal tras cada prueba, el aviso desaparece. En el clon limpio no aparece.
  - Es un aviso, no un fallo. Los experimentos indican que el origen está en las pruebas de interfaz y no en `test_verificar.py`, pero no se ha corregido ni se ha aislado del todo.

**Estimación para el CI:** sin pantalla se omitirían además las 14 de `test_interfaz.py` y 5 de `test_animaciones.py`. Quedarían unas **298 correctas y 82 omitidas**. Es una cifra calculada, no medida.

## 6. Clasificación

### Problemas corregidos

1. **`verificar.py` aceptaba Python 3.10** (`sys.version_info >= (3, 10)`, «Se necesita 3.10 o superior»), aunque con 3.10 `pip install -r requirements.txt` falla. Corregido en `a0ecf1d`:
   - `PYTHON_MINIMO = (3, 11)` y `python_compatible()`; el mensaje ahora es «Se necesita 3.11 o superior.»;
   - 13 pruebas en `tests/test_verificar.py`, todas con versiones simuladas:
     - rechaza 3.9 y 3.10;
     - acepta de 3.11 a 3.14;
     - `main()` marca 3.10 como `[FALTA]` y 3.11 y 3.12 como `[OK]`;
   - con el mínimo devuelto a 3.10, fallan 4 de esas 13;
   - comprobación puntual con Python 3.11.9 real (sección 2), que no equivale a validar el proyecto completo en 3.11.
2. **La documentación declaraba Python 3.10 como mínimo.** Corregido en `b26656d`, en seis documentos (sección 2).

### Problemas confirmados pendientes

1. **La rama no tiene ninguna validación de CI.** El flujo solo se dispara en `main` y `develop`, y no hay ejecuciones para esta rama, tampoco después de publicar `a0ecf1d`.
2. **Quien tenga Python 3.10 ya no puede instalar las dependencias.** Antes la documentación lo admitía. Ahora la documentación indica 3.11 y `verificar.py` lo advierte, pero la incompatibilidad sigue: viene de PyMongo 4.20.2.

### Riesgos potenciales

1. **`test_verificar_mongodb.py` y `test_mongo_unidad.py` se ejecutarán por primera vez en Linux** cuando la rama llegue a `main` o `develop`.
   - Están simuladas y no dependen de archivos locales, pero el módulo que prueban es de Windows.
2. **Las 10 pruebas nuevas de interfaz nunca se ejecutan en el CI.**
   - Una regresión en el aviso de privacidad o en el filtro solo se detectaría con la suite local en Windows.
3. **Fusionar `proyecto-final-mongodb`** cambiaría `pruebas.yml` sin conflicto textual: el CI arrancaría MongoDB en Docker sin autenticación y ejecutaría todo contra él. Además se eliminaría Redis y se mezclarían en silencio `config.py` y `.env.example`.
4. **`main` y `develop` aceptan *push* directo** sin revisión obligatoria. Una fusión accidental de cualquiera de las dos ramas no tendría barrera.
5. **Compatibilidad integral con Python 3.11 sin validar.** Con 3.11.9 solo se comprobó la versión en `verificar.py`. Además, en 3.11 pip resolvería `numpy` (y quizá otras) a versiones anteriores a las probadas. Esa combinación no se ha ejecutado.
6. **`pymongo>=4.20.2,<5`** acepta futuras versiones 4.x no verificadas.
7. **Aviso intermitente de Tk en `test_interfaz.py`** (sección 5). Hoy es solo un aviso, pero depende del momento en que actúa el recolector de basura y podría variar entre equipos o versiones.

### Pruebas que todavía no se han ejecutado

1. Una ejecución real del CI (Ubuntu, Python 3.12) con el código de esta rama. Habría que abrir un *pull request* o añadir la rama a los disparadores; no se hizo ninguna de las dos cosas.
2. La suite completa con Python 3.11, en un entorno virtual propio con las dependencias instaladas. Con el intérprete 3.11.9 del equipo solo se ejecutó la comprobación de versión; no se creó ningún entorno nuevo.
3. `verificar.py` con un intérprete Python 3.10 real. No hay ninguno en el equipo; el rechazo solo se probó con versiones simuladas.
4. Repetir `BIBLIOTECA_PRUEBAS_MONGODB=1`. La última medición (356 correctas y 1 omitida) es anterior a las 10 pruebas de interfaz y a las 13 de `test_verificar.py`, que no tocan MongoDB.
5. Repetir `BIBLIOTECA_PRUEBAS_REALES=1`. La cifra de 167 es histórica.
