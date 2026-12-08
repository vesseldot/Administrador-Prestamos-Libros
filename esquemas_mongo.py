"""Colecciones, validadores $jsonSchema e índices de identidad de la capa MongoDB.

- `preparar_base(db)` crea las colecciones con su validador o lo actualiza con `collMod`, crea los índices (únicos
  los de identidad; normal el de `isbn_normalizado`, decisión D8) y registra el documento `meta` de la aplicación.
  Necesita el rol "admin" (`collMod` no está en `readWrite`). Es idempotente: si todo coincide, no escribe nada.
  Nunca borra colecciones ni documentos. El único índice que puede retirar es uno que la propia aplicación creó en
  una versión anterior del esquema (`INDICES_RETIRADOS`), y solo después de crear su reemplazo.
- `comprobar_esquema(db)` solo lee (`listCollections`, `listIndexes`, `meta`) y funciona con el rol "app".

Reparto de la validación (detalle en docs/migracion/ETAPA3_MONGODB.md):
- Python (`validaciones.py`) valida el contenido antes de guardar: dígito de control del ISBN, año máximo, formato de
  correo, teléfono, código postal, fecha de nacimiento, listas cerradas y longitudes. En `personas` lo hace ANTES de
  cifrar.
- MongoDB es la segunda línea de defensa: estructura, campos obligatorios, tipos BSON, rangos, `enum` de los campos
  en claro y, en los 13 campos cifrados, solo la forma del texto cifrado (`v2:` + base64). No puede ni debe imponer
  reglas al contenido original que ya está cifrado.
"""
from __future__ import annotations

import json
from typing import NamedTuple

from pymongo.database import Database
from pymongo.errors import CollectionInvalid, OperationFailure, PyMongoError

import config
from db_mongo import (CODIGO_NO_AUTORIZADO, COLECCION_CONTADORES, COLECCION_LIBROS, COLECCION_META,
                      COLECCION_PERSONAS, COLECCION_PRESTAMOS, ErrorMongo, ErrorPermisoMongo, ahora_utc,
                      traducir_error)
from validaciones import LONGITUD_MAXIMA, RE_ID_LIBRO, RE_IDIOMA, TIPOS_PASTA, TIPOS_USUARIO

# 1: etapa 3 (isbn_normalizado con índice único). 2: decisión D8, el índice de isbn_normalizado deja de ser único
# porque el ISBN identifica la edición y `id` identifica el ejemplar.
VERSION_ESQUEMA = 2
NOMBRE_APLICACION = "biblioteca"
ID_META = "aplicacion"
NIVEL_VALIDACION = "strict"
ACCION_VALIDACION = "error"

PATRON_ID_LIBRO = RE_ID_LIBRO.pattern                     # ^[A-Za-z0-9_-]{1,40}$ (vínculo con ChromaDB)
PATRON_ID_PERSONA = r"^P[0-9]{4,}$"                       # P0001
PATRON_ID_PRESTAMO = r"^PR[0-9]{6,}$"                     # PR000001
PATRON_ISBN = r"^[0-9Xx][0-9Xx -]{8,18}[0-9Xx]$"          # como lo escribió el operador (con guiones o espacios)
PATRON_ISBN_NORMALIZADO = r"^([0-9]{9}[0-9X]|[0-9]{13})$"  # validaciones.normalizar_isbn
PATRON_IDIOMA = RE_IDIOMA.pattern
# seguridad.Cifrador: "v2:" + base64 urlsafe de nonce (12 bytes) + texto cifrado + etiqueta GCM (16 bytes). Un valor
# vacío ocupa 28 bytes, es decir, 38 caracteres más "==". Rechaza un dato en claro y un token heredado de Fernet.
PATRON_CIFRADO = r"^v2:[A-Za-z0-9_-]{38,}={0,2}$"
PATRON_HMAC = r"^[0-9a-f]{64}$"                            # Cifrador.hash_indice (HMAC-SHA256 en hexadecimal)

# Los mismos 13 campos que db_personas.CAMPOS_CIFRADOS (una prueba unitaria comprueba que coinciden). Se repiten aquí
# para que la capa MongoDB no importe el módulo de Redis.
CAMPOS_CIFRADOS_PERSONA = ["nombre", "apellido_paterno", "apellido_materno", "fecha_nacimiento", "genero", "correo",
                           "telefono", "calle_numero", "colonia", "ciudad", "estado", "codigo_postal", "ocupacion"]
CAMPOS_LIBRO_PROFESOR = ["id", "isbn", "titulo", "autor", "anio", "editorial", "genero", "tema", "idioma", "pasta",
                         "paginas", "calificacion", "disponible"]
ESTADOS_PRESTAMO = ["activo", "parcial", "devuelto"]
ESTADOS_ELEMENTO = ["activo", "devuelto"]
NOMBRES_CONTADORES = ["persona", "prestamo"]

AUSENTE = {"not": {}}  # el campo no debe existir: ningún valor lo cumple


def _texto(campo: str) -> dict:
    return {"bsonType": "string", "minLength": 1, "maxLength": LONGITUD_MAXIMA[campo]}


CIFRADO = {"bsonType": "string", "pattern": PATRON_CIFRADO}

ESQUEMA_LIBROS = {
    "bsonType": "object",
    "title": "Libro: los 13 campos de la ficha (la sinopsis vive en ChromaDB)",
    "required": CAMPOS_LIBRO_PROFESOR + ["isbn_normalizado", "fecha_alta", "fecha_actualizacion"],
    "properties": {
        "id": {"bsonType": "string", "pattern": PATRON_ID_LIBRO,
               "description": "Identificador del ejemplar (índice único); vínculo con ChromaDB"},
        "isbn": {"bsonType": "string", "pattern": PATRON_ISBN,
                 "description": "ISBN tal como lo escribió el operador (con guiones o espacios)"},
        "isbn_normalizado": {"bsonType": "string", "pattern": PATRON_ISBN_NORMALIZADO,
                             "description": "Auxiliar calculado en Python: ISBN sin guiones ni espacios. Índice NO "
                                            "único: varios ejemplares pueden ser de la misma edición (D8)"},
        "titulo": _texto("titulo"),
        "autor": _texto("autor"),
        "anio": {"bsonType": "int", "minimum": 1},
        "editorial": _texto("editorial"),
        "genero": _texto("genero"),
        "tema": _texto("tema"),
        "idioma": {"bsonType": "string", "pattern": PATRON_IDIOMA},
        "pasta": {"bsonType": "string", "enum": list(TIPOS_PASTA)},
        "paginas": {"bsonType": "int", "minimum": 1},
        "calificacion": {"bsonType": "double", "minimum": 0, "maximum": 5},
        "disponible": {"bsonType": "bool"},
        "fecha_alta": {"bsonType": "date"},
        "fecha_actualizacion": {"bsonType": "date"},
        "sinopsis": AUSENTE,  # decisión D2: una sola copia, en ChromaDB
    },
}

ESQUEMA_PERSONAS = {
    "bsonType": "object",
    "title": "Persona: 13 campos cifrados con AES-256-GCM, tipo de usuario y consentimiento en claro",
    "required": (["id"] + CAMPOS_CIFRADOS_PERSONA
                 + ["tipo_usuario", "acepta_aviso_privacidad", "correo_hash", "fecha_aviso", "fecha_registro",
                    "fecha_actualizacion", "prestamos_activos"]),
    "properties": {
        "id": {"bsonType": "string", "pattern": PATRON_ID_PERSONA},
        **{campo: CIFRADO for campo in CAMPOS_CIFRADOS_PERSONA},
        "tipo_usuario": {"bsonType": "string", "enum": list(TIPOS_USUARIO)},
        "acepta_aviso_privacidad": {"bsonType": "bool", "enum": [True]},
        "correo_hash": {"bsonType": "string", "pattern": PATRON_HMAC},
        "fecha_aviso": {"bsonType": "date"},
        "fecha_registro": {"bsonType": "date"},
        "fecha_actualizacion": {"bsonType": "date"},
        "prestamos_activos": {"bsonType": "int", "minimum": 0, "maximum": config.MAX_LIBROS_POR_PERSONA},
        # Datos derivados: se calculan al leer. Guardarlos dejaría información personal en claro.
        "edad": AUSENTE,
        "nombre_completo": AUSENTE,
    },
}

ESQUEMA_ELEMENTO_PRESTAMO = {
    "bsonType": "object",
    "required": ["libro_id", "titulo", "autor", "estado", "fecha_devolucion"],
    "properties": {
        "libro_id": {"bsonType": "string", "pattern": PATRON_ID_LIBRO},
        "titulo": _texto("titulo"),
        "autor": _texto("autor"),
        "estado": {"bsonType": "string", "enum": ESTADOS_ELEMENTO},
        "fecha_devolucion": {"bsonType": ["date", "null"]},
    },
    # Coherencia: un elemento activo no tiene fecha de devolución y uno devuelto sí.
    "oneOf": [
        {"properties": {"estado": {"enum": ["activo"]}, "fecha_devolucion": {"bsonType": "null"}}},
        {"properties": {"estado": {"enum": ["devuelto"]}, "fecha_devolucion": {"bsonType": "date"}}},
    ],
}

ESQUEMA_PRESTAMOS = {
    "bsonType": "object",
    "title": "Préstamo: una operación con 1 a 3 libros, cada uno con su estado",
    "required": ["id", "persona_id", "fecha_prestamo", "fecha_limite", "estado", "libros"],
    "properties": {
        "id": {"bsonType": "string", "pattern": PATRON_ID_PRESTAMO},
        "persona_id": {"bsonType": "string", "pattern": PATRON_ID_PERSONA},
        "fecha_prestamo": {"bsonType": "date"},
        "fecha_limite": {"bsonType": "date"},
        "estado": {"bsonType": "string", "enum": ESTADOS_PRESTAMO},
        "libros": {"bsonType": "array", "minItems": 1, "maxItems": config.MAX_LIBROS_POR_PERSONA,
                   "items": ESQUEMA_ELEMENTO_PRESTAMO},
    },
}

ESQUEMA_CONTADORES = {
    "bsonType": "object",
    "required": ["_id", "valor"],
    "properties": {
        "_id": {"bsonType": "string", "enum": NOMBRES_CONTADORES},
        "valor": {"bsonType": ["int", "long"], "minimum": 1},
    },
}

ESQUEMA_META = {
    "bsonType": "object",
    "required": ["_id", "aplicacion", "version_esquema", "creada", "actualizada"],
    "properties": {
        "_id": {"bsonType": "string", "enum": [ID_META]},
        "aplicacion": {"bsonType": "string", "enum": [NOMBRE_APLICACION]},
        "version_esquema": {"bsonType": "int", "minimum": 1},
        "creada": {"bsonType": "date"},
        "actualizada": {"bsonType": "date"},
    },
}

ESQUEMAS = {
    COLECCION_LIBROS: ESQUEMA_LIBROS,
    COLECCION_PERSONAS: ESQUEMA_PERSONAS,
    COLECCION_PRESTAMOS: ESQUEMA_PRESTAMOS,
    COLECCION_CONTADORES: ESQUEMA_CONTADORES,
    COLECCION_META: ESQUEMA_META,
}

class Indice(NamedTuple):
    nombre: str
    campo: str
    unico: bool


class IndiceRetirado(NamedTuple):
    """Índice que creó una versión anterior del esquema. Se retira si la base marca una versión menor que
    `retirado_en` y el índice coincide exactamente (nombre, campo y opción unique). Si no coincide, no es de la
    aplicación y no se toca."""
    nombre: str
    campo: str
    unico: bool
    retirado_en: int


# Los índices únicos indispensables para la integridad de los identificadores, más el índice normal de
# `isbn_normalizado` (D8): el ISBN identifica la edición y `id` el ejemplar, así que varios libros pueden compartir
# ISBN. Los índices de rendimiento (plan, sección 8) se crearán en la etapa 10, tras analizar las consultas reales.
INDICES = {
    COLECCION_LIBROS: [Indice("id_unico", "id", True), Indice("isbn_normalizado", "isbn_normalizado", False)],
    COLECCION_PERSONAS: [Indice("id_unico", "id", True), Indice("correo_hash_unico", "correo_hash", True)],
    COLECCION_PRESTAMOS: [Indice("id_unico", "id", True)],
}
INDICES_RETIRADOS = {
    COLECCION_LIBROS: [IndiceRetirado("isbn_normalizado_unico", "isbn_normalizado", True, retirado_en=2)],
}
CODIGO_INDICE_NO_ENCONTRADO = 27


class ErrorEsquema(ErrorMongo):
    """La base no está preparada o no se puede preparar sin una revisión manual."""


class BaseAjena(ErrorEsquema):
    """La base tiene colecciones que no creó esta aplicación: no se usa para no mezclar ni dañar datos."""


def validador(nombre: str) -> dict:
    return {"$jsonSchema": ESQUEMAS[nombre]}


def _canonico(valor) -> str:
    return json.dumps(valor, sort_keys=True, default=str)


def _opciones_actuales(db: Database) -> dict[str, dict]:
    return {c["name"]: c.get("options", {}) for c in db.list_collections()}


def _indices_actuales(db: Database, nombre: str) -> dict[str, dict]:
    return {i["name"]: i for i in db[nombre].list_indexes()}


def _validador_vigente(opciones: dict, nombre: str) -> bool:
    return (_canonico(opciones.get("validator")) == _canonico(validador(nombre))
            and opciones.get("validationLevel", "strict") == NIVEL_VALIDACION
            and opciones.get("validationAction", "error") == ACCION_VALIDACION)


def _misma_clave(info: dict, campo: str) -> bool:
    return list(info["key"].items()) == [(campo, 1)]


def _es_unico(info: dict) -> bool:
    return bool(info.get("unique", False))  # MongoDB omite la opción en los índices normales


def _misma_definicion(info: dict, indice: Indice | IndiceRetirado) -> bool:
    return _misma_clave(info, indice.campo) and _es_unico(info) == indice.unico


def _retirables(nombre: str, actuales: dict[str, dict], version_previa: int | None) -> list[str]:
    """Índices de una versión anterior del esquema que se pueden retirar sin riesgo (ver IndiceRetirado)."""
    if version_previa is None:
        return []
    return [r.nombre for r in INDICES_RETIRADOS.get(nombre, [])
            if version_previa < r.retirado_en and r.nombre in actuales and _misma_definicion(actuales[r.nombre], r)]


def _revisar_base(db: Database, opciones: dict[str, dict]) -> dict | None:
    """Protección ante bases ajenas. Regresa el documento meta (o None si la base está vacía)."""
    if not opciones:
        return None
    meta = db[COLECCION_META].find_one({"_id": ID_META}) if COLECCION_META in opciones else None
    if not meta or meta.get("aplicacion") != NOMBRE_APLICACION:
        raise BaseAjena(f"La base '{db.name}' tiene colecciones ({', '.join(sorted(opciones))}) y no tiene la marca "
                        "de esta aplicación. No se usa para no mezclar ni dañar datos ajenos; elige una base vacía.")
    if int(meta.get("version_esquema", 0)) > VERSION_ESQUEMA:
        raise ErrorEsquema(f"La base '{db.name}' tiene la versión de esquema {meta['version_esquema']}, más nueva "
                           f"que la de este código ({VERSION_ESQUEMA}). Actualiza la aplicación.")
    return meta


def _duplicados(db: Database, nombre: str, campo: str) -> int:
    """Cuántos valores de `campo` se repiten (un campo ausente cuenta como null). No regresa los valores."""
    tuberia = [{"$group": {"_id": f"${campo}", "n": {"$sum": 1}}}, {"$match": {"n": {"$gt": 1}}}, {"$count": "n"}]
    resultado = list(db[nombre].aggregate(tuberia))
    return resultado[0]["n"] if resultado else 0


def _revision_previa(db: Database, opciones: dict[str, dict], aceptar_incompatibles: bool,
                     version_previa: int | None) -> list[str]:
    """Problemas que impiden preparar la base sin destruir datos. No escribe nada."""
    problemas = []
    for nombre in ESQUEMAS:
        if nombre not in opciones:
            continue
        if not aceptar_incompatibles and not _validador_vigente(opciones[nombre], nombre):
            incompatibles = db[nombre].count_documents({"$nor": [validador(nombre)]})
            if incompatibles:
                problemas.append(f"{nombre}: {incompatibles} documento(s) existentes no cumplen el nuevo esquema.")
        actuales = _indices_actuales(db, nombre)
        retirables = _retirables(nombre, actuales, version_previa)
        vigentes = {n: i for n, i in actuales.items() if n not in retirables}
        for indice in INDICES.get(nombre, []):
            mismo_campo = [i for i in vigentes.values() if _misma_clave(i, indice.campo)]
            if indice.nombre in vigentes and not _misma_clave(vigentes[indice.nombre], indice.campo):
                problemas.append(f"{nombre}: ya existe un índice '{indice.nombre}' sobre otros campos.")
            elif any(_es_unico(i) != indice.unico for i in mismo_campo):
                # Un índice ajeno con otra opción unique: no se borra ni se cambia sin revisión manual.
                problemas.append(f"{nombre}: ya existe un índice {'no único' if indice.unico else 'único'} sobre "
                                 f"'{indice.campo}' que no creó esta versión de la aplicación.")
            elif not mismo_campo and indice.unico:
                repetidos = _duplicados(db, nombre, indice.campo)
                if repetidos:
                    problemas.append(f"{nombre}: {repetidos} valor(es) de '{indice.campo}' están repetidos o "
                                     "ausentes; el índice único no se puede crear.")
    return problemas


def preparar_base(db: Database, *, aceptar_incompatibles: bool = False) -> dict:
    """Crea o actualiza colecciones, validadores e índices. Requiere el rol "admin".

    Antes de escribir revisa todo (base ajena, duplicados, índices en conflicto y documentos que no cumplirían un
    validador nuevo); si algo impide continuar, lanza ErrorEsquema sin haber cambiado nada.
    """
    try:
        opciones = _opciones_actuales(db)
        meta = _revisar_base(db, opciones)
        version_previa = int(meta.get("version_esquema", 0)) if meta else None
        problemas = _revision_previa(db, opciones, aceptar_incompatibles, version_previa)
        if problemas:
            raise ErrorEsquema("No se preparó la base para no alterar datos existentes:\n- " + "\n- ".join(problemas))

        informe = {"base": db.name, "version_esquema": VERSION_ESQUEMA, "colecciones": {}, "indices": {}}
        creadas: set[str] = set()
        if meta is None:
            # Base vacía: se marca ANTES de crear lo demás, para que un fallo a mitad no la deje como "ajena" en el
            # siguiente intento. Un solo insert crea la colección y el documento; su validador se aplica abajo.
            ahora = ahora_utc()
            db[COLECCION_META].insert_one({"_id": ID_META, "aplicacion": NOMBRE_APLICACION,
                                           "version_esquema": VERSION_ESQUEMA, "creada": ahora, "actualizada": ahora})
            creadas.add(COLECCION_META)
            opciones = _opciones_actuales(db)

        for nombre in ESQUEMAS:
            if nombre not in opciones:
                try:
                    db.create_collection(nombre, validator=validador(nombre), validationLevel=NIVEL_VALIDACION,
                                         validationAction=ACCION_VALIDACION)
                    informe["colecciones"][nombre] = "creada"
                    continue
                except CollectionInvalid:  # otro proceso la creó entre la lectura y la escritura
                    opciones[nombre] = _opciones_actuales(db).get(nombre, {})
            if not _validador_vigente(opciones[nombre], nombre):
                db.command("collMod", nombre, validator=validador(nombre), validationLevel=NIVEL_VALIDACION,
                           validationAction=ACCION_VALIDACION)
                informe["colecciones"][nombre] = "creada" if nombre in creadas else "actualizada"
            else:
                informe["colecciones"][nombre] = "creada" if nombre in creadas else "sin_cambios"

        for nombre, indices in INDICES.items():
            actuales = _indices_actuales(db, nombre)
            retirables = _retirables(nombre, actuales, version_previa)
            vigentes = [i for n, i in actuales.items() if n not in retirables]
            for indice in indices:
                existente = any(_misma_definicion(i, indice) for i in vigentes)
                if not existente:
                    opciones_indice = {"unique": True} if indice.unico else {}
                    db[nombre].create_index([(indice.campo, 1)], name=indice.nombre, **opciones_indice)
                informe["indices"][f"{nombre}.{indice.nombre}"] = "sin_cambios" if existente else "creado"
            # Se retira DESPUÉS de crear el reemplazo (MongoDB admite ambos sobre la misma clave), así el campo nunca
            # queda sin índice. dropIndexes solo quita el índice: no toca ningún documento.
            for retirado in retirables:
                try:
                    db[nombre].drop_index(retirado)
                except OperationFailure as error:
                    if error.code != CODIGO_INDICE_NO_ENCONTRADO:  # otro proceso ya lo retiró
                        raise
                informe["indices"][f"{nombre}.{retirado}"] = "retirado"

        hubo_cambios = any(v != "sin_cambios" for v in [*informe["colecciones"].values(),
                                                         *informe["indices"].values()])
        if meta is None:
            informe["meta"] = "creada"
        elif hubo_cambios or meta.get("version_esquema") != VERSION_ESQUEMA:
            db[COLECCION_META].update_one({"_id": ID_META}, {"$set": {"version_esquema": VERSION_ESQUEMA,
                                                                      "actualizada": ahora_utc()}})
            informe["meta"] = "actualizada"
        else:
            informe["meta"] = "sin_cambios"
        informe["cambios"] = hubo_cambios or informe["meta"] != "sin_cambios"
        return informe
    except ErrorMongo:
        raise
    except PyMongoError as error:
        if getattr(error, "code", None) == CODIGO_NO_AUTORIZADO:
            raise ErrorPermisoMongo("Preparar la base requiere el usuario administrador (collMod y createIndex). "
                                    "Ejecuta: python migracion/preparar_mongodb.py") from error
        raise ErrorEsquema(f"No se pudo preparar la base '{db.name}' ({type(error).__name__}).") from error


def comprobar_esquema(db: Database) -> dict:
    """Revisión de solo lectura (sirve con el rol "app"): colecciones, validadores, índices y marca de la base."""
    try:
        return _comprobar(db)
    except PyMongoError as error:
        raise traducir_error(error) from error


def _comprobar(db: Database) -> dict:
    problemas: list[str] = []
    opciones = _opciones_actuales(db)
    meta = db[COLECCION_META].find_one({"_id": ID_META}) if COLECCION_META in opciones else None
    if not meta or meta.get("aplicacion") != NOMBRE_APLICACION:
        problemas.append("falta el documento meta de la aplicación")
    elif meta.get("version_esquema") != VERSION_ESQUEMA:
        problemas.append(f"versión de esquema {meta.get('version_esquema')} (se esperaba {VERSION_ESQUEMA})")
    colecciones = {}
    for nombre in ESQUEMAS:
        if nombre not in opciones:
            colecciones[nombre] = "falta"
            problemas.append(f"falta la colección {nombre}")
            continue
        vigente = _validador_vigente(opciones[nombre], nombre)
        colecciones[nombre] = "correcta" if vigente else "validador_distinto"
        if not vigente:
            problemas.append(f"el validador de {nombre} no coincide con el de este código")
        actuales = _indices_actuales(db, nombre)
        for indice in INDICES.get(nombre, []):
            if not any(_misma_definicion(i, indice) for i in actuales.values()):
                problemas.append(f"falta el índice {'único' if indice.unico else 'no único'} "
                                 f"{nombre}.{indice.campo}")
            if not indice.unico:
                bloqueantes = sorted(n for n, i in actuales.items() if _misma_clave(i, indice.campo) and _es_unico(i))
                if bloqueantes:
                    problemas.append(f"{nombre}.{indice.campo} tiene un índice único ({', '.join(bloqueantes)}) que "
                                     "impide repetir el valor; debe ser un índice normal")
    ajenas = sorted(set(opciones) - set(ESQUEMAS))
    return {"base": db.name, "ok": not problemas, "problemas": problemas, "colecciones": colecciones,
            "colecciones_ajenas": ajenas, "version_esquema": (meta or {}).get("version_esquema"),
            "meta_actualizada": (meta or {}).get("actualizada")}


def exigir_esquema(db: Database) -> dict:
    """Como `comprobar_esquema`, pero lanza ErrorEsquema si la base no está preparada."""
    estado = comprobar_esquema(db)
    if not estado["ok"]:
        raise ErrorEsquema(f"La base '{db.name}' no está preparada: {'; '.join(estado['problemas'])}. "
                           "Ejecuta: python migracion/preparar_mongodb.py")
    return estado
