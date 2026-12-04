import sys
from pathlib import Path

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import analise as an


def planilha() -> pd.DataFrame:
    return pd.DataFrame(
        {
            "DATA DO EMBARQUE": ["2026-12-01", "2026-12-01", "2026-12-02", None],
            "VEÍCULO": ["Carreta", "FIORINO", "LEVE", "TOTAL"],
            "VOL.": [1000, 10, 200, 1210],
            "PESO ROMANEIO": [20000, 350, 3600, 0],
            "PESO BALANÇA": [25000, 700, 1800, 0],
            "TIPO": ["PALETIZADO", "BATIDO", "batido", None],
            "CONFERENTE": ["JOÃO", None, "JOÃO", None],
        }
    )


def test_preparar_descarta_linhas_sem_data_e_normaliza():
    d = an.preparar(planilha())
    assert len(d) == 3
    assert list(d["veiculo"]) == ["CARRETA", "FIORINO", "LEVE"]
    assert d["conferente"].tolist() == ["JOÃO", an.SEM_CONFERENTE, "JOÃO"]
    assert d["ocupacao"].tolist() == pytest.approx([0.8, 0.5, 1.0])


def test_preparar_peso_balanca():
    d = an.preparar(planilha(), "peso_balanca")
    assert d["ocupacao"].tolist() == pytest.approx([1.0, 1.0, 0.5])


def test_colunas_faltando():
    assert an.colunas_faltando(planilha().drop(columns="TIPO")) == ["TIPO"]
    with pytest.raises(ValueError):
        an.preparar(planilha().drop(columns="TIPO"))


def test_volume_por_dia_e_acumulado():
    t = an.volume_por_dia(an.preparar(planilha()))
    assert t["BATIDO"].tolist() == [10, 200]
    assert t["PALETIZADO"].tolist() == [1000, 0]
    assert t["TOTAL ACUM."].tolist() == [1010, 1210]


def test_carros_por_dia():
    t = an.carros_por_dia(an.preparar(planilha()))
    assert list(t.columns) == ["FIORINO", "LEVE", "CARRETA", "TOTAL"]
    assert t.loc["01/12/2026", "TOTAL"] == 2
    assert t.loc["ACUMULADO MÊS"].tolist() == [1, 1, 1, 3]


def test_ocupacao_por_dia():
    t = an.ocupacao_por_dia(an.preparar(planilha()))
    assert t.loc["01/12/2026", "GERAL"] == pytest.approx(0.65)
    assert t.loc["ACUMULADO MÊS", "GERAL"] == pytest.approx(2.3 / 3)
    assert pd.isna(t.loc["02/12/2026", "CARRETA"])


def test_ocupacao_ignora_veiculo_desconhecido():
    df = planilha()
    df.loc[0, "VEÍCULO"] = "BITREM"
    t = an.ocupacao_por_dia(an.preparar(df))
    assert "BITREM" not in t.columns


def test_carros_por_conferente():
    t = an.carros_por_conferente(an.preparar(planilha()))
    assert t.loc["JOÃO"].tolist() == [1, 1, 2]
    assert t.loc[an.SEM_CONFERENTE].tolist() == [1, 0, 1]
    assert t.loc["TOTAL"].tolist() == [2, 1, 3]


def test_datas_texto_iso_e_brasileiro():
    df = planilha()
    df["DATA DO EMBARQUE"] = ["01/12/2026", "2026-12-01", "02/12/2026", "TOTAL"]
    d = an.preparar(df)
    assert d["data"].dt.strftime("%d/%m").tolist() == ["01/12", "01/12", "02/12"]
