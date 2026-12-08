"""Pruebas de integración de la capa MongoDB contra la instancia REAL (servicio MongoDB-Biblioteca, replica set rs0).

Solo se ejecutan si se pide expresamente:

    $env:BIBLIOTECA_PRUEBAS_MONGODB = "1"; python -m pytest tests/test_mongo_integracion.py -v

- Base aislada: `biblioteca_verificacion`, la base desechable en la que app_biblioteca ya tiene readWrite desde la
  etapa 2. No hizo falta ampliar ningún permiso. La base `biblioteca` del proyecto, Redis y ChromaDB no se tocan
  (la última prueba compara la base del proyecto antes y después).
- app_biblioteca hace todas las operaciones normales; admin_biblioteca solo prepara la base (collMod, createIndex)
  y simula estados anteriores del esquema.
- Sin mongomock: validadores, índices y transacciones son los del servidor real.
- Limpieza: solo se eliminan las colecciones que crean estas pruebas y solo en la base desechable, que desaparece
  al terminar (así lo espera también migracion/verificar_mongodb.py).
"""
import os
import re
import threading
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone

import pytest

pytestmark = pytest.mark.skipif(os.environ.get("BIBLIOTECA_PRUEBAS_MONGODB") != "1",
                                reason="pruebas con el MongoDB real: define BIBLIOTECA_PRUEBAS_MONGODB=1")

from pymongo.errors import OperationFailure, WriteError  # noqa: E402

import config  # noqa: E402
import db_mongo  # noqa: E402
import esquemas_mongo as em  # noqa: E402
from conftest import isbn_valido, libro_ejemplo, persona_ejemplo  # noqa: E402
from db_catalogo_mongo import CatalogoMongo  # noqa: E402
from db_mongo import BASE_VERIFICACION, ConexionMongo  # noqa: E402
from db_personas_mongo import GestorPersonasMongo, PersonaNoEncontrada  # noqa: E402
from db_prestamos_mongo import GestorPrestamosMongo  # noqa: E402
from seguridad import Cifrador  # noqa: E402
from validaciones import CAMPOS_METADATOS_LIBRO, calcular_edad  # noqa: E402

COLECCION_AJENA = "ajena_de_prueba"
AHORA = datetime(2026, 12, 7, 17, 20, tzinfo=timezone.utc)
LIMITE = datetime(2026, 12, 21, tzinfo=timezone.utc)


def _limpiar(db):
    """Elimina SOLO las colecciones de estas pruebas y SOLO en la base desechable."""
    assert db.name == BASE_VERIFICACION, "la limpieza nunca se ejecuta fuera de la base de verificación"
    for nombre in [*em.ESQUEMAS, COLECCION_AJENA]:
        db.drop_collection(nombre)


def _foto_base_proyecto(admin: ConexionMongo) -> dict:
    base = admin.cliente[admin.cfg.base]
    return {nombre: base[nombre].count_documents({}) for nombre in base.list_collection_names()}


@pytest.fixture(scope="module")
def conexiones():
    cfg_app = db_mongo.cargar_configuracion("app")
    cfg_admin = db_mongo.cargar_configuracion("admin")
    assert cfg_app.base != BASE_VERIFICACION
    app = ConexionMongo(cfg_app, base=BASE_VERIFICACION)
    admin = ConexionMongo(cfg_admin, base=BASE_VERIFICACION)
    try:
        app.verificar()
        ajenas = set(app.db.list_collection_names()) - set(em.ESQUEMAS) - {COLECCION_AJENA}
        if ajenas:
            pytest.skip(f"{BASE_VERIFICACION} tiene colecciones que no son de estas pruebas ({sorted(ajenas)}); "
                        "no se tocan.")
        app.foto_inicial_proyecto = _foto_base_proyecto(admin)
        yield app, admin
    finally:
        if not app.cerrada:
            _limpiar(app.db)
        app.cerrar()
        admin.cerrar()


@pytest.fixture
def base_vacia(conexiones):
    app, admin = conexiones
    _limpiar(app.db)
    return app.db, admin.db


@pytest.fixture
def base(conexiones):
    """Base preparada por el administrador; la prueba trabaja con el usuario de la aplicación."""
    app, admin = conexiones
    _limpiar(app.db)
    em.preparar_base(admin.db)
    return app.db


@pytest.fixture
def repos(base, cifrador):
    return CatalogoMongo(base), GestorPersonasMongo(base, cifrador), GestorPrestamosMongo(base)


def _ids(libros):
    return [libro["id"] for libro in libros]


# Documentos construidos a mano (sin repositorios) para probar el validador del servidor.
def libro_valido(**cambios):
    documento = {"id": "libro01", "isbn": "978-0-306-40615-7", "isbn_normalizado": "9780306406157", "titulo": "1984",
                 "autor": "George Orwell", "anio": 1949, "editorial": "Debolsillo", "genero": "distopia",
                 "tema": "vigilancia", "idioma": "es", "pasta": "blanda", "paginas": 352, "calificacion": 4.6,
                 "disponible": True, "fecha_alta": AHORA, "fecha_actualizacion": AHORA}
    return {**documento, **cambios}


def persona_valida(cifrador, **cambios):
    datos = persona_ejemplo()
    documento = {"id": "P0001",
                 **{c: cifrador.cifrar(datos[c], f"persona:P0001:{c}") for c in em.CAMPOS_CIFRADOS_PERSONA},
                 "tipo_usuario": "Alumno", "acepta_aviso_privacidad": True,
                 "correo_hash": cifrador.hash_indice(datos["correo"]), "fecha_aviso": AHORA,
                 "fecha_registro": AHORA, "fecha_actualizacion": AHORA, "prestamos_activos": 0}
    return {**documento, **cambios}


def elemento(libro_id="libro01", estado="activo", fecha_devolucion=None):
    return {"libro_id": libro_id, "titulo": "1984", "autor": "George Orwell", "estado": estado,
            "fecha_devolucion": fecha_devolucion}


def prestamo_valido(**cambios):
    documento = {"id": "PR000001", "persona_id": "P0001", "fecha_prestamo": AHORA, "fecha_limite": LIMITE,
                 "estado": "activo", "libros": [elemento()]}
    return {**documento, **cambios}


def sin(documento, campo):
    return {c: v for c, v in documento.items() if c != campo}


# ======================================================================== 0. permisos (antes que nada)
def test_00_permisos_de_los_usuarios(conexiones):
    app, admin = conexiones
    info = app.cliente.admin.command("connectionStatus", showPrivileges=True)["authInfo"]
    roles = {(r["role"], r["db"]) for r in info["authenticatedUserRoles"]}

    def acciones(base):
        return {a for p in info["authenticatedUserPrivileges"]
                if p["resource"].get("db") == base and p["resource"].get("collection", "") == "" for a in p["actions"]}

    for base in (app.cfg.base, BASE_VERIFICACION):
        assert {"find", "insert", "update", "remove", "createCollection", "createIndex"} <= acciones(base), \
            f"app_biblioteca necesita readWrite en {base}; no se amplían permisos automáticamente"
        assert not {"collMod", "bypassDocumentValidation", "dropDatabase", "createUser"} & acciones(base)
    assert roles == {("readWrite", app.cfg.base), ("readWrite", BASE_VERIFICACION)}
    roles_admin = admin.cliente.admin.command("connectionStatus")["authInfo"]["authenticatedUserRoles"]
    assert {(r["role"], r["db"]) for r in roles_admin} == {("root", "admin")}


# ======================================================================== 1-2. conexión y replica set
def test_01_02_conexion_autenticada_y_replica_set(conexiones):
    app, _ = conexiones
    estado = app.verificar()
    assert estado["replica_set"] == app.cfg.replica_set == "rs0"
    assert estado["primario"] == f"{app.cfg.host}:{app.cfg.puerto}"
    usuarios = app.cliente.admin.command("connectionStatus")["authInfo"]["authenticatedUsers"]
    assert usuarios == [{"user": app.cfg.usuario, "db": app.cfg.auth_source}]
    hola = app.cliente.admin.command("hello")
    assert hola["isWritablePrimary"] and hola["setName"] == "rs0"
    assert app.disponible()


def test_01_credencial_incorrecta_y_servidor_inaccesible(conexiones):
    app, _ = conexiones
    mala = replace(app.cfg, contrasena="incorrecta-" + "x" * 12, timeout_ms=3000)
    with ConexionMongo(mala, base=BASE_VERIFICACION) as conexion:
        with pytest.raises(db_mongo.ErrorAutenticacionMongo) as error:
            conexion.verificar()
    assert "incorrecta-" not in str(error.value) and app.cfg.contrasena not in str(error.value)
    caida = replace(app.cfg, puerto=27099, timeout_ms=1500)
    with ConexionMongo(caida, base=BASE_VERIFICACION) as conexion:
        with pytest.raises(db_mongo.ErrorConexionMongo, match="MongoDB-Biblioteca"):
            conexion.verificar()
        assert not conexion.disponible()


# ======================================================================== 3-5. inicialización, colecciones y validadores
def test_03_04_05_inicializacion_idempotente(base_vacia):
    app_db, admin_db = base_vacia
    primera = em.preparar_base(admin_db)
    assert set(primera["colecciones"].values()) == {"creada"} and set(primera["colecciones"]) == set(em.ESQUEMAS)
    assert set(primera["indices"].values()) == {"creado"} and primera["meta"] == "creada" and primera["cambios"]
    meta = app_db.meta.find_one({"_id": em.ID_META})

    segunda = em.preparar_base(admin_db)
    assert set(segunda["colecciones"].values()) == {"sin_cambios"}
    assert set(segunda["indices"].values()) == {"sin_cambios"} and segunda["meta"] == "sin_cambios"
    assert not segunda["cambios"] and app_db.meta.find_one({"_id": em.ID_META}) == meta  # nada se reescribió

    opciones = {c["name"]: c["options"] for c in app_db.list_collections()}
    assert set(opciones) == set(em.ESQUEMAS)
    for nombre in em.ESQUEMAS:
        assert opciones[nombre]["validator"] == em.validador(nombre)
        assert (opciones[nombre]["validationLevel"], opciones[nombre]["validationAction"]) == ("strict", "error")
    for nombre, indices in em.INDICES.items():
        actuales = {i["name"]: i for i in app_db[nombre].list_indexes()}
        assert set(actuales) == {"_id_", *(i.nombre for i in indices)}  # ni más ni menos índices
        for indice in indices:
            assert list(actuales[indice.nombre]["key"]) == [indice.campo]
            assert actuales[indice.nombre].get("unique", False) is indice.unico
    assert "unique" not in {i["name"]: i for i in app_db.libros.list_indexes()}["isbn_normalizado"]  # D8
    comprobacion = em.comprobar_esquema(app_db)  # con el usuario de la aplicación: solo lectura
    assert comprobacion["ok"] and comprobacion["version_esquema"] == em.VERSION_ESQUEMA


def test_05_collmod_actualiza_un_validador_sin_borrar_documentos(base, conexiones):
    _, admin = conexiones
    catalogo = CatalogoMongo(base)
    catalogo.insertar(libro_ejemplo(1))
    admin.db.command("collMod", "libros", validator={"$jsonSchema": {"bsonType": "object", "required": ["id"]}})
    assert em.comprobar_esquema(base)["colecciones"]["libros"] == "validador_distinto"

    informe = em.preparar_base(admin.db)
    assert informe["colecciones"]["libros"] == "actualizada" and informe["meta"] == "actualizada"
    assert {v for k, v in informe["colecciones"].items() if k != "libros"} == {"sin_cambios"}
    assert catalogo.obtener("libro01")["titulo"] == "Libro 1"  # el documento existente se conserva
    assert em.comprobar_esquema(base)["ok"]


def test_05_documentos_incompatibles_detienen_la_preparacion(base, conexiones):
    _, admin = conexiones
    admin.db.command("collMod", "libros", validator={})  # simula una colección sin validador con un dato malo
    base.libros.insert_one({"id": "malo", "anio": "1949"})
    with pytest.raises(em.ErrorEsquema, match="1 documento"):
        em.preparar_base(admin.db)
    opciones = next(c["options"] for c in base.list_collections() if c["name"] == "libros")
    # MongoDB 9 guarda `collMod validator={}` como "sin validador" (la clave desaparece de las opciones).
    assert not opciones.get("validator") and base.libros.count_documents({}) == 1  # no cambió ni borró nada
    base.libros.delete_one({"id": "malo"})
    assert em.preparar_base(admin.db)["colecciones"]["libros"] == "actualizada"


def test_05_duplicados_impiden_crear_indices_unicos(base_vacia):
    app_db, admin_db = base_vacia
    admin_db.meta.insert_one({"_id": em.ID_META, "aplicacion": em.NOMBRE_APLICACION, "version_esquema": 1,
                              "creada": AHORA, "actualizada": AHORA})
    app_db.personas.insert_many([{"id": "P0001"}, {"id": "P0001"}])
    with pytest.raises(em.ErrorEsquema, match="repetidos"):
        em.preparar_base(admin_db)
    assert set(app_db.list_collection_names()) == {"meta", "personas"}  # no se creó nada más
    assert [i["name"] for i in app_db.personas.list_indexes()] == ["_id_"]


def test_05_base_ajena_se_rechaza_sin_cambios(base_vacia):
    app_db, admin_db = base_vacia
    app_db[COLECCION_AJENA].insert_one({"dato": "de otra aplicación"})
    with pytest.raises(em.BaseAjena):
        em.preparar_base(admin_db)
    assert app_db.list_collection_names() == [COLECCION_AJENA]
    assert not em.comprobar_esquema(app_db)["ok"]


def _sin_descripciones(valor):
    if isinstance(valor, dict):
        return {c: _sin_descripciones(v) for c, v in valor.items() if c != "description"}
    if isinstance(valor, list):
        return [_sin_descripciones(v) for v in valor]
    return valor


def _simular_version_1(admin_db):
    """Deja la base como la dejó la versión 1 del esquema (etapa 3 antes de D8): validador de libros sin
    descripciones, índice ÚNICO `isbn_normalizado_unico` y meta en la versión 1."""
    admin_db.command("collMod", "libros", validator=_sin_descripciones(em.validador("libros")))
    admin_db.libros.drop_index("isbn_normalizado")
    admin_db.libros.create_index([("isbn_normalizado", 1)], unique=True, name="isbn_normalizado_unico")
    admin_db.meta.update_one({"_id": em.ID_META}, {"$set": {"version_esquema": 1}})


def _foto_documentos(db):
    """Todos los documentos de datos (meta no: su versión cambia a propósito)."""
    return {c: sorted(db[c].find({}), key=lambda d: str(d["_id"])) for c in em.ESQUEMAS if c != "meta"}


def test_05_d8_migracion_v1_a_v2_idempotente_sin_borrar_documentos(base, conexiones, cifrador):
    _, admin = conexiones
    catalogo, personas = CatalogoMongo(base), GestorPersonasMongo(base, cifrador)
    catalogo.guardar_lote([libro_ejemplo(n) for n in range(1, 6)])
    personas.registrar(persona_ejemplo())
    _simular_version_1(admin.db)
    with pytest.raises(db_mongo.ErrorMongo):  # con el índice de la versión 1, otro ejemplar de la edición falla
        catalogo.insertar(libro_ejemplo(6, isbn=isbn_valido(1)))
    estado = em.comprobar_esquema(base)
    assert not estado["ok"] and estado["version_esquema"] == 1
    assert any("isbn_normalizado_unico" in p for p in estado["problemas"])
    antes = _foto_documentos(base)

    informe = em.preparar_base(admin.db)
    assert informe["indices"]["libros.isbn_normalizado"] == "creado"
    assert informe["indices"]["libros.isbn_normalizado_unico"] == "retirado"
    assert informe["colecciones"]["libros"] == "actualizada" and informe["meta"] == "actualizada"
    assert {v for k, v in informe["indices"].items() if not k.startswith("libros.isbn")} == {"sin_cambios"}
    assert _foto_documentos(base) == antes  # ningún documento se borró ni cambió (sí la marca de meta)
    indices = {i["name"]: i for i in base.libros.list_indexes()}
    assert set(indices) == {"_id_", "id_unico", "isbn_normalizado"} and "unique" not in indices["isbn_normalizado"]
    assert em.comprobar_esquema(base)["ok"] and base.meta.find_one()["version_esquema"] == em.VERSION_ESQUEMA

    segunda = em.preparar_base(admin.db)  # idempotente
    assert not segunda["cambios"] and set(segunda["indices"].values()) == {"sin_cambios"}
    catalogo.insertar(libro_ejemplo(6, isbn=isbn_valido(1)))  # ahora sí: segundo ejemplar de la edición
    assert catalogo.ids_por_isbn(isbn_valido(1)) == ["libro01", "libro06"]


def test_05_d8_un_indice_unico_que_no_es_de_la_version_1_no_se_retira(base, conexiones):
    _, admin = conexiones
    CatalogoMongo(base).insertar(libro_ejemplo(1))
    # Base ya en la versión 2 con un índice único sobre isbn_normalizado: no lo creó la versión 1, no se toca.
    admin.db.libros.create_index([("isbn_normalizado", 1)], unique=True, name="isbn_normalizado_unico")
    assert any("impide repetir" in p for p in em.comprobar_esquema(base)["problemas"])
    with pytest.raises(em.ErrorEsquema, match="índice único sobre 'isbn_normalizado'"):
        em.preparar_base(admin.db)
    assert {i["name"] for i in base.libros.list_indexes()} == {"_id_", "id_unico", "isbn_normalizado",
                                                               "isbn_normalizado_unico"}
    assert base.libros.count_documents({}) == 1
    admin.db.libros.drop_index("isbn_normalizado_unico")  # deshace la simulación (solo en la base desechable)
    assert em.comprobar_esquema(base)["ok"]


def test_05_la_aplicacion_no_puede_cambiar_ni_saltarse_el_esquema(base, conexiones):
    _, admin = conexiones
    with pytest.raises(OperationFailure) as error:
        base.command("collMod", "libros", validator={})
    assert error.value.code == db_mongo.CODIGO_NO_AUTORIZADO
    with pytest.raises(OperationFailure) as error:
        base.libros.insert_one({"id": "sin_validar"}, bypass_document_validation=True)
    assert error.value.code == db_mongo.CODIGO_NO_AUTORIZADO
    assert base.libros.count_documents({}) == 0
    admin.db.command("collMod", "prestamos", validator={})
    with pytest.raises(db_mongo.ErrorPermisoMongo, match="administrador"):
        em.preparar_base(base)  # el usuario de la aplicación no puede aplicar collMod


# ======================================================================== 6. rechazo de documentos inválidos
CASOS_INVALIDOS = [
    ("libros", "anio_texto", lambda c: libro_valido(anio="1949"), "anio"),
    ("libros", "paginas_texto", lambda c: libro_valido(paginas="352"), "paginas"),
    ("libros", "calificacion_entera", lambda c: libro_valido(calificacion=4), "calificacion"),
    ("libros", "calificacion_texto", lambda c: libro_valido(calificacion="4.6"), "calificacion"),
    ("libros", "calificacion_fuera_de_rango", lambda c: libro_valido(calificacion=5.5), "calificacion"),
    ("libros", "disponible_texto", lambda c: libro_valido(disponible="sí"), "disponible"),
    ("libros", "falta_titulo", lambda c: sin(libro_valido(), "titulo"), "titulo"),
    ("libros", "pasta_fuera_de_lista", lambda c: libro_valido(pasta="rústica"), "pasta"),
    ("libros", "isbn_normalizado_con_guiones", lambda c: libro_valido(isbn_normalizado="978-0306406157"),
     "isbn_normalizado"),
    ("libros", "id_con_espacios", lambda c: libro_valido(id="libro 01"), "id"),
    ("libros", "sinopsis_en_mongodb", lambda c: libro_valido(sinopsis="Un astronauta queda solo"), "sinopsis"),
    ("personas", "telefono_sin_cifrar", lambda c: persona_valida(c, telefono="5512345678"), "telefono"),
    ("personas", "correo_sin_cifrar", lambda c: persona_valida(c, correo="ana.lopez@mail.com"), "correo"),
    ("personas", "token_heredado_fernet", lambda c: persona_valida(c, nombre="gAAAAAB" + "x" * 80), "nombre"),
    ("personas", "falta_nombre", lambda c: sin(persona_valida(c), "nombre"), "nombre"),
    ("personas", "tipo_usuario_invalido", lambda c: persona_valida(c, tipo_usuario="Invitado"), "tipo_usuario"),
    ("personas", "aviso_no_aceptado", lambda c: persona_valida(c, acepta_aviso_privacidad=False),
     "acepta_aviso_privacidad"),
    ("personas", "aviso_como_texto", lambda c: persona_valida(c, acepta_aviso_privacidad="true"),
     "acepta_aviso_privacidad"),
    ("personas", "edad_guardada", lambda c: persona_valida(c, edad=24), "edad"),
    ("personas", "nombre_completo_en_claro", lambda c: persona_valida(c, nombre_completo="Ana López Ruiz"),
     "nombre_completo"),
    ("personas", "mas_prestamos_que_el_maximo", lambda c: persona_valida(c, prestamos_activos=4), "prestamos_activos"),
    ("personas", "correo_hash_no_es_hmac", lambda c: persona_valida(c, correo_hash="ana.lopez@mail.com"),
     "correo_hash"),
    ("personas", "fecha_registro_texto", lambda c: persona_valida(c, fecha_registro="2026-12-07T11:20:00"),
     "fecha_registro"),
    ("prestamos", "sin_libros", lambda c: prestamo_valido(libros=[]), "libros"),
    ("prestamos", "cuatro_libros", lambda c: prestamo_valido(libros=[elemento(f"libro0{i}") for i in range(1, 5)]),
     "libros"),
    ("prestamos", "estado_desconocido", lambda c: prestamo_valido(estado="perdido"), "estado"),
    ("prestamos", "fecha_limite_texto", lambda c: prestamo_valido(fecha_limite="2026-12-21"), "fecha_limite"),
    ("prestamos", "devuelto_sin_fecha", lambda c: prestamo_valido(libros=[elemento(estado="devuelto")]), "libros"),
    ("prestamos", "activo_con_fecha", lambda c: prestamo_valido(libros=[elemento(fecha_devolucion=AHORA)]), "libros"),
    ("prestamos", "persona_sin_formato", lambda c: prestamo_valido(persona_id="Ana"), "persona_id"),
]


@pytest.mark.parametrize("coleccion, fabrica, campo", [(c, f, campo) for c, _, f, campo in CASOS_INVALIDOS],
                         ids=[f"{c}-{nombre}" for c, nombre, _, _ in CASOS_INVALIDOS])
def test_06_rechazo_de_documentos_invalidos(base, cifrador, coleccion, fabrica, campo):
    with pytest.raises(WriteError) as error:
        base[coleccion].insert_one(fabrica(cifrador))  # inserción directa con PyMongo, sin repositorio
    assert error.value.code == db_mongo.CODIGO_VALIDACION_DOCUMENTO
    assert campo in db_mongo.campos_rechazados(error.value)
    assert base[coleccion].count_documents({}) == 0


def test_06_documentos_validos_y_actualizaciones_validadas(base, cifrador):
    base.libros.insert_one(libro_valido())
    base.personas.insert_one(persona_valida(cifrador))
    base.personas.insert_one(persona_valida(cifrador, id="P0002", correo_hash="0" * 64,
                                            apellido_materno=cifrador.cifrar("", "persona:P0002:apellido_materno")))
    base.prestamos.insert_one(prestamo_valido(libros=[elemento("libro01", "devuelto", AHORA), elemento("libro02")],
                                              estado="parcial"))
    with pytest.raises(WriteError) as error:  # validationLevel strict: también las actualizaciones
        base.libros.update_one({"id": "libro01"}, {"$set": {"anio": "1949"}})
    assert error.value.code == db_mongo.CODIGO_VALIDACION_DOCUMENTO
    with pytest.raises(WriteError):
        base.personas.update_one({"id": "P0001"}, {"$unset": {"telefono": ""}})
    assert base.libros.find_one({"id": "libro01"})["anio"] == 1949


def test_06_el_rechazo_no_filtra_datos_personales(base, cifrador, caplog):
    with caplog.at_level("DEBUG", logger="biblioteca"), pytest.raises(db_mongo.DocumentoRechazado) as error:
        with db_mongo.operacion_mongo("personas"):
            base.personas.insert_one(persona_valida(cifrador, telefono="5512345678"))
    assert error.value.campos == ["telefono"]
    assert "5512345678" not in str(error.value) and "5512345678" not in caplog.text
    assert error.value.__cause__ is None and error.value.__suppress_context__


def test_06_indices_unicos_rechazan_identificadores_repetidos(base, cifrador):
    base.libros.insert_one(libro_valido())
    with pytest.raises(WriteError) as error:  # mismo id, aunque sea otra edición (otro ISBN)
        base.libros.insert_one(libro_valido(isbn="0-306-40615-2", isbn_normalizado="0306406152"))
    assert error.value.code == db_mongo.CODIGO_LLAVE_DUPLICADA and db_mongo.campo_duplicado(error.value) == "id"
    base.personas.insert_one(persona_valida(cifrador))
    with pytest.raises(WriteError) as error:
        base.personas.insert_one(persona_valida(cifrador, id="P0002"))  # mismo correo_hash
    assert db_mongo.campo_duplicado(error.value) == "correo_hash"
    with pytest.raises(WriteError) as error:
        base.personas.insert_one(persona_valida(cifrador, correo_hash="0" * 64))  # mismo id
    assert db_mongo.campo_duplicado(error.value) == "id"
    base.prestamos.insert_one(prestamo_valido())
    with pytest.raises(WriteError) as error:
        base.prestamos.insert_one(prestamo_valido(persona_id="P0002"))
    assert db_mongo.campo_duplicado(error.value) == "id"
    assert [base[c].count_documents({}) for c in ("libros", "personas", "prestamos")] == [1, 1, 1]


def test_06_d8_dos_ejemplares_con_el_mismo_isbn_normalizado_se_aceptan(base):
    """D8: el ISBN identifica la edición y `id` el ejemplar. Inserción directa con PyMongo (validador + índices)."""
    base.libros.insert_one(libro_valido())                                            # 978-0-306-40615-7
    base.libros.insert_one(libro_valido(id="libro02", isbn="9780306406157"))          # misma edición, sin guiones
    ejemplares = list(base.libros.find({"isbn_normalizado": "9780306406157"}, {"_id": 0, "id": 1, "isbn": 1}))
    assert sorted((e["id"], e["isbn"]) for e in ejemplares) == [("libro01", "978-0-306-40615-7"),
                                                                ("libro02", "9780306406157")]  # `isbn` intacto
    assert base.libros.count_documents({}) == 2


# ======================================================================== 7-11. repositorio de libros
def test_07_insercion_de_libros(base):
    catalogo = CatalogoMongo(base)
    libro = catalogo.insertar(libro_ejemplo(1, isbn="978-0-306-40615-7"))
    crudo = base.libros.find_one({"id": "libro01"})
    assert type(crudo["anio"]) is int and type(crudo["paginas"]) is int
    assert type(crudo["calificacion"]) is float and crudo["disponible"] is True
    assert (crudo["isbn"], crudo["isbn_normalizado"]) == ("978-0-306-40615-7", "9780306406157")
    assert "sinopsis" not in crudo and isinstance(crudo["fecha_alta"], datetime)
    assert "sinopsis" not in libro and "isbn_normalizado" not in libro

    with pytest.raises(ValueError, match="Ya existe un libro con id 'libro01'"):
        catalogo.insertar(libro_ejemplo(1, isbn=isbn_valido(2)))
    with pytest.raises(ValueError, match="ISBN inválido"):
        catalogo.insertar(libro_ejemplo(3, isbn="9780306406158"))
    assert catalogo.contar() == 1

    with pytest.raises(ValueError, match="libro01"):  # lote todo o nada: el tercero repite un id
        catalogo.guardar_lote([libro_ejemplo(4), libro_ejemplo(5), libro_ejemplo(1, isbn=isbn_valido(6))])
    assert catalogo.ids() == ["libro01"]
    assert catalogo.guardar_lote([libro_ejemplo(n) for n in range(2, 12)]) == 10
    assert catalogo.contar() == 11


def test_07_d8_ejemplares_de_la_misma_edicion(base):
    """Dos libros con id distinto y el mismo ISBN normalizado se aceptan; el id repetido se sigue rechazando."""
    catalogo = CatalogoMongo(base)
    primero = catalogo.insertar(libro_ejemplo(1, isbn="978-0-306-40615-7"))
    segundo = catalogo.insertar(libro_ejemplo(2, isbn="9780306406157"))  # misma edición escrita sin guiones
    assert (primero["isbn"], segundo["isbn"]) == ("978-0-306-40615-7", "9780306406157")  # formato original intacto
    assert catalogo.ids_por_isbn("978 0 306 40615 7") == ["libro01", "libro02"]
    assert catalogo.dueno_isbn("9780306406157") == "libro01"  # compatibilidad: el primero en orden natural
    crudos = {d["id"]: d["isbn_normalizado"] for d in base.libros.find({}, {"_id": 0, "id": 1, "isbn_normalizado": 1})}
    assert crudos == {"libro01": "9780306406157", "libro02": "9780306406157"}

    # Lote con dos ejemplares más de esa edición y uno de otra: todo se acepta.
    assert catalogo.guardar_lote([libro_ejemplo(3, isbn="978-0306406157"), libro_ejemplo(4, isbn="9780306406157"),
                                  libro_ejemplo(5)]) == 3
    assert catalogo.ids_por_isbn("9780306406157") == ["libro01", "libro02", "libro03", "libro04"]
    with pytest.raises(ValueError, match="Ya existe un libro con id 'libro02'"):  # id repetido: rechazado
        catalogo.insertar(libro_ejemplo(2, isbn=isbn_valido(9)))
    catalogo.actualizar("libro05", {"isbn": "978-0-306-40615-7"})  # pasar a esa edición también se acepta
    assert catalogo.ids_por_isbn("9780306406157") == ["libro01", "libro02", "libro03", "libro04", "libro05"]

    # Ningún diccionario de la API expone el campo auxiliar.
    respuestas = [catalogo.obtener("libro01"), *catalogo.listar(), *catalogo.filtrar(disponible=True),
                  *catalogo.obtener_varios(["libro01", "libro02"]).values(), *catalogo.buscar_por_isbn("9780306406157"),
                  catalogo.actualizar("libro03", {"tema": "otro"}), catalogo.cambiar_disponibilidad("libro04", False)]
    assert respuestas and all("isbn_normalizado" not in r and "_id" not in r for r in respuestas)
    assert [r["id"] for r in catalogo.buscar_por_isbn("978-0-306-40615-7")] == \
        ["libro01", "libro02", "libro03", "libro04", "libro05"]
    assert catalogo.ids_por_isbn(isbn_valido(99)) == [] and catalogo.dueno_isbn(isbn_valido(99)) is None


def test_08_recuperacion_por_identificador(base):
    catalogo = CatalogoMongo(base)
    catalogo.guardar_lote([libro_ejemplo(n) for n in (1, 2, 10)])
    libro = catalogo.obtener("libro02")
    assert (libro["titulo"], libro["anio"], libro["calificacion"], libro["disponible"]) == ("Libro 2", 2011, 4.5, True)
    assert set(libro) == {"id", *CAMPOS_METADATOS_LIBRO, "fecha_alta", "fecha_actualizacion"}
    assert datetime.fromisoformat(libro["fecha_alta"]).tzinfo is None  # texto ISO local, como con Redis
    assert catalogo.obtener("no-existe") is None
    assert catalogo.existe("libro01") and not catalogo.existe("no-existe")
    assert set(catalogo.obtener_varios(["libro01", "libro10", "no-existe"])) == {"libro01", "libro10"}
    assert catalogo.dueno_isbn(isbn_valido(10)) == "libro10" and catalogo.dueno_isbn(isbn_valido(99)) is None


def test_08_misma_estructura_que_catalogo_redis(base, redis_falso):
    from db_catalogo import CatalogoRedis
    from db_redis import Llaves
    redis = CatalogoRedis(redis_falso, Llaves("test:"))
    mongo = CatalogoMongo(base)
    redis.guardar(libro_ejemplo(7, isbn="978-0-306-40615-7"), nuevo=True)
    mongo.insertar(libro_ejemplo(7, isbn="978-0-306-40615-7"))
    de_redis, de_mongo = redis.obtener("libro07"), mongo.obtener("libro07")
    assert set(de_redis) == set(de_mongo)
    assert {c: (v, type(v)) for c, v in de_redis.items() if not c.startswith("fecha_")} == \
        {c: (v, type(v)) for c, v in de_mongo.items() if not c.startswith("fecha_")}


def _etapas(plan) -> list[tuple[str, str | None]]:
    """(etapa, índice) de todas las etapas de un plan de explain(), en cualquier anidamiento (clásico o SBE)."""
    if isinstance(plan, dict):
        propias = [(plan["stage"], plan.get("indexName"))] if "stage" in plan else []
        return propias + [e for v in plan.values() for e in _etapas(v)]
    if isinstance(plan, list):
        return [e for v in plan for e in _etapas(v)]
    return []


def test_08_las_consultas_por_identificador_e_isbn_usan_sus_indices(repos, conexiones, cifrador):
    _, admin = conexiones
    catalogo, personas, _ = repos
    catalogo.guardar_lote([libro_ejemplo(n) for n in range(1, 31)] + [libro_ejemplo(31, isbn=isbn_valido(7))])
    persona_id = personas.registrar(persona_ejemplo())
    base = catalogo.db
    base.prestamos.insert_one(prestamo_valido(persona_id=persona_id))
    consultas = {
        ("libros", "id_unico"): {"id": "libro07"},
        ("libros", "isbn_normalizado"): {"isbn_normalizado": isbn_valido(7)},
        ("personas", "id_unico"): {"id": persona_id},
        ("personas", "correo_hash_unico"): {"correo_hash": cifrador.hash_indice(persona_ejemplo()["correo"])},
        ("prestamos", "id_unico"): {"id": "PR000001"},
    }
    for (coleccion, indice), filtro in consultas.items():
        plan = base[coleccion].find(filtro).explain()["queryPlanner"]["winningPlan"]
        etapas = _etapas(plan)
        assert any(e.endswith("IXSCAN") and i == indice for e, i in etapas), (coleccion, indice, etapas)
        assert not any(e == "COLLSCAN" for e, _ in etapas), (coleccion, etapas)

    def accesos():  # $indexStats requiere un privilegio que app_biblioteca no tiene: lo lee el administrador
        return {s["name"]: s["accesses"]["ops"] for s in admin.db.libros.aggregate([{"$indexStats": {}}])}

    antes = accesos()
    assert catalogo.ids_por_isbn(isbn_valido(7)) == ["libro07", "libro31"]  # dos ejemplares de la misma edición
    assert catalogo.obtener("libro07")["id"] == "libro07"
    despues = accesos()
    assert despues["isbn_normalizado"] > antes["isbn_normalizado"] and despues["id_unico"] > antes["id_unico"]


def test_09_catalogo_y_filtros(base):
    catalogo = CatalogoMongo(base)
    catalogo.guardar_lote([libro_ejemplo(1, genero="distopia", anio=1949),
                           libro_ejemplo(2, genero="Distopia", anio=1953, disponible=False),
                           libro_ejemplo(10, genero="fantasia", anio=1954), libro_ejemplo(9, anio=2011)])
    assert catalogo.ids() == ["libro01", "libro02", "libro09", "libro10"]  # orden natural, como Redis
    assert _ids(catalogo.listar()) == ["libro01", "libro02", "libro09", "libro10"]
    assert _ids(catalogo.filtrar(genero="DISTOPIA")) == ["libro01", "libro02"]
    assert _ids(catalogo.filtrar(anio=1954)) == ["libro10"]
    assert _ids(catalogo.filtrar(anio_desde=1950, anio_hasta=2000)) == ["libro02", "libro10"]
    assert _ids(catalogo.filtrar(anio_desde=1954)) == ["libro09", "libro10"]
    assert _ids(catalogo.filtrar(disponible=False)) == ["libro02"]
    assert _ids(catalogo.filtrar(genero="distopia", disponible=True)) == ["libro01"]
    assert catalogo.filtrar(genero="no existe") == []
    assert catalogo.contar() == 4 and catalogo.contar_disponibles() == 3


def test_10_actualizacion_de_metadatos(base):
    catalogo = CatalogoMongo(base)
    catalogo.guardar_lote([libro_ejemplo(1), libro_ejemplo(2)])
    antes = base.libros.find_one({"id": "libro01"})
    catalogo.actualizar("libro01", {"titulo": "Título corregido", "calificacion": "4", "anio": "1950"})
    crudo = base.libros.find_one({"id": "libro01"})
    assert (crudo["titulo"], crudo["anio"], crudo["calificacion"]) == ("Título corregido", 1950, 4.0)
    assert type(crudo["calificacion"]) is float and type(crudo["anio"]) is int
    assert crudo["_id"] == antes["_id"] and crudo["fecha_alta"] == antes["fecha_alta"]
    assert crudo["fecha_actualizacion"] >= antes["fecha_actualizacion"]

    with pytest.raises(ValueError, match="no se puede cambiar"):
        catalogo.actualizar("libro01", {"id": "otro"})
    catalogo.actualizar("libro01", {"isbn": isbn_valido(2)})  # D8: otro ejemplar de la edición del libro02
    assert catalogo.ids_por_isbn(isbn_valido(2)) == ["libro01", "libro02"]
    assert base.libros.find_one({"id": "libro01"})["isbn_normalizado"] == isbn_valido(2)
    with pytest.raises(ValueError, match="año"):
        catalogo.actualizar("libro01", {"anio": "mil"})
    with pytest.raises(ValueError, match="No existe"):
        catalogo.actualizar("no-existe", {"titulo": "x"})
    assert base.libros.find_one({"id": "libro01"})["anio"] == 1950

    catalogo.guardar({**libro_ejemplo(2), "tema": "otro tema"}, nuevo=False)  # interfaz de CatalogoRedis
    assert catalogo.obtener("libro02")["tema"] == "otro tema"
    assert catalogo.cambiar_disponibilidad("libro01", False, solo_si=True)["disponible"] is True
    assert catalogo.cambiar_disponibilidad("libro01", False, solo_si=True) is None  # ya no estaba disponible
    assert catalogo.obtener("libro01")["disponible"] is False


def test_11_eliminacion(base):
    catalogo = CatalogoMongo(base)
    catalogo.guardar_lote([libro_ejemplo(n) for n in (1, 2, 3)])
    assert catalogo.eliminar("libro01") and not catalogo.eliminar("libro01")
    assert catalogo.obtener("libro01") is None and catalogo.dueno_isbn(isbn_valido(1)) is None
    catalogo.insertar(libro_ejemplo(7, isbn=isbn_valido(1)))  # otro ejemplar de la edición del libro eliminado
    assert catalogo.eliminar_lote(["libro02", "libro03", "no-existe"]) == 2
    assert catalogo.ids() == ["libro07"]
    copia = catalogo.obtener("libro07")
    catalogo.eliminar("libro07")
    catalogo.restaurar(copia)  # compensación: vuelve tal como estaba, con sus fechas
    assert catalogo.obtener("libro07") == copia


# ======================================================================== 12-13. repositorio de personas
def test_12_insercion_y_recuperacion_de_personas(repos):
    _, personas, _ = repos
    assert personas.registrar(persona_ejemplo()) == "P0001"
    assert personas.registrar(persona_ejemplo(nombre="Beto", correo="beto@mail.com", tipo_usuario="Profesor",
                                              apellido_materno="")) == "P0002"
    persona = personas.obtener("P0001")
    datos = persona_ejemplo()
    assert {c: persona[c] for c in em.CAMPOS_CIFRADOS_PERSONA} == {c: datos[c] for c in em.CAMPOS_CIFRADOS_PERSONA}
    assert persona["tipo_usuario"] == "Alumno" and persona["acepta_aviso_privacidad"] is True
    assert persona["integridad_ok"] and not persona["cifrado_heredado"] and persona["num_prestamos"] == 0
    assert persona["edad"] == calcular_edad("2002-05-14") and persona["nombre_completo"] == "Ana López Ruiz"
    assert personas.obtener("P0002")["apellido_materno"] == "" and personas.obtener("P9999") is None

    with pytest.raises(ValueError, match="ya está registrado"):
        personas.registrar(persona_ejemplo(correo="ANA.LOPEZ@mail.com"))  # mismo correo en mayúsculas
    with pytest.raises(ValueError, match="teléfono"):
        personas.registrar(persona_ejemplo(correo="d@mail.com", telefono="123"))  # validación antes de cifrar
    assert personas.registrar(persona_ejemplo(nombre="Carla", correo="carla@mail.com")) == "P0003"  # sin huecos

    assert personas.ids() == ["P0001", "P0002", "P0003"] and personas.contar() == 3
    assert personas.existe("P0001") and not personas.existe("P0009")
    assert _ids(personas.listar(ids=["P0003", "P0001", "P9999"])) == ["P0003", "P0001"]
    assert _ids(personas.buscar("beto")) == ["P0002"]
    assert _ids(personas.buscar("lopez puebla")) == ["P0001", "P0002", "P0003"]
    assert _ids(personas.buscar("", tipo_usuario="Profesor")) == ["P0002"]
    exportado = personas.exportar_datos("P0001", prestamos=[])
    assert exportado["telefono"] == "5512345678" and exportado["prestamos"] == []


def test_12_misma_estructura_que_gestor_de_personas_redis(repos, redis_falso, cifrador):
    from db_personas import GestorPersonas
    from db_redis import Llaves
    _, mongo, _ = repos
    redis = GestorPersonas(redis_falso, cifrador, Llaves("test:"))
    redis.registrar(persona_ejemplo())
    mongo.registrar(persona_ejemplo())
    de_redis, de_mongo = redis.obtener("P0001"), mongo.obtener("P0001")
    assert set(de_redis) == set(de_mongo)
    assert {c: v for c, v in de_redis.items() if not c.startswith("fecha_")} == \
        {c: v for c, v in de_mongo.items() if not c.startswith("fecha_")}


def test_12_actualizacion_cupo_y_cancelacion(repos):
    _, personas, _ = repos
    personas.registrar(persona_ejemplo())
    personas.registrar(persona_ejemplo(nombre="Beto", correo="beto@mail.com"))
    antes = personas.coleccion.find_one({"id": "P0001"})
    personas.actualizar("P0001", persona_ejemplo(telefono="5587654321", ciudad="Cholula"))
    despues = personas.coleccion.find_one({"id": "P0001"})
    assert despues["telefono"] != antes["telefono"] and despues["nombre"] != antes["nombre"]  # nonce nuevo
    assert personas.obtener("P0001")["telefono"] == "5587654321"
    assert (despues["fecha_registro"], despues["fecha_aviso"]) == (antes["fecha_registro"], antes["fecha_aviso"])
    with pytest.raises(ValueError, match="otra persona"):
        personas.actualizar("P0001", persona_ejemplo(correo="beto@mail.com"))
    with pytest.raises(PersonaNoEncontrada):
        personas.actualizar("P0099", persona_ejemplo())

    assert personas.reservar_cupo("P0001", 2) == 2 and personas.cupo_disponible("P0001") == 1
    with pytest.raises(ValueError, match="le quedan 1"):
        personas.reservar_cupo("P0001", 2)
    with pytest.raises(PersonaNoEncontrada):
        personas.reservar_cupo("P0099", 1)
    with pytest.raises(ValueError, match="libros prestados"):
        personas.eliminar("P0001")
    assert personas.liberar_cupo("P0001", 2) == 0
    personas.eliminar("P0001")
    assert personas.obtener("P0001") is None
    with pytest.raises(PersonaNoEncontrada):
        personas.eliminar("P0001")
    assert personas.registrar(persona_ejemplo()) == "P0003"  # su correo quedó libre


def test_13_proteccion_de_campos_cifrados(repos, cifrador):
    _, personas, _ = repos
    persona_id = personas.registrar(persona_ejemplo())
    crudo = personas.coleccion.find_one({"id": persona_id})
    datos = persona_ejemplo()
    texto_cifrado = " ".join(crudo[c] for c in em.CAMPOS_CIFRADOS_PERSONA)
    for campo in em.CAMPOS_CIFRADOS_PERSONA:
        assert re.fullmatch(em.PATRON_CIFRADO, crudo[campo]), campo
        if len(datos[campo]) >= 5:
            assert datos[campo] not in texto_cifrado, campo
    assert crudo["tipo_usuario"] == "Alumno" and crudo["acepta_aviso_privacidad"] is True  # en claro
    assert crudo["correo_hash"] == cifrador.hash_indice("ana.lopez@mail.com")
    assert "edad" not in crudo and "nombre_completo" not in crudo

    # El servidor rechaza escribir un dato personal en claro aunque se salte el repositorio.
    with pytest.raises(WriteError) as error:
        personas.coleccion.update_one({"id": persona_id}, {"$set": {"telefono": "5512345678"}})
    assert error.value.code == db_mongo.CODIGO_VALIDACION_DOCUMENTO

    # AAD: un valor cifrado copiado a otra persona no se descifra (el esquema lo acepta, el cifrado no).
    otra = personas.registrar(persona_ejemplo(nombre="Beto", correo="beto@mail.com"))
    personas.coleccion.update_one({"id": otra}, {"$set": {"nombre": crudo["nombre"]}})
    copia = personas.obtener(otra)
    assert copia["nombre"] == "" and copia["integridad_ok"] is False
    ajena = GestorPersonasMongo(personas.db, Cifrador(llave_maestra=b"z" * 32)).obtener(persona_id)
    assert ajena["integridad_ok"] is False and ajena["telefono"] == ""  # otra llave no descifra


# ======================================================================== 14. préstamos y recuperación de documentos
def test_14_prestamos_y_recuperacion_de_documentos(repos):
    catalogo, personas, prestamos = repos
    catalogo.guardar_lote([libro_ejemplo(n) for n in (1, 2, 3, 4)])
    persona_id = personas.registrar(persona_ejemplo())
    filas = prestamos.insertar(persona_id, [catalogo.obtener("libro01"), catalogo.obtener("libro02")])
    assert _ids(filas) == ["PR000001:libro01", "PR000001:libro02"]
    claves_redis = {"id", "persona_id", "libro_id", "titulo", "autor", "fecha_prestamo", "fecha_limite",
                    "fecha_devolucion", "estado", "vencido", "estado_visible"}
    assert claves_redis <= set(filas[0])
    assert filas[0]["fecha_limite"] == (date.today() + timedelta(days=config.DIAS_PRESTAMO)).isoformat()
    assert (filas[0]["estado"], filas[0]["fecha_devolucion"], filas[0]["estado_visible"]) == ("activo", "", "Activo")
    crudo = prestamos.coleccion.find_one({"id": "PR000001"})
    assert isinstance(crudo["fecha_prestamo"], datetime) and isinstance(crudo["fecha_limite"], datetime)
    assert crudo["estado"] == "activo" and [e["libro_id"] for e in crudo["libros"]] == ["libro01", "libro02"]

    prestamos.insertar(persona_id, [catalogo.obtener("libro03")])
    assert (prestamos.contar_activos(), prestamos.contar_total()) == (3, 3)
    assert prestamos.personas_con_prestamo() == [persona_id]
    assert _ids(prestamos.activos_de(persona_id)) == ["PR000001:libro01", "PR000001:libro02", "PR000002:libro03"]

    devueltas = prestamos.marcar_devueltos("PR000001", ["libro02"])  # devolución parcial
    assert _ids(devueltas) == ["PR000001:libro02"] and devueltas[0]["estado"] == "devuelto"
    assert devueltas[0]["fecha_devolucion"] and devueltas[0]["estado_prestamo"] == "parcial"
    assert prestamos.coleccion.find_one({"id": "PR000001"})["estado"] == "parcial"
    assert prestamos.activo_de_libro("libro02") is None
    assert prestamos.activo_de_libro("libro01")["id"] == "PR000001:libro01"
    with pytest.raises(ValueError, match="ya fue devuelto"):
        prestamos.marcar_devueltos("PR000001", ["libro02"])
    prestamos.marcar_devueltos("PR000001")  # el resto
    assert prestamos.obtener_documento("PR000001")["estado"] == "devuelto"
    assert prestamos.obtener("PR000001:libro01")["estado"] == "devuelto"
    assert (prestamos.contar_activos(), prestamos.contar_activos_de(persona_id), prestamos.contar_total()) == (1, 1, 3)

    historial = prestamos.historial_de(persona_id)
    assert len(historial) == 3 and historial[0]["id"] == "PR000002:libro03"
    assert _ids(prestamos.recientes(2)) == ["PR000002:libro03", "PR000001:libro02"]
    assert _ids(prestamos.activos()) == ["PR000002:libro03"]

    prestamos.coleccion.update_one({"id": "PR000002"}, {"$set": {
        "fecha_limite": db_mongo.fecha_calendario(date.today() - timedelta(days=1))}})
    vencida = prestamos.activos_de(persona_id)[0]
    assert vencida["vencido"] and vencida["estado_visible"] == "Vencido"

    with pytest.raises(ValueError, match="3 libros"):
        prestamos.insertar(persona_id, [catalogo.obtener(f"libro0{n}") for n in (1, 2, 3, 4)])
    with pytest.raises(ValueError, match="dos veces"):
        prestamos.insertar(persona_id, [catalogo.obtener("libro04"), catalogo.obtener("libro04")])


def test_14_primitivas_dentro_de_una_transaccion(repos):
    """Transacción REAL del servidor con las primitivas: un fallo después de escribir no deja rastro."""
    catalogo, personas, prestamos = repos
    catalogo.insertar(libro_ejemplo(1))
    persona_id = personas.registrar(persona_ejemplo())

    def prestar(sesion, fallar):
        personas.reservar_cupo(persona_id, 1, session=sesion)
        libro = catalogo.cambiar_disponibilidad("libro01", False, solo_si=True, session=sesion)
        filas = prestamos.insertar(persona_id, [libro], session=sesion)
        if fallar:
            raise RuntimeError("fallo de la aplicación después de escribir")
        return filas

    with pytest.raises(RuntimeError):
        db_mongo.en_transaccion(catalogo.db, lambda s: prestar(s, fallar=True))
    assert personas.obtener(persona_id)["num_prestamos"] == 0
    assert catalogo.obtener("libro01")["disponible"] is True
    assert prestamos.coleccion.count_documents({}) == 0
    assert catalogo.db.contadores.find_one({"_id": "prestamo"}) is None  # ni el contador avanzó

    filas = db_mongo.en_transaccion(catalogo.db, lambda s: prestar(s, fallar=False))
    assert _ids(filas) == ["PR000001:libro01"]
    assert personas.obtener(persona_id)["num_prestamos"] == 1 and catalogo.obtener("libro01")["disponible"] is False


def test_14_transacciones_concurrentes_no_prestan_dos_veces_el_mismo_libro(repos):
    """Dos préstamos simultáneos del mismo libro: with_transaction reintenta el conflicto y solo uno se confirma."""
    catalogo, personas, prestamos = repos
    catalogo.insertar(libro_ejemplo(1))
    ids = [personas.registrar(persona_ejemplo(correo=f"p{n}@mail.com")) for n in range(2)]
    barrera = threading.Barrier(2, timeout=20)
    intentos = {persona_id: 0 for persona_id in ids}
    resultados: dict[str, object] = {}

    def prestar(sesion, persona_id):
        intentos[persona_id] += 1
        personas.cupo_disponible(persona_id, session=sesion)  # primera lectura: fija la instantánea
        if intentos[persona_id] == 1:
            barrera.wait()  # las dos transacciones están abiertas a la vez antes de escribir
        libro = catalogo.cambiar_disponibilidad("libro01", False, solo_si=True, session=sesion)
        if libro is None:
            raise ValueError("El libro no está disponible.")
        personas.reservar_cupo(persona_id, 1, session=sesion)
        return prestamos.insertar(persona_id, [libro], session=sesion)

    def hilo(persona_id):
        try:
            resultados[persona_id] = db_mongo.en_transaccion(catalogo.db, lambda s: prestar(s, persona_id))
        except Exception as error:  # noqa: BLE001 - se registra para comprobarlo después
            resultados[persona_id] = error

    hilos = [threading.Thread(target=hilo, args=(persona_id,)) for persona_id in ids]
    for h in hilos:
        h.start()
    for h in hilos:
        h.join(timeout=60)
    exitos = [r for p, r in resultados.items() if p in ids and isinstance(r, list)]
    rechazos = [r for p, r in resultados.items() if p in ids and isinstance(r, ValueError)]
    assert len(exitos) == 1 and len(rechazos) == 1, resultados
    assert sum(intentos.values()) >= 3, intentos  # la perdedora chocó (WriteConflict) y with_transaction reintentó
    assert prestamos.contar_activos() == 1 and catalogo.obtener("libro01")["disponible"] is False
    assert sorted(personas.obtener(p)["num_prestamos"] for p in ids) == [0, 1]


# ======================================================================== 15. cierre de conexiones y limpieza
def test_15_cierre_de_conexiones():
    conexion = ConexionMongo(rol="app", base=BASE_VERIFICACION)
    assert conexion.disponible()
    conexion.cerrar()
    assert conexion.cerrada
    with pytest.raises(db_mongo.ErrorConexionMongo, match="ya se cerró"):
        conexion.db
    conexion.cerrar()  # cerrar dos veces no falla
    with ConexionMongo(rol="app", base=BASE_VERIFICACION) as otra:
        assert otra.verificar()["usuario"] == "app_biblioteca"
    assert otra.cerrada


def test_99_limpieza_sin_tocar_la_base_del_proyecto(conexiones):
    app, admin = conexiones
    _limpiar(app.db)
    assert BASE_VERIFICACION not in admin.cliente.list_database_names()  # la base desechable desaparece
    assert _foto_base_proyecto(admin) == app.foto_inicial_proyecto  # la base del proyecto quedó igual
