# Dashboard de Embarque

App web estático: envie a planilha de embarque (.xlsx/.xls/.csv) e o painel é gerado no navegador.
Nenhum dado é enviado a servidor — o arquivo é lido localmente (SheetJS + Chart.js, incluídos em `vendor/`).

## Abas detectadas automaticamente
- **Embarque do dia** (aba com colunas PLACA / VEICULO / PERCENTUAL): KPIs, ocupação por tipo e por veículo (faixas <65%, 65–85%, ≥85%), tabela com filtro, busca e ordenação.
- **Mensal** (abas DASHBOARD e CONSOLIDADO): totais e média/dia por mês, Batido x Paletizado.
- **Diário** (aba DIARIO): veículos, volume, peso e entregas por dia, com média e melhor dia.
- **Explorar planilha**: agrupa qualquer aba por qualquer coluna (soma, média ou contagem).

## Publicar no Netlify
- **Arrastar e soltar:** em https://app.netlify.com/drop arraste esta pasta (ou o .zip dela).
- **Pelo Git:** novo site a partir do repositório, com *Base directory* = `dashboard-embarque`, sem comando de build, *Publish directory* = `.` (já definido no `netlify.toml`).

## Rodar localmente
`python3 -m http.server` dentro desta pasta e abra http://localhost:8000
