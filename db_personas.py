"""Personas en MongoDB, con datos personales y fotografía cifrados.

Documento de la colección `personas` (validado por `$jsonSchema`):
  _id                      P0001, P0002…
  nombre … ocupacion       cada campo cifrado por separado (AES-256-GCM, "v2:…")
  fotografia               imagen JPEG cifrada (binData), opcional
  tipo_usuario             en claro (se usa para filtrar y no identifica a nadie)
  correo_hash              HMAC del correo: permite impedir duplicados sin descifrar
  acepta_aviso_privacidad, fecha_aviso, fecha_registro, fecha_actualizacion
"""
from bson.binary import Binary
from pymongo.errors import DuplicateKeyError

from db_mongo import CAMPOS_PERSONA_CIFRADOS, RegistroActividad, marca_tiempo, siguiente_numero
from seguridad import Cifrador, ErrorCifrado
from validaciones import calcular_edad, normalizar_texto, validar_persona

CAMPOS_CIFRADOS = CAMPOS_PERSONA_CIFRADOS
CAMPOS_CLAROS = ["tipo_usuario"]
CAMPOS_BUSQUEDA = ["id", "nombre_completo", "tipo_usuario", "ocupacion", "ciudad", "estado"]
SIN_FOTO = {"fotografia": 0}


class PersonaNoEncontrada(ValueError):
    pass


def consulta_con_prestamos() -> list[dict]:
    """Pipeline de personas con préstamos activos: `$lookup` de personas hacia préstamos."""
    return [
        {"$lookup": {"from": "prestamos", "localField": "_id", "foreignField": "persona_id",
                     "pipeline": [{"$match": {"estado": "activo"}},
                                  {"$sort": {"fecha_prestamo": 1, "_id": 1}}],
                     "as": "prestamos"}},
        {"$match": {"prestamos.0": {"$exists": True}}},
        {"$project": SIN_FOTO},
        {"$sort": {"_id": 1}},
    ]


class GestorPersonas:
    def __init__(self, db, cifrador: Cifrador | None = None, actividad: RegistroActividad | None = None):
        self.db = db
        self.coleccion = db.personas
        self.cif = cifrador or Cifrador()
        self.actividad = actividad or RegistroActividad(db)

    def _contexto(self, persona_id: str, campo: str) -> str:
        return f"persona:{persona_id}:{campo}"

    def _registro_cifrado(self, persona_id: str, datos: dict) -> dict:
        registro = {c: self.cif.cifrar(datos[c], self._contexto(persona_id, c))
                    for c in CAMPOS_CIFRADOS}
        registro.update({c: datos[c] for c in CAMPOS_CLAROS})
        return registro

    def _foto_cifrada(self, persona_id: str, foto: bytes) -> Binary:
        return Binary(self.cif.cifrar_bytes(foto, self._contexto(persona_id, "fotografia")))

    @staticmethod
    def _validar(datos: dict) -> dict:
        limpio, errores = validar_persona(datos)
        if errores:
            raise ValueError("\n".join(errores))
        return limpio

    def existe(self, persona_id: str) -> bool:
        return self.coleccion.count_documents({"_id": persona_id}, limit=1) > 0

    def registrar(self, datos: dict, foto: bytes | None = None) -> str:
        limpio = self._validar(datos)
        hash_correo = self.cif.hash_indice(limpio["correo"])
        if self.coleccion.count_documents({"correo_hash": hash_correo}, limit=1):
            raise ValueError("Ese correo ya está registrado.")
        persona_id = f"P{siguiente_numero(self.db, 'persona'):04d}"
        ahora = marca_tiempo()
        documento = {"_id": persona_id, **self._registro_cifrado(persona_id, limpio),
                     "correo_hash": hash_correo, "acepta_aviso_privacidad": True,
                     "fecha_aviso": ahora, "fecha_registro": ahora, "fecha_actualizacion": ahora}
        if foto:
            documento["fotografia"] = self._foto_cifrada(persona_id, foto)
        try:
            self.coleccion.insert_one(documento)
        except DuplicateKeyError as error:
            raise ValueError("Ese correo ya está registrado.") from error
        self.actividad.registrar("persona_alta", f"Alta de la persona {persona_id}", persona=persona_id)
        return persona_id

    def actualizar(self, persona_id: str, datos: dict, foto: bytes | None = None, quitar_foto: bool = False):
        """Rectifica los datos. La fotografía se conserva salvo que se envíe otra o se pida quitarla."""
        if not self.existe(persona_id):
            raise PersonaNoEncontrada(f"No existe la persona {persona_id}.")
        limpio = self._validar(datos)
        cambios = {**self._registro_cifrado(persona_id, limpio),
                   "correo_hash": self.cif.hash_indice(limpio["correo"]),
                   "acepta_aviso_privacidad": True, "fecha_actualizacion": marca_tiempo()}
        operacion = {"$set": cambios}
        if foto:
            cambios["fotografia"] = self._foto_cifrada(persona_id, foto)
        elif quitar_foto:
            operacion["$unset"] = {"fotografia": ""}
        try:
            self.coleccion.update_one({"_id": persona_id}, operacion)
        except DuplicateKeyError as error:
            raise ValueError("Ese correo ya está registrado con otra persona.") from error
        self.actividad.registrar("persona_actualizada",
                                 f"Rectificación de datos de {persona_id}", persona=persona_id)

    def foto(self, persona_id: str) -> bytes | None:
        """Fotografía descifrada, o None si no tiene. Lanza ErrorCifrado si fue alterada."""
        documento = self.coleccion.find_one({"_id": persona_id}, {"fotografia": 1})
        if not documento or "fotografia" not in documento:
            return None
        return self.cif.descifrar_bytes(bytes(documento["fotografia"]),
                                        self._contexto(persona_id, "fotografia"))

    def _descifrar(self, documento: dict) -> dict:
        persona_id = documento["_id"]
        persona = {"id": persona_id, "integridad_ok": True}
        for campo in CAMPOS_CIFRADOS:
            try:
                persona[campo] = self.cif.descifrar(documento.get(campo, ""),
                                                    self._contexto(persona_id, campo))
            except ErrorCifrado:
                persona[campo] = ""
                persona["integridad_ok"] = False
        for campo in CAMPOS_CLAROS:
            persona[campo] = documento.get(campo, "")
        persona["acepta_aviso_privacidad"] = documento.get("acepta_aviso_privacidad") is True
        for campo in ("fecha_aviso", "fecha_registro", "fecha_actualizacion"):
            persona[campo] = documento.get(campo, "")
        try:
            persona["edad"] = calcular_edad(persona["fecha_nacimiento"])
        except ValueError:
            persona["edad"] = ""
        persona["nombre_completo"] = " ".join(
            x for x in (persona["nombre"], persona["apellido_paterno"],
                        persona["apellido_materno"]) if x) or "(datos ilegibles)"
        persona["num_prestamos"] = 0
        return persona

    def _prestamos_por_persona(self) -> dict[str, int]:
        grupos = self.db.prestamos.aggregate([
            {"$match": {"estado": "activo"}},
            {"$group": {"_id": "$persona_id", "cantidad": {"$sum": 1}}}])
        return {g["_id"]: g["cantidad"] for g in grupos}

    def obtener(self, persona_id: str) -> dict | None:
        documento = self.coleccion.find_one({"_id": persona_id}, SIN_FOTO)
        if not documento:
            return None
        persona = self._descifrar(documento)
        persona["num_prestamos"] = self.db.prestamos.count_documents(
            {"persona_id": persona_id, "estado": "activo"})
        persona["tiene_fotografia"] = self.coleccion.count_documents(
            {"_id": persona_id, "fotografia": {"$exists": True}}, limit=1) > 0
        return persona

    def contar(self) -> int:
        return self.coleccion.count_documents({})

    def listar(self, tipo_usuario: str | None = None) -> list[dict]:
        filtro = {"tipo_usuario": tipo_usuario} if tipo_usuario else {}
        activos = self._prestamos_por_persona()
        personas = []
        for documento in self.coleccion.find(filtro, SIN_FOTO).sort("_id", 1):
            persona = self._descifrar(documento)
            persona["num_prestamos"] = activos.get(persona["id"], 0)
            personas.append(persona)
        return personas

    def con_prestamos(self) -> list[dict]:
        """Personas con préstamos activos, cada una con la lista de esos préstamos."""
        personas = []
        for documento in self.coleccion.aggregate(consulta_con_prestamos()):
            prestamos = documento.pop("prestamos")
            persona = self._descifrar(documento)
            persona["num_prestamos"] = len(prestamos)
            persona["prestamos"] = prestamos
            personas.append(persona)
        return personas

    def buscar(self, texto: str, tipo_usuario: str | None = None,
               solo_con_prestamos: bool = False) -> list[dict]:
        """Busca por id, nombre, apellidos, tipo de usuario, ocupación, ciudad o estado.

        El tipo de usuario se filtra en MongoDB; el texto se compara después de descifrar,
        porque la base solo ve datos cifrados.
        """
        if solo_con_prestamos:
            personas = [p for p in self.con_prestamos()
                        if not tipo_usuario or p["tipo_usuario"] == tipo_usuario]
        else:
            personas = self.listar(tipo_usuario)
        palabras = normalizar_texto(texto).split()
        if not palabras:
            return personas
        resultado = []
        for persona in personas:
            campos = " ".join(normalizar_texto(persona.get(c, "")) for c in CAMPOS_BUSQUEDA)
            if all(palabra in campos for palabra in palabras):
                resultado.append(persona)
        return resultado

    def eliminar(self, persona_id: str):
        """Derecho ARCO de cancelación: elimina los datos personales y la fotografía.

        El historial de préstamos se conserva solo con el identificador. Va en una
        transacción para que no pueda prestarse un libro mientras se elimina.
        """
        def transaccion(sesion):
            if not self.coleccion.delete_one({"_id": persona_id}, session=sesion).deleted_count:
                raise PersonaNoEncontrada(f"No existe la persona {persona_id}.")
            if self.db.prestamos.count_documents({"persona_id": persona_id, "estado": "activo"},
                                                 session=sesion):
                raise ValueError("No se puede eliminar: la persona tiene libros prestados.")

        with self.db.client.start_session() as sesion:
            sesion.with_transaction(transaccion)
        self.actividad.registrar("persona_eliminada",
                                 f"Cancelación de datos de {persona_id}", persona=persona_id)

    def exportar_datos(self, persona_id: str, prestamos: list[dict]) -> dict:
        """Derecho ARCO de acceso: datos de la persona en un formato portable."""
        persona = self.obtener(persona_id)
        if not persona:
            raise PersonaNoEncontrada(f"No existe la persona {persona_id}.")
        datos = {c: persona[c] for c in ["id"] + CAMPOS_CIFRADOS + CAMPOS_CLAROS}
        datos.update({"edad": persona["edad"],
                      "acepta_aviso_privacidad": persona["acepta_aviso_privacidad"],
                      "fecha_aviso": persona["fecha_aviso"],
                      "fecha_registro": persona["fecha_registro"],
                      "fecha_actualizacion": persona["fecha_actualizacion"],
                      "prestamos": prestamos, "exportado": marca_tiempo()})
        return datos
