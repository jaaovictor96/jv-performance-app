import difflib
import html
import json
import re
import unicodedata
import urllib.error
import urllib.parse
import urllib.request

import pandas as pd
import streamlit as st

from utilitarios import agora_brasilia, erro_quota_google, parse_data_br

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
    """Garante a estrutura usada pelo montador, inclusive em abas antigas."""
    if df is None:
        df = pd.DataFrame()
    resultado = df.copy()
    for coluna in colunas:
        if coluna not in resultado.columns:
            resultado[coluna] = ""
    return resultado


def ler_aba_opcional(worksheet, colunas, ler_sem_cache):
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


def garantir_aba_montador(worksheet, colunas, conn, ler_sem_cache, limpar_cache):
    try:
        return dataframe_com_colunas(ler_sem_cache(worksheet), colunas)
    except Exception:
        conn.create(worksheet=worksheet, data=pd.DataFrame(columns=colunas))
        limpar_cache()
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
    confirmacao_publicacao = st.session_state.pop("montador_publicado", None)
    if confirmacao_publicacao:
        st.success(confirmacao_publicacao)
        st.toast("Protocolo publicado!", icon="✅")
    confirmacao_arquivamento = st.session_state.pop("montador_arquivado", None)
    if confirmacao_arquivamento:
        st.success(confirmacao_arquivamento)
        st.toast("Treino arquivado!", icon="✅")
    confirmacao_exclusao = st.session_state.pop("montador_excluido", None)
    if confirmacao_exclusao:
        st.success(confirmacao_exclusao)
        st.toast("Protocolo excluído!", icon="🗑️")


def render_aba_biblioteca_exercicios(
    df_biblioteca_montador,
    conn,
    ler_sem_cache,
    limpar_cache,
    key_suffix="",
    df_treinos=None,
):
    confirmacao_drive = st.session_state.pop(f"drive_sync_ok{key_suffix}", None)
    if confirmacao_drive:
        st.success(confirmacao_drive)
        st.toast("Vídeos vinculados!", icon="✅")

    if df_biblioteca_montador.empty:
        st.info("A biblioteca ainda não foi criada. Os exercícios já usados nos protocolos aparecem como catálogo inicial.")
    else:
        filtro_biblioteca = st.text_input(
            "Buscar exercício",
            placeholder="Nome, grupo muscular ou equipamento",
            key=f"filtro_biblioteca_exercicios{key_suffix}",
        ).strip().lower()
        visualizacao_biblioteca = df_biblioteca_montador.copy()
        if filtro_biblioteca:
            mascara_busca = visualizacao_biblioteca.astype(str).apply(
                lambda coluna: coluna.str.lower().str.contains(filtro_biblioteca, na=False)
            ).any(axis=1)
            visualizacao_biblioteca = visualizacao_biblioteca[mascara_busca]
        st.dataframe(
            visualizacao_biblioteca.rename(columns={
                "exercicio": "Exercício",
                "grupo_muscular": "Grupo muscular",
                "equipamento": "Equipamento",
                "video_url": "Vídeo",
                "instrucoes": "Instruções",
            }),
            hide_index=True,
            use_container_width=True,
        )

    with st.expander("🔄 Sincronizar vídeos do Google Drive", expanded=bool(st.session_state.get(f"drive_preview{key_suffix}") is not None)):
        st.caption(
            "Cole o link ou ID da pasta do Drive onde estão seus vídeos. "
            "A pasta precisa estar compartilhada como Leitor com o client_email da conta de serviço."
        )
        if "drive_pasta_videos_url" not in st.session_state:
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
                "Link ou ID da pasta no Drive",
                value=st.session_state.get("drive_pasta_videos_url", ""),
                placeholder="https://drive.google.com/drive/folders/...",
                key=f"drive_folder_input{key_suffix}",
            )
        with col_btn_drive:
            st.markdown("<div style='height:28px'></div>", unsafe_allow_html=True)
            buscar_drive = st.button(
                "🔍 Buscar vídeos",
                key=f"btn_buscar_drive{key_suffix}",
                use_container_width=True,
            )

        if buscar_drive:
            st.session_state.drive_pasta_videos_url = pasta_drive_input.strip()
            try:
                with st.spinner("Lendo vídeos da pasta do Google Drive..."):
                    videos_drive, email_sa = listar_videos_pasta_drive(pasta_drive_input)
                if not videos_drive:
                    st.session_state.pop(f"drive_preview{key_suffix}", None)
                    st.info(
                        f"Nenhum vídeo encontrado nessa pasta. Confirme se ela foi compartilhada com {email_sa}."
                    )
                else:
                    st.session_state[f"drive_preview{key_suffix}"] = _sugerir_vinculos_drive(
                        videos_drive, df_biblioteca_montador, df_treinos
                    )
                    st.rerun()
            except Exception as e:
                st.error(f"Não foi possível buscar os vídeos no Drive: {e}")

        df_preview_drive = st.session_state.get(f"drive_preview{key_suffix}")
        if isinstance(df_preview_drive, pd.DataFrame) and not df_preview_drive.empty:
            st.caption(
                f"{len(df_preview_drive)} vídeo(s) encontrado(s). Confira a correspondência e ajuste os nomes se precisar:"
            )
            df_drive_editado = st.data_editor(
                df_preview_drive,
                hide_index=True,
                use_container_width=True,
                column_config={
                    "incluir": st.column_config.CheckboxColumn("Incluir", default=True),
                    "exercicio": st.column_config.TextColumn("Exercício no app", required=True),
                    "grupo_muscular": st.column_config.TextColumn("Grupo muscular"),
                    "arquivo_drive": st.column_config.TextColumn("Arquivo no Drive", disabled=True),
                    "correspondencia": st.column_config.TextColumn("Correspondência", disabled=True),
                    "video_url": st.column_config.TextColumn("Link do vídeo"),
                },
                key=f"editor_drive_preview{key_suffix}",
            )
            backfill_treinos = st.checkbox(
                "Preencher também nos treinos já cadastrados dos alunos que estiverem sem vídeo",
                value=True,
                key=f"drive_backfill_treinos{key_suffix}",
            )
            col_salvar_drv, col_limpar_drv = st.columns(2)
            with col_salvar_drv:
                confirmar_drive = st.button(
                    "✅ Salvar vínculos na biblioteca",
                    key=f"btn_salvar_drive{key_suffix}",
                    type="primary",
                    use_container_width=True,
                )
            with col_limpar_drv:
                if st.button(
                    "Cancelar prévia",
                    key=f"btn_limpar_drive{key_suffix}",
                    use_container_width=True,
                ):
                    st.session_state.pop(f"drive_preview{key_suffix}", None)
                    st.rerun()

            if confirmar_drive:
                selecionados = df_drive_editado[df_drive_editado["incluir"] == True].copy()
                selecionados["exercicio"] = selecionados["exercicio"].fillna("").astype(str).str.strip()
                selecionados["video_url"] = selecionados["video_url"].fillna("").astype(str).str.strip()
                selecionados = selecionados[(selecionados["exercicio"] != "") & (selecionados["video_url"] != "")]
                if selecionados.empty:
                    st.warning("Marque pelo menos um vídeo válido para salvar.")
                else:
                    try:
                        df_bib_atual = garantir_aba_montador(
                            "biblioteca_exercicios", COLUNAS_BIBLIOTECA_EXERCICIOS, conn, ler_sem_cache, limpar_cache
                        )
                        existentes_map = {}
                        if not df_bib_atual.empty:
                            for _, row_b in df_bib_atual.iterrows():
                                ch = str(row_b.get("exercicio", "")).strip().lower()
                                if ch:
                                    existentes_map[ch] = row_b

                        novas_linhas_bib = []
                        chaves_atualizadas = set()
                        mapa_videos_salvos = {}
                        for _, row_s in selecionados.iterrows():
                            nome_ex = row_s["exercicio"]
                            ch = nome_ex.lower()
                            chaves_atualizadas.add(ch)
                            antigo = existentes_map.get(ch, {})
                            grupo_final = str(row_s.get("grupo_muscular", "") or "").strip() or str(antigo.get("grupo_muscular", "") or "").strip()
                            equip_final = str(antigo.get("equipamento", "") or "").strip()
                            instr_final = str(antigo.get("instrucoes", "") or "").strip()
                            url_final = row_s["video_url"]
                            mapa_videos_salvos[ch] = url_final
                            novas_linhas_bib.append({
                                "exercicio": nome_ex,
                                "grupo_muscular": grupo_final,
                                "equipamento": equip_final,
                                "video_url": url_final,
                                "instrucoes": instr_final,
                            })

                        if not df_bib_atual.empty:
                            ch_series = df_bib_atual["exercicio"].fillna("").astype(str).str.strip().str.lower()
                            df_bib_restante = df_bib_atual[~ch_series.isin(chaves_atualizadas)].copy()
                        else:
                            df_bib_restante = pd.DataFrame(columns=COLUNAS_BIBLIOTECA_EXERCICIOS)

                        df_bib_final = pd.concat(
                            [df_bib_restante, pd.DataFrame(novas_linhas_bib)],
                            ignore_index=True,
                        )[COLUNAS_BIBLIOTECA_EXERCICIOS]
                        conn.update(worksheet="biblioteca_exercicios", data=df_bib_final)

                        qtd_treinos_atualizados = 0
                        if backfill_treinos:
                            df_t_atual = dataframe_com_colunas(
                                ler_sem_cache("planilha_treinos"),
                                ["email_aluno", "treino_nome"] + COLUNAS_EDITOR_TREINO,
                            )
                            if not df_t_atual.empty:
                                df_t_atual["video_url"] = df_t_atual["video_url"].astype("object")
                                video_vazio = df_t_atual["video_url"].fillna("").astype(str).str.strip().str.lower().isin(["", "nan", "none"])
                                ch_t = df_t_atual["exercicio"].fillna("").astype(str).str.strip().str.lower()
                                videos_encontrados = ch_t.map(mapa_videos_salvos)
                                mask_atualizar_t = video_vazio & videos_encontrados.notna()
                                qtd_treinos_atualizados = int(mask_atualizar_t.sum())
                                if qtd_treinos_atualizados > 0:
                                    df_t_atual.loc[mask_atualizar_t, "video_url"] = videos_encontrados[mask_atualizar_t]
                                    conn.update(worksheet="planilha_treinos", data=df_t_atual)

                        limpar_cache()
                        st.session_state.pop(f"drive_preview{key_suffix}", None)
                        extra_treinos = (
                            f" e {qtd_treinos_atualizados} item(ns) de treino atualizado(s)."
                            if qtd_treinos_atualizados > 0 else "."
                        )
                        st.session_state[f"drive_sync_ok{key_suffix}"] = (
                            f"{len(novas_linhas_bib)} exercício(s) vinculado(s) na biblioteca{extra_treinos}"
                        )
                        st.rerun()
                    except Exception as e:
                        if erro_quota_google(e):
                            st.warning("O Google Sheets está temporariamente ocupado. Aguarde um minuto e tente novamente.")
                        else:
                            st.error(f"Não foi possível salvar os vínculos: {e}")

    with st.expander("Cadastrar exercício na biblioteca", expanded=False):
        with st.form(f"form_novo_exercicio_biblioteca{key_suffix}", clear_on_submit=True):
            novo_exercicio_nome = st.text_input("Nome do exercício")
            col_grupo, col_equipamento = st.columns(2)
            with col_grupo:
                novo_exercicio_grupo = st.text_input("Grupo muscular")
            with col_equipamento:
                novo_exercicio_equipamento = st.text_input("Equipamento")
            novo_exercicio_video = st.text_input("Link do vídeo (opcional)")
            novo_exercicio_instrucoes = st.text_area("Instruções ou pontos de atenção (opcional)")
            salvar_exercicio_biblioteca = st.form_submit_button(
                "Salvar exercício na biblioteca", use_container_width=True
            )
        if salvar_exercicio_biblioteca:
            if not novo_exercicio_nome.strip():
                st.warning("Informe o nome do exercício antes de salvar.")
            else:
                try:
                    df_biblioteca_salvar = garantir_aba_montador(
                        "biblioteca_exercicios", COLUNAS_BIBLIOTECA_EXERCICIOS, conn, ler_sem_cache, limpar_cache
                    )
                    nova_linha_biblioteca = pd.DataFrame([{
                        "exercicio": novo_exercicio_nome.strip(),
                        "grupo_muscular": novo_exercicio_grupo.strip(),
                        "equipamento": novo_exercicio_equipamento.strip(),
                        "video_url": novo_exercicio_video.strip(),
                        "instrucoes": novo_exercicio_instrucoes.strip(),
                    }])
                    chave_novo_exercicio = novo_exercicio_nome.strip().lower()
                    if not df_biblioteca_salvar.empty:
                        chaves_existentes = df_biblioteca_salvar["exercicio"].fillna("").astype(str).str.strip().str.lower()
                        df_biblioteca_salvar = df_biblioteca_salvar[chaves_existentes != chave_novo_exercicio]
                    conn.update(
                        worksheet="biblioteca_exercicios",
                        data=pd.concat([df_biblioteca_salvar, nova_linha_biblioteca], ignore_index=True),
                    )
                    limpar_cache()
                    st.success(f"{novo_exercicio_nome.strip()} foi salvo na biblioteca.")
                    st.rerun()
                except Exception as e:
                    st.error(f"Não foi possível salvar o exercício: {e}")


def render_aba_copiar_de_aluno(df_treinos_todos, df_alunos_coach, email_destino):
    """Permite copiar um treino já existente de outro aluno para o aluno atual."""
    if df_treinos_todos is None or df_treinos_todos.empty:
        st.info("Ainda não há treinos cadastrados para copiar.")
        return

    base = dataframe_com_colunas(
        df_treinos_todos, ["email_aluno", "treino_nome"] + COLUNAS_EDITOR_TREINO
    ).copy()
    base["email_aluno"] = base["email_aluno"].fillna("").astype(str).str.strip().str.lower()
    base["treino_nome"] = base["treino_nome"].fillna("").astype(str).str.strip()
    base = base[(base["email_aluno"] != "") & (base["email_aluno"] != email_destino) & (base["treino_nome"] != "")]
    if base.empty:
        st.info("Nenhum outro aluno possui protocolos cadastrados ainda.")
        return

    mapa_nomes = {}
    if df_alunos_coach is not None and not df_alunos_coach.empty:
        for _, aluno in df_alunos_coach.iterrows():
            em = str(aluno.get("email", "")).strip().lower()
            nm = str(aluno.get("nome", "")).strip() or em
            if em:
                mapa_nomes[em] = nm

    emails_origem = sorted(
        base["email_aluno"].unique().tolist(),
        key=lambda em: mapa_nomes.get(em, em).lower(),
    )
    opcoes_rotulos = {
        f"{mapa_nomes.get(em, em)} ({em})": em for em in emails_origem
    }
    col_al, col_tr = st.columns(2)
    with col_al:
        rotulo_origem = st.selectbox(
            "Aluno de origem",
            list(opcoes_rotulos.keys()),
            key=f"copiar_aluno_origem_{email_destino}",
        )
        email_origem = opcoes_rotulos[rotulo_origem]
    treinos_origem = sorted(
        base[base["email_aluno"] == email_origem]["treino_nome"].unique().tolist(),
        key=str.lower,
    )
    with col_tr:
        treino_origem = st.selectbox(
            "Treino para copiar",
            treinos_origem,
            key=f"copiar_treino_origem_{email_destino}",
        )
    if st.button(
        "📋 Copiar para este aluno",
        key=f"btn_copiar_aluno_{email_destino}",
        use_container_width=True,
    ):
        linhas_copia = base[
            (base["email_aluno"] == email_origem) & (base["treino_nome"] == treino_origem)
        ]
        iniciar_montador_treino(
            email_destino,
            treino_origem,
            preparar_exercicios_editor(linhas_copia),
            "novo",
        )
        st.rerun()


def render_editor_protocolo(
    email_vinculado,
    nome_sel,
    catalogo_exercicios,
    conn,
    ler_sem_cache,
    limpar_cache,
    df_treinos_todos=None,
    fechar_ao_publicar=False,
):
    """Renderiza o editor direto e simplificado de treino."""
    versao_montador = st.session_state.get("montador_versao", 0)
    col_nome_treino, col_descartar = st.columns([3, 1])
    with col_nome_treino:
        nome_treino_editor = st.text_input(
            "Nome do treino",
            value=st.session_state.get("montador_treino_nome", "Novo treino"),
            key=f"montador_nome_treino_{email_vinculado}_{versao_montador}",
        )
    with col_descartar:
        st.markdown("<div style='height:28px'></div>", unsafe_allow_html=True)
        if st.button("Cancelar", key=f"descartar_montador_{email_vinculado}", use_container_width=True):
            apagar_montador_treino()
            st.rerun()

    chave_modo_novo = f"modo_novo_ex_{email_vinculado}"
    modo_novo_ex = bool(st.session_state.get(chave_modo_novo, False))
    catalogo_opcoes = catalogo_exercicios["exercicio"].tolist() if not catalogo_exercicios.empty else []

    col_lbl_add, col_toggle_add = st.columns([2.6, 1.4])
    with col_lbl_add:
        st.caption("**Adicionar exercício**" if not modo_novo_ex else "**Cadastrar e adicionar exercício novo**")
    with col_toggle_add:
        rotulo_toggle = "📋 Da biblioteca" if modo_novo_ex else "➕ Exercício novo"
        if st.button(rotulo_toggle, key=f"toggle_novo_ex_{email_vinculado}", use_container_width=True):
            st.session_state[chave_modo_novo] = not modo_novo_ex
            st.rerun()

    adicionar_exercicio = False
    adicionar_novo_exercicio = False
    exercicio_para_adicionar = ""
    novo_ex_nome = ""
    novo_ex_video = ""
    salvar_na_bib = True

    if modo_novo_ex:
        col_novo_nome, col_s_novo, col_r_novo = st.columns([2.4, .8, .8])
        with col_novo_nome:
            novo_ex_nome = st.text_input(
                "Nome do exercício",
                placeholder="Ex.: Supino inclinado articulado",
                key=f"novo_ex_nome_{email_vinculado}_{versao_montador}",
            )
        with col_s_novo:
            series_novas = st.number_input(
                "Séries", min_value=1, value=3, step=1,
                key=f"series_novo_ex_{email_vinculado}_{versao_montador}",
            )
        with col_r_novo:
            reps_novas = st.number_input(
                "Reps", min_value=1, value=10, step=1,
                key=f"reps_novo_ex_{email_vinculado}_{versao_montador}",
            )
        col_vid_novo, col_bib_novo, col_btn_novo = st.columns([2.2, 1.2, 1.0])
        with col_vid_novo:
            novo_ex_video = st.text_input(
                "Link do vídeo (opcional)",
                key=f"novo_ex_video_{email_vinculado}_{versao_montador}",
            )
        with col_bib_novo:
            st.markdown("<div style='height:24px'></div>", unsafe_allow_html=True)
            salvar_na_bib = st.checkbox(
                "Salvar na biblioteca",
                value=True,
                key=f"salvar_bib_rapido_{email_vinculado}_{versao_montador}",
            )
        with col_btn_novo:
            st.markdown("<div style='height:24px'></div>", unsafe_allow_html=True)
            adicionar_novo_exercicio = st.button(
                "Adicionar",
                key=f"btn_add_novo_ex_{email_vinculado}",
                use_container_width=True,
            )
    else:
        sugestoes = preparar_sugestoes_exercicios(df_treinos_todos, email_vinculado)
        col_adicionar, col_series_novas, col_reps_novas, col_botao_adicionar = st.columns([2.3, .7, .7, .9])
        with col_adicionar:
            exercicio_para_adicionar = st.selectbox(
                "Exercício (digite para buscar)",
                catalogo_opcoes or ["Nenhum exercício na biblioteca"],
                key=f"adicionar_exercicio_montador_{email_vinculado}",
            )
        key_series = f"series_novas_{email_vinculado}"
        key_reps = f"reps_novas_{email_vinculado}"
        key_ultimo_ex = f"ultimo_ex_montador_{email_vinculado}"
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
            series_novas = st.number_input("Séries", min_value=1, step=1, key=key_series)
        with col_reps_novas:
            reps_novas = st.number_input("Reps", min_value=1, step=1, key=key_reps)
        with col_botao_adicionar:
            st.markdown("<div style='height:28px'></div>", unsafe_allow_html=True)
            adicionar_exercicio = st.button(
                "Adicionar",
                key=f"btn_adicionar_exercicio_{email_vinculado}",
                use_container_width=True,
            )

    linhas_base = normalizar_editor_treino(st.session_state.get("montador_linhas"))
    colunas_visiveis = ["ordem", "exercicio", "series", "reps", "observacoes"]
    linhas_visiveis = linhas_base[colunas_visiveis].copy()

    linhas_editadas = st.data_editor(
        linhas_visiveis,
        hide_index=True,
        num_rows="dynamic",
        use_container_width=True,
        column_config={
            "ordem": st.column_config.NumberColumn("Ordem", min_value=1, step=1, required=True, width="small"),
            "exercicio": st.column_config.TextColumn("Exercício", required=True),
            "series": st.column_config.NumberColumn("Séries", min_value=0, step=1, required=True, width="small"),
            "reps": st.column_config.NumberColumn("Reps", min_value=0, step=1, required=True, width="small"),
            "observacoes": st.column_config.TextColumn("Observações"),
        },
        key=f"tabela_montador_{email_vinculado}_{versao_montador}",
    )
    linhas_atuais = mesclar_edicao_tabela(linhas_editadas, linhas_base, catalogo_exercicios)

    if adicionar_exercicio and exercicio_para_adicionar in catalogo_opcoes:
        registro_catalogo = catalogo_exercicios[catalogo_exercicios["exercicio"] == exercicio_para_adicionar].iloc[0]
        proxima_ordem = int(linhas_atuais["ordem"].max()) + 1 if not linhas_atuais.empty else 1
        nova_linha_editor = pd.DataFrame([{
            "ordem": proxima_ordem,
            "exercicio": exercicio_para_adicionar,
            "series": int(series_novas),
            "reps": int(reps_novas),
            "observacoes": str(registro_catalogo.get("instrucoes", "") or ""),
            "video_url": str(registro_catalogo.get("video_url", "") or ""),
        }])
        st.session_state.montador_treino_nome = nome_treino_editor.strip()
        st.session_state.montador_linhas = pd.concat([linhas_atuais, nova_linha_editor], ignore_index=True)
        st.session_state.montador_versao = int(versao_montador) + 1
        st.rerun()

    if adicionar_novo_exercicio:
        nome_novo_limpo = novo_ex_nome.strip()
        if not nome_novo_limpo:
            st.warning("Informe o nome do exercício antes de adicionar.")
        else:
            video_novo_limpo = novo_ex_video.strip()
            if salvar_na_bib:
                try:
                    df_bib_salvar = garantir_aba_montador(
                        "biblioteca_exercicios", COLUNAS_BIBLIOTECA_EXERCICIOS, conn, ler_sem_cache, limpar_cache
                    )
                    chave_novo = nome_novo_limpo.lower()
                    if not df_bib_salvar.empty:
                        chaves_bib = df_bib_salvar["exercicio"].fillna("").astype(str).str.strip().str.lower()
                        df_bib_salvar = df_bib_salvar[chaves_bib != chave_novo]
                    nova_bib = pd.DataFrame([{
                        "exercicio": nome_novo_limpo,
                        "grupo_muscular": "",
                        "equipamento": "",
                        "video_url": video_novo_limpo,
                        "instrucoes": "",
                    }])
                    conn.update(
                        worksheet="biblioteca_exercicios",
                        data=pd.concat([df_bib_salvar, nova_bib], ignore_index=True),
                    )
                    limpar_cache()
                except Exception as e:
                    st.warning(f"Exercício adicionado ao treino, mas não salvo na biblioteca: {e}")
            proxima_ordem = int(linhas_atuais["ordem"].max()) + 1 if not linhas_atuais.empty else 1
            nova_linha_editor = pd.DataFrame([{
                "ordem": proxima_ordem,
                "exercicio": nome_novo_limpo,
                "series": int(series_novas),
                "reps": int(reps_novas),
                "observacoes": "",
                "video_url": video_novo_limpo,
            }])
            st.session_state.montador_treino_nome = nome_treino_editor.strip()
            st.session_state.montador_linhas = pd.concat([linhas_atuais, nova_linha_editor], ignore_index=True)
            st.session_state[chave_modo_novo] = False
            st.session_state.montador_versao = int(versao_montador) + 1
            st.rerun()

    total_series_editor = int(pd.to_numeric(linhas_atuais["series"], errors="coerce").fillna(0).sum()) if not linhas_atuais.empty else 0
    total_reps_editor = int((pd.to_numeric(linhas_atuais["series"], errors="coerce").fillna(0) * pd.to_numeric(linhas_atuais["reps"], errors="coerce").fillna(0)).sum()) if not linhas_atuais.empty else 0
    st.caption(f"{len(linhas_atuais)} exercício(s) · {total_series_editor} séries · {total_reps_editor} reps · Edite direto na tabela ou reordene/remova abaixo.")

    if not linhas_atuais.empty:
        col_rem_ex, col_subir_btn, col_descer_btn, col_rem_btn = st.columns([2.2, .6, .6, .8])
        with col_rem_ex:
            idx_acao = st.selectbox(
                "Reordenar ou remover exercício",
                list(range(len(linhas_atuais))),
                format_func=lambda i: f"{int(linhas_atuais.iloc[i]['ordem'])}. {linhas_atuais.iloc[i]['exercicio']}",
                key=f"remover_exercicio_{email_vinculado}_{versao_montador}",
            )
        with col_subir_btn:
            st.markdown("<div style='height:28px'></div>", unsafe_allow_html=True)
            if st.button(
                "⬆️",
                key=f"btn_subir_exercicio_{email_vinculado}",
                disabled=(idx_acao <= 0),
                help="Subir exercício",
                use_container_width=True,
            ):
                linhas_reord = linhas_atuais.copy().reset_index(drop=True)
                linhas_reord.iloc[[idx_acao - 1, idx_acao]] = linhas_reord.iloc[[idx_acao, idx_acao - 1]].values
                linhas_reord["ordem"] = range(1, len(linhas_reord) + 1)
                st.session_state.montador_treino_nome = nome_treino_editor.strip()
                st.session_state.montador_linhas = linhas_reord
                st.session_state.montador_versao = int(versao_montador) + 1
                st.rerun()
        with col_descer_btn:
            st.markdown("<div style='height:28px'></div>", unsafe_allow_html=True)
            if st.button(
                "⬇️",
                key=f"btn_descer_exercicio_{email_vinculado}",
                disabled=(idx_acao >= len(linhas_atuais) - 1),
                help="Descer exercício",
                use_container_width=True,
            ):
                linhas_reord = linhas_atuais.copy().reset_index(drop=True)
                linhas_reord.iloc[[idx_acao, idx_acao + 1]] = linhas_reord.iloc[[idx_acao + 1, idx_acao]].values
                linhas_reord["ordem"] = range(1, len(linhas_reord) + 1)
                st.session_state.montador_treino_nome = nome_treino_editor.strip()
                st.session_state.montador_linhas = linhas_reord
                st.session_state.montador_versao = int(versao_montador) + 1
                st.rerun()
        with col_rem_btn:
            st.markdown("<div style='height:28px'></div>", unsafe_allow_html=True)
            if st.button("🗑️ Remover", key=f"btn_remover_exercicio_{email_vinculado}", use_container_width=True):
                linhas_restantes = linhas_atuais.drop(index=linhas_atuais.index[idx_acao]).reset_index(drop=True)
                linhas_restantes["ordem"] = range(1, len(linhas_restantes) + 1)
                st.session_state.montador_treino_nome = nome_treino_editor.strip()
                st.session_state.montador_linhas = linhas_restantes
                st.session_state.montador_versao = int(versao_montador) + 1
                st.rerun()

    publicar_treino = st.button(
        "✅ Publicar treino para o aluno",
        key=f"publicar_treino_{email_vinculado}",
        use_container_width=True,
        type="primary",
    )

    if publicar_treino:
        linhas_publicar = normalizar_editor_treino(linhas_atuais)
        nome_publicar = nome_treino_editor.strip()
        if not nome_publicar or nome_publicar.lower() == "novo treino":
            st.warning("Dê um nome ao treino antes de publicar.")
        elif linhas_publicar.empty:
            st.warning("Inclua pelo menos um exercício antes de publicar.")
        else:
            try:
                df_publicar = dataframe_com_colunas(
                    ler_sem_cache("planilha_treinos"),
                    ["email_aluno", "treino_nome"] + COLUNAS_EDITOR_TREINO,
                )
                df_publicar["email_aluno"] = df_publicar["email_aluno"].fillna("").astype(str).str.strip().str.lower()
                treino_antigo = str(st.session_state.get("montador_treino_original", "")).strip()
                if treino_antigo:
                    remover = (
                        (df_publicar["email_aluno"] == email_vinculado) &
                        (df_publicar["treino_nome"].fillna("").astype(str).str.strip() == treino_antigo)
                    )
                else:
                    remover = (
                        (df_publicar["email_aluno"] == email_vinculado) &
                        (df_publicar["treino_nome"].fillna("").astype(str).str.strip() == nome_publicar)
                    )
                restante = df_publicar[~remover].copy()
                linhas_publicar["email_aluno"] = email_vinculado
                linhas_publicar["treino_nome"] = nome_publicar
                novas_linhas = dataframe_com_colunas(
                    linhas_publicar, restante.columns.tolist()
                )[restante.columns]
                conn.update(
                    worksheet="planilha_treinos",
                    data=pd.concat([restante, novas_linhas], ignore_index=True),
                )
                aviso_historico = ""
                try:
                    df_historico_salvar = garantir_aba_montador(
                        "historico_protocolos", COLUNAS_HISTORICO_PROTOCOLOS, conn, ler_sem_cache, limpar_cache
                    )
                    historico_atualizado, versao_publicada = registrar_versao_protocolo(
                        df_historico_salvar,
                        email_vinculado,
                        nome_sel,
                        nome_publicar,
                        linhas_publicar,
                        "Publicado",
                    )
                    conn.update(worksheet="historico_protocolos", data=historico_atualizado)
                    aviso_historico = f" Versão {versao_publicada} salva no histórico."
                except Exception:
                    aviso_historico = " O protocolo foi publicado, mas o histórico não pôde ser registrado agora."
                limpar_cache()
                if fechar_ao_publicar:
                    apagar_montador_treino()
                else:
                    iniciar_montador_treino(email_vinculado, nome_publicar, linhas_publicar, "protocolo")
                st.session_state.montador_publicado = (
                    f"Protocolo {nome_publicar} publicado para {nome_sel} com {len(linhas_publicar)} exercício(s)."
                    f"{aviso_historico}"
                )
                st.rerun()
            except Exception as e:
                if erro_quota_google(e):
                    st.warning("O Google Sheets está temporariamente ocupado. Aguarde um minuto antes de publicar novamente.")
                else:
                    st.error(f"Não foi possível publicar o protocolo: {e}")

    tem_treino_ativo = bool(st.session_state.get("montador_treino_original"))
    with st.expander("⚙️ Mais ações (vídeos, salvar modelo, arquivar, excluir)", expanded=False):
        if not linhas_atuais.empty:
            st.markdown("**Prévia e link de vídeo**")
            opcoes_video = linhas_atuais["exercicio"].tolist()
            exercicio_video = st.selectbox(
                "Exercício", opcoes_video,
                key=f"video_montador_{email_vinculado}_{versao_montador}",
            )
            linha_video = linhas_atuais[linhas_atuais["exercicio"] == exercicio_video].iloc[0]
            instrucoes_video = str(linha_video.get("observacoes", "") or "").strip()
            url_video = str(linha_video.get("video_url", "") or "").strip()
            if instrucoes_video:
                st.caption(instrucoes_video)
            if url_video.startswith("http"):
                embed_video = html.escape(url_video.split("?")[0].replace("/view", "/preview").replace("/edit", "/preview"), quote=True)
                st.components.v1.html(
                    f'<div style="position:relative;width:100%;padding-top:56.25%;overflow:hidden;border-radius:8px;background:#111;"><iframe src="{embed_video}" style="position:absolute;inset:0;width:100%;height:100%;border:0;" allowfullscreen></iframe></div>',
                    height=240,
                )
            col_vid_edit, col_vid_btn = st.columns([3, 1])
            with col_vid_edit:
                novo_link_video = st.text_input(
                    "Link do vídeo neste treino",
                    value=url_video,
                    key=f"link_video_edit_{email_vinculado}_{exercicio_video}_{versao_montador}",
                )
            with col_vid_btn:
                st.markdown("<div style='height:28px'></div>", unsafe_allow_html=True)
                if st.button("Atualizar vídeo", key=f"btn_upd_video_{email_vinculado}", use_container_width=True):
                    atualizado = linhas_atuais.copy()
                    atualizado.loc[atualizado["exercicio"] == exercicio_video, "video_url"] = novo_link_video.strip()
                    st.session_state.montador_treino_nome = nome_treino_editor.strip()
                    st.session_state.montador_linhas = atualizado
                    st.session_state.montador_versao = int(versao_montador) + 1
                    st.rerun()
            st.divider()

        st.markdown("**Salvar como modelo reutilizável**")
        col_mod_nome, col_mod_btn = st.columns([3, 1])
        with col_mod_nome:
            nome_modelo_salvar = st.text_input(
                "Nome do modelo",
                value=nome_treino_editor.strip(),
                key=f"nome_modelo_salvar_{email_vinculado}_{versao_montador}",
            )
        with col_mod_btn:
            st.markdown("<div style='height:28px'></div>", unsafe_allow_html=True)
            confirmar_modelo = st.button(
                "Salvar modelo",
                key=f"btn_confirmar_modelo_{email_vinculado}",
                use_container_width=True,
            )
        if confirmar_modelo:
            linhas_modelo = normalizar_editor_treino(linhas_atuais)
            if not nome_modelo_salvar.strip() or linhas_modelo.empty:
                st.warning("Informe um nome e inclua ao menos um exercício no modelo.")
            else:
                try:
                    df_modelos_salvar = garantir_aba_montador(
                        "modelos_treino", COLUNAS_MODELOS_TREINO, conn, ler_sem_cache, limpar_cache
                    )
                    chave_modelo = nome_modelo_salvar.strip().lower()
                    if not df_modelos_salvar.empty:
                        modelos_existentes = df_modelos_salvar["modelo_nome"].fillna("").astype(str).str.strip().str.lower()
                        df_modelos_salvar = df_modelos_salvar[modelos_existentes != chave_modelo]
                    linhas_modelo["modelo_nome"] = nome_modelo_salvar.strip()
                    linhas_modelo["treino_nome"] = nome_treino_editor.strip() or nome_modelo_salvar.strip()
                    linhas_modelo["criado_em"] = agora_brasilia().strftime("%d/%m/%Y %H:%M")
                    linhas_modelo = dataframe_com_colunas(linhas_modelo, COLUNAS_MODELOS_TREINO)[COLUNAS_MODELOS_TREINO]
                    conn.update(
                        worksheet="modelos_treino",
                        data=pd.concat([df_modelos_salvar, linhas_modelo], ignore_index=True),
                    )
                    limpar_cache()
                    st.success(f"Modelo {nome_modelo_salvar.strip()} salvo com sucesso.")
                except Exception as e:
                    st.error(f"Não foi possível salvar o modelo: {e}")

        if tem_treino_ativo:
            st.divider()
            col_arq, col_exc = st.columns(2)
            with col_arq:
                confirmar_arquivamento = st.checkbox(
                    "Arquivar treino ativo (salva no histórico)",
                    key=f"confirmar_arquivamento_treino_{email_vinculado}_{versao_montador}",
                )
                if st.button(
                    "Arquivar treino atual",
                    key=f"btn_confirmar_arquivamento_{email_vinculado}",
                    disabled=not confirmar_arquivamento,
                    use_container_width=True,
                ):
                    try:
                        nome_arquivar = str(st.session_state.get("montador_treino_original", "")).strip()
                        df_arquivar = dataframe_com_colunas(
                            ler_sem_cache("planilha_treinos"),
                            ["email_aluno", "treino_nome"] + COLUNAS_EDITOR_TREINO,
                        )
                        df_arquivar["email_aluno"] = df_arquivar["email_aluno"].fillna("").astype(str).str.strip().str.lower()
                        mascara_arquivar = (
                            (df_arquivar["email_aluno"] == email_vinculado) &
                            (df_arquivar["treino_nome"].fillna("").astype(str).str.strip() == nome_arquivar)
                        )
                        treino_ativo_arquivar = preparar_exercicios_editor(df_arquivar[mascara_arquivar])
                        if treino_ativo_arquivar.empty:
                            st.warning("Este protocolo não está mais ativo para ser arquivado.")
                        else:
                            df_historico_arquivar = garantir_aba_montador(
                                "historico_protocolos", COLUNAS_HISTORICO_PROTOCOLOS, conn, ler_sem_cache, limpar_cache
                            )
                            historico_arquivado, versao_arquivada = registrar_versao_protocolo(
                                df_historico_arquivar,
                                email_vinculado,
                                nome_sel,
                                nome_arquivar,
                                treino_ativo_arquivar,
                                "Arquivado",
                            )
                            # Primeiro confirma a cópia recuperável; só então remove o protocolo ativo.
                            conn.update(worksheet="historico_protocolos", data=historico_arquivado)
                            conn.update(worksheet="planilha_treinos", data=df_arquivar[~mascara_arquivar].copy())
                            limpar_cache()
                            apagar_montador_treino()
                            st.session_state.montador_arquivado = (
                                f"Treino {nome_arquivar} arquivado com sucesso como versão {versao_arquivada}."
                            )
                            st.rerun()
                    except Exception as e:
                        if erro_quota_google(e):
                            st.warning("O Google Sheets está temporariamente ocupado. Aguarde um minuto antes de arquivar novamente.")
                        else:
                            st.error(f"Não foi possível arquivar o treino: {e}")

            with col_exc:
                confirmar_exclusao = st.checkbox(
                    "Excluir definitivamente este treino",
                    key=f"confirmar_exclusao_treino_{email_vinculado}_{versao_montador}",
                )
                if st.button(
                    "Excluir definitivamente",
                    key=f"btn_confirmar_exclusao_{email_vinculado}",
                    disabled=not confirmar_exclusao,
                    use_container_width=True,
                ):
                    try:
                        nome_excluir = str(st.session_state.get("montador_treino_original", "")).strip()
                        df_excluir = dataframe_com_colunas(
                            ler_sem_cache("planilha_treinos"), ["email_aluno", "treino_nome"] + COLUNAS_EDITOR_TREINO
                        )
                        df_excluir["email_aluno"] = df_excluir["email_aluno"].fillna("").astype(str).str.strip().str.lower()
                        remover_excluir = (
                            (df_excluir["email_aluno"] == email_vinculado) &
                            (df_excluir["treino_nome"].fillna("").astype(str).str.strip() == nome_excluir)
                        )
                        conn.update(worksheet="planilha_treinos", data=df_excluir[~remover_excluir].copy())
                        limpar_cache()
                        apagar_montador_treino()
                        st.session_state.montador_excluido = f"Protocolo {nome_excluir} excluído."
                        st.rerun()
                    except Exception as e:
                        st.error(f"Não foi possível excluir o protocolo: {e}")


def render_aba_modelos_treino(
    df_modelos_montador,
    email_vinculado,
    conn,
    limpar_cache,
    permitir_carregar=False,
):
    if df_modelos_montador.empty:
        st.info("Ainda não há modelos. Monte um treino e use Salvar como modelo para criar o primeiro.")
        return

    resumo_modelos = (
        df_modelos_montador.groupby("modelo_nome", dropna=False)
        .agg(
            Treino=("treino_nome", "first"),
            Exercícios=("exercicio", "count"),
            Criado_em=("criado_em", "max"),
        )
        .reset_index()
        .rename(columns={"modelo_nome": "Modelo"})
        .sort_values("Modelo", key=lambda s: s.astype(str).str.lower())
    )
    st.dataframe(resumo_modelos, hide_index=True, use_container_width=True)
    if permitir_carregar:
        modelos_opcoes = [nome for nome in resumo_modelos["Modelo"].dropna().astype(str).str.strip().tolist() if nome]
        if modelos_opcoes:
            col_sel_mod, col_btn_mod = st.columns([2.5, 1])
            with col_sel_mod:
                modelo_carregar = st.selectbox(
                    "Carregar modelo no editor",
                    modelos_opcoes,
                    key=f"carregar_modelo_select_{email_vinculado}",
                )
            with col_btn_mod:
                st.markdown("<div style='height:28px'></div>", unsafe_allow_html=True)
                if st.button("Abrir modelo", key=f"btn_abrir_modelo_{email_vinculado}", use_container_width=True):
                    linhas_origem = df_modelos_montador[
                        df_modelos_montador["modelo_nome"].astype(str).str.strip() == modelo_carregar
                    ]
                    nome_treino_modelo = str(linhas_origem.iloc[0].get("treino_nome", modelo_carregar)).strip() or modelo_carregar
                    iniciar_montador_treino(email_vinculado, nome_treino_modelo, preparar_exercicios_editor(linhas_origem), "modelo")
                    st.rerun()

    modelo_excluir = st.selectbox(
        "Excluir modelo",
        ["Não excluir"] + resumo_modelos["Modelo"].astype(str).tolist(),
        key=f"excluir_modelo_{email_vinculado}",
    )
    if modelo_excluir != "Não excluir" and st.button("Excluir modelo selecionado", key=f"btn_excluir_modelo_{email_vinculado}", use_container_width=True):
        try:
            modelos_restantes = df_modelos_montador[
                df_modelos_montador["modelo_nome"].fillna("").astype(str).str.strip() != modelo_excluir
            ].copy()
            conn.update(worksheet="modelos_treino", data=modelos_restantes)
            limpar_cache()
            st.success(f"Modelo {modelo_excluir} excluído.")
            st.rerun()
        except Exception as e:
            st.error(f"Não foi possível excluir o modelo: {e}")


def render_aba_historico_protocolos(df_historico_protocolos, email_vinculado):
    historico_aluno = dataframe_com_colunas(
        df_historico_protocolos, COLUNAS_HISTORICO_PROTOCOLOS
    ).copy()
    historico_aluno["email_aluno"] = historico_aluno["email_aluno"].fillna("").astype(str).str.strip().str.lower()
    historico_aluno = historico_aluno[historico_aluno["email_aluno"] == email_vinculado].copy()
    if historico_aluno.empty:
        st.info("Ainda não há versões salvas para este aluno. Toda publicação e arquivamento passará a criar uma versão aqui.")
        return

    historico_aluno["versao_num"] = pd.to_numeric(historico_aluno["versao"], errors="coerce").fillna(0).astype(int)
    historico_aluno["registrado_em_dt"] = parse_data_br(historico_aluno["registrado_em"])
    resumo_historico = (
        historico_aluno.groupby(["treino_nome", "versao_num", "acao", "registrado_em", "registrado_em_dt"], dropna=False)
        .agg(Exercícios=("exercicio", "count"))
        .reset_index()
        .rename(columns={
            "treino_nome": "Treino",
            "versao_num": "Versão",
            "acao": "Ação",
            "registrado_em": "Registrado em",
        })
        .sort_values(["registrado_em_dt", "Versão"], ascending=[False, False])
        .drop(columns="registrado_em_dt")
    )
    st.dataframe(resumo_historico, hide_index=True, use_container_width=True)
    opcoes_versao = [
        f"{item['Treino']} · versão {int(item['Versão'])} · {item['Ação']} · {item['Registrado em']}"
        for _, item in resumo_historico.iterrows()
    ]
    versao_escolhida = st.selectbox(
        "Versão para consultar ou restaurar", opcoes_versao,
        key=f"historico_versao_{email_vinculado}",
    )
    indice_versao = opcoes_versao.index(versao_escolhida)
    item_versao = resumo_historico.iloc[indice_versao]
    linhas_versao = historico_aluno[
        (historico_aluno["treino_nome"].fillna("").astype(str) == str(item_versao["Treino"])) &
        (historico_aluno["versao_num"] == int(item_versao["Versão"])) &
        (historico_aluno["acao"].fillna("").astype(str) == str(item_versao["Ação"])) &
        (historico_aluno["registrado_em"].fillna("").astype(str) == str(item_versao["Registrado em"]))
    ].copy()
    st.dataframe(
        preparar_exercicios_editor(linhas_versao).rename(columns={
            "ordem": "Ordem", "exercicio": "Exercício", "series": "Séries",
            "reps": "Reps", "observacoes": "Observações", "video_url": "Vídeo",
        }),
        hide_index=True,
        use_container_width=True,
    )
    if st.button(
        "Carregar versão no montador",
        key=f"carregar_historico_{email_vinculado}",
        use_container_width=True,
    ):
        iniciar_montador_treino(
            email_vinculado,
            str(item_versao["Treino"]),
            preparar_exercicios_editor(linhas_versao),
            "historico",
        )
        st.session_state.montador_treino_original = ""
        st.session_state.montador_publicado = (
            "Versão carregada no montador. Revise e publique para restaurá-la ao protocolo ativo."
        )
        st.rerun()
