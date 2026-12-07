# Etapa 2: MongoDB nativo en 127.0.0.1:27018 y evaluación de BGE-M3

**Rama:** `feature/mongodb-chroma-migration`.
**Fecha:** 7 de diciembre de 2026.

**Recursos locales no distribuidos.** El informe menciona tres carpetas que solo existen en el equipo de desarrollo, fuera del repositorio. **No forman parte del proyecto y otros colaboradores no las tienen.** Se citan para dejar constancia de lo que se hizo. Lo necesario para reproducir cada paso está en este informe:

| Recurso local (no distribuido) | Contenido | Por qué no se distribuye | Cómo reproducirlo |
|---|---|---|---|
| Carpeta de instalación de MongoDB | ZIP oficiales de MongoDB y mongosh, scripts `instalar_mongodb_biblioteca.ps1` y `desinstalar_mongodb_biblioteca.ps1` y plantilla `mongod.cfg` | Los ZIP son binarios de terceros de más de 1 GB. Los scripts quedaron fuera del repositorio en esta etapa (sección 7) | Sección 2.6: descarga oficial, huellas y pasos manuales equivalentes al script |
| Carpeta de evaluación de modelos | Caché de Hugging Face con BGE-M3 (2.27 GB) y el informe local de verificación de la descarga | Pesos de terceros, demasiado grandes para Git | Sección 5.1: descarga de la revisión fijada y verificación |
| Cuadernos de prácticas del equipo | Cuadernos Jupyter de trabajo | Material de trabajo, ajeno a la aplicación | No hace falta: lo relevante está transcrito en la sección 5.5 |

Los comandos de este informe se ejecutan desde la raíz del repositorio, con el entorno virtual del proyecto activado (`docs/INSTALACION.md`).

**Estado de la etapa:**

| Parte | Estado |
|---|---|
| Descarga y verificación de MongoDB 9.0.8 y mongosh 2.14.3 | Hecha. Las huellas SHA-256 coinciden con las publicadas |
| Script de instalación del servicio y `mongod.cfg` | Preparados y probados sin privilegios (sintaxis, extracción, configuración) |
| Ensayo completo en una instancia temporal (puerto 27099) | Hecho: 9 de 9 comprobaciones funcionales correctas |
| Instalación del servicio `MongoDB-Biblioteca` | Hecha: el usuario ejecutó el script como administrador, sin errores |
| Replica set, usuarios y verificación sobre 27018 | Hecho: `rs0` iniciado, usuarios creados y **15 de 15 comprobaciones correctas** (sección 4.2) |
| Verificación después de reiniciar Windows | **Pendiente:** el equipo no se ha reiniciado desde la instalación (último arranque: 25 de noviembre de 2026). Hasta hacerla, la infraestructura de esta etapa **no se da por cerrada** |
| Evaluación de BGE-M3 | Hecha: descarga verificada (10 de 10 archivos) y las mismas 60 consultas medidas con BGE-M3, Qwen3 y MiniLM (sección 5). Los resultados son descriptivos y no concluyentes (sección 5.3). Qwen3 sigue como modelo activo provisional y BGE-M3 como alternativa evaluada (secciones 5.4 y 5.5) |

Esta etapa **no** migra colecciones ni datos personales, no elimina Redis, no cambia el modelo semántico, no modifica la colección de ChromaDB ni la llave AES, y no publica nada en GitHub.

## 1. Entorno comprobado antes de instalar

| Comprobación | Resultado |
|---|---|
| Sesión con privilegios de administrador | **No** (`IsInRole(Administrator) = False`): la instalación la ejecuta el usuario |
| Espacio libre en `C:` | 53.8 GB al empezar la etapa |
| Puerto 27018 | Libre |
| Servicios de MongoDB existentes | Ninguno. `C:\Program Files\MongoDB` y `C:\ProgramData\MongoDB-Biblioteca` no existían |
| Puerto 27017 | Ocupado por el contenedor Docker `mongodb`, ajeno al proyecto (`0.0.0.0`, `127.0.0.1`, `::1` y `::`) |
| Visual C++ Redistributable x64 (lo necesita `mongod.exe`) | Instalado: v14.50.35719 |

### 1.1 Estado de referencia de los contenedores

Se registró en `docs/migracion/referencia_entorno_etapa2.json` antes de instalar nada. Es un **archivo local, excluido de Git**, porque describe el estado de los contenedores de este equipo, uno de ellos ajeno al proyecto. Cada equipo debe generar el suyo antes de usar `verificar_mongodb.py --referencia`.

| Contenedor | Estado | Iniciado (UTC) | Terminado (UTC) |
|---|---|---|---|
| `mongodb` (27017) | `running` | 2026-12-07 06:16:07 | — |
| `redis` (6379) | `exited` (código 0) | 2026-12-07 06:16:11 | 2026-12-07 06:34:49 |

**Hallazgo sobre Redis:** el contenedor `redis` se detuvo a las 06:34:49 UTC (00:34:49 hora local), después del respaldo de la etapa 1 y **sin intervención de esta sesión**. La detención fue limpia (código 0) y Redis reescribió su `dump.rdb` al apagarse, por eso su huella cambió respecto al respaldo (`a7f43af0…` en el respaldo y `b0dab43d…` ahora).

Para confirmar que el contenido no cambió, se cargó una copia de ese `dump.rdb` en un contenedor temporal aparte:
- nombre `redis-verificacion-etapa2`;
- la misma imagen, en `127.0.0.1:6390`;
- sin persistencia y eliminado al terminar.

Resultado: **419 de 419 llaves idénticas** a la exportación del respaldo. El contenedor `redis` original no se inició, no se modificó y sigue detenido.

## 2. Instalación de MongoDB

### 2.1 Versiones y verificación

| Componente | Archivo | Bytes | SHA-256 (coincide con la publicada) |
|---|---|---|---|
| MongoDB Community Server 9.0.8 (`gitVersion 115a0fe2…`) | `mongodb-windows-x86_64-9.0.8.zip` | 992,283,654 | `ee18c81847efebd869564e8ec42ca37b0cac7fe353c321969c5db16c3b7e4e8e` |
| mongosh 2.14.3 (19 de noviembre de 2026) | `mongosh-2.14.3-win32-x64.zip` | 63,471,516 | `f45e7dd80269c436300e6c8501c13a3f482d8dca47dc2c363c083c939120bcf0` |

Fuentes:
- servidor: `https://fastdl.mongodb.org/windows/…`, con la huella del catálogo oficial `full.json`;
- mongosh: la publicación v2.14.3 de `github.com/mongodb-js/mongosh`.

`mongod.exe --version` se ejecutó desde una copia temporal y respondió `db version v9.0.8`.

**Por qué el ZIP y no el instalador MSI:** el MSI registra por defecto un servicio `MongoDB` en el puerto 27017, que choca con el contenedor existente. Con el ZIP se controlan el nombre del servicio, el puerto y las rutas, y no se toca nada más.

Esta sección **sustituye la guía provisional de la sección 7.1 de la etapa 1**, que proponía el MSI, el puerto 27017 o 27018 sin decidir y un replica set sin autenticación.

### 2.2 Archivos de instalación del equipo de desarrollo (locales, no distribuidos)

Están en la carpeta local de instalación de MongoDB, **fuera del repositorio y no disponibles para otros colaboradores**. Las huellas identifican exactamente lo que se ejecutó en este equipo. En otro equipo, la sección 2.6 describe los pasos equivalentes.

| Archivo | SHA-256 | Uso |
|---|---|---|
| `instalar_mongodb_biblioteca.ps1` | `e190a70c97374c6b6a48b83080f780bf6972f9d0d2d31549f4ec87dc6010659b` | Instala y registra el servicio (requiere administrador) |
| `desinstalar_mongodb_biblioteca.ps1` | `2b4af67b356f268a8e2ea0dfe0617f5ec3188e6d68bcbd73070a64c4baecc1f4` | Lo deshace por completo; pide escribir `BORRAR` |
| `mongod.cfg` | `a81093254a2eab7f0a9088b5c2200470e8d06add07c0da1b865f6e362bfe3841` | Plantilla de configuración. Su contenido completo está en 2.3 |
| Los dos ZIP de 2.1 | Ver 2.1 | Binarios oficiales verificados |

El script de instalación:
- **Se detiene sin cambiar nada** si ya existe el servicio, alguna carpeta destino o algo escuchando en 27018.
- Vuelve a comprobar las huellas SHA-256 antes de extraer.
- Omite los símbolos de depuración `mongod.pdb` y `mongos.pdb` (2.3 GB) y `vc_redist.x64.exe`, porque el runtime ya está instalado.
- No modifica el `PATH` ni el firewall.

La extracción se probó sin privilegios en una carpeta temporal y produjo `mongod` 9.0.8 y `mongosh` 2.14.3 funcionando. Después se borró. Los dos scripts están en UTF-8 con BOM, para que Windows PowerShell 5.1 lea bien los acentos, y su sintaxis se validó con el analizador de PowerShell (0 errores).

### 2.3 Configuración (`C:\ProgramData\MongoDB-Biblioteca\mongod.cfg`)

```yaml
systemLog:
  destination: file
  path: C:\ProgramData\MongoDB-Biblioteca\log\mongod.log
  logAppend: true
storage:
  dbPath: C:\ProgramData\MongoDB-Biblioteca\data
net:
  bindIp: 127.0.0.1
  port: 27018
replication:
  replSetName: rs0
security:
  authorization: enabled
  keyFile: C:\ProgramData\MongoDB-Biblioteca\keyfile
```

| Opción | Motivo |
|---|---|
| `port: 27018` | El 27017 pertenece al contenedor `mongodb`, que no se toca (D15) |
| `bindIp: 127.0.0.1` | Solo accesible desde este equipo. Ni IPv6 ni otras interfaces |
| `replSetName: rs0` | Las transacciones de PyMongo exigen un *replica set*, aunque sea de un nodo |
| `authorization: enabled` | Lo prevé el plan (sección de seguridad): usuario propio de la aplicación con `readWrite` y sin acceso anónimo a los datos |
| `keyFile` | MongoDB lo exige al combinar autenticación y *replica set*. El instalador lo genera con 756 bytes aleatorios (1008 caracteres base64); no está en Git ni en los respaldos |

Datos, registro y configuración propios en `C:\ProgramData\MongoDB-Biblioteca\`, independientes de cualquier otra instalación.

**Copia del archivo original:** no había un `mongod.cfg` previo, porque no existía ninguna instalación nativa de MongoDB. El script se niega a continuar si la carpeta ya existe, así que nunca sobrescribe una configuración. La plantilla original se conserva en la carpeta local de instalación, con su huella (2.2); su contenido es el de esta sección.

### 2.4 Servicio de Windows

| Propiedad | Valor |
|---|---|
| Nombre | `MongoDB-Biblioteca` |
| Nombre visible | MongoDB - Administrador de Prestamos de Libros (27018) |
| Comando | `"C:\Program Files\MongoDB\Server\9.0\bin\mongod.exe" --config "C:\ProgramData\MongoDB-Biblioteca\mongod.cfg" --service` |
| Cuenta | `NT AUTHORITY\NETWORK SERVICE` (sin privilegios de administrador). El script comprueba la cuenta antes de iniciar el servicio |
| Inicio | Automático |
| Permisos de `C:\ProgramData\MongoDB-Biblioteca` | Sin herencia. SYSTEM y Administradores con control total. NETWORK SERVICE puede modificar, y solo leer el `keyfile` |

### 2.5 Pasos ejecutados en el equipo de desarrollo

1. **PowerShell como administrador:** el script local de instalación (2.2). No está en el repositorio; en otro equipo se sustituye por los pasos de 2.6.
2. **Sin administrador** (replica set y usuarios):
   ```powershell
   python migracion\inicializar_mongodb.py
   ```
3. **Sin administrador** (verificación):
   ```powershell
   python migracion\verificar_mongodb.py --referencia docs\migracion\referencia_entorno_etapa2.json --salida docs\migracion\verificacion_etapa2.json
   ```
   `--referencia` y `--salida` apuntan a archivos locales de este equipo, excluidos de Git (1.1 y 4.2). En otro equipo se omite `--referencia`. Así no se comprueba nada ajeno al proyecto (el puerto 27017, los contenedores ni Redis) y quedan 11 comprobaciones en lugar de 15.

### 2.6 Reproducir la instalación en otro equipo

Pasos equivalentes al script local, para Windows x64. Requisitos: Visual C++ Redistributable x64 instalado, el puerto 27018 libre y que no existan el servicio `MongoDB-Biblioteca` ni las carpetas de destino. No se usa el instalador MSI (2.1). **No se copia nada de otro equipo:** ni datos, ni `keyfile`, ni `secrets/`.

1. **Descarga y huellas.** Descargar los dos ZIP de 2.1 de sus fuentes oficiales y comprobar que la SHA-256 coincide exactamente con la de la tabla. Si no coincide, no continuar.
   ```powershell
   Get-FileHash -Algorithm SHA256 .\mongodb-windows-x86_64-9.0.8.zip, .\mongosh-2.14.3-win32-x64.zip
   ```
2. **Binarios.** Extraer cada ZIP y copiar el contenido de su carpeta raíz, la que contiene `bin\`:
   - el del servidor en `C:\Program Files\MongoDB\Server\9.0`;
   - el de mongosh en `C:\Program Files\MongoDB\mongosh-2.14.3`.

   Los símbolos de depuración `*.pdb` no hacen falta.
3. **Desde aquí, en PowerShell como administrador.** Crear las carpetas de datos y registro, y guardar como `mongod.cfg` el contenido de 2.3:
   ```powershell
   $Dir = "C:\ProgramData\MongoDB-Biblioteca"
   New-Item -ItemType Directory -Path "$Dir\data", "$Dir\log"
   # Guardar en "$Dir\mongod.cfg" el YAML de la sección 2.3
   ```
4. **`keyFile` propio de ese equipo.** Se genera con 756 bytes aleatorios. No se copia de otro equipo, no se versiona y no se imprime:
   ```powershell
   $bytes = New-Object byte[] 756
   [Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
   [IO.File]::WriteAllText("$Dir\keyfile", [Convert]::ToBase64String($bytes))
   ```
5. **Permisos.** Se asignan por SID para que funcionen en cualquier idioma de Windows: SYSTEM y Administradores con control total, NETWORK SERVICE con modificación, y el `keyfile` en solo lectura:
   ```powershell
   icacls $Dir /inheritance:r /grant:r "*S-1-5-18:(OI)(CI)F" "*S-1-5-32-544:(OI)(CI)F" "*S-1-5-20:(OI)(CI)M"
   icacls "$Dir\keyfile" /inheritance:r /grant:r "*S-1-5-18:R" "*S-1-5-32-544:F" "*S-1-5-20:R"
   ```
6. **Servicio.** Registrarlo con la cuenta NETWORK SERVICE, comprobar la cuenta e iniciarlo:
   ```powershell
   $cuenta = New-Object System.Management.Automation.PSCredential("NT AUTHORITY\NETWORK SERVICE", (New-Object System.Security.SecureString))
   New-Service -Name MongoDB-Biblioteca -Credential $cuenta -StartupType Automatic `
       -DisplayName "MongoDB - Administrador de Prestamos de Libros (27018)" `
       -BinaryPathName '"C:\Program Files\MongoDB\Server\9.0\bin\mongod.exe" --config "C:\ProgramData\MongoDB-Biblioteca\mongod.cfg" --service'
   (Get-CimInstance Win32_Service -Filter "Name='MongoDB-Biblioteca'").StartName   # debe ser NT AUTHORITY\NETWORK SERVICE
   Start-Service MongoDB-Biblioteca
   ```
7. **Sin administrador:** los pasos 2 y 3 de 2.5, sin `--referencia`. `inicializar_mongodb.py` genera contraseñas nuevas y propias de ese equipo en `secrets/mongodb_biblioteca.json`.

**Para deshacerlo:** `Stop-Service MongoDB-Biblioteca`, `sc.exe delete MongoDB-Biblioteca` y borrar las carpetas de los pasos 2 y 3. Borrar `C:\ProgramData\MongoDB-Biblioteca` elimina los datos de MongoDB de ese equipo.

## 3. Replica set y usuarios (`migracion/inicializar_mongodb.py`)

- Inicia `rs0` con un único miembro, `127.0.0.1:27018`, y espera a que el nodo sea PRIMARY.
- Crea dos usuarios aprovechando la *excepción de localhost*, que solo permite crear el primero:
  - **`admin_biblioteca`**, con el rol `root`, para administración y diagnóstico;
  - **`app_biblioteca`**, con `readWrite` solo en `biblioteca` y en `biblioteca_verificacion`. Esta segunda es la base desechable de las verificaciones y de las futuras pruebas de integración.
- Las contraseñas son aleatorias (`secrets.token_urlsafe(32)`) y se guardan en `secrets/mongodb_biblioteca.json`. Esa carpeta está excluida de Git y el script nunca las imprime.
- El archivo se escribe *antes* de crear los usuarios, para no perder una contraseña si algo falla.
- Si el archivo ya existe, el script no cambia nada.
- La aplicación todavía no usa estas credenciales. `MONGODB_URI` y el resto de la configuración llegan en la etapa 3.

## 4. Verificación (`migracion/verificar_mongodb.py`)

Trabaja solo en la base desechable `biblioteca_verificacion` y la elimina al terminar. Comprobaciones:

| Prueba | Qué demuestra |
|---|---|
| `servicio_windows` | Servicio en ejecución, inicio automático, cuenta NETWORK SERVICE y comando con `--service` |
| `escucha_27018_solo_localhost` | El puerto escucha únicamente en `127.0.0.1` |
| `puerto_27017_sigue_ocupado_por_el_contenedor` | El 27017 sigue siendo del contenedor (solo con `--referencia`) |
| `exige_autenticacion` | Una conexión anónima puede hacer `ping`, pero no leer datos (código 13, `Unauthorized`) |
| `replica_set` | `rs0` con un miembro en estado PRIMARY y versión del servidor |
| `pymongo_conecta_como_app` | PyMongo se conecta con el usuario de la aplicación y descubre el primario |
| `transaccion_confirmada` | Préstamo insertado y libro actualizado en la misma transacción (`with_transaction`) |
| `aislamiento_antes_del_commit` | Lo escrito dentro de la transacción no se ve fuera hasta el `commit` |
| `transaccion_abortada_sin_cambios` | `abort_transaction()` deshace todas las escrituras |
| `transaccion_con_error_sin_cambios_parciales` | Un error a mitad (folio duplicado, `DuplicateKeyError`) revierte también la escritura anterior |
| `base_de_prueba_eliminada` | No quedan restos de la verificación |
| `mongosh` | mongosh responde y hace `ping` al puerto |
| `contenedor_mongodb_sin_cambios`, `contenedor_redis_sin_cambios` | Mismo estado, inicio, fin y reinicios que en la referencia (solo con `--referencia`) |
| `redis_dump_sin_cambios` | El `dump.rdb` del contenedor `redis`, copiado con `docker cp`, sigue con la huella `b0dab43d…` (solo con `--referencia`) |

Las cuatro comprobaciones marcadas con `--referencia` describen el entorno de este equipo. Sin ese argumento no se ejecutan, y el resultado esperado es de 11 de 11.

### 4.1 Ensayo previo en una instancia temporal (puerto 27099)

Antes de pedir la instalación se ensayaron los dos scripts contra un `mongod` 9.0.8 temporal. Era la misma configuración, con autenticación, `keyFile` y `rs0`, ejecutado sin servicio ni privilegios en una carpeta temporal y en `127.0.0.1:27099`. El resultado está en `docs/migracion/ensayo_mongodb_puerto_27099.json`, un archivo local excluido de Git:

- **9 de 9 comprobaciones funcionales correctas:** autenticación obligatoria, replica set, conexión de PyMongo, transacción confirmada, aislamiento, abortada sin cambios, error sin cambios parciales y limpieza.
- Las otras 3 fallaron como se esperaba: el servicio, el puerto 27018 y mongosh todavía no existen.
- Una segunda ejecución de `inicializar_mongodb.py` se negó a sobrescribir las credenciales.
- La instancia se apagó con `shutdown` y su carpeta se borró. El puerto 27099 quedó libre y los contenedores no cambiaron.

### 4.2 Resultado sobre el servicio real

**Instalación** (salida del script ejecutado por el usuario como administrador):
- comprobaciones previas superadas;
- las dos huellas SHA-256 correctas;
- `db version v9.0.8` y `mongosh 2.14.3`;
- permisos aplicados (NETWORK SERVICE `M`, Administradores y SYSTEM `F`);
- servicio `Running`, `Auto`, `NT AUTHORITY\NETWORK SERVICE`, escuchando en `127.0.0.1:27018`.

**Inicialización** (`inicializar_mongodb.py`, sin administrador): `rs0` iniciado con `127.0.0.1:27018` como PRIMARY. Se crearon `admin_biblioteca` (`root@admin`) y `app_biblioteca` (`readWrite@biblioteca` y `readWrite@biblioteca_verificacion`). Las credenciales están en `secrets/mongodb_biblioteca.json`: `git check-ignore` confirma que lo cubre la regla `secrets/`.

**Verificación:** **15 de 15 correctas**. El informe completo está en `docs/migracion/verificacion_etapa2.json`, un archivo local excluido de Git porque incluye el estado de los contenedores de este equipo. Se vuelve a generar con `verificar_mongodb.py --salida`.

| Grupo | Resultado |
|---|---|
| Servicio | `Running`, inicio `Auto`, cuenta `NT AUTHORITY\NETWORK SERVICE` y comando con `--config` y `--service` |
| Red | 27018 solo en `127.0.0.1`. El 27017 sigue siendo del contenedor (`0.0.0.0`, `127.0.0.1`, `::1` y `::`) |
| Seguridad | La conexión anónima puede hacer `ping`, pero no leer (código 13, `Unauthorized`). Opciones efectivas `authorization` y `keyFile` |
| Replica set | `rs0` con un miembro, `127.0.0.1:27018`, en estado PRIMARY y salud 1. MongoDB 9.0.8 con WiredTiger. 0 avisos de arranque (`getLog startupWarnings`) |
| PyMongo 4.20.2 | Se conecta como `app_biblioteca` y descubre el primario |
| Transacciones reales | Confirmada (préstamo y libro juntos). Invisible fuera antes del `commit`. Abortada a mano sin cambios. Error a mitad (`DuplicateKeyError` 11000) sin cambios parciales |
| Limpieza | Solo quedan `admin`, `config` y `local` |
| mongosh | 2.14.3, `ping` = 1 |
| Contenedor `mongodb` (27017) | Mismo estado, misma hora de inicio y 0 reinicios que en la referencia |
| Contenedor `redis` | Sigue detenido igual que en la referencia. Su `dump.rdb` mantiene la huella `b0dab43d…` |

**Ajustes del verificador:**
- Windows está en español y `sc.exe` traduce los nombres de sus campos (`NOMBRE_INICIO_SERVICIO`, etc.). La comprobación del servicio ahora usa `Get-CimInstance Win32_Service`, que no depende del idioma.
- La comprobación del puerto 27017 se ejecutaba siempre, así que en un equipo sin ese contenedor el verificador habría fallado aunque la instalación fuera correcta. Ahora solo se ejecuta con `--referencia`, como las de los contenedores.

Queda sin probar el reinicio del equipo. El servicio tiene inicio automático, pero no se ha comprobado que el *replica set* vuelva como PRIMARY después de reiniciar. Basta con volver a ejecutar `verificar_mongodb.py` tras el próximo reinicio.

## 5. Evaluación de BGE-M3

### 5.1 Modelo y descarga

| Dato | Valor |
|---|---|
| Repositorio | `BAAI/bge-m3`, licencia MIT |
| Revisión fijada | `5617a9f61b028005a4858fdac845db406aefb181` |
| Dimensión y contexto | 1024 dimensiones y 8192 tokens |
| Ubicación | Carpeta local de evaluación de modelos (no distribuida), con su propia caché de Hugging Face, separada de la de Qwen3 y del repositorio |
| Archivos | Los 10 de sentence-transformers, incluido `pytorch_model.bin` (2.27 GB, el único formato de pesos de esta revisión) |
| Verificación | **10 de 10 archivos verificados por contenido** (informe local `verificacion_descarga.json`, no distribuido). Los 3 archivos LFS (`pytorch_model.bin`, de 2,271,145,830 bytes, `tokenizer.json` y `sentencepiece.bpe.model`) por SHA-256 frente al publicado en LFS; los otros 7 por el SHA-1 *git blob* frente al `blob_id` publicado |

**Reproducir la descarga en otro equipo.** Hay que usar una carpeta **fuera del repositorio**; aun así, `.gitignore` excluye `*.bin` y `huggingface/`. Se descarga la revisión fijada solo con esos 10 archivos:

```python
from huggingface_hub import snapshot_download
ruta = snapshot_download(
    "BAAI/bge-m3", revision="5617a9f61b028005a4858fdac845db406aefb181",
    cache_dir=r"<carpeta fuera del repositorio>\hf_cache",
    allow_patterns=["config.json", "modules.json", "sentence_bert_config.json",
                    "config_sentence_transformers.json", "1_Pooling/config.json", "tokenizer.json",
                    "tokenizer_config.json", "sentencepiece.bpe.model", "special_tokens_map.json",
                    "pytorch_model.bin"])
print(ruta)  # carpeta de la instantánea: se pasa como --ruta-bge (5.2)
```

Después se compara la SHA-256 de los archivos LFS con la publicada para esa revisión, que da `HfApi().model_info("BAAI/bge-m3", revision=..., files_metadata=True)`. Si la descarga se queda detenida, se repite con `HF_HUB_DISABLE_XET=1`; ver la incidencia más abajo.

`pytorch_model.bin` es un archivo *pickle*:
- Solo lo carga el script de evaluación aislado, sin conexión (`HF_HUB_OFFLINE=1`) y con `local_files_only=True`.
- transformers 5.20.2 lo abre con `torch.load(weights_only=True)`, su valor por defecto. Con torch 2.14.1 se cumple el mínimo de seguridad de 2.6 (CVE-2025-32434).
- El gestor de modelos de producción no se modificó: sigue excluyendo `*.bin` en `PATRONES_EXCLUIDOS`.

**Incidencia:** la primera descarga, por el protocolo `xet` de Hugging Face, se quedó detenida en 319 MB durante unos 6 minutos. Se detuvo y se repitió por HTTP (`HF_HUB_DISABLE_XET=1`) en la misma carpeta aislada; terminó en unos 11 minutos. El archivo parcial del primer intento se eliminó.

### 5.2 Método (`migracion/evaluar_bge_m3.py`)

- **Aislamiento:**
  - cada modelo se mide en un proceso propio, con índices en una ChromaDB en memoria (`EphemeralClient`) que se descartan al terminar;
  - Qwen3 y MiniLM se leen de la caché existente en modo solo lectura;
  - no se toca la ChromaDB de la aplicación.
- **Prueba estándar:** los 200 libros del catálogo y las 60 consultas etiquetadas de `evaluar_busqueda.py`. Hit@1/3/5/10, recall@k, MRR, similitud del acierto, margen y resultados por categoría.
- **Prueba de sinopsis largas:**
  - cada documento es el mismo párrafo neutro de catalogación (unos 250 a 270 tokens) seguido de la sinopsis;
  - lo que distingue a cada libro queda después del token 128;
  - MiniLM, con un límite de 128 tokens, sirve de control: si la prueba está bien construida, debe fallar.
- **Cambio respecto a lo previsto en la etapa 1 (7.2):** allí se planeaban sinopsis nuevas de 300 a 600 tokens. Se prefirió anteponer un párrafo fijo a las sinopsis reales por dos razones:
  - las consultas y las etiquetas siguen siendo válidas sin reescribir nada;
  - la única variable que cambia es la posición del contenido útil.

  Con el tokenizador de Qwen3, los documentos quedan entre 306 y 416 tokens.
- **Latencia por consulta** (media y p95 de 180 consultas), VRAM tras cargar y pico, y RAM del proceso.
- GPU `cuda:0`. Qwen3 y BGE-M3 en float16; MiniLM en float32.

**Comandos.** Qwen3 y MiniLM se leen de la caché de modelos de la aplicación, sin conexión, así que tienen que estar descargados antes con su gestor de modelos. BGE-M3 se lee de la carpeta descargada en 5.1:

```powershell
python migracion\evaluar_bge_m3.py --modelo qwen3 --salida docs\migracion\evaluacion\resultados_qwen3.json
python migracion\evaluar_bge_m3.py --modelo bge-m3 --ruta-bge "<carpeta de la instantánea>" --salida docs\migracion\evaluacion\resultados_bge-m3.json
python migracion\evaluar_bge_m3.py --modelo minilm --solo-largas --salida docs\migracion\evaluacion\resultados_minilm.json
python migracion\evaluar_bge_m3.py --modelo qwen3 --dispositivo cpu --solo-latencia --salida docs\migracion\evaluacion\latencia_cpu_qwen3.json
python migracion\evaluar_bge_m3.py --modelo bge-m3 --ruta-bge "<carpeta de la instantánea>" --dispositivo cpu --solo-latencia --salida docs\migracion\evaluacion\latencia_cpu_bge-m3.json
```

Las latencias y la memoria dependen del equipo (GPU, CPU y versiones de las bibliotecas); en otro equipo no se esperan las mismas cifras.

### 5.3 Resultados

Archivos: `docs/migracion/evaluacion/resultados_{qwen3,bge-m3,minilm}.json`, `latencia_cpu_{qwen3,bge-m3}.json` y `comparacion_espanol_mcnemar.json`.

Todas las cifras describen **este conjunto de prueba**: 200 libros y 60 consultas redactadas por el equipo. No estiman cómo funcionarían los modelos con búsquedas reales. Tabla general con las 60 consultas (56 en español y 4 en inglés):

| Métrica | Qwen3-Embedding-0.6B (actual) | BGE-M3 | MiniLM (control) |
|---|---|---|---|
| Límite usado / dimensión | 512 tokens / 1024 | **8192 tokens** / 1024 | 128 tokens / 384 |
| Límite del modelo (posiciones) | 32768 | 8194 | 512 |
| Tokens por sinopsis (mín. / mediana / máx.) | 37 / 77 / 147 (3 superan 128) | 44 / 68 / 136 (1 supera 128) | 44 / 68 / 136 (mismo tokenizador XLM-R que BGE-M3) |
| Tokens del documento largo | 306–416 | 284–376 | 284–376 (trunca a 128) |
| **Estándar** Hit@1 / Hit@3 / Hit@5 / MRR | 0.900 / 1.000 / 1.000 / 0.944 | **0.950** / 0.983 / 1.000 / **0.971** | no se midió |
| Estándar: similitud del acierto / margen medio | 0.612 / 0.140 | 0.640 / 0.122 | — |
| **Sinopsis largas** Hit@1 / Hit@3 / Hit@10 / MRR | 0.733 / **0.933** / **0.983** / **0.833** | **0.750** / 0.867 / 0.917 / 0.810 | 0.000 / 0.000 / 0.033 / 0.004 |
| Sinopsis largas: consultas fuera del top 10 | 1 | 5 | 58 |
| Indexado de 200 libros, estándar / largas | 1.6 / 6.0 s | 0.9 / 2.3 s | — / 0.6 s |
| Latencia por consulta en GPU, media / p95 | 43.6 / 55.1 ms | **22.6 / 25.5 ms** | 10.4 / 11.7 ms |
| Latencia por consulta en CPU, media / p95 | 112.1 / 126.4 ms (bfloat16, como lo carga la aplicación) | 122.4 / 139.6 ms (float32) | — |
| VRAM tras cargar / pico | 1.12 / 2.88 GB | 1.07 / **1.32 GB** | 0.45 / 0.51 GB |
| RAM del proceso | 2.31 GB | 2.93 GB | 1.59 GB |
| Carga del modelo | 28.8 s | 15.6 s | 16.6 s |

#### Comparación en español y prueba de McNemar (`comparacion_espanol_mcnemar.json`)

| Prueba (56 consultas en español) | Qwen3 Hit@1 / MRR | BGE-M3 Hit@1 / MRR | Aciertan los dos / fallan los dos | Solo acierta BGE-M3 / solo acierta Qwen3 | p exacto, dos colas |
|---|---|---|---|---|---|
| Estándar | 0.893 / 0.940 | 0.946 / 0.969 | 49 / 2 | 4 / 1 | 0.375 |
| Sinopsis largas | 0.732 / 0.835 | 0.750 / 0.815 | 33 / 6 | 9 / 8 | 1.000 |

**Cómo se obtuvo.**
```powershell
python migracion\evaluar_bge_m3.py --comparar docs\migracion\evaluacion\resultados_qwen3.json docs\migracion\evaluacion\resultados_bge-m3.json --salida docs\migracion\evaluacion\comparacion_espanol_mcnemar.json
```
- No vuelve a ejecutar los modelos. Lee los dos archivos de resultados y las categorías de `datos/consultas_evaluacion.json`.
- Reconstruye la posición del libro esperado en cada consulta a partir de la lista `fallos` de cada archivo. Las consultas que no aparecen ahí acertaron en primera posición; `posicion: null` significa fuera del top 10.
- Antes de comparar, comprueba que esa reconstrucción da exactamente el Hit@1 y el MRR guardados para las 60 consultas. Si no coincidieran, se detiene.
- **Corrección respecto a la primera versión del archivo.** La primera versión salió de un cálculo puntual, sin script versionado. Calculaba Hit@1 y MRR en español, pero contaba los pares discordantes y las consultas fuera del top 10 sobre las 60 consultas.
  - En la prueba estándar no cambia nada, porque los dos modelos aciertan las 4 consultas en inglés.
  - En sinopsis largas, los pares discordantes pasaban de 9 / 8 a 10 / 9 (q19 y q18 están en inglés) y las consultas de BGE-M3 fuera del top 10, de 4 a 5. El valor p seguía siendo 1.0.
  - La versión actual usa solo las 56 consultas en español en todos los cálculos.

**Qué datos se comparan.**
- Las mismas 56 consultas en español: las 60 de `datos/consultas_evaluacion.json` menos las 4 de la categoría «inglés» (q16 a q19).
- Las resuelven los dos modelos sobre los mismos 200 libros.
- Para cada consulta y cada modelo se anota un dato binario: si el libro esperado quedó en primera posición (Hit@1).
- Cada par es la misma consulta resuelta por los dos modelos.

**Por qué McNemar.**
- Las observaciones están emparejadas, porque los dos modelos responden a las mismas consultas. Una prueba para proporciones independientes, como la ji cuadrada de dos muestras, ignoraría ese emparejamiento.
- McNemar solo usa los pares discordantes, en los que un modelo acierta y el otro no. Las consultas que aciertan o fallan los dos no dicen cuál es mejor.
- Se usa la versión exacta (binomial) porque hay muy pocos pares discordantes, 5 y 17. Con menos de unos 25, la aproximación ji cuadrada no es fiable.

**Qué representa el valor p.**
- La hipótesis nula es que, en una consulta en la que los modelos discrepan, cada uno tiene la misma probabilidad (1/2) de ser el que acierta.
- El valor p es la probabilidad, si esa hipótesis fuera cierta, de obtener un reparto de los pares discordantes al menos tan desequilibrado como el observado, en cualquier dirección.
  - **Estándar, p = 0.375:** con 5 pares, un reparto de 4 a 1 o más extremo aparece por azar en 12 de los 32 repartos posibles.
  - **Sinopsis largas, p = 1.0:** con 17 pares, 9 a 8 es el reparto más equilibrado posible.
- Un p alto **no** demuestra que los modelos sean equivalentes. Solo indica que con estos datos la diferencia no se distingue del azar.
- El valor p tampoco es la probabilidad de que la hipótesis nula sea cierta.

**Limitaciones de usar solo 60 consultas (56 en español).**
- **Potencia muy baja.** Con 5 pares discordantes, el p más bajo posible es 0.0625, que corresponde a un 5 a 0. **Ningún resultado de la prueba estándar podía llegar a 0.05.** Solo se detectarían diferencias muy grandes.
- **Muestra no aleatoria.** Las consultas las redactó el equipo conociendo el catálogo, y cada una tiene una sola respuesta esperada. Los resultados no se generalizan a otros catálogos ni a búsquedas de usuarios reales.
- **Prueba sintética.** En la de sinopsis largas, todos los documentos llevan antepuesto el mismo párrafo.
- **Solo compara Hit@1.** Las diferencias de MRR, Hit@10 o consultas fuera del top 10 no tienen prueba estadística y se informan solo como descripción.
- **Comparaciones múltiples.** Hay dos pruebas (estándar y sinopsis largas) y varias métricas, sin corrección.
- **Una sola ejecución por modelo.** La inferencia en float16 puede variar ligeramente con otra GPU o con otras versiones de las bibliotecas, y alterar el orden de libros con similitudes casi iguales.

**Conclusión de la comparación: los resultados son descriptivos y no concluyentes.** Ninguna diferencia de Hit@1 entre Qwen3 y BGE-M3 se distingue estadísticamente del azar con este conjunto. Para concluir algo firme haría falta un conjunto de consultas más grande, redactado por personas que no conozcan el catálogo.

**Lectura de los resultados (descriptiva, sin decidir):**

1. **Prueba estándar:** en esta muestra, BGE-M3 obtiene Hit@1 y MRR más altos en español.
   - La diferencia es de 3 consultas netas: solo BGE-M3 acierta q01, q22, q37 y q56, y solo Qwen3 acierta q27.
   - No se distingue del azar (p = 0.375, y con 5 pares ningún resultado habría llegado a 0.05).
   - Las dos fallan q05 (esperado: *El extraño caso del doctor Jekyll y el señor Hyde*; las dos ponen primero *Frankenstein*) y q35 (esperado: *Pedro Páramo*).
2. **Sinopsis largas:**
   - empate en la primera posición (9 frente a 8 consultas en español, p = 1.0);
   - en profundidad, Qwen3 queda por delante en esta muestra: Hit@10 de 0.983 frente a 0.917 con las 60 consultas, 1 frente a 4 consultas en español fuera del top 10 y MRR en español de 0.835 frente a 0.815. Son diferencias descriptivas, sin prueba estadística;
   - lo más débil de BGE-M3 es la categoría conceptual: 5 de 10 en primera posición, frente a 8 de 10 de Qwen3. Son solo 10 consultas.
3. **Longitud:**
   - ninguno de los dos recorta los documentos de la prueba, que llegan a 416 tokens;
   - BGE-M3 trabaja hasta 8192 tokens sin cambios;
   - Qwen3 está configurado a 512 en la aplicación. Admitiría más subiendo `max_seq_length`, pero eso no se ha medido.
4. **Recursos:**
   - BGE-M3 es casi dos veces más rápido por consulta en GPU, usa menos de la mitad de VRAM pico y carga en la mitad de tiempo;
   - usa 0.6 GB más de RAM. Probablemente se debe a que el `.bin` se lee completo en memoria antes de pasar a la GPU, aunque no se midió por separado;
   - los dos caben de sobra en una GPU de 8 GB.
5. **Costo de cambiar:**
   - habría que reindexar toda la colección de ChromaDB (vectores incompatibles, aunque los dos tengan 1024 dimensiones);
   - BGE-M3 solo publica pesos en `.bin` (*pickle*), así que habría que adaptar `gestor_modelos.PATRONES_EXCLUIDOS` o convertir los pesos a `safetensors` en una carpeta propia.

Respecto al criterio escrito en la etapa 1 (sección 7.2):
- En valores puntuales, BGE-M3 **cumple** en Hit@1 y MRR de la prueba estándar en español, en no recortar y en consumo.
- **No mejora** el MRR ni la recuperación en profundidad de la prueba de sinopsis largas.
- La ventaja en Hit@1 no es estadísticamente distinguible del azar con esta muestra. El criterio se evalúa, por tanto, solo de forma descriptiva: estos datos no demuestran que ninguno de los dos modelos sea mejor.

### 5.4 Decisión técnica: se conserva Qwen3 (7 de diciembre de 2026)

**Decisión del equipo:** Qwen3-Embedding-0.6B sigue como modelo activo, sin ningún cambio. La evaluación de BGE-M3 se conserva como evidencia comparativa, descriptiva y no concluyente (5.3). BGE-M3 se queda en la carpeta local de evaluación de modelos (no distribuida), fuera del gestor de modelos de producción.

**Configuración que se conserva** (`modelos.py`, sin modificar):

| Parámetro | Valor |
|---|---|
| Modelo | `Qwen/Qwen3-Embedding-0.6B`, licencia Apache-2.0 |
| Revisión | `97b0c614be4d77ee51c0cef4e5f07c00f9eb65b3` |
| Pesos | `model.safetensors`, tal como se publican, guardados en bfloat16 según su `config.json`. No se reconvierten |
| Precisión al cargar | float16 en GPU (`media_precision`: `model_kwargs={"dtype": torch.float16}`). En CPU, sin conversión |
| Dimensión | 1024 |
| Tokenización | El tokenizador del modelo, con `max_seq_length = 512` y la instrucción en las consultas (`Instruct: …\nQuery:`) |
| Colección de ChromaDB | `libros_qwen3_embedding_0_6b`, 200 vectores de 1024 dimensiones. **No se reconstruye** |

**Precisión numérica, no cuantización.** El proyecto **no** usa cuantización entera (int8 o int4). Lo que hace es cargar los mismos pesos en media precisión de coma flotante (float16) para ocupar la mitad de memoria en la GPU.
- Es el **mismo modelo y la misma arquitectura**: Qwen3, 28 capas, 1024 dimensiones.
- No debe presentarse como un modelo distinto ni como una variante cuantizada.

**Verificación de que no hace falta reconstruir ChromaDB.** Se hizo sobre una copia de `chroma_db/`, que después se borró; el original sigue idéntico al respaldo. Se recalcularon los 200 vectores con el cargador de producción en `cuda:0 · float16` y `max_seq_length = 512`:
- **Coseno entre el vector guardado y el recalculado:** mínimo 0.99953 y media 1.00011. Los vectores actuales salen exactamente de este modelo y esta configuración. Las diferencias son el redondeo de float16.
- **Sinopsis de más de 128 tokens:** hay 3. El vector guardado coincide con el del texto **completo**, no con el del texto recortado a 128 tokens. Por tanto, los tokens posteriores al 128 sí se procesaron.

  | Libro | Tokens | Coseno con el texto completo | Coseno con el texto recortado a 128 |
  |---|---|---|---|
  | libro01 | 132 | 1.00036 | 0.99606 |
  | libro02 | 130 | 1.00022 | 0.99365 |
  | libro10 | 147 | 1.00050 | 0.98210 |

  Las tres coincidencias con el texto recortado quedan por debajo del ruido de redondeo (mínimo 0.99953). Ninguna sinopsis supera los 512 tokens, por lo que ninguna se recorta.

**Observación, sin cambios:** la documentación (`docs/ARQUITECTURA.md`, `docs/MODELO_SEMANTICO.md`, `docs/GUIA_TECNICA_COLABORADORES.md`) dice que en CPU se usa float32. Con transformers 5.20.2, el modelo se queda en el bfloat16 del checkpoint, como mostró la medición de latencia en CPU. No afecta a los vectores actuales, que se calcularon en GPU. Queda pendiente corregir el texto de la documentación; el código no se modifica.

### 5.5 Pendiente para cerrar la decisión académica

El requisito 1.7 pide probar un modelo **distinto al visto en clase**, y **el proyecto no registra cuál fue** (`docs/REQUISITOS_PROFESOR.md`, punto 4 de la sección 4).

**Contraste con los cuadernos de prácticas del equipo.** Son un recurso local no distribuido y se leyeron sin modificarlos. Lo relevante para esta decisión queda transcrito en la tabla:

| Cuaderno | Modelos que usa | Uso |
|---|---|---|
| `practica.ipynb` (11 de noviembre, 09:34) | `paraphrase-multilingual-MiniLM-L12-v2` como modelo principal (384 dimensiones, 128 tokens) y `paraphrase-multilingual-mpnet-base-v2` como segundo modelo de comparación | Práctica de ChromaDB con `SentenceTransformerEmbeddingFunction` |
| `pruebagpu.ipynb` (11 de noviembre, 10:48) | MiniLM-L12-v2 en GPU, `Qwen/Qwen3-Embedding-4B` (con una opción de 4 bits desactivada por defecto, `USAR_4BIT = False`) y `Qwen/Qwen3-Embedding-0.6B` en float16 | Prueba de rendimiento en GPU. Crea la colección con los mismos metadatos que usa hoy el proyecto (`modelo: Qwen/Qwen3-Embedding-0.6B`, `dimensiones: 1024`) |
| Los otros 5 cuadernos | Ninguno | Carga de datos en Redis y de usuarios |

**Confirmación del equipo (7 de diciembre de 2026):** `pruebagpu.ipynb` fue un **experimento propio del equipo** para probar y comparar modelos de embeddings. No lo dio el profesor ni corresponde a una práctica de clase. Por tanto, aparecer en ese cuaderno no convierte a Qwen3 ni a MiniLM en «modelos vistos en clase».

**Estado:**
- **Qwen3-Embedding-0.6B** sigue como modelo activo **provisional**, con la configuración de la sección 5.4: pesos sin reconvertir, float16 en GPU y 512 tokens. **BGE-M3** se conserva como alternativa evaluada.
- La selección definitiva debe cumplir el requisito 1.7: ser un modelo distinto al usado en clase. Ese modelo sigue **sin identificarse** en el material del profesor.
- El origen de `practica.ipynb` tampoco está confirmado. Si fuera material de clase, MiniLM-L12-v2 sería el modelo de clase, y tanto Qwen3 como BGE-M3 serían distintos de él.
- La cuantización a 4 bits del cuaderno era una opción, desactivada, del modelo **4B**. El proyecto usa el **0.6B en float16**, que es media precisión de los mismos pesos, no un modelo cuantizado ni una arquitectura distinta (sección 5.4).
- No se cambia el modelo activo ni se reconstruye ChromaDB mientras la selección no sea definitiva.

## 6. Cambios de esta etapa

**Fuera del repositorio, solo en el equipo de desarrollo** (no se distribuyen):
- Carpeta local de instalación de MongoDB: descargas verificadas, scripts de instalación y desinstalación y `mongod.cfg`.
- Instalado por el usuario como administrador:
  - el servicio de Windows `MongoDB-Biblioteca`;
  - `C:\Program Files\MongoDB\Server\9.0\` y `C:\Program Files\MongoDB\mongosh-2.14.3\`;
  - `C:\ProgramData\MongoDB-Biblioteca\` (datos, registro, `mongod.cfg` y `keyfile`).
- `secrets/mongodb_biblioteca.json`: credenciales de `admin_biblioteca` y `app_biblioteca`, excluidas de Git.
- Carpeta local de evaluación de modelos: BGE-M3 en su revisión fijada.
- `pymongo 4.20.2`, instalado en el entorno virtual del equipo de desarrollo. Todavía no está en `requirements.txt`; se añade en la etapa 3.

**En el repositorio, versionados:**

| Archivo | Contenido |
|---|---|
| `migracion/evaluar_bge_m3.py` | Evaluación aislada de modelos y comparación en español (`--comparar`) |
| `migracion/inicializar_mongodb.py` | Replica set y usuarios |
| `migracion/verificar_mongodb.py` | Verificación de la instancia y de las transacciones |
| `docs/migracion/ETAPA2_MONGODB.md` | Este informe |
| `docs/migracion/evaluacion/resultados_*.json`, `latencia_cpu_*.json`, `comparacion_espanol_mcnemar.json` | Evidencia de la evaluación de modelos: métricas, latencia en CPU y comparación en español |

**En el repositorio, locales y excluidos de Git** (`.gitignore`). Describen el estado de este equipo, no son reutilizables y el script los vuelve a generar:

| Archivo | Contenido |
|---|---|
| `docs/migracion/referencia_entorno_etapa2.json` | Estado de referencia de los contenedores y huella del `dump.rdb` de Redis |
| `docs/migracion/ensayo_mongodb_puerto_27099.json` | Resultado del ensayo temporal |
| `docs/migracion/verificacion_etapa2.json` | Verificación del servicio real (15 de 15) |

**Sin cambios:** Redis y su contenedor, el contenedor `mongodb` (27017), ChromaDB, el modelo activo, el gestor de modelos, la llave AES, `.env`, la lógica de la aplicación y GitHub.

Comprobado al terminar la evaluación:
- `chroma_db/` es idéntica al respaldo de la etapa 1: 9 de 9 archivos con la misma SHA-256;
- `modelo_activo.txt` no cambió;
- los contenedores tienen el mismo estado y la misma hora de inicio, con 0 reinicios;
- el único archivo versionado modificado es `.gitignore`;
- la suite de pruebas sigue en **166 correctas y 1 omitida**, igual que antes de la etapa.

## 7. Pendientes

1. **Verificación después de reiniciar Windows (pendiente).** Repetir `verificar_mongodb.py` después del próximo reinicio del equipo, para confirmar que el servicio y `rs0` arrancan solos. Hasta entonces, la infraestructura de esta etapa no se da por cerrada.
2. Decidir el modelo semántico teniendo en cuenta el requisito 1.7 (5.5) y los datos de 5.3, que por sí solos no bastan porque son descriptivos y no concluyentes. Si se adopta BGE-M3, hará falta:
   - una etapa propia para el gestor de modelos (archivos `.bin` o conversión a `safetensors`);
   - una colección nueva de ChromaDB y la reindexación.
3. Decidir si se versionan los scripts de instalación de Windows y la plantilla `mongod.cfg`, que hoy son locales (2.2), nunca los ZIP. Mientras tanto, la sección 2.6 describe los pasos equivalentes.
4. Corregir en la documentación del modelo que en CPU se carga en bfloat16, no en float32 (5.4).
5. Sin decidir todavía: la migración definitiva de los 200 libros (solo preparada), los 2 registros de personas y los 6 préstamos (no se migran sin autorización) y la retirada de Redis.
