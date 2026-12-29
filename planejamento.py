"""Sistema de Ciclos / Planejamento de Treino estilo EVO e Central de Pendências."""

from __future__ import annotations

from datetime import date, datetime, timedelta
import html
import math
import re

import pandas as pd
import streamlit as st

from financeiro import formatar_link_whatsapp, normalizar_chave_pix, normalizar_whatsapp
from montador import dataframe_com_colunas
from utilitarios import _formatar_numero_br, agora_brasilia, erro_quota_google, parse_data_br

ABA_PLANEJAMENTO_TREINOS = "planejamento_treinos"
COLUNAS_PLANEJAMENTO = [
    "email_aluno",
    "titulo_ciclo",
    "data_inicio",
    "data_fim",
    "semanas",
    "frequencia_semanal",
    "sessoes_planejadas",
    "descricao_treino",
    "restricoes",
    "criado_em",
    "atualizado_em",
]

_CORES_STATUS = {
    "vencido": "#FF5252",
    "a_vencer": "#F9C03D",
    "em_dia": "#4CAF50",
    "sem_plano": "#7A7A7A",
}

_FORMATOS_DATA_TEXTO = (
    "%d/%m/%Y",
    "%Y-%m-%d",
    "%d/%m/%Y %H:%M",
    "%d/%m/%Y %H:%M:%S",
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%d %H:%M",
    "%Y-%m-%dT%H:%M:%S",
    "%d-%m-%Y",
)


# ---------------------------------------------------------------------------
# Utilitários internos (seguros com pandas real ou stubs mínimos)
# ---------------------------------------------------------------------------

def _eh_nulo(valor) -> bool:
    if valor is None:
        return True
    if isinstance(valor, float) and math.isnan(valor):
        return True
    try:
        res = pd.isna(valor)
        if isinstance(res, bool):
            return res
    except Exception:
        pass
    return False


def _limpar_texto(valor) -> str:
    if _eh_nulo(valor):
        return ""
    texto = str(valor).strip()
    return "" if texto.lower() in ("nan", "none", "<na>", "nat") else texto


def _normalizar_email(valor) -> str:
    return _limpar_texto(valor).lower()


def _para_inteiro(valor, padrao: int = 0) -> int:
    if _eh_nulo(valor):
        return padrao
    if isinstance(valor, bool):
        return int(valor)
    if isinstance(valor, int):
        return valor
    if isinstance(valor, float):
        return padrao if math.isnan(valor) else int(round(valor))
    texto = _limpar_texto(valor).replace(",", ".")
    if not texto:
        return padrao
    try:
        return int(round(float(texto)))
    except Exception:
        return padrao


def _para_float(valor, padrao: float = 0.0) -> float:
    if _eh_nulo(valor):
        return padrao
    if isinstance(valor, (int, float)) and not isinstance(valor, bool):
        return padrao if (isinstance(valor, float) and math.isnan(valor)) else float(valor)
    texto = _limpar_texto(valor)
    if not texto:
        return padrao
    texto = re.sub(r"[^\d,.\-]", "", texto)
    if "," in texto and "." in texto:
        texto = texto.replace(".", "").replace(",", ".")
    elif "," in texto:
        texto = texto.replace(",", ".")
    try:
        return float(texto)
    except Exception:
        return padrao


def _parse_data_valor(valor) -> date | None:
    if _eh_nulo(valor):
        return None
    if isinstance(valor, datetime):
        return valor.date()
    if isinstance(valor, date):
        return valor
    if hasattr(valor, "to_pydatetime"):
        try:
            dt_py = valor.to_pydatetime()
            if isinstance(dt_py, datetime):
                return dt_py.date()
        except Exception:
            pass

    texto = _limpar_texto(valor)
    if not texto:
        return None

    for fmt in _FORMATOS_DATA_TEXTO:
        try:
            return datetime.strptime(texto, fmt).date()
        except ValueError:
            continue

    try:
        parsed = parse_data_br(texto)
        if not _eh_nulo(parsed):
            if isinstance(parsed, datetime):
                return parsed.date()
            if isinstance(parsed, date):
                return parsed
            if hasattr(parsed, "date"):
                return parsed.date()
    except Exception:
        pass
    return None


def _formatar_data_br(valor: date | None) -> str:
    if _eh_nulo(valor) or not isinstance(valor, date):
        return ""
    return valor.strftime("%d/%m/%Y")


def _row_para_dict(row) -> dict:
    if row is None:
        return {}
    if isinstance(row, dict):
        return row
    if hasattr(row, "to_dict"):
        try:
            return row.to_dict()
        except Exception:
            pass
    try:
        return dict(row)
    except Exception:
        return {}


def _iterar_linhas_tabela(tabela) -> list[dict]:
    """Itera linhas de um DataFrame ou lista de dicts de forma resiliente."""
    if tabela is None:
        return []
    if isinstance(tabela, list):
        return [_row_para_dict(item) for item in tabela]
    if getattr(tabela, "empty", False):
        return []
    if hasattr(tabela, "to_dict"):
        try:
            registros = tabela.to_dict(orient="records")
            if isinstance(registros, list):
                return registros
        except TypeError:
            pass
    if hasattr(tabela, "iterrows"):
        return [_row_para_dict(row) for _, row in tabela.iterrows()]
    return []


def _colunas_tabela(tabela) -> set[str]:
    if tabela is None:
        return set()
    cols = getattr(tabela, "columns", None)
    if cols is not None:
        return {str(c) for c in cols}
    if isinstance(tabela, list) and tabela and isinstance(tabela[0], dict):
        return {str(k) for k in tabela[0].keys()}
    return set()


def _valor_primeiro_campo(row_dict: dict, candidatos: tuple[str, ...], padrao=""):
    for col in candidatos:
        if col in row_dict:
            val = row_dict.get(col)
            if not _eh_nulo(val) and _limpar_texto(val) != "":
                return val
    return padrao


def _primeiro_nome(nome: str) -> str:
    partes = _limpar_texto(nome).split()
    return partes[0] if partes else "atleta"


def _slug_chave(email: str) -> str:
    slug = re.sub(r"[^a-z0-9_]", "_", _normalizar_email(email))
    return slug or "aluno"


def _texto_html_com_quebras(texto: str) -> str:
    return html.escape(texto).replace("\n", "<br>")


# ---------------------------------------------------------------------------
# Persistência na planilha Google Sheets
# ---------------------------------------------------------------------------

def _garantir_aba_planejamento(conn, ler_sem_cache, limpar_cache) -> pd.DataFrame:
    """Lê a aba `planejamento_treinos`, criando-a automaticamente se ainda não existir."""
    try:
        return dataframe_com_colunas(ler_sem_cache(ABA_PLANEJAMENTO_TREINOS), COLUNAS_PLANEJAMENTO)
    except Exception as exc:
        if erro_quota_google(exc):
            raise
        df_vazio = pd.DataFrame(columns=COLUNAS_PLANEJAMENTO)
        conn.create(worksheet=ABA_PLANEJAMENTO_TREINOS, data=df_vazio)
        limpar_cache()
        return df_vazio


def salvar_planejamento_aluno(
    email_aluno: str,
    dados_plano: dict,
    conn,
    ler_sem_cache,
    limpar_cache,
) -> pd.DataFrame:
    """Substitui o ciclo ativo do aluno na aba `planejamento_treinos` mantendo os demais."""
    email_norm = _normalizar_email(email_aluno)
    if not email_norm:
        raise ValueError("E-mail do aluno inválido para salvar o planejamento.")

    df_atual = _garantir_aba_planejamento(conn, ler_sem_cache, limpar_cache)
    df_atual = dataframe_com_colunas(df_atual, COLUNAS_PLANEJAMENTO)[COLUNAS_PLANEJAMENTO].copy()

    criado_em_anterior = ""
    if not df_atual.empty:
        df_atual["email_aluno"] = df_atual["email_aluno"].apply(_normalizar_email)
        existentes = df_atual[df_atual["email_aluno"] == email_norm]
        if not existentes.empty:
            criado_em_anterior = _limpar_texto(existentes.iloc[-1].get("criado_em", ""))
        df_atual = df_atual[df_atual["email_aluno"] != email_norm].copy()

    agora_str = agora_brasilia().strftime("%d/%m/%Y %H:%M")
    criado_em = _limpar_texto(dados_plano.get("criado_em")) or criado_em_anterior or agora_brasilia().strftime("%d/%m/%Y")

    data_inicio = _parse_data_valor(dados_plano.get("data_inicio"))
    data_fim = _parse_data_valor(dados_plano.get("data_fim"))
    semanas = max(1, _para_inteiro(dados_plano.get("semanas"), 4))
    frequencia = max(1, min(7, _para_inteiro(dados_plano.get("frequencia_semanal"), 4)))
    sessoes_raw = dados_plano.get("sessoes_planejadas")
    if _eh_nulo(sessoes_raw) or _limpar_texto(sessoes_raw) == "":
        sessoes_planejadas = semanas * frequencia
    else:
        sessoes_planejadas = max(0, _para_inteiro(sessoes_raw, semanas * frequencia))

    nova_linha = pd.DataFrame([{
        "email_aluno": email_norm,
        "titulo_ciclo": _limpar_texto(dados_plano.get("titulo_ciclo")) or "Ciclo de Treino",
        "data_inicio": _formatar_data_br(data_inicio),
        "data_fim": _formatar_data_br(data_fim),
        "semanas": int(semanas),
        "frequencia_semanal": int(frequencia),
        "sessoes_planejadas": int(sessoes_planejadas),
        "descricao_treino": _limpar_texto(dados_plano.get("descricao_treino")),
        "restricoes": _limpar_texto(dados_plano.get("restricoes")),
        "criado_em": criado_em,
        "atualizado_em": agora_str,
    }])

    df_final = pd.concat([df_atual, nova_linha], ignore_index=True)[COLUNAS_PLANEJAMENTO]
    conn.update(worksheet=ABA_PLANEJAMENTO_TREINOS, data=df_final)
    limpar_cache()
    return df_final


# ---------------------------------------------------------------------------
# Regras de negócio puras (testáveis sem Streamlit/Google Sheets)
# ---------------------------------------------------------------------------

def calcular_data_fim(data_inicio: date, semanas: int) -> date:
    """Calcula a data de término somando `max(1, int(semanas)) * 7` dias à data de início."""
    if _eh_nulo(data_inicio):
        raise ValueError("data_inicio inválida.")
    inicio = data_inicio.date() if isinstance(data_inicio, datetime) else data_inicio
    if not isinstance(inicio, date):
        inicio_parse = _parse_data_valor(data_inicio)
        if inicio_parse is None:
            raise ValueError("data_inicio inválida.")
        inicio = inicio_parse
    qtd_semanas = max(1, _para_inteiro(semanas, 1))
    return inicio + timedelta(days=qtd_semanas * 7)


def avaliar_status_ciclo(
    plano_row: dict | None,
    sessoes_feitas: int,
    referencia: date | None = None,
) -> dict:
    """Avalia o status EVO de um ciclo (por data e por sessões concluídas)."""
    if _eh_nulo(referencia):
        hoje = agora_brasilia().date()
    elif isinstance(referencia, datetime):
        hoje = referencia.date()
    elif isinstance(referencia, date):
        hoje = referencia
    else:
        hoje = agora_brasilia().date()

    row = _row_para_dict(plano_row)
    data_inicio = _parse_data_valor(row.get("data_inicio")) if row else None
    data_fim = _parse_data_valor(row.get("data_fim")) if row else None

    if not row or data_inicio is None or data_fim is None:
        return {
            "tem_plano": False,
            "status_key": "sem_plano",
            "rotulo": "⚪ Sem ciclo",
            "badge_curto": "⚪",
            "cor_hex": _CORES_STATUS["sem_plano"],
            "motivo": "Nenhum planejamento ativo",
            "resumo_tabela": "⚪ Sem ciclo",
            "resumo_sidebar": "Sem ciclo",
            "ordem": 4,
            "alertar_coach": False,
            "titulo_ciclo": "",
            "data_inicio": None,
            "data_fim": None,
            "data_inicio_txt": "",
            "data_fim_txt": "",
            "criado_em": "",
            "atualizado_em": "",
            "semanas": 0,
            "frequencia_semanal": 0,
            "sessoes_feitas": 0,
            "sessoes_planejadas": 0,
            "sessoes_restantes": None,
            "dias_restantes": None,
            "progresso_pct": 0.0,
            "progresso_txt": "0/0",
            "descricao_treino": "",
            "restricoes": "",
            "vencido_por_data": False,
            "vencido_por_sessoes": False,
        }

    titulo_ciclo = _limpar_texto(row.get("titulo_ciclo")) or "Ciclo de Treino"
    semanas = max(0, _para_inteiro(row.get("semanas"), 0))
    frequencia_semanal = max(0, _para_inteiro(row.get("frequencia_semanal"), 0))
    sessoes_raw = row.get("sessoes_planejadas")
    if _eh_nulo(sessoes_raw) or _limpar_texto(sessoes_raw) == "":
        sessoes_planejadas = semanas * frequencia_semanal if (semanas > 0 and frequencia_semanal > 0) else 0
    else:
        sessoes_planejadas = max(0, _para_inteiro(sessoes_raw, 0))

    feitas = max(0, _para_inteiro(sessoes_feitas, 0))
    sessoes_restantes = max(0, sessoes_planejadas - feitas) if sessoes_planejadas > 0 else None
    dias_restantes = (data_fim - hoje).days

    if sessoes_planejadas > 0:
        progresso_pct = min(100.0, max(0.0, round((feitas / sessoes_planejadas) * 100.0, 1)))
    else:
        progresso_pct = 0.0
    progresso_txt = f"{feitas}/{sessoes_planejadas}"

    vencido_por_data = dias_restantes < 0
    vencido_por_sessoes = sessoes_planejadas > 0 and feitas >= sessoes_planejadas
    a_vencer_por_data = 0 <= dias_restantes <= 7
    a_vencer_por_sessoes = (
        sessoes_planejadas > 0
        and sessoes_restantes is not None
        and 0 < sessoes_restantes <= 2
    )

    if vencido_por_data or vencido_por_sessoes:
        status_key = "vencido"
        rotulo = "🔴 Treino vencido"
        badge_curto = "🔴"
        ordem = 1
        alertar_coach = True
        dias_atraso = abs(dias_restantes)
        unid_dia = "dia" if dias_atraso == 1 else "dias"
        if vencido_por_data and vencido_por_sessoes:
            motivo = f"Vencido há {dias_atraso} {unid_dia} · {feitas}/{sessoes_planejadas} sessões concluídas"
            resumo_tabela = f"🔴 Vencido há {dias_atraso}d ({progresso_txt})"
        elif vencido_por_data:
            motivo = f"Vencido há {dias_atraso} {unid_dia}"
            resumo_tabela = f"🔴 Vencido há {dias_atraso}d"
        else:
            motivo = f"{feitas}/{sessoes_planejadas} sessões concluídas"
            resumo_tabela = f"🔴 {progresso_txt} concluídas"
        resumo_sidebar = "Vencido"
    elif a_vencer_por_data or a_vencer_por_sessoes:
        status_key = "a_vencer"
        rotulo = "🟡 Treino a vencer"
        badge_curto = "🟡"
        ordem = 2
        alertar_coach = True

        if dias_restantes == 0:
            parte_data = "Vence hoje"
            parte_data_curta = "Vence hoje"
        elif dias_restantes == 1:
            parte_data = "Vence em 1 dia"
            parte_data_curta = "Vence em 1d"
        else:
            parte_data = f"Vence em {dias_restantes} dias"
            parte_data_curta = f"Vence em {dias_restantes}d"

        if sessoes_restantes == 1:
            parte_sess = "Falta 1 sessão"
            parte_sess_curta = "Falta 1 sess."
        else:
            parte_sess = f"Faltam {sessoes_restantes} sessões"
            parte_sess_curta = f"Faltam {sessoes_restantes} sess."

        if a_vencer_por_data and a_vencer_por_sessoes:
            motivo = f"{parte_data} · {parte_sess}"
        elif a_vencer_por_data:
            motivo = parte_data
        else:
            motivo = parte_sess

        prog_extra = f" ({progresso_txt})" if sessoes_planejadas > 0 else ""
        if a_vencer_por_data:
            resumo_tabela = f"🟡 {parte_data_curta}{prog_extra}"
            resumo_sidebar = parte_data_curta
        else:
            resumo_tabela = f"🟡 {parte_sess_curta}{prog_extra}"
            resumo_sidebar = parte_sess_curta
    else:
        status_key = "em_dia"
        rotulo = "🟢 Em dia"
        badge_curto = "🟢"
        ordem = 3
        alertar_coach = False
        motivo = f"Vence em {dias_restantes} dias"
        data_curta = data_fim.strftime("%d/%m")
        if sessoes_planejadas > 0:
            resumo_tabela = f"🟢 {progresso_txt} · até {data_curta}"
            resumo_sidebar = progresso_txt
        else:
            resumo_tabela = f"🟢 até {data_curta}"
            resumo_sidebar = f"até {data_curta}"

    return {
        "tem_plano": True,
        "status_key": status_key,
        "rotulo": rotulo,
        "badge_curto": badge_curto,
        "cor_hex": _CORES_STATUS[status_key],
        "motivo": motivo,
        "resumo_tabela": resumo_tabela,
        "resumo_sidebar": resumo_sidebar,
        "ordem": ordem,
        "alertar_coach": alertar_coach,
        "titulo_ciclo": titulo_ciclo,
        "data_inicio": data_inicio,
        "data_fim": data_fim,
        "data_inicio_txt": _formatar_data_br(data_inicio),
        "data_fim_txt": _formatar_data_br(data_fim),
        "criado_em": _limpar_texto(row.get("criado_em")),
        "atualizado_em": _limpar_texto(row.get("atualizado_em")),
        "semanas": semanas,
        "frequencia_semanal": frequencia_semanal,
        "sessoes_feitas": feitas,
        "sessoes_planejadas": sessoes_planejadas,
        "sessoes_restantes": sessoes_restantes,
        "dias_restantes": dias_restantes,
        "progresso_pct": progresso_pct,
        "progresso_txt": progresso_txt,
        "descricao_treino": _limpar_texto(row.get("descricao_treino")),
        "restricoes": _limpar_texto(row.get("restricoes")),
        "vencido_por_data": vencido_por_data,
        "vencido_por_sessoes": vencido_por_sessoes,
    }


def _extrair_sessoes_por_email(df_registros) -> dict[str, set[tuple[date, str]]]:
    """Agrupa sessões únicas `(data_dia, treino)` por e-mail em uma única passada."""
    sessoes_por_email: dict[str, set[tuple[date, str]]] = {}
    if df_registros is None:
        return sessoes_por_email

    colunas = _colunas_tabela(df_registros)
    col_email = "email_aluno" if "email_aluno" in colunas else ("email" if "email" in colunas else None)
    col_data_dia = "data_dia" if "data_dia" in colunas else None
    col_data = "data" if "data" in colunas else None
    tem_treino = "treino" in colunas

    if not col_email or (not col_data_dia and not col_data):
        return sessoes_por_email

    # Caminho vetorizado quando for um DataFrame real do pandas
    if hasattr(df_registros, "empty") and not df_registros.empty and hasattr(df_registros, "copy") and col_data and not col_data_dia:
        try:
            emails_s = df_registros[col_email]
            datas_s = parse_data_br(df_registros[col_data])
            if hasattr(datas_s, "dt") and hasattr(emails_s, "tolist"):
                emails_lista = emails_s.tolist()
                datas_lista = datas_s.dt.date.tolist()
                treinos_lista = df_registros["treino"].tolist() if tem_treino else None
                for idx, email_raw in enumerate(emails_lista):
                    email_norm = _normalizar_email(email_raw)
                    if not email_norm:
                        continue
                    data_dia = datas_lista[idx]
                    if _eh_nulo(data_dia) or not isinstance(data_dia, date) or isinstance(data_dia, datetime):
                        continue
                    treino_norm = _limpar_texto(treinos_lista[idx]).lower() if treinos_lista is not None else ""
                    sessoes_por_email.setdefault(email_norm, set()).add((data_dia, treino_norm))
                return sessoes_por_email
        except Exception:
            pass

    for row in _iterar_linhas_tabela(df_registros):
        email_norm = _normalizar_email(row.get(col_email))
        if not email_norm:
            continue
        data_dia = _parse_data_valor(row.get(col_data_dia)) if col_data_dia else None
        if data_dia is None and col_data:
            data_dia = _parse_data_valor(row.get(col_data))
        if data_dia is None:
            continue
        treino_norm = _limpar_texto(row.get("treino")).lower() if tem_treino else ""
        sessoes_por_email.setdefault(email_norm, set()).add((data_dia, treino_norm))

    return sessoes_por_email


def contar_sessoes_no_ciclo(df_registros, email_aluno: str, data_inicio: date | None) -> int:
    """Conta sessões únicas `(data_dia, treino)` do aluno com data `>= data_inicio`."""
    email_norm = _normalizar_email(email_aluno)
    inicio = _parse_data_valor(data_inicio)
    if not email_norm or inicio is None or df_registros is None:
        return 0

    colunas = _colunas_tabela(df_registros)
    col_email = "email_aluno" if "email_aluno" in colunas else ("email" if "email" in colunas else None)
    col_data_dia = "data_dia" if "data_dia" in colunas else None
    col_data = "data" if "data" in colunas else None
    tem_treino = "treino" in colunas
    if not col_email or (not col_data_dia and not col_data):
        return 0

    sessoes_unicas: set[tuple[date, str]] = set()
    for row in _iterar_linhas_tabela(df_registros):
        if _normalizar_email(row.get(col_email)) != email_norm:
            continue
        data_dia = _parse_data_valor(row.get(col_data_dia)) if col_data_dia else None
        if data_dia is None and col_data:
            data_dia = _parse_data_valor(row.get(col_data))
        if data_dia is None or data_dia < inicio:
            continue
        treino_norm = _limpar_texto(row.get("treino")).lower() if tem_treino else ""
        sessoes_unicas.add((data_dia, treino_norm))

    return len(sessoes_unicas)


def obter_plano_aluno(df_planos, email_aluno: str) -> dict | None:
    """Retorna a última linha de planejamento cadastrada para `email_aluno`, ou `None`."""
    email_norm = _normalizar_email(email_aluno)
    if not email_norm or df_planos is None:
        return None
    ultimo = None
    for row in _iterar_linhas_tabela(df_planos):
        em = _normalizar_email(_valor_primeiro_campo(row, ("email_aluno", "email"), ""))
        if em == email_norm:
            ultimo = row
    return ultimo


def chave_ordenacao_ciclo(info_ciclo: dict | None, nome: str = "") -> tuple:
    """Chave de ordenação EVO: vencidos -> a vencer -> em dia -> sem ciclo, por dias e nome."""
    info = info_ciclo or {}
    ordem = int(info.get("ordem", 4))
    dias = info.get("dias_restantes")
    dias_ord = int(dias) if dias is not None else 99999
    return (ordem, dias_ord, _limpar_texto(nome).lower())


def status_ciclos_todos_alunos(
    df_alunos,
    df_planos,
    df_registros,
    referencia: date | None = None,
) -> dict[str, dict]:
    """Calcula o status de ciclo para todos os alunos de `df_alunos` em uma única passada."""
    planos_por_email: dict[str, dict] = {}
    for row in _iterar_linhas_tabela(df_planos):
        em = _normalizar_email(_valor_primeiro_campo(row, ("email_aluno", "email"), ""))
        if em:
            planos_por_email[em] = row

    sessoes_por_email = _extrair_sessoes_por_email(df_registros)
    resultado: dict[str, dict] = {}

    for aluno in _iterar_linhas_tabela(df_alunos):
        email_norm = _normalizar_email(_valor_primeiro_campo(aluno, ("email", "email_aluno"), ""))
        if not email_norm:
            continue
        plano_row = planos_por_email.get(email_norm)
        data_inicio = _parse_data_valor(plano_row.get("data_inicio")) if plano_row else None
        if data_inicio is not None:
            sessoes_aluno = sessoes_por_email.get(email_norm, set())
            sessoes_feitas = sum(1 for data_dia, _ in sessoes_aluno if data_dia >= data_inicio)
        else:
            sessoes_feitas = 0
        resultado[email_norm] = avaliar_status_ciclo(plano_row, sessoes_feitas, referencia=referencia)

    return resultado


def montar_notificacoes_coach(
    df_alunos,
    ciclos_por_email: dict | None,
    checkins_por_email: dict | None,
    pagamentos_por_email: dict | None,
    alertas_checkin_por_email: dict | None = None,
) -> dict:
    """Consolida pendências do Coach com links de WhatsApp prontos para ação em 1 clique."""
    ciclos = ciclos_por_email or {}
    checkins = checkins_por_email or {}
    pagamentos = pagamentos_por_email or {}
    alertas_ci = alertas_checkin_por_email or {}

    treinos_vencidos: list[dict] = []
    treinos_a_vencer: list[dict] = []
    checkins_pendentes: list[dict] = []
    pagamentos_pendentes: list[dict] = []
    alertas_checkin: list[dict] = []

    for aluno in _iterar_linhas_tabela(df_alunos):
        email_norm = _normalizar_email(_valor_primeiro_campo(aluno, ("email", "email_aluno"), ""))
        if not email_norm:
            continue
        nome = _limpar_texto(aluno.get("nome")) or email_norm
        p_nome = _primeiro_nome(nome)
        whatsapp = normalizar_whatsapp(_valor_primeiro_campo(aluno, ("whatsapp", "telefone", "celular"), ""))
        valor_aluno = max(0.0, _para_float(_valor_primeiro_campo(aluno, ("valor", "mensalidade"), 0), 0.0))
        chave_pix = normalizar_chave_pix(_valor_primeiro_campo(aluno, ("chave_pix",), ""))
        venc_cad = _valor_primeiro_campo(
            aluno,
            ("data_vencimento", "vencimento", "vencimento_pagamento", "dia_vencimento", "dia_pagamento"),
            "",
        )

        # 1. Ciclos de treino vencidos / a vencer
        info_ciclo = ciclos.get(email_norm) or {}
        status_ciclo = info_ciclo.get("status_key")
        if status_ciclo in ("vencido", "a_vencer"):
            titulo_ciclo = _limpar_texto(info_ciclo.get("titulo_ciclo")) or "Ciclo de Treino"
            motivo = _limpar_texto(info_ciclo.get("motivo"))
            progresso_txt = _limpar_texto(info_ciclo.get("progresso_txt")) or "0/0"
            data_fim_txt = _limpar_texto(info_ciclo.get("data_fim_txt"))
            dias_rest = info_ciclo.get("dias_restantes")
            if status_ciclo == "vencido":
                msg_treino = (
                    f"Olá {p_nome}! Tudo bem? Vi aqui que o seu ciclo de treino ({titulo_ciclo}) "
                    f"chegou ao fim ({motivo.lower() if motivo else 'renovação pendente'}). "
                    "Já vou montar a atualização da sua ficha — me conta como está se sentindo e se quer algum ajuste! 💪"
                )
            else:
                msg_treino = (
                    f"Olá {p_nome}! Tudo bem? Passando para avisar que o seu ciclo de treino ({titulo_ciclo}) "
                    f"está na reta final ({motivo.lower() if motivo else 'próximo do vencimento'}). "
                    "Me conta como estão os treinos para eu já preparar a renovação da sua próxima fase! 💪"
                )
            item_ciclo = {
                "nome": nome,
                "email": email_norm,
                "titulo_ciclo": titulo_ciclo,
                "motivo": motivo,
                "progresso_txt": progresso_txt,
                "data_fim_txt": data_fim_txt,
                "dias_restantes": dias_rest,
                "whatsapp_link": formatar_link_whatsapp(whatsapp, msg_treino) if whatsapp else "",
            }
            if status_ciclo == "vencido":
                treinos_vencidos.append(item_ciclo)
            else:
                treinos_a_vencer.append(item_ciclo)

        # 2. Check-ins semanais pendentes / atrasados
        info_ci = checkins.get(email_norm) or {}
        rotulo_ci = _limpar_texto(info_ci.get("rotulo_coach") or info_ci.get("rotulo"))
        ci_pendente = (
            bool(info_ci.get("pendente_aviso"))
            or bool(info_ci.get("atrasado"))
            or ("pendente" in rotulo_ci.lower())
            or ("atrasad" in rotulo_ci.lower())
        )
        if ci_pendente:
            msg_ci = (
                f"Fala {p_nome}! Tudo certo? Não esquece de responder o check-in da semana no app "
                "para eu analisar sua evolução e ajustar os treinos 💪"
            )
            checkins_pendentes.append({
                "nome": nome,
                "email": email_norm,
                "rotulo": rotulo_ci or "🟡 Pendente",
                "whatsapp_link": formatar_link_whatsapp(whatsapp, msg_ci) if whatsapp else "",
            })

        # 3. Pagamentos pendentes / em atraso
        info_pag = pagamentos.get(email_norm) or {}
        if info_pag.get("alertar_coach"):
            status_pag = _limpar_texto(info_pag.get("status")) or "Pagamento pendente"
            valor_pag = max(0.0, _para_float(info_pag.get("valor"), valor_aluno))
            if valor_pag <= 0:
                valor_pag = valor_aluno
            valor_txt = f"R$ {_formatar_numero_br(valor_pag, 2)}" if valor_pag > 0 else "-"
            venc_obj = info_pag.get("vencimento")
            if not _eh_nulo(venc_obj) and isinstance(venc_obj, date):
                venc_txt = venc_obj.strftime("%d/%m/%Y")
                venc_msg = f" (vencimento {venc_txt})"
            elif _limpar_texto(venc_cad):
                venc_txt = _limpar_texto(venc_cad)
                venc_msg = f" (vencimento dia {venc_txt})" if venc_txt.isdigit() else f" (vencimento {venc_txt})"
            else:
                venc_txt = "-"
                venc_msg = ""

            val_msg = f" no valor de {valor_txt}" if valor_pag > 0 else ""
            pix_pag = normalizar_chave_pix(info_pag.get("chave_pix")) or chave_pix
            pix_msg = f" Chave PIX: {pix_pag}." if pix_pag else ""
            msg_pag = (
                f"Olá {p_nome}, tudo bem? Passando para lembrar da mensalidade da consultoria"
                f"{val_msg}{venc_msg}.{pix_msg}"
            )
            pagamentos_pendentes.append({
                "nome": nome,
                "email": email_norm,
                "status": status_pag,
                "valor": valor_pag,
                "valor_txt": valor_txt,
                "vencimento_txt": venc_txt,
                "chave_pix": pix_pag,
                "dias": info_pag.get("dias"),
                "whatsapp_link": formatar_link_whatsapp(whatsapp, msg_pag) if whatsapp else "",
            })

        # 4. Alertas clínicos/feedback do último check-in (opcional)
        info_alerta = alertas_ci.get(email_norm) or {}
        nivel_alerta = _para_inteiro(info_alerta.get("nivel"), 0)
        if nivel_alerta >= 1:
            rotulo_al = _limpar_texto(info_alerta.get("rotulo")) or "🟡 Atenção"
            detalhe_al = _limpar_texto(info_alerta.get("detalhe"))
            msg_alerta = (
                f"Olá {p_nome}! Vi seu último check-in no app e queria saber como você está "
                "para ajustarmos o que precisar no treino 💪"
            )
            alertas_checkin.append({
                "nome": nome,
                "email": email_norm,
                "nivel": nivel_alerta,
                "rotulo": rotulo_al,
                "detalhe": detalhe_al,
                "whatsapp_link": formatar_link_whatsapp(whatsapp, msg_alerta) if whatsapp else "",
            })

    treinos_vencidos.sort(
        key=lambda x: (x["dias_restantes"] if x["dias_restantes"] is not None else 99999, x["nome"].lower())
    )
    treinos_a_vencer.sort(
        key=lambda x: (x["dias_restantes"] if x["dias_restantes"] is not None else 99999, x["nome"].lower())
    )
    checkins_pendentes.sort(key=lambda x: x["nome"].lower())
    pagamentos_pendentes.sort(
        key=lambda x: (x["dias"] if x["dias"] is not None else 99999, x["nome"].lower())
    )
    alertas_checkin.sort(key=lambda x: (-x["nivel"], x["nome"].lower()))

    total_pendencias = (
        len(treinos_vencidos)
        + len(treinos_a_vencer)
        + len(checkins_pendentes)
        + len(pagamentos_pendentes)
        + len(alertas_checkin)
    )

    return {
        "treinos_vencidos": treinos_vencidos,
        "treinos_a_vencer": treinos_a_vencer,
        "checkins_pendentes": checkins_pendentes,
        "pagamentos_pendentes": pagamentos_pendentes,
        "alertas_checkin": alertas_checkin,
        "total_pendencias": total_pendencias,
    }


# ---------------------------------------------------------------------------
# Componentes Streamlit (Visual JV Performance escuro/dourado + layout EVO)
# ---------------------------------------------------------------------------

def _limpar_estado_formulario_plano(slug: str, modo: str) -> None:
    prefixo = f"pln_{slug}_{modo}_"
    for chave in list(st.session_state.keys()):
        if str(chave).startswith(prefixo):
            st.session_state.pop(chave, None)


def render_cartao_planejamento_coach(
    email_vinculado: str,
    nome_sel: str,
    df_planos,
    df_registros,
    conn,
    ler_sem_cache,
    limpar_cache,
    freq_sugerida: int = 0,
) -> dict:
    """Renderiza o cartão EVO de planejamento de ciclo + formulário inline de edição/renovação."""
    email_norm = _normalizar_email(email_vinculado)
    slug = _slug_chave(email_norm)

    msg_salvo = st.session_state.pop(f"plano_salvo_msg_{slug}", None)
    if msg_salvo:
        st.success(msg_salvo)
        st.toast("Planejamento salvo!", icon="✅")

    plano_row = obter_plano_aluno(df_planos, email_norm)
    data_inicio_atual = _parse_data_valor(plano_row.get("data_inicio")) if plano_row else None
    sessoes_feitas = contar_sessoes_no_ciclo(df_registros, email_norm, data_inicio_atual)
    info = avaliar_status_ciclo(plano_row, sessoes_feitas)

    modo_key = f"plano_modo_{slug}"
    modo_atual = st.session_state.get(modo_key)

    if info["tem_plano"]:
        cor = info["cor_hex"]
        titulo_esc = html.escape(info["titulo_ciclo"])
        criado_txt = info["criado_em"] or info["data_inicio_txt"]
        criado_esc = html.escape(criado_txt)
        data_fim_esc = html.escape(info["data_fim_txt"])
        data_ini_esc = html.escape(info["data_inicio_txt"])
        progresso_esc = html.escape(info["progresso_txt"])
        motivo_esc = html.escape(info["motivo"])
        rotulo_esc = html.escape(info["rotulo"])
        pct = info["progresso_pct"]

        sem_lbl = "semana" if info["semanas"] == 1 else "semanas"
        sess_lbl = "sessão" if info["sessoes_planejadas"] == 1 else "sessões"
        badges_html = []
        if info["frequencia_semanal"] > 0:
            badges_html.append(f"{info['frequencia_semanal']}x por semana")
        if info["semanas"] > 0:
            badges_html.append(f"{info['semanas']} {sem_lbl}")
        if info["sessoes_planejadas"] > 0:
            badges_html.append(f"{info['sessoes_planejadas']} {sess_lbl}")
        if data_ini_esc:
            badges_html.append(f"Início {data_ini_esc}")

        badges_spans = "".join(
            "<span style='display:inline-block;background:rgba(255,255,255,0.04);"
            "border:1px solid rgba(255,255,255,0.08);border-radius:999px;padding:3px 10px;"
            "font-family:Inter,sans-serif;font-size:11px;color:#CFCFCF;margin:0 6px 6px 0;'>"
            f"{html.escape(b)}</span>"
            for b in badges_html
        )

        desc_html = (
            _texto_html_com_quebras(info["descricao_treino"])
            if info["descricao_treino"]
            else "<span style='color:#6E6E6E;font-style:italic;'>Sem descrição do treino cadastrada.</span>"
        )
        rest_tem = bool(info["restricoes"])
        rest_html = (
            _texto_html_com_quebras(info["restricoes"])
            if rest_tem
            else "<span style='color:#6E6E6E;font-style:italic;'>Nenhuma restrição ou dor crônica registrada.</span>"
        )
        rest_border = "rgba(249,192,61,0.45)" if rest_tem else "rgba(255,255,255,0.08)"
        rest_bg = "rgba(249,192,61,0.06)" if rest_tem else "rgba(255,255,255,0.02)"

        card_html = (
            "<div style='background:linear-gradient(145deg,#151515,#121111);"
            "border:1px solid rgba(249,192,61,0.22);border-radius:16px;padding:18px 20px;margin-bottom:12px;'>"
            "<div style='display:flex;flex-wrap:wrap;justify-content:space-between;align-items:flex-start;gap:12px;'>"
            "<div>"
            f"<div style='font-family:Space Grotesk,sans-serif;font-size:18px;font-weight:700;color:#F5F5F5;line-height:1.2;'>📋 {titulo_esc}</div>"
            f"<div style='font-family:Inter,sans-serif;font-size:11px;color:#8E8E8E;margin-top:4px;'>Criado em {criado_esc} · {rotulo_esc} ({motivo_esc})</div>"
            "</div>"
            "<div style='display:flex;flex-wrap:wrap;gap:8px;align-items:center;'>"
            f"<span style='background:{cor}22;color:{cor};border:1px solid {cor}66;border-radius:999px;"
            "padding:4px 11px;font-family:Inter,sans-serif;font-size:11px;font-weight:700;'>"
            f"Vencimento {data_fim_esc}</span>"
            "<span style='background:rgba(249,192,61,0.12);color:#F9C03D;border:1px solid rgba(249,192,61,0.35);"
            "border-radius:999px;padding:4px 11px;font-family:Space Grotesk,sans-serif;font-size:12px;font-weight:700;'>"
            f"Progresso {progresso_esc}</span>"
            "</div>"
            "</div>"
            "<div style='margin-top:12px;margin-bottom:12px;'>"
            "<div style='width:100%;height:6px;background:rgba(255,255,255,0.07);border-radius:999px;overflow:hidden;'>"
            f"<div style='width:{pct:.1f}%;height:100%;background:{cor};border-radius:999px;'></div>"
            "</div>"
            "</div>"
            f"<div style='margin-bottom:10px;'>{badges_spans}</div>"
            "<div style='display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:10px;margin-top:6px;'>"
            "<div style='background:rgba(255,255,255,0.02);border:1px solid rgba(255,255,255,0.06);"
            "border-radius:10px;padding:10px 12px;'>"
            "<div style='font-family:Inter,sans-serif;font-size:10px;font-weight:700;letter-spacing:1.4px;"
            "text-transform:uppercase;color:#F9C03D;margin-bottom:5px;'>Descrição do treino</div>"
            f"<div style='font-family:Inter,sans-serif;font-size:13px;color:#DCDCDC;line-height:1.5;'>{desc_html}</div>"
            "</div>"
            f"<div style='background:{rest_bg};border:1px solid {rest_border};"
            "border-radius:10px;padding:10px 12px;'>"
            "<div style='font-family:Inter,sans-serif;font-size:10px;font-weight:700;letter-spacing:1.4px;"
            "text-transform:uppercase;color:#F9C03D;margin-bottom:5px;'>Restrições e dores crônicas</div>"
            f"<div style='font-family:Inter,sans-serif;font-size:13px;color:#DCDCDC;line-height:1.5;'>{rest_html}</div>"
            "</div>"
            "</div>"
            "</div>"
        )
        st.markdown(card_html, unsafe_allow_html=True)

        col_ed, col_ren = st.columns(2)
        with col_ed:
            lbl_ed = "✖️ Fechar edição" if modo_atual == "editar" else "✏️ Editar planejamento"
            if st.button(lbl_ed, key=f"btn_editar_plano_{slug}", use_container_width=True):
                if modo_atual == "editar":
                    _limpar_estado_formulario_plano(slug, "editar")
                    st.session_state.pop(modo_key, None)
                else:
                    _limpar_estado_formulario_plano(slug, "editar")
                    st.session_state[modo_key] = "editar"
                st.rerun()
        with col_ren:
            lbl_ren = "✖️ Fechar renovação" if modo_atual == "renovar" else "🔄 Renovar ciclo"
            if st.button(lbl_ren, key=f"btn_renovar_plano_{slug}", use_container_width=True):
                if modo_atual == "renovar":
                    _limpar_estado_formulario_plano(slug, "renovar")
                    st.session_state.pop(modo_key, None)
                else:
                    _limpar_estado_formulario_plano(slug, "renovar")
                    st.session_state[modo_key] = "renovar"
                st.rerun()
    else:
        nome_esc = html.escape(_limpar_texto(nome_sel) or email_norm)
        vazio_html = (
            "<div style='background:#151515;border:1px dashed rgba(249,192,61,0.35);"
            "border-radius:14px;padding:16px 18px;margin-bottom:10px;'>"
            "<div style='font-family:Space Grotesk,sans-serif;font-size:15px;font-weight:700;color:#F5F5F5;'>"
            "📋 Planejamento de ciclo</div>"
            f"<div style='font-family:Inter,sans-serif;font-size:13px;color:#9A9A9A;margin-top:4px;'>"
            f"Nenhum ciclo ativo para <strong>{nome_esc}</strong>. Crie um planejamento para acompanhar "
            "vencimento por data, sessões concluídas, descrição e restrições.</div>"
            "</div>"
        )
        st.markdown(vazio_html, unsafe_allow_html=True)
        lbl_criar = "✖️ Fechar formulário" if modo_atual == "editar" else "➕ Criar planejamento"
        if st.button(lbl_criar, key=f"btn_criar_plano_{slug}", use_container_width=True):
            if modo_atual == "editar":
                _limpar_estado_formulario_plano(slug, "editar")
                st.session_state.pop(modo_key, None)
            else:
                _limpar_estado_formulario_plano(slug, "editar")
                st.session_state[modo_key] = "editar"
            st.rerun()

    # Formulário inline de criação / edição / renovação
    if modo_atual in ("editar", "renovar"):
        hoje = agora_brasilia().date()
        freq_sug = _para_inteiro(freq_sugerida, 0)
        freq_padrao = max(1, min(7, freq_sug)) if freq_sug > 0 else 4

        if modo_atual == "renovar" and info["tem_plano"]:
            titulo_def = info["titulo_ciclo"]
            freq_def = max(1, min(7, info["frequencia_semanal"] or freq_padrao))
            sem_def = max(1, min(52, info["semanas"] or 4))
            ini_def = hoje
            fim_def = calcular_data_fim(ini_def, sem_def)
            sess_def = max(0, min(365, freq_def * sem_def))
            desc_def = info["descricao_treino"]
            rest_def = info["restricoes"]
        elif info["tem_plano"]:
            titulo_def = info["titulo_ciclo"]
            freq_def = max(1, min(7, info["frequencia_semanal"] or freq_padrao))
            sem_def = max(1, min(52, info["semanas"] or 4))
            ini_def = info["data_inicio"] or hoje
            fim_def = info["data_fim"] or calcular_data_fim(ini_def, sem_def)
            sess_base = info["sessoes_planejadas"] if info["sessoes_planejadas"] >= 0 else freq_def * sem_def
            sess_def = max(0, min(365, sess_base))
            desc_def = info["descricao_treino"]
            rest_def = info["restricoes"]
        else:
            titulo_def = ""
            freq_def = freq_padrao
            sem_def = 4
            ini_def = hoje
            fim_def = calcular_data_fim(ini_def, sem_def)
            sess_def = max(0, min(365, freq_def * sem_def))
            desc_def = ""
            rest_def = ""

        prefixo = f"pln_{slug}_{modo_atual}_"
        k_titulo = f"{prefixo}titulo"
        k_freq = f"{prefixo}freq"
        k_sem = f"{prefixo}sem"
        k_ini = f"{prefixo}ini"
        k_fim = f"{prefixo}fim"
        k_sess = f"{prefixo}sess"
        k_desc = f"{prefixo}desc"
        k_rest = f"{prefixo}rest"
        k_ref = f"{prefixo}auto_ref"

        with st.container(border=True):
            if modo_atual == "renovar":
                st.markdown("#### 🔄 Renovar ciclo de treino")
                st.caption(
                    "Início definido para hoje mantendo descrição, restrições, frequência e duração. "
                    "Ajuste o que precisar antes de salvar."
                )
            elif info["tem_plano"]:
                st.markdown("#### ✏️ Editar planejamento do ciclo")
            else:
                st.markdown("#### ➕ Novo planejamento de ciclo")

            titulo_in = st.text_input(
                "Título do ciclo",
                value=titulo_def,
                placeholder="Ex.: Hipertrofia Fase 1, Fullbody, Adaptação",
                key=k_titulo,
            )

            c1, c2, c3 = st.columns(3)
            with c1:
                freq_in = st.number_input(
                    "Frequência semanal",
                    min_value=1,
                    max_value=7,
                    value=int(freq_def),
                    step=1,
                    key=k_freq,
                )
            with c2:
                sem_in = st.number_input(
                    "Duração (semanas)",
                    min_value=1,
                    max_value=52,
                    value=int(sem_def),
                    step=1,
                    key=k_sem,
                )
            with c3:
                ini_in = st.date_input(
                    "Data de início",
                    value=ini_def,
                    format="DD/MM/YYYY",
                    key=k_ini,
                )

            ref_atual = (int(freq_in), int(sem_in), ini_in)
            ref_anterior = st.session_state.get(k_ref)
            if ref_anterior is None:
                st.session_state[k_ref] = ref_atual
                if k_fim not in st.session_state:
                    st.session_state[k_fim] = fim_def
                if k_sess not in st.session_state:
                    st.session_state[k_sess] = int(sess_def)
            elif ref_anterior != ref_atual:
                st.session_state[k_ref] = ref_atual
                st.session_state[k_fim] = calcular_data_fim(ini_in, int(sem_in))
                st.session_state[k_sess] = int(freq_in) * int(sem_in)

            c4, c5 = st.columns(2)
            with c4:
                fim_in = st.date_input(
                    "Data de vencimento (automática, editável)",
                    format="DD/MM/YYYY",
                    key=k_fim,
                )
            with c5:
                sess_in = st.number_input(
                    "Sessões planejadas (automático, editável)",
                    min_value=0,
                    max_value=365,
                    step=1,
                    key=k_sess,
                )

            desc_in = st.text_area(
                "Descrição do treino",
                value=desc_def,
                placeholder="Ex.: Divisão ABC foco em hipertrofia de membros inferiores e progressão de carga.",
                height=90,
                key=k_desc,
            )
            rest_in = st.text_area(
                "Restrições e dores crônicas",
                value=rest_def,
                placeholder="Ex.: Evitar agachamento livre pesado por desconforto lombar; atenção ao ombro direito.",
                height=80,
                key=k_rest,
            )

            col_salvar, col_cancel = st.columns(2)
            with col_salvar:
                salvar_click = st.button(
                    "💾 Salvar planejamento",
                    key=f"{prefixo}btn_salvar",
                    type="primary",
                    use_container_width=True,
                )
            with col_cancel:
                cancelar_click = st.button(
                    "Cancelar",
                    key=f"{prefixo}btn_cancelar",
                    use_container_width=True,
                )

            if cancelar_click:
                _limpar_estado_formulario_plano(slug, modo_atual)
                st.session_state.pop(modo_key, None)
                st.rerun()

            if salvar_click:
                if fim_in < ini_in:
                    st.warning("A data de vencimento precisa ser igual ou posterior à data de início.")
                else:
                    try:
                        payload = {
                            "titulo_ciclo": _limpar_texto(titulo_in) or "Ciclo de Treino",
                            "data_inicio": ini_in,
                            "data_fim": fim_in,
                            "semanas": int(sem_in),
                            "frequencia_semanal": int(freq_in),
                            "sessoes_planejadas": int(sess_in),
                            "descricao_treino": desc_in,
                            "restricoes": rest_in,
                            "criado_em": agora_brasilia().strftime("%d/%m/%Y") if modo_atual == "renovar" else info.get("criado_em", ""),
                        }
                        salvar_planejamento_aluno(
                            email_norm,
                            payload,
                            conn,
                            ler_sem_cache,
                            limpar_cache,
                        )
                        _limpar_estado_formulario_plano(slug, modo_atual)
                        st.session_state.pop(modo_key, None)
                        acao_txt = "renovado" if modo_atual == "renovar" else "salvo"
                        st.session_state[f"plano_salvo_msg_{slug}"] = (
                            f"Planejamento '{payload['titulo_ciclo']}' {acao_txt} para {nome_sel}."
                        )
                        st.rerun()
                    except Exception as exc:
                        if erro_quota_google(exc):
                            st.warning("O Google Sheets está temporariamente ocupado. Aguarde um minuto e tente novamente.")
                        else:
                            st.error(f"Não foi possível salvar o planejamento: {exc}")

    return info


def _render_item_notificacao_wpp(
    titulo_md: str,
    detalhe_txt: str,
    whatsapp_link: str,
    on_abrir_aluno=None,
    nome_aluno: str = "",
    aba_destino: str = "resumo",
    key_btn: str = "",
) -> None:
    if on_abrir_aluno is not None and nome_aluno:
        col_info, col_abrir, col_btn = st.columns([2.8, 0.9, 1.1])
        with col_info:
            st.markdown(titulo_md)
            if detalhe_txt:
                st.caption(detalhe_txt)
        with col_abrir:
            if st.button("👤 Abrir", key=key_btn or f"abrir_al_{aba_destino}_{nome_aluno}", use_container_width=True):
                on_abrir_aluno(nome_aluno, aba_destino)
        with col_btn:
            if whatsapp_link:
                st.link_button("💬 WhatsApp", whatsapp_link, use_container_width=True)
            else:
                st.caption("Sem WhatsApp")
        return

    col_info, col_btn = st.columns([3.3, 1.1])
    with col_info:
        st.markdown(titulo_md)
        if detalhe_txt:
            st.caption(detalhe_txt)
    with col_btn:
        if whatsapp_link:
            st.link_button("💬 WhatsApp", whatsapp_link, use_container_width=True)
        else:
            st.caption("Sem WhatsApp")


def render_central_avisos_coach(notificacoes: dict, on_abrir_aluno=None) -> None:
    """Painel enxuto de pendências para o topo da Visão Geral do Coach."""
    dados = notificacoes or {}
    vencidos = dados.get("treinos_vencidos") or []
    a_vencer = dados.get("treinos_a_vencer") or []
    checkins = dados.get("checkins_pendentes") or []
    pagamentos = dados.get("pagamentos_pendentes") or []
    alertas_ci = dados.get("alertas_checkin") or []
    total = int(
        dados.get(
            "total_pendencias",
            len(vencidos) + len(a_vencer) + len(checkins) + len(pagamentos) + len(alertas_ci),
        )
    )

    if total <= 0:
        st.success("✅ Tudo em dia! Nenhum treino vencido, check-in pendente ou pagamento em aberto.")
        return

    alerta_box_html = ""
    if alertas_ci:
        alerta_box_html = (
            "<div style='background:rgba(249,192,61,0.08);border:1px solid rgba(249,192,61,0.28);border-radius:10px;padding:8px 10px;'>"
            "<div style='font-family:Inter,sans-serif;font-size:10px;color:#B8B8B8;'>⚠️ Alertas check-in</div>"
            f"<div style='font-family:Space Grotesk,sans-serif;font-size:20px;font-weight:700;color:#F9C03D;'>{len(alertas_ci)}</div></div>"
        )

    plural_pend = "pendência" if total == 1 else "pendências"
    faixa_html = (
        "<div style='background:linear-gradient(135deg,#151515,#121111);"
        "border:1px solid rgba(249,192,61,0.28);border-radius:14px;padding:14px 16px;margin-bottom:10px;'>"
        "<div style='display:flex;justify-content:space-between;align-items:center;margin-bottom:10px;'>"
        "<div style='font-family:Space Grotesk,sans-serif;font-size:15px;font-weight:700;color:#F5F5F5;'>"
        "🔔 Central de Avisos</div>"
        "<span style='background:rgba(249,192,61,0.14);color:#F9C03D;border:1px solid rgba(249,192,61,0.35);"
        "border-radius:999px;padding:2px 10px;font-family:Inter,sans-serif;font-size:11px;font-weight:700;'>"
        f"{total} {plural_pend}</span>"
        "</div>"
        "<div style='display:grid;grid-template-columns:repeat(auto-fit,minmax(130px,1fr));gap:8px;'>"
        f"<div style='background:rgba(255,82,82,0.08);border:1px solid rgba(255,82,82,0.25);border-radius:10px;padding:8px 10px;'>"
        f"<div style='font-family:Inter,sans-serif;font-size:10px;color:#B8B8B8;'>🔴 Treinos vencidos</div>"
        f"<div style='font-family:Space Grotesk,sans-serif;font-size:20px;font-weight:700;color:#FF5252;'>{len(vencidos)}</div></div>"
        f"<div style='background:rgba(249,192,61,0.08);border:1px solid rgba(249,192,61,0.25);border-radius:10px;padding:8px 10px;'>"
        f"<div style='font-family:Inter,sans-serif;font-size:10px;color:#B8B8B8;'>🟡 A vencer</div>"
        f"<div style='font-family:Space Grotesk,sans-serif;font-size:20px;font-weight:700;color:#F9C03D;'>{len(a_vencer)}</div></div>"
        f"<div style='background:rgba(255,255,255,0.03);border:1px solid rgba(255,255,255,0.08);border-radius:10px;padding:8px 10px;'>"
        f"<div style='font-family:Inter,sans-serif;font-size:10px;color:#B8B8B8;'>📝 Check-in pendente</div>"
        f"<div style='font-family:Space Grotesk,sans-serif;font-size:20px;font-weight:700;color:#F5F5F5;'>{len(checkins)}</div></div>"
        f"<div style='background:rgba(255,255,255,0.03);border:1px solid rgba(255,255,255,0.08);border-radius:10px;padding:8px 10px;'>"
        f"<div style='font-family:Inter,sans-serif;font-size:10px;color:#B8B8B8;'>💳 Pagamentos</div>"
        f"<div style='font-family:Space Grotesk,sans-serif;font-size:20px;font-weight:700;color:#F5F5F5;'>{len(pagamentos)}</div></div>"
        f"{alerta_box_html}"
        "</div></div>"
    )
    st.markdown(faixa_html, unsafe_allow_html=True)

    if vencidos:
        with st.expander(f"🔴 Treinos vencidos ({len(vencidos)})", expanded=(len(vencidos) <= 3)):
            for idx_item, item in enumerate(vencidos):
                detalhe = f"{item['titulo_ciclo']} · {item['motivo']} · Progresso {item['progresso_txt']}"
                if item.get("data_fim_txt"):
                    detalhe += f" · Fim {item['data_fim_txt']}"
                _render_item_notificacao_wpp(
                    f"**{item['nome']}**",
                    detalhe,
                    item.get("whatsapp_link", ""),
                    on_abrir_aluno=on_abrir_aluno,
                    nome_aluno=item.get("nome", ""),
                    aba_destino="treino",
                    key_btn=f"aviso_abrir_venc_{idx_item}_{item.get('email', '')}",
                )

    if a_vencer:
        with st.expander(f"🟡 Treinos a vencer ({len(a_vencer)})", expanded=False):
            for idx_item, item in enumerate(a_vencer):
                detalhe = f"{item['titulo_ciclo']} · {item['motivo']} · Progresso {item['progresso_txt']}"
                if item.get("data_fim_txt"):
                    detalhe += f" · Fim {item['data_fim_txt']}"
                _render_item_notificacao_wpp(
                    f"**{item['nome']}**",
                    detalhe,
                    item.get("whatsapp_link", ""),
                    on_abrir_aluno=on_abrir_aluno,
                    nome_aluno=item.get("nome", ""),
                    aba_destino="treino",
                    key_btn=f"aviso_abrir_avenc_{idx_item}_{item.get('email', '')}",
                )

    if checkins:
        with st.expander(f"📝 Check-in pendente ({len(checkins)})", expanded=False):
            for idx_item, item in enumerate(checkins):
                _render_item_notificacao_wpp(
                    f"**{item['nome']}**",
                    item.get("rotulo", "🟡 Pendente"),
                    item.get("whatsapp_link", ""),
                    on_abrir_aluno=on_abrir_aluno,
                    nome_aluno=item.get("nome", ""),
                    aba_destino="checkins",
                    key_btn=f"aviso_abrir_ci_{idx_item}_{item.get('email', '')}",
                )

    if pagamentos:
        with st.expander(f"💳 Pagamentos pendentes ({len(pagamentos)})", expanded=False):
            for idx_item, item in enumerate(pagamentos):
                partes = [item.get("status", "")]
                if item.get("valor_txt") and item["valor_txt"] != "-":
                    partes.append(item["valor_txt"])
                if item.get("vencimento_txt") and item["vencimento_txt"] != "-":
                    partes.append(f"Venc. {item['vencimento_txt']}")
                detalhe = " · ".join(p for p in partes if p)
                _render_item_notificacao_wpp(
                    f"**{item['nome']}**",
                    detalhe,
                    item.get("whatsapp_link", ""),
                    on_abrir_aluno=on_abrir_aluno,
                    nome_aluno=item.get("nome", ""),
                    aba_destino="cadastro",
                    key_btn=f"aviso_abrir_pag_{idx_item}_{item.get('email', '')}",
                )

    if alertas_ci:
        with st.expander(f"⚠️ Alertas do último check-in ({len(alertas_ci)})", expanded=False):
            for idx_item, item in enumerate(alertas_ci):
                detalhe = item.get("rotulo", "")
                if item.get("detalhe"):
                    detalhe = f"{detalhe} — {item['detalhe']}" if detalhe else item["detalhe"]
                _render_item_notificacao_wpp(
                    f"**{item['nome']}**",
                    detalhe,
                    item.get("whatsapp_link", ""),
                    on_abrir_aluno=on_abrir_aluno,
                    nome_aluno=item.get("nome", ""),
                    aba_destino="checkins",
                    key_btn=f"aviso_abrir_alerta_{idx_item}_{item.get('email', '')}",
                )


def render_resumo_ciclo_aluno(info_ciclo: dict) -> None:
    """Faixa discreta de progresso do ciclo na aba Treino do Aluno (nunca bloqueia o treino)."""
    if not info_ciclo or not info_ciclo.get("tem_plano"):
        return

    titulo_esc = html.escape(_limpar_texto(info_ciclo.get("titulo_ciclo")) or "Ciclo de Treino")
    progresso_esc = html.escape(_limpar_texto(info_ciclo.get("progresso_txt")) or "0/0")
    data_fim_esc = html.escape(_limpar_texto(info_ciclo.get("data_fim_txt")))
    pct = min(100.0, max(0.0, _para_float(info_ciclo.get("progresso_pct"), 0.0)))
    status_key = _limpar_texto(info_ciclo.get("status_key"))
    cor_barra = "#FF8A65" if status_key == "vencido" else "#F9C03D"
    ate_txt = f" · até {data_fim_esc}" if data_fim_esc else ""
    aviso_vencido = ""
    if status_key == "vencido":
        aviso_vencido = (
            "<div style='font-family:Inter,sans-serif;font-size:11.5px;color:#E8C266;margin-top:8px;line-height:1.45;'>"
            "Seu ciclo de treino chegou ao fim! Seu coach já foi avisado para atualizar sua ficha — "
            "enquanto isso, continue treinando normalmente.</div>"
        )

    sem_meta_sessoes = progresso_esc.endswith("/0")
    if sem_meta_sessoes:
        feitas_num = max(0, _para_inteiro(info_ciclo.get("sessoes_feitas"), 0))
        texto_progresso = f"<strong>{feitas_num}</strong> sessões registradas{ate_txt}"
        barra_html = ""
        pct_html = ""
    else:
        texto_progresso = f"Progresso <strong>{progresso_esc}</strong> sessões{ate_txt}"
        barra_html = (
            "<div style='width:100%;height:4px;background:rgba(255,255,255,0.08);border-radius:999px;overflow:hidden;margin-top:8px;'>"
            f"<div style='width:{pct:.1f}%;height:100%;background:{cor_barra};border-radius:999px;'></div>"
            "</div>"
        )
        pct_html = f"<div style='font-family:Space Grotesk,sans-serif;font-size:11px;color:#A8A8A8;font-weight:700;'>{pct:.0f}%</div>"

    faixa_html = (
        "<div style='background:linear-gradient(135deg,#151515,#121111);"
        "border:1px solid rgba(249,192,61,0.22);border-radius:12px;padding:11px 14px;margin-bottom:14px;'>"
        "<div style='display:flex;flex-wrap:wrap;justify-content:space-between;align-items:center;gap:6px;'>"
        f"<div style='font-family:Inter,sans-serif;font-size:12.5px;color:#EAEAEA;font-weight:600;'>"
        f"📋 Ciclo: <span style='color:#F9C03D;font-family:Space Grotesk,sans-serif;'>{titulo_esc}</span>"
        f" · {texto_progresso}</div>"
        f"{pct_html}"
        "</div>"
        f"{barra_html}"
        f"{aviso_vencido}"
        "</div>"
    )
    st.markdown(faixa_html, unsafe_allow_html=True)
