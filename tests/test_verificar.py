"""Versión mínima de Python en verificar.py.

Las versiones se simulan: no hace falta tener instalados Python 3.10, 3.11 ni 3.12. main() se ejecuta con una
dependencia ausente simulada para que termine antes de leer la configuración, conectarse a Redis o cargar el modelo.
"""
from types import SimpleNamespace

import pytest

import verificar


@pytest.mark.parametrize("version", [(3, 9, 18), (3, 10, 0), (3, 10, 14)])
def test_rechaza_python_anterior_a_3_11(version):
    assert verificar.python_compatible(version) is False


@pytest.mark.parametrize("version", [(3, 11, 0), (3, 11, 9), (3, 12, 0), (3, 13, 5), (3, 14, 6)])
def test_acepta_python_3_11_o_superior(version):
    assert verificar.python_compatible(version) is True


def _sys_simulado(version):
    return SimpleNamespace(version_info=version, version=".".join(map(str, version)) + " (simulado)")


@pytest.mark.parametrize("version, esperado", [((3, 10, 14), False), ((3, 11, 0), True)])
def test_sin_argumento_usa_la_version_que_ejecuta(monkeypatch, version, esperado):
    monkeypatch.setattr(verificar, "sys", _sys_simulado(version))
    assert verificar.python_compatible() is esperado


def _ejecutar_main(monkeypatch, capsys, version):
    monkeypatch.setattr(verificar, "sys", _sys_simulado(version))
    monkeypatch.setattr(verificar, "DEPENDENCIAS", [("modulo_inexistente_para_la_prueba", "ayuda simulada")])
    codigo = verificar.main()
    return codigo, capsys.readouterr().out


def test_main_marca_python_3_10_y_pide_3_11(monkeypatch, capsys):
    codigo, salida = _ejecutar_main(monkeypatch, capsys, (3, 10, 14))
    assert codigo == 1
    assert "[FALTA] Python 3.10.14" in salida
    assert "Se necesita 3.11 o superior." in salida


@pytest.mark.parametrize("version", [(3, 11, 0), (3, 12, 3)])
def test_main_acepta_python_3_11_y_posteriores(monkeypatch, capsys, version):
    codigo, salida = _ejecutar_main(monkeypatch, capsys, version)
    assert f"[OK   ] Python {'.'.join(map(str, version))}" in salida
    assert "Se necesita" not in salida
    assert codigo == 1  # solo por la dependencia ausente simulada
    assert "[FALTA] modulo_inexistente_para_la_prueba" in salida
