# Melhorias da versão 4 (dezembro de 2026)

> **Documento histórico de dezembro de 2026.** O estado atual está no [README](../README.md) e em [MODELOS.md](MODELOS.md).

Feitas a partir da análise da proposta v3. Foco: dar evidência ao trabalho e deixar a defesa mais segura.

| Área | Mudança | Por quê | Arquivos |
| --- | --- | --- | --- |
| Detector de anomalias | Volume mínimo considera o volume esperado, não só o observado | Uma queda de conversões por pixel quebrado ficava fora da avaliação; agora é detectada | `machine_learning/anomaly_detection.py` |
| Detector de anomalias | Calendário do varejo brasileiro (Dia das Mães, Black Friday, Natal...) | Altas de receita e investimento em datas fortes apareciam como defeito; agora vêm marcadas como sazonais | `machine_learning/anomaly_detection.py` |
| Anomalias na tela | Com uma plataforma no filtro, o detector desce para as campanhas dela (`by=auto`) | O problema de uma campanha só ficava diluído no total da plataforma | `services/ml_service.py`, `routes/ml.py` |
| Alertas | Aviso de sazonalidade quando a janela atual ou a anterior tem data forte do varejo; títulos corrigidos ("na conta" em vez de "em a conta") | Dezembro comparado com a Black Friday gerava "queda de receita" sem explicação | `services/alert_engine.py` |
| Dados de demonstração | Loja fictícia brasileira em 2025: 6 plataformas, sazonalidade, CMV, 3 eventos plantados | A base antiga não tinha sazonalidade e não permitia medir acerto | `scripts/gerar_dados_demo.py`, `sample_data/` |
| Avaliação | Script que mede se os modelos acham os eventos plantados: 1 de 3 antes e 3 de 3 depois (até janeiro de 2027 o script contava 2 de 3, porque ignorava o alerta de CPA do TikTok) | Resultado objetivo para o capítulo de resultados | `scripts/avaliar_gabarito.py`, `sample_data/GABARITO_DEMO.md` |
| Apresentação | `CORE_MODE=true` deixa no menu só o fluxo principal | Reduz o escopo exposto na defesa | `config.py`, `app.py`, `templates/base.html` |
| Reprodutibilidade | Versões fixas em `requirements.txt`; `pytest` e `aiosmtpd` em `requirements-dev.txt` | Evita quebra por atualização; a suíte não rodava sem `aiosmtpd` | `requirements*.txt` |
| Compatibilidade | `dayofweek` trocado por `day_of_week` | Removido nas próximas versões do pandas | `machine_learning/daily_forecast.py` |
| Documentação | Escopo e roteiro da demo, plano de validação, LGPD, declaração de uso de IA | Lacunas apontadas na análise | `docs/` |
| Testes | 10 testes novos, 2 deles falham no detector antigo | Prova de que a correção funciona | `tests/test_melhorias_tcc.py` |
| Publicação | `render.yaml` (Render Free), comando `flask seed-demo`, página de apresentação em `site/` para o GitHub Pages, workflows de testes e Pages | Demonstração acessível por link, sem custo | `render.yaml`, `app.py`, `site/`, `.github/workflows/` |
