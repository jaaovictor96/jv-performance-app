from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
import pandas as pd

try:
    FUSO_BRASILIA = ZoneInfo("America/Sao_Paulo")
except ZoneInfoNotFoundError:
    FUSO_BRASILIA = timezone(timedelta(hours=-3), name="America/Sao_Paulo")


def agora_brasilia() -> datetime:
    return datetime.now(FUSO_BRASILIA)


def parse_data_br(valores):
    try:
        return pd.to_datetime(valores, dayfirst=True, errors="coerce", format="mixed")
    except TypeError:
        return pd.to_datetime(valores, dayfirst=True, errors="coerce")


def erro_quota_google(exc) -> bool:
    mensagem = str(exc).lower()
    return "429" in mensagem or "resource_exhausted" in mensagem or "quota exceeded" in mensagem


def acesso_aluno_ativo(valor) -> bool:
    """Valores vazios preservam o acesso de planilhas já existentes."""
    if valor is None or pd.isna(valor):
        return True
    if isinstance(valor, (int, float)) and not isinstance(valor, bool):
        return float(valor) != 0
    texto = str(valor).strip().lower()
    if texto in ("", "nan", "none"):
        return True
    return texto not in ("false", "0", "0.0", "não", "nao", "inativo", "desativado")


def _formatar_numero_br(valor, casas: int = 1) -> str:
    try:
        return f"{float(valor):.{casas}f}".replace(".", ",")
    except Exception:
        return "-"


def _nome_mes_pt(mes: int) -> str:
    nomes = {
        1: "janeiro", 2: "fevereiro", 3: "março", 4: "abril",
        5: "maio", 6: "junho", 7: "julho", 8: "agosto",
        9: "setembro", 10: "outubro", 11: "novembro", 12: "dezembro",
    }
    return nomes.get(int(mes), "")
