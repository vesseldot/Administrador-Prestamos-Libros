"""Conexión a MongoDB, esquemas de las colecciones, índices y registro de actividad.

Los esquemas (`$jsonSchema`) y los índices se declaran aquí y se crean desde el
programa al arrancar: no hace falta configurar nada a mano en el manejador.

Colecciones:
  libros           ficha completa del libro (sin la sinopsis, que vive en Chroma)
  personas         datos personales cifrados y fotografía cifrada
  prestamos        préstamos activos y devueltos
  portadas         imagen de portada de cada libro
  actividad        bitácora de operaciones (solo identificadores)
  contadores       consecutivos para los ids de personas y préstamos
  sync_pendientes  libros cuya sincronización con Chroma quedó por revisar
"""
import logging
from datetime import datetime

from pymongo import ASCENDING, DESCENDING, IndexModel, MongoClient, ReturnDocument
from pymongo.errors import CollectionInvalid, PyMongoError
from pymongo.uri_parser import parse_uri

import config
from validaciones import TIPOS_PASTA, TIPOS_USUARIO

log = logging.getLogger("biblioteca")


class ErrorReplicaSet(Exception):
    """El servidor de MongoDB no es un replica set y no puede ejecutar transacciones."""


def marca_tiempo() -> str:
    return datetime.now().isoformat(timespec="seconds")


# --- Esquemas ---------------------------------------------------------------------------------------------

def _texto(maximo: int, minimo: int = 1) -> dict:
    return {"bsonType": "string", "minLength": minimo, "maxLength": maximo}


_FECHA_HORA = {"bsonType": "string", "pattern": r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}$"}
_CIFRADO = {"bsonType": "string", "pattern": r"^v2:[A-Za-z0-9_\-]+=*$",
            "description": "debe estar cifrado con AES-256-GCM (v2:...)"}

ESQUEMA_LIBROS = {
    "bsonType": "object",
    "required": ["_id", "isbn", "isbn_normalizado", "titulo", "autor", "anio", "editorial", "genero",
                 "tema", "idioma", "pasta", "paginas", "calificacion", "disponible"],
    "additionalProperties": False,
    "properties": {
        "_id": {"bsonType": "string", "pattern": "^[A-Za-z0-9_-]{1,40}$"},
        "isbn": _texto(20, 10),
        "isbn_normalizado": {"bsonType": "string", "pattern": "^([0-9]{9}[0-9X]|[0-9]{13})$"},
        "titulo": _texto(200),
        "autor": _texto(200),
        "anio": {"bsonType": "int", "minimum": 1, "maximum": 2100},
        "editorial": _texto(120),
        "genero": _texto(60),
        "tema": _texto(80),
        "idioma": {"bsonType": "string", "pattern": "^[a-z]{2,3}$"},
        "pasta": {"enum": TIPOS_PASTA},
        "paginas": {"bsonType": "int", "minimum": 1},
        "calificacion": {"bsonType": "double", "minimum": 0, "maximum": 5},
        "disponible": {"bsonType": "bool"},
        "fecha_alta": _FECHA_HORA,
        "fecha_actualizacion": _FECHA_HORA,
    },
}

CAMPOS_PERSONA_CIFRADOS = ["nombre", "apellido_paterno", "apellido_materno", "fecha_nacimiento",
                           "genero", "correo", "telefono", "calle_numero", "colonia", "ciudad",
                           "estado", "codigo_postal", "ocupacion"]

ESQUEMA_PERSONAS = {
    "bsonType": "object",
    "required": ["_id", *CAMPOS_PERSONA_CIFRADOS, "tipo_usuario", "correo_hash",
                 "acepta_aviso_privacidad", "fecha_aviso", "fecha_registro"],
    "additionalProperties": False,
    "properties": {
        "_id": {"bsonType": "string", "pattern": r"^P\d{4,}$"},
        **{campo: _CIFRADO for campo in CAMPOS_PERSONA_CIFRADOS},
        "tipo_usuario": {"enum": TIPOS_USUARIO},
        "correo_hash": {"bsonType": "string", "pattern": "^[0-9a-f]{64}$"},
        "acepta_aviso_privacidad": {"enum": [True]},
        "fecha_aviso": _FECHA_HORA,
        "fecha_registro": _FECHA_HORA,
        "fecha_actualizacion": _FECHA_HORA,
        "fotografia": {"bsonType": "binData", "description": "JPEG cifrado con AES-256-GCM"},
        "operaciones_prestamo": {"bsonType": ["int", "long"], "minimum": 0},
    },
}

ESQUEMA_PRESTAMOS = {
    "bsonType": "object",
    "required": ["_id", "persona_id", "libro_id", "titulo", "autor", "fecha_prestamo", "fecha_limite",
                 "fecha_devolucion", "estado"],
    "additionalProperties": False,
    "properties": {
        "_id": {"bsonType": "string", "pattern": r"^PR\d{6,}$"},
        "persona_id": {"bsonType": "string"},
        "libro_id": {"bsonType": "string"},
        "titulo": {"bsonType": "string"},
        "autor": {"bsonType": "string"},
        "fecha_prestamo": _FECHA_HORA,
        "fecha_limite": {"bsonType": "string", "pattern": r"^\d{4}-\d{2}-\d{2}$"},
        "fecha_devolucion": {"bsonType": "string"},
        "estado": {"enum": ["activo", "devuelto"]},
    },
}

ESQUEMAS = {"libros": ESQUEMA_LIBROS, "personas": ESQUEMA_PERSONAS, "prestamos": ESQUEMA_PRESTAMOS}
COLECCIONES = ["libros", "personas", "prestamos", "portadas", "actividad", "contadores", "sync_pendientes"]

# --- Índices ----------------------------------------------------------------------------------------------

INDICES = {
    "libros": [
        # Alta y actualización comprueban que el ISBN no esté repetido.
        IndexModel([("isbn_normalizado", ASCENDING)], name="ux_libros_isbn", unique=True),
        # Filtro del catálogo por género, y por género + año.
        IndexModel([("genero", ASCENDING), ("anio", ASCENDING)], name="ix_libros_genero_anio"),
        # Filtro del catálogo solo por año.
        IndexModel([("anio", ASCENDING)], name="ix_libros_anio"),
    ],
    "personas": [
        # El correo está cifrado: la unicidad se comprueba sobre su HMAC.
        IndexModel([("correo_hash", ASCENDING)], name="ux_personas_correo", unique=True),
    ],
    "prestamos": [
        # Préstamos activos e historial de una persona; también lo usa el $lookup.
        IndexModel([("persona_id", ASCENDING), ("estado", ASCENDING)], name="ix_prestamos_persona_estado"),
        # Impide que un libro tenga dos préstamos activos y localiza quién lo tiene.
        IndexModel([("libro_id", ASCENDING)], name="ux_prestamos_libro_activo", unique=True,
                   partialFilterExpression={"estado": "activo"}),
        # Lista general de préstamos activos, ya ordenada por persona y fecha.
        IndexModel([("estado", ASCENDING), ("persona_id", ASCENDING), ("fecha_prestamo", ASCENDING)],
                   name="ix_prestamos_estado"),
    ],
}


# --- Conexión ---------------------------------------------------------------------------------------------

def conectar_mongo(uri: str | None = None) -> MongoClient:
    """Abre el cliente y comprueba que el servidor responde."""
    cliente = MongoClient(uri or config.MONGO_URI, appname="biblioteca",
                          serverSelectionTimeoutMS=config.MONGO_TIMEOUT_SEGUNDOS * 1000,
                          connectTimeoutMS=config.MONGO_TIMEOUT_SEGUNDOS * 1000)
    cliente.admin.command("ping")
    return cliente


def direccion_segura(uri: str | None = None) -> str:
    """Servidores de la URI sin usuario ni contraseña, para mostrarlos en pantalla."""
    try:
        nodos = parse_uri(uri or config.MONGO_URI, validate=False)["nodelist"]
        return ", ".join(f"{host}:{puerto}" for host, puerto in nodos)
    except (PyMongoError, ValueError):
        return "(URI no reconocida)"


def verificar_replica_set(cliente: MongoClient):
    """Las transacciones de préstamo exigen un replica set con un primario."""
    estado = cliente.admin.command("hello")
    if not estado.get("setName") and estado.get("msg") != "isdbgrid":
        raise ErrorReplicaSet(
            "El servidor de MongoDB no está configurado como replica set, así que no admite "
            "transacciones.\n\nCon Docker:  docker compose up -d\nSin Docker: inicia mongod con "
            "--replSet rs0 y ejecuta rs.initiate() una vez (ver README.md).")
    if not estado.get("isWritablePrimary") and estado.get("msg") != "isdbgrid":
        raise ErrorReplicaSet("El replica set todavía no tiene un nodo primario. Espera unos segundos "
                              "y vuelve a intentarlo.")


def preparar_base(db):
    """Crea las colecciones con su esquema y los índices. Se puede ejecutar las veces que sea."""
    existentes = set(db.list_collection_names())
    for nombre in COLECCIONES:
        opciones = {}
        if nombre in ESQUEMAS:
            opciones = {"validator": {"$jsonSchema": ESQUEMAS[nombre]},
                        "validationLevel": "strict", "validationAction": "error"}
        if nombre not in existentes:
            try:
                db.create_collection(nombre, **opciones)
                continue
            except CollectionInvalid:
                pass
        if opciones:
            db.command("collMod", nombre, **opciones)
    for nombre, indices in INDICES.items():
        db[nombre].create_indexes(indices)


def siguiente_numero(db, nombre: str, sesion=None) -> int:
    contador = db.contadores.find_one_and_update(
        {"_id": nombre}, {"$inc": {"valor": 1}}, upsert=True,
        return_document=ReturnDocument.AFTER, session=sesion)
    return contador["valor"]


class RegistroActividad:
    """Bitácora de eventos recientes. Solo guarda identificadores, nunca datos personales."""

    def __init__(self, db, maximo: int = config.MAX_EVENTOS_ACTIVIDAD):
        self.coleccion = db.actividad
        self.maximo = maximo

    def registrar(self, tipo: str, descripcion: str, **referencias):
        evento = {"fecha": marca_tiempo(), "tipo": tipo, "descripcion": descripcion, "refs": referencias}
        try:
            self.coleccion.insert_one(evento)
            sobrantes = [d["_id"] for d in
                         self.coleccion.find({}, {"_id": 1}).sort("_id", DESCENDING).skip(self.maximo)]
            if sobrantes:
                self.coleccion.delete_many({"_id": {"$in": sobrantes}})
        except PyMongoError as error:
            log.warning("No se pudo registrar el evento de actividad %s (%s)", tipo, type(error).__name__)

    def recientes(self, cantidad: int = 20) -> list[dict]:
        return list(self.coleccion.find({}, {"_id": 0}).sort("_id", DESCENDING).limit(cantidad))
