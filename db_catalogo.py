"""Catálogo de libros en MongoDB: la ficha completa de cada libro.

El identificador del libro es el `_id` del documento y es el puente con ChromaDB.
La sinopsis no se guarda aquí: vive en Chroma convertida en vector.
"""
from pymongo.errors import DuplicateKeyError

from db_mongo import marca_tiempo
from validaciones import CAMPOS_METADATOS_LIBRO, clave_natural, normalizar_isbn

CAMPOS_ENTEROS = ("anio", "paginas")


def _documento(libro: dict) -> dict:
    """Convierte un libro validado en el documento que exige el esquema (con sus tipos)."""
    documento = {campo: libro[campo] for campo in CAMPOS_METADATOS_LIBRO}
    for campo in CAMPOS_ENTEROS:
        documento[campo] = int(documento[campo])
    documento["calificacion"] = float(documento["calificacion"])
    documento["disponible"] = bool(documento["disponible"])
    documento["isbn_normalizado"] = normalizar_isbn(libro["isbn"])
    return documento


def _libro(documento: dict) -> dict:
    libro = dict(documento)
    libro["id"] = libro.pop("_id")
    libro.pop("isbn_normalizado", None)
    return libro


class CatalogoMongo:
    def __init__(self, db):
        self.db = db
        self.coleccion = db.libros

    def existe(self, libro_id: str) -> bool:
        return self.coleccion.count_documents({"_id": libro_id}, limit=1) > 0

    def dueno_isbn(self, isbn: str) -> str | None:
        documento = self.coleccion.find_one({"isbn_normalizado": normalizar_isbn(isbn)}, {"_id": 1})
        return documento["_id"] if documento else None

    def obtener(self, libro_id: str) -> dict | None:
        documento = self.coleccion.find_one({"_id": libro_id})
        return _libro(documento) if documento else None

    def obtener_varios(self, ids: list[str]) -> dict[str, dict]:
        if not ids:
            return {}
        return {d["_id"]: _libro(d) for d in self.coleccion.find({"_id": {"$in": list(ids)}})}

    def ids(self) -> list[str]:
        return sorted((d["_id"] for d in self.coleccion.find({}, {"_id": 1})), key=clave_natural)

    def buscar(self, filtro: dict | None = None) -> list[dict]:
        """Consulta con `find`, en orden natural por id (libro9 antes que libro10)."""
        libros = [_libro(d) for d in self.coleccion.find(filtro or {})]
        return sorted(libros, key=lambda libro: clave_natural(libro["id"]))

    def listar(self) -> list[dict]:
        return self.buscar()

    def contar(self) -> int:
        return self.coleccion.count_documents({})

    def contar_disponibles(self) -> int:
        return self.coleccion.count_documents({"disponible": True})

    def _error_duplicado(self, libro: dict) -> ValueError:
        dueno = self.dueno_isbn(libro["isbn"])
        if dueno and dueno != libro["id"]:
            return ValueError(f"El ISBN {libro['isbn']} ya pertenece al libro '{dueno}'.")
        return ValueError(f"Ya existe un libro con id '{libro['id']}'.")

    def guardar(self, libro: dict, nuevo: bool):
        documento = _documento(libro)
        documento["fecha_actualizacion"] = marca_tiempo()
        try:
            if nuevo:
                documento.update(_id=libro["id"], fecha_alta=documento["fecha_actualizacion"])
                self.coleccion.insert_one(documento)
            elif not self.coleccion.update_one({"_id": libro["id"]}, {"$set": documento}).matched_count:
                raise ValueError(f"No existe el libro '{libro['id']}'.")
        except DuplicateKeyError as error:
            raise self._error_duplicado(libro) from error

    def guardar_lote(self, libros: list[dict]):
        """Alta masiva de libros ya validados: se insertan todos o ninguno (transacción)."""
        ahora = marca_tiempo()
        documentos = [{"_id": libro["id"], **_documento(libro), "fecha_alta": ahora,
                       "fecha_actualizacion": ahora} for libro in libros]
        with self.db.client.start_session() as sesion:
            sesion.with_transaction(lambda s: self.coleccion.insert_many(documentos, session=s))

    def eliminar(self, libro_id: str):
        self.coleccion.delete_one({"_id": libro_id})
