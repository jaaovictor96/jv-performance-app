"""Módulo de prescrição de dieta (Coach), escolha de opções (Aluno) e base TACO."""

from __future__ import annotations

import html
import re

import pandas as pd
import streamlit as st

from montador import dataframe_com_colunas, ler_aba_opcional
from taco_base import (
    GRUPOS_ALIMENTOS,
    calcular_gramas_equivalentes,
    calcular_macros_alimento,
    carregar_tabela_alimentos,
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
    "alimento", "grupo", "kcal_100g", "prot_100g", "carb_100g", "gord_100g", "criado_em",
]
COLUNAS_DIETA_MODELOS = [
    "modelo_nome", "refeicao_ordem", "refeicao_nome", "horario", "opcao_nome",
    "alimento", "gramas", "grupo", "kcal", "prot", "carb", "gord",
    "observacoes", "criado_em",
]
COLUNAS_REFEICAO_EDITOR = [
    "alimento", "gramas", "grupo", "kcal", "prot", "carb", "gord", "observacoes",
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


def _carregar_editor_para_aluno(email_norm: str, df_aluno: pd.DataFrame):
    st.session_state.dieta_editor_email = email_norm
    st.session_state.dieta_editor_df = normalizar_dieta_df(df_aluno)
    st.session_state.dieta_editor_versao = int(st.session_state.get("dieta_editor_versao", 0)) + 1
    refs = _refeicoes_ordenadas(st.session_state.dieta_editor_df)
    st.session_state.dieta_editor_refeicao = refs[0]["nome"] if refs else ""
    st.session_state.dieta_editor_opcao = "Opção 1"


def _proxima_opcao_nome(opcoes_existentes: list[str]) -> str:
    numeros = []
    for o in opcoes_existentes:
        m = re.search(r"(\d+)", str(o or ""))
        if m:
            numeros.append(int(m.group(1)))
    proximo = (max(numeros) + 1) if numeros else (len(opcoes_existentes) + 1)
    return f"Opção {max(1, proximo)}"


def _render_aba_modelos_dieta(
    df_modelos: pd.DataFrame,
    df_aluno_atual: pd.DataFrame,
    email_vinculado: str,
    df_taco: pd.DataFrame,
    conn,
    ler_sem_cache,
    limpar_cache,
):
    modelos_norm = dataframe_com_colunas(df_modelos, COLUNAS_DIETA_MODELOS)
    modelos_norm["modelo_nome"] = modelos_norm["modelo_nome"].apply(_limpar_texto)
    modelos_norm = modelos_norm[modelos_norm["modelo_nome"] != ""].copy()

    col_mod1, col_mod2 = st.columns(2)
    with col_mod1:
        st.markdown("**Aplicar modelo salvo**")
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
            c_apl, c_exc = st.columns(2)
            with c_apl:
                if st.button("📥 Aplicar ao aluno", key=f"btn_aplicar_mod_dieta_{email_vinculado}", use_container_width=True):
                    novo_plano = dataframe_com_colunas(df_mod_sel, COLUNAS_DIETA_PLANOS)[COLUNAS_DIETA_PLANOS].copy()
                    novo_plano["email_aluno"] = email_vinculado
                    _salvar_dieta_aluno_planilha(email_vinculado, novo_plano, df_taco, conn, ler_sem_cache, limpar_cache)
                    _carregar_editor_para_aluno(email_vinculado, novo_plano)
                    st.session_state.dieta_confirmacao = f"Modelo '{mod_sel}' aplicado ao plano alimentar."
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

    exibir = filtrado.rename(columns={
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
            if st.form_submit_button("Salvar alimento personalizado", use_container_width=True):
                nome_limpo = _limpar_texto(nome_al)
                if not nome_limpo:
                    st.warning("Informe o nome do alimento.")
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
    indice_taco = _indice_alimentos(df_taco)
    refs_existentes = _refeicoes_ordenadas(df_editor)

    # --- 1. SELECIONAR OU CRIAR REFEIÇÃO ---
    st.markdown("##### 1. Refeição")
    opcoes_ref = [r["nome"] for r in refs_existentes] + ["+ Nova refeição"]
    ref_salva = _limpar_texto(st.session_state.get("dieta_editor_refeicao", ""))
    idx_ref_padrao = opcoes_ref.index(ref_salva) if ref_salva in opcoes_ref else 0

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
    if ref_escolhida == "+ Nova refeição":
        with col_ref2:
            sugestao_disp = [r for r in REFEICOES_SUGERIDAS if r not in [x["nome"] for x in refs_existentes]] or REFEICOES_SUGERIDAS
            ref_modelo = st.selectbox("Sugestão", sugestao_disp + ["Outro nome"], key=f"dieta_nova_ref_sug_{email_vinculado}")
        c_n1, c_n2, c_n3 = st.columns([2, 1, 1])
        with c_n1:
            nome_custom = st.text_input(
                "Nome da nova refeição",
                value="" if ref_modelo == "Outro nome" else ref_modelo,
                placeholder="Ex.: Café da Manhã",
                key=f"dieta_nova_ref_nome_{email_vinculado}",
            )
        with c_n2:
            horario_novo = st.text_input("Horário", placeholder="07:30", key=f"dieta_nova_ref_hora_{email_vinculado}")
        with c_n3:
            prox_ordem = max([r["ordem"] for r in refs_existentes], default=0) + 1
            ordem_nova = st.number_input("Ordem", min_value=1, value=prox_ordem, step=1, key=f"dieta_nova_ref_ordem_{email_vinculado}")
        refeicao_ativa = _limpar_texto(nome_custom) or "Café da Manhã"
        horario_ativo = _limpar_texto(horario_novo)
        ordem_ativa = int(ordem_nova)
        st.session_state.dieta_editor_refeicao = refeicao_ativa
    else:
        ref_info = next((r for r in refs_existentes if r["nome"] == ref_escolhida), {"ordem": 1, "horario": ""})
        refeicao_ativa = ref_escolhida
        horario_ativo = ref_info["horario"]
        ordem_ativa = ref_info["ordem"]
        st.session_state.dieta_editor_refeicao = refeicao_ativa
        with col_ref2:
            st.markdown("<div style='height:28px'></div>", unsafe_allow_html=True)
            if st.button("🗑️ Excluir refeição", key=f"btn_del_ref_{email_vinculado}", use_container_width=True):
                st.session_state.dieta_editor_df = df_editor[df_editor["refeicao_nome"] != refeicao_ativa].copy()
                restantes = _refeicoes_ordenadas(st.session_state.dieta_editor_df)
                st.session_state.dieta_editor_refeicao = restantes[0]["nome"] if restantes else ""
                st.session_state.dieta_editor_opcao = "Opção 1"
                st.session_state.dieta_editor_versao = versao + 1
                st.rerun()

        with st.expander("⚙️ Ajustar horário / ordem desta refeição", expanded=False):
            c_aj1, c_aj2, c_aj3 = st.columns([2, 1, 1])
            with c_aj1:
                novo_horario = st.text_input("Horário", value=horario_ativo, placeholder="07:30", key=f"aj_hora_{email_vinculado}_{refeicao_ativa}")
            with c_aj2:
                nova_ordem = st.number_input("Ordem", min_value=1, value=int(ordem_ativa), step=1, key=f"aj_ord_{email_vinculado}_{refeicao_ativa}")
            with c_aj3:
                st.markdown("<div style='height:28px'></div>", unsafe_allow_html=True)
                if st.button("Aplicar", key=f"btn_aj_ref_{email_vinculado}_{refeicao_ativa}", use_container_width=True):
                    mask_ref = df_editor["refeicao_nome"] == refeicao_ativa
                    df_editor.loc[mask_ref, "horario"] = _limpar_texto(novo_horario)
                    df_editor.loc[mask_ref, "refeicao_ordem"] = int(nova_ordem)
                    st.session_state.dieta_editor_df = normalizar_dieta_df(df_editor)
                    st.session_state.dieta_editor_versao = versao + 1
                    st.rerun()

    # --- 2. SELECIONAR OU CRIAR OPÇÃO DENTRO DA REFEIÇÃO ---
    df_ref_atual = df_editor[df_editor["refeicao_nome"] == refeicao_ativa].copy()
    opcoes_desta_ref = _opcoes_ordenadas(df_ref_atual["opcao_nome"].tolist()) or ["Opção 1"]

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
            key=f"dieta_sel_op_{email_vinculado}_{refeicao_ativa}_{versao}",
        )
        st.session_state.dieta_editor_opcao = opcao_ativa
    with c_op2:
        st.markdown("<div style='height:28px'></div>", unsafe_allow_html=True)
        if st.button("➕ Nova opção", key=f"btn_nova_op_{email_vinculado}_{refeicao_ativa}", use_container_width=True):
            proxima_op = _proxima_opcao_nome(opcoes_desta_ref)
            st.session_state.dieta_editor_opcao = proxima_op
            # Se a Opção 1 tiver itens e ainda não existir próxima, deixamos limpa para montar a substituição
            st.session_state.dieta_editor_versao = versao + 1
            st.rerun()
    with c_op3:
        st.markdown("<div style='height:28px'></div>", unsafe_allow_html=True)
        pode_excluir_op = (len(opcoes_desta_ref) > 1) and (opcao_ativa in df_ref_atual["opcao_nome"].values)
        if st.button("🗑️ Remover opção", key=f"btn_del_op_{email_vinculado}_{refeicao_ativa}", disabled=not pode_excluir_op, use_container_width=True):
            st.session_state.dieta_editor_df = df_editor[
                ~((df_editor["refeicao_nome"] == refeicao_ativa) & (df_editor["opcao_nome"] == opcao_ativa))
            ].copy()
            st.session_state.dieta_editor_opcao = "Opção 1"
            st.session_state.dieta_editor_versao = versao + 1
            st.rerun()

    # Botão extra se estiver editando Opção 2+ vazia e já houver Opção 1
    df_op1 = df_ref_atual[df_ref_atual["opcao_nome"] == "Opção 1"].copy()
    df_op_atual = df_ref_atual[df_ref_atual["opcao_nome"] == opcao_ativa].copy()
    if opcao_ativa != "Opção 1" and not df_op1.empty and df_op_atual.empty:
        if st.button("📋 Copiar itens da Opção 1 como base", key=f"btn_duplicar_op1_{email_vinculado}_{refeicao_ativa}_{opcao_ativa}"):
            copia = df_op1.copy()
            copia["opcao_nome"] = opcao_ativa
            st.session_state.dieta_editor_df = normalizar_dieta_df(pd.concat([df_editor, copia], ignore_index=True))
            st.session_state.dieta_editor_versao = versao + 1
            st.rerun()

    # --- 3. TABELA EDITÁVEL DA OPÇÃO ATUAL ---
    tabela_base = dataframe_com_colunas(df_op_atual, COLUNAS_REFEICAO_EDITOR)[COLUNAS_REFEICAO_EDITOR].copy()
    edited_slice = st.data_editor(
        tabela_base,
        key=f"data_editor_dieta_{email_vinculado}_{refeicao_ativa}_{opcao_ativa}_{versao}",
        num_rows="dynamic",
        use_container_width=True,
        hide_index=True,
        column_config={
            "alimento": st.column_config.TextColumn("Alimento", width="medium"),
            "gramas": st.column_config.NumberColumn("Qtd (g)", min_value=1.0, step=5.0, format="%.0f"),
            "grupo": st.column_config.TextColumn("Grupo", disabled=True),
            "kcal": st.column_config.NumberColumn("Kcal", disabled=True, format="%.0f"),
            "prot": st.column_config.NumberColumn("Prot (g)", disabled=True, format="%.1f"),
            "carb": st.column_config.NumberColumn("Carb (g)", disabled=True, format="%.1f"),
            "gord": st.column_config.NumberColumn("Gord (g)", disabled=True, format="%.1f"),
            "observacoes": st.column_config.TextColumn("Observações", width="medium"),
        },
    )

    df_slice_recalc = recalcular_macros_df(
        dataframe_com_colunas(edited_slice, COLUNAS_DIETA_PLANOS).assign(
            email_aluno=email_vinculado,
            refeicao_ordem=ordem_ativa,
            refeicao_nome=refeicao_ativa,
            horario=horario_ativo,
            opcao_nome=opcao_ativa,
        ),
        df_taco,
    )
    totais_op_atual = resumir_macros(df_slice_recalc)
    if opcao_ativa != "Opção 1" and not df_op1.empty:
        totais_op1 = resumir_macros(df_op1)
        st.caption(
            f"**{opcao_ativa}:** {_formatar_numero_br(totais_op_atual['kcal'], 0)} kcal · "
            f"P {_formatar_numero_br(totais_op_atual['prot'], 1)}g · "
            f"C {_formatar_numero_br(totais_op_atual['carb'], 1)}g · "
            f"G {_formatar_numero_br(totais_op_atual['gord'], 1)}g  |  "
            f"**Referência (Opção 1):** {_formatar_numero_br(totais_op1['kcal'], 0)} kcal · "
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
    chave_gramas = f"dieta_add_gramas_{email_vinculado}"
    if chave_gramas not in st.session_state:
        st.session_state[chave_gramas] = 100.0

    # Calculadora de equivalência TACO para substituir alimentos de Opção 1
    if not df_op1.empty and info_al_sel:
        with st.expander("⚖️ Calcular gramas equivalentes à Opção 1 pela TACO", expanded=(opcao_ativa != "Opção 1")):
            itens_op1 = df_op1["alimento"].tolist()
            c_eq1, c_eq2, c_eq3 = st.columns([2, 1.3, 1.2])
            with c_eq1:
                idx_ref_eq = st.selectbox(
                    "Substituindo qual item da Opção 1?",
                    list(range(len(itens_op1))),
                    format_func=lambda i: f"{itens_op1[i]} ({_formatar_gramas(df_op1.iloc[i]['gramas'])})",
                    key=f"dieta_eq_item_{email_vinculado}_{refeicao_ativa}",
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
                if st.button("⚖️ Calcular", key=f"btn_calc_eq_{email_vinculado}_{refeicao_ativa}", use_container_width=True):
                    row_orig_op1 = df_op1.iloc[int(idx_ref_eq)]
                    nome_orig_op1 = _limpar_texto(row_orig_op1.get("alimento", "")).lower()
                    gramas_orig_op1 = float(row_orig_op1.get("gramas", 100.0) or 100.0)
                    info_orig = indice_taco.get(nome_orig_op1)
                    if info_orig is None:
                        # Caso seja alimento antigo sem entrada TACO, cria referência sintética equivalente a 100g
                        fator_100 = 100.0 / gramas_orig_op1 if gramas_orig_op1 > 0 else 1.0
                        info_orig = {
                            "grupo": row_orig_op1.get("grupo", ""),
                            "kcal_100g": float(row_orig_op1.get("kcal", 0.0) or 0.0) * fator_100,
                            "prot_100g": float(row_orig_op1.get("prot", 0.0) or 0.0) * fator_100,
                            "carb_100g": float(row_orig_op1.get("carb", 0.0) or 0.0) * fator_100,
                            "gord_100g": float(row_orig_op1.get("gord", 0.0) or 0.0) * fator_100,
                        }
                    gramas_sug = calcular_gramas_equivalentes(
                        info_orig, gramas_orig_op1, info_al_sel, criterio=criterio_eq
                    )
                    st.session_state[chave_gramas] = float(gramas_sug)
                    st.rerun()

    c_q1, c_q2, c_q3 = st.columns([1, 2, 1.2])
    with c_q1:
        gramas_add = st.number_input("Quantidade (g)", min_value=1.0, step=5.0, key=chave_gramas)
    with c_q2:
        obs_add = st.text_input("Observação (opcional)", placeholder="Ex.: pesar cozido / sem óleo", key=f"dieta_add_obs_{email_vinculado}")
    with c_q3:
        st.markdown("<div style='height:28px'></div>", unsafe_allow_html=True)
        if st.button(f"➕ Incluir na {opcao_ativa}", key=f"btn_add_alimento_{email_vinculado}", use_container_width=True):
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
            st.session_state.dieta_editor_df = normalizar_dieta_df(pd.concat([df_atualizado, nova_linha], ignore_index=True))
            st.session_state.dieta_editor_versao = versao + 1
            st.rerun()

    if info_al_sel:
        prev = calcular_macros_alimento(info_al_sel, gramas_add)
        st.caption(
            f"Prévia da porção ({_formatar_gramas(gramas_add)}): "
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
            df_final = _mesclar_slice_no_editor(
                df_editor, refeicao_ativa, horario_ativo, ordem_ativa, opcao_ativa,
                email_vinculado, edited_slice, df_taco,
            )
            _salvar_dieta_aluno_planilha(email_vinculado, df_final, df_taco, conn, ler_sem_cache, limpar_cache)
            st.session_state[f"editar_dieta_{email_vinculado}"] = False
            st.session_state.dieta_editor_email = ""
            st.session_state.dieta_confirmacao = f"Dieta de {nome_aluno} salva com sucesso!"
            st.rerun()
        st.markdown("</div>", unsafe_allow_html=True)
    with c_close:
        if st.button("Fechar editor", key=f"btn_fechar_editor_dieta_{email_vinculado}", use_container_width=True):
            st.session_state[f"editar_dieta_{email_vinculado}"] = False
            st.session_state.dieta_editor_email = ""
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
                        df_op = df_ref[df_ref["opcao_nome"] == op]
                        m_op = resumir_macros(df_op)
                        st.markdown(
                            f"**{html.escape(op)}** — {_formatar_numero_br(m_op['kcal'], 0)} kcal "
                            f"(P: {_formatar_numero_br(m_op['prot'], 1)}g · "
                            f"C: {_formatar_numero_br(m_op['carb'], 1)}g · "
                            f"G: {_formatar_numero_br(m_op['gord'], 1)}g)"
                        )
                        st.dataframe(
                            df_op[["alimento", "gramas", "kcal", "prot", "carb", "gord", "observacoes"]].rename(columns={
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
            al_txt = html.escape(_limpar_texto(item.get("alimento", "")))
            qtd_txt = html.escape(_formatar_gramas(item.get("gramas", 0)))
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
