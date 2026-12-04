"""Funções de análise da planilha de embarques (balança).

Módulo sem dependência de interface: recebe/retorna DataFrames do pandas.
"""

import unicodedata

import pandas as pd

# Capacidade máxima (kg) por tipo de veículo.
CAPACIDADE_KG: dict[str, int] = {
    "FIORINO": 700,
    "VAN": 1600,
    "LEVE": 3600,
    "TOCO": 6000,
    "TRUCK": 12000,
    "CARRETA": 25000,
}
ORDEM_VEICULOS = list(CAPACIDADE_KG)
TIPOS_CARGA = ["BATIDO", "PALETIZADO"]
SEM_CONFERENTE = "SEM CONFERENTE"

# Nome interno -> nomes aceitos na planilha (comparação sem acento/maiúsculas).
COLUNAS: dict[str, list[str]] = {
    "data": ["DATA DO EMBARQUE", "DATA EMBARQUE", "DATA"],
    "veiculo": ["VEICULO"],
    "volume": ["VOL.", "VOL", "VOLUME", "CAIXAS"],
    "peso_romaneio": ["PESO ROMANEIO"],
    "peso_balanca": ["PESO BALANCA"],
    "tipo": ["TIPO"],
    "conferente": ["CONFERENTE"],
}
OBRIGATORIAS = ["data", "veiculo", "volume", "peso_romaneio", "tipo", "conferente"]


def _norm(texto: object) -> str:
    sem_acento = unicodedata.normalize("NFKD", str(texto))
    sem_acento = "".join(c for c in sem_acento if not unicodedata.combining(c))
    return " ".join(sem_acento.upper().split())


def localizar_colunas(df: pd.DataFrame) -> dict[str, str]:
    """Mapeia nomes internos para os nomes reais das colunas da planilha."""
    reais = {_norm(c): c for c in df.columns}
    encontrado: dict[str, str] = {}
    for interno, aceitos in COLUNAS.items():
        for nome in aceitos:
            if nome in reais:
                encontrado[interno] = reais[nome]
                break
    return encontrado


def colunas_faltando(df: pd.DataFrame) -> list[str]:
    achadas = localizar_colunas(df)
    return [COLUNAS[c][0] for c in OBRIGATORIAS if c not in achadas]


def preparar(df: pd.DataFrame, coluna_peso: str = "peso_romaneio") -> pd.DataFrame:
    """Padroniza a planilha bruta e calcula a ocupação de cada carro.

    Linhas sem data ou sem veículo (totais, linhas em branco) são descartadas.
    """
    faltando = colunas_faltando(df)
    if faltando:
        raise ValueError("Colunas não encontradas: " + ", ".join(faltando))
    mapa = localizar_colunas(df)
    if coluna_peso not in mapa:
        coluna_peso = "peso_romaneio"

    out = pd.DataFrame(
        {
            "data": _datas(df[mapa["data"]]),
            "veiculo": df[mapa["veiculo"]].map(_codigo),
            "volume": pd.to_numeric(df[mapa["volume"]], errors="coerce").fillna(0),
            "peso": pd.to_numeric(df[mapa[coluna_peso]], errors="coerce"),
            "tipo": df[mapa["tipo"]].map(_codigo),
            "conferente": df[mapa["conferente"]].map(_texto),
        }
    )
    out = out[out["data"].notna() & (out["veiculo"] != "")].copy()
    out["data"] = out["data"].dt.normalize()
    out.loc[out["conferente"] == "", "conferente"] = SEM_CONFERENTE
    out["capacidade_kg"] = out["veiculo"].map(CAPACIDADE_KG)
    out["ocupacao"] = out["peso"] / out["capacidade_kg"]
    return out.sort_values("data").reset_index(drop=True)


def _datas(col: pd.Series) -> pd.Series:
    """Converte datas; texto ISO (2026-12-01) ou brasileiro (01/12/2026)."""
    if pd.api.types.is_datetime64_any_dtype(col):
        return col
    texto = col.astype("string").str.strip()
    iso = texto.str.match(r"^\d{4}-", na=False)
    br = pd.to_datetime(
        texto.where(~iso), errors="coerce", dayfirst=True, format="mixed"
    )
    return pd.to_datetime(texto.where(iso), errors="coerce", format="mixed").fillna(br)


def _texto(valor: object) -> str:
    """Nome em maiúsculas, mantendo acentos (ex.: conferente)."""
    if pd.isna(valor):
        return ""
    return " ".join(str(valor).upper().split())


def _codigo(valor: object) -> str:
    """Categoria para comparação (sem acento), ex.: veículo e tipo de carga."""
    return _norm(_texto(valor))


def _ordenar_veiculos(colunas: pd.Index) -> list[str]:
    conhecidos = [v for v in ORDEM_VEICULOS if v in colunas]
    return conhecidos + sorted(c for c in colunas if c not in conhecidos)


def volume_por_dia(df: pd.DataFrame) -> pd.DataFrame:
    """Caixas por dia (batido, paletizado, total) e acumulado do mês."""
    tab = df.pivot_table(
        index="data", columns="tipo", values="volume", aggfunc="sum", fill_value=0
    )
    tab = tab.reindex(columns=TIPOS_CARGA, fill_value=0)
    tab["TOTAL"] = tab.sum(axis=1)
    for col in [*TIPOS_CARGA, "TOTAL"]:
        tab[f"{col} ACUM."] = tab[col].cumsum()
    return tab.astype(int)


def carros_por_dia(df: pd.DataFrame) -> pd.DataFrame:
    """Quantidade de carros por tipo de veículo e dia, com linha do mês."""
    tab = pd.crosstab(df["data"], df["veiculo"])
    tab = tab[_ordenar_veiculos(tab.columns)]
    tab["TOTAL"] = tab.sum(axis=1)
    return _com_linha_mes(tab, tab.sum())


def ocupacao_por_dia(df: pd.DataFrame) -> pd.DataFrame:
    """Ocupação média (fração) por tipo de veículo e dia, com média do mês."""
    validos = df[df["ocupacao"].notna()]
    tab = validos.pivot_table(
        index="data", columns="veiculo", values="ocupacao", aggfunc="mean"
    )
    tab = tab[_ordenar_veiculos(tab.columns)]
    tab["GERAL"] = validos.groupby("data")["ocupacao"].mean()
    mes = validos.groupby("veiculo")["ocupacao"].mean()
    mes["GERAL"] = validos["ocupacao"].mean()
    return _com_linha_mes(tab, mes)


def carros_por_conferente(df: pd.DataFrame) -> pd.DataFrame:
    """Carros por conferente separados em batido e paletizado."""
    tab = pd.crosstab(df["conferente"], df["tipo"])
    tab = tab.reindex(columns=TIPOS_CARGA, fill_value=0)
    tab["TOTAL"] = tab.sum(axis=1)
    tab = tab.sort_values("TOTAL", ascending=False)
    tab.loc["TOTAL"] = tab.sum()
    tab.index.name = "CONFERENTE"
    return tab.astype(int)


def _com_linha_mes(tab: pd.DataFrame, linha: pd.Series) -> pd.DataFrame:
    tab = tab.copy()
    tab.index = pd.Index([d.strftime("%d/%m/%Y") for d in tab.index], name="DATA")
    tab.loc["ACUMULADO MÊS"] = linha.reindex(tab.columns)
    return tab
