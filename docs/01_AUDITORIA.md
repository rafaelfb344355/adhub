# AdHub — Auditoria técnica (Fase 1)

> **Documento histórico de dezembro de 2026.** O estado atual está no [README](../README.md) e em [MODELOS.md](MODELOS.md).

Data: 06/12/2026. Base auditada: versão "adhub-melhorias" (idêntica à última entrega).
Método: leitura de rotas, serviços, modelos, migrações, front-end e testes; conferência dos
cálculos com dados controlados; execução da suíte de testes (248 aprovados, 7 só em PostgreSQL).

## 1. Implementado e funcional (testado)

| Área | O que existe de fato | Evidência |
|---|---|---|
| Autenticação | Login, cadastro, confirmação de e-mail, recuperação de senha com token de uso único, versão de sessão (troca de senha derruba outras sessões), exclusão de conta | `routes/auth.py`, `security/tokens.py`, `tests/test_accounts.py` |
| Workspaces | Pessoal e compartilhado, papéis, convites, transferência, isolamento no backend + RLS no PostgreSQL | `security/workspaces.py`, `database/rls.py`, `tests/test_workspaces.py`, `tests/test_rls_postgres.py` |
| Importação | CSV/TSV/XLSX/JSON, mapeamento de colunas PT/EN, números BR/US, datas, duplicidade por hash, relatório de descarte, plataformas desconhecidas com mapeamento | `services/data_processing.py`, `tests/test_data_processing.py` |
| Métricas | ROAS, CPA, CTR, CPC, ACoS como razão das somas (correto; não é média de razões) | `services/metrics.py` — conferido: 500/400 = ROAS 1,25; CPA 80 |
| Dashboard / detalhamento / comparativo | KPIs, comparação com período anterior, quebra por dimensão, comparação A×B | `services/dashboard_service.py`, `details_service.py`, `comparison_service.py` |
| ML | Previsão mensal ETS com backtest; K-Means com silhouette; classificação por regras + Random Forest com validação cruzada; anomalias (MAD + Isolation Forest) | `machine_learning/*`, `tests/test_ml.py` |
| Agente de IA | Contexto do workspace atual, verificação numérica das respostas, modo de regras sem LLM | `ai/*`, `tests/test_agent.py` |
| Metas, moedas, plataformas, relatório | Metas por plataforma; conversão por cotações do workspace; catálogo de 14 plataformas; relatório imprimível | testes correspondentes |
| Banco | Alembic com migração inicial e RLS | `migrations/`, `tests/test_migrations.py` |

## 2. Parcialmente implementado

| Área | O que falta |
|---|---|
| Previsão | Só mensal e 3 meses à frente; só receita, investimento e ROAS. Sem horizontes de 7/15/30/60/90 dias, sem conversões, CPA, ROI e resultado; só MAPE (sem MAE/RMSE); só um baseline; sem registro histórico dos treinos |
| Alertas | O sino mostra anomalias e metas calculadas na hora. Não há alertas persistidos, histórico, "resolvido", deduplicação, cooldown nem regras configuráveis. Oportunidades só aparecem nas recomendações |
| Detector de anomalias | Gera falsos positivos de CPA/ROAS em séries diárias com poucas conversões (sem volume mínimo): 259 falsos alarmes de CPA na base sintética de 2025 |
| E-mail | Backends console/SMTP, só envio individual. Sem Azure Communication Services, sem registro de envios e erros, sem preferências de notificação nem resumos periódicos |
| Análise financeira | Não há ROI, resultado sobre mídia, ticket médio, CAC, lucro bruto/líquido nem margem; a importação não reconhece colunas de custo, novos clientes nem produto |
| Metas | Sem ROI e CAC |
| Moedas | Arquivo com duas moedas descarta as linhas da segunda |
| Preparação Azure | Um único app (páginas + API juntos); sem CORS; health em `/healthz` (pedido: `/health`) |
| Paginação | Listas usam só `limit` fixo |

## 3. Existente apenas no front-end

Nenhuma tela usa números fixos ou dados simulados: todas chamam APIs reais. Ressalvas:
- "Salvar em PDF" é a impressão do navegador (funciona, mas não há PDF gerado no servidor).
- Tema claro não existe: só há o escuro.

## 4. Precisa ser desenvolvido
1. Motor de previsão diária multi-horizonte com seleção de modelo por backtest, MAE/RMSE/MAPE, intervalos e registro de execuções.
2. Módulo financeiro (ROI, resultado sobre mídia, ticket médio, CAC, lucro e margem quando houver custos) e colunas de custo/novos clientes/produto.
3. Motor de alertas persistido: problemas, riscos futuros e oportunidades, com regras por workspace, deduplicação, cooldown, resolução e histórico.
4. E-mail: Azure Communication Services + SMTP, múltiplos destinatários, registro de envios, envio de teste, preferências e resumos periódicos.
5. Tema claro e alternância salva por usuário.
6. Separação front-end / back-end para dois App Services, CORS, configuração central da URL da API.
7. Logs estruturados, `/health`, paginação.

## 5. Problemas técnicos e arquiteturais
1. Front-end acoplado ao Flask (templates Jinja): impede hospedar front e back separados.
2. Cookies de sessão `SameSite=Lax` e verificação estrita de Referer do CSRF não funcionam entre origens diferentes. Dois domínios `*.azurewebsites.net` são sites diferentes (o domínio está na Public Suffix List), então cookies entre eles seriam de terceiros e bloqueados por Safari e Firefox. Solução adotada: o front repassa `/api` ao back (mesma origem para o navegador); modo direto com CORS fica disponível para domínio próprio.
3. Modelos de ML rodam dentro da requisição; o cache por impressão digital evita retrabalho, mas o primeiro cálculo pode levar segundos.
4. Limite de tentativas em memória: correto com 1 processo; exige Redis para várias instâncias.
5. SQLite no App Service fica em armazenamento de rede (`/home`): funciona para pouco uso, com 1 instância; travas de arquivo limitam a concorrência.
6. Logs em texto livre, sem estrutura nem identificação da requisição.
7. Coleção do Postman desatualizada (não cobre metas, plataformas, moedas, contas).

## 6. Melhorias prioritárias (ordem de execução)
1. Correções estruturais: volume mínimo no detector de anomalias, importação multimoeda, logs estruturados, erros JSON padronizados, paginação.
2. Inteligência analítica: previsão diária multi-horizonte e módulo financeiro.
3. Alertas inteligentes persistidos e configuráveis.
4. E-mail real e notificações automáticas.
5. Tema claro/escuro.
6. Segurança e testes.
7. Separação front/back e preparação para Azure.
8. Documentação.
