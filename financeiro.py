import calendar as cal_lib
from datetime import date
import re
import urllib.parse
import pandas as pd

from utilitarios import agora_brasilia, parse_data_br


def normalizar_chave_pix(valor) -> str:
    """Remove sufixo '.0' ou notação científica quando a chave PIX é numérica, preservando e-mails/chaves alfanuméricas."""
    if valor is None or pd.isna(valor):
        return ""
    if isinstance(valor, (int, float)) and not isinstance(valor, bool):
        try:
            return str(int(round(float(valor))))
        except Exception:
            pass
    texto = str(valor).strip()
    if texto.lower() in ("", "nan", "none"):
        return ""
    if re.fullmatch(r"\d+\.0+", texto):
        return texto.split(".")[0]
    if re.fullmatch(r"\d+(?:\.\d+)?e\+\d+", texto.lower()):
        try:
            return str(int(round(float(texto))))
        except Exception:
            pass
    return texto


def normalizar_whatsapp(valor) -> str:
    texto = normalizar_chave_pix(valor)
    if not texto:
        return ""
    texto = re.sub(r"\.0+$", "", texto)
    return re.sub(r"\D", "", texto)


def formatar_link_whatsapp(numero, mensagem: str) -> str:
    digitos = normalizar_whatsapp(numero)
    if digitos.startswith("0") and len(digitos) in (11, 12):
        digitos = digitos.lstrip("0")
    if len(digitos) in (10, 11):
        digitos = "55" + digitos
    if len(digitos) < 12:
        return ""
    return f"https://wa.me/{digitos}?text={urllib.parse.quote(str(mensagem or ''))}"


def _valor_linha(row, candidatos, padrao=""):
    for col in candidatos:
        if col in row.index:
            val = row.get(col)
            if pd.notnull(val) and str(val).strip().lower() not in ("", "nan", "none"):
                return val
    return padrao


def _dia_vencimento_valor(valor):
    if valor == "" or pd.isna(valor):
        return None
    try:
        if isinstance(valor, (int, float)) and not pd.isna(valor):
            return max(1, min(int(valor), 31))
        texto = str(valor).strip()
        if texto.replace(".0", "").isdigit():
            return max(1, min(int(float(texto)), 31))
        data = parse_data_br(texto)
        if pd.isna(data):
            return None
        return max(1, min(data.date().day, 31))
    except Exception:
        return None


def _montar_vencimento_mensal(dia, ano=None, mes=None):
    if not dia:
        return None
    hoje = agora_brasilia().date()
    ano = ano or hoje.year
    mes = mes or hoje.month
    ultimo_dia = cal_lib.monthrange(ano, mes)[1]
    return date(ano, mes, max(1, min(int(dia), ultimo_dia)))


def _proximo_mes(data_ref):
    ano = data_ref.year + (1 if data_ref.month == 12 else 0)
    mes = 1 if data_ref.month == 12 else data_ref.month + 1
    return ano, mes


def _data_vencimento_aluno(row):
    valor = _valor_linha(row, [
        "data_vencimento", "vencimento", "vencimento_pagamento",
        "dia_vencimento", "dia_pagamento", "dia_pgto",
    ], "")
    dia = _dia_vencimento_valor(valor)
    return _montar_vencimento_mensal(dia)


def _coluna_email_pagamento(pagamentos: pd.DataFrame):
    return next((c for c in ["email_aluno", "email"] if c in pagamentos.columns), None)


def _coluna_data_pagamento(pagamentos: pd.DataFrame):
    return next((c for c in ["data_pagamento", "data", "pagamento"] if c in pagamentos.columns), None)


def _vencimento_por_pagamentos(email: str, pagamentos: pd.DataFrame):
    email_col = _coluna_email_pagamento(pagamentos)
    if pagamentos.empty or not email_col or "vencimento" not in pagamentos.columns:
        return None
    df = pagamentos.copy()
    df[email_col] = df[email_col].astype(str).str.strip().str.lower()
    df = df[df[email_col] == str(email).strip().lower()]
    if df.empty:
        return None
    data_col = _coluna_data_pagamento(df)
    if data_col:
        df["_data_dt"] = parse_data_br(df[data_col])
        df = df.sort_values("_data_dt")
    ultimo = df.iloc[-1]
    dia = _dia_vencimento_valor(ultimo.get("vencimento", ""))
    return _montar_vencimento_mensal(dia)


def _pagamento_mes_ok(email: str, vencimento, pagamentos: pd.DataFrame) -> bool:
    email_col = _coluna_email_pagamento(pagamentos)
    if pagamentos.empty or not email_col:
        return False

    df = pagamentos.copy()
    df[email_col] = df[email_col].astype(str).str.strip().str.lower()
    df = df[df[email_col] == str(email).strip().lower()]
    if df.empty:
        return False

    status_col = next((c for c in ["status", "situacao", "situação"] if c in df.columns), None)
    if status_col:
        df = df[df[status_col].astype(str).str.strip().str.lower().isin(["pago", "paid", "ok", "quitado", "recebido"])]
        if df.empty:
            return False

    agora_br = agora_brasilia()
    mes_ref = vencimento.month if vencimento else agora_br.month
    ano_ref = vencimento.year if vencimento else agora_br.year

    ref_col = next((c for c in ["referencia", "referência", "mes", "mês", "competencia", "competência"] if c in df.columns), None)
    if ref_col:
        refs = df[ref_col].astype(str).str.lower()
        if refs.str.contains(f"{mes_ref:02d}/{ano_ref}", regex=False).any() or refs.str.contains(f"{mes_ref}/{ano_ref}", regex=False).any():
            return True

    data_col = _coluna_data_pagamento(df)
    if data_col:
        datas = parse_data_br(df[data_col])
        if ((datas.dt.month == mes_ref) & (datas.dt.year == ano_ref)).any():
            return True

    return False


def status_pagamento_aluno(row, pagamentos: pd.DataFrame) -> dict:
    email = str(_valor_linha(row, ["email"], "")).strip().lower()
    vencimento = _data_vencimento_aluno(row)
    if not vencimento:
        vencimento = _vencimento_por_pagamentos(email, pagamentos)
    if not vencimento:
        return {
            "email": email,
            "vencimento": None,
            "dias": None,
            "pago": False,
            "status": "Sem vencimento cadastrado",
            "alertar_aluno": False,
            "alertar_coach": False,
        }

    pago = _pagamento_mes_ok(email, vencimento, pagamentos)
    if pago:
        prox_ano, prox_mes = _proximo_mes(vencimento)
        vencimento_exibido = _montar_vencimento_mensal(vencimento.day, prox_ano, prox_mes)
    else:
        vencimento_exibido = vencimento

    dias = (vencimento_exibido - agora_brasilia().date()).days
    bloqueado = not pago and dias < 0
    if pago:
        status = f"Em dia - próximo vencimento em {dias} dia(s)"
    elif dias < 0:
        status = f"Pagamento em atraso há {abs(dias)} dia(s)"
    elif dias == 0:
        status = "Vence hoje"
    else:
        status = f"Vence em {dias} dia(s)"

    return {
        "email": email,
        "vencimento": vencimento_exibido,
        "dias": dias,
        "pago": pago,
        "status": status,
        "bloqueado": bloqueado,
        "alertar_aluno": (not pago and 0 <= dias <= 3),
        "alertar_coach": (not pago and dias <= 3),
    }


def registrar_pagamento_aluno(pagamentos: pd.DataFrame, aluno_row, data_pagamento):
    df = pagamentos.copy()
    estrutura = ["email_aluno", "valor", "vencimento", "status", "data_pagamento", "chave_pix"]
    if df.empty:
        df = pd.DataFrame(columns=estrutura)
    for col in estrutura:
        if col not in df.columns:
            df[col] = ""

    email = str(_valor_linha(aluno_row, ["email"], "")).strip().lower()
    vencimento_base = _data_vencimento_aluno(aluno_row) or _vencimento_por_pagamentos(email, df)
    vencimento_dia = vencimento_base.day if vencimento_base else _valor_linha(aluno_row, ["vencimento", "dia_vencimento"], "")
    email_col = _coluna_email_pagamento(df) or "email_aluno"
    data_col = _coluna_data_pagamento(df) or "data_pagamento"

    df[email_col] = df[email_col].astype(str).str.strip().str.lower()
    datas = parse_data_br(df[data_col]) if data_col in df.columns else pd.Series(pd.NaT, index=df.index)
    mesmo_aluno = df[email_col] == email
    mesmo_mes = (datas.dt.month == data_pagamento.month) & (datas.dt.year == data_pagamento.year)
    mask = mesmo_aluno & mesmo_mes

    historico_aluno = df[df[email_col] == email]
    ultimo = historico_aluno.iloc[-1] if not historico_aluno.empty else pd.Series(dtype=object)
    valor = _valor_linha(ultimo, ["valor"], _valor_linha(aluno_row, ["valor", "mensalidade"], ""))
    chave_pix = normalizar_chave_pix(_valor_linha(ultimo, ["chave_pix"], _valor_linha(aluno_row, ["chave_pix"], "")))
    df["chave_pix"] = df["chave_pix"].astype("object")

    if mask.any():
        idx = df[mask].index[-1]
        df.loc[idx, "email_aluno"] = email
        df.loc[idx, "valor"] = valor
        df.loc[idx, "vencimento"] = vencimento_dia
        df.loc[idx, "status"] = "pago"
        df.loc[idx, "data_pagamento"] = data_pagamento.strftime("%d/%m/%Y")
        df.loc[idx, "chave_pix"] = chave_pix
    else:
        novo = pd.DataFrame([{
            "email_aluno": email,
            "valor": valor,
            "vencimento": vencimento_dia,
            "status": "pago",
            "data_pagamento": data_pagamento.strftime("%d/%m/%Y"),
            "chave_pix": chave_pix,
        }])
        df = pd.concat([df, novo], ignore_index=True)

    return df[estrutura]
