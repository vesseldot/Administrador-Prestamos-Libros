"""Verifica la instancia MongoDB del proyecto (Etapa 2 de la migración) sin tocar datos reales.

    python migracion/verificar_mongodb.py [--referencia REF.json] [--tras-reinicio] [--salida RESULTADO.json]
    python migracion/verificar_mongodb.py --crear-referencia REF.json [--contenedores mongodb redis]

Comprueba siempre:
  - el servicio de Windows (estado, inicio automático, cuenta NETWORK SERVICE);
  - que el puerto 27018 escucha solo en 127.0.0.1;
  - que exige autenticación y que PyMongo se conecta con el usuario de la aplicación;
  - que el replica set "rs0" tiene un nodo PRIMARY;
  - transacciones reales: confirmada, aislamiento antes del commit, abortada a mano y abortada por error;
  - mongosh (versión y ping).

Con --referencia (entorno propio de cada equipo; sin ella no se mira nada ajeno al proyecto):
  - identidad y configuración persistente de cada contenedor registrado (ID, creación, imagen, puertos,
    montajes, política de reinicio, nombre, redes y recursos): cualquier diferencia es FALLA;
  - su ciclo de vida (estado, inicio, fin y reinicios): sin cambios es OK; un cambio explicado por un reinicio
    de Docker Desktop o de Windows, con parada limpia, es AVISO; cualquier otro cambio es FALLA;
  - que el 27017 sigue ocupado por el contenedor y no por el servicio nativo;
  - la huella del dump.rdb de Redis.

Con --tras-reinicio (exige una referencia creada antes de reiniciar):
  - que Windows hizo un arranque completo posterior a la referencia, no un inicio rápido;
  - que el servicio arrancó después de ese arranque y en menos de 15 minutos;
  - que rs0 recuperó el primario y que la aplicación se conecta.

Resultados: OK, AVISO y FALLA. Los avisos se muestran aparte y no cuentan como superados ni como fallas. El
resumen separa dos ámbitos: la instancia del proyecto (MongoDB en 127.0.0.1:27018) y el entorno local externo
(contenedores antiguos y puerto 27017). Código de salida: 0 sin fallas; 1 si falla algo de la instancia del
proyecto (prevalece); 2 si solo hay fallas en el entorno externo.

Una referencia puede registrar una terminación anómala ya existente ("anomalia_conocida"); si el contenedor sigue
exactamente igual, se informa como AVISO de anomalía preexistente conocida, nunca como estado saludable.

Solo usa "docker inspect" y "docker cp" desde el contenedor; nunca inicia, detiene ni modifica contenedores, y no
guarda ni muestra sus variables de entorno. Las transacciones se hacen en la base desechable
"biblioteca_verificacion", que se elimina al terminar. Lee las credenciales de secrets/mongodb_biblioteca.json y
nunca las imprime.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import re
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

from pymongo import MongoClient
from pymongo.errors import DuplicateKeyError, OperationFailure, PyMongoError

RAIZ = Path(__file__).resolve().parent.parent
BASE_PRUEBA = "biblioteca_verificacion"
SERVICIO = "MongoDB-Biblioteca"
MONGOSH = Path(r"C:\Program Files\MongoDB\mongosh-2.14.3\bin\mongosh.exe")

OK, AVISO, FALLA = "OK", "AVISO", "FALLA"
INSTANCIA, ENTORNO = "instancia_del_proyecto", "entorno_externo"
NOMBRES_AMBITO = {INSTANCIA: "Instancia del proyecto (MongoDB en 127.0.0.1:27018)",
                  ENTORNO: "Entorno local externo (contenedores antiguos y puerto 27017)"}
DESCRIPCION_CODIGO = {0: "sin fallas", 1: "hay fallas en la instancia del proyecto",
                      2: "solo hay fallas en el entorno local externo"}
MAX_INICIO_SERVICIO = timedelta(minutes=15)
TOLERANCIA_EVENTOS = timedelta(minutes=10)
# Al arrancar, el motor de Docker restaura los contenedores que dejó en ejecución y fija entonces su parada (código 255).
VENTANA_RESTAURACION = timedelta(minutes=10)
ORDENES_DOCKER = {"inspect", "cp"}
CONTENEDORES_POR_DEFECTO = ("mongodb", "redis")
DUMP_POR_DEFECTO = ("redis", "/data/dump.rdb")
CAMPOS_IDENTIDAD = ("id", "nombre", "creado", "imagen_id", "imagen")
CAMPOS_CONFIGURACION = ("puertos", "montajes", "politica_reinicio", "red", "recursos")
CAMPOS_CICLO = ("estado", "iniciado", "terminado", "reinicios", "codigo_salida", "oom")
TIPOS_ARRANQUE = {0: "arranque completo", 1: "inicio rápido (arranque híbrido)", 2: "reanudación desde hibernación"}
SIN_OPERADOR = "Docker no registra qué persona inicia o detiene un contenedor."

resultados: list[dict] = []


def registrar(nombre: str, estado, detalle, ambito: str = INSTANCIA) -> None:
    if isinstance(estado, bool):
        estado = OK if estado else FALLA
    if estado not in (OK, AVISO, FALLA):
        raise ValueError(f"estado desconocido: {estado}")
    if ambito not in (INSTANCIA, ENTORNO):
        raise ValueError(f"ámbito desconocido: {ambito}")
    resultados.append({"prueba": nombre, "estado": estado, "ambito": ambito, "detalle": detalle})
    print(f"[{estado}] {nombre}: {detalle}")


def _contar(lista: list[dict]) -> dict:
    cuenta = {e: sum(r["estado"] == e for r in lista) for e in (OK, AVISO, FALLA)}
    return {"ok": cuenta[OK], "avisos": cuenta[AVISO], "fallas": cuenta[FALLA], "total": len(lista)}


def resumir_resultados(lista: list[dict]) -> dict:
    resumen = _contar(lista)
    resumen["por_ambito"] = {a: _contar([r for r in lista if r.get("ambito", INSTANCIA) == a]) for a in (INSTANCIA, ENTORNO)}
    return resumen


def codigo_salida(resumen: dict) -> int:
    """0 sin fallas; 1 si falla la instancia del proyecto (prevalece); 2 si solo falla el entorno externo."""
    if resumen["por_ambito"][INSTANCIA]["fallas"]:
        return 1
    if resumen["por_ambito"][ENTORNO]["fallas"]:
        return 2
    return 0


def ejecutar(*cmd: str) -> str:
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
    return (r.stdout or "") + (r.stderr or "")


def ejecutar_powershell(script: str) -> str:
    """Ejecuta un script de solo lectura y devuelve únicamente su salida estándar."""
    codificado = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
    r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-EncodedCommand", codificado],
                       capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
    return r.stdout or ""


def docker(*args: str) -> subprocess.CompletedProcess:
    """Única puerta a Docker: solo consultas. Rechaza cualquier orden que pueda cambiar un contenedor."""
    if not args or args[0] not in ORDENES_DOCKER:
        raise PermissionError(f"orden de Docker no permitida: {args[:1]}")
    if args[0] == "cp" and (len(args) != 3 or not re.fullmatch(r"[\w.-]{2,}:/.+", args[1])
                            or not Path(args[2]).parent.is_dir()):
        raise PermissionError("docker cp solo se permite desde un contenedor hacia una carpeta local")
    return subprocess.run(["docker", *args], capture_output=True, text=True, encoding="utf-8", errors="replace",
                          timeout=120)


def fecha(valor) -> datetime | None:
    """Convierte las fechas de Docker (9 decimales), PowerShell (7) y PyMongo a datetime con zona UTC."""
    if not valor:
        return None
    if isinstance(valor, datetime):
        return valor if valor.tzinfo else valor.replace(tzinfo=timezone.utc)
    texto = str(valor).strip().replace("Z", "+00:00")
    texto = re.sub(r"(\.\d{6})\d+", r"\1", texto)
    d = datetime.fromisoformat(texto)
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def iso(valor) -> str | None:
    d = fecha(valor)
    return d.isoformat(timespec="seconds") if d else None


def cliente(cred: dict, rol: str | None) -> MongoClient:
    extra = {}
    if rol:
        extra = {"username": cred[rol]["usuario"], "password": cred[rol]["contrasena"], "authSource": cred["auth_source"]}
    return MongoClient(cred["host"], cred["puerto"], replicaSet=cred["replica_set"],
                       serverSelectionTimeoutMS=5000, **extra)


# ---------------------------------------------------------------------------------------------------------------
# Comprobaciones base (siempre)
# ---------------------------------------------------------------------------------------------------------------

def verificar_servicio() -> None:
    # Win32_Service devuelve los mismos campos en cualquier idioma de Windows (sc.exe los traduce).
    consulta = (f"Get-CimInstance Win32_Service -Filter \"Name='{SERVICIO}'\" | "
                "Select-Object State, StartMode, StartName, PathName | ConvertTo-Json")
    salida = ejecutar("powershell", "-NoProfile", "-NonInteractive", "-Command", consulta).strip()
    try:
        info = json.loads(salida) if salida else {}
    except json.JSONDecodeError:
        info = {}
    cuenta = info.get("StartName") or ""
    ok = (info.get("State") == "Running" and info.get("StartMode") == "Auto"
          and bool(re.fullmatch(r"NT AUTHORITY\\NETWORK ?SERVICE", cuenta, re.I))
          and "--service" in (info.get("PathName") or ""))
    registrar("servicio_windows", ok, {"nombre": SERVICIO, "estado": info.get("State"), "inicio": info.get("StartMode"),
                                       "cuenta": cuenta or None, "comando": info.get("PathName")})


def escuchas_tcp() -> dict[str, list[list]]:
    """Puertos TCP en escucha: {puerto: [[dirección, pid], ...]} (netstat; IPv4 e IPv6)."""
    escuchas: dict[str, set] = {}
    for linea in ejecutar("netstat", "-ano", "-p", "TCP").splitlines() + ejecutar("netstat", "-ano", "-p", "TCPv6").splitlines():
        partes = linea.split()
        if len(partes) >= 5 and partes[3] in ("LISTENING", "ESCUCHANDO"):
            direccion, puerto = partes[1].rsplit(":", 1)
            escuchas.setdefault(puerto, set()).add((direccion, int(partes[4]) if partes[4].isdigit() else None))
    return {p: [list(e) for e in sorted(v, key=str)] for p, v in escuchas.items()}


def verificar_puerto_propio(puerto_propio: int, escuchas: dict) -> None:
    propio = str(puerto_propio)
    direcciones = sorted({d for d, _ in escuchas.get(propio, [])})
    registrar(f"escucha_{propio}_solo_localhost", direcciones == ["127.0.0.1"], {propio: direcciones})


def verificar_autenticacion(cred: dict) -> None:
    anonimo = cliente(cred, None)
    anonimo.admin.command("ping")  # ping está permitido sin credenciales
    try:
        anonimo[cred["base"]].list_collection_names()
        registrar("exige_autenticacion", False, "una conexión anónima pudo leer la base")
    except OperationFailure as e:
        registrar("exige_autenticacion", e.code == 13, f"conexión anónima rechazada (código {e.code}, {e.details.get('codeName')})")
    finally:
        anonimo.close()


def verificar_replica(cred: dict) -> dict:
    admin = cliente(cred, "admin")
    estado = admin.admin.command("replSetGetStatus")
    config = admin.admin.command("replSetGetConfig")["config"]
    info = admin.admin.command("buildInfo")
    miembros = [{"nombre": m["name"], "estado": m["stateStr"], "salud": m["health"]} for m in estado["members"]]
    ok = estado["set"] == cred["replica_set"] and estado["myState"] == 1 and len(miembros) == 1
    registrar("replica_set", ok, {"set": estado["set"], "miembros": miembros, "version_config": config["version"],
                                  "mongodb": info["version"]})
    admin.close()
    return {"version": info["version"]}


def verificar_transacciones(cred: dict) -> None:
    app = cliente(cred, "app")
    hola = app.admin.command("hello")
    registrar("pymongo_conecta_como_app", hola.get("isWritablePrimary") is True,
              {"usuario": cred["app"]["usuario"], "setName": hola.get("setName"), "primario": hola.get("primary")})
    base = app[BASE_PRUEBA]
    libros, prestamos = base["libros_prueba"], base["prestamos_prueba"]
    libros.drop()
    prestamos.drop()
    base.create_collection("libros_prueba")
    base.create_collection("prestamos_prueba")
    prestamos.create_index("folio", unique=True)
    libros.insert_one({"_id": "L-PRUEBA", "titulo": "Libro de prueba", "disponible": True, "prestamos": 0})

    def prestar(sesion, folio):
        prestamos.insert_one({"folio": folio, "libro_id": "L-PRUEBA"}, session=sesion)
        libros.update_one({"_id": "L-PRUEBA"}, {"$set": {"disponible": False}, "$inc": {"prestamos": 1}}, session=sesion)

    # 1. Transacción confirmada con la API de callback (reintenta errores transitorios).
    with app.start_session() as s:
        s.with_transaction(lambda ses: prestar(ses, "P-1"))
    libro = libros.find_one({"_id": "L-PRUEBA"})
    registrar("transaccion_confirmada", prestamos.count_documents({"folio": "P-1"}) == 1
              and libro["disponible"] is False and libro["prestamos"] == 1,
              {"prestamo_P1": prestamos.count_documents({"folio": "P-1"}), "libro": libro})

    # 2. Aislamiento: lo escrito dentro de la transacción no se ve fuera hasta el commit.
    with app.start_session() as s:
        s.start_transaction()
        prestamos.insert_one({"folio": "P-2", "libro_id": "L-PRUEBA"}, session=s)
        visible_antes = prestamos.count_documents({"folio": "P-2"})
        s.commit_transaction()
    visible_despues = prestamos.count_documents({"folio": "P-2"})
    registrar("aislamiento_antes_del_commit", visible_antes == 0 and visible_despues == 1,
              {"visible_fuera_antes_del_commit": visible_antes, "visible_despues_del_commit": visible_despues})

    # 3. Transacción abortada a mano: ninguna de sus escrituras queda.
    antes = libros.find_one({"_id": "L-PRUEBA"})
    with app.start_session() as s:
        s.start_transaction()
        prestar(s, "P-3")
        s.abort_transaction()
    despues = libros.find_one({"_id": "L-PRUEBA"})
    registrar("transaccion_abortada_sin_cambios", prestamos.count_documents({"folio": "P-3"}) == 0 and antes == despues,
              {"prestamo_P3": prestamos.count_documents({"folio": "P-3"}), "libro_igual": antes == despues})

    # 4. Error a mitad de la transacción (folio duplicado): la primera escritura también se revierte.
    antes = libros.find_one({"_id": "L-PRUEBA"})
    error = None
    try:
        with app.start_session() as s:
            def con_error(ses):
                libros.update_one({"_id": "L-PRUEBA"}, {"$set": {"disponible": True, "titulo": "NO DEBE QUEDAR"}}, session=ses)
                prestamos.insert_one({"folio": "P-1", "libro_id": "L-PRUEBA"}, session=ses)  # duplicado
            s.with_transaction(con_error)
    except DuplicateKeyError as e:
        error = f"DuplicateKeyError (código {e.code})"
    despues = libros.find_one({"_id": "L-PRUEBA"})
    registrar("transaccion_con_error_sin_cambios_parciales",
              error is not None and antes == despues and prestamos.count_documents({"folio": "P-1"}) == 1,
              {"error": error, "libro_igual": antes == despues, "prestamos_P1": prestamos.count_documents({"folio": "P-1"})})

    libros.drop()
    prestamos.drop()
    app.close()


def verificar_limpieza(cred: dict) -> None:
    admin = cliente(cred, "admin")
    bases = admin.list_database_names()
    registrar("base_de_prueba_eliminada", BASE_PRUEBA not in bases, {"bases": bases})
    admin.close()


def verificar_mongosh(cred: dict) -> None:
    if not MONGOSH.exists():
        registrar("mongosh", False, f"no existe {MONGOSH}")
        return
    version = ejecutar(str(MONGOSH), "--version").strip()
    ping = ejecutar(str(MONGOSH), "--quiet", "--host", cred["host"], "--port", str(cred["puerto"]),
                    "--eval", "db.runCommand({ping: 1}).ok").strip()
    registrar("mongosh", ping.endswith("1"), {"version": version, "ping": ping})


def intentar(nombre: str, funcion, *args, defecto=None):
    """Si MongoDB no responde (por ejemplo, tras un reinicio fallido), registra FALLA en lugar de abortar."""
    try:
        return funcion(*args)
    except (PyMongoError, OSError) as e:
        registrar(nombre, FALLA, f"no se pudo comprobar: {type(e).__name__}")
        return defecto


# ---------------------------------------------------------------------------------------------------------------
# Evidencia de Windows, del servicio y de MongoDB (solo lectura)
# ---------------------------------------------------------------------------------------------------------------

SCRIPT_EVIDENCIA_WINDOWS = r"""
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
[Console]::OutputEncoding = [Text.Encoding]::UTF8
function Get-Utc($f) { if ($null -eq $f) { return $null }; return $f.ToUniversalTime().ToString('o') }
$os = Get-CimInstance Win32_OperatingSystem
$arranque = $os.LastBootUpTime
$hiber = $null
try { $hiber = [int](Get-ItemProperty 'HKLM:\SYSTEM\CurrentControlSet\Control\Session Manager\Power' -Name HiberbootEnabled).HiberbootEnabled } catch { }
$ventana = @{LogName = 'System'; StartTime = $arranque.AddMinutes(-10); EndTime = $arranque.AddMinutes(10)}
$tipos = @(Get-WinEvent -FilterHashtable ($ventana + @{ProviderName = 'Microsoft-Windows-Kernel-Boot'; Id = 27}) -ErrorAction SilentlyContinue |
  ForEach-Object { [ordered]@{hora = Get-Utc $_.TimeCreated; tipo = [int]$_.Properties[0].Value} })
$so = @(Get-WinEvent -FilterHashtable ($ventana + @{ProviderName = 'Microsoft-Windows-Kernel-General'; Id = 12}) -ErrorAction SilentlyContinue |
  ForEach-Object { [ordered]@{hora = Get-Utc $_.TimeCreated} })
$ultimo = Get-WinEvent -FilterHashtable @{LogName = 'System'; ProviderName = 'Microsoft-Windows-Kernel-Boot'; Id = 27} -MaxEvents 1 -ErrorAction SilentlyContinue
$svc = Get-CimInstance Win32_Service -Filter "Name='__SERVICIO__'"
$proc = $null
if ($svc -and $svc.ProcessId) { $proc = Get-CimInstance Win32_Process -Filter "ProcessId=$($svc.ProcessId)" }
$docker = @(Get-CimInstance Win32_Process -Filter "Name='com.docker.backend.exe'" | Sort-Object CreationDate)
[ordered]@{
  consultado = Get-Utc (Get-Date)
  ultimo_arranque = Get-Utc $arranque
  inicio_rapido_activado = $hiber
  eventos_tipo_arranque = $tipos
  eventos_so_iniciado = $so
  ultimo_tipo_arranque = if ($ultimo) { [ordered]@{hora = Get-Utc $ultimo.TimeCreated; tipo = [int]$ultimo.Properties[0].Value} } else { $null }
  servicio = if ($svc) { [ordered]@{estado = $svc.State; inicio = $svc.StartMode; cuenta = $svc.StartName; pid = [int]$svc.ProcessId
                                    proceso_iniciado = if ($proc) { Get-Utc $proc.CreationDate } else { $null }} } else { $null }
  docker_desktop_iniciado = if ($docker.Count) { Get-Utc $docker[0].CreationDate } else { $null }
} | ConvertTo-Json -Depth 4 -Compress
"""


def normalizar_evidencia_windows(datos: dict) -> dict:
    def lista(valor):
        return [] if valor is None else (valor if isinstance(valor, list) else [valor])
    return {
        "consultado": datos.get("consultado"),
        "ultimo_arranque": datos.get("ultimo_arranque"),
        "inicio_rapido_activado": datos.get("inicio_rapido_activado"),
        "eventos_tipo_arranque": lista(datos.get("eventos_tipo_arranque")),
        "eventos_so_iniciado": lista(datos.get("eventos_so_iniciado")),
        "ultimo_tipo_arranque": datos.get("ultimo_tipo_arranque"),
        "servicio": datos.get("servicio"),
        "docker_desktop_iniciado": datos.get("docker_desktop_iniciado"),
    }


def leer_evidencia_windows() -> dict:
    """Último arranque (CIM), eventos de arranque del registro System, servicio y Docker Desktop."""
    salida = ejecutar_powershell(SCRIPT_EVIDENCIA_WINDOWS.replace("__SERVICIO__", SERVICIO))
    linea = next((l for l in reversed(salida.splitlines()) if l.strip().startswith("{")), "")
    try:
        datos = json.loads(linea)
    except json.JSONDecodeError:
        datos = {}
    return normalizar_evidencia_windows(datos)


def nombres_de_procesos(pids) -> dict:
    pids = sorted({int(p) for p in pids if p})
    if not pids:
        return {}
    filtro = " or ".join(f"ProcessId={p}" for p in pids)
    salida = ejecutar_powershell(f"Get-CimInstance Win32_Process -Filter '{filtro}' | "
                                 "Select-Object ProcessId, Name | ConvertTo-Json -Compress")
    try:
        datos = json.loads(salida.strip() or "[]")
    except json.JSONDecodeError:
        return {}
    datos = datos if isinstance(datos, list) else [datos]
    return {d["ProcessId"]: d["Name"] for d in datos}


def info_mongod(cred: dict) -> dict:
    """PID, hora de inicio del proceso mongod y estado del replica set (comandos administrativos de lectura)."""
    admin = cliente(cred, "admin")
    try:
        st = admin.admin.command("serverStatus", repl=0, metrics=0, locks=0, wiredTiger=0)
        rs = admin.admin.command("replSetGetStatus")
    finally:
        admin.close()
    ahora = fecha(st["localTime"])
    yo = next(m for m in rs["members"] if m.get("self"))
    return {"pid": int(st["pid"]), "iniciado": iso(ahora - timedelta(seconds=float(st["uptime"]))),
            "replica_set": rs["set"], "estado_replica": yo["stateStr"], "eleccion": iso(yo.get("electionDate"))}


def probar_app(cred: dict) -> dict:
    app = cliente(cred, "app")
    try:
        hola = app.admin.command("hello")
        app[BASE_PRUEBA].list_collection_names()  # exige autenticación
        return {"conecta": hola.get("isWritablePrimary") is True, "usuario": cred["app"]["usuario"],
                "primario": hola.get("primary")}
    except PyMongoError as e:
        return {"conecta": False, "usuario": cred["app"]["usuario"], "error": type(e).__name__}
    finally:
        app.close()


# ---------------------------------------------------------------------------------------------------------------
# Contenedores: resumen sin secretos, identidad, ciclo de vida y puerto 27017 (funciones puras)
# ---------------------------------------------------------------------------------------------------------------

def _montaje(m: dict) -> dict:
    origen = m.get("Source") or ""
    return {"tipo": m.get("Type"), "nombre": m.get("Name") if m.get("Type") == "volume" else None,
            # De un montaje bind solo se guarda la huella de la ruta del anfitrión, que puede ser personal.
            "origen_sha256": hashlib.sha256(origen.encode("utf-8")).hexdigest() if m.get("Type") == "bind" else None,
            "destino": m.get("Destination"), "lectura_escritura": m.get("RW"), "driver": m.get("Driver") or None}


def resumir_contenedor(c: dict) -> dict:
    """Extrae solo campos permitidos de docker inspect. Nunca copia Env, Cmd, Args ni etiquetas."""
    hc, st, ns, cfg = c.get("HostConfig") or {}, c.get("State") or {}, c.get("NetworkSettings") or {}, c.get("Config") or {}
    politica = hc.get("RestartPolicy") or {}
    return {
        "identidad": {"id": c.get("Id"), "nombre": (c.get("Name") or "").lstrip("/"), "creado": c.get("Created"),
                      "imagen_id": c.get("Image"), "imagen": cfg.get("Image")},
        "configuracion": {
            "puertos": {p: sorted([b.get("HostIp") or "", b.get("HostPort") or ""] for b in (v or []))
                        for p, v in sorted((hc.get("PortBindings") or {}).items())},
            "montajes": sorted((_montaje(m) for m in c.get("Mounts") or []), key=lambda m: (m["destino"] or "", m["tipo"] or "")),
            "politica_reinicio": {"nombre": politica.get("Name"), "max_reintentos": politica.get("MaximumRetryCount")},
            # El ID de la red bridge cambia al reiniciar Docker; lo persistente es el modo y el nombre de las redes.
            "red": {"modo": hc.get("NetworkMode"), "redes": sorted((ns.get("Networks") or {}).keys())},
            "recursos": {"memoria": hc.get("Memory"), "nano_cpus": hc.get("NanoCpus")},
        },
        "ciclo_de_vida": {"estado": st.get("Status"), "iniciado": st.get("StartedAt"), "terminado": st.get("FinishedAt"),
                          "reinicios": c.get("RestartCount"), "codigo_salida": st.get("ExitCode"), "oom": st.get("OOMKilled")},
        "puertos_publicados": sorted(f"{b.get('HostIp')}:{b.get('HostPort')}->{p}"
                                     for p, v in (ns.get("Ports") or {}).items() for b in (v or [])),
    }


def comparar_identidad(ref: dict, actual: dict | None, error: str | None = None) -> tuple[str, dict]:
    """Estricta: cualquier diferencia de identidad o configuración persistente es FALLA."""
    faltan = [f"identidad.{c}" for c in CAMPOS_IDENTIDAD if c not in (ref.get("identidad") or {})]
    faltan += [f"configuracion.{c}" for c in CAMPOS_CONFIGURACION if c not in (ref.get("configuracion") or {})]
    if faltan:
        return FALLA, {"motivo": "referencia incompleta o de formato antiguo: no registra la identidad ni la "
                                 "configuración del contenedor. Cree una nueva con --crear-referencia.",
                       "campos_ausentes": faltan}
    if actual is None:
        return FALLA, {"motivo": f"el contenedor {error or 'no existe'}", "id_esperado": ref["identidad"]["id"]}
    diferencias = {}
    for grupo, campos in (("identidad", CAMPOS_IDENTIDAD), ("configuracion", CAMPOS_CONFIGURACION)):
        for campo in campos:
            esperado, valor = ref[grupo][campo], actual[grupo].get(campo)
            if valor != esperado:
                diferencias[f"{grupo}.{campo}"] = {"referencia": esperado, "actual": valor}
    if diferencias:
        return FALLA, {"motivo": "la identidad o la configuración persistente cambiaron", "diferencias": diferencias}
    ident = actual["identidad"]
    return OK, {"id": ident["id"], "creado": ident["creado"], "imagen": ident["imagen"], "imagen_id": ident["imagen_id"],
                "campos_comparados": [f"identidad.{c}" for c in CAMPOS_IDENTIDAD] + [f"configuracion.{c}" for c in CAMPOS_CONFIGURACION]}


SIN_ARRANQUE_COMPLETO = "no hay un arranque completo de Windows posterior a la referencia"


def registrada_al_restaurar(terminado, docker_desktop_iniciado) -> bool:
    """La parada la fijó el motor al restaurar el contenedor, poco después de arrancar Docker Desktop."""
    fin, docker_ini = fecha(terminado), fecha(docker_desktop_iniciado)
    return bool(fin and docker_ini and docker_ini <= fin <= docker_ini + VENTANA_RESTAURACION)


def anomalia_de_terminacion(ciclo: dict, docker_desktop_iniciado=None) -> dict | None:
    """Describe una terminación anómala (detenido con código distinto de 0 o por falta de memoria), si la hay."""
    if ciclo.get("estado") != "exited" or (ciclo.get("codigo_salida") == 0 and not ciclo.get("oom")):
        return None
    no_ordenada = (ciclo.get("codigo_salida") == 255 and not ciclo.get("oom")
                   and registrada_al_restaurar(ciclo.get("terminado"), docker_desktop_iniciado))
    return {"clasificacion": "terminacion_no_ordenada_al_apagar_docker" if no_ordenada else "terminacion_anormal",
            "codigo_salida": ciclo.get("codigo_salida"), "oom": ciclo.get("oom"), "terminado": ciclo.get("terminado"),
            "docker_desktop_iniciado": iso(docker_desktop_iniciado),
            "descripcion": "Terminación anómala tal como estaba al crear la referencia. No es un apagado limpio; se "
                           "registra para reconocerla como anomalía preexistente mientras no cambie."}


def _explicacion_no_ordenada(fin, docker_ini, arranque, nuevo_inicio) -> str:
    partes = ["el contenedor seguía en ejecución cuando se apagó el motor de Docker y no consta una parada ordenada"]
    if arranque:
        partes.append(f"Windows hizo un arranque completo a las {iso(arranque)}")
    partes.append(f"Docker Desktop arrancó a las {iso(docker_ini)} y el motor, al restaurar el contenedor, registró su "
                  f"parada a las {iso(fin)}" + (" con el código 255" if nuevo_inicio is None else ""))
    if nuevo_inicio:
        partes.append(f"después se volvió a iniciar a las {iso(nuevo_inicio)}; Docker pone a 0 el código de salida al "
                      "iniciar, así que el 255 ya no consta")
    return "; ".join(partes) + "."


def evaluar_ciclo_de_vida(ref: dict, actual: dict | None, estado_identidad: str, contexto: dict) -> tuple[str, dict]:
    """Clasifica el ciclo de vida con causas excluyentes (campo "clasificacion"):

    OK     sin_cambios
    AVISO  anomalia_preexistente_conocida · detenido_esperado_politica_no · reinicio_docker_desktop
    FALLA  terminacion_no_ordenada_al_apagar_docker · terminacion_anormal_sin_explicar · cambio_de_ciclo_sin_explicar ·
           identidad_o_configuracion_alterada · contenedor_inexistente

    contexto: {"docker_desktop_iniciado": datetime | None, "arranque_completo": datetime | None}; el arranque completo
    solo se informa si es posterior a la referencia y tiene evidencia en el registro de eventos. Solo cuando falta se
    dice que no hubo arranque completo.
    """
    if actual is None:
        return FALLA, {"clasificacion": "contenedor_inexistente", "motivo": "el contenedor no existe o no se pudo inspeccionar"}
    if estado_identidad != OK:
        return FALLA, {"clasificacion": "identidad_o_configuracion_alterada",
                       "motivo": "no evaluable: la identidad o la configuración no coinciden con la referencia, "
                                 "y eso tiene prioridad sobre cualquier explicación del ciclo de vida"}
    r, a = ref.get("ciclo_de_vida") or {}, actual["ciclo_de_vida"]
    base = {"referencia": {k: r.get(k) for k in CAMPOS_CICLO}, "actual": {k: a.get(k) for k in CAMPOS_CICLO}}
    if all(r.get(k) == a.get(k) for k in CAMPOS_CICLO):
        anomalia = ref.get("anomalia_conocida") or anomalia_de_terminacion(r)
        if anomalia:
            return AVISO, {"clasificacion": "anomalia_preexistente_conocida", "anomalia": anomalia,
                           "motivo": "el estado es idéntico al de la referencia, que ya registraba esta terminación "
                                     "anómala: no es una condición saludable ni una falla nueva",
                           "estado": a.get("estado"), "codigo_salida": a.get("codigo_salida"), "terminado": a.get("terminado")}
        return OK, {"clasificacion": "sin_cambios", "estado": a.get("estado"), "iniciado": a.get("iniciado")}

    docker_ini, arranque = contexto.get("docker_desktop_iniciado"), contexto.get("arranque_completo")
    ini_r, ini_a, fin_a = fecha(r.get("iniciado")), fecha(a.get("iniciado")), fecha(a.get("terminado"))
    codigo, restaurada = a.get("codigo_salida"), registrada_al_restaurar(fin_a, docker_ini)
    evidencia = {"arranque_completo_de_windows": iso(arranque), "docker_desktop_iniciado": iso(docker_ini),
                 "terminado": iso(fin_a), "iniciado": iso(ini_a), "codigo_salida": codigo, "oom": a.get("oom"),
                 "reinicios": a.get("reinicios"), "parada_registrada_al_restaurar": restaurada}

    def resultado(estado, clasificacion, **extra):
        return estado, {**base, "clasificacion": clasificacion, **extra, "evidencia": evidencia}

    def falla(clasificacion, *problemas):
        return resultado(FALLA, clasificacion, problemas=list(problemas))

    anomalos = []
    if a.get("reinicios") != r.get("reinicios"):
        anomalos.append(f"reinicios automáticos: {r.get('reinicios')} -> {a.get('reinicios')}")
    if a.get("oom"):
        anomalos.append("la última parada fue por falta de memoria (OOMKilled)")
    if anomalos:
        return falla("terminacion_anormal_sin_explicar", *anomalos)
    if not (ini_r and fin_a and fin_a > ini_r):
        return falla("cambio_de_ciclo_sin_explicar", "no hay una parada posterior al inicio registrado en la referencia")

    transicion = (r.get("estado"), a.get("estado"))
    if transicion == ("running", "exited"):
        if codigo == 255 and restaurada:
            return resultado(FALLA, "terminacion_no_ordenada_al_apagar_docker",
                             explicacion=_explicacion_no_ordenada(fin_a, docker_ini, arranque, None))
        if codigo != 0:
            problemas = [f"la última parada terminó con código {codigo}"]
            if codigo == 255:
                problemas.append("la parada no coincide con la restauración del motor tras arrancar Docker Desktop"
                                 + (f" ({iso(docker_ini)})" if docker_ini else " (se desconoce cuándo arrancó)"))
            if arranque is None:
                problemas.append(SIN_ARRANQUE_COMPLETO)
            return falla("terminacion_anormal_sin_explicar", *problemas)
        politica = (actual["configuracion"].get("politica_reinicio") or {}).get("nombre")
        if politica != "no":
            return falla("cambio_de_ciclo_sin_explicar",
                         f"está detenido con la política de reinicio '{politica}'; solo con 'no' es esperable que siga detenido")
        if arranque is None:
            return falla("cambio_de_ciclo_sin_explicar", f"{SIN_ARRANQUE_COMPLETO} que explique la parada")
        if fin_a > arranque:
            return falla("cambio_de_ciclo_sin_explicar", f"se detuvo a las {iso(fin_a)}, después del arranque completo de "
                                                         f"Windows de las {iso(arranque)}; el reinicio no explica esa parada")
        return resultado(AVISO, "detenido_esperado_politica_no", nota=SIN_OPERADOR,
                         explicacion=f"se detuvo con código 0 a las {iso(fin_a)}, antes del arranque completo de Windows "
                                     f"de las {iso(arranque)}; con la política 'no', Docker no vuelve a iniciarlo")
    if transicion == ("running", "running"):
        if codigo != 0:
            return falla("terminacion_anormal_sin_explicar", f"un contenedor en ejecución informa el código {codigo}")
        if restaurada and ini_a and ini_a > fin_a:
            return resultado(FALLA, "terminacion_no_ordenada_al_apagar_docker",
                             explicacion=_explicacion_no_ordenada(fin_a, docker_ini, arranque, ini_a))
        if docker_ini and ini_a and ini_r < docker_ini and fin_a < docker_ini <= ini_a:
            return resultado(AVISO, "reinicio_docker_desktop",
                             explicacion=f"el contenedor se detuvo a las {iso(fin_a)}, Docker Desktop arrancó a las "
                                         f"{iso(docker_ini)} y el contenedor volvió a iniciarse a las {iso(ini_a)}",
                             nota="Docker pone a 0 el código de salida al volver a iniciar un contenedor, así que docker "
                                  "inspect no permite comprobar si esa parada fue limpia. " + SIN_OPERADOR)
        return falla("cambio_de_ciclo_sin_explicar", "el inicio cambió sin un reinicio de Docker Desktop entre la parada y el nuevo inicio")
    if a.get("estado") == "exited" and codigo != 0:
        return falla("terminacion_anormal_sin_explicar", f"cambio de estado {r.get('estado')} -> exited con código {codigo}")
    return falla("cambio_de_ciclo_sin_explicar", f"cambio de estado no explicable: {r.get('estado')} -> {a.get('estado')}")


def contenedor_del_27017(referencia: dict) -> str | None:
    for nombre, ref in referencia.get("contenedores", {}).items():
        puertos = (ref.get("configuracion") or {}).get("puertos") or {}
        if any(host_port == "27017" for enlaces in puertos.values() for _, host_port in enlaces):
            return nombre
    return "mongodb" if "mongodb" in referencia.get("contenedores", {}) else None


def evaluar_puerto_27017(escuchas: list, pid_servicio, actual: dict | None, estado_identidad: str | None,
                         principal: dict, procesos: dict | None = None) -> tuple[str, dict]:
    """El 27017 pertenece al contenedor antiguo. Si está libre solo porque el contenedor está detenido, es un AVISO
    secundario: consecuencia de la comprobación principal del ciclo de vida, que conserva su propio resultado.

    principal: {"prueba": nombre de la comprobación del ciclo de vida, "estado": ..., "clasificacion": ...}
    """
    servicio_en_27017 = pid_servicio is not None and any(p == pid_servicio for _, p in escuchas)
    detalle = {"escuchas": [{"direccion": d, "pid": p, "proceso": (procesos or {}).get(p)} for d, p in escuchas],
               "pid_servicio_nativo": pid_servicio, "servicio_nativo_en_27017": servicio_en_27017,
               "estado_contenedor": actual["ciclo_de_vida"]["estado"] if actual else None}
    if pid_servicio is None:
        return FALLA, {**detalle, "motivo": "no se pudo determinar el PID del servicio nativo"}
    if servicio_en_27017:
        return FALLA, {**detalle, "motivo": "el servicio nativo escucha en el 27017"}
    if actual is None or estado_identidad != OK:
        return FALLA, {**detalle, "motivo": f"no evaluable: el contenedor no existe o su identidad no coincide "
                                            f"(ver {principal.get('prueba')})"}
    if actual["ciclo_de_vida"]["estado"] == "running":
        if escuchas and any(x.endswith("->27017/tcp") for x in actual.get("puertos_publicados", [])):
            return OK, detalle
        return FALLA, {**detalle, "motivo": "el contenedor está en ejecución, pero el 27017 no está publicado o nadie escucha en él"}
    if escuchas:
        return FALLA, {**detalle, "motivo": "el contenedor no está en ejecución y otro proceso ocupa el 27017"}
    return AVISO, {**detalle, "tipo": "aviso_secundario", "consecuencia_de": principal.get("prueba"),
                   "estado_comprobacion_principal": principal.get("estado"),
                   "clasificacion_principal": principal.get("clasificacion"),
                   "motivo": "el 27017 está libre porque el contenedor está detenido: Docker Desktop solo publica el puerto "
                             "mientras el contenedor está en ejecución. Es una consecuencia de la comprobación principal, que "
                             "conserva su propio resultado. La instancia del proyecto escucha solo en 127.0.0.1:27018 y no "
                             "usa el 27017."}


# ---------------------------------------------------------------------------------------------------------------
# Arranque completo de Windows y servicio tras el reinicio (funciones puras)
# ---------------------------------------------------------------------------------------------------------------

def evaluar_arranque_completo(ref: dict | None, win: dict) -> tuple[str, dict, datetime | None]:
    """OK solo con un arranque completo posterior a la referencia y respaldado por el registro de eventos.

    El inicio rápido no actualiza el último arranque ni registra Kernel-General 12, y su Kernel-Boot 27 es de tipo 1.
    """
    ref = ref or {}
    ref_win, creada = ref.get("windows") or {}, fecha(ref.get("creada"))
    if not creada or not ref_win.get("ultimo_arranque"):
        return FALLA, {"motivo": "la referencia no registra el estado de arranque de Windows; cree una con "
                                 "--crear-referencia antes de reiniciar"}, None
    arranque = fecha(win.get("ultimo_arranque"))
    if arranque is None:
        return FALLA, {"motivo": "no se pudo leer el último arranque de Windows"}, None

    def junto_al_arranque(evento):
        hora = fecha(evento.get("hora"))
        return hora is not None and abs(hora - arranque) <= TOLERANCIA_EVENTOS

    tipo_completo = [e for e in win.get("eventos_tipo_arranque", []) if e.get("tipo") == 0 and junto_al_arranque(e)]
    so_iniciado = [e for e in win.get("eventos_so_iniciado", []) if junto_al_arranque(e)]
    posterior = arranque > creada and arranque > fecha(ref_win["ultimo_arranque"])
    ultimo = win.get("ultimo_tipo_arranque") or {}
    detalle = {"ultimo_arranque_de_windows": iso(arranque), "referencia_creada": iso(creada),
               "posterior_a_la_referencia": posterior,
               "kernel_boot_27_tipo_0_junto_al_arranque": bool(tipo_completo),
               "kernel_general_12_so_iniciado_junto_al_arranque": bool(so_iniciado),
               "ultimo_arranque_registrado": {"hora": iso(ultimo.get("hora")), "tipo": ultimo.get("tipo"),
                                              "descripcion": TIPOS_ARRANQUE.get(ultimo.get("tipo"), "desconocido")},
               "inicio_rapido_activado": win.get("inicio_rapido_activado")}
    if posterior and tipo_completo and so_iniciado:
        return OK, detalle, arranque
    motivos = []
    if not posterior:
        motivos.append("Windows no ha hecho un arranque completo después de crear la referencia")
    if not tipo_completo:
        motivos.append("no hay un evento Kernel-Boot 27 de tipo 0 (arranque completo) junto al último arranque")
    if not so_iniciado:
        motivos.append("no hay un evento Kernel-General 12 (sistema operativo iniciado) junto al último arranque")
    if ultimo.get("tipo") in (1, 2):
        motivos.append(f"el último arranque registrado fue {TIPOS_ARRANQUE[ultimo['tipo']]}, que no reinicia los servicios")
    return FALLA, {**detalle, "motivos": motivos}, None


def evaluar_servicio_tras_reinicio(ref: dict | None, win: dict, mongod: dict | None, app: dict | None,
                                   arranque: datetime | None, replica_set: str) -> list[tuple[str, str, dict]]:
    ref_svc = (ref or {}).get("servicio") or {}
    svc, mongod, app = win.get("servicio") or {}, mongod or {}, app or {}
    inicio_proc, inicio_mongod = fecha(svc.get("proceso_iniciado")), fecha(mongod.get("iniciado"))
    base = {"pid": svc.get("pid"), "pid_referencia": ref_svc.get("pid"), "proceso_iniciado": iso(inicio_proc),
            "mongod_iniciado": iso(inicio_mongod), "arranque_completo": iso(arranque)}
    if arranque is None:
        sin = {**base, "motivo": "no hay un arranque completo de Windows posterior a la referencia; no se puede "
                                 "demostrar que el servicio arranque solo"}
        return [(n, FALLA, sin) for n in ("servicio_iniciado_tras_el_arranque", "servicio_iniciado_en_15_minutos",
                                          "rs0_primario_tras_el_reinicio", "app_conecta_tras_el_reinicio")]
    res = []
    problemas = []
    if svc.get("estado") != "Running" or svc.get("inicio") != "Auto":
        problemas.append(f"servicio en estado {svc.get('estado')} con inicio {svc.get('inicio')}")
    if inicio_proc is None or inicio_proc < arranque:
        problemas.append("el proceso del servicio es anterior al arranque completo")
    if mongod.get("pid") is None or mongod.get("pid") != svc.get("pid"):
        problemas.append("el mongod que responde no es el proceso del servicio")
    if inicio_mongod is None or inicio_mongod < arranque:
        problemas.append("mongod informa un inicio anterior al arranque completo")
    ref_inicio = fecha(ref_svc.get("proceso_iniciado"))
    if ref_inicio and inicio_proc and inicio_proc <= ref_inicio:
        problemas.append("el servicio sigue siendo el proceso registrado en la referencia")
    res.append(("servicio_iniciado_tras_el_arranque", FALLA if problemas else OK,
                {**base, "problemas": problemas} if problemas else base))

    demora = (inicio_proc - arranque) if inicio_proc else None
    dentro = demora is not None and timedelta(0) <= demora <= MAX_INICIO_SERVICIO
    res.append(("servicio_iniciado_en_15_minutos", OK if dentro else FALLA,
                {"demora_s": round(demora.total_seconds()) if demora is not None else None,
                 "maximo_s": int(MAX_INICIO_SERVICIO.total_seconds())}))

    eleccion = fecha(mongod.get("eleccion"))
    primario = (mongod.get("estado_replica") == "PRIMARY" and mongod.get("replica_set") == replica_set
                and eleccion is not None and eleccion >= arranque)
    res.append(("rs0_primario_tras_el_reinicio", OK if primario else FALLA,
                {"replica_set": mongod.get("replica_set"), "estado": mongod.get("estado_replica"),
                 "eleccion": iso(eleccion)}))
    res.append(("app_conecta_tras_el_reinicio", OK if app.get("conecta") is True else FALLA, app))
    return res


# ---------------------------------------------------------------------------------------------------------------
# Docker (solo lectura) y referencia
# ---------------------------------------------------------------------------------------------------------------

def inspeccionar_contenedor(nombre: str) -> tuple[dict | None, str | None]:
    try:
        r = docker("inspect", "--type", "container", nombre)
    except (FileNotFoundError, subprocess.TimeoutExpired) as e:  # no captura PermissionError del guardián
        return None, f"no se pudo inspeccionar (Docker no disponible: {type(e).__name__})"
    if r.returncode != 0:
        mensaje = (r.stderr or r.stdout or "").strip()
        if re.search(r"(?i)no such (object|container)", mensaje):
            return None, "no existe"
        return None, f"no se pudo inspeccionar ({mensaje[:160]})"
    return json.loads(r.stdout)[0], None


def huella_dump(contenedor: str, ruta: str) -> str | None:
    with tempfile.TemporaryDirectory() as tmp:
        copia = Path(tmp) / "dump.rdb"
        try:
            r = docker("cp", f"{contenedor}:{ruta}", str(copia))
        except (FileNotFoundError, subprocess.TimeoutExpired):
            return None
        return hashlib.sha256(copia.read_bytes()).hexdigest() if r.returncode == 0 and copia.exists() else None


def verificar_contenedores(referencia: dict, contexto: dict, escuchas: dict, pid_servicio) -> None:
    """Todas estas comprobaciones pertenecen al ámbito del entorno local externo."""
    actuales, identidades, principales = {}, {}, {}
    for nombre, ref in referencia.get("contenedores", {}).items():
        inspeccion, error = inspeccionar_contenedor(nombre)
        actual = resumir_contenedor(inspeccion) if inspeccion else None
        estado_id, detalle_id = comparar_identidad(ref, actual, error)
        registrar(f"contenedor_{nombre}_identidad_y_configuracion", estado_id, detalle_id, ENTORNO)
        estado_ciclo, detalle_ciclo = evaluar_ciclo_de_vida(ref, actual, estado_id, contexto)
        prueba = f"contenedor_{nombre}_ciclo_de_vida"
        registrar(prueba, estado_ciclo, detalle_ciclo, ENTORNO)
        actuales[nombre], identidades[nombre] = actual, estado_id
        principales[nombre] = {"prueba": prueba, "estado": estado_ciclo, "clasificacion": detalle_ciclo.get("clasificacion")}
    del_27017 = contenedor_del_27017(referencia)
    if del_27017:
        en_27017 = escuchas.get("27017", [])
        estado, detalle = evaluar_puerto_27017(en_27017, pid_servicio, actuales.get(del_27017), identidades.get(del_27017),
                                               principales.get(del_27017, {}), nombres_de_procesos(p for _, p in en_27017))
        registrar("puerto_27017_sigue_ocupado_por_el_contenedor", estado, {"contenedor": del_27017, **detalle}, ENTORNO)
    redis = referencia.get("redis_dump")
    if redis:
        huella = huella_dump(redis["contenedor"], redis["ruta"])
        registrar("redis_dump_sin_cambios", huella == redis["sha256"], {"sha256": huella}, ENTORNO)


def construir_referencia(inspecciones: dict, dump: dict | None, win: dict, mongod: dict, creada: datetime) -> dict:
    svc = win.get("servicio") or {}
    contenedores = {}
    for nombre, c in inspecciones.items():
        resumen = resumir_contenedor(c)
        anomalia = anomalia_de_terminacion(resumen["ciclo_de_vida"], win.get("docker_desktop_iniciado"))
        if anomalia:
            resumen["anomalia_conocida"] = anomalia
        contenedores[nombre] = resumen
    return {
        "formato": 2,
        "descripcion": "Referencia local del entorno de este equipo para verificar_mongodb.py (--referencia y "
                       "--tras-reinicio). Excluida de Git. No contiene variables de entorno, credenciales, claves "
                       "ni datos personales. Las terminaciones anómalas presentes al crearla se registran en "
                       "'anomalia_conocida' y no son evidencia de un apagado limpio.",
        "creada": iso(creada),
        "contenedores": contenedores,
        "redis_dump": dump,
        "windows": {"ultimo_arranque": win.get("ultimo_arranque"), "ultimo_tipo_arranque": win.get("ultimo_tipo_arranque"),
                    "inicio_rapido_activado": win.get("inicio_rapido_activado")},
        "docker_desktop_iniciado": win.get("docker_desktop_iniciado"),
        "servicio": {"nombre": SERVICIO, "estado": svc.get("estado"), "inicio": svc.get("inicio"),
                     "cuenta": svc.get("cuenta"), "pid": svc.get("pid"), "proceso_iniciado": svc.get("proceso_iniciado"),
                     "mongod_pid": mongod.get("pid"), "mongod_iniciado": mongod.get("iniciado"),
                     "replica_set": mongod.get("replica_set"), "estado_replica": mongod.get("estado_replica"),
                     "eleccion": mongod.get("eleccion")},
    }


def comprobar_excluida_de_git(ruta: Path) -> None:
    try:
        ruta.relative_to(RAIZ)
    except ValueError:
        return  # fuera del repositorio
    try:
        r = subprocess.run(["git", "-C", str(RAIZ), "check-ignore", "-q", str(ruta)], capture_output=True, timeout=30)
    except FileNotFoundError:
        raise SystemExit("No se encontró git para comprobar que la referencia queda excluida; use una ruta fuera del repositorio.")
    if r.returncode != 0:
        raise SystemExit(f"{ruta} está dentro del repositorio y Git no la excluye; use, por ejemplo, "
                         "docs/migracion/referencia_entorno_<nombre>.json.")


def crear_referencia(ruta: Path, cred: dict, contenedores: list[str], dump: tuple[str, str] | None) -> int:
    ruta = ruta.resolve()
    if ruta.exists():
        raise SystemExit(f"Ya existe {ruta}; no se sobrescribe ninguna referencia.")
    comprobar_excluida_de_git(ruta)
    inspecciones = {}
    for nombre in contenedores:
        inspeccion, error = inspeccionar_contenedor(nombre)
        if inspeccion is None:
            raise SystemExit(f"No se puede registrar el contenedor {nombre}: {error}.")
        inspecciones[nombre] = inspeccion
    dump_info = None
    if dump and dump[0] in inspecciones:
        huella = huella_dump(*dump)
        if huella is None:
            raise SystemExit(f"No se pudo copiar {dump[0]}:{dump[1]} para calcular su huella.")
        dump_info = {"contenedor": dump[0], "ruta": dump[1], "sha256": huella}
    win = leer_evidencia_windows()
    if not win.get("ultimo_arranque") or not (win.get("servicio") or {}).get("pid"):
        raise SystemExit("No se pudo leer el estado de arranque de Windows o del servicio.")
    referencia = construir_referencia(inspecciones, dump_info, win, info_mongod(cred), datetime.now(timezone.utc))
    ruta.parent.mkdir(parents=True, exist_ok=True)
    with ruta.open("x", encoding="utf-8") as f:  # "x": nunca sobrescribe
        f.write(json.dumps(referencia, indent=1, ensure_ascii=False))
    print(f"Referencia creada: {ruta.name}")
    for nombre, c in referencia["contenedores"].items():
        print(f"  {nombre}: {c['identidad']['id'][:12]} · {c['ciclo_de_vida']['estado']} · "
              f"código {c['ciclo_de_vida']['codigo_salida']} · política {c['configuracion']['politica_reinicio']['nombre']}")
        if c.get("anomalia_conocida"):
            print(f"    anomalía conocida registrada: {c['anomalia_conocida']['clasificacion']} (no es un apagado limpio)")
    print(f"  Windows: último arranque {referencia['windows']['ultimo_arranque']}; "
          f"servicio PID {referencia['servicio']['pid']} desde {referencia['servicio']['proceso_iniciado']}")
    return 0


# ---------------------------------------------------------------------------------------------------------------

def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--secretos", type=Path, default=RAIZ / "secrets" / "mongodb_biblioteca.json")
    p.add_argument("--referencia", type=Path, help="referencia local del entorno de este equipo")
    p.add_argument("--tras-reinicio", action="store_true",
                   help="exige un arranque completo de Windows posterior a la referencia y el arranque del servicio")
    p.add_argument("--crear-referencia", type=Path, metavar="RUTA", help="registra el entorno actual (no sobrescribe)")
    p.add_argument("--contenedores", nargs="+", default=list(CONTENEDORES_POR_DEFECTO),
                   help="contenedores que registra --crear-referencia")
    p.add_argument("--salida", type=Path)
    a = p.parse_args()
    if a.crear_referencia and (a.referencia or a.tras_reinicio or a.salida):
        p.error("--crear-referencia no se combina con --referencia, --tras-reinicio ni --salida")
    if a.tras_reinicio and not a.referencia:
        p.error("--tras-reinicio necesita --referencia (creada antes de reiniciar)")
    cred = json.loads(a.secretos.read_text(encoding="utf-8"))
    if a.crear_referencia:
        return crear_referencia(a.crear_referencia, cred, a.contenedores, DUMP_POR_DEFECTO)

    verificar_servicio()
    escuchas = escuchas_tcp()
    verificar_puerto_propio(cred["puerto"], escuchas)
    intentar("exige_autenticacion", verificar_autenticacion, cred)
    info = intentar("replica_set", verificar_replica, cred, defecto={"version": None})
    intentar("transacciones_reales", verificar_transacciones, cred)
    intentar("base_de_prueba_eliminada", verificar_limpieza, cred)
    verificar_mongosh(cred)

    if a.referencia:
        referencia = json.loads(a.referencia.read_text(encoding="utf-8"))
        win = leer_evidencia_windows()
        estado_arranque, detalle_arranque, arranque = evaluar_arranque_completo(referencia, win)
        contexto = {"docker_desktop_iniciado": fecha(win.get("docker_desktop_iniciado")), "arranque_completo": arranque}
        verificar_contenedores(referencia, contexto, escuchas, (win.get("servicio") or {}).get("pid"))
        if a.tras_reinicio:
            registrar("windows_arranque_completo_tras_la_referencia", estado_arranque, detalle_arranque)
            try:
                mongod = info_mongod(cred)
            except (PyMongoError, OSError):
                mongod = None  # se refleja como FALLA en las comprobaciones siguientes
            for nombre, estado, detalle in evaluar_servicio_tras_reinicio(referencia, win, mongod, probar_app(cred),
                                                                          arranque, cred["replica_set"]):
                registrar(nombre, estado, detalle)

    resumen = resumir_resultados(resultados)
    codigo = codigo_salida(resumen)
    print("\n" + texto_resumen(resultados))
    if a.salida:
        a.salida.parent.mkdir(parents=True, exist_ok=True)
        a.salida.write_text(json.dumps({
            "fecha": datetime.now(timezone.utc).isoformat(timespec="seconds"), "mongodb": (info or {}).get("version"),
            "host": f"{cred['host']}:{cred['puerto']}", "replica_set": cred["replica_set"],
            "referencia": a.referencia.name if a.referencia else None, "tras_reinicio": a.tras_reinicio,
            "resumen": resumen, "codigo_salida": codigo, "correctas": resumen["ok"], "total": resumen["total"],
            "resultados": resultados,
        }, indent=1, ensure_ascii=False, default=str), encoding="utf-8")
    return codigo


def texto_resumen(lista: list[dict]) -> str:
    resumen = resumir_resultados(lista)
    codigo = codigo_salida(resumen)
    lineas = ["Resumen por ámbito:"]
    for ambito in (INSTANCIA, ENTORNO):
        c = resumen["por_ambito"][ambito]
        if c["total"]:
            lineas.append(f"  {NOMBRES_AMBITO[ambito]}: {c['ok']} OK · {c['avisos']} AVISO · {c['fallas']} FALLA ({c['total']})")
    lineas.append(f"Total: {resumen['ok']} OK · {resumen['avisos']} AVISO · {resumen['fallas']} FALLA ({resumen['total']}). "
                  f"Código de salida {codigo}: {DESCRIPCION_CODIGO[codigo]}.")
    for etiqueta, estado in (("Avisos (no cuentan como superadas ni como fallas)", AVISO), ("Fallas", FALLA)):
        nombres = []
        for r in lista:
            if r["estado"] == estado:
                detalle = r.get("detalle") if isinstance(r.get("detalle"), dict) else {}
                extra = detalle.get("clasificacion") or (f"secundario de {detalle['consecuencia_de']}"
                                                         if detalle.get("tipo") == "aviso_secundario" else None)
                nombres.append(f"{r['prueba']}" + (f" ({extra})" if extra else ""))
        if nombres:
            lineas.append(f"{etiqueta}: {', '.join(nombres)}")
    return "\n".join(lineas)


if __name__ == "__main__":
    sys.exit(main())
