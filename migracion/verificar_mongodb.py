"""Verifica la instancia MongoDB del proyecto (Etapa 2 de la migración) sin tocar datos reales.

    python migracion/verificar_mongodb.py [--referencia docs/migracion/referencia_entorno_etapa2.json]
                                          [--salida docs/migracion/verificacion_etapa2.json]

Comprueba:
  - el servicio de Windows (estado, inicio automático, cuenta NETWORK SERVICE);
  - que el puerto 27018 escucha solo en 127.0.0.1;
  - que exige autenticación y que PyMongo se conecta con el usuario de la aplicación;
  - que el replica set "rs0" tiene un nodo PRIMARY;
  - transacciones reales: confirmada, aislamiento antes del commit, abortada a mano y abortada por error;
  - mongosh (versión y ping);
  - con --referencia (entorno propio de cada equipo): que el 27017 sigue ocupado y que los contenedores
    "mongodb" (27017) y "redis" siguen igual que antes. Sin --referencia no se mira nada ajeno al proyecto.

Todo se hace en la base desechable "biblioteca_verificacion", que se elimina al terminar.
Lee las credenciales de secrets/mongodb_biblioteca.json y nunca las imprime.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from pymongo import MongoClient
from pymongo.errors import DuplicateKeyError, OperationFailure

RAIZ = Path(__file__).resolve().parent.parent
BASE_PRUEBA = "biblioteca_verificacion"
SERVICIO = "MongoDB-Biblioteca"
MONGOSH = Path(r"C:\Program Files\MongoDB\mongosh-2.14.3\bin\mongosh.exe")

resultados: list[dict] = []


def registrar(nombre: str, ok: bool, detalle) -> None:
    resultados.append({"prueba": nombre, "ok": bool(ok), "detalle": detalle})
    print(f"[{'OK' if ok else 'FALLA'}] {nombre}: {detalle}")


def ejecutar(*cmd: str) -> str:
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
    return (r.stdout or "") + (r.stderr or "")


def cliente(cred: dict, rol: str | None) -> MongoClient:
    extra = {}
    if rol:
        extra = {"username": cred[rol]["usuario"], "password": cred[rol]["contrasena"], "authSource": cred["auth_source"]}
    return MongoClient(cred["host"], cred["puerto"], replicaSet=cred["replica_set"],
                       serverSelectionTimeoutMS=5000, **extra)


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


def verificar_puertos(puerto_propio: int, comprobar_27017: bool) -> None:
    propio = str(puerto_propio)
    escuchas = {}
    for linea in ejecutar("netstat", "-ano", "-p", "TCP").splitlines() + ejecutar("netstat", "-ano", "-p", "TCPv6").splitlines():
        partes = linea.split()
        if len(partes) >= 5 and partes[3] == "LISTENING":
            direccion, puerto = partes[1].rsplit(":", 1)
            if puerto in ("27017", propio):
                escuchas.setdefault(puerto, set()).add(direccion)
    direcciones = sorted(escuchas.get(propio, []))
    registrar(f"escucha_{propio}_solo_localhost", direcciones == ["127.0.0.1"], {propio: direcciones})
    if comprobar_27017:  # solo con --referencia: en otros equipos el 27017 puede estar libre
        registrar("puerto_27017_sigue_ocupado_por_el_contenedor", bool(escuchas.get("27017")),
                  {"27017": sorted(escuchas.get("27017", []))})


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


def verificar_contenedores(referencia: dict) -> None:
    for nombre, esperado in referencia["contenedores"].items():
        formato = "{{.State.Status}}|{{.State.StartedAt}}|{{.State.FinishedAt}}|{{.RestartCount}}"
        estado, inicio, fin, reinicios = ejecutar("docker", "inspect", "-f", formato, nombre).strip().split("|")
        actual = {"estado": estado, "iniciado": inicio, "terminado": fin, "reinicios": int(reinicios)}
        registrar(f"contenedor_{nombre}_sin_cambios", actual == esperado, actual)
    redis = referencia.get("redis_dump")
    if redis:
        with tempfile.TemporaryDirectory() as tmp:
            copia = Path(tmp) / "dump.rdb"
            ejecutar("docker", "cp", f"{redis['contenedor']}:{redis['ruta']}", str(copia))
            huella = hashlib.sha256(copia.read_bytes()).hexdigest() if copia.exists() else None
        registrar("redis_dump_sin_cambios", huella == redis["sha256"], {"sha256": huella})


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--secretos", type=Path, default=RAIZ / "secrets" / "mongodb_biblioteca.json")
    p.add_argument("--referencia", type=Path)
    p.add_argument("--salida", type=Path)
    a = p.parse_args()
    cred = json.loads(a.secretos.read_text(encoding="utf-8"))

    verificar_servicio()
    verificar_puertos(cred["puerto"], comprobar_27017=a.referencia is not None)
    verificar_autenticacion(cred)
    info = verificar_replica(cred)
    verificar_transacciones(cred)
    verificar_limpieza(cred)
    verificar_mongosh(cred)
    if a.referencia:
        verificar_contenedores(json.loads(a.referencia.read_text(encoding="utf-8")))

    total, correctas = len(resultados), sum(r["ok"] for r in resultados)
    print(f"\n{correctas}/{total} comprobaciones correctas.")
    if a.salida:
        a.salida.parent.mkdir(parents=True, exist_ok=True)
        a.salida.write_text(json.dumps({
            "fecha": datetime.now(timezone.utc).isoformat(timespec="seconds"), "mongodb": info["version"],
            "host": f"{cred['host']}:{cred['puerto']}", "replica_set": cred["replica_set"],
            "correctas": correctas, "total": total, "resultados": resultados,
        }, indent=1, ensure_ascii=False, default=str), encoding="utf-8")
    return 0 if correctas == total else 1


if __name__ == "__main__":
    sys.exit(main())
