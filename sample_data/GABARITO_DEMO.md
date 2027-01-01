# Base de demonstração: loja fictícia brasileira (2025)

Arquivo: `demo_loja_brasil_2025.csv`, gerado por `scripts/gerar_dados_demo.py` com semente fixa.
É a base carregada pelo botão **Carregar dados de demonstração**.

**É sintética.** Serve para demonstrar o sistema e para medir se os modelos acham problemas
que sabemos que estão lá. Não substitui a validação com dados reais.

## Como foi construída

- Loja de utilidades domésticas (panelas, utilidades, organizadores), em reais, 01/01 a 31/12/2025.
- 12 campanhas em 6 plataformas: Google Ads, Meta Ads, TikTok Ads, Mercado Ads, Shopee Ads e Magalu Ads.
- 4.380 linhas (uma por campanha por dia), no formato do Excel brasileiro (`;` e vírgula decimal).
- ROAS anual por plataforma entre 1,8 (TikTok) e 8,0 (Mercado Ads); ROAS da conta em 5,2.
- Sazonalidade: fim de semana mais forte nos marketplaces; janeiro fraco; picos no Dia das Mães,
  Dia dos Pais, Black Friday e Natal; CPC 25% mais caro em novembro e dezembro.
- Colunas financeiras: CMV (custo do produto) e novos clientes, para a tela de Rentabilidade.

## Eventos plantados (gabarito)

| # | Evento | Campanha | Período | O que acontece nos dados | O que o AdHub deveria fazer |
| --- | --- | --- | --- | --- | --- |
| 1 | Pixel do Meta quebrado | Prospecção - Cozinha | 12 a 18/08 | Conversões caem 95%; o gasto continua | Alerta de CPA/ROAS na semana |
| 2 | Concorrente no Google Shopping | Shopping - Utilidades | a partir de 15/10 | CPC sobe 60% (mesmo gasto, menos cliques) | Alerta de CPA; classificar como Otimizar |
| 3 | Criativo cansado no TikTok | Vídeo - Organizadores | set a dez | CTR e conversão caem até 65%; ROAS abaixo de 1 | Classificar como Pausar |

## Resultado medido (`python scripts/avaliar_gabarito.py`)

| Evento | Detector original | Detector corrigido | Modelo de desgaste | Classificação |
| --- | --- | --- | --- | --- |
| 1. Pixel quebrado | não detectado | CPA e ROAS, semana 11 a 17/08 | não se aplica (queda repentina) | Pausar |
| 2. CPC do Shopping | CPA, semanas de 13/10 a 02/11 | igual | CPC, aviso em 09/11, início estimado em 22/09 (o evento começa em 15/10) | Otimizar (acertou) |
| 3. Criativo cansado | não detectado | não detectado | CTR, aviso em 12/10, início estimado em 01/09 (data certa) | Pausar (acertou) |

- **Correção 1:** o volume mínimo de conversões passou a considerar o volume esperado, não só o
  observado. Antes, uma semana com o pixel quebrado (6 conversões) ficava fora da avaliação.
- **Correção 2:** picos em datas fortes do varejo agora vêm marcados como sazonais (110 de 132 alertas
  na base de demonstração), para não serem lidos como defeito.
- **Limite honesto:** o detector compara com as 8 semanas anteriores, então uma queda gradual
  (evento 3) não vira anomalia. Ela é pega pelo modelo de desgaste e pela classificação (Pausar).
  Detalhes e medições em 100 lojas simuladas: [`docs/MODELOS.md`](../docs/MODELOS.md).
