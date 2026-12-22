"""Límites del documento de huésped."""
import pytest
from django.core.exceptions import ValidationError
from hotel.validadores import validar_documento

MINIMO = 5
MAXIMO = 30


@pytest.mark.parametrize("longitud", [MINIMO, MAXIMO])
def test_documento_valido(longitud):
    """Acepta ambos extremos del intervalo permitido."""
    valor = "A" * longitud
    resultado = validar_documento(valor)
    assert resultado is None


@pytest.mark.parametrize("longitud", [MINIMO - 1, MAXIMO + 1])
def test_longitud_invalida(longitud):
    """Rechaza el valor inmediatamente exterior a cada extremo."""
    valor = "A" * longitud
    with pytest.raises(ValidationError) as error:
        validar_documento(valor)
    assert error.value.code == "documento_invalido"


def test_documento_con_espacio():
    """Rechaza un separador dentro de una longitud válida."""
    valor = "AB 12"
    with pytest.raises(ValidationError) as error:
        validar_documento(valor)
    assert error.value.code == "documento_invalido"


def test_documento_mixto():
    """Acepta letras y números juntos."""
    resultado = validar_documento("EC123")
    assert resultado is None
