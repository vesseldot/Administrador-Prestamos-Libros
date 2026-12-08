"""Catálogo de libros en MongoDB (colección `libros`): metadatos y disponibilidad.

Misma interfaz que `db_catalogo.CatalogoRedis` (para que el servicio pueda cambiar de repositorio sin tocar la API
de la interfaz), más los filtros por género, año y disponibilidad y la actualización parcial de metadatos.

- La sinopsis NO se guarda aquí: vive en ChromaDB (decisión D2; el validador rechaza el campo `sinopsis`).
- La búsqueda semántica sigue siendo de ChromaDB; este módulo no hace búsquedas de texto.
- Decisión D8: `isbn` se guarda tal como lo escribió el operador (con guiones) y `isbn_normalizado` (solo dígitos y
  X) es un campo auxiliar que calcula Python para buscar y comparar. Su índice NO es único: el ISBN identifica la
  edición y `id` el ejemplar, así que varios ejemplares pueden compartir ISBN. Solo `id` es único.
- `isbn_normalizado` nunca sale en los diccionarios de la API (los que consume la interfaz).
- Las fechas técnicas son `date` de MongoDB (UTC); la API las devuelve como texto ISO local, igual que con Redis.
"""
from __future__ import annotations

import re
from datetime import datetime

from pymongo import ReturnDocument
from pymongo.client_session import ClientSession
from pymongo.collection import Collection
from pymongo.database import Database
from pymongo.errors import BulkWriteError, DuplicateKeyError

from db_mongo import (COLECCION_LIBROS, a_texto_local, ahora_utc, campo_duplicado, desde_texto_local,
                      en_transaccion, operacion_mongo)
from esquemas_mongo import PATRON_ISBN, PATRON_ISBN_NORMALIZADO
from validaciones import CAMPOS_METADATOS_LIBRO, clave_natural, isbn_valido, normalizar_isbn, validar_libro

CAMPOS_FECHA = ("fecha_alta", "fecha_actualizacion")
# Proyección de lectura: la API no expone el _id interno ni el ISBN normalizado (como CatalogoRedis).
PROYECCION = {"_id": 0, "isbn_normalizado": 0}
# validar_libro exige la sinopsis porque valida el formulario completo; aquí solo se guardan los metadatos.
SINOPSIS_EN_CHROMA = "(la sinopsis se guarda en ChromaDB)"
RE_ISBN = re.compile(PATRON_ISBN)
RE_ISBN_NORMALIZADO = re.compile(PATRON_ISBN_NORMALIZADO)


def calcular_isbn_normalizado(isbn: str) -> str:
    """ISBN sin guiones ni espacios (X en mayúscula), validado en Python antes de llegar a MongoDB.

    Exige lo mismo que el validador del servidor: el ISBN original solo con dígitos, X, guiones o espacios, y el
    normalizado con 10 o 13 caracteres; además, el dígito de control (que MongoDB no puede comprobar).
    """
    texto = str(isbn or "").strip()
    if not RE_ISBN.fullmatch(texto) or not isbn_valido(texto):
        raise ValueError(f"ISBN inválido: '{texto}'. Debe ser ISBN-10 o ISBN-13 con dígito de control correcto.")
    normalizado = normalizar_isbn(texto)
    if not RE_ISBN_NORMALIZADO.fullmatch(normalizado):  # defensa: isbn_valido ya lo garantiza
        raise ValueError(f"ISBN inválido: '{texto}'.")
    return normalizado


def preparar_documento(libro: dict) -> dict:
    """Valida los metadatos con `validar_libro` y arma el documento BSON (sin sinopsis ni fechas)."""
    limpio, errores = validar_libro({**libro, "sinopsis": libro.get("sinopsis") or SINOPSIS_EN_CHROMA})
    if errores:
        raise ValueError("\n".join(errores))
    documento = {"id": limpio["id"]}
    documento.update({campo: limpio[campo] for campo in CAMPOS_METADATOS_LIBRO})  # `isbn` sin cambios de formato
    documento["isbn_normalizado"] = calcular_isbn_normalizado(limpio["isbn"])
    return documento


def a_api(documento: dict) -> dict:
    """Documento de MongoDB → diccionario con los tipos que devuelve CatalogoRedis."""
    libro = {c: v for c, v in documento.items() if c not in PROYECCION}
    for campo in CAMPOS_FECHA:
        if isinstance(libro.get(campo), datetime):
            libro[campo] = a_texto_local(libro[campo])
    return libro


class CatalogoMongo:
    def __init__(self, db: Database):
        self.db = db
        self.coleccion: Collection = db[COLECCION_LIBROS]

    # ---------------------------------------------------------------- consultas
    def existe(self, libro_id: str) -> bool:
        with operacion_mongo(COLECCION_LIBROS):
            return self.coleccion.count_documents({"id": libro_id}, limit=1) == 1

    def ids_por_isbn(self, isbn: str) -> list[str]:
        """Ids de los ejemplares de una edición (el ISBN se acepta con o sin guiones), en orden natural."""
        with operacion_mongo(COLECCION_LIBROS):
            documentos = self.coleccion.find({"isbn_normalizado": normalizar_isbn(isbn)}, {"_id": 0, "id": 1})
            return sorted((d["id"] for d in documentos), key=clave_natural)

    def buscar_por_isbn(self, isbn: str) -> list[dict]:
        """Fichas de los ejemplares de una edición, en orden natural (sin el campo auxiliar)."""
        with operacion_mongo(COLECCION_LIBROS):
            documentos = list(self.coleccion.find({"isbn_normalizado": normalizar_isbn(isbn)}, PROYECCION))
        return sorted((a_api(d) for d in documentos), key=lambda libro: clave_natural(libro["id"]))

    def dueno_isbn(self, isbn: str) -> str | None:
        """Compatibilidad con CatalogoRedis.dueno_isbn. Con D8 un ISBN puede tener varios ejemplares: regresa el
        primero en orden natural, o None si ningún libro tiene ese ISBN. Para todos, usa `ids_por_isbn`."""
        ids = self.ids_por_isbn(isbn)
        return ids[0] if ids else None

    def obtener(self, libro_id: str) -> dict | None:
        with operacion_mongo(COLECCION_LIBROS):
            documento = self.coleccion.find_one({"id": libro_id}, PROYECCION)
        return a_api(documento) if documento else None

    def obtener_varios(self, ids: list[str]) -> dict[str, dict]:
        if not ids:
            return {}
        with operacion_mongo(COLECCION_LIBROS):
            documentos = list(self.coleccion.find({"id": {"$in": list(ids)}}, PROYECCION))
        return {d["id"]: a_api(d) for d in documentos}

    def ids(self) -> list[str]:
        with operacion_mongo(COLECCION_LIBROS):
            return sorted((d["id"] for d in self.coleccion.find({}, {"_id": 0, "id": 1})), key=clave_natural)

    def listar(self) -> list[dict]:
        return self.filtrar()

    def filtrar(self, genero: str | None = None, anio: int | None = None, anio_desde: int | None = None,
                anio_hasta: int | None = None, disponible: bool | None = None) -> list[dict]:
        """Catálogo completo o filtrado por género, año exacto o rango de años y disponibilidad (orden natural)."""
        filtro: dict = {}
        if genero:
            filtro["genero"] = genero.strip().lower()  # validar_libro guarda el género en minúsculas
        if anio is not None:
            filtro["anio"] = int(anio)
        elif anio_desde is not None or anio_hasta is not None:
            filtro["anio"] = {k: int(v) for k, v in (("$gte", anio_desde), ("$lte", anio_hasta)) if v is not None}
        if disponible is not None:
            filtro["disponible"] = bool(disponible)
        with operacion_mongo(COLECCION_LIBROS):
            documentos = list(self.coleccion.find(filtro, PROYECCION))
        return sorted((a_api(d) for d in documentos), key=lambda libro: clave_natural(libro["id"]))

    def contar(self) -> int:
        with operacion_mongo(COLECCION_LIBROS):
            return self.coleccion.count_documents({})

    def contar_disponibles(self) -> int:
        with operacion_mongo(COLECCION_LIBROS):
            return self.coleccion.count_documents({"disponible": True})

    # ---------------------------------------------------------------- escritura
    @staticmethod
    def _error_duplicado(error: Exception, libro: dict) -> Exception:
        """El único índice único de `libros` es el de `id` (D8): el ISBN repetido es válido."""
        if campo_duplicado(error) == "id":
            return ValueError(f"Ya existe un libro con id '{libro['id']}'.")
        return error

    def insertar(self, libro: dict, session: ClientSession | None = None) -> dict:
        """Alta de un ejemplar. Lanza ValueError si los datos no son válidos o el id ya existe. Otro ejemplar de la
        misma edición (mismo ISBN, otro id) se acepta."""
        documento = preparar_documento(libro)
        documento["fecha_alta"] = documento["fecha_actualizacion"] = ahora_utc()
        with operacion_mongo(COLECCION_LIBROS):
            try:
                self.coleccion.insert_one(dict(documento), session=session)  # copia: PyMongo le añade _id
            except DuplicateKeyError as error:
                raise self._error_duplicado(error, documento) from None
        return a_api(documento)

    def actualizar(self, libro_id: str, cambios: dict, session: ClientSession | None = None) -> dict:
        """Actualiza metadatos (todos o algunos). El id no cambia: es el vínculo con ChromaDB."""
        if "id" in cambios and cambios["id"] != libro_id:
            raise ValueError("El id de un libro no se puede cambiar (es su vínculo con ChromaDB).")
        actual = self.obtener(libro_id)
        if actual is None:
            raise ValueError(f"No existe el libro '{libro_id}'.")
        documento = preparar_documento({**actual, **cambios, "id": libro_id})
        documento["fecha_actualizacion"] = ahora_utc()
        with operacion_mongo(COLECCION_LIBROS):
            try:
                resultado = self.coleccion.find_one_and_update({"id": libro_id}, {"$set": documento},
                                                               projection=PROYECCION,
                                                               return_document=ReturnDocument.AFTER, session=session)
            except DuplicateKeyError as error:
                raise self._error_duplicado(error, documento) from None
        if resultado is None:
            raise ValueError(f"No existe el libro '{libro_id}'.")
        return a_api(resultado)

    def guardar(self, libro: dict, nuevo: bool):
        """Compatibilidad con CatalogoRedis.guardar: alta (nuevo=True) o reemplazo de metadatos."""
        if nuevo:
            self.insertar(libro)
        else:
            self.actualizar(libro["id"], {c: libro[c] for c in CAMPOS_METADATOS_LIBRO if c in libro})

    def guardar_lote(self, libros: list[dict], session: ClientSession | None = None) -> int:
        """Alta masiva todo o nada (una transacción). Lanza ValueError si un libro no es válido o su id ya existe.
        Varios ejemplares del lote pueden compartir ISBN (D8)."""
        if not libros:
            return 0
        ahora = ahora_utc()
        documentos = [{**preparar_documento(libro), "fecha_alta": ahora, "fecha_actualizacion": ahora}
                      for libro in libros]

        def insertar_todos(sesion: ClientSession) -> int:
            self.coleccion.insert_many([dict(d) for d in documentos], ordered=True, session=sesion)
            return len(documentos)

        with operacion_mongo(COLECCION_LIBROS):
            try:
                return en_transaccion(self.db, insertar_todos, session)
            except (DuplicateKeyError, BulkWriteError) as error:
                if campo_duplicado(error) != "id":
                    raise
                indice = ((getattr(error, "details", None) or {}).get("writeErrors") or [{}])[0].get("index", 0)
                raise self._error_duplicado(error, documentos[indice]) from None

    def restaurar(self, libro: dict, session: ClientSession | None = None):
        """Reescribe un libro tal como estaba (para compensar un fallo), con las fechas que traía."""
        documento = preparar_documento(libro)
        ahora = ahora_utc()
        for campo in CAMPOS_FECHA:
            valor = libro.get(campo)
            documento[campo] = desde_texto_local(valor) if isinstance(valor, str) and valor else (
                valor if isinstance(valor, datetime) else ahora)
        with operacion_mongo(COLECCION_LIBROS):
            try:
                self.coleccion.replace_one({"id": documento["id"]}, documento, upsert=True, session=session)
            except DuplicateKeyError as error:
                raise self._error_duplicado(error, documento) from None

    def cambiar_disponibilidad(self, libro_id: str, disponible: bool, solo_si: bool | None = None,
                               session: ClientSession | None = None) -> dict | None:
        """Marca el libro como disponible o no. Con `solo_si`, solo cambia si el valor actual es ése.

        Regresa el libro como estaba ANTES del cambio, o None si no existe o no cumplía la condición. Es la
        primitiva del préstamo: dentro de una transacción, dos préstamos del mismo libro chocan aquí.
        """
        filtro: dict = {"id": libro_id}
        if solo_si is not None:
            filtro["disponible"] = bool(solo_si)
        with operacion_mongo(COLECCION_LIBROS):
            anterior = self.coleccion.find_one_and_update(filtro, {"$set": {"disponible": bool(disponible)}},
                                                          projection=PROYECCION,
                                                          return_document=ReturnDocument.BEFORE, session=session)
        return a_api(anterior) if anterior else None

    def eliminar(self, libro_id: str, session: ClientSession | None = None) -> bool:
        with operacion_mongo(COLECCION_LIBROS):
            return self.coleccion.delete_one({"id": libro_id}, session=session).deleted_count == 1

    def eliminar_lote(self, ids: list[str], session: ClientSession | None = None) -> int:
        if not ids:
            return 0
        with operacion_mongo(COLECCION_LIBROS):
            return self.coleccion.delete_many({"id": {"$in": list(ids)}}, session=session).deleted_count
