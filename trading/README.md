# Motor de negociação

Motor de compra e venda automatizada para ações dos EUA e criptomoedas. Opera só comprado e à vista, sem alavancagem. Começa com dinheiro virtual, e a execução ao vivo fica bloqueada até a validação passar.

> Isto é software, não recomendação de investimento. Um backtest positivo não garante lucro, e você pode perder dinheiro.

## Começar

```bash
uv sync
uv run fcc-trade demo                      # sem internet: preços sintéticos + painel
uv run fcc-trade backtest --synthetic      # sem internet: só confere a mecânica
uv run fcc-trade backtest --days 180       # histórico real
uv run fcc-trade run                       # dados reais, dinheiro virtual
```

O painel abre em <http://127.0.0.1:8090> e só aceita acesso da própria máquina.

Os preços sintéticos são passeios aleatórios sem tendência: nenhuma estratégia tem vantagem real neles.

## Do virtual ao vivo

1. Crie as chaves de teste e coloque-as em `.env`, na raiz do repositório. Não faça commit desse arquivo.

   | Variáveis | Onde criar |
   |---|---|
   | `BINANCE_TESTNET_API_KEY`, `BINANCE_TESTNET_API_SECRET` | testnet.binance.vision |
   | `ALPACA_PAPER_API_KEY`, `ALPACA_PAPER_API_SECRET` | conta paper da Alpaca (também libera os dados de ações) |
   | `BINANCE_LIVE_API_KEY`, `BINANCE_LIVE_API_SECRET` | Binance, sem permissão de saque |
   | `ALPACA_LIVE_API_KEY`, `ALPACA_LIVE_API_SECRET` | conta real da Alpaca |

2. `uv run fcc-trade run --env testnet` opera nas redes de teste.
3. `uv run fcc-trade validate` roda o backtest com dados reais e pelo menos 10 iterações nas redes de teste. Cada iteração lê o mercado, avalia os módulos, compra e vende uma ordem pequena em cada corretora e confere o saldo. Com ações configuradas, rode durante o pregão dos EUA.
4. `uv run fcc-trade run --env live --confirm-live` usa dinheiro real. Só inicia se o relatório tiver no máximo 7 dias, cobrir exatamente a configuração atual e cumprir todos os critérios de `[validation]`.

Para usar só uma classe de ativos, deixe a outra lista vazia em `[symbols]`.

## Módulos

| Módulo | O que faz |
|---|---|
| `signals/order_flow.py` | Pressão compradora e vendedora, volume incomum e negócios em bloco |
| `signals/momentum.py` | Força da tendência, aceleração e rompimentos |
| `signals/volatility.py` | Regime e ranking de volatilidade, possíveis reversões |
| `signals/whales.py` | Negócios muito grandes e fluxo de carteiras de Bitcoin monitoradas |
| `signals/arbitrage.py` | Diferenças de preço entre Binance, Coinbase e Kraken, já com taxas. **Só informa** |
| `signals/router.py` | Combina os votos em uma decisão por ativo |

```
feeds → market → signals → router → risk → execution → brokers
                                      ↘ portfolio → state / dashboard
```

O backtest, a demonstração e a operação real usam o mesmo `Engine`.

## Configuração

Copie `trading/default.toml`, edite e passe `--config arquivo.toml` antes do comando. Opções desconhecidas ou incoerentes são recusadas. Qualquer mudança exige nova validação.

## Riscos e paradas

- Tamanho por risco e volatilidade, limites por posição, classe e total.
- Stop-loss e stop móvel são verificados a cada leitura (`poll_seconds`), **não** ficam registrados na corretora. Se o programa parar, as posições ficam sem proteção.
- Perda diária no limite bloqueia novas compras. Queda máxima fecha tudo e para o motor.
- Se não for possível saber o que houve com uma ordem, o motor congela. Confira a conta na corretora e só então rode `uv run fcc-trade reset --env <ambiente>`.
- O estado fica em `~/.fcc-trading`. Rode uma única instância por ambiente e use uma conta só para o motor.

## Limitações

- O backtest usa barras: não há histórico de baleias nem de arbitragem, e esses módulos ficam sem votar nele.
- Ordens do backtest executam na abertura da barra seguinte, com spread, slippage e taxa. Um stop pode sair abaixo do nível definido.
- Os dados de ações vêm da IEX, uma fração do volume total. O lado de cada negócio é estimado.
- Arbitragem não é executada porque exige saldo prévio nas duas corretoras.
- USDT é tratado como 1 dólar.

## Testes

```bash
uv run pytest tests/trading
```
