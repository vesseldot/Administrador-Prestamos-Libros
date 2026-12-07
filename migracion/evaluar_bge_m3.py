"""Evaluación aislada de BAAI/bge-m3 frente al modelo actual (Qwen3-Embedding-0.6B).

No modifica el gestor de modelos, el catálogo de producción ni la ChromaDB de la aplicación:
- BGE-M3 se carga desde su carpeta de evaluación (revisión fija) con sentence-transformers.
- Qwen3 y MiniLM se cargan desde la caché existente, en modo solo lectura (local_files_only).
- Los índices se crean en una ChromaDB en memoria (EphemeralClient) y se descartan al terminar.

Cada modelo se mide en un proceso separado para que la memoria de la GPU de uno no contamine al otro:
    python migracion/evaluar_bge_m3.py --modelo bge-m3 --ruta-bge <carpeta> --salida resultados_bge.json
    python migracion/evaluar_bge_m3.py --modelo qwen3 --salida resultados_qwen.json
    python migracion/evaluar_bge_m3.py --modelo minilm --solo-largas --salida resultados_minilm.json
    python migracion/evaluar_bge_m3.py --modelo qwen3 --dispositivo cpu --solo-latencia --salida latencia_cpu_qwen.json

Comparación consulta por consulta de dos resultados ya calculados (no carga ningún modelo):
    python migracion/evaluar_bge_m3.py --comparar resultados_qwen.json resultados_bge.json --salida comparacion.json

Pruebas:
1. Estándar: 200 libros, 60 consultas etiquetadas (las mismas de evaluar_busqueda.py).
2. Sinopsis largas: cada documento es un mismo párrafo neutro (~250 tokens) seguido de la sinopsis.
   La información que distingue a cada libro queda después del token 128.
3. Latencia por consulta (media y p95) en GPU y, opcionalmente, en CPU.
4. Memoria: VRAM máxima (torch) y RAM del proceso (psutil).
5. --comparar: Hit@1, MRR y prueba de McNemar exacta sobre las consultas en español. Es descriptiva:
   con tan pocas consultas no es evidencia estadística concluyente.
"""
import argparse
import json
import math
import statistics
import sys
import time
from collections import defaultdict
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))

import chromadb  # noqa: E402
import psutil  # noqa: E402
from chromadb.config import Settings  # noqa: E402

import config  # noqa: E402
from db_libros import GestorLibros  # noqa: E402
from evaluar_busqueda import cargar_libros  # noqa: E402

CORTES = (1, 3, 5, 10)
PARRAFO_NEUTRO = (
    "Ficha de catalogación del acervo general. Este registro forma parte del inventario de la biblioteca y "
    "se elaboró siguiendo las normas internas de descripción bibliográfica. Antes de consultar el contenido, "
    "conviene recordar que todos los ejemplares se prestan por un periodo determinado, que la persona usuaria "
    "debe presentar su credencial vigente y que los materiales deben devolverse en buen estado, sin marcas ni "
    "páginas dobladas. La biblioteca revisa periódicamente el estado físico de cada volumen, actualiza su "
    "ubicación en la estantería y registra cualquier observación relevante para su conservación. Las fichas "
    "se agrupan por colección, se identifican con un código interno y se acompañan de una breve descripción "
    "del contenido, redactada por el personal de catalogación con fines informativos. Si un ejemplar presenta "
    "daños, se envía al área de encuadernación y se marca como no disponible hasta su reparación. Las "
    "personas usuarias pueden solicitar recomendaciones al personal, reservar títulos y sugerir nuevas "
    "adquisiciones mediante el formulario correspondiente. A continuación se incluye la descripción del "
    "contenido de la obra registrada en esta ficha:"
)


class ModeloBGE:
    """Envoltura mínima con la misma interfaz que ModeloEmbeddings que usa GestorLibros."""

    clave = "bge-m3"

    def __init__(self, ruta: str, dispositivo: str, max_tokens: int):
        import torch
        from sentence_transformers import SentenceTransformer
        argumentos = {"model_kwargs": {"dtype": torch.float16}} if dispositivo == "cuda" else {}
        self.modelo = SentenceTransformer(ruta, device=dispositivo, local_files_only=True, **argumentos)
        self.modelo.max_seq_length = max_tokens
        self.dispositivo = dispositivo
        self.cargado = True

    def _codificar(self, textos):
        return self.modelo.encode(list(textos), normalize_embeddings=True, batch_size=config.TAMANO_LOTE_EMBEDDINGS,
                                  show_progress_bar=False).astype("float32").tolist()

    def embeber_documentos(self, textos):
        return self._codificar(textos)

    def embeber_consulta(self, texto):
        return self._codificar([texto])[0]

    def contar_tokens(self, texto):
        return len(self.modelo.tokenizer(texto)["input_ids"])

    @property
    def tokenizador(self):
        return self.modelo.tokenizer

    def descripcion_dispositivo(self):
        return f"{self.dispositivo} · {'float16' if self.dispositivo == 'cuda' else 'float32'}"

    def liberar(self):
        self.modelo = None


def crear_modelo(nombre: str, dispositivo: str, ruta_bge: str | None):
    from modelos import ModeloEmbeddings
    if nombre == "bge-m3":
        return ModeloBGE(ruta_bge, dispositivo, max_tokens=8192)
    clave = {"qwen3": "qwen3-embedding-0.6b", "minilm": "paraphrase-multilingual-MiniLM-L12-v2"}[nombre]
    return ModeloEmbeddings(clave, dispositivo=dispositivo)


def tokenizador_de(modelo):
    return modelo.tokenizador if hasattr(modelo, "tokenizador") else modelo.modelo.tokenizer


def limites(modelo) -> dict:
    st = modelo.modelo
    configuracion = st[0].auto_model.config
    # sentence-transformers 6 renombró get_sentence_embedding_dimension a get_embedding_dimension.
    dimension = getattr(st, "get_embedding_dimension", None) or st.get_sentence_embedding_dimension
    return {"max_seq_length_usado": st.max_seq_length,
            "max_position_embeddings": getattr(configuracion, "max_position_embeddings", None),
            "tokenizer_model_max_length": getattr(st.tokenizer, "model_max_length", None),
            "dimension": dimension()}


def medir_busqueda(modelo, libros, consultas, documento=lambda libro: libro["sinopsis"]) -> dict:
    cliente = chromadb.EphemeralClient(settings=Settings(anonymized_telemetry=False))
    clave = "qwen3-embedding-0.6b"
    indice = GestorLibros(clave_modelo=clave, fabrica_modelo=lambda _c: modelo, cliente=cliente)
    nombre_coleccion = f"evaluacion_{int(time.time() * 1000)}"
    indice.coleccion = cliente.get_or_create_collection(nombre_coleccion, configuration={"hnsw": {"space": "cosine"}},
                                                        embedding_function=None)
    try:
        inicio = time.perf_counter()
        indice.agregar([{**libro, "sinopsis": documento(libro)} for libro in libros])
        indexado = time.perf_counter() - inicio
        aciertos = {k: 0 for k in CORTES}
        recall = {k: 0.0 for k in CORTES}
        reciproco, similitud_acierto, margen = 0.0, [], []
        categorias = defaultdict(lambda: {"n": 0, "hit1": 0, "hit3": 0, "mrr": 0.0})
        fallos, tiempos = [], []
        for consulta in consultas:
            inicio = time.perf_counter()
            resultados = indice.buscar(consulta["texto"], max(CORTES))
            tiempos.append(time.perf_counter() - inicio)
            ids = [r["id"] for r in resultados]
            relevantes = set(consulta["relevantes"])
            posicion = next((i + 1 for i, libro_id in enumerate(ids) if libro_id in relevantes), None)
            for k in CORTES:
                aciertos[k] += bool(posicion and posicion <= k)
                recall[k] += len(relevantes & set(ids[:k])) / len(relevantes)
            reciproco += 1 / posicion if posicion else 0
            if posicion:
                similitud_acierto.append(resultados[posicion - 1]["similitud"])
            correcta = next((r["similitud"] for r in resultados if r["id"] in relevantes), None)
            mejor_otra = next((r["similitud"] for r in resultados if r["id"] not in relevantes), None)
            if correcta is not None and mejor_otra is not None:
                margen.append(correcta - mejor_otra)
            categoria = categorias[consulta["categoria"]]
            categoria["n"] += 1
            categoria["hit1"] += posicion == 1
            categoria["hit3"] += bool(posicion and posicion <= 3)
            categoria["mrr"] += 1 / posicion if posicion else 0
            if posicion != 1:
                titulos = {l["id"]: l["titulo"] for l in libros}
                fallos.append({"id": consulta["id"], "texto": consulta["texto"], "posicion": posicion,
                               "primero": titulos.get(ids[0], "") if ids else ""})
    finally:
        cliente.delete_collection(nombre_coleccion)
    n = len(consultas)
    espanol = [c for c in consultas if c["categoria"] != "ingles"]
    return {"hit": {k: aciertos[k] / n for k in CORTES}, "recall": {k: recall[k] / n for k in CORTES},
            "mrr": reciproco / n, "indexado_s": indexado,
            "consulta_ms_media": 1000 * statistics.mean(tiempos),
            "consulta_ms_p95": 1000 * sorted(tiempos)[int(0.95 * (n - 1))],
            "similitud_media_acierto": statistics.mean(similitud_acierto) if similitud_acierto else None,
            "margen_medio": statistics.mean(margen) if margen else None,
            "categorias": {c: {**v, "mrr": v["mrr"] / v["n"]} for c, v in categorias.items()},
            "consultas_espanol": len(espanol), "fallos": fallos}


def latencia_consultas(modelo, consultas, repeticiones=1) -> dict:
    tiempos = []
    for _ in range(repeticiones):
        for consulta in consultas:
            inicio = time.perf_counter()
            modelo.embeber_consulta(consulta["texto"])
            tiempos.append(time.perf_counter() - inicio)
    tiempos.sort()
    return {"n": len(tiempos), "ms_media": 1000 * statistics.mean(tiempos),
            "ms_p95": 1000 * tiempos[int(0.95 * (len(tiempos) - 1))]}


def mcnemar_exacto(b: int, c: int) -> float:
    """Valor p de dos colas de la prueba de McNemar exacta: Binomial(b + c, 1/2) sobre los pares discordantes."""
    n = b + c
    if n == 0:
        return 1.0
    return min(1.0, 2 * sum(math.comb(n, i) for i in range(min(b, c) + 1)) / 2 ** n)


def posiciones_por_consulta(prueba: dict, ids: list) -> dict:
    """Posición del primer libro correcto en cada consulta: 1 si no está en 'fallos'; None si quedó fuera del top 10."""
    posiciones = dict.fromkeys(ids, 1)
    for fallo in prueba["fallos"]:
        posiciones[fallo["id"]] = fallo["posicion"]
    return posiciones


def comparar_espanol(rutas: list, consultas: list) -> dict:
    """Compara dos archivos de resultados consulta por consulta, solo con las consultas en español."""
    resultados = [json.loads(Path(ruta).read_text(encoding="utf-8")) for ruta in rutas]
    a, b = (r["modelo"] for r in resultados)
    ids = [c["id"] for c in consultas]
    espanol = [c["id"] for c in consultas if c["categoria"] != "ingles"]
    salida = {
        "metodo": "Hit@1 y MRR por consulta; prueba de McNemar exacta (binomial de dos colas, p = 1/2) "
                  "sobre los pares discordantes de Hit@1. Solo consultas en español.",
        "advertencia": "Descriptivo: muestra pequeña de consultas redactadas por el equipo. No es evidencia "
                       "estadística concluyente (docs/migracion/ETAPA2_MONGODB.md, sección 5.3).",
        "fuentes": [Path(ruta).name for ruta in rutas],
        "consultas": "datos/consultas_evaluacion.json, sin la categoría 'ingles'",
        "n": len(espanol),
        "excluidas": [i for i in ids if i not in espanol],
    }
    for prueba in ("estandar", "sinopsis_largas"):
        posiciones = {}
        for r in resultados:
            if r.get("consultas") != len(ids) or prueba not in r:
                raise SystemExit(f"{r['modelo']}: no corresponde a las {len(ids)} consultas actuales o le falta '{prueba}'.")
            p = posiciones_por_consulta(r[prueba], ids)
            # La reconstrucción a partir de 'fallos' debe reproducir el Hit@1 y el MRR guardados (60 consultas).
            hit1 = sum(v == 1 for v in p.values()) / len(ids)
            mrr = sum(1 / v for v in p.values() if v) / len(ids)
            if not (math.isclose(hit1, r[prueba]["hit"]["1"]) and math.isclose(mrr, r[prueba]["mrr"])):
                raise SystemExit(f"{r['modelo']}/{prueba}: las posiciones reconstruidas no reproducen Hit@1 y MRR.")
            posiciones[r["modelo"]] = p
        fila = {m: {"hit1": sum(p[i] == 1 for i in espanol) / len(espanol),
                    "mrr": sum(1 / p[i] for i in espanol if p[i]) / len(espanol),
                    "fuera_top10": sum(p[i] is None for i in espanol)} for m, p in posiciones.items()}
        pa, pb = posiciones[a], posiciones[b]
        solo_a = [i for i in espanol if pa[i] == 1 and pb[i] != 1]
        solo_b = [i for i in espanol if pb[i] == 1 and pa[i] != 1]
        discordantes = len(solo_a) + len(solo_b)
        fila["mcnemar_hit1"] = {
            "aciertan_ambos": sum(pa[i] == 1 and pb[i] == 1 for i in espanol),
            "fallan_ambos": sum(pa[i] != 1 and pb[i] != 1 for i in espanol),
            f"solo_acierta_{a}": {"n": len(solo_a), "consultas": solo_a},
            f"solo_acierta_{b}": {"n": len(solo_b), "consultas": solo_b},
            "pares_discordantes": discordantes,
            "p_exacto_dos_colas": float(f"{mcnemar_exacto(len(solo_a), len(solo_b)):.4g}"),
            "p_minimo_posible": float(f"{mcnemar_exacto(discordantes, 0):.4g}"),
        }
        salida[prueba] = fila
    return salida


def main():
    parser = argparse.ArgumentParser()
    accion = parser.add_mutually_exclusive_group(required=True)
    accion.add_argument("--modelo", choices=["bge-m3", "qwen3", "minilm"])
    accion.add_argument("--comparar", nargs=2, metavar=("RESULTADOS_A", "RESULTADOS_B"),
                        help="compara dos resultados consulta por consulta (español, McNemar exacto)")
    parser.add_argument("--ruta-bge")
    parser.add_argument("--dispositivo", default="cuda")
    parser.add_argument("--solo-largas", action="store_true", help="solo la prueba de sinopsis largas (control)")
    parser.add_argument("--solo-latencia", action="store_true", help="solo la latencia de las consultas (p. ej., en CPU)")
    parser.add_argument("--salida", required=True)
    args = parser.parse_args()

    consultas = json.loads((config.DIR_DATOS / "consultas_evaluacion.json").read_text(encoding="utf-8"))
    consultas = consultas["consultas"] if isinstance(consultas, dict) else consultas
    if args.comparar:
        resultado = comparar_espanol(args.comparar, consultas)
        Path(args.salida).write_text(json.dumps(resultado, ensure_ascii=False, indent=1), encoding="utf-8")
        print(json.dumps({k: resultado[k] for k in ("estandar", "sinopsis_largas")}, ensure_ascii=False, indent=1))
        return

    import torch
    usa_gpu = args.dispositivo == "cuda" and torch.cuda.is_available()
    if usa_gpu:
        torch.cuda.reset_peak_memory_stats()
    proceso = psutil.Process()
    libros = cargar_libros()

    inicio = time.perf_counter()
    modelo = crear_modelo(args.modelo, "cuda" if usa_gpu else "cpu", args.ruta_bge)
    modelo.embeber_consulta("calentamiento")
    carga_s = time.perf_counter() - inicio
    vram_cargado = torch.cuda.max_memory_allocated() / 1024 ** 3 if usa_gpu else None

    tokenizador = tokenizador_de(modelo)
    tokens = sorted(len(tokenizador(l["sinopsis"])["input_ids"]) for l in libros)
    largos = sorted(len(tokenizador(PARRAFO_NEUTRO + "\n\n" + l["sinopsis"])["input_ids"]) for l in libros)
    neutro = len(tokenizador(PARRAFO_NEUTRO)["input_ids"])
    resultado = {"modelo": args.modelo, "dispositivo": modelo.descripcion_dispositivo(), "carga_s": carga_s,
                 "limites": limites(modelo), "libros": len(libros), "consultas": len(consultas),
                 "tokens_sinopsis": {"min": tokens[0], "mediana": tokens[len(tokens) // 2], "max": tokens[-1],
                                     "mas_de_128": sum(t > 128 for t in tokens)},
                 "tokens_documento_largo": {"parrafo_neutro": neutro, "min": largos[0], "max": largos[-1]}}
    if not args.solo_largas and not args.solo_latencia:
        resultado["estandar"] = medir_busqueda(modelo, libros, consultas)
    if not args.solo_latencia:
        resultado["sinopsis_largas"] = medir_busqueda(modelo, libros, consultas,
                                                      documento=lambda l: PARRAFO_NEUTRO + "\n\n" + l["sinopsis"])
    resultado["latencia_consulta"] = latencia_consultas(modelo, consultas, repeticiones=3)
    resultado["vram_gb"] = {"tras_cargar": vram_cargado,
                            "pico": torch.cuda.max_memory_allocated() / 1024 ** 3 if usa_gpu else None}
    resultado["ram_proceso_gb"] = proceso.memory_info().rss / 1024 ** 3
    Path(args.salida).write_text(json.dumps(resultado, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({k: v for k, v in resultado.items() if k not in ("estandar", "sinopsis_largas")},
                     ensure_ascii=False))


if __name__ == "__main__":
    main()
