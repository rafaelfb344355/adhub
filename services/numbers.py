"""Leitura de número digitado na tela."""
import math
import re

_THOUSANDS = re.compile(r"[+-]?[1-9]\d{0,2}(\.\d{3})+(,\d+)?")


def parse_number(value, money: bool = False) -> float:
    """Lê "30.000,00", "1.234.567", "3,5" e "3.5". Levanta ValueError se não for número finito.

    Um ponto só, sem vírgula, é ambíguo ("5.432"): em dinheiro separa milhar, como a tela mostra os valores;
    em cotação, ROAS e percentual é decimal, senão um dólar a 5.432 viraria 5432."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        number = float(value)
    else:
        text = str(value).strip()
        if _THOUSANDS.fullmatch(text) and (money or "," in text or text.count(".") > 1):
            text = text.replace(".", "")
        number = float(text.replace(",", "."))
    if not math.isfinite(number):
        raise ValueError("número não finito")
    return number
