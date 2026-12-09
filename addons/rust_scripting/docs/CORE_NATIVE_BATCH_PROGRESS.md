# Retomada dos blocos 1–4 — 0.1.12-dev.6

A run ativa `run-20261114T054504Z-6112bbc2` executa a autorização “1 até 4”.
A implementação e seus limites estão em [NATIVE_ENDPOINTS.md](NATIVE_ENDPOINTS.md).
Há 15 interfaces nativas dedicadas implementadas (12 de física, três de áudio),
três observações ABI extras, thread groups opt-in e persistência explícita de
grafos. Thread groups e persistência são workflows parciais; não declarar os
quatro blocos concluídos. O handoff mantém a lista restante por família.

Probes novos: `core_remaining_smoke.py`, `native_space_smoke.py`,
`native_audio_smoke.py`, `parallel_group_smoke.py`, `resource_graph_smoke.py`.
As entradas de ABI são observadas somente em cópia checksummed descartável do
SDK. Espaços e áudio exercitam buffers por métodos nativos reais e verificam
resultados; a recusa genérica continua testada separadamente para todos os 23 IDs.
Os testes de desenvolvimento não são herdados por outra fonte/ZIP.

Fonte funcional congelada: `c4de9e4855a97b2100a6430085e3e1a519bee753`.
Campanha: `diagnostics/contracts-steps/frozen-native-endpoints-dev6-01/` na
pasta externa de distribuição. Dezesseis cenários oficiais e um v2 passaram;
144 testes Python, 43 Rust (quatro ignorados) e oito recusas de compilação
verificaram também os limites de Send/lifetime e preservação do binário ativo.
O book oficial tem 48 contratos aprovados, incluindo 28 do núcleo e 15 nativos,
com zero erros de coleta/verificação. Dos 819 obrigatórios, 756 implementados
seguem sem prova, 12 estão bloqueados e três workflows são parciais. O book
v2 registra dois contratos de defaults/estáticas separadamente. Não é qualificação
integral de plataforma/export/release; consulte o handoff para hashes e pendências. O conteúdo
abaixo é histórico de dev.5 e continua vinculado exclusivamente à fonte antiga.

---

# Retomada dos blocos 1–3 — 0.1.12-dev.5

Esta entrega avança os três blocos do [handoff](HANDOFF_1_3.md), sem declarar o
trio concluído. A fonte funcional anterior `c90e090` e suas evidências continuam
imutáveis. A campanha desta retomada fica em
`/home/vihkctormartim/godot-rust-scripting-distribution/diagnostics/contracts-steps/frozen-core-batch-dev5-01/`;
`campaign.json` identifica o commit, ZIP e SHA-256 realmente consumidos. Resultados
de desenvolvimento em outros diretórios não qualificam esse commit.

Fonte congelada: **`55a206527bb0cac5e822ecd6f16d97152c581621`**. A campanha passou
em oito cenários de engine, 144 testes Python e 43 Rust (quatro ignorados). O book
oficial foi coletado e verificado com **30 contratos individuais**, incluindo
**25 do núcleo: 22 ABI e três ScriptExtension**. Ele continua parcial: 789 IDs
obrigatórios sem prova nessa fonte, incluindo 29 bloqueados e um parcial. Os ZIPs
e hashes estão no [registro de retomada](HANDOFF_1_3.md). O diretório externo
contém `RESULTS.md`, comandos/logs, patches de observação, relatórios e o book.

## 1. Provas do núcleo

`tests/core_contract_smoke.py` usa projetos externos, o lock de validação e uma
cópia descartável de `godot-core 0.5.5`. Antes de copiá-lo, compara os arquivos ao
crate cujo SHA-256 consta no lock. O único patch do SDK adiciona logs de entrada
nas funções `extern "C"` da ABI de ScriptInstance. Uma segunda transformação na
cópia do plugin observa três virtuais de ScriptExtension sem callers internos:
criação de instância e consulta/listagem de sinais. Nenhuma instrumentação entra
no pacote distribuído, no cache de crates ou na instalação da engine.

Cada assertion exige observação positiva e checks próprios, revisados em
`ci/contract-probes.json`. O probe testa resultado/tipo de métodos, aridade/tipos
inválidos sem mutação, propriedades e reflexão, fallback, revert, validação de
propriedades nativas, categoria, sinais síncronos, notificações normais/reversas,
construtor único, entrada/saída/reentrada da árvore, detach/replacement e liberação
manual, enfileirada e por refcount. Cenas simples e herdadas verificam persistência
e a coleta de estado anterior pela engine. Destrutores de behaviors inicializados
são comparados às liberações nativas. A regressão de lifetime verifica snapshot
reentrante, setter adiado e recuperação após panic.

Os IDs `ScriptInstanceInfo3.get_owner_func`, `get_property_type_func`,
`is_placeholder_func` e `get_language_func` ainda precisam de observação e prova
semântica específicas. A identidade do owner foi testada no callback, mas isso
não substitui uma chamada da engine ao callback `get_owner_func`. O book registra
separadamente todos os protocolos sem prova; esta campanha não fecha todo o
inventário de ScriptLanguageExtension/ScriptExtension/editor/debugger.

## 2. Os 23 buffers nativos

`tests/native_buffer_guard_smoke.py` verifica individualmente as recusas dos 23
métodos obrigatórios listados no handoff. Argumentos sem ponteiro usam metadados
corretos; somente os slots de ponteiro usam o inteiro que um dispatcher Variant
poderia aceitar. Cada diagnóstico esperado é conferido com seu método, posição
e tipo nativo. Os retornos `const Glyph*` também precisam continuar recusados.

Dois outros fixtures usam o caminho real
`PhysicsDirectSpaceState2D/3D.intersect_ray` até um método legado Rust e observam
que o último argumento chega como `Variant::INT`. Retornam miss, não leem nem
escrevem o buffer e não convertem o inteiro em ponteiro. Assim reproduzem o
problema de origem/lifetime sem introduzir dereference não autenticado.

**As 23 implementações continuam pendentes.** O resultado desse probe tem
`contract_assertions: []`. Recusar o acesso não implementa a interface. Os pontos
de entrada auditados são o gerador `core/object/make_virtuals.py`, seus virtuais
gerados e `servers/physics_2d/physics_server_2d_extension.h/.cpp` da fonte fixada
da engine, além das traits nativas geradas pelo SDK. O caminho de extensão nativa
tem ptrcall tipado; o de ScriptInstance usa Variants. A próxima implementação
precisa integrar uma factory/ponte nativa específica ao sistema de scripts, com
contextos que só possam ser construídos dentro desse ptrcall. Acrescentar
`from_raw_parts` ao dispatcher genérico não resolve a origem do buffer.

Há ainda uma divergência de largura a resolver: os headers fixados da engine
declaram saídas de `_cast_motion` como `GDExtensionPtr<real_t>`; as traits geradas
do SDK 0.5.5 expõem `RawPtr<*mut f64>`. O executável oficial informa
`OS.has_feature("single") == true` e `double == false`. O arquivo externo
`native-pointer-width-audit.json` preserva paths, hashes e trechos das duas
assinaturas, além de `precision.gd`/`precision.log`. Não transformar esse ponteiro
em `&mut f64` na engine single precision. A ponte precisa resolver a largura e
comprová-la no contexto nativo, mesmo depois de autenticar origem e lifetime.

Pendências por família, sem redução da contagem:

| IDs | Pendência |
| --- | --- |
| `PhysicsDirectSpaceState2DExtension._intersect_ray`, `_intersect_point`, `_intersect_shape`, `_cast_motion`, `_collide_shape`, `_rest_info` | Factory nativa, saída tipada inicializada, limites/capacidade e lifetime dos resultados, com invocação por consulta real. |
| `PhysicsDirectSpaceState3DExtension` — os mesmos seis | Também respeitar o resultado extra de cast motion e os tipos nativos 3D. |
| `PhysicsServer2DExtension._shape_collide`, `_body_collide_shape`, `_body_test_motion` | Adapter de servidor nativo, resultados/contagem limitados e ownership da chamada. |
| `PhysicsServer3DExtension._body_test_motion` | Adapter de servidor e resultado de movimento 3D. |
| `AudioEffectInstance._process`, `AudioStreamPlayback._mix`, `AudioStreamPlaybackResampled._mix_resampled` | Estado próprio compatível com a thread de áudio, sem Gd/Rc/editor externo, buffers de frames emprestados e shutdown. |
| `MovieWriter._write_frame` | Contexto nativo autenticado, limites de imagem/amostras e teardown do writer. |
| `TextServerExtension._shaped_text_get_glyphs`, `_shaped_text_sort_logical`, `_shaped_text_get_ellipsis_glyphs` | Armazenamento estável dos glifos e duração cobrindo o consumo da engine; o ponteiro retornado não pode referenciar um temporário. |

## 3. Mutação e concorrência

Foi reproduzida uma falha no batch: `request_ready` seguido de reparent durante
outro callback registrava novamente o mesmo owner enquanto a lista antiga estava
emprestada ao dispatcher. As listas eram concatenadas ao terminar; o owner
passava a receber dois callbacks por frame. A mutação também emitia `tree_changed`
e reentrava no método do manager enquanto seu `process` tinha empréstimo mutável.

`runtime.rs` agora mescla registros pendentes por ID, com o registro mais recente
substituindo o anterior. O listener de árvore só acessa o estado do schedule e é
desconectado na saída. As APIs de invalidar/refazer o schedule usam `gd_self` sem
emprestar o manager. `tests/batch_mutation_smoke.py` compara processos individuais
e batch, incluindo request_ready/reparent durante dispatch, alteração do flag de
processamento, detach, refresh síncrono do schedule, remoção do manager, limpeza
do listener, retorno ao caminho individual e recriação do manager.

O caso anterior à correção está preservado em
`diagnostics/contracts-steps/batch-reregistration-before-01/`: cinco callbacks
duplicados e diagnósticos de empréstimo do manager. Os resultados anteriores ao
freeze são desenvolvimento; a campanha congelada reexecuta o teste.

Os contratos `feature.thread-group-dispatch`,
`feature.background-script-materialization` e `feature.arbitrary-reentrancy`
continuam bloqueados. O estado de behavior/owner é Rc/RefCell na thread principal,
e a lease exige exclusividade. Ainda falta uma política de autoria/estado com
envio e sincronização reais, contexto permitido da engine e handoff da SceneTree.
Converter Rc/owners para Send com unsafe não é uma implementação válida. Também
falta equivalência abrangente de prioridades, mistura com outros callbacks,
alterações de agendamento e thread groups. Batching permanece opt-in/experimental;
código nativo novo requer reinício do processo.

Esta campanha é direcionada a Linux/engine oficial. Não promove release estável,
não requalifica Android/export e não altera os guards dos perfis de engine.
