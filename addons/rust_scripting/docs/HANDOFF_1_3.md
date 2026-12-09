# Handoff — próximos blocos 1 a 3

Atualizado em 14/11/2026. Documento de continuidade para outro chat/agente. Ler junto com `~/AGENTS.md`, o perfil global e o `AGENTS.md` deste repositório.

## Retomada ativa 0.1.12-dev.6 — autorização 1 a 4

A autorização mais recente é **“1 até 4”**, registrada na run
`run-20261114T054504Z-6112bbc2`, filha do planejamento
`run-20261114T054007Z-90c0202b`. O usuário reiterou “continue de onde parou”.
O bloco 4 inclui persistência cíclica, operações/editor restantes e
metadata de defaults/estáticas nos perfis apropriados. Não trocar essa
numeração pela seção histórica de arquivos abaixo.

Código novo: 12 consultas nativas de espaços 2D/3D, três interfaces de áudio,
endpoints paralelos opt-in e formato explícito `.rustgraph`. Há três observações
ABI adicionais: owner, tipo de propriedade e linguagem retornada. Os contratos,
limites e exemplos estão em [NATIVE_ENDPOINTS.md](NATIVE_ENDPOINTS.md).
A campanha congelada abaixo usa o commit/ZIP exatos. Provas preliminares de
`source_sha: working-tree` permanecem separadas e não qualificam outra fonte.

### Resultado congelado dev.6

- Fonte funcional **`c4de9e4855a97b2100a6430085e3e1a519bee753`**, versão **`0.1.12-dev.6`**. Commits posteriores somente de documentação não herdam automaticamente as provas.
- Campanha: `/home/vihkctormartim/godot-rust-scripting-distribution/diagnostics/contracts-steps/frozen-native-endpoints-dev6-01/RESULTS.md`. Contém fonte extraída, runner, logs, checks, books e verificações por perfil.
- **16 cenários oficiais aprovados**, mais **um cenário separado contracts-v2** de defaults/estáticas; **144 testes Python; 43 Rust aprovados e quatro ignorados**. Oito compilações negativas adicionais verificam recusas de Rc/Gd nos backends e escape de lifetime dos buffers, preservando a biblioteca ativa.
- Book oficial coletado/verificado: **48/819 contratos obrigatórios**, incluindo **28 do núcleo (25 ABI + três ScriptExtension)** e **15 interfaces nativas**. Zero erros; 756 implementados sem prova, 12 bloqueados e três workflows parciais. Book v2 separado: **dois contratos**, defaults e estáticas; não somar os perfis.
- Candidate local: `/home/vihkctormartim/godot-rust-scripting-distribution/candidates/0.1.12-dev.6-local-c4de9e4/`.
- Godot ZIP SHA-256: `a112caf2382bf7cd911b042ebf484af15c3cf6ed79dbdad6ee983cc460affb0d`.
- CLI ZIP SHA-256: `abb7ab20a7b670bacec8e5a793ecad01d65bf508198ecbcaed6a96795d042104`.
- Campanha direcionada: não qualifica plataforma Linux inteira, exports/templates custom, Android, Windows/macOS ou release estável. Nenhum push/publicação executado.


Pendências reais: observação `is_placeholder_func` (os consumidores stock
localizados são internos de GDScript/Mono); quatro callbacks de PhysicsServer,
MovieWriter e três retornos de glifos; materialização de behavior em background,
reentrância síncrona e equivalência geral de batch; UID/duplicação/editor/export
do formato de grafo e conclusão do fluxo parcial de recursos. Defaults/estáticas
têm implementação e duas provas individuais nesta fonte no perfil opcional v2;
a engine oficial mantém as limitações e templates custom seguem sem qualificação. Os blocos 1–4 continuam abertos, sem publicação/push.

## Retomada 0.1.12-dev.5

A run `run-20261114T044525Z-e6170b2a`, filha da run abaixo, retomou os blocos.
Há novas provas individuais do núcleo e correções reais para duplicação de
callbacks e empréstimo reentrante do manager durante mutações de batch. O probe
de buffers reproduz a entrega nativa de ponteiros opacos e verifica 23 recusas;
isso não implementa as interfaces. Os três blocos continuam parcialmente pendentes.
Ver [estado detalhado e causas por família/ID](CORE_NATIVE_BATCH_PROGRESS.md).
A campanha nova usa `diagnostics/contracts-steps/frozen-core-batch-dev5-01/`;
o registro final abaixo identifica a fonte e os resultados congelados.

### Resultado congelado da retomada

- Fonte funcional testada: **`55a206527bb0cac5e822ecd6f16d97152c581621`**, versão **`0.1.12-dev.5`**. Qualquer commit posterior só de documentação não herda automaticamente estas provas.
- Campanha/relatório: `/home/vihkctormartim/godot-rust-scripting-distribution/diagnostics/contracts-steps/frozen-core-batch-dev5-01/RESULTS.md`.
- Oito cenários de engine aprovados: `core-native`, `native-buffer-guards`, `batch-mutation`, `runtime-campaign`, `native-runtime`, `authoring`, `debug-instance`, `language-services`. A campanha de runtime executou 256 iterações nos modos individual/batch, com cancelamento/join em cada shutdown.
- **144 testes Python; 43 Rust aprovados e quatro ignorados.** Matrix/format/diff verificados. Não é qualificação integral Linux/Android/export ou contracts-v2.
- Book oficial coletado e verificado: **30 contratos individuais**, dos quais **25 do núcleo (22 ABI + três ScriptExtension)**; zero erros de coleta. Dos 819 obrigatórios, 789 ainda não têm prova individual nessa fonte: 759 implementados sem prova, 29 bloqueados e um parcial. Não somar os seis contratos oficiais da fonte c90e090 a esta contagem.
- Candidate local: `/home/vihkctormartim/godot-rust-scripting-distribution/candidates/0.1.12-dev.5-local-55a2065/`.
- Godot ZIP SHA-256: `244fd5a0819317d9b8479f104d1a3adc1369308f6dd90a607e80ac990a032693`.
- CLI ZIP SHA-256: `f82bbea1b9ce9b03dc37464ba953200a83f1d843318b98ef73f4d36021fadf19`.

Correções entregues: mescla por owner ID das inscrições durante dispatch de batch;
listener de `tree_changed` independente do empréstimo do manager, com disconnect
na saída; invalidação explícita do schedule sem empréstimo do manager. O caso
anterior que falhava está em `batch-reregistration-before-01/`.

**Continuidade obrigatória:** o bloco 1 ainda precisa observar e comprovar
`ScriptInstanceInfo3.get_owner_func`, `get_property_type_func`,
`is_placeholder_func` e `get_language_func`, além dos demais protocolos sem prova.
O bloco 2 ainda precisa implementar todas as 23 interfaces, não apenas recusá-las.
O bloco 3 ainda precisa implementar thread groups, materialização de behavior em
background e reentrância compatível, e ampliar a prova de equivalência do batch.
Nenhum desses três IDs de feature foi desbloqueado.

Achado adicional para o bloco 2: `native-pointer-width-audit.json` registra que os
headers fixados da engine usam `real_t*` nas saídas de `_cast_motion`, o SDK gera
`RawPtr<*mut f64>` e o binário oficial informa single precision. Resolver/testar
essa largura antes de criar referências aos buffers. A auditoria não executou
dereference nem contornou guards.

## Objetivo e autorização

Entregar Rust como linguagem integrada à Godot, reutilizável e confiável para qualquer projeto, aproveitando cenas, nós, recursos, editor e paralelismo. O trabalho é no plugin; o jogo The Bloom of Mihserie Patcham é um consumidor. Não implementar gameplay/HFSM neste bloco.

Última autorização de implementação: **“blz: 1 até 3”**, referindo-se a este plano:

| Bloco | Escopo autorizado | Conclusão exigida |
| --- | --- | --- |
| 1 | Comprovar o núcleo: criação/liberação, métodos, propriedades, sinais, notificações e ownership | Provas individuais de entrega real pela engine, com resultado, tipos e lifecycle verificados |
| 2 | Completar as 23 interfaces nativas restantes de física, áudio, MovieWriter e texto com buffers tipados | Implementação segura por interface, invocação nativa real e prova individual |
| 3 | Consolidar multithreading: thread groups, materialização em background, reentrância e equivalência do batching | Trabalho paralelo real com ownership válido, comportamento preservado, cancelamento e shutdown testados |

O usuário interrompeu a investigação inicial para perguntar se os próximos passos estavam documentados para outro chat assumir. **Na sessão que originou este handoff, os novos blocos 1–3 não foram implementados nem testados.** Até aquela interrupção houve somente leitura do código e do inventário. A autorização foi retomada pela run dev.5 acima; a documentação original não conta como entrega dos três blocos.

Não confundir esta numeração com os quatro passos de transações de arquivos da entrega anterior, já concluídos. Persistência cíclica/editor restante e qualificação geral de distribuição pertencem aos blocos posteriores 4 e 5 do último plano; executar regressões necessárias dos blocos atuais sem declarar esses blocos posteriores concluídos.

## Repositório e contratos locais

- Repositório autoritativo: `/home/vihkctormartim/godot-rust-scripting`.
- Branch observada: `codex/contracts-export-mobile`.
- Último commit funcional testado: `55a206527bb0cac5e822ecd6f16d97152c581621`, versão `0.1.12-dev.5`. A fonte anterior `c90e090b3fa5e7b8b21e87fe508e277b5df73310`, versão `0.1.12-dev.4`, mantém seus artefatos históricos abaixo. Commits posteriores apenas de documentação não recebem automaticamente provas de outra fonte.
- Ao iniciar esta documentação a working tree estava limpa. Nenhuma alteração de implementação dos blocos 1–3 ficou pendente.
- Antes da primeira edição de arquivo autoral existente, copiar com metadados para `.codex/backups/files/<caminho-relativo>`, sem sobrescrever backup existente.
- Nunca editar bridges geradas, mapas de source ou Cargo mirrors manualmente.
- Manter módulos Rust puros sem marcador e adapters anexáveis com `// godot-rust-script`.
- Testes, builds descartáveis e distribuições ficam fora do projeto do jogo. Não modificar a instalação Steam nem publicar/push no GitHub sem instrução correspondente.
- Registrar runs locais e espelho global pelo CLI agentic. A run da retomada atual é `run-20261114T044525Z-e6170b2a`, filha do handoff original `run-20261114T044216Z-82da4aaa`; usar a run atual como `--parent-run` na próxima execução.

Bootstrap:

```sh
cd /home/vihkctormartim/godot-rust-scripting
~/.codex/bin/codex-agentic current-scope
git status --short
git log -3 --oneline
~/.codex/bin/codex-agentic start-run \
  --title "Executar núcleo, interfaces nativas e multithreading Rust Godot" \
  --intent "implementation-plan.execute" \
  --goal "Implementar e comprovar os blocos autorizados 1 a 3" \
  --scope project --parent-run run-20261114T044525Z-e6170b2a \
  --history-ref retomada-handoff-1-3
```

## O que já está entregue e comprovado

A fonte `c90e090` entregou preparação assíncrona/cancelável de operações de arquivos, commit revalidado, autoloads, exclusões protegidas, renomeações encadeadas/permutação, referências GDScript e sincronização de cache/UID/buffer. O perfil oficial mantém suas recusas originais; operações nativas ampliadas usam o perfil opcional `contracts-v2`.

Campanha direcionada: **14 cenários de integração aprovados; 144 testes Python; 43 testes Rust, quatro Rust ignorados**. Não foi uma nova qualificação integral Linux/Android/export. Os testes de concorrência usam instrumentação somente na cópia descartável do helper, não no produto.

Artefatos externos imutáveis desta fonte:

- Diretório: `/home/vihkctormartim/godot-rust-scripting-distribution/candidates/0.1.12-dev.4-local-c90e090/`.
- Godot ZIP: `godot-rust-scripting-v0.1.12-dev.4-godot.zip`, SHA-256 `d40ff2ece594524b5257765d4e64876e08bb4112839223112a508ba48b7cee0c`.
- CLI ZIP: `godot-rust-scripting-v0.1.12-dev.4-install.zip`, SHA-256 `708a0dcfa20473f71b2661162c979323bd3208046eb6489abd1b2efcca147492`.
- Relatório: `/home/vihkctormartim/godot-rust-scripting-distribution/diagnostics/contracts-steps/frozen-async-operations-c90e090-01/RESULTS.md`.
- Mesmo diretório contém `campaign.json`, logs, `frozen-policy/` e books por perfil. Preservar arquivos antigos; cada nova fonte precisa de novos relatórios/ZIPs.

Inventário obrigatório dessa fonte: oficial **789 implementados / 29 bloqueados / 1 parcial**, de 819. Perfil v2 **791 / 27 / 1**. Provas individuais nesta revisão: oficial **6**; v2 **2**, mais um workflow parcial exercitado por três probes. Implementado não significa individualmente comprovado. Não somar provas de engines/revisões distintas.

A release publicada anterior e a baseline Linux/Android qualificada continuam imutáveis; este handoff não as substitui. iOS está fora do escopo. Templates de exportação do perfil modificado ainda não foram qualificados e seu guard deve permanecer.

## Bloco 1 — comprovar o núcleo

1. Ler `rust/src/script.rs`, `script_api.rs`, `dispatch_state.rs`, `ownership.rs`, `bridge.rs` e a ABI de instâncias correspondente nos bindings fixados.
2. Extrair os IDs centrais do inventário por `classification` (`script_protocol`, `script_instance_abi`). Comparar com as provas já revisadas em `ci/contract-probes.json`.
3. Reutilizar/ampliar `tests/authoring_smoke.py`, `runtime_contract_smoke.py`, `native_runtime_smoke.py`, `persistence_smoke.py`, `debug_instance_smoke.py` e os módulos de fixtures de lifetime/Inspector/workers.
4. Observar entrega real pela engine de criação/liberação, método/argumentos/retorno, propriedades/reflexão, sinais/notificações, refcount e lifecycle. Uma chamada direta à trait Rust não prova a ABI da engine.
5. Cobrir erros de tipo, detach/replacement, owner liberado/queue_free e empréstimos reentrantes. Corrigir falhas encontradas antes de registrar aprovação.
6. Emitir `contract_assertions` por ID, revisar mapeamento e checks em `ci/contract-probes.json`, coletar/verificar pelo `tools/contract_evidence.py` com commit/ZIP/perfil fixados. Não adicionar contadores permanentes nos callbacks quentes.

Não ampliar números de cobertura por presença de funções, testes de grupo ou simples recusa de execução.

## Bloco 2 — interfaces nativas restantes

São **23 interfaces obrigatórias**. O inventário também contém hooks opcionais bloqueados; não confundi-los com essa contagem.

| Família | IDs/métodos obrigatórios |
| --- | --- |
| `PhysicsDirectSpaceState2DExtension` | `_intersect_ray`, `_intersect_point`, `_intersect_shape`, `_cast_motion`, `_collide_shape`, `_rest_info` |
| `PhysicsDirectSpaceState3DExtension` | Os mesmos seis métodos |
| `PhysicsServer2DExtension` | `_shape_collide`, `_body_collide_shape`, `_body_test_motion` |
| `PhysicsServer3DExtension` | `_body_test_motion` |
| Áudio | `AudioEffectInstance._process`, `AudioStreamPlayback._mix`, `AudioStreamPlaybackResampled._mix_resampled` |
| Vídeo | `MovieWriter._write_frame` |
| `TextServerExtension` | `_shaped_text_get_glyphs`, `_shaped_text_sort_logical`, `_shaped_text_get_ellipsis_glyphs` |

Sequência: consultas de física → callbacks de servidores → áudio → MovieWriter → texto.

- Primeiro reproduzir o caminho real da engine e verificar assinatura, threading e ABI nos bindings/fontes fixados. Consultar documentação primária ao precisar verificar APIs externas.
- Desenhar contextos emprestados tipados, comprovar origem/comprimento/lifetime e limitar o uso ao callback. Um inteiro Variant com endereço não autentica ponteiro nem autoriza `from_raw_parts` seguro.
- Áudio exige estado próprio compatível com sua thread, sem `Gd`/editor/Rc de outra thread. Retornos de glifos precisam de armazenamento estável cuja vida cubra o consumo da engine. Vídeo requer limites de frames/amostras.
- Entradas de código: `rust/src/native_virtuals.rs`, `class_callbacks.rs`, `script.rs`, macros de autoria e bindings gerados do SDK; estudar uma ponte tipada específica em vez de abrir o dispatcher genérico a ponteiros.
- Cada interface precisa de teste de invocação nativa, limites/tipos, lifetime e cancelamento/shutdown quando aplicável. Se a API pública não for suficiente, separar solução de plugin/binding/engine e preservar o perfil oficial; uma engine adicional deve ter perfil, patch e evidências próprios.

`tools/contract_matrix.py` gera `ci/script-contract-matrix.json` e `docs/SCRIPT_CONTRACT_MATRIX.md`. Corrigir a fonte do gerador e regenerar; não editar só os outputs para mudar status. Atualizar também notas antigas sobre operações de arquivos quando revisar o gerador: algumas ainda descrevem limites anteriores à dev.4.

## Bloco 3 — multithreading e comportamento

1. Auditar o estado main-thread-bound atual em `dispatch_state.rs`, `ownership.rs`, `script.rs`, `runtime.rs`, `tasks.rs` e `async_scope.rs`.
2. Implementar contrato explícito para thread groups e criação em background: estado compatível com envio, sincronização, contexto permitido e handoff de operações da SceneTree. Não tornar `Rc`/owners exclusivos `Send` por cast/unsafe para apagar o bloqueio.
3. Definir reentrância compatível com empréstimos Rust. Estado/contexto separado ou comandos podem ser apropriados; recusar/deferir uma chamada não equivale a provar o contrato de reentrância irrestrita.
4. Comparar callbacks individuais e batching para prioridade, ordem da árvore, pausa, thread groups, criação/remoção/reparent/reentrada durante iteração e alterações de agendamento. Manter fallback documentado onde a equivalência não for possível.
5. Cobrir cancelamento/conclusão/shutdown do WorkerThreadPool, remoção de owners e troca de cenas durante trabalho pendente. Testar liberação e atualização de scripts sem uso de instâncias antigas.
6. Usar os testes `batch_semantics_smoke.py`, probes `batch_*`, `worker_contract_sources.py`, `lifetime_contract_sources.py`, `runtime_contract_smoke.py`, `path_state_smoke.py` e os testes de estado existentes como ponto de partida. Adicionar casos reais de thread-group/background quando implementados.

Os IDs atuais `feature.thread-group-dispatch`, `feature.background-script-materialization` e `feature.arbitrary-reentrancy` permanecem bloqueados até implementação e provas compatíveis. **Batching permanece opt-in/experimental** até qualificação própria; código nativo novo ainda exige novo processo/restart. Não acrescentar polling de paths nem contadores nos callbacks quentes para resolver necessidades do editor.

## Ambiente e validação

- Perfil principal: Godot `4.7.2.stable.official.ed1daf0bf`, Linux x86_64.
- Executável oficial observado: `/home/vihkctormartim/.local/share/Steam/steamapps/common/Godot Engine/godot.x11.opt.tools.64` (executar, não alterar).
- Rust observado: `1.99.1`; SDK `godot 0.5.5`, API 4.7, MSRV 1.94. Manter o lock de validação do pacote e confirmar versões antes dos testes.
- Cache Cargo compartilhado: `/home/vihkctormartim/.cache/godot-rust-validation/rust-scripting-target`.
- Exportar `CARGO_INCREMENTAL=0` e `CARGO_BUILD_JOBS=2` para limitar disco/memória em validação. Não criar targets gigantes separados por fixture.
- Editor v2: `/home/vihkctormartim/.cache/godot-rust-validation/custom-engine/4.7.2-contracts-v2/editors/ab003871b483b4e1dbddc6cb04929fb6f6084325b52441d92d38ebf19ef22cb3/godot`.
- Build record v2: `/home/vihkctormartim/.cache/godot-rust-validation/custom-engine/4.7.2-contracts-v2/build-record.json`.
- Patch v2 SHA-256: `76b827462cf2bfce3dc491684e47da9545b9ea296cb20b07ae87b398d33f5066`; upstream `ed1daf0bf001b61586d9930840f2f1394092c079`. Não reutilizar o editor v1 ou builds v2 antigos como se fossem esse binário.

Checks iniciais e do inventário:

```sh
python3 -m unittest discover -s addons/rust_scripting/tests -p 'test_*.py'
python3 addons/rust_scripting/tools/contract_matrix.py --check
```

Os fixtures usam `qualification_common.Fixture`, diretórios `--output` novos e externos, `ci/validation.Cargo.lock` e o empacotador source-only. Consultar `--help` de cada teste antes de montar argumentos; nem todos usam a mesma CLI. O runner reproduzível da última campanha está no diretório de evidências acima (`run.py`, `campaign.json`); usá-lo como referência, com novos caminhos/hashes para fonte nova.

Ao congelar nova implementação, gerar commit e ZIP novos. Usar `RUST_QUALIFICATION_ARCHIVE`, `RUST_QUALIFICATION_ARCHIVE_SHA256` e `GITHUB_SHA` nos fixtures. Verificar books separadamente para oficial/v2 e não promover release estável só com a campanha direcionada. Preservar logs/fontes/ZIPs; retirar cópias regeneráveis de bibliotecas de fixtures concluídos com manifest de hashes, sem apagar engines, pacotes qualificados ou cache geral às cegas.

## Resultado esperado da próxima sessão

Entregar os blocos 1 → 2 → 3 com código, documentação e provas correspondentes. Se algum contrato ainda não puder ser fechado, registrar causa reproduzida e estado pendente por ID; não chamar o trio de concluído. Atualizar este handoff e as runs com commits, paths de relatórios, resultados e pendências reais.

Referências: [próximos blocos](NEXT_CONTRACT_STEPS.md), [foco de contratos](CONTRACT_FOCUS.md), [conclusão atual](CONTRACT_COMPLETION.md), [transações já entregues](WORKSPACE_TRANSACTIONS.md), [segurança/workers](SAFETY_WORKERS_CALLBACKS.md), [provas e gates](RELEASE_ACCEPTANCE.md).
