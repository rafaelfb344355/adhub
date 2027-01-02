# AdHub

[![Testes](https://github.com/rafaelfb344355/adhub/actions/workflows/tests.yml/badge.svg)](https://github.com/rafaelfb344355/adhub/actions/workflows/tests.yml)

O AdHub junta os relatórios de anúncios de Meta, Google, TikTok e marketplaces brasileiros (Mercado Ads, Shopee,
Magalu), calcula os indicadores do mesmo jeito para todos e diz o que fazer com as campanhas, com o motivo.

Trabalho de Conclusão de Curso do MBA no Senac, **em andamento**.

**Equipe:** Ana Clara, Higor Cabral, João Barreto, Maria do Carmo e Rafael ([@rafaelfb344355](https://github.com/rafaelfb344355)).

**[Página de apresentação](https://rafaelfb344355.github.io/adhub/)** ·
**[Demonstração](https://adhub-ormg.onrender.com)** (hospedagem gratuita: o primeiro acesso pode demorar; clique em **Entrar como visitante**)

![Visão geral do AdHub com a recomendação principal e os indicadores da loja fictícia](docs/imagens/visao-geral.png)

## O problema

Lojas e agências pequenas anunciam ao mesmo tempo em várias plataformas. Cada uma entrega um relatório com suas
próprias colunas e métricas, e a decisão de onde cortar ou aumentar verba acaba em uma planilha montada à mão. O tamanho
desse problema ainda é uma hipótese da equipe: as entrevistas do [plano de validação](docs/PLANO_DE_VALIDACAO.md) não começaram.

## O que o AdHub faz

1. **Importa relatórios** CSV, XLSX ou JSON, em português ou inglês, com data e investimento. Se o arquivo não disser a plataforma, o AdHub pergunta; se não achar a receita, avisa. Mostra o que foi descartado e por quê. Os nomes de coluna de cada plataforma ainda precisam ser conferidos com arquivos reais.
2. **Calcula os indicadores** (ROAS, CPA, ACoS, lucro) como razão das somas, sem misturar moedas.
3. **Avisa o que mudou**, com evidência, impacto estimado e ação sugerida. Se as conversões somem e os cliques continuam, avisa que pode ser falha na medição, e não manda cortar a verba.
4. **Classifica as campanhas com volume suficiente** em Escalar, Manter, Otimizar ou Pausar, mostrando os fatores da decisão. É preciso ter ao menos 8 campanhas.
5. **Sugere como dividir a mesma verba** entre as campanhas, com a faixa de incerteza do ganho.
6. **Responde perguntas** em português. Os números citados pela IA são conferidos com os dados; sem chave de IA, o agente responde por regras.

![Tela de alertas, com o aviso de que parte da queda de receita é sazonal](docs/imagens/alertas.png)

## Os modelos acham problemas de verdade?

A base de demonstração tem três problemas plantados de propósito, para medir o acerto. Você pode repetir a medição com
`python scripts/avaliar_gabarito.py`.

| Problema plantado | Alerta de anomalia | Alerta de desgaste | Classificação da campanha |
| --- | --- | --- | --- |
| Pixel de conversão quebrado por uma semana | Encontrado, na semana certa | Não se aplica | Pausar (sem classe esperada) |
| Clique 60% mais caro no Google Shopping | Encontrado | Encontrado | Otimizar (esperado) |
| Criativo cansado no TikTok, com queda gradual | Encontrado pelo CPA, quatro semanas depois do início | Encontrado, com início na data certa | Pausar (esperado) |

O detector original achava 1 dos 3. Esse resultado tem dois limites: a mesma base serviu para corrigir o detector, e dos 22
alertas negativos por campanha só 8 são de problema plantado. Os outros 14 não correspondem a nenhum.

Os modelos também foram medidos em 100 lojas simuladas, sempre contra uma alternativa simples:

- **Desgaste de campanha:** em contas estáveis, achou 99% das quedas graduais, contra 84% de uma regra simples com os mesmos filtros, com atraso mediano de 8 semanas. Em contas que oscilam muito, os dois empatam e dão muito alarme falso.
- **Plano de verba:** com a mesma verba, 6,6% de margem a mais, contra 6,4% de quem só segue o ROAS médio. A vantagem é pequena.
- **Confiança da classificação:** das campanhas com 90% ou mais, 97% mantiveram a classe em outros dados.

Tudo isso é em dados sintéticos e não substitui a validação com usuários, que é a próxima etapa
([plano](docs/PLANO_DE_VALIDACAO.md)). Método, tabelas completas e limites em [Modelos](docs/MODELOS.md).

## Como foi construído

| Camada | Tecnologia | Onde olhar |
| --- | --- | --- |
| Aplicação web | Python 3.13, Flask, SQLAlchemy, Alembic | `routes/`, `services/`, `database/` |
| Análise e modelos | pandas, scikit-learn, scipy, statsmodels | `services/metrics.py`, `machine_learning/` |
| Agente | Qualquer provedor compatível com a API da OpenAI, ou regras | `ai/` |
| Interface | HTML, CSS e JavaScript, com Chart.js | `templates/`, `static/` |
| Banco | SQLite ou PostgreSQL com Row-Level Security | `database/rls.py` |
| Testes e publicação | pytest, Playwright, GitHub Actions, Render | `tests/`, `.github/workflows/` |

Três decisões que explicam o projeto:

- **Regras antes do modelo.** Não há campanhas rotuladas por especialistas, então quem classifica são regras explicáveis. O Random Forest só mede a consistência delas.
- **A IA não acessa o banco.** Ela recebe um resumo já calculado, e um verificador confere se cada número citado existe nos dados ([`ai/guardrails.py`](ai/guardrails.py)).
- **Cada equipe vê só os seus dados.** O isolamento é conferido na sessão, em cada consulta e, no PostgreSQL, pelo próprio banco.

## Rodar na sua máquina

```bash
git clone https://github.com/rafaelfb344355/adhub && cd adhub
python -m venv .venv && source .venv/bin/activate    # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
flask --app app run
```

Abra http://127.0.0.1:5000, clique em **Criar conta** e depois em **Carregar dados de demonstração**. Não precisa de
chave de IA nem de banco instalado. Para rodar os testes: `python -m pytest -q`.

## Documentação

- [Guia técnico](docs/GUIA_TECNICO.md): instalação completa, importação, modelos, segurança, agente e publicação
- [Modelos: método, resultados e limites](docs/MODELOS.md)
- [Escopo e roteiro da demonstração](docs/ESCOPO_NUCLEO.md)
- Histórico de dezembro de 2026: [auditoria](docs/01_AUDITORIA.md), [relatório técnico](docs/RELATORIO_FINAL.md) e [melhorias da versão 4](docs/MELHORIAS_V4.md)
- [Privacidade e LGPD](docs/LGPD.md)
- [Declaração de uso de IA](docs/USO_DE_IA.md)
- [Publicação no Azure](DEPLOY_AZURE.md) (preparada, ainda não executada)
