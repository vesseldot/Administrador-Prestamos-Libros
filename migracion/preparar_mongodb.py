"""Prepara la base MongoDB del proyecto: colecciones, validadores $jsonSchema e índices.

    python migracion/preparar_mongodb.py               # aplica los cambios (usuario admin_biblioteca)
    python migracion/preparar_mongodb.py --comprobar   # solo revisa, sin escribir (usuario app_biblioteca)

Es idempotente: si la base ya está preparada, la segunda ejecución informa "sin cambios" y no escribe nada.
Antes de escribir comprueba que la base no sea ajena, que no haya identificadores repetidos ni índices en conflicto
y que los documentos existentes cumplan los validadores nuevos; si algo falla, se detiene sin cambiar nada.

Índices: únicos los de identidad (`id`, `correo_hash`) y normal el de `isbn_normalizado` (decisión D8: el ISBN
identifica la edición y `id` el ejemplar). Al pasar de la versión 1 a la 2 del esquema crea ese índice normal y
después retira el índice único `isbn_normalizado_unico` que había creado la versión 1; ningún otro índice se toca.

No borra colecciones ni documentos, no migra datos y no toca Redis, ChromaDB ni el modelo de embeddings.
Las credenciales se leen de secrets/mongodb_biblioteca.json y nunca se muestran.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
if str(RAIZ) not in sys.path:
    sys.path.insert(0, str(RAIZ))

import db_mongo  # noqa: E402
import esquemas_mongo  # noqa: E402


def _imprimir_informe(informe: dict):
    print("Colecciones:")
    for nombre, estado in informe["colecciones"].items():
        print(f"  {nombre:<12} {estado}")
    print("Índices:")
    for nombre, estado in informe["indices"].items():
        print(f"  {nombre:<32} {estado}")
    print(f"Documento meta: {informe['meta']} (versión de esquema {informe['version_esquema']})")
    print("Resultado: " + ("se aplicaron cambios." if informe["cambios"] else
                           "sin cambios (la base ya estaba preparada)."))


def _imprimir_comprobacion(estado: dict):
    for nombre, situacion in estado["colecciones"].items():
        print(f"  {nombre:<12} {situacion}")
    if estado["colecciones_ajenas"]:
        print("Colecciones que no son de esta aplicación: " + ", ".join(estado["colecciones_ajenas"]))
    if estado["ok"]:
        print(f"Resultado: la base está preparada (versión de esquema {estado['version_esquema']}).")
    else:
        print("Resultado: la base NO está preparada:")
        for problema in estado["problemas"]:
            print(f"  - {problema}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--comprobar", action="store_true",
                        help="solo revisa colecciones, validadores e índices con el usuario de la aplicación")
    parser.add_argument("--base", help="base de trabajo: la del archivo de credenciales (por defecto) o "
                                       f"{db_mongo.BASE_VERIFICACION}, la base desechable de pruebas")
    argumentos = parser.parse_args(argv)
    try:
        cfg = db_mongo.cargar_configuracion("app" if argumentos.comprobar else "admin")
        base = argumentos.base or cfg.base
        if base not in (cfg.base, db_mongo.BASE_VERIFICACION):
            print(f"ERROR: la base '{base}' no es del proyecto. Opciones: {cfg.base}, {db_mongo.BASE_VERIFICACION}.",
                  file=sys.stderr)
            return 2
        with db_mongo.ConexionMongo(cfg, base=base) as conexion:
            estado = conexion.verificar()
            print(f"Conectado al primario {estado['primario']} del replica set {estado['replica_set']} como "
                  f"{estado['usuario']}; base '{base}'.")
            if argumentos.comprobar:
                comprobacion = esquemas_mongo.comprobar_esquema(conexion.db)
                _imprimir_comprobacion(comprobacion)
                return 0 if comprobacion["ok"] else 1
            _imprimir_informe(esquemas_mongo.preparar_base(conexion.db))
            return 0
    except db_mongo.ErrorMongo as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
