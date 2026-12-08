"""Administrador de Préstamos de Libros.

Python + Tkinter + MongoDB (catálogo, personas y préstamos) + ChromaDB (búsqueda semántica).
Ejecutar:  python main.py
"""
import importlib.util
import os
import subprocess
import sys
from pathlib import Path

DEPENDENCIAS = ("chromadb", "pymongo", "sentence_transformers", "cryptography", "dotenv")


def _entornos_virtuales():
    carpeta = Path(__file__).resolve().parent
    for base in (carpeta / ".venv", carpeta.parent / ".venv"):
        for interprete in (base / "Scripts" / "python.exe", base / "bin" / "python"):
            if interprete.exists():
                yield interprete


def asegurar_entorno():
    """Si faltan dependencias, vuelve a lanzar el programa con el Python del entorno virtual."""
    faltantes = [m for m in DEPENDENCIAS if importlib.util.find_spec(m) is None]
    if not faltantes:
        return
    actual = Path(sys.executable).resolve()
    for interprete in _entornos_virtuales():
        if interprete.resolve() != actual and not os.environ.get("BIBLIOTECA_RELANZADO"):
            print(f"Faltan {', '.join(faltantes)} en {actual}.\nUsando el entorno virtual {interprete}…", flush=True)
            entorno = {**os.environ, "BIBLIOTECA_RELANZADO": "1"}
            sys.exit(subprocess.call([str(interprete), str(Path(__file__).resolve()), *sys.argv[1:]], env=entorno))
    sys.exit(f"Faltan dependencias en {actual}: {', '.join(faltantes)}.\n"
             "Activa el entorno virtual del proyecto o instala con:  pip install -r requirements.txt")


if __name__ == "__main__":
    asegurar_entorno()

import logging  # noqa: E402
import tkinter as tk  # noqa: E402
from logging.handlers import RotatingFileHandler  # noqa: E402
from tkinter import messagebox  # noqa: E402

import config  # noqa: E402


def configurar_registro():
    manejador = RotatingFileHandler(config.BASE_DIR / "biblioteca.log", maxBytes=1_000_000, backupCount=2,
                                    encoding="utf-8")
    manejador.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    registro = logging.getLogger("biblioteca")
    registro.setLevel(logging.INFO)
    registro.addHandler(manejador)
    return registro


def activar_alta_densidad():
    """Evita que Windows escale la ventana como mapa de bits en pantallas de alta densidad."""
    try:
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except (AttributeError, OSError):
        pass


def error_de_arranque(titulo: str, mensaje: str):
    raiz = tk.Tk()
    raiz.withdraw()
    messagebox.showerror(titulo, mensaje)
    raiz.destroy()


def main():
    registro = configurar_registro()
    activar_alta_densidad()
    errores = config.validar()
    if errores:
        registro.error("Configuración inválida: %d problema(s)", len(errores))
        return error_de_arranque("Configuración inválida",
                                 "Corrige estos valores en el archivo .env (ver .env.example):\n\n• "
                                 + "\n• ".join(errores))
    for aviso in config.advertencias():
        registro.warning(aviso)
    from pymongo.errors import ConnectionFailure, PyMongoError

    from db_mongo import ErrorReplicaSet, direccion_segura
    from seguridad import ErrorLlave
    from servicios import ServicioBiblioteca, describir_error
    try:
        servicio = ServicioBiblioteca.crear()
    except ConnectionFailure as error:
        registro.error("MongoDB no disponible: %s", type(error).__name__)
        return error_de_arranque(
            "No se pudo conectar a MongoDB",
            f"No se encontró MongoDB en {direccion_segura()}.\n\n"
            "Inicia el servidor antes de abrir el programa. En la carpeta del proyecto:\n"
            "   docker compose up -d\n\n"
            "Sin Docker, inicia mongod con --replSet rs0 y ejecuta rs.initiate() una sola vez\n"
            "(pasos completos en README.md). Revisa también MONGO_URI en .env.")
    except ErrorReplicaSet as error:
        registro.error("MongoDB sin replica set")
        return error_de_arranque("MongoDB sin replica set", str(error))
    except ErrorLlave as error:
        return error_de_arranque("Llave de cifrado inválida", str(error))
    except PyMongoError as error:
        registro.error("Error de MongoDB al arrancar: %s", type(error).__name__)
        descripcion = describir_error(error)
        return error_de_arranque(descripcion["titulo"], descripcion["mensaje"])

    from ui.app import AplicacionBiblioteca
    registro.info("Aplicación iniciada (base %s, modelo %s)", config.MONGO_DB, servicio.indice.clave_modelo)
    AplicacionBiblioteca(servicio).mainloop()
    registro.info("Aplicación cerrada")


if __name__ == "__main__":
    main()
