"""Dashboard de embarques - Streamlit (roda no navegador via stlite)."""

import io

import analise as an
import pandas as pd
import plotly.express as px
import streamlit as st

st.set_page_config(page_title="Dashboard de Embarques", page_icon="🚚", layout="wide")
st.title("🚚 Dashboard de Embarques")

with st.sidebar:
    st.header("Arquivo")
    arquivo = st.file_uploader("Planilha Excel (.xlsx)", type=["xlsx", "xlsm", "xls"])
    st.caption(
        "Capacidade considerada: "
        + ", ".join(
            f"{v.title()} {k:,} kg".replace(",", ".")
            for v, k in an.CAPACIDADE_KG.items()
        )
    )

if arquivo is None:
    st.info("Envie a planilha de embarques pela barra lateral para gerar as análises.")
    st.stop()


@st.cache_data
def ler_planilha(conteudo: bytes) -> dict[str, pd.DataFrame]:
    return pd.read_excel(io.BytesIO(conteudo), sheet_name=None)


abas = ler_planilha(arquivo.getvalue())
validas = [nome for nome, df in abas.items() if not an.colunas_faltando(df)]
if not validas:
    st.error(
        "Nenhuma aba tem as colunas necessárias: "
        + ", ".join(an.COLUNAS[c][0] for c in an.OBRIGATORIAS)
    )
    st.stop()

with st.sidebar:
    st.header("Opções")
    aba = st.selectbox("Aba", validas)
    peso_opcoes = {"Peso romaneio": "peso_romaneio"}
    if "peso_balanca" in an.localizar_colunas(abas[aba]):
        peso_opcoes["Peso balança"] = "peso_balanca"
    peso_label = st.radio("Peso para ocupação", list(peso_opcoes))

dados = an.preparar(abas[aba], peso_opcoes[peso_label])
if dados.empty:
    st.warning("A aba selecionada não tem linhas com data e veículo.")
    st.stop()

desconhecidos = sorted(set(dados.loc[dados["capacidade_kg"].isna(), "veiculo"]))
if desconhecidos:
    st.warning(
        "Veículos sem capacidade cadastrada (fora da ocupação): "
        + ", ".join(desconhecidos)
    )


def pct(valor: float) -> str:
    return "-" if pd.isna(valor) else f"{valor:.1%}".replace(".", ",")


def num(valor: float) -> str:
    return f"{valor:,.0f}".replace(",", ".")


# ---------------------------------------------------------------- indicadores
vol = dados.groupby("tipo")["volume"].sum()
c1, c2, c3, c4, c5 = st.columns(5)
c1.metric("Caixas no mês", num(dados["volume"].sum()))
c2.metric("Caixas batido", num(vol.get("BATIDO", 0)))
c3.metric("Caixas paletizado", num(vol.get("PALETIZADO", 0)))
c4.metric("Carros no mês", num(len(dados)))
c5.metric("Ocupação média", pct(dados["ocupacao"].mean()))

aba_vol, aba_carros, aba_ocup, aba_conf, aba_dados = st.tabs(
    ["📦 Volume", "🚛 Carros por tipo", "⚖️ Ocupação", "👷 Conferentes", "📄 Dados"]
)

# ---------------------------------------------------------------- volume
with aba_vol:
    tab = an.volume_por_dia(dados)
    graf = (
        tab[an.TIPOS_CARGA]
        .reset_index()
        .melt(id_vars="data", var_name="Tipo", value_name="Caixas")
    )
    col_a, col_b = st.columns(2)
    col_a.plotly_chart(
        px.bar(
            graf,
            x="data",
            y="Caixas",
            color="Tipo",
            text_auto=True,
            title="Caixas por dia",
        ).update_xaxes(title="", tickformat="%d/%m", dtick=86400000),
        use_container_width=True,
    )
    acum = tab[[f"{t} ACUM." for t in [*an.TIPOS_CARGA, "TOTAL"]]].reset_index()
    col_b.plotly_chart(
        px.line(
            acum.melt(id_vars="data", var_name="Tipo", value_name="Caixas"),
            x="data",
            y="Caixas",
            color="Tipo",
            markers=True,
            title="Acumulado do mês",
        ).update_xaxes(title="", tickformat="%d/%m", dtick=86400000),
        use_container_width=True,
    )
    tab_fmt = tab.copy()
    tab_fmt.index = pd.DatetimeIndex(tab_fmt.index).strftime("%d/%m/%Y")
    tab_fmt.index.name = "DATA"
    st.dataframe(tab_fmt, use_container_width=True)

# ---------------------------------------------------------------- carros
with aba_carros:
    tab = an.carros_por_dia(dados)
    dia = tab.drop(index="ACUMULADO MÊS").drop(columns="TOTAL")
    graf = dia.reset_index().melt(
        id_vars="DATA", var_name="Veículo", value_name="Carros"
    )
    col_a, col_b = st.columns(2)
    col_a.plotly_chart(
        px.bar(
            graf,
            x="DATA",
            y="Carros",
            color="Veículo",
            text_auto=True,
            title="Carros por dia e tipo",
        ),
        use_container_width=True,
    )
    mes = tab.loc["ACUMULADO MÊS"].drop("TOTAL")
    col_b.plotly_chart(
        px.pie(
            names=mes.index,
            values=mes.values,
            hole=0.45,
            title="Acumulado do mês por tipo",
        ),
        use_container_width=True,
    )
    st.dataframe(tab.astype(int), use_container_width=True)
    st.caption("Cada linha da planilha (romaneio/carga) conta como um carro.")

# ---------------------------------------------------------------- ocupação
with aba_ocup:
    tab = an.ocupacao_por_dia(dados)
    mes = tab.loc["ACUMULADO MÊS"].drop("GERAL").reset_index()
    mes.columns = ["Veículo", "Ocupação"]
    col_a, col_b = st.columns(2)
    col_a.plotly_chart(
        px.bar(
            mes,
            x="Veículo",
            y="Ocupação",
            text_auto=".1%",
            title="Ocupação média do mês por veículo",
        )
        .update_yaxes(tickformat=".0%")
        .add_hline(y=1, line_dash="dash", line_color="red"),
        use_container_width=True,
    )
    dia = tab.drop(index="ACUMULADO MÊS").reset_index()
    col_b.plotly_chart(
        px.line(
            dia.melt(id_vars="DATA", var_name="Veículo", value_name="Ocupação"),
            x="DATA",
            y="Ocupação",
            color="Veículo",
            markers=True,
            title="Ocupação média por dia",
        ).update_yaxes(tickformat=".0%"),
        use_container_width=True,
    )
    st.dataframe(tab.map(pct), use_container_width=True)
    st.caption(
        f"Ocupação = {peso_label.lower()} ÷ capacidade do veículo. "
        "Linha ACUMULADO MÊS = média de todos os carros do mês."
    )

# ---------------------------------------------------------------- conferentes
with aba_conf:
    datas = sorted(dados["data"].unique())
    opcoes = ["Mês inteiro", *[pd.Timestamp(d).strftime("%d/%m/%Y") for d in datas]]
    periodo = st.selectbox("Período", opcoes)
    base = (
        dados
        if periodo == opcoes[0]
        else dados[dados["data"] == pd.to_datetime(periodo, dayfirst=True)]
    )
    tab = an.carros_por_conferente(base)
    graf = (
        tab.drop(index="TOTAL")[an.TIPOS_CARGA]
        .reset_index()
        .melt(id_vars="CONFERENTE", var_name="Tipo", value_name="Carros")
    )
    col_a, col_b = st.columns([3, 2])
    col_a.plotly_chart(
        px.bar(
            graf,
            y="CONFERENTE",
            x="Carros",
            color="Tipo",
            orientation="h",
            text_auto=True,
            title=f"Carros por conferente — {periodo}",
        ).update_yaxes(categoryorder="total ascending", title=""),
        use_container_width=True,
    )
    col_b.dataframe(tab, use_container_width=True, height=420)

# ---------------------------------------------------------------- dados
with aba_dados:
    st.dataframe(dados, use_container_width=True)
