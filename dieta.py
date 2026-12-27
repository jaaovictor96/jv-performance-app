"""Módulo de prescrição de dieta (Coach), escolha de opções (Aluno) e base TACO."""

from __future__ import annotations

import html
import re

import pandas as pd
import streamlit as st

from dieta_padroes import (
    ESTRUTURAS_REFEICOES,
    FAIXAS_CALORICAS_PADRAO,
    escalar_dieta_para_kcal,
    gerar_dieta_padrao,
    resumo_padrao,
)
from montador import dataframe_com_colunas, ler_aba_opcional
from taco_base import (
    GRUPOS_ALIMENTOS,
    calcular_gramas_equivalentes,
    calcular_macros_alimento,
    carregar_tabela_alimentos,
    formatar_quantidade_alimento,
    passo_unidade_alimento,
    pluralizar_unidade,
    tem_unidade_caseira,
)
from utilitarios import _formatar_numero_br, agora_brasilia, erro_quota_google

ABA_DIETA_PLANOS = "dieta_planos"
ABA_ALIMENTOS_EXTRAS = "alimentos_personalizados"
ABA_DIETA_MODELOS = "dieta_modelos"

COLUNAS_DIETA_PLANOS = [
    "email_aluno", "refeicao_ordem", "refeicao_nome", "horario", "opcao_nome",
    "alimento", "gramas", "grupo", "kcal", "prot", "carb", "gord",
    "observacoes", "atualizado_em",
]
COLUNAS_ALIMENTOS_EXTRAS = [
    "alimento", "grupo", "kcal_100g", "prot_100g", "carb_100g", "gord_100g",
    "unidade_nome", "gramas_unidade", "passo_unidade", "criado_em",
]
COLUNAS_DIETA_MODELOS = [
    "modelo_nome", "refeicao_ordem", "refeicao_nome", "horario", "opcao_nome",
    "alimento", "gramas", "grupo", "kcal", "prot", "carb", "gord",
    "observacoes", "criado_em",
]
COLUNAS_REFEICAO_EDITOR = [
    "alimento", "medida", "gramas", "grupo", "kcal", "prot", "carb", "gord", "observacoes",
]
REFEICOES_SUGERIDAS = [
    "Café da Manhã",
    "Lanche da Manhã",
    "Almoço",
    "Lanche da Tarde",
    "Pré-Treino",
    "Pós-Treino",
    "Jantar",
    "Ceia",
]


def _garantir_aba_dieta(worksheet, colunas, conn, ler_sem_cache, limpar_cache):
    try:
        return dataframe_com_colunas(ler_sem_cache(worksheet), colunas)
    except Exception as exc:
        if erro_quota_google(exc):
            raise
        conn.create(worksheet=worksheet, data=pd.DataFrame(columns=colunas))
        limpar_cache()
        return pd.DataFrame(columns=colunas)


def _limpar_texto(valor) -> str:
    if valor is None or pd.isna(valor):
        return ""
    texto = str(valor).strip()
    return "" if texto.lower() in ("nan", "none", "<na>") else texto


def _chave_opcao_ordem(nome_opcao: str) -> tuple:
    match = re.search(r"(\d+)", str(nome_opcao or ""))
    numero = int(match.group(1)) if match else 9999
    return (numero, str(nome_opcao or "").lower())


def _opcoes_ordenadas(opcoes) -> list[str]:
    unicas = sorted({_limpar_texto(o) or "Opção 1" for o in opcoes}, key=_chave_opcao_ordem)
    return unicas


def normalizar_dieta_df(df: pd.DataFrame | None) -> pd.DataFrame:
    """Normaliza colunas e tipos de uma tabela de plano alimentar."""
    base = dataframe_com_colunas(df, COLUNAS_DIETA_PLANOS)[COLUNAS_DIETA_PLANOS].copy()
    if base.empty:
        return base

    for col in ("email_aluno", "refeicao_nome", "horario", "opcao_nome", "alimento", "grupo", "observacoes", "atualizado_em"):
        base[col] = base[col].apply(_limpar_texto)

    base["email_aluno"] = base["email_aluno"].str.lower()
    base.loc[base["opcao_nome"] == "", "opcao_nome"] = "Opção 1"
    base["refeicao_ordem"] = pd.to_numeric(base["refeicao_ordem"], errors="coerce").fillna(1).astype(int).clip(lower=1)
    for col in ("gramas", "kcal", "prot", "carb", "gord"):
        base[col] = pd.to_numeric(base[col], errors="coerce").fillna(0.0).clip(lower=0.0)
    base = base[base["alimento"] != ""].copy()
    return base.sort_values(
        ["email_aluno", "refeicao_ordem", "refeicao_nome", "opcao_nome"],
        kind="stable",
    ).reset_index(drop=True)


def _indice_alimentos(df_taco: pd.DataFrame) -> dict[str, dict]:
    indice = {}
    if df_taco is None or df_taco.empty:
        return indice
    for _, row in df_taco.iterrows():
        nome = _limpar_texto(row.get("alimento", "")).lower()
        if nome:
            indice[nome] = row.to_dict()
    return indice


def recalcular_macros_df(df: pd.DataFrame, df_taco: pd.DataFrame) -> pd.DataFrame:
    """Recalcula kcal e macros de cada linha com base na tabela TACO + personalizados."""
    if df is None or df.empty:
        return dataframe_com_colunas(df, COLUNAS_DIETA_PLANOS)[COLUNAS_DIETA_PLANOS].copy()

    indice = _indice_alimentos(df_taco)
    out = normalizar_dieta_df(df)
    for idx, row in out.iterrows():
        chave = _limpar_texto(row.get("alimento", "")).lower()
        gramas = float(row.get("gramas", 0.0) or 0.0)
        info = indice.get(chave)
        if info is not None:
            macros = calcular_macros_alimento(info, gramas)
            out.loc[idx, "grupo"] = _limpar_texto(info.get("grupo", "")) or row.get("grupo", "")
            out.loc[idx, "kcal"] = macros["kcal"]
            out.loc[idx, "prot"] = macros["prot"]
            out.loc[idx, "carb"] = macros["carb"]
            out.loc[idx, "gord"] = macros["gord"]
    return out


def resumir_macros(df: pd.DataFrame | None) -> dict[str, float]:
    if df is None or df.empty:
        return {"kcal": 0.0, "prot": 0.0, "carb": 0.0, "gord": 0.0}
    return {
        "kcal": round(float(pd.to_numeric(df["kcal"], errors="coerce").fillna(0.0).sum()), 1),
        "prot": round(float(pd.to_numeric(df["prot"], errors="coerce").fillna(0.0).sum()), 1),
        "carb": round(float(pd.to_numeric(df["carb"], errors="coerce").fillna(0.0).sum()), 1),
        "gord": round(float(pd.to_numeric(df["gord"], errors="coerce").fillna(0.0).sum()), 1),
    }


def _refeicoes_ordenadas(df_aluno: pd.DataFrame) -> list[dict]:
    if df_aluno is None or df_aluno.empty:
        return []
    vistos = {}
    for _, r in df_aluno.iterrows():
        nome = _limpar_texto(r.get("refeicao_nome", ""))
        if not nome:
            continue
        ordem = int(r.get("refeicao_ordem", 1) or 1)
        horario = _limpar_texto(r.get("horario", ""))
        if nome not in vistos:
            vistos[nome] = {"ordem": ordem, "nome": nome, "horario": horario}
        else:
            vistos[nome]["ordem"] = min(vistos[nome]["ordem"], ordem)
            if not vistos[nome]["horario"] and horario:
                vistos[nome]["horario"] = horario
    return sorted(vistos.values(), key=lambda x: (x["ordem"], x["nome"].lower()))


def _formatar_gramas(valor) -> str:
    try:
        num = float(valor)
        if abs(num - round(num)) < 0.05:
            return f"{int(round(num))} g"
        return f"{_formatar_numero_br(num, 1)} g"
    except Exception:
        return "-"


def _resumo_plano_base(df_aluno: pd.DataFrame) -> dict[str, float]:
    """Calcula os totais diários usando a primeira opção de cada refeição."""
    if df_aluno is None or df_aluno.empty:
        return {"kcal": 0.0, "prot": 0.0, "carb": 0.0, "gord": 0.0}
    partes = []
    for ref in _refeicoes_ordenadas(df_aluno):
        df_ref = df_aluno[df_aluno["refeicao_nome"] == ref["nome"]]
        opcoes = _opcoes_ordenadas(df_ref["opcao_nome"].tolist())
        if opcoes:
            partes.append(df_ref[df_ref["opcao_nome"] == opcoes[0]])
    if not partes:
        return {"kcal": 0.0, "prot": 0.0, "carb": 0.0, "gord": 0.0}
    return resumir_macros(pd.concat(partes, ignore_index=True))


def _mesclar_slice_no_editor(
    df_total: pd.DataFrame,
    refeicao_nome: str,
    horario: str,
    refeicao_ordem: int,
    opcao_nome: str,
    email_aluno: str,
    df_slice_editado: pd.DataFrame,
    df_taco: pd.DataFrame,
) -> pd.DataFrame:
    resto = df_total[
        ~(
            (df_total["refeicao_nome"] == refeicao_nome)
            & (df_total["opcao_nome"] == opcao_nome)
        )
    ].copy()

    if df_slice_editado is None or df_slice_editado.empty:
        return resto.reset_index(drop=True)

    novo_slice = dataframe_com_colunas(df_slice_editado, COLUNAS_REFEICAO_EDITOR).copy()
    novo_slice["alimento"] = novo_slice["alimento"].apply(_limpar_texto)
    novo_slice = novo_slice[novo_slice["alimento"] != ""].copy()
    if novo_slice.empty:
        return resto.reset_index(drop=True)

    novo_slice["email_aluno"] = email_aluno
    novo_slice["refeicao_ordem"] = int(refeicao_ordem)
    novo_slice["refeicao_nome"] = refeicao_nome
    novo_slice["horario"] = horario
    novo_slice["opcao_nome"] = opcao_nome
    novo_slice["atualizado_em"] = agora_brasilia().strftime("%d/%m/%Y %H:%M")
    novo_slice = recalcular_macros_df(novo_slice, df_taco)
    return normalizar_dieta_df(pd.concat([resto, novo_slice], ignore_index=True))


def _salvar_dieta_aluno_planilha(
    email_aluno: str,
    df_aluno_novo: pd.DataFrame,
    df_taco: pd.DataFrame,
    conn,
    ler_sem_cache,
    limpar_cache,
):
    df_todos = normalizar_dieta_df(
        _garantir_aba_dieta(ABA_DIETA_PLANOS, COLUNAS_DIETA_PLANOS, conn, ler_sem_cache, limpar_cache)
    )
    email_norm = str(email_aluno or "").strip().lower()
    outros = df_todos[df_todos["email_aluno"] != email_norm].copy() if not df_todos.empty else pd.DataFrame(columns=COLUNAS_DIETA_PLANOS)
    if df_aluno_novo is not None and not df_aluno_novo.empty:
        df_salvar = recalcular_macros_df(df_aluno_novo, df_taco)
        df_salvar["email_aluno"] = email_norm
        df_salvar["atualizado_em"] = agora_brasilia().strftime("%d/%m/%Y %H:%M")
        combinado = pd.concat([outros, df_salvar[COLUNAS_DIETA_PLANOS]], ignore_index=True)
    else:
        combinado = outros[COLUNAS_DIETA_PLANOS]
    conn.update(worksheet=ABA_DIETA_PLANOS, data=combinado)
    limpar_cache()


def _limpar_estado_editor_dieta():
    """Limpa todo o estado auxiliar do editor de dieta ao fechar, salvar ou trocar aluno."""
    st.session_state.dieta_editor_email = ""
    st.session_state.dieta_editor_df = pd.DataFrame(columns=COLUNAS_DIETA_PLANOS)
    st.session_state.dieta_editor_refeicao = ""
    st.session_state.dieta_editor_opcao = "Opção 1"
    st.session_state.dieta_editor_refeicoes_rascunho = {}
    st.session_state.dieta_editor_opcoes_rascunho = {}
    st.session_state.dieta_editor_tabela_ctx = None
    st.session_state.dieta_editor_versao = int(st.session_state.get("dieta_editor_versao", 0)) + 1


def _refeicoes_do_rascunho(df_editor: pd.DataFrame, refeicoes_rascunho: dict | None = None) -> list[dict]:
    """Combina refeições já presentes no DataFrame com refeições rascunho (ainda sem itens)."""
    vistos = {r["nome"]: dict(r) for r in _refeicoes_ordenadas(df_editor)}
    if isinstance(refeicoes_rascunho, dict):
        for nome_raw, meta in refeicoes_rascunho.items():
            nome = _limpar_texto(nome_raw)
            if not nome:
                continue
            meta_dict = meta if isinstance(meta, dict) else {}
            ordem = max(1, int(meta_dict.get("ordem", 1) or 1))
            horario = _limpar_texto(meta_dict.get("horario", ""))
            if nome not in vistos:
                vistos[nome] = {"ordem": ordem, "nome": nome, "horario": horario}
            else:
                if not vistos[nome]["horario"] and horario:
                    vistos[nome]["horario"] = horario
    return sorted(vistos.values(), key=lambda x: (x["ordem"], x["nome"].lower()))


def _opcoes_da_refeicao_rascunho(
    df_ref: pd.DataFrame | None,
    refeicao_nome: str,
    opcoes_rascunho: dict | None = None,
) -> list[str]:
    """Retorna opções ordenadas de uma refeição incluindo opções rascunho ainda vazias."""
    coletadas = []
    if df_ref is not None and not df_ref.empty and "opcao_nome" in df_ref.columns:
        coletadas.extend(df_ref["opcao_nome"].tolist())
    if isinstance(opcoes_rascunho, dict) and refeicao_nome:
        coletadas.extend(opcoes_rascunho.get(refeicao_nome, []) or [])
    ordenadas = _opcoes_ordenadas(coletadas)
    return ordenadas or ["Opção 1"]


def _preparar_tabela_editor_opcao(df_op: pd.DataFrame | None, indice_taco: dict | None = None) -> pd.DataFrame:
    """Prepara DataFrame com tipos corretos para st.data_editor (inclusive quando vazio)."""
    if df_op is None or df_op.empty:
        return pd.DataFrame({
            "alimento": pd.Series(dtype="object"),
            "medida": pd.Series(dtype="object"),
            "gramas": pd.Series(dtype="float64"),
            "grupo": pd.Series(dtype="object"),
            "kcal": pd.Series(dtype="float64"),
            "prot": pd.Series(dtype="float64"),
            "carb": pd.Series(dtype="float64"),
            "gord": pd.Series(dtype="float64"),
            "observacoes": pd.Series(dtype="object"),
        })
    base = dataframe_com_colunas(df_op, COLUNAS_REFEICAO_EDITOR)[COLUNAS_REFEICAO_EDITOR].copy()
    for col in ("alimento", "medida", "grupo", "observacoes"):
        base[col] = base[col].apply(_limpar_texto)
    for col in ("gramas", "kcal", "prot", "carb", "gord"):
        base[col] = pd.to_numeric(base[col], errors="coerce").fillna(0.0).astype(float)
    if indice_taco is not None:
        base["medida"] = [
            formatar_quantidade_alimento(
                indice_taco.get(_limpar_texto(al).lower()), g, incluir_gramas=False
            )
            for al, g in zip(base["alimento"].tolist(), base["gramas"].tolist())
        ]
    return base.reset_index(drop=True)


def _carregar_indice_para_dieta(df_aluno: pd.DataFrame | None, ler_sem_cache) -> dict[str, dict]:
    """Carrega índice TACO (e alimentos personalizados apenas se houver alimento fora da TACO)."""
    indice_base = _indice_alimentos(carregar_tabela_alimentos(None))
    if df_aluno is not None and not df_aluno.empty and "alimento" in df_aluno.columns:
        nomes_aluno = {_limpar_texto(a).lower() for a in df_aluno["alimento"].tolist() if _limpar_texto(a)}
        if any(nome not in indice_base for nome in nomes_aluno):
            df_extras = ler_aba_opcional(ABA_ALIMENTOS_EXTRAS, COLUNAS_ALIMENTOS_EXTRAS, ler_sem_cache)
            return _indice_alimentos(carregar_tabela_alimentos(df_extras))
    return indice_base


def _opcoes_alimentos_editor(df_taco: pd.DataFrame, df_referencia: pd.DataFrame | None = None) -> list[str]:
    """Monta lista deduplicada de alimentos (TACO + personalizados + já presentes na tabela)."""
    nomes = []
    vistos = set()
    for fonte in (df_taco, df_referencia):
        if fonte is None or fonte.empty or "alimento" not in fonte.columns:
            continue
        for item in fonte["alimento"].tolist():
            nome = _limpar_texto(item)
            chave = nome.lower()
            if nome and chave not in vistos:
                vistos.add(chave)
                nomes.append(nome)
    return sorted(nomes, key=lambda s: s.lower())


def _delta_tem_alteracoes(delta) -> bool:
    """Verifica se o estado interno do st.data_editor possui alterações pendentes."""
    if not isinstance(delta, dict):
        return False
    return bool(delta.get("edited_rows") or delta.get("added_rows") or delta.get("deleted_rows"))


def _numero_ou_padrao(valor, padrao: float = 0.0) -> float:
    if valor is None or pd.isna(valor):
        return float(padrao)
    num = pd.to_numeric(valor, errors="coerce")
    return float(padrao) if pd.isna(num) else float(num)


def _aplicar_delta_data_editor(tabela_base: pd.DataFrame, delta: dict | None) -> pd.DataFrame:
    """Aplica o dicionário de alterações do st.data_editor sobre tabela_base."""
    df_out = _preparar_tabela_editor_opcao(tabela_base)
    if not _delta_tem_alteracoes(delta):
        return df_out

    edited_rows = delta.get("edited_rows") or {}
    for idx_raw, changes in edited_rows.items():
        try:
            idx = int(idx_raw)
        except (TypeError, ValueError):
            continue
        if 0 <= idx < len(df_out) and isinstance(changes, dict):
            for col, val in changes.items():
                if col in df_out.columns:
                    if col in ("gramas", "kcal", "prot", "carb", "gord"):
                        df_out.at[idx, col] = _numero_ou_padrao(val, 0.0)
                    else:
                        df_out.at[idx, col] = _limpar_texto(val)

    deleted_indices = []
    for idx_raw in (delta.get("deleted_rows") or []):
        try:
            idx = int(idx_raw)
        except (TypeError, ValueError):
            continue
        if 0 <= idx < len(df_out):
            deleted_indices.append(idx)
    if deleted_indices:
        df_out = df_out.drop(index=sorted(set(deleted_indices))).reset_index(drop=True)

    added_rows = delta.get("added_rows") or []
    if added_rows:
        novas = []
        for row_dict in added_rows:
            if not isinstance(row_dict, dict):
                continue
            item = {
                "alimento": _limpar_texto(row_dict.get("alimento", "")),
                "medida": "",
                "gramas": _numero_ou_padrao(row_dict.get("gramas", 100.0), 100.0),
                "grupo": _limpar_texto(row_dict.get("grupo", "")),
                "kcal": _numero_ou_padrao(row_dict.get("kcal", 0.0), 0.0),
                "prot": _numero_ou_padrao(row_dict.get("prot", 0.0), 0.0),
                "carb": _numero_ou_padrao(row_dict.get("carb", 0.0), 0.0),
                "gord": _numero_ou_padrao(row_dict.get("gord", 0.0), 0.0),
                "observacoes": _limpar_texto(row_dict.get("observacoes", "")),
            }
            novas.append(item)
        if novas:
            df_out = pd.concat([df_out, pd.DataFrame(novas)], ignore_index=True)

    return _preparar_tabela_editor_opcao(df_out)


def _registrar_refeicao_e_opcao_rascunho(
    refeicao_nome: str,
    ordem: int,
    horario: str,
    opcao_nome: str = "Opção 1",
):
    """Garante que a refeição e a opção existam nos dicionários de rascunho da sessão."""
    nome_ref = _limpar_texto(refeicao_nome)
    nome_op = _limpar_texto(opcao_nome) or "Opção 1"
    if not nome_ref:
        return
    refs_rasc = st.session_state.setdefault("dieta_editor_refeicoes_rascunho", {})
    ops_rasc = st.session_state.setdefault("dieta_editor_opcoes_rascunho", {})
    refs_rasc[nome_ref] = {
        "ordem": max(1, int(ordem or 1)),
        "horario": _limpar_texto(horario),
    }
    atuais = list(ops_rasc.get(nome_ref, []) or [])
    if nome_op not in atuais:
        atuais.append(nome_op)
    ops_rasc[nome_ref] = _opcoes_ordenadas(atuais)


def _renomear_ou_atualizar_refeicao(
    df_editor: pd.DataFrame,
    ref_antiga: str,
    novo_nome: str,
    novo_horario: str,
    nova_ordem: int,
    refeicoes_rascunho: dict,
    opcoes_rascunho: dict,
) -> pd.DataFrame:
    """Atualiza nome, horário e ordem de uma refeição no DataFrame e nos rascunhos."""
    nome_limpo = _limpar_texto(novo_nome)
    horario_limpo = _limpar_texto(novo_horario)
    ordem_int = max(1, int(nova_ordem or 1))
    df_out = normalizar_dieta_df(df_editor)
    if not df_out.empty:
        mask_ref = df_out["refeicao_nome"] == ref_antiga
        df_out.loc[mask_ref, "refeicao_nome"] = nome_limpo
        df_out.loc[mask_ref, "horario"] = horario_limpo
        df_out.loc[mask_ref, "refeicao_ordem"] = ordem_int
        df_out = normalizar_dieta_df(df_out)

    if ref_antiga != nome_limpo:
        refeicoes_rascunho.pop(ref_antiga, None)
    refeicoes_rascunho[nome_limpo] = {"ordem": ordem_int, "horario": horario_limpo}

    opcoes_antigas = opcoes_rascunho.pop(ref_antiga, None)
    if opcoes_antigas is not None:
        opcoes_rascunho[nome_limpo] = _opcoes_ordenadas(opcoes_antigas)
    elif nome_limpo not in opcoes_rascunho:
        opcoes_rascunho[nome_limpo] = ["Opção 1"]

    return df_out


def _renomear_opcao_refeicao(
    df_editor: pd.DataFrame,
    refeicao_nome: str,
    op_antiga: str,
    novo_nome_op: str,
    opcoes_rascunho: dict,
) -> pd.DataFrame:
    """Renomeia uma opção dentro de uma refeição no DataFrame e nos rascunhos."""
    novo_limpo = _limpar_texto(novo_nome_op)
    df_out = normalizar_dieta_df(df_editor)
    if not df_out.empty:
        mask_op = (df_out["refeicao_nome"] == refeicao_nome) & (df_out["opcao_nome"] == op_antiga)
        df_out.loc[mask_op, "opcao_nome"] = novo_limpo
        df_out = normalizar_dieta_df(df_out)

    atuais = list(opcoes_rascunho.get(refeicao_nome, []) or [])
    if op_antiga in atuais:
        atuais = [novo_limpo if o == op_antiga else o for o in atuais]
    else:
        atuais.append(novo_limpo)
    opcoes_rascunho[refeicao_nome] = _opcoes_ordenadas(atuais)
    return df_out


def _mesclar_delta_ativo_para_previa(
    df_editor: pd.DataFrame,
    email_vinculado: str,
    df_taco: pd.DataFrame,
) -> pd.DataFrame:
    """Retorna cópia de df_editor com edições pendentes do data_editor aplicadas para prévia ao vivo."""
    ctx = st.session_state.get("dieta_editor_tabela_ctx")
    if not isinstance(ctx, dict) or ctx.get("email") != email_vinculado:
        return df_editor
    ref_ctx = _limpar_texto(ctx.get("refeicao", ""))
    op_ctx = _limpar_texto(ctx.get("opcao", "")) or "Opção 1"
    if not ref_ctx:
        return df_editor
    delta = st.session_state.get(ctx.get("editor_key", ""))
    if not _delta_tem_alteracoes(delta):
        return df_editor
    df_editado = _aplicar_delta_data_editor(ctx.get("tabela_base"), delta)
    return _mesclar_slice_no_editor(
        df_editor,
        ref_ctx,
        _limpar_texto(ctx.get("horario", "")),
        int(ctx.get("ordem", 1) or 1),
        op_ctx,
        email_vinculado,
        df_editado,
        df_taco,
    )


def _flush_delta_pendente(
    df_editor: pd.DataFrame,
    email_vinculado: str,
    df_taco: pd.DataFrame,
    ignorar_ref: str | None = None,
    ignorar_op: str | None = None,
) -> tuple[pd.DataFrame, bool]:
    """Confirma edições pendentes do st.data_editor em dieta_editor_df antes de trocar contexto/ação."""
    ctx = st.session_state.get("dieta_editor_tabela_ctx")
    if not isinstance(ctx, dict) or ctx.get("email") != email_vinculado:
        return df_editor, False

    ref_ctx = _limpar_texto(ctx.get("refeicao", ""))
    op_ctx = _limpar_texto(ctx.get("opcao", "")) or "Opção 1"
    if not ref_ctx:
        st.session_state.dieta_editor_tabela_ctx = None
        return df_editor, False

    if ignorar_ref is not None and ref_ctx == ignorar_ref:
        if ignorar_op is None or op_ctx == ignorar_op:
            st.session_state.dieta_editor_tabela_ctx = None
            return df_editor, False

    delta = st.session_state.get(ctx.get("editor_key", ""))
    if not _delta_tem_alteracoes(delta):
        return df_editor, False

    df_editado = _aplicar_delta_data_editor(ctx.get("tabela_base"), delta)
    tem_alimentos = (
        any(_limpar_texto(a) != "" for a in df_editado["alimento"].tolist())
        if not df_editado.empty
        else False
    )
    if ctx.get("modo_nova_ref") and not tem_alimentos:
        st.session_state.dieta_editor_tabela_ctx = None
        return df_editor, False

    df_atualizado = _mesclar_slice_no_editor(
        df_editor,
        ref_ctx,
        _limpar_texto(ctx.get("horario", "")),
        int(ctx.get("ordem", 1) or 1),
        op_ctx,
        email_vinculado,
        df_editado,
        df_taco,
    )
    _registrar_refeicao_e_opcao_rascunho(
        ref_ctx,
        int(ctx.get("ordem", 1) or 1),
        _limpar_texto(ctx.get("horario", "")),
        op_ctx,
    )
    st.session_state.dieta_editor_df = df_atualizado
    st.session_state.dieta_editor_tabela_ctx = None
    return df_atualizado, True


def _carregar_editor_para_aluno(email_norm: str, df_aluno: pd.DataFrame):
    df_norm = normalizar_dieta_df(df_aluno)
    refs = _refeicoes_ordenadas(df_norm)
    refs_rasc = {r["nome"]: {"ordem": r["ordem"], "horario": r["horario"]} for r in refs}
    ops_rasc = {}
    for r in refs:
        df_r = df_norm[df_norm["refeicao_nome"] == r["nome"]]
        ops_rasc[r["nome"]] = _opcoes_ordenadas(df_r["opcao_nome"].tolist()) or ["Opção 1"]

    st.session_state.dieta_editor_email = email_norm
    st.session_state.dieta_editor_df = df_norm
    st.session_state.dieta_editor_refeicoes_rascunho = refs_rasc
    st.session_state.dieta_editor_opcoes_rascunho = ops_rasc
    st.session_state.dieta_editor_tabela_ctx = None
    st.session_state.dieta_editor_versao = int(st.session_state.get("dieta_editor_versao", 0)) + 1
    st.session_state.dieta_editor_refeicao = refs[0]["nome"] if refs else "+ Nova refeição"
    st.session_state.dieta_editor_opcao = ops_rasc[refs[0]["nome"]][0] if refs else "Opção 1"


def _proxima_opcao_nome(opcoes_existentes: list[str]) -> str:
    numeros = []
    for o in opcoes_existentes:
        m = re.search(r"(\d+)", str(o or ""))
        if m:
            numeros.append(int(m.group(1)))
    proximo = (max(numeros) + 1) if numeros else (len(opcoes_existentes) + 1)
    return f"Opção {max(1, proximo)}"


def _render_seletor_dieta_padrao(
    email_vinculado: str,
    df_taco: pd.DataFrame,
    conn,
    ler_sem_cache,
    limpar_cache,
    contexto_key: str,
    fechar_extras_ao_carregar: bool = False,
):
    """Renderiza seletor de dieta padrão pronta por faixa calórica (1500..3000 kcal, 4 ou 5 refeições)."""
    c_kcal, c_refs = st.columns([1, 2])
    with c_kcal:
        idx_padrao = FAIXAS_CALORICAS_PADRAO.index(2000) if 2000 in FAIXAS_CALORICAS_PADRAO else 0
        kcal_sel = st.selectbox(
            "Meta calórica",
            FAIXAS_CALORICAS_PADRAO,
            index=idx_padrao,
            format_func=lambda k: f"{k} kcal",
            key=f"padrao_kcal_{contexto_key}_{email_vinculado}",
        )
    with c_refs:
        opcoes_refs = sorted(ESTRUTURAS_REFEICOES.keys())
        num_refs_sel = st.selectbox(
            "Formato de refeições",
            opcoes_refs,
            format_func=lambda n: f"{n} refeições ({' · '.join(ESTRUTURAS_REFEICOES[n])})",
            key=f"padrao_refs_{contexto_key}_{email_vinculado}",
        )

    res = resumo_padrao(int(kcal_sel), int(num_refs_sel))
    st.caption(
        f"Prévia (Opção 1): **{_formatar_numero_br(res['kcal'], 0)} kcal** · "
        f"P {_formatar_numero_br(res['prot'], 1)}g ({_formatar_numero_br(res['pct_prot'], 0)}%) · "
        f"C {_formatar_numero_br(res['carb'], 1)}g ({_formatar_numero_br(res['pct_carb'], 0)}%) · "
        f"G {_formatar_numero_br(res['gord'], 1)}g ({_formatar_numero_br(res['pct_gord'], 0)}%) · "
        f"Opção 1 + Opção 2 em cada refeição"
    )

    c_btn1, c_btn2 = st.columns([1.4, 1])
    with c_btn1:
        if st.button(
            "✏️ Carregar no editor (para personalizar)",
            key=f"btn_carregar_padrao_ed_{contexto_key}_{email_vinculado}",
            use_container_width=True,
        ):
            df_padrao = gerar_dieta_padrao(
                int(kcal_sel),
                int(num_refs_sel),
                email_aluno=email_vinculado,
                df_taco=df_taco,
            )
            _carregar_editor_para_aluno(email_vinculado, df_padrao)
            st.session_state[f"editar_dieta_{email_vinculado}"] = True
            if fechar_extras_ao_carregar:
                st.session_state[f"extras_dieta_{email_vinculado}"] = False
            st.session_state.dieta_confirmacao = (
                f"Padrão {kcal_sel} kcal ({num_refs_sel} refeições) carregado no editor. "
                "Personalize o que quiser e clique em Salvar dieta."
            )
            st.rerun()
    with c_btn2:
        if st.button(
            "📥 Aplicar direto ao aluno",
            key=f"btn_aplicar_padrao_dir_{contexto_key}_{email_vinculado}",
            use_container_width=True,
        ):
            df_padrao = gerar_dieta_padrao(
                int(kcal_sel),
                int(num_refs_sel),
                email_aluno=email_vinculado,
                df_taco=df_taco,
            )
            _salvar_dieta_aluno_planilha(email_vinculado, df_padrao, df_taco, conn, ler_sem_cache, limpar_cache)
            _carregar_editor_para_aluno(email_vinculado, df_padrao)
            st.session_state.dieta_confirmacao = (
                f"Padrão {kcal_sel} kcal ({num_refs_sel} refeições) aplicado ao plano alimentar!"
            )
            st.rerun()


def _render_aba_modelos_dieta(
    df_modelos: pd.DataFrame,
    df_aluno_atual: pd.DataFrame,
    email_vinculado: str,
    df_taco: pd.DataFrame,
    conn,
    ler_sem_cache,
    limpar_cache,
):
    st.markdown("**⚡ Padrões prontos por calorias (Tabela TACO)**")
    _render_seletor_dieta_padrao(
        email_vinculado,
        df_taco,
        conn,
        ler_sem_cache,
        limpar_cache,
        contexto_key="aba_modelos",
        fechar_extras_ao_carregar=True,
    )
    st.divider()

    modelos_norm = dataframe_com_colunas(df_modelos, COLUNAS_DIETA_MODELOS)
    modelos_norm["modelo_nome"] = modelos_norm["modelo_nome"].apply(_limpar_texto)
    modelos_norm = modelos_norm[modelos_norm["modelo_nome"] != ""].copy()

    col_mod1, col_mod2 = st.columns(2)
    with col_mod1:
        st.markdown("**Modelos salvos pelo Coach**")
        if modelos_norm.empty:
            st.caption("Nenhum modelo de dieta salvo ainda.")
        else:
            nomes_mod = sorted(modelos_norm["modelo_nome"].unique().tolist(), key=str.lower)
            mod_sel = st.selectbox("Modelo", nomes_mod, key=f"sel_modelo_dieta_{email_vinculado}")
            df_mod_sel = modelos_norm[modelos_norm["modelo_nome"] == mod_sel].copy()
            base_preview = _resumo_plano_base(normalizar_dieta_df(df_mod_sel))
            st.caption(
                f"Base (Opção 1): {_formatar_numero_br(base_preview['kcal'], 0)} kcal · "
                f"P {_formatar_numero_br(base_preview['prot'], 1)}g · "
                f"C {_formatar_numero_br(base_preview['carb'], 1)}g · "
                f"G {_formatar_numero_br(base_preview['gord'], 1)}g"
            )

            ajustar_kcal_mod = st.checkbox(
                "Ajustar calorias (opcional)",
                key=f"chk_ajustar_kcal_mod_{email_vinculado}",
            )
            df_mod_preparado = df_mod_sel
            sufixo_msg = ""
            if ajustar_kcal_mod:
                kcal_padrao_mod = (
                    max(500, int(round(base_preview["kcal"] / 50.0) * 50))
                    if base_preview["kcal"] > 0
                    else 2000
                )
                kcal_alvo_mod = st.number_input(
                    "Meta calórica desejada (kcal)",
                    min_value=500,
                    max_value=8000,
                    value=kcal_padrao_mod,
                    step=50,
                    key=f"kcal_alvo_mod_{email_vinculado}_{mod_sel}",
                )
                df_mod_preparado = escalar_dieta_para_kcal(df_mod_sel, float(kcal_alvo_mod), df_taco=df_taco)
                scaled_preview = _resumo_plano_base(normalizar_dieta_df(df_mod_preparado))
                st.caption(
                    f"Ajustado (~{int(kcal_alvo_mod)} kcal): "
                    f"{_formatar_numero_br(scaled_preview['kcal'], 0)} kcal · "
                    f"P {_formatar_numero_br(scaled_preview['prot'], 1)}g · "
                    f"C {_formatar_numero_br(scaled_preview['carb'], 1)}g · "
                    f"G {_formatar_numero_br(scaled_preview['gord'], 1)}g"
                )
                sufixo_msg = f" (ajustado para ~{int(kcal_alvo_mod)} kcal)"

            if st.button(
                "✏️ Carregar no editor",
                key=f"btn_carregar_mod_editor_{email_vinculado}",
                use_container_width=True,
            ):
                novo_plano = dataframe_com_colunas(df_mod_preparado, COLUNAS_DIETA_PLANOS)[COLUNAS_DIETA_PLANOS].copy()
                novo_plano["email_aluno"] = email_vinculado
                _carregar_editor_para_aluno(email_vinculado, novo_plano)
                st.session_state[f"editar_dieta_{email_vinculado}"] = True
                st.session_state[f"extras_dieta_{email_vinculado}"] = False
                st.session_state.dieta_confirmacao = (
                    f"Modelo '{mod_sel}'{sufixo_msg} carregado no editor para personalização."
                )
                st.rerun()

            c_apl, c_exc = st.columns(2)
            with c_apl:
                if st.button("📥 Aplicar ao aluno", key=f"btn_aplicar_mod_dieta_{email_vinculado}", use_container_width=True):
                    novo_plano = dataframe_com_colunas(df_mod_preparado, COLUNAS_DIETA_PLANOS)[COLUNAS_DIETA_PLANOS].copy()
                    novo_plano["email_aluno"] = email_vinculado
                    _salvar_dieta_aluno_planilha(email_vinculado, novo_plano, df_taco, conn, ler_sem_cache, limpar_cache)
                    _carregar_editor_para_aluno(email_vinculado, novo_plano)
                    st.session_state.dieta_confirmacao = f"Modelo '{mod_sel}'{sufixo_msg} aplicado ao plano alimentar."
                    st.rerun()
            with c_exc:
                if st.button("🗑️ Excluir modelo", key=f"btn_excluir_mod_dieta_{email_vinculado}", use_container_width=True):
                    base_mods = dataframe_com_colunas(
                        _garantir_aba_dieta(ABA_DIETA_MODELOS, COLUNAS_DIETA_MODELOS, conn, ler_sem_cache, limpar_cache),
                        COLUNAS_DIETA_MODELOS,
                    )
                    restante = base_mods[base_mods["modelo_nome"].apply(_limpar_texto) != mod_sel][COLUNAS_DIETA_MODELOS]
                    conn.update(worksheet=ABA_DIETA_MODELOS, data=restante)
                    limpar_cache()
                    st.session_state.dieta_confirmacao = f"Modelo '{mod_sel}' removido."
                    st.rerun()

    with col_mod2:
        st.markdown("**Salvar dieta atual como modelo**")
        if df_aluno_atual.empty:
            st.caption("Cadastre ao menos uma refeição neste aluno para salvar como modelo.")
        else:
            nome_novo_mod = st.text_input(
                "Nome do modelo",
                placeholder="Ex.: Cutting 2000 kcal",
                key=f"nome_novo_mod_dieta_{email_vinculado}",
            )
            if st.button("💾 Salvar como modelo", key=f"btn_salvar_mod_dieta_{email_vinculado}", use_container_width=True):
                nome_limpo = _limpar_texto(nome_novo_mod)
                if not nome_limpo:
                    st.warning("Informe um nome para o modelo.")
                else:
                    base_mods = dataframe_com_colunas(
                        _garantir_aba_dieta(ABA_DIETA_MODELOS, COLUNAS_DIETA_MODELOS, conn, ler_sem_cache, limpar_cache),
                        COLUNAS_DIETA_MODELOS,
                    )
                    base_mods = base_mods[base_mods["modelo_nome"].apply(_limpar_texto) != nome_limpo]
                    novas_linhas = df_aluno_atual.copy()
                    novas_linhas["modelo_nome"] = nome_limpo
                    novas_linhas["criado_em"] = agora_brasilia().strftime("%d/%m/%Y %H:%M")
                    atualizado = pd.concat([base_mods, novas_linhas[COLUNAS_DIETA_MODELOS]], ignore_index=True)
                    conn.update(worksheet=ABA_DIETA_MODELOS, data=atualizado[COLUNAS_DIETA_MODELOS])
                    limpar_cache()
                    st.session_state.dieta_confirmacao = f"Modelo '{nome_limpo}' salvo!"
                    st.rerun()


def _render_aba_copiar_dieta(
    df_todos_planos: pd.DataFrame,
    df_alunos_coach: pd.DataFrame,
    email_destino: str,
    df_taco: pd.DataFrame,
    conn,
    ler_sem_cache,
    limpar_cache,
):
    if df_todos_planos.empty:
        st.caption("Ainda não há dietas cadastradas em outros alunos para copiar.")
        return
    emails_com_dieta = sorted(
        e for e in df_todos_planos["email_aluno"].unique().tolist()
        if e and e != email_destino
    )
    if not emails_com_dieta:
        st.caption("Nenhum outro aluno possui dieta cadastrada ainda.")
        return

    mapa_nomes = {}
    if df_alunos_coach is not None and not df_alunos_coach.empty and "email" in df_alunos_coach.columns:
        for _, r in df_alunos_coach.iterrows():
            em = _limpar_texto(r.get("email", "")).lower()
            nm = _limpar_texto(r.get("nome", ""))
            if em:
                mapa_nomes[em] = nm or em

    origem_sel = st.selectbox(
        "Copiar plano alimentar de:",
        emails_com_dieta,
        format_func=lambda e: f"{mapa_nomes.get(e, e)} ({e})",
        key=f"copiar_dieta_origem_{email_destino}",
    )
    df_orig = df_todos_planos[df_todos_planos["email_aluno"] == origem_sel].copy()
    base_resumo = _resumo_plano_base(df_orig)
    st.caption(
        f"{len(_refeicoes_ordenadas(df_orig))} refeição(ões) · "
        f"Base: {_formatar_numero_br(base_resumo['kcal'], 0)} kcal · "
        f"P {_formatar_numero_br(base_resumo['prot'], 1)}g · "
        f"C {_formatar_numero_br(base_resumo['carb'], 1)}g · "
        f"G {_formatar_numero_br(base_resumo['gord'], 1)}g"
    )
    if st.button("📋 Copiar dieta para este aluno", key=f"btn_copiar_dieta_{email_destino}", use_container_width=True):
        novo_plano = df_orig.copy()
        novo_plano["email_aluno"] = email_destino
        _salvar_dieta_aluno_planilha(email_destino, novo_plano, df_taco, conn, ler_sem_cache, limpar_cache)
        _carregar_editor_para_aluno(email_destino, novo_plano)
        st.session_state.dieta_confirmacao = f"Dieta copiada de {mapa_nomes.get(origem_sel, origem_sel)}."
        st.rerun()


def _render_aba_tabela_taco(
    df_taco: pd.DataFrame,
    df_extras: pd.DataFrame,
    email_contexto: str,
    conn,
    ler_sem_cache,
    limpar_cache,
):
    c_f1, c_f2 = st.columns([2, 1])
    with c_f1:
        busca = st.text_input("Buscar alimento", placeholder="Ex.: frango, arroz, whey...", key=f"taco_busca_{email_contexto}")
    with c_f2:
        grupos_disp = ["Todos"] + sorted(df_taco["grupo"].dropna().unique().tolist())
        grupo_filtro = st.selectbox("Grupo", grupos_disp, key=f"taco_grupo_filtro_{email_contexto}")

    filtrado = df_taco.copy()
    if grupo_filtro != "Todos":
        filtrado = filtrado[filtrado["grupo"] == grupo_filtro]
    if _limpar_texto(busca):
        termo = _limpar_texto(busca).lower()
        filtrado = filtrado[filtrado["alimento"].str.lower().str.contains(termo, regex=False)]

    exibir = filtrado.copy()
    exibir["Medida padrão"] = [
        (
            f"1 {_limpar_texto(r.get('unidade_nome', ''))} = {_formatar_gramas(r.get('gramas_unidade', 0))}"
            if tem_unidade_caseira(r.to_dict())
            else "-"
        )
        for _, r in exibir.iterrows()
    ]
    exibir = exibir[
        ["alimento", "grupo", "Medida padrão", "kcal_100g", "prot_100g", "carb_100g", "gord_100g", "origem"]
    ].rename(columns={
        "alimento": "Alimento",
        "grupo": "Grupo",
        "kcal_100g": "Kcal (100g)",
        "prot_100g": "Prot (g)",
        "carb_100g": "Carb (g)",
        "gord_100g": "Gord (g)",
        "origem": "Fonte",
    })
    st.dataframe(exibir, hide_index=True, use_container_width=True, height=260)

    with st.expander("➕ Cadastrar alimento personalizado (Whey, receitas, marcas)", expanded=False):
        with st.form(f"form_novo_alimento_{email_contexto}", clear_on_submit=True):
            nome_al = st.text_input("Nome do alimento", placeholder="Ex.: Whey Protein Concentrado (Growth)")
            grupo_al = st.selectbox("Grupo", GRUPOS_ALIMENTOS + ["Outros"])
            c1, c2, c3, c4 = st.columns(4)
            with c1:
                kcal_100 = st.number_input("Kcal / 100g", min_value=0.0, step=1.0)
            with c2:
                prot_100 = st.number_input("Prot (g) / 100g", min_value=0.0, step=0.5)
            with c3:
                carb_100 = st.number_input("Carb (g) / 100g", min_value=0.0, step=0.5)
            with c4:
                gord_100 = st.number_input("Gord (g) / 100g", min_value=0.0, step=0.5)
            cu1, cu2, cu3 = st.columns([1.4, 1, 1.2])
            with cu1:
                unidade_custom = st.text_input(
                    "Unidade caseira (opcional)",
                    placeholder="Ex.: scoop, unidade, fatia",
                )
            with cu2:
                gramas_un_custom = st.number_input(
                    "Peso de 1 un. (g)",
                    min_value=0.0,
                    step=1.0,
                    help="Deixe 0 para usar somente em gramas.",
                )
            with cu3:
                st.markdown("<div style='height:28px'></div>", unsafe_allow_html=True)
                permite_meia = st.checkbox("Permitir 0,5 un.", value=False)
            if st.form_submit_button("Salvar alimento personalizado", use_container_width=True):
                nome_limpo = _limpar_texto(nome_al)
                un_limpa = _limpar_texto(unidade_custom)
                if not nome_limpo:
                    st.warning("Informe o nome do alimento.")
                elif un_limpa and float(gramas_un_custom) <= 0:
                    st.warning("Informe o peso em gramas de 1 unidade (ou deixe a unidade em branco).")
                else:
                    atual = dataframe_com_colunas(
                        _garantir_aba_dieta(ABA_ALIMENTOS_EXTRAS, COLUNAS_ALIMENTOS_EXTRAS, conn, ler_sem_cache, limpar_cache),
                        COLUNAS_ALIMENTOS_EXTRAS,
                    )
                    atual = atual[atual["alimento"].apply(_limpar_texto).str.lower() != nome_limpo.lower()]
                    novo_row = pd.DataFrame([{
                        "alimento": nome_limpo,
                        "grupo": grupo_al,
                        "kcal_100g": round(float(kcal_100), 1),
                        "prot_100g": round(float(prot_100), 1),
                        "carb_100g": round(float(carb_100), 1),
                        "gord_100g": round(float(gord_100), 1),
                        "unidade_nome": un_limpa if float(gramas_un_custom) > 0 else "",
                        "gramas_unidade": round(float(gramas_un_custom), 1) if un_limpa else 0.0,
                        "passo_unidade": 0.5 if (un_limpa and float(gramas_un_custom) > 0 and permite_meia) else 1.0,
                        "criado_em": agora_brasilia().strftime("%d/%m/%Y %H:%M"),
                    }])
                    conn.update(
                        worksheet=ABA_ALIMENTOS_EXTRAS,
                        data=pd.concat([atual[COLUNAS_ALIMENTOS_EXTRAS], novo_row], ignore_index=True),
                    )
                    limpar_cache()
                    st.session_state.dieta_confirmacao = f"Alimento '{nome_limpo}' salvo na base!"
                    st.rerun()

    extras_validos = dataframe_com_colunas(df_extras, COLUNAS_ALIMENTOS_EXTRAS)
    extras_validos["alimento"] = extras_validos["alimento"].apply(_limpar_texto)
    extras_validos = extras_validos[extras_validos["alimento"] != ""].copy()
    if not extras_validos.empty:
        c_ex1, c_ex2 = st.columns([3, 1])
        with c_ex1:
            al_del = st.selectbox(
                "Remover alimento personalizado:",
                extras_validos["alimento"].tolist(),
                key=f"del_alimento_ext_{email_contexto}",
            )
        with c_ex2:
            st.markdown("<div style='height:28px'></div>", unsafe_allow_html=True)
            if st.button("🗑️ Remover", key=f"btn_del_alimento_ext_{email_contexto}", use_container_width=True):
                atual = dataframe_com_colunas(
                    _garantir_aba_dieta(ABA_ALIMENTOS_EXTRAS, COLUNAS_ALIMENTOS_EXTRAS, conn, ler_sem_cache, limpar_cache),
                    COLUNAS_ALIMENTOS_EXTRAS,
                )
                restante = atual[atual["alimento"].apply(_limpar_texto) != al_del][COLUNAS_ALIMENTOS_EXTRAS]
                conn.update(worksheet=ABA_ALIMENTOS_EXTRAS, data=restante)
                limpar_cache()
                st.session_state.dieta_confirmacao = f"Alimento '{al_del}' removido."
                st.rerun()


def _render_previa_rascunho_editor(
    df_editor: pd.DataFrame,
    df_editor_vivo: pd.DataFrame,
    refeicoes_rascunho: dict,
    opcoes_rascunho: dict,
    email_vinculado: str,
    df_taco: pd.DataFrame,
    versao: int,
):
    """Renderiza resumo ao vivo do plano sendo montado com atalhos rápidos de edição/exclusão."""
    refs_previa = _refeicoes_do_rascunho(df_editor_vivo, refeicoes_rascunho)
    resumo_vivo = _resumo_plano_base(df_editor_vivo)
    total_itens = len(df_editor_vivo) if df_editor_vivo is not None else 0

    st.markdown("##### 📋 Prévia ao vivo do que você está montando")
    c_m1, c_m2, c_m3, c_m4 = st.columns(4)
    c_m1.metric("Calorias (Base)", f"{_formatar_numero_br(resumo_vivo['kcal'], 0)} kcal")
    c_m2.metric("Proteína", f"{_formatar_numero_br(resumo_vivo['prot'], 1)} g")
    c_m3.metric("Carboidrato", f"{_formatar_numero_br(resumo_vivo['carb'], 1)} g")
    c_m4.metric("Gordura", f"{_formatar_numero_br(resumo_vivo['gord'], 1)} g")
    st.caption(
        f"{len(refs_previa)} refeição(ões) no rascunho · {total_itens} item(ns) cadastrados "
        "(ainda não salvo na planilha até clicar em Salvar dieta)."
    )

    if not refs_previa:
        st.caption("Crie sua primeira refeição abaixo e adicione alimentos para montar a dieta ao vivo.")
        return

    ref_atual_sel = _limpar_texto(
        st.session_state.get(f"dieta_sel_ref_{email_vinculado}_{versao}")
        or st.session_state.get("dieta_editor_refeicao", "")
    )
    op_atual_sel = _limpar_texto(
        st.session_state.get(f"dieta_sel_op_{email_vinculado}_{ref_atual_sel or '__nova__'}_{versao}")
        or st.session_state.get("dieta_editor_opcao", "Opção 1")
    )

    with st.expander(
        f"🍽️ Refeições do rascunho ({len(refs_previa)}) — clique em ✏️ Editar para ir direto",
        expanded=True,
    ):
        for idx_ref, ref in enumerate(refs_previa):
            ref_nome = ref["nome"]
            hora_txt = f" ({ref['horario']})" if ref["horario"] else ""
            df_ref_v = df_editor_vivo[df_editor_vivo["refeicao_nome"] == ref_nome]
            opcoes_ref_v = _opcoes_da_refeicao_rascunho(df_ref_v, ref_nome, opcoes_rascunho)

            c_rh1, c_rh2 = st.columns([5, 1])
            with c_rh1:
                st.markdown(f"**{ref['ordem']}. {html.escape(ref_nome)}{html.escape(hora_txt)}**")
            with c_rh2:
                if st.button(
                    "🗑️",
                    key=f"btn_prev_del_ref_{email_vinculado}_{idx_ref}_{versao}",
                    help=f"Remover refeição {ref_nome}",
                    use_container_width=True,
                ):
                    df_base, _ = _flush_delta_pendente(
                        df_editor, email_vinculado, df_taco, ignorar_ref=ref_nome
                    )
                    df_restante = df_base[df_base["refeicao_nome"] != ref_nome].copy()
                    refeicoes_rascunho.pop(ref_nome, None)
                    opcoes_rascunho.pop(ref_nome, None)
                    st.session_state.dieta_editor_df = normalizar_dieta_df(df_restante)
                    st.session_state.dieta_editor_tabela_ctx = None
                    if st.session_state.get("dieta_editor_refeicao") == ref_nome:
                        restantes = _refeicoes_do_rascunho(st.session_state.dieta_editor_df, refeicoes_rascunho)
                        if restantes:
                            prox_ref = restantes[0]["nome"]
                            df_prox = st.session_state.dieta_editor_df[
                                st.session_state.dieta_editor_df["refeicao_nome"] == prox_ref
                            ]
                            ops_prox = _opcoes_da_refeicao_rascunho(df_prox, prox_ref, opcoes_rascunho)
                            st.session_state.dieta_editor_refeicao = prox_ref
                            st.session_state.dieta_editor_opcao = ops_prox[0]
                        else:
                            st.session_state.dieta_editor_refeicao = "+ Nova refeição"
                            st.session_state.dieta_editor_opcao = "Opção 1"
                    st.session_state.dieta_editor_versao = versao + 1
                    st.rerun()

            op_efetiva_ref = op_atual_sel if op_atual_sel in opcoes_ref_v else opcoes_ref_v[0]
            for idx_op, op in enumerate(opcoes_ref_v):
                df_op_v = df_ref_v[df_ref_v["opcao_nome"] == op]
                m_op = resumir_macros(df_op_v)
                em_edicao = (ref_atual_sel == ref_nome) and (op_efetiva_ref == op)
                marcador = " · **em edição**" if em_edicao else ""
                if df_op_v.empty:
                    resumo_itens = "Sem itens ainda"
                else:
                    itens_txt = [
                        f"{_limpar_texto(r['alimento'])} ({_formatar_gramas(r['gramas'])})"
                        for _, r in df_op_v.head(4).iterrows()
                    ]
                    if len(df_op_v) > 4:
                        itens_txt.append(f"+{len(df_op_v) - 4} item(ns)")
                    resumo_itens = ", ".join(itens_txt)

                c_op_info, c_op_btn = st.columns([5, 1.3])
                with c_op_info:
                    st.markdown(
                        f"- **{html.escape(op)}**{marcador} — "
                        f"{_formatar_numero_br(m_op['kcal'], 0)} kcal "
                        f"(P {_formatar_numero_br(m_op['prot'], 1)}g · "
                        f"C {_formatar_numero_br(m_op['carb'], 1)}g · "
                        f"G {_formatar_numero_br(m_op['gord'], 1)}g)  \n"
                        f"  <span style='font-size:0.85em;color:#aaa;'>{html.escape(resumo_itens)}</span>",
                        unsafe_allow_html=True,
                    )
                with c_op_btn:
                    if st.button(
                        "✏️ Editar",
                        key=f"btn_prev_edit_{email_vinculado}_{idx_ref}_{idx_op}_{versao}",
                        disabled=em_edicao,
                        use_container_width=True,
                    ):
                        _flush_delta_pendente(df_editor, email_vinculado, df_taco)
                        st.session_state.dieta_editor_refeicao = ref_nome
                        st.session_state.dieta_editor_opcao = op
                        st.session_state.dieta_editor_tabela_ctx = None
                        st.session_state.dieta_editor_versao = versao + 1
                        st.rerun()


def _render_editor_dieta_coach(
    email_vinculado: str,
    nome_aluno: str,
    df_taco: pd.DataFrame,
    conn,
    ler_sem_cache,
    limpar_cache,
):
    df_editor = normalizar_dieta_df(st.session_state.get("dieta_editor_df"))
    versao = int(st.session_state.get("dieta_editor_versao", 0))
    refeicoes_rascunho = st.session_state.setdefault("dieta_editor_refeicoes_rascunho", {})
    opcoes_rascunho = st.session_state.setdefault("dieta_editor_opcoes_rascunho", {})
    indice_taco = _indice_alimentos(df_taco)

    # Atalho para carregar padrão pronto por calorias (expandido por padrão quando o rascunho está vazio)
    with st.expander(
        "⚡ Carregar padrão por calorias (1500 a 3000 kcal)",
        expanded=(df_editor.empty and not refeicoes_rascunho),
    ):
        _render_seletor_dieta_padrao(
            email_vinculado,
            df_taco,
            conn,
            ler_sem_cache,
            limpar_cache,
            contexto_key="editor",
            fechar_extras_ao_carregar=False,
        )

    # Prévia ao vivo no topo (considera inclusive edições ainda não confirmadas no data_editor)
    df_editor_vivo = _mesclar_delta_ativo_para_previa(df_editor, email_vinculado, df_taco)
    _render_previa_rascunho_editor(
        df_editor,
        df_editor_vivo,
        refeicoes_rascunho,
        opcoes_rascunho,
        email_vinculado,
        df_taco,
        versao,
    )
    st.divider()

    refs_existentes = _refeicoes_do_rascunho(df_editor, refeicoes_rascunho)
    nomes_refs_lower = {r["nome"].lower(): r["nome"] for r in refs_existentes}

    # --- 1. SELECIONAR OU CRIAR REFEIÇÃO ---
    st.markdown("##### 1. Refeição")
    opcoes_ref = [r["nome"] for r in refs_existentes] + ["+ Nova refeição"]
    ref_salva = _limpar_texto(st.session_state.get("dieta_editor_refeicao", ""))
    if ref_salva in opcoes_ref:
        idx_ref_padrao = opcoes_ref.index(ref_salva)
    elif refs_existentes:
        idx_ref_padrao = 0
    else:
        idx_ref_padrao = opcoes_ref.index("+ Nova refeição")

    col_ref1, col_ref2 = st.columns([2, 1])
    with col_ref1:
        ref_escolhida = st.selectbox(
            "Refeição em edição",
            opcoes_ref,
            index=idx_ref_padrao,
            format_func=lambda nome: (
                nome if nome == "+ Nova refeição"
                else next(
                    (f"{r['ordem']}. {r['nome']}" + (f" ({r['horario']})" if r['horario'] else "")
                     for r in refs_existentes if r["nome"] == nome),
                    nome,
                )
            ),
            key=f"dieta_sel_ref_{email_vinculado}_{versao}",
        )

    modo_nova_ref = (ref_escolhida == "+ Nova refeição")
    if modo_nova_ref:
        with col_ref2:
            sugestao_disp = [
                r for r in REFEICOES_SUGERIDAS if r.lower() not in nomes_refs_lower
            ] or REFEICOES_SUGERIDAS
            ref_modelo = st.selectbox(
                "Sugestão",
                sugestao_disp + ["Outro nome"],
                key=f"dieta_nova_ref_sug_{email_vinculado}_{versao}",
            )
        c_n1, c_n2, c_n3, c_n4 = st.columns([2.2, 1, 0.8, 1.3])
        with c_n1:
            nome_custom = st.text_input(
                "Nome da nova refeição",
                value="" if ref_modelo == "Outro nome" else ref_modelo,
                placeholder="Ex.: Café da Manhã",
                key=f"dieta_nova_ref_nome_{email_vinculado}_{versao}_{ref_modelo}",
            )
        with c_n2:
            horario_novo = st.text_input(
                "Horário",
                placeholder="07:30",
                key=f"dieta_nova_ref_hora_{email_vinculado}_{versao}",
            )
        with c_n3:
            prox_ordem = max([r["ordem"] for r in refs_existentes], default=0) + 1
            ordem_nova = st.number_input(
                "Ordem",
                min_value=1,
                value=prox_ordem,
                step=1,
                key=f"dieta_nova_ref_ordem_{email_vinculado}_{versao}",
            )
        with c_n4:
            st.markdown("<div style='height:28px'></div>", unsafe_allow_html=True)
            if st.button("✅ Criar refeição", key=f"btn_criar_ref_{email_vinculado}_{versao}", use_container_width=True):
                nome_limpo = _limpar_texto(nome_custom)
                if not nome_limpo:
                    st.warning("Informe um nome para a nova refeição.")
                elif nome_limpo.lower() in nomes_refs_lower:
                    st.warning("Já existe uma refeição com esse nome no rascunho. Selecione-a acima ou use outro nome.")
                else:
                    _flush_delta_pendente(df_editor, email_vinculado, df_taco)
                    _registrar_refeicao_e_opcao_rascunho(nome_limpo, int(ordem_nova), _limpar_texto(horario_novo), "Opção 1")
                    st.session_state.dieta_editor_refeicao = nome_limpo
                    st.session_state.dieta_editor_opcao = "Opção 1"
                    st.session_state.dieta_editor_tabela_ctx = None
                    st.session_state.dieta_editor_versao = versao + 1
                    st.rerun()

        refeicao_ativa = _limpar_texto(nome_custom)
        horario_ativo = _limpar_texto(horario_novo)
        ordem_ativa = int(ordem_nova)
        st.session_state.dieta_editor_refeicao = "+ Nova refeição"
        if refeicao_ativa and refeicao_ativa.lower() in nomes_refs_lower:
            st.warning(
                f"A refeição '{nomes_refs_lower[refeicao_ativa.lower()]}' já existe no rascunho. "
                "Selecione-a em 'Refeição em edição' ou informe outro nome."
            )
    else:
        ref_info = next((r for r in refs_existentes if r["nome"] == ref_escolhida), {"ordem": 1, "horario": ""})
        refeicao_ativa = ref_escolhida
        horario_ativo = ref_info["horario"]
        ordem_ativa = ref_info["ordem"]
        st.session_state.dieta_editor_refeicao = refeicao_ativa
        with col_ref2:
            st.markdown("<div style='height:28px'></div>", unsafe_allow_html=True)
            if st.button("🗑️ Excluir refeição", key=f"btn_del_ref_{email_vinculado}_{versao}", use_container_width=True):
                df_base, _ = _flush_delta_pendente(
                    df_editor, email_vinculado, df_taco, ignorar_ref=refeicao_ativa
                )
                st.session_state.dieta_editor_df = normalizar_dieta_df(
                    df_base[df_base["refeicao_nome"] != refeicao_ativa].copy()
                )
                refeicoes_rascunho.pop(refeicao_ativa, None)
                opcoes_rascunho.pop(refeicao_ativa, None)
                st.session_state.dieta_editor_tabela_ctx = None
                restantes = _refeicoes_do_rascunho(st.session_state.dieta_editor_df, refeicoes_rascunho)
                if restantes:
                    prox_ref = restantes[0]["nome"]
                    df_prox = st.session_state.dieta_editor_df[
                        st.session_state.dieta_editor_df["refeicao_nome"] == prox_ref
                    ]
                    ops_prox = _opcoes_da_refeicao_rascunho(df_prox, prox_ref, opcoes_rascunho)
                    st.session_state.dieta_editor_refeicao = prox_ref
                    st.session_state.dieta_editor_opcao = ops_prox[0]
                else:
                    st.session_state.dieta_editor_refeicao = "+ Nova refeição"
                    st.session_state.dieta_editor_opcao = "Opção 1"
                st.session_state.dieta_editor_versao = versao + 1
                st.rerun()

        with st.expander("⚙️ Editar nome, horário e ordem desta refeição", expanded=False):
            c_aj0, c_aj1, c_aj2, c_aj3 = st.columns([2, 1.1, 0.8, 1])
            with c_aj0:
                novo_nome_ref = st.text_input(
                    "Nome da refeição",
                    value=refeicao_ativa,
                    key=f"aj_nome_{email_vinculado}_{refeicao_ativa}_{versao}",
                )
            with c_aj1:
                novo_horario = st.text_input(
                    "Horário",
                    value=horario_ativo,
                    placeholder="07:30",
                    key=f"aj_hora_{email_vinculado}_{refeicao_ativa}_{versao}",
                )
            with c_aj2:
                nova_ordem = st.number_input(
                    "Ordem",
                    min_value=1,
                    value=int(ordem_ativa),
                    step=1,
                    key=f"aj_ord_{email_vinculado}_{refeicao_ativa}_{versao}",
                )
            with c_aj3:
                st.markdown("<div style='height:28px'></div>", unsafe_allow_html=True)
                if st.button("Aplicar", key=f"btn_aj_ref_{email_vinculado}_{refeicao_ativa}_{versao}", use_container_width=True):
                    nome_limpo = _limpar_texto(novo_nome_ref)
                    colisao = (
                        nome_limpo.lower() in nomes_refs_lower
                        and nomes_refs_lower[nome_limpo.lower()] != refeicao_ativa
                    )
                    if not nome_limpo:
                        st.warning("O nome da refeição não pode ficar vazio.")
                    elif colisao:
                        st.warning("Já existe outra refeição com esse nome no rascunho.")
                    else:
                        df_base, _ = _flush_delta_pendente(df_editor, email_vinculado, df_taco)
                        df_atualizado = _renomear_ou_atualizar_refeicao(
                            df_base,
                            refeicao_ativa,
                            nome_limpo,
                            _limpar_texto(novo_horario),
                            int(nova_ordem),
                            refeicoes_rascunho,
                            opcoes_rascunho,
                        )
                        st.session_state.dieta_editor_df = df_atualizado
                        st.session_state.dieta_editor_refeicao = nome_limpo
                        st.session_state.dieta_editor_tabela_ctx = None
                        st.session_state.dieta_editor_versao = versao + 1
                        st.rerun()

    # Se o usuário trocou de refeição pelo selectbox com edições pendentes na tabela anterior, salva no rascunho
    ctx_anterior = st.session_state.get("dieta_editor_tabela_ctx")
    if isinstance(ctx_anterior, dict) and ctx_anterior.get("email") == email_vinculado:
        if _limpar_texto(ctx_anterior.get("refeicao", "")) != refeicao_ativa:
            if ctx_anterior.get("modo_nova_ref") and modo_nova_ref:
                st.session_state.dieta_editor_tabela_ctx = None
            else:
                df_editor, _ = _flush_delta_pendente(df_editor, email_vinculado, df_taco)

    # --- 2. SELECIONAR, CRIAR OU RENOMEAR OPÇÃO DENTRO DA REFEIÇÃO ---
    if modo_nova_ref:
        df_ref_atual = pd.DataFrame(columns=COLUNAS_DIETA_PLANOS)
        opcoes_desta_ref = (
            _opcoes_da_refeicao_rascunho(df_ref_atual, refeicao_ativa, opcoes_rascunho)
            if (refeicao_ativa and refeicao_ativa.lower() not in nomes_refs_lower)
            else ["Opção 1"]
        )
    else:
        df_ref_atual = df_editor[df_editor["refeicao_nome"] == refeicao_ativa].copy()
        opcoes_desta_ref = _opcoes_da_refeicao_rascunho(df_ref_atual, refeicao_ativa, opcoes_rascunho)

    st.markdown("##### 2. Opção de escolha do aluno")
    opcao_salva = _limpar_texto(st.session_state.get("dieta_editor_opcao", "Opção 1"))
    if opcao_salva not in opcoes_desta_ref:
        opcao_salva = opcoes_desta_ref[0]

    c_op1, c_op2, c_op3 = st.columns([2, 1, 1])
    with c_op1:
        opcao_ativa = st.selectbox(
            "Opção em edição",
            opcoes_desta_ref,
            index=opcoes_desta_ref.index(opcao_salva),
            key=f"dieta_sel_op_{email_vinculado}_{refeicao_ativa or '__nova__'}_{versao}",
        )
        st.session_state.dieta_editor_opcao = opcao_ativa

    # Se o usuário trocou de opção pelo selectbox com edições pendentes, salva no rascunho
    ctx_anterior = st.session_state.get("dieta_editor_tabela_ctx")
    if isinstance(ctx_anterior, dict) and ctx_anterior.get("email") == email_vinculado:
        if (
            _limpar_texto(ctx_anterior.get("refeicao", "")) == refeicao_ativa
            and _limpar_texto(ctx_anterior.get("opcao", "")) != opcao_ativa
        ):
            df_editor, flushed_op = _flush_delta_pendente(df_editor, email_vinculado, df_taco)
            if flushed_op and not modo_nova_ref:
                df_ref_atual = df_editor[df_editor["refeicao_nome"] == refeicao_ativa].copy()

    with c_op2:
        st.markdown("<div style='height:28px'></div>", unsafe_allow_html=True)
        if st.button("➕ Nova opção", key=f"btn_nova_op_{email_vinculado}_{refeicao_ativa}_{versao}", use_container_width=True):
            if modo_nova_ref and not refeicao_ativa:
                st.warning("Informe o nome da nova refeição antes de criar opções.")
            elif modo_nova_ref and refeicao_ativa.lower() in nomes_refs_lower:
                st.warning("Já existe uma refeição com esse nome. Selecione-a acima ou escolha outro nome.")
            else:
                _flush_delta_pendente(df_editor, email_vinculado, df_taco)
                proxima_op = _proxima_opcao_nome(opcoes_desta_ref)
                _registrar_refeicao_e_opcao_rascunho(refeicao_ativa, ordem_ativa, horario_ativo, opcao_ativa)
                _registrar_refeicao_e_opcao_rascunho(refeicao_ativa, ordem_ativa, horario_ativo, proxima_op)
                st.session_state.dieta_editor_refeicao = refeicao_ativa
                st.session_state.dieta_editor_opcao = proxima_op
                st.session_state.dieta_editor_tabela_ctx = None
                st.session_state.dieta_editor_versao = versao + 1
                st.rerun()
    with c_op3:
        st.markdown("<div style='height:28px'></div>", unsafe_allow_html=True)
        pode_excluir_op = len(opcoes_desta_ref) > 1
        if st.button("🗑️ Remover opção", key=f"btn_del_op_{email_vinculado}_{refeicao_ativa}_{versao}", disabled=not pode_excluir_op, use_container_width=True):
            df_base, _ = _flush_delta_pendente(
                df_editor, email_vinculado, df_taco, ignorar_ref=refeicao_ativa, ignorar_op=opcao_ativa
            )
            st.session_state.dieta_editor_df = normalizar_dieta_df(
                df_base[
                    ~((df_base["refeicao_nome"] == refeicao_ativa) & (df_base["opcao_nome"] == opcao_ativa))
                ].copy()
            )
            restantes_ops = [o for o in opcoes_desta_ref if o != opcao_ativa]
            opcoes_rascunho[refeicao_ativa] = restantes_ops or ["Opção 1"]
            st.session_state.dieta_editor_opcao = opcoes_rascunho[refeicao_ativa][0]
            st.session_state.dieta_editor_tabela_ctx = None
            st.session_state.dieta_editor_versao = versao + 1
            st.rerun()

    with st.expander("✏️ Renomear opção atual", expanded=False):
        c_rop1, c_rop2 = st.columns([3, 1])
        with c_rop1:
            novo_nome_op = st.text_input(
                "Nome da opção",
                value=opcao_ativa,
                placeholder="Ex.: Opção 2 (Prática)",
                key=f"renomear_op_nome_{email_vinculado}_{refeicao_ativa}_{opcao_ativa}_{versao}",
            )
        with c_rop2:
            st.markdown("<div style='height:28px'></div>", unsafe_allow_html=True)
            if st.button("Aplicar nome", key=f"btn_renomear_op_{email_vinculado}_{refeicao_ativa}_{opcao_ativa}_{versao}", use_container_width=True):
                op_limpa = _limpar_texto(novo_nome_op)
                colisao_op = any(o.lower() == op_limpa.lower() and o != opcao_ativa for o in opcoes_desta_ref)
                if modo_nova_ref and not refeicao_ativa:
                    st.warning("Informe o nome da refeição antes de renomear a opção.")
                elif modo_nova_ref and refeicao_ativa.lower() in nomes_refs_lower:
                    st.warning("Já existe uma refeição com esse nome. Selecione-a acima ou escolha outro nome.")
                elif not op_limpa:
                    st.warning("Informe um nome válido para a opção.")
                elif colisao_op:
                    st.warning("Já existe outra opção com esse nome nesta refeição.")
                else:
                    df_base, _ = _flush_delta_pendente(df_editor, email_vinculado, df_taco)
                    _registrar_refeicao_e_opcao_rascunho(refeicao_ativa, ordem_ativa, horario_ativo, opcao_ativa)
                    st.session_state.dieta_editor_df = _renomear_opcao_refeicao(
                        df_base, refeicao_ativa, opcao_ativa, op_limpa, opcoes_rascunho
                    )
                    st.session_state.dieta_editor_refeicao = refeicao_ativa
                    st.session_state.dieta_editor_opcao = op_limpa
                    st.session_state.dieta_editor_tabela_ctx = None
                    st.session_state.dieta_editor_versao = versao + 1
                    st.rerun()

    # Botão extra se estiver editando opção secundária vazia e já houver opção base com itens
    op_base_nome = "Opção 1" if "Opção 1" in opcoes_desta_ref else opcoes_desta_ref[0]
    df_op1 = df_ref_atual[df_ref_atual["opcao_nome"] == op_base_nome].copy()
    df_op_atual = df_ref_atual[df_ref_atual["opcao_nome"] == opcao_ativa].copy()
    if opcao_ativa != op_base_nome and not df_op1.empty and df_op_atual.empty:
        if st.button(
            f"📋 Copiar itens da {op_base_nome} como base",
            key=f"btn_duplicar_op1_{email_vinculado}_{refeicao_ativa}_{opcao_ativa}_{versao}",
        ):
            df_base, _ = _flush_delta_pendente(df_editor, email_vinculado, df_taco)
            df_ref_base = df_base[df_base["refeicao_nome"] == refeicao_ativa]
            copia = df_ref_base[df_ref_base["opcao_nome"] == op_base_nome].copy()
            copia["opcao_nome"] = opcao_ativa
            _registrar_refeicao_e_opcao_rascunho(refeicao_ativa, ordem_ativa, horario_ativo, opcao_ativa)
            st.session_state.dieta_editor_df = normalizar_dieta_df(pd.concat([df_base, copia], ignore_index=True))
            st.session_state.dieta_editor_tabela_ctx = None
            st.session_state.dieta_editor_versao = versao + 1
            st.rerun()

    # --- 3. TABELA EDITÁVEL DA OPÇÃO ATUAL ---
    tabela_base = _preparar_tabela_editor_opcao(df_op_atual, indice_taco)
    opcoes_alimento_tabela = _opcoes_alimentos_editor(df_taco, tabela_base)
    editor_key = f"data_editor_dieta_{email_vinculado}_{refeicao_ativa or '__nova__'}_{opcao_ativa}_{versao}"
    edited_slice = st.data_editor(
        tabela_base,
        key=editor_key,
        num_rows="dynamic",
        use_container_width=True,
        hide_index=True,
        column_config={
            "alimento": st.column_config.SelectboxColumn("Alimento", options=opcoes_alimento_tabela, width="medium"),
            "medida": st.column_config.TextColumn("Medida", disabled=True, width="small"),
            "gramas": st.column_config.NumberColumn("Qtd (g)", min_value=1.0, step=5.0, format="%.1f", default=100.0),
            "grupo": st.column_config.TextColumn("Grupo", disabled=True),
            "kcal": st.column_config.NumberColumn("Kcal", disabled=True, format="%.0f"),
            "prot": st.column_config.NumberColumn("Prot (g)", disabled=True, format="%.1f"),
            "carb": st.column_config.NumberColumn("Carb (g)", disabled=True, format="%.1f"),
            "gord": st.column_config.NumberColumn("Gord (g)", disabled=True, format="%.1f"),
            "observacoes": st.column_config.TextColumn("Observações", width="medium"),
        },
    )

    # Salva contexto do data_editor ativo para preservar edições em qualquer troca/botão
    nome_alvo_valido = (not modo_nova_ref) or (bool(refeicao_ativa) and refeicao_ativa.lower() not in nomes_refs_lower)
    if nome_alvo_valido:
        st.session_state.dieta_editor_tabela_ctx = {
            "editor_key": editor_key,
            "email": email_vinculado,
            "refeicao": refeicao_ativa,
            "opcao": opcao_ativa,
            "horario": horario_ativo,
            "ordem": ordem_ativa,
            "modo_nova_ref": bool(modo_nova_ref),
            "tabela_base": tabela_base.copy(),
        }
    else:
        st.session_state.dieta_editor_tabela_ctx = None

    df_slice_recalc = recalcular_macros_df(
        dataframe_com_colunas(edited_slice, COLUNAS_DIETA_PLANOS).assign(
            email_aluno=email_vinculado,
            refeicao_ordem=ordem_ativa,
            refeicao_nome=refeicao_ativa or "Nova refeição",
            horario=horario_ativo,
            opcao_nome=opcao_ativa,
        ),
        df_taco,
    )
    totais_op_atual = resumir_macros(df_slice_recalc)
    c_tot_txt, c_tot_btn = st.columns([2.6, 1.4])
    with c_tot_txt:
        if opcao_ativa != op_base_nome and not df_op1.empty:
            totais_op1 = resumir_macros(df_op1)
            st.caption(
                f"**{opcao_ativa}:** {_formatar_numero_br(totais_op_atual['kcal'], 0)} kcal · "
                f"P {_formatar_numero_br(totais_op_atual['prot'], 1)}g · "
                f"C {_formatar_numero_br(totais_op_atual['carb'], 1)}g · "
                f"G {_formatar_numero_br(totais_op_atual['gord'], 1)}g  |  "
                f"**Referência ({op_base_nome}):** {_formatar_numero_br(totais_op1['kcal'], 0)} kcal · "
                f"P {_formatar_numero_br(totais_op1['prot'], 1)}g · "
                f"C {_formatar_numero_br(totais_op1['carb'], 1)}g · "
                f"G {_formatar_numero_br(totais_op1['gord'], 1)}g"
            )
        else:
            st.caption(
                f"**Total da {opcao_ativa}:** {_formatar_numero_br(totais_op_atual['kcal'], 0)} kcal · "
                f"P {_formatar_numero_br(totais_op_atual['prot'], 1)}g · "
                f"C {_formatar_numero_br(totais_op_atual['carb'], 1)}g · "
                f"G {_formatar_numero_br(totais_op_atual['gord'], 1)}g"
            )
    with c_tot_btn:
        if st.button(
            "🔄 Aplicar edições da tabela",
            key=f"btn_aplicar_tabela_{email_vinculado}_{refeicao_ativa or '__nova__'}_{opcao_ativa}_{versao}",
            use_container_width=True,
        ):
            if modo_nova_ref and not refeicao_ativa:
                st.warning("Informe o nome da nova refeição antes de aplicar os itens.")
            elif modo_nova_ref and refeicao_ativa.lower() in nomes_refs_lower:
                st.warning("Já existe uma refeição com esse nome. Selecione-a acima ou escolha outro nome.")
            else:
                df_atualizado = _mesclar_slice_no_editor(
                    df_editor, refeicao_ativa, horario_ativo, ordem_ativa, opcao_ativa,
                    email_vinculado, edited_slice, df_taco,
                )
                _registrar_refeicao_e_opcao_rascunho(refeicao_ativa, ordem_ativa, horario_ativo, opcao_ativa)
                st.session_state.dieta_editor_df = df_atualizado
                st.session_state.dieta_editor_refeicao = refeicao_ativa
                st.session_state.dieta_editor_opcao = opcao_ativa
                st.session_state.dieta_editor_tabela_ctx = None
                st.session_state.dieta_editor_versao = versao + 1
                st.rerun()

    if _delta_tem_alteracoes(st.session_state.get(editor_key)):
        st.caption(
            "Edições na tabela detectadas — clique em **🔄 Aplicar edições da tabela** para atualizar os macros nas colunas "
            "(ao adicionar alimento, trocar de refeição/opção ou salvar, as edições também são aplicadas automaticamente)."
        )

    # --- 4. ADICIONAR ALIMENTO + CALCULADORA DE SUBSTITUIÇÃO TACO ---
    st.markdown("##### 3. Adicionar alimento (Tabela TACO)")
    c_add1, c_add2 = st.columns([1, 2])
    with c_add1:
        grupos_busca = ["Todos"] + sorted(df_taco["grupo"].dropna().unique().tolist())
        grupo_add = st.selectbox("Grupo", grupos_busca, key=f"dieta_add_grupo_{email_vinculado}")
    df_opcoes_alimento = df_taco if grupo_add == "Todos" else df_taco[df_taco["grupo"] == grupo_add]
    nomes_alimentos = df_opcoes_alimento["alimento"].tolist()
    with c_add2:
        alimento_sel = st.selectbox(
            "Alimento (TACO)",
            nomes_alimentos,
            format_func=lambda n: (
                f"{n} ({_formatar_numero_br(indice_taco[n.lower()]['kcal_100g'], 0)} kcal / "
                f"P:{_formatar_numero_br(indice_taco[n.lower()]['prot_100g'], 1)} "
                f"C:{_formatar_numero_br(indice_taco[n.lower()]['carb_100g'], 1)} "
                f"G:{_formatar_numero_br(indice_taco[n.lower()]['gord_100g'], 1)})"
                if n.lower() in indice_taco else n
            ),
            key=f"dieta_add_alimento_{email_vinculado}",
        )

    info_al_sel = indice_taco.get(str(alimento_sel or "").lower(), {})
    al_tem_unidade = tem_unidade_caseira(info_al_sel)
    g_por_un = float(info_al_sel.get("gramas_unidade", 0.0) or 0.0) if al_tem_unidade else 0.0
    passo_un = passo_unidade_alimento(info_al_sel) if al_tem_unidade else 1.0
    un_singular = _limpar_texto(info_al_sel.get("unidade_nome", ""))
    un_plural = _limpar_texto(info_al_sel.get("unidade_plural", "")) or pluralizar_unidade(un_singular)

    chave_gramas = f"dieta_add_gramas_{email_vinculado}"
    chave_unidades = f"dieta_add_unidades_{email_vinculado}"
    chave_modo = f"dieta_add_modo_{email_vinculado}"
    chave_ultimo_al = f"dieta_add_ultimo_al_{email_vinculado}"

    al_atual_norm = _limpar_texto(alimento_sel).lower()
    if st.session_state.get(chave_ultimo_al) != al_atual_norm:
        st.session_state[chave_ultimo_al] = al_atual_norm
        if al_tem_unidade:
            un_padrao = 2.0 if (g_por_un <= 60.0 and passo_un >= 1.0) else 1.0
            st.session_state[chave_modo] = "Unidade"
            st.session_state[chave_unidades] = float(un_padrao)
            st.session_state[chave_gramas] = round(float(un_padrao) * g_por_un, 1)
        else:
            st.session_state[chave_gramas] = 100.0
    else:
        if chave_gramas not in st.session_state:
            st.session_state[chave_gramas] = 100.0
        if al_tem_unidade and chave_unidades not in st.session_state:
            un_ini = max(passo_un, round((float(st.session_state[chave_gramas]) / g_por_un) / passo_un) * passo_un)
            st.session_state[chave_unidades] = float(un_ini)
        if al_tem_unidade and chave_modo not in st.session_state:
            st.session_state[chave_modo] = "Unidade"

    # Calculadora de equivalência TACO para substituir alimentos da opção base
    if not df_op1.empty and info_al_sel:
        with st.expander(f"⚖️ Calcular quantidade equivalente à {op_base_nome} pela TACO", expanded=(opcao_ativa != op_base_nome)):
            itens_op1 = df_op1["alimento"].tolist()
            c_eq1, c_eq2, c_eq3 = st.columns([2, 1.3, 1.2])
            with c_eq1:
                idx_ref_eq = st.selectbox(
                    f"Substituindo qual item da {op_base_nome}?",
                    list(range(len(itens_op1))),
                    format_func=lambda i: (
                        f"{itens_op1[i]} ("
                        f"{formatar_quantidade_alimento(indice_taco.get(_limpar_texto(itens_op1[i]).lower()), df_op1.iloc[i]['gramas'])})"
                    ),
                    key=f"dieta_eq_item_{email_vinculado}_{refeicao_ativa}_{versao}",
                )
            with c_eq2:
                criterio_eq = st.selectbox(
                    "Equiparar por:",
                    ["auto", "proteina", "carboidrato", "gordura", "calorias"],
                    format_func=lambda c: {
                        "auto": "Auto (macro do grupo)",
                        "proteina": "Proteína (g)",
                        "carboidrato": "Carboidrato (g)",
                        "gordura": "Gordura (g)",
                        "calorias": "Calorias (kcal)",
                    }[c],
                    key=f"dieta_eq_criterio_{email_vinculado}",
                )
            with c_eq3:
                st.markdown("<div style='height:28px'></div>", unsafe_allow_html=True)
                if st.button("⚖️ Calcular", key=f"btn_calc_eq_{email_vinculado}_{refeicao_ativa}_{versao}", use_container_width=True):
                    row_orig_op1 = df_op1.iloc[int(idx_ref_eq)]
                    nome_orig_op1 = _limpar_texto(row_orig_op1.get("alimento", "")).lower()
                    gramas_orig_op1 = float(row_orig_op1.get("gramas", 100.0) or 100.0)
                    info_orig = indice_taco.get(nome_orig_op1)
                    if info_orig is None:
                        fator_100 = 100.0 / gramas_orig_op1 if gramas_orig_op1 > 0 else 1.0
                        info_orig = {
                            "grupo": row_orig_op1.get("grupo", ""),
                            "kcal_100g": float(row_orig_op1.get("kcal", 0.0) or 0.0) * fator_100,
                            "prot_100g": float(row_orig_op1.get("prot", 0.0) or 0.0) * fator_100,
                            "carb_100g": float(row_orig_op1.get("carb", 0.0) or 0.0) * fator_100,
                            "gord_100g": float(row_orig_op1.get("gord", 0.0) or 0.0) * fator_100,
                        }
                    gramas_sug = float(calcular_gramas_equivalentes(
                        info_orig, gramas_orig_op1, info_al_sel, criterio=criterio_eq
                    ))
                    st.session_state[chave_gramas] = gramas_sug
                    if al_tem_unidade and g_por_un > 0:
                        un_sug = max(passo_un, round((gramas_sug / g_por_un) / passo_un) * passo_un)
                        st.session_state[chave_unidades] = float(un_sug)
                    st.rerun()

    modo_entrada = "Gramas"
    if al_tem_unidade:
        modo_entrada = st.radio(
            f"Informar quantidade ({un_singular} = {_formatar_gramas(g_por_un)}):",
            ["Unidade", "Gramas"],
            horizontal=True,
            key=chave_modo,
        )

    c_q1, c_q2, c_q3 = st.columns([1.1, 1.9, 1.2])
    with c_q1:
        if al_tem_unidade and modo_entrada == "Unidade":
            qtd_un = st.number_input(
                f"Qtd ({un_plural})",
                min_value=float(passo_un),
                step=float(passo_un),
                format="%.1f" if passo_un < 1.0 else "%.0f",
                key=chave_unidades,
            )
            gramas_add = round(float(qtd_un) * g_por_un, 1)
            st.session_state[chave_gramas] = gramas_add
        else:
            gramas_add = float(st.number_input("Quantidade (g)", min_value=1.0, step=5.0, key=chave_gramas))
            if al_tem_unidade and g_por_un > 0:
                st.session_state[chave_unidades] = float(
                    max(passo_un, round((gramas_add / g_por_un) / passo_un) * passo_un)
                )
    with c_q2:
        obs_add = st.text_input("Observação (opcional)", placeholder="Ex.: pesar cozido / sem óleo", key=f"dieta_add_obs_{email_vinculado}")
    with c_q3:
        st.markdown("<div style='height:28px'></div>", unsafe_allow_html=True)
        if st.button(f"➕ Incluir na {opcao_ativa}", key=f"btn_add_alimento_{email_vinculado}_{versao}", use_container_width=True):
            if modo_nova_ref and not refeicao_ativa:
                st.warning("Informe o nome da nova refeição antes de incluir alimentos.")
            elif modo_nova_ref and refeicao_ativa.lower() in nomes_refs_lower:
                st.warning("Já existe uma refeição com esse nome. Selecione-a acima ou escolha outro nome.")
            else:
                df_atualizado = _mesclar_slice_no_editor(
                    df_editor, refeicao_ativa, horario_ativo, ordem_ativa, opcao_ativa,
                    email_vinculado, edited_slice, df_taco,
                )
                macros_item = calcular_macros_alimento(info_al_sel, gramas_add) if info_al_sel else {"kcal": 0.0, "prot": 0.0, "carb": 0.0, "gord": 0.0}
                nova_linha = pd.DataFrame([{
                    "email_aluno": email_vinculado,
                    "refeicao_ordem": int(ordem_ativa),
                    "refeicao_nome": refeicao_ativa,
                    "horario": horario_ativo,
                    "opcao_nome": opcao_ativa,
                    "alimento": alimento_sel,
                    "gramas": round(float(gramas_add), 1),
                    "grupo": _limpar_texto(info_al_sel.get("grupo", "")),
                    "kcal": macros_item["kcal"],
                    "prot": macros_item["prot"],
                    "carb": macros_item["carb"],
                    "gord": macros_item["gord"],
                    "observacoes": _limpar_texto(obs_add),
                    "atualizado_em": agora_brasilia().strftime("%d/%m/%Y %H:%M"),
                }])
                _registrar_refeicao_e_opcao_rascunho(refeicao_ativa, ordem_ativa, horario_ativo, opcao_ativa)
                st.session_state.dieta_editor_df = normalizar_dieta_df(pd.concat([df_atualizado, nova_linha], ignore_index=True))
                st.session_state.dieta_editor_refeicao = refeicao_ativa
                st.session_state.dieta_editor_opcao = opcao_ativa
                st.session_state.dieta_editor_tabela_ctx = None
                st.session_state.dieta_editor_versao = versao + 1
                st.rerun()

    if info_al_sel:
        prev = calcular_macros_alimento(info_al_sel, gramas_add)
        porcao_prev_txt = formatar_quantidade_alimento(info_al_sel, gramas_add, incluir_gramas=True)
        st.caption(
            f"Prévia da porção ({porcao_prev_txt}): "
            f"**{_formatar_numero_br(prev['kcal'], 0)} kcal** · "
            f"P {_formatar_numero_br(prev['prot'], 1)}g · "
            f"C {_formatar_numero_br(prev['carb'], 1)}g · "
            f"G {_formatar_numero_br(prev['gord'], 1)}g"
        )

    st.divider()
    c_save, c_close = st.columns([2, 1])
    with c_save:
        st.markdown('<div class="btn-primary">', unsafe_allow_html=True)
        if st.button("💾 SALVAR DIETA DO ALUNO", key=f"btn_salvar_dieta_{email_vinculado}", use_container_width=True):
            if refeicao_ativa and not (modo_nova_ref and refeicao_ativa.lower() in nomes_refs_lower):
                df_final = _mesclar_slice_no_editor(
                    df_editor, refeicao_ativa, horario_ativo, ordem_ativa, opcao_ativa,
                    email_vinculado, edited_slice, df_taco,
                )
            else:
                df_final = df_editor
            _salvar_dieta_aluno_planilha(email_vinculado, df_final, df_taco, conn, ler_sem_cache, limpar_cache)
            st.session_state[f"editar_dieta_{email_vinculado}"] = False
            _limpar_estado_editor_dieta()
            st.session_state.dieta_confirmacao = f"Dieta de {nome_aluno} salva com sucesso!"
            st.rerun()
        st.markdown("</div>", unsafe_allow_html=True)
    with c_close:
        if st.button("Fechar editor", key=f"btn_fechar_editor_dieta_{email_vinculado}", use_container_width=True):
            st.session_state[f"editar_dieta_{email_vinculado}"] = False
            _limpar_estado_editor_dieta()
            st.rerun()


def render_secao_dieta_coach(
    email_vinculado: str,
    nome_sel: str,
    df_alunos_coach: pd.DataFrame,
    conn,
    ler_sem_cache,
    limpar_cache,
):
    """Renderiza visualização, montador com TACO, modelos e cópia de dieta na ficha do aluno."""
    st.markdown("### 🥗 Dieta e Macros")
    confirmacao = st.session_state.pop("dieta_confirmacao", None)
    if confirmacao:
        st.success(confirmacao)
        st.toast(confirmacao, icon="🥗")

    try:
        df_todos_planos = normalizar_dieta_df(ler_aba_opcional(ABA_DIETA_PLANOS, COLUNAS_DIETA_PLANOS, ler_sem_cache))
        df_aluno = df_todos_planos[df_todos_planos["email_aluno"] == email_vinculado].copy()

        if df_aluno.empty:
            st.info("Nenhum plano alimentar cadastrado para este aluno.")
        else:
            indice_visual = _carregar_indice_para_dieta(df_aluno, ler_sem_cache)
            resumo_base = _resumo_plano_base(df_aluno)
            c1, c2, c3, c4 = st.columns(4)
            c1.metric("Calorias (Opção 1)", f"{_formatar_numero_br(resumo_base['kcal'], 0)} kcal")
            c2.metric("Proteína", f"{_formatar_numero_br(resumo_base['prot'], 1)} g")
            c3.metric("Carboidrato", f"{_formatar_numero_br(resumo_base['carb'], 1)} g")
            c4.metric("Gordura", f"{_formatar_numero_br(resumo_base['gord'], 1)} g")

            for idx_ref, ref in enumerate(_refeicoes_ordenadas(df_aluno)):
                df_ref = df_aluno[df_aluno["refeicao_nome"] == ref["nome"]]
                opcoes = _opcoes_ordenadas(df_ref["opcao_nome"].tolist())
                hora_txt = f" ({ref['horario']})" if ref["horario"] else ""
                with st.expander(f"🍽️ {ref['ordem']}. {ref['nome']}{hora_txt} · {len(opcoes)} opção(ões)", expanded=(idx_ref == 0)):
                    for op in opcoes:
                        df_op = df_ref[df_ref["opcao_nome"] == op].copy()
                        m_op = resumir_macros(df_op)
                        st.markdown(
                            f"**{html.escape(op)}** — {_formatar_numero_br(m_op['kcal'], 0)} kcal "
                            f"(P: {_formatar_numero_br(m_op['prot'], 1)}g · "
                            f"C: {_formatar_numero_br(m_op['carb'], 1)}g · "
                            f"G: {_formatar_numero_br(m_op['gord'], 1)}g)"
                        )
                        df_op["Medida"] = [
                            formatar_quantidade_alimento(
                                indice_visual.get(_limpar_texto(al).lower()), g, incluir_gramas=False
                            )
                            for al, g in zip(df_op["alimento"].tolist(), df_op["gramas"].tolist())
                        ]
                        st.dataframe(
                            df_op[["alimento", "Medida", "gramas", "kcal", "prot", "carb", "gord", "observacoes"]].rename(columns={
                                "alimento": "Alimento",
                                "gramas": "Qtd (g)",
                                "kcal": "Kcal",
                                "prot": "Prot",
                                "carb": "Carb",
                                "gord": "Gord",
                                "observacoes": "Obs.",
                            }),
                            hide_index=True,
                            use_container_width=True,
                        )

        chave_editar = f"editar_dieta_{email_vinculado}"
        chave_extras = f"extras_dieta_{email_vinculado}"
        col_b1, col_b2 = st.columns(2)
        with col_b1:
            aberto_ed = st.session_state.get(chave_editar, False)
            if st.button(
                "Fechar editor de dieta" if aberto_ed else ("✏️ Editar dieta" if not df_aluno.empty else "➕ Criar dieta"),
                key=f"btn_toggle_editar_dieta_{email_vinculado}",
                use_container_width=True,
            ):
                if not aberto_ed:
                    _carregar_editor_para_aluno(email_vinculado, df_aluno)
                else:
                    _limpar_estado_editor_dieta()
                st.session_state[chave_editar] = not aberto_ed
                st.rerun()
        with col_b2:
            aberto_ex = st.session_state.get(chave_extras, False)
            if st.button(
                "Ocultar modelos e TACO" if aberto_ex else "📂 Modelos / Copiar / TACO",
                key=f"btn_toggle_extras_dieta_{email_vinculado}",
                use_container_width=True,
            ):
                st.session_state[chave_extras] = not aberto_ex
                st.rerun()

        extras_abertos = st.session_state.get(chave_extras, False)
        editor_aberto = st.session_state.get(chave_editar, False)
        df_extras = None
        df_taco = None
        if extras_abertos or editor_aberto:
            df_extras = ler_aba_opcional(ABA_ALIMENTOS_EXTRAS, COLUNAS_ALIMENTOS_EXTRAS, ler_sem_cache)
            df_taco = carregar_tabela_alimentos(df_extras)

        if extras_abertos:
            df_modelos = ler_aba_opcional(ABA_DIETA_MODELOS, COLUNAS_DIETA_MODELOS, ler_sem_cache)
            tab_mod, tab_cop, tab_taco = st.tabs(["Modelos", "Copiar de aluno", "Tabela TACO & Alimentos"])
            with tab_mod:
                _render_aba_modelos_dieta(
                    df_modelos, df_aluno, email_vinculado, df_taco, conn, ler_sem_cache, limpar_cache
                )
            with tab_cop:
                _render_aba_copiar_dieta(
                    df_todos_planos, df_alunos_coach, email_vinculado, df_taco, conn, ler_sem_cache, limpar_cache
                )
            with tab_taco:
                _render_aba_tabela_taco(df_taco, df_extras, email_vinculado, conn, ler_sem_cache, limpar_cache)

        if editor_aberto:
            if st.session_state.get("dieta_editor_email") != email_vinculado:
                _carregar_editor_para_aluno(email_vinculado, df_aluno)
            st.divider()
            st.markdown(f"#### ✏️ Montador de dieta: {html.escape(nome_sel)}")
            _render_editor_dieta_coach(email_vinculado, nome_sel, df_taco, conn, ler_sem_cache, limpar_cache)

    except Exception as e:
        if erro_quota_google(e):
            st.warning("O Google Sheets está temporariamente ocupado. Aguarde cerca de um minuto e tente novamente.")
        else:
            st.warning(f"Não foi possível carregar o plano alimentar: {e}")


def render_aba_dieta_aluno(email_aluno: str, ler_sem_cache):
    """Área do atleta: visualização das refeições com escolha de opções e cálculo dinâmico de macros."""
    st.markdown(
        "<h2 style='font-family:Space Grotesk;font-size:1.8rem;font-weight:900;line-height:1;margin-bottom:14px;'>"
        "SUA <span style='color:#F9C03D;'>DIETA</span></h2>",
        unsafe_allow_html=True,
    )
    email_norm = str(email_aluno or "").strip().lower()
    try:
        df_planos = normalizar_dieta_df(ler_aba_opcional(ABA_DIETA_PLANOS, COLUNAS_DIETA_PLANOS, ler_sem_cache))
    except Exception as e:
        if erro_quota_google(e):
            st.warning("O Google Sheets está temporariamente ocupado. Aguarde cerca de um minuto e tente novamente.")
        else:
            st.warning(f"Não foi possível carregar sua dieta agora: {e}")
        return

    df_aluno = df_planos[df_planos["email_aluno"] == email_norm].copy()
    if df_aluno.empty:
        st.info("Seu plano alimentar ainda não foi cadastrado pelo coach.")
        return

    indice_taco_aluno = _carregar_indice_para_dieta(df_aluno, ler_sem_cache)
    refeicoes = _refeicoes_ordenadas(df_aluno)

    # Calcula os totais com base nas escolhas atuais em st.session_state
    partes_escolhidas = []
    escolhas_por_refeicao = {}
    for ref in refeicoes:
        df_ref = df_aluno[df_aluno["refeicao_nome"] == ref["nome"]]
        opcoes = _opcoes_ordenadas(df_ref["opcao_nome"].tolist())
        chave_escolha = f"dieta_escolha_{email_norm}_{ref['nome']}"
        escolha = st.session_state.get(chave_escolha, opcoes[0])
        if escolha not in opcoes:
            escolha = opcoes[0]
        escolhas_por_refeicao[ref["nome"]] = (opcoes, escolha, chave_escolha)
        partes_escolhidas.append(df_ref[df_ref["opcao_nome"] == escolha])

    macros_escolhidos = resumir_macros(pd.concat(partes_escolhidas, ignore_index=True))
    macros_base = _resumo_plano_base(df_aluno)

    st.markdown(f"""
        <div class='stat-row-4'>
            <div class='stat-box'>
                <div class='stat-val' style='color:#F9C03D;'>{_formatar_numero_br(macros_escolhidos['kcal'], 0)}</div>
                <div class='stat-lbl'>Kcal Hoje</div>
            </div>
            <div class='stat-box'>
                <div class='stat-val'>{_formatar_numero_br(macros_escolhidos['prot'], 0)}g</div>
                <div class='stat-lbl'>Proteína</div>
            </div>
            <div class='stat-box'>
                <div class='stat-val'>{_formatar_numero_br(macros_escolhidos['carb'], 0)}g</div>
                <div class='stat-lbl'>Carbo</div>
            </div>
            <div class='stat-box'>
                <div class='stat-val'>{_formatar_numero_br(macros_escolhidos['gord'], 0)}g</div>
                <div class='stat-lbl'>Gordura</div>
            </div>
        </div>
    """, unsafe_allow_html=True)
    st.caption(
        f"Base do plano (Opção 1): {_formatar_numero_br(macros_base['kcal'], 0)} kcal · "
        f"P {_formatar_numero_br(macros_base['prot'], 0)}g · "
        f"C {_formatar_numero_br(macros_base['carb'], 0)}g · "
        f"G {_formatar_numero_br(macros_base['gord'], 0)}g"
    )

    for ref in refeicoes:
        df_ref = df_aluno[df_aluno["refeicao_nome"] == ref["nome"]]
        opcoes, escolha, chave_escolha = escolhas_por_refeicao[ref["nome"]]
        df_op = df_ref[df_ref["opcao_nome"] == escolha]
        m_op = resumir_macros(df_op)
        hora_badge = f" · {html.escape(ref['horario'])}" if ref["horario"] else ""

        st.markdown(
            f"<div style='margin:14px 0 6px;display:flex;justify-content:space-between;align-items:baseline;flex-wrap:wrap;gap:6px;'>"
            f"<span style='font-family:Space Grotesk;font-weight:800;font-size:1.05rem;color:#F9C03D;'>"
            f"🍽️ {html.escape(ref['nome'])}{hora_badge}</span>"
            f"<span style='font-family:Inter;font-size:11px;color:#999;'>"
            f"{_formatar_numero_br(m_op['kcal'], 0)} kcal · "
            f"P {_formatar_numero_br(m_op['prot'], 0)}g · "
            f"C {_formatar_numero_br(m_op['carb'], 0)}g · "
            f"G {_formatar_numero_br(m_op['gord'], 0)}g</span></div>",
            unsafe_allow_html=True,
        )

        if len(opcoes) > 1:
            st.radio(
                f"Opção para {ref['nome']}",
                opcoes,
                index=opcoes.index(escolha),
                horizontal=True,
                key=chave_escolha,
                label_visibility="collapsed",
            )

        linhas_html = []
        for _, item in df_op.iterrows():
            al_limpo = _limpar_texto(item.get("alimento", ""))
            al_txt = html.escape(al_limpo)
            qtd_txt = html.escape(
                formatar_quantidade_alimento(
                    indice_taco_aluno.get(al_limpo.lower()),
                    item.get("gramas", 0),
                    incluir_gramas=True,
                )
            )
            obs_txt = _limpar_texto(item.get("observacoes", ""))
            obs_html = f"<div class='pr-data' style='color:#888;'>{html.escape(obs_txt)}</div>" if obs_txt else ""
            macros_txt = (
                f"{_formatar_numero_br(item.get('kcal', 0), 0)} kcal · "
                f"P {_formatar_numero_br(item.get('prot', 0), 1)}g · "
                f"C {_formatar_numero_br(item.get('carb', 0), 1)}g · "
                f"G {_formatar_numero_br(item.get('gord', 0), 1)}g"
            )
            linhas_html.append(
                f"<div class='pr-row'>"
                f"<div><div class='pr-nome'>{al_txt}</div>"
                f"<div class='pr-data' style='color:#777;'>{macros_txt}</div>{obs_html}</div>"
                f"<div class='pr-carga'>{qtd_txt}</div>"
                f"</div>"
            )

        st.markdown(
            "<div style='background:rgba(18,17,17,0.95);border:1px solid rgba(255,255,255,0.06);"
            "border-radius:14px;overflow:hidden;margin-bottom:8px;'>"
            + "".join(linhas_html)
            + "</div>",
            unsafe_allow_html=True,
        )
