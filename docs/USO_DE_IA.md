# Declaração de uso de inteligência artificial

> Modelo para preencher com o orientador. Confirme a regra do Senac e do curso para trabalhos feitos com
> apoio de IA antes de entregar. Não declare nada que não seja verdade: a banca pode perguntar sobre
> qualquer parte do código.

## Ferramentas usadas

| Ferramenta | Para quê | Em quais partes |
| --- | --- | --- |
| (ex.: assistente de código com IA) | (ex.: gerar a primeira versão, revisar, escrever testes) | (preencher) |
| Provedor de LLM no agente AdHub AI | Redigir respostas em linguagem natural a partir de números calculados | `ai/` (em execução, não na escrita do código) |

## O que foi decisão do autor

Preencha com as decisões que você tomou e consegue justificar: problema e público, escolha das
plataformas e métricas, regras de classificação e alerta, escopo do núcleo, validação com usuários.

## Como o autor verificou o que a IA produziu

- Suíte de testes automatizados (`python -m pytest -q`).
- Base com gabarito (`sample_data/GABARITO_DEMO.md`) e avaliação (`python scripts/avaliar_gabarito.py`).
- Conferência manual dos cálculos dos KPIs (ex.: ROAS = soma da receita ÷ soma do investimento).
- Testes com usuários (`docs/PLANO_DE_VALIDACAO.md`).

## Partes que o autor domina e defende

Liste os módulos que você estudou a fundo. Sugestão mínima: `services/data_processing.py` (importação),
`services/metrics.py` (KPIs), `machine_learning/classification.py` e `anomaly_detection.py`,
`services/alert_engine.py` e `ai/guardrails.py`.
