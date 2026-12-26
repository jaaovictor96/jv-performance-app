"""Base local de alimentos da Tabela TACO (4ª edição NEPA/UNICAMP) e utilitários de cálculo de macros."""

from __future__ import annotations

import pandas as pd

GRUPOS_ALIMENTOS = [
    "Proteínas",
    "Carboidratos",
    "Frutas",
    "Laticínios",
    "Leguminosas",
    "Gorduras",
    "Vegetais",
]

# Valores nutricionais por 100 g de parte comestível (kcal, proteínas, carboidratos, lipídios).
ALIMENTOS_TACO = [
    # --- PROTEÍNAS ---
    {"alimento": "Peito de frango sem pele grelhado", "grupo": "Proteínas", "kcal_100g": 159.0, "prot_100g": 32.0, "carb_100g": 0.0, "gord_100g": 2.5},
    {"alimento": "Coxa de frango sem pele cozida", "grupo": "Proteínas", "kcal_100g": 167.0, "prot_100g": 26.9, "carb_100g": 0.0, "gord_100g": 5.8},
    {"alimento": "Sobrecoxa de frango sem pele assada", "grupo": "Proteínas", "kcal_100g": 233.0, "prot_100g": 29.2, "carb_100g": 0.0, "gord_100g": 12.0},
    {"alimento": "Patinho bovino sem gordura grelhado", "grupo": "Proteínas", "kcal_100g": 219.0, "prot_100g": 35.9, "carb_100g": 0.0, "gord_100g": 7.3},
    {"alimento": "Coxão mole sem gordura cozido", "grupo": "Proteínas", "kcal_100g": 219.0, "prot_100g": 32.4, "carb_100g": 0.0, "gord_100g": 8.9},
    {"alimento": "Acém moído cozido", "grupo": "Proteínas", "kcal_100g": 212.0, "prot_100g": 26.7, "carb_100g": 0.0, "gord_100g": 10.9},
    {"alimento": "Alcatra bovina crua", "grupo": "Proteínas", "kcal_100g": 163.0, "prot_100g": 21.6, "carb_100g": 0.0, "gord_100g": 8.0},
    {"alimento": "Filé mignon bovino cru", "grupo": "Proteínas", "kcal_100g": 143.0, "prot_100g": 21.6, "carb_100g": 0.0, "gord_100g": 5.7},
    {"alimento": "Lombo suíno cru", "grupo": "Proteínas", "kcal_100g": 176.0, "prot_100g": 22.6, "carb_100g": 0.0, "gord_100g": 8.8},
    {"alimento": "Tilápia (filé cru)", "grupo": "Proteínas", "kcal_100g": 93.0, "prot_100g": 18.1, "carb_100g": 0.0, "gord_100g": 2.3},
    {"alimento": "Salmão sem pele fresco cru", "grupo": "Proteínas", "kcal_100g": 170.0, "prot_100g": 19.3, "carb_100g": 0.0, "gord_100g": 9.7},
    {"alimento": "Atum fresco cru", "grupo": "Proteínas", "kcal_100g": 118.0, "prot_100g": 25.7, "carb_100g": 0.0, "gord_100g": 1.4},
    {"alimento": "Atum em conserva em óleo", "grupo": "Proteínas", "kcal_100g": 166.0, "prot_100g": 26.2, "carb_100g": 0.0, "gord_100g": 6.5},
    {"alimento": "Sardinha inteira crua", "grupo": "Proteínas", "kcal_100g": 114.0, "prot_100g": 21.1, "carb_100g": 0.0, "gord_100g": 2.7},
    {"alimento": "Peito de peru assado sem pele", "grupo": "Proteínas", "kcal_100g": 147.0, "prot_100g": 30.1, "carb_100g": 0.0, "gord_100g": 2.1},
    {"alimento": "Ovo de galinha inteiro cozido", "grupo": "Proteínas", "kcal_100g": 146.0, "prot_100g": 13.3, "carb_100g": 0.6, "gord_100g": 9.5},
    {"alimento": "Clara de ovo cozida", "grupo": "Proteínas", "kcal_100g": 59.0, "prot_100g": 13.4, "carb_100g": 0.0, "gord_100g": 0.1},

    # --- CARBOIDRATOS ---
    {"alimento": "Arroz tipo 1 cozido", "grupo": "Carboidratos", "kcal_100g": 128.0, "prot_100g": 2.5, "carb_100g": 28.1, "gord_100g": 0.2},
    {"alimento": "Arroz parboilizado cozido", "grupo": "Carboidratos", "kcal_100g": 128.0, "prot_100g": 2.5, "carb_100g": 28.1, "gord_100g": 0.2},
    {"alimento": "Arroz integral cozido", "grupo": "Carboidratos", "kcal_100g": 124.0, "prot_100g": 2.6, "carb_100g": 25.8, "gord_100g": 1.0},
    {"alimento": "Macarrão comum cozido", "grupo": "Carboidratos", "kcal_100g": 158.0, "prot_100g": 5.8, "carb_100g": 30.9, "gord_100g": 0.9},
    {"alimento": "Batata-doce cozida", "grupo": "Carboidratos", "kcal_100g": 77.0, "prot_100g": 0.6, "carb_100g": 18.4, "gord_100g": 0.1},
    {"alimento": "Batata inglesa cozida", "grupo": "Carboidratos", "kcal_100g": 52.0, "prot_100g": 1.2, "carb_100g": 11.9, "gord_100g": 0.0},
    {"alimento": "Mandioca (aipim) cozida", "grupo": "Carboidratos", "kcal_100g": 125.0, "prot_100g": 0.6, "carb_100g": 30.1, "gord_100g": 0.3},
    {"alimento": "Inhame cozido / cru (TACO)", "grupo": "Carboidratos", "kcal_100g": 97.0, "prot_100g": 2.1, "carb_100g": 23.2, "gord_100g": 0.2},
    {"alimento": "Cuscuz de milho cozido", "grupo": "Carboidratos", "kcal_100g": 113.0, "prot_100g": 2.2, "carb_100g": 25.3, "gord_100g": 0.7},
    {"alimento": "Milho verde cozido drenado", "grupo": "Carboidratos", "kcal_100g": 128.0, "prot_100g": 6.1, "carb_100g": 26.6, "gord_100g": 0.6},
    {"alimento": "Tapioca (goma hidratada)", "grupo": "Carboidratos", "kcal_100g": 240.0, "prot_100g": 0.2, "carb_100g": 59.6, "gord_100g": 0.1},
    {"alimento": "Aveia em flocos crua", "grupo": "Carboidratos", "kcal_100g": 394.0, "prot_100g": 13.9, "carb_100g": 66.6, "gord_100g": 8.5},
    {"alimento": "Pão francês tradicional", "grupo": "Carboidratos", "kcal_100g": 300.0, "prot_100g": 8.0, "carb_100g": 58.6, "gord_100g": 3.1},
    {"alimento": "Pão de forma integral", "grupo": "Carboidratos", "kcal_100g": 253.0, "prot_100g": 9.4, "carb_100g": 49.9, "gord_100g": 3.7},
    {"alimento": "Mel de abelha", "grupo": "Carboidratos", "kcal_100g": 309.0, "prot_100g": 0.0, "carb_100g": 84.0, "gord_100g": 0.0},

    # --- LEGUMINOSAS ---
    {"alimento": "Feijão carioca cozido", "grupo": "Leguminosas", "kcal_100g": 76.0, "prot_100g": 4.8, "carb_100g": 13.6, "gord_100g": 0.5},
    {"alimento": "Feijão preto cozido", "grupo": "Leguminosas", "kcal_100g": 77.0, "prot_100g": 4.5, "carb_100g": 14.0, "gord_100g": 0.5},
    {"alimento": "Lentilha cozida", "grupo": "Leguminosas", "kcal_100g": 93.0, "prot_100g": 6.3, "carb_100g": 16.3, "gord_100g": 0.5},
    {"alimento": "Grão-de-bico cozido", "grupo": "Leguminosas", "kcal_100g": 164.0, "prot_100g": 8.9, "carb_100g": 27.4, "gord_100g": 2.6},

    # --- LATICÍNIOS ---
    {"alimento": "Leite desnatado UHT", "grupo": "Laticínios", "kcal_100g": 36.0, "prot_100g": 3.2, "carb_100g": 5.0, "gord_100g": 0.2},
    {"alimento": "Leite integral UHT", "grupo": "Laticínios", "kcal_100g": 62.0, "prot_100g": 3.1, "carb_100g": 4.7, "gord_100g": 3.2},
    {"alimento": "Iogurte natural integral", "grupo": "Laticínios", "kcal_100g": 51.0, "prot_100g": 4.1, "carb_100g": 1.9, "gord_100g": 3.0},
    {"alimento": "Iogurte natural desnatado", "grupo": "Laticínios", "kcal_100g": 41.0, "prot_100g": 3.8, "carb_100g": 5.8, "gord_100g": 0.3},
    {"alimento": "Queijo minas frescal", "grupo": "Laticínios", "kcal_100g": 264.0, "prot_100g": 17.4, "carb_100g": 3.2, "gord_100g": 20.2},
    {"alimento": "Queijo ricota", "grupo": "Laticínios", "kcal_100g": 140.0, "prot_100g": 12.6, "carb_100g": 3.8, "gord_100g": 8.1},
    {"alimento": "Queijo cottage magro", "grupo": "Laticínios", "kcal_100g": 72.0, "prot_100g": 12.4, "carb_100g": 2.7, "gord_100g": 1.0},
    {"alimento": "Queijo mussarela", "grupo": "Laticínios", "kcal_100g": 330.0, "prot_100g": 22.6, "carb_100g": 3.0, "gord_100g": 25.2},
    {"alimento": "Requeijão cremoso", "grupo": "Laticínios", "kcal_100g": 257.0, "prot_100g": 9.6, "carb_100g": 2.4, "gord_100g": 23.4},

    # --- FRUTAS ---
    {"alimento": "Banana nanica crua", "grupo": "Frutas", "kcal_100g": 92.0, "prot_100g": 1.4, "carb_100g": 23.8, "gord_100g": 0.1},
    {"alimento": "Banana prata crua", "grupo": "Frutas", "kcal_100g": 98.0, "prot_100g": 1.3, "carb_100g": 26.0, "gord_100g": 0.1},
    {"alimento": "Maçã Fuji com casca crua", "grupo": "Frutas", "kcal_100g": 56.0, "prot_100g": 0.3, "carb_100g": 15.2, "gord_100g": 0.1},
    {"alimento": "Mamão papaia cru", "grupo": "Frutas", "kcal_100g": 40.0, "prot_100g": 0.5, "carb_100g": 10.4, "gord_100g": 0.1},
    {"alimento": "Morango cru", "grupo": "Frutas", "kcal_100g": 30.0, "prot_100g": 0.9, "carb_100g": 6.8, "gord_100g": 0.3},
    {"alimento": "Uva Itália crua", "grupo": "Frutas", "kcal_100g": 53.0, "prot_100g": 0.7, "carb_100g": 13.6, "gord_100g": 0.2},
    {"alimento": "Laranja pêra crua", "grupo": "Frutas", "kcal_100g": 37.0, "prot_100g": 1.0, "carb_100g": 8.9, "gord_100g": 0.1},
    {"alimento": "Manga Palmer crua", "grupo": "Frutas", "kcal_100g": 72.0, "prot_100g": 0.4, "carb_100g": 19.4, "gord_100g": 0.2},
    {"alimento": "Abacaxi cru", "grupo": "Frutas", "kcal_100g": 48.0, "prot_100g": 0.9, "carb_100g": 12.3, "gord_100g": 0.1},
    {"alimento": "Melancia crua", "grupo": "Frutas", "kcal_100g": 33.0, "prot_100g": 0.9, "carb_100g": 8.1, "gord_100g": 0.0},
    {"alimento": "Melão cru", "grupo": "Frutas", "kcal_100g": 29.0, "prot_100g": 0.7, "carb_100g": 7.5, "gord_100g": 0.0},
    {"alimento": "Pêra Williams crua", "grupo": "Frutas", "kcal_100g": 53.0, "prot_100g": 0.6, "carb_100g": 14.0, "gord_100g": 0.1},
    {"alimento": "Kiwi cru", "grupo": "Frutas", "kcal_100g": 51.0, "prot_100g": 1.3, "carb_100g": 11.5, "gord_100g": 0.6},

    # --- GORDURAS ---
    {"alimento": "Azeite de oliva extra virgem", "grupo": "Gorduras", "kcal_100g": 884.0, "prot_100g": 0.0, "carb_100g": 0.0, "gord_100g": 100.0},
    {"alimento": "Manteiga com sal", "grupo": "Gorduras", "kcal_100g": 726.0, "prot_100g": 0.4, "carb_100g": 0.1, "gord_100g": 82.4},
    {"alimento": "Abacate cru", "grupo": "Gorduras", "kcal_100g": 96.0, "prot_100g": 1.2, "carb_100g": 6.0, "gord_100g": 8.4},
    {"alimento": "Pasta de amendoim integral", "grupo": "Gorduras", "kcal_100g": 604.0, "prot_100g": 27.0, "carb_100g": 20.7, "gord_100g": 50.1},
    {"alimento": "Castanha-de-caju torrada", "grupo": "Gorduras", "kcal_100g": 574.0, "prot_100g": 15.3, "carb_100g": 32.7, "gord_100g": 46.4},
    {"alimento": "Castanha-do-Brasil (Pará) crua", "grupo": "Gorduras", "kcal_100g": 643.0, "prot_100g": 14.5, "carb_100g": 15.1, "gord_100g": 63.5},
    {"alimento": "Amendoim torrado salgado", "grupo": "Gorduras", "kcal_100g": 606.0, "prot_100g": 22.5, "carb_100g": 18.7, "gord_100g": 54.0},
    {"alimento": "Nozes cruas", "grupo": "Gorduras", "kcal_100g": 620.0, "prot_100g": 14.0, "carb_100g": 18.4, "gord_100g": 59.4},
    {"alimento": "Semente de chia", "grupo": "Gorduras", "kcal_100g": 486.0, "prot_100g": 16.5, "carb_100g": 42.1, "gord_100g": 30.7},
    {"alimento": "Semente de linhaça", "grupo": "Gorduras", "kcal_100g": 495.0, "prot_100g": 14.1, "carb_100g": 43.3, "gord_100g": 32.3},

    # --- VEGETAIS ---
    {"alimento": "Brócolis cozido", "grupo": "Vegetais", "kcal_100g": 25.0, "prot_100g": 2.1, "carb_100g": 4.4, "gord_100g": 0.5},
    {"alimento": "Abóbora cabotiã cozida", "grupo": "Vegetais", "kcal_100g": 48.0, "prot_100g": 1.4, "carb_100g": 10.8, "gord_100g": 0.7},
    {"alimento": "Cenoura cozida", "grupo": "Vegetais", "kcal_100g": 30.0, "prot_100g": 0.8, "carb_100g": 6.7, "gord_100g": 0.2},
    {"alimento": "Alface crespa crua", "grupo": "Vegetais", "kcal_100g": 11.0, "prot_100g": 1.3, "carb_100g": 1.7, "gord_100g": 0.2},
    {"alimento": "Tomate cru", "grupo": "Vegetais", "kcal_100g": 15.0, "prot_100g": 1.1, "carb_100g": 3.1, "gord_100g": 0.2},
]


def carregar_tabela_alimentos(df_personalizados: pd.DataFrame | None = None) -> pd.DataFrame:
    """Combina a base TACO embutida com alimentos personalizados cadastrados pelo coach."""
    base = pd.DataFrame(ALIMENTOS_TACO).copy()
    base["origem"] = "TACO"

    if df_personalizados is not None and not df_personalizados.empty:
        extras = df_personalizados.copy()
        for col in ("alimento", "grupo", "kcal_100g", "prot_100g", "carb_100g", "gord_100g"):
            if col not in extras.columns:
                extras[col] = "" if col in ("alimento", "grupo") else 0.0
        extras["alimento"] = extras["alimento"].fillna("").astype(str).str.strip()
        extras["grupo"] = extras["grupo"].fillna("").astype(str).str.strip()
        extras.loc[extras["grupo"] == "", "grupo"] = "Outros"
        for col in ("kcal_100g", "prot_100g", "carb_100g", "gord_100g"):
            extras[col] = pd.to_numeric(extras[col], errors="coerce").fillna(0.0)
        extras = extras[extras["alimento"] != ""].copy()
        extras["origem"] = "Personalizado"
        if not extras.empty:
            combinado = pd.concat(
                [base, extras[["alimento", "grupo", "kcal_100g", "prot_100g", "carb_100g", "gord_100g", "origem"]]],
                ignore_index=True,
            )
            combinado["_chave"] = combinado["alimento"].str.lower()
            combinado = combinado.drop_duplicates(subset=["_chave"], keep="last").drop(columns=["_chave"])
            return combinado.sort_values(["grupo", "alimento"], key=lambda s: s.astype(str).str.lower()).reset_index(drop=True)

    return base.sort_values(["grupo", "alimento"], key=lambda s: s.astype(str).str.lower()).reset_index(drop=True)


def calcular_macros_alimento(item_ou_row, gramas: float) -> dict:
    """Calcula kcal, proteína, carboidrato e gordura para uma porção em gramas."""
    fator = max(0.0, float(gramas or 0.0)) / 100.0
    kcal = float(item_ou_row.get("kcal_100g", 0.0) or 0.0) * fator
    prot = float(item_ou_row.get("prot_100g", 0.0) or 0.0) * fator
    carb = float(item_ou_row.get("carb_100g", 0.0) or 0.0) * fator
    gord = float(item_ou_row.get("gord_100g", 0.0) or 0.0) * fator
    return {
        "kcal": round(kcal, 1),
        "prot": round(prot, 1),
        "carb": round(carb, 1),
        "gord": round(gord, 1),
    }


def criterio_padrao_grupo(grupo: str) -> str:
    """Define qual macronutriente representa melhor o grupo alimentar na equivalência."""
    texto = str(grupo or "").strip().lower()
    if "prote" in texto or "latic" in texto:
        return "proteina"
    if "carbo" in texto or "fruta" in texto or "legum" in texto:
        return "carboidrato"
    if "gord" in texto:
        return "gordura"
    return "calorias"


def arredondar_gramas_praticas(gramas: float) -> int:
    """Arredonda porções para pesagem prática na cozinha (1g até 30g; múltiplos de 5g acima)."""
    valor = max(1.0, float(gramas or 0.0))
    if valor <= 30.0:
        return int(round(valor))
    return max(5, int(round(valor / 5.0) * 5))


def calcular_gramas_equivalentes(
    alimento_origem,
    gramas_origem: float,
    alimento_destino,
    criterio: str = "auto",
) -> int:
    """Calcula quantos gramas do alimento substituto igualam o macro-alvo ou calorias da origem."""
    macros_origem = calcular_macros_alimento(alimento_origem, gramas_origem)
    modo = criterio_padrao_grupo(alimento_origem.get("grupo", "")) if criterio == "auto" else criterio

    mapa = {
        "proteina": ("prot", "prot_100g"),
        "carboidrato": ("carb", "carb_100g"),
        "gordura": ("gord", "gord_100g"),
        "calorias": ("kcal", "kcal_100g"),
    }
    chave_orig, chave_dest = mapa.get(modo, ("kcal", "kcal_100g"))
    alvo = float(macros_origem.get(chave_orig, 0.0) or 0.0)
    densidade_dest = float(alimento_destino.get(chave_dest, 0.0) or 0.0)

    if alvo <= 0 or densidade_dest <= 0:
        # Fallback por calorias quando o macro escolhido é zero em algum dos alimentos.
        alvo = float(macros_origem.get("kcal", 0.0) or 0.0)
        densidade_dest = float(alimento_destino.get("kcal_100g", 0.0) or 0.0)
        if alvo <= 0 or densidade_dest <= 0:
            return int(max(1, round(float(gramas_origem or 100.0))))

    gramas_exatas = (alvo / densidade_dest) * 100.0
    return arredondar_gramas_praticas(gramas_exatas)
