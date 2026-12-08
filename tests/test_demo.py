import pytest

import config
from demo_interfaz import CONTRASENA_DEMO, PERSONAS_DEMO, borrar_base_demo, crear_servicio_demo


@pytest.fixture
def crear(cliente_mongo):
    """Crea demostraciones y borra su base temporal al terminar la prueba."""
    creados = []

    def _crear(**opciones):
        creados.append(crear_servicio_demo(**opciones))
        return creados[-1]
    yield _crear
    for servicio in creados:
        borrar_base_demo(servicio)


def test_demo_aislada_con_datos(crear, monkeypatch):
    original = config.ARCHIVO_MODELO_ACTIVO
    monkeypatch.setattr(config, "ARCHIVO_MODELO_ACTIVO", original)
    servicio = crear()
    assert servicio.db.name.startswith("biblioteca_demo_") and servicio.db.name != config.MONGO_DB
    assert servicio.contar_libros() == 200 and servicio.contar_personas() == len(PERSONAS_DEMO)
    assert any(p["vencido"] for p in servicio.prestamos_activos())
    assert servicio.acceso.intentar(CONTRASENA_DEMO)[0]
    assert config.ARCHIVO_MODELO_ACTIVO != original
    assert servicio.buscar_libros("bomberos queman libros", 3)


def test_demo_sin_datos(crear):
    servicio = crear(con_datos=False)
    assert servicio.contar_libros() == 0 and servicio.contar_personas() == 0
