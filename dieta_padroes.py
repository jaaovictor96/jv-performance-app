"""Padrões de dieta prontos por faixa calórica (base TACO) e escalador proporcional."""

from __future__ import annotations

import re

import pandas as pd

from taco_base import (
    ALIMENTOS_TACO,
    arredondar_gramas_praticas,
    arredondar_para_alimento,
    calcular_gramas_equivalentes,
    calcular_macros_alimento,
)
from utilitarios import agora_brasilia

FAIXAS_CALORICAS_PADRAO: list[int] = [1500, 1800, 2000, 2200, 2500, 2800, 3000]

ESTRUTURAS_REFEICOES: dict[int, list[str]] = {
    4: ["Café da Manhã", "Almoço", "Lanche da Tarde", "Jantar"],
    5: ["Café da Manhã", "Pós-Treino", "Almoço", "Lanche da Tarde", "Jantar"],
}

HORARIOS_PADRAO: dict[int, dict[str, str]] = {
    4: {
        "Café da Manhã": "07:30",
        "Almoço": "12:30",
        "Lanche da Tarde": "16:30",
        "Jantar": "20:00",
    },
    5: {
        "Café da Manhã": "07:00",
        "Pós-Treino": "10:00",
        "Almoço": "13:00",
        "Lanche da Tarde": "16:30",
        "Jantar": "20:00",
    },
}

COLUNAS_DIETA_PLANOS: list[str] = [
    "email_aluno",
    "refeicao_ordem",
    "refeicao_nome",
    "horario",
    "opcao_nome",
    "alimento",
    "gramas",
    "grupo",
    "kcal",
    "prot",
    "carb",
    "gord",
    "observacoes",
    "atualizado_em",
]

_KCAL_BASE_TEMPLATE = 2000.0

# Cada item da receita base (calibrado para ~2000 kcal fitness: ~30% P, ~47% C, ~22% G):
# (alimento_op1, gramas_base_op1, obs_op1, alimento_op2, criterio_op2, obs_op2, escala_modo)
# escala_modo:
#   "padrao" -> escala proporcionalmente com kcal_alvo
#   "vegetal" -> escala suavemente mantendo porção prática de salada/legume
_RECEITAS_BASE: dict[int, list[dict]] = {
    4: [
        {
            "refeicao_ordem": 1,
            "refeicao_nome": "Café da Manhã",
            "horario": "07:30",
            "itens": [
                ("Pão de forma integral", 65.0, "Integral", "Cuscuz de milho cozido", "carboidrato", "Peso cozido", "padrao"),
                ("Ovo de galinha inteiro cozido", 100.0, "Cozido ou mexido", "Queijo ricota", "proteina", "Fresco", "padrao"),
                ("Clara de ovo cozida", 95.0, "Cozida ou mexida", "Peito de peru assado sem pele", "proteina", "Fatiado ou grelhado", "padrao"),
                ("Mamão papaia cru", 160.0, "Sem casca", "Banana prata crua", "carboidrato", "In natura", "padrao"),
                ("Pasta de amendoim integral", 10.0, "Sem açúcar", "Castanha-de-caju torrada", "gordura", "Sem sal", "padrao"),
            ],
        },
        {
            "refeicao_ordem": 2,
            "refeicao_nome": "Almoço",
            "horario": "12:30",
            "itens": [
                ("Peito de frango sem pele grelhado", 135.0, "Peso grelhado", "Tilápia (filé cru)", "proteina", "Grelhada ou assada", "padrao"),
                ("Arroz tipo 1 cozido", 200.0, "Peso cozido", "Macarrão comum cozido", "carboidrato", "Peso cozido", "padrao"),
                ("Feijão carioca cozido", 105.0, "Com caldo", "Lentilha cozida", "carboidrato", "Peso cozido", "padrao"),
                ("Brócolis cozido", 80.0, "No vapor ou cozido", "Cenoura cozida", "calorias", "No vapor ou cozida", "vegetal"),
                ("Azeite de oliva extra virgem", 8.0, "Para finalizar", "Azeite de oliva extra virgem", "gordura", "Para finalizar", "padrao"),
            ],
        },
        {
            "refeicao_ordem": 3,
            "refeicao_nome": "Lanche da Tarde",
            "horario": "16:30",
            "itens": [
                ("Iogurte natural desnatado", 170.0, "Sem açúcar", "Leite desnatado UHT", "proteina", "Gelado ou com café", "padrao"),
                ("Queijo cottage magro", 85.0, "Ou misturado ao iogurte", "Peito de peru assado sem pele", "proteina", "Recheio", "padrao"),
                ("Aveia em flocos crua", 40.0, "Em flocos", "Pão francês tradicional", "carboidrato", "Tradicional", "padrao"),
                ("Banana prata crua", 110.0, "In natura", "Maçã Fuji com casca crua", "carboidrato", "Com casca", "padrao"),
                ("Castanha-de-caju torrada", 8.0, "Sem sal", "Pasta de amendoim integral", "gordura", "Sem açúcar", "padrao"),
            ],
        },
        {
            "refeicao_ordem": 4,
            "refeicao_nome": "Jantar",
            "horario": "20:00",
            "itens": [
                ("Patinho bovino sem gordura grelhado", 115.0, "Moído ou em bife", "Peito de frango sem pele grelhado", "proteina", "Peso grelhado", "padrao"),
                ("Batata-doce cozida", 235.0, "Peso cozido", "Arroz integral cozido", "carboidrato", "Peso cozido", "padrao"),
                ("Cenoura cozida", 70.0, "No vapor ou cozida", "Brócolis cozido", "calorias", "No vapor ou cozido", "vegetal"),
                ("Alface crespa crua", 50.0, "Salada", "Tomate cru", "calorias", "Salada", "vegetal"),
                ("Azeite de oliva extra virgem", 5.0, "Na salada", "Azeite de oliva extra virgem", "gordura", "Na salada", "padrao"),
            ],
        },
    ],
    5: [
        {
            "refeicao_ordem": 1,
            "refeicao_nome": "Café da Manhã",
            "horario": "07:00",
            "itens": [
                ("Pão de forma integral", 55.0, "Integral", "Cuscuz de milho cozido", "carboidrato", "Peso cozido", "padrao"),
                ("Ovo de galinha inteiro cozido", 95.0, "Cozido ou mexido", "Queijo ricota", "proteina", "Fresco", "padrao"),
                ("Clara de ovo cozida", 75.0, "Cozida ou mexida", "Queijo cottage magro", "proteina", "Magro", "padrao"),
                ("Mamão papaia cru", 130.0, "Sem casca", "Morango cru", "carboidrato", "In natura", "padrao"),
                ("Pasta de amendoim integral", 9.0, "Sem açúcar", "Castanha-de-caju torrada", "gordura", "Sem sal", "padrao"),
            ],
        },
        {
            "refeicao_ordem": 2,
            "refeicao_nome": "Pós-Treino",
            "horario": "10:00",
            "itens": [
                ("Tapioca (goma hidratada)", 60.0, "Rápida absorção", "Pão francês tradicional", "carboidrato", "Tradicional", "padrao"),
                ("Peito de peru assado sem pele", 70.0, "Recheio", "Atum fresco cru", "proteina", "Grelhado ou desfiado", "padrao"),
                ("Banana nanica crua", 100.0, "In natura", "Manga Palmer crua", "carboidrato", "In natura", "padrao"),
            ],
        },
        {
            "refeicao_ordem": 3,
            "refeicao_nome": "Almoço",
            "horario": "13:00",
            "itens": [
                ("Peito de frango sem pele grelhado", 120.0, "Peso grelhado", "Tilápia (filé cru)", "proteina", "Grelhada ou assada", "padrao"),
                ("Arroz tipo 1 cozido", 160.0, "Peso cozido", "Macarrão comum cozido", "carboidrato", "Peso cozido", "padrao"),
                ("Feijão carioca cozido", 90.0, "Com caldo", "Lentilha cozida", "carboidrato", "Peso cozido", "padrao"),
                ("Brócolis cozido", 75.0, "No vapor ou cozido", "Cenoura cozida", "calorias", "No vapor ou cozida", "vegetal"),
                ("Azeite de oliva extra virgem", 8.0, "Para finalizar", "Azeite de oliva extra virgem", "gordura", "Para finalizar", "padrao"),
            ],
        },
        {
            "refeicao_ordem": 4,
            "refeicao_nome": "Lanche da Tarde",
            "horario": "16:30",
            "itens": [
                ("Iogurte natural desnatado", 160.0, "Sem açúcar", "Leite desnatado UHT", "proteina", "Gelado ou com café", "padrao"),
                ("Queijo cottage magro", 80.0, "Magro", "Peito de peru assado sem pele", "proteina", "Fatiado", "padrao"),
                ("Aveia em flocos crua", 35.0, "Em flocos", "Pão de forma integral", "carboidrato", "Integral", "padrao"),
                ("Maçã Fuji com casca crua", 125.0, "Com casca", "Pêra Williams crua", "carboidrato", "Com casca", "padrao"),
                ("Castanha-de-caju torrada", 9.0, "Sem sal", "Amendoim torrado salgado", "gordura", "Torrado", "padrao"),
            ],
        },
        {
            "refeicao_ordem": 5,
            "refeicao_nome": "Jantar",
            "horario": "20:00",
            "itens": [
                ("Patinho bovino sem gordura grelhado", 105.0, "Moído ou em bife", "Peito de frango sem pele grelhado", "proteina", "Peso grelhado", "padrao"),
                ("Batata-doce cozida", 190.0, "Peso cozido", "Arroz integral cozido", "carboidrato", "Peso cozido", "padrao"),
                ("Cenoura cozida", 70.0, "No vapor ou cozida", "Brócolis cozido", "calorias", "No vapor ou cozido", "vegetal"),
                ("Alface crespa crua", 50.0, "Salada", "Tomate cru", "calorias", "Salada", "vegetal"),
                ("Azeite de oliva extra virgem", 5.0, "Na salada", "Azeite de oliva extra virgem", "gordura", "Na salada", "padrao"),
            ],
        },
    ],
}


def _limpar_texto(valor) -> str:
    if valor is None:
        return ""
    try:
        if pd.isna(valor):
            return ""
    except Exception:
        pass
    texto = str(valor).strip()
    return "" if texto.lower() in ("nan", "none", "<na>") else texto


def _chave_opcao_ordem(nome_opcao: str) -> tuple[int, str]:
    match = re.search(r"(\d+)", str(nome_opcao or ""))
    numero = int(match.group(1)) if match else 9999
    return (numero, str(nome_opcao or "").lower())


def _indice_alimentos(df_taco=None) -> dict[str, dict]:
    """Cria índice case-insensitive combinando ALIMENTOS_TACO e df_taco opcional."""
    indice: dict[str, dict] = {}
    for item in ALIMENTOS_TACO:
        chave = str(item.get("alimento", "")).strip().lower()
        if chave:
            indice[chave] = dict(item)

    if df_taco is None:
        return indice

    registros: list[dict] = []
    if isinstance(df_taco, list):
        registros = [r for r in df_taco if isinstance(r, dict)]
    elif hasattr(df_taco, "empty") and not df_taco.empty and hasattr(df_taco, "to_dict"):
        registros = df_taco.to_dict(orient="records")

    for row in registros:
        chave = _limpar_texto(row.get("alimento", "")).lower()
        if chave:
            indice[chave] = dict(row)
    return indice


def _buscar_alimento_taco(nome: str, indice: dict[str, dict]) -> dict:
    chave = str(nome or "").strip().lower()
    info = indice.get(chave)
    if info is None:
        raise KeyError(f"Alimento '{nome}' não encontrado na base TACO.")
    return info


def _calcular_kcal_receita_base(num_refeicoes: int, indice: dict[str, dict]) -> float:
    total = 0.0
    for ref in _RECEITAS_BASE[num_refeicoes]:
        for alimento_op1, gramas_base, *_ in ref["itens"]:
            info = _buscar_alimento_taco(alimento_op1, indice)
            total += calcular_macros_alimento(info, gramas_base)["kcal"]
    return total


def _gramas_escaladas(gramas_base: float, fator: float, escala_modo: str, info_alimento=None) -> float:
    if escala_modo == "vegetal":
        # Mantém porções de vegetais realistas entre 1500 e 3000 kcal
        fator_veg = 0.65 + 0.35 * fator
        return float(arredondar_gramas_praticas(max(30.0, min(150.0, gramas_base * fator_veg))))
    return arredondar_para_alimento(gramas_base * fator, info_alimento)


def _gerar_linhas_padrao(
    kcal_alvo: int | float,
    num_refeicoes: int = 4,
    email_aluno: str = "",
    df_taco=None,
    atualizado_em: str | None = None,
) -> list[dict]:
    """Gera as linhas de um padrão de dieta em Python puro (14 colunas de dieta_planos)."""
    num_ref = int(num_refeicoes)
    if num_ref not in ESTRUTURAS_REFEICOES:
        raise ValueError(f"num_refeicoes deve ser um de {sorted(ESTRUTURAS_REFEICOES.keys())}, recebido: {num_refeicoes}")

    meta_kcal = float(kcal_alvo)
    if meta_kcal <= 0:
        raise ValueError(f"kcal_alvo deve ser positivo, recebido: {kcal_alvo}")

    indice = _indice_alimentos(df_taco)
    email_norm = _limpar_texto(email_aluno).lower()
    carimbo = atualizado_em if atualizado_em is not None else agora_brasilia().strftime("%d/%m/%Y %H:%M")

    kcal_base = _calcular_kcal_receita_base(num_ref, indice)
    fator_inicial = meta_kcal / kcal_base if kcal_base > 0 else (meta_kcal / _KCAL_BASE_TEMPLATE)

    # Primeiro passo: gera porções da Opção 1 com fator proporcional e verifica desvio de arredondamento/vegetais
    receita = _RECEITAS_BASE[num_ref]

    def _montar_porcoes_op1(fator_escala: float) -> list[list[tuple]]:
        blocos = []
        for ref in receita:
            itens_ref = []
            for spec in ref["itens"]:
                alimento_op1, gramas_base, obs_op1, alimento_op2, criterio_op2, obs_op2, escala_modo = spec
                info1 = _buscar_alimento_taco(alimento_op1, indice)
                g_op1 = _gramas_escaladas(gramas_base, fator_escala, escala_modo, info1)
                itens_ref.append((alimento_op1, g_op1, obs_op1, alimento_op2, criterio_op2, obs_op2, escala_modo))
            blocos.append(itens_ref)
        return blocos

    def _kcal_op1(blocos: list[list[tuple]]) -> float:
        soma = 0.0
        for itens_ref in blocos:
            for item in itens_ref:
                info = _buscar_alimento_taco(item[0], indice)
                soma += calcular_macros_alimento(info, item[1])["kcal"]
        return soma

    blocos = _montar_porcoes_op1(fator_inicial)
    kcal_atual = _kcal_op1(blocos)

    # Ajuste fino de 1 passo se o arredondamento ou a curva de vegetais deslocou o total > 1,5%
    if kcal_atual > 0 and abs(kcal_atual - meta_kcal) / meta_kcal > 0.015:
        fator_refinado = fator_inicial * (meta_kcal / kcal_atual)
        blocos_ref = _montar_porcoes_op1(fator_refinado)
        kcal_ref = _kcal_op1(blocos_ref)
        if abs(kcal_ref - meta_kcal) < abs(kcal_atual - meta_kcal):
            blocos = blocos_ref

    linhas: list[dict] = []
    for ref, itens_ref in zip(receita, blocos):
        ordem = int(ref["refeicao_ordem"])
        nome_ref = str(ref["refeicao_nome"])
        horario = str(ref["horario"])

        # Opção 1 (principal)
        for alimento_op1, g_op1, obs_op1, *_ in itens_ref:
            info1 = _buscar_alimento_taco(alimento_op1, indice)
            m1 = calcular_macros_alimento(info1, g_op1)
            linhas.append({
                "email_aluno": email_norm,
                "refeicao_ordem": ordem,
                "refeicao_nome": nome_ref,
                "horario": horario,
                "opcao_nome": "Opção 1",
                "alimento": str(info1["alimento"]),
                "gramas": float(g_op1),
                "grupo": str(info1.get("grupo", "")),
                "kcal": m1["kcal"],
                "prot": m1["prot"],
                "carb": m1["carb"],
                "gord": m1["gord"],
                "observacoes": obs_op1,
                "atualizado_em": carimbo,
            })

        # Opção 2 (substituição equilibrada calculada via TACO)
        for alimento_op1, g_op1, _obs_op1, alimento_op2, criterio_op2, obs_op2, _escala_modo in itens_ref:
            info1 = _buscar_alimento_taco(alimento_op1, indice)
            info2 = _buscar_alimento_taco(alimento_op2, indice)
            if str(info1["alimento"]).strip().lower() == str(info2["alimento"]).strip().lower():
                g_op2 = float(g_op1)
            else:
                g_op2 = calcular_gramas_equivalentes(info1, g_op1, info2, criterio=criterio_op2)
            m2 = calcular_macros_alimento(info2, g_op2)
            linhas.append({
                "email_aluno": email_norm,
                "refeicao_ordem": ordem,
                "refeicao_nome": nome_ref,
                "horario": horario,
                "opcao_nome": "Opção 2",
                "alimento": str(info2["alimento"]),
                "gramas": float(g_op2),
                "grupo": str(info2.get("grupo", "")),
                "kcal": m2["kcal"],
                "prot": m2["prot"],
                "carb": m2["carb"],
                "gord": m2["gord"],
                "observacoes": obs_op2,
                "atualizado_em": carimbo,
            })

    return linhas


def gerar_dieta_padrao(
    kcal_alvo: int,
    num_refeicoes: int = 4,
    email_aluno: str = "",
    df_taco=None,
) -> pd.DataFrame:
    """Gera um DataFrame no formato de dieta_planos para a faixa calórica e estrutura escolhidas."""
    linhas = _gerar_linhas_padrao(
        kcal_alvo=kcal_alvo,
        num_refeicoes=num_refeicoes,
        email_aluno=email_aluno,
        df_taco=df_taco,
    )
    return pd.DataFrame(linhas, columns=COLUNAS_DIETA_PLANOS)


def _escalar_linhas_para_kcal(
    registros: list[dict],
    kcal_alvo: float,
    df_taco=None,
) -> list[dict]:
    """Escala proporcionalmente uma lista de linhas de dieta/modelo para uma nova meta calórica."""
    if not registros:
        return []

    alvo = float(kcal_alvo or 0.0)
    if alvo <= 0:
        return [dict(r) for r in registros]

    indice = _indice_alimentos(df_taco)

    # Descobre a primeira opção de cada refeição (mesma ordenação usada no plano)
    refeicoes_opcoes: dict[str, set[str]] = {}
    for row in registros:
        ref_nome = _limpar_texto(row.get("refeicao_nome", ""))
        opcao = _limpar_texto(row.get("opcao_nome", "")) or "Opção 1"
        refeicoes_opcoes.setdefault(ref_nome, set()).add(opcao)

    primeira_opcao_por_ref: dict[str, str] = {
        ref_nome: sorted(opcoes, key=_chave_opcao_ordem)[0]
        for ref_nome, opcoes in refeicoes_opcoes.items()
    }

    # Calcula kcal total da base (primeira opção de cada refeição)
    kcal_base = 0.0
    for row in registros:
        ref_nome = _limpar_texto(row.get("refeicao_nome", ""))
        opcao = _limpar_texto(row.get("opcao_nome", "")) or "Opção 1"
        if opcao != primeira_opcao_por_ref.get(ref_nome):
            continue
        try:
            kcal_linha = float(row.get("kcal", 0.0) or 0.0)
        except (TypeError, ValueError):
            kcal_linha = 0.0
        if kcal_linha <= 0:
            chave = _limpar_texto(row.get("alimento", "")).lower()
            info = indice.get(chave)
            try:
                gramas = float(row.get("gramas", 0.0) or 0.0)
            except (TypeError, ValueError):
                gramas = 0.0
            if info is not None and gramas > 0:
                kcal_linha = calcular_macros_alimento(info, gramas)["kcal"]
        kcal_base += max(0.0, kcal_linha)

    if kcal_base <= 0:
        return [dict(r) for r in registros]

    fator = alvo / kcal_base
    saida: list[dict] = []

    for row in registros:
        novo = dict(row)
        try:
            gramas_orig = float(row.get("gramas", 0.0) or 0.0)
        except (TypeError, ValueError):
            gramas_orig = 0.0

        if gramas_orig <= 0:
            saida.append(novo)
            continue

        chave = _limpar_texto(row.get("alimento", "")).lower()
        info = indice.get(chave)
        novas_gramas = float(arredondar_para_alimento(gramas_orig * fator, info))
        novo["gramas"] = novas_gramas

        if info is not None:
            macros = calcular_macros_alimento(info, novas_gramas)
            if not _limpar_texto(novo.get("grupo", "")):
                novo["grupo"] = _limpar_texto(info.get("grupo", ""))
            novo["kcal"] = macros["kcal"]
            novo["prot"] = macros["prot"]
            novo["carb"] = macros["carb"]
            novo["gord"] = macros["gord"]
        else:
            razao = novas_gramas / gramas_orig
            for col in ("kcal", "prot", "carb", "gord"):
                try:
                    val_orig = float(row.get(col, 0.0) or 0.0)
                except (TypeError, ValueError):
                    val_orig = 0.0
                novo[col] = round(max(0.0, val_orig * razao), 1)

        saida.append(novo)

    return saida


def escalar_dieta_para_kcal(
    df_dieta: pd.DataFrame,
    kcal_alvo: float,
    df_taco=None,
) -> pd.DataFrame:
    """Escala proporcionalmente qualquer DataFrame de dieta ou modelo para kcal_alvo."""
    if df_dieta is None or df_dieta.empty:
        return df_dieta.copy() if df_dieta is not None else pd.DataFrame(columns=COLUNAS_DIETA_PLANOS)

    colunas_originais = list(df_dieta.columns)
    registros = df_dieta.to_dict(orient="records")
    escalados = _escalar_linhas_para_kcal(registros, kcal_alvo=kcal_alvo, df_taco=df_taco)
    return pd.DataFrame(escalados, columns=colunas_originais)


def resumo_padrao(kcal_alvo: int, num_refeicoes: int = 4) -> dict:
    """Retorna resumo leve de calorias, macros e estrutura de um padrão pronto."""
    num_ref = int(num_refeicoes)
    linhas = _gerar_linhas_padrao(
        kcal_alvo=kcal_alvo,
        num_refeicoes=num_ref,
        email_aluno="",
        df_taco=None,
        atualizado_em="",
    )
    op1 = [linha for linha in linhas if linha["opcao_nome"] == "Opção 1"]

    kcal = round(sum(float(item["kcal"]) for item in op1), 1)
    prot = round(sum(float(item["prot"]) for item in op1), 1)
    carb = round(sum(float(item["carb"]) for item in op1), 1)
    gord = round(sum(float(item["gord"]) for item in op1), 1)

    refeicoes = list(ESTRUTURAS_REFEICOES[num_ref])
    horarios = dict(HORARIOS_PADRAO[num_ref])

    pct_prot = round((prot * 4.0 / kcal) * 100.0, 1) if kcal > 0 else 0.0
    pct_carb = round((carb * 4.0 / kcal) * 100.0, 1) if kcal > 0 else 0.0
    pct_gord = round((gord * 9.0 / kcal) * 100.0, 1) if kcal > 0 else 0.0

    descricao = (
        f"Padrão {int(round(float(kcal_alvo)))} kcal • {num_ref} refeições "
        f"({', '.join(refeicoes)}) — Opção 1 + Opção 2 equilibradas pela TACO."
    )

    return {
        "kcal_alvo": int(round(float(kcal_alvo))),
        "num_refeicoes": num_ref,
        "kcal": kcal,
        "prot": prot,
        "carb": carb,
        "gord": gord,
        "pct_prot": pct_prot,
        "pct_carb": pct_carb,
        "pct_gord": pct_gord,
        "refeicoes": refeicoes,
        "horarios": horarios,
        "descricao": descricao,
    }
