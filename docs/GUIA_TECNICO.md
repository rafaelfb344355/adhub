# Guia técnico do AdHub

Referência de instalação, regras e arquitetura. Para uma visão rápida do projeto, comece pelo [`README`](../README.md).

## Publicação gratuita

- Página de apresentação: https://rafaelfb344355.github.io/adhub/
- App de demonstração: https://adhub-ormg.onrender.com (plano grátis: o primeiro acesso depois de 15 min parado demora mais, porque o Render religa o app)

| O quê | Onde | Como ativar (uma vez) |
| --- | --- | --- |
| Página de apresentação (`site/`) | GitHub Pages | Repositório público → Settings → Pages → Source: **GitHub Actions**. O workflow `.github/workflows/pages.yml` publica a cada mudança em `site/` |
| App de demonstração | Render, plano Free | render.com → New → **Blueprint** → escolher este repositório. O `render.yaml` cria o serviço; o painel pede a senha da conta de demonstração (`DEMO_PASSWORD`, mínimo de 10 caracteres; para trocar depois: Environment → editar → **Save, rebuild, and deploy**, porque a conta é criada no build) |
| Acesso periódico | GitHub Actions | `.github/workflows/keep-alive.yml` pede um acesso a cada 10 min, mas o GitHub atrasa as execuções em horas; ajuda pouco e não mantém o app acordado. Desative em Actions se não quiser |
| Testes automáticos | GitHub Actions | Já ativo: `.github/workflows/tests.yml` roda o pytest a cada push |

Limites do plano Free do Render ([documentação](https://render.com/docs/free)): o app dorme após 15 minutos sem acesso
e precisa ser religado; o disco é temporário, então o banco SQLite some a cada reinício. Por isso o build
(`scripts/render_build.sh`) cria a conta `demo@adhub.app` com a base, os alertas e os modelos já calculados, e a
subida (`scripts/render_start.sh`) só copia esse banco. Antes o cálculo rodava em toda subida: 272 s até o app
responder numa simulação com 0,1 CPU, contra 19 s agora (sem contar o tempo do Render para religar a máquina). Não use essa
hospedagem com dados reais. Depois do primeiro deploy, coloque o endereço do app em `site/config.js`.

## Executar localmente

```bash
python -m venv .venv && source .venv/bin/activate    # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt                    # requirements.txt sozinho = produção
cp .env.example .env                                  # ajuste SECRET_KEY e DATABASE_URL
docker compose up -d                                  # PostgreSQL local (opcional)
flask --app app create-user --email voce@exemplo.com --name "Seu Nome" --company "Minha Agência"
flask --app app run
# formato de produção (frontend + backend separados): python scripts/dev.py  →  http://127.0.0.1:8000
```

Testado com Python 3.13 (as versões estão fixas em `requirements.txt`; use Python 3.11 ou mais novo).
Acesse http://127.0.0.1:5000. Sem `DATABASE_URL`, o modo desenvolvimento usa SQLite (`adhub_dev.db`).
Também dá para criar conta pela tela **Criar conta** (`/cadastro`), aberta por padrão só em desenvolvimento.

**Vindo de uma versão anterior (fases 1 a 5)?** O banco mudou de organizações para workspaces. Apague o
`adhub_dev.db` (ou rode `flask reset-db --yes`), crie o usuário de novo e reimporte os dados. A tela avisa
se encontrar um banco antigo.
O `.env` é lido pelo shell: `export $(grep -v '^#' .env | xargs)`.

## Testes

```bash
python -m pytest -q
```

Para rodar a suíte contra PostgreSQL e os testes de Row-Level Security (`tests/test_rls_postgres.py`):
`ADHUB_TEST_DATABASE_URL=postgresql+psycopg2://adhub_app:adhub_app@localhost:5432/adhub_test python -m pytest -q`
(banco vazio, de propriedade do papel `adhub_app`; os testes apagam e recriam as tabelas).

Inclui um teste de fumaça no navegador (`tests/test_e2e_browser.py`) que abre cada tela e falha em
qualquer erro de JavaScript. Ele é pulado se o Playwright não estiver instalado. Para ativar:
`pip install playwright && playwright install chromium` (ou aponte `ADHUB_E2E_CHROME` para um Chrome existente).

## Variáveis de ambiente

| Variável | Uso |
|---|---|
| `APP_ENV` | `development` (padrão), `testing`, `production` |
| `SECRET_KEY` | Assina a sessão. Obrigatória em produção |
| `DATABASE_URL` | `postgresql+psycopg2://usuario:senha@host:5432/banco` |
| `AZURE_STORAGE_ACCOUNT_URL` | Se definida, os arquivos originais vão para o Azure Blob Storage (Managed Identity); senão, para `./uploads` |
| `AZURE_STORAGE_CONTAINER` | Contêiner do Blob (padrão `imports`) |
| `ALLOW_SIGNUP` | Libera a tela de cadastro. Padrão `true` em desenvolvimento e `false` em produção |
| `GUEST_LOGIN` | `true` mostra "Entrar como visitante" no login, que abre a conta `DEMO_EMAIL` sem senha e só para consulta. Padrão `false`; use apenas com dados fictícios |
| `KEY_VAULT_URL` | Se definida, segredos ausentes no ambiente são lidos do Azure Key Vault (Managed Identity). No Key Vault, `SECRET_KEY` vira `SECRET-KEY` |

## Segurança implementada

- Senhas com hash scrypt; tempo de resposta igualado também para e-mail inexistente.
- Mensagem de erro única no login; limite de 10 tentativas por minuto por IP.
- Cookie de sessão `HttpOnly`, `SameSite=Lax` (e `Secure` em produção); sessão renovada no login; expira em 8 h.
- CSRF em formulários e requisições mutáveis; parâmetro `next` validado contra open redirect.
- Cabeçalhos CSP, X-Frame-Options, nosniff e Referrer-Policy; `Cache-Control: no-store` nas páginas.
- Papéis `admin`, `analyst` e `viewer` com `role_required`; usuário desativado perde a sessão na hora.
- Trilha de auditoria (`audit_log`) de login, falha de login e logout.

## Importação de dados

Formatos: CSV, TSV, TXT, XLSX e JSON (lista, `{"data": [...]}` ou JSON Lines), até 25 MB e 500 mil linhas.

| Etapa | Comportamento |
|---|---|
| Colunas | Reconhece nomes em PT e EN (`Investimento`, `Gasto`, `Amount spent (BRL)`, `ad_spend`…); o nome principal vence o sinônimo; associação aproximada é avisada no relatório. O cabeçalho é procurado nas primeiras 25 linhas; linhas de total e rodapé ficam de fora. Se a receita não for reconhecida, o aviso aparece em destaque |
| Plataforma ausente | Sem a coluna, a API responde 422 `file_platform_required` e a tela pergunta de qual plataforma é o arquivo (campo `platform` do envio) |
| Separador | Detecta vírgula, ponto e vírgula, tabulação e barra vertical; codificação UTF-8, UTF-16 ou Windows-1252 |
| Números | Decide o separador decimal pelo arquivo inteiro: `1.234,56` e `1,234.56`; aceita `R$`, `US$`, `%` e negativos entre parênteses |
| Datas | ISO, dia/mês/ano ou mês/dia/ano (detectado; ambiguidade é avisada) |
| Plataformas | Facebook, Instagram, FB, IG, Meta → Meta Ads; Google, AdWords → Google Ads; YouTube → YouTube Ads; TikTok → TikTok Ads. Para as desconhecidas, a tela pergunta o que fazer (ver *Plataformas*) |
| Validação | Descarta data inválida, plataforma desconhecida, investimento ausente, valores negativos, cliques > impressões, texto em campo numérico e linhas duplicadas, informando a linha do arquivo |
| Ausente vs. zero | Campo vazio fica sem valor (nunca zero); razões com denominador zero ou ausente ficam "—" |
| Derivadas | CTR (%), CPC, CPA e ROAS do arquivo são ignorados e recalculados |
| Moeda | Coluna `moeda/currency`, ou escolha no envio; sem informação, a moeda principal do workspace (BRL por padrão), sinalizada como provisória. Um arquivo pode misturar moedas: cada linha guarda a sua e entra nos totais pela cotação do workspace (ver *Moedas*) |
| Reenvio | O mesmo arquivo (hash SHA-256) não é importado duas vezes na mesma organização; a tela oferece substituir |
| Período repetido | Se a mesma campanha já tem dados nas mesmas datas, a API responde 409 `period_overlap` e a tela mostra quanto dobraria, com as opções de substituir só o trecho, somar mesmo assim ou cancelar |

Papéis: `admin` e `analyst` importam e excluem; `viewer` só consulta.

## Detalhamento e comparativo

**Filtros globais** (período, plataforma, tipo, país, setor) valem em todas as telas, ficam na URL
(dá para compartilhar o link) e acompanham a navegação entre páginas.

**Detalhamento:** agrupa por uma ou duas dimensões (plataforma, tipo de campanha, país, setor, campanha).
Mostra ROAS por segmento com a linha do ROAS do recorte, ROAS mensal dos 5 maiores segmentos,
as 5 campanhas de maior e menor ROAS, e uma tabela ordenável com busca e exportação CSV
(padrão Excel em português; células que começam com `=`, `+`, `-` ou `@` são neutralizadas).

- *Campanha:* se o arquivo tem nome de campanha, ele identifica a campanha (com a plataforma).
  Se não tem, como no dataset de exemplo, a campanha é a combinação plataforma / tipo / país / setor.
  A regra aparece na tela.
- *Ranking:* só entra campanha com investimento a partir da mediana do recorte, para que uma
  campanha com gasto irrisório e uma venda não apareça como "a melhor".

**Comparativo:** A vs. B em qualquer dimensão, com os 9 indicadores, diferença percentual (A em
relação a B), pontos fortes de cada um e ROAS mensal.

- Só ROAS, CPA, CTR e CPC têm "melhor". Investimento, receita, conversões, impressões e cliques
  são volume: crescem com o gasto, então não indicam desempenho.
- O filtro da própria dimensão comparada é ignorado (avisado na tela); para campanhas vale só o período.
- Comparações entre plataformas exibem a ressalva de atribuição: cada plataforma conta conversões
  pelo próprio modelo, e a mesma venda pode aparecer em mais de uma.

## Machine Learning

Os modelos rodam sobre o mesmo recorte filtrado do dashboard. O resultado fica salvo em
`model_results`, indexado pelos filtros e por uma impressão digital dos dados: a mesma consulta
não retreina, e uma nova importação invalida os resultados antigos.

| Modelo | Como funciona | O que mostra |
|---|---|---|
| Previsão (`forecasting.py`) | statsmodels ETS: compara só nível e tendência amortecida (sazonalidade anual a partir de 24 meses) e escolhe pelo AICc. Backtest nos últimos 3 meses contra repetir a média | Receita, investimento e ROAS dos próximos 3 meses com faixa de 80% e 95%; explicação em texto |
| Agrupamento (`clustering.py`) | K-Means sobre investimento (log), ROAS, CPA (log), CTR e conversão, padronizados; k de 2 a 5 pelo silhouette | Grupos nomeados pelo comportamento, dispersão investimento × ROAS. Campanhas, país × setor ou plataforma × tipo |
| Classificação (`classification.py`) | **Regras** com limites relativos à conta decidem Escalar / Manter / Otimizar / Pausar, com os fatores de cada decisão. Um **Random Forest treinado com os rótulos das regras** mede a consistência (validação cruzada) e a importância das métricas, e aponta casos de borda | Classe e "por quê" de cada campanha; acurácia, F1 e divergências do modelo |
| Anomalias (`anomaly_detection.py`) | Esperado = mediana dos 8 períodos anteriores; desvio robusto (MAD), alerta com \|z\| ≥ 3,5. Isolation Forest como segunda opinião. Granularidade diária ou semanal conforme o volume de dados | Indicador, período, variação, impacto estimado e ação sugerida |
| Desgaste (`trend_detection.py`) | Mann-Kendall em janelas de 10 semanas sobre CTR, conversão e CPC, descontada a mediana das outras campanhas; correção para múltiplos testes; piora mínima de 30% | Campanha, métrica, início estimado e causa provável, nos alertas e nas recomendações |
| Plano de verba (`budget_optimizer.py`) | Regressão de Poisson com efeito de campanha e dia, encolhimento bayesiano da elasticidade e otimização do retorno marginal com verba total constante, até ±20% por campanha | Verba sugerida por campanha e ganho com faixa de 80% |
| Confiança da classe (`classification.py`) | 400 simulações com semanas sorteadas | Em quantas a campanha fica na mesma classe; abaixo de 70% é "caso de borda" |

Método, medições e limites dos três últimos: [`MODELOS.md`](MODELOS.md).

Limites honestos que aparecem na tela:
- Sem base rotulada por especialistas, o Random Forest aproxima as regras; a concordância alta mede consistência, não acerto independente.
- Com 12 meses não há como estimar sazonalidade anual.
- "Pausar" usa limites relativos; ROAS acima de 1x pode dar lucro conforme a margem.
- Campanhas com pouca evidência ficam sem classe, com o motivo e os números que faltaram, em vez de receber rótulo.

**Recomendações (cartão "O que fazer agora"):** `recommendation_service.py` monta cada recomendação a partir dos
modelos (problema, motivo com números, ação, indicador e impacto estimado com a premissa declarada)
e ordena pelo impacto. É determinístico; com um provedor de IA configurado, o texto é redigido em linguagem natural a partir
desses mesmos números.

## Workspaces e multi-tenancy

O tenant é o **workspace**. Todo dado de negócio (bases importadas, campanhas, métricas, resultados de
modelos, recomendações e conversas com o agente) pertence a exatamente um workspace.

- **Pessoal:** criado junto com o usuário; privado; não aceita membros nem pode ser excluído.
- **Compartilhado:** criado por qualquer usuário, que vira proprietário e convida pessoas por e-mail.
  Bases importadas por qualquer membro ficam visíveis para todos os membros daquele workspace, e só dele.
- **Troca de workspace:** seletor no topo da sidebar; o atual aparece também no breadcrumb.
- **Convites:** aparecem em *Workspaces* para quem entrar (ou criar conta) com o e-mail convidado. Com SMTP configurado, o convite também vai por e-mail.

| Ação | Proprietário | Administrador | Membro |
|---|:-:|:-:|:-:|
| Ver bases, dashboards, ML e usar o agente | ✓ | ✓ | ✓ |
| Importar dados | ✓ | ✓ | ✓ |
| Excluir ou substituir base | qualquer | qualquer | só as que importou |
| Editar nome e descrição | ✓ | ✓ | |
| Convidar e cancelar convites | ✓ | ✓ | |
| Promover membro a administrador | ✓ | ✓ | |
| Rebaixar ou remover administrador | ✓ | | |
| Remover membro | ✓ | ✓ | |
| Excluir o workspace | ✓ | | |
| Sair do workspace | | ✓ | ✓ |

As conversas com o agente são pessoais mesmo em workspaces compartilhados.

**Tabelas:** `users`, `workspaces`, `workspace_members`, `workspace_invitations`, `datasets`,
`campaigns`, `campaign_metrics`, `model_results`, `chat_sessions`, `chat_messages`, `audit_log`.

### Camadas de isolamento

1. **Workspace atual decidido no servidor.** Fica na sessão; a participação é conferida no banco a cada
   requisição (`security/workspaces.py`). Quem é removido perde o acesso na requisição seguinte.
2. **O frontend não escolhe o tenant.** Ele só envia `X-Workspace-Id` com o workspace que a tela mostra;
   se divergir da sessão (troca em outra aba), a API responde 409, a tela recarrega e avisa que o envio não foi salvo.
3. **Toda rota de dados exige workspace.** Um teste percorre todas as rotas e falha se alguma não exigir.
4. **Toda consulta filtra por `workspace_id`**, em cada tabela do join (`database/repositories.py`).
5. **Row-Level Security no PostgreSQL** (`database/rls.py`): mesmo uma consulta sem filtro só enxerga
   linhas dos workspaces de que o usuário é membro; escrita em workspace alheio é recusada pelo banco.
6. **Modelos e agente** recebem só o recorte do workspace atual; o cache de modelos usa uma impressão
   digital do workspace, e o contexto do LLM é montado a partir desse recorte.

**RLS exige que o app conecte com um papel sem superusuário e sem BYPASSRLS** (superusuários ignoram
RLS). O `docker-compose.yml` cria o papel `adhub_app` com o script `database/init/01_app_role.sql`.
No Azure Database for PostgreSQL, crie um papel equivalente para o app; não use o administrador do servidor.

## Agente AdHub AI

Botão flutuante em todas as telas; abre um painel de conversa com sugestões, histórico de conversas,
os filtros ativos ("Considerando: …") e respostas em blocos. O cartão "O que fazer agora" tem "Perguntar ao AdHub AI".

**Como responde:** o agente recebe um contexto com os **mesmos números** do dashboard e dos modelos
(KPIs, séries mensais, segmentos, previsão, classificação, agrupamentos, anomalias, recomendações),
sempre com os filtros da tela e só da organização do usuário. O LLM não acessa o banco.
Para perguntas de causa ("por que o ROAS caiu em dezembro?") o contexto traz uma decomposição da
variação do ROAS mês a mês em **efeito taxa** (o segmento rendeu menos) e **efeito mix** (a verba mudou
de lugar), que soma exatamente a variação total.

**Modos:**

| Modo | Quando | Como |
|---|---|---|
| IA generativa | `LLM_PROVIDER` e `LLM_API_KEY` (ou `AZURE_OPENAI_*`) configurados no `.env` | O provedor escolhido recebe o contexto acima; temperatura 0,2 |
| Regras | sem provedor configurado, ou se a IA falhar | Reconhece as perguntas mais comuns e responde só com números do contexto |

**Verificação de números:** todo número citado pela IA precisa ser um arredondamento de um número do
mesmo tipo (ROAS, %, dinheiro) presente no contexto. Se não for, o agente pede uma nova redação; se
persistir, a resposta sai com o aviso "Revise os números". Medido no dataset de exemplo: números
monetários exatos inventados são sempre pegos; ROAS com duas casas, ~91%; ROAS com uma casa, ~60%
(há muitos valores parecidos), por isso o prompt exige duas casas. Confirma que o número existe nos
dados, não que foi atribuído ao item certo.

**Segurança:** textos dos arquivos importados (nomes de campanha etc.) são sanitizados e tratados como
dados; conversas são privadas por usuário; limite de 20 perguntas por minuto.

### Ligar a IA generativa de graça

O agente funciona sem nenhuma chave (modo de regras). Para respostas em linguagem natural, use um
provedor com plano gratuito. Todos usam a API compatível com OpenAI; só muda a configuração.

1. Crie uma chave gratuita. Recomendado: **Google Gemini**, em https://aistudio.google.com/apikey
   (conta Google, sem cartão).
2. No `.env`:
   ```
   LLM_PROVIDER=gemini
   LLM_API_KEY=<sua chave>
   ```
   Alternativas: `groq` (https://console.groq.com/keys), `openrouter`, `huggingface`, `ollama` (local, sem chave).
3. Teste: `flask --app app agent-check` → deve mostrar `OK`.
4. Reinicie o `flask run`. O painel do agente passa a mostrar "IA generativa · <provedor>".

Detalhes que importam:
- **Limites do plano grátis.** Quando o limite estoura (erro 429), a pergunta é respondida pelo modo de
  regras, com um aviso, e nada quebra. Cada pergunta usa 1 chamada (2 se a primeira resposta citar um número
  que não está nos dados).
- **Privacidade.** O modelo recebe só o resumo do workspace atual (totais, campanhas, previsões, alertas),
  nunca o banco. No plano gratuito do Gemini, o Google pode usar o que é enviado para melhorar seus produtos,
  inclusive com revisão humana. Não use o plano grátis com dados que você não pode compartilhar.
- **Contexto reduzido.** No Groq, o plano grátis aceita poucos tokens por minuto; o AdHub corta seções menos
  importantes (sempre mantém KPIs, rentabilidade, previsão, alertas e metas) e o modelo é avisado disso.
- O Azure OpenAI continua aceito (variáveis `AZURE_OPENAI_*`), mas não é necessário.

## Interface (identidade Dark Premium)

- Cores centralizadas em variáveis CSS (`static/css/app.css`), fonte Inter e ícones Lucide servidos
  localmente (licenças OFL e ISC em `static/vendor`).
- Cores dos gráficos conforme o documento de identidade (receita verde, investimento roxo, ROAS ciano,
  CPA âmbar, CTR lilás, previsão em roxo translúcido). Plataformas (Google azul, Meta laranja,
  TikTok rosa) e a escala dos grupos foram validadas para daltonismo no fundo escuro.
- Sidebar recolhível, header com breadcrumbs, período e plataforma (demais filtros em "Filtros"),
  notificações com as anomalias negativas, toasts, modal de confirmação e skeletons na primeira carga.
- Configurações: perfil e troca de senha. Administrador do servidor redefine senhas com
  `flask reset-password --email pessoa@empresa.com`.

## Como os KPIs são calculados

Uma única camada (`services/metrics.py`) calcula tudo; dashboard e, depois, o agente de IA leem dela.

- Razões sobre somas: ROAS = Σ receita ÷ Σ investimento (não a média dos ROAS diários).
- Cada razão usa só as linhas que têm numerador e denominador. Um registro sem receita não dilui o ROAS.
- Com período explícito no filtro, cada KPI mostra a variação contra o período anterior de mesma duração, se os dados cobrirem pelo menos 90% dele.
  Se não cobrirem, compara o último mês completo com o mês anterior.
  Sem período, compara o último mês completo com o anterior (o card informa qual comparação usou).

## Limitações conhecidas

- O limitador de tentativas usa memória local; com várias instâncias no App Service, usar Redis.
- Valores monetários são gravados como ponto flutuante (adequado para análise; não para contabilidade).
- O dashboard carrega o recorte filtrado em memória; para milhões de linhas, mover agregações para SQL.
- O caminho com Azure OpenAI real foi testado com um provedor simulado; teste com o seu recurso ao configurá-lo.
- Chart.js 4.4.7 é servido localmente (`static/vendor`, licença MIT incluída); a CSP só permite scripts do próprio domínio.

## Dados de exemplo

- **Demonstração:** `sample_data/demo_loja_brasil_2025.csv` (4.380 linhas, loja fictícia em reais, 2025),
  carregada pelo botão "Carregar dados de demonstração"; as telas mostram o aviso de dados de demonstração.
  Tem sazonalidade do varejo brasileiro e três problemas plantados para medir os modelos
  (`python scripts/avaliar_gabarito.py`). Regerar: `python scripts/gerar_dados_demo.py`.
- **Testes:** `sample_data/global_ads_performance_dataset.csv` (1.800 linhas, 2024), usada pela suíte de testes.

## Produção no Azure (preparação)
- Guia atualizado: `DEPLOY_AZURE.md` (dois App Services, SQLite em `/home/data` ou PostgreSQL, checklist).
- `startup.sh` (backend) e `frontend/startup.sh`: comandos de inicialização (Gunicorn, `wsgi:app`).
- `GET /health` (e `/healthz`): verificação de saúde do app e do banco (usar no Health check do App Service).
- `PROXY_HOPS` (padrão 1 em produção): confia no X-Forwarded-For do balanceador para o IP real do usuário.
- `database/init/azure_app_role.sql`: cria o usuário `adhub_app` sem BYPASSRLS no Azure Database for PostgreSQL.
- `postman/`: coleção com 91 requisições e 140 verificações (autenticação, importação, análises, ML, previsões, rentabilidade, alertas, notificações, tema, agente, workspaces e isolamento). Veja `postman/README.md`.
- O passo a passo completo está em [`DEPLOY_AZURE.md`](../DEPLOY_AZURE.md).

## Contas, plataformas, moedas e metas

### Banco de dados com migrações (Alembic)
- O app aplica as migrações sozinho ao iniciar (`migrations/`). Também dá para rodar `flask migrate`.
- **Uma última vez**, bancos criados por versões anteriores precisam ser recriados: apague `adhub_dev.db` ou rode
  `flask reset-db --yes`. Daqui em diante, mudanças de estrutura chegam como novas migrações, sem apagar dados.
- Nova migração (quem desenvolve): altere `database/models.py` e rode `alembic revision --autogenerate -m "descrição"`.

### Contas
- **Confirmação de e-mail** no cadastro. Sem confirmar, a conta funciona, mas convites de workspace não aparecem
  nem podem ser aceitos (fecha a brecha de alguém se cadastrar com o e-mail de outra pessoa).
  Usuários criados por `flask create-user` já nascem confirmados.
- **Esqueci minha senha**: link por e-mail, válido por 1 hora e de uso único. A resposta é a mesma exista ou não a conta.
- Trocar ou redefinir a senha **encerra as outras sessões** abertas.
- **Excluir a própria conta** (Configurações), com senha e a palavra EXCLUIR. Bloqueada enquanto a pessoa for dona
  de workspace compartilhado com outros membros.
- **Transferir a propriedade** de um workspace (ícone de coroa na lista de membros).
- **Convites por e-mail**, com link para entrar ou criar conta.

### E-mails no desenvolvimento
Sem `SMTP_HOST` no `.env`, os e-mails não são enviados: aparecem **no terminal** onde o `flask run` está rodando,
com o link de confirmação ou de redefinição. Para enviar de verdade, configure `SMTP_*` e `MAIL_FROM` (ver `.env.example`).

### Plataformas
- 14 plataformas nativas: Google, Meta, TikTok, LinkedIn, Microsoft Advertising, Amazon, Mercado Ads, YouTube,
  Shopee, Magalu, Pinterest, Kwai, iFood e Spotify (`services/platforms.py`). YouTube agora é separado do Google.
- Planilha com plataforma desconhecida: nada é gravado e o AdHub pergunta o que fazer (nova plataforma, apelido de
  uma existente ou ignorar). A escolha fica salva no workspace. Gestão em Workspaces → Plataformas de anúncio.
- Gráficos e cards mostram as 5 maiores em investimento e agrupam o resto em "Outras". Cada plataforma tem cor fixa.
- **ACoS** (investimento ÷ receita) para marketplaces; métricas que a plataforma não informa aparecem como "n/d".

### Moedas
Moeda principal por workspace e cotações cadastradas pela equipe (Workspaces → Moeda e cotações). Investimento, receita e custos
em outras moedas são convertidos pela cotação vigente em cada data; sem cotação, ficam fora dos totais, com aviso.
O AdHub não busca câmbio na internet.

### Metas, relatório e avisos
- **Metas** (menu Metas): ROAS mínimo, CPA máximo, ACoS máximo e orçamento mensal, gerais ou por plataforma,
  avaliadas no último mês completo dos dados. Metas fora da faixa aparecem no sino.
- **Relatório** (menu Relatório): resumo do recorte em layout de papel; "Imprimir / salvar em PDF" usa o navegador.
- Aviso de que conversões somadas de várias plataformas podem contar a mesma venda mais de uma vez.
