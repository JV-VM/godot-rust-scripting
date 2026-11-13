# Foco ativo: contratos e provas individuais

Decisão de escopo em 2026-11-13: **iOS excluído**. Na sequência de quatro etapas, **3 — exportação protegida** e **4 — Android físico** estão concluídas para a baseline qualificada. O trabalho ativo fica restrito a **1 — completar contratos** e **2 — comprovar individualmente os contratos**.

A referência é o commit `9cb3ebbad32fd7065260e43e13ddfa6ab4b8d08b`, ZIP Godot SHA-256 `5e2b508aebc4a540d403300f1a4799c65550e1a1d4b34c274ded4cfacada51f1`. Linux x86_64 passou na campanha completa; Android ARM64 passou em debug/release no Poco C65 com Android 15. Este plano não altera seus arquivos ou relatórios imutáveis e não atribui esses resultados a commits posteriores.

## Estado de referência

| Item | Estado |
| --- | --- |
| Contratos obrigatórios inventariados | 819 |
| Classificados como implementados | 787 |
| Bloqueados | 30 |
| Workflows parcialmente implementados | 2 |
| Provas individuais verificadas no Linux | 5 |
| Contratos obrigatórios ainda sem prova individual aprovada | 814 |

Os 814 sem prova não significam 814 funcionalidades ausentes. Há campanhas funcionais aprovadas, mas elas ainda não comprovam isoladamente todos os contratos. Os números são da baseline; a [matriz gerada](SCRIPT_CONTRACT_MATRIX.md) continua sendo o inventário da fonte.

## Progresso posterior à baseline

A fonte atual fecha o retorno de instância do debugger e o workflow de scripts embutidos, com testes nativos específicos. O inventário passa a **789 implementados, 29 bloqueados e um parcial**. Os números de provas da tabela acima continuam pertencendo à baseline: resultados antigos não são transferidos para a nova fonte. A qualificação completa Linux/Android da baseline também não aprova automaticamente esta implementação.

O debugger usa o ponteiro real do criador de instâncias, um registro fraco restrito à thread principal e stamps de identidade/revisão. Os testes cobrem `self` no protocolo TCP real, detach, substituição no mesmo objeto, refresh, liberação, queue_free e níveis inválidos.

Fontes embutidas agora são descobertas em instalações apenas binárias `.scn`/`.res`, inclusive comprimidas; os testes removem as fontes textuais, os índices e a extensão anterior antes de reconstruir. O leitor não instancia cenas nem executa código do projeto. Buffers embutidos têm mapping LSP de fonte original, completion, hover, navegação para Rust puro, rename, undo/redo e salvamento pela engine. A cobertura compõe quatro probes de persistência, primeiro build, editor textual e editor binário; nenhuma metade aprova o workflow inteiro.

## Sequência de execução

1. **Comprovar os protocolos centrais já implementados.** Reutilizar os testes reais de autoria, persistência e runtime para produzir asserções explícitas por contrato de `ScriptExtension` e da ABI `ScriptInstanceInfo3`: criação, chamada de métodos, notificações, propriedades, reflexão, refcount e liberação. Registrar assinatura, resultado e falhas de tipo/lifetime. Uma chamada direta à trait Rust não comprova que a engine entregou o hook.
2. **Ampliar as provas de eventos reais.** Cobrir callbacks Node/Resource, GUI, picking, animação e sinais com asserções por ID e mapeamento revisado em `ci/contract-probes.json`. Contabilizar apenas os eventos efetivamente observados. Um relatório de grupo aprovado não aprova automaticamente suas linhas.
3. **Fechar os dois workflows parciais.** Tratar descoberta de fontes embutidas existentes somente em `.scn`/`.res` e operações LSP sobre adapters/UIDs. A solução deve preservar referências, fontes, identidade, undo/redo e recuperação. Rejeições atuais permanecem até os casos negativos passarem; não usar substituição textual cega de dependências.
4. **Auditar e implementar cada bloqueio restante.** Separar mecanismo ausente no plugin, limitação confirmada dos bindings e defeito reproduzido na engine. Produzir um caso mínimo antes de atribuir a causa ao upstream. Manter o contrato bloqueado até haver implementação segura e prova nativa.

Os itens 1 e 2 avançam a etapa de evidências; os itens 3 e 4 avançam o fechamento funcional. Quando uma correção entrar, ela recebe sua prova individual no mesmo bloco.

## Agrupamento das 32 lacunas

| Grupo | Quantidade | Trabalho necessário |
| --- | --- | --- |
| Interfaces nativas com ponteiros, incluindo instância do debugger | 24 | Contrato ABI/ownership por interface; não converter userdata ou Object ID em ponteiro de engine |
| Defaults nativos, estáticas automáticas, thread groups, materialização em background, reentrância e ciclos Resource | 6 | Repro mínimo, desenho e validação específicos |
| Fontes embutidas somente binárias e operações LSP com identidade Godot | 2 parciais | Completar os fluxos e seus testes de integridade |

O ponteiro do debugger foi implementado e testado na fonte atual; ele deixa o grupo de bloqueios. O agrupamento acima preserva o ponto de partida para contabilizar as 32 lacunas pedidas. A descoberta binária e o mapping LSP embutido também foram implementados. O restante permanece no inventário, sem exceções de gate.

Os defaults nativos são outro caso distinto: o binding possui o campo `default_arguments`, mas o [limite de interpretação na ABI da engine](LANGUAGE_EDITOR_SUPPORT.md) precisa ser reproduzido e resolvido. A existência do campo não prova que preenchê-lo seja seguro na versão fixada.

## Critérios de conclusão

- Etapa 1: nenhum contrato obrigatório fica bloqueado ou parcial no perfil prometido; causas e soluções ficam registradas por ID.
- Etapa 2: cada contrato obrigatório possui prova individual válida, vinculada a fonte, ZIP, perfil e versões fixadas, com hashes verificáveis.
- Ausência de evidência, falha, snapshot antigo ou simples presença de função não contam como aprovação.
- Os gates obrigatórios e a aceitação humana independente da release estável permanecem.
- Exportação e Android entram nas regressões da próxima release; não há expansão para iOS nem nova implementação mobile neste bloco.

Consulte [implementação atual](CONTRACT_COMPLETION.md), [política de release](../ci/release-policy.json) e [aceitação](RELEASE_ACCEPTANCE.md).

The optional [contracts-v1 profile](CUSTOM_ENGINE_PROFILE.md) now has targeted native default/static tests and separate engine-bound proof rules. It does not change the official inventory or qualify custom exports.
