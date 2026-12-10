"""A Central de notificações de automação (plano `docs/planos/2026-12-10-central-de-notificacoes.md`).

* `agenda` — os horários em Brasília (`proxima_hora`, `horarios_entre`);
* `config` — a configuração de uma versão: validação, padrão, hash e diferença;
* `modelo_texto` — o modelo editável da mensagem, sem `eval`/`str.format` (chaves de lista branca por bloco);
* `auditoria` — a trilha só de acréscimo, encadeada por hash, e a conferência dela;
* `permissoes` — quem da empresa edita (`central.editar`, concedida pelo administrador da plataforma);
* `versoes` — criar gatilho, versão nova (ligar/desligar inclusive), arquivar;
* `status_usinas` — o compositor do "Status das usinas" (os fatos com a hora de cada dado, e o texto);
* `motor` — a volta de um minuto: materializar sem duplicar, reivindicar, enviar com tentativas, adiar, recuperar.
"""
