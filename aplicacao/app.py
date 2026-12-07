"""
Câmara em Dados — painel (Streamlit)

Um painel com filtros globais (período e deputados) na barra lateral, números-chave no topo
e cinco abas. A aplicação só LÊ o banco: todo acesso passa por banco.consultar(sql, params).

Abas → funções da Etapa 3:
  Visão geral       gastos_por_mes_e_categoria · ranking_categorias_de_despesa
  Gasto × votos     resumo_mensal_deputado (comparação entre deputados)
  Cada deputado     resumo_mensal_deputado (um deputado)
  Votos             votos_registrados_no_periodo
  Dados da carga    situacao_da_carga

Executar (de dentro da pasta aplicacao/):  streamlit run app.py
"""
import calendar
import datetime

import altair as alt
import pandas as pd
import streamlit as st

from banco import consultar

st.set_page_config(page_title="Câmara em Dados", page_icon="🏛️", layout="wide")

AZUL = "#2F5D8A"
LARANJA = "#E07A1F"
CORES_VOTO = {"Sim": "#2E8B57", "Não": "#C0392B", "Abstenção": "#E0A100",
              "Obstrução": "#7B5EA7", "Artigo 17": "#7F8C8D"}
MESES = ["jan", "fev", "mar", "abr", "mai", "jun", "jul", "ago", "set", "out", "nov", "dez"]

# ============================================================== consultas (SQL)

SQL_DEPUTADOS = """
SELECT id_deputado, nome, sigla_partido, sigla_uf
FROM deputado
ORDER BY nome
"""

# Primeiro e último mês com dados (despesas ou votos): define as opções do filtro de período.
SQL_PERIODO = """
SELECT LEAST(
           (SELECT min(make_date(ano::int, mes::int, 1)) FROM despesa),
           (SELECT date_trunc('month', min(data))::date FROM votacao)) AS inicio,
       GREATEST(
           (SELECT max(make_date(ano::int, mes::int, 1)) FROM despesa),
           (SELECT date_trunc('month', max(data))::date FROM votacao)) AS fim
"""

# Despesas agrupadas por deputado, mês e categoria (valor líquido).
# Usa a visão despesa_corrigida: a fonte entrega o líquido com sinal invertido em parte dos
# lançamentos (ver sql/visao_despesa_corrigida.sql).
SQL_GASTOS = """
SELECT d.id_deputado,
       make_date(d.ano::int, d.mes::int, 1) AS competencia,
       cat.descricao                        AS categoria,
       SUM(d.valor_liquido)                 AS total_liquido,
       COUNT(*)                             AS lancamentos
FROM despesa_corrigida d
JOIN categoria_despesa cat ON cat.id_categoria = d.id_categoria
WHERE d.id_deputado = ANY(%(deps)s)
  AND (d.ano, d.mes) >= (%(ano_ini)s, %(mes_ini)s)
  AND (d.ano, d.mes) <= (%(ano_fim)s, %(mes_fim)s)
GROUP BY d.id_deputado, d.ano, d.mes, cat.descricao
"""

# Votos agrupados por deputado, mês e tipo de voto. Consulta separada da de despesas:
# juntar as duas num JOIN multiplicaria as linhas e distorceria os totais (R13/R14).
SQL_VOTOS_MES = """
SELECT x.id_deputado,
       date_trunc('month', v.data)::date AS competencia,
       x.tipo_voto,
       COUNT(*) AS votos
FROM voto x
JOIN votacao v ON v.id_votacao = x.id_votacao
WHERE x.id_deputado = ANY(%(deps)s)
  AND v.data BETWEEN %(ini)s AND %(fim)s
GROUP BY x.id_deputado, date_trunc('month', v.data), x.tipo_voto
"""

# Meses cuja despesa não está confirmada (R15): lacuna, não gasto zero.
SQL_LACUNAS = """
SELECT c.id_deputado, c.ano, c.mes, c.status
FROM cobertura_despesa c
WHERE c.id_deputado = ANY(%(deps)s)
  AND (c.ano, c.mes) >= (%(ano_ini)s, %(mes_ini)s)
  AND (c.ano, c.mes) <= (%(ano_fim)s, %(mes_fim)s)
  AND c.status <> 'concluida'
ORDER BY c.id_deputado, c.ano, c.mes
"""

SQL_TIPOS_VOTO = "SELECT DISTINCT tipo_voto FROM voto ORDER BY tipo_voto"

SQL_VOTOS_LISTA = """
SELECT v.data, v.sigla_orgao, x.tipo_voto, x.data_registro_voto, v.descricao
FROM voto x
JOIN votacao v ON v.id_votacao = x.id_votacao
WHERE x.id_deputado = %(dep)s
  AND v.data BETWEEN %(ini)s AND %(fim)s
  AND (%(tipos)s::text[] IS NULL OR x.tipo_voto = ANY(%(tipos)s::text[]))
ORDER BY v.data DESC, v.id_votacao
"""

SQL_CARGA = """
SELECT DISTINCT ON (conjunto)
       conjunto, status, inicio_em, fim_em,
       quantidade_processada, quantidade_rejeitada
FROM execucao_carga
ORDER BY conjunto, inicio_em DESC
"""

SQL_COBERTURA = """
SELECT d.nome, c.ano, c.mes, c.status, c.quantidade_processada AS lancamentos
FROM cobertura_despesa c
JOIN deputado d USING (id_deputado)
ORDER BY d.nome, c.ano, c.mes
"""

# ============================================================== funções de apoio


def reais(valor):
    """1234.5 -> 'R$ 1.234,50'"""
    texto = f"{valor:,.2f}"
    return "R$ " + texto.replace(",", "X").replace(".", ",").replace("X", ".")


def rotulo(nome, partido, uf):
    return f"{nome} ({partido or '—'}/{uf or '—'})"


def rotulo_mes(data):
    return f"{MESES[data.month - 1]}/{str(data.year)[2:]}"


def categoria_curta(texto):
    texto = texto.split(" - ")[0].rstrip(".").capitalize()
    return texto if len(texto) <= 34 else texto[:33] + "…"


def mostrar_sql(*consultas):
    """consultas: pares (sql, parâmetros). Mostra o SQL real e os parâmetros usados."""
    with st.expander("SQL enviado ao banco"):
        for sql, params in consultas:
            st.code(sql.strip(), language="sql")
            if params:
                st.json({k: str(v) for k, v in params.items()})


def eixo_reais(titulo):
    return alt.Axis(format="~s", title=titulo)


def grafico(chart):
    st.altair_chart(chart, width="stretch")


# ============================================================== gráficos


def g_ranking(df):
    """Barras horizontais: gasto total por deputado."""
    rank = df.groupby("rotulo", as_index=False)["total_liquido"].sum()
    rank["texto"] = rank["total_liquido"].map(reais)
    base = alt.Chart(rank).encode(
        y=alt.Y("rotulo:N", sort="-x", title=None, axis=alt.Axis(labelLimit=260)),
        x=alt.X("total_liquido:Q", axis=eixo_reais(None)))
    barras = base.mark_bar(color=AZUL).encode(
        tooltip=[alt.Tooltip("rotulo:N", title="Deputado"), alt.Tooltip("texto:N", title="Total")])
    textos = base.mark_text(align="left", dx=4, fontSize=12).encode(text="texto:N")
    return (barras + textos).properties(height=max(120, 34 * len(rank)))


def g_rosca(df):
    """Rosca: as 6 maiores categorias e 'Outras'."""
    cat = df.groupby("categoria_curta", as_index=False)["total_liquido"].sum()
    cat = cat[cat["total_liquido"] > 0]   # a rosca não representa valor negativo (estornos)
    cat = cat.sort_values("total_liquido", ascending=False)
    topo = cat.head(6)
    resto = cat.iloc[6:]["total_liquido"].sum()
    if resto > 0:
        topo = pd.concat([topo, pd.DataFrame([{"categoria_curta": "Outras", "total_liquido": resto}])])
    topo["texto"] = topo["total_liquido"].map(reais)
    return alt.Chart(topo).mark_arc(innerRadius=55).encode(
        theta="total_liquido:Q",
        color=alt.Color("categoria_curta:N", title=None,
                        legend=alt.Legend(orient="bottom", columns=1, labelLimit=300)),
        tooltip=[alt.Tooltip("categoria_curta:N", title="Categoria"),
                 alt.Tooltip("texto:N", title="Total")]).properties(height=330)


def g_mensal(gastos_mes, votos_mes, ordem):
    """Barras = gasto do mês; linha = votos registrados no mês (eixos independentes)."""
    df = pd.DataFrame({"mes": ordem})
    df = df.merge(gastos_mes, on="mes", how="left").merge(votos_mes, on="mes", how="left")
    df["votos"] = df["votos"].fillna(0)
    df["texto"] = df["total_liquido"].map(lambda v: reais(v) if pd.notna(v) else "sem dados")
    x = alt.X("mes:N", sort=ordem, title=None, axis=alt.Axis(labelAngle=0))
    barras = alt.Chart(df).mark_bar(color=AZUL, opacity=0.9).encode(
        x=x, y=alt.Y("total_liquido:Q", axis=alt.Axis(format="~s", title="Gasto (R$)",
                                                      titleColor=AZUL)),
        tooltip=[alt.Tooltip("mes:N", title="Mês"), alt.Tooltip("texto:N", title="Gasto"),
                 alt.Tooltip("votos:Q", title="Votos registrados")])
    linha = alt.Chart(df).mark_line(color=LARANJA, point=alt.OverlayMarkDef(color=LARANJA),
                                    strokeWidth=3).encode(
        x=x, y=alt.Y("votos:Q", axis=alt.Axis(title="Votos registrados", titleColor=LARANJA)))
    return alt.layer(barras, linha).resolve_scale(y="independent").properties(height=320)


def g_calor(df, ordem):
    """Mapa de calor deputado × mês. Célula vazia = sem despesa carregada."""
    calor = df.groupby(["rotulo", "mes"], as_index=False)["total_liquido"].sum()
    calor["texto"] = calor["total_liquido"].map(reais)
    return alt.Chart(calor).mark_rect(stroke="white").encode(
        x=alt.X("mes:N", sort=ordem, title=None, axis=alt.Axis(labelAngle=0)),
        y=alt.Y("rotulo:N", title=None, axis=alt.Axis(labelLimit=260)),
        color=alt.Color("total_liquido:Q", scale=alt.Scale(scheme="blues"),
                        legend=alt.Legend(title="R$", format="~s")),
        tooltip=[alt.Tooltip("rotulo:N", title="Deputado"), alt.Tooltip("mes:N", title="Mês"),
                 alt.Tooltip("texto:N", title="Gasto")]).properties(
        height=max(120, 34 * calor["rotulo"].nunique()))


def g_dispersao(resumo):
    """Cada ponto é um deputado: votos registrados × gasto; tamanho = nº de lançamentos."""
    base = alt.Chart(resumo).encode(
        x=alt.X("votos:Q", title="Votos registrados"),
        y=alt.Y("total:Q", axis=eixo_reais("Gasto (R$)")))
    pontos = base.mark_circle(color=AZUL, opacity=0.75).encode(
        size=alt.Size("lancamentos:Q", legend=alt.Legend(title="Lançamentos"),
                      scale=alt.Scale(range=[120, 1000])),
        tooltip=[alt.Tooltip("rotulo:N", title="Deputado"), alt.Tooltip("texto:N", title="Gasto"),
                 alt.Tooltip("votos:Q", title="Votos"),
                 alt.Tooltip("lancamentos:Q", title="Lançamentos")])
    nomes = base.mark_text(dy=-16, fontSize=12).encode(text="nome:N")
    return (pontos + nomes).properties(height=380)


def g_tipos_voto(votos, normalizar):
    """Barras empilhadas: como cada deputado votou."""
    df = votos.groupby(["rotulo", "tipo_voto"], as_index=False)["votos"].sum()
    dominio = [t for t in CORES_VOTO if t in set(df["tipo_voto"])] + \
              sorted(set(df["tipo_voto"]) - set(CORES_VOTO))
    cores = [CORES_VOTO.get(t, "#B0BEC5") for t in dominio]
    return alt.Chart(df).mark_bar().encode(
        y=alt.Y("rotulo:N", title=None, axis=alt.Axis(labelLimit=260)),
        x=alt.X("votos:Q", stack="normalize" if normalizar else "zero",
                axis=alt.Axis(format="%" if normalizar else "d",
                              title="% dos votos" if normalizar else "votos")),
        color=alt.Color("tipo_voto:N", title="Voto",
                        scale=alt.Scale(domain=dominio, range=cores)),
        tooltip=[alt.Tooltip("rotulo:N", title="Deputado"),
                 alt.Tooltip("tipo_voto:N", title="Voto"),
                 alt.Tooltip("votos:Q", title="Votos")]).properties(
        height=max(120, 34 * df["rotulo"].nunique()))


def g_categorias(df):
    """Barras horizontais: gasto por categoria."""
    cat = df.groupby("categoria_curta", as_index=False)["total_liquido"].sum()
    cat["texto"] = cat["total_liquido"].map(reais)
    base = alt.Chart(cat).encode(
        y=alt.Y("categoria_curta:N", sort="-x", title=None, axis=alt.Axis(labelLimit=260)),
        x=alt.X("total_liquido:Q", axis=eixo_reais(None)))
    return (base.mark_bar(color=AZUL).encode(
        tooltip=[alt.Tooltip("categoria_curta:N", title="Categoria"),
                 alt.Tooltip("texto:N", title="Total")])
            + base.mark_text(align="left", dx=4).encode(text="texto:N")).properties(
        height=max(120, 34 * len(cat)))


# ============================================================== filtros e dados


def filtros():
    """Barra lateral. Devolve (deputados escolhidos, parâmetros de período, meses do período)."""
    st.sidebar.header("Filtros")
    deps = consultar(SQL_DEPUTADOS)
    if deps.empty:
        st.warning("Nenhum deputado carregado. Rode a ingestão primeiro.")
        st.stop()
    periodo = consultar(SQL_PERIODO).iloc[0]
    if pd.isna(periodo["inicio"]) or pd.isna(periodo["fim"]):
        st.warning("Ainda não há despesas nem votações carregadas.")
        st.stop()

    todos_meses = list(pd.date_range(periodo["inicio"], periodo["fim"], freq="MS").date)
    if len(todos_meses) == 1:
        ini_m = fim_m = todos_meses[0]
        st.sidebar.caption(f"Período: {rotulo_mes(ini_m)} (único mês carregado)")
    else:
        ini_m, fim_m = st.sidebar.select_slider(
            "Período", options=todos_meses, value=(todos_meses[0], todos_meses[-1]),
            format_func=rotulo_mes)

    por_id = {int(r.id_deputado): r for r in deps.itertuples()}
    escolhidos = st.sidebar.multiselect(
        "Deputados", list(por_id), default=list(por_id),
        format_func=lambda i: rotulo(por_id[i].nome, por_id[i].sigla_partido, por_id[i].sigla_uf))
    if not escolhidos:
        st.warning("Escolha ao menos um deputado na barra lateral.")
        st.stop()

    ultimo_dia = datetime.date(fim_m.year, fim_m.month, calendar.monthrange(fim_m.year, fim_m.month)[1])
    params = {"deps": escolhidos, "ini": ini_m, "fim": ultimo_dia,
              "ano_ini": ini_m.year, "mes_ini": ini_m.month,
              "ano_fim": fim_m.year, "mes_fim": fim_m.month}
    meses = list(pd.date_range(ini_m, fim_m, freq="MS").date)
    return por_id, params, meses


def carregar_dados(por_id, params, meses):
    gastos = consultar(SQL_GASTOS, params)
    votos = consultar(SQL_VOTOS_MES, params)
    lacunas = consultar(SQL_LACUNAS, params)

    nomes = {i: rotulo(r.nome, r.sigla_partido, r.sigla_uf) for i, r in por_id.items()}
    curtos = {i: r.nome for i, r in por_id.items()}
    if gastos.empty:
        gastos = pd.DataFrame(columns=["id_deputado", "competencia", "categoria",
                                       "total_liquido", "lancamentos"])
    gastos["total_liquido"] = pd.to_numeric(gastos["total_liquido"])
    gastos["lancamentos"] = pd.to_numeric(gastos["lancamentos"])
    gastos["mes"] = pd.to_datetime(gastos["competencia"]).map(rotulo_mes)
    gastos["rotulo"] = gastos["id_deputado"].map(nomes)
    gastos["categoria_curta"] = gastos["categoria"].map(categoria_curta)
    if votos.empty:
        votos = pd.DataFrame(columns=["id_deputado", "competencia", "tipo_voto", "votos"])
    votos["votos"] = pd.to_numeric(votos["votos"])
    votos["mes"] = pd.to_datetime(votos["competencia"]).map(rotulo_mes)
    votos["rotulo"] = votos["id_deputado"].map(nomes)
    return gastos, votos, lacunas, nomes, curtos


# ============================================================== blocos da tela


def numeros_chave(gastos, votos, n_deputados):
    c1, c2, c3, c4, c5 = st.columns(5)
    if gastos.empty:
        c1.metric("Gasto total", "sem dados", border=True)
        c2.metric("Lançamentos", "sem dados", border=True)
        c5.metric("Maior categoria", "sem dados", border=True)
    else:
        total = gastos["total_liquido"].sum()
        por_cat = gastos.groupby("categoria_curta")["total_liquido"].sum().sort_values(ascending=False)
        c1.metric("Gasto total", reais(total), border=True)
        c2.metric("Lançamentos", f"{int(gastos['lancamentos'].sum()):,}".replace(",", "."), border=True)
        c5.metric("Maior categoria", por_cat.index[0], f"{por_cat.iloc[0] / total:.0%} do total",
                  delta_color="off", border=True)
    c3.metric("Votos registrados", f"{int(votos['votos'].sum()):,}".replace(",", "."), border=True)
    c4.metric("Deputados", n_deputados, border=True)


def avisos_e_frases(gastos, votos, lacunas, nomes, curtos, escolhidos):
    if not gastos.empty:
        por_dep = gastos.groupby("id_deputado")["total_liquido"].sum().sort_values(ascending=False)
        mais, menos = por_dep.index[0], por_dep.index[-1]
        frase = (f"**{curtos[mais]}** foi quem mais gastou da cota no período "
                 f"({reais(por_dep.iloc[0])})")
        if len(por_dep) > 1:
            frase += f", e **{curtos[menos]}** quem menos gastou ({reais(por_dep.iloc[-1])})"
        st.markdown(frase + ".")
    if not votos.empty:
        por_voto = votos.groupby("id_deputado")["votos"].sum().sort_values(ascending=False)
        st.markdown(f"**{curtos[por_voto.index[0]]}** tem mais votos registrados "
                    f"({int(por_voto.iloc[0])}).")
    sem_despesa = [curtos[i] for i in escolhidos if i not in set(gastos["id_deputado"])]
    if sem_despesa:
        st.warning("Sem despesa carregada no período (não é gasto zero): " + ", ".join(sem_despesa))
    if not lacunas.empty:
        with st.expander(f"⚠️ {len(lacunas)} mês(es) com despesa incompleta ou não confirmada"):
            tabela = lacunas.assign(
                deputado=lacunas["id_deputado"].map(curtos),
                mes=lacunas.apply(lambda r: f"{MESES[int(r['mes']) - 1]}/{int(r['ano'])}", axis=1))
            st.dataframe(tabela[["deputado", "mes", "status"]], hide_index=True, width="stretch")
            st.caption("Mês incompleto não é gasto zero: a fonte pode não ter devolvido tudo (R15).")


# ============================================================== abas


def aba_visao_geral(gastos, votos, meses, params):
    ordem = [rotulo_mes(m) for m in meses]
    esq, dir_ = st.columns([3, 2])
    with esq.container(border=True):
        st.subheader("Quanto cada deputado gastou")
        st.caption("Valor líquido da cota parlamentar (CEAP) no período.")
        if gastos.empty:
            st.info("Sem despesas no período.")
        else:
            grafico(g_ranking(gastos))
    with dir_.container(border=True):
        st.subheader("Com o que se gasta")
        st.caption("As categorias de despesa mais pesadas.")
        if gastos.empty:
            st.info("Sem despesas no período.")
        else:
            grafico(g_rosca(gastos))

    with st.container(border=True):
        st.subheader("Gasto e votos, mês a mês")
        st.caption("Barras: gasto do mês (eixo azul). Linha: votos registrados no mês "
                   "(eixo laranja). Mês sem barra = sem despesa carregada, não gasto zero.")
        gm = gastos.groupby("mes", as_index=False)["total_liquido"].sum()
        vm = votos.groupby("mes", as_index=False)["votos"].sum()
        grafico(g_mensal(gm, vm, ordem))

    with st.container(border=True):
        st.subheader("Mapa de gastos: deputado × mês")
        st.caption("Quanto mais escuro, maior o gasto. Célula vazia = sem despesa carregada.")
        if gastos.empty:
            st.info("Sem despesas no período.")
        else:
            grafico(g_calor(gastos, ordem))
    mostrar_sql((SQL_GASTOS, params), (SQL_VOTOS_MES, params))


def aba_comparacao(gastos, votos, nomes, curtos, escolhidos, params):
    resumo = pd.DataFrame({"id": escolhidos})
    resumo["rotulo"] = resumo["id"].map(nomes)
    resumo["nome"] = resumo["id"].map(curtos)
    resumo = resumo.merge(gastos.groupby("id_deputado").agg(
        total=("total_liquido", "sum"), lancamentos=("lancamentos", "sum")),
        left_on="id", right_index=True, how="left")
    resumo = resumo.merge(votos.groupby("id_deputado").agg(votos=("votos", "sum")),
                          left_on="id", right_index=True, how="left")
    resumo["votos"] = resumo["votos"].fillna(0)
    com_gasto = resumo.dropna(subset=["total"]).copy()
    com_gasto["texto"] = com_gasto["total"].map(reais)

    with st.container(border=True):
        st.subheader("Gasto × votos, deputado a deputado")
        st.caption("Cada bolha é um deputado. Mais à direita = mais votos registrados; mais acima = "
                   "mais gasto; bolha maior = mais lançamentos. É uma comparação descritiva: "
                   "não indica que um fator explique o outro.")
        if com_gasto.empty:
            st.info("Sem despesas no período.")
        else:
            grafico(g_dispersao(com_gasto))
    with st.container(border=True):
        st.subheader("Como cada deputado votou")
        normalizar = st.toggle("Mostrar em % (em vez de quantidade)", value=True)
        if votos.empty:
            st.info("Sem votos registrados no período.")
        else:
            grafico(g_tipos_voto(votos, normalizar))
    with st.expander("Ver os números"):
        tabela = resumo.rename(columns={"rotulo": "Deputado", "total": "Gasto (R$)",
                                        "lancamentos": "Lançamentos", "votos": "Votos registrados"})
        st.dataframe(tabela[["Deputado", "Gasto (R$)", "Lançamentos", "Votos registrados"]],
                     hide_index=True, width="stretch",
                     column_config={"Gasto (R$)": st.column_config.NumberColumn(format="R$ %.2f")})
    mostrar_sql((SQL_GASTOS, params), (SQL_VOTOS_MES, params))


def aba_deputado(gastos, votos, meses, nomes, curtos, escolhidos, params):
    dep = st.selectbox("Deputado", escolhidos, format_func=nomes.get)
    g = gastos[gastos["id_deputado"] == dep]
    v = votos[votos["id_deputado"] == dep]
    st.subheader(nomes[dep])
    ordem = [rotulo_mes(m) for m in meses]

    c1, c2, c3 = st.columns(3)
    c1.metric("Gasto no período", reais(g["total_liquido"].sum()) if not g.empty else "sem dados",
              border=True)
    c2.metric("Lançamentos", int(g["lancamentos"].sum()) if not g.empty else "sem dados", border=True)
    c3.metric("Votos registrados", int(v["votos"].sum()), border=True)

    with st.container(border=True):
        st.subheader("Mês a mês")
        grafico(g_mensal(g.groupby("mes", as_index=False)["total_liquido"].sum(),
                         v.groupby("mes", as_index=False)["votos"].sum(), ordem))
    esq, dir_ = st.columns(2)
    with esq.container(border=True):
        st.subheader("Onde o dinheiro foi")
        if g.empty:
            st.info("Sem despesas no período.")
        else:
            grafico(g_categorias(g))
    with dir_.container(border=True):
        st.subheader("Como votou")
        if v.empty:
            st.info("Sem votos registrados no período.")
        else:
            grafico(g_tipos_voto(v, normalizar=False))
    mostrar_sql((SQL_GASTOS, params), (SQL_VOTOS_MES, params))


def aba_votos(nomes, escolhidos, params):
    dep = st.selectbox("Deputado ", escolhidos, format_func=nomes.get)
    tipos_db = consultar(SQL_TIPOS_VOTO)
    tipos = st.multiselect("Tipo de voto (vazio = todos)", list(tipos_db["tipo_voto"]))
    p = {"dep": dep, "ini": params["ini"], "fim": params["fim"], "tipos": tipos or None}
    df = consultar(SQL_VOTOS_LISTA, p)
    st.metric("Votos encontrados", len(df), border=True)
    if df.empty:
        st.info("Nenhum voto para esse filtro.")
    else:
        st.dataframe(df, hide_index=True, width="stretch", column_config={
            "data": "Data", "sigla_orgao": "Órgão", "tipo_voto": "Voto",
            "data_registro_voto": "Registro",
            "descricao": st.column_config.TextColumn("Descrição", width="large")})
    mostrar_sql((SQL_VOTOS_LISTA, p))


def aba_carga():
    st.caption("O que a ingestão carregou e onde ficou incompleto.")
    st.dataframe(consultar(SQL_CARGA), hide_index=True, width="stretch")
    st.subheader("Cobertura das despesas")
    st.caption("concluida = mês confirmado; parcial ou falha = lacuna (não confirma gasto zero).")
    st.dataframe(consultar(SQL_COBERTURA), hide_index=True, width="stretch")
    mostrar_sql((SQL_CARGA, None), (SQL_COBERTURA, None))


# ============================================================== principal


def main():
    st.title("🏛️ Câmara em Dados")
    st.caption("Despesas da cota parlamentar (CEAP) e votos nominais de deputados federais · "
               "Fonte: Dados Abertos da Câmara dos Deputados")
    por_id, params, meses = filtros()
    escolhidos = params["deps"]
    gastos, votos, lacunas, nomes, curtos = carregar_dados(por_id, params, meses)

    numeros_chave(gastos, votos, len(escolhidos))
    st.caption("Valor líquido = valor do documento menos glosas. A fonte entrega o sinal invertido em "
               "parte dos lançamentos; o painel corrige isso na visão despesa_corrigida e preserva o "
               "valor original na tabela despesa.")
    avisos_e_frases(gastos, votos, lacunas, nomes, curtos, escolhidos)

    abas = st.tabs(["Visão geral", "Gasto × votos", "Cada deputado", "Votos", "Dados da carga"])
    with abas[0]:
        aba_visao_geral(gastos, votos, meses, params)
    with abas[1]:
        aba_comparacao(gastos, votos, nomes, curtos, escolhidos, params)
    with abas[2]:
        aba_deputado(gastos, votos, meses, nomes, curtos, escolhidos, params)
    with abas[3]:
        aba_votos(nomes, escolhidos, params)
    with abas[4]:
        aba_carga()


main()