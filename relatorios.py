import html
import io
import pandas as pd

from utilitarios import _formatar_numero_br, _nome_mes_pt, agora_brasilia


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
