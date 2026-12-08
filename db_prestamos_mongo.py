"""Préstamos en MongoDB (colección `prestamos`): un documento por operación, con 1 a 3 libros.

Primitivas de acceso a datos del diseño (docs/PLAN_MIGRACION_MONGODB.md, secciones 5.4 y 7):
- `insertar` registra el documento del préstamo; `marcar_devueltos` hace devoluciones parciales o totales con el
  filtro posicional `libros.$[e]` (`array_filters`) y recalcula el estado (`activo`, `parcial`, `devuelto`).
- Consultas: préstamos activos, historial, préstamo activo de un libro, recientes, conteos y personas con préstamo.

La coordinación completa del préstamo y de la devolución (cupo de la persona + disponibilidad de los libros +
documento del préstamo en UNA transacción) corresponde a la etapa funcional de transacciones. Por eso cada primitiva
acepta `session` y no comprueba cupo ni disponibilidad: lo hacen `GestorPersonasMongo.reservar_cupo` y
`CatalogoMongo.cambiar_disponibilidad` dentro de esa misma transacción.

La API devuelve una fila por libro, como `GestorPrestamos` con Redis, con el id compuesto `PR000012:libro10` (D14).
"""
from __future__ import annotations

from datetime import date, datetime, timedelta

from pymongo.client_session import ClientSession
from pymongo.collection import Collection
from pymongo.database import Database

import config
from db_mongo import (COLECCION_PRESTAMOS, a_texto_fecha, a_texto_local, ahora_utc, en_transaccion,
                      fecha_calendario, operacion_mongo, siguiente_valor)

ESTADO_ACTIVO = "activo"
ESTADO_PARCIAL = "parcial"
ESTADO_DEVUELTO = "devuelto"
ESTADOS_ABIERTOS = [ESTADO_ACTIVO, ESTADO_PARCIAL]  # préstamos con al menos un libro sin devolver
SEPARADOR_FILA = ":"

# Estado del préstamo a partir de sus elementos, calculado por MongoDB en la misma actualización.
TUBERIA_ESTADO = [{"$set": {"estado": {"$switch": {
    "branches": [
        {"case": {"$allElementsTrue": [{"$map": {"input": "$libros", "as": "e",
                                                 "in": {"$eq": ["$$e.estado", ESTADO_DEVUELTO]}}}]},
         "then": ESTADO_DEVUELTO},
        {"case": {"$in": [ESTADO_DEVUELTO, "$libros.estado"]}, "then": ESTADO_PARCIAL},
    ],
    "default": ESTADO_ACTIVO}}}}]


def id_fila(prestamo_id: str, libro_id: str) -> str:
    return f"{prestamo_id}{SEPARADOR_FILA}{libro_id}"


def separar_id_fila(fila_id: str) -> tuple[str, str]:
    prestamo_id, separador, libro_id = str(fila_id).partition(SEPARADOR_FILA)
    if not separador or not prestamo_id or not libro_id:
        raise ValueError(f"Identificador de préstamo no válido: {fila_id!r} (se espera PR000001:libro01).")
    return prestamo_id, libro_id


def agrupar_por_prestamo(fila_ids: list[str]) -> dict[str, list[str]]:
    """['PR1:a', 'PR1:b', 'PR2:c'] → {'PR1': ['a', 'b'], 'PR2': ['c']} (para devolver por filas de la interfaz)."""
    grupos: dict[str, list[str]] = {}
    for fila_id in dict.fromkeys(fila_ids):
        prestamo_id, libro_id = separar_id_fila(fila_id)
        grupos.setdefault(prestamo_id, []).append(libro_id)
    return grupos


def enriquecer(fila: dict) -> dict:
    """Añade `vencido` y `estado_visible` con las mismas reglas que GestorPrestamos (Redis)."""
    vencido = (fila.get("estado") == ESTADO_ACTIVO and fila.get("fecha_limite", "")
               and fila["fecha_limite"] < date.today().isoformat())
    fila["vencido"] = bool(vencido)
    if fila.get("estado") == ESTADO_DEVUELTO:
        fila["estado_visible"] = "Devuelto"
    else:
        fila["estado_visible"] = "Vencido" if vencido else "Activo"
    return fila


def filas(documento: dict) -> list[dict]:
    """Documento de préstamo → una fila por libro, con los campos y formatos de la API de Redis."""
    base = {"prestamo_id": documento["id"], "persona_id": documento["persona_id"],
            "fecha_prestamo": a_texto_local(documento["fecha_prestamo"]),
            "fecha_limite": a_texto_fecha(documento["fecha_limite"]),
            "estado_prestamo": documento["estado"]}
    resultado = []
    for elemento in documento["libros"]:
        fila = {"id": id_fila(documento["id"], elemento["libro_id"]), **base, "libro_id": elemento["libro_id"],
                "titulo": elemento.get("titulo", ""), "autor": elemento.get("autor", ""),
                "fecha_devolucion": a_texto_local(elemento.get("fecha_devolucion")), "estado": elemento["estado"]}
        resultado.append(enriquecer(fila))
    return resultado


def _orden_cronologico(fila: dict) -> tuple:
    return fila["fecha_prestamo"], fila["id"]


class GestorPrestamosMongo:
    def __init__(self, db: Database, dias_prestamo: int = config.DIAS_PRESTAMO,
                 maximo_por_persona: int = config.MAX_LIBROS_POR_PERSONA):
        self.db = db
        self.coleccion: Collection = db[COLECCION_PRESTAMOS]
        self.dias = dias_prestamo
        self.maximo = maximo_por_persona

    # ---------------------------------------------------------------- escritura
    def nuevo_id(self, session: ClientSession | None = None) -> str:
        return f"PR{siguiente_valor(self.db, 'prestamo', session):06d}"

    def insertar(self, persona_id: str, libros: list[dict], session: ClientSession | None = None,
                 ahora: datetime | None = None) -> list[dict]:
        """Guarda el documento de un préstamo de 1 a 3 libros (dicts con `id`, `titulo` y `autor`).

        Solo datos: no reserva el cupo de la persona ni cambia la disponibilidad de los libros (eso lo coordina la
        transacción del préstamo). Regresa las filas creadas.
        """
        ids = [libro.get("id") or libro.get("libro_id") for libro in libros]
        if not ids or not all(ids):
            raise ValueError("Selecciona al menos un libro.")
        if len(set(ids)) != len(ids):
            raise ValueError("Un libro no puede aparecer dos veces en el mismo préstamo.")
        if len(ids) > self.maximo:
            raise ValueError(f"Solo se pueden prestar {self.maximo} libros a la vez.")
        fecha = ahora or ahora_utc()
        limite = fecha_calendario((fecha.astimezone() + timedelta(days=self.dias)).date())  # día local, como Redis

        def alta(sesion: ClientSession) -> dict:
            documento = {"id": self.nuevo_id(sesion), "persona_id": persona_id, "fecha_prestamo": fecha,
                         "fecha_limite": limite, "estado": ESTADO_ACTIVO,
                         "libros": [{"libro_id": libro_id, "titulo": libro.get("titulo", ""),
                                     "autor": libro.get("autor", ""), "estado": ESTADO_ACTIVO,
                                     "fecha_devolucion": None} for libro_id, libro in zip(ids, libros)]}
            self.coleccion.insert_one(dict(documento), session=sesion)
            return documento

        with operacion_mongo(COLECCION_PRESTAMOS):
            return filas(en_transaccion(self.db, alta, session))

    def marcar_devueltos(self, prestamo_id: str, libro_ids: list[str] | None = None,
                         session: ClientSession | None = None, ahora: datetime | None = None) -> list[dict]:
        """Devolución parcial o total: marca los libros indicados (o todos los activos) y recalcula el estado.

        Usa `libros.$[e]` con `array_filters` para cambiar solo los elementos activos indicados y una actualización
        con tubería para el estado del préstamo; ambas van en la misma transacción. Regresa las filas devueltas.
        """
        def devolver(sesion: ClientSession) -> list[dict]:
            documento = self.coleccion.find_one({"id": prestamo_id}, {"_id": 0}, session=sesion)
            if documento is None:
                raise ValueError(f"No existe el préstamo {prestamo_id}.")
            activos = [e["libro_id"] for e in documento["libros"] if e["estado"] == ESTADO_ACTIVO]
            objetivo = activos if libro_ids is None else list(dict.fromkeys(libro_ids))
            if not objetivo:
                raise ValueError("Selecciona al menos un libro para devolver.")
            if set(objetivo) - set(activos):
                raise ValueError("Alguno de los libros seleccionados ya fue devuelto o no pertenece a este préstamo.")
            self.coleccion.update_one(
                {"id": prestamo_id},
                {"$set": {"libros.$[e].estado": ESTADO_DEVUELTO, "libros.$[e].fecha_devolucion": ahora or ahora_utc()}},
                array_filters=[{"e.libro_id": {"$in": objetivo}, "e.estado": ESTADO_ACTIVO}], session=sesion)
            self.coleccion.update_one({"id": prestamo_id}, TUBERIA_ESTADO, session=sesion)
            actualizado = self.coleccion.find_one({"id": prestamo_id}, {"_id": 0}, session=sesion)
            return [f for f in filas(actualizado) if f["libro_id"] in objetivo]

        with operacion_mongo(COLECCION_PRESTAMOS):
            return en_transaccion(self.db, devolver, session)

    # ---------------------------------------------------------------- consultas
    def _filas_de(self, filtro: dict, solo_activas: bool = False, session: ClientSession | None = None) -> list[dict]:
        with operacion_mongo(COLECCION_PRESTAMOS):
            documentos = list(self.coleccion.find(filtro, {"_id": 0}, session=session))
        resultado = [f for d in documentos for f in filas(d)]
        return [f for f in resultado if f["estado"] == ESTADO_ACTIVO] if solo_activas else resultado

    def obtener_documento(self, prestamo_id: str) -> dict | None:
        """El préstamo completo (operación con sus libros), con fechas en texto."""
        with operacion_mongo(COLECCION_PRESTAMOS):
            documento = self.coleccion.find_one({"id": prestamo_id}, {"_id": 0})
        if documento is None:
            return None
        return {"id": documento["id"], "persona_id": documento["persona_id"], "estado": documento["estado"],
                "fecha_prestamo": a_texto_local(documento["fecha_prestamo"]),
                "fecha_limite": a_texto_fecha(documento["fecha_limite"]), "libros": filas(documento)}

    def obtener(self, fila_id: str) -> dict | None:
        """Una fila (`PR000012:libro10`), como GestorPrestamos.obtener."""
        prestamo_id, libro_id = separar_id_fila(fila_id)
        return next((f for f in self._filas_de({"id": prestamo_id}) if f["libro_id"] == libro_id), None)

    def activos_de(self, persona_id: str, session: ClientSession | None = None) -> list[dict]:
        filtro = {"persona_id": persona_id, "estado": {"$in": ESTADOS_ABIERTOS}}
        return sorted(self._filas_de(filtro, solo_activas=True, session=session), key=_orden_cronologico)

    def historial_de(self, persona_id: str) -> list[dict]:
        return sorted(self._filas_de({"persona_id": persona_id}), key=_orden_cronologico, reverse=True)

    def activo_de_libro(self, libro_id: str) -> dict | None:
        filtro = {"libros": {"$elemMatch": {"libro_id": libro_id, "estado": ESTADO_ACTIVO}}}
        return next((f for f in self._filas_de(filtro, solo_activas=True) if f["libro_id"] == libro_id), None)

    def activos(self) -> list[dict]:
        return sorted(self._filas_de({"estado": {"$in": ESTADOS_ABIERTOS}}, solo_activas=True),
                      key=lambda f: (f["persona_id"], f["fecha_prestamo"], f["id"]))

    def recientes(self, cantidad: int = 20) -> list[dict]:
        if cantidad < 1:
            return []
        with operacion_mongo(COLECCION_PRESTAMOS):
            documentos = list(self.coleccion.find({}, {"_id": 0}).sort([("fecha_prestamo", -1), ("id", -1)])
                              .limit(cantidad))  # cada préstamo tiene al menos una fila
        resultado = sorted((f for d in documentos for f in filas(d)), key=_orden_cronologico, reverse=True)
        return resultado[:cantidad]

    def _contar_elementos(self, filtro: dict, solo_activos: bool) -> int:
        tuberia: list[dict] = [{"$match": filtro}, {"$unwind": "$libros"}]
        if solo_activos:
            tuberia.append({"$match": {"libros.estado": ESTADO_ACTIVO}})
        tuberia.append({"$count": "n"})
        with operacion_mongo(COLECCION_PRESTAMOS):
            resultado = list(self.coleccion.aggregate(tuberia))
        return resultado[0]["n"] if resultado else 0

    def contar_activos(self) -> int:
        """Libros prestados en este momento (como el conjunto prestamos:activos de Redis)."""
        return self._contar_elementos({"estado": {"$in": ESTADOS_ABIERTOS}}, solo_activos=True)

    def contar_activos_de(self, persona_id: str) -> int:
        """Libros que la persona tiene prestados según sus préstamos (sirve para revisar `prestamos_activos`)."""
        return self._contar_elementos({"persona_id": persona_id, "estado": {"$in": ESTADOS_ABIERTOS}},
                                      solo_activos=True)

    def contar_total(self) -> int:
        """Libros prestados en toda la historia (como prestamos:todos de Redis, que guarda uno por libro)."""
        return self._contar_elementos({}, solo_activos=False)

    def personas_con_prestamo(self) -> list[str]:
        with operacion_mongo(COLECCION_PRESTAMOS):
            return sorted(self.coleccion.distinct("persona_id", {"estado": {"$in": ESTADOS_ABIERTOS}}))
