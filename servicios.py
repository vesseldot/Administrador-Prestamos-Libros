"""Coordinación entre MongoDB (fichas, personas y préstamos) y ChromaDB (búsqueda semántica).

Reparto de los datos de un libro: la sinopsis, convertida en vector, vive en Chroma
junto con el id; todo lo demás vive en MongoDB. No existe una transacción que abarque
las dos bases, así que cada operación sigue el patrón: validar → escribir en Chroma →
confirmar en MongoDB, y ante un fallo compensa el paso anterior con una copia previa.
Si la compensación también falla, el libro queda en la colección `sync_pendientes`
para revisarse desde Configuración.

`ServicioBiblioteca` es el ÚNICO punto de entrada que usa la interfaz gráfica.
Los métodos de la sección «API para la interfaz» son el contrato con el frontend
(ver INTEGRACION.md); los atributos internos (`db`, `catalogo`, `indice`,
`personas`, `prestamos`, `actividad`, `portadas`, `cliente_portadas`) no deben
usarse desde `ui/`.
"""
import base64
import csv
import json
import logging
import threading
from dataclasses import dataclass, field
from pathlib import Path

from pymongo.errors import ConnectionFailure, OperationFailure, PyMongoError

import config
from db_catalogo import CatalogoMongo
from db_libros import GestorLibros
from db_mongo import (INDICES, ErrorReplicaSet, RegistroActividad, conectar_mongo, direccion_segura,
                      marca_tiempo, preparar_base, verificar_replica_set)
from db_personas import GestorPersonas
from db_prestamos import GestorPrestamos
from modelos import MODELOS, ModeloEmbeddings, ModeloNoDisponible
from portadas import (ORIGEN_OPEN_LIBRARY, ORIGEN_OPERADOR, AlmacenPortadas, ClienteOpenLibrary,
                      ErrorPortada, foto_normalizada, png_ajustado)
from portadas import TAMANO_MAXIMO_BYTES as TAMANO_MAXIMO_IMAGEN
from seguridad import Cifrador, ControlAcceso, ErrorCifrado, ErrorLlave
from validaciones import QUITAR_FOTOGRAFIA, normalizar_isbn, normalizar_texto, validar_libro

log = logging.getLogger("biblioteca")


@dataclass
class ResultadoLote:
    total: int = 0
    agregados: list[str] = field(default_factory=list)
    rechazados: list[dict] = field(default_factory=list)


@dataclass
class ResultadoPortadas:
    """Resultado de `descargar_portadas`: listas de {"id", "titulo"}."""
    total: int = 0
    descargadas: list[dict] = field(default_factory=list)
    sin_portada: list[dict] = field(default_factory=list)
    cancelado: bool = False


MAX_FALLOS_DE_RED_SEGUIDOS = 3


@dataclass
class InformeSincronizacion:
    faltan_en_chroma: list[str] = field(default_factory=list)
    huerfanos_en_chroma: list[str] = field(default_factory=list)
    pendientes: list[str] = field(default_factory=list)

    @property
    def consistente(self) -> bool:
        return not (self.faltan_en_chroma or self.huerfanos_en_chroma or self.pendientes)


def leer_archivo_libros(ruta: str | Path) -> list[dict]:
    """Lee libros desde CSV (coma o punto y coma, UTF-8 con o sin BOM) o JSON."""
    ruta = Path(ruta)
    if ruta.suffix.lower() == ".json":
        with ruta.open(encoding="utf-8") as archivo:
            datos = json.load(archivo)
        if isinstance(datos, dict):
            datos = datos.get("libros", [])
        if not isinstance(datos, list):
            raise ValueError("El JSON debe ser una lista de libros o un objeto con la clave 'libros'.")
        return [d for d in datos if isinstance(d, dict)]
    with ruta.open(encoding="utf-8-sig", newline="") as archivo:
        muestra = archivo.read(4096)
        archivo.seek(0)
        delimitador = ";" if muestra.count(";") > muestra.count(",") else ","
        return list(csv.DictReader(archivo, delimiter=delimitador))


def _leer_imagen(ruta: str | Path) -> bytes:
    ruta = Path(ruta)
    try:
        if ruta.stat().st_size > TAMANO_MAXIMO_IMAGEN:
            raise ValueError("La imagen supera el tamaño máximo de 15 MB.")
        return ruta.read_bytes()
    except OSError as error:
        raise ValueError("No se pudo leer el archivo de imagen.") from error


class ServicioBiblioteca:
    def __init__(self, db, catalogo: CatalogoMongo, indice: GestorLibros, personas: GestorPersonas,
                 prestamos: GestorPrestamos, actividad: RegistroActividad,
                 acceso: ControlAcceso | None = None, portadas: AlmacenPortadas | None = None,
                 cliente_portadas: ClienteOpenLibrary | None = None):
        self.db = db
        self.catalogo = catalogo
        self.indice = indice
        self.personas = personas
        self.prestamos = prestamos
        self.actividad = actividad
        self.acceso = acceso or ControlAcceso()
        self.portadas = portadas or AlmacenPortadas(db)
        self.cliente_portadas = cliente_portadas or ClienteOpenLibrary()
        self._detener_portadas = threading.Event()

    @classmethod
    def crear(cls, db=None, indice: GestorLibros | None = None, cifrador: Cifrador | None = None,
              acceso: ControlAcceso | None = None, portadas: AlmacenPortadas | None = None,
              cliente_portadas: ClienteOpenLibrary | None = None):
        if db is None:
            db = conectar_mongo()[config.MONGO_DB]
        verificar_replica_set(db.client)
        preparar_base(db)
        actividad = RegistroActividad(db)
        cifrador = cifrador or Cifrador()
        return cls(db, CatalogoMongo(db), indice or GestorLibros(),
                   GestorPersonas(db, cifrador, actividad), GestorPrestamos(db, actividad),
                   actividad, acceso, portadas, cliente_portadas)

    def _marcar_pendiente(self, libro_id: str):
        try:
            self.db.sync_pendientes.update_one({"_id": libro_id}, {"$set": {"fecha": marca_tiempo()}},
                                               upsert=True)
        except PyMongoError:
            log.error("No se pudo registrar la sincronización pendiente de %s", libro_id)

    def _resolver_pendiente(self, libro_id: str):
        self.db.sync_pendientes.delete_one({"_id": libro_id})

    def _pendientes(self) -> list[str]:
        return sorted(d["_id"] for d in self.db.sync_pendientes.find({}, {"_id": 1}))

    @staticmethod
    def _validar(datos: dict) -> dict:
        limpio, errores = validar_libro(datos)
        if errores:
            raise ValueError("\n".join(errores))
        return limpio

    def _comprobar_unicidad(self, libro: dict):
        if self.catalogo.existe(libro["id"]):
            raise ValueError(f"Ya existe un libro con id '{libro['id']}'.")
        dueno = self.catalogo.dueno_isbn(libro["isbn"])
        if dueno:
            raise ValueError(f"El ISBN {libro['isbn']} ya pertenece al libro '{dueno}'.")

    def validar_alta(self, datos: dict) -> dict:
        limpio = self._validar(datos)
        self._comprobar_unicidad(limpio)
        return limpio

    def alta_libro(self, datos: dict) -> str:
        libro = self.validar_alta(datos)
        self.indice.agregar([libro])
        try:
            self.catalogo.guardar(libro, nuevo=True)
        except Exception:
            try:
                self.indice.eliminar([libro["id"]])
            except Exception:
                self._marcar_pendiente(libro["id"])
            raise
        self.actividad.registrar("libro_alta", f"Alta del libro «{libro['titulo']}»", libro=libro["id"])
        return libro["id"]

    def importar_lote(self, registros: list[dict], progreso=None) -> ResultadoLote:
        resultado = ResultadoLote(total=len(registros))
        validos, ids_vistos, isbn_vistos = [], set(), set()
        for fila, datos in enumerate(registros, start=1):
            limpio, errores = validar_libro(datos)
            identificador = limpio.get("id") or "(sin id)"
            if not errores:
                isbn = normalizar_isbn(limpio["isbn"])
                if limpio["id"] in ids_vistos:
                    errores.append("id repetido dentro del archivo")
                elif self.catalogo.existe(limpio["id"]):
                    errores.append("ya existe un libro con ese id")
                if isbn in isbn_vistos:
                    errores.append("ISBN repetido dentro del archivo")
                elif self.catalogo.dueno_isbn(isbn):
                    errores.append(f"el ISBN ya pertenece al libro '{self.catalogo.dueno_isbn(isbn)}'")
            if errores:
                resultado.rechazados.append({"fila": fila, "id": identificador, "motivos": errores})
                continue
            ids_vistos.add(limpio["id"])
            isbn_vistos.add(normalizar_isbn(limpio["isbn"]))
            validos.append(limpio)

        if validos:
            ids = [libro["id"] for libro in validos]
            self.indice.agregar(validos, progreso)
            try:
                self.catalogo.guardar_lote(validos)
            except Exception:
                try:
                    self.indice.eliminar(ids)
                except Exception:
                    for libro_id in ids:
                        self._marcar_pendiente(libro_id)
                raise
            resultado.agregados = ids
            self.actividad.registrar("lote_importado", f"Importación por lote: {len(ids)} libro(s)",
                                     cantidad=len(ids), rechazados=len(resultado.rechazados))
        return resultado

    def importar_archivo(self, ruta: str | Path, progreso=None) -> ResultadoLote:
        return self.importar_lote(leer_archivo_libros(ruta), progreso)

    def actualizar_libro(self, libro_id: str, datos: dict):
        if not self.catalogo.existe(libro_id):
            raise ValueError(f"No existe el libro '{libro_id}'.")
        datos = {**datos, "id": libro_id}
        if self.prestamos.activo_de_libro(libro_id):
            datos["disponible"] = False
        libro = self._validar(datos)
        dueno = self.catalogo.dueno_isbn(libro["isbn"])
        if dueno and dueno != libro_id:
            raise ValueError(f"El ISBN {libro['isbn']} ya pertenece al libro '{dueno}'.")

        copia = self.indice.obtener(libro_id, con_embedding=True)
        # El vector solo se recalcula si cambió la sinopsis.
        cambia_indice = copia is None or copia["sinopsis"] != libro["sinopsis"]
        if copia is None:
            self.indice.agregar([libro])
        elif cambia_indice:
            self.indice.actualizar(libro)
        try:
            self.catalogo.guardar(libro, nuevo=False)
        except Exception:
            if cambia_indice:
                try:
                    if copia:
                        self.indice.restaurar(copia)
                    else:
                        self.indice.eliminar([libro_id])
                except Exception:
                    self._marcar_pendiente(libro_id)
            raise
        self._resolver_pendiente(libro_id)
        self.actividad.registrar("libro_actualizado", f"Actualización de «{libro['titulo']}»",
                                 libro=libro_id)

    def eliminar_libro(self, libro_id: str):
        libro = self.catalogo.obtener(libro_id)
        if not libro:
            raise ValueError(f"No existe el libro '{libro_id}'.")
        prestamo = self.prestamos.activo_de_libro(libro_id)
        if prestamo:
            raise ValueError(f"El libro está prestado a {prestamo['persona_id']}. "
                             "Primero registra la devolución.")
        copia = self.indice.obtener(libro_id, con_embedding=True)
        self.indice.eliminar([libro_id])
        try:
            self.catalogo.eliminar(libro_id)
        except Exception:
            try:
                if copia:
                    self.indice.restaurar(copia)
            except Exception:
                self._marcar_pendiente(libro_id)
            raise
        self._resolver_pendiente(libro_id)
        try:
            self.portadas.quitar(libro_id)
        except PyMongoError:
            log.warning("No se pudo borrar la portada del libro eliminado %s", libro_id)
        self.actividad.registrar("libro_eliminado", f"Eliminación de «{libro['titulo']}»",
                                 libro=libro_id)

    def _estado_libro(self, libro: dict, prestados: dict[str, str]) -> str:
        if libro["id"] in prestados:
            return "Prestado"
        return "Disponible" if libro.get("disponible") else "No disponible"

    def _prestados(self) -> dict[str, str]:
        return {p["libro_id"]: p["persona_id"] for p in self.prestamos.activos()}

    def catalogo_libros(self) -> list[dict]:
        prestados = self._prestados()
        libros = self.catalogo.listar()
        for libro in libros:
            libro["estado"] = self._estado_libro(libro, prestados)
            libro["prestado_a"] = prestados.get(libro["id"], "")
        return libros

    def obtener_libro(self, libro_id: str) -> dict | None:
        libro = self.catalogo.obtener(libro_id)
        if not libro:
            return None
        documento = self.indice.obtener(libro_id)
        libro["sinopsis"] = documento["sinopsis"] if documento else ""
        libro["indexado"] = documento is not None
        prestamo = self.prestamos.activo_de_libro(libro_id)
        libro["prestamo"] = prestamo
        libro["estado"] = "Prestado" if prestamo else ("Disponible" if libro["disponible"] else "No disponible")
        libro["portada"] = self.portadas.info(libro_id)
        return libro

    def buscar_libros(self, texto: str, cantidad: int, solo_disponibles: bool = False) -> list[dict]:
        if not texto.strip():
            return []
        candidatos = self.indice.buscar(texto, cantidad * 3 if solo_disponibles else cantidad)
        libros = self.catalogo.obtener_varios([c["id"] for c in candidatos])
        prestados = self._prestados()
        resultado = []
        for candidato in candidatos:
            libro = libros.get(candidato["id"])
            if not libro:
                continue
            libro = {**libro, "sinopsis": candidato["sinopsis"], "similitud": candidato["similitud"]}
            libro["estado"] = self._estado_libro(libro, prestados)
            if solo_disponibles and libro["estado"] != "Disponible":
                continue
            resultado.append(libro)
            if len(resultado) >= cantidad:
                break
        return resultado

    def filtrar_catalogo(self, texto: str = "", genero: str = "", anio: str | int = "",
                         idioma: str = "", estado: str = "") -> list[dict]:
        """Catálogo filtrado. Género, año, idioma y disponibilidad se consultan con `find`.

        El texto libre se compara después, ignorando acentos y mayúsculas.
        """
        filtro: dict = {}
        if genero:
            filtro["genero"] = genero
        if anio not in ("", None):
            try:
                filtro["anio"] = int(anio)
            except (TypeError, ValueError) as error:
                raise ValueError("El año del filtro debe ser un número.") from error
        if idioma:
            filtro["idioma"] = idioma
        prestados = self._prestados()
        if estado == "Prestado":
            filtro["_id"] = {"$in": list(prestados)}
        elif estado in ("Disponible", "No disponible"):
            filtro["disponible"] = estado == "Disponible"
            filtro["_id"] = {"$nin": list(prestados)}
        palabras = normalizar_texto(texto).split()
        resultado = []
        for libro in self.catalogo.buscar(filtro):
            if palabras:
                campos = normalizar_texto(" ".join(str(libro.get(c, "")) for c in
                                                   ("id", "titulo", "autor", "isbn", "editorial", "tema")))
                if not all(p in campos for p in palabras):
                    continue
            libro["estado"] = self._estado_libro(libro, prestados)
            libro["prestado_a"] = prestados.get(libro["id"], "")
            resultado.append(libro)
        return resultado

    def prestar(self, persona_id: str, libro_ids: list[str]) -> list[dict]:
        return self.prestamos.prestar(persona_id, libro_ids)

    def devolver(self, persona_id: str, prestamo_ids: list[str] | None = None) -> list[dict]:
        return self.prestamos.devolver(persona_id, prestamo_ids)

    def personas_con_prestamos(self) -> list[dict]:
        """Personas con préstamos activos (`$lookup` entre personas y préstamos)."""
        personas = self.personas.con_prestamos()
        for persona in personas:
            persona["prestamos"] = [self.prestamos._enriquecer(p) for p in persona["prestamos"]]
        return personas

    def eliminar_persona(self, persona_id: str):
        self.personas.eliminar(persona_id)

    def exportar_persona(self, persona_id: str) -> dict:
        datos = self.personas.exportar_datos(persona_id, self.prestamos.historial_de(persona_id))
        foto = self.personas.foto(persona_id)
        datos["fotografia_jpeg_base64"] = base64.b64encode(foto).decode("ascii") if foto else ""
        return datos

    def estadisticas(self) -> dict:
        total = self.catalogo.contar()
        disponibles = self.catalogo.contar_disponibles()
        activos = self.prestamos.activos()
        return {
            "libros": total,
            "disponibles": disponibles,
            "prestados": len(activos),
            "no_disponibles": max(total - disponibles - len(activos), 0),
            "personas": self.personas.contar(),
            "prestamos_activos": len(activos),
            "prestamos_vencidos": sum(1 for p in activos if p["vencido"]),
            "prestamos_historicos": self.prestamos.contar_total(),
            "personas_con_prestamo": len(self.prestamos.personas_con_prestamo()),
            "sync_pendientes": self.db.sync_pendientes.count_documents({}),
            "documentos_indice": self.indice.contar(),
        }

    def revisar_sincronizacion(self) -> InformeSincronizacion:
        """Compara los ids de MongoDB con los de Chroma."""
        en_mongo = set(self.catalogo.ids())
        en_chroma = self.indice.ids()
        return InformeSincronizacion(faltan_en_chroma=sorted(en_mongo - en_chroma),
                                     huerfanos_en_chroma=sorted(en_chroma - en_mongo),
                                     pendientes=self._pendientes())

    def reparar_sincronizacion(self) -> dict:
        """Resuelve las operaciones que quedaron a medias (colección `sync_pendientes`).

        Un libro de MongoDB sin documento en Chroma no puede reindexarse solo, porque la
        sinopsis únicamente vive en Chroma: se informa para editarlo y capturarla de nuevo.
        Los huérfanos que no estén marcados como pendientes no se borran, para no perder
        sinopsis si la aplicación apunta por error a otra base de MongoDB.
        """
        informe = self.revisar_sincronizacion()
        corregidos = 0
        for libro_id in informe.pendientes:
            if libro_id in informe.faltan_en_chroma:
                continue
            if libro_id in informe.huerfanos_en_chroma:
                self.indice.eliminar([libro_id])
            self._resolver_pendiente(libro_id)
            corregidos += 1
        return {"corregidos": corregidos, "sin_sinopsis": informe.faltan_en_chroma,
                "huerfanos": sorted(set(informe.huerfanos_en_chroma) - set(informe.pendientes))}

    def cambiar_modelo(self, clave: str, progreso=None) -> int:
        libros = self.catalogo.listar()
        sinopsis = self.indice.sinopsis_de([l["id"] for l in libros])
        sin_sinopsis = [l["id"] for l in libros if l["id"] not in sinopsis]
        if sin_sinopsis:
            raise ValueError("No se puede reindexar: faltan sinopsis en el índice para "
                             f"{len(sin_sinopsis)} libro(s). Revisa la sincronización.")
        fuente = [{**libro, "sinopsis": sinopsis[libro["id"]]} for libro in libros]
        cantidad = self.indice.cambiar_modelo(clave, fuente, progreso)
        self.actividad.registrar("modelo_cambiado", f"Modelo de embeddings: {clave}",
                                 modelo=clave, libros=cantidad, **(self.resumen_ultimo_cambio or {}))
        return cantidad

    @property
    def resumen_ultimo_cambio(self) -> dict | None:
        """Libros reutilizados, calculados y eliminados en el último cambio de modelo."""
        return self.indice.resumen_cambio

    en_memoria = False

    def descripcion_conexion(self) -> str:
        if self.en_memoria:
            return f"Demostración · base temporal {self.db.name} (se borra al cerrar)"
        return f"MongoDB {direccion_segura()} · base {self.db.name}"

    def mongo_disponible(self) -> bool:
        try:
            return bool(self.db.client.admin.command("ping").get("ok"))
        except PyMongoError:
            return False

    def info_sistema(self) -> dict:
        import gestor_modelos
        estado = self.db.client.admin.command("hello")
        try:
            version = self.db.client.server_info().get("version", "desconocida")
        except OperationFailure:
            version = "desconocida"
        nombres = ("libros", "personas", "prestamos", "portadas")
        return {"mongo_servidor": direccion_segura(), "mongo_db": self.db.name, "mongo_version": version,
                "mongo_replica_set": estado.get("setName", "—"),
                "colecciones": {n: self.db[n].count_documents({}) for n in nombres},
                "indices": sum(len(lista) for lista in INDICES.values()),
                "chroma_path": "en memoria (se borra al cerrar)" if self.en_memoria else config.CHROMA_PATH,
                "coleccion": self.indice.coleccion.name,
                "documentos": self.indice.contar(), **self.info_modelo(),
                "dir_modelos": str(gestor_modelos.directorio_modelos()),
                "descarga_permitida": config.PERMITIR_DESCARGA_MODELOS, **_info_entorno()}

    def estado_seguridad(self) -> dict:
        import os
        if os.environ.get("BIBLIOTECA_AES_KEY"):
            origen = "variable de entorno BIBLIOTECA_AES_KEY"
        else:
            origen = f"archivo {config.ARCHIVO_LLAVE_AES.name} en {config.DIR_SECRETOS.name}/ (excluido de git)"
        return {"origen_llave": origen,
                "fotografias": self.db.personas.count_documents({"fotografia": {"$exists": True}})}

    @property
    def clave_modelo(self) -> str:
        return self.indice.clave_modelo

    def info_modelo(self) -> dict:
        modelo = self.indice.modelo
        info = MODELOS.get(self.indice.clave_modelo, {})
        return {"modelo": self.indice.clave_modelo, "modelo_repositorio": info.get("nombre_completo", ""),
                "dimensiones": info.get("dim"), "max_tokens": info.get("max_tokens"),
                "modelo_cargado": bool(getattr(modelo, "cargado", False)),
                "dispositivo": modelo.descripcion_dispositivo()}

    def modelo_pendiente_de_descarga(self) -> bool:
        if not isinstance(self.indice.modelo, ModeloEmbeddings):
            return False
        import gestor_modelos
        return not gestor_modelos.esta_descargado(self.indice.clave_modelo)

    def precargar_modelo(self) -> dict:
        self.indice.modelo.embeber_consulta("calentamiento")
        return self.info_modelo()

    def catalogo_modelos(self) -> list[dict]:
        import gestor_modelos
        return [{"clave": clave, **datos, "descargado": gestor_modelos.esta_descargado(clave),
                 "activo": clave == self.indice.clave_modelo} for clave, datos in MODELOS.items()]

    def estado_modelo(self, clave: str | None = None) -> dict:
        import gestor_modelos
        return gestor_modelos.estado(clave or self.indice.clave_modelo)

    def descargar_modelo(self, clave: str | None = None, progreso=None) -> dict:
        """Descarga la revisión fijada y la valida. Lanza gestor_modelos.ErrorDescarga."""
        import gestor_modelos
        clave = clave or self.indice.clave_modelo
        gestor_modelos.descargar(clave, progreso)
        return gestor_modelos.validar(clave)

    def _modelo_para(self, clave: str | None):
        if clave in (None, self.indice.clave_modelo):
            return self.indice.modelo, False
        return ModeloEmbeddings(clave), True

    def contar_tokens(self, texto: str, clave: str | None = None) -> dict:
        clave = clave or self.indice.clave_modelo
        modelo, temporal = self._modelo_para(clave)
        try:
            tokens = modelo.contar_tokens(texto)
        finally:
            if temporal:
                modelo.liberar()
        maximo = MODELOS[clave]["max_tokens"]
        return {"clave": clave, "tokens": tokens, "palabras": len(texto.split()), "maximo": maximo,
                "cabe": tokens <= maximo}

    def revisar_cortes(self, clave: str | None = None) -> dict:
        clave = clave or self.indice.clave_modelo
        modelo, temporal = self._modelo_para(clave)
        try:
            titulos = {libro["id"]: libro["titulo"] for libro in self.catalogo.listar()}
            resultados = [(d["id"], titulos.get(d["id"], ""), modelo.contar_tokens(d["sinopsis"]))
                          for d in self.indice.todos()]
        finally:
            if temporal:
                modelo.liberar()
        maximo = MODELOS[clave]["max_tokens"]
        return {"clave": clave, "maximo": maximo, "resultados": sorted(resultados, key=lambda r: -r[2]),
                "cortadas": sum(1 for r in resultados if r[2] > maximo)}

    def contar_libros(self) -> int:
        return self.catalogo.contar()

    def _libro_existente(self, libro_id: str) -> dict:
        libro = self.catalogo.obtener(libro_id)
        if not libro:
            raise ValueError(f"No existe el libro '{libro_id}'.")
        return libro

    def portada_libro(self, libro_id: str, ancho: int = 180, alto: int = 270) -> bytes | None:
        """PNG de la portada ajustado a ancho×alto píxeles, o None si el libro no tiene portada."""
        return self.portadas.miniatura_png(libro_id, ancho, alto)

    def asignar_portada(self, libro_id: str, ruta: str | Path) -> dict:
        """Usa una imagen del equipo como portada. Lanza ValueError si el archivo no es válido."""
        self._libro_existente(libro_id)
        datos = _leer_imagen(ruta)
        info = self.portadas.guardar(libro_id, datos, ORIGEN_OPERADOR)
        self.actividad.registrar("portada", f"Portada asignada al libro {libro_id}", libro=libro_id)
        return info

    def quitar_portada(self, libro_id: str) -> bool:
        return self.portadas.quitar(libro_id)

    def _buscar_y_guardar_portada(self, libro: dict) -> bool:
        encontrada = self.cliente_portadas.buscar(libro["isbn"], libro["titulo"], libro["autor"])
        if not encontrada:
            return False
        imagen, url = encontrada
        try:
            self.portadas.guardar(libro["id"], imagen, ORIGEN_OPEN_LIBRARY, url)
        except ValueError:
            log.warning("Open Library devolvió una imagen no válida para %s", libro["id"])
            return False
        return True

    def buscar_portada(self, libro_id: str, reemplazar: bool = False) -> dict:
        """Busca la portada de un libro en Open Library. Lanza ValueError o ErrorPortada."""
        if not config.DESCARGAR_PORTADAS:
            raise ValueError("La búsqueda de portadas en internet está desactivada "
                             "(BIBLIOTECA_DESCARGAR_PORTADAS=0). Puedes elegir una imagen del equipo.")
        libro = self._libro_existente(libro_id)
        if not reemplazar and self.portadas.existe(libro_id):
            return {"encontrada": True, "nueva": False, "portada": self.portadas.info(libro_id)}
        encontrada = self._buscar_y_guardar_portada(libro)
        return {"encontrada": encontrada, "nueva": encontrada,
                "portada": self.portadas.info(libro_id) if encontrada else None}

    def estado_portadas(self) -> dict:
        ids = set(self.catalogo.ids())
        return {"total": len(ids), "con_portada": len(ids & self.portadas.ids()),
                "descarga_permitida": config.DESCARGAR_PORTADAS,
                "almacen": "colección «portadas» de MongoDB"}

    def descargar_portadas(self, progreso=None) -> ResultadoPortadas:
        """Busca en Open Library las portadas que faltan. `progreso(hechos, total, titulo)`.

        Se detiene con `detener_descarga_portadas()`. Lanza ErrorPortada si se pierde la conexión.
        """
        if not config.DESCARGAR_PORTADAS:
            raise ValueError("La búsqueda de portadas en internet está desactivada "
                             "(BIBLIOTECA_DESCARGAR_PORTADAS=0).")
        self._detener_portadas.clear()
        con_portada = self.portadas.ids()
        pendientes = [libro for libro in self.catalogo.listar() if libro["id"] not in con_portada]
        resultado = ResultadoPortadas(total=len(pendientes))
        fallos_seguidos = 0
        for hechos, libro in enumerate(pendientes, start=1):
            if self._detener_portadas.is_set():
                resultado.cancelado = True
                break
            try:
                encontrada = self._buscar_y_guardar_portada(libro)
                fallos_seguidos = 0
            except ErrorPortada:
                fallos_seguidos += 1
                if fallos_seguidos >= MAX_FALLOS_DE_RED_SEGUIDOS:
                    raise
                encontrada = False
            destino = resultado.descargadas if encontrada else resultado.sin_portada
            destino.append({"id": libro["id"], "titulo": libro["titulo"]})
            if progreso:
                progreso(hechos, len(pendientes), libro["titulo"])
        if resultado.descargadas:
            self.actividad.registrar("portadas", f"Portadas descargadas: {len(resultado.descargadas)}",
                                     cantidad=len(resultado.descargadas))
        return resultado

    def detener_descarga_portadas(self):
        self._detener_portadas.set()

    @staticmethod
    def _fotografia_de(datos: dict) -> tuple[bytes | None, bool]:
        """Interpreta datos["fotografia"]: "" conserva, una ruta reemplaza, QUITAR_FOTOGRAFIA borra."""
        valor = str(datos.get("fotografia") or "").strip()
        if not valor:
            return None, False
        if valor == QUITAR_FOTOGRAFIA:
            return None, True
        return foto_normalizada(_leer_imagen(valor)), False

    def registrar_persona(self, datos: dict) -> str:
        foto, _ = self._fotografia_de(datos)
        return self.personas.registrar(datos, foto)

    def actualizar_persona(self, persona_id: str, datos: dict):
        foto, quitar = self._fotografia_de(datos)
        self.personas.actualizar(persona_id, datos, foto, quitar)

    def foto_persona(self, persona_id: str, ancho: int = 160, alto: int = 200) -> bytes | None:
        """PNG de la fotografía descifrada, o None si la persona no tiene."""
        foto = self.personas.foto(persona_id)
        return png_ajustado(foto, ancho, alto) if foto else None

    def vista_previa_foto(self, ruta: str | Path, ancho: int = 120, alto: int = 150) -> bytes:
        """PNG de un archivo elegido, antes de guardarlo. Lanza ValueError si no es una imagen."""
        return png_ajustado(foto_normalizada(_leer_imagen(ruta)), ancho, alto)

    def obtener_persona(self, persona_id: str) -> dict | None:
        return self.personas.obtener(persona_id)

    def buscar_personas(self, texto: str = "", tipo_usuario: str | None = None,
                        solo_con_prestamos: bool = False) -> list[dict]:
        return self.personas.buscar(texto, tipo_usuario, solo_con_prestamos)

    def listar_personas(self) -> list[dict]:
        return self.personas.listar()

    def contar_personas(self) -> int:
        return self.personas.contar()

    @property
    def max_libros_por_persona(self) -> int:
        return self.prestamos.maximo

    def prestamos_activos(self, persona_id: str | None = None) -> list[dict]:
        return self.prestamos.activos_de(persona_id) if persona_id else self.prestamos.activos()

    def historial_prestamos(self, persona_id: str) -> list[dict]:
        return self.prestamos.historial_de(persona_id)

    def cupo_disponible(self, persona_id: str) -> int:
        return self.prestamos.cupo_disponible(persona_id)

    def actividad_reciente(self, cantidad: int = 20) -> list[dict]:
        return self.actividad.recientes(cantidad)

    @staticmethod
    def archivos_ejemplo() -> list[Path]:
        return sorted(config.DIR_DATOS.glob("libros_*.csv"))

    def importar_datos_ejemplo(self, progreso=None) -> ResultadoLote:
        registros = [fila for archivo in self.archivos_ejemplo() for fila in leer_archivo_libros(archivo)]
        return self.importar_lote(registros, progreso)


def _info_entorno() -> dict:
    import platform
    try:
        import torch
        gpu = torch.cuda.get_device_name(0) if torch.cuda.is_available() else "no disponible"
        version_torch = torch.__version__
    except ImportError:
        gpu, version_torch = "no disponible", "no instalado"
    return {"gpu": gpu, "python": platform.python_version(), "torch": version_torch}


def describir_error(error: Exception) -> dict:
    """Traduce una excepción del backend a {titulo, mensaje, tipo} para mostrarla al usuario.

    `tipo` es "aviso" (el usuario puede corregirlo) o "error"; `categoria` es validacion, modelo,
    mongo, integridad, red o inesperado. El mensaje nunca incluye datos personales.
    """
    import gestor_modelos
    if isinstance(error, ValueError):
        return {"titulo": "Revisa los datos", "mensaje": str(error), "tipo": "aviso", "categoria": "validacion"}
    if isinstance(error, ModeloNoDisponible):
        return {"titulo": "Modelo no disponible", "mensaje": str(error), "tipo": "error", "categoria": "modelo"}
    if isinstance(error, gestor_modelos.ErrorDescarga):
        return {"titulo": "Descarga del modelo", "mensaje": str(error), "tipo": "error", "categoria": "modelo"}
    if isinstance(error, ErrorReplicaSet):
        return {"titulo": "MongoDB sin replica set", "mensaje": str(error), "tipo": "error", "categoria": "mongo"}
    if isinstance(error, ConnectionFailure):
        return {"titulo": "Sin conexión con MongoDB",
                "mensaje": f"No se pudo comunicar con MongoDB en {direccion_segura()}. Verifica que el "
                           "servidor esté encendido (docker compose up -d) y vuelve a intentarlo.",
                "tipo": "error", "categoria": "mongo"}
    if isinstance(error, OperationFailure) and error.code in (13, 18):
        return {"titulo": "MongoDB rechazó la operación",
                "mensaje": "El usuario o la contraseña de MONGO_URI no son correctos o no tienen permiso.",
                "tipo": "error", "categoria": "mongo"}
    if isinstance(error, OperationFailure) and error.code == 121:
        return {"titulo": "El dato no cumple el esquema",
                "mensaje": "MongoDB rechazó el documento porque no cumple el esquema de la colección.",
                "tipo": "aviso", "categoria": "validacion"}
    if isinstance(error, ErrorCifrado):
        return {"titulo": "Error de integridad",
                "mensaje": "Un dato cifrado no pudo verificarse. Puede haber sido alterado o la llave no es la "
                           "correcta.", "tipo": "error", "categoria": "integridad"}
    if isinstance(error, ErrorPortada):
        return {"titulo": "Portadas", "mensaje": str(error), "tipo": "error", "categoria": "red"}
    if isinstance(error, ErrorLlave):
        return {"titulo": "Llave de cifrado inválida", "mensaje": str(error), "tipo": "error",
                "categoria": "integridad"}
    return {"titulo": "Error inesperado",
            "mensaje": f"La operación no se completó ({type(error).__name__}). El detalle técnico quedó en el "
                       "registro biblioteca.log.", "tipo": "error", "categoria": "inesperado"}
