"""Préstamos y devoluciones en MongoDB, con historial permanente.

Prestar y devolver se ejecutan dentro de una TRANSACCIÓN: marcar los libros y
escribir los préstamos ocurre junto o no ocurre. Requiere un replica set.

Documento de la colección `prestamos`:
  _id (PR000001…), persona_id, libro_id, titulo, autor, fecha_prestamo,
  fecha_limite, fecha_devolucion, estado ("activo" | "devuelto")
"""
from datetime import date, datetime, timedelta

from pymongo import ASCENDING, DESCENDING, ReturnDocument
from pymongo.errors import DuplicateKeyError
from pymongo.read_concern import ReadConcern
from pymongo.write_concern import WriteConcern

import config
from db_mongo import RegistroActividad, siguiente_numero

ESTADO_ACTIVO = "activo"
ESTADO_DEVUELTO = "devuelto"


class GestorPrestamos:
    def __init__(self, db, actividad: RegistroActividad | None = None,
                 maximo_por_persona: int = config.MAX_LIBROS_POR_PERSONA,
                 dias_prestamo: int = config.DIAS_PRESTAMO):
        self.db = db
        self.coleccion = db.prestamos
        self.actividad = actividad or RegistroActividad(db)
        self.maximo = maximo_por_persona
        self.dias = dias_prestamo

    @staticmethod
    def _enriquecer(documento: dict) -> dict:
        prestamo = dict(documento)
        if "_id" in prestamo:
            prestamo["id"] = prestamo.pop("_id")
        vencido = (prestamo.get("estado") == ESTADO_ACTIVO and prestamo.get("fecha_limite", "")
                   and prestamo["fecha_limite"] < date.today().isoformat())
        prestamo["vencido"] = bool(vencido)
        if prestamo.get("estado") == ESTADO_DEVUELTO:
            prestamo["estado_visible"] = "Devuelto"
        else:
            prestamo["estado_visible"] = "Vencido" if vencido else "Activo"
        return prestamo

    def _en_transaccion(self, operaciones):
        """Ejecuta `operaciones(sesion)` en una transacción; reintenta si hubo un conflicto."""
        with self.db.client.start_session() as sesion:
            return sesion.with_transaction(operaciones, read_concern=ReadConcern("snapshot"),
                                           write_concern=WriteConcern("majority"))

    def prestar(self, persona_id: str, libro_ids: list[str]) -> list[dict]:
        """Presta uno o varios libros a una persona: o se prestan todos o ninguno."""
        ids = list(dict.fromkeys(i for i in libro_ids if i))
        if not ids:
            raise ValueError("Selecciona al menos un libro.")
        if len(ids) > self.maximo:
            raise ValueError(f"Solo se pueden prestar {self.maximo} libros a la vez.")

        ahora = datetime.now()
        fecha = ahora.isoformat(timespec="seconds")
        limite = (ahora + timedelta(days=self.dias)).date().isoformat()

        def operaciones(sesion):
            # Escribir en la persona hace que dos préstamos simultáneos a la misma persona
            # entren en conflicto: así ninguno puede saltarse el límite de libros.
            if not self.db.personas.find_one_and_update(
                    {"_id": persona_id}, {"$inc": {"operaciones_prestamo": 1}},
                    projection={"_id": 1}, session=sesion):
                raise ValueError("La persona no existe.")
            actuales = self.coleccion.count_documents(
                {"persona_id": persona_id, "estado": ESTADO_ACTIVO}, session=sesion)
            if actuales + len(ids) > self.maximo:
                raise ValueError(f"La persona ya tiene {actuales} libro(s). Solo puede tener "
                                 f"{self.maximo} a la vez (le quedan {self.maximo - actuales}).")
            creados = []
            for libro_id in ids:
                # Solo cambia si sigue disponible: la condición y la escritura son una sola operación.
                libro = self.db.libros.find_one_and_update(
                    {"_id": libro_id, "disponible": True}, {"$set": {"disponible": False}},
                    projection={"titulo": 1, "autor": 1}, session=sesion)
                if libro is None:
                    existente = self.db.libros.find_one({"_id": libro_id}, {"titulo": 1}, session=sesion)
                    if existente is None:
                        raise ValueError(f"El libro {libro_id} no existe.")
                    raise ValueError(f"El libro «{existente.get('titulo', libro_id)}» no está disponible.")
                documento = {"_id": f"PR{siguiente_numero(self.db, 'prestamo', sesion):06d}",
                             "persona_id": persona_id, "libro_id": libro_id,
                             "titulo": libro["titulo"], "autor": libro["autor"],
                             "fecha_prestamo": fecha, "fecha_limite": limite,
                             "fecha_devolucion": "", "estado": ESTADO_ACTIVO}
                try:
                    self.coleccion.insert_one(documento, session=sesion)
                except DuplicateKeyError as error:
                    raise ValueError(f"El libro «{libro['titulo']}» no está disponible.") from error
                creados.append(documento)
            return creados

        creados = self._en_transaccion(operaciones)
        self.actividad.registrar("prestamo", f"Préstamo de {len(creados)} libro(s) a {persona_id}",
                                 persona=persona_id, libros=ids)
        return [self._enriquecer(c) for c in creados]

    def devolver(self, persona_id: str, prestamo_ids: list[str] | None = None) -> list[dict]:
        """Devuelve los préstamos indicados, o todos los activos de la persona si es None."""
        fecha = datetime.now().isoformat(timespec="seconds")

        def operaciones(sesion):
            actuales = {d["_id"] for d in self.coleccion.find(
                {"persona_id": persona_id, "estado": ESTADO_ACTIVO}, {"_id": 1}, session=sesion)}
            objetivo = set(actuales) if prestamo_ids is None else set(prestamo_ids)
            if not objetivo:
                raise ValueError("Selecciona al menos un libro para devolver.")
            if objetivo - actuales:
                raise ValueError("Alguno de los préstamos seleccionados no está activo para esta persona.")
            devueltos = []
            for prestamo_id in sorted(objetivo):
                documento = self.coleccion.find_one_and_update(
                    {"_id": prestamo_id, "estado": ESTADO_ACTIVO},
                    {"$set": {"estado": ESTADO_DEVUELTO, "fecha_devolucion": fecha}},
                    return_document=ReturnDocument.AFTER, session=sesion)
                if documento is None:
                    raise ValueError("Alguno de los préstamos ya fue devuelto.")
                self.db.libros.update_one({"_id": documento["libro_id"]},
                                          {"$set": {"disponible": True}}, session=sesion)
                devueltos.append(documento)
            return devueltos

        devueltos = self._en_transaccion(operaciones)
        self.actividad.registrar("devolucion", f"Devolución de {len(devueltos)} libro(s) de {persona_id}",
                                 persona=persona_id, libros=[d["libro_id"] for d in devueltos])
        return [self._enriquecer(d) for d in devueltos]

    def _consultar(self, filtro: dict, orden: list, limite: int = 0) -> list[dict]:
        return [self._enriquecer(d) for d in self.coleccion.find(filtro).sort(orden).limit(limite)]

    def obtener(self, prestamo_id: str) -> dict | None:
        documento = self.coleccion.find_one({"_id": prestamo_id})
        return self._enriquecer(documento) if documento else None

    def activos_de(self, persona_id: str) -> list[dict]:
        return self._consultar({"persona_id": persona_id, "estado": ESTADO_ACTIVO},
                               [("fecha_prestamo", ASCENDING), ("_id", ASCENDING)])

    def historial_de(self, persona_id: str) -> list[dict]:
        return self._consultar({"persona_id": persona_id},
                               [("fecha_prestamo", DESCENDING), ("_id", DESCENDING)])

    def activo_de_libro(self, libro_id: str) -> dict | None:
        documento = self.coleccion.find_one({"libro_id": libro_id, "estado": ESTADO_ACTIVO})
        return self._enriquecer(documento) if documento else None

    def activos(self) -> list[dict]:
        return self._consultar({"estado": ESTADO_ACTIVO},
                               [("persona_id", ASCENDING), ("fecha_prestamo", ASCENDING), ("_id", ASCENDING)])

    def recientes(self, cantidad: int = 20) -> list[dict]:
        return self._consultar({}, [("fecha_prestamo", DESCENDING), ("_id", DESCENDING)], cantidad)

    def contar_activos(self) -> int:
        return self.coleccion.count_documents({"estado": ESTADO_ACTIVO})

    def contar_total(self) -> int:
        return self.coleccion.count_documents({})

    def personas_con_prestamo(self) -> list[str]:
        return sorted(self.coleccion.distinct("persona_id", {"estado": ESTADO_ACTIVO}))

    def cupo_disponible(self, persona_id: str) -> int:
        return self.maximo - self.coleccion.count_documents(
            {"persona_id": persona_id, "estado": ESTADO_ACTIVO})
