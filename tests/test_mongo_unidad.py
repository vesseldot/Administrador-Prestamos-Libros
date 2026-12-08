"""Pruebas unitarias de la capa MongoDB que NO necesitan un servidor (corren también en CI).

Las pruebas contra el MongoDB real están en test_mongo_integracion.py.
"""
import json
import logging
import re
from datetime import date, datetime, timedelta, timezone

import pytest
from pymongo.errors import BulkWriteError, DuplicateKeyError, OperationFailure, WriteError

import config
import db_mongo
import esquemas_mongo as em
from conftest import isbn_valido, libro_ejemplo
from db_catalogo_mongo import a_api, preparar_documento
from db_prestamos_mongo import agrupar_por_prestamo, filas, id_fila, separar_id_fila
from seguridad import Cifrador
from validaciones import (CAMPOS_METADATOS_LIBRO, LONGITUD_MAXIMA, RE_ID_LIBRO, TIPOS_PASTA, TIPOS_USUARIO,
                          normalizar_isbn)

CONTRASENA_FALSA = "contrasena-de-prueba-NO-REAL"


def _credenciales(tmp_path, **cambios):
    datos = {"host": "127.0.0.1", "puerto": 27018, "replica_set": "rs0", "base": "biblioteca",
             "auth_source": "admin",
             "app": {"usuario": "app_biblioteca", "contrasena": CONTRASENA_FALSA},
             "admin": {"usuario": "admin_biblioteca", "contrasena": CONTRASENA_FALSA + "-admin"}}
    datos.update(cambios)
    ruta = tmp_path / "mongodb_biblioteca.json"
    ruta.write_text(json.dumps(datos), encoding="utf-8")
    return ruta


# ------------------------------------------------------------------- configuración y conexión
def test_carga_la_configuracion_de_cada_rol(tmp_path):
    ruta = _credenciales(tmp_path)
    app = db_mongo.cargar_configuracion("app", ruta, timeout_segundos=7)
    admin = db_mongo.cargar_configuracion("admin", ruta)
    assert (app.usuario, app.base, app.replica_set, app.puerto, app.timeout_ms) == \
        ("app_biblioteca", "biblioteca", "rs0", 27018, 7000)
    assert admin.usuario == "admin_biblioteca" and admin.timeout_ms == config.MONGODB_TIMEOUT_SEGUNDOS * 1000
    with pytest.raises(ValueError, match="Rol de MongoDB desconocido"):
        db_mongo.cargar_configuracion("root", ruta)


def test_la_contrasena_no_aparece_en_textos(tmp_path):
    cfg = db_mongo.cargar_configuracion("app", _credenciales(tmp_path))
    for texto in (repr(cfg), str(cfg), cfg.uri_sin_credenciales(), cfg.destino):
        assert CONTRASENA_FALSA not in texto
    assert cfg.uri_sin_credenciales() == "mongodb://127.0.0.1:27018/biblioteca?replicaSet=rs0&authSource=admin"
    error = db_mongo.traducir_error(OperationFailure("Authentication failed.", 18), cfg)
    assert isinstance(error, db_mongo.ErrorAutenticacionMongo) and CONTRASENA_FALSA not in str(error)


def test_errores_claros_del_archivo_de_credenciales(tmp_path):
    with pytest.raises(db_mongo.ErrorConfiguracionMongo, match="inicializar_mongodb.py"):
        db_mongo.cargar_configuracion("app", tmp_path / "no_existe.json")
    roto = tmp_path / "roto.json"
    roto.write_text('{"app": {"contrasena": "' + CONTRASENA_FALSA + '"', encoding="utf-8")
    with pytest.raises(db_mongo.ErrorConfiguracionMongo) as error:
        db_mongo.cargar_configuracion("app", roto)
    assert CONTRASENA_FALSA not in str(error.value) and error.value.__cause__ is None
    incompleto = _credenciales(tmp_path, replica_set="", app={"usuario": "app_biblioteca"})
    with pytest.raises(db_mongo.ErrorConfiguracionMongo, match="replica_set, app.contrasena"):
        db_mongo.cargar_configuracion("app", incompleto)


def test_la_conexion_no_expone_la_contrasena_y_se_cierra(tmp_path):
    cfg = db_mongo.cargar_configuracion("app", _credenciales(tmp_path))
    conexion = db_mongo.ConexionMongo(cfg)  # PyMongo no se conecta hasta la primera operación
    assert CONTRASENA_FALSA not in repr(conexion) and conexion.db.name == "biblioteca"
    conexion.cerrar()
    assert conexion.cerrada
    with pytest.raises(db_mongo.ErrorConexionMongo, match="ya se cerró"):
        conexion.db


def test_cli_rechaza_una_base_que_no_es_del_proyecto(tmp_path, monkeypatch, capsys):
    import importlib.util
    spec = importlib.util.spec_from_file_location("preparar_mongodb", config.BASE_DIR / "migracion" /
                                                  "preparar_mongodb.py")
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    monkeypatch.setattr(config, "ARCHIVO_CREDENCIALES_MONGODB", _credenciales(tmp_path))
    assert modulo.main(["--base", "otra_base"]) == 2
    assert "no es del proyecto" in capsys.readouterr().err


# ------------------------------------------------------------------- esquemas
def test_patron_cifrado_acepta_los_tokens_reales_y_rechaza_el_texto_en_claro():
    cifrador = Cifrador(llave_maestra=b"k" * 32)
    patron = re.compile(em.PATRON_CIFRADO)
    for valor in ("", "a", "Ana", "5512345678", "Av. Juárez 10 — interior 4", "x" * 300):
        assert patron.fullmatch(cifrador.cifrar(valor, "persona:P0001:nombre")), valor
    for valor in ("Ana", "5512345678", "v2:", "v2:abc", "v2:" + "a" * 37, "gAAAAAB" + "a" * 80,
                  "v2:" + "a" * 40 + "!", " v2:" + "a" * 40):
        assert not patron.fullmatch(valor), valor


def test_los_campos_cifrados_coinciden_con_el_modulo_de_redis():
    import db_personas
    assert em.CAMPOS_CIFRADOS_PERSONA == db_personas.CAMPOS_CIFRADOS  # no se reduce el número de campos cifrados
    assert len(em.CAMPOS_CIFRADOS_PERSONA) == 13
    propiedades = em.ESQUEMA_PERSONAS["properties"]
    assert all(propiedades[c] == em.CIFRADO for c in em.CAMPOS_CIFRADOS_PERSONA)
    assert propiedades["tipo_usuario"]["enum"] == TIPOS_USUARIO
    assert propiedades["acepta_aviso_privacidad"] == {"bsonType": "bool", "enum": [True]}
    assert set(em.ESQUEMA_PERSONAS["required"]) >= {"id", *em.CAMPOS_CIFRADOS_PERSONA, "tipo_usuario",
                                                    "acepta_aviso_privacidad"}
    assert propiedades["edad"] == em.AUSENTE  # la edad se calcula, no se guarda


def test_el_esquema_de_libros_sigue_las_reglas_de_validaciones():
    propiedades = em.ESQUEMA_LIBROS["properties"]
    assert set(em.ESQUEMA_LIBROS["required"]) >= {"id", *CAMPOS_METADATOS_LIBRO}
    assert {c: propiedades[c]["bsonType"] for c in ("anio", "paginas", "calificacion", "disponible")} == \
        {"anio": "int", "paginas": "int", "calificacion": "double", "disponible": "bool"}
    assert propiedades["pasta"]["enum"] == TIPOS_PASTA and em.PATRON_ID_LIBRO == RE_ID_LIBRO.pattern
    for campo in ("titulo", "autor", "editorial", "genero", "tema"):
        assert propiedades[campo]["maxLength"] == LONGITUD_MAXIMA[campo]
    assert propiedades["sinopsis"] == em.AUSENTE and "sinopsis" not in em.ESQUEMA_LIBROS["required"]
    for isbn in (isbn_valido(1), "978-0-306-40615-7", "0-306-40615-2", "0 306 40615 x"):
        assert re.fullmatch(em.PATRON_ISBN, isbn), isbn
        assert re.fullmatch(em.PATRON_ISBN_NORMALIZADO, normalizar_isbn(isbn)), isbn
    assert em.ESQUEMA_PRESTAMOS["properties"]["libros"]["maxItems"] == config.MAX_LIBROS_POR_PERSONA


def test_indices_de_identidad_y_de_isbn_no_unico():
    # D8: solo los identificadores son únicos; el ISBN identifica la edición y se puede repetir entre ejemplares.
    assert em.INDICES == {"libros": [("id_unico", "id", True), ("isbn_normalizado", "isbn_normalizado", False)],
                          "personas": [("id_unico", "id", True), ("correo_hash_unico", "correo_hash", True)],
                          "prestamos": [("id_unico", "id", True)]}
    # El índice único de la versión 1 se retira al pasar a la 2, y solo ése.
    assert em.INDICES_RETIRADOS == {"libros": [("isbn_normalizado_unico", "isbn_normalizado", True, 2)]}
    assert em.VERSION_ESQUEMA == 2
    assert "isbn_normalizado" in em.ESQUEMA_LIBROS["required"]  # el $jsonSchema contempla el campo auxiliar


def test_isbn_normalizado_se_calcula_y_valida_en_python():
    from db_catalogo_mongo import calcular_isbn_normalizado
    for escrito in ("978-0-306-40615-7", "9780306406157", "978 0 306 40615 7", " 978-0306406157 "):
        assert calcular_isbn_normalizado(escrito) == "9780306406157", escrito
    assert calcular_isbn_normalizado("0-306-40615-2") == "0306406152"
    assert calcular_isbn_normalizado("0-8044-2957-x") == "080442957X"  # X en mayúscula
    for invalido in ("9780306406158", "978-0-306", "", None, "978\t0306406157", "978_0306406157", "ISBN9780306406157"):
        with pytest.raises(ValueError, match="ISBN inválido"):
            calcular_isbn_normalizado(invalido)
    # Mismo ISBN escrito de dos formas: dos documentos con el mismo auxiliar y cada uno con su `isbn` original.
    uno = preparar_documento(libro_ejemplo(1, isbn="978-0-306-40615-7"))
    otro = preparar_documento(libro_ejemplo(2, isbn="9780306406157"))
    assert uno["isbn_normalizado"] == otro["isbn_normalizado"] == "9780306406157"
    assert (uno["isbn"], otro["isbn"]) == ("978-0-306-40615-7", "9780306406157")


# ------------------------------------------------------------------- traducción de errores
def _rechazo(campo: str, valor: str) -> WriteError:
    detalles = {"index": 0, "code": 121, "errmsg": "Document failed validation",
                "errInfo": {"failingDocumentId": "x", "details": {"operatorName": "$jsonSchema", "schemaRulesNotSatisfied": [
                    {"operatorName": "properties", "propertiesNotSatisfied": [
                        {"propertyName": campo, "details": [{"operatorName": "pattern", "consideredValue": valor}]}]},
                    {"operatorName": "required", "missingProperties": ["nombre"]}]}}}
    return WriteError(f"Document failed validation: {valor}", 121, detalles)


def test_campos_rechazados_solo_da_nombres():
    error = _rechazo("telefono", "5512345678")
    assert db_mongo.es_rechazo_de_esquema(error)
    assert db_mongo.campos_rechazados(error) == ["telefono", "nombre"]
    lote = BulkWriteError({"writeErrors": [{**error.details, "op": {"telefono": "5512345678"}}]})
    assert db_mongo.es_rechazo_de_esquema(lote) and db_mongo.campos_rechazados(lote) == ["telefono", "nombre"]


def test_operacion_mongo_no_filtra_datos_personales(caplog):
    with caplog.at_level(logging.DEBUG, logger="biblioteca"), pytest.raises(db_mongo.DocumentoRechazado) as error:
        with db_mongo.operacion_mongo("personas"):
            raise _rechazo("telefono", "5512345678")
    assert error.value.campos == ["telefono", "nombre"] and error.value.coleccion == "personas"
    assert "5512345678" not in str(error.value) and "5512345678" not in caplog.text
    assert error.value.__cause__ is None and error.value.__suppress_context__  # la traza no arrastra el original


def test_operacion_mongo_respeta_los_errores_transitorios_de_transaccion():
    conflicto = OperationFailure("WriteConflict", 112, {"errorLabels": ["TransientTransactionError"]})
    with pytest.raises(OperationFailure) as error:
        with db_mongo.operacion_mongo("libros"):
            raise conflicto
    assert error.value is conflicto  # with_transaction lo necesita intacto para reintentar
    with pytest.raises(db_mongo.ErrorPermisoMongo):
        with db_mongo.operacion_mongo("libros"):
            raise OperationFailure("not authorized", 13)


def test_campo_duplicado():
    error = DuplicateKeyError("E11000", 11000, {"keyPattern": {"correo_hash": 1}, "keyValue": {"correo_hash": "x"}})
    assert db_mongo.campo_duplicado(error) == "correo_hash"
    lote = BulkWriteError({"writeErrors": [{"index": 2, "code": 11000, "keyPattern": {"id": 1}}]})
    assert db_mongo.campo_duplicado(lote) == "id"
    assert db_mongo.campo_duplicado(_rechazo("id", "x")) is None


# ------------------------------------------------------------------- fechas y conversiones
def test_fechas_ida_y_vuelta():
    momento = db_mongo.ahora_utc()
    assert momento.microsecond % 1000 == 0 and momento.tzinfo is not None
    texto = db_mongo.a_texto_local(momento)
    assert len(texto) == 19 and db_mongo.desde_texto_local(texto) == momento.replace(microsecond=0)
    dia = date(2026, 12, 21)
    assert db_mongo.fecha_calendario(dia) == datetime(2026, 12, 21, tzinfo=timezone.utc)
    assert db_mongo.a_texto_fecha(db_mongo.fecha_calendario(dia)) == "2026-12-21"
    assert db_mongo.a_texto_local(None) == "" and db_mongo.a_texto_fecha(None) == ""


def test_documento_de_libro_con_tipos_bson_y_sin_sinopsis():
    documento = preparar_documento(libro_ejemplo(1, isbn="978-0-306-40615-7", anio="1949", paginas="352",
                                                 calificacion="4", disponible="0", pasta="Dura", genero="Distopia"))
    assert documento["anio"] == 1949 and documento["paginas"] == 352
    assert isinstance(documento["calificacion"], float) and documento["disponible"] is False
    assert (documento["pasta"], documento["genero"]) == ("dura", "distopia")
    assert documento["isbn"] == "978-0-306-40615-7" and documento["isbn_normalizado"] == "9780306406157"
    assert "sinopsis" not in documento
    sin_sinopsis = libro_ejemplo(2)
    del sin_sinopsis["sinopsis"]
    assert preparar_documento(sin_sinopsis)["id"] == "libro02"  # la sinopsis no es asunto de MongoDB
    with pytest.raises(ValueError, match="ISBN inválido"):
        preparar_documento(libro_ejemplo(3, isbn="9780306406158"))
    ahora = db_mongo.ahora_utc()
    api = a_api({"_id": "interno", **documento, "fecha_alta": ahora, "fecha_actualizacion": ahora})
    assert "_id" not in api and "isbn_normalizado" not in api and api["fecha_alta"] == db_mongo.a_texto_local(ahora)


def test_filas_de_prestamo_compatibles_con_la_api_de_redis():
    ahora = db_mongo.ahora_utc()
    ayer = db_mongo.fecha_calendario(date.today() - timedelta(days=1))
    documento = {"id": "PR000012", "persona_id": "P0003", "fecha_prestamo": ahora, "fecha_limite": ayer,
                 "estado": "parcial", "libros": [
                     {"libro_id": "libro07", "titulo": "1984", "autor": "George Orwell", "estado": "devuelto",
                      "fecha_devolucion": ahora},
                     {"libro_id": "libro10", "titulo": "Dune", "autor": "Frank Herbert", "estado": "activo",
                      "fecha_devolucion": None}]}
    devuelta, activa = filas(documento)
    claves_redis = {"id", "persona_id", "libro_id", "titulo", "autor", "fecha_prestamo", "fecha_limite",
                    "fecha_devolucion", "estado", "vencido", "estado_visible"}
    assert claves_redis <= set(activa)
    assert activa["id"] == "PR000012:libro10" and activa["prestamo_id"] == "PR000012"
    assert activa["vencido"] and activa["estado_visible"] == "Vencido" and activa["fecha_devolucion"] == ""
    assert not devuelta["vencido"] and devuelta["estado_visible"] == "Devuelto"
    assert activa["fecha_limite"] == (date.today() - timedelta(days=1)).isoformat()
    assert id_fila("PR000012", "libro10") == "PR000012:libro10"
    assert separar_id_fila("PR000012:libro10") == ("PR000012", "libro10")
    assert agrupar_por_prestamo(["PR1:a", "PR2:c", "PR1:b", "PR1:a"]) == {"PR1": ["a", "b"], "PR2": ["c"]}
    with pytest.raises(ValueError):
        separar_id_fila("PR000012")
