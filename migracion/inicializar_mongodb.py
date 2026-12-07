"""Inicializa la instancia MongoDB del proyecto (servicio "MongoDB-Biblioteca", 127.0.0.1:27018).

Se ejecuta una sola vez, sin privilegios de administrador, después de instalar el servicio:

    python migracion/inicializar_mongodb.py

Qué hace:
  1. Inicia el replica set de un nodo "rs0" (necesario para las transacciones de PyMongo).
  2. Crea, aprovechando la excepción de localhost, el usuario administrador "admin_biblioteca" (rol root)
     y el usuario de la aplicación "app_biblioteca" (readWrite solo en las bases del proyecto).
  3. Guarda las contraseñas generadas en secrets/mongodb_biblioteca.json (carpeta excluida de git).

No migra datos, no crea colecciones y no toca Redis, ChromaDB ni el contenedor "mongodb" del puerto 27017.
Si el archivo de credenciales ya existe, termina sin cambiar nada (nunca sobrescribe credenciales).
"""
from __future__ import annotations

import argparse
import json
import secrets
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from pymongo import MongoClient
from pymongo.errors import OperationFailure

RAIZ = Path(__file__).resolve().parent.parent
BASES_APLICACION = ("biblioteca", "biblioteca_verificacion")


def esperar_primario(cliente: MongoClient, limite_s: float = 60) -> dict:
    fin = time.monotonic() + limite_s
    while time.monotonic() < fin:
        hola = cliente.admin.command("hello")
        if hola.get("isWritablePrimary"):
            return hola
        time.sleep(1)
    raise TimeoutError("El nodo no llegó a PRIMARY en el tiempo esperado.")


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--puerto", type=int, default=27018)
    p.add_argument("--replica", default="rs0")
    p.add_argument("--secretos", type=Path, default=RAIZ / "secrets" / "mongodb_biblioteca.json")
    a = p.parse_args()

    if a.secretos.exists():
        print(f"Ya existe {a.secretos}; no se cambia nada.")
        return 1

    miembro = f"{a.host}:{a.puerto}"
    local = MongoClient(a.host, a.puerto, directConnection=True, serverSelectionTimeoutMS=5000)
    local.admin.command("ping")

    hola = local.admin.command("hello")
    if hola.get("setName"):
        print(f"El replica set '{hola['setName']}' ya estaba iniciado.")
    else:
        local.admin.command("replSetInitiate", {"_id": a.replica, "members": [{"_id": 0, "host": miembro}]})
        print(f"Replica set '{a.replica}' iniciado con el miembro {miembro}.")
    hola = esperar_primario(local)
    print(f"Nodo PRIMARY: {hola.get('me')} (setName={hola.get('setName')}).")

    credenciales = {
        "host": a.host, "puerto": a.puerto, "replica_set": a.replica, "base": "biblioteca",
        "auth_source": "admin", "creado": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "admin": {"usuario": "admin_biblioteca", "contrasena": secrets.token_urlsafe(32)},
        "app": {"usuario": "app_biblioteca", "contrasena": secrets.token_urlsafe(32)},
    }
    # Se escribe antes de crear los usuarios: si algo falla después, la contraseña no se pierde.
    a.secretos.parent.mkdir(parents=True, exist_ok=True)
    temporal = a.secretos.with_suffix(".tmp")
    temporal.write_text(json.dumps(credenciales, indent=1), encoding="utf-8")

    try:
        local.admin.command("createUser", credenciales["admin"]["usuario"],
                            pwd=credenciales["admin"]["contrasena"], roles=[{"role": "root", "db": "admin"}])
    except OperationFailure as e:
        temporal.unlink(missing_ok=True)
        print(f"No se pudo crear el administrador (¿ya hay usuarios?): {e.details.get('errmsg')}")
        return 2
    print("Usuario administrador creado: admin_biblioteca (root).")

    admin = MongoClient(a.host, a.puerto, replicaSet=a.replica, username=credenciales["admin"]["usuario"],
                        password=credenciales["admin"]["contrasena"], authSource="admin",
                        serverSelectionTimeoutMS=5000)
    admin.admin.command("createUser", credenciales["app"]["usuario"], pwd=credenciales["app"]["contrasena"],
                        roles=[{"role": "readWrite", "db": b} for b in BASES_APLICACION])
    print(f"Usuario de la aplicación creado: app_biblioteca (readWrite en {', '.join(BASES_APLICACION)}).")

    temporal.replace(a.secretos)
    print(f"Credenciales guardadas en {a.secretos} (excluido de git; no se muestran).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
