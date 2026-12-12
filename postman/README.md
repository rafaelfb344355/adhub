# Testes da API com o Postman

Arquivos:
- `AdHub.postman_collection.json` — 91 requisições e 140 verificações, em 9 pastas (00 a 07, mais 04b: previsões, rentabilidade, alertas, notificações e tema).
- `AdHub-local.postman_environment.json` — para http://127.0.0.1:5000.
- `AdHub-producao.postman_environment.json` — para o endereço do Azure (troque `baseUrl`).
- `arquivo_invalido.csv` — usado no teste de importação que deve falhar.

## Como usar
1. No Postman: Import → selecione a coleção e os dois ambientes.
2. Settings → General → Working directory: aponte para a pasta do projeto (`adhub`).
   O teste de upload usa o caminho `postman/arquivo_invalido.csv`.
3. Crie dois usuários no AdHub (A e B) com e-mail **confirmado** e preencha no ambiente: `emailA`, `passwordA`, `emailB`, `passwordB`.
   Pelo terminal (`flask create-user`) eles já nascem confirmados; pelo cadastro, abra o link de confirmação (no desenvolvimento ele aparece no terminal).
4. Escolha o ambiente no canto superior direito e rode a coleção inteira, em ordem (Run collection).
   As pastas dependem umas das outras: a 06 usa o convite criado na 05, por exemplo.

## Observações
- O login aceita 10 tentativas por minuto por IP. A coleção faz 4; espere 1 minuto entre execuções seguidas.
- A coleção apaga o que cria (pasta 07). Se uma execução parar no meio, o workspace "Equipe Postman ..." pode sobrar: exclua pela tela de Workspaces.
- Em produção use usuários de teste, nunca contas reais de clientes.
- Pela linha de comando: `npx newman run postman/AdHub.postman_collection.json -e postman/AdHub-local.postman_environment.json --env-var passwordA=... --env-var passwordB=...`
