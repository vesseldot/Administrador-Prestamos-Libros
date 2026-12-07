"""Pruebas del verificador de MongoDB (migracion/verificar_mongodb.py) con datos simulados de Docker y Windows.

Ninguna prueba ejecuta Docker, PowerShell ni MongoDB: todas las consultas se sustituyen por datos de ejemplo.
"""
import copy
import importlib.util
import json
import subprocess
import types
from datetime import datetime, timezone
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("verificar_mongodb", RAIZ / "migracion" / "verificar_mongodb.py")
vm = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(vm)

OK, AVISO, FALLA = vm.OK, vm.AVISO, vm.FALLA

INICIO_REF = "2026-12-07T20:02:48.624376612Z"
FIN_REF = "2026-12-07T08:28:25.657950248Z"
SECRETOS = ("contrasena-ultra-secreta", "otra-cosa-secreta", "etiqueta-secreta", "MONGO_INITDB_ROOT_PASSWORD")


@pytest.fixture(autouse=True)
def sin_docker_ni_resultados_previos(monkeypatch):
    """Cada prueba empieza sin resultados y falla si algo intenta ejecutar Docker de verdad."""
    vm.resultados.clear()
    real = subprocess.run

    def vigilado(cmd, *args, **kwargs):
        if isinstance(cmd, (list, tuple)) and cmd and str(cmd[0]).lower().startswith("docker"):
            pytest.fail(f"una prueba intentó ejecutar Docker: {cmd}")
        return real(cmd, *args, **kwargs)

    monkeypatch.setattr(vm.subprocess, "run", vigilado)
    yield
    vm.resultados.clear()


def inspeccion(**cambios) -> dict:
    """docker inspect simulado del contenedor mongodb, con secretos en Env, Cmd, Args y etiquetas."""
    c = {
        "Id": "a49d" + "0" * 60, "Name": "/mongodb", "Created": "2026-11-09T00:11:33.564839305Z",
        "Image": "sha256:" + "9" * 64,
        "Config": {"Image": "mongodb/mongodb-community-server:9.0-ubi9-slim",
                   "Env": ["MONGO_INITDB_ROOT_PASSWORD=contrasena-ultra-secreta", "PATH=/usr/bin"],
                   "Cmd": ["mongod", "--clave=otra-cosa-secreta"], "Labels": {"token": "etiqueta-secreta"}},
        "Args": ["--clave=otra-cosa-secreta"],
        "HostConfig": {"RestartPolicy": {"Name": "no", "MaximumRetryCount": 0},
                       "PortBindings": {"27017/tcp": [{"HostIp": "", "HostPort": "27017"}]},
                       "NetworkMode": "bridge", "Memory": 0, "NanoCpus": 0},
        "Mounts": [{"Type": "volume", "Name": "4cf1" + "1" * 60, "Source": "/var/lib/docker/volumes/a/_data",
                    "Destination": "/data/configdb", "Driver": "local", "RW": True},
                   {"Type": "volume", "Name": "092f" + "2" * 60, "Source": "/var/lib/docker/volumes/b/_data",
                    "Destination": "/data/db", "Driver": "local", "RW": True}],
        "NetworkSettings": {"Networks": {"bridge": {"NetworkID": "7221" + "3" * 60, "IPAddress": "172.17.0.2"}},
                            "Ports": {"27017/tcp": [{"HostIp": "0.0.0.0", "HostPort": "27017"},
                                                    {"HostIp": "::", "HostPort": "27017"}]}},
        "State": {"Status": "running", "StartedAt": INICIO_REF, "FinishedAt": FIN_REF, "ExitCode": 0, "OOMKilled": False},
        "RestartCount": 0,
    }
    for ruta, valor in cambios.items():
        poner(c, ruta, valor)
    return c


def poner(d: dict, ruta: str, valor) -> None:
    *camino, ultimo = ruta.split("__")
    for parte in camino:
        d = d[parte]
    d[ultimo] = valor


def referencia_de(c: dict | None = None) -> dict:
    return vm.resumir_contenedor(c or inspeccion())


def contexto(docker=None, arranque=None) -> dict:
    return {"docker_desktop_iniciado": vm.fecha(docker), "arranque_completo": vm.fecha(arranque)}


def evaluar(ref: dict, actual_inspeccion: dict | None, ctx: dict | None = None):
    actual = vm.resumir_contenedor(actual_inspeccion) if actual_inspeccion else None
    estado_id, detalle_id = vm.comparar_identidad(ref, actual)
    estado_ciclo, detalle_ciclo = vm.evaluar_ciclo_de_vida(ref, actual, estado_id, ctx or contexto())
    return estado_id, detalle_id, estado_ciclo, detalle_ciclo


# Evidencia de Windows: la de hoy (inicio rápido) y la de un reinicio completo posterior a la referencia.
REFERENCIA_ARRANQUE = {
    "creada": "2026-12-07T21:00:00+00:00",
    "windows": {"ultimo_arranque": "2026-11-26T04:38:51.0912060Z", "ultimo_tipo_arranque": {"hora": "2026-12-07T19:12:46Z", "tipo": 1}},
    "servicio": {"pid": 40324, "proceso_iniciado": "2026-12-07T07:36:24.7384010Z"},
}
WIN_INICIO_RAPIDO = vm.normalizar_evidencia_windows({
    "ultimo_arranque": "2026-11-26T04:38:51.0912060Z", "inicio_rapido_activado": 1,
    "eventos_tipo_arranque": [{"hora": "2026-11-26T04:38:41Z", "tipo": 0}],
    "eventos_so_iniciado": [{"hora": "2026-11-26T04:38:41Z"}],
    "ultimo_tipo_arranque": {"hora": "2026-12-08T15:12:46Z", "tipo": 1},
    "servicio": {"estado": "Running", "inicio": "Auto", "pid": 40324, "proceso_iniciado": "2026-12-07T07:36:24.7384010Z"},
    "docker_desktop_iniciado": "2026-12-08T15:20:00Z",
})
WIN_COMPLETO = vm.normalizar_evidencia_windows({
    "ultimo_arranque": "2026-12-08T02:05:00Z", "inicio_rapido_activado": 1,
    "eventos_tipo_arranque": [{"hora": "2026-12-08T02:04:50Z", "tipo": 0}],
    "eventos_so_iniciado": [{"hora": "2026-12-08T02:04:50Z"}],
    "ultimo_tipo_arranque": {"hora": "2026-12-08T02:04:50Z", "tipo": 0},
    "servicio": {"estado": "Running", "inicio": "Auto", "pid": 5120, "proceso_iniciado": "2026-12-08T02:05:40Z"},
    "docker_desktop_iniciado": "2026-12-08T02:07:00Z",
})
MONGOD_OK = {"pid": 5120, "iniciado": "2026-12-08T02:05:40+00:00", "replica_set": "rs0",
             "estado_replica": "PRIMARY", "eleccion": "2026-12-08T02:05:52+00:00"}
APP_OK = {"conecta": True, "usuario": "app_biblioteca", "primario": "127.0.0.1:27018"}


def tras_reinicio(win=WIN_COMPLETO, mongod=MONGOD_OK, app=APP_OK, ref=REFERENCIA_ARRANQUE):
    estado, detalle, arranque = vm.evaluar_arranque_completo(ref, win)
    resto = vm.evaluar_servicio_tras_reinicio(ref, win, mongod, app, arranque, "rs0")
    return {"windows_arranque_completo_tras_la_referencia": estado, **{n: e for n, e, _ in resto}}, detalle, resto


# --------------------------------------------------------------------------------------------------------------
# Resumen sin secretos
# --------------------------------------------------------------------------------------------------------------

def test_el_resumen_no_contiene_variables_de_entorno_argumentos_ni_etiquetas():
    texto = json.dumps(referencia_de())
    for secreto in SECRETOS:
        assert secreto not in texto


def test_de_un_montaje_bind_solo_se_guarda_la_huella_de_la_ruta():
    c = inspeccion()
    c["Mounts"].append({"Type": "bind", "Source": "C:\\Users\\alguien\\datos", "Destination": "/datos", "RW": False})
    resumen = referencia_de(c)
    assert "alguien" not in json.dumps(resumen)
    bind = next(m for m in resumen["configuracion"]["montajes"] if m["tipo"] == "bind")
    assert len(bind["origen_sha256"]) == 64


def test_la_referencia_construida_no_guarda_secretos(tmp_path):
    ref = vm.construir_referencia({"mongodb": inspeccion()}, {"contenedor": "redis", "ruta": "/data/dump.rdb", "sha256": "f" * 64},
                                  WIN_COMPLETO, MONGOD_OK, datetime(2026, 12, 7, 21, tzinfo=timezone.utc))
    texto = json.dumps(ref)
    assert ref["formato"] == 2 and ref["servicio"]["pid"] == 5120 and ref["windows"]["ultimo_arranque"]
    for secreto in SECRETOS:
        assert secreto not in texto


# --------------------------------------------------------------------------------------------------------------
# Identidad y configuración (estrictas)
# --------------------------------------------------------------------------------------------------------------

def test_contenedor_sin_modificaciones():
    estado_id, _, estado_ciclo, _ = evaluar(referencia_de(), inspeccion())
    assert (estado_id, estado_ciclo) == (OK, OK)


def test_otra_ip_y_otro_id_de_red_tras_reiniciar_docker_no_son_un_cambio_de_configuracion():
    actual = inspeccion(NetworkSettings__Networks={"bridge": {"NetworkID": "9945" + "4" * 60, "IPAddress": "172.17.0.3"}})
    assert vm.comparar_identidad(referencia_de(), vm.resumir_contenedor(actual))[0] == OK


@pytest.mark.parametrize("ruta, valor, campo", [
    ("Id", "b" * 64, "identidad.id"),
    ("Created", "2026-12-08T10:00:00Z", "identidad.creado"),
    ("Image", "sha256:" + "8" * 64, "identidad.imagen_id"),
    ("Config__Image", "mongo:latest", "identidad.imagen"),
    ("Name", "/mongodb-nuevo", "identidad.nombre"),
    ("HostConfig__PortBindings", {"27017/tcp": [{"HostIp": "127.0.0.1", "HostPort": "27017"}]}, "configuracion.puertos"),
    ("Mounts", [], "configuracion.montajes"),
    ("HostConfig__RestartPolicy", {"Name": "always", "MaximumRetryCount": 0}, "configuracion.politica_reinicio"),
    ("NetworkSettings__Networks", {"otra_red": {}}, "configuracion.red"),
    ("HostConfig__NetworkMode", "host", "configuracion.red"),
    ("HostConfig__Memory", 1 << 30, "configuracion.recursos"),
])
def test_cambio_de_identidad_o_configuracion_es_falla(ruta, valor, campo):
    estado_id, detalle_id, estado_ciclo, _ = evaluar(referencia_de(), inspeccion(**{ruta: valor}))
    assert estado_id == FALLA and campo in detalle_id["diferencias"]
    assert estado_ciclo == FALLA  # la identidad tiene prioridad sobre el ciclo de vida


def test_conservar_el_nombre_no_basta_si_cambian_id_y_creacion():
    actual = inspeccion(Id="c" * 64, Created="2026-12-08T10:00:00Z")
    estado_id, detalle_id, _, _ = evaluar(referencia_de(), actual)
    assert estado_id == FALLA and {"identidad.id", "identidad.creado"} <= detalle_id["diferencias"].keys()


def test_cambio_de_id_con_un_reinicio_de_docker_sigue_siendo_falla():
    actual = inspeccion(Id="d" * 64, State__StartedAt="2026-12-08T15:25:00Z", State__FinishedAt="2026-12-08T02:00:00Z")
    estado_id, _, estado_ciclo, detalle_ciclo = evaluar(referencia_de(), actual, contexto(docker="2026-12-08T15:20:00Z"))
    assert (estado_id, estado_ciclo) == (FALLA, FALLA)
    assert "no evaluable" in detalle_ciclo["motivo"]


def test_contenedor_inexistente():
    ref = referencia_de()
    estado_id, detalle_id = vm.comparar_identidad(ref, None, "no existe")
    estado_ciclo, _ = vm.evaluar_ciclo_de_vida(ref, None, estado_id, contexto())
    assert (estado_id, estado_ciclo) == (FALLA, FALLA) and "no existe" in detalle_id["motivo"]


def test_referencia_antigua_incompleta():
    antigua = {"estado": "running", "iniciado": INICIO_REF, "terminado": FIN_REF, "reinicios": 0}
    estado_id, detalle_id, estado_ciclo, _ = evaluar(antigua, inspeccion())
    assert estado_id == FALLA and "--crear-referencia" in detalle_id["motivo"] and detalle_id["campos_ausentes"]
    assert estado_ciclo == FALLA
    estado_arranque, detalle_arranque, arranque = vm.evaluar_arranque_completo({"contenedores": {"mongodb": antigua}}, WIN_COMPLETO)
    assert (estado_arranque, arranque) == (FALLA, None) and "--crear-referencia" in detalle_arranque["motivo"]


# --------------------------------------------------------------------------------------------------------------
# Ciclo de vida
# --------------------------------------------------------------------------------------------------------------

REINICIO_DOCKER = {"State__StartedAt": "2026-12-08T15:25:00Z", "State__FinishedAt": "2026-12-08T02:00:00Z"}


def test_reinicio_limpio_de_docker_desktop_es_aviso():
    estado_id, _, estado_ciclo, detalle = evaluar(referencia_de(), inspeccion(**REINICIO_DOCKER),
                                                  contexto(docker="2026-12-08T15:20:00Z"))
    assert (estado_id, estado_ciclo) == (OK, AVISO) and detalle["clasificacion"] == "reinicio_docker_desktop"
    assert "Docker Desktop" in detalle["explicacion"] and vm.SIN_OPERADOR in detalle["nota"]
    assert "código de salida" in detalle["nota"]  # Docker lo pone a 0 al volver a iniciar: no se puede comprobar


def test_cambio_de_inicio_sin_reinicio_de_docker_desktop_es_falla():
    # Docker Desktop lleva en marcha desde antes de la referencia: alguien detuvo e inició el contenedor.
    _, _, estado_ciclo, detalle = evaluar(referencia_de(), inspeccion(**REINICIO_DOCKER),
                                          contexto(docker="2026-12-07T20:00:42Z"))
    assert estado_ciclo == FALLA and any("Docker Desktop" in p for p in detalle["problemas"])
    _, _, sin_dato, _ = evaluar(referencia_de(), inspeccion(**REINICIO_DOCKER), contexto(docker=None))
    assert sin_dato == FALLA


DETENIDO = {"State__Status": "exited", "State__FinishedAt": "2026-12-08T02:00:00.5Z", "NetworkSettings__Ports": {}}


def test_detenido_tras_un_reinicio_completo_con_politica_no_es_aviso():
    estado_id, _, estado_ciclo, detalle = evaluar(referencia_de(), inspeccion(**DETENIDO),
                                                  contexto(docker="2026-12-08T02:07:00Z", arranque="2026-12-08T02:05:00Z"))
    assert (estado_id, estado_ciclo) == (OK, AVISO) and "política 'no'" in detalle["explicacion"]


def test_detenido_sin_reinicio_completo_es_falla():
    _, _, estado_ciclo, _ = evaluar(referencia_de(), inspeccion(**DETENIDO), contexto(docker="2026-12-08T02:07:00Z"))
    assert estado_ciclo == FALLA


def test_detenido_despues_del_arranque_completo_es_falla():
    # Se detuvo con código 0 cuando Windows ya había arrancado: el reinicio no lo explica.
    _, _, estado_ciclo, detalle = evaluar(referencia_de(), inspeccion(**{**DETENIDO, "State__FinishedAt": "2026-12-08T03:00:00Z"}),
                                          contexto(arranque="2026-12-08T02:05:00Z"))
    assert estado_ciclo == FALLA and detalle["clasificacion"] == "cambio_de_ciclo_sin_explicar"
    assert "después del arranque completo" in detalle["problemas"][0]
    assert vm.SIN_ARRANQUE_COMPLETO not in json.dumps(detalle, ensure_ascii=False)


def test_detenido_con_politica_distinta_de_no_es_falla():
    siempre = {"HostConfig__RestartPolicy": {"Name": "always", "MaximumRetryCount": 0}}
    ref = referencia_de(inspeccion(**siempre))
    _, _, estado_ciclo, detalle = evaluar(ref, inspeccion(**siempre, **DETENIDO), contexto(arranque="2026-12-08T02:05:00Z"))
    assert estado_ciclo == FALLA and any("política" in p for p in detalle["problemas"])


def test_incremento_de_reinicios_es_falla():
    _, _, estado_ciclo, detalle = evaluar(referencia_de(), inspeccion(**REINICIO_DOCKER, RestartCount=1),
                                          contexto(docker="2026-12-08T15:20:00Z"))
    assert estado_ciclo == FALLA and any("reinicios" in p for p in detalle["problemas"])


@pytest.mark.parametrize("codigo", [1, 137, 255])
def test_terminacion_anormal_es_falla(codigo):
    ctx = contexto(docker="2026-12-08T02:07:00Z", arranque="2026-12-08T02:05:00Z")
    _, _, tras_docker, _ = evaluar(referencia_de(), inspeccion(**REINICIO_DOCKER, State__ExitCode=codigo), ctx)
    _, _, detenido, _ = evaluar(referencia_de(), inspeccion(**DETENIDO, State__ExitCode=codigo), ctx)
    assert tras_docker == detenido == FALLA


def test_oom_es_falla():
    _, _, estado_ciclo, detalle = evaluar(referencia_de(), inspeccion(**DETENIDO, State__OOMKilled=True),
                                          contexto(arranque="2026-12-08T02:05:00Z"))
    assert estado_ciclo == FALLA and any("memoria" in p for p in detalle["problemas"])


def test_contenedor_detenido_que_aparece_en_ejecucion_es_falla():
    redis = inspeccion(Name="/redis", State__Status="exited", State__StartedAt="2026-12-07T06:16:11Z",
                       State__FinishedAt="2026-12-07T06:34:49Z")
    arrancado = copy.deepcopy(redis)
    poner(arrancado, "State__Status", "running")
    poner(arrancado, "State__StartedAt", "2026-12-08T15:25:00Z")
    _, _, estado_ciclo, _ = evaluar(referencia_de(redis), arrancado, contexto(docker="2026-12-08T15:20:00Z"))
    assert estado_ciclo == FALLA


# --------------------------------------------------------------------------------------------------------------
# Terminación no ordenada (código 255 fijado por el motor al restaurar) y anomalías conocidas
# --------------------------------------------------------------------------------------------------------------

# Horas reales del 7 de diciembre: arranque completo 20:36:05, Docker Desktop 20:36:59, restauración 20:37:18.676.
ARRANQUE_REAL, DOCKER_REAL = "2026-12-07T20:36:05Z", "2026-12-07T20:36:59.248Z"
RESTAURADO_255 = {"State__Status": "exited", "State__ExitCode": 255, "State__FinishedAt": "2026-12-07T20:37:18.676477109Z",
                  "NetworkSettings__Ports": {}}


def test_255_registrado_al_restaurar_tras_un_arranque_completo():
    estado_id, _, estado, detalle = evaluar(referencia_de(), inspeccion(**RESTAURADO_255),
                                            contexto(docker=DOCKER_REAL, arranque=ARRANQUE_REAL))
    assert estado_id == OK and estado == FALLA
    assert detalle["clasificacion"] == "terminacion_no_ordenada_al_apagar_docker"
    for dato in ("2026-12-07T20:36:05", "2026-12-07T20:36:59", "2026-12-07T20:37:18", "255"):
        assert dato in detalle["explicacion"]
    assert detalle["evidencia"]["parada_registrada_al_restaurar"] is True
    assert vm.SIN_ARRANQUE_COMPLETO not in json.dumps(detalle, ensure_ascii=False)


def test_255_registrado_al_restaurar_sin_reinicio_de_windows_no_menciona_un_reinicio():
    _, _, estado, detalle = evaluar(referencia_de(), inspeccion(**RESTAURADO_255), contexto(docker=DOCKER_REAL))
    assert estado == FALLA and detalle["clasificacion"] == "terminacion_no_ordenada_al_apagar_docker"
    assert "Windows" not in detalle["explicacion"]


@pytest.mark.parametrize("arranque, dice_que_no_hubo_arranque", [(ARRANQUE_REAL, False), (None, True)])
def test_255_fuera_de_la_ventana_de_restauracion_es_terminacion_sin_explicar(arranque, dice_que_no_hubo_arranque):
    tarde = {**RESTAURADO_255, "State__FinishedAt": "2026-12-07T21:30:00Z"}  # 53 minutos después de Docker Desktop
    _, _, estado, detalle = evaluar(referencia_de(), inspeccion(**tarde), contexto(docker=DOCKER_REAL, arranque=arranque))
    assert estado == FALLA and detalle["clasificacion"] == "terminacion_anormal_sin_explicar"
    assert any("restauración" in p for p in detalle["problemas"])
    assert (vm.SIN_ARRANQUE_COMPLETO in detalle["problemas"]) is dice_que_no_hubo_arranque


def test_contenedor_en_marcha_cuya_parada_registro_el_motor_al_restaurar():
    reiniciado = {"State__StartedAt": "2026-12-07T20:45:00Z", "State__FinishedAt": "2026-12-07T20:37:18.676477109Z"}
    _, _, estado, detalle = evaluar(referencia_de(), inspeccion(**reiniciado), contexto(docker=DOCKER_REAL, arranque=ARRANQUE_REAL))
    assert estado == FALLA and detalle["clasificacion"] == "terminacion_no_ordenada_al_apagar_docker"
    assert "ya no consta" in detalle["explicacion"]


@pytest.mark.parametrize("cambios", [
    RESTAURADO_255, {**RESTAURADO_255, "State__FinishedAt": "2026-12-07T21:30:00Z"},
    {**DETENIDO, "State__FinishedAt": "2026-12-08T03:00:00Z"}, {**DETENIDO, "State__ExitCode": 137},
    {**DETENIDO, "State__OOMKilled": True}, {**REINICIO_DOCKER, "RestartCount": 1}, REINICIO_DOCKER, DETENIDO,
    {"State__StartedAt": "2026-12-07T20:45:00Z", "State__FinishedAt": "2026-12-07T20:37:18Z"},
])
def test_con_un_arranque_completo_comprobado_ningun_motivo_dice_lo_contrario(cambios):
    _, _, _, detalle = evaluar(referencia_de(), inspeccion(**cambios), contexto(docker=DOCKER_REAL, arranque=ARRANQUE_REAL))
    assert vm.SIN_ARRANQUE_COMPLETO not in json.dumps(detalle, ensure_ascii=False)
    assert detalle["clasificacion"]


def test_la_referencia_registra_la_anomalia_y_si_sigue_igual_es_aviso_de_anomalia_preexistente():
    win = vm.normalizar_evidencia_windows({**WIN_COMPLETO, "docker_desktop_iniciado": DOCKER_REAL})
    ref = vm.construir_referencia({"mongodb": inspeccion(**RESTAURADO_255)}, None, win, MONGOD_OK,
                                  datetime(2026, 12, 7, 21, tzinfo=timezone.utc))
    anomalia = ref["contenedores"]["mongodb"]["anomalia_conocida"]
    assert anomalia["clasificacion"] == "terminacion_no_ordenada_al_apagar_docker" and anomalia["codigo_salida"] == 255
    assert "No es un apagado limpio" in anomalia["descripcion"] and "apagado limpio" in ref["descripcion"]
    estado_id, _, estado, detalle = evaluar(ref["contenedores"]["mongodb"], inspeccion(**RESTAURADO_255))
    assert estado_id == OK and estado == AVISO and detalle["clasificacion"] == "anomalia_preexistente_conocida"
    assert "no es una condición saludable ni una falla nueva" in detalle["motivo"]


def test_una_terminacion_anomala_identica_se_reconoce_aunque_la_referencia_no_tenga_el_campo():
    _, _, estado, detalle = evaluar(referencia_de(inspeccion(**RESTAURADO_255)), inspeccion(**RESTAURADO_255))
    assert estado == AVISO and detalle["clasificacion"] == "anomalia_preexistente_conocida"


def test_un_contenedor_detenido_limpio_e_identico_es_ok_y_no_registra_anomalia():
    redis = inspeccion(Name="/redis", State__Status="exited", State__StartedAt="2026-12-07T06:16:11Z",
                       State__FinishedAt="2026-12-07T06:34:49Z")
    ref = vm.construir_referencia({"redis": redis}, None, WIN_COMPLETO, MONGOD_OK, datetime(2026, 12, 7, 21, tzinfo=timezone.utc))
    assert "anomalia_conocida" not in ref["contenedores"]["redis"]
    _, _, estado, detalle = evaluar(ref["contenedores"]["redis"], redis)
    assert estado == OK and detalle["clasificacion"] == "sin_cambios"


def test_si_el_contenedor_con_anomalia_conocida_cambia_se_evalua_de_nuevo():
    ref = referencia_de(inspeccion(**RESTAURADO_255))
    arrancado = inspeccion(**{**RESTAURADO_255, "State__Status": "running", "State__ExitCode": 0,
                              "State__StartedAt": "2026-12-08T10:00:00Z"})
    _, _, estado, detalle = evaluar(ref, arrancado, contexto(docker=DOCKER_REAL))
    assert estado == FALLA and detalle["clasificacion"] == "cambio_de_ciclo_sin_explicar"


# --------------------------------------------------------------------------------------------------------------
# Puerto 27017
# --------------------------------------------------------------------------------------------------------------

PRINCIPAL_FALLA = {"prueba": "contenedor_mongodb_ciclo_de_vida", "estado": FALLA,
                   "clasificacion": "terminacion_no_ordenada_al_apagar_docker"}
PRINCIPAL_AVISO = {"prueba": "contenedor_mongodb_ciclo_de_vida", "estado": AVISO, "clasificacion": "detenido_esperado_politica_no"}
PRINCIPAL_OK = {"prueba": "contenedor_mongodb_ciclo_de_vida", "estado": OK, "clasificacion": "sin_cambios"}


def test_27017_ocupado_por_docker_con_el_contenedor_en_ejecucion():
    estado, detalle = vm.evaluar_puerto_27017([["0.0.0.0", 45584], ["127.0.0.1", 26744]], 40324, referencia_de(), OK, PRINCIPAL_OK)
    assert estado == OK and detalle["servicio_nativo_en_27017"] is False


def test_27017_ocupado_por_el_servicio_nativo_es_falla():
    estado, detalle = vm.evaluar_puerto_27017([["127.0.0.1", 40324]], 40324, referencia_de(), OK, PRINCIPAL_OK)
    assert estado == FALLA and "servicio nativo" in detalle["motivo"] and detalle["servicio_nativo_en_27017"] is True


@pytest.mark.parametrize("principal", [PRINCIPAL_FALLA, PRINCIPAL_AVISO])
def test_27017_libre_por_el_contenedor_detenido_es_aviso_secundario(principal):
    # Sea cual sea el resultado principal del ciclo de vida, el puerto no duplica la falla ni la oculta: la referencia.
    detenido = vm.resumir_contenedor(inspeccion(**DETENIDO))
    estado, detalle = vm.evaluar_puerto_27017([], 5120, detenido, OK, principal)
    assert estado == AVISO and detalle["tipo"] == "aviso_secundario"
    assert detalle["consecuencia_de"] == "contenedor_mongodb_ciclo_de_vida"
    assert detalle["estado_comprobacion_principal"] == principal["estado"]
    assert detalle["clasificacion_principal"] == principal["clasificacion"]
    assert "127.0.0.1:27018" in detalle["motivo"]


def test_27017_ocupado_por_otro_proceso_con_el_contenedor_detenido_es_falla():
    detenido = vm.resumir_contenedor(inspeccion(**DETENIDO))
    estado, detalle = vm.evaluar_puerto_27017([["0.0.0.0", 7777]], 5120, detenido, OK, PRINCIPAL_FALLA, {7777: "otro.exe"})
    assert estado == FALLA and "otro proceso" in detalle["motivo"]


def test_27017_sin_escucha_con_el_contenedor_en_ejecucion_es_falla():
    assert vm.evaluar_puerto_27017([], 5120, referencia_de(), OK, PRINCIPAL_OK)[0] == FALLA


def test_27017_con_identidad_alterada_o_contenedor_inexistente_es_falla():
    detenido = vm.resumir_contenedor(inspeccion(**DETENIDO))
    assert vm.evaluar_puerto_27017([], 5120, detenido, FALLA, PRINCIPAL_FALLA)[0] == FALLA
    assert vm.evaluar_puerto_27017([], 5120, None, FALLA, PRINCIPAL_FALLA)[0] == FALLA


def test_27017_sin_pid_del_servicio_es_falla():
    assert vm.evaluar_puerto_27017([["0.0.0.0", 45584]], None, referencia_de(), OK, PRINCIPAL_OK)[0] == FALLA


# --------------------------------------------------------------------------------------------------------------
# Arranque completo de Windows y servicio (--tras-reinicio)
# --------------------------------------------------------------------------------------------------------------

def test_tras_reinicio_sin_reinicio_completo_falla():
    estados, detalle, _ = tras_reinicio(win=WIN_INICIO_RAPIDO,
                                        mongod={**MONGOD_OK, "pid": 40324, "iniciado": "2026-12-07T07:36:24+00:00"})
    assert set(estados.values()) == {FALLA}
    assert detalle["posterior_a_la_referencia"] is False
    assert any("inicio rápido" in m for m in detalle["motivos"])


def test_inicio_rapido_con_hora_posterior_no_cuenta_como_arranque_completo():
    # Aunque la hora fuera posterior, sin Kernel-Boot 27 de tipo 0 ni Kernel-General 12 no es un arranque completo.
    hibrido = vm.normalizar_evidencia_windows({**WIN_COMPLETO, "eventos_tipo_arranque": [{"hora": "2026-12-08T02:04:50Z", "tipo": 1}],
                                               "eventos_so_iniciado": [], "ultimo_tipo_arranque": {"hora": "2026-12-08T02:04:50Z", "tipo": 1}})
    estados, detalle, _ = tras_reinicio(win=hibrido)
    assert estados["windows_arranque_completo_tras_la_referencia"] == FALLA
    assert not detalle["kernel_boot_27_tipo_0_junto_al_arranque"] and not detalle["kernel_general_12_so_iniciado_junto_al_arranque"]


def test_eventos_de_arranque_lejos_del_ultimo_arranque_no_cuentan():
    lejos = vm.normalizar_evidencia_windows({**WIN_COMPLETO, "eventos_tipo_arranque": [{"hora": "2026-12-08T01:00:00Z", "tipo": 0}]})
    assert tras_reinicio(win=lejos)[0]["windows_arranque_completo_tras_la_referencia"] == FALLA


def test_servicio_iniciado_antes_del_arranque_completo():
    antes = vm.normalizar_evidencia_windows({**WIN_COMPLETO, "servicio": {**WIN_COMPLETO["servicio"], "proceso_iniciado": "2026-12-08T01:59:00Z"}})
    estados, _, resto = tras_reinicio(win=antes, mongod={**MONGOD_OK, "iniciado": "2026-12-08T01:59:00+00:00"})
    assert estados["windows_arranque_completo_tras_la_referencia"] == OK
    assert estados["servicio_iniciado_tras_el_arranque"] == FALLA
    assert estados["servicio_iniciado_en_15_minutos"] == FALLA


def test_servicio_iniciado_correctamente_despues_del_arranque():
    estados, _, resto = tras_reinicio()
    assert set(estados.values()) == {OK}
    assert dict((n, d) for n, _, d in resto)["servicio_iniciado_en_15_minutos"]["demora_s"] == 40


def test_servicio_iniciado_mas_de_15_minutos_despues_del_arranque():
    tarde = vm.normalizar_evidencia_windows({**WIN_COMPLETO, "servicio": {**WIN_COMPLETO["servicio"], "proceso_iniciado": "2026-12-08T02:21:00Z"}})
    estados, _, _ = tras_reinicio(win=tarde, mongod={**MONGOD_OK, "iniciado": "2026-12-08T02:21:00+00:00", "eleccion": "2026-12-08T02:21:10+00:00"})
    assert estados["servicio_iniciado_tras_el_arranque"] == OK
    assert estados["servicio_iniciado_en_15_minutos"] == FALLA


@pytest.mark.parametrize("mongod, app, comprobacion", [
    ({**MONGOD_OK, "estado_replica": "SECONDARY"}, APP_OK, "rs0_primario_tras_el_reinicio"),
    ({**MONGOD_OK, "eleccion": "2026-12-08T01:00:00+00:00"}, APP_OK, "rs0_primario_tras_el_reinicio"),
    ({**MONGOD_OK, "replica_set": "otro"}, APP_OK, "rs0_primario_tras_el_reinicio"),
    (MONGOD_OK, {"conecta": False, "error": "OperationFailure"}, "app_conecta_tras_el_reinicio"),
    ({**MONGOD_OK, "pid": 9999}, APP_OK, "servicio_iniciado_tras_el_arranque"),
    (None, APP_OK, "servicio_iniciado_tras_el_arranque"),
])
def test_cada_requisito_tras_el_reinicio_puede_fallar_por_separado(mongod, app, comprobacion):
    estados, _, _ = tras_reinicio(mongod=mongod, app=app)
    assert estados[comprobacion] == FALLA
    assert estados["windows_arranque_completo_tras_la_referencia"] == OK


def test_el_mismo_proceso_de_la_referencia_no_demuestra_un_arranque_automatico():
    ref = {**REFERENCIA_ARRANQUE, "servicio": {"pid": 5120, "proceso_iniciado": "2026-12-08T02:05:40Z"}}
    assert tras_reinicio(ref=ref)[0]["servicio_iniciado_tras_el_arranque"] == FALLA


# --------------------------------------------------------------------------------------------------------------
# Resumen de resultados, guardián de Docker y lectura de evidencias
# --------------------------------------------------------------------------------------------------------------

def r(estado, ambito=vm.INSTANCIA):
    return {"prueba": "x", "estado": estado, "ambito": ambito, "detalle": {}}


def test_los_avisos_no_cuentan_como_superados_ni_como_fallas():
    resumen = vm.resumir_resultados([r(OK), r(AVISO, vm.ENTORNO), r(OK)])
    assert {k: resumen[k] for k in ("ok", "avisos", "fallas", "total")} == {"ok": 2, "avisos": 1, "fallas": 0, "total": 3}
    assert resumen["por_ambito"][vm.ENTORNO] == {"ok": 0, "avisos": 1, "fallas": 0, "total": 1}
    assert vm.codigo_salida(resumen) == 0


@pytest.mark.parametrize("lista, codigo", [
    ([r(OK), r(OK, vm.ENTORNO)], 0),
    ([r(OK), r(AVISO, vm.ENTORNO), r(AVISO, vm.ENTORNO)], 0),
    ([r(FALLA), r(OK, vm.ENTORNO)], 1),
    ([r(OK), r(FALLA, vm.ENTORNO), r(AVISO, vm.ENTORNO)], 2),
    ([r(FALLA), r(FALLA, vm.ENTORNO)], 1),  # con fallas en ambos ámbitos prevalece el 1
])
def test_codigos_de_salida_por_ambito(lista, codigo):
    assert vm.codigo_salida(vm.resumir_resultados(lista)) == codigo


def test_los_resultados_sin_ambito_cuentan_como_instancia_del_proyecto():
    resumen = vm.resumir_resultados([{"prueba": "x", "estado": FALLA}])
    assert resumen["por_ambito"][vm.INSTANCIA]["fallas"] == 1 and vm.codigo_salida(resumen) == 1


def test_registrar_guarda_el_ambito_y_rechaza_ambitos_desconocidos():
    vm.registrar("prueba", OK, {})
    vm.registrar("contenedor", AVISO, {}, vm.ENTORNO)
    assert [x["ambito"] for x in vm.resultados] == [vm.INSTANCIA, vm.ENTORNO]
    with pytest.raises(ValueError):
        vm.registrar("prueba", OK, {}, "otro")


def test_texto_resumen_separa_ambitos_y_explica_el_codigo():
    lista = [r(OK)] * 16 + [r(OK, vm.ENTORNO)] * 4 + [
        {"prueba": "contenedor_mongodb_ciclo_de_vida", "estado": FALLA, "ambito": vm.ENTORNO,
         "detalle": {"clasificacion": "terminacion_no_ordenada_al_apagar_docker"}},
        {"prueba": "puerto_27017_sigue_ocupado_por_el_contenedor", "estado": AVISO, "ambito": vm.ENTORNO,
         "detalle": {"tipo": "aviso_secundario", "consecuencia_de": "contenedor_mongodb_ciclo_de_vida"}}]
    texto = vm.texto_resumen(lista)
    assert "Instancia del proyecto (MongoDB en 127.0.0.1:27018): 16 OK · 0 AVISO · 0 FALLA (16)" in texto
    assert "Entorno local externo (contenedores antiguos y puerto 27017): 4 OK · 1 AVISO · 1 FALLA (6)" in texto
    assert "Código de salida 2" in texto
    assert "contenedor_mongodb_ciclo_de_vida (terminacion_no_ordenada_al_apagar_docker)" in texto
    assert "secundario de contenedor_mongodb_ciclo_de_vida" in texto


def test_registrar_rechaza_estados_desconocidos():
    with pytest.raises(ValueError):
        vm.registrar("prueba", "QUIZA", {})


@pytest.mark.parametrize("orden", ["start", "stop", "restart", "rm", "kill", "update", "run", "exec", "compose",
                                   "pause", "unpause", "rename", "volume", "network", "container", "system"])
def test_docker_rechaza_ordenes_que_pueden_modificar_contenedores(orden):
    with pytest.raises(PermissionError):
        vm.docker(orden, "mongodb")


def test_docker_cp_solo_desde_el_contenedor_hacia_una_carpeta_local(tmp_path):
    with pytest.raises(PermissionError):
        vm.docker("cp", str(tmp_path / "dump.rdb"), "redis:/data/dump.rdb")
    with pytest.raises(PermissionError):
        vm.docker("cp", "redis:/data/dump.rdb", str(tmp_path / "no_existe" / "dump.rdb"))


def test_verificar_contenedores_con_datos_simulados(monkeypatch):
    ref = {"contenedores": {"mongodb": referencia_de()},
           "redis_dump": {"contenedor": "redis", "ruta": "/data/dump.rdb", "sha256": "f" * 64}}
    monkeypatch.setattr(vm, "inspeccionar_contenedor", lambda nombre: (inspeccion(**DETENIDO), None))
    monkeypatch.setattr(vm, "huella_dump", lambda contenedor, ruta: "f" * 64)
    monkeypatch.setattr(vm, "nombres_de_procesos", lambda pids: {})
    vm.verificar_contenedores(ref, contexto(docker="2026-12-08T02:07:00Z", arranque="2026-12-08T02:05:00Z"), {}, 5120)
    assert {x["prueba"]: x["estado"] for x in vm.resultados} == {
        "contenedor_mongodb_identidad_y_configuracion": OK, "contenedor_mongodb_ciclo_de_vida": AVISO,
        "puerto_27017_sigue_ocupado_por_el_contenedor": AVISO, "redis_dump_sin_cambios": OK}
    assert {x["ambito"] for x in vm.resultados} == {vm.ENTORNO}


def test_huella_de_redis_distinta_es_falla(monkeypatch):
    monkeypatch.setattr(vm, "huella_dump", lambda contenedor, ruta: "e" * 64)
    vm.verificar_contenedores({"contenedores": {}, "redis_dump": {"contenedor": "redis", "ruta": "/data/dump.rdb",
                                                                  "sha256": "f" * 64}}, contexto(), {}, 40324)
    assert vm.resultados[-1]["prueba"] == "redis_dump_sin_cambios" and vm.resultados[-1]["estado"] == FALLA


def test_leer_evidencia_windows_normaliza_listas_y_usa_el_servicio(monkeypatch):
    guardado = {}

    def falso(script):
        guardado["script"] = script
        return "#< CLIXML\n" + json.dumps({"ultimo_arranque": "2026-11-26T04:38:51Z",
                                           "eventos_tipo_arranque": {"hora": "2026-11-26T04:38:41Z", "tipo": 0},
                                           "eventos_so_iniciado": None})

    monkeypatch.setattr(vm, "ejecutar_powershell", falso)
    win = vm.leer_evidencia_windows()
    assert win["eventos_tipo_arranque"] == [{"hora": "2026-11-26T04:38:41Z", "tipo": 0}]
    assert win["eventos_so_iniciado"] == [] and win["servicio"] is None
    assert "Name='MongoDB-Biblioteca'" in guardado["script"] and "__SERVICIO__" not in guardado["script"]


def test_escuchas_tcp_lee_direcciones_y_pid(monkeypatch):
    tcp = ("  TCP    0.0.0.0:27017   0.0.0.0:0   LISTENING   45584\n"
           "  TCP    127.0.0.1:27018   0.0.0.0:0   LISTENING   40324\n"
           "  TCP    127.0.0.1:5000   127.0.0.1:6000   ESTABLISHED   1\n")
    tcp6 = "  TCP    [::]:27017   [::]:0   LISTENING   45584\n  TCP    [::1]:27017   [::]:0   ESCUCHANDO   26744\n"
    monkeypatch.setattr(vm, "ejecutar", lambda *cmd: tcp if cmd[-1] == "TCP" else tcp6)
    escuchas = vm.escuchas_tcp()
    assert {tuple(e) for e in escuchas["27017"]} == {("0.0.0.0", 45584), ("[::]", 45584), ("[::1]", 26744)}
    assert escuchas["27018"] == [["127.0.0.1", 40324]] and "5000" not in escuchas


@pytest.mark.parametrize("texto, esperado", [
    ("2026-12-07T20:02:48.624376612Z", datetime(2026, 12, 7, 20, 2, 48, 624376, tzinfo=timezone.utc)),
    ("2026-11-26T04:38:51.0912060Z", datetime(2026, 11, 26, 4, 38, 51, 91206, tzinfo=timezone.utc)),
    ("0001-01-01T00:00:00Z", datetime(1, 1, 1, tzinfo=timezone.utc)),
    (datetime(2026, 12, 7, 7, 37, 46), datetime(2026, 12, 7, 7, 37, 46, tzinfo=timezone.utc)),
    (None, None),
])
def test_fechas_de_docker_powershell_y_pymongo(texto, esperado):
    assert vm.fecha(texto) == esperado


# --------------------------------------------------------------------------------------------------------------
# Creación de la referencia
# --------------------------------------------------------------------------------------------------------------

def test_crear_referencia_no_sobrescribe(tmp_path, monkeypatch):
    destino = tmp_path / "referencia.json"
    destino.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(vm, "inspeccionar_contenedor", lambda nombre: pytest.fail("no debía consultar nada"))
    with pytest.raises(SystemExit, match="no se sobrescribe"):
        vm.crear_referencia(destino, {}, ["mongodb"], None)
    assert destino.read_text(encoding="utf-8") == "{}"


def test_crear_referencia_exige_una_ruta_excluida_de_git(monkeypatch):
    ruta = vm.RAIZ / "docs" / "referencia_de_prueba_no_excluida.json"
    assert not ruta.exists()
    monkeypatch.setattr(vm.subprocess, "run", lambda *a, **k: types.SimpleNamespace(returncode=1))
    monkeypatch.setattr(vm, "inspeccionar_contenedor", lambda nombre: pytest.fail("no debía consultar nada"))
    with pytest.raises(SystemExit, match="no la excluye"):
        vm.crear_referencia(ruta, {}, ["mongodb"], None)
    assert not ruta.exists()


def test_el_patron_de_referencias_locales_esta_excluido_de_git():
    if not (vm.RAIZ / ".git").exists():
        pytest.skip("no es un repositorio de Git")
    vm.comprobar_excluida_de_git(vm.RAIZ / "docs" / "migracion" / "referencia_entorno_pre_reinicio_20261207.json")
