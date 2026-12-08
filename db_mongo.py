"""Conexión centralizada a MongoDB con PyMongo (capa documental que sustituirá a Redis).

- Credenciales: se leen de `config.ARCHIVO_CREDENCIALES_MONGODB` (secrets/mongodb_biblioteca.json, excluido de Git),
  el archivo que crea una sola vez `migracion/inicializar_mongodb.py`. Nunca se escriben en el código, en `.env`, en
  los mensajes de error ni en el registro. El usuario y la contraseña se pasan a PyMongo como argumentos, no dentro de
  una URI, para que no aparezcan en ningún texto.
- Roles: "app" (`app_biblioteca`, readWrite) para la operación normal; "admin" (`admin_biblioteca`) solo para preparar
  colecciones, validadores e índices (`esquemas_mongo.preparar_base`), que exigen `collMod`.
- Replica set obligatorio (`rs0`): las transacciones de MongoDB no funcionan en un servidor independiente. La lectura
  es siempre del primario y la escritura se confirma por mayoría.

Todavía no lo usa `ServicioBiblioteca`: la aplicación sigue con Redis hasta la etapa de integración.
"""
from __future__ import annotations

import json
import logging
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date, datetime, time, timezone
from pathlib import Path
from typing import TypeVar

from pymongo import MongoClient, ReadPreference, ReturnDocument
from pymongo.client_session import ClientSession
from pymongo.database import Database
from pymongo.errors import (BulkWriteError, ConfigurationError, ConnectionFailure, OperationFailure, PyMongoError,
                            WriteError)
from pymongo.read_concern import ReadConcern
from pymongo.write_concern import WriteConcern

import config

log = logging.getLogger("biblioteca")

ROLES = ("app", "admin")
CLAVES_CONEXION = ("host", "puerto", "replica_set", "base", "auth_source")
# Base desechable que app_biblioteca ya tiene autorizada (migracion/inicializar_mongodb.BASES_APLICACION). La usan el
# verificador de la etapa 2 y las pruebas de integración; nunca guarda datos del proyecto.
BASE_VERIFICACION = "biblioteca_verificacion"

COLECCION_LIBROS = "libros"
COLECCION_PERSONAS = "personas"
COLECCION_PRESTAMOS = "prestamos"
COLECCION_CONTADORES = "contadores"
COLECCION_META = "meta"

CODIGO_NO_AUTORIZADO = 13
CODIGO_AUTENTICACION_FALLIDA = 18
CODIGO_VALIDACION_DOCUMENTO = 121
CODIGO_LLAVE_DUPLICADA = 11000
# Errores que `with_transaction` reintenta: no se traducen mientras haya una transacción abierta por quien llama.
ETIQUETAS_TRANSACCION = ("TransientTransactionError", "UnknownTransactionCommitResult")

T = TypeVar("T")


class ErrorMongo(Exception):
    """Error de la capa MongoDB con un mensaje apto para el usuario (sin secretos ni datos personales)."""


class ErrorConfiguracionMongo(ErrorMongo):
    """Falta el archivo de credenciales o su contenido no es válido."""


class ErrorConexionMongo(ErrorMongo):
    """El servidor no responde, no forma el replica set esperado o la conexión ya se cerró."""


class ErrorAutenticacionMongo(ErrorMongo):
    """MongoDB rechazó el usuario o la contraseña."""


class ErrorPermisoMongo(ErrorMongo):
    """El usuario autenticado no tiene permiso para la operación (código 13, Unauthorized)."""


class DocumentoRechazado(ErrorMongo):
    """El validador $jsonSchema rechazó un documento (código 121). Indica un fallo de programación: Python valida antes."""

    def __init__(self, coleccion: str, campos: list[str]):
        self.coleccion = coleccion
        self.campos = campos
        detalle = f" (campos: {', '.join(campos)})" if campos else ""
        super().__init__(f"MongoDB rechazó un documento de '{coleccion}' por su esquema{detalle}.")


@dataclass(frozen=True)
class ConfiguracionMongo:
    """Datos de conexión de un rol. La contraseña no aparece en `repr()` ni en `str()`."""

    host: str
    puerto: int
    replica_set: str
    base: str
    auth_source: str
    rol: str
    usuario: str
    contrasena: str = field(repr=False)
    timeout_ms: int = 5000

    @property
    def destino(self) -> str:
        return f"{self.host}:{self.puerto} (replica set {self.replica_set})"

    def uri_sin_credenciales(self) -> str:
        """URI documental, sin usuario ni contraseña."""
        return (f"mongodb://{self.host}:{self.puerto}/{self.base}"
                f"?replicaSet={self.replica_set}&authSource={self.auth_source}")


def cargar_configuracion(rol: str = "app", ruta: Path | str | None = None,
                         timeout_segundos: int | None = None) -> ConfiguracionMongo:
    """Lee los datos de conexión del rol indicado desde el archivo de credenciales."""
    if rol not in ROLES:
        raise ValueError(f"Rol de MongoDB desconocido: {rol!r}. Opciones: {', '.join(ROLES)}.")
    ruta = Path(ruta or config.ARCHIVO_CREDENCIALES_MONGODB)
    if not ruta.exists():
        raise ErrorConfiguracionMongo(
            f"No existe el archivo de credenciales de MongoDB ({ruta.name}) en la carpeta de secretos. "
            "Se crea una sola vez con: python migracion/inicializar_mongodb.py")
    try:
        datos = json.loads(ruta.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        # Sin encadenar la excepción original: JSONDecodeError guarda el contenido completo del archivo.
        raise ErrorConfiguracionMongo(f"No se pudo leer {ruta.name} como JSON válido.") from None
    if not isinstance(datos, dict):
        raise ErrorConfiguracionMongo(f"{ruta.name} no tiene el formato esperado.")
    cuenta = datos.get(rol) if isinstance(datos.get(rol), dict) else {}
    faltan = [clave for clave in CLAVES_CONEXION if not datos.get(clave)]
    faltan += [f"{rol}.{clave}" for clave in ("usuario", "contrasena") if not cuenta.get(clave)]
    if faltan:
        raise ErrorConfiguracionMongo(f"Faltan datos en {ruta.name}: {', '.join(faltan)}.")
    try:
        puerto = int(datos["puerto"])
    except (TypeError, ValueError):
        raise ErrorConfiguracionMongo(f"El puerto de {ruta.name} no es un número entero.") from None
    segundos = timeout_segundos or config.MONGODB_TIMEOUT_SEGUNDOS
    return ConfiguracionMongo(host=str(datos["host"]), puerto=puerto, replica_set=str(datos["replica_set"]),
                              base=str(datos["base"]), auth_source=str(datos["auth_source"]), rol=rol,
                              usuario=str(cuenta["usuario"]), contrasena=str(cuenta["contrasena"]),
                              timeout_ms=segundos * 1000)


def crear_cliente(cfg: ConfiguracionMongo) -> MongoClient:
    """Cliente de PyMongo para el replica set: lectura del primario, escritura por mayoría y fechas con zona UTC."""
    return MongoClient(host=cfg.host, port=cfg.puerto, replicaSet=cfg.replica_set,
                       username=cfg.usuario, password=cfg.contrasena, authSource=cfg.auth_source,
                       serverSelectionTimeoutMS=cfg.timeout_ms, connectTimeoutMS=cfg.timeout_ms,
                       readPreference="primary", w="majority", retryWrites=True, retryReads=True,
                       tz_aware=True, appname="biblioteca")


def traducir_error(error: Exception, cfg: ConfiguracionMongo | None = None, coleccion: str = "") -> ErrorMongo:
    """Convierte una excepción de PyMongo en un ErrorMongo con un mensaje claro, sin secretos ni valores de datos."""
    if isinstance(error, ErrorMongo):
        return error
    usuario = cfg.usuario if cfg else "de la aplicación"
    if es_rechazo_de_esquema(error):
        return DocumentoRechazado(coleccion or "(desconocida)", campos_rechazados(error))
    if isinstance(error, OperationFailure) and error.code == CODIGO_AUTENTICACION_FALLIDA:
        return ErrorAutenticacionMongo(
            f"MongoDB rechazó las credenciales del usuario {usuario}"
            f"{f' (authSource={cfg.auth_source})' if cfg else ''}. "
            f"Revisa {Path(config.ARCHIVO_CREDENCIALES_MONGODB).name} en la carpeta de secretos.")
    if isinstance(error, OperationFailure) and error.code == CODIGO_NO_AUTORIZADO:
        return ErrorPermisoMongo(f"El usuario {usuario} no tiene permiso para esta operación en MongoDB.")
    if isinstance(error, ConnectionFailure):
        destino = f"en {cfg.destino} en {cfg.timeout_ms // 1000} s" if cfg else "a tiempo"
        return ErrorConexionMongo(
            f"No se pudo comunicar con MongoDB {destino}. Verifica que el servicio MongoDB-Biblioteca esté en "
            "ejecución y que el nombre del replica set sea el correcto.")
    if isinstance(error, ConfigurationError):
        return ErrorConfiguracionMongo(f"Configuración de MongoDB no válida ({type(error).__name__}).")
    return ErrorMongo(f"Error de MongoDB ({type(error).__name__}).")


@contextmanager
def operacion_mongo(coleccion: str) -> Iterator[None]:
    """Traduce los errores de PyMongo de una operación de repositorio a ErrorMongo.

    Los errores de escritura se relanzan SIN encadenar la excepción original: su texto y `details` pueden incluir
    valores del documento (`errInfo.consideredValue`, `op`, la llave duplicada), y un registro con la traza completa
    los copiaría a biblioteca.log. Solo se registran la colección, el código y los nombres de los campos.
    """
    try:
        yield
    except ErrorMongo:
        raise
    except PyMongoError as error:
        if any(error.has_error_label(etiqueta) for etiqueta in ETIQUETAS_TRANSACCION):
            raise  # dentro de la transacción de quien llama: with_transaction necesita el error original para reintentar
        if isinstance(error, (WriteError, BulkWriteError)):
            traducido = traducir_error(error, coleccion=coleccion)
            log.error("MongoDB rechazó una escritura en %s (%s)", coleccion, traducido)
            raise traducido from None
        traducido = traducir_error(error, coleccion=coleccion)
        log.warning("Error de MongoDB en %s (%s)", coleccion, type(error).__name__)
        raise traducido from error


def en_transaccion(db: Database, funcion: Callable[[ClientSession], T], session: ClientSession | None = None) -> T:
    """Ejecuta `funcion(session)` en una transacción (lectura snapshot, escritura por mayoría, primario).

    Si ya se recibe una sesión, la función se ejecuta dentro de la transacción de quien llama. `with_transaction`
    reintenta los errores transitorios, así que la función no debe tener efectos fuera de MongoDB.
    """
    if session is not None:
        return funcion(session)
    with db.client.start_session() as sesion:
        return sesion.with_transaction(funcion, read_concern=ReadConcern("snapshot"),
                                       write_concern=WriteConcern("majority"),
                                       read_preference=ReadPreference.PRIMARY)


class ConexionMongo:
    """Un cliente de PyMongo, la base de trabajo, la verificación de disponibilidad y el cierre.

    Uso:
        with ConexionMongo() as conexion:          # rol "app" y la base del archivo de credenciales
            conexion.verificar()
            catalogo = CatalogoMongo(conexion.db)
    """

    def __init__(self, cfg: ConfiguracionMongo | None = None, *, rol: str = "app", base: str | None = None):
        self.cfg = cfg or cargar_configuracion(rol)
        self.nombre_base = base or self.cfg.base
        self._cliente: MongoClient | None = crear_cliente(self.cfg)

    @property
    def cerrada(self) -> bool:
        return self._cliente is None

    @property
    def cliente(self) -> MongoClient:
        if self._cliente is None:
            raise ErrorConexionMongo("La conexión con MongoDB ya se cerró.")
        return self._cliente

    @property
    def db(self) -> Database:
        return self.cliente[self.nombre_base]

    def verificar(self) -> dict:
        """Comprueba el replica set, que el nodo sea primario y que una consulta autenticada funcione."""
        try:
            hola = self.cliente.admin.command("hello")
            colecciones = self.db.list_collection_names()  # consulta real: exige autenticación y permiso de lectura
        except PyMongoError as error:
            raise traducir_error(error, self.cfg) from error
        if hola.get("setName") != self.cfg.replica_set:
            raise ErrorConexionMongo(f"El servidor {self.cfg.host}:{self.cfg.puerto} no pertenece al replica set "
                                     f"{self.cfg.replica_set} (setName={hola.get('setName')!r}).")
        if not hola.get("isWritablePrimary"):
            raise ErrorConexionMongo(f"El nodo {hola.get('me')} no es el primario del replica set.")
        return {"replica_set": hola["setName"], "primario": hola.get("primary"), "usuario": self.cfg.usuario,
                "base": self.nombre_base, "colecciones": sorted(colecciones)}

    def disponible(self) -> bool:
        try:
            self.cliente.admin.command("ping")
            return True
        except (PyMongoError, ErrorMongo) as error:
            log.warning("MongoDB no disponible (%s)", type(error).__name__)
            return False

    def cerrar(self):
        if self._cliente is not None:
            self._cliente.close()
            self._cliente = None

    def __enter__(self) -> "ConexionMongo":
        return self

    def __exit__(self, *excepcion):
        self.cerrar()

    def __repr__(self) -> str:
        return (f"ConexionMongo({self.cfg.usuario}@{self.cfg.destino}, base={self.nombre_base}, "
                f"cerrada={self.cerrada})")


def siguiente_valor(db: Database, nombre: str, session=None) -> int:
    """Siguiente número del contador `nombre` (persona, prestamo), atómico con find_one_and_update + $inc."""
    documento = db[COLECCION_CONTADORES].find_one_and_update(
        {"_id": nombre}, {"$inc": {"valor": 1}}, upsert=True, return_document=ReturnDocument.AFTER, session=session)
    return documento["valor"]


def _errores_de_escritura(error: Exception) -> list[dict]:
    """Los errores individuales de un WriteError (uno) o de un BulkWriteError (`writeErrors`)."""
    if isinstance(error, BulkWriteError):
        return list((error.details or {}).get("writeErrors") or [])
    if isinstance(error, WriteError):
        return [{"code": error.code, **(error.details or {})}]
    return []


def campos_rechazados(error: Exception) -> list[str]:
    """Nombres de los campos que incumplen el esquema según `errInfo` (sin valores, que pueden ser datos)."""
    campos: list[str] = []

    def recorrer(nodo):
        if isinstance(nodo, dict):
            if isinstance(nodo.get("propertyName"), str):
                campos.append(nodo["propertyName"])
            for faltante in nodo.get("missingProperties") or []:
                campos.append(str(faltante))
            for valor in nodo.values():
                recorrer(valor)
        elif isinstance(nodo, list):
            for valor in nodo:
                recorrer(valor)

    for detalle in _errores_de_escritura(error):
        recorrer(detalle.get("errInfo"))  # solo errInfo: `op` contiene el documento completo
    return list(dict.fromkeys(campos))


def es_rechazo_de_esquema(error: Exception) -> bool:
    return any(d.get("code") == CODIGO_VALIDACION_DOCUMENTO for d in _errores_de_escritura(error))


def campo_duplicado(error: Exception) -> str | None:
    """Campo del índice único que provocó un error 11000 (de `keyPattern`), sin el valor repetido."""
    for detalle in _errores_de_escritura(error):
        if detalle.get("code") == CODIGO_LLAVE_DUPLICADA:
            return next(iter(detalle.get("keyPattern") or {}), None)
    return None


# ---------------------------------------------------------------------------------------------------------------
# Fechas. MongoDB guarda los instantes en UTC; la API de la aplicación usa textos ISO en hora local, como con Redis.
# ---------------------------------------------------------------------------------------------------------------

def ahora_utc() -> datetime:
    # MongoDB guarda milisegundos: se trunca para que lo escrito y lo leído coincidan exactamente.
    momento = datetime.now(timezone.utc)
    return momento.replace(microsecond=momento.microsecond // 1000 * 1000)


def a_texto_local(momento: datetime | None) -> str:
    """Instante → 'AAAA-MM-DDTHH:MM:SS' en hora local (el formato de `db_redis.marca_tiempo`)."""
    if momento is None:
        return ""
    if momento.tzinfo is None:
        momento = momento.replace(tzinfo=timezone.utc)
    return momento.astimezone().replace(tzinfo=None).isoformat(timespec="seconds")


def desde_texto_local(texto: str) -> datetime:
    """'AAAA-MM-DDTHH:MM:SS' en hora local → instante UTC (inverso de `a_texto_local`)."""
    momento = datetime.fromisoformat(texto)
    if momento.tzinfo is None:
        momento = momento.astimezone()
    return momento.astimezone(timezone.utc)


def fecha_calendario(dia: date) -> datetime:
    """Un día del calendario (p. ej., la fecha límite) se guarda como date de MongoDB a las 00:00 UTC."""
    return datetime.combine(dia, time.min, tzinfo=timezone.utc)


def a_texto_fecha(momento: datetime | None) -> str:
    """Inverso de `fecha_calendario`: 'AAAA-MM-DD' (sin convertir a hora local, para no cambiar de día)."""
    if momento is None:
        return ""
    if momento.tzinfo is not None:
        momento = momento.astimezone(timezone.utc)
    return momento.date().isoformat()
