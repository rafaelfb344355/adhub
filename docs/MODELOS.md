# Modelos de ciência de dados: método e resultados

Todos os números deste documento vêm de **dados sintéticos**. Eles mostram se os modelos acham o que sabemos que está
nos dados; não provam desempenho em contas reais. Para repetir: `python scripts/avaliar_gabarito.py` (segundos) e
`python scripts/avaliar_modelos.py --lojas 100` (cerca de 8 minutos; grava [`resultados_modelos.json`](resultados_modelos.json)).

| Pergunta do gestor | Modelo | Arquivo |
| --- | --- | --- |
| Alguma campanha vem piorando aos poucos? | Desgaste: teste de tendência de Mann-Kendall | `machine_learning/trend_detection.py` |
| Como divido a mesma verba? | Plano de verba: regressão de Poisson e otimização do retorno marginal | `machine_learning/budget_optimizer.py` |
| Posso confiar nesta classificação? | Confiança da classe: bootstrap por semana | `machine_learning/classification.py` |

Usam scikit-learn, scipy e numpy, sem serviço pago.

## 1. Desgaste de campanha

O detector de anomalias compara cada semana com as oito anteriores. Se a campanha piora um pouco por semana, a
referência piora junto e o aviso demora ou não vem. No gabarito, ele achou a queda do TikTok só pelo CPA, quatro semanas
depois do início, e não diz desde quando a campanha piora. O modelo de desgaste procura a tendência:

1. calcula CTR, taxa de conversão e CPC por semana e por campanha;
2. desconta a mediana das outras campanhas na mesma semana, para não confundir sazonalidade com problema;
3. aplica Mann-Kendall em janelas de 10 semanas, com correção de Benjamini-Hochberg para múltiplos testes;
4. só avisa se a piora passar de 30%.

**Resultado em 100 lojas simuladas.** A alternativa simples é a regra "caiu 30% em relação às 4 semanas anteriores". Ela
aparece pura e com os mesmos dois filtros do modelo: ignorar campanhas com pouco volume e descontar o movimento das outras.

| Cenário | Método | Desgastes achados em 16 semanas | Atraso mediano | Lojas com alarme falso no fim do ano | Lojas com alarme falso em algum mês |
| --- | --- | --- | --- | --- | --- |
| Ruído independente | Modelo | 99% | 8 semanas | 0% | 9% |
| Ruído independente | Regra simples | 86% | 7 semanas | 23% | 90% |
| Ruído independente | Regra simples com os filtros | 84% | 7 semanas | 4% | 25% |
| Oscilação persistente (estresse) | Modelo | 94% | 7 semanas | 25% | 81% |
| Oscilação persistente (estresse) | Regra simples | 91% | 6 semanas | 53% | 98% |
| Oscilação persistente (estresse) | Regra simples com os filtros | 89% | 6 semanas | 21% | 84% |

"Em algum mês" significa pelo menos um alarme falso nas 11 verificações feitas ao longo do ano.

A comparação justa é com a regra filtrada. Em contas estáveis o modelo ganha: acha mais (99% contra 84%) com menos alarme
falso (9% contra 25%). Em contas que oscilam muito os dois são parecidos, e a maior parte da vantagem sobre a regra pura
vem dos filtros, não do teste estatístico.

**Limites.** O teste supõe semanas independentes. Quando CTR e conversão oscilam por semanas seguidas, ele erra muito
mais: 81% das lojas tiveram algum alarme falso no ano. O aviso chega cerca de dois meses depois do início. A data de
início é uma estimativa: no gabarito ela acertou o TikTok (01/09) e antecipou em três semanas o Shopping (22/09, quando
o evento começa em 15/10). A causa mostrada é uma hipótese ligada à métrica, não um diagnóstico.

## 2. Plano de verba

ROAS médio diz quanto a campanha rendeu, não quanto renderia o próximo real. O modelo estima a **elasticidade** de cada
campanha (quanto as conversões crescem com a verba), com efeito de dia para descontar a sazonalidade e encolhimento
bayesiano para campanhas com poucos dados. Depois redistribui a mesma verba total, com mudança de até 20% por campanha,
e mostra uma faixa de 80% para o ganho.

**Resultado em 100 lojas simuladas.** Ganho verdadeiro de margem em 28 dias, com a mesma verba.

| Política | Orçamento quase fixo | Orçamento varia 25% |
| --- | --- | --- |
| Plano de verba do AdHub | 6,6% | 6,4% |
| Ordenar pelo ROAS médio | 6,4% | 6,3% |
| Ótimo teórico (conhece a verdade) | 6,8% | 6,6% |
| Regra antiga do AdHub, por plataforma | 0,7% | 0,7% |

- A vantagem sobre o ROAS médio existe, mas é **pequena**: 0,16 ponto percentual (intervalo de 95%: 0,09 a 0,23) e 0,18
  (0,11 a 0,26). O plano foi melhor em 66% e 71% das lojas.
- A regra antiga move bem menos dinheiro, então a comparação com ela não é equilibrada.
- A faixa de 80% conteve o ganho verdadeiro em 81% e 76% das lojas.

**Limites.** A simulação usa a mesma forma de curva que o modelo supõe, o que o favorece. Em dados reais, quem aumenta a
verba porque a campanha vai bem faz a elasticidade parecer maior do que é. O valor mostrado na demonstração (R$ 23.750 de
margem em 28 dias) é uma estimativa do modelo. Um teste em uma loja pequena não enxergaria um ganho desse tamanho: em 25
experimentos grandes de publicidade, o intervalo de confiança mediano do retorno passou de 100 pontos percentuais
([Lewis e Rao, 2015](https://ideas.repec.org/a/oup/qjecon/v130y2015i4p1941-1973.html)). Confirmar exige medir em muitas lojas.

**A demonstração promete mais do que a simulação mediu.** R$ 23.750 são 10,2% da margem de 28 dias, acima dos 6,6% medidos
nas lojas simuladas. E a base de demonstração foi gerada com retorno constante: cada real a mais rende o mesmo. Ela mostra
como o plano funciona, não a vantagem dele sobre seguir o ROAS médio. Por isso a tela traz os 6,6% ao lado da estimativa.

**O plano não mede a venda que só aconteceu por causa do anúncio.** Ele usa a venda que a plataforma atribui. Na
demonstração, no ano, só 15% a 16% das vendas de busca da própria marca e de remarketing são de clientes novos, contra 59%
a 62% nas outras campanhas (a tela do plano mostra só os últimos 28 dias, e por isso os percentuais mudam um pouco). Sem mexer nessas duas, o ganho estimado cai de R$ 23.750 para R$ 16.113 (faixa de 80%: R$ 13.785 a
R$ 18.330). A tela avisa quando uma campanha que recebe aumento tem menos de 30% de clientes novos; esse corte é escolha
da equipe.

## 3. Confiança da classificação

As regras que classificam a campanha usam limites relativos à conta. Sorteando as semanas 400 vezes e reaplicando as
regras, o AdHub mede em quantas simulações a campanha fica na mesma classe. Abaixo de 70% a tela mostra "caso de borda".

**Resultado em 1.000 campanhas de 100 lojas.** Comparação com a classe obtida em outros 90 dias do mesmo processo.

| Confiança informada | Campanhas | Mantiveram a classe |
| --- | --- | --- |
| 90% a 100% | 764 | 97% |
| 70% a 90% | 136 | 65% |
| 50% a 70% | 86 | 56% |
| menos de 50% | 14 | 43% |

Mais confiança significa classe mais estável, mas entre 70% e 90% o número é otimista. A confiança mede
**estabilidade**, não se a decisão é certa. Na demonstração, "Vídeo - Organizadores" aparece como Pausar com 61%,
porque até agosto ela rendia bem mais do que no fim do ano.

**Limites.** As classes são relativas à conta: "Pausar" quer dizer as piores desta conta, não que a campanha dê prejuízo.
Elas também comparam o ROAS de plataformas que contam vendas por prazos diferentes (no padrão, 30 dias após o clique no
Google Ads, 14 no Mercado Ads e 7 na Shopee), sem corrigir essa diferença.

## 4. Testado e deixado de fora

Um classificador supervisionado para prever queda de ROAS de 20% nas quatro semanas seguintes, com validação temporal na
base de demonstração, chegou a AUC de 0,70 (regressão logística) e 0,65 (gradient boosting). Apenas apostar que quem
subiu há pouco vai cair já dá 0,64. São 300 exemplos sobrepostos de 12 campanhas e 13% de quedas: evidência fraca. Por isso
ele não entrou no produto.

## Como os testes evitam otimismo

- O limite de 30% foi escolhido em 25 lojas; a medição final usou outras lojas, com outra semente.
- Cada modelo é comparado com uma alternativa simples, e a confiança com o resultado de outros dados.
- Os casos ruins (estresse, faixa de 70% a 90%) estão nas tabelas.
