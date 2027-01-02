# Privacidade e LGPD no AdHub

## Dados pessoais que o sistema guarda

| Dado | Onde | Para quê | Base legal provável (Lei 13.709/2018) |
| --- | --- | --- | --- |
| Nome, e-mail, empresa | `users` | Login e identificação nos workspaces | Execução de contrato |
| Hash da senha (scrypt) | `users` | Autenticação; a senha em si nunca é gravada | Execução de contrato |
| IP e ação (login, falha, logout, importação, convite); na falha de login e no convite, também o e-mail | `audit_log` | Segurança e trilha de auditoria | Legítimo interesse |
| E-mail de convidados | `workspace_invitations` | Convite para workspace | Legítimo interesse |
| Perguntas ao agente e respostas | `chat_messages` | Histórico de conversa, privado por usuário | Execução de contrato |
| Registro de e-mails enviados (destinatário, assunto e resultado) | `email_logs` | Comprovar envio e diagnosticar falhas | Legítimo interesse |

As planilhas de campanhas trazem dados agregados de anúncios (gasto, cliques, vendas), não dados de
consumidores. Se uma planilha trouxer nome ou e-mail de cliente final, essa coluna é ignorada na importação,
mas o arquivo original fica guardado: oriente o usuário a não enviar dados pessoais de clientes.

## O que vai para o modelo de linguagem (LLM)

O agente envia ao provedor só um **resumo calculado do workspace atual** (totais, campanhas, previsões,
alertas, metas), nunca o banco nem os arquivos. Mesmo assim, nomes de campanha e de produto podem
revelar estratégia comercial do cliente.

- **Plano gratuito do Gemini:** o Google pode usar o conteúdo enviado para melhorar seus produtos, com
  revisão humana. Use só com a base de demonstração.
- **Com dados reais de clientes:** use o modo de regras (sem LLM), o Ollama local, ou um provedor pago com
  contrato que proíba uso dos dados para treino.

## Direitos do titular já atendidos

- Acesso e correção: tela Configurações (perfil).
- Eliminação: "Excluir minha conta", que apaga o usuário, o workspace pessoal, os convites para o e-mail da
  pessoa e o registro de e-mails enviados a ela. A trilha de auditoria fica (data, ação e IP), sem o e-mail e
  sem vínculo com a pessoa.
- Segurança: hash de senha, HTTPS e cookies seguros em produção, isolamento por workspace, logs sem tokens.

## Pendências para uso real

- Política de privacidade e termos de uso visíveis no cadastro.
- Prazo de retenção para `audit_log` e `email_logs` (sugestão: 12 meses) e rotina que apague os antigos.
- Exportação dos dados do titular (portabilidade).
