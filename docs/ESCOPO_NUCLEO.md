# Escopo do AdHub no TCC: núcleo e recursos adicionais

## Problema

Lojas e agências pequenas que anunciam ao mesmo tempo em Meta, Google, TikTok e marketplaces brasileiros
(Mercado Ads, Shopee, Magalu) recebem relatórios separados, cada um com sua métrica e sua atribuição.
Nossa hipótese, a confirmar nas entrevistas, é que elas juntam tudo em planilhas, à mão, para decidir onde cortar ou
aumentar verba. O AdHub junta esses
relatórios, calcula os indicadores do mesmo jeito para todos e aponta o que merece atenção, com o motivo.

## Núcleo (o que a banca deve ver funcionando)

| # | Etapa | Tela | Requisito funcional |
| --- | --- | --- | --- |
| 1 | Importar a planilha de cada plataforma | Importar dados | RF01: aceitar CSV/XLSX em PT e EN, com data e investimento, perguntar a plataforma quando ela não vem no arquivo e mostrar o que foi descartado |
| 2 | Ver o desempenho consolidado | Visão geral, Detalhamento | RF02: KPIs (investimento, receita, ROAS, CPA, ACoS) como razão das somas |
| 3 | Ver se a mídia dá lucro | Rentabilidade | RF03: resultado sobre mídia, lucro e margem quando há custo do produto |
| 4 | Ser avisado do que mudou | Alertas | RF04: alertas com motivo, evidência e ação sugerida |
| 5 | Saber o que fazer com cada campanha | Detalhamento, aba Classificação | RF05: classificação Escalar / Manter / Otimizar / Pausar com os fatores, para campanhas com volume suficiente |
| 6 | Perguntar em linguagem natural | Agente AdHub AI | RF06: respostas só com números do contexto, verificados |

Requisitos não funcionais do núcleo: senha com hash e sessão segura (RNF01), dados isolados por
workspace (RNF02), funcionar sem chave de IA paga (RNF03) e responder em até 3 s com a base de demonstração (RNF04).

RNF04 foi medido numa simulação com 0,1 CPU, a capacidade do plano grátis do Render, e não no próprio Render:

- telas e filtro por plataforma: até 1 s, porque os modelos são calculados no build;
- agente: de 3,0 a 3,5 s, ou seja, até 0,5 s **acima** do requisito;
- filtro ainda não calculado (período ou país, por exemplo), só na primeira vez: de 7 a 12 s na tela e perto de 30 s no agente.

No computador de desenvolvimento, as telas e o agente responderam em até 0,5 s, e um filtro novo levou de 1 a 3 s.

## Recursos adicionais (existem, mas não são o foco da defesa)

Previsões diárias, comparativo A × B, metas, relatório imprimível, e-mail e resumos periódicos,
multimoeda, Row-Level Security no PostgreSQL, publicação em dois App Services. Ficam documentados e
testados; na apresentação, entram só se a banca perguntar. Com `CORE_MODE=true` eles saem do menu.

## Trabalhos futuros

- Integração por API com Meta Marketing API e Google Ads API (exige aprovação do app e token de desenvolvedor).
- Fila de tarefas para rodar os modelos fora da requisição; PostgreSQL com Redis para várias instâncias.
- Rótulos reais de especialistas para treinar a classificação (hoje o Random Forest só mede a consistência das regras).

## Roteiro da demonstração (10 minutos)

1. **(1 min) O problema:** a loja fictícia anuncia em 6 plataformas, cada uma com seu relatório e sua métrica.
2. **(1 min) Importar:** botão "Carregar dados de demonstração" ou upload do CSV; mostrar o relatório de importação.
3. **(2 min) Visão geral:** ROAS da conta 5,2; Mercado Ads 8,0 contra TikTok 1,8. Explicar razão das somas.
4. **(2 min) Problemas detectados:** filtrar a plataforma Meta Ads; o card Anomalias desce para as campanhas e mostra
   o pixel quebrado da Prospecção - Cozinha (semana de 11 a 17/08). Na tela Alertas, a queda de dezembro
   vem com o aviso de que a janela anterior inclui a Black Friday.
5. **(2 min) Classificação:** "Vídeo - Organizadores" em Pausar, com os fatores e a confiança de 61% (caso de borda); "Shopping - Utilidades"
   em Otimizar. Nos Alertas, as duas aparecem como "vem perdendo força"; na Visão geral, mostrar o Plano de verba.
6. **(1 min) Agente:** "Como foi o ROAS em agosto em relação a julho?" e mostrar a verificação dos números.
7. **(1 min) Validação:** o que já foi medido com dados sintéticos e o que falta testar com pessoas (`PLANO_DE_VALIDACAO.md`).
   Se as entrevistas e o teste de usabilidade acontecerem antes da defesa, mostrar os resultados aqui.

Plano B: vídeo gravado do mesmo roteiro e execução local (`flask --app app run`) sem internet.
