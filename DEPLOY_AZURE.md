# AdHub: preparação para o Azure App Service

Este guia descreve **como publicar** o AdHub. Até esta versão, nada aqui foi executado:
nenhum recurso foi criado, nenhuma assinatura foi acessada e nenhum deploy foi feito.

## 1. Arquitetura

```
Navegador ──https──▶ App Service FRONTEND (frontend/)  ──https + X-Frontend-Key──▶ App Service BACKEND (raiz)
                     • serve /static (CSS, JS, ícones)                            • Flask: páginas e /api
                     • repassa páginas e /api                                     • banco (SQLite em /home ou PostgreSQL)
                     • BACKEND_URL definido só aqui                               • e-mail, modelos, alertas
```

**Por que o frontend repassa as chamadas em vez de o navegador chamar a API diretamente**

- O navegador fala com um único domínio. Cookies de sessão, proteção CSRF e a política de conteúdo (CSP) continuam valendo sem afrouxar nada.
- O backend só aceita requisições com o segredo compartilhado (`FRONTEND_SHARED_SECRET`). Quem tentar acessá-lo diretamente recebe 403, exceto em `/health`.
- O endereço da API fica em **um lugar**: a variável `BACKEND_URL` do frontend.
- Para chamar a API de outro domínio no futuro, há `API_BASE_URL` e `CORS_ORIGINS` no backend (veja a seção 7).

**Desenvolvimento e produção por configuração**

| | Desenvolvimento | Produção |
|---|---|---|
| Comando | `flask --app app run` (um serviço) ou `python scripts/dev.py` (dois serviços) | `sh startup.sh` em cada App Service |
| `APP_ENV` | `development` | `production` |
| Banco | `adhub_dev.db` (SQLite) | `DATABASE_URL` |
| E-mail | modo console (terminal) | ACS ou SMTP |
| Cookies | sem `Secure` | `Secure`, HSTS, HTTPS |

## 2. Arquivos de deploy

| Arquivo | Serviço | Para quê |
|---|---|---|
| `wsgi.py` | backend | entrada do Gunicorn (`wsgi:app`) |
| `startup.sh` | backend | comando de inicialização (Gunicorn, 1 worker + threads, timeout 600 s) |
| `requirements.txt` | backend | dependências |
| `.env.example` | backend | todas as variáveis, sem valores reais |
| `frontend/app.py`, `frontend/wsgi.py` | frontend | proxy e arquivos estáticos |
| `frontend/startup.sh` | frontend | comando de inicialização |
| `frontend/requirements.txt` | frontend | Flask, requests, gunicorn |
| `frontend/.env.example` | frontend | variáveis do frontend |
| `scripts/build_frontend.py` | frontend | copia `static/` para `frontend/static/` antes de publicar |
| `/health` | backend | sonda de saúde (verifica o banco) |
| `/frontend-health` | frontend | saúde do frontend e do caminho até o backend |

## 3. Banco de dados: o mesmo de hoje

O projeto continua usando o banco que já usa. Nada foi migrado nem substituído.

### Opção simples (adotada no projeto): SQLite no armazenamento persistente do App Service

```
DATABASE_URL=sqlite:////home/data/adhub.db
UPLOAD_FOLDER=/home/data/uploads
SCHEDULER_LOCK_DIR=/home/data
```

- A pasta `/home` do App Service é persistente. A pasta do código não é: com o build automático, o código roda a partir de `/tmp/<id>`. Por isso, banco e arquivos ficam em `/home/data`.
- A pasta é criada automaticamente na primeira subida, e as migrações rodam sozinhas (`AUTO_MIGRATE=true`).

**Limites desta opção** (aceitáveis para uso individual ou equipe pequena):

1. **Apenas 1 instância.** Não ative a escala horizontal: o SQLite não aceita bem gravações de várias máquinas sobre o armazenamento compartilhado.
2. **Sem RLS.** O isolamento por linha (RLS) existe só no PostgreSQL. No SQLite, o isolamento entre workspaces depende das verificações do backend. Elas existem em todas as rotas e são testadas (`test_every_data_route_is_workspace_scoped` e a suíte de workspaces).
3. **Backup manual.** Ative o *Backup* do App Service (planos Standard ou superiores) ou copie `/home/data/adhub.db` periodicamente pelo Kudu (SSH).
4. **Desempenho.** O armazenamento de `/home` é de rede: funciona, mas é mais lento que um disco local. Para volume alto, use PostgreSQL.

### Opção robusta (futura): PostgreSQL

Defina `DATABASE_URL=postgresql+psycopg2://adhub_app:<senha>@<host>:5432/adhub`. O usuário do banco precisa ser **sem superusuário**, para que o RLS valha; o script está em `database/init/`. Nada mais muda no código.

## 4. Passo a passo da publicação

> Os comandos usam a Azure CLI (`az login` antes). Tudo também pode ser feito pelo Portal.
> Criar App Services **gera cobrança**, conforme o plano escolhido.

### 4.1 Criar os recursos

```bash
RG=rg-adhub
PLAN=plan-adhub
BACK=adhub-api-<sufixo>     # nomes precisam ser únicos no Azure
FRONT=adhub-web-<sufixo>
az group create -n $RG -l brazilsouth
az appservice plan create -g $RG -n $PLAN --is-linux --sku B1
az webapp create -g $RG -p $PLAN -n $BACK  --runtime "PYTHON|3.12"
az webapp create -g $RG -p $PLAN -n $FRONT --runtime "PYTHON|3.12"
```

Os dois apps podem ficar no mesmo plano: paga-se um plano só.

### 4.2 Configurar o backend

```bash
SECRET=$(python -c "import secrets; print(secrets.token_urlsafe(48))")   # guarde: vai nos dois apps
az webapp config appsettings set -g $RG -n $BACK --settings \
  APP_ENV=production SCM_DO_BUILD_DURING_DEPLOYMENT=true \
  SECRET_KEY="$(python -c 'import secrets; print(secrets.token_hex(32))')" \
  DATABASE_URL=sqlite:////home/data/adhub.db UPLOAD_FOLDER=/home/data/uploads \
  SCHEDULER_LOCK_DIR=/home/data INTERNAL_SCHEDULER=true \
  FRONTEND_SHARED_SECRET="$SECRET" APP_BASE_URL=https://$FRONT.azurewebsites.net \
  WEBSITES_ENABLE_APP_SERVICE_STORAGE=true
az webapp config set -g $RG -n $BACK --startup-file "sh startup.sh"
az webapp config set -g $RG -n $BACK --generic-configurations '{"healthCheckPath": "/health"}'
```

Depois disso, faça o seguinte:

- Em produção, o cadastro público fica **fechado** por padrão (`ALLOW_SIGNUP=false`). Crie o primeiro usuário pelo SSH do backend:

  ```bash
  flask --app app create-user
  ```

- Para o e-mail funcionar, configure o ACS ou o SMTP (seção 6).

### 4.3 Configurar o frontend

```bash
az webapp config appsettings set -g $RG -n $FRONT --settings \
  APP_ENV=production SCM_DO_BUILD_DURING_DEPLOYMENT=true \
  BACKEND_URL=https://$BACK.azurewebsites.net FRONTEND_SHARED_SECRET="$SECRET"
az webapp config set -g $RG -n $FRONT --startup-file "sh startup.sh"
az webapp config set -g $RG -n $FRONT --generic-configurations '{"healthCheckPath": "/frontend-health"}'
```

### 4.4 Publicar

```bash
# backend (raiz do projeto, sem a pasta frontend)
zip -r ../backend.zip . -x "frontend/*" ".env" "*.db" "uploads/*" "tests/*" "__pycache__/*" ".git/*"
az webapp deploy -g $RG -n $BACK --src-path ../backend.zip --type zip

# frontend
python scripts/build_frontend.py
cd frontend && zip -r ../../frontend.zip . -x ".env" "__pycache__/*" && cd ..
az webapp deploy -g $RG -n $FRONT --src-path ../frontend.zip --type zip
```

### 4.5 Conferir

1. `https://<FRONT>.azurewebsites.net/frontend-health` deve responder `{"status":"ok","backend":"ok"}`.
2. `https://<BACK>.azurewebsites.net/login` deve responder **403**: o acesso direto está bloqueado.
3. Entre pelo frontend, importe uma base e abra Previsões, Alertas e Configurações. Em Configurações, use **Enviar e-mail de teste**.
4. Para ver os logs (JSON, com `request_id`):

   ```bash
   az webapp log tail -g $RG -n $BACK
   ```

## 5. Rotinas periódicas (alertas e resumos)

- **Opção simples:** `INTERNAL_SCHEDULER=true`. Uma thread no backend roda as rotinas a cada `SCHEDULER_INTERVAL_MIN` minutos (padrão 60). Uma trava em `/home/data` impede execução dupla entre workers. Vale para 1 instância.
- **Com várias instâncias:** desligue a opção acima e agende os comandos `flask alerts-run` e `flask notifications-send` em um agendador externo (por exemplo, um WebJob agendado ou um Container Apps Job).
- **Independente da rotina,** os alertas também são reavaliados quando alguém abre o sistema (no máximo a cada 15 minutos por workspace).
- **Plano do App Service:** em planos que dormem sem acesso, ative **Always On** (planos Basic ou superiores) para a thread continuar rodando.

## 6. E-mail

| Provedor | Variáveis | Situação no código |
|---|---|---|
| Azure Communication Services | `ACS_CONNECTION_STRING` (ou `ACS_ENDPOINT` com identidade gerenciada) e `MAIL_FROM` com o domínio verificado no ACS | implementado; testado com simulação do SDK (sem credencial real) |
| SMTP (qualquer provedor) | `SMTP_HOST`, `SMTP_PORT`, `SMTP_USERNAME`, `SMTP_PASSWORD`, `MAIL_FROM` | implementado; testado com servidor SMTP real local |
| Nenhum | — | modo console: **nada é enviado**, e a tela de Configurações avisa |

Cada envio fica registrado na tabela `email_logs` com um destes estados:

- **aceito pelo provedor**;
- **falhou**, com o motivo sem segredos;
- **não enviado**, no modo console.

O sistema nunca mostra "enviado" só porque a tela fez a requisição.

## 7. Variáveis de ambiente

A lista completa, com explicações, está em `.env.example` (backend) e `frontend/.env.example`.

| Onde | Obrigatórias em produção | Opcionais |
|---|---|---|
| backend | `APP_ENV`, `SECRET_KEY`, `DATABASE_URL`, `FRONTEND_SHARED_SECRET`, `APP_BASE_URL` | e-mail, `INTERNAL_SCHEDULER`, `UPLOAD_FOLDER`, `KEY_VAULT_URL`, IA gratuita (`LLM_PROVIDER`, `LLM_API_KEY`), `CORS_ORIGINS`, `API_BASE_URL`, `LOG_*` |
| frontend | `APP_ENV`, `BACKEND_URL` (https), `FRONTEND_SHARED_SECRET` | `BACKEND_TIMEOUT`, `MAX_BODY_MB`, `PROXY_HOPS` |

Sobre os segredos:

- Segredos (`SECRET_KEY`, `FRONTEND_SHARED_SECRET`, `SMTP_PASSWORD`, `ACS_CONNECTION_STRING`, `DATABASE_URL` com senha) podem ficar no Key Vault, com `KEY_VAULT_URL` e identidade gerenciada. No vault, o nome usa hífen: `SECRET-KEY`.
- Nenhum segredo é enviado ao navegador.

**API em outro domínio (opcional).** Para o navegador chamar a API em outro domínio, sem o proxy, defina no backend:

- `API_BASE_URL=https://<backend>`;
- `CORS_ORIGINS=https://<frontend>`;
- `SESSION_COOKIE_SAMESITE=None`.

Leituras funcionam assim. As escritas exigem revisar a checagem de Referer do CSRF, por isso o proxy é o caminho recomendado.

## 8. Checklist antes de publicar

- [ ] `SECRET_KEY` e `FRONTEND_SHARED_SECRET` gerados aleatoriamente (nunca os do exemplo)
- [ ] `APP_BASE_URL` apontando para o **frontend**
- [ ] Banco e uploads em `/home/data` (SQLite) ou `DATABASE_URL` do PostgreSQL
- [ ] Health check configurado nos dois apps
- [ ] Provedor de e-mail configurado e testado pela tela de Configurações
- [ ] 1 instância (se SQLite) e Always On (se usar o agendador interno)
- [ ] Backup do banco definido
- [ ] Primeiro usuário criado (`flask --app app create-user`)
