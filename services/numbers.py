"""Leitura de número digitado na tela."""
import math
import re

_THOUSANDS = re.compile(r"[+-]?[1-9]\d{0,2}(\.\d{3})+(,\d+)?")


def parse_number(value) -> float:
    """Lê "120.000", "30.000,00", "3,5" e "3.5". Levanta ValueError se não for número finito.

    Ponto seguido de grupos de três dígitos é separador de milhar, como a tela mostra os valores."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        number = float(value)
    else:
        text = str(value).strip()
        if _THOUSANDS.fullmatch(text):
            text = text.replace(".", "")
        number = float(text.replace(",", "."))
    if not math.isfinite(number):
        raise ValueError("número não finito")
    return number
