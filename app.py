import os
import sys
import streamlit as st
from streamlit_gsheets import GSheetsConnection
import pandas as pd
from datetime import datetime, timedelta, date
import time
import base64
import json
try:
    import extra_streamlit_components as stx
except ModuleNotFoundError:
    stx = None
import html

_APP_DIR = os.path.dirname(os.path.abspath(__file__))
if _APP_DIR not in sys.path:
    sys.path.insert(0, _APP_DIR)

from utilitarios import (
    _formatar_numero_br,
    acesso_aluno_ativo,
    agora_brasilia,
    erro_quota_google,
    parse_data_br,
)
from financeiro import (
    _coluna_email_pagamento,
    _valor_linha,
    formatar_link_whatsapp,
    normalizar_chave_pix,
    normalizar_whatsapp,
    registrar_pagamento_aluno,
    status_pagamento_aluno,
)
from relatorios import (
    gerar_feedback_mensal,
    gerar_relatorio_mensal_html,
    gerar_relatorio_mensal_pdf,
)
from montador import (
    COLUNAS_BIBLIOTECA_EXERCICIOS,
    COLUNAS_EDITOR_TREINO,
    COLUNAS_HISTORICO_PROTOCOLOS,
    COLUNAS_MODELOS_TREINO,
    dataframe_com_colunas,
    exibir_confirmacoes_montador,
    iniciar_montador_treino,
    ler_aba_opcional,
    preparar_catalogo_exercicios,
    preparar_exercicios_editor,
    render_aba_biblioteca_exercicios,
    render_aba_copiar_de_aluno,
    render_aba_historico_protocolos,
    render_aba_modelos_treino,
    render_editor_protocolo,
)
from dieta import (
    render_aba_dieta_aluno,
    render_secao_dieta_coach,
)
from planejamento import (
    ABA_PLANEJAMENTO_TREINOS,
    COLUNAS_PLANEJAMENTO,
    avaliar_status_ciclo,
    chave_ordenacao_ciclo,
    contar_sessoes_no_ciclo,
    montar_notificacoes_coach,
    obter_plano_aluno,
    render_cartao_planejamento_coach,
    render_central_avisos_coach,
    render_resumo_ciclo_aluno,
    status_ciclos_todos_alunos,
)

# --- 1. CONFIGURAÇÃO ---
st.set_page_config(page_title="JV PERFORMANCE", page_icon="💪", layout="centered")

# --- 2. COOKIE MANAGER ---
class CookieManagerFallback:
    def get(self, *args, **kwargs):
        return None

    def get_all(self):
        return {}

    def set(self, *args, **kwargs):
        return None

    def delete(self, *args, **kwargs):
        return None

cookie_manager = stx.CookieManager() if stx else CookieManagerFallback()
LOGIN_COOKIE = "jv_ferreira_login"

def salvar_login_persistente(email):
    try:
        cookie_manager.set(
            cookie=LOGIN_COOKIE,
            val=str(email).strip().lower(),
            expires_at=datetime.now() + timedelta(days=90)
        )
    except Exception:
        pass

def limpar_login_persistente():
    try:
        todos_cookies = cookie_manager.get_all()
        if LOGIN_COOKIE in todos_cookies:
            cookie_manager.delete(LOGIN_COOKIE)
    except Exception:
        pass

# --- 3. INICIALIZAÇÃO DE ESTADO ---
defaults = {
    'logado': False, 'email': '', 'saindo': False,
    'ex_index': 0, 'cargas_sessao': {}, 'reps_sessao': {},
    'series_concluidas': {}, 'exercicios_concluidos': [], 'ultimo_salvamento_treino': '',
    'rascunho_servidor_ok': None, 'treino_finalizado': False,
    'notas_sessao': '', 'aba_ativa': 'treino',
    'treino_ativo': None, 'treino_estado_carregado': '',
    'coach_dashboard_visivel': False
}
for k, v in defaults.items():
    if k not in st.session_state:
        st.session_state[k] = v

# --- 4. PERSISTÊNCIA POR COOKIE ---
if not st.session_state.logado and not st.session_state.saindo:
    try:
        token = cookie_manager.get(cookie=LOGIN_COOKIE)
    except Exception:
        token = None
    if not token and stx:
        # Em alguns celulares o componente de cookie demora um ciclo para hidratar.
        time.sleep(0.4)
        try:
            token = cookie_manager.get(cookie=LOGIN_COOKIE)
        except Exception:
            token = None
    if token:
        st.session_state.logado = True
        st.session_state.email = str(token).strip().lower()
        st.session_state.saindo = False

# --- 5. LOGO ---
def get_base64_image(image_path):
    try:
        with open(image_path, "rb") as img_file:
            return base64.b64encode(img_file.read()).decode()
    except:
        return None

img_data = get_base64_image("JV Ferreira logo.jpeg")
logo_url = f"data:image/jpeg;base64,{img_data}" if img_data else \
    "https://drive.google.com/uc?export=view&id=1oIpYQkIp4Y0M0vumaR5Tpa0yVDwSF7mc"

# --- 6. CONFIGURAÇÃO ---
EMAIL_COACH = "jaaovictor96@gmail.com"
conn = st.connection("gsheets", type=GSheetsConnection, ttl=3600)


def _erro_aba_inexistente(exc) -> bool:
    if erro_quota_google(exc):
        return False
    partes = [f"{type(exc).__name__} {exc}"]
    causa = getattr(exc, "__cause__", None) or getattr(exc, "__context__", None)
    if causa is not None:
        if erro_quota_google(causa):
            return False
        partes.append(f"{type(causa).__name__} {causa}")
    mensagem = " ".join(partes).lower()
    if "permission" in mensagem or "403" in mensagem or "unauthorized" in mensagem:
        return False
    return any(
        trecho in mensagem
        for trecho in (
            "worksheetnotfound",
            "unable to parse range",
            "does not exist",
            "not found",
            "invalid_argument",
            "no worksheet",
        )
    )


@st.cache_data(ttl=180, show_spinner=False)
def _ler_planilha_interna(worksheet: str):
    # Abas opcionais ainda não criadas retornam None imediatamente e ficam em cache
    # até o próximo salvar/limpar cache, evitando novas chamadas e esperas a cada clique.
    ultimo_erro = None
    for tentativa in range(3):
        try:
            return conn.read(worksheet=worksheet, ttl=0)
        except Exception as erro:
            if _erro_aba_inexistente(erro):
                return None
            ultimo_erro = erro
            if tentativa < 2:
                time.sleep(0.5 * (tentativa + 1))
    raise ultimo_erro


def ler_planilha(worksheet: str):
    resultado = _ler_planilha_interna(worksheet)
    if resultado is None:
        raise ValueError(f"Aba '{worksheet}' não encontrada na planilha.")
    return resultado


ler_planilha.clear = _ler_planilha_interna.clear

def ler_sem_cache(worksheet: str):
    # Mantido por compatibilidade: todas as seções compartilham a mesma leitura.
    return ler_planilha(worksheet)


# --- 7. FUNÇÕES DE ENGAJAMENTO ---


RASCUNHO_TREINO_PARAM = "treino_em_andamento"
COLUNAS_RASCUNHO = [
    "email_aluno", "treino", "indice", "cargas_json",
    "repeticoes_json", "concluidos_json", "notas", "atualizado_em"
]


def salvar_rascunho_servidor(payload):
    try:
        try:
            df = ler_sem_cache("treinos_em_andamento")
        except Exception:
            df = pd.DataFrame(columns=COLUNAS_RASCUNHO)
        for coluna in COLUNAS_RASCUNHO:
            if coluna not in df.columns:
                df[coluna] = ""
        email = str(payload.get("email", "")).strip().lower()
        if not df.empty:
            df["email_aluno"] = df["email_aluno"].astype(str).str.strip().str.lower()
            df = df[df["email_aluno"] != email].copy()
        nova_linha = pd.DataFrame([{
            "email_aluno": email,
            "treino": payload.get("treino", ""),
            "indice": payload.get("indice", 0),
            "cargas_json": json.dumps(payload.get("cargas", {}), ensure_ascii=False),
            "repeticoes_json": json.dumps(payload.get("repeticoes", {}), ensure_ascii=False),
            "concluidos_json": json.dumps(payload.get("concluidos", [])),
            "notas": payload.get("notas", ""),
            "atualizado_em": payload.get("atualizado_em", ""),
        }])
        conn.update(
            worksheet="treinos_em_andamento",
            data=pd.concat([df[COLUNAS_RASCUNHO], nova_linha], ignore_index=True)
        )
        return True
    except Exception:
        return False

def carregar_rascunho_servidor(email):
    try:
        df = ler_sem_cache("treinos_em_andamento")
        if df.empty or "email_aluno" not in df.columns:
            return None
        df["email_aluno"] = df["email_aluno"].astype(str).str.strip().str.lower()
        linha = df[df["email_aluno"] == str(email).strip().lower()]
        if linha.empty:
            return None
        row = linha.iloc[-1]
        atualizado = str(row.get("atualizado_em", ""))
        return {
            "email": str(email).strip().lower(),
            "treino": str(row.get("treino", "")),
            "indice": int(float(row.get("indice", 0) or 0)),
            "cargas": json.loads(str(row.get("cargas_json", "{}") or "{}")),
            "repeticoes": json.loads(str(row.get("repeticoes_json", "{}") or "{}")),
            "concluidos": json.loads(str(row.get("concluidos_json", "[]") or "[]")),
            "notas": str(row.get("notas", "")),
            "salvo_em": atualizado[-5:] if atualizado else "",
        }
    except Exception:
        return None

def limpar_rascunho_servidor(email):
    try:
        df = ler_sem_cache("treinos_em_andamento")
        if df.empty or "email_aluno" not in df.columns:
            return
        df["email_aluno"] = df["email_aluno"].astype(str).str.strip().str.lower()
        df = df[df["email_aluno"] != str(email).strip().lower()].copy()
        conn.update(worksheet="treinos_em_andamento", data=df[COLUNAS_RASCUNHO])
    except Exception:
        pass

def salvar_rascunho_treino(email, treino, indice, cargas, repeticoes=None, concluidos=None, notas="", salvar_servidor=False):
    try:
        agora = agora_brasilia()
        salvo_em = agora.strftime("%H:%M")
        payload = {
            "email": str(email).strip().lower(),
            "treino": str(treino),
            "indice": int(indice),
            "cargas": {str(k): float(v) for k, v in cargas.items()},
            "repeticoes": {str(k): int(v) for k, v in (repeticoes or {}).items()},
            "concluidos": [int(i) for i in (concluidos or [])],
            "notas": str(notas),
            "salvo_em": salvo_em,
            "atualizado_em": agora.strftime("%d/%m/%Y %H:%M"),
        }
        st.session_state.ultimo_salvamento_treino = salvo_em
        bruto = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        st.query_params[RASCUNHO_TREINO_PARAM] = base64.urlsafe_b64encode(bruto).decode("ascii").rstrip("=")
        if salvar_servidor:
            st.session_state.rascunho_servidor_ok = salvar_rascunho_servidor(payload)
    except Exception:
        pass

def carregar_rascunho_treino(email):
    try:
        token = st.query_params.get(RASCUNHO_TREINO_PARAM, "")
        if isinstance(token, list):
            token = token[0] if token else ""
        if token:
            token = str(token) + "=" * (-len(str(token)) % 4)
            payload = json.loads(base64.urlsafe_b64decode(token.encode("ascii")).decode("utf-8"))
            if str(payload.get("email", "")).strip().lower() == str(email).strip().lower():
                return payload
    except Exception:
        pass
    return carregar_rascunho_servidor(email)

def limpar_rascunho_treino(email=None, limpar_servidor=False):
    try:
        if RASCUNHO_TREINO_PARAM in st.query_params:
            del st.query_params[RASCUNHO_TREINO_PARAM]
    except Exception:
        pass
    if limpar_servidor and email:
        limpar_rascunho_servidor(email)

def calcular_streak(historico: pd.DataFrame, email: str) -> int:
    if historico.empty:
        return 0
    df = historico[historico['email_aluno'] == email].copy()
    if df.empty:
        return 0
    try:
        df['data_dt'] = parse_data_br(df['data']).dt.date
        dias = sorted(df['data_dt'].unique(), reverse=True)
        hoje = agora_brasilia().date()
        ontem = hoje - timedelta(days=1)
        if dias[0] not in (hoje, ontem):
            return 0
        streak = 1
        for i in range(1, len(dias)):
            if (dias[i - 1] - dias[i]).days == 1:
                streak += 1
            else:
                break
        return streak
    except:
        return 0

def frases_streak(streak: int) -> tuple:
    if streak == 0:
        return "💤", "Hora de voltar à ação!"
    elif streak == 1:
        return "🔥", "Primeiro passo dado. Não pare agora!"
    elif streak <= 3:
        return "⚡", f"{streak} dias seguidos. O hábito está se formando."
    elif streak <= 7:
        return "🚀", f"{streak} dias consecutivos. Você está em chamas!"
    elif streak <= 14:
        return "💎", f"{streak} dias! Consistência de atleta de elite."
    else:
        return "🏆", f"{streak} dias seguidos. Você é imparável!"

def calcular_volume(exercicios_df: pd.DataFrame, cargas: dict) -> float:
    total = 0.0
    for idx, row in exercicios_df.iterrows():
        carga = cargas.get(f"carga_{idx}", 0)
        series = int(float(row['series'])) if pd.notnull(row.get('series')) else 0
        reps = int(float(row['reps'])) if pd.notnull(row.get('reps')) else 0
        total += carga * series * reps
    return total

def volume_anterior(historico: pd.DataFrame, email: str, treino: str,
                    exercicios_df: pd.DataFrame) -> float:
    if historico.empty:
        return 0.0
    df = historico[(historico['email_aluno'] == email) &
                   (historico['treino'] == treino)].copy()
    if df.empty:
        return 0.0
    try:
        df['data_dt'] = parse_data_br(df['data'])
        ultima_data = df['data_dt'].max()
        df_ult = df[df['data_dt'] == ultima_data]
        total = 0.0
        for _, row in exercicios_df.iterrows():
            filtro = df_ult[df_ult['exercicio'] == row['exercicio']]
            if not filtro.empty:
                carga = float(filtro.iloc[-1]['carga'])
                series = int(float(row['series'])) if pd.notnull(row.get('series')) else 0
                reps = int(float(row['reps'])) if pd.notnull(row.get('reps')) else 0
                total += carga * series * reps
        return total
    except:
        return 0.0


def carregar_pagamentos_seguro() -> pd.DataFrame:
    try:
        return ler_sem_cache("pagamentos")
    except:
        return pd.DataFrame(columns=["email_aluno", "valor", "vencimento", "status", "data_pagamento", "chave_pix"])


def carregar_checkins_seguro() -> pd.DataFrame:
    colunas_padrao = [
        "data", "email", "peso", "adesao_semana", "intensidade_treinos",
        "sono_medio_horas", "recuperacao_pos_treino", "estresse_rotina",
        "nivel_dor", "dor_desconforto", "performance_semana", "feedback"
    ]
    try:
        df = ler_sem_cache("checkins")
        return df if df is not None and not df.empty else pd.DataFrame(columns=colunas_padrao)
    except Exception:
        return pd.DataFrame(columns=colunas_padrao)


def status_checkin_semanal(email_aluno: str, df_checkins: pd.DataFrame, referencia=None) -> dict:
    hoje = referencia or agora_brasilia().date()
    inicio_semana = hoje - timedelta(days=hoje.weekday())
    email_norm = str(email_aluno or "").strip().lower()
    feito_na_semana = False
    ultimo_checkin = None

    if df_checkins is not None and not df_checkins.empty and {"email", "data"}.issubset(df_checkins.columns):
        df_c = df_checkins.copy()
        df_c["email_norm"] = df_c["email"].fillna("").astype(str).str.strip().str.lower()
        df_c = df_c[df_c["email_norm"] == email_norm]
        if not df_c.empty:
            datas = parse_data_br(df_c["data"]).dropna().dt.date
            if not datas.empty:
                ultimo_checkin = datas.max()
                feito_na_semana = bool((datas >= inicio_semana).any())

    em_janela_cobranca = hoje.weekday() >= 4  # Sexta (4), Sábado (5), Domingo (6)
    pendente_aviso = (not feito_na_semana) and em_janela_cobranca

    if feito_na_semana:
        rotulo_coach = "🟢 Em dia"
    elif em_janela_cobranca:
        rotulo_coach = "🟡 Pendente"
    else:
        rotulo_coach = "⚪ Aguardando sexta"

    return {
        "feito_na_semana": feito_na_semana,
        "em_janela_cobranca": em_janela_cobranca,
        "pendente_aviso": pendente_aviso,
        "ultimo_checkin": ultimo_checkin,
        "rotulo_coach": rotulo_coach,
        "eh_sexta": hoje.weekday() == 4,
    }


def alerta_checkin_aluno(email_aluno: str, df_checkins: pd.DataFrame) -> dict:
    """Identifica sinais de dor, baixa nota ou má recuperação no último check-in do aluno."""
    email_norm = str(email_aluno or "").strip().lower()
    if df_checkins is None or df_checkins.empty or not {"email", "data"}.issubset(df_checkins.columns):
        return {"nivel": 0, "rotulo": "⚪ -", "detalhe": ""}

    df_c = df_checkins.copy()
    df_c["email_norm"] = df_c["email"].fillna("").astype(str).str.strip().str.lower()
    df_c = df_c[df_c["email_norm"] == email_norm].copy()
    if df_c.empty:
        return {"nivel": 0, "rotulo": "⚪ -", "detalhe": ""}

    df_c["_data_dt"] = parse_data_br(df_c["data"])
    df_c = df_c.dropna(subset=["_data_dt"]).sort_values("_data_dt")
    if df_c.empty:
        return {"nivel": 0, "rotulo": "⚪ -", "detalhe": ""}

    ultimo = df_c.iloc[-1]
    nivel_dor = str(ultimo.get("nivel_dor", "") or "").strip()
    dor_txt = str(ultimo.get("dor_desconforto", "") or "").strip()
    rec_txt = str(ultimo.get("recuperacao_pos_treino", "") or "").strip()
    nota = pd.to_numeric(ultimo.get("performance_semana"), errors="coerce")

    dor_ignorada = {"", "nan", "none", "não", "nao", "sem dores", "nenhuma", "nenhum", "-"}
    if nivel_dor == "Dor que atrapalhou o treino":
        detalhe = dor_txt if dor_txt.lower() not in dor_ignorada else "dor que atrapalhou o treino"
        return {"nivel": 2, "rotulo": "🔴 Dor no treino", "detalhe": detalhe}
    if nivel_dor == "Incômodo leve":
        detalhe = dor_txt if dor_txt.lower() not in dor_ignorada else "incômodo leve"
        return {"nivel": 1, "rotulo": "🟡 Incômodo leve", "detalhe": detalhe}
    if not nivel_dor and dor_txt.lower() not in dor_ignorada:
        return {"nivel": 1, "rotulo": "🟡 Relato de dor", "detalhe": dor_txt}

    motivos = []
    if pd.notna(nota) and float(nota) <= 5:
        motivos.append(f"nota {int(float(nota))}/10")
    if rec_txt in ("Cansado", "Ruim", "Muito ruim"):
        motivos.append(f"recuperação: {rec_txt.lower()}")
    if motivos:
        return {"nivel": 1, "rotulo": "🟡 Atenção", "detalhe": ", ".join(motivos)}

    return {"nivel": 0, "rotulo": "🟢 Normal", "detalhe": ""}


# --- 8. CSS GLOBAL ---
st.markdown(f"""
    <style>
    @import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&family=Space+Grotesk:wght@500;700;900&display=swap');

    @keyframes fadeSlideUp {{
        from {{ opacity: 0; transform: translateY(14px); }}
        to   {{ opacity: 1; transform: translateY(0); }}
    }}
    @keyframes goldPulse {{
        0%, 100% {{ box-shadow: 0 0 0 0 rgba(249,192,61,0); }}
        50%        {{ box-shadow: 0 0 18px 4px rgba(249,192,61,0.18); }}
    }}
    @keyframes shimmer {{
        0%   {{ background-position: -200% center; }}
        100% {{ background-position: 200% center; }}
    }}
    @keyframes barGrow {{
        from {{ width: 0%; }}
    }}

    .stApp {{
        background: linear-gradient(rgba(10,10,10,0.97), rgba(10,10,10,0.97)),
                    url('{logo_url}');
        background-size: contain !important;
        background-position: center !important;
        background-repeat: no-repeat !important;
        background-attachment: fixed !important;
    }}
    [data-testid="stAppViewContainer"], [data-testid="stHeader"] {{
        background-color: transparent !important;
    }}
    .block-container {{
        padding-left: 1rem !important;
        padding-right: 1rem !important;
        padding-top: 2rem !important;
    }}

    .main-title {{
        color: #F9C03D; font-family: 'Space Grotesk', sans-serif;
        font-weight: 900; letter-spacing: -2px; text-align: center;
        text-transform: uppercase; font-size: clamp(2.2rem, 8vw, 3.5rem);
        margin-bottom: 0; line-height: 0.95;
        text-shadow: 0 0 40px rgba(249,192,61,0.25);
    }}
    .sub-title {{
        text-align: center; color: #444; font-family: 'Inter', sans-serif;
        font-size: 0.65rem; letter-spacing: 4px; margin: 10px 0 36px;
        text-transform: uppercase;
    }}

    /* Perfil do atleta: primeira leitura da tela, pensado para uso com uma mão. */
    .builder-hero {{
        margin: 4px 0 18px; padding: 20px; border: 1px solid rgba(249,192,61,.22); border-radius: 8px;
        background: linear-gradient(135deg, rgba(249,192,61,.13), rgba(20,19,19,.96) 58%);
        box-shadow: 0 8px 28px rgba(0,0,0,.24);
    }}
    .builder-kicker {{ color:#F9C03D; font-family:'Inter',sans-serif; font-size:10px; font-weight:800; letter-spacing:1.8px; text-transform:uppercase; }}
    .builder-title {{ color:#fff; font-family:'Space Grotesk',sans-serif; font-size:1.6rem; font-weight:900; margin:5px 0 4px; }}
    .builder-copy {{ color:#aaa; font-family:'Inter',sans-serif; font-size:12px; line-height:1.45; margin:0; }}
    .builder-summary {{ display:grid; grid-template-columns:repeat(3,minmax(0,1fr)); gap:8px; margin:12px 0; }}
    .builder-summary-item {{ padding:11px 8px; background:rgba(255,255,255,.035); border:1px solid rgba(255,255,255,.07); border-radius:6px; text-align:center; }}
    .builder-summary-value {{ color:#F9C03D; font-family:'Space Grotesk',sans-serif; font-size:1.2rem; font-weight:900; }}
    .builder-summary-label {{ color:#777; font-family:'Inter',sans-serif; font-size:8px; font-weight:700; letter-spacing:1px; text-transform:uppercase; margin-top:4px; }}
    .builder-section-label {{ color:#F9C03D; font-family:'Inter',sans-serif; font-size:10px; font-weight:800; letter-spacing:1.6px; margin:20px 0 8px; }}

    .athlete-hero {{
        position: relative; overflow: hidden; margin: 4px 0 14px; padding: 22px 18px 16px;
        border: 1px solid rgba(249,192,61,0.22); border-radius: 8px;
        background: linear-gradient(135deg, rgba(249,192,61,0.16), rgba(25,23,18,0.98) 56%, rgba(15,15,15,0.98));
        box-shadow: 0 10px 30px rgba(0,0,0,0.30);
    }}
    .athlete-hero::after {{
        content: 'JV'; position: absolute; right: 14px; top: -24px; color: rgba(249,192,61,0.06);
        font-family: 'Space Grotesk', sans-serif; font-size: 8rem; font-weight: 900; line-height: 1;
        pointer-events: none;
    }}
    .athlete-profile {{ display: flex; align-items: center; gap: 12px; position: relative; z-index: 1; }}
    .athlete-avatar {{
        width: 52px; height: 52px; flex: 0 0 52px; display: flex; align-items: center; justify-content: center;
        color: #111; background: #F9C03D; border: 3px solid rgba(255,255,255,0.16); border-radius: 50%;
        font-family: 'Space Grotesk', sans-serif; font-size: 16px; font-weight: 900;
        box-shadow: 0 0 0 3px rgba(249,192,61,0.12);
    }}
    .athlete-name {{ color:#fff; font-family:'Space Grotesk',sans-serif; font-size:1.35rem; font-weight:900; line-height:1.05; }}
    .athlete-caption {{ color:#aaa; font-family:'Inter',sans-serif; font-size:11px; margin-top:4px; }}
    .athlete-status {{
        display:inline-flex; align-items:center; gap:6px; margin-top:8px; padding:5px 8px;
        border-radius:4px; background:rgba(249,192,61,0.12); color:#F9C03D;
        font-family:'Inter',sans-serif; font-size:10px; font-weight:700;
    }}
    .athlete-status-dot {{ width:6px; height:6px; border-radius:50%; background:#F9C03D; box-shadow:0 0 7px rgba(249,192,61,.8); }}
    .athlete-metrics {{ display:grid; grid-template-columns:repeat(3, minmax(0,1fr)); gap:1px; margin-top:18px; position:relative; z-index:1; background:rgba(255,255,255,.10); border:1px solid rgba(255,255,255,.06); border-radius:6px; overflow:hidden; }}
    .athlete-metric {{ min-width:0; padding:12px 6px; text-align:center; background:rgba(11,11,11,.40); }}
    .athlete-metric-value {{ color:#fff; font-family:'Space Grotesk',sans-serif; font-size:1.35rem; font-weight:900; line-height:1; white-space:nowrap; }}
    .athlete-metric-value.gold {{ color:#F9C03D; }}
    .athlete-metric-label {{ color:#8B8B8B; font-family:'Inter',sans-serif; font-size:8px; font-weight:700; letter-spacing:1px; text-transform:uppercase; margin-top:6px; }}
    .session-strip {{ display:flex; align-items:center; justify-content:space-between; gap:10px; margin:4px 0 14px; padding:11px 13px; background:rgba(20,19,19,.94); border:1px solid rgba(255,255,255,.08); border-radius:8px; }}
    .session-strip-title {{ color:#fff; font-family:'Space Grotesk',sans-serif; font-size:14px; font-weight:800; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }}
    .session-strip-detail {{ color:#F9C03D; font-family:'Inter',sans-serif; font-size:10px; font-weight:700; white-space:nowrap; }}

    .streak-card {{
        background: linear-gradient(135deg, rgba(249,192,61,0.10), rgba(249,192,61,0.03));
        border: 1px solid rgba(249,192,61,0.22); border-radius: 18px;
        padding: 18px 20px; display: flex; align-items: center; gap: 16px;
        margin-bottom: 16px;
        animation: fadeSlideUp 0.4s ease both, goldPulse 3s ease-in-out infinite;
    }}
    .streak-emoji {{ font-size: 2.2rem; line-height: 1; flex-shrink: 0; }}
    .streak-numero {{
        color: #F9C03D; font-family: 'Space Grotesk', sans-serif;
        font-weight: 900; font-size: 2.4rem; line-height: 1;
        text-shadow: 0 0 20px rgba(249,192,61,0.4);
    }}
    .streak-label {{
        color: #4a4a4a; font-family: 'Inter', sans-serif;
        font-size: 9px; letter-spacing: 2.5px; text-transform: uppercase; margin-left: 4px;
    }}
    .streak-frase {{
        color: #888; font-family: 'Inter', sans-serif;
        font-size: 12px; margin-top: 3px; font-style: italic;
    }}

    .coach-alert {{
        background: linear-gradient(135deg, rgba(249,192,61,0.12), rgba(249,192,61,0.05));
        border: 1px solid rgba(249,192,61,0.35); border-radius: 16px;
        padding: 18px 20px; margin-bottom: 16px;
        animation: fadeSlideUp 0.4s ease both, goldPulse 2.5s ease-in-out infinite;
    }}
    .coach-alert-header {{ display:flex; align-items:center; gap:8px; margin-bottom:8px; }}
    .coach-alert-label {{
        color: #F9C03D; font-family: 'Inter', sans-serif;
        font-size: 9px; font-weight: 700; letter-spacing: 3px; text-transform: uppercase;
    }}
    .coach-alert-dot {{
        width: 7px; height: 7px; border-radius: 50%; background: #F9C03D;
        box-shadow: 0 0 6px rgba(249,192,61,0.8);
        animation: goldPulse 1.2s ease-in-out infinite; flex-shrink: 0;
    }}
    .coach-alert-texto {{
        color: #ddd; font-family: 'Inter', sans-serif; font-size: 14px; line-height: 1.6;
    }}
    
    .coach-msg {{
        background: rgba(22,21,21,0.95); border-left: 3px solid #F9C03D;
        border-radius: 0 14px 14px 0; padding: 14px 18px; margin-bottom: 16px;
        animation: fadeSlideUp 0.45s ease both;
        box-shadow: inset 0 0 30px rgba(249,192,61,0.03);
    }}
    .coach-msg-label {{
        color: #F9C03D; font-family: 'Inter', sans-serif;
        font-size: 8px; font-weight: 700; letter-spacing: 3px;
        text-transform: uppercase; margin-bottom: 6px; opacity: 0.8;
    }}
    .coach-msg-texto {{
        color: #bbb; font-family: 'Inter', sans-serif; font-size: 13px; line-height: 1.6;
    }}

    .ex-card {{
        background: linear-gradient(145deg, rgba(26,25,25,0.98), rgba(20,19,19,0.98));
        border-radius: 8px; border-left: 3px solid #F9C03D;
        padding: 22px 20px 18px; margin-bottom: 14px;
        box-shadow: 0 4px 24px rgba(0,0,0,0.4), 0 0 0 1px rgba(255,255,255,0.04);
        animation: fadeSlideUp 0.35s ease both;
    }}
    .ex-label {{
        color: #F9C03D; font-family: 'Inter', sans-serif;
        font-size: 9px; font-weight: 700; letter-spacing: 3px;
        text-transform: uppercase; margin: 0 0 6px; opacity: 0.75;
    }}
    .ex-name {{
        color: #FFFFFF; font-family: 'Space Grotesk', sans-serif;
        font-weight: 900; font-size: clamp(1.3rem, 5vw, 1.7rem);
        text-transform: uppercase; margin: 0 0 10px; line-height: 1.05; letter-spacing: -0.5px;
    }}
    .ex-observacao {{
        color: #C8C8C8; font-family: 'Inter', sans-serif;
        font-size: 12px; line-height: 1.5; margin: 0 0 12px;
        padding-left: 9px; border-left: 2px solid rgba(249,192,61,0.65);
        overflow-wrap: anywhere;
    }}
    .ex-meta {{
        color: #505050; font-family: 'Inter', sans-serif;
        font-size: 11px; margin: 0; letter-spacing: 1.5px; text-transform: uppercase;
    }}
    .ex-pr {{
        color: #F9C03D; font-family: 'Inter', sans-serif;
        font-size: 11px; opacity: 0.7; margin-top: 8px;
    }}

    .workout-preview {{
        background: rgba(20,19,19,0.96);
        border: 1px solid rgba(255,255,255,0.07);
        border-radius: 8px; overflow: hidden; margin: 10px 0 14px;
        box-shadow: 0 4px 20px rgba(0,0,0,0.28);
        animation: fadeSlideUp 0.3s ease both;
    }}
    .workout-preview-header {{
        display: flex; align-items: center; justify-content: space-between; gap: 12px;
        padding: 14px 16px; border-bottom: 1px solid rgba(255,255,255,0.07);
    }}
    .workout-preview-title {{
        color: #F9C03D; font-family: 'Inter', sans-serif; font-size: 10px;
        font-weight: 800; letter-spacing: 2px; text-transform: uppercase;
    }}
    .workout-preview-count {{
        color: #777; font-family: 'Inter', sans-serif; font-size: 11px;
        white-space: nowrap;
    }}
    .workout-preview-item {{
        display: grid; grid-template-columns: 30px minmax(0, 1fr); gap: 10px;
        align-items: start; padding: 13px 16px;
        border-bottom: 1px solid rgba(255,255,255,0.055);
    }}
    .workout-preview-item:last-child {{ border-bottom: 0; }}
    .workout-preview-index {{
        display: flex; align-items: center; justify-content: center;
        width: 26px; height: 26px; border-radius: 50%;
        background: rgba(249,192,61,0.11); color: #F9C03D;
        font-family: 'Inter', sans-serif; font-size: 11px; font-weight: 800;
    }}
    .workout-preview-name {{
        color: #F4F4F4; font-family: 'Inter', sans-serif; font-size: 13px;
        font-weight: 750; line-height: 1.3; text-transform: uppercase;
        overflow-wrap: anywhere;
    }}
    .workout-preview-observation {{
        color: #9D9D9D; font-family: 'Inter', sans-serif; font-size: 11px;
        line-height: 1.4; margin-top: 4px; overflow-wrap: anywhere;
    }}
    .workout-preview-meta {{
        color: #F9C03D; font-family: 'Inter', sans-serif; font-size: 10px;
        line-height: 1.4; margin-top: 5px; text-transform: uppercase;
    }}

    .progress-bar-bg {{
        background: rgba(255,255,255,0.06); border-radius: 99px;
        height: 5px; overflow: hidden; margin: 12px 0 4px;
    }}
    .progress-bar-fill {{
        background: linear-gradient(90deg, #c98a1a, #F9C03D, #ffe085);
        border-radius: 99px; height: 5px;
        animation: barGrow 0.5s cubic-bezier(.4,0,.2,1) both;
        box-shadow: 0 0 8px rgba(249,192,61,0.5);
    }}
    .progress-label {{
        color: #3a3a3a; font-family: 'Inter', sans-serif;
        font-size: 10px; letter-spacing: 1px; text-align: right; margin: 5px 0 14px;
    }}

    .series-entry-title {{ color:#F9C03D; font-family:'Inter',sans-serif; font-size:10px; font-weight:800; letter-spacing:1.5px; margin:18px 0 8px; }}
    .series-entry-head {{ display:grid; grid-template-columns:.32fr 1fr .9fr .36fr; gap:8px; color:#777; font-family:'Inter',sans-serif; font-size:9px; font-weight:700; letter-spacing:1px; margin:0 0 4px; text-align:center; }}
    .series-number {{ min-height:40px; display:flex; align-items:center; justify-content:center; color:#F9C03D; font-family:'Space Grotesk',sans-serif; font-size:14px; font-weight:900; background:rgba(249,192,61,.09); border:1px solid rgba(249,192,61,.18); border-radius:6px; }}

    .carga-display {{ text-align: center; margin: 16px 0 12px; animation: fadeSlideUp 0.3s ease both; }}
    .carga-valor {{
        color: #FFFFFF; font-family: 'Space Grotesk', sans-serif;
        font-weight: 900; font-size: clamp(3rem, 14vw, 4.5rem);
        line-height: 1; letter-spacing: -2px;
        text-shadow: 0 0 30px rgba(255,255,255,0.08);
    }}
    .carga-unit {{
        color: #3a3a3a; font-family: 'Inter', sans-serif;
        font-size: 13px; letter-spacing: 3px; text-transform: uppercase; margin-top: 2px;
    }}

    div.stButton > button {{
        background-color: rgba(24,23,23,0.95) !important; color: #FFFFFF !important;
        border: 1px solid rgba(255,255,255,0.08) !important; border-radius: 14px !important;
        font-family: 'Inter', sans-serif !important; font-weight: 600 !important;
        font-size: 16px !important; padding: 14px 4px !important;
        min-height: 52px !important; width: 100% !important;
        transition: all 0.18s cubic-bezier(.4,0,.2,1) !important;
    }}
    div.stButton > button:hover {{
        border-color: rgba(249,192,61,0.4) !important; color: #F9C03D !important;
        background-color: rgba(249,192,61,0.06) !important;
        transform: translateY(-1px) !important;
        box-shadow: 0 4px 16px rgba(249,192,61,0.08) !important;
    }}
    div.stButton > button:active {{
        transform: scale(0.97) !important; transition: transform 0.08s ease !important;
    }}
    div.stButton > button:disabled {{
        opacity: 0.18 !important; cursor: not-allowed !important; transform: none !important;
    }}
    .btn-primary > div.stButton > button {{
        background: linear-gradient(135deg, #e8ac2a, #F9C03D, #ffd166) !important;
        background-size: 200% auto !important; color: #0A0A0A !important;
        border: none !important; font-weight: 800 !important;
        font-size: 13px !important; letter-spacing: 2px !important;
        padding: 16px 12px !important; min-height: 54px !important;
        text-transform: uppercase;
        box-shadow: 0 4px 20px rgba(249,192,61,0.25) !important;
        transition: all 0.25s ease !important;
    }}
    .btn-primary > div.stButton > button:hover {{
        animation: shimmer 1.2s linear infinite !important;
        box-shadow: 0 6px 28px rgba(249,192,61,0.4) !important;
        transform: translateY(-2px) !important; color: #0A0A0A !important;
    }}
    .btn-primary > div.stButton > button:active {{
        transform: scale(0.97) translateY(0) !important;
        box-shadow: 0 2px 10px rgba(249,192,61,0.2) !important;
    }}

    .conclusao-card {{
        background: linear-gradient(160deg, rgba(26,25,25,0.98), rgba(18,17,17,0.98));
        border-radius: 20px; padding: 36px 24px; text-align: center;
        border: 1px solid rgba(249,192,61,0.15); margin-bottom: 16px;
        box-shadow: 0 8px 40px rgba(0,0,0,0.5), 0 0 60px rgba(249,192,61,0.04);
        animation: fadeSlideUp 0.4s ease both;
    }}
    .conclusao-titulo {{
        color: #F9C03D; font-family: 'Space Grotesk', sans-serif;
        font-weight: 900; font-size: clamp(1.5rem, 6vw, 2rem);
        text-transform: uppercase; margin: 10px 0 6px; letter-spacing: -0.5px;
        text-shadow: 0 0 30px rgba(249,192,61,0.3);
    }}
    .conclusao-sub {{
        color: #444; font-family: 'Inter', sans-serif;
        font-size: 12px; letter-spacing: 1.5px; text-transform: uppercase;
    }}
    .record-badge {{
        display: inline-block; background: rgba(249,192,61,0.08);
        border: 1px solid rgba(249,192,61,0.25); border-radius: 10px;
        padding: 10px 16px; margin: 5px; color: #F9C03D;
        font-family: 'Inter', sans-serif; font-size: 12px; font-weight: 700;
        animation: fadeSlideUp 0.4s ease both;
    }}
    .record-badge span {{ color: #888; font-size: 11px; font-weight: 400; }}

    .stat-row {{ display: flex; gap: 8px; margin: 16px 0; }}
    .stat-row-4 {{ display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 8px; margin: 16px 0; }}
    .stat-box {{
        flex: 1; background: rgba(20,19,19,0.95); border-radius: 14px;
        padding: 16px 10px; text-align: center;
        border: 1px solid rgba(255,255,255,0.05);
        box-shadow: 0 2px 12px rgba(0,0,0,0.3);
        animation: fadeSlideUp 0.4s ease both;
    }}
    .stat-val {{ color: #FFF; font-family: 'Space Grotesk', sans-serif; font-weight: 700; font-size: 1.25rem; line-height: 1; }}
    .stat-val.up  {{ color: #4ade80; text-shadow: 0 0 12px rgba(74,222,128,0.3); }}
    .stat-val.down {{ color: #f87171; text-shadow: 0 0 12px rgba(248,113,113,0.3); }}
    .stat-lbl {{ color: #383838; font-family: 'Inter', sans-serif; font-size: 8px; letter-spacing: 1.5px; text-transform: uppercase; margin-top: 5px; }}

    .pr-row {{
        display: flex; justify-content: space-between; align-items: center;
        padding: 14px 18px; border-bottom: 1px solid rgba(255,255,255,0.04);
        transition: background 0.15s ease;
    }}
    .pr-row:last-child {{ border-bottom: none; }}
    .pr-row:hover {{ background: rgba(249,192,61,0.03); }}
    .pr-nome {{ color: #bbb; font-family: 'Inter', sans-serif; font-size: 13px; font-weight: 500; }}
    .pr-carga {{ color: #F9C03D; font-family: 'Space Grotesk', sans-serif; font-weight: 700; font-size: 1.05rem; }}
    .pr-data {{ color: #333; font-family: 'Inter', sans-serif; font-size: 9px; letter-spacing: 0.5px; margin-top: 2px; }}

    input, textarea {{
        background-color: #141313 !important; color: #ddd !important;
        border: 1px solid rgba(255,255,255,0.08) !important;
        border-radius: 12px !important; font-family: 'Inter', sans-serif !important;
    }}
    input:focus, textarea:focus {{
        border-color: rgba(249,192,61,0.35) !important;
        box-shadow: 0 0 0 2px rgba(249,192,61,0.08) !important;
    }}

    [data-testid="stSidebar"] {{
        background: linear-gradient(180deg, rgba(12,11,11,0.99), rgba(10,9,9,0.99)) !important;
        border-right: 1px solid rgba(255,255,255,0.05) !important;
    }}
    [data-testid="stSidebar"] .sb-section-lbl {{
        color: #777;
        font-family: 'Inter', sans-serif;
        font-size: 10px;
        font-weight: 700;
        letter-spacing: 1.4px;
        text-transform: uppercase;
        margin: 8px 0 5px;
    }}
    [data-testid="stSidebar"] div.stButton > button {{
        background-color: rgba(24,23,23,0.92) !important;
        color: #E5E5E5 !important;
        border: 1px solid rgba(255,255,255,0.08) !important;
        border-radius: 10px !important;
        font-family: 'Inter', sans-serif !important;
        font-weight: 600 !important;
        font-size: 12px !important;
        padding: 7px 10px !important;
        min-height: 36px !important;
        line-height: 1.3 !important;
        justify-content: flex-start !important;
        text-align: left !important;
        box-shadow: none !important;
    }}
    [data-testid="stSidebar"] div.stButton > button p {{
        white-space: pre-line !important;
        line-height: 1.3 !important;
        font-size: 12px !important;
        margin: 0 !important;
    }}
    [data-testid="stSidebar"] div.stButton > button:hover {{
        border-color: rgba(249,192,61,0.45) !important;
        color: #F9C03D !important;
        background-color: rgba(249,192,61,0.07) !important;
        transform: none !important;
        box-shadow: none !important;
    }}
    [data-testid="stSidebar"] button[data-testid="stBaseButton-primary"],
    [data-testid="stSidebar"] button[kind="primary"] {{
        background: rgba(249,192,61,0.14) !important;
        border: 1px solid rgba(249,192,61,0.72) !important;
        color: #F9C03D !important;
        font-weight: 700 !important;
        box-shadow: 0 2px 10px rgba(249,192,61,0.12) !important;
    }}
    [data-testid="stSidebar"] [data-testid="stHorizontalBlock"] div.stButton > button {{
        justify-content: center !important;
        text-align: center !important;
        padding: 6px 4px !important;
        font-size: 11px !important;
        min-height: 32px !important;
    }}
    [data-testid="stSidebar"] [data-testid="stHorizontalBlock"] div.stButton > button p {{
        font-size: 11px !important;
    }}

    hr {{ border-color: rgba(255,255,255,0.06) !important; margin: 20px 0 !important; }}

    ::-webkit-scrollbar {{ width: 3px; }}
    ::-webkit-scrollbar-track {{ background: transparent; }}
    ::-webkit-scrollbar-thumb {{ background: rgba(249,192,61,0.2); border-radius: 99px; }}

    @media (prefers-reduced-motion: reduce) {{
        *, *::before, *::after {{
            animation-duration: 0.001ms !important;
            animation-iteration-count: 1 !important;
            transition-duration: 0.001ms !important;
            scroll-behavior: auto !important;
        }}
    }}

    @media (max-width: 640px) {{
        .stApp {{
            background-attachment: scroll !important;
            background-size: 78vw auto !important;
        }}
        .block-container {{
            padding-left: 0.75rem !important;
            padding-right: 0.75rem !important;
            padding-top: 1rem !important;
            padding-bottom: 5rem !important;
        }}
        .main-title {{
            letter-spacing: 0 !important;
        }}
        .sub-title,
        .coach-alert-label,
        .coach-msg-label,
        .ex-label,
        .stat-lbl {{
            letter-spacing: 1.5px !important;
        }}
        .ex-card,
        .conclusao-card,
        .coach-alert,
        .streak-card {{
            border-radius: 8px !important;
            padding-left: 16px !important;
            padding-right: 16px !important;
            box-shadow: 0 3px 18px rgba(0,0,0,0.35) !important;
        }}
        .ex-name,
        .coach-alert-texto,
        .coach-msg-texto,
        .pr-nome,
        .record-badge {{
            overflow-wrap: anywhere;
            word-break: normal;
        }}
        .stat-row {{
            display: grid !important;
            grid-template-columns: repeat(3, minmax(0, 1fr));
            gap: 6px !important;
        }}
        .stat-row-4 {{
            display: grid !important;
            grid-template-columns: repeat(2, minmax(0, 1fr));
            gap: 6px !important;
        }}
        .stat-box {{
            padding: 12px 6px !important;
        }}
        .stat-val {{
            font-size: 1rem !important;
        }}
        .carga-grid {{
            display: grid;
            grid-template-columns: repeat(2, minmax(0, 1fr));
            gap: 8px;
            margin-top: 8px;
        }}
        .carga-grid [data-testid="column"] {{
            width: 100% !important;
            flex: 1 1 48% !important;
        }}
        .mobile-account-panel {{
            display: block;
            background: rgba(18,17,17,0.95);
            border: 1px solid rgba(255,255,255,0.05);
            border-radius: 14px;
            padding: 12px 14px;
            margin-bottom: 14px;
        }}
        .mobile-account-label {{
            color: #F9C03D;
            font-family: Inter, sans-serif;
            font-size: 9px;
            font-weight: 700;
            letter-spacing: 1.5px;
            text-transform: uppercase;
            margin-bottom: 3px;
        }}
        .mobile-account-email {{
            color: #777;
            font-family: Inter, sans-serif;
            font-size: 12px;
            overflow-wrap: anywhere;
        }}
    }}

    @media (min-width: 641px) {{
        .mobile-account-panel {{
            display: none;
        }}
    }}
    </style>
""", unsafe_allow_html=True)


# ==========================================================
# TELA DE LOGIN
# ==========================================================
if not st.session_state.logado:
    st.markdown("<h1 class='main-title' style='color:#F9C03D;'>TEAM<br>JV FERREIRA</h1>", unsafe_allow_html=True)
    st.markdown("<p class='sub-title'>Aesthetic & Performance Lab<br>Consultoria Online</p>", unsafe_allow_html=True)

    with st.container():
        email_input = st.text_input("E-mail do Atleta", placeholder="atleta@exemplo.com").strip().lower()
        senha_input = st.text_input("Senha", type="password", placeholder="••••••").strip()

        st.markdown('<div class="btn-primary">', unsafe_allow_html=True)
        if st.button("ACESSAR", use_container_width=True):
            login_ok = False
            try:
                try:
                    usuarios = conn.read(worksheet="usuarios")
                except Exception:
                    time.sleep(1)
                    usuarios = conn.read(worksheet="usuarios")

                usuarios['email'] = usuarios['email'].astype(str).str.strip().str.lower()
                usuarios['senha'] = usuarios['senha'].astype(str).str.strip()

                usuario_login = usuarios[
                    (usuarios['email'] == email_input) & (usuarios['senha'] == senha_input)
                ]
                if not usuario_login.empty:
                    acesso_liberado = (
                        acesso_aluno_ativo(usuario_login.iloc[0].get('acesso_ativo', True))
                        if email_input != EMAIL_COACH else True
                    )
                    if not acesso_liberado:
                        st.error("Seu acesso está desativado. Entre em contato com o seu coach.")
                    else:
                        st.session_state.logado = True
                        st.session_state.email = email_input
                        st.session_state.saindo = False
                        salvar_login_persistente(email_input)
                        time.sleep(0.8)
                        login_ok = True
                else:
                    st.error("Credenciais inválidas.")
            except Exception:
                st.error("Não foi possível validar o login agora. Confira sua conexão e tente novamente.")
            if login_ok:
                st.rerun()
        st.markdown('</div>', unsafe_allow_html=True)


# ==========================================================
# ÁREA LOGADA
# ==========================================================
else:
    salvar_login_persistente(st.session_state.email)

    # Confere o acesso em toda abertura para que uma desativação tenha efeito imediato.
    if st.session_state.email != EMAIL_COACH:
        try:
            df_acesso = ler_sem_cache("usuarios")
            if not df_acesso.empty and "email" in df_acesso.columns:
                df_acesso["email"] = df_acesso["email"].astype(str).str.strip().str.lower()
                usuario_acesso = df_acesso[df_acesso["email"] == st.session_state.email.lower()]
                if not usuario_acesso.empty and not acesso_aluno_ativo(usuario_acesso.iloc[0].get("acesso_ativo", True)):
                    limpar_login_persistente()
                    st.session_state.logado = False
                    st.session_state.email = ""
                    st.error("Seu acesso está desativado. Entre em contato com o seu coach.")
                    st.stop()
        except Exception:
            # Uma falha temporária da planilha não deve desconectar um aluno indevidamente.
            pass

    # ---- SIDEBAR ----
    st.sidebar.markdown(
        "<p style='color:#F9C03D;font-family:Space Grotesk;font-weight:900;font-size:1rem;letter-spacing:2px;text-transform:uppercase;margin-bottom:2px;'>JV Performance</p>",
        unsafe_allow_html=True
    )
    st.sidebar.markdown(
        f"<p style='color:#555;font-family:Inter;font-size:11px;margin-top:0;'>{st.session_state.email}</p>",
        unsafe_allow_html=True
    )

    # ---- PAINEL DO COACH ----
    ativar_dashboard = st.session_state.email == EMAIL_COACH
    nome_aluno_sidebar = 'Nenhum aluno selecionado'
    df_planos_treino = pd.DataFrame(columns=COLUNAS_PLANEJAMENTO)
    ciclos_por_email_coach = {}
    df_checkins_coach_cache = None
    if st.session_state.email == EMAIL_COACH:
        # Processa navegação disparada por botões (Central de Avisos / Voltar à Visão Geral)
        nav_aluno_pendente = st.session_state.pop("_coach_nav_aluno", None)
        nav_aba_pendente = st.session_state.pop("_coach_nav_aba", None)
        if nav_aba_pendente:
            st.session_state["aba_coach_aluno"] = nav_aba_pendente
        if nav_aluno_pendente is not None:
            if nav_aluno_pendente != "Nenhum aluno selecionado":
                st.session_state["coach_filtrar_carteira_sidebar"] = "Todos"
            st.session_state["coach_aluno_sidebar_select"] = nav_aluno_pendente

        if st.session_state.get("coach_ordenar_por_sidebar") not in ("Vencimento de treinos", "Nome (A-Z)"):
            st.session_state["coach_ordenar_por_sidebar"] = "Vencimento de treinos"
        if st.session_state.get("coach_filtrar_carteira_sidebar") not in ("Todos", "Treino a vencer / vencido", "Check-in pendente"):
            st.session_state["coach_filtrar_carteira_sidebar"] = "Todos"
        if "coach_aluno_sidebar_select" not in st.session_state:
            st.session_state["coach_aluno_sidebar_select"] = "Nenhum aluno selecionado"

        st.sidebar.divider()
        em_visao_geral = st.session_state.get("coach_aluno_sidebar_select", "Nenhum aluno selecionado") == "Nenhum aluno selecionado"
        if st.sidebar.button(
            "📊 Visão Geral",
            key="sb_btn_visao_geral",
            type="primary" if em_visao_geral else "secondary",
            use_container_width=True,
        ):
            st.session_state["coach_aluno_sidebar_select"] = "Nenhum aluno selecionado"
            st.rerun()

        st.sidebar.markdown("<div class='sb-section-lbl'>Ordenar por</div>", unsafe_allow_html=True)
        col_ord1, col_ord2 = st.sidebar.columns(2)
        with col_ord1:
            if st.button(
                "⏱ Vencimento",
                key="sb_ord_venc",
                type="primary" if st.session_state["coach_ordenar_por_sidebar"] == "Vencimento de treinos" else "secondary",
                use_container_width=True,
            ):
                st.session_state["coach_ordenar_por_sidebar"] = "Vencimento de treinos"
                st.rerun()
        with col_ord2:
            if st.button(
                "🔤 A–Z",
                key="sb_ord_az",
                type="primary" if st.session_state["coach_ordenar_por_sidebar"] == "Nome (A-Z)" else "secondary",
                use_container_width=True,
            ):
                st.session_state["coach_ordenar_por_sidebar"] = "Nome (A-Z)"
                st.rerun()

        st.sidebar.markdown("<div class='sb-section-lbl'>Filtrar carteira</div>", unsafe_allow_html=True)
        col_fil1, col_fil2, col_fil3 = st.sidebar.columns(3)
        with col_fil1:
            if st.button(
                "Todos",
                key="sb_fil_todos",
                type="primary" if st.session_state["coach_filtrar_carteira_sidebar"] == "Todos" else "secondary",
                use_container_width=True,
            ):
                st.session_state["coach_filtrar_carteira_sidebar"] = "Todos"
                st.rerun()
        with col_fil2:
            if st.button(
                "⚠️ Treino",
                key="sb_fil_treino",
                type="primary" if st.session_state["coach_filtrar_carteira_sidebar"] == "Treino a vencer / vencido" else "secondary",
                use_container_width=True,
            ):
                st.session_state["coach_filtrar_carteira_sidebar"] = "Treino a vencer / vencido"
                st.rerun()
        with col_fil3:
            if st.button(
                "📝 Check-in",
                key="sb_fil_checkin",
                type="primary" if st.session_state["coach_filtrar_carteira_sidebar"] == "Check-in pendente" else "secondary",
                use_container_width=True,
            ):
                st.session_state["coach_filtrar_carteira_sidebar"] = "Check-in pendente"
                st.rerun()

        apenas_ativos_coach = st.sidebar.checkbox(
            "Apenas alunos ativos",
            value=True,
            key="coach_apenas_ativos",
            help="Desmarque para exibir também ex-alunos/inativos na lista e nas tabelas."
        )
        ordenar_por_sidebar = st.session_state["coach_ordenar_por_sidebar"]
        filtrar_carteira_sidebar = st.session_state["coach_filtrar_carteira_sidebar"]

        try:
            df_alunos_sidebar = ler_sem_cache("usuarios")
            df_planos_treino = ler_aba_opcional(
                ABA_PLANEJAMENTO_TREINOS,
                COLUNAS_PLANEJAMENTO,
                ler_sem_cache,
            )
            try:
                df_registros_sidebar = ler_sem_cache("registros")
            except Exception:
                df_registros_sidebar = pd.DataFrame()

            if not df_alunos_sidebar.empty and {'email', 'nome'}.issubset(df_alunos_sidebar.columns):
                df_alunos_sidebar['email'] = df_alunos_sidebar['email'].astype(str).str.strip().str.lower()
                df_alunos_sidebar = df_alunos_sidebar[
                    df_alunos_sidebar['email'] != EMAIL_COACH.lower()
                ].copy()
                if apenas_ativos_coach:
                    df_alunos_sidebar = df_alunos_sidebar[
                        df_alunos_sidebar.apply(lambda a: acesso_aluno_ativo(a.get('acesso_ativo', True)), axis=1)
                    ].copy()

                df_alunos_sidebar['_nome_base'] = df_alunos_sidebar['nome'].fillna('').astype(str).str.strip()
                nomes_validos_carteira = set(df_alunos_sidebar['_nome_base'].tolist())
                if (
                    st.session_state.get("coach_aluno_sidebar_select") != "Nenhum aluno selecionado"
                    and st.session_state.get("coach_aluno_sidebar_select") not in nomes_validos_carteira
                ):
                    st.session_state["coach_aluno_sidebar_select"] = "Nenhum aluno selecionado"

                ciclos_por_email_coach = status_ciclos_todos_alunos(
                    df_alunos_sidebar,
                    df_planos_treino,
                    df_registros_sidebar,
                )

                df_lista_sidebar = df_alunos_sidebar.copy()
                if filtrar_carteira_sidebar == "Treino a vencer / vencido":
                    df_lista_sidebar = df_lista_sidebar[
                        df_lista_sidebar['email'].apply(
                            lambda em: bool((ciclos_por_email_coach.get(em) or {}).get('alertar_coach', False))
                        )
                    ].copy()
                elif filtrar_carteira_sidebar == "Check-in pendente":
                    df_checkins_coach_cache = carregar_checkins_seguro()
                    df_lista_sidebar = df_lista_sidebar[
                        df_lista_sidebar['email'].apply(
                            lambda em: bool(status_checkin_semanal(em, df_checkins_coach_cache).get('pendente_aviso', False))
                        )
                    ].copy()

                busca_sb = ""
                if len(df_alunos_sidebar) > 5:
                    busca_sb = st.sidebar.text_input(
                        "Buscar aluno",
                        placeholder="🔍 Buscar aluno...",
                        key="coach_busca_sidebar",
                        label_visibility="collapsed",
                    ).strip().lower()
                if busca_sb:
                    df_lista_sidebar = df_lista_sidebar[
                        df_lista_sidebar['_nome_base'].str.lower().str.contains(busca_sb, regex=False)
                    ].copy()

                linhas_sidebar = [row for _, row in df_lista_sidebar.iterrows()]
                if ordenar_por_sidebar == "Vencimento de treinos":
                    linhas_sidebar.sort(
                        key=lambda r: chave_ordenacao_ciclo(
                            ciclos_por_email_coach.get(r['email']),
                            r['_nome_base'],
                        )
                    )
                else:
                    linhas_sidebar.sort(key=lambda r: r['_nome_base'].lower())

                if df_alunos_sidebar.empty:
                    st.sidebar.info("Nenhum aluno cadastrado.")
                else:
                    itens_unicos_sb = []
                    nomes_vistos_sb = set()
                    for aluno_sb in linhas_sidebar:
                        nome_base_sb = aluno_sb['_nome_base']
                        if not nome_base_sb or nome_base_sb in nomes_vistos_sb:
                            continue
                        nomes_vistos_sb.add(nome_base_sb)
                        itens_unicos_sb.append(aluno_sb)

                    st.sidebar.markdown(
                        f"<div class='sb-section-lbl'>Alunos ({len(itens_unicos_sb)})</div>",
                        unsafe_allow_html=True,
                    )
                    if not itens_unicos_sb:
                        st.sidebar.caption("Nenhum aluno encontrado neste filtro.")
                    else:
                        selecionado_atual = st.session_state.get("coach_aluno_sidebar_select", "Nenhum aluno selecionado")
                        for idx_sb, aluno_sb in enumerate(itens_unicos_sb):
                            nome_base_sb = aluno_sb['_nome_base']
                            email_sb = aluno_sb['email']
                            if not acesso_aluno_ativo(aluno_sb.get('acesso_ativo', True)):
                                label_card = f"🔴 {nome_base_sb}\nINATIVO"
                            else:
                                info_c_sb = ciclos_por_email_coach.get(email_sb) or {}
                                badge_sb = info_c_sb.get('badge_curto', '⚪')
                                resumo_sb = info_c_sb.get('resumo_sidebar', 'Sem ciclo')
                                label_card = f"{badge_sb} {nome_base_sb}\n{resumo_sb}"
                            eh_selecionado = (selecionado_atual == nome_base_sb)
                            if st.sidebar.button(
                                label_card,
                                key=f"sb_aluno_{idx_sb}_{email_sb}",
                                type="primary" if eh_selecionado else "secondary",
                                use_container_width=True,
                            ):
                                st.session_state["coach_aluno_sidebar_select"] = nome_base_sb
                                st.rerun()

                nome_aluno_sidebar = st.session_state.get("coach_aluno_sidebar_select", "Nenhum aluno selecionado")
            else:
                st.sidebar.info("Nenhum aluno cadastrado.")
        except Exception:
            st.sidebar.warning("Não foi possível carregar os alunos agora.")

        st.sidebar.divider()
        with st.sidebar.expander("➕ Adicionar novo aluno", expanded=False):
            with st.form("form_novo_aluno_sidebar", clear_on_submit=True):
                novo_aluno_nome = st.text_input("Nome completo")
                novo_aluno_email = st.text_input("E-mail").strip().lower()
                nova_senha_inicial = st.text_input("Senha inicial", type="password")
                col_valor, col_vencimento = st.columns(2)
                with col_valor:
                    novo_aluno_valor = st.number_input(
                        "Mensalidade (R$)", min_value=0.0, value=0.0, step=10.0
                    )
                with col_vencimento:
                    novo_aluno_vencimento = st.number_input(
                        "Dia do vencimento", min_value=1, max_value=31, value=10, step=1
                    )
                nova_chave_pix = st.text_input("Chave PIX (opcional)")
                novo_aluno_whatsapp = st.text_input("WhatsApp com DDD (opcional)", placeholder="Ex.: 11999998888")
                cadastrar_aluno = st.form_submit_button("Cadastrar aluno", use_container_width=True)

            if cadastrar_aluno:
                if not novo_aluno_nome.strip() or not novo_aluno_email or not nova_senha_inicial.strip():
                    st.warning("Informe nome, e-mail e senha inicial.")
                elif "@" not in novo_aluno_email:
                    st.warning("Informe um e-mail válido.")
                else:
                    try:
                        df_novos_alunos = ler_sem_cache("usuarios").copy()
                        if "email" not in df_novos_alunos.columns:
                            df_novos_alunos["email"] = ""
                        emails_existentes = df_novos_alunos["email"].astype(str).str.strip().str.lower()
                        if (emails_existentes == novo_aluno_email).any():
                            st.warning("Já existe um aluno cadastrado com este e-mail.")
                        else:
                            for coluna in [
                                "nome", "email", "senha", "valor", "vencimento",
                                "chave_pix", "whatsapp", "acesso_ativo", "treinos_semanais"
                            ]:
                                if coluna not in df_novos_alunos.columns:
                                    df_novos_alunos[coluna] = ""
                            novo_registro = {coluna: "" for coluna in df_novos_alunos.columns}
                            novo_registro.update({
                                "nome": novo_aluno_nome.strip(),
                                "email": novo_aluno_email,
                                "senha": nova_senha_inicial.strip(),
                                "valor": float(novo_aluno_valor),
                                "vencimento": int(novo_aluno_vencimento),
                                "chave_pix": normalizar_chave_pix(nova_chave_pix),
                                "whatsapp": normalizar_whatsapp(novo_aluno_whatsapp),
                                "acesso_ativo": "ativo",
                                "treinos_semanais": 0,
                            })
                            df_novos_alunos = pd.concat(
                                [df_novos_alunos, pd.DataFrame([novo_registro])],
                                ignore_index=True
                            )
                            conn.update(worksheet="usuarios", data=df_novos_alunos)
                            ler_planilha.clear()
                            st.success(f"{novo_aluno_nome.strip()} foi cadastrado com acesso ativo.")
                            st.rerun()
                    except Exception as e:
                        if erro_quota_google(e):
                            st.warning("O Google Sheets está temporariamente ocupado. Aguarde um minuto e tente novamente.")
                        else:
                            st.error(f"Não foi possível cadastrar o aluno: {e}")

    st.sidebar.divider()
    if st.sidebar.button("↩ Sair", key="btn_sair_sidebar_rodape", use_container_width=True):
        limpar_login_persistente()
        # Reseta estado para defaults
        for k, v in defaults.items():
            st.session_state[k] = v
        # 3. saindo=True DEPOIS do reset (impede cookie de relogar)
        st.session_state.saindo = True
        time.sleep(0.3)
        st.rerun()

    # ==========================================================
    # DASHBOARD DO COACH
    # ==========================================================
    if ativar_dashboard:
        st.markdown("<h2 style='font-family:Space Grotesk;color:#F9C03D;margin-bottom:4px;'>PAINEL DO COACH</h2><p style='color:#777;font-family:Inter;font-size:12px;margin-top:0;'>Acompanhamento de treinos, check-ins e pagamentos</p>", unsafe_allow_html=True)
        confirmacao_cadastro = st.session_state.pop('cadastro_aluno_salvo', None)
        if confirmacao_cadastro:
            st.success(confirmacao_cadastro)
            st.toast('Cadastro atualizado!', icon='✅')

        try:
            df_usuarios = ler_sem_cache("usuarios")
            df_coach = ler_sem_cache("registros")
        except Exception as e:
            if erro_quota_google(e):
                st.warning(
                    "O Google Sheets está processando muitas consultas neste momento. "
                    "Aguarde cerca de 60 segundos antes de atualizar o painel."
                )
            else:
                st.error(
                    "Não foi possível carregar as métricas agora. A conexão com a planilha será "
                    "tentada novamente ao atualizar a página."
                )
            st.stop()

        if not df_usuarios.empty:
            df_usuarios['email'] = df_usuarios['email'].astype(str).str.strip().str.lower()
            df_alunos_coach = df_usuarios[df_usuarios['email'] != EMAIL_COACH.lower()].copy()

            # Sem aluno selecionado, o coach vê o panorama de toda a carteira.
            if nome_aluno_sidebar == 'Nenhum aluno selecionado':
                # ---- CONTROLE GERAL DE TREINOS ----
                df_alunos_overview = df_alunos_coach.copy()
                if st.session_state.get("coach_apenas_ativos", True):
                    df_alunos_overview = df_alunos_overview[
                        df_alunos_overview.apply(lambda a: acesso_aluno_ativo(a.get('acesso_ativo', True)), axis=1)
                    ].copy()
                hoje = agora_brasilia().date()
                df_checkins_resumo = (
                    df_checkins_coach_cache
                    if df_checkins_coach_cache is not None
                    else carregar_checkins_seguro()
                )
                df_pag_resumo = carregar_pagamentos_seguro()
                ciclos_overview = (
                    ciclos_por_email_coach
                    if ciclos_por_email_coach
                    else status_ciclos_todos_alunos(
                        df_alunos_overview,
                        df_planos_treino,
                        df_coach,
                        referencia=hoje,
                    )
                )
                registros_validos = pd.DataFrame()
                if not df_coach.empty and 'email_aluno' in df_coach.columns and 'data' in df_coach.columns:
                    registros_validos = df_coach.copy()
                    registros_validos['email_aluno'] = registros_validos['email_aluno'].astype(str).str.strip().str.lower()
                    registros_validos['data_dt'] = parse_data_br(registros_validos['data'])
                    registros_validos = registros_validos.dropna(subset=['data_dt'])
                    registros_validos['data_dia'] = registros_validos['data_dt'].dt.date

                linhas_controle = []
                checkins_por_email = {}
                alertas_checkin_por_email = {}
                pagamentos_por_email = {}
                for _, aluno in df_alunos_overview.iterrows():
                    email_aluno = str(aluno.get('email', '')).strip().lower()
                    nome_aluno = str(aluno.get('nome', email_aluno)).strip() or email_aluno
                    hist_aluno = registros_validos[registros_validos['email_aluno'] == email_aluno] if not registros_validos.empty else pd.DataFrame()
                    ultima_data = hist_aluno['data_dia'].max() if not hist_aluno.empty else None
                    dias_sem = (hoje - ultima_data).days if ultima_data else None
                    treinou_hoje = ultima_data == hoje if ultima_data else False
                    try:
                        meta_semanal = int(float(aluno.get('treinos_semanais', 0) or 0))
                    except Exception:
                        meta_semanal = 0
                    inicio_semana = hoje - timedelta(days=hoje.weekday())
                    treinos_semana = (
                        hist_aluno[hist_aluno['data_dia'] >= inicio_semana]['data_dia'].nunique()
                        if not hist_aluno.empty else 0
                    )
                    if meta_semanal > 0:
                        if treinos_semana >= meta_semanal:
                            frequencia_semana = f'🟢 {treinos_semana}/{meta_semanal}'
                        elif hoje.weekday() >= 4:
                            frequencia_semana = f'🔴 {treinos_semana}/{meta_semanal}'
                        else:
                            frequencia_semana = f'🟡 {treinos_semana}/{meta_semanal}'
                    else:
                        frequencia_semana = '-'
                    if treinou_hoje:
                        situacao = '🟢 Treinou hoje'
                        ordem_situacao = 1
                    elif dias_sem is None:
                        situacao = '🔴 Sem registro'
                        ordem_situacao = 3
                    elif dias_sem <= 3:
                        unidade = 'dia' if dias_sem == 1 else 'dias'
                        situacao = f'🟡 {dias_sem} {unidade} sem treinar'
                        ordem_situacao = 2
                    else:
                        situacao = f'🔴 {dias_sem} dias sem treinar'
                        ordem_situacao = 3
                    info_ci = status_checkin_semanal(email_aluno, df_checkins_resumo, hoje)
                    info_alerta = alerta_checkin_aluno(email_aluno, df_checkins_resumo)
                    try:
                        info_pag_ov = status_pagamento_aluno(aluno, df_pag_resumo)
                    except Exception:
                        info_pag_ov = {}
                    info_ciclo_ov = ciclos_overview.get(email_aluno) or {}
                    checkins_por_email[email_aluno] = info_ci
                    alertas_checkin_por_email[email_aluno] = info_alerta
                    pagamentos_por_email[email_aluno] = info_pag_ov
                    linhas_controle.append({
                        'Aluno': nome_aluno,
                        'Último treino': ultima_data.strftime('%d/%m/%Y') if ultima_data else '-',
                        'Situação': situacao,
                        'Ciclo / Vencimento': info_ciclo_ov.get('resumo_tabela', '⚪ Sem ciclo'),
                        'Meta semanal': frequencia_semana,
                        'Check-in': info_ci['rotulo_coach'],
                        'Atenção': info_alerta['rotulo'],
                        '_alerta_nivel': info_alerta['nivel'],
                        '_alerta_detalhe': info_alerta['detalhe'],
                        '_dias_ordem': dias_sem if dias_sem is not None else 9999,
                        '_ordem': ordem_situacao
                    })

                if not df_alunos_overview.empty:
                    notificacoes_coach = montar_notificacoes_coach(
                        df_alunos_overview,
                        ciclos_overview,
                        checkins_por_email,
                        pagamentos_por_email,
                        alertas_checkin_por_email=alertas_checkin_por_email,
                    )
                else:
                    notificacoes_coach = {
                        "treinos_vencidos": [],
                        "treinos_a_vencer": [],
                        "checkins_pendentes": [],
                        "pagamentos_pendentes": [],
                        "alertas_checkin": [],
                        "total_pendencias": 0,
                    }

                linhas_pag_resumo = []
                total_previsto = 0.0
                total_recebido = 0.0
                total_aberto = 0.0
                alertas_pag_coach = []
                erro_pag_overview = None
                try:
                    for _, aluno_pag in df_alunos_overview.iterrows():
                        email_pag_row = str(aluno_pag.get('email', '')).strip().lower()
                        info_pag = pagamentos_por_email.get(email_pag_row) or status_pagamento_aluno(aluno_pag, df_pag_resumo)
                        nome_pag = str(aluno_pag.get('nome', info_pag['email'])).strip() or info_pag['email']
                        vencimento_pag = info_pag['vencimento']
                        dias_pag = info_pag['dias']
                        valor_num = pd.to_numeric(_valor_linha(aluno_pag, ['valor', 'mensalidade'], 0), errors='coerce')
                        valor_aluno = float(valor_num) if pd.notna(valor_num) and float(valor_num) > 0 else 0.0

                        total_previsto += valor_aluno
                        if info_pag['pago']:
                            total_recebido += valor_aluno
                            status_pag = f"🟢 {info_pag['status']}"
                            ordem_pag = 3
                        else:
                            total_aberto += valor_aluno
                            if dias_pag is None:
                                status_pag = '⚪ Sem vencimento cadastrado'
                                ordem_pag = 4
                            elif dias_pag < 0:
                                status_pag = f"🔴 {info_pag['status']}"
                                ordem_pag = 1
                                val_txt = f" (R$ {_formatar_numero_br(valor_aluno, 2)})" if valor_aluno > 0 else ""
                                alertas_pag_coach.append(f"🔴 **{nome_pag}**: {info_pag['status']}{val_txt}")
                            elif dias_pag <= 5:
                                status_pag = f"🟡 {info_pag['status']}"
                                ordem_pag = 2
                                if dias_pag <= 3:
                                    val_txt = f" (R$ {_formatar_numero_br(valor_aluno, 2)})" if valor_aluno > 0 else ""
                                    alertas_pag_coach.append(f"🟡 **{nome_pag}**: {info_pag['status']}{val_txt}")
                            else:
                                status_pag = f"⚪ {info_pag['status']}"
                                ordem_pag = 3
                        linhas_pag_resumo.append({
                            'Aluno': nome_pag,
                            'Mensalidade': f"R$ {_formatar_numero_br(valor_aluno, 2)}" if valor_aluno > 0 else '-',
                            'Vencimento cadastrado': vencimento_pag.strftime('%d/%m/%Y') if vencimento_pag else '-',
                            'Status': status_pag,
                            '_ordem': ordem_pag,
                            '_dias': dias_pag if dias_pag is not None else 9999,
                        })
                except Exception as e:
                    erro_pag_overview = e

                # Cards KPI compactos no topo da Visão Geral
                qtd_ativos_ov = len(df_alunos_overview)
                qtd_treinos_att = len(notificacoes_coach.get("treinos_vencidos") or []) + len(notificacoes_coach.get("treinos_a_vencer") or [])
                qtd_ci_pend = len(notificacoes_coach.get("checkins_pendentes") or [])
                cor_treinos_kpi = "#FF5252" if len(notificacoes_coach.get("treinos_vencidos") or []) > 0 else ("#F9C03D" if qtd_treinos_att > 0 else "#4ade80")
                st.markdown(f"""
                    <div class='stat-row-4'>
                        <div class='stat-box'>
                            <div class='stat-val'>{qtd_ativos_ov}</div>
                            <div class='stat-lbl'>Alunos</div>
                        </div>
                        <div class='stat-box'>
                            <div class='stat-val' style='color:{cor_treinos_kpi};'>{qtd_treinos_att}</div>
                            <div class='stat-lbl'>Treinos p/ Atualizar</div>
                        </div>
                        <div class='stat-box'>
                            <div class='stat-val'>{qtd_ci_pend}</div>
                            <div class='stat-lbl'>Check-ins Pendentes</div>
                        </div>
                        <div class='stat-box'>
                            <div class='stat-val' style='color:#F9C03D;'>R$ {_formatar_numero_br(total_recebido, 0)}</div>
                            <div class='stat-lbl'>Recebido no Mês</div>
                        </div>
                    </div>
                """, unsafe_allow_html=True)

                def _abrir_aluno_da_central(nome_alvo: str, aba_alvo: str):
                    st.session_state["_coach_nav_aluno"] = str(nome_alvo).strip()
                    st.session_state["_coach_nav_aba"] = aba_alvo
                    st.rerun()

                if not df_alunos_overview.empty:
                    render_central_avisos_coach(notificacoes_coach, on_abrir_aluno=_abrir_aluno_da_central)

                # 2 abas limpas na Visão Geral (controladas por estado)
                if st.session_state.get("aba_coach_overview") not in ("frequencia", "pagamentos"):
                    st.session_state.aba_coach_overview = "frequencia"

                col_ov1, col_ov2 = st.columns(2)
                with col_ov1:
                    ativa_ov_freq = st.session_state.aba_coach_overview == "frequencia"
                    st.markdown(f'<div class="{"btn-primary" if ativa_ov_freq else ""}">', unsafe_allow_html=True)
                    if st.button("📌 Frequência & Ciclos", key="coach_ov_tab_freq", use_container_width=True):
                        st.session_state.aba_coach_overview = "frequencia"
                        st.rerun()
                    st.markdown('</div>', unsafe_allow_html=True)
                with col_ov2:
                    ativa_ov_pag = st.session_state.aba_coach_overview == "pagamentos"
                    st.markdown(f'<div class="{"btn-primary" if ativa_ov_pag else ""}">', unsafe_allow_html=True)
                    if st.button("💳 Pagamentos", key="coach_ov_tab_pag", use_container_width=True):
                        st.session_state.aba_coach_overview = "pagamentos"
                        st.rerun()
                    st.markdown('</div>', unsafe_allow_html=True)

                if st.session_state.aba_coach_overview == "frequencia":
                    df_controle = pd.DataFrame(linhas_controle)
                    if df_controle.empty:
                        st.info('Nenhum aluno cadastrado.')
                    else:
                        st.dataframe(
                            df_controle.sort_values(['_ordem', '_dias_ordem'], ascending=[True, True]).drop(
                                columns=['_ordem', '_dias_ordem', '_alerta_nivel', '_alerta_detalhe']
                            ),
                            hide_index=True,
                            use_container_width=True
                        )
                else:
                    if erro_pag_overview is not None:
                        st.error(f'Erro ao carregar pagamentos: {erro_pag_overview}')
                    else:
                        col_fin1, col_fin2, col_fin3 = st.columns(3)
                        with col_fin1:
                            st.metric("Previsto no mês", f"R$ {_formatar_numero_br(total_previsto, 2)}")
                        with col_fin2:
                            st.metric("Recebido", f"R$ {_formatar_numero_br(total_recebido, 2)}")
                        with col_fin3:
                            st.metric("Em aberto", f"R$ {_formatar_numero_br(total_aberto, 2)}")

                        df_pag_resumo_tabela = pd.DataFrame(linhas_pag_resumo)
                        if df_pag_resumo_tabela.empty:
                            st.info('Nenhum aluno para acompanhar pagamentos.')
                        else:
                            st.dataframe(
                                df_pag_resumo_tabela.sort_values(['_ordem', '_dias', 'Aluno']).drop(columns=['_ordem', '_dias']),
                                hide_index=True,
                                use_container_width=True
                            )

                st.caption('Selecione um aluno na barra lateral ou clique em "👤 Abrir" em um aviso acima para abrir a ficha completa.')
                st.stop()

            if df_alunos_coach.empty:
                st.info("Nenhum aluno cadastrado para acompanhamento.")
                st.stop()

            if st.button("← Voltar à Visão Geral", key="btn_voltar_visao_geral"):
                st.session_state["_coach_nav_aluno"] = "Nenhum aluno selecionado"
                st.rerun()

            df_alunos_select = df_alunos_coach.sort_values('nome', key=lambda s: s.astype(str).str.lower()).copy()
            aluno_selecionado = df_alunos_select[
                df_alunos_select['nome'].fillna('').astype(str).str.strip() == str(nome_aluno_sidebar).strip()
            ]
            if aluno_selecionado.empty:
                st.warning('O aluno selecionado não foi encontrado. Escolha novamente na barra lateral.')
                st.stop()
            nome_sel = str(nome_aluno_sidebar)
            email_vinculado = aluno_selecionado['email'].iloc[0]
            linha_cad = aluno_selecionado.iloc[0]
            acesso_atual = acesso_aluno_ativo(linha_cad.get('acesso_ativo', True))
            valor_cad_num = pd.to_numeric(linha_cad.get('valor', 0), errors='coerce')
            valor_cad_atual = float(valor_cad_num) if pd.notna(valor_cad_num) else 0.0
            venc_cad_num = pd.to_numeric(linha_cad.get('vencimento', 10), errors='coerce')
            venc_cad_atual = max(1, min(31, int(venc_cad_num))) if pd.notna(venc_cad_num) else 10
            pix_cad_atual = normalizar_chave_pix(linha_cad.get('chave_pix', ''))
            wpp_cad_atual = normalizar_whatsapp(linha_cad.get('whatsapp', ''))

            # Filtro em memória dos treinos do aluno (reaproveitado em Resumo, Treino e Relatório)
            if not df_coach.empty and 'email_aluno' in df_coach.columns:
                df_coach['email_aluno'] = df_coach['email_aluno'].astype(str).str.strip().str.lower()
                df_aluno = df_coach[df_coach['email_aluno'] == email_vinculado].copy()
            else:
                df_aluno = pd.DataFrame()

            if not df_aluno.empty and 'data' in df_aluno.columns:
                df_aluno['data'] = parse_data_br(df_aluno['data'])
                df_aluno = df_aluno.dropna(subset=['data'])
                if not df_aluno.empty:
                    df_aluno['data_dia'] = df_aluno['data'].dt.date
                    df_aluno['data_display'] = df_aluno['data'].dt.strftime('%d/%m/%Y')

            if df_aluno.empty:
                meses_disponiveis = [pd.Period(agora_brasilia().date(), freq='M')]
            else:
                meses_disponiveis = sorted(df_aluno['data'].dt.to_period('M').unique(), reverse=True)

            # Cabeçalho compacto acima das abas: Nome + Status rápido + WhatsApp direto
            badge_acesso = "🟢 Ativo" if acesso_atual else "🔴 Acesso inativo"
            try:
                info_pag_cab = status_pagamento_aluno(linha_cad, carregar_pagamentos_seguro())
                if info_pag_cab['pago']:
                    badge_pag = f"🟢 {info_pag_cab['status']}"
                elif info_pag_cab['dias'] is None:
                    badge_pag = "⚪ Sem vencimento"
                elif info_pag_cab['dias'] < 0:
                    badge_pag = f"🔴 {info_pag_cab['status']}"
                elif info_pag_cab['dias'] <= 5:
                    badge_pag = f"🟡 {info_pag_cab['status']}"
                else:
                    badge_pag = f"⚪ {info_pag_cab['status']}"
            except Exception:
                badge_pag = ""

            info_ciclo_cab = ciclos_por_email_coach.get(email_vinculado)
            if info_ciclo_cab is None:
                plano_sel_cab = obter_plano_aluno(df_planos_treino, email_vinculado)
                sessoes_sel_cab = (
                    contar_sessoes_no_ciclo(df_aluno, email_vinculado, plano_sel_cab.get('data_inicio'))
                    if plano_sel_cab else 0
                )
                info_ciclo_cab = avaliar_status_ciclo(plano_sel_cab, sessoes_sel_cab)

            if info_ciclo_cab.get('tem_plano'):
                prog_cab = info_ciclo_cab.get('progresso_txt', '')
                prog_sufixo = f" ({prog_cab})" if prog_cab and not prog_cab.endswith('/0') else ""
                badge_ciclo = f" · {info_ciclo_cab['rotulo']}{prog_sufixo}"
            else:
                badge_ciclo = ""

            badge_ultimo = (
                f" · Último treino: {df_aluno['data_dia'].max().strftime('%d/%m/%Y')}"
                if not df_aluno.empty and 'data_dia' in df_aluno.columns
                else ""
            )
            subtitulo_status = (
                f"{badge_acesso}"
                + (f" · {badge_pag}" if badge_pag else "")
                + badge_ciclo
                + badge_ultimo
            )

            col_cab_info, col_cab_wpp = st.columns([3, 1.2])
            with col_cab_info:
                st.markdown(f"### 👤 {html.escape(nome_sel)}")
                st.caption(subtitulo_status)
            with col_cab_wpp:
                if wpp_cad_atual:
                    primeiro_nome_cab = nome_sel.split()[0] if nome_sel.split() else "atleta"
                    link_wpp_direto = formatar_link_whatsapp(
                        wpp_cad_atual, f"Olá {primeiro_nome_cab}, tudo bem?"
                    )
                    if link_wpp_direto:
                        st.markdown("<div style='height:12px'></div>", unsafe_allow_html=True)
                        st.link_button("💬 WhatsApp", link_wpp_direto, use_container_width=True)

            # Navegação em 5 abas controladas por estado (preservada ao salvar e ao trocar de aluno)
            abas_coach_def = [
                ("resumo", "📊 Resumo"),
                ("treino", "🏋️ Treino"),
                ("dieta", "🥗 Dieta"),
                ("checkins", "📝 Check-ins"),
                ("cadastro", "💳 Cadastro"),
            ]
            chaves_validas_coach = [c for c, _ in abas_coach_def]
            if st.session_state.get("aba_coach_aluno") not in chaves_validas_coach:
                st.session_state.aba_coach_aluno = "resumo"

            cols_aba_coach = st.columns(len(abas_coach_def))
            for col_btn, (chave_aba, rotulo_aba) in zip(cols_aba_coach, abas_coach_def):
                with col_btn:
                    ativa = st.session_state.aba_coach_aluno == chave_aba
                    st.markdown(f'<div class="{"btn-primary" if ativa else ""}">', unsafe_allow_html=True)
                    if st.button(rotulo_aba, key=f"coach_tab_{chave_aba}", use_container_width=True):
                        st.session_state.aba_coach_aluno = chave_aba
                        st.rerun()
                    st.markdown('</div>', unsafe_allow_html=True)

            st.markdown("---")
            aba_coach_atual = st.session_state.aba_coach_aluno

            # ==========================================================
            # ABA COACH 1: RESUMO (Recado, Meta, Calendário e Sessões)
            # ==========================================================
            if aba_coach_atual == "resumo":
                with st.expander("📣 Recado no app e atalhos de WhatsApp", expanded=False):
                    confirmacao_recado = st.session_state.pop('recado_coach_salvo', None)
                    if confirmacao_recado:
                        st.success(confirmacao_recado)
                        st.toast('Recado atualizado!', icon='✅')
                    msg_atual_raw = linha_cad.get('mensagem_coach', '')
                    msg_atual = '' if pd.isna(msg_atual_raw) or str(msg_atual_raw).strip().lower() in ('nan', 'none') else str(msg_atual_raw).strip()
                    novo_recado = st.text_area(
                        "Mensagem que aparece em destaque quando o aluno abre o app",
                        value=msg_atual,
                        placeholder="Ex.: Parabéns pela evolução essa semana! Subi a carga do supino no Treino A.",
                        key=f"recado_coach_input_{email_vinculado}"
                    )
                    col_env_rec, col_limp_rec = st.columns(2)
                    with col_env_rec:
                        enviar_recado = st.button(
                            "📣 Enviar recado no app",
                            key=f"btn_enviar_recado_{email_vinculado}",
                            type="primary",
                            use_container_width=True
                        )
                    with col_limp_rec:
                        limpar_recado = st.button(
                            "Limpar recado",
                            key=f"btn_limpar_recado_{email_vinculado}",
                            disabled=not bool(msg_atual),
                            use_container_width=True
                        )

                    if enviar_recado or limpar_recado:
                        texto_salvar_msg = "" if limpar_recado else novo_recado.strip()
                        try:
                            df_usuarios_msg = df_usuarios.copy()
                            if 'mensagem_coach' not in df_usuarios_msg.columns:
                                df_usuarios_msg['mensagem_coach'] = ''
                            df_usuarios_msg['mensagem_coach'] = df_usuarios_msg['mensagem_coach'].astype('object')
                            mask_msg = df_usuarios_msg['email'].astype(str).str.strip().str.lower() == email_vinculado
                            if mask_msg.any():
                                df_usuarios_msg.loc[mask_msg, 'mensagem_coach'] = texto_salvar_msg
                                conn.update(worksheet='usuarios', data=df_usuarios_msg)
                                ler_planilha.clear()
                                st.session_state.recado_coach_salvo = (
                                    "Recado removido." if limpar_recado else f"Recado enviado para {nome_sel}."
                                )
                                st.rerun()
                        except Exception as e:
                            if erro_quota_google(e):
                                st.warning("Limite temporário do Google Sheets. Aguarde um minuto e tente novamente.")
                            else:
                                st.error(f"Não foi possível atualizar o recado: {e}")

                    if wpp_cad_atual:
                        primeiro_nome_wpp = nome_sel.split()[0] if nome_sel.split() else "atleta"
                        pix_msg = f" Chave PIX: {pix_cad_atual}." if pix_cad_atual else ""
                        val_msg = f" no valor de R$ {_formatar_numero_br(valor_cad_atual, 2)}" if valor_cad_atual > 0 else ""
                        msg_cobranca = (
                            f"Olá {primeiro_nome_wpp}, tudo bem? Passando para lembrar da mensalidade da consultoria"
                            f"{val_msg} (vencimento dia {venc_cad_atual}).{pix_msg}"
                        )
                        msg_checkin = (
                            f"Fala {primeiro_nome_wpp}! Tudo certo? Não esquece de responder o check-in da semana no app "
                            "para eu analisar sua evolução e ajustar os treinos 💪"
                        )
                        link_cobranca = formatar_link_whatsapp(wpp_cad_atual, msg_cobranca)
                        link_checkin = formatar_link_whatsapp(wpp_cad_atual, msg_checkin)
                        if link_cobranca or link_checkin:
                            st.divider()
                            col_w1, col_w2 = st.columns(2)
                            with col_w1:
                                if link_cobranca:
                                    st.link_button("💬 Cobrar mensalidade", link_cobranca, use_container_width=True)
                            with col_w2:
                                if link_checkin:
                                    st.link_button("📝 Lembrar check-in", link_checkin, use_container_width=True)
                    else:
                        st.caption("Cadastre o WhatsApp do aluno na aba Cadastro para liberar os atalhos de cobrança e check-in.")

                st.markdown("#### Meta de frequência")
                confirmacao_meta = st.session_state.pop('meta_semanal_confirmada', None)
                if confirmacao_meta:
                    st.success(confirmacao_meta)
                    st.toast('Meta semanal salva!', icon='✅')
                linha_meta = df_alunos_select[df_alunos_select['email'] == email_vinculado].iloc[0]
                try:
                    meta_atual = int(float(linha_meta.get('treinos_semanais', 0) or 0))
                except Exception:
                    meta_atual = 0
                col_meta, col_salvar_meta = st.columns([2, 1])
                with col_meta:
                    nova_meta = st.number_input(
                        "Treinos esperados por semana",
                        min_value=0,
                        max_value=7,
                        value=meta_atual,
                        step=1,
                        key=f"meta_semanal_{email_vinculado}"
                    )
                with col_salvar_meta:
                    st.markdown("<div style='height:28px'></div>", unsafe_allow_html=True)
                    if st.button("Salvar meta", key=f"salvar_meta_{email_vinculado}", use_container_width=True):
                        try:
                            df_usuarios_meta = df_usuarios.copy()
                            if 'treinos_semanais' not in df_usuarios_meta.columns:
                                df_usuarios_meta['treinos_semanais'] = 0
                            mask_meta = (
                                df_usuarios_meta['email'].astype(str).str.strip().str.lower() == email_vinculado
                            )
                            if not mask_meta.any():
                                st.error("Aluno não encontrado para salvar a meta.")
                            else:
                                df_usuarios_meta.loc[mask_meta, 'treinos_semanais'] = int(nova_meta)
                                conn.update(worksheet='usuarios', data=df_usuarios_meta)
                                st.session_state.meta_semanal_confirmada = (
                                    f'Meta semanal de {int(nova_meta)} treino(s) salva para {nome_sel}.'
                                )
                                ler_planilha.clear()
                                st.rerun()
                        except Exception as e:
                            if erro_quota_google(e):
                                st.warning("Limite temporário do Google Sheets. Aguarde um minuto e tente novamente.")
                            else:
                                st.error(f"Não foi possível salvar a meta: {e}")

                st.markdown("### 📅 Calendário de Treinos")
                if df_aluno.empty:
                    st.info(f"{nome_sel} ainda não possui treinos com data válida.")
                else:
                    mes_opcoes = {m.strftime('%m/%Y'): m for m in meses_disponiveis}
                    mes_label = st.selectbox('Mês:', list(mes_opcoes.keys()), key=f'coach_mes_treino_{email_vinculado}')
                    mes_ref = mes_opcoes[mes_label].to_timestamp()
                    ano, mes = mes_ref.year, mes_ref.month
                    primeiro_dia_semana = mes_ref.weekday()
                    import calendar as cal_lib
                    total_dias = cal_lib.monthrange(ano, mes)[1]
                    inicio_mes_cal = mes_ref
                    fim_mes_cal = mes_ref + pd.DateOffset(months=1)
                    df_mes_cal = df_aluno[(df_aluno['data'] >= inicio_mes_cal) & (df_aluno['data'] < fim_mes_cal)].copy()
                    treinos_por_dia = df_mes_cal.groupby('data_dia').size().to_dict()
                    max_treinos = max(treinos_por_dia.values()) if treinos_por_dia else 1

                    dias_semana = ['SEG', 'TER', 'QUA', 'QUI', 'SEX', 'SAB', 'DOM']
                    cal_html = "<div style='background:rgba(18,17,17,0.95);border-radius:16px;padding:16px;margin-bottom:16px;border:1px solid rgba(255,255,255,0.05);'>"
                    cal_html += "<div style='display:grid;grid-template-columns:repeat(7,1fr);gap:4px;margin-bottom:8px;'>"
                    for d in dias_semana:
                        cal_html += f"<div style='text-align:center;color:#555;font-family:Inter;font-size:9px;letter-spacing:1px;font-weight:600;'>{d}</div>"
                    cal_html += "</div><div style='display:grid;grid-template-columns:repeat(7,1fr);gap:4px;'>"
                    for _ in range(primeiro_dia_semana):
                        cal_html += "<div></div>"
                    for dia in range(1, total_dias + 1):
                        data_dia = datetime(ano, mes, dia).date()
                        qtd = treinos_por_dia.get(data_dia, 0)
                        if qtd:
                            intensidade = qtd / max_treinos
                            opacity = 0.35 + 0.65 * intensidade
                            bg = f"rgba(249,192,61,{opacity:.2f})"
                            cor_txt = '#0A0A0A' if intensidade > 0.5 else '#F9C03D'
                            borda = '1px solid rgba(249,192,61,0.55)'
                        else:
                            bg = 'rgba(255,255,255,0.03)'
                            cor_txt = '#333'
                            borda = '1px solid rgba(255,255,255,0.04)'
                        cal_html += (
                            f"<div title='{qtd} registros' style='aspect-ratio:1;display:flex;align-items:center;justify-content:center;"
                            f"border-radius:8px;background:{bg};border:{borda};font-family:Space Grotesk;font-size:11px;font-weight:700;color:{cor_txt};'>{dia}</div>"
                        )
                    cal_html += "</div></div>"
                    st.markdown(cal_html, unsafe_allow_html=True)

                st.markdown("### 💬 Últimos treinos e comentários")
                if df_aluno.empty:
                    st.info(f"{nome_sel} ainda não possui treinos registrados.")
                else:
                    df_sessoes = df_aluno.copy()
                    if 'treino' not in df_sessoes.columns:
                        df_sessoes['treino'] = 'Treino'
                    if 'comentario' not in df_sessoes.columns:
                        df_sessoes['comentario'] = ''
                    df_sessoes['carga_num'] = pd.to_numeric(df_sessoes.get('carga', 0), errors='coerce').fillna(0.0)
                    df_sessoes['comentario'] = df_sessoes['comentario'].fillna('').astype(str).str.strip()
                    df_sessoes.loc[df_sessoes['comentario'].str.lower().isin(['nan', 'none']), 'comentario'] = ''
                    resumo_sessoes = (
                        df_sessoes.groupby(['data_dia', 'treino'], as_index=False)
                        .agg(
                            Exercicios=('exercicio', 'count'),
                            Carga_max=('carga_num', 'max'),
                            Comentario=('comentario', lambda s: next((x for x in s if x), '-'))
                        )
                        .sort_values('data_dia', ascending=False)
                        .head(10)
                    )
                    resumo_sessoes['Data'] = pd.to_datetime(resumo_sessoes['data_dia']).dt.strftime('%d/%m/%Y')
                    resumo_sessoes['Carga máx.'] = resumo_sessoes['Carga_max'].apply(lambda v: f"{_formatar_numero_br(v)} kg" if v > 0 else "-")
                    st.dataframe(
                        resumo_sessoes[['Data', 'treino', 'Exercicios', 'Carga máx.', 'Comentario']].rename(columns={
                            'treino': 'Treino',
                            'Exercicios': 'Exercícios',
                            'Comentario': 'Comentário do aluno'
                        }),
                        hide_index=True,
                        use_container_width=True
                    )

            # ==========================================================
            # ABA COACH 2: PROTOCOLO DE TREINO
            # ==========================================================
            elif aba_coach_atual == "treino":
                try:
                    freq_sugerida_aluno = int(float(linha_cad.get('treinos_semanais', 0) or 0))
                except Exception:
                    freq_sugerida_aluno = 0
                render_cartao_planejamento_coach(
                    email_vinculado=email_vinculado,
                    nome_sel=nome_sel,
                    df_planos=df_planos_treino,
                    df_registros=df_aluno,
                    conn=conn,
                    ler_sem_cache=ler_sem_cache,
                    limpar_cache=ler_planilha.clear,
                    freq_sugerida=freq_sugerida_aluno,
                )
                st.markdown("### 📋 Protocolo de Treino")
                exibir_confirmacoes_montador()
                try:
                    df_treinos_todos = dataframe_com_colunas(
                        ler_sem_cache('planilha_treinos'),
                        ['email_aluno', 'treino_nome'] + COLUNAS_EDITOR_TREINO
                    )
                    df_treinos_todos['email_aluno'] = (
                        df_treinos_todos['email_aluno'].fillna('').astype(str).str.strip().str.lower()
                    )
                    df_protocolos = df_treinos_todos[df_treinos_todos['email_aluno'] == email_vinculado].copy()
                    if 'ordem' in df_protocolos.columns:
                        df_protocolos['_ordem_editor'] = pd.to_numeric(df_protocolos['ordem'], errors='coerce').fillna(9999)
                        df_protocolos = df_protocolos.sort_values(['treino_nome', '_ordem_editor'], kind='stable')
                    if df_protocolos.empty:
                        st.info("Nenhum protocolo cadastrado para este aluno.")
                    else:
                        cargas_por_exercicio = {}
                        if not df_aluno.empty and {'exercicio', 'carga', 'data'}.issubset(df_aluno.columns):
                            df_cargas = df_aluno.copy()
                            df_cargas['carga'] = pd.to_numeric(df_cargas['carga'], errors='coerce')
                            df_cargas = df_cargas.dropna(subset=['carga']).sort_values('data')
                            for exercicio, grupo in df_cargas.groupby('exercicio'):
                                cargas = grupo['carga'].tolist()
                                ultima = cargas[-1] if cargas else None
                                anterior = cargas[-2] if len(cargas) >= 2 else None
                                if ultima is None:
                                    texto_carga = '-'
                                elif anterior is not None and ultima > anterior:
                                    texto_carga = f"🟢 ↑ {_formatar_numero_br(ultima)} kg"
                                else:
                                    texto_carga = f"{_formatar_numero_br(ultima)} kg"
                                cargas_por_exercicio[str(exercicio).strip().lower()] = texto_carga

                        for idx_treino, (treino_nome, df_treino) in enumerate(df_protocolos.groupby('treino_nome', sort=False)):
                            nome_treino_limpo = str(treino_nome).strip()
                            editando_este = (
                                st.session_state.get('montador_email') == email_vinculado and
                                st.session_state.get('montador_treino_original') == nome_treino_limpo
                            )
                            rotulo_expander = f"{treino_nome} · em edição" if editando_este else f"{treino_nome}"
                            with st.expander(rotulo_expander, expanded=False):
                                tabela_treino = df_treino.copy()
                                tabela_treino['carga_exibida'] = tabela_treino['exercicio'].astype(str).str.strip().str.lower().map(cargas_por_exercicio).fillna('-')
                                st.dataframe(
                                    tabela_treino.rename(columns={
                                        'exercicio': 'Exercício',
                                        'series': 'Séries',
                                        'reps': 'Reps',
                                        'carga_exibida': 'Carga'
                                    })[['Exercício', 'Séries', 'Reps', 'Carga']],
                                    hide_index=True,
                                    use_container_width=True
                                )
                                col_ed_treino, col_dup_treino = st.columns(2)
                                with col_ed_treino:
                                    if st.button(
                                        "✏️ Editar treino",
                                        key=f"editar_protocolo_inline_{email_vinculado}_{idx_treino}",
                                        use_container_width=True
                                    ):
                                        iniciar_montador_treino(
                                            email_vinculado,
                                            nome_treino_limpo,
                                            preparar_exercicios_editor(df_treino),
                                            "protocolo"
                                        )
                                        st.rerun()
                                with col_dup_treino:
                                    if st.button(
                                        "📋 Duplicar",
                                        key=f"duplicar_protocolo_inline_{email_vinculado}_{idx_treino}",
                                        use_container_width=True
                                    ):
                                        iniciar_montador_treino(
                                            email_vinculado,
                                            f"{nome_treino_limpo} (cópia)",
                                            preparar_exercicios_editor(df_treino),
                                            "novo"
                                        )
                                        st.rerun()

                    chave_extras = f"protocolo_extras_{email_vinculado}"
                    col_novo_treino, col_extras_treino = st.columns(2)
                    with col_novo_treino:
                        if st.button(
                            "➕ Novo treino",
                            key=f"novo_treino_inline_{email_vinculado}",
                            use_container_width=True
                        ):
                            iniciar_montador_treino(
                                email_vinculado,
                                "Novo treino",
                                pd.DataFrame(columns=COLUNAS_EDITOR_TREINO),
                                "novo"
                            )
                            st.rerun()
                    with col_extras_treino:
                        extras_abertos = bool(st.session_state.get(chave_extras, False))
                        rotulo_extras = "Fechar modelos e opções" if extras_abertos else "📚 Modelos, copiar ou histórico"
                        if st.button(
                            rotulo_extras,
                            key=f"btn_extras_inline_{email_vinculado}",
                            use_container_width=True
                        ):
                            st.session_state[chave_extras] = not extras_abertos
                            st.rerun()

                    df_biblioteca_inline = None
                    if st.session_state.get(chave_extras, False):
                        df_biblioteca_inline = ler_aba_opcional(
                            'biblioteca_exercicios', COLUNAS_BIBLIOTECA_EXERCICIOS, ler_sem_cache
                        )
                        df_modelos_inline = ler_aba_opcional(
                            'modelos_treino', COLUNAS_MODELOS_TREINO, ler_sem_cache
                        )
                        df_historico_inline = ler_aba_opcional(
                            'historico_protocolos', COLUNAS_HISTORICO_PROTOCOLOS, ler_sem_cache
                        )
                        aba_mod_inline, aba_cop_inline, aba_hist_inline, aba_bib_inline = st.tabs([
                            'Modelos', 'Copiar de aluno', 'Histórico', 'Biblioteca'
                        ])
                        with aba_mod_inline:
                            render_aba_modelos_treino(
                                df_modelos_inline, email_vinculado, conn, ler_planilha.clear, permitir_carregar=True
                            )
                        with aba_cop_inline:
                            render_aba_copiar_de_aluno(df_treinos_todos, df_alunos_coach, email_vinculado)
                        with aba_hist_inline:
                            render_aba_historico_protocolos(df_historico_inline, email_vinculado)
                        with aba_bib_inline:
                            render_aba_biblioteca_exercicios(
                                df_biblioteca_inline, conn, ler_sem_cache, ler_planilha.clear,
                                key_suffix='_inline', df_treinos=df_treinos_todos
                            )

                    if st.session_state.get('montador_email') == email_vinculado:
                        if df_biblioteca_inline is None:
                            df_biblioteca_inline = ler_aba_opcional(
                                'biblioteca_exercicios', COLUNAS_BIBLIOTECA_EXERCICIOS, ler_sem_cache
                            )
                        catalogo_inline = preparar_catalogo_exercicios(
                            df_treinos_todos, df_biblioteca_inline
                        )
                        treino_em_edicao = str(st.session_state.get('montador_treino_nome', '') or 'Novo treino').strip()
                        st.divider()
                        st.markdown(f"#### ✏️ Editando protocolo: {html.escape(treino_em_edicao)}")
                        st.caption("Edite direto na tabela e clique em publicar quando estiver pronto.")
                        render_editor_protocolo(
                            email_vinculado,
                            nome_sel,
                            catalogo_inline,
                            conn,
                            ler_sem_cache,
                            ler_planilha.clear,
                            df_treinos_todos=df_treinos_todos,
                            fechar_ao_publicar=True
                        )
                except Exception as e:
                    if erro_quota_google(e):
                        st.warning("O Google Sheets está temporariamente ocupado. Aguarde cerca de um minuto e tente novamente.")
                    else:
                        st.warning(f"Não foi possível carregar o protocolo de treino: {e}")

            # ==========================================================
            # ABA COACH 3: DIETA E MACROS
            # ==========================================================
            elif aba_coach_atual == "dieta":
                render_secao_dieta_coach(
                    email_vinculado,
                    nome_sel,
                    df_alunos_coach,
                    conn,
                    ler_sem_cache,
                    ler_planilha.clear,
                )

            # ==========================================================
            # ABA COACH 4: CHECK-INS E RELATÓRIO MENSAL
            # ==========================================================
            elif aba_coach_atual == "checkins":
                st.markdown("### 📋 Histórico de Check-ins")
                try:
                    df_ci = ler_sem_cache("checkins")
                    if not df_ci.empty:
                        df_ci['email'] = df_ci['email'].astype(str).str.strip().str.lower()
                        df_ci['data'] = parse_data_br(df_ci['data'])
                        df_ci = df_ci.dropna(subset=['data'])
                        df_f = df_ci[df_ci['email'] == email_vinculado].sort_values('data')
                        if not df_f.empty:
                            colunas_principais_ci = [
                                "data", "peso", "adesao_semana", "intensidade_treinos",
                                "sono_medio_horas", "recuperacao_pos_treino", "estresse_rotina",
                                "nivel_dor", "dor_desconforto", "performance_semana", "feedback"
                            ]
                            colunas_exibir_ci = [c for c in colunas_principais_ci if c in df_f.columns]
                            for col_legado in ("periodo_cansaco", "horario_maior_fome"):
                                if col_legado in df_f.columns:
                                    vals = df_f[col_legado].dropna().astype(str).str.strip()
                                    if (vals != "").any() and (vals.str.lower() != "nan").any():
                                        colunas_exibir_ci.append(col_legado)
                            st.dataframe(
                                df_f.sort_values('data', ascending=False)[colunas_exibir_ci],
                                column_config={
                                    "data": st.column_config.DateColumn("Data", format="DD/MM/YYYY"),
                                    "peso": st.column_config.NumberColumn("Peso (kg)", format="%.1f"),
                                    "adesao_semana": "Adesão",
                                    "intensidade_treinos": "Intensidade",
                                    "sono_medio_horas": st.column_config.NumberColumn("Sono (h)", format="%.1f"),
                                    "recuperacao_pos_treino": "Recuperação",
                                    "estresse_rotina": "Estresse",
                                    "nivel_dor": "Nível de dor",
                                    "dor_desconforto": "Local da dor",
                                    "performance_semana": st.column_config.NumberColumn("Nota (0-10)"),
                                    "feedback": "Resumo da semana",
                                    "periodo_cansaco": "Maior cansaço",
                                    "horario_maior_fome": "Horário de maior fome",
                                },
                                hide_index=True,
                                use_container_width=True
                            )
                        else:
                            st.info(f"Nenhum check-in para {nome_sel}.")
                    else:
                        st.info("Aba de check-ins está vazia.")
                except Exception as e:
                    st.error(f"Erro check-ins: {e}")

                st.divider()
                st.markdown("### 📄 Relatório Mensal")
                mes_opcoes_relatorio = {m.strftime('%m/%Y'): m for m in meses_disponiveis}
                mes_relatorio_label = st.selectbox('Mês do relatório:', list(mes_opcoes_relatorio.keys()), key=f'coach_mes_relatorio_{email_vinculado}')
                periodo_relatorio = mes_opcoes_relatorio[mes_relatorio_label].to_timestamp()
                inicio_relatorio = periodo_relatorio
                fim_relatorio = periodo_relatorio + pd.DateOffset(months=1)
                df_relatorio_treinos = df_aluno[(df_aluno['data'] >= inicio_relatorio) & (df_aluno['data'] < fim_relatorio)].copy() if not df_aluno.empty else pd.DataFrame()
                try:
                    df_ci_relatorio = ler_sem_cache("checkins")
                    if not df_ci_relatorio.empty:
                        df_ci_relatorio['email'] = df_ci_relatorio['email'].astype(str).str.strip().str.lower()
                        df_ci_relatorio['data'] = parse_data_br(df_ci_relatorio['data'])
                        df_ci_relatorio = df_ci_relatorio.dropna(subset=['data'])
                        df_ci_relatorio = df_ci_relatorio[
                            (df_ci_relatorio['email'] == email_vinculado) &
                            (df_ci_relatorio['data'] >= inicio_relatorio) &
                            (df_ci_relatorio['data'] < fim_relatorio)
                        ].copy()
                    else:
                        df_ci_relatorio = pd.DataFrame()
                except Exception:
                    df_ci_relatorio = pd.DataFrame()

                feedback_automatico = gerar_feedback_mensal(
                    nome_sel,
                    periodo_relatorio,
                    df_relatorio_treinos,
                    df_ci_relatorio
                )
                observacoes_relatorio = st.text_area(
                    'Feedback mensal:',
                    value=feedback_automatico,
                    height=260,
                    help='O texto é gerado pelos dados do mês e pode ser revisado antes do download.',
                    key=f'feedback_relatorio_{email_vinculado}_{mes_relatorio_label}'
                )
                relatorio_html = gerar_relatorio_mensal_html(
                    nome_sel,
                    email_vinculado,
                    periodo_relatorio,
                    df_relatorio_treinos,
                    df_ci_relatorio,
                    observacoes_relatorio
                )
                relatorio_pdf = gerar_relatorio_mensal_pdf(
                    nome_sel,
                    email_vinculado,
                    periodo_relatorio,
                    df_relatorio_treinos,
                    df_ci_relatorio,
                    observacoes_relatorio
                )
                base_nome_arquivo = f"relatorio_{nome_sel.lower().replace(' ', '_')}_{mes_relatorio_label.replace('/', '-')}"
                col_dl_pdf, col_dl_html = st.columns(2)
                with col_dl_pdf:
                    if relatorio_pdf is not None:
                        st.download_button(
                            '📥 Baixar relatório (PDF)',
                            data=relatorio_pdf,
                            file_name=f"{base_nome_arquivo}.pdf",
                            mime='application/pdf',
                            use_container_width=True,
                            type='primary',
                            key=f'download_relatorio_pdf_{email_vinculado}_{mes_relatorio_label}'
                        )
                    else:
                        st.info("Instale `reportlab` para habilitar a exportação em PDF.")
                with col_dl_html:
                    st.download_button(
                        '🌐 Baixar relatório (HTML)',
                        data=relatorio_html.encode('utf-8'),
                        file_name=f"{base_nome_arquivo}.html",
                        mime='text/html',
                        use_container_width=True,
                        key=f'download_relatorio_{email_vinculado}_{mes_relatorio_label}'
                    )

            # ==========================================================
            # ABA COACH 5: CADASTRO, ACESSO E PAGAMENTO
            # ==========================================================
            elif aba_coach_atual == "cadastro":
                st.markdown('### 💳 Registrar Pagamento')
                confirmacao_pagamento = st.session_state.pop('pagamento_confirmado', None)
                if confirmacao_pagamento:
                    st.success(confirmacao_pagamento)
                    st.toast('Pagamento registrado com sucesso!', icon='✅')
                try:
                    df_pag = carregar_pagamentos_seguro()
                    linha_aluno_pag = df_alunos_coach[df_alunos_coach['email'] == email_vinculado].iloc[0]

                    col_data_pago, col_btn_pago = st.columns([2, 1])
                    with col_data_pago:
                        data_pago = st.date_input('Data do pagamento', value=agora_brasilia().date(), key=f'data_pago_{email_vinculado}')
                    with col_btn_pago:
                        st.markdown('<div class="btn-primary">', unsafe_allow_html=True)
                        if st.button('PAGO', key=f'btn_pago_{email_vinculado}', use_container_width=True):
                            df_pag_atualizado = registrar_pagamento_aluno(df_pag, linha_aluno_pag, data_pago)
                            conn.update(worksheet='pagamentos', data=df_pag_atualizado)
                            st.session_state.pagamento_confirmado = (
                                f'Pagamento de {nome_sel} registrado com sucesso em '
                                f'{data_pago.strftime("%d/%m/%Y")}.'
                            )
                            ler_planilha.clear()
                            st.rerun()
                        st.markdown('</div>', unsafe_allow_html=True)

                    st.caption('O botão PAGO registra ou atualiza o pagamento do aluno selecionado no mês da data informada.')
                except Exception as e:
                    if erro_quota_google(e):
                        st.warning(
                            "O Google Sheets atingiu o limite temporário de leituras. Aguarde cerca de 60 segundos "
                            "e atualize a página. Se você já clicou em PAGO, confira o status antes de clicar novamente."
                        )
                    else:
                        st.error(f'Erro ao registrar pagamento: {e}')

                st.divider()
                st.markdown("### ✏️ Cadastro, mensalidade e senha")
                with st.form(f"form_editar_cadastro_{email_vinculado}"):
                    edit_nome = st.text_input("Nome completo", value=nome_sel)
                    col_ed_val, col_ed_venc = st.columns(2)
                    with col_ed_val:
                        edit_valor = st.number_input("Mensalidade (R$)", min_value=0.0, value=valor_cad_atual, step=10.0)
                    with col_ed_venc:
                        edit_venc = st.number_input("Dia do vencimento", min_value=1, max_value=31, value=venc_cad_atual, step=1)
                    col_ed_pix, col_ed_wpp = st.columns(2)
                    with col_ed_pix:
                        edit_pix = st.text_input("Chave PIX", value=pix_cad_atual)
                    with col_ed_wpp:
                        edit_whatsapp = st.text_input("WhatsApp com DDD", value=wpp_cad_atual, placeholder="Ex.: 11999998888")
                    edit_senha = st.text_input("Nova senha (opcional — deixe em branco para manter)", type="password")
                    salvar_cadastro = st.form_submit_button("Salvar alterações do aluno", use_container_width=True)

                if salvar_cadastro:
                    novo_nome_limpo = edit_nome.strip()
                    nova_senha_limpa = edit_senha.strip()
                    if not novo_nome_limpo:
                        st.warning("Informe o nome do aluno.")
                    elif nova_senha_limpa and len(nova_senha_limpa) < 4:
                        st.warning("A nova senha deve ter pelo menos 4 caracteres.")
                    else:
                        try:
                            df_usuarios_edit = df_usuarios.copy()
                            for col_cad in ('nome', 'valor', 'vencimento', 'chave_pix', 'whatsapp', 'senha'):
                                if col_cad not in df_usuarios_edit.columns:
                                    df_usuarios_edit[col_cad] = ''
                            for col_str in ('nome', 'chave_pix', 'whatsapp', 'senha'):
                                df_usuarios_edit[col_str] = df_usuarios_edit[col_str].astype('object')
                            mascara_cad = (
                                df_usuarios_edit['email'].astype(str).str.strip().str.lower() == email_vinculado
                            )
                            if not mascara_cad.any():
                                st.error("Aluno não encontrado na planilha.")
                            else:
                                df_usuarios_edit.loc[mascara_cad, 'nome'] = novo_nome_limpo
                                df_usuarios_edit.loc[mascara_cad, 'valor'] = float(edit_valor)
                                df_usuarios_edit.loc[mascara_cad, 'vencimento'] = int(edit_venc)
                                df_usuarios_edit.loc[mascara_cad, 'chave_pix'] = normalizar_chave_pix(edit_pix)
                                df_usuarios_edit.loc[mascara_cad, 'whatsapp'] = normalizar_whatsapp(edit_whatsapp)
                                if nova_senha_limpa:
                                    df_usuarios_edit.loc[mascara_cad, 'senha'] = nova_senha_limpa
                                conn.update(worksheet='usuarios', data=df_usuarios_edit)
                                ler_planilha.clear()
                                st.session_state.cadastro_aluno_salvo = f"Cadastro de {novo_nome_limpo} atualizado com sucesso."
                                st.rerun()
                        except Exception as e:
                            if erro_quota_google(e):
                                st.warning("Limite temporário do Google Sheets. Aguarde um minuto e tente novamente.")
                            else:
                                st.error(f"Não foi possível atualizar o cadastro: {e}")

                st.divider()
                with st.expander("🔒 Acesso ao aplicativo", expanded=False):
                    acesso_desejado = st.checkbox(
                        "Acesso ativo",
                        value=acesso_atual,
                        key=f"acesso_ativo_{email_vinculado}"
                    )
                    if st.button("Atualizar acesso", key=f"atualizar_acesso_{email_vinculado}", use_container_width=True):
                        try:
                            df_usuarios_acesso = df_usuarios.copy()
                            if 'acesso_ativo' not in df_usuarios_acesso.columns:
                                df_usuarios_acesso['acesso_ativo'] = ''
                            # A planilha pode trazer a coluna inteira como float por estar vazia.
                            df_usuarios_acesso['acesso_ativo'] = df_usuarios_acesso['acesso_ativo'].astype('object')
                            mascara_acesso = (
                                df_usuarios_acesso['email'].astype(str).str.strip().str.lower() == email_vinculado
                            )
                            df_usuarios_acesso.loc[mascara_acesso, 'acesso_ativo'] = (
                                'ativo' if acesso_desejado else 'inativo'
                            )
                            conn.update(worksheet='usuarios', data=df_usuarios_acesso)
                            ler_planilha.clear()
                            status_acesso = 'ativado' if acesso_desejado else 'desativado'
                            st.success(f'Acesso de {nome_sel} {status_acesso} com sucesso.')
                            st.rerun()
                        except Exception as e:
                            st.error(f'Não foi possível atualizar o acesso: {e}')

    # ==========================================================
    # ÁREA DO ATLETA
    # ==========================================================
    else:
        # Carrega histórico uma vez para toda a área do atleta
        try:
            historico_geral = ler_planilha("registros")
            historico_geral['email_aluno'] = historico_geral['email_aluno'].astype(str).str.strip().str.lower()
        except:
            historico_geral = pd.DataFrame()

        # ---- ACESSO RÁPIDO MOBILE ----
        st.markdown(f"""
            <div class='mobile-account-panel'>
                <div class='mobile-account-label'>Conta do atleta</div>
                <div class='mobile-account-email'>{html.escape(st.session_state.email)}</div>
            </div>
        """, unsafe_allow_html=True)

        # ---- STATUS DE PAGAMENTO E CONTROLE DE ACESSO ----
        try:
            df_pag_aluno_alerta = carregar_pagamentos_seguro()
            df_u_alerta = ler_planilha('usuarios')
            df_u_alerta['email'] = df_u_alerta['email'].astype(str).str.strip().str.lower()
            linha_pag_aluno = df_u_alerta[df_u_alerta['email'] == st.session_state.email.lower()]
            if not linha_pag_aluno.empty:
                aluno_pagamento = linha_pag_aluno.iloc[0]
                info_pag_aluno = status_pagamento_aluno(aluno_pagamento, df_pag_aluno_alerta)
                venc_txt = info_pag_aluno['vencimento'].strftime('%d/%m/%Y') if info_pag_aluno['vencimento'] else ''
                chave_pix_aluno = normalizar_chave_pix(_valor_linha(aluno_pagamento, ['chave_pix'], ''))
                if not chave_pix_aluno:
                    coluna_email_pix = _coluna_email_pagamento(df_pag_aluno_alerta)
                    if coluna_email_pix and 'chave_pix' in df_pag_aluno_alerta.columns:
                        pix_historico = df_pag_aluno_alerta[
                            df_pag_aluno_alerta[coluna_email_pix].astype(str).str.strip().str.lower()
                            == st.session_state.email.lower()
                        ]
                        if not pix_historico.empty:
                            chave_pix_aluno = normalizar_chave_pix(pix_historico.iloc[-1].get('chave_pix', ''))

                if info_pag_aluno.get('bloqueado', False):
                    st.markdown(
                        "<h2 style='font-family:Space Grotesk;font-size:1.8rem;font-weight:900;line-height:1;"
                        "margin:22px 0 8px;'>PAGAMENTO <span style='color:#E45858;'>PENDENTE</span></h2>",
                        unsafe_allow_html=True
                    )
                    st.error(
                        f"O pagamento com vencimento em {venc_txt} ainda não foi confirmado. "
                        "O acesso à consultoria está temporariamente bloqueado."
                    )
                    st.info("Assim que o pagamento for confirmado pelo coach, seu acesso será liberado automaticamente.")
                    if chave_pix_aluno and chave_pix_aluno.lower() not in ('nan', 'none'):
                        st.caption("Chave PIX para regularização")
                        st.code(chave_pix_aluno, language=None)
                    st.stop()

                if info_pag_aluno['alertar_aluno']:
                    if info_pag_aluno['dias'] == 0:
                        texto_pag = 'Sua mensalidade vence hoje. Regularize para manter sua consultoria ativa.'
                    else:
                        texto_pag = f'Sua mensalidade vence em {info_pag_aluno["dias"]} dia(s), em {venc_txt}.'
                    st.markdown(f"""
                        <div class='coach-alert'>
                            <div class='coach-alert-header'>
                                <span class='coach-alert-label'>💳 Aviso de Pagamento</span>
                                <span class='coach-alert-dot'></span>
                            </div>
                            <div class='coach-alert-texto'>{html.escape(texto_pag)}</div>
                        </div>
                    """, unsafe_allow_html=True)
                    if chave_pix_aluno and chave_pix_aluno.lower() not in ('nan', 'none'):
                        st.caption("Chave PIX para pagamento")
                        st.code(chave_pix_aluno, language=None)
        except Exception:
            # Uma falha temporária da planilha não deve bloquear o aluno indevidamente.
            pass

        with st.expander("⚙️ Configurações"):
            tab_senha, tab_sair = st.tabs(["Senha", "Sair"])
            with tab_senha:
                nova_senha_mobile = st.text_input("Nova Senha", type="password", key="new_pass_mobile")
                confirma_senha_mobile = st.text_input("Confirme", type="password", key="conf_pass_mobile")
                if st.button("ATUALIZAR SENHA", key="btn_senha_mobile", use_container_width=True):
                    if nova_senha_mobile == confirma_senha_mobile and len(nova_senha_mobile) >= 4:
                        try:
                            df_u = ler_sem_cache("usuarios")
                            mask = df_u['email'].astype(str).str.strip().str.lower() == st.session_state.email.lower()
                            if mask.any():
                                df_u.loc[mask, 'senha'] = str(nova_senha_mobile).strip()
                                conn.update(worksheet="usuarios", data=df_u)
                                st.success("Senha alterada!")
                                time.sleep(1)
                                st.rerun()
                            else:
                                st.error("Usuário não encontrado.")
                        except Exception as e:
                            st.error(f"Erro: {e}")
                    elif len(nova_senha_mobile) < 4:
                        st.warning("Mínimo 4 caracteres.")
                    else:
                        st.error("As senhas não coincidem.")
            with tab_sair:
                st.caption("Encerra sua sessão neste aparelho.")
                if st.button("↩ Sair", key="btn_sair_mobile", use_container_width=True):
                    limpar_login_persistente()
                    for k, v in defaults.items():
                        st.session_state[k] = v
                    st.session_state.saindo = True
                    time.sleep(0.3)
                    st.rerun()

        # ---- RESUMO DO ATLETA ----
        streak = calcular_streak(historico_geral, st.session_state.email)
        try:
            df_perfil = ler_planilha('usuarios')
            df_perfil['email'] = df_perfil['email'].astype(str).str.strip().str.lower()
            linha_perfil = df_perfil[df_perfil['email'] == st.session_state.email.lower()]
            nome_atleta = str(linha_perfil.iloc[0].get('nome', '')).strip() if not linha_perfil.empty else ''
        except Exception:
            nome_atleta = ''
        if not nome_atleta or nome_atleta.lower() == 'nan':
            nome_atleta = st.session_state.email.split('@')[0].replace('.', ' ').title()

        hoje_brasilia = agora_brasilia().date()
        historico_perfil = historico_geral.copy()
        ultima_sessao = None
        sessoes_semana = 0
        sessoes_30d = 0
        if not historico_perfil.empty and 'data' in historico_perfil.columns:
            historico_perfil['_data_perfil'] = parse_data_br(historico_perfil['data'])
            datas_validas = historico_perfil['_data_perfil'].dropna()
            if not datas_validas.empty:
                datas_sessao = datas_validas.dt.date
                ultima_sessao = datas_sessao.max()
                sessoes_semana = int(datas_sessao[datas_sessao >= hoje_brasilia - timedelta(days=6)].nunique())
                sessoes_30d = int(datas_sessao[datas_sessao >= hoje_brasilia - timedelta(days=29)].nunique())
        dias_sem_treinar = (hoje_brasilia - ultima_sessao).days if ultima_sessao else None
        ultima_txt = 'sem registros' if dias_sem_treinar is None else ('treinou hoje' if dias_sem_treinar == 0 else f'último treino há {dias_sem_treinar} dia(s)')
        iniciais = ''.join([parte[0] for parte in nome_atleta.split()[:2]]).upper() or 'JV'
        st.markdown(f"""
            <section class='athlete-hero'>
                <div class='athlete-profile'>
                    <div class='athlete-avatar'>{html.escape(iniciais)}</div>
                    <div>
                        <div class='athlete-name'>{html.escape(nome_atleta)}</div>
                        <div class='athlete-caption'>Seu acompanhamento de treino</div>
                        <div class='athlete-status'><span class='athlete-status-dot'></span>{html.escape(ultima_txt)}</div>
                    </div>
                </div>
                <div class='athlete-metrics'>
                    <div class='athlete-metric'><div class='athlete-metric-value gold'>{sessoes_semana}</div><div class='athlete-metric-label'>sessões · semana</div></div>
                    <div class='athlete-metric'><div class='athlete-metric-value'>{streak}</div><div class='athlete-metric-label'>dias seguidos</div></div>
                    <div class='athlete-metric'><div class='athlete-metric-value'>{sessoes_30d}</div><div class='athlete-metric-label'>sessões · 30 dias</div></div>
                </div>
            </section>
        """, unsafe_allow_html=True)

        # ---- ALERTA IN-APP: MENSAGEM DO COACH ----
        def marcar_mensagem_como_lida(chave):
            st.session_state[chave] = True

        try:
            df_u = ler_planilha("usuarios")
            df_u['email'] = df_u['email'].astype(str).str.strip().str.lower()
            linha_u = df_u[df_u['email'] == st.session_state.email]
            if not linha_u.empty and 'mensagem_coach' in df_u.columns:
                msg = str(linha_u.iloc[0].get('mensagem_coach', '')).strip()
                msg_html = html.escape(msg).replace(chr(13) + chr(10), '<br>').replace(chr(10), '<br>')
                if msg and msg.lower() not in ('nan', ''):
                    # Chave única por conteúdo da mensagem — nova msg = novo alerta
                    msg_key = f"msg_lida_{hash(msg)}"
                    if msg_key not in st.session_state:
                        st.session_state[msg_key] = False

                    if not st.session_state[msg_key]:
                        st.markdown(f"""
                            <div class='coach-alert'>
                                <div class='coach-alert-header'>
                                    <span class='coach-alert-label'>📣 Mensagem do Coach</span>
                                    <span class='coach-alert-dot'></span>
                                </div>
                                <div class='coach-alert-texto'>{msg_html}</div>
                            </div>
                        """, unsafe_allow_html=True)
                        col_ok, _ = st.columns([1, 3])
                        with col_ok:
                            st.button(
                                "✓ Entendido",
                                key=f"dismiss_msg_{msg_key}",
                                use_container_width=True,
                                on_click=marcar_mensagem_como_lida,
                                args=(msg_key,)
                            )
        except Exception:
            pass

        # ---- ALERTA IN-APP: LEMBRETE SEMANAL DE CHECK-IN (SEXTA A DOMINGO) ----
        df_checkins_aluno = carregar_checkins_seguro()
        info_checkin_aluno = status_checkin_semanal(st.session_state.email, df_checkins_aluno)

        # ---- ABAS: TREINO | DIETA | CHECK-IN | EVOLUÇÃO ----
        if st.session_state.aba_ativa not in ('treino', 'dieta', 'checkin', 'evolucao'):
            st.session_state.aba_ativa = 'treino'

        if info_checkin_aluno['pendente_aviso'] and st.session_state.aba_ativa != 'checkin':
            dia_semana_atual = agora_brasilia().date().weekday()
            if info_checkin_aluno['eh_sexta']:
                titulo_lembrete = "📅 Sexta-feira · Dia de Check-in Semanal"
                texto_lembrete = (
                    "Chegou a sexta! Reserve 30 segundos para responder seu check-in da semana e contar "
                    "como foram seus treinos, sono e recuperação — assim seu coach ajusta a próxima semana com precisão."
                )
            elif dia_semana_atual == 5:
                titulo_lembrete = "📝 Fim de Semana · Check-in Semanal Pendente"
                texto_lembrete = (
                    "Bom fim de semana! Seu check-in desta semana ainda está aberto. "
                    "Leva menos de 30 segundos para enviar e ajuda seu coach a acompanhar sua evolução."
                )
            else:
                titulo_lembrete = "⏰ Último Dia · Check-in da Semana"
                texto_lembrete = (
                    "Domingo é o último dia do check-in desta semana! Responda rapidinho como foram seus treinos "
                    "para o seu coach planejar sua próxima semana."
                )
            st.markdown(f"""
                <div class='coach-alert' style='border-color:rgba(249,192,61,0.5);'>
                    <div class='coach-alert-header'>
                        <span class='coach-alert-label'>{html.escape(titulo_lembrete)}</span>
                        <span class='coach-alert-dot'></span>
                    </div>
                    <div class='coach-alert-texto'>{html.escape(texto_lembrete)}</div>
                </div>
            """, unsafe_allow_html=True)
            st.markdown('<div class="btn-primary">', unsafe_allow_html=True)
            if st.button("📝 Responder check-in agora", key="btn_atalho_checkin_semanal", use_container_width=True):
                st.session_state.aba_ativa = 'checkin'
                st.rerun()
            st.markdown('</div>', unsafe_allow_html=True)

        col_t, col_d, col_c, col_e = st.columns(4)
        with col_t:
            is_treino = st.session_state.aba_ativa == 'treino'
            st.markdown(f'<div class="{"btn-primary" if is_treino else ""}">', unsafe_allow_html=True)
            if st.button("🏋️ Treino", key="tab_treino", use_container_width=True):
                st.session_state.aba_ativa = 'treino'
                st.rerun()
            st.markdown('</div>', unsafe_allow_html=True)
        with col_d:
            is_dieta = st.session_state.aba_ativa == 'dieta'
            st.markdown(f'<div class="{"btn-primary" if is_dieta else ""}">', unsafe_allow_html=True)
            if st.button("🥗 Dieta", key="tab_dieta", use_container_width=True):
                st.session_state.aba_ativa = 'dieta'
                st.rerun()
            st.markdown('</div>', unsafe_allow_html=True)
        with col_c:
            is_checkin = st.session_state.aba_ativa == 'checkin'
            rotulo_tab_checkin = "📝 Check-in • !" if info_checkin_aluno['pendente_aviso'] else "📝 Check-in"
            st.markdown(f'<div class="{"btn-primary" if is_checkin else ""}">', unsafe_allow_html=True)
            if st.button(rotulo_tab_checkin, key="tab_checkin", use_container_width=True):
                st.session_state.aba_ativa = 'checkin'
                st.rerun()
            st.markdown('</div>', unsafe_allow_html=True)
        with col_e:
            is_evolucao = st.session_state.aba_ativa == 'evolucao'
            st.markdown(f'<div class="{"btn-primary" if is_evolucao else ""}">', unsafe_allow_html=True)
            if st.button("📈 Evolução", key="tab_evolucao", use_container_width=True):
                st.session_state.aba_ativa = 'evolucao'
                st.rerun()
            st.markdown('</div>', unsafe_allow_html=True)

        st.markdown('---')

        # ==========================================================
        # ABA: DIETA
        # ==========================================================
        if st.session_state.aba_ativa == 'dieta':
            render_aba_dieta_aluno(st.session_state.email, ler_sem_cache)

        # ==========================================================
        # ABA: CHECK-IN
        # ==========================================================
        elif st.session_state.aba_ativa == 'checkin':
            st.markdown(
                "<h2 style='font-family:Space Grotesk;font-size:1.8rem;font-weight:900;line-height:1;margin-bottom:16px;'>"
                "<span style='color:#F9C03D;'>CHECK-IN</span></h2>",
                unsafe_allow_html=True
            )
            if st.session_state.pop('checkin_enviado_sucesso', False):
                st.success("Check-in da semana enviado para o coach! Obrigado pelo feedback.")
                st.toast("Check-in enviado!", icon="✅")
            elif info_checkin_aluno['feito_na_semana']:
                st.caption("✅ Check-in desta semana já enviado. Se precisar complementar algo, você pode enviar um novo registro abaixo.")
            elif info_checkin_aluno['pendente_aviso']:
                st.info("📅 Hora do check-in semanal! Responda como foi sua semana para o seu coach ajustar os próximos treinos.")

            with st.form("form_checkin_main", clear_on_submit=True):
                st.markdown("##### Relatório Semanal de Evolução")
                ultimo_peso = 0.0
                try:
                    if not df_checkins_aluno.empty and 'email' in df_checkins_aluno.columns:
                        df_ci_peso = df_checkins_aluno.copy()
                        df_ci_peso['email'] = df_ci_peso['email'].astype(str).str.strip().str.lower()
                        meus_checkins = df_ci_peso[df_ci_peso['email'] == st.session_state.email.lower()].copy()
                        if not meus_checkins.empty:
                            meus_checkins['data_dt'] = parse_data_br(meus_checkins['data'])
                            meus_checkins = meus_checkins.sort_values('data_dt')
                            ultimo_peso = float(pd.to_numeric(meus_checkins.iloc[-1].get('peso', 0), errors='coerce') or 0)
                except Exception:
                    ultimo_peso = 0.0

                peso_checkin_key = f"peso_checkin_main_{st.session_state.email}"
                peso_atual = st.number_input(
                    "Peso atual (kg)", min_value=0.0, value=float(ultimo_peso),
                    step=0.1, key=peso_checkin_key
                )
                adesao_semana = st.selectbox(
                    "Como foi sua frequência e adesão ao plano na semana?",
                    ["100% dentro do planejado", "Faltei 1 treino ou saí um pouco", "Semana difícil, treinei pouco"]
                )
                intensidade_treinos = st.selectbox(
                    "Como você sentiu a intensidade dos treinos?",
                    ["Leves (dava para fazer mais)", "Na medida certa", "Pesados / exaustivos"]
                )
                sono_medio = st.number_input(
                    "Média de sono por noite (horas)",
                    min_value=0.0, max_value=24.0, value=7.0, step=0.5
                )
                recuperacao = st.selectbox(
                    "Como acordou e se recuperou após os treinos?",
                    ["Ótima", "Boa", "Regular", "Cansado"]
                )
                estresse_rotina = st.selectbox(
                    "Nível de estresse / cansaço na rotina fora do treino",
                    ["Baixo", "Moderado", "Alto"]
                )
                nivel_dor = st.selectbox(
                    "Sentiu alguma dor ou desconforto articular?",
                    ["Nenhuma dor", "Incômodo leve", "Dor que atrapalhou o treino"]
                )
                dor_desconforto = st.text_input(
                    "Se sentiu dor, onde e em qual exercício? (opcional)",
                    placeholder="Ex.: ombro direito no supino (deixe em branco se estiver sem dores)"
                )
                performance_semana = st.slider(
                    "Nota geral para sua semana (0 a 10)",
                    min_value=0, max_value=10, value=7
                )
                observacoes_checkin = st.text_area(
                    "Resumo da semana: o que funcionou bem, onde travou ou o que gostaria de ajustar?",
                    placeholder="Conte rapidamente como foi sua semana, energia ou exercícios que sentiu dificuldade..."
                )

                if st.form_submit_button("ENVIAR PARA O COACH", use_container_width=True):
                    try:
                        try:
                            df_ci = ler_sem_cache("checkins")
                        except Exception:
                            df_ci = pd.DataFrame()
                        detalhe_dor = dor_desconforto.strip()
                        if nivel_dor == "Nenhuma dor" and not detalhe_dor:
                            detalhe_dor = "Sem dores"
                        novo = pd.DataFrame([{
                            "data": agora_brasilia().strftime("%d/%m/%Y"),
                            "email": st.session_state.email,
                            "peso": peso_atual,
                            "adesao_semana": adesao_semana,
                            "intensidade_treinos": intensidade_treinos,
                            "sono_medio_horas": sono_medio,
                            "recuperacao_pos_treino": recuperacao,
                            "estresse_rotina": estresse_rotina,
                            "nivel_dor": nivel_dor,
                            "dor_desconforto": detalhe_dor,
                            "performance_semana": performance_semana,
                            "feedback": observacoes_checkin.strip(),
                        }])
                        conn.update(worksheet="checkins", data=pd.concat([df_ci, novo], ignore_index=True))
                        ler_planilha.clear()
                        st.session_state.checkin_enviado_sucesso = True
                        st.rerun()
                    except Exception as e:
                        st.error(f"Erro: {e}")

        # ==========================================================
        # ABA: EVOLUÇÃO
        # ==========================================================
        elif st.session_state.aba_ativa == 'evolucao':
            st.markdown(
                "<h2 style='font-family:Space Grotesk;font-size:1.8rem;font-weight:900;line-height:1;margin-bottom:16px;'>"
                "SUA <span style='color:#F9C03D;'>EVOLUÇÃO</span></h2>",
                unsafe_allow_html=True
            )
            st.markdown("##### 🏆 Recordes Pessoais (PRs)")
            meus_regs = pd.DataFrame()
            if not historico_geral.empty and {'email_aluno', 'exercicio', 'carga', 'data'}.issubset(historico_geral.columns):
                meus_regs = historico_geral[historico_geral['email_aluno'] == st.session_state.email].copy()
                meus_regs['carga_num'] = pd.to_numeric(meus_regs['carga'], errors='coerce')
                meus_regs['data_dt'] = parse_data_br(meus_regs['data'])
                meus_regs = meus_regs.dropna(subset=['carga_num', 'data_dt'])
                meus_regs = meus_regs[meus_regs['carga_num'] > 0]

            if meus_regs.empty:
                st.info("Finalize treinos registrando suas cargas para acompanhar seus recordes aqui.")
            else:
                if 'treino' not in meus_regs.columns:
                    meus_regs['treino'] = 'Treino'
                meus_regs['treino'] = meus_regs['treino'].fillna('').astype(str).str.strip()
                meus_regs.loc[meus_regs['treino'].str.lower().isin(['', 'nan', 'none']), 'treino'] = 'Outros'
                prs_por_treino = (
                    meus_regs.sort_values(['carga_num', 'data_dt'], ascending=[False, False])
                    .drop_duplicates(subset=['treino', 'exercicio'], keep='first')
                    .sort_values(['treino', 'exercicio'], key=lambda s: s.astype(str).str.lower())
                )
                for idx_tr, (nome_tr, grupo_pr) in enumerate(prs_por_treino.groupby('treino', sort=False)):
                    with st.expander(f"🏋️ {nome_tr} · {len(grupo_pr)} exercício(s)", expanded=(idx_tr == 0)):
                        linhas_pr_html = "".join(
                            f"<div class='pr-row'>"
                            f"<div><div class='pr-nome'>{html.escape(str(r['exercicio']))}</div>"
                            f"<div class='pr-data'>{r['data_dt'].strftime('%d/%m/%Y')}</div></div>"
                            f"<div class='pr-carga'>{_formatar_numero_br(r['carga_num'])} kg</div>"
                            f"</div>"
                            for _, r in grupo_pr.iterrows()
                        )
                        st.markdown(
                            f"<div style='background:rgba(18,17,17,0.95);border:1px solid rgba(255,255,255,0.06);border-radius:14px;overflow:hidden;'>{linhas_pr_html}</div>",
                            unsafe_allow_html=True
                        )

                st.markdown("<br>", unsafe_allow_html=True)
                st.markdown("##### 📋 Últimos treinos realizados")
                meus_regs['data_dia'] = meus_regs['data_dt'].dt.date
                ultimas_sessoes = (
                    meus_regs.groupby(['data_dia', 'treino'], as_index=False)
                    .agg(Exercicios=('exercicio', 'count'), Carga_max=('carga_num', 'max'))
                    .sort_values('data_dia', ascending=False)
                    .head(10)
                )
                ultimas_sessoes['Data'] = pd.to_datetime(ultimas_sessoes['data_dia']).dt.strftime('%d/%m/%Y')
                ultimas_sessoes['Carga máx.'] = ultimas_sessoes['Carga_max'].apply(lambda v: f"{_formatar_numero_br(v)} kg")
                st.dataframe(
                    ultimas_sessoes[['Data', 'treino', 'Exercicios', 'Carga máx.']].rename(columns={
                        'treino': 'Treino',
                        'Exercicios': 'Exercícios',
                    }),
                    hide_index=True,
                    use_container_width=True
                )

        # ==========================================================
        # ABA: TREINO
        # ==========================================================
        else:
            st.markdown(
                "<h2 style='font-family:Space Grotesk;font-size:2rem;font-weight:900;line-height:1;margin-bottom:4px;'>"
                "SEU <span style='color:#F9C03D;'>TREINO</span></h2>",
                unsafe_allow_html=True
            )
            if not st.session_state.get('treino_finalizado', False):
                try:
                    df_planos_aluno = ler_aba_opcional(
                        ABA_PLANEJAMENTO_TREINOS,
                        COLUNAS_PLANEJAMENTO,
                        ler_sem_cache,
                    )
                    plano_aluno_atual = obter_plano_aluno(df_planos_aluno, st.session_state.email)
                    if plano_aluno_atual is not None:
                        sessoes_ciclo_aluno = contar_sessoes_no_ciclo(
                            historico_geral,
                            st.session_state.email,
                            plano_aluno_atual.get("data_inicio"),
                        )
                        info_ciclo_aluno = avaliar_status_ciclo(plano_aluno_atual, sessoes_ciclo_aluno)
                        render_resumo_ciclo_aluno(info_ciclo_aluno)
                except Exception:
                    pass

            try:
                df_treinos = ler_planilha("planilha_treinos")
                df_treinos['email_aluno'] = df_treinos['email_aluno'].astype(str).str.strip().str.lower()
                meus_treinos = df_treinos[df_treinos['email_aluno'] == st.session_state.email].copy()
                if 'ordem' in meus_treinos.columns:
                    meus_treinos['_ordem_editor'] = pd.to_numeric(meus_treinos['ordem'], errors='coerce').fillna(9999)
                    meus_treinos = meus_treinos.sort_values(['treino_nome', '_ordem_editor'], kind='stable')

                if meus_treinos.empty:
                    st.info("Nenhum protocolo ativo. Aguarde seu coach configurar seu treino.")
                else:
                    treinos_disponiveis = meus_treinos['treino_nome'].unique()
                    rascunho_salvo = carregar_rascunho_treino(st.session_state.email)
                    treino_rascunho = str(rascunho_salvo.get('treino', '')) if rascunho_salvo else ''

                    treino_ativo_atual = st.session_state.get('treino_ativo')
                    if treino_ativo_atual and treino_ativo_atual not in treinos_disponiveis:
                        st.session_state.treino_ativo = None
                        st.session_state.treino_estado_carregado = ''
                        treino_ativo_atual = None

                    if rascunho_salvo and treino_rascunho in treinos_disponiveis and not treino_ativo_atual:
                        st.session_state.treino_ativo = treino_rascunho
                        treino_ativo_atual = treino_rascunho

                    sugestao_treino = None
                    aviso_sugestao = ""
                    if (
                        not treino_ativo_atual
                        and not treino_rascunho
                        and not historico_geral.empty
                        and {'data', 'treino'}.issubset(historico_geral.columns)
                    ):
                        hist_seq = historico_geral.copy()
                        hist_seq['_data_seq'] = parse_data_br(hist_seq['data'])
                        hist_seq = hist_seq.dropna(subset=['_data_seq']).sort_values('_data_seq')
                        if not hist_seq.empty:
                            ultimo_reg = hist_seq.iloc[-1]
                            ultimo_treino_nome = str(ultimo_reg.get('treino', '')).strip()
                            dias_ult = (agora_brasilia().date() - ultimo_reg['_data_seq'].date()).days
                            tempo_txt = "hoje" if dias_ult == 0 else ("ontem" if dias_ult == 1 else f"há {dias_ult} dias")
                            lista_treinos = list(treinos_disponiveis)
                            if ultimo_treino_nome in lista_treinos:
                                idx_ult = lista_treinos.index(ultimo_treino_nome)
                                sugestao_treino = lista_treinos[(idx_ult + 1) % len(lista_treinos)]
                                aviso_sugestao = (
                                    f"💡 Último treino: **{ultimo_treino_nome}** ({tempo_txt}) "
                                    f"→ Sugestão para hoje: **{sugestao_treino}**"
                                )

                    if aviso_sugestao:
                        st.caption(aviso_sugestao)

                    treino_para_index = treino_ativo_atual or treino_rascunho or sugestao_treino
                    indice_treino_padrao = (
                        list(treinos_disponiveis).index(treino_para_index)
                        if treino_para_index in treinos_disponiveis else 0
                    )
                    selecao_treino = st.selectbox("Selecione o treino:", treinos_disponiveis, index=indice_treino_padrao)

                    def limpar_widgets_treino_sessao():
                        for chave_temporaria in list(st.session_state.keys()):
                            if chave_temporaria.startswith(("carga_serie_", "reps_serie_", "serie_ok_")):
                                del st.session_state[chave_temporaria]
                        st.session_state.ex_index = 0
                        st.session_state.cargas_sessao = {}
                        st.session_state.reps_sessao = {}
                        st.session_state.series_concluidas = {}
                        st.session_state.exercicios_concluidos = []
                        st.session_state.ultimo_salvamento_treino = ''
                        st.session_state.treino_finalizado = False
                        st.session_state.notas_sessao = ""

                    if not treino_ativo_atual:
                        exercicios_preview = meus_treinos[
                            meus_treinos['treino_nome'] == selecao_treino
                        ].reset_index(drop=True)
                        itens_preview = []
                        for idx_preview, row_preview in exercicios_preview.iterrows():
                            nome_preview = html.escape(str(row_preview.get('exercicio', '')).strip())
                            series_valor = pd.to_numeric(row_preview.get('series'), errors='coerce')
                            reps_valor = pd.to_numeric(row_preview.get('reps'), errors='coerce')
                            series_preview = int(series_valor) if pd.notna(series_valor) else 0
                            reps_preview = int(reps_valor) if pd.notna(reps_valor) else 0

                            observacao_valor = row_preview.get('observacoes', '')
                            if pd.isna(observacao_valor) or str(observacao_valor).strip().lower() in ('', 'nan', 'none'):
                                observacao_preview = ''
                            else:
                                observacao_html = html.escape(str(observacao_valor).strip()).replace(chr(13) + chr(10), '<br>').replace(chr(10), '<br>')
                                observacao_preview = f"<div class='workout-preview-observation'>{observacao_html}</div>"

                            itens_preview.append(
                                "<div class='workout-preview-item'>"
                                f"<div class='workout-preview-index'>{idx_preview + 1}</div>"
                                "<div>"
                                f"<div class='workout-preview-name'>{nome_preview}</div>"
                                f"{observacao_preview}"
                                f"<div class='workout-preview-meta'>{series_preview} séries × {reps_preview} reps</div>"
                                "</div></div>"
                            )

                        total_preview = len(exercicios_preview)
                        rotulo_exercicios = "exercício" if total_preview == 1 else "exercícios"
                        st.markdown(
                            "<div class='workout-preview'>"
                            "<div class='workout-preview-header'>"
                            "<span class='workout-preview-title'>Prévia do treino</span>"
                            f"<span class='workout-preview-count'>{total_preview} {rotulo_exercicios}</span>"
                            "</div>"
                            f"{''.join(itens_preview)}"
                            "</div>",
                            unsafe_allow_html=True
                        )

                        st.markdown('<div class="btn-primary">', unsafe_allow_html=True)
                        if st.button("Iniciar treino", key="btn_iniciar_treino", use_container_width=True):
                            limpar_widgets_treino_sessao()
                            st.session_state.treino_ativo = selecao_treino
                            st.session_state.treino_estado_carregado = ''
                            st.rerun()
                        st.markdown('</div>', unsafe_allow_html=True)
                        st.stop()

                    if str(selecao_treino) != str(treino_ativo_atual):
                        st.warning(
                            f"Você tem um treino em andamento: {treino_ativo_atual}. "
                            "Finalize ou descarte esse treino antes de iniciar outro."
                        )
                        selecao_treino = treino_ativo_atual

                    exercicios_df = meus_treinos[meus_treinos['treino_nome'] == selecao_treino].reset_index(drop=True)
                    total_ex = len(exercicios_df)

                    if st.session_state.treino_estado_carregado != str(selecao_treino):
                        limpar_widgets_treino_sessao()
                        st.session_state.treino_ativo = selecao_treino
                        st.session_state.treino_estado_carregado = str(selecao_treino)
                        if rascunho_salvo and treino_rascunho == str(selecao_treino):
                            st.session_state.ex_index = max(0, min(int(rascunho_salvo.get('indice', 0)), total_ex - 1))
                            st.session_state.notas_sessao = str(rascunho_salvo.get('notas', ''))
                            st.session_state.ultimo_salvamento_treino = str(rascunho_salvo.get('salvo_em', ''))
                            st.session_state.exercicios_concluidos = [
                                int(i) for i in rascunho_salvo.get('concluidos', [])
                                if str(i).isdigit() and 0 <= int(i) < total_ex
                            ]
                            cargas_salvas = rascunho_salvo.get('cargas', {})
                            reps_salvas = rascunho_salvo.get('repeticoes', {})
                            for idx, row in exercicios_df.iterrows():
                                nome_chave = str(row['exercicio']).strip().lower()
                                if nome_chave in cargas_salvas:
                                    st.session_state.cargas_sessao[f"carga_{idx}"] = float(cargas_salvas[nome_chave])
                                if nome_chave in reps_salvas:
                                    st.session_state.reps_sessao[f"reps_{idx}"] = int(reps_salvas[nome_chave])
                                series_valor_rascunho = pd.to_numeric(row.get('series'), errors='coerce')
                                total_series_rascunho = max(1, int(series_valor_rascunho)) if pd.notna(series_valor_rascunho) else 1
                                for numero_serie in range(total_series_rascunho):
                                    chave_serie = f"{nome_chave}::serie_{numero_serie}"
                                    if chave_serie in cargas_salvas:
                                        st.session_state.cargas_sessao[f"carga_{idx}_serie_{numero_serie}"] = float(cargas_salvas[chave_serie])
                                    if chave_serie in reps_salvas:
                                        st.session_state.reps_sessao[f"reps_{idx}_serie_{numero_serie}"] = int(reps_salvas[chave_serie])
                                    chave_ok = f"{nome_chave}::ok_{numero_serie}"
                                    if chave_ok in reps_salvas:
                                        st.session_state.series_concluidas[f"ok_{idx}_serie_{numero_serie}"] = bool(int(reps_salvas[chave_ok]) == 1)

                    if rascunho_salvo and treino_rascunho == str(selecao_treino):
                        st.info(
                            f"Treino em andamento retomado: {selecao_treino} · exercício "
                            f"{st.session_state.ex_index + 1} de {total_ex}."
                        )
                    else:
                        st.info(
                            f"Treino em andamento: {selecao_treino} · exercício "
                            f"{st.session_state.ex_index + 1} de {total_ex}."
                        )

                    if st.button("Descartar treino em andamento", key="descartar_rascunho", use_container_width=True):
                        # Remove rascunhos local e remoto antes de liberar outro protocolo.
                        limpar_rascunho_treino(st.session_state.email, limpar_servidor=True)
                        ler_planilha.clear()
                        limpar_widgets_treino_sessao()
                        st.session_state.treino_ativo = None
                        st.session_state.treino_estado_carregado = ''
                        st.session_state.rascunho_servidor_ok = None
                        st.rerun()

                    # Pré-carrega cargas e séries históricas sem misturá-las com a carga editada hoje.
                    cargas_historicas = {}
                    reps_historicas = {}
                    series_historicas = {}
                    historico_ordenado = historico_geral.copy()
                    if not historico_ordenado.empty and 'data' in historico_ordenado.columns:
                        historico_ordenado['_data_dt'] = parse_data_br(historico_ordenado['data'])
                        historico_ordenado = historico_ordenado.sort_values('_data_dt')
                    for idx, row in exercicios_df.iterrows():
                        chave = f"carga_{idx}"
                        carga_ant = 0.0
                        reps_ant = 0
                        series_ant = []
                        if not historico_ordenado.empty:
                            filtro = historico_ordenado[
                                (historico_ordenado['email_aluno'] == st.session_state.email) &
                                (historico_ordenado['exercicio'] == row['exercicio'])
                            ]
                            if not filtro.empty:
                                ultima_linha = filtro.iloc[-1]
                                carga_hist_valor = pd.to_numeric(ultima_linha.get('carga'), errors='coerce')
                                carga_ant = float(carga_hist_valor) if pd.notna(carga_hist_valor) else 0.0
                                reps_hist_valor = pd.to_numeric(ultima_linha.get('reps_realizadas'), errors='coerce')
                                reps_ant = int(reps_hist_valor) if pd.notna(reps_hist_valor) else 0
                                raw_series = ultima_linha.get('series_detalhadas', '')
                                if pd.notna(raw_series) and str(raw_series).strip().startswith('['):
                                    try:
                                        parsed_series = json.loads(str(raw_series))
                                        if isinstance(parsed_series, list):
                                            series_ant = parsed_series
                                    except Exception:
                                        series_ant = []
                        cargas_historicas[chave] = carga_ant
                        reps_historicas[chave] = reps_ant
                        series_historicas[chave] = series_ant
                        if chave not in st.session_state.cargas_sessao:
                            st.session_state.cargas_sessao[chave] = carga_ant
                        for num_s, item_s in enumerate(series_ant):
                            chave_cs = f"{chave}_serie_{num_s}"
                            if chave_cs not in st.session_state.cargas_sessao:
                                c_s = pd.to_numeric(item_s.get('carga'), errors='coerce') if isinstance(item_s, dict) else None
                                if pd.notna(c_s):
                                    st.session_state.cargas_sessao[chave_cs] = float(c_s)
                        reps_chave = f"reps_{idx}"
                        if reps_chave not in st.session_state.reps_sessao:
                            reps_planejadas = pd.to_numeric(row.get('reps'), errors='coerce')
                            st.session_state.reps_sessao[reps_chave] = int(reps_planejadas) if pd.notna(reps_planejadas) else 0

                    def persistir_treino_atual(salvar_servidor=False):
                        cargas_por_exercicio = {}
                        reps_por_exercicio = {}
                        for i, r in exercicios_df.iterrows():
                            nome_chave = str(r['exercicio']).strip().lower()
                            cargas_por_exercicio[nome_chave] = st.session_state.cargas_sessao.get(f"carga_{i}", 0)
                            reps_por_exercicio[nome_chave] = st.session_state.reps_sessao.get(f"reps_{i}", 0)
                            series_valor = pd.to_numeric(r.get('series'), errors='coerce')
                            total_series = max(1, int(series_valor)) if pd.notna(series_valor) else 1
                            for numero_serie in range(total_series):
                                chave_serie = f"{nome_chave}::serie_{numero_serie}"
                                cargas_por_exercicio[chave_serie] = st.session_state.cargas_sessao.get(f"carga_{i}_serie_{numero_serie}", cargas_por_exercicio[nome_chave])
                                reps_por_exercicio[chave_serie] = st.session_state.reps_sessao.get(f"reps_{i}_serie_{numero_serie}", reps_por_exercicio[nome_chave])
                                if st.session_state.series_concluidas.get(f"ok_{i}_serie_{numero_serie}", False):
                                    reps_por_exercicio[f"{nome_chave}::ok_{numero_serie}"] = 1
                        salvar_rascunho_treino(
                            st.session_state.email,
                            selecao_treino,
                            st.session_state.ex_index,
                            cargas_por_exercicio,
                            reps_por_exercicio,
                            st.session_state.exercicios_concluidos,
                            st.session_state.notas_sessao,
                            salvar_servidor=salvar_servidor
                        )

                    if not st.session_state.treino_finalizado:
                        persistir_treino_atual()

                    # ---- TELA DE CONCLUSÃO ----
                    if st.session_state.treino_finalizado:
                        vol_hoje = calcular_volume(exercicios_df, st.session_state.cargas_sessao)
                        vol_ant = volume_anterior(historico_geral, st.session_state.email,
                                                  selecao_treino, exercicios_df)
                        diff_vol = vol_hoje - vol_ant
                        diff_pct = (diff_vol / vol_ant * 100) if vol_ant > 0 else 0

                        recordes = []
                        for idx, row in exercicios_df.iterrows():
                            carga_hoje = st.session_state.cargas_sessao.get(f"carga_{idx}", 0)
                            carga_ant = 0.0
                            if not historico_geral.empty:
                                f2 = historico_geral[
                                    (historico_geral['email_aluno'] == st.session_state.email) &
                                    (historico_geral['exercicio'] == row['exercicio'])
                                ]
                                if not f2.empty:
                                    carga_ant = float(f2['carga'].max())
                            if carga_hoje > carga_ant and carga_ant > 0:
                                recordes.append({
                                    "exercicio": row['exercicio'],
                                    "antes": carga_ant, "depois": carga_hoje,
                                    "diff": carga_hoje - carga_ant
                                })

                        conclusao_emoji = "🏆" if recordes else "✅"
                        conclusao_msg = "Recordes Quebrados!" if recordes else "Treino Concluído!"
                        st.markdown(f"""
                            <div class='conclusao-card'>
                                <div style='font-size:3rem'>{conclusao_emoji}</div>
                                <p class='conclusao-titulo'>{conclusao_msg}</p>
                                <p class='conclusao-sub'>Mais um passo para o seu melhor.</p>
                            </div>
                        """, unsafe_allow_html=True)

                        vol_class = "up" if diff_vol >= 0 else "down"
                        vol_sinal = "+" if diff_vol >= 0 else ""
                        st.markdown(f"""
                            <div class='stat-row'>
                                <div class='stat-box'>
                                    <div class='stat-val'>{vol_hoje:,.0f}</div>
                                    <div class='stat-lbl'>Volume Total (kg)</div>
                                </div>
                                <div class='stat-box'>
                                    <div class='stat-val {vol_class}'>{vol_sinal}{diff_pct:.1f}%</div>
                                    <div class='stat-lbl'>vs Treino Anterior</div>
                                </div>
                                <div class='stat-box'>
                                    <div class='stat-val'>{total_ex}</div>
                                    <div class='stat-lbl'>Exercícios</div>
                                </div>
                            </div>
                        """, unsafe_allow_html=True)

                        if recordes:
                            st.markdown(
                                "<p style='color:#F9C03D;font-family:Inter;font-size:11px;letter-spacing:2px;text-align:center;text-transform:uppercase;margin:16px 0 8px;'>🔥 PRs Quebrados Hoje</p>",
                                unsafe_allow_html=True
                            )
                            badges = "".join([
                                f"<div class='record-badge'>{r['exercicio']}<br>"
                                f"<span>{r['antes']:.1f} → {r['depois']:.1f} kg (+{r['diff']:.1f})</span></div>"
                                for r in recordes
                            ])
                            st.markdown(badges, unsafe_allow_html=True)

                        st.markdown("<br>", unsafe_allow_html=True)
                        st.markdown('<div class="btn-primary">', unsafe_allow_html=True)
                        if st.button("+ Novo Treino", use_container_width=True):
                            limpar_widgets_treino_sessao()
                            st.session_state.treino_ativo = None
                            st.session_state.treino_estado_carregado = ''
                            limpar_rascunho_treino(st.session_state.email, limpar_servidor=True)
                            ler_planilha.clear()
                            st.rerun()
                        st.markdown('</div>', unsafe_allow_html=True)

                    # ---- FLUXO PASSO A PASSO ----
                    else:
                        idx_atual = st.session_state.ex_index
                        row = exercicios_df.iloc[idx_atual]
                        exercicio_nome_html = html.escape(str(row['exercicio']))
                        treino_nome_html = html.escape(str(selecao_treino))
                        observacao_valor = row.get('observacoes', '')
                        if pd.isna(observacao_valor) or str(observacao_valor).strip().lower() in ('', 'nan', 'none'):
                            observacao_bloco = ''
                        else:
                            observacao_html = html.escape(str(observacao_valor).strip()).replace(chr(13) + chr(10), '<br>').replace(chr(10), '<br>')
                            observacao_bloco = f"<p class='ex-observacao'>{observacao_html}</p>"
                        chave = f"carga_{idx_atual}"
                        carga_atual = st.session_state.cargas_sessao[chave]
                        ultima_carga_historica = cargas_historicas.get(chave, 0.0)
                        ultima_reps_historica = reps_historicas.get(chave, 0)
                        ultimas_series_hist = series_historicas.get(chave, [])

                        concluidos_unicos = sorted(set(st.session_state.exercicios_concluidos))
                        pct = int((len(concluidos_unicos) / total_ex) * 100)
                        st.markdown(f"""
                            <div class='session-strip'>
                                <span class='session-strip-title'>{treino_nome_html}</span>
                                <span class='session-strip-detail'>{idx_atual + 1}/{total_ex} exercícios</span>
                            </div>
                            <div class='progress-bar-bg'>
                                <div class='progress-bar-fill' style='width:{pct}%;'></div>
                            </div>
                            <p class='progress-label'>Exercício {idx_atual + 1} de {total_ex} · {len(concluidos_unicos)} concluído(s)</p>
                        """, unsafe_allow_html=True)

                        if total_ex > 1:
                            opcoes_nav_ex = [
                                f"{'✅' if i in concluidos_unicos else ('▶️' if i == idx_atual else '⬜')} {i + 1}. {ex_r['exercicio']}"
                                for i, ex_r in exercicios_df.iterrows()
                            ]
                            idx_escolhido = st.selectbox(
                                "Ir para exercício (trocar ordem):",
                                list(range(total_ex)),
                                index=idx_atual,
                                format_func=lambda i: opcoes_nav_ex[i],
                                key=f"nav_exercicio_{idx_atual}_{len(concluidos_unicos)}"
                            )
                            if idx_escolhido != idx_atual:
                                st.session_state.ex_index = int(idx_escolhido)
                                persistir_treino_atual(salvar_servidor=True)
                                st.rerun()

                        series = int(float(row['series'])) if pd.notnull(row.get('series')) else 0
                        reps   = int(float(row['reps']))   if pd.notnull(row.get('reps'))   else 0

                        if ultimas_series_hist:
                            partes_hist = []
                            for num_s, item_s in enumerate(ultimas_series_hist):
                                if isinstance(item_s, dict):
                                    c_s = pd.to_numeric(item_s.get('carga'), errors='coerce')
                                    r_s = pd.to_numeric(item_s.get('reps'), errors='coerce')
                                    c_txt = _formatar_numero_br(c_s) if pd.notna(c_s) else "0"
                                    r_txt = str(int(r_s)) if pd.notna(r_s) else "0"
                                    partes_hist.append(f"S{num_s + 1} {c_txt}kg×{r_txt}")
                            texto_ultima_sessao = "Última sessão: " + " · ".join(partes_hist) if partes_hist else f"Última carga: {ultima_carga_historica:.1f} kg"
                        elif ultima_carga_historica > 0 and ultima_reps_historica > 0:
                            texto_ultima_sessao = f"Última sessão: {_formatar_numero_br(ultima_carga_historica)} kg × {ultima_reps_historica} reps"
                        elif ultima_carga_historica > 0:
                            texto_ultima_sessao = f"Última carga: {_formatar_numero_br(ultima_carga_historica)} kg"
                        else:
                            texto_ultima_sessao = "Sem registro anterior"

                        st.markdown(f"""
                            <div class='ex-card'>
                                <p class='ex-label'>{treino_nome_html}</p>
                                <p class='ex-name'>{exercicio_nome_html}</p>{observacao_bloco}<p class='ex-meta'>{series} SÉRIES × {reps} REPS</p>
                                <p class='ex-pr'>{html.escape(texto_ultima_sessao)}</p>
                            </div>
                        """, unsafe_allow_html=True)

                        video_url = row.get('video_url', '')
                        if pd.notnull(video_url) and str(video_url).startswith('http'):
                            embed = video_url.split('?')[0].replace('/view', '/preview').replace('/edit', '/preview')
                            with st.expander("🎬 Ver Execução"):
                                st.components.v1.html(f'<div style="position:relative;width:100%;padding-top:56.25%;overflow:hidden;border-radius:12px;background:#111;"><iframe src="{embed}" style="position:absolute;inset:0;width:100%;height:100%;border:0;" allowfullscreen></iframe></div>', height=260)


                        st.markdown("<p class='series-entry-title'>REGISTRE CADA SÉRIE</p>", unsafe_allow_html=True)
                        st.markdown("<div class='series-entry-head'><span>#</span><span>CARGA</span><span>REPS</span><span>✓</span></div>", unsafe_allow_html=True)
                        cargas_registradas, reps_registradas = [], []
                        houve_alteracao_serie = False
                        total_series_ex = max(1, series)
                        for numero_serie in range(total_series_ex):
                            chave_carga_serie = f"carga_{idx_atual}_serie_{numero_serie}"
                            chave_reps_serie = f"reps_{idx_atual}_serie_{numero_serie}"
                            chave_ok_serie = f"ok_{idx_atual}_serie_{numero_serie}"
                            carga_serie_atual = float(st.session_state.cargas_sessao.get(chave_carga_serie, carga_atual))
                            reps_serie_atual = int(st.session_state.reps_sessao.get(chave_reps_serie, reps))
                            ok_serie_atual = bool(st.session_state.series_concluidas.get(chave_ok_serie, False))
                            coluna_numero, coluna_carga, coluna_reps, coluna_ok = st.columns([0.32, 1, 0.9, 0.36])
                            with coluna_numero:
                                st.markdown(f"<div class='series-number'>{numero_serie + 1}</div>", unsafe_allow_html=True)
                            with coluna_carga:
                                carga_serie = st.number_input(
                                    f"Carga da série {numero_serie + 1} (kg)", min_value=0.0, value=carga_serie_atual,
                                    step=0.5, format="%.1f", key=f"carga_serie_{idx_atual}_{numero_serie}", label_visibility="collapsed"
                                )
                            with coluna_reps:
                                reps_serie = st.number_input(
                                    f"Repetições da série {numero_serie + 1}", min_value=0, value=reps_serie_atual,
                                    step=1, key=f"reps_serie_{idx_atual}_{numero_serie}", label_visibility="collapsed"
                                )
                            with coluna_ok:
                                st.markdown("<div style='height:8px'></div>", unsafe_allow_html=True)
                                serie_ok = st.checkbox(
                                    f"Concluir série {numero_serie + 1}",
                                    value=ok_serie_atual,
                                    key=f"serie_ok_{idx_atual}_{numero_serie}",
                                    label_visibility="collapsed"
                                )
                            if (
                                float(carga_serie) != carga_serie_atual
                                or int(reps_serie) != reps_serie_atual
                                or bool(serie_ok) != ok_serie_atual
                            ):
                                houve_alteracao_serie = True
                            st.session_state.cargas_sessao[chave_carga_serie] = float(carga_serie)
                            st.session_state.reps_sessao[chave_reps_serie] = int(reps_serie)
                            st.session_state.series_concluidas[chave_ok_serie] = bool(serie_ok)
                            cargas_registradas.append(float(carga_serie))
                            reps_registradas.append(int(reps_serie))

                        if total_series_ex > 1:
                            if st.button(
                                "📋 Repetir carga da série 1 nas demais",
                                key=f"btn_repetir_s1_{idx_atual}",
                                use_container_width=True
                            ):
                                carga_s1 = float(st.session_state.cargas_sessao.get(f"carga_{idx_atual}_serie_0", 0.0))
                                for num_s in range(1, total_series_ex):
                                    st.session_state.cargas_sessao[f"carga_{idx_atual}_serie_{num_s}"] = carga_s1
                                    st.session_state.pop(f"carga_serie_{idx_atual}_{num_s}", None)
                                st.session_state.cargas_sessao[chave] = max(carga_s1, st.session_state.cargas_sessao.get(chave, 0.0))
                                persistir_treino_atual(salvar_servidor=False)
                                st.rerun()

                        # A carga-resumo preserva os relatórios já existentes; o detalhe vai para a planilha.
                        st.session_state.cargas_sessao[chave] = max(cargas_registradas, default=0.0)
                        st.session_state.reps_sessao[f"reps_{idx_atual}"] = max(reps_registradas, default=0)
                        if houve_alteracao_serie:
                            persistir_treino_atual(salvar_servidor=False)

                        if st.session_state.ultimo_salvamento_treino:
                            st.caption(f"Rascunho salvo às {st.session_state.ultimo_salvamento_treino} (sincroniza na nuvem ao avançar)")
                        if st.session_state.rascunho_servidor_ok is False:
                            st.warning(
                                "O treino está salvo neste aparelho, mas a aba 'treinos_em_andamento' "
                                "ainda não está disponível na planilha."
                            )

                        timer_id = f"timer_{idx_atual}"
                        timer_storage_key = f"jv_timer_{st.session_state.email}_{selecao_treino}_{idx_atual}"
                        timer_storage_js = json.dumps(timer_storage_key)
                        st.components.v1.html(f"""
                            <style>
                                * {{ box-sizing: border-box; }}
                                body {{ margin: 0; background: transparent; font-family: Inter, Arial, sans-serif; }}
                                .timer-card {{
                                    background: #151515;
                                    border: 1px solid rgba(255,255,255,.08);
                                    border-radius: 10px;
                                    padding: 10px 12px;
                                    color: #fff;
                                }}
                                .timer-top {{
                                    display: flex;
                                    align-items: center;
                                    justify-content: space-between;
                                    margin-bottom: 8px;
                                }}
                                .timer-label {{
                                    color: #999;
                                    font-size: 10px;
                                    font-weight: 700;
                                    letter-spacing: 1.5px;
                                }}
                                .timer-display {{
                                    color: #f9c03d;
                                    font-size: 20px;
                                    font-weight: 800;
                                    line-height: 1;
                                    font-variant-numeric: tabular-nums;
                                }}
                                .timer-grid {{ display: grid; grid-template-columns: repeat(3, 1fr); gap: 6px; }}
                                .timer-btn {{
                                    min-height: 36px;
                                    border: 1px solid rgba(249,192,61,.42);
                                    border-radius: 6px;
                                    background: rgba(249,192,61,.06);
                                    color: #f9c03d;
                                    font-size: 12px;
                                    font-weight: 700;
                                    cursor: pointer;
                                    transition: background .15s ease, color .15s ease, transform .1s ease;
                                }}
                                .timer-btn:hover, .timer-btn:focus {{
                                    background: #f9c03d;
                                    color: #111;
                                    outline: none;
                                }}
                                .timer-btn:active {{ transform: scale(.97); }}
                                .timer-free {{
                                    border-color: rgba(123,216,143,.42);
                                    background: rgba(123,216,143,.08);
                                    color: #7bd88f;
                                }}
                                .timer-free:hover, .timer-free:focus {{ background: #7bd88f; color: #111; }}
                                .timer-stop {{
                                    border-color: rgba(255,255,255,.15);
                                    background: #202020;
                                    color: #ddd;
                                }}
                                .timer-stop:hover, .timer-stop:focus {{ background: #2b2b2b; color: #fff; }}
                            </style>
                            <div class="timer-card">
                                <div class="timer-top">
                                    <span class="timer-label">⏱ CRONÔMETRO DE DESCANSO</span>
                                    <span id="{timer_id}_display" class="timer-display">00:00</span>
                                </div>
                                <div class="timer-grid">
                                    <button class="timer-btn" onclick="startCountdown(30)">30s</button>
                                    <button class="timer-btn" onclick="startCountdown(60)">60s</button>
                                    <button class="timer-btn" onclick="startCountdown(90)">90s</button>
                                    <button class="timer-btn" onclick="startCountdown(120)">120s</button>
                                    <button class="timer-btn timer-free" onclick="startStopwatch()">Livre</button>
                                    <button class="timer-btn timer-stop" onclick="stopTimer(true)">Parar</button>
                                </div>
                            </div>
                            <script>
                                const storageKey = {timer_storage_js};
                                const display = document.getElementById('{timer_id}_display');
                                let intervalId = null;

                                function formatSeconds(totalSec) {{
                                    const safe = Math.max(0, Math.floor(totalSec));
                                    const min = String(Math.floor(safe / 60)).padStart(2, '0');
                                    const sec = String(safe % 60).padStart(2, '0');
                                    return `${{min}}:${{sec}}`;
                                }}

                                function playChime() {{
                                    try {{
                                        const AudioCtx = window.AudioContext || window.webkitAudioContext;
                                        if (!AudioCtx) return;
                                        const ctx = new AudioCtx();
                                        [0, 0.18].forEach((delay) => {{
                                            const osc = ctx.createOscillator();
                                            const gain = ctx.createGain();
                                            osc.type = 'sine';
                                            osc.frequency.value = 880;
                                            gain.gain.setValueAtTime(0.14, ctx.currentTime + delay);
                                            gain.gain.exponentialRampToValueAtTime(0.001, ctx.currentTime + delay + 0.14);
                                            osc.connect(gain);
                                            gain.connect(ctx.destination);
                                            osc.start(ctx.currentTime + delay);
                                            osc.stop(ctx.currentTime + delay + 0.14);
                                        }});
                                    }} catch (e) {{}}
                                }}

                                function saveState(state) {{
                                    try {{
                                        if (state) localStorage.setItem(storageKey, JSON.stringify(state));
                                        else localStorage.removeItem(storageKey);
                                    }} catch (e) {{}}
                                }}

                                function loadState() {{
                                    try {{
                                        const raw = localStorage.getItem(storageKey);
                                        return raw ? JSON.parse(raw) : null;
                                    }} catch (e) {{ return null; }}
                                }}

                                function stopTimer(resetDisplay) {{
                                    if (intervalId) clearInterval(intervalId);
                                    intervalId = null;
                                    saveState(null);
                                    if (resetDisplay) {{
                                        display.style.fontSize = '20px';
                                        display.style.color = '#f9c03d';
                                        display.textContent = '00:00';
                                    }}
                                }}

                                function tick(state) {{
                                    if (state.mode === 'countdown') {{
                                        const remaining = Math.ceil((state.targetAt - Date.now()) / 1000);
                                        if (remaining <= 0) {{
                                            stopTimer(false);
                                            display.textContent = 'CONCLUÍDO!';
                                            display.style.fontSize = '15px';
                                            display.style.color = '#7bd88f';
                                            playChime();
                                            if (navigator.vibrate) navigator.vibrate([200, 100, 200]);
                                            return;
                                        }}
                                        display.style.fontSize = '20px';
                                        display.style.color = '#f9c03d';
                                        display.textContent = formatSeconds(remaining);
                                    }} else if (state.mode === 'stopwatch') {{
                                        const elapsed = Math.floor((Date.now() - state.startedAt) / 1000);
                                        display.style.fontSize = '20px';
                                        display.style.color = '#7bd88f';
                                        display.textContent = formatSeconds(elapsed);
                                    }}
                                }}

                                function runState(state) {{
                                    if (intervalId) clearInterval(intervalId);
                                    saveState(state);
                                    tick(state);
                                    intervalId = setInterval(() => tick(state), 250);
                                }}

                                function startCountdown(seconds) {{
                                    runState({{ mode: 'countdown', targetAt: Date.now() + seconds * 1000 }});
                                }}

                                function startStopwatch() {{
                                    runState({{ mode: 'stopwatch', startedAt: Date.now() }});
                                }}

                                const saved = loadState();
                                if (saved) runState(saved);
                            </script>
                        """, height=142)

                        concluidos_ao_finalizar = set(st.session_state.exercicios_concluidos) | {idx_atual}
                        pendentes = [i for i in range(total_ex) if i not in concluidos_ao_finalizar]
                        pronto_para_finalizar = (idx_atual == total_ex - 1) or (len(pendentes) == 0)

                        if pronto_para_finalizar:
                            notas = st.text_area(
                                "💬 Feedback do Atleta (opcional)",
                                value=st.session_state.notas_sessao,
                                placeholder="Como foi o treino? Alguma dor, cansaço, observação...",
                                key="notas_final"
                            )
                            st.session_state.notas_sessao = notas
                            persistir_treino_atual()
                            confirmar_incompleto = True
                            if pendentes:
                                st.warning(f"Há {len(pendentes)} exercício(s) não concluído(s).")
                                if st.button(
                                    f"↩️ Ir para exercício pendente ({pendentes[0] + 1}. {exercicios_df.iloc[pendentes[0]]['exercicio']})",
                                    key="btn_ir_pendente",
                                    use_container_width=True
                                ):
                                    st.session_state.ex_index = int(pendentes[0])
                                    persistir_treino_atual(salvar_servidor=True)
                                    st.rerun()
                                confirmar_incompleto = st.checkbox(
                                    "Finalizar mesmo assim",
                                    key="confirmar_treino_incompleto"
                                )
                            col_ant, col_fin = st.columns(2)
                            with col_ant:
                                if st.button(
                                    "← Anterior",
                                    key="btn_ant_final",
                                    use_container_width=True,
                                    disabled=(idx_atual <= 0)
                                ):
                                    st.session_state.ex_index -= 1
                                    persistir_treino_atual(salvar_servidor=True)
                                    st.rerun()
                            with col_fin:
                                st.markdown('<div class="btn-primary">', unsafe_allow_html=True)
                                if st.button(
                                    "FINALIZAR TREINO ✓",
                                    key="btn_finalizar",
                                    use_container_width=True,
                                    disabled=not confirmar_incompleto
                                ):
                                    if idx_atual not in st.session_state.exercicios_concluidos:
                                        st.session_state.exercicios_concluidos.append(idx_atual)
                                    lista = []
                                    for i, r in exercicios_df.iterrows():
                                        lista.append({
                                            "data": agora_brasilia().strftime("%d/%m/%Y %H:%M:%S"),
                                            "email_aluno": st.session_state.email,
                                            "treino": selecao_treino,
                                            "exercicio": r['exercicio'],
                                            "carga": st.session_state.cargas_sessao.get(f"carga_{i}", 0),
                                            "reps_realizadas": st.session_state.reps_sessao.get(f"reps_{i}", 0),
                                            "series_detalhadas": json.dumps([
                                                {"serie": numero_serie + 1, "carga": st.session_state.cargas_sessao.get(f"carga_{i}_serie_{numero_serie}", 0), "reps": st.session_state.reps_sessao.get(f"reps_{i}_serie_{numero_serie}", 0)}
                                                for numero_serie in range(max(1, int(pd.to_numeric(r.get('series'), errors='coerce'))) if pd.notna(pd.to_numeric(r.get('series'), errors='coerce')) else 1)
                                            ], ensure_ascii=False),
                                            "comentario": st.session_state.notas_sessao
                                        })
                                    df_envio = pd.DataFrame(lista)
                                    existente = ler_sem_cache("registros")
                                    conn.update(worksheet="registros", data=pd.concat([existente, df_envio], ignore_index=True))
                                    ler_planilha.clear()
                                    limpar_rascunho_treino(st.session_state.email, limpar_servidor=True)
                                    st.session_state.treino_finalizado = True
                                    st.rerun()
                                st.markdown('</div>', unsafe_allow_html=True)
                        else:
                            col_ant, col_prox = st.columns(2)
                            with col_ant:
                                if idx_atual > 0:
                                    if st.button("← Anterior", key=f"btn_ant_{idx_atual}", use_container_width=True):
                                        st.session_state.ex_index -= 1
                                        persistir_treino_atual(salvar_servidor=True)
                                        st.rerun()
                                else:
                                    st.button("← Anterior", key=f"btn_ant_{idx_atual}", use_container_width=True, disabled=True)
                            with col_prox:
                                st.markdown('<div class="btn-primary">', unsafe_allow_html=True)
                                if st.button("Concluir exercício →", key=f"btn_prox_{idx_atual}", use_container_width=True):
                                    if idx_atual not in st.session_state.exercicios_concluidos:
                                        st.session_state.exercicios_concluidos.append(idx_atual)
                                    proximos_pendentes = [i for i in pendentes if i > idx_atual] + [i for i in pendentes if i < idx_atual]
                                    st.session_state.ex_index = proximos_pendentes[0] if proximos_pendentes else min(total_ex - 1, idx_atual + 1)
                                    persistir_treino_atual(salvar_servidor=True)
                                    st.rerun()
                                st.markdown('</div>', unsafe_allow_html=True)

            except Exception as e:
                st.error(f"Erro: {e}")