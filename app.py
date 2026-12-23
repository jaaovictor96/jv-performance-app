import streamlit as st
from streamlit_gsheets import GSheetsConnection
import pandas as pd
from datetime import datetime, timedelta, date
from zoneinfo import ZoneInfo
import plotly.express as px
import time
import base64
import difflib
import json
import re
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
try:
    import extra_streamlit_components as stx
except ModuleNotFoundError:
    stx = None
import html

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

def erro_quota_google(exc) -> bool:
    mensagem = str(exc).lower()
    return "429" in mensagem or "resource_exhausted" in mensagem or "quota exceeded" in mensagem

@st.cache_data(ttl=60, show_spinner=False)
def ler_planilha(worksheet: str):
    # Falhas pontuais do Google Sheets são comuns; tenta novamente antes de propagar o erro.
    ultimo_erro = None
    for tentativa in range(3):
        try:
            return conn.read(worksheet=worksheet, ttl=0)
        except Exception as erro:
            ultimo_erro = erro
            if tentativa < 2:
                time.sleep(0.8 * (tentativa + 1))
    raise ultimo_erro

def ler_sem_cache(worksheet: str):
    # Mantido por compatibilidade: todas as seções compartilham a mesma leitura.
    return ler_planilha(worksheet)


def acesso_aluno_ativo(valor) -> bool:
    # Valores vazios preservam o acesso de planilhas já existentes.
    if valor is None or pd.isna(valor):
        return True
    if isinstance(valor, (int, float)) and not isinstance(valor, bool):
        return float(valor) != 0
    texto = str(valor).strip().lower()
    if texto in ("", "nan", "none"):
        return True
    return texto not in ("false", "0", "0.0", "não", "nao", "inativo", "desativado")


# --- MONTADOR DE TREINOS ---
COLUNAS_BIBLIOTECA_EXERCICIOS = [
    "exercicio", "grupo_muscular", "equipamento", "video_url", "instrucoes"
]
COLUNAS_MODELOS_TREINO = [
    "modelo_nome", "treino_nome", "ordem", "exercicio", "series", "reps",
    "observacoes", "video_url", "criado_em"
]
COLUNAS_HISTORICO_PROTOCOLOS = [
    "email_aluno", "nome_aluno", "treino_nome", "versao", "acao", "registrado_em",
    "ordem", "exercicio", "series", "reps", "observacoes", "video_url"
]
COLUNAS_EDITOR_TREINO = [
    "ordem", "exercicio", "series", "reps", "observacoes", "video_url"
]


def dataframe_com_colunas(df, colunas):
    # Garante a estrutura usada pelo montador, inclusive em abas antigas.
    if df is None:
        df = pd.DataFrame()
    resultado = df.copy()
    for coluna in colunas:
        if coluna not in resultado.columns:
            resultado[coluna] = ""
    return resultado


def ler_aba_opcional(worksheet, colunas):
    try:
        return dataframe_com_colunas(ler_sem_cache(worksheet), colunas)
    except Exception:
        return pd.DataFrame(columns=colunas)


def normalizar_editor_treino(df):
    df_editor = dataframe_com_colunas(df, COLUNAS_EDITOR_TREINO)[COLUNAS_EDITOR_TREINO].copy()
    if df_editor.empty:
        return pd.DataFrame({
            "ordem": pd.Series(dtype="int64"),
            "exercicio": pd.Series(dtype="object"),
            "series": pd.Series(dtype="int64"),
            "reps": pd.Series(dtype="int64"),
            "observacoes": pd.Series(dtype="object"),
            "video_url": pd.Series(dtype="object"),
        })

    df_editor["exercicio"] = df_editor["exercicio"].fillna("").astype(str).str.strip()
    df_editor = df_editor[df_editor["exercicio"] != ""].copy()
    for coluna in ("series", "reps", "ordem"):
        df_editor[coluna] = pd.to_numeric(df_editor[coluna], errors="coerce")
    ordem_padrao = pd.Series(range(1, len(df_editor) + 1), index=df_editor.index)
    df_editor["ordem"] = df_editor["ordem"].where(df_editor["ordem"].notna(), ordem_padrao).astype(int)
    df_editor["series"] = df_editor["series"].fillna(0).astype(int)
    df_editor["reps"] = df_editor["reps"].fillna(0).astype(int)
    df_editor["observacoes"] = df_editor["observacoes"].fillna("").astype(str).str.strip()
    df_editor["video_url"] = df_editor["video_url"].fillna("").astype(str).str.strip()
    return df_editor.sort_values(["ordem", "exercicio"], kind="stable").reset_index(drop=True)


def preparar_exercicios_editor(df):
    base = dataframe_com_colunas(df, COLUNAS_EDITOR_TREINO)
    if "ordem" not in df.columns or pd.to_numeric(base["ordem"], errors="coerce").isna().all():
        base["ordem"] = range(1, len(base) + 1)
    return normalizar_editor_treino(base)


def preparar_catalogo_exercicios(df_treinos, df_biblioteca):
    origem_treinos = dataframe_com_colunas(df_treinos, ["exercicio", "video_url"])[["exercicio", "video_url"]].copy()
    origem_treinos["grupo_muscular"] = ""
    origem_treinos["equipamento"] = ""
    origem_treinos["instrucoes"] = ""
    origem_biblioteca = dataframe_com_colunas(
        df_biblioteca, COLUNAS_BIBLIOTECA_EXERCICIOS
    )[COLUNAS_BIBLIOTECA_EXERCICIOS].copy()
    catalogo = pd.concat([origem_biblioteca, origem_treinos], ignore_index=True)
    if catalogo.empty:
        return pd.DataFrame(columns=COLUNAS_BIBLIOTECA_EXERCICIOS)
    catalogo["exercicio"] = catalogo["exercicio"].fillna("").astype(str).str.strip()
    catalogo["video_url"] = catalogo["video_url"].fillna("").astype(str).str.strip()
    catalogo = catalogo[catalogo["exercicio"] != ""].copy()
    catalogo["_chave"] = catalogo["exercicio"].str.lower()
    videos_validos = (
        catalogo[catalogo["video_url"] != ""]
        .drop_duplicates("_chave", keep="first")
        .set_index("_chave")["video_url"]
        .to_dict()
    )
    catalogo = catalogo.drop_duplicates("_chave", keep="first").copy()
    catalogo["video_url"] = catalogo.apply(
        lambda r: r["video_url"] or videos_validos.get(r["_chave"], ""),
        axis=1,
    )
    catalogo = catalogo.drop(columns="_chave")
    return catalogo.sort_values("exercicio", key=lambda s: s.str.lower()).reset_index(drop=True)


def extrair_id_pasta_drive(valor: str) -> str:
    texto = str(valor or "").strip()
    if not texto:
        return ""
    for padrao in (
        r"/folders/([a-zA-Z0-9_-]+)",
        r"[?&]id=([a-zA-Z0-9_-]+)",
        r"^([a-zA-Z0-9_-]{15,})$",
    ):
        match = re.search(padrao, texto)
        if match:
            return match.group(1)
    return ""


def _obter_token_google_drive():
    try:
        cfg_raw = st.secrets["connections"]["gsheets"]
        cfg = {k: cfg_raw[k] for k in cfg_raw}
    except Exception as exc:
        raise RuntimeError(
            "Credenciais [connections.gsheets] não encontradas em secrets.toml."
        ) from exc

    client_email = str(cfg.get("client_email", "")).strip()
    private_key = str(cfg.get("private_key", "")).replace("\\n", "\n").strip()
    if not client_email or not private_key:
        raise RuntimeError(
            "O [connections.gsheets] precisa ter 'client_email' e 'private_key' de uma Conta de Serviço."
        )

    try:
        from google.auth.transport.requests import Request as GoogleAuthRequest
        from google.oauth2.service_account import Credentials
    except ImportError as exc:
        raise RuntimeError(
            "Biblioteca google-auth não disponível neste ambiente."
        ) from exc

    info = {
        "type": cfg.get("type", "service_account"),
        "project_id": cfg.get("project_id", ""),
        "private_key_id": cfg.get("private_key_id", ""),
        "private_key": private_key,
        "client_email": client_email,
        "client_id": cfg.get("client_id", ""),
        "auth_uri": cfg.get("auth_uri", "https://accounts.google.com/o/oauth2/auth"),
        "token_uri": cfg.get("token_uri", "https://oauth2.googleapis.com/token"),
        "auth_provider_x509_cert_url": cfg.get(
            "auth_provider_x509_cert_url", "https://www.googleapis.com/oauth2/v1/certs"
        ),
        "client_x509_cert_url": cfg.get("client_x509_cert_url", ""),
    }
    creds = Credentials.from_service_account_info(
        info, scopes=["https://www.googleapis.com/auth/drive.readonly"]
    )
    creds.refresh(GoogleAuthRequest())
    return creds.token, client_email


def listar_videos_pasta_drive(pasta_id_ou_url: str, max_pastas: int = 50):
    pasta_id = extrair_id_pasta_drive(pasta_id_ou_url)
    if not pasta_id:
        raise ValueError("Informe um link ou ID válido de pasta do Google Drive.")

    token, client_email = _obter_token_google_drive()
    extensoes_video = (".mp4", ".mov", ".avi", ".mkv", ".webm", ".m4v")
    fila = [(pasta_id, "")]
    visitadas = set()
    videos = []

    while fila and len(visitadas) < max_pastas:
        atual_id, grupo_atual = fila.pop(0)
        if atual_id in visitadas:
            continue
        visitadas.add(atual_id)

        page_token = None
        while True:
            params = {
                "q": f"'{atual_id}' in parents and trashed = false",
                "fields": "nextPageToken,files(id,name,mimeType)",
                "pageSize": "200",
                "supportsAllDrives": "true",
                "includeItemsFromAllDrives": "true",
            }
            if page_token:
                params["pageToken"] = page_token
            url = "https://www.googleapis.com/drive/v3/files?" + urllib.parse.urlencode(params)
            req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"})
            try:
                with urllib.request.urlopen(req, timeout=20) as resp:
                    dados = json.loads(resp.read().decode("utf-8"))
            except urllib.error.HTTPError as err:
                corpo = err.read().decode("utf-8", errors="ignore")
                if err.code == 403 and ("accessNotConfigured" in corpo or "has not been used" in corpo):
                    raise RuntimeError(
                        "A Google Drive API ainda não está ativada no seu projeto do Google Cloud."
                    ) from err
                if err.code in (403, 404):
                    raise RuntimeError(
                        f"Sem acesso à pasta no Drive. Compartilhe a pasta com {client_email} (Leitor)."
                    ) from err
                raise RuntimeError(f"Erro ao consultar Google Drive ({err.code}): {corpo[:200]}") from err

            for item in dados.get("files", []):
                fid = str(item.get("id", "")).strip()
                fname = str(item.get("name", "")).strip()
                mime = str(item.get("mimeType", "")).strip().lower()
                if not fid or not fname:
                    continue
                if mime == "application/vnd.google-apps.folder":
                    fila.append((fid, fname))
                elif mime.startswith("video/") or fname.lower().endswith(extensoes_video):
                    nome_sem_ext = re.sub(r"\.[^.]{2,5}$", "", fname).strip()
                    nome_limpo = re.sub(r"^\d+\s*[-._)]\s*", "", nome_sem_ext).strip() or nome_sem_ext
                    videos.append({
                        "id": fid,
                        "nome_arquivo": fname,
                        "nome_limpo": nome_limpo,
                        "grupo_muscular": grupo_atual,
                        "video_url": f"https://drive.google.com/file/d/{fid}/view",
                    })

            page_token = dados.get("nextPageToken")
            if not page_token:
                break

    return videos, client_email


def _normalizar_nome_exercicio(texto: str) -> str:
    sem_ext = re.sub(r"\.[^.]{2,5}$", "", str(texto or "").strip())
    sem_num = re.sub(r"^\d+\s*[-._)]\s*", "", sem_ext)
    sem_acento = unicodedata.normalize("NFKD", sem_num).encode("ascii", "ignore").decode("ascii")
    limpo = re.sub(r"[^a-z0-9]+", " ", sem_acento.lower()).strip()
    return re.sub(r"\s+", " ", limpo)


def _calcular_similaridade_exercicio(nome_a: str, nome_b: str) -> float:
    na = _normalizar_nome_exercicio(nome_a)
    nb = _normalizar_nome_exercicio(nome_b)
    if not na or not nb:
        return 0.0
    if na == nb:
        return 1.0
    ratio = difflib.SequenceMatcher(None, na, nb).ratio()
    tokens_a = set(na.split())
    tokens_b = set(nb.split())
    if tokens_a and tokens_b and (tokens_a.issubset(tokens_b) or tokens_b.issubset(tokens_a)):
        cobertura = min(len(tokens_a), len(tokens_b)) / max(len(tokens_a), len(tokens_b))
        ratio = max(ratio, 0.72 + 0.25 * cobertura)
    return ratio


def _sugerir_vinculos_drive(videos_drive, df_biblioteca, df_treinos=None):
    existentes = {}
    if df_biblioteca is not None and not df_biblioteca.empty:
        for _, r in dataframe_com_colunas(df_biblioteca, COLUNAS_BIBLIOTECA_EXERCICIOS).iterrows():
            nome = str(r.get("exercicio", "")).strip()
            if nome:
                existentes[nome.lower()] = {
                    "exercicio": nome,
                    "grupo_muscular": str(r.get("grupo_muscular", "")).strip(),
                }
    if df_treinos is not None and not df_treinos.empty and "exercicio" in df_treinos.columns:
        for nome_raw in df_treinos["exercicio"].dropna().astype(str):
            nome = nome_raw.strip()
            if nome and nome.lower() not in existentes:
                existentes[nome.lower()] = {"exercicio": nome, "grupo_muscular": ""}

    lista_existentes = list(existentes.values())
    linhas = []
    for vid in videos_drive:
        melhor_ex = None
        melhor_score = 0.0
        for ex in lista_existentes:
            score = _calcular_similaridade_exercicio(ex["exercicio"], vid["nome_limpo"])
            if score > melhor_score:
                melhor_score = score
                melhor_ex = ex

        if melhor_ex is not None and melhor_score >= 0.72:
            nome_destino = melhor_ex["exercicio"]
            grupo_destino = melhor_ex["grupo_muscular"] or vid.get("grupo_muscular", "")
            rotulo = "Exata" if melhor_score >= 0.999 else f"{int(round(melhor_score * 100))}%"
        else:
            nome_destino = vid["nome_limpo"]
            grupo_destino = vid.get("grupo_muscular", "")
            rotulo = "Novo da pasta"

        linhas.append({
            "incluir": True,
            "exercicio": nome_destino,
            "grupo_muscular": grupo_destino,
            "arquivo_drive": vid["nome_arquivo"],
            "correspondencia": rotulo,
            "video_url": vid["video_url"],
        })

    df_res = pd.DataFrame(linhas)
    if not df_res.empty:
        df_res = df_res.sort_values(["correspondencia", "exercicio"], kind="stable").reset_index(drop=True)
    return df_res


def preparar_sugestoes_exercicios(df_treinos, email_aluno=""):
    """Retorna séries e reps padrão para cada exercício com base no histórico cadastrado."""
    sugestoes = {}
    if df_treinos is None or df_treinos.empty:
        return sugestoes
    base = dataframe_com_colunas(df_treinos, ["email_aluno", "exercicio", "series", "reps"]).copy()
    base["exercicio_chave"] = base["exercicio"].fillna("").astype(str).str.strip().str.lower()
    base["series_num"] = pd.to_numeric(base["series"], errors="coerce").fillna(0).astype(int)
    base["reps_num"] = pd.to_numeric(base["reps"], errors="coerce").fillna(0).astype(int)
    base = base[(base["exercicio_chave"] != "") & (base["series_num"] > 0) & (base["reps_num"] > 0)]
    for _, linha in base.iterrows():
        sugestoes[linha["exercicio_chave"]] = (int(linha["series_num"]), int(linha["reps_num"]))
    email_norm = str(email_aluno or "").strip().lower()
    if email_norm:
        base_aluno = base[base["email_aluno"].fillna("").astype(str).str.strip().str.lower() == email_norm]
        for _, linha in base_aluno.iterrows():
            sugestoes[linha["exercicio_chave"]] = (int(linha["series_num"]), int(linha["reps_num"]))
    return sugestoes


def mesclar_edicao_tabela(linhas_editadas, linhas_base, catalogo_exercicios):
    """Preserva video_url oculto da tabela principal ao consolidar edições do data_editor."""
    videos = {}
    if catalogo_exercicios is not None and not catalogo_exercicios.empty:
        for _, linha in dataframe_com_colunas(catalogo_exercicios, ["exercicio", "video_url"]).iterrows():
            chave = str(linha.get("exercicio", "")).strip().lower()
            url = str(linha.get("video_url", "")).strip()
            if chave and url and chave not in videos:
                videos[chave] = url
    if linhas_base is not None and not linhas_base.empty:
        for _, linha in dataframe_com_colunas(linhas_base, ["exercicio", "video_url"]).iterrows():
            chave = str(linha.get("exercicio", "")).strip().lower()
            url = str(linha.get("video_url", "")).strip()
            if chave and url:
                videos[chave] = url

    consolidado = dataframe_com_colunas(linhas_editadas, COLUNAS_EDITOR_TREINO).copy()
    if not consolidado.empty:
        consolidado["video_url"] = consolidado.apply(
            lambda r: str(r.get("video_url", "")).strip()
            or videos.get(str(r.get("exercicio", "")).strip().lower(), ""),
            axis=1,
        )
    return normalizar_editor_treino(consolidado)


def iniciar_montador_treino(email, treino_nome, linhas, origem="novo"):
    email_norm = str(email).strip().lower()
    st.session_state.montador_email = email_norm
    st.session_state.montador_treino_nome = str(treino_nome).strip()
    st.session_state.montador_treino_original = str(treino_nome).strip() if origem == "protocolo" else ""
    st.session_state.montador_linhas = normalizar_editor_treino(linhas)
    st.session_state.montador_origem = origem
    st.session_state.montador_versao = int(st.session_state.get("montador_versao", 0)) + 1
    for flag in (
        "salvar_modelo_aberto", "confirmar_arquivamento_treino",
        "confirmar_exclusao_treino", f"modo_novo_ex_{email_norm}"
    ):
        st.session_state.pop(flag, None)


def apagar_montador_treino():
    email_atual = str(st.session_state.get("montador_email", "")).strip().lower()
    for chave in [
        "montador_email", "montador_treino_nome", "montador_treino_original",
        "montador_linhas", "montador_origem",
        "salvar_modelo_aberto", "confirmar_arquivamento_treino", "confirmar_exclusao_treino"
    ]:
        st.session_state.pop(chave, None)
    if email_atual:
        st.session_state.pop(f"modo_novo_ex_{email_atual}", None)
    st.session_state.montador_versao = int(st.session_state.get("montador_versao", 0)) + 1


def garantir_aba_montador(worksheet, colunas):
    try:
        return dataframe_com_colunas(ler_sem_cache(worksheet), colunas)
    except Exception:
        conn.create(worksheet=worksheet, data=pd.DataFrame(columns=colunas))
        ler_planilha.clear()
        return pd.DataFrame(columns=colunas)


def registrar_versao_protocolo(df_historico, email, nome_aluno, treino_nome, linhas, acao):
    """Acrescenta um retrato completo e recuperável do protocolo ao histórico."""
    historico = dataframe_com_colunas(df_historico, COLUNAS_HISTORICO_PROTOCOLOS)
    email_normalizado = str(email).strip().lower()
    treino_normalizado = str(treino_nome).strip()
    existentes = historico[
        (historico["email_aluno"].fillna("").astype(str).str.strip().str.lower() == email_normalizado) &
        (historico["treino_nome"].fillna("").astype(str).str.strip() == treino_normalizado)
    ]
    versoes = pd.to_numeric(existentes["versao"], errors="coerce").dropna()
    proxima_versao = int(versoes.max()) + 1 if not versoes.empty else 1

    snapshot = normalizar_editor_treino(linhas)
    snapshot["email_aluno"] = email_normalizado
    snapshot["nome_aluno"] = str(nome_aluno).strip()
    snapshot["treino_nome"] = treino_normalizado
    snapshot["versao"] = proxima_versao
    snapshot["acao"] = str(acao).strip()
    snapshot["registrado_em"] = agora_brasilia().strftime("%d/%m/%Y %H:%M")
    snapshot = dataframe_com_colunas(snapshot, COLUNAS_HISTORICO_PROTOCOLOS)[COLUNAS_HISTORICO_PROTOCOLOS]
    return pd.concat([historico[COLUNAS_HISTORICO_PROTOCOLOS], snapshot], ignore_index=True), proxima_versao


def exibir_confirmacoes_montador():
    confirmacao_publicacao = st.session_state.pop('montador_publicado', None)
    if confirmacao_publicacao:
        st.success(confirmacao_publicacao)
        st.toast('Protocolo publicado!', icon='✅')
    confirmacao_arquivamento = st.session_state.pop('montador_arquivado', None)
    if confirmacao_arquivamento:
        st.success(confirmacao_arquivamento)
        st.toast('Treino arquivado!', icon='✅')
    confirmacao_exclusao = st.session_state.pop('montador_excluido', None)
    if confirmacao_exclusao:
        st.success(confirmacao_exclusao)
        st.toast('Protocolo excluído!', icon='🗑️')


def render_aba_biblioteca_exercicios(df_biblioteca_montador, key_suffix='', df_treinos=None):
    confirmacao_drive = st.session_state.pop(f'drive_sync_ok{key_suffix}', None)
    if confirmacao_drive:
        st.success(confirmacao_drive)
        st.toast('Vídeos vinculados!', icon='✅')

    if df_biblioteca_montador.empty:
        st.info('A biblioteca ainda não foi criada. Os exercícios já usados nos protocolos aparecem como catálogo inicial.')
    else:
        filtro_biblioteca = st.text_input(
            'Buscar exercício',
            placeholder='Nome, grupo muscular ou equipamento',
            key=f'filtro_biblioteca_exercicios{key_suffix}'
        ).strip().lower()
        visualizacao_biblioteca = df_biblioteca_montador.copy()
        if filtro_biblioteca:
            mascara_busca = visualizacao_biblioteca.astype(str).apply(
                lambda coluna: coluna.str.lower().str.contains(filtro_biblioteca, na=False)
            ).any(axis=1)
            visualizacao_biblioteca = visualizacao_biblioteca[mascara_busca]
        st.dataframe(
            visualizacao_biblioteca.rename(columns={
                'exercicio': 'Exercício',
                'grupo_muscular': 'Grupo muscular',
                'equipamento': 'Equipamento',
                'video_url': 'Vídeo',
                'instrucoes': 'Instruções'
            }),
            hide_index=True,
            use_container_width=True
        )

    with st.expander('🔄 Sincronizar vídeos do Google Drive', expanded=bool(st.session_state.get(f'drive_preview{key_suffix}') is not None)):
        st.caption(
            'Cole o link ou ID da pasta do Drive onde estão seus vídeos. '
            'A pasta precisa estar compartilhada como Leitor com o client_email da conta de serviço.'
        )
        if 'drive_pasta_videos_url' not in st.session_state:
            try:
                gs_cfg = st.secrets["connections"]["gsheets"]
                st.session_state.drive_pasta_videos_url = str(
                    gs_cfg.get("drive_folder_id") or gs_cfg.get("drive_folder") or ""
                ).strip()
            except Exception:
                st.session_state.drive_pasta_videos_url = ""

        col_pasta, col_btn_drive = st.columns([3, 1])
        with col_pasta:
            pasta_drive_input = st.text_input(
                'Link ou ID da pasta no Drive',
                value=st.session_state.get('drive_pasta_videos_url', ''),
                placeholder='https://drive.google.com/drive/folders/...',
                key=f'drive_folder_input{key_suffix}'
            )
        with col_btn_drive:
            st.markdown("<div style='height:28px'></div>", unsafe_allow_html=True)
            buscar_drive = st.button(
                '🔍 Buscar vídeos',
                key=f'btn_buscar_drive{key_suffix}',
                use_container_width=True
            )

        if buscar_drive:
            st.session_state.drive_pasta_videos_url = pasta_drive_input.strip()
            try:
                with st.spinner('Lendo vídeos da pasta do Google Drive...'):
                    videos_drive, email_sa = listar_videos_pasta_drive(pasta_drive_input)
                if not videos_drive:
                    st.session_state.pop(f'drive_preview{key_suffix}', None)
                    st.info(
                        f'Nenhum vídeo encontrado nessa pasta. Confirme se ela foi compartilhada com {email_sa}.'
                    )
                else:
                    st.session_state[f'drive_preview{key_suffix}'] = _sugerir_vinculos_drive(
                        videos_drive, df_biblioteca_montador, df_treinos
                    )
                    st.rerun()
            except Exception as e:
                st.error(f'Não foi possível buscar os vídeos no Drive: {e}')

        df_preview_drive = st.session_state.get(f'drive_preview{key_suffix}')
        if isinstance(df_preview_drive, pd.DataFrame) and not df_preview_drive.empty:
            st.caption(
                f'{len(df_preview_drive)} vídeo(s) encontrado(s). Confira a correspondência e ajuste os nomes se precisar:'
            )
            df_drive_editado = st.data_editor(
                df_preview_drive,
                hide_index=True,
                use_container_width=True,
                column_config={
                    'incluir': st.column_config.CheckboxColumn('Incluir', default=True),
                    'exercicio': st.column_config.TextColumn('Exercício no app', required=True),
                    'grupo_muscular': st.column_config.TextColumn('Grupo muscular'),
                    'arquivo_drive': st.column_config.TextColumn('Arquivo no Drive', disabled=True),
                    'correspondencia': st.column_config.TextColumn('Correspondência', disabled=True),
                    'video_url': st.column_config.TextColumn('Link do vídeo'),
                },
                key=f'editor_drive_preview{key_suffix}'
            )
            backfill_treinos = st.checkbox(
                'Preencher também nos treinos já cadastrados dos alunos que estiverem sem vídeo',
                value=True,
                key=f'drive_backfill_treinos{key_suffix}'
            )
            col_salvar_drv, col_limpar_drv = st.columns(2)
            with col_salvar_drv:
                confirmar_drive = st.button(
                    '✅ Salvar vínculos na biblioteca',
                    key=f'btn_salvar_drive{key_suffix}',
                    type='primary',
                    use_container_width=True
                )
            with col_limpar_drv:
                if st.button(
                    'Cancelar prévia',
                    key=f'btn_limpar_drive{key_suffix}',
                    use_container_width=True
                ):
                    st.session_state.pop(f'drive_preview{key_suffix}', None)
                    st.rerun()

            if confirmar_drive:
                selecionados = df_drive_editado[df_drive_editado['incluir'] == True].copy()
                selecionados['exercicio'] = selecionados['exercicio'].fillna('').astype(str).str.strip()
                selecionados['video_url'] = selecionados['video_url'].fillna('').astype(str).str.strip()
                selecionados = selecionados[(selecionados['exercicio'] != '') & (selecionados['video_url'] != '')]
                if selecionados.empty:
                    st.warning('Marque pelo menos um vídeo válido para salvar.')
                else:
                    try:
                        df_bib_atual = garantir_aba_montador(
                            'biblioteca_exercicios', COLUNAS_BIBLIOTECA_EXERCICIOS
                        )
                        existentes_map = {}
                        if not df_bib_atual.empty:
                            for _, row_b in df_bib_atual.iterrows():
                                ch = str(row_b.get('exercicio', '')).strip().lower()
                                if ch:
                                    existentes_map[ch] = row_b

                        novas_linhas_bib = []
                        chaves_atualizadas = set()
                        mapa_videos_salvos = {}
                        for _, row_s in selecionados.iterrows():
                            nome_ex = row_s['exercicio']
                            ch = nome_ex.lower()
                            chaves_atualizadas.add(ch)
                            antigo = existentes_map.get(ch, {})
                            grupo_final = str(row_s.get('grupo_muscular', '') or '').strip() or str(antigo.get('grupo_muscular', '') or '').strip()
                            equip_final = str(antigo.get('equipamento', '') or '').strip()
                            instr_final = str(antigo.get('instrucoes', '') or '').strip()
                            url_final = row_s['video_url']
                            mapa_videos_salvos[ch] = url_final
                            novas_linhas_bib.append({
                                'exercicio': nome_ex,
                                'grupo_muscular': grupo_final,
                                'equipamento': equip_final,
                                'video_url': url_final,
                                'instrucoes': instr_final,
                            })

                        if not df_bib_atual.empty:
                            ch_series = df_bib_atual['exercicio'].fillna('').astype(str).str.strip().str.lower()
                            df_bib_restante = df_bib_atual[~ch_series.isin(chaves_atualizadas)].copy()
                        else:
                            df_bib_restante = pd.DataFrame(columns=COLUNAS_BIBLIOTECA_EXERCICIOS)

                        df_bib_final = pd.concat(
                            [df_bib_restante, pd.DataFrame(novas_linhas_bib)],
                            ignore_index=True
                        )[COLUNAS_BIBLIOTECA_EXERCICIOS]
                        conn.update(worksheet='biblioteca_exercicios', data=df_bib_final)

                        qtd_treinos_atualizados = 0
                        if backfill_treinos:
                            df_t_atual = dataframe_com_colunas(
                                ler_sem_cache('planilha_treinos'),
                                ['email_aluno', 'treino_nome'] + COLUNAS_EDITOR_TREINO
                            )
                            if not df_t_atual.empty:
                                df_t_atual['video_url'] = df_t_atual['video_url'].astype('object')
                                video_vazio = df_t_atual['video_url'].fillna('').astype(str).str.strip().str.lower().isin(['', 'nan', 'none'])
                                ch_t = df_t_atual['exercicio'].fillna('').astype(str).str.strip().str.lower()
                                videos_encontrados = ch_t.map(mapa_videos_salvos)
                                mask_atualizar_t = video_vazio & videos_encontrados.notna()
                                qtd_treinos_atualizados = int(mask_atualizar_t.sum())
                                if qtd_treinos_atualizados > 0:
                                    df_t_atual.loc[mask_atualizar_t, 'video_url'] = videos_encontrados[mask_atualizar_t]
                                    conn.update(worksheet='planilha_treinos', data=df_t_atual)

                        ler_planilha.clear()
                        st.session_state.pop(f'drive_preview{key_suffix}', None)
                        extra_treinos = (
                            f' e {qtd_treinos_atualizados} item(ns) de treino atualizado(s).'
                            if qtd_treinos_atualizados > 0 else '.'
                        )
                        st.session_state[f'drive_sync_ok{key_suffix}'] = (
                            f'{len(novas_linhas_bib)} exercício(s) vinculado(s) na biblioteca{extra_treinos}'
                        )
                        st.rerun()
                    except Exception as e:
                        if erro_quota_google(e):
                            st.warning('O Google Sheets está temporariamente ocupado. Aguarde um minuto e tente novamente.')
                        else:
                            st.error(f'Não foi possível salvar os vínculos: {e}')

    with st.expander('Cadastrar exercício na biblioteca', expanded=False):
        with st.form(f'form_novo_exercicio_biblioteca{key_suffix}', clear_on_submit=True):
            novo_exercicio_nome = st.text_input('Nome do exercício')
            col_grupo, col_equipamento = st.columns(2)
            with col_grupo:
                novo_exercicio_grupo = st.text_input('Grupo muscular')
            with col_equipamento:
                novo_exercicio_equipamento = st.text_input('Equipamento')
            novo_exercicio_video = st.text_input('Link do vídeo (opcional)')
            novo_exercicio_instrucoes = st.text_area('Instruções ou pontos de atenção (opcional)')
            salvar_exercicio_biblioteca = st.form_submit_button(
                'Salvar exercício na biblioteca', use_container_width=True
            )
        if salvar_exercicio_biblioteca:
            if not novo_exercicio_nome.strip():
                st.warning('Informe o nome do exercício antes de salvar.')
            else:
                try:
                    df_biblioteca_salvar = garantir_aba_montador(
                        'biblioteca_exercicios', COLUNAS_BIBLIOTECA_EXERCICIOS
                    )
                    nova_linha_biblioteca = pd.DataFrame([{
                        'exercicio': novo_exercicio_nome.strip(),
                        'grupo_muscular': novo_exercicio_grupo.strip(),
                        'equipamento': novo_exercicio_equipamento.strip(),
                        'video_url': novo_exercicio_video.strip(),
                        'instrucoes': novo_exercicio_instrucoes.strip()
                    }])
                    chave_novo_exercicio = novo_exercicio_nome.strip().lower()
                    if not df_biblioteca_salvar.empty:
                        chaves_existentes = df_biblioteca_salvar['exercicio'].fillna('').astype(str).str.strip().str.lower()
                        df_biblioteca_salvar = df_biblioteca_salvar[chaves_existentes != chave_novo_exercicio]
                    conn.update(
                        worksheet='biblioteca_exercicios',
                        data=pd.concat([df_biblioteca_salvar, nova_linha_biblioteca], ignore_index=True)
                    )
                    ler_planilha.clear()
                    st.success(f'{novo_exercicio_nome.strip()} foi salvo na biblioteca.')
                    st.rerun()
                except Exception as e:
                    st.error(f'Não foi possível salvar o exercício: {e}')


def render_aba_copiar_de_aluno(df_treinos_todos, df_alunos_coach, email_destino):
    """Permite copiar um treino já existente de outro aluno para o aluno atual."""
    if df_treinos_todos is None or df_treinos_todos.empty:
        st.info('Ainda não há treinos cadastrados para copiar.')
        return

    base = dataframe_com_colunas(
        df_treinos_todos, ['email_aluno', 'treino_nome'] + COLUNAS_EDITOR_TREINO
    ).copy()
    base['email_aluno'] = base['email_aluno'].fillna('').astype(str).str.strip().str.lower()
    base['treino_nome'] = base['treino_nome'].fillna('').astype(str).str.strip()
    base = base[(base['email_aluno'] != '') & (base['email_aluno'] != email_destino) & (base['treino_nome'] != '')]
    if base.empty:
        st.info('Nenhum outro aluno possui protocolos cadastrados ainda.')
        return

    mapa_nomes = {}
    if df_alunos_coach is not None and not df_alunos_coach.empty:
        for _, aluno in df_alunos_coach.iterrows():
            em = str(aluno.get('email', '')).strip().lower()
            nm = str(aluno.get('nome', '')).strip() or em
            if em:
                mapa_nomes[em] = nm

    emails_origem = sorted(
        base['email_aluno'].unique().tolist(),
        key=lambda em: mapa_nomes.get(em, em).lower()
    )
    opcoes_rotulos = {
        f"{mapa_nomes.get(em, em)} ({em})": em for em in emails_origem
    }
    col_al, col_tr = st.columns(2)
    with col_al:
        rotulo_origem = st.selectbox(
            'Aluno de origem',
            list(opcoes_rotulos.keys()),
            key=f'copiar_aluno_origem_{email_destino}'
        )
        email_origem = opcoes_rotulos[rotulo_origem]
    treinos_origem = sorted(
        base[base['email_aluno'] == email_origem]['treino_nome'].unique().tolist(),
        key=str.lower
    )
    with col_tr:
        treino_origem = st.selectbox(
            'Treino para copiar',
            treinos_origem,
            key=f'copiar_treino_origem_{email_destino}'
        )
    if st.button(
        '📋 Copiar para este aluno',
        key=f'btn_copiar_aluno_{email_destino}',
        use_container_width=True
    ):
        linhas_copia = base[
            (base['email_aluno'] == email_origem) & (base['treino_nome'] == treino_origem)
        ]
        iniciar_montador_treino(
            email_destino,
            treino_origem,
            preparar_exercicios_editor(linhas_copia),
            'novo'
        )
        st.rerun()


def render_editor_protocolo(
    email_vinculado,
    nome_sel,
    catalogo_exercicios,
    df_treinos_todos=None,
    fechar_ao_publicar=False
):
    """Renderiza o editor direto e simplificado de treino."""
    versao_montador = st.session_state.get('montador_versao', 0)
    col_nome_treino, col_descartar = st.columns([3, 1])
    with col_nome_treino:
        nome_treino_editor = st.text_input(
            'Nome do treino',
            value=st.session_state.get('montador_treino_nome', 'Novo treino'),
            key=f'montador_nome_treino_{email_vinculado}_{versao_montador}'
        )
    with col_descartar:
        st.markdown("<div style='height:28px'></div>", unsafe_allow_html=True)
        if st.button('Cancelar', key=f'descartar_montador_{email_vinculado}', use_container_width=True):
            apagar_montador_treino()
            st.rerun()

    chave_modo_novo = f'modo_novo_ex_{email_vinculado}'
    modo_novo_ex = bool(st.session_state.get(chave_modo_novo, False))
    catalogo_opcoes = catalogo_exercicios['exercicio'].tolist() if not catalogo_exercicios.empty else []

    col_lbl_add, col_toggle_add = st.columns([2.6, 1.4])
    with col_lbl_add:
        st.caption('**Adicionar exercício**' if not modo_novo_ex else '**Cadastrar e adicionar exercício novo**')
    with col_toggle_add:
        rotulo_toggle = '📋 Da biblioteca' if modo_novo_ex else '➕ Exercício novo'
        if st.button(rotulo_toggle, key=f'toggle_novo_ex_{email_vinculado}', use_container_width=True):
            st.session_state[chave_modo_novo] = not modo_novo_ex
            st.rerun()

    adicionar_exercicio = False
    adicionar_novo_exercicio = False
    exercicio_para_adicionar = ''
    novo_ex_nome = ''
    novo_ex_video = ''
    salvar_na_bib = True

    if modo_novo_ex:
        col_novo_nome, col_s_novo, col_r_novo = st.columns([2.4, .8, .8])
        with col_novo_nome:
            novo_ex_nome = st.text_input(
                'Nome do exercício',
                placeholder='Ex.: Supino inclinado articulado',
                key=f'novo_ex_nome_{email_vinculado}_{versao_montador}'
            )
        with col_s_novo:
            series_novas = st.number_input(
                'Séries', min_value=1, value=3, step=1,
                key=f'series_novo_ex_{email_vinculado}_{versao_montador}'
            )
        with col_r_novo:
            reps_novas = st.number_input(
                'Reps', min_value=1, value=10, step=1,
                key=f'reps_novo_ex_{email_vinculado}_{versao_montador}'
            )
        col_vid_novo, col_bib_novo, col_btn_novo = st.columns([2.2, 1.2, 1.0])
        with col_vid_novo:
            novo_ex_video = st.text_input(
                'Link do vídeo (opcional)',
                key=f'novo_ex_video_{email_vinculado}_{versao_montador}'
            )
        with col_bib_novo:
            st.markdown("<div style='height:24px'></div>", unsafe_allow_html=True)
            salvar_na_bib = st.checkbox(
                'Salvar na biblioteca',
                value=True,
                key=f'salvar_bib_rapido_{email_vinculado}_{versao_montador}'
            )
        with col_btn_novo:
            st.markdown("<div style='height:24px'></div>", unsafe_allow_html=True)
            adicionar_novo_exercicio = st.button(
                'Adicionar',
                key=f'btn_add_novo_ex_{email_vinculado}',
                use_container_width=True
            )
    else:
        sugestoes = preparar_sugestoes_exercicios(df_treinos_todos, email_vinculado)
        col_adicionar, col_series_novas, col_reps_novas, col_botao_adicionar = st.columns([2.3, .7, .7, .9])
        with col_adicionar:
            exercicio_para_adicionar = st.selectbox(
                'Exercício (digite para buscar)',
                catalogo_opcoes or ['Nenhum exercício na biblioteca'],
                key=f'adicionar_exercicio_montador_{email_vinculado}'
            )
        key_series = f'series_novas_{email_vinculado}'
        key_reps = f'reps_novas_{email_vinculado}'
        key_ultimo_ex = f'ultimo_ex_montador_{email_vinculado}'
        if st.session_state.get(key_ultimo_ex) != exercicio_para_adicionar:
            st.session_state[key_ultimo_ex] = exercicio_para_adicionar
            sug_s, sug_r = sugestoes.get(str(exercicio_para_adicionar).strip().lower(), (3, 10))
            st.session_state[key_series] = sug_s
            st.session_state[key_reps] = sug_r
        if key_series not in st.session_state:
            st.session_state[key_series] = 3
        if key_reps not in st.session_state:
            st.session_state[key_reps] = 10

        with col_series_novas:
            series_novas = st.number_input('Séries', min_value=1, step=1, key=key_series)
        with col_reps_novas:
            reps_novas = st.number_input('Reps', min_value=1, step=1, key=key_reps)
        with col_botao_adicionar:
            st.markdown("<div style='height:28px'></div>", unsafe_allow_html=True)
            adicionar_exercicio = st.button(
                'Adicionar',
                key=f'btn_adicionar_exercicio_{email_vinculado}',
                use_container_width=True
            )

    linhas_base = normalizar_editor_treino(st.session_state.get('montador_linhas'))
    colunas_visiveis = ['ordem', 'exercicio', 'series', 'reps', 'observacoes']
    linhas_visiveis = linhas_base[colunas_visiveis].copy()

    linhas_editadas = st.data_editor(
        linhas_visiveis,
        hide_index=True,
        num_rows='dynamic',
        use_container_width=True,
        column_config={
            'ordem': st.column_config.NumberColumn('Ordem', min_value=1, step=1, required=True, width='small'),
            'exercicio': st.column_config.TextColumn('Exercício', required=True),
            'series': st.column_config.NumberColumn('Séries', min_value=0, step=1, required=True, width='small'),
            'reps': st.column_config.NumberColumn('Reps', min_value=0, step=1, required=True, width='small'),
            'observacoes': st.column_config.TextColumn('Observações'),
        },
        key=f'tabela_montador_{email_vinculado}_{versao_montador}'
    )
    linhas_atuais = mesclar_edicao_tabela(linhas_editadas, linhas_base, catalogo_exercicios)

    if adicionar_exercicio and exercicio_para_adicionar in catalogo_opcoes:
        registro_catalogo = catalogo_exercicios[catalogo_exercicios['exercicio'] == exercicio_para_adicionar].iloc[0]
        proxima_ordem = int(linhas_atuais['ordem'].max()) + 1 if not linhas_atuais.empty else 1
        nova_linha_editor = pd.DataFrame([{
            'ordem': proxima_ordem,
            'exercicio': exercicio_para_adicionar,
            'series': int(series_novas),
            'reps': int(reps_novas),
            'observacoes': str(registro_catalogo.get('instrucoes', '') or ''),
            'video_url': str(registro_catalogo.get('video_url', '') or '')
        }])
        st.session_state.montador_treino_nome = nome_treino_editor.strip()
        st.session_state.montador_linhas = pd.concat([linhas_atuais, nova_linha_editor], ignore_index=True)
        st.session_state.montador_versao = int(versao_montador) + 1
        st.rerun()

    if adicionar_novo_exercicio:
        nome_novo_limpo = novo_ex_nome.strip()
        if not nome_novo_limpo:
            st.warning('Informe o nome do exercício antes de adicionar.')
        else:
            video_novo_limpo = novo_ex_video.strip()
            if salvar_na_bib:
                try:
                    df_bib_salvar = garantir_aba_montador(
                        'biblioteca_exercicios', COLUNAS_BIBLIOTECA_EXERCICIOS
                    )
                    chave_novo = nome_novo_limpo.lower()
                    if not df_bib_salvar.empty:
                        chaves_bib = df_bib_salvar['exercicio'].fillna('').astype(str).str.strip().str.lower()
                        df_bib_salvar = df_bib_salvar[chaves_bib != chave_novo]
                    nova_bib = pd.DataFrame([{
                        'exercicio': nome_novo_limpo,
                        'grupo_muscular': '',
                        'equipamento': '',
                        'video_url': video_novo_limpo,
                        'instrucoes': ''
                    }])
                    conn.update(
                        worksheet='biblioteca_exercicios',
                        data=pd.concat([df_bib_salvar, nova_bib], ignore_index=True)
                    )
                    ler_planilha.clear()
                except Exception as e:
                    st.warning(f'Exercício adicionado ao treino, mas não salvo na biblioteca: {e}')
            proxima_ordem = int(linhas_atuais['ordem'].max()) + 1 if not linhas_atuais.empty else 1
            nova_linha_editor = pd.DataFrame([{
                'ordem': proxima_ordem,
                'exercicio': nome_novo_limpo,
                'series': int(series_novas),
                'reps': int(reps_novas),
                'observacoes': '',
                'video_url': video_novo_limpo
            }])
            st.session_state.montador_treino_nome = nome_treino_editor.strip()
            st.session_state.montador_linhas = pd.concat([linhas_atuais, nova_linha_editor], ignore_index=True)
            st.session_state[chave_modo_novo] = False
            st.session_state.montador_versao = int(versao_montador) + 1
            st.rerun()

    total_series_editor = int(pd.to_numeric(linhas_atuais['series'], errors='coerce').fillna(0).sum()) if not linhas_atuais.empty else 0
    total_reps_editor = int((pd.to_numeric(linhas_atuais['series'], errors='coerce').fillna(0) * pd.to_numeric(linhas_atuais['reps'], errors='coerce').fillna(0)).sum()) if not linhas_atuais.empty else 0
    st.caption(f'{len(linhas_atuais)} exercício(s) · {total_series_editor} séries · {total_reps_editor} reps · Edite direto na tabela ou reordene/remova abaixo.')

    if not linhas_atuais.empty:
        col_rem_ex, col_subir_btn, col_descer_btn, col_rem_btn = st.columns([2.2, .6, .6, .8])
        with col_rem_ex:
            idx_acao = st.selectbox(
                'Reordenar ou remover exercício',
                list(range(len(linhas_atuais))),
                format_func=lambda i: f"{int(linhas_atuais.iloc[i]['ordem'])}. {linhas_atuais.iloc[i]['exercicio']}",
                key=f'remover_exercicio_{email_vinculado}_{versao_montador}'
            )
        with col_subir_btn:
            st.markdown("<div style='height:28px'></div>", unsafe_allow_html=True)
            if st.button(
                '⬆️',
                key=f'btn_subir_exercicio_{email_vinculado}',
                disabled=(idx_acao <= 0),
                help='Subir exercício',
                use_container_width=True
            ):
                linhas_reord = linhas_atuais.copy().reset_index(drop=True)
                linhas_reord.iloc[[idx_acao - 1, idx_acao]] = linhas_reord.iloc[[idx_acao, idx_acao - 1]].values
                linhas_reord['ordem'] = range(1, len(linhas_reord) + 1)
                st.session_state.montador_treino_nome = nome_treino_editor.strip()
                st.session_state.montador_linhas = linhas_reord
                st.session_state.montador_versao = int(versao_montador) + 1
                st.rerun()
        with col_descer_btn:
            st.markdown("<div style='height:28px'></div>", unsafe_allow_html=True)
            if st.button(
                '⬇️',
                key=f'btn_descer_exercicio_{email_vinculado}',
                disabled=(idx_acao >= len(linhas_atuais) - 1),
                help='Descer exercício',
                use_container_width=True
            ):
                linhas_reord = linhas_atuais.copy().reset_index(drop=True)
                linhas_reord.iloc[[idx_acao, idx_acao + 1]] = linhas_reord.iloc[[idx_acao + 1, idx_acao]].values
                linhas_reord['ordem'] = range(1, len(linhas_reord) + 1)
                st.session_state.montador_treino_nome = nome_treino_editor.strip()
                st.session_state.montador_linhas = linhas_reord
                st.session_state.montador_versao = int(versao_montador) + 1
                st.rerun()
        with col_rem_btn:
            st.markdown("<div style='height:28px'></div>", unsafe_allow_html=True)
            if st.button('🗑️ Remover', key=f'btn_remover_exercicio_{email_vinculado}', use_container_width=True):
                linhas_restantes = linhas_atuais.drop(index=linhas_atuais.index[idx_acao]).reset_index(drop=True)
                linhas_restantes['ordem'] = range(1, len(linhas_restantes) + 1)
                st.session_state.montador_treino_nome = nome_treino_editor.strip()
                st.session_state.montador_linhas = linhas_restantes
                st.session_state.montador_versao = int(versao_montador) + 1
                st.rerun()

    publicar_treino = st.button(
        '✅ Publicar treino para o aluno',
        key=f'publicar_treino_{email_vinculado}',
        use_container_width=True,
        type='primary'
    )

    if publicar_treino:
        linhas_publicar = normalizar_editor_treino(linhas_atuais)
        nome_publicar = nome_treino_editor.strip()
        if not nome_publicar or nome_publicar.lower() == 'novo treino':
            st.warning('Dê um nome ao treino antes de publicar.')
        elif linhas_publicar.empty:
            st.warning('Inclua pelo menos um exercício antes de publicar.')
        else:
            try:
                df_publicar = dataframe_com_colunas(
                    ler_sem_cache('planilha_treinos'),
                    ['email_aluno', 'treino_nome'] + COLUNAS_EDITOR_TREINO
                )
                df_publicar['email_aluno'] = df_publicar['email_aluno'].fillna('').astype(str).str.strip().str.lower()
                treino_antigo = str(st.session_state.get('montador_treino_original', '')).strip()
                if treino_antigo:
                    remover = (
                        (df_publicar['email_aluno'] == email_vinculado) &
                        (df_publicar['treino_nome'].fillna('').astype(str).str.strip() == treino_antigo)
                    )
                else:
                    remover = (
                        (df_publicar['email_aluno'] == email_vinculado) &
                        (df_publicar['treino_nome'].fillna('').astype(str).str.strip() == nome_publicar)
                    )
                restante = df_publicar[~remover].copy()
                linhas_publicar['email_aluno'] = email_vinculado
                linhas_publicar['treino_nome'] = nome_publicar
                novas_linhas = dataframe_com_colunas(
                    linhas_publicar, restante.columns.tolist()
                )[restante.columns]
                conn.update(
                    worksheet='planilha_treinos',
                    data=pd.concat([restante, novas_linhas], ignore_index=True)
                )
                aviso_historico = ''
                try:
                    df_historico_salvar = garantir_aba_montador(
                        'historico_protocolos', COLUNAS_HISTORICO_PROTOCOLOS
                    )
                    historico_atualizado, versao_publicada = registrar_versao_protocolo(
                        df_historico_salvar,
                        email_vinculado,
                        nome_sel,
                        nome_publicar,
                        linhas_publicar,
                        'Publicado'
                    )
                    conn.update(worksheet='historico_protocolos', data=historico_atualizado)
                    aviso_historico = f' Versão {versao_publicada} salva no histórico.'
                except Exception:
                    aviso_historico = ' O protocolo foi publicado, mas o histórico não pôde ser registrado agora.'
                ler_planilha.clear()
                if fechar_ao_publicar:
                    apagar_montador_treino()
                else:
                    iniciar_montador_treino(email_vinculado, nome_publicar, linhas_publicar, 'protocolo')
                st.session_state.montador_publicado = (
                    f'Protocolo {nome_publicar} publicado para {nome_sel} com {len(linhas_publicar)} exercício(s).'
                    f'{aviso_historico}'
                )
                st.rerun()
            except Exception as e:
                if erro_quota_google(e):
                    st.warning('O Google Sheets está temporariamente ocupado. Aguarde um minuto antes de publicar novamente.')
                else:
                    st.error(f'Não foi possível publicar o protocolo: {e}')

    tem_treino_ativo = bool(st.session_state.get('montador_treino_original'))
    with st.expander('⚙️ Mais ações (vídeos, salvar modelo, arquivar, excluir)', expanded=False):
        if not linhas_atuais.empty:
            st.markdown('**Prévia e link de vídeo**')
            opcoes_video = linhas_atuais['exercicio'].tolist()
            exercicio_video = st.selectbox(
                'Exercício', opcoes_video,
                key=f'video_montador_{email_vinculado}_{versao_montador}'
            )
            linha_video = linhas_atuais[linhas_atuais['exercicio'] == exercicio_video].iloc[0]
            instrucoes_video = str(linha_video.get('observacoes', '') or '').strip()
            url_video = str(linha_video.get('video_url', '') or '').strip()
            if instrucoes_video:
                st.caption(instrucoes_video)
            if url_video.startswith('http'):
                embed_video = html.escape(url_video.split('?')[0].replace('/view', '/preview').replace('/edit', '/preview'), quote=True)
                st.components.v1.html(
                    f'<div style="position:relative;width:100%;padding-top:56.25%;overflow:hidden;border-radius:8px;background:#111;"><iframe src="{embed_video}" style="position:absolute;inset:0;width:100%;height:100%;border:0;" allowfullscreen></iframe></div>',
                    height=240
                )
            col_vid_edit, col_vid_btn = st.columns([3, 1])
            with col_vid_edit:
                novo_link_video = st.text_input(
                    'Link do vídeo neste treino',
                    value=url_video,
                    key=f'link_video_edit_{email_vinculado}_{exercicio_video}_{versao_montador}'
                )
            with col_vid_btn:
                st.markdown("<div style='height:28px'></div>", unsafe_allow_html=True)
                if st.button('Atualizar vídeo', key=f'btn_upd_video_{email_vinculado}', use_container_width=True):
                    atualizado = linhas_atuais.copy()
                    atualizado.loc[atualizado['exercicio'] == exercicio_video, 'video_url'] = novo_link_video.strip()
                    st.session_state.montador_treino_nome = nome_treino_editor.strip()
                    st.session_state.montador_linhas = atualizado
                    st.session_state.montador_versao = int(versao_montador) + 1
                    st.rerun()
            st.divider()

        st.markdown('**Salvar como modelo reutilizável**')
        col_mod_nome, col_mod_btn = st.columns([3, 1])
        with col_mod_nome:
            nome_modelo_salvar = st.text_input(
                'Nome do modelo',
                value=nome_treino_editor.strip(),
                key=f'nome_modelo_salvar_{email_vinculado}_{versao_montador}'
            )
        with col_mod_btn:
            st.markdown("<div style='height:28px'></div>", unsafe_allow_html=True)
            confirmar_modelo = st.button(
                'Salvar modelo',
                key=f'btn_confirmar_modelo_{email_vinculado}',
                use_container_width=True
            )
        if confirmar_modelo:
            linhas_modelo = normalizar_editor_treino(linhas_atuais)
            if not nome_modelo_salvar.strip() or linhas_modelo.empty:
                st.warning('Informe um nome e inclua ao menos um exercício no modelo.')
            else:
                try:
                    df_modelos_salvar = garantir_aba_montador('modelos_treino', COLUNAS_MODELOS_TREINO)
                    chave_modelo = nome_modelo_salvar.strip().lower()
                    if not df_modelos_salvar.empty:
                        modelos_existentes = df_modelos_salvar['modelo_nome'].fillna('').astype(str).str.strip().str.lower()
                        df_modelos_salvar = df_modelos_salvar[modelos_existentes != chave_modelo]
                    linhas_modelo['modelo_nome'] = nome_modelo_salvar.strip()
                    linhas_modelo['treino_nome'] = nome_treino_editor.strip() or nome_modelo_salvar.strip()
                    linhas_modelo['criado_em'] = agora_brasilia().strftime('%d/%m/%Y %H:%M')
                    linhas_modelo = dataframe_com_colunas(linhas_modelo, COLUNAS_MODELOS_TREINO)[COLUNAS_MODELOS_TREINO]
                    conn.update(
                        worksheet='modelos_treino',
                        data=pd.concat([df_modelos_salvar, linhas_modelo], ignore_index=True)
                    )
                    ler_planilha.clear()
                    st.success(f'Modelo {nome_modelo_salvar.strip()} salvo com sucesso.')
                except Exception as e:
                    st.error(f'Não foi possível salvar o modelo: {e}')

        if tem_treino_ativo:
            st.divider()
            col_arq, col_exc = st.columns(2)
            with col_arq:
                confirmar_arquivamento = st.checkbox(
                    'Arquivar treino ativo (salva no histórico)',
                    key=f'confirmar_arquivamento_treino_{email_vinculado}_{versao_montador}'
                )
                if st.button(
                    'Arquivar treino atual',
                    key=f'btn_confirmar_arquivamento_{email_vinculado}',
                    disabled=not confirmar_arquivamento,
                    use_container_width=True
                ):
                    try:
                        nome_arquivar = str(st.session_state.get('montador_treino_original', '')).strip()
                        df_arquivar = dataframe_com_colunas(
                            ler_sem_cache('planilha_treinos'),
                            ['email_aluno', 'treino_nome'] + COLUNAS_EDITOR_TREINO
                        )
                        df_arquivar['email_aluno'] = df_arquivar['email_aluno'].fillna('').astype(str).str.strip().str.lower()
                        mascara_arquivar = (
                            (df_arquivar['email_aluno'] == email_vinculado) &
                            (df_arquivar['treino_nome'].fillna('').astype(str).str.strip() == nome_arquivar)
                        )
                        treino_ativo_arquivar = preparar_exercicios_editor(df_arquivar[mascara_arquivar])
                        if treino_ativo_arquivar.empty:
                            st.warning('Este protocolo não está mais ativo para ser arquivado.')
                        else:
                            df_historico_arquivar = garantir_aba_montador(
                                'historico_protocolos', COLUNAS_HISTORICO_PROTOCOLOS
                            )
                            historico_arquivado, versao_arquivada = registrar_versao_protocolo(
                                df_historico_arquivar,
                                email_vinculado,
                                nome_sel,
                                nome_arquivar,
                                treino_ativo_arquivar,
                                'Arquivado'
                            )
                            # Primeiro confirma a cópia recuperável; só então remove o protocolo ativo.
                            conn.update(worksheet='historico_protocolos', data=historico_arquivado)
                            conn.update(worksheet='planilha_treinos', data=df_arquivar[~mascara_arquivar].copy())
                            ler_planilha.clear()
                            apagar_montador_treino()
                            st.session_state.montador_arquivado = (
                                f'Treino {nome_arquivar} arquivado com sucesso como versão {versao_arquivada}.'
                            )
                            st.rerun()
                    except Exception as e:
                        if erro_quota_google(e):
                            st.warning('O Google Sheets está temporariamente ocupado. Aguarde um minuto antes de arquivar novamente.')
                        else:
                            st.error(f'Não foi possível arquivar o treino: {e}')

            with col_exc:
                confirmar_exclusao = st.checkbox(
                    'Excluir definitivamente este treino',
                    key=f'confirmar_exclusao_treino_{email_vinculado}_{versao_montador}'
                )
                if st.button(
                    'Excluir definitivamente',
                    key=f'btn_confirmar_exclusao_{email_vinculado}',
                    disabled=not confirmar_exclusao,
                    use_container_width=True
                ):
                    try:
                        nome_excluir = str(st.session_state.get('montador_treino_original', '')).strip()
                        df_excluir = dataframe_com_colunas(
                            ler_sem_cache('planilha_treinos'), ['email_aluno', 'treino_nome'] + COLUNAS_EDITOR_TREINO
                        )
                        df_excluir['email_aluno'] = df_excluir['email_aluno'].fillna('').astype(str).str.strip().str.lower()
                        remover_excluir = (
                            (df_excluir['email_aluno'] == email_vinculado) &
                            (df_excluir['treino_nome'].fillna('').astype(str).str.strip() == nome_excluir)
                        )
                        conn.update(worksheet='planilha_treinos', data=df_excluir[~remover_excluir].copy())
                        ler_planilha.clear()
                        apagar_montador_treino()
                        st.session_state.montador_excluido = f'Protocolo {nome_excluir} excluído.'
                        st.rerun()
                    except Exception as e:
                        st.error(f'Não foi possível excluir o protocolo: {e}')


def render_aba_modelos_treino(df_modelos_montador, email_vinculado, permitir_carregar=False):
    if df_modelos_montador.empty:
        st.info('Ainda não há modelos. Monte um treino e use Salvar como modelo para criar o primeiro.')
        return

    resumo_modelos = (
        df_modelos_montador.groupby('modelo_nome', dropna=False)
        .agg(
            Treino=('treino_nome', 'first'),
            Exercícios=('exercicio', 'count'),
            Criado_em=('criado_em', 'max')
        )
        .reset_index()
        .rename(columns={'modelo_nome': 'Modelo'})
        .sort_values('Modelo', key=lambda s: s.astype(str).str.lower())
    )
    st.dataframe(resumo_modelos, hide_index=True, use_container_width=True)
    if permitir_carregar:
        modelos_opcoes = [nome for nome in resumo_modelos['Modelo'].dropna().astype(str).str.strip().tolist() if nome]
        if modelos_opcoes:
            col_sel_mod, col_btn_mod = st.columns([2.5, 1])
            with col_sel_mod:
                modelo_carregar = st.selectbox(
                    'Carregar modelo no editor',
                    modelos_opcoes,
                    key=f'carregar_modelo_select_{email_vinculado}'
                )
            with col_btn_mod:
                st.markdown("<div style='height:28px'></div>", unsafe_allow_html=True)
                if st.button('Abrir modelo', key=f'btn_abrir_modelo_{email_vinculado}', use_container_width=True):
                    linhas_origem = df_modelos_montador[
                        df_modelos_montador['modelo_nome'].astype(str).str.strip() == modelo_carregar
                    ]
                    nome_treino_modelo = str(linhas_origem.iloc[0].get('treino_nome', modelo_carregar)).strip() or modelo_carregar
                    iniciar_montador_treino(email_vinculado, nome_treino_modelo, preparar_exercicios_editor(linhas_origem), 'modelo')
                    st.rerun()

    modelo_excluir = st.selectbox(
        'Excluir modelo',
        ['Não excluir'] + resumo_modelos['Modelo'].astype(str).tolist(),
        key=f'excluir_modelo_{email_vinculado}'
    )
    if modelo_excluir != 'Não excluir' and st.button('Excluir modelo selecionado', key=f'btn_excluir_modelo_{email_vinculado}', use_container_width=True):
        try:
            modelos_restantes = df_modelos_montador[
                df_modelos_montador['modelo_nome'].fillna('').astype(str).str.strip() != modelo_excluir
            ].copy()
            conn.update(worksheet='modelos_treino', data=modelos_restantes)
            ler_planilha.clear()
            st.success(f'Modelo {modelo_excluir} excluído.')
            st.rerun()
        except Exception as e:
            st.error(f'Não foi possível excluir o modelo: {e}')


def render_aba_historico_protocolos(df_historico_protocolos, email_vinculado):
    historico_aluno = dataframe_com_colunas(
        df_historico_protocolos, COLUNAS_HISTORICO_PROTOCOLOS
    ).copy()
    historico_aluno['email_aluno'] = historico_aluno['email_aluno'].fillna('').astype(str).str.strip().str.lower()
    historico_aluno = historico_aluno[historico_aluno['email_aluno'] == email_vinculado].copy()
    if historico_aluno.empty:
        st.info('Ainda não há versões salvas para este aluno. Toda publicação e arquivamento passará a criar uma versão aqui.')
        return

    historico_aluno['versao_num'] = pd.to_numeric(historico_aluno['versao'], errors='coerce').fillna(0).astype(int)
    historico_aluno['registrado_em_dt'] = parse_data_br(historico_aluno['registrado_em'])
    resumo_historico = (
        historico_aluno.groupby(['treino_nome', 'versao_num', 'acao', 'registrado_em', 'registrado_em_dt'], dropna=False)
        .agg(Exercícios=('exercicio', 'count'))
        .reset_index()
        .rename(columns={
            'treino_nome': 'Treino',
            'versao_num': 'Versão',
            'acao': 'Ação',
            'registrado_em': 'Registrado em'
        })
        .sort_values(['registrado_em_dt', 'Versão'], ascending=[False, False])
        .drop(columns='registrado_em_dt')
    )
    st.dataframe(resumo_historico, hide_index=True, use_container_width=True)
    opcoes_versao = []
    for _, item in resumo_historico.iterrows():
        opcoes_versao.append(
            f"{item['Treino']} · versão {int(item['Versão'])} · {item['Ação']} · {item['Registrado em']}"
        )
    versao_escolhida = st.selectbox(
        'Versão para consultar ou restaurar', opcoes_versao,
        key=f'historico_versao_{email_vinculado}'
    )
    indice_versao = opcoes_versao.index(versao_escolhida)
    item_versao = resumo_historico.iloc[indice_versao]
    linhas_versao = historico_aluno[
        (historico_aluno['treino_nome'].fillna('').astype(str) == str(item_versao['Treino'])) &
        (historico_aluno['versao_num'] == int(item_versao['Versão'])) &
        (historico_aluno['acao'].fillna('').astype(str) == str(item_versao['Ação'])) &
        (historico_aluno['registrado_em'].fillna('').astype(str) == str(item_versao['Registrado em']))
    ].copy()
    st.dataframe(
        preparar_exercicios_editor(linhas_versao).rename(columns={
            'ordem': 'Ordem', 'exercicio': 'Exercício', 'series': 'Séries',
            'reps': 'Reps', 'observacoes': 'Observações', 'video_url': 'Vídeo'
        }),
        hide_index=True,
        use_container_width=True
    )
    if st.button(
        'Carregar versão no montador',
        key=f'carregar_historico_{email_vinculado}',
        use_container_width=True
    ):
        iniciar_montador_treino(
            email_vinculado,
            str(item_versao['Treino']),
            preparar_exercicios_editor(linhas_versao),
            'historico'
        )
        st.session_state.montador_treino_original = ''
        st.session_state.montador_publicado = (
            'Versão carregada no montador. Revise e publique para restaurá-la ao protocolo ativo.'
        )
        st.rerun()


def render_montador_treinos(df_alunos_coach):
    """Exibe o ambiente exclusivo de prescrição do coach."""
    if df_alunos_coach.empty:
        st.info("Nenhum aluno cadastrado para montar um protocolo.")
        return

    st.markdown("""
        <section class='builder-hero'>
            <div class='builder-kicker'>Área exclusiva do coach</div>
            <div class='builder-title'>Prescrição de treino</div>
            <p class='builder-copy'>Crie protocolos, adapte exercícios e publique apenas quando estiver pronto.</p>
        </section>
    """, unsafe_allow_html=True)
    st.markdown("<p class='builder-section-label'>1. ESCOLHA O ALUNO</p>", unsafe_allow_html=True)
    alunos_ordenados = df_alunos_coach.sort_values(
        'nome', key=lambda s: s.astype(str).str.lower()
    ).copy()
    opcoes_alunos = ['Selecione o aluno'] + alunos_ordenados['nome'].dropna().unique().tolist()
    nome_sel = st.selectbox(
        "Selecione o aluno:",
        opcoes_alunos,
        index=0,
        key="montador_aluno_select"
    )
    if nome_sel == 'Selecione o aluno':
        st.info('Selecione um aluno para criar, ajustar, arquivar ou restaurar seus treinos.')
        return
    email_vinculado = alunos_ordenados[
        alunos_ordenados['nome'] == nome_sel
    ]['email'].iloc[0]

    # ==========================================================
    # MONTADOR DE TREINOS DO COACH
    # ==========================================================
    st.divider()
    st.markdown(f"<p class='builder-section-label'>2. PLANEJE O PROTOCOLO DE {html.escape(str(nome_sel).upper())}</p>", unsafe_allow_html=True)
    st.caption("Edite direto na tabela e clique em publicar quando estiver pronto.")

    try:
        df_treinos_montador = dataframe_com_colunas(
            ler_sem_cache('planilha_treinos'),
            ['email_aluno', 'treino_nome'] + COLUNAS_EDITOR_TREINO
        )
        df_treinos_montador['email_aluno'] = (
            df_treinos_montador['email_aluno'].fillna('').astype(str).str.strip().str.lower()
        )
        df_biblioteca_montador = ler_aba_opcional(
            'biblioteca_exercicios', COLUNAS_BIBLIOTECA_EXERCICIOS
        )
        df_modelos_montador = ler_aba_opcional(
            'modelos_treino', COLUNAS_MODELOS_TREINO
        )
        df_historico_protocolos = ler_aba_opcional(
            'historico_protocolos', COLUNAS_HISTORICO_PROTOCOLOS
        )
        catalogo_exercicios = preparar_catalogo_exercicios(
            df_treinos_montador, df_biblioteca_montador
        )

        aba_biblioteca, aba_montar, aba_modelos, aba_copiar, aba_historico = st.tabs([
            'Biblioteca', 'Montar protocolo', 'Modelos', 'Copiar de aluno', 'Histórico'
        ])

        with aba_biblioteca:
            render_aba_biblioteca_exercicios(df_biblioteca_montador, df_treinos=df_treinos_montador)

        with aba_montar:
            exibir_confirmacoes_montador()
            protocolos_aluno = df_treinos_montador[
                df_treinos_montador['email_aluno'] == email_vinculado
            ].copy()
            nomes_protocolos = sorted(
                [nome for nome in protocolos_aluno['treino_nome'].dropna().astype(str).str.strip().unique() if nome],
                key=str.lower
            )
            modelos_disponiveis = sorted(
                [nome for nome in df_modelos_montador['modelo_nome'].dropna().astype(str).str.strip().unique() if nome],
                key=str.lower
            )

            montador_aberto = st.session_state.get('montador_email') == email_vinculado
            with st.expander('Novo protocolo, modelo ou protocolo existente', expanded=not montador_aberto):
                col_origem, col_item_origem = st.columns(2)
                with col_origem:
                    origem_montador = st.selectbox(
                        'Começar a partir de',
                        ['Novo protocolo', 'Protocolo atual', 'Modelo padronizado'],
                        key=f'montador_origem_{email_vinculado}'
                    )
                with col_item_origem:
                    if origem_montador == 'Protocolo atual':
                        item_origem = st.selectbox(
                            'Protocolo', nomes_protocolos or ['Nenhum protocolo cadastrado'],
                            key=f'montador_protocolo_origem_{email_vinculado}'
                        )
                    elif origem_montador == 'Modelo padronizado':
                        item_origem = st.selectbox(
                            'Modelo', modelos_disponiveis or ['Nenhum modelo cadastrado'],
                            key=f'montador_modelo_origem_{email_vinculado}'
                        )
                    else:
                        item_origem = ''
                if st.button('Abrir no montador', key=f'carregar_montador_{email_vinculado}', use_container_width=True):
                    if origem_montador == 'Protocolo atual' and item_origem in nomes_protocolos:
                        linhas_origem = protocolos_aluno[protocolos_aluno['treino_nome'].astype(str).str.strip() == item_origem]
                        iniciar_montador_treino(email_vinculado, item_origem, preparar_exercicios_editor(linhas_origem), 'protocolo')
                    elif origem_montador == 'Modelo padronizado' and item_origem in modelos_disponiveis:
                        linhas_origem = df_modelos_montador[df_modelos_montador['modelo_nome'].astype(str).str.strip() == item_origem]
                        nome_treino_modelo = str(linhas_origem.iloc[0].get('treino_nome', item_origem)).strip() or item_origem
                        iniciar_montador_treino(email_vinculado, nome_treino_modelo, preparar_exercicios_editor(linhas_origem), 'modelo')
                    else:
                        iniciar_montador_treino(email_vinculado, 'Novo treino', pd.DataFrame(columns=COLUNAS_EDITOR_TREINO), 'novo')
                    st.rerun()

            montador_aberto = st.session_state.get('montador_email') == email_vinculado
            if not montador_aberto:
                st.info('Escolha uma origem e toque em Abrir no montador.')
            else:
                st.divider()
                render_editor_protocolo(
                    email_vinculado,
                    nome_sel,
                    catalogo_exercicios,
                    df_treinos_todos=df_treinos_montador,
                    fechar_ao_publicar=False
                )

        with aba_modelos:
            render_aba_modelos_treino(df_modelos_montador, email_vinculado, permitir_carregar=True)

        with aba_copiar:
            render_aba_copiar_de_aluno(df_treinos_montador, df_alunos_coach, email_vinculado)

        with aba_historico:
            render_aba_historico_protocolos(df_historico_protocolos, email_vinculado)

    except Exception as e:
        if erro_quota_google(e):
            st.warning('O Google Sheets está temporariamente ocupado. Aguarde cerca de um minuto e tente novamente.')
        else:
            st.error(f'Não foi possível abrir o montador de treinos: {e}')

# --- 7. FUNÇÕES DE ENGAJAMENTO ---

def parse_data_br(valores):
    try:
        return pd.to_datetime(valores, dayfirst=True, errors="coerce", format="mixed")
    except TypeError:
        return pd.to_datetime(valores, dayfirst=True, errors="coerce")

RASCUNHO_TREINO_PARAM = "treino_em_andamento"
FUSO_BRASILIA = ZoneInfo("America/Sao_Paulo")
COLUNAS_RASCUNHO = [
    "email_aluno", "treino", "indice", "cargas_json",
    "repeticoes_json", "concluidos_json", "notas", "atualizado_em"
]

def agora_brasilia():
    return datetime.now(FUSO_BRASILIA)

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
        hoje = datetime.now().date()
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
    except:
        return None

def _montar_vencimento_mensal(dia, ano=None, mes=None):
    if not dia:
        return None
    hoje = datetime.now().date()
    ano = ano or hoje.year
    mes = mes or hoje.month
    import calendar as cal_lib
    ultimo_dia = cal_lib.monthrange(ano, mes)[1]
    return date(ano, mes, max(1, min(int(dia), ultimo_dia)))

def _proximo_mes(data_ref):
    ano = data_ref.year + (1 if data_ref.month == 12 else 0)
    mes = 1 if data_ref.month == 12 else data_ref.month + 1
    return ano, mes

def _data_vencimento_aluno(row):
    valor = _valor_linha(row, [
        "data_vencimento", "vencimento", "vencimento_pagamento",
        "dia_vencimento", "dia_pagamento", "dia_pgto"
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

    mes_ref = vencimento.month if vencimento else datetime.now().month
    ano_ref = vencimento.year if vencimento else datetime.now().year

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

def _formatar_numero_br(valor, casas=1):
    try:
        return f"{float(valor):.{casas}f}".replace(".", ",")
    except:
        return "-"

def _nome_mes_pt(mes):
    nomes = {
        1: "janeiro", 2: "fevereiro", 3: "março", 4: "abril",
        5: "maio", 6: "junho", 7: "julho", 8: "agosto",
        9: "setembro", 10: "outubro", 11: "novembro", 12: "dezembro"
    }
    return nomes.get(int(mes), "")

def gerar_feedback_mensal(nome_aluno, periodo_ref, df_treinos_mes, df_checkins_mes):
    primeiro_nome = str(nome_aluno).strip().split()[0] if str(nome_aluno).strip() else "Aluno"
    periodo_txt = f"{_nome_mes_pt(periodo_ref.month)} de {periodo_ref.year}"
    paragrafos = []

    if df_treinos_mes.empty:
        paragrafos.append(
            f"{primeiro_nome}, não foram encontrados treinos registrados em {periodo_txt}. "
            "Vamos revisar sua rotina e identificar o que dificultou a frequência para retomarmos com uma meta possível no próximo ciclo."
        )
    else:
        df_t = df_treinos_mes.copy().sort_values("data")
        df_t["data_dia"] = df_t["data"].dt.date
        dias = int(df_t["data_dia"].nunique())
        sessoes = int(df_t.groupby(["data_dia", "treino"]).ngroups) if "treino" in df_t.columns else dias

        if sessoes >= 12:
            leitura_frequencia = "uma frequência muito consistente"
        elif sessoes >= 8:
            leitura_frequencia = "uma boa base de consistência"
        else:
            leitura_frequencia = "um ponto de partida, com espaço para ganhar mais regularidade"
        paragrafos.append(
            f"{primeiro_nome}, em {periodo_txt} você realizou {sessoes} sessão(ões) em {dias} dia(s), "
            f"o que representa {leitura_frequencia}."
        )

        if "treino" in df_t.columns:
            distribuicao = df_t.groupby("treino")["data_dia"].nunique().sort_values(ascending=False)
            if len(distribuicao) > 1:
                mais_nome, mais_qtd = str(distribuicao.index[0]), int(distribuicao.iloc[0])
                menos_nome, menos_qtd = str(distribuicao.index[-1]), int(distribuicao.iloc[-1])
                if mais_qtd - menos_qtd >= 2:
                    paragrafos.append(
                        f"A distribuição ficou mais concentrada em {mais_nome} ({mais_qtd} sessão(ões)), "
                        f"enquanto {menos_nome} apareceu {menos_qtd} vez(es). Se ambos fazem parte do protocolo atual, "
                        "a prioridade será equilibrar melhor essa sequência antes de repetir o treino mais frequente."
                    )

        evolucoes = []
        if {"exercicio", "carga"}.issubset(df_t.columns):
            df_c = df_t.copy()
            df_c["carga"] = pd.to_numeric(df_c["carga"], errors="coerce")
            df_c = df_c.dropna(subset=["carga"]).sort_values("data")
            for exercicio, grupo in df_c.groupby("exercicio"):
                primeira = float(grupo.iloc[0]["carga"])
                ultima = float(grupo.iloc[-1]["carga"])
                if ultima > primeira:
                    evolucoes.append((ultima - primeira, str(exercicio), primeira, ultima))
        if evolucoes:
            delta, exercicio, primeira, ultima = max(evolucoes, key=lambda item: item[0])
            paragrafos.append(
                f"O principal destaque de carga foi {exercicio}, evoluindo de {_formatar_numero_br(primeira)} kg "
                f"para {_formatar_numero_br(ultima)} kg (+{_formatar_numero_br(delta)} kg). "
                "Esse avanço é positivo desde que repetições, amplitude e controle do movimento tenham sido mantidos."
            )
        else:
            paragrafos.append(
                "As cargas permaneceram estáveis no período. Isso não significa ausência de progresso: "
                "qualidade de execução, controle, amplitude e repetições também devem orientar o próximo aumento."
            )

    if df_checkins_mes.empty:
        paragrafos.append(
            "Não houve check-in no mês. Para tornar a próxima análise mais completa, registre peso, "
            "adesão, intensidade, sono, recuperação e desempenho nas datas combinadas."
        )
    else:
        qtd_checkins = len(df_checkins_mes)
        trecho_peso = ""
        if "peso" in df_checkins_mes.columns:
            pesos = pd.to_numeric(df_checkins_mes.sort_values("data")["peso"], errors="coerce").dropna()
            if len(pesos) >= 2:
                variacao = float(pesos.iloc[-1] - pesos.iloc[0])
                sinal = "+" if variacao > 0 else ""
                trecho_peso = f", com variação de peso de {sinal}{_formatar_numero_br(variacao)} kg"
        paragrafos.append(
            f"Foram realizados {qtd_checkins} check-in(s){trecho_peso}. "
            "Vamos continuar relacionando essas informações com desempenho, recuperação e objetivo atual."
        )

    if not df_treinos_mes.empty:
        paragrafos.append(
            "Para o próximo mês, o foco será manter maior regularidade, cumprir todos os blocos do protocolo "
            "e progredir carga somente quando a execução permanecer sólida."
        )

    return "\n\n".join(paragrafos)

def _preparar_dados_relatorio_mensal(nome_aluno, email_aluno, periodo_ref, df_treinos_mes, df_checkins_mes, observacoes=""):
    periodo_txt = f"{_nome_mes_pt(periodo_ref.month).title()} de {periodo_ref.year}"
    gerado_em = agora_brasilia().strftime("%d/%m/%Y às %H:%M")

    if not df_treinos_mes.empty:
        df_t = df_treinos_mes.copy()
        df_t["data_dia"] = df_t["data"].dt.date
        dias_treinados = int(df_t["data_dia"].nunique())
        sessoes = int(df_t.groupby(["data_dia", "treino"]).size().reset_index().shape[0]) if "treino" in df_t.columns else dias_treinados
        total_exercicios = int(len(df_t))
        primeiro_treino = df_t["data"].min().strftime("%d/%m/%Y")
        ultimo_treino = df_t["data"].max().strftime("%d/%m/%Y")
    else:
        df_t = pd.DataFrame()
        dias_treinados = 0
        sessoes = 0
        total_exercicios = 0
        primeiro_treino = "-"
        ultimo_treino = "-"

    peso_inicio = peso_fim = variacao_peso = "-"
    feedback_final = "Nenhum check-in registrado no mês."
    if not df_checkins_mes.empty:
        df_c_mes = df_checkins_mes.sort_values("data").copy()
        if "peso" in df_c_mes.columns:
            pesos = pd.to_numeric(df_c_mes["peso"], errors="coerce").dropna()
            if not pesos.empty:
                peso_inicio_val = pesos.iloc[0]
                peso_fim_val = pesos.iloc[-1]
                variacao_val = peso_fim_val - peso_inicio_val
                peso_inicio = f"{_formatar_numero_br(peso_inicio_val)} kg"
                peso_fim = f"{_formatar_numero_br(peso_fim_val)} kg"
                sinal = "+" if variacao_val > 0 else ""
                variacao_peso = f"{sinal}{_formatar_numero_br(variacao_val)} kg"
        if "feedback" in df_c_mes.columns:
            feedbacks = df_c_mes["feedback"].dropna().astype(str).str.strip()
            feedbacks = feedbacks[feedbacks != ""]
            if not feedbacks.empty:
                feedback_final = feedbacks.iloc[-1]

    treinos_resumo = []
    if not df_t.empty and "treino" in df_t.columns:
        resumo_treinos = df_t.groupby("treino").agg(
            dias=("data_dia", "nunique"),
            registros=("treino", "size")
        ).reset_index().sort_values(["dias", "registros"], ascending=False)
        for _, row in resumo_treinos.iterrows():
            treinos_resumo.append((str(row["treino"]), int(row["dias"]), int(row["registros"])))

    progressao = []
    if not df_t.empty and {"exercicio", "carga"}.issubset(df_t.columns):
        df_prog = df_t.copy()
        df_prog["carga"] = pd.to_numeric(df_prog["carga"], errors="coerce")
        df_prog = df_prog.dropna(subset=["carga"]).sort_values("data")
        itens = []
        for exercicio, grupo in df_prog.groupby("exercicio"):
            if grupo.empty:
                continue
            primeira = grupo.iloc[0]["carga"]
            ultima = grupo.iloc[-1]["carga"]
            delta = ultima - primeira
            if abs(delta) > 0.0001:
                itens.append((str(exercicio), primeira, ultima, delta))
        for exercicio, primeira, ultima, delta in sorted(itens, key=lambda x: abs(x[3]), reverse=True)[:8]:
            sinal = "+" if delta > 0 else ""
            progressao.append((
                exercicio,
                f"{_formatar_numero_br(primeira)} kg",
                f"{_formatar_numero_br(ultima)} kg",
                f"{sinal}{_formatar_numero_br(delta)} kg"
            ))

    return {
        "nome_aluno": str(nome_aluno),
        "email_aluno": str(email_aluno),
        "periodo_txt": periodo_txt,
        "gerado_em": gerado_em,
        "dias_treinados": dias_treinados,
        "sessoes": sessoes,
        "total_exercicios": total_exercicios,
        "primeiro_treino": primeiro_treino,
        "ultimo_treino": ultimo_treino,
        "peso_inicio": peso_inicio,
        "peso_fim": peso_fim,
        "variacao_peso": variacao_peso,
        "feedback_final": feedback_final,
        "observacoes": observacoes.strip() if observacoes.strip() else "Feedback não informado.",
        "treinos_resumo": treinos_resumo,
        "progressao": progressao,
    }


def gerar_relatorio_mensal_html(nome_aluno, email_aluno, periodo_ref, df_treinos_mes, df_checkins_mes, observacoes=""):
    dados = _preparar_dados_relatorio_mensal(
        nome_aluno, email_aluno, periodo_ref, df_treinos_mes, df_checkins_mes, observacoes
    )
    linhas_treinos = "".join(
        f"<tr><td>{html.escape(t)}</td><td>{d}</td><td>{r}</td></tr>"
        for t, d, r in dados["treinos_resumo"]
    ) or "<tr><td colspan='3'>Sem treinos registrados no mês.</td></tr>"
    linhas_progressao = "".join(
        f"<tr><td>{html.escape(ex)}</td><td>{p}</td><td>{u}</td><td>{dl}</td></tr>"
        for ex, p, u, dl in dados["progressao"]
    ) or "<tr><td colspan='4'>Nenhuma alteração de carga registrada no mês.</td></tr>"

    return f"""<!doctype html>
<html lang="pt-BR">
<head>
<meta charset="utf-8">
<title>Relatório mensal - {html.escape(dados['nome_aluno'])} - {dados['periodo_txt']}</title>
<style>
body {{ margin: 0; background: #0b0b0b; color: #f7f7f7; font-family: Arial, sans-serif; }}
.page {{ max-width: 900px; margin: 0 auto; padding: 40px 28px; }}
.brand {{ color: #f9c03d; font-weight: 800; letter-spacing: 2px; font-size: 14px; }}
h1 {{ margin: 12px 0 4px; font-size: 34px; }}
h2 {{ margin-top: 28px; color: #f9c03d; font-size: 18px; }}
.muted {{ color: #a8a8a8; }}
.grid {{ display: grid; grid-template-columns: repeat(4, 1fr); gap: 12px; margin-top: 22px; }}
.card {{ border: 1px solid #2a2a2a; background: #151515; border-radius: 8px; padding: 16px; }}
.label {{ color: #9d9d9d; font-size: 12px; text-transform: uppercase; letter-spacing: 1px; }}
.value {{ font-size: 24px; font-weight: 800; margin-top: 8px; }}
table {{ width: 100%; border-collapse: collapse; margin-top: 10px; background: #121212; }}
th, td {{ border-bottom: 1px solid #282828; text-align: left; padding: 10px; font-size: 14px; }}
th {{ color: #f9c03d; font-size: 12px; text-transform: uppercase; letter-spacing: 1px; }}
.note {{ white-space: pre-wrap; line-height: 1.6; background: #151515; border-left: 4px solid #f9c03d; padding: 16px; border-radius: 6px; }}
.footer {{ margin-top: 36px; color: #777; font-size: 12px; }}
@media print {{ body {{ background: white; color: #111; }} .card, table, .note {{ background: white; }} th, h2, .brand {{ color: #b98200; }} }}
</style>
</head>
<body>
<div class="page">
<div class="brand">JV PERFORMANCE</div>
<h1>Relatório de acompanhamento</h1>
<div class="muted">{dados['periodo_txt']} • {html.escape(dados['nome_aluno'])} • {html.escape(dados['email_aluno'])}</div>

<div class="grid">
<div class="card"><div class="label">Dias treinados</div><div class="value">{dados['dias_treinados']}</div></div>
<div class="card"><div class="label">Sessões</div><div class="value">{dados['sessoes']}</div></div>
<div class="card"><div class="label">Exercícios registrados</div><div class="value">{dados['total_exercicios']}</div></div>
<div class="card"><div class="label">Variação de peso</div><div class="value">{dados['variacao_peso']}</div></div>
</div>

<h2>Resumo do período</h2>
<table>
<tr><th>Primeiro treino</th><th>Último treino</th><th>Peso inicial</th><th>Peso final</th></tr>
<tr><td>{dados['primeiro_treino']}</td><td>{dados['ultimo_treino']}</td><td>{dados['peso_inicio']}</td><td>{dados['peso_fim']}</td></tr>
</table>

<h2>Frequência por treino</h2>
<table>
<tr><th>Treino</th><th>Dias</th><th>Registros</th></tr>
{linhas_treinos}
</table>

<h2>Alterações de carga</h2>
<table>
<tr><th>Exercício</th><th>Primeira carga</th><th>Última carga</th><th>Variação</th></tr>
{linhas_progressao}
</table>

<h2>Último relato do aluno</h2>
<div class="note">{html.escape(dados['feedback_final'])}</div>

<h2>Feedback mensal do coach</h2>
<div class="note">{html.escape(dados['observacoes'])}</div>

<div class="footer">Relatório gerado em {dados['gerado_em']}. Dados obtidos a partir dos registros do app.</div>
</div>
</body>
</html>"""


def gerar_relatorio_mensal_pdf(nome_aluno, email_aluno, periodo_ref, df_treinos_mes, df_checkins_mes, observacoes=""):
    """Gera o relatório mensal em PDF (bytes) via reportlab para envio direto ao aluno."""
    try:
        import io
        from reportlab.lib import colors
        from reportlab.lib.pagesizes import A4
        from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
        from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
    except ImportError:
        return None

    dados = _preparar_dados_relatorio_mensal(
        nome_aluno, email_aluno, periodo_ref, df_treinos_mes, df_checkins_mes, observacoes
    )
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(
        buffer, pagesize=A4,
        leftMargin=36, rightMargin=36, topMargin=36, bottomMargin=36
    )
    estilos = getSampleStyleSheet()
    cor_ouro = colors.HexColor("#C9921A")
    cor_texto = colors.HexColor("#181818")
    cor_cinza = colors.HexColor("#666666")
    cor_borda = colors.HexColor("#DDDDDD")
    cor_fundo_cab = colors.HexColor("#181818")

    st_brand = ParagraphStyle("Brand", parent=estilos["Normal"], fontSize=10, textColor=cor_ouro, fontName="Helvetica-Bold", spaceAfter=4)
    st_titulo = ParagraphStyle("Titulo", parent=estilos["Heading1"], fontSize=20, textColor=cor_texto, fontName="Helvetica-Bold", spaceAfter=4)
    st_sub = ParagraphStyle("Sub", parent=estilos["Normal"], fontSize=10, textColor=cor_cinza, spaceAfter=14)
    st_h2 = ParagraphStyle("H2", parent=estilos["Heading2"], fontSize=12, textColor=cor_ouro, fontName="Helvetica-Bold", spaceBefore=14, spaceAfter=6)
    st_nota = ParagraphStyle("Nota", parent=estilos["Normal"], fontSize=10, textColor=cor_texto, leading=14)
    st_rodape = ParagraphStyle("Rodape", parent=estilos["Normal"], fontSize=8, textColor=cor_cinza, spaceBefore=16)

    def _tabela_estilizada(linhas, col_widths=None):
        t = Table(linhas, colWidths=col_widths, hAlign="LEFT")
        t.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), cor_fundo_cab),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.HexColor("#F9C03D")),
            ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
            ("FONTSIZE", (0, 0), (-1, 0), 9),
            ("FONTSIZE", (0, 1), (-1, -1), 9),
            ("TEXTCOLOR", (0, 1), (-1, -1), cor_texto),
            ("GRID", (0, 0), (-1, -1), 0.5, cor_borda),
            ("TOPPADDING", (0, 0), (-1, -1), 6),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
            ("LEFTPADDING", (0, 0), (-1, -1), 8),
            ("RIGHTPADDING", (0, 0), (-1, -1), 8),
        ]))
        return t

    largura = A4[0] - 72
    elementos = [
        Paragraph("JV PERFORMANCE", st_brand),
        Paragraph("Relatório de Acompanhamento", st_titulo),
        Paragraph(
            f"{html.escape(dados['periodo_txt'])} &bull; {html.escape(dados['nome_aluno'])} &bull; {html.escape(dados['email_aluno'])}",
            st_sub
        ),
        _tabela_estilizada([
            ["Dias treinados", "Sessões", "Exercícios", "Variação de peso"],
            [str(dados["dias_treinados"]), str(dados["sessoes"]), str(dados["total_exercicios"]), dados["variacao_peso"]],
        ], col_widths=[largura / 4] * 4),
        Spacer(1, 10),
        Paragraph("Resumo do período", st_h2),
        _tabela_estilizada([
            ["Primeiro treino", "Último treino", "Peso inicial", "Peso final"],
            [dados["primeiro_treino"], dados["ultimo_treino"], dados["peso_inicio"], dados["peso_fim"]],
        ], col_widths=[largura / 4] * 4),
        Paragraph("Frequência por treino", st_h2),
        _tabela_estilizada(
            [["Treino", "Dias", "Registros"]] + (
                [[t, str(d), str(r)] for t, d, r in dados["treinos_resumo"]]
                or [["Sem treinos registrados no mês.", "-", "-"]]
            ),
            col_widths=[largura * 0.6, largura * 0.2, largura * 0.2]
        ),
        Paragraph("Alterações de carga", st_h2),
        _tabela_estilizada(
            [["Exercício", "Primeira carga", "Última carga", "Variação"]] + (
                [[ex, p, u, dl] for ex, p, u, dl in dados["progressao"]]
                or [["Nenhuma alteração de carga registrada no mês.", "-", "-", "-"]]
            ),
            col_widths=[largura * 0.46, largura * 0.18, largura * 0.18, largura * 0.18]
        ),
        Paragraph("Último relato do aluno", st_h2),
        Paragraph(html.escape(dados["feedback_final"]).replace("\n", "<br/>"), st_nota),
        Paragraph("Feedback mensal do coach", st_h2),
        Paragraph(html.escape(dados["observacoes"]).replace("\n", "<br/>"), st_nota),
        Paragraph(f"Relatório gerado em {dados['gerado_em']}.", st_rodape),
    ]
    doc.build(elementos)
    return buffer.getvalue()


def normalizar_whatsapp(valor) -> str:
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
        texto = texto.split(".")[0]
    else:
        try:
            if "e+" in texto.lower():
                texto = str(int(round(float(texto))))
        except Exception:
            pass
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


def _estilizar_grafico_jv(fig, titulo_y: str = ""):
    fig.update_layout(
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(18,17,17,0.85)",
        font=dict(color="#cccccc", family="Inter, sans-serif", size=12),
        margin=dict(l=12, r=12, t=24, b=12),
        height=260,
        xaxis=dict(title="", gridcolor="rgba(255,255,255,0.06)", showline=False),
        yaxis=dict(title=titulo_y, gridcolor="rgba(255,255,255,0.06)", showline=False),
        hovermode="x unified",
    )
    fig.update_traces(line=dict(color="#F9C03D", width=2.5), marker=dict(color="#F9C03D", size=7))
    return fig


def render_graficos_evolucao(df_treinos_hist: pd.DataFrame, df_checkins_hist: pd.DataFrame, email_aluno: str, key_prefix: str):
    """Renderiza gráficos de evolução de carga por exercício e peso corporal."""
    email_norm = str(email_aluno or "").strip().lower()
    col_g1, col_g2 = st.columns(2)

    with col_g1:
        st.markdown("**🏋️ Progressão de carga**")
        df_ex = pd.DataFrame()
        if df_treinos_hist is not None and not df_treinos_hist.empty and {"email_aluno", "exercicio", "carga", "data"}.issubset(df_treinos_hist.columns):
            df_ex = df_treinos_hist.copy()
            df_ex["email_aluno"] = df_ex["email_aluno"].astype(str).str.strip().str.lower()
            df_ex = df_ex[df_ex["email_aluno"] == email_norm].copy()
            df_ex["data_dt"] = parse_data_br(df_ex["data"])
            df_ex["carga_num"] = pd.to_numeric(df_ex["carga"], errors="coerce")
            df_ex["exercicio"] = df_ex["exercicio"].fillna("").astype(str).str.strip()
            df_ex = df_ex.dropna(subset=["data_dt", "carga_num"])
            df_ex = df_ex[(df_ex["exercicio"] != "") & (df_ex["carga_num"] > 0)].sort_values("data_dt")

        if df_ex.empty:
            st.info("Ainda não há registros de carga suficientes para gerar o gráfico.")
        else:
            contagem_ex = df_ex["exercicio"].value_counts()
            opcoes_ex = contagem_ex.index.tolist()
            ex_sel = st.selectbox(
                "Exercício",
                opcoes_ex,
                key=f"graf_ex_{key_prefix}_{email_norm}"
            )
            serie_ex = df_ex[df_ex["exercicio"] == ex_sel].copy()
            serie_ex["Data"] = serie_ex["data_dt"].dt.strftime("%d/%m/%Y")
            fig_ex = px.line(
                serie_ex,
                x="data_dt",
                y="carga_num",
                markers=True,
                hover_data={"Data": True, "data_dt": False, "carga_num": ":.1f"},
                labels={"carga_num": "Carga (kg)"},
            )
            st.plotly_chart(_estilizar_grafico_jv(fig_ex, "Carga (kg)"), use_container_width=True)

    with col_g2:
        st.markdown("**⚖️ Evolução de peso corporal**")
        df_peso = pd.DataFrame()
        if df_checkins_hist is not None and not df_checkins_hist.empty and {"email", "data", "peso"}.issubset(df_checkins_hist.columns):
            df_peso = df_checkins_hist.copy()
            df_peso["email"] = df_peso["email"].astype(str).str.strip().str.lower()
            df_peso = df_peso[df_peso["email"] == email_norm].copy()
            df_peso["data_dt"] = parse_data_br(df_peso["data"])
            df_peso["peso_num"] = pd.to_numeric(df_peso["peso"], errors="coerce")
            df_peso = df_peso.dropna(subset=["data_dt", "peso_num"])
            df_peso = df_peso[df_peso["peso_num"] > 0].sort_values("data_dt")

        if df_peso.empty:
            st.info("Ainda não há pesos registrados nos check-ins.")
        else:
            df_peso["Data"] = df_peso["data_dt"].dt.strftime("%d/%m/%Y")
            fig_peso = px.line(
                df_peso,
                x="data_dt",
                y="peso_num",
                markers=True,
                hover_data={"Data": True, "data_dt": False, "peso_num": ":.1f"},
                labels={"peso_num": "Peso (kg)"},
            )
            st.plotly_chart(_estilizar_grafico_jv(fig_peso, "Peso (kg)"), use_container_width=True)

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
    chave_pix = _valor_linha(ultimo, ["chave_pix"], _valor_linha(aluno_row, ["chave_pix"], ""))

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
        border-right: 1px solid rgba(255,255,255,0.04) !important;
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
        "<p style='color:#F9C03D;font-family:Space Grotesk;font-weight:900;font-size:1rem;letter-spacing:2px;text-transform:uppercase;'>JV Performance</p>",
        unsafe_allow_html=True
    )
    st.sidebar.markdown(
        f"<p style='color:#555;font-family:Inter;font-size:11px;margin-top:-12px;'>{st.session_state.email}</p>",
        unsafe_allow_html=True
    )
    st.sidebar.divider()

    if st.sidebar.button("↩ Sair", use_container_width=True):
        limpar_login_persistente()
        # Reseta estado para defaults
        for k, v in defaults.items():
            st.session_state[k] = v
        # 3. saindo=True DEPOIS do reset (impede cookie de relogar)
        st.session_state.saindo = True
        time.sleep(0.3)
        st.rerun()

    st.sidebar.divider()

    # ---- PAINEL DO COACH ----
    ativar_dashboard = st.session_state.email == EMAIL_COACH
    nome_aluno_sidebar = 'Nenhum aluno selecionado'
    if st.session_state.email == EMAIL_COACH:
        st.sidebar.divider()
        st.sidebar.subheader("🛠 PAINEL DO COACH")
        st.sidebar.caption("Visão geral e movimentação de alunos")
        apenas_ativos_coach = st.sidebar.checkbox(
            "Mostrar apenas alunos ativos",
            value=True,
            key="coach_apenas_ativos",
            help="Desmarque para exibir também ex-alunos/inativos na lista e nas tabelas."
        )
        try:
            df_alunos_sidebar = ler_sem_cache("usuarios")
            if not df_alunos_sidebar.empty and {'email', 'nome'}.issubset(df_alunos_sidebar.columns):
                df_alunos_sidebar['email'] = df_alunos_sidebar['email'].astype(str).str.strip().str.lower()
                df_alunos_sidebar = df_alunos_sidebar[
                    df_alunos_sidebar['email'] != EMAIL_COACH.lower()
                ].copy().sort_values('nome', key=lambda s: s.astype(str).str.lower())
                if apenas_ativos_coach:
                    df_alunos_sidebar = df_alunos_sidebar[
                        df_alunos_sidebar.apply(lambda a: acesso_aluno_ativo(a.get('acesso_ativo', True)), axis=1)
                    ].copy()
                df_alunos_sidebar['_nome_base'] = df_alunos_sidebar['nome'].fillna('').astype(str).str.strip()
                df_alunos_sidebar['_rotulo_sidebar'] = df_alunos_sidebar.apply(
                    lambda aluno: (
                        f"🔴 {aluno['_nome_base']} · INATIVO"
                        if not acesso_aluno_ativo(aluno.get('acesso_ativo', True))
                        else aluno['_nome_base']
                    ),
                    axis=1
                )
                mapa_alunos_sidebar = dict(
                    zip(df_alunos_sidebar['_rotulo_sidebar'], df_alunos_sidebar['_nome_base'])
                )
                opcoes_sidebar = ['Nenhum aluno selecionado'] + list(mapa_alunos_sidebar.keys())
                aluno_rotulo_sidebar = st.sidebar.selectbox(
                    "Aluno para movimentar",
                    opcoes_sidebar,
                    key="coach_aluno_sidebar_select"
                )
                nome_aluno_sidebar = mapa_alunos_sidebar.get(aluno_rotulo_sidebar, 'Nenhum aluno selecionado')
            else:
                st.sidebar.info("Nenhum aluno cadastrado.")
        except Exception:
            st.sidebar.warning("Não foi possível carregar os alunos agora.")

        with st.sidebar.expander("Adicionar novo aluno", expanded=False):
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
                                "chave_pix": nova_chave_pix.strip(),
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
                df_checkins_resumo = carregar_checkins_seguro()
                registros_validos = pd.DataFrame()
                if not df_coach.empty and 'email_aluno' in df_coach.columns and 'data' in df_coach.columns:
                    registros_validos = df_coach.copy()
                    registros_validos['email_aluno'] = registros_validos['email_aluno'].astype(str).str.strip().str.lower()
                    registros_validos['data_dt'] = parse_data_br(registros_validos['data'])
                    registros_validos = registros_validos.dropna(subset=['data_dt'])
                    registros_validos['data_dia'] = registros_validos['data_dt'].dt.date

                linhas_controle = []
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
                    linhas_controle.append({
                        'Aluno': nome_aluno,
                        'Último treino': ultima_data.strftime('%d/%m/%Y') if ultima_data else '-',
                        'Situação': situacao,
                        'Meta semanal': frequencia_semana,
                        'Check-in': info_ci['rotulo_coach'],
                        'Atenção': info_alerta['rotulo'],
                        '_alerta_nivel': info_alerta['nivel'],
                        '_alerta_detalhe': info_alerta['detalhe'],
                        '_dias_ordem': dias_sem if dias_sem is not None else 9999,
                        '_ordem': ordem_situacao
                    })

                df_controle = pd.DataFrame(linhas_controle)
                st.markdown('### 📌 Frequência')
                if df_controle.empty:
                    st.info('Nenhum aluno cadastrado.')
                else:
                    alertas_graves = df_controle[df_controle['_alerta_nivel'] >= 2]
                    alertas_leves = df_controle[df_controle['_alerta_nivel'] == 1]
                    if not alertas_graves.empty or not alertas_leves.empty:
                        avisos_txt = []
                        for _, r_al in alertas_graves.iterrows():
                            det = f" ({r_al['_alerta_detalhe']})" if r_al['_alerta_detalhe'] else ""
                            avisos_txt.append(f"🔴 **{r_al['Aluno']}**: dor no treino{det}")
                        for _, r_al in alertas_leves.iterrows():
                            det = f" ({r_al['_alerta_detalhe']})" if r_al['_alerta_detalhe'] else ""
                            avisos_txt.append(f"🟡 **{r_al['Aluno']}**: {r_al['Atenção'].replace('🟡 ', '')}{det}")
                        st.warning("Alertas do último check-in:\n\n" + "\n".join(f"- {item}" for item in avisos_txt))
                    st.dataframe(
                        df_controle.sort_values(['_ordem', '_dias_ordem'], ascending=[True, True]).drop(
                            columns=['_ordem', '_dias_ordem', '_alerta_nivel', '_alerta_detalhe']
                        ),
                        hide_index=True,
                        use_container_width=True
                    )

                st.markdown('### 💳 Pagamentos')
                try:
                    df_pag_resumo = carregar_pagamentos_seguro()
                    linhas_pag_resumo = []
                    for _, aluno_pag in df_alunos_overview.iterrows():
                        info_pag = status_pagamento_aluno(aluno_pag, df_pag_resumo)
                        nome_pag = str(aluno_pag.get('nome', info_pag['email'])).strip() or info_pag['email']
                        vencimento_pag = info_pag['vencimento']
                        dias_pag = info_pag['dias']
                        if info_pag['pago']:
                            status_pag = f"🟢 {info_pag['status']}"
                            ordem_pag = 3
                        elif dias_pag is None:
                            status_pag = '⚪ Sem vencimento cadastrado'
                            ordem_pag = 4
                        elif dias_pag < 0:
                            status_pag = f"🔴 {info_pag['status']}"
                            ordem_pag = 1
                        elif dias_pag <= 5:
                            status_pag = f"🟡 {info_pag['status']}"
                            ordem_pag = 2
                        else:
                            status_pag = f"⚪ {info_pag['status']}"
                            ordem_pag = 3
                        linhas_pag_resumo.append({
                            'Aluno': nome_pag,
                            'Vencimento cadastrado': vencimento_pag.strftime('%d/%m/%Y') if vencimento_pag else '-',
                            'Status': status_pag,
                            '_ordem': ordem_pag,
                            '_dias': dias_pag if dias_pag is not None else 9999,
                        })
                    df_pag_resumo_tabela = pd.DataFrame(linhas_pag_resumo)
                    if df_pag_resumo_tabela.empty:
                        st.info('Nenhum aluno para acompanhar pagamentos.')
                    else:
                        st.dataframe(
                            df_pag_resumo_tabela.sort_values(['_ordem', '_dias', 'Aluno']).drop(columns=['_ordem', '_dias']),
                            hide_index=True,
                            use_container_width=True
                        )
                except Exception as e:
                    st.error(f'Erro ao carregar pagamentos: {e}')

            st.divider()
            if df_alunos_coach.empty:
                st.info("Nenhum aluno cadastrado para acompanhamento.")
                st.stop()
            if nome_aluno_sidebar == 'Nenhum aluno selecionado':
                st.info('Selecione um aluno na barra lateral para abrir o detalhe e fazer movimentações.')
                st.stop()

            df_alunos_select = df_alunos_coach.sort_values('nome', key=lambda s: s.astype(str).str.lower()).copy()
            aluno_selecionado = df_alunos_select[
                df_alunos_select['nome'].astype(str) == str(nome_aluno_sidebar)
            ]
            if aluno_selecionado.empty:
                st.warning('O aluno selecionado não foi encontrado. Escolha novamente na barra lateral.')
                st.stop()
            nome_sel = str(nome_aluno_sidebar)
            email_vinculado = aluno_selecionado['email'].iloc[0]
            st.markdown(f"### 👤 Detalhe de {html.escape(nome_sel)}")

            with st.expander("Acesso ao aplicativo", expanded=False):
                acesso_atual = acesso_aluno_ativo(aluno_selecionado.iloc[0].get('acesso_ativo', True))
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

            with st.expander("✏️ Editar cadastro, mensalidade e senha", expanded=False):
                linha_cad = aluno_selecionado.iloc[0]
                valor_cad_num = pd.to_numeric(linha_cad.get('valor', 0), errors='coerce')
                valor_cad_atual = float(valor_cad_num) if pd.notna(valor_cad_num) else 0.0
                venc_cad_num = pd.to_numeric(linha_cad.get('vencimento', 10), errors='coerce')
                venc_cad_atual = max(1, min(31, int(venc_cad_num))) if pd.notna(venc_cad_num) else 10
                pix_bruto = linha_cad.get('chave_pix', '')
                pix_cad_atual = '' if pd.isna(pix_bruto) or str(pix_bruto).strip().lower() in ('nan', 'none') else str(pix_bruto).strip()
                wpp_cad_atual = normalizar_whatsapp(linha_cad.get('whatsapp', ''))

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
                                df_usuarios_edit.loc[mascara_cad, 'chave_pix'] = edit_pix.strip()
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

            with st.expander("📣 Recado no app e WhatsApp", expanded=False):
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
                        "para eu analisar sua evolução e ajustar os treinos 💪🏼"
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
                    st.caption("Cadastre o WhatsApp do aluno acima para liberar os atalhos de cobrança e check-in.")

            st.divider()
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

            st.markdown("### 📅 Calendário de Treinos")
            if df_aluno.empty:
                st.info(f"{nome_sel} ainda não possui treinos com data válida.")
                meses_disponiveis = [pd.Period(datetime.now(), freq='M')]
            else:
                meses_disponiveis = sorted(df_aluno['data'].dt.to_period('M').unique(), reverse=True)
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

            st.markdown("### 📈 Evolução de Cargas e Peso")
            df_ci_coach_graf = carregar_checkins_seguro()
            render_graficos_evolucao(df_coach, df_ci_coach_graf, email_vinculado, key_prefix="coach")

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
                        'biblioteca_exercicios', COLUNAS_BIBLIOTECA_EXERCICIOS
                    )
                    df_modelos_inline = ler_aba_opcional(
                        'modelos_treino', COLUNAS_MODELOS_TREINO
                    )
                    df_historico_inline = ler_aba_opcional(
                        'historico_protocolos', COLUNAS_HISTORICO_PROTOCOLOS
                    )
                    aba_mod_inline, aba_cop_inline, aba_hist_inline, aba_bib_inline = st.tabs([
                        'Modelos', 'Copiar de aluno', 'Histórico', 'Biblioteca'
                    ])
                    with aba_mod_inline:
                        render_aba_modelos_treino(df_modelos_inline, email_vinculado, permitir_carregar=True)
                    with aba_cop_inline:
                        render_aba_copiar_de_aluno(df_treinos_todos, df_alunos_coach, email_vinculado)
                    with aba_hist_inline:
                        render_aba_historico_protocolos(df_historico_inline, email_vinculado)
                    with aba_bib_inline:
                        render_aba_biblioteca_exercicios(df_biblioteca_inline, key_suffix='_inline', df_treinos=df_treinos_todos)

                if st.session_state.get('montador_email') == email_vinculado:
                    if df_biblioteca_inline is None:
                        df_biblioteca_inline = ler_aba_opcional(
                            'biblioteca_exercicios', COLUNAS_BIBLIOTECA_EXERCICIOS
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
                        df_treinos_todos=df_treinos_todos,
                        fechar_ao_publicar=True
                    )
            except Exception as e:
                if erro_quota_google(e):
                    st.warning("O Google Sheets está temporariamente ocupado. Aguarde cerca de um minuto e tente novamente.")
                else:
                    st.warning(f"Não foi possível carregar o protocolo de treino: {e}")

            st.divider()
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
            except:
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

            st.divider()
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
                    data_pago = st.date_input('Data do pagamento', value=datetime.now().date(), key=f'data_pago_{email_vinculado}')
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
                chave_pix_aluno = str(_valor_linha(aluno_pagamento, ['chave_pix'], '')).strip()
                if not chave_pix_aluno:
                    coluna_email_pix = _coluna_email_pagamento(df_pag_aluno_alerta)
                    if coluna_email_pix and 'chave_pix' in df_pag_aluno_alerta.columns:
                        pix_historico = df_pag_aluno_alerta[
                            df_pag_aluno_alerta[coluna_email_pix].astype(str).str.strip().str.lower()
                            == st.session_state.email.lower()
                        ]
                        if not pix_historico.empty:
                            chave_pix_aluno = str(pix_historico.iloc[-1].get('chave_pix', '') or '').strip()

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

        # ---- ABAS: TREINO | CHECK-IN | EVOLUÇÃO ----
        if st.session_state.aba_ativa not in ('treino', 'checkin', 'evolucao'):
            st.session_state.aba_ativa = 'treino'

        if info_checkin_aluno['pendente_aviso'] and st.session_state.aba_ativa != 'checkin':
            texto_lembrete = (
                "Hoje é sexta-feira! Atualize seu check-in semanal e conte como foi sua semana de treinos."
                if info_checkin_aluno['eh_sexta']
                else "Seu check-in desta semana ainda está pendente. Leva cerca de 30 segundos para responder."
            )
            st.markdown(f"""
                <div class='coach-alert'>
                    <div class='coach-alert-header'>
                        <span class='coach-alert-label'>📝 Check-in da Semana</span>
                        <span class='coach-alert-dot'></span>
                    </div>
                    <div class='coach-alert-texto'>{html.escape(texto_lembrete)}</div>
                </div>
            """, unsafe_allow_html=True)
            if st.button("📝 Fazer meu check-in agora", key="btn_atalho_checkin_semanal", use_container_width=True):
                st.session_state.aba_ativa = 'checkin'
                st.rerun()

        col_t, col_c, col_e = st.columns(3)
        with col_t:
            is_treino = st.session_state.aba_ativa == 'treino'
            st.markdown(f'<div class="{"btn-primary" if is_treino else ""}">', unsafe_allow_html=True)
            if st.button("🏋️ Treino", key="tab_treino", use_container_width=True):
                st.session_state.aba_ativa = 'treino'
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
        # ABA: CHECK-IN
        # ==========================================================
        if st.session_state.aba_ativa == 'checkin':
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
            render_graficos_evolucao(historico_geral, df_checkins_aluno, st.session_state.email, key_prefix="atleta")

            st.divider()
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
                prs = (
                    meus_regs.sort_values(['carga_num', 'data_dt'], ascending=[False, False])
                    .drop_duplicates(subset=['exercicio'], keep='first')
                    .sort_values('exercicio', key=lambda s: s.astype(str).str.lower())
                )
                linhas_pr_html = "".join(
                    f"<div class='pr-row'>"
                    f"<div><div class='pr-nome'>{html.escape(str(r['exercicio']))}</div>"
                    f"<div class='pr-data'>{r['data_dt'].strftime('%d/%m/%Y')}</div></div>"
                    f"<div class='pr-carga'>{_formatar_numero_br(r['carga_num'])} kg</div>"
                    f"</div>"
                    for _, r in prs.iterrows()
                )
                st.markdown(
                    f"<div style='background:rgba(18,17,17,0.95);border:1px solid rgba(255,255,255,0.06);border-radius:14px;overflow:hidden;'>{linhas_pr_html}</div>",
                    unsafe_allow_html=True
                )

                st.markdown("<br>", unsafe_allow_html=True)
                st.markdown("##### 📋 Últimos treinos realizados")
                meus_regs['data_dia'] = meus_regs['data_dt'].dt.date
                if 'treino' not in meus_regs.columns:
                    meus_regs['treino'] = 'Treino'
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
                                }}
                                .timer-grid {{ display: grid; grid-template-columns: repeat(5, 1fr); gap: 6px; }}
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
                                    <button class="timer-btn" onclick="startTimer(30)">30s</button>
                                    <button class="timer-btn" onclick="startTimer(60)">60s</button>
                                    <button class="timer-btn" onclick="startTimer(90)">90s</button>
                                    <button class="timer-btn" onclick="startTimer(120)">120s</button>
                                    <button class="timer-btn timer-stop" onclick="stopTimer()">Parar</button>
                                </div>
                            </div>
                            <script>
                                let intervalId = null;
                                let remaining = 0;
                                const display = document.getElementById('{timer_id}_display');
                                function renderTimer() {{
                                    const min = String(Math.floor(remaining / 60)).padStart(2, '0');
                                    const sec = String(remaining % 60).padStart(2, '0');
                                    display.textContent = `${{min}}:${{sec}}`;
                                }}
                                function stopTimer() {{
                                    if (intervalId) clearInterval(intervalId);
                                    intervalId = null;
                                }}
                                function startTimer(seconds) {{
                                    stopTimer();
                                    remaining = seconds;
                                    display.style.fontSize = '20px';
                                    display.style.color = '#f9c03d';
                                    renderTimer();
                                    intervalId = setInterval(() => {{
                                        remaining -= 1;
                                        renderTimer();
                                        if (remaining <= 0) {{
                                            stopTimer();
                                            display.textContent = 'CONCLUÍDO!';
                                            display.style.fontSize = '15px';
                                            display.style.color = '#7bd88f';
                                            if (navigator.vibrate) navigator.vibrate([200, 100, 200]);
                                        }}
                                    }}, 1000);
                                }}
                            </script>
                        """, height=102)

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
                                            "data": datetime.now().strftime("%d/%m/%Y %H:%M:%S"),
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
