"""Índice semántico de libros en ChromaDB.

  ids        -> id del libro
  documents  -> sinopsis (se convierte en embedding)
  metadatas  -> únicamente el id, para regresar a MongoDB

Chroma solo sirve para buscar por significado. La ficha completa del libro vive en
MongoDB: la búsqueda regresa ids ordenados por parecido y con ellos se consulta allí.
"""
import chromadb
from chromadb.config import Settings

import config
from modelos import MODELOS, MODELO_POR_DEFECTO, ModeloEmbeddings, nombre_coleccion


def leer_modelo_activo() -> str:
    try:
        clave = config.ARCHIVO_MODELO_ACTIVO.read_text(encoding="utf-8").strip()
        if clave in MODELOS:
            return clave
    except OSError:
        pass
    return MODELO_POR_DEFECTO


def guardar_modelo_activo(clave: str):
    config.ARCHIVO_MODELO_ACTIVO.write_text(clave, encoding="utf-8")


def metadatos_de(libro: dict) -> dict:
    """Lo único que Chroma guarda además de la sinopsis y su vector: el id."""
    return {"id": libro["id"]}


def _lista(valor):
    return valor.tolist() if hasattr(valor, "tolist") else list(valor)


class GestorLibros:
    LOTE_BORRADO = 500

    def __init__(self, ruta_chroma: str = config.CHROMA_PATH, clave_modelo: str | None = None,
                 fabrica_modelo=ModeloEmbeddings, cliente=None):
        self.cliente = cliente or chromadb.PersistentClient(
            path=ruta_chroma, settings=Settings(anonymized_telemetry=False))
        self._fabrica_modelo = fabrica_modelo
        clave = clave_modelo or leer_modelo_activo()
        self.clave_modelo = clave
        self.modelo = fabrica_modelo(clave)
        self.coleccion = self._abrir_coleccion(clave)
        self.resumen_cambio: dict | None = None

    def _abrir_coleccion(self, clave: str):
        return self.cliente.get_or_create_collection(
            name=nombre_coleccion(clave),
            configuration={"hnsw": {"space": "cosine"}},
            metadata={"modelo": MODELOS[clave]["nombre_completo"], "dimensiones": MODELOS[clave]["dim"],
                      "revision": MODELOS[clave]["revision"]},
            embedding_function=None)

    def _agregar_en_lotes(self, coleccion, modelo, libros: list[dict], progreso=None):
        lote = config.TAMANO_LOTE_EMBEDDINGS
        for inicio in range(0, len(libros), lote):
            grupo = libros[inicio:inicio + lote]
            sinopsis = [libro["sinopsis"] for libro in grupo]
            coleccion.upsert(ids=[libro["id"] for libro in grupo], documents=sinopsis,
                             metadatas=[metadatos_de(libro) for libro in grupo],
                             embeddings=modelo.embeber_documentos(sinopsis))
            if progreso:
                progreso(min(inicio + lote, len(libros)), len(libros))

    def agregar(self, libros: list[dict], progreso=None):
        self._agregar_en_lotes(self.coleccion, self.modelo, libros, progreso)

    def actualizar(self, libro: dict):
        """Recalcula el vector. Solo hace falta cuando cambia la sinopsis."""
        self.coleccion.update(ids=[libro["id"]], documents=[libro["sinopsis"]],
                              metadatas=[metadatos_de(libro)],
                              embeddings=self.modelo.embeber_documentos([libro["sinopsis"]]))

    def eliminar(self, ids: list[str]):
        if ids:
            self.coleccion.delete(ids=list(ids))

    def obtener(self, libro_id: str, con_embedding: bool = False) -> dict | None:
        incluir = ["documents", "metadatas"] + (["embeddings"] if con_embedding else [])
        resultado = self.coleccion.get(ids=[libro_id], include=incluir)
        if not resultado["ids"]:
            return None
        registro = {"id": libro_id, "sinopsis": resultado["documents"][0],
                    "metadatos": resultado["metadatas"][0]}
        if con_embedding:
            registro["embedding"] = _lista(resultado["embeddings"][0])
        return registro

    def sinopsis_de(self, ids: list[str]) -> dict[str, str]:
        if not ids:
            return {}
        resultado = self.coleccion.get(ids=list(ids), include=["documents"])
        return dict(zip(resultado["ids"], resultado["documents"]))

    def restaurar(self, registro: dict):
        """Reinserta un documento a partir de una copia tomada con `obtener(con_embedding=True)`."""
        argumentos = {"ids": [registro["id"]], "documents": [registro["sinopsis"]],
                      "metadatas": [registro["metadatos"]]}
        if registro.get("embedding") is not None:
            argumentos["embeddings"] = [registro["embedding"]]
        else:
            argumentos["embeddings"] = self.modelo.embeber_documentos([registro["sinopsis"]])
        self.coleccion.upsert(**argumentos)

    def ids(self) -> set[str]:
        return set(self.coleccion.get(include=[])["ids"])

    def todos(self) -> list[dict]:
        resultado = self.coleccion.get(include=["documents"])
        return [{"id": i, "sinopsis": d} for i, d in zip(resultado["ids"], resultado["documents"])]

    def contar(self) -> int:
        return self.coleccion.count()

    def buscar(self, texto: str, cantidad: int) -> list[dict]:
        """Búsqueda semántica por sinopsis. Regresa id, sinopsis y similitud, del más parecido al menos."""
        total = self.contar()
        if total == 0 or not texto.strip():
            return []
        resultado = self.coleccion.query(
            query_embeddings=[self.modelo.embeber_consulta(texto)],
            n_results=min(cantidad, total), include=["documents", "distances"])
        return [{"id": i, "sinopsis": d, "similitud": round(1 - dist, 4)}
                for i, d, dist in zip(resultado["ids"][0], resultado["documents"][0],
                                      resultado["distances"][0])]

    def _sincronizar_coleccion(self, coleccion, modelo, libros: list[dict], progreso=None,
                               revision: str | None = None) -> dict:
        """Deja `coleccion` al día con `libros` conservando lo que ese modelo ya había procesado.

        Un libro se reutiliza si su sinopsis guardada coincide con la actual; solo los que faltan o
        cambiaron se convierten en vectores. Cada lote queda guardado al terminar, de modo que una
        interrupción no pierde el avance y el siguiente intento continúa desde ahí.

        Si la colección se calculó con otra revisión del modelo (o no la tiene anotada), ningún vector
        se reutiliza: se recalculan todos y, al terminar, se anota la revisión actual.
        """
        guardados = coleccion.get(include=["documents"])
        metadatos_coleccion = dict(coleccion.metadata or {})
        misma_revision = revision is None or metadatos_coleccion.get("revision") == revision
        vigentes = dict(zip(guardados["ids"], guardados["documents"])) if misma_revision else {}
        ids_fuente = {libro["id"] for libro in libros}
        sobrantes = [i for i in guardados["ids"] if i not in ids_fuente]
        for inicio in range(0, len(sobrantes), self.LOTE_BORRADO):
            coleccion.delete(ids=sobrantes[inicio:inicio + self.LOTE_BORRADO])
        reutilizables = [libro for libro in libros if vigentes.get(libro["id"]) == libro["sinopsis"]]
        pendientes = [libro for libro in libros if vigentes.get(libro["id"]) != libro["sinopsis"]]
        self._agregar_en_lotes(coleccion, modelo, pendientes, progreso)
        if not misma_revision:
            coleccion.modify(metadata={**metadatos_coleccion, "revision": revision})
        return {"reutilizados": len(reutilizables), "calculados": len(pendientes), "eliminados": len(sobrantes)}

    def cambiar_modelo(self, nueva_clave: str, libros: list[dict], progreso=None) -> int:
        """Pasa al modelo `nueva_clave` aprovechando lo que ya procesó y solo conmuta si todo salió bien."""
        if nueva_clave not in MODELOS:
            raise ValueError(f"Modelo desconocido: {nueva_clave}")
        if nueva_clave == self.clave_modelo:
            total = self.contar()
            self.resumen_cambio = {"reutilizados": total, "calculados": 0, "eliminados": 0}
            return total
        nuevo_modelo = self._fabrica_modelo(nueva_clave)
        nueva_coleccion = self._abrir_coleccion(nueva_clave)
        try:
            resumen = self._sincronizar_coleccion(nueva_coleccion, nuevo_modelo, libros, progreso,
                                                  MODELOS[nueva_clave]["revision"])
        except Exception:
            nuevo_modelo.liberar()
            raise
        anterior = self.modelo
        self.modelo, self.coleccion, self.clave_modelo = nuevo_modelo, nueva_coleccion, nueva_clave
        self.resumen_cambio = resumen
        guardar_modelo_activo(nueva_clave)
        if hasattr(anterior, "liberar"):
            anterior.liberar()
        return len(libros)
