import base64
import io

import pytest
from PIL import Image
from pymongo.errors import WriteError

from conftest import libro_ejemplo, persona_ejemplo
from db_mongo import preparar_base
from validaciones import QUITAR_FOTOGRAFIA


def _crudo(servicio, persona_id):
    return servicio.db.personas.find_one({"_id": persona_id})


def _foto(tmp_path, color=(200, 30, 30)):
    ruta = tmp_path / "foto.png"
    Image.new("RGB", (500, 600), color).save(ruta)
    return str(ruta)


def test_registro_cifra_datos_en_mongo(servicio):
    pid = servicio.personas.registrar(persona_ejemplo())
    crudo = _crudo(servicio, pid)
    assert pid == "P0001"
    for campo, valor in (("nombre", "Ana"), ("correo", "ana.lopez@mail.com"), ("telefono", "5512345678")):
        assert valor not in crudo[campo] and crudo[campo].startswith("v2:")
    assert "edad" not in crudo and "fotografia" not in crudo
    persona = servicio.personas.obtener(pid)
    assert persona["nombre_completo"] == "Ana López Ruiz" and persona["integridad_ok"]
    assert isinstance(persona["edad"], int) and not persona["tiene_fotografia"]


def test_fotografia_se_guarda_cifrada_y_se_puede_reemplazar_o_quitar(servicio, tmp_path):
    pid = servicio.registrar_persona({**persona_ejemplo(), "fotografia": _foto(tmp_path)})
    guardado = bytes(_crudo(servicio, pid)["fotografia"])
    assert guardado.startswith(b"v2:") and b"JFIF" not in guardado
    assert Image.open(io.BytesIO(servicio.personas.foto(pid))).format == "JPEG"
    assert servicio.foto_persona(pid, 80, 100).startswith(b"\x89PNG")
    assert servicio.obtener_persona(pid)["tiene_fotografia"]
    exportado = servicio.exportar_persona(pid)
    assert base64.b64decode(exportado["fotografia_jpeg_base64"]) == servicio.personas.foto(pid)

    servicio.actualizar_persona(pid, {**persona_ejemplo(), "fotografia": ""})
    assert bytes(_crudo(servicio, pid)["fotografia"]) == guardado
    servicio.actualizar_persona(pid, {**persona_ejemplo(), "fotografia": _foto(tmp_path, (0, 90, 200))})
    assert bytes(_crudo(servicio, pid)["fotografia"]) != guardado
    servicio.actualizar_persona(pid, {**persona_ejemplo(), "fotografia": QUITAR_FOTOGRAFIA})
    assert "fotografia" not in _crudo(servicio, pid) and servicio.foto_persona(pid) is None


def test_archivo_que_no_es_imagen_no_registra_a_la_persona(servicio, tmp_path):
    ruta = tmp_path / "falsa.jpg"
    ruta.write_bytes(b"no es una imagen")
    with pytest.raises(ValueError):
        servicio.registrar_persona({**persona_ejemplo(), "fotografia": str(ruta)})
    assert servicio.contar_personas() == 0


def test_el_esquema_rechaza_datos_en_claro_y_tipos_incorrectos(servicio):
    pid = servicio.personas.registrar(persona_ejemplo())
    with pytest.raises(WriteError):
        servicio.db.personas.update_one({"_id": pid}, {"$set": {"nombre": "Ana en claro"}})
    with pytest.raises(WriteError):
        servicio.db.personas.update_one({"_id": pid}, {"$set": {"campo_extra": 1}})
    servicio.alta_libro(libro_ejemplo(1))
    with pytest.raises(WriteError):
        servicio.db.libros.update_one({"_id": "libro01"}, {"$set": {"anio": "2011"}})


def test_no_se_guarda_sin_aviso_de_privacidad(servicio):
    with pytest.raises(ValueError, match="aviso de privacidad"):
        servicio.personas.registrar(persona_ejemplo(acepta_aviso_privacidad=False))
    assert servicio.personas.contar() == 0


def test_correo_duplicado(servicio):
    servicio.personas.registrar(persona_ejemplo())
    with pytest.raises(ValueError, match="correo"):
        servicio.personas.registrar(persona_ejemplo(correo="ANA.LOPEZ@mail.com", nombre="Otra"))


def test_actualizar_conserva_fecha_de_aviso_y_reindexa_correo(servicio):
    pid = servicio.personas.registrar(persona_ejemplo())
    antes = servicio.personas.obtener(pid)
    servicio.personas.actualizar(pid, persona_ejemplo(correo="nuevo@mail.com", ciudad="Cholula"))
    despues = servicio.personas.obtener(pid)
    assert despues["fecha_aviso"] == antes["fecha_aviso"]
    assert despues["correo"] == "nuevo@mail.com" and despues["ciudad"] == "Cholula"
    otra = servicio.personas.registrar(persona_ejemplo(nombre="Luis"))
    assert otra == "P0002"


def test_buscar_por_nombre_y_campos_no_sensibles(servicio):
    servicio.personas.registrar(persona_ejemplo())
    servicio.personas.registrar(persona_ejemplo(nombre="Luis", apellido_paterno="Pérez",
                                                correo="luis@mail.com", tipo_usuario="Profesor",
                                                ocupacion="Docente", ciudad="Tlaxcala"))
    assert [p["id"] for p in servicio.personas.buscar("lopez")] == ["P0001"]
    assert [p["id"] for p in servicio.personas.buscar("luis perez")] == ["P0002"]
    assert [p["id"] for p in servicio.personas.buscar("", tipo_usuario="Profesor")] == ["P0002"]
    assert servicio.personas.buscar("5512345678") == []


def test_eliminar_bloqueado_con_prestamos_y_permitido_despues(servicio):
    pid = servicio.personas.registrar(persona_ejemplo())
    servicio.alta_libro(libro_ejemplo(1))
    servicio.prestar(pid, ["libro01"])
    with pytest.raises(ValueError, match="prestados"):
        servicio.eliminar_persona(pid)
    servicio.devolver(pid)
    servicio.eliminar_persona(pid)
    assert servicio.personas.obtener(pid) is None
    assert len(servicio.prestamos.historial_de(pid)) == 1
    servicio.personas.registrar(persona_ejemplo())


def test_dato_alterado_se_marca_sin_romper_la_lectura(servicio):
    pid = servicio.personas.registrar(persona_ejemplo())
    servicio.db.personas.update_one({"_id": pid}, {"$set": {"telefono": _crudo(servicio, pid)["nombre"]}})
    persona = servicio.personas.obtener(pid)
    assert persona["integridad_ok"] is False and persona["telefono"] == ""


def test_exportar_datos_arco(servicio):
    pid = servicio.personas.registrar(persona_ejemplo())
    datos = servicio.exportar_persona(pid)
    assert datos["correo"] == "ana.lopez@mail.com" and datos["prestamos"] == []


def test_preparar_la_base_es_repetible(base_mongo):
    preparar_base(base_mongo)
    preparar_base(base_mongo)
    assert {"libros", "personas", "prestamos"} <= set(base_mongo.list_collection_names())
    assert "ux_libros_isbn" in base_mongo.libros.index_information()
    assert "$jsonSchema" in base_mongo.libros.options()["validator"]
