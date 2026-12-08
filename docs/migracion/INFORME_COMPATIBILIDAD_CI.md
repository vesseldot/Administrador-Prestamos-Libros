# Informe de compatibilidad y de integración continua

**Rama:** `feature/mongodb-chroma-migration`, sobre `de0918f` (`main` y `develop`). Incluye el commit `docs: actualizar requisito mínimo de Python a 3.11`.

**Fecha:** 8 de diciembre de 2026.

**Alcance:** revisión de solo lectura. No se instalaron versiones de Python, no se actualizaron paquetes globales, no se tocaron servicios ni bases de datos y no se abrió ningún *pull request*.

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

Las últimas ejecuciones (24 de noviembre de 2026, commit `de0918f` en `main` y `develop`) terminaron bien. `gh run list --branch feature/mongodb-chroma-migration` no devuelve ninguna ejecución.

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

**Conclusión:** el mínimo real para `pip install -r requirements.txt` es **Python 3.11**. La documentación ya lo dice:

- `README.md`;
- `CONTRIBUTING.md`;
- `GITHUB_PUBLICACION.md`;
- `docs/INSTALACION.md`;
- `docs/MANTENIMIENTO.md`;
- `docs/GUIA_TECNICA_COLABORADORES.md`.

Versiones con las que se ha ejecutado:

- **3.14.6:** la suite local.
- **3.12:** la del CI, pero solo con el código de `main`.
- **3.11:** ninguna ejecución.

## 3. Pruebas que dependen del entorno

| Archivo | Depende de | Qué pasa sin ello |
|---|---|---|
| `test_interfaz.py` (14) | Pantalla (Tk) | Se omite completo (`skipif` sin entorno gráfico). En el CI no se ejecuta |
| `test_animaciones.py` (6) | Pantalla (Tk) para 5 de las 6 | Esas 5 se omiten tras 3 intentos de crear la ventana |
| `test_mongo_integracion.py` (62) | `BIBLIOTECA_PRUEBAS_MONGODB=1` y el servicio MongoDB nativo en `127.0.0.1:27018` | Se omite |
| `test_integracion_real.py` (1) | `BIBLIOTECA_PRUEBAS_REALES=1`, Redis y el modelo real | Se omite |
| `test_verificar_mongodb.py` | Nada externo | Se ejecuta en cualquier sistema (ver abajo) |
| `test_mongo_unidad.py` | `pymongo` instalado (lo importa al cargar el módulo) | Lo instala `requirements.txt`; no necesita servidor |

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
- La única consecuencia para quien no use MongoDB es que `pip install -r requirements.txt` instala PyMongo, y eso exige Python 3.11.

## 5. Pruebas ejecutadas

Todas sin `BIBLIOTECA_PRUEBAS_REALES` ni `BIBLIOTECA_PRUEBAS_MONGODB`: fakeredis, Chroma temporal y modelo simulado.

| Ejecución | Resultado |
|---|---|
| Suite completa en el repositorio (Windows 11, Python 3.14.6) | **304 correctas, 63 omitidas**, 1 aviso |
| Suite completa en un **clon limpio** de la rama (sin `.env`, `secrets/`, `chroma_db/` ni `modelo_activo.txt`; finales de línea LF como en Ubuntu) | **304 correctas, 63 omitidas**, 1 aviso. Ninguna prueba depende de archivos locales ignorados, y el clon quedó sin archivos nuevos |

El aviso viene de `chromadb/telemetry/opentelemetry`: `asyncio.iscoroutinefunction` está obsoleto en Python 3.14. No es de nuestro código.

**Estimación para el CI:** sin pantalla se omitirían además las 14 de `test_interfaz.py` y 5 de `test_animaciones.py`. Quedarían unas **285 correctas y 82 omitidas**. Es una cifra calculada, no medida.

## 6. Clasificación

### Problemas confirmados

1. **La rama no tiene ninguna validación de CI.** El flujo solo se dispara en `main` y `develop`, y no hay ejecuciones para esta rama.
2. **`verificar.py` todavía acepta Python 3.10** (`sys.version_info >= (3, 10)`, «Se necesita 3.10 o superior»), aunque con 3.10 `pip install -r requirements.txt` falla.
   - Corregirlo es un cambio de código. Queda fuera de este commit de documentación y necesita autorización.
3. **Quien tenga Python 3.10 ya no puede instalar las dependencias.** Antes la documentación lo admitía; ahora indica 3.11.

### Riesgos potenciales

1. **`test_verificar_mongodb.py` y `test_mongo_unidad.py` se ejecutarán por primera vez en Linux** cuando la rama llegue a `main` o `develop`.
   - Están simuladas y no dependen de archivos locales, pero el módulo que prueban es de Windows.
2. **Las 10 pruebas nuevas de interfaz nunca se ejecutan en el CI.**
   - Una regresión en el aviso de privacidad o en el filtro solo se detectaría con la suite local en Windows.
3. **Fusionar `proyecto-final-mongodb`** cambiaría `pruebas.yml` sin conflicto textual: el CI arrancaría MongoDB en Docker sin autenticación y ejecutaría todo contra él. Además se eliminaría Redis y se mezclarían en silencio `config.py` y `.env.example`.
4. **`main` y `develop` aceptan *push* directo** sin revisión obligatoria. Una fusión accidental de cualquiera de las dos ramas no tendría barrera.
5. **Python 3.11 con versiones anteriores de dependencias:** en 3.11, pip resolvería `numpy` (y quizá otras) a versiones anteriores a las probadas. Esa combinación no se ha ejecutado.
6. **`pymongo>=4.20.2,<5`** acepta futuras versiones 4.x no verificadas.

### Pendiente de validación

1. Una ejecución real del CI (Ubuntu, Python 3.12) con el código de esta rama. Habría que abrir un *pull request* o añadir la rama a los disparadores; no se hizo ninguna de las dos cosas.
2. Instalar y ejecutar la suite con Python 3.11 en un entorno virtual propio. En el equipo hay un intérprete 3.11, pero no se creó ningún entorno nuevo.
3. Repetir `BIBLIOTECA_PRUEBAS_MONGODB=1`. La última medición (356 correctas y 1 omitida) es anterior a las 10 pruebas de interfaz, que no tocan MongoDB.
4. Repetir `BIBLIOTECA_PRUEBAS_REALES=1`. La cifra de 167 es histórica.
