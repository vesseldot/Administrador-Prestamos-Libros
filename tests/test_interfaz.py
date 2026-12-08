import logging
import time

import pytest

from conftest import libro_ejemplo, persona_ejemplo

tk = pytest.importorskip("tkinter")


def _hay_pantalla():
    try:
        raiz = tk.Tk()
        raiz.destroy()
        return True
    except tk.TclError:
        return False


pytestmark = pytest.mark.skipif(not _hay_pantalla(), reason="requiere entorno gráfico")


@pytest.fixture
def app(servicio, monkeypatch):
    import ui.vistas.libros as vista_libros
    import ui.vistas.personas as vista_personas
    import ui.vistas.prestamos as vista_prestamos
    from ui.app import AplicacionBiblioteca
    from ui.componentes import Formulario
    for modulo in (vista_libros, vista_personas, vista_prestamos):
        monkeypatch.setattr(modulo, "confirmar", lambda *a, **k: True, raising=False)
    for intento in range(3):
        try:
            aplicacion = AplicacionBiblioteca(servicio)
            break
        except tk.TclError:
            if intento == 2:
                raise
            time.sleep(1)
    errores = []
    aplicacion.manejar_error = errores.append
    aplicacion.errores = errores
    for hijo in aplicacion.winfo_children():
        if hijo.__class__.__name__ == "PantallaAcceso":
            hijo.destroy()
    aplicacion._al_entrar(primera_vez=True)
    esperar(aplicacion)
    aplicacion.Formulario = Formulario
    yield aplicacion
    esperar(aplicacion)
    aplicacion.tareas.cerrar(esperar=True)
    aplicacion.destroy()


def esperar(app, limite=20.0):
    inicio = time.monotonic()
    while True:
        app.update()
        if not app.tareas.ocupado:
            app.update()
            if not app.tareas.ocupado:
                return
        if time.monotonic() - inicio > limite:
            raise TimeoutError("La tarea en segundo plano no terminó")
        time.sleep(0.01)


def formularios(app):
    encontrados, pendientes = [], list(app.winfo_children())
    while pendientes:
        widget = pendientes.pop()
        if isinstance(widget, app.Formulario):
            encontrados.append(widget)
        pendientes.extend(widget.winfo_children())
    return encontrados


def test_navegacion_por_todas_las_secciones(app):
    for seccion in ("dashboard", "libros", "busqueda", "personas", "prestamos", "con_prestamo", "configuracion"):
        app.navegar(seccion)
        esperar(app)
    vista = app._vistas["configuracion"]
    for indice in range(4):
        vista.pestanas.select(indice)
        app.update()
        esperar(app)
    assert app.errores == []


def test_flujo_completo_desde_la_interfaz(app, servicio):
    app.navegar("libros")
    vista = app._vistas["libros"]
    vista.alta()
    app.update()
    formulario = formularios(app)[-1]
    for clave, valor in libro_ejemplo(1, titulo="El marciano", sinopsis="Un astronauta abandonado en Marte").items():
        widget, tipo = formulario.widgets[clave]
        if tipo == "texto":
            widget.insert("1.0", valor)
        elif tipo == "combo":
            widget.set(valor)
        elif tipo == "check":
            widget.variable.set(valor)
        else:
            widget.delete(0, "end")
            widget.insert(0, str(valor))
    formulario._guardar()
    esperar(app)
    assert servicio.catalogo.existe("libro01")
    assert not formularios(app)

    vista.alta()
    app.update()
    incompleto = formularios(app)[-1]
    incompleto._guardar()
    app.update()
    assert "obligatorio" in incompleto._errores.cget("text")
    incompleto.destroy()

    servicio.importar_lote([libro_ejemplo(n) for n in range(2, 6)])
    vista.refrescar()
    assert len(vista.tabla.filas) == 5
    vista.texto.insert(0, "Libro 3")
    vista._filtrar()
    assert [f["id"] for f in vista.tabla.filas] == ["libro03"]
    vista._limpiar()

    app.navegar("busqueda")
    busqueda = app._vistas["busqueda"]
    busqueda.consulta.insert(0, "astronauta marte")
    busqueda.buscar()
    esperar(app)
    assert busqueda.tabla.filas[0]["id"] == "libro01"

    persona_id = servicio.personas.registrar(persona_ejemplo())
    app.navegar("prestamos", persona_id=persona_id)
    prestamos = app._vistas["prestamos"]
    prestamos.tabla_disponibles.tree.selection_set(["libro01", "libro02"])
    app.update()
    prestamos.prestar()
    esperar(app)
    assert len(servicio.prestamos.activos_de(persona_id)) == 2
    assert len(prestamos.tabla_activos.filas) == 2

    app.navegar("con_prestamo")
    esperar(app)
    vista_con = app._vistas["con_prestamo"]
    assert vista_con.tabla.tree.exists(persona_id)
    vista_con.tabla.tree.selection_set(persona_id)
    vista_con.mostrar_contacto()
    assert vista_con.tabla.tree.set(persona_id, "telefono") == "5512345678"
    vista_con._ocultar()
    assert vista_con.tabla.tree.set(persona_id, "telefono") == "******5678"

    app.navegar("prestamos", persona_id=persona_id)
    primero = prestamos.tabla_activos.filas[0]["id"]
    prestamos.tabla_activos.tree.selection_set([primero])
    app.update()
    prestamos.devolver()
    esperar(app)
    assert len(servicio.prestamos.activos_de(persona_id)) == 1
    prestamos.devolver_todos()
    esperar(app)
    assert servicio.prestamos.activos_de(persona_id) == []
    assert len(servicio.prestamos.historial_de(persona_id)) == 2

    app.navegar("libros", seleccionar="libro05")
    esperar(app)
    vista.eliminar()
    esperar(app)
    assert not servicio.catalogo.existe("libro05") and servicio.indice.obtener("libro05") is None

    app.navegar("dashboard")
    esperar(app)
    tablero = app._vistas["dashboard"]
    assert tablero.indicadores["libros"]._valor.cget("text") == "4"
    assert tablero.tabla_actividad.filas
    assert app.errores == []


def test_bloqueo_de_sesion(app):
    app.bloquear()
    app.update()
    pantallas = [w for w in app.winfo_children() if w.__class__.__name__ == "PantallaAcceso"]
    assert pantallas and app._bloqueado
    app.navegar("personas")
    assert app._actual != "personas"


def test_portada_en_la_ficha_y_en_la_busqueda(app, servicio, tmp_path):
    from PIL import Image
    libro_id = servicio.alta_libro(libro_ejemplo(1))
    archivo = tmp_path / "portada.png"
    Image.new("RGB", (300, 450), (10, 120, 200)).save(archivo)
    servicio.asignar_portada(libro_id, archivo)

    app.navegar("libros", seleccionar=libro_id)
    esperar(app)
    vista = app._vistas["libros"]
    assert vista.portada.con_imagen
    assert vista.lbl_origen.cget("text").startswith("Portada:")
    assert vista.btn_quitar_portada._habilitado

    app.navegar("busqueda", consulta="astronauta solo en Marte")
    esperar(app)
    assert app._vistas["busqueda"].portada.con_imagen

    app.navegar("libros", seleccionar=libro_id)
    esperar(app)
    vista.quitar_portada()
    esperar(app)
    assert not vista.portada.con_imagen and not vista.btn_quitar_portada._habilitado

    app.navegar("configuracion")
    configuracion = app._vistas["configuracion"]
    configuracion.pestanas.select(3)
    app.update()
    esperar(app)
    assert configuracion.lbl_portadas.cget("text").startswith("0 de 1 libros con portada")
    assert app.errores == []


# --------------------------------------------------------------------------------------------------
# Aviso de privacidad antes del registro (LFPDPPP) y errores del filtro del catálogo
# --------------------------------------------------------------------------------------------------

def _avisos(app):
    """Ventanas «Aviso de privacidad» abiertas (el diálogo es hijo de la vista, no de la ventana principal)."""
    encontrados, pendientes = [], [app]
    while pendientes:
        widget = pendientes.pop()
        if widget.winfo_class() == "Toplevel" and widget.title() == "Aviso de privacidad":
            encontrados.append(widget)
        pendientes.extend(widget.winfo_children())
    return encontrados


def _boton(ventana, texto):
    from ui.componentes import Boton
    pendientes = [ventana]
    while pendientes:
        widget = pendientes.pop()
        if isinstance(widget, Boton) and widget._etiqueta.cget("text") == texto:
            return widget
        pendientes.extend(widget.winfo_children())
    raise LookupError(f"No hay un botón «{texto}» en el aviso")


def _abrir_aviso_y_responder(app, respuesta):
    """Abre el aviso modal y lo responde de forma programada, sin intervención manual.

    Devuelve (lo que devolvió mostrar_aviso, si la respuesta llegó a darse).
    """
    from ui.vistas import personas
    respondido = []

    def responder():
        ventana = _avisos(app)[-1]
        if respuesta == "escape":
            ventana.event_generate("<Escape>")
        elif respuesta == "cerrar_ventana":
            ventana.destroy()
        else:
            _boton(ventana, {"aceptar": "Acepto y continuar", "rechazar": "No acepto"}[respuesta]).invocar()
        respondido.append(respuesta)

    app.after(100, responder)
    # Red de seguridad: si la respuesta no llegara, el diálogo se cierra y la prueba falla en vez de colgarse.
    seguridad = app.after(5000, lambda: [ventana.destroy() for ventana in _avisos(app)])
    try:
        return personas.mostrar_aviso(app._vistas["personas"], pedir_aceptacion=True), bool(respondido)
    finally:
        app.after_cancel(seguridad)


@pytest.mark.parametrize("respuesta, aceptado", [("aceptar", True), ("rechazar", False), ("escape", False),
                                                 ("cerrar_ventana", False)])
def test_el_aviso_solo_se_acepta_con_el_boton_de_aceptar(app, respuesta, aceptado):
    app.navegar("personas")
    resultado, respondido = _abrir_aviso_y_responder(app, respuesta)
    assert respondido and resultado is aceptado
    assert not _avisos(app)
    assert app.errores == []


def test_el_aviso_informativo_no_espera_respuesta(app):
    from ui.vistas import personas
    app.navegar("personas")
    assert personas.mostrar_aviso(app._vistas["personas"]) is False
    ventana, = _avisos(app)
    _boton(ventana, "Cerrar").invocar()
    app.update()
    assert not _avisos(app)


def test_alta_sin_aceptar_el_aviso_no_abre_el_formulario(app, servicio, monkeypatch):
    from ui.vistas import personas
    llamadas = []
    monkeypatch.setattr(personas, "mostrar_aviso", lambda padre, **opciones: llamadas.append(opciones) or False)
    app.navegar("personas")
    app._vistas["personas"].alta()
    app.update()
    assert llamadas == [{"pedir_aceptacion": True}]
    assert not formularios(app)
    assert servicio.contar_personas() == 0


def _formulario_de_alta_con_aviso_aceptado(app, monkeypatch):
    from ui.vistas import personas
    monkeypatch.setattr(personas, "mostrar_aviso", lambda padre, **opciones: True)
    app.navegar("personas")
    app._vistas["personas"].alta()
    app.update()
    formulario, = formularios(app)
    return formulario


def test_aceptar_el_aviso_abre_el_formulario_con_la_casilla_sin_marcar(app, monkeypatch):
    formulario = _formulario_de_alta_con_aviso_aceptado(app, monkeypatch)
    casilla, tipo = formulario.widgets["acepta_aviso_privacidad"]
    assert tipo == "check"
    assert casilla.variable.get() is False


def test_sin_marcar_la_casilla_no_se_registra_a_la_persona(app, servicio, monkeypatch):
    formulario = _formulario_de_alta_con_aviso_aceptado(app, monkeypatch)
    for clave, valor in persona_ejemplo().items():
        if clave in formulario.widgets and clave != "acepta_aviso_privacidad":
            widget, tipo = formulario.widgets[clave]
            if tipo == "combo":
                widget.set(valor)
            else:
                widget.delete(0, "end")
                widget.insert(0, str(valor))
    formulario._guardar()
    app.update()
    assert servicio.contar_personas() == 0
    assert formulario.winfo_exists()
    assert "aviso de privacidad" in formulario._errores.cget("text")

    casilla, _ = formulario.widgets["acepta_aviso_privacidad"]
    casilla.variable.set(True)
    formulario._guardar()
    esperar(app)
    assert servicio.contar_personas() == 1
    assert not formularios(app)
    assert app.errores == []


def _fallar_con(error):
    def fallar(*argumentos, **opciones):
        raise error
    return fallar


def test_valueerror_al_filtrar_se_informa_y_la_tabla_se_conserva(app, servicio, monkeypatch, caplog):
    servicio.importar_lote([libro_ejemplo(n) for n in range(1, 4)])
    app.navegar("libros")
    vista = app._vistas["libros"]
    vista.refrescar()
    esperar(app)
    filas = list(vista.tabla.filas)
    assert len(filas) == 3

    error = ValueError("Filtro no válido")
    monkeypatch.setattr(servicio, "filtrar_catalogo", _fallar_con(error))
    with caplog.at_level(logging.ERROR, logger="biblioteca"):
        vista._filtrar()
    assert app.errores == [error]
    assert list(vista.tabla.filas) == filas
    assert not [r for r in caplog.records if r.getMessage() == "Excepción no controlada en la interfaz"]


def test_una_excepcion_inesperada_al_filtrar_llega_al_manejador_global(app, servicio, monkeypatch, caplog):
    app.navegar("libros")
    esperar(app)
    vista = app._vistas["libros"]
    error = RuntimeError("fallo de programación")
    monkeypatch.setattr(servicio, "filtrar_catalogo", _fallar_con(error))

    with pytest.raises(RuntimeError):  # la vista no la captura
        vista._filtrar()
    assert app.errores == []

    # Lanzada desde un evento de Tkinter, llega a report_callback_exception (_excepcion_no_controlada),
    # que la registra con su traza y la muestra.
    with caplog.at_level(logging.ERROR, logger="biblioteca"):
        vista.combos["genero"].event_generate("<<ComboboxSelected>>")
        app.update()
    assert app.errores == [error]
    registro, = [r for r in caplog.records if r.getMessage() == "Excepción no controlada en la interfaz"]
    assert registro.exc_info[1] is error
