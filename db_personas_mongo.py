"""Personas en MongoDB (colección `personas`), con los 13 datos personales cifrados por campo.

Misma interfaz y misma forma de los diccionarios que `db_personas.GestorPersonas`, para que el servicio pueda
cambiar de repositorio sin tocar la API de la interfaz.

- Se reutiliza el cifrado existente (`seguridad.Cifrador`, AES-256-GCM) con el mismo contexto AAD
  `persona:{id}:{campo}`: un valor copiado a otra persona u otro campo no se descifra.
- `validaciones.validar_persona` revisa el contenido ANTES de cifrar (MongoDB no puede ver el dato original); el
  validador $jsonSchema solo comprueba la forma del texto cifrado, los campos en claro y los tipos.
- `correo_hash` (HMAC-SHA256) con índice único impide repetir un correo sin guardarlo en claro.
- La edad y el nombre completo se calculan al leer; no se guardan.
- `prestamos_activos` es el contador del límite de libros por persona: lo reservan y liberan los préstamos dentro de
  su transacción (`reservar_cupo` / `liberar_cupo`).
- Ningún mensaje de error ni registro incluye datos personales: solo identificadores.
"""
from __future__ import annotations

from datetime import datetime

from pymongo import ReturnDocument
from pymongo.client_session import ClientSession
from pymongo.collection import Collection
from pymongo.database import Database
from pymongo.errors import DuplicateKeyError

import config
from db_mongo import (COLECCION_PERSONAS, a_texto_local, ahora_utc, campo_duplicado, en_transaccion,
                      operacion_mongo, siguiente_valor)
from esquemas_mongo import CAMPOS_CIFRADOS_PERSONA
from seguridad import Cifrador, ErrorCifrado
from validaciones import calcular_edad, normalizar_texto, validar_persona

CAMPOS_CIFRADOS = CAMPOS_CIFRADOS_PERSONA
CAMPOS_CLAROS = ["tipo_usuario"]
CAMPOS_BUSQUEDA = ["id", "nombre_completo", "tipo_usuario", "ocupacion", "ciudad", "estado"]
CAMPOS_FECHA = ("fecha_aviso", "fecha_registro", "fecha_actualizacion")


class PersonaNoEncontrada(ValueError):
    pass


class GestorPersonasMongo:
    def __init__(self, db: Database, cifrador: Cifrador | None = None,
                 maximo_por_persona: int = config.MAX_LIBROS_POR_PERSONA):
        self.db = db
        self.coleccion: Collection = db[COLECCION_PERSONAS]
        self.cif = cifrador or Cifrador()
        self.maximo = maximo_por_persona

    # ---------------------------------------------------------------- cifrado
    @staticmethod
    def _contexto(persona_id: str, campo: str) -> str:
        return f"persona:{persona_id}:{campo}"  # el mismo AAD que db_personas

    @staticmethod
    def _validar(datos: dict) -> dict:
        limpio, errores = validar_persona(datos)
        if errores:
            raise ValueError("\n".join(errores))
        return limpio

    def _campos_cifrados(self, persona_id: str, limpio: dict) -> dict:
        registro = {c: self.cif.cifrar(limpio[c], self._contexto(persona_id, c)) for c in CAMPOS_CIFRADOS}
        registro.update({c: limpio[c] for c in CAMPOS_CLAROS})
        return registro

    def _descifrar(self, documento: dict) -> dict:
        persona_id = documento["id"]
        persona = {"id": persona_id, "integridad_ok": True, "cifrado_heredado": False}
        for campo in CAMPOS_CIFRADOS:
            token = documento.get(campo, "")
            try:
                persona[campo] = self.cif.descifrar(token, self._contexto(persona_id, campo))
                persona["cifrado_heredado"] |= self.cif.es_heredado(token)
            except ErrorCifrado:
                persona[campo] = ""
                persona["integridad_ok"] = False
        for campo in CAMPOS_CLAROS:
            persona[campo] = documento.get(campo, "")
        persona["acepta_aviso_privacidad"] = documento.get("acepta_aviso_privacidad") is True
        for campo in CAMPOS_FECHA:
            valor = documento.get(campo)
            persona[campo] = a_texto_local(valor) if isinstance(valor, datetime) else ""
        try:
            persona["edad"] = calcular_edad(persona["fecha_nacimiento"])
        except ValueError:
            persona["edad"] = ""
        persona["nombre_completo"] = " ".join(
            x for x in (persona["nombre"], persona["apellido_paterno"], persona["apellido_materno"]) if x
        ) or "(datos ilegibles)"
        persona["num_prestamos"] = int(documento.get("prestamos_activos", 0))
        return persona

    # ---------------------------------------------------------------- escritura
    def registrar(self, datos: dict, session: ClientSession | None = None) -> str:
        """Valida, cifra y guarda una persona nueva. Regresa su id (P0001…)."""
        limpio = self._validar(datos)
        hash_correo = self.cif.hash_indice(limpio["correo"])

        def alta(sesion: ClientSession) -> str:
            # Contador e inserción en la misma transacción: si el correo está repetido no se consume un número.
            if self.coleccion.count_documents({"correo_hash": hash_correo}, limit=1, session=sesion):
                raise ValueError("Ese correo ya está registrado.")
            persona_id = f"P{siguiente_valor(self.db, 'persona', sesion):04d}"
            ahora = ahora_utc()
            documento = {"id": persona_id, **self._campos_cifrados(persona_id, limpio), "correo_hash": hash_correo,
                         "acepta_aviso_privacidad": True, "fecha_aviso": ahora, "fecha_registro": ahora,
                         "fecha_actualizacion": ahora, "prestamos_activos": 0}
            self.coleccion.insert_one(documento, session=sesion)
            return persona_id

        with operacion_mongo(COLECCION_PERSONAS):
            try:
                return en_transaccion(self.db, alta, session)
            except DuplicateKeyError as error:
                if campo_duplicado(error) == "correo_hash":
                    raise ValueError("Ese correo ya está registrado.") from None
                raise

    def actualizar(self, persona_id: str, datos: dict, session: ClientSession | None = None):
        """Rectificación (derecho ARCO): reemplaza los 15 campos con datos validados y cifrados de nuevo."""
        with operacion_mongo(COLECCION_PERSONAS):
            if not self.coleccion.count_documents({"id": persona_id}, limit=1, session=session):
                raise PersonaNoEncontrada(f"No existe la persona {persona_id}.")  # mismo orden que GestorPersonas
        limpio = self._validar(datos)
        cambios = {**self._campos_cifrados(persona_id, limpio), "correo_hash": self.cif.hash_indice(limpio["correo"]),
                   "acepta_aviso_privacidad": True, "fecha_actualizacion": ahora_utc()}
        with operacion_mongo(COLECCION_PERSONAS):
            try:
                resultado = self.coleccion.update_one({"id": persona_id}, {"$set": cambios}, session=session)
            except DuplicateKeyError as error:
                if campo_duplicado(error) == "correo_hash":
                    raise ValueError("Ese correo ya está registrado con otra persona.") from None
                raise
        if resultado.matched_count == 0:
            raise PersonaNoEncontrada(f"No existe la persona {persona_id}.")

    def eliminar(self, persona_id: str, session: ClientSession | None = None):
        """Cancelación (derecho ARCO). Solo procede sin libros prestados; el historial conserva el id."""
        with operacion_mongo(COLECCION_PERSONAS):
            borrado = self.coleccion.delete_one({"id": persona_id, "prestamos_activos": 0}, session=session)
            if borrado.deleted_count == 0:
                if not self.coleccion.count_documents({"id": persona_id}, limit=1, session=session):
                    raise PersonaNoEncontrada(f"No existe la persona {persona_id}.")
                raise ValueError("No se puede eliminar: la persona tiene libros prestados.")

    # ---------------------------------------------------------------- cupo de préstamos
    def cupo_disponible(self, persona_id: str, session: ClientSession | None = None) -> int:
        with operacion_mongo(COLECCION_PERSONAS):
            documento = self.coleccion.find_one({"id": persona_id}, {"_id": 0, "prestamos_activos": 1},
                                                session=session)
        return self.maximo - int((documento or {}).get("prestamos_activos", 0))

    def reservar_cupo(self, persona_id: str, cantidad: int, session: ClientSession | None = None) -> int:
        """Suma `cantidad` libros al contador solo si no se supera el máximo. Regresa el nuevo total.

        Es una escritura condicional sobre el documento de la persona: dos préstamos simultáneos chocan aquí y no
        pueden superar el límite (contar préstamos con una consulta no lo garantizaría).
        """
        if cantidad < 1:
            raise ValueError("La cantidad de libros debe ser al menos 1.")
        with operacion_mongo(COLECCION_PERSONAS):
            documento = self.coleccion.find_one_and_update(
                {"id": persona_id, "prestamos_activos": {"$lte": self.maximo - cantidad}},
                {"$inc": {"prestamos_activos": cantidad}}, projection={"_id": 0, "prestamos_activos": 1},
                return_document=ReturnDocument.AFTER, session=session)
            if documento is not None:
                return int(documento["prestamos_activos"])
            actual = self.coleccion.find_one({"id": persona_id}, {"_id": 0, "prestamos_activos": 1}, session=session)
        if actual is None:
            raise PersonaNoEncontrada("La persona no existe.")
        actuales = int(actual.get("prestamos_activos", 0))
        raise ValueError(f"La persona ya tiene {actuales} libro(s). Solo puede tener {self.maximo} a la vez "
                         f"(le quedan {self.maximo - actuales}).")

    def liberar_cupo(self, persona_id: str, cantidad: int, session: ClientSession | None = None) -> int:
        """Resta `cantidad` libros al contador (devolución). Regresa el nuevo total."""
        with operacion_mongo(COLECCION_PERSONAS):
            documento = self.coleccion.find_one_and_update(
                {"id": persona_id, "prestamos_activos": {"$gte": cantidad}},
                {"$inc": {"prestamos_activos": -cantidad}}, projection={"_id": 0, "prestamos_activos": 1},
                return_document=ReturnDocument.AFTER, session=session)
        if documento is None:
            raise ValueError(f"La persona {persona_id} no tiene {cantidad} libro(s) prestado(s) que liberar.")
        return int(documento["prestamos_activos"])

    # ---------------------------------------------------------------- consultas
    def existe(self, persona_id: str) -> bool:
        with operacion_mongo(COLECCION_PERSONAS):
            return self.coleccion.count_documents({"id": persona_id}, limit=1) == 1

    def obtener(self, persona_id: str) -> dict | None:
        with operacion_mongo(COLECCION_PERSONAS):
            documento = self.coleccion.find_one({"id": persona_id}, {"_id": 0})
        return self._descifrar(documento) if documento else None

    def ids(self) -> list[str]:
        with operacion_mongo(COLECCION_PERSONAS):
            return sorted(d["id"] for d in self.coleccion.find({}, {"_id": 0, "id": 1}))

    def contar(self) -> int:
        with operacion_mongo(COLECCION_PERSONAS):
            return self.coleccion.count_documents({})

    def listar(self, ids: list[str] | None = None, solo_con_prestamos: bool = False,
               tipo_usuario: str | None = None) -> list[dict]:
        """Personas descifradas, en el orden de `ids` si se indica o por id."""
        filtro: dict = {}
        if ids is not None:
            if not ids:
                return []
            filtro["id"] = {"$in": list(ids)}
        if solo_con_prestamos:
            filtro["prestamos_activos"] = {"$gt": 0}
        if tipo_usuario:
            filtro["tipo_usuario"] = tipo_usuario  # campo en claro: el filtro se resuelve en MongoDB
        with operacion_mongo(COLECCION_PERSONAS):
            documentos = {d["id"]: d for d in self.coleccion.find(filtro, {"_id": 0})}
        orden = [i for i in ids if i in documentos] if ids is not None else sorted(documentos)
        return [self._descifrar(documentos[i]) for i in orden]

    def buscar(self, texto: str, tipo_usuario: str | None = None, solo_con_prestamos: bool = False) -> list[dict]:
        """Busca por id, nombre, apellidos, tipo de usuario, ocupación, ciudad o estado.

        Los campos cifrados no se pueden consultar en MongoDB: se descifran en memoria y se filtran en Python,
        como con Redis. El tipo de usuario (en claro) sí se filtra en la consulta.
        """
        consulta = normalizar_texto(texto)
        resultado = []
        for persona in self.listar(solo_con_prestamos=solo_con_prestamos, tipo_usuario=tipo_usuario):
            if consulta:
                campos = " ".join(normalizar_texto(persona.get(c, "")) for c in CAMPOS_BUSQUEDA)
                if not all(palabra in campos for palabra in consulta.split()):
                    continue
            resultado.append(persona)
        return resultado

    def exportar_datos(self, persona_id: str, prestamos: list[dict]) -> dict:
        """Derecho ARCO de acceso: datos de la persona en un formato portable."""
        persona = self.obtener(persona_id)
        if not persona:
            raise PersonaNoEncontrada(f"No existe la persona {persona_id}.")
        datos = {c: persona[c] for c in ["id"] + CAMPOS_CIFRADOS + CAMPOS_CLAROS}
        datos.update({"edad": persona["edad"], "acepta_aviso_privacidad": persona["acepta_aviso_privacidad"],
                      "fecha_aviso": persona["fecha_aviso"], "fecha_registro": persona["fecha_registro"],
                      "fecha_actualizacion": persona["fecha_actualizacion"], "prestamos": prestamos,
                      "exportado": a_texto_local(ahora_utc())})
        return datos
