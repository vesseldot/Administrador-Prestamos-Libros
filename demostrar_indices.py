"""Demuestra con explain() que los índices se usan: mismas consultas antes y después de crearlos.

Trabaja en una base TEMPORAL que se borra al terminar; no toca los datos de la biblioteca.
Carga los 200 libros de datos/, 300 personas ficticias y 2 060 préstamos (60 activos).

Uso:  python demostrar_indices.py            tabla resumen (Markdown)
      python demostrar_indices.py --planes   además, el plan ganador de cada consulta
"""
import argparse
import json
import os
import uuid

import config
from db_catalogo import CatalogoMongo
from db_mongo import INDICES, conectar_mongo, preparar_base, verificar_replica_set
from db_personas import GestorPersonas, consulta_con_prestamos
from evaluar_busqueda import cargar_libros
from seguridad import Cifrador
from validaciones import normalizar_isbn

PERSONAS = 300
PRESTAMOS_DEVUELTOS = 2000
PRESTAMOS_ACTIVOS = 60


def _persona(numero: int) -> dict:
    return {"nombre": f"Persona{numero}", "apellido_paterno": "Ficticia", "apellido_materno": "",
            "fecha_nacimiento": "2000-01-15", "genero": "Prefiero no decir",
            "correo": f"persona{numero}@ejemplo.com", "telefono": "5500000000",
            "calle_numero": "Calle 1", "colonia": "Centro", "ciudad": "Ciudad", "estado": "Jalisco",
            "codigo_postal": "44100", "ocupacion": "Estudiante", "tipo_usuario": "Alumno",
            "acepta_aviso_privacidad": True}


def _prestamo(numero: int, persona_id: str, libro: dict, activo: bool) -> dict:
    return {"_id": f"PR{numero:06d}", "persona_id": persona_id, "libro_id": libro["id"],
            "titulo": libro["titulo"], "autor": libro["autor"],
            "fecha_prestamo": f"2026-{numero % 12 + 1:02d}-{numero % 28 + 1:02d}T10:00:00",
            "fecha_limite": "2026-12-31",
            "fecha_devolucion": "" if activo else "2026-12-01T10:00:00",
            "estado": "activo" if activo else "devuelto"}


def sembrar(db) -> dict:
    """Datos de la demostración. Devuelve los valores que usan las consultas."""
    libros = cargar_libros()
    CatalogoMongo(db).guardar_lote(libros)
    gestor = GestorPersonas(db, Cifrador(llave_maestra=os.urandom(32)))
    personas = [gestor.registrar(_persona(n)) for n in range(PERSONAS)]
    prestamos = [_prestamo(n + 1, personas[n % PERSONAS], libros[n % len(libros)], False)
                 for n in range(PRESTAMOS_DEVUELTOS)]
    prestamos += [_prestamo(PRESTAMOS_DEVUELTOS + n + 1, personas[n // 2], libros[n], True)
                  for n in range(PRESTAMOS_ACTIVOS)]
    db.prestamos.insert_many(prestamos)
    muestra = libros[len(libros) // 2]
    return {"isbn": normalizar_isbn(muestra["isbn"]), "genero": muestra["genero"],
            "anio": int(muestra["anio"]), "persona": personas[0], "libro": libros[0]["id"],
            "correo_hash": db.personas.find_one({"_id": personas[PERSONAS // 2]})["correo_hash"]}


def consultas(v: dict) -> list[tuple[str, str, str, dict]]:
    """(descripción, índice esperado, colección, orden de MongoDB) de lo que ejecuta la aplicación."""
    def find(coleccion, filtro, orden=None):
        orden_find = {"find": coleccion, "filter": filtro}
        if orden:
            orden_find["sort"] = orden
        return coleccion, orden_find

    return [(descripcion, indice, *consulta) for descripcion, indice, consulta in [
        ("ISBN repetido (alta y edición)", "ux_libros_isbn",
         find("libros", {"isbn_normalizado": v["isbn"]})),
        ("Catálogo por género", "ix_libros_genero_anio", find("libros", {"genero": v["genero"]})),
        ("Catálogo por género y año", "ix_libros_genero_anio",
         find("libros", {"genero": v["genero"], "anio": v["anio"]})),
        ("Catálogo por año", "ix_libros_anio", find("libros", {"anio": v["anio"]})),
        ("Correo repetido (alta de persona)", "ux_personas_correo",
         find("personas", {"correo_hash": v["correo_hash"]})),
        ("Préstamos activos de una persona", "ix_prestamos_persona_estado",
         find("prestamos", {"persona_id": v["persona"], "estado": "activo"})),
        ("¿Quién tiene este libro?", "ux_prestamos_libro_activo",
         find("prestamos", {"libro_id": v["libro"], "estado": "activo"})),
        ("Todos los préstamos activos, ordenados", "ix_prestamos_estado",
         find("prestamos", {"estado": "activo"}, {"persona_id": 1, "fecha_prestamo": 1})),
    ]]


def _recorrer(nodo):
    """Todos los diccionarios de una respuesta de explain(), en profundidad."""
    if isinstance(nodo, dict):
        yield nodo
        for valor in nodo.values():
            yield from _recorrer(valor)
    elif isinstance(nodo, list):
        for valor in nodo:
            yield from _recorrer(valor)


def explicar(db, orden: dict) -> dict:
    respuesta = db.command("explain", orden, verbosity="executionStats")
    plan = respuesta["queryPlanner"]["winningPlan"]
    etapas = [n["stage"] for n in _recorrer(plan) if "stage" in n]
    indices = [n["indexName"] for n in _recorrer(plan) if "indexName" in n]
    stats = respuesta["executionStats"]
    return {"plan": " ← ".join(etapas), "indice": ", ".join(indices) or "—",
            "claves": stats["totalKeysExamined"], "documentos": stats["totalDocsExamined"],
            "devueltos": stats["nReturned"], "detalle": plan}


def explicar_lookup(db) -> dict:
    """La etapa $lookup informa cuánto leyó de `prestamos` y qué índices usó."""
    respuesta = db.command("explain", {"aggregate": "personas", "pipeline": consulta_con_prestamos(),
                                       "cursor": {}}, verbosity="executionStats")
    etapa = next(n for n in _recorrer(respuesta) if "$lookup" in n and "indexesUsed" in n)
    indices = ", ".join(etapa["indexesUsed"])
    return {"plan": "$lookup con índice" if indices else "$lookup recorriendo la colección",
            "indice": indices or "—", "claves": etapa["totalKeysExamined"],
            "documentos": etapa["totalDocsExamined"], "devueltos": etapa["nReturned"], "detalle": etapa["$lookup"]}


def medir(db, valores: dict) -> list[tuple[str, str, dict]]:
    filas = [(descripcion, indice, explicar(db, orden))
             for descripcion, indice, _coleccion, orden in consultas(valores)]
    filas.append(("Personas con préstamos ($lookup)", "ix_prestamos_persona_estado", explicar_lookup(db)))
    return filas


def tabla(antes: list, despues: list) -> str:
    lineas = ["| Consulta | Antes: plan | Antes: claves / docs | Después: índice usado | "
              "Después: claves / docs | Devueltos |", "|---|---|---:|---|---:|---:|"]
    for (descripcion, _, a), (_, _, d) in zip(antes, despues):
        lineas.append(f"| {descripcion} | {a['plan']} | {a['claves']} / {a['documentos']} | "
                      f"`{d['indice']}` ({d['plan']}) | {d['claves']} / {d['documentos']} | {d['devueltos']} |")
    return "\n".join(lineas)


def demostrar(cliente, mostrar_planes: bool = False) -> tuple[list, list]:
    db = cliente[f"biblioteca_indices_{uuid.uuid4().hex[:10]}"]
    try:
        preparar_base(db)
        for nombre in INDICES:
            db[nombre].drop_indexes()  # deja solo el índice obligatorio de _id
        valores = sembrar(db)
        antes = medir(db, valores)
        for nombre, indices in INDICES.items():
            db[nombre].create_indexes(indices)
        despues = medir(db, valores)
    finally:
        cliente.drop_database(db.name)
    if mostrar_planes:
        for titulo, filas in (("ANTES", antes), ("DESPUÉS", despues)):
            for descripcion, _, resultado in filas:
                print(f"\n--- {titulo}: {descripcion}")
                print(json.dumps(resultado["detalle"], indent=2, ensure_ascii=False, default=str))
        print()
    return antes, despues


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--planes", action="store_true", help="muestra el plan completo de cada consulta")
    argumentos = parser.parse_args()
    cliente = conectar_mongo()
    verificar_replica_set(cliente)
    version = cliente.server_info()["version"]
    antes, despues = demostrar(cliente, argumentos.planes)
    print(f"MongoDB {version} ({config.MONGO_DB}: sin cambios, se usó una base temporal)\n")
    print(tabla(antes, despues))
    sin_indice = [descripcion for descripcion, esperado, r in despues if esperado not in r["indice"]]
    if sin_indice:
        print("\nAVISO: estas consultas no usaron el índice esperado: " + "; ".join(sin_indice))
        return 1
    print(f"\nLas {len(despues)} consultas usan el índice esperado.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
