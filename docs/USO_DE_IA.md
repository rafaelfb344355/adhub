# Declaração de uso de inteligência artificial

> **Rascunho: falta a confirmação da equipe.** O TCC foi feito em conjunto com outros alunos, então a declaração vale para todos. O que está em "O que o histórico mostra" foi conferido no
> repositório. Os itens marcados com **[Rafael: …]** só ele e a equipe podem responder. Confirme também a regra do Senac
> e do curso para trabalhos feitos com apoio de IA. Apague este aviso depois de revisar.

## O que o histórico mostra

- O projeto foi desenvolvido com apoio do **Claude**, da Anthropic, pelo Claude Code.
- Os seis commits da versão publicada em 12/12/2026 registram o Claude como coautor. O primeiro, com o código da
  versão 4, está em nome de Rafael; os cinco seguintes, sobre a publicação e a demonstração no Render, estão em
  nome do Claude.
- A versão 4 entrou no repositório em um único commit. Por isso o histórico **não permite separar** o que foi escrito
  por cada aluno e o que foi gerado pela IA, nem mostra como foram feitas as versões anteriores.

## Ferramentas usadas

| Ferramenta | Para quê | Em quais partes |
| --- | --- | --- |
| Claude (Claude Code) | Ajustes de publicação, desempenho da demonstração e documentação | `render.yaml`, `scripts/render_*.sh`, `.github/workflows/`, `site/`, `app.py`, `README.md`, `docs/` |
| Claude (Claude Code) | Três modelos (desgaste, plano de verba e confiança da classe), medições em lojas simuladas, revisão e correção do código, testes e botão de visitante (dezembro de 2026 e janeiro de 2027) | `machine_learning/`, `services/`, `ai/`, `scripts/avaliar_modelos.py`, `tests/`, `docs/MODELOS.md` |
| Claude (Claude Code) | **[Rafael: para que a equipe usou na versão 4? Ex.: primeira versão do código, revisão, testes]** | **[Rafael: em quais módulos?]** |
| Provedor de LLM no agente AdHub AI | Redigir respostas a partir de números já calculados | `ai/` (com o app em uso, não na escrita do código) |
| **[Rafael: usou outra ferramenta de IA? Se não, apague esta linha]** | | |

## O que foi decisão da equipe

**[Rafael: liste as decisões que vocês tomaram e conseguem justificar, e quem respondeu por cada parte.]** Temas para lembrar: problema e público,
plataformas e métricas, regras de classificação e alerta, escopo do núcleo, validação com usuários.

## Como o resultado é verificado

O repositório tem estes meios de verificação:

- suíte de testes automatizados (`python -m pytest -q`), que roda no GitHub a cada push na `main` e a cada pull request;
- base com problemas plantados ([gabarito](../sample_data/GABARITO_DEMO.md)) e script que mede o acerto
  (`python scripts/avaliar_gabarito.py`);
- plano de testes com usuários ([plano de validação](PLANO_DE_VALIDACAO.md)), ainda por executar.

**[Rafael: o que vocês conferiram pessoalmente? Ex.: cálculo do ROAS e do CPA à mão, revisão do código]**

## Partes que cada aluno domina e defende

**[Rafael: liste, por aluno, os módulos que cada um consegue explicar para a banca.]**
