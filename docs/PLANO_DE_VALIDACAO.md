# Plano de validação com usuários

Objetivo: verificar se o problema existe para o público-alvo (entrevistas) e se o AdHub resolve o
problema de forma usável (teste de usabilidade com SUS). É o que transforma o software em pesquisa.

## Hipóteses

| # | Hipótese | Como verificar | Critério de sucesso |
| --- | --- | --- | --- |
| H1 | Quem anuncia em 3+ plataformas gasta 2 h ou mais por semana consolidando relatórios | Entrevistas | Mediana ≥ 2 h/semana em pelo menos 5 entrevistados |
| H2 | Os relatórios nativos não dizem onde cortar verba | Entrevistas | 6 de 8 citam a dificuldade espontaneamente |
| H3 | Os modelos encontram a maioria dos problemas plantados | Base com gabarito, sem usuários ([resultado](../sample_data/GABARITO_DEMO.md)) | Pelo menos 2 de 3 eventos detectados ou corretamente classificados |
| H4 | Um usuário novo conclui as tarefas principais sem ajuda | Teste de usabilidade | 80% das tarefas concluídas |
| H5 | O AdHub é percebido como fácil de usar | Questionário SUS | Média ≥ 68 |

H3 já foi medida: 3 de 3, em dados sintéticos. H1, H2, H4 e H5 dependem de pessoas e ainda não foram testadas.

## Etapa 1: entrevistas de descoberta (5 a 8 pessoas, 30 min cada)

**Quem:** gestores de tráfego, donos de loja em marketplace, analistas de agência pequena. Recrutar em
grupos de vendedores do Mercado Livre e Shopee, LinkedIn e contatos do Senac.

**Regra de ouro:** perguntar sobre o passado, nunca "você usaria?". Gravar só com consentimento.

1. Me conte do seu trabalho com anúncios. Em quais plataformas você anuncia hoje?
2. Pense na última vez que precisou decidir onde colocar mais ou menos verba. Como foi, passo a passo?
3. De onde vieram os números? Quanto tempo levou para juntar tudo?
4. O que foi mais difícil ou chato nesse processo?
5. Já tomou uma decisão errada por causa de um número que não viu a tempo? O que aconteceu?
6. Que ferramenta, planilha ou pessoa te ajuda hoje? O que ela não resolve?
7. Quanto você ou sua empresa pagam hoje por ferramentas de relatório?
8. Tem mais alguém que eu deveria entrevistar?

**Análise:** transcrever, marcar trechos por tema (tempo gasto, dores, ferramentas atuais, decisões) e
contar em quantas entrevistas cada tema aparece. Não inventar citações; anonimizar (Entrevistado 1, 2…).

## Etapa 2: teste de usabilidade (5 a 8 pessoas, 20 min cada)

Base: a de demonstração (`sample_data/demo_loja_brasil_2025.csv`). Sem ajuda do pesquisador; o
participante pensa em voz alta. Medir: concluiu (sim/não), tempo e erros.

| # | Tarefa | Conclusão esperada |
| --- | --- | --- |
| T1 | Importe a planilha da loja | Base importada, 4.380 linhas |
| T2 | Diga qual plataforma teve o maior retorno no ano | Mercado Ads (ROAS 8,0) |
| T3 | Encontre a campanha que deveria ser pausada e diga por quê | Vídeo - Organizadores, classificada como Pausar (ROAS abaixo de 1 de outubro a dezembro) |
| T4 | Descubra o que aconteceu com a Prospecção - Cozinha em agosto | Filtra Meta Ads e acha a anomalia de CPA na semana de 11 a 17/08 |
| T5 | Pergunte ao agente como foi o ROAS de agosto em relação a julho | Resposta com números do contexto (5,16x para 5,44x) |

## Etapa 3: questionário SUS (System Usability Scale)

Responder de 1 (discordo totalmente) a 5 (concordo totalmente), logo após o teste:

1. Eu acho que gostaria de usar este sistema com frequência.
2. Eu achei o sistema desnecessariamente complexo.
3. Eu achei o sistema fácil de usar.
4. Eu acho que precisaria de ajuda de uma pessoa técnica para usar o sistema.
5. Eu achei que as várias funções do sistema estão bem integradas.
6. Eu achei que o sistema apresenta muita inconsistência.
7. Eu imagino que a maioria das pessoas aprenderia a usar este sistema rapidamente.
8. Eu achei o sistema muito complicado de usar.
9. Eu me senti confiante ao usar o sistema.
10. Eu precisei aprender muitas coisas antes de conseguir usar o sistema.

**Cálculo:** itens ímpares valem (resposta − 1); itens pares valem (5 − resposta). Some e multiplique
por 2,5 (escala de 0 a 100). Referência: 68 é o meio da escala (percentil 50, Lewis e Sauro, 2018); "bom" fica perto de 71
e "excelente", de 85 (Bangor, Kortum e Miller, 2009). Passar de 68 mostra usabilidade na média, não que o sistema é fácil.

**Como reportar:** média, desvio padrão e intervalo de confiança de 95% (com 5 a 8 pessoas o intervalo é
largo; diga isso nas limitações). Taxa de conclusão por tarefa e tempo mediano em tabela.

## Ética e LGPD

Termo de consentimento livre e esclarecido (TCLE) assinado antes de cada sessão: objetivo, duração,
gravação opcional, direito de desistir, anonimização. Se o curso exigir, submeter ao comitê de ética.
Guardar as gravações só até o fim do TCC.
