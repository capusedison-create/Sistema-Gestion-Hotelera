from unicodedata import category, normalize

from django.core.exceptions import ValidationError
from django.core.validators import RegexValidator


def validar_nombre(valor):
    """Permitir letras Unicode y separadores internos de nombres reales."""
    anterior_es_letra = False
    for caracter in normalize("NFC", valor):
        tipo = category(caracter)
        if tipo.startswith("L"):
            anterior_es_letra = True
        elif tipo.startswith("M") and anterior_es_letra:
            continue
        elif caracter in " -'’" and anterior_es_letra:
            anterior_es_letra = False
        else:
            raise ValidationError(
                "Escribe un nombre sin números ni símbolos. "
                "Puedes usar espacios, guiones y apóstrofos entre letras.",
                code="nombre_invalido",
            )
    if not anterior_es_letra:
        raise ValidationError(
            "El nombre debe terminar con una letra.",
            code="nombre_invalido",
        )


validar_documento = RegexValidator(
    regex=r"\A[A-Za-z0-9]{5,30}\Z",
    message="Escribe entre 5 y 30 letras o dígitos, sin espacios.",
    code="documento_invalido",
)

validar_telefono = RegexValidator(
    regex=r"\A\+?[0-9](?:[ -]?[0-9]){6,14}\Z",
    message="Escribe entre 7 y 15 dígitos. Puedes comenzar con +.",
    code="telefono_invalido",
)
