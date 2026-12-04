# Dashboard de Embarques (Python + Streamlit no navegador)

App web em Python que lê a planilha de embarques (Excel) e gera dashboards.
Roda 100% no navegador com [stlite](https://github.com/whitphx/stlite)
(Streamlit + Pyodide), então é publicado no Netlify como site estático — a
planilha **não sai do computador** do usuário.

Bibliotecas: `pandas` (análise), `openpyxl` (Excel), `plotly` (gráficos),
`streamlit` (interface).

## Análises

Por dia e acumulado do mês:

- **Volume (caixas)** – batido, paletizado e total.
- **Número de carros por tipo** – Fiorino, Van, Leve, Toco, Truck, Carreta.
- **Taxa de ocupação média** – peso ÷ capacidade do veículo
  (Fiorino 700 kg, Van 1.600, Leve 3.600, Toco 6.000, Truck 12.000,
  Carreta 25.000). O peso pode ser o do romaneio ou o da balança.

Quadro separado: **carros por conferente**, batido × paletizado (mês ou dia).

Colunas usadas: `DATA DO EMBARQUE`, `VEÍCULO`, `VOL.`, `PESO ROMANEIO`
(opcional `PESO BALANÇA`), `TIPO`, `CONFERENTE`. A capacidade fica em
`CAPACIDADE_KG` no arquivo `analise.py`.

## Publicar no Netlify

1. No Netlify: *Add new site → Import an existing project* e escolha este repositório.
2. **Base directory:** `dashboard-balanca` (o `netlify.toml` já define publish e sem build).
3. Deploy.

Alternativa: arraste a pasta `dashboard-balanca` em <https://app.netlify.com/drop>.

O primeiro carregamento leva ~20–40 s (download do Python no navegador).

## Rodar localmente

```bash
pip install -r requirements.txt
streamlit run app.py
# ou, igual ao Netlify:
python -m http.server 8000   # e abra http://localhost:8000
```

Testes: `pytest tests`
