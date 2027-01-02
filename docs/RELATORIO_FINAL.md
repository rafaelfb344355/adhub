# AdHub: relatório final da auditoria e preparação para produção

> **Documento histórico de dezembro de 2026.** O estado atual está no [README](../README.md) e em [MODELOS.md](MODELOS.md).

Data: 06/12/2026. Trabalho feito sobre a versão "adhub-melhorias".
Diagnóstico detalhado da Fase 1: `docs/01_AUDITORIA.md`. Guia de publicação: `DEPLOY_AZURE.md`.

---

## 1. Diagnóstico inicial (resumo)

A base estava sólida em vários pontos:

- autenticação;
- workspaces com isolamento e RLS;
- importação;
- KPIs corretos (razão das somas);
- modelos mensais de ML com backtest;
- agente de IA verificado.

O que faltava estava concentrado em quatro frentes:

1. **Previsão:** só mensal e com poucas métricas.
2. **Alertas:** calculados na hora, sem histórico nem regras.
3. **E-mail:** só console/SMTP, sem registro e sem notificações.
4. **Produção:** um único app, sem `/health` e sem tema claro.

Nenhuma tela usava números simulados.

## 2. Problemas encontrados e corrigidos

| Problema | Correção | Teste |
|---|---|---|
| Detector de anomalias com falsos alarmes de CPA/ROAS em dias com poucas conversões (327 alertas negativos na base sintética) | Volume mínimo: 20 conversões e 100 cliques por período. Caiu para 100 alertas, e as anomalias plantadas continuam detectadas | `test_ml.py`, `test_structural.py` |
| Arquivo com duas moedas descartava as linhas da segunda | Moeda por linha (`campaign_metrics.currency`) e conversão pelas cotações do workspace | `test_data_processing.py` |
| Logs em texto livre, sem identificação | Logs JSON com `X-Request-ID`, e-mails mascarados e erro 500 em JSON sem detalhes internos | `test_structural.py` |
| **Token de redefinição de senha e de verificação de e-mail gravado no log de acesso** | Variáveis de rota com "token" viram `***` | `test_security_phase7.py` |
| Modo console em produção escreveria links de senha no log | Em produção, registra só assunto e e-mail mascarado | revisão de código, mais `test_email_notifications.py` |
| Corrida entre o sino e a página de alertas (UNIQUE em `alert_runs`) | Trava por workspace (thread) e advisory lock no PostgreSQL | `test_alerts.py` |
| Texto "null" na seção de notificações e erro falso no modo de teste de e-mail | Corrigidos | `test_e2e_browser.py` |
| Listas sem paginação | `page`/`per_page` (máx. 100) com `pagination` na resposta | `test_structural.py` |

## 3. Melhorias implementadas

1. **Previsão diária** de 7, 15, 30, 60 e 90 dias.
   - Métricas: receita, investimento, conversões e novos clientes.
   - Seleção do modelo por backtest, intervalos de 80%, fatores explicativos e data da atualização.
   - Recusa explicada quando o histórico é insuficiente.
   - Página **Previsões**.
2. **Rentabilidade:** ROI, ROAS, CPA, CAC, ticket médio, resultado sobre mídia, lucro bruto/líquido e margem.
   - Lucro e margem aparecem só quando o arquivo traz custos.
   - Comparação por período, plataforma, campanha, produto, país, setor e tipo de campanha.
   - Página **Rentabilidade**.
3. **Alertas persistidos:** 17 regras (problemas, riscos e oportunidades).
   - Configuráveis por workspace (ligar/desligar, limiar, prioridade, cooldown, janela).
   - Sem duplicados, com resolução manual e automática e histórico.
   - Página **Alertas** e sino.
4. **E-mail real:** Azure Communication Services ou SMTP.
   - Registro de cada envio com o estado real, envio de teste e preferências por categoria e frequência.
   - Resumos diário, semanal e mensal.
5. **Tema claro e escuro:** todas as páginas e gráficos, salvo na conta e no navegador; o primeiro acesso segue o aparelho.
6. **Segurança:** `/health`, HSTS, CORS por lista, trava do backend por segredo compartilhado, SameSite configurável e limite na rota de tema.
7. **Dois App Services:** frontend (proxy e estáticos) e backend (API), modo de desenvolvimento com um comando e agendador interno opcional.
8. **Documentação e Postman:** `DEPLOY_AZURE.md`, `.env.example` completo e coleção do Postman atualizada (91 requisições, 140 verificações, todas passando).

## 4. Arquivos criados e modificados

**Criados**

- Docs e configuração:
  - `DEPLOY_AZURE.md`
  - `docs/01_AUDITORIA.md`
  - `docs/RELATORIO_FINAL.md`
  - `wsgi.py`
  - `startup.sh`
- Backend:
  - `logging_config.py`
  - `security/frontend_gate.py`
  - `routes/alerts.py`, `routes/common.py`, `routes/finance.py`, `routes/notifications.py`
  - `services/alert_engine.py`, `services/alert_service.py`, `services/finance_service.py`, `services/notification_service.py`, `services/scheduler.py`
  - `machine_learning/daily_forecast.py`
- Migrações:
  - `migrations/versions/0002_financeiro_previsoes.py`
  - `migrations/versions/0003_alertas.py`
  - `migrations/versions/0004_notificacoes_tema.py`
- Frontend (páginas do backend):
  - `templates/alerts.html`, `templates/finance.html`, `templates/forecast.html`
  - `static/js/theme-init.js`
  - `static/js/pages/alerts.js`, `static/js/pages/finance.js`, `static/js/pages/forecast.js`, `static/js/pages/settings.js`
- App Service do frontend:
  - `frontend/app.py`, `frontend/config.py`, `frontend/wsgi.py`
  - `frontend/startup.sh`, `frontend/requirements.txt`, `frontend/.env.example`
- Scripts:
  - `scripts/build_frontend.py`
  - `scripts/dev.py`
- Testes:
  - `tests/test_alerts.py`
  - `tests/test_email_notifications.py`
  - `tests/test_finance_forecast.py`
  - `tests/test_frontend_proxy.py`
  - `tests/test_security_phase7.py`
  - `tests/test_structural.py`

**Modificados**

- Configuração e arquivos de deploy:
  - `.env.example`, `.gitignore`
  - `app.py`, `config.py`
  - `requirements.txt`
  - `startup.txt`
- Banco de dados:
  - `database/connection.py`, `database/models.py`, `database/repositories.py`
- Machine learning:
  - `machine_learning/anomaly_detection.py`
- Rotas:
  - `routes/ai_agent.py`, `routes/imports.py`, `routes/ml.py`, `routes/settings.py`
- Segurança:
  - `security/workspaces.py`
- Serviços:
  - `services/data_processing.py`, `services/email_service.py`, `services/goals_service.py`, `services/ml_service.py`
- Arquivos estáticos (CSS, ícones e JS):
  - `static/assets/icons.svg`
  - `static/css/app.css`
  - `static/js/api.js`, `static/js/app.js`, `static/js/charts.js`
  - `static/js/pages/dashboard.js`, `static/js/pages/details.js`, `static/js/pages/goals.js`
- Templates:
  - `templates/_auth.html`, `templates/base.html`, `templates/error.html`
  - `templates/login.html`, `templates/settings.html`, `templates/signup.html`
- Coleção do Postman:
  - `postman/AdHub.postman_collection.json`
- Testes:
  - `tests/test_data_processing.py`, `tests/test_migrations.py`, `tests/test_workspaces.py`

## 5. Bibliotecas

Nenhuma tecnologia existente foi substituída. Única dependência nova no backend: `azure-communication-email` (SDK oficial do ACS).

O frontend usa apenas `Flask`, `requests` e `gunicorn`. Os modelos usam bibliotecas já presentes:

- `statsmodels`: ETS / Holt-Winters;
- `scikit-learn`: Ridge, Gradient Boosting, Isolation Forest, K-Means, Random Forest;
- `pandas` e `numpy`.

## 6. Modelos de previsão e métricas de validação

**Concorrentes, para cada métrica e horizonte**

| Modelo | Descrição |
|---|---|
| ETS (Holt-Winters) | tendência amortecida + sazonalidade semanal |
| Regressão Ridge | calendário (dia da semana, mês, tendência) + investimento; o investimento futuro é o previsto |
| Gradient Boosting | calendário |
| **Referência (baseline)** | mesmo dia da semana anterior (seasonal naive) |

**Validação por backtest com origem móvel**

- Até 3 cortes no tempo. Cada modelo prevê o horizonte usando só o passado.
- Métricas:
  - **MAE** (erro médio diário);
  - **RMSE**;
  - **MAPE** (nos dias com valor);
  - **erro do total do período**.
- Vence o menor MAE.
- A tela mostra quanto o escolhido erra a menos que a referência.

**Regras de saída**

- **Histórico mínimo:** maior entre 56 dias e 2× o horizonte. Abaixo disso, a resposta é "insuficiente", com o motivo.
- **Intervalo de 80%:** empírico. Meia largura = maior entre o resíduo diário × √h e o erro total do backtest.
- **Confiabilidade pelo MAPE do backtest:**
  - alta: até 10%;
  - média: até 25%;
  - baixa: acima de 25%.
- **Derivadas:** ROAS, ROI de mídia, CPA, CAC e ticket médio são calculados a partir dos totais previstos.
  - Lucro bruto e líquido só existem quando há custos no histórico, aplicando a proporção de custo dos últimos 90 dias.
  - Sem custos, o sistema mostra "resultado sobre a mídia" e avisa que isso não é lucro.

**Resultado na base sintética (receita, 30 dias):** Ridge escolhido, MAE 17% menor que a referência, erro do total de 1,3%.

**Fórmulas financeiras (todas verificáveis)**

- ROAS = receita ÷ investimento
- ROI de mídia = (receita − investimento) ÷ investimento
- CPA = investimento ÷ conversões
- CAC = investimento ÷ novos clientes
- Ticket médio = receita ÷ conversões
- Lucro bruto = receita − custo dos produtos
- Lucro líquido = lucro bruto − investimento − outros custos
- Margem = lucro líquido ÷ receita

Cada indicador informa a cobertura: quantas linhas tinham o dado necessário. A sobra depois da mídia, o ROAS de equilíbrio e o lucro
líquido só aparecem quando os custos cobrem pelo menos 80% da receita. Vale para a tela, os alertas e o agente.

## 7. Regras dos alertas

**Janela:** últimos N dias dos dados (7, 14 ou 30; padrão 30) contra os N anteriores. Cada alerta guarda:

- tipo, entidade e métrica;
- valor atual, referência e impacto estimado;
- prioridade e confiança;
- recomendação, evidência e período;
- data de detecção.

| Regra | Tipo | O que verifica | Limiar padrão | Prioridade | Cooldown |
|---|---|---|---|---|---|
| `media_loss` | problema | Receita abaixo do investimento (ROI de mídia abaixo do limiar); com custo dos produtos no arquivo, também margem que não paga os anúncios (desde jan/2027; exige custo em 80% da receita ou mais) | 0% | alta | 72 h |
| `spend_up_no_revenue` | problema | Investimento sobe e a receita não acompanha | +20% | média | 72 h |
| `goal_breach` | problema | Meta cadastrada (ROAS, ROI, CPA, CAC...) fora da faixa | metas | alta | 24 h |
| `cac_rising` | problema | CAC em alta | +25% | média | 72 h |
| `conversions_drop` | problema | Queda de conversões | −30% | alta | 72 h |
| `revenue_drop` | problema | Queda de receita | −25% | alta | 72 h |
| `high_spend_low_return` | problema | Campanha com grande fatia do investimento e ROAS baixo | 10% do investimento | média | 168 h |
| `spend_no_results` | problema | Investimento sem nenhuma conversão | 1% do total | alta | 72 h |
| `below_history` | problema | ROAS abaixo da própria média histórica | −30% | média | 168 h |
| `anomaly` | problema | Anomalia do detector (MAD + Isolation Forest, com volume mínimo) | detector | média | 48 h |
| `fatigue` | problema | Piora gradual de CTR, conversão ou CPC (modelo de desgaste) | 30% | alta | 168 h |
| `future_risk` | **risco** | Queda projetada da receita nos próximos 30 dias (previsão diária) | −15% | alta | 72 h |
| `scale_potential` | oportunidade | ROAS acima da média da conta | +30% | média | 168 h |
| `cpa_reduction` | oportunidade | CPA em queda | −15% | baixa | 168 h |
| `conversions_growth` | oportunidade | Conversões crescendo de forma consistente | +15% | baixa | 168 h |
| `revenue_growth` | oportunidade | Receita em alta | +20% | baixa | 168 h |
| `budget_reallocation` | oportunidade | Plano de verba; sem histórico para ele, mover de "Pausar" para "Escalar" | plano de verba | média | 168 h |

**Comportamento**

- **Prejuízo realizado × risco:** problema é o que já aconteceu nos dados. Risco é projeção e sempre diz "não é prejuízo confirmado".
- **Sem duplicados:** impressão digital por regra + entidade + métrica. Um alerta repetido só incrementa as ocorrências.
- **Cooldown:** um alerta resolvido não reabre antes do prazo.
- **Resolução automática:** quando a condição some.
- **Frescor:** reavaliação no máximo a cada 15 minutos por workspace (antes disso se dados, regras ou metas mudarem, ou forçada pelo botão "Reavaliar agora").

## 8. Situação do provedor de e-mail

| Item | Situação |
|---|---|
| Azure Communication Services | **Implementado.** Testado com simulação do SDK; o envio real depende de credenciais (recurso ACS e domínio verificado) |
| SMTP | **Implementado e testado** com servidor SMTP real local (protocolo completo) |
| Sem provedor | Modo console: nada é enviado, a tela avisa e o registro mostra "não enviado" |
| Registro | Tabela `email_logs`: destinatário mascarado, tipo, provedor, estado (aceito / falhou / não enviado), id da mensagem, erro sem segredos |
| Notificações | 7 categorias; frequência imediata (só alertas), diária, semanal ou mensal; envio de teste; cada usuário vê só os próprios envios |

## 9. Alterações no banco de dados

Todas as alterações foram feitas por migração Alembic, sem apagar dados. O banco continua o mesmo (SQLite ou PostgreSQL).

| Migração | Mudanças |
|---|---|
| 0002 | `campaigns.product`; `campaign_metrics.cogs`, `other_costs`, `new_customers`, `currency`; tabela `forecast_runs` |
| 0003 | tabelas `alert_rules`, `alerts`, `alert_runs`; metas `roi_min` e `cac_max` |
| 0004 | tabelas `email_logs`, `notification_settings`; `users.theme` |

As tabelas novas dos workspaces têm política RLS no PostgreSQL (15 tabelas protegidas no total).

## 10. Configuração dos temas

- **Variáveis CSS:** em `:root` (escuro) e `:root[data-theme="light"]` (claro), no `static/css/app.css`. Nenhuma cor fixa fora delas.
- **Gráficos:** paletas próprias por tema em `static/js/charts.js`. A troca recolore os gráficos abertos.
- **Ordem de escolha:** preferência da conta (`users.theme`), depois o navegador (`localStorage "adhub:theme"`), depois o aparelho (`prefers-color-scheme`).
- **Aplicação:** pelo `static/js/theme-init.js`, no `<head>`, antes da primeira pintura.
- **API:** `PUT /api/me/theme` com `dark`, `light` ou `system`.

## 11. Variáveis de ambiente

A lista completa, com explicações, está em `.env.example` (backend) e `frontend/.env.example`. Resumo:

- **Backend, obrigatórias em produção:** `APP_ENV`, `SECRET_KEY`, `DATABASE_URL`, `FRONTEND_SHARED_SECRET`, `APP_BASE_URL`.
- **Backend, opcionais:**
  - E-mail: `ACS_CONNECTION_STRING` / `ACS_ENDPOINT`, `SMTP_*`, `MAIL_FROM`, `MAIL_BACKEND`.
  - Rotinas: `INTERNAL_SCHEDULER`, `SCHEDULER_INTERVAL_MIN`, `SCHEDULER_LOCK_DIR`.
  - Armazenamento: `UPLOAD_FOLDER`, `AZURE_STORAGE_*`.
  - Segredos: `KEY_VAULT_URL`.
  - Agente de IA (gratuito): `LLM_PROVIDER`, `LLM_API_KEY`, `LLM_MODEL`, `LLM_BASE_URL`, `LLM_MAX_CONTEXT_CHARS`, `LLM_TIMEOUT`.
  - Domínios e sessão: `CORS_ORIGINS`, `API_BASE_URL`, `SESSION_COOKIE_SAMESITE`, `PROXY_HOPS`.
  - Outras: `ALLOW_SIGNUP`, `AUTO_MIGRATE`, `LOG_FORMAT`, `LOG_LEVEL`.
- **Frontend:** `APP_ENV`, `BACKEND_URL`, `FRONTEND_SHARED_SECRET`, `PROXY_HOPS`, `BACKEND_TIMEOUT`, `MAX_BODY_MB`, `STATIC_DIR`.

## 12. Estrutura para o Azure

```
adhub/                 ← App Service BACKEND  (startup: sh startup.sh  → gunicorn wsgi:app)
├── frontend/          ← App Service FRONTEND (startup: sh startup.sh  → gunicorn wsgi:app)
│   ├── app.py         proxy de páginas e /api + estáticos; BACKEND_URL definido só aqui
│   └── static/        gerado por scripts/build_frontend.py
├── wsgi.py, startup.sh, requirements.txt
└── DEPLOY_AZURE.md
```

**Saúde:** `/health` (backend) e `/frontend-health` (frontend).

**Segurança entre os dois:** o backend recusa quem não tem o segredo compartilhado. O navegador vê um domínio só.

## 13. Como rodar localmente

```bash
python -m venv .venv && source .venv/bin/activate     # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env                                   # Windows: copy .env.example .env
flask --app app create-user --email voce@exemplo.com --name "Seu Nome"
flask --app app run                                    # http://127.0.0.1:5000
```

**Formato de produção, com dois serviços:**

```bash
pip install -r frontend/requirements.txt
python scripts/dev.py                                  # abra http://127.0.0.1:8000
```

**Testes:**

```bash
python -m pytest -q
```

Para os testes contra PostgreSQL, defina antes `ADHUB_TEST_DATABASE_URL=postgresql+psycopg2://...`.

## 14. Deploy futuro no Azure

Siga o `DEPLOY_AZURE.md`:

1. Criar os dois apps no mesmo plano.
2. Configurar as variáveis.
3. `sh startup.sh` como comando de inicialização.
4. Configurar o health check.
5. Publicar os dois pacotes zip.
6. Conferir com o checklist.

Nada disso foi executado.

## 15. O que depende de credenciais ou recursos externos

| Funcionalidade | Depende de | Sem isso |
|---|---|---|
| Envio real de e-mails (verificação, senha, convites, alertas, resumos) | Recurso Azure Communication Services com domínio verificado, ou conta SMTP | Modo console: nada é enviado, e a tela avisa |
| Publicação | Assinatura Azure e dois App Services (gera cobrança) | Roda localmente |
| PostgreSQL com RLS | Servidor PostgreSQL | SQLite (isolamento pelo backend, testado) |
| Key Vault | Cofre e identidade gerenciada | Variáveis de ambiente |
| Blob Storage para uploads | Conta de armazenamento | Pasta local / `/home/data/uploads` |
| Agente com IA generativa | Chave gratuita de um provedor (Gemini, Groq, OpenRouter, Hugging Face) ou Ollama local | Modo de regras (funciona sem IA generativa) |
| Rotinas com várias instâncias | Agendador externo | `INTERNAL_SCHEDULER=true` (1 instância) |

## 16. Testes executados

| Suíte | Resultado |
|---|---|
| SQLite + navegador real (Playwright) | 357 passaram, 7 pulados (exclusivos do PostgreSQL), em 01/01/2027 |
| PostgreSQL, sem os testes de navegador | 357 passaram, 0 pulados, em 01/01/2027 |
| Coleção do Postman (newman, servidor real) | 91 requisições, 140 verificações, 0 falhas |
| Bandit (análise estática) | 0 achados médios ou altos |
| pip-audit (dependências) | 0 vulnerabilidades conhecidas |
| Dois serviços com Gunicorn + navegador | login, todas as páginas e upload pelo proxy, sem erros de JavaScript |

**Pendências conhecidas**

- O envio real pelo ACS não pôde ser testado sem credenciais.
- Para chamar a API de outro domínio (em vez do proxy), as escritas exigem revisar a checagem de Referer do CSRF.
- O limite de tentativas de login é em memória: correto com 1 instância; com várias, use Redis.

## 17. Atualização: agente de IA com provedor gratuito (06/12/2026)

- **Provedores gratuitos** pela API compatível com OpenAI: `gemini` (padrão recomendado, modelo `gemini-3.5-flash-lite`), `groq` (`openai/gpt-oss-120b`), `openrouter` (modelos `:free`), `huggingface`, `ollama` (local) e `custom`. Configuração: `LLM_PROVIDER` + `LLM_API_KEY`. O Azure OpenAI deixou de ser necessário.
- **Contexto do agente atualizado** com rentabilidade dos últimos 30 dias, previsão diária de 30 dias (faixa, confiabilidade, erro do backtest), alertas abertos (por prioridade) e metas. Regras novas no prompt: "resultado sobre a mídia não é lucro", "projeção é risco, não prejuízo".
- **Limite dos planos gratuitos:** o contexto é reduzido por prioridade quando o provedor aceita pouco texto (Groq); erro 429/402 cai no modo de regras com aviso; resposta vazia e modelos sem `reasoning_effort` são tratados.
- **Modo de regras** responde também lucro/ROI, CAC, previsão de 30 dias, alertas abertos e metas.
- **Diagnóstico:** `flask --app app agent-check` testa a chave sem enviar dados de clientes.
- **Correção:** a lista de alertas abertos ordenava por prioridade só dentro da página; agora ordena no banco.
- **Testes:** `tests/test_agent_free_llm.py` (21 testes), com servidor HTTP local que imita a API de chat e a biblioteca `openai` real. A conexão com os provedores reais não foi testada: com a sua chave, rode `agent-check`.
