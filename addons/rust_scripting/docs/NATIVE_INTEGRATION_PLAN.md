# Plano de integração nativa de Rust com Godot

Plano iniciado em 2026-11-12. F00–F02 possuem implementação no candidato rc.6, cuja aprovação depende da evidência própria de qualificação. O bloco F03–F05 acrescenta autoria tipada, dispatch nativo genérico e persistência/Inspector; sua qualificação exige os novos relatórios da política. O bloco F06–F08 implementa Cargo consciente de TOML, inventário incremental, depuração Linux/GDB e campanhas representativas; a aprovação depende dos relatórios próprios do candidato. F09–F10 possuem agora campanhas por alvo, exportação protegida e gate de promoção; sua conclusão depende da evidência de cada perfil, das lacunas obrigatórias e da aceitação independente. R1/R2 continuam pesquisas. O foco é o plug-in reutilizável, sem implementar arquitetura ou funcionalidades do jogo de origem.

## Objetivo final e fronteiras

Entregar uma integração em que um projeto independente consiga instalar Rust, criar módulos puros e scripts Godot, editar, analisar, anexar, executar, depurar e exportar usando os fluxos documentados do editor. Cenas, nós, Resources, Inspector, sinais e sistemas da engine devem funcionar pelo contrato público da versão suportada. A distribuição precisa ser reproduzível, atualizável e acompanhada de evidências.

O primeiro alvo continua sendo **Godot 4.7.2 / Linux x86_64**. A matriz se amplia por plataforma comprovada. “Completa” exige um inventário integral das interfaces de scripts da versão-alvo: não basta escolher um subconjunto pequeno e chamá-lo de completo. Lacunas obrigatórias continuam abertas mesmo quando causadas por um limite da engine ou dos bindings.

Rust permanece compilado, com seus contratos de tipos, ownership e concorrência. Godot mantém a propriedade da árvore, dos objetos e dos servidores da engine. O plug-in integra Rust a essa infraestrutura; não substitui o gerenciamento de renderização/física por uma engine paralela.

Regras permanentes:

- `.rs` marcado com `// godot-rust-script` representa um script Godot; `.rs` sem o marcador continua sendo código Cargo, editável e não anexável.
- Bibliotecas puras não precisam importar o bridge, conter referências Godot ou registrar scripts. Não impor herança de scripts como requisito de modularidade.
- Arquivos gerados do bridge não são editados manualmente. Diagnósticos, navegação e ações devem apontar para a origem autoral.
- Fontes, caches, builds e distribuições têm responsabilidades distintas. Pacotes e evidências ficam fora do projeto do jogo; arquivos e dependências do usuário são preservados.
- Funcionalidade implementada, teste aprovado e suporte de produção são estados diferentes.
- Mudanças nativas seguem o fluxo de novo processo/reinício até a trilha R1 provar uma alternativa segura. Nenhuma fase pode anunciar hot reload apenas por reler o texto `.rs`.

## Ponto de partida

A baseline `0.1.7-rc.5`, commit `92a8b51821faf58ef51cf6555272fcd64705b3e1`, foi qualificada localmente e no [CI 43119920787](https://github.com/JV-VM/TheBloomOfMihseriePatcham/actions/runs/43119920787). Por ambiente: 1.536 ciclos de runtime, 4.096 módulos nos testes de editor headless/X11, seis bootstraps dos ZIPs, upgrade/falha/interrupção e 13 famílias de regressão. Os dois ZIPs são idênticos entre os ambientes. Isso é evidência dessa baseline, não dos edits futuros deste plano.

Já existem, com os limites descritos nos guias: scripts Node/RefCounted/Resource, módulos puros, templates/ícones, Cargo e bibliotecas locais, completions/signatures assíncronas, Inspector/reflexão, snapshots de debugger, workers/futuros, staging/rollback e exportação Linux. As fases seguintes auditam e completam essas áreas; não as reimplementam sem necessidade.

## Sequência, dependências e marcos

| Fase | Entrega | Dependência | Estado inicial |
| --- | --- | --- | --- |
| F00 | Baseline integrada e distribuição independente | Qualificação rc.5 | Candidato qualificado; consolidação a verificar |
| F01 | Matriz integral de contratos e compatibilidade | F00 | Inventário completo a produzir |
| F02 | Editor e LSP assíncronos de ponta a ponta | F01 | Completion/signature existentes; demais ações parciais |
| F03 | API Rust pública e metadados coerentes | F01, F02 | Bridge/macros existentes; contratos a completar |
| F04 | Runtime, agendamento e concorrência completos por contrato | F03 | Padrão individual validado; lacunas explícitas |
| F05 | Cenas, Resources e Inspector integrados | F03, F04 | Round trips básicos/dinâmicos existentes |
| F06 | Iteração e Cargo previsíveis em projetos reais | F02–F05 | Inventário e sincronização TOML; gate do candidato |
| F07 | Depuração nativa de adapters e bibliotecas puras | F03, F04, F06 | Dock GDB/MI Linux; gate do candidato |
| F08 | Segurança e desempenho representativos | F02–F07 | Seeds, workloads equivalentes e CPUs local/CI; gate do candidato |
| F09 | Qualificação de plataformas e exportações | F06, F08 | Linux qualificado; outras combinações incompletas |
| F10 | Release estável e manutenção do contrato | F01–F09 do perfil anunciado | Gate Linux existente; promoção e ampliação pendentes |
| R1 | Troca segura de bibliotecas de comportamento | F04–F08 estabilizadas | Pesquisa; fora da promessa atual |
| R2 | Exportação Web | F06, F08 e viabilidade upstream | Não configurada neste plug-in |

Ordem principal: **F00 → F01 → F02 → F03 → F04 → F05 → F06 → F07 → F08 → F09 → F10**. O levantamento de SDKs/runners de F09 pode começar após F06; sua aprovação final usa o código estabilizado. Isso é uma dependência de trabalho, não uma autorização para delegar a agentes.

Marcos de entrega:

- **M0 — baseline rastreável:** F00–F01. Candidato e lacunas têm origem, testes e responsáveis por contrato.
- **M1 — integração funcional Linux:** F02–F07, sem lacunas obrigatórias do contrato Linux. Ainda exige a campanha de produção.
- **M2 — produção Linux:** F08 e F10 executadas para Linux, usando a qualificação já existente como piso, não como substituto dos novos testes.
- **M3 — produção desktop:** F09 aprovada também para cada combinação Windows/macOS/arquitetura anunciada, seguida de F10.
- **M4 — mobile:** aparelhos/SDKs efetivamente qualificados em F09, com release e limites próprios. Não é consequência de M3.
- **M5 — recursos avançados:** R1/R2 somente após seus gates. Uma release desktop estável pode existir sem eles; não pode anunciar essa cobertura antes da comprovação.

## Evidência de execução F00–F02

- F00: [fonte autoritativa, baselines duráveis e contrato de distribuição](SOURCE_AND_RELEASES.md).
- F01: [matriz integral de contratos](SCRIPT_CONTRACT_MATRIX.md), gerada da API/ABI fixada e verificada no gate.
- F02: [ações assíncronas, integridade das edições e fluxos reais](EDITOR_ACTIONS.md), com duas campanhas headless/X11 e limites definidos na política.

F03 adiciona geração automática de handlers para a API tipada, usando o painel nativo de sinais e compilação de um novo processo. F02 continua verificando handlers refletidos existentes. Operações LSP de criar/mover/remover arquivos são rejeitadas explicitamente; identidade de arquivos e Cargo amplo seguem F05/F06. Não confundir a conclusão deste bloco com paridade completa, debugger nativo ou suporte a todas as plataformas.

## Execução do bloco F03–F05

- F03: [API tipada](AUTHORING_API.md) deriva campos, assinaturas, defaults, sinais, constantes e construtores, mantém traits legadas, injeta owner tipado e conserva o mapeamento de erros à origem. O teste usa adapter e crate pura independentes; um erro de tipo não substitui a última biblioteca funcional.
- F04: virtuals declarados usam o catálogo integral fixado para validar classe/assinatura e o dispatch protegido existente. Eventos reais cobrem GUI/tooltip/hit-test, atalhos, picking 2D/3D, Resource e AnimationNode, além das campanhas anteriores de ciclo de vida/agendamento. Futures de sinais tratam emissão, provedor liberado e cancelamento. Isso não valida todos os hooks opcionais de todas as classes; a matriz mantém o plano de prova individual.
- F05: [persistência e carregamento](PERSISTENCE_AND_LOADING.md) cobre formatos texto/binário, duplicação, local_to_scene, containers/identidade compartilhada, shadow storage inerte, widgets/undo/múltiplos objetos/avisos no editor, handlers nativos, UID/renomeação e I/O Godot com entrega na main thread. Exportação Linux deve repetir os novos round trips e o handoff.

O gate de release exige evidências próprias do novo ZIP localmente e no CI. A execução deste bloco **não fecha as lacunas obrigatórias** de defaults na ABI nativa, sintaxe automática de estáticas, scripts embutidos, dispatch de comportamento em thread groups/materialização arbitrária em background e persistência de grafos Resource cíclicos. O teste pareado reproduz a perda da aresta de retorno em GDScript e Rust na engine fixada. Corrigir a engine/bindings ou qualificar um contrato alternativo é necessário antes de anunciar paridade completa. Batching continua experimental, e alterações nativas exigem novo processo/reinício.

## F00 — Consolidar a baseline reutilizável

**F00.T01 — Integrar a entrega qualificada.**
1. Conferir commit, relatórios, política e hashes do candidato; revisar os edits de runtime, transporte LSP e testes.
2. Integrar a branch pelo fluxo do repositório e vincular a release ao mesmo conteúdo aprovado. Se o conteúdo do pacote mudar, executar novamente o gate correspondente.

**F00.T02 — Tornar fontes e evidências independentes do jogo.**
1. Definir um único repositório/raiz autoritativa do plug-in, com CI, ferramentas e fixtures próprias; remover dependências e referências obrigatórias ao jogo de origem.
2. Guardar baselines de upgrade em armazenamento durável/versionado com hashes. O gate não deve depender indefinidamente da retenção temporária de artifacts do Actions nem substituir um baseline ausente pelo próprio candidato.

**F00.T03 — Fixar o contrato da distribuição.**
1. Registrar versões de Godot, Rust, bindings, lock de validação, requisitos de compilador/linker e política de versão da API pública.
2. Preservar os dois formatos source-only e separar eventuais binários por plataforma; verificar instalação/upgrade sem Cargo.toml ou bibliotecas do projeto original.

**Gate:** outra máquina/projeto consegue obter a fonte e o baseline, reproduzir o teste e rastrear cada pacote à revisão aprovada. Nenhuma alteração é aplicada automaticamente ao editor/jogo aberto.

## F01 — Inventariar a integração inteira

**F01.T01 — Criar `SCRIPT_CONTRACT_MATRIX`.**
1. Enumerar as interfaces da versão fixada: ScriptLanguageExtension, ScriptExtension, ScriptInstance/GDExtension, resource loader/saver, placeholders, profiling/debugger e eventos de editor.
2. Para cada item registrar: requisito/assinatura Godot, API Rust, arquivos responsáveis, semântica, status, teste, plataformas e eventual bloqueio upstream. Usar estados `não implementado`, `implementado`, `validado` e `bloqueado`; método vazio não equivale a suporte.

**F01.T02 — Classificar lacunas funcionais.**
1. Auditar criação, classes globais, herança/composição, métodos/estáticas/construtores, sinais, defaults, propriedades, UID/caminhos, scripts embutidos, tool scripts, notificações, profiling e RPC.
2. Distinguir requisito obrigatório, diferença intencional da linguagem e extensão opcional. Investigar defaults nativos/ABI, sintaxe automática de estáticas e scripts embutidos sem anunciar os workarounds atuais como equivalência completa.

**F01.T03 — Definir o que pode ser resolvido no plug-in.**
1. Comparar os contratos com a API efetivamente disponível nos bindings/engine fixados; produzir provas mínimas para limitações duvidosas.
2. Para cada bloqueio, decidir entre adaptação pública segura, correção upstream ou perfil separado com engine modificada. Um requisito obrigatório bloqueado impede a declaração de paridade completa; nunca introduzir um requisito oculto de Godot customizado.

**Gate:** inventário revisado, sem requisitos obrigatórios sem classificação, e backlog ligado a testes reproduzíveis. As tarefas F02–F10 ganham as linhas concretas da matriz.

## F02 — Completar a experiência do editor

**F02.T01 — Assincronia das ações LSP restantes.**
1. Migrar definição, hover/documentação, referências, rename e quick fixes para requisições com ID, versão do documento, cancelamento, prazo e estado observável.
2. Publicar somente resultados do contexto ainda válido; mostrar progresso/falha e permitir nova tentativa. Evitar manter o thread da interface esperando o limite síncrono atual de 650 ms.

**F02.T02 — Integridade das edições e do workspace.**
1. Testar UTF-16 LSP versus posições do editor, Unicode, CRLF, buffers não salvos, arquivos renomeados/removidos e múltiplos Cargo workspaces/features/targets.
2. Aplicar edições multi-arquivo com preview, validação de versão, undo/redo e proteção das origens autorais; traduzir mirrors antes de editar e rejeitar destinos gerados ou ambíguos.

**F02.T03 — Fluxos completos dentro do Godot.**
1. Validar criação dos dois tipos de `.rs`, ícones no FileSystem/Script Editor sem trocar ícones de nós, navegação, formatter, doc hints, semantic tokens, sinais conectados e geração de handlers quando aplicável.
2. Exercitar a interface real enquanto o analyzer indexa, trava, morre e reinicia; medir atraso de input/renderização além das chamadas isoladas de completion/scan.

**Gate:** todos os fluxos LSP funcionam em adapters e bibliotecas puras, sem respostas antigas aplicadas, edições perdidas, filas crescentes ou bloqueio síncrono de análise na UI. Indexação fria é medida separadamente.

## F03 — Consolidar a API de autoria Rust

**F03.T01 — Declarações tipadas como fonte única.**
1. Auditar macros/traits atuais e definir uma API pública estável para propriedades, métodos, argumentos/defaults, sinais, constantes e construtores; usar geração apenas onde elimine duplicação real.
2. Derivar metadados e validações dessa declaração, preservando a API existente por compatibilidade/migração. Não exigir listas manuais divergentes da assinatura Rust nem alterar silenciosamente o significado dos marcadores.

**F03.T02 — Acesso ao objeto nativo e bibliotecas.**
1. Oferecer acesso tipado ao owner e conversões verificadas, sem lookup por nome por frame ou abstração obrigatória no caminho crítico.
2. Validar adapters finos chamando crates puras, múltiplas instâncias independentes e uso das classes/sistemas expostos pelos bindings, sem obrigar crates de domínio a depender do plug-in.

**F03.T03 — Erros e source mapping.**
1. Mapear erros de tipos, macros, callbacks inválidos e geração para o arquivo/linha original, incluindo expansão em helpers.
2. Cobrir defaults, valores nil, métodos desconhecidos e erros de argumento com a semântica Godot declarada. Resolver ou manter bloqueada a linha de defaults nativos afetada pelo ABI; não simular metadados inseguros.

**Gate:** os exemplos da API compilam e rodam em projeto independente; declaração Rust e reflexão Godot concordam; erros identificam a origem autoral e não corrompem o último build válido.

## F04 — Completar runtime, callbacks e concorrência

**F04.T01 — Callbacks por família de classe.**
1. Implementar as lacunas da matriz por família: Object/Node, 2D/3D, Control/CanvasItem, física, Resource e demais classes que exponham callbacks de script no alvo.
2. Validar cada hook com eventos reais da engine, cobrindo picking 2D/3D, GUI/hit testing e warnings visíveis; chamadas diretas isoladas não encerram essas linhas.

**F04.T02 — Agendamento e ciclo de vida.**
1. Cobrir prioridade, ordem da árvore, pause/process modes, deferred calls, inclusão/remoção/reparenting durante callbacks, criação/detach e substituição de scripts.
2. Fechar reentrada, rejeição de operações inválidas, restauração após panic e liberação de Node/RefCounted/Resource. Documentar diferenças Rust/GDScript e testar a política escolhida; não prometer mutação reentrante irrestrita.

**F04.T03 — Aproveitar concorrência Godot com segurança.**
1. Completar workers, tarefas em grupo, futures/sinais e aplicação de resultados com geração/vida do owner; testar cancelamento, cenas trocadas, sinal destruído e shutdown.
2. Investigar dispatch em thread groups e carregamento em background contra as garantias reais da engine/bindings. Opt-in seguro exige estado e APIs compatíveis; não criar `Send/Sync` inseguro para esconder restrições. Se não for viável, registrar a lacuna de paridade e manter rejeição clara.

**Gate:** cada callback obrigatório tem prova de entrega/retorno/ordem; tarefas não entregam a instâncias inválidas e falhas não inutilizam o dispatcher. O modo individual permanece o padrão. Trabalho não cooperativo não ganha promessa de cancelamento forçado.

## F05 — Cenas, Resources, Inspector e interoperabilidade

**F05.T01 — Persistência e identidade.**
1. Expandir round trips `.tscn`, `.scn`, `.tres`, `.res`, PackedScene, duplicação e `local_to_scene`, Resources compartilhados, defaults/nil e containers tipados/nested.
2. Testar grafos com ciclos, identidade de referências e política de restauração/migração. Não prometer coleta automática de ciclos fortes; distinguir retenção indevida do plug-in do modelo de referências da engine.

**F05.T02 — Interface real do Inspector.**
1. Exercitar widgets relevantes, grupos/categorias/hints, tipos personalizados, revert, mudanças dinâmicas e undo/redo com interação renderizada.
2. Verificar edição simultânea de múltiplos objetos, recarregamento de cenas e ferramentas `@tool` equivalentes, com placeholders inertes e geração de handlers quando suportada.

**F05.T03 — Integração com outros scripts e carregamento.**
1. Cobrir chamadas, sinais, Callables, tipos e RPC Rust↔GDScript; qualificar C# separadamente onde anunciado. Validar classes globais, estáticas e construtores, incluindo editor e export.
2. Resolver UID/movimentação de arquivos, descoberta de scripts e carregamento assíncrono de objetos com script. Se materialização precisar ocorrer na main thread, desenhar o fluxo sem espera circular entre loader e main thread.

**Gate:** estado, tipos e identidade sobrevivem aos fluxos de editor/export previstos, sem campos descartados silenciosamente; interoperabilidade e políticas de carregamento têm evidências próprias.

## F06 — Compilação, Cargo e iteração confiáveis

**F06.T01 — Dependências sem reescrita destrutiva.**
1. Ampliar Sync Libraries para workspaces, aliases, features, dependências por target e manifests movidos; manter política explícita sobre quais bibliotecas entram no build.
2. Testar idempotência, conflitos e upgrades. O Cargo do usuário é autoritativo; sincronização não duplica tabelas/dependências nem substitui customizações por defaults do plug-in.

**F06.T02 — Incrementalidade e estado único de build.**
1. Separar build frio, incremental e sem alterações; rastrear apenas entradas relevantes e não regenerar mirrors/arquivos idênticos.
2. Exercitar save storms, Play/Build Editor/Export concorrentes, cancelamento, reinício, disco cheio e falhas de linker/staging. Manter uma máquina de estados e locks com recuperação previsível.

**F06.T03 — Atualização e recuperação.**
1. Preservar staging transacional, validação antes da promoção, rollback e retenção configurável que proteja o último binário funcional.
2. Unificar o fluxo de recompilar→estagiar→novo processo/reinício necessário, com estado claro para builds carregados e builds preparados. Oferecer modo offline somente se as dependências necessárias estiverem disponíveis, com diagnóstico preciso.

**Gate:** no-change não recompila a extensão, concorrência não promove duas versões conflitantes e falhas deixam o projeto recuperável. Instalação em projeto novo não exige editar manualmente caminhos do jogo original.

## F07 — Depuração nativa integrada

**F07.T01 — Provar o backend de debugger.**
1. Escolher/adaptar um backend nativo apropriado por plataforma e um protocolo entre ele e o dock; começar com uma prova em Linux usando símbolos de debug.
2. Resolver processo pertencente ao teste, módulos carregados, símbolos, caminhos originais/mirrors e coordenação de pause/continue, preservando os snapshots atuais como fallback.

**F07.T02 — Depurar Rust real, inclusive crates puras.**
1. Implementar breakpoints, stepping, call stacks, threads, scopes e visualização de structs/enums/containers sem exigir macros do bridge em bibliotecas puras.
2. Integrar watches/leitura de variáveis e diagnóstico de panic; tratar avaliação que executa código como recurso separado com comportamento explícito. Registrar limites de otimização, inlining e símbolos ausentes.

**F07.T03 — Coordenar engine, workers e interface.**
1. Cobrir callbacks, helpers, workers e limites async sem apresentar uma stack suspensa como uma stack nativa contínua.
2. Testar desconexão, parada/saída do jogo, novo build/processo e reattach sem travar o editor nem usar handles de instâncias antigas.

**Gate:** um desenvolvedor depura código Rust autoral e crates independentes pelo fluxo integrado, com capacidades e limites por plataforma. Snapshots explícitos deixam de ser a única forma de inspecionar locals; nenhum teste pode anunciar avaliação arbitrária sem backend correspondente.

## F08 — Segurança e desempenho representativos

**F08.T01 — Campanhas de integridade.**
1. Ampliar stress/fault injection de ownership, filas, reentrada, graphs, workers, shutdown, import e ativação; usar seeds e traces reproduzíveis.
2. Aplicar ferramentas de análise/sanitização onde tecnicamente compatíveis; componentes Rust puros podem ter testes adicionais isolados. Toda falha encontrada vira uma regressão mínima.

**F08.T02 — Medir o custo completo.**
1. Criar fixtures de cálculo, IA/HFSM sintética, muitas instâncias, alterações de nós, sinais, Resources e workers; manter a lógica equivalente em GDScript, sem usar o jogo do usuário como laboratório.
2. Separar cálculo Rust, dispatch, conversões/Variant, API Godot, alocações e agendamento; medir debug/release, CPUs diferentes, média/mediana/p95/p99 e frame time. Estabelecer budgets por workload/hardware, sem promessa universal de 0,5 µs ou FPS.

**F08.T03 — Decidir o futuro do batching.**
1. Comparar individual/batch em workloads reais e verificar ordem, prioridades, pause flags, thread groups e mutações durante iteração, incluindo scripts de outras linguagens.
2. Otimizar somente gargalos medidos. Promover batching apenas se houver benefício reproduzível e contrato de equivalência/diferenças comprovado; se não houver, mantê-lo experimental ou retirar a opção de forma versionada.

**Gate:** ganhos reproduzíveis sem mudanças silenciosas de comportamento; regressões relevantes bloqueiam release. O modo individual não depende do sucesso de uma otimização experimental.

## F09 — Qualificar plataformas e exportação

**F09.T01 — Desktop.**
1. Preparar runners/toolchains fixados para Windows e macOS; qualificar cada arquitetura anunciada, além de Linux x86_64. Não confundir cross-compilation com execução no alvo.
2. Repetir instalação, editor renderizado, build/upgrade/rollback, debugger e jogo exportado debug/release em máquinas sem o ambiente de desenvolvimento do projeto original.

**F09.T02 — Mobile.**
1. Validar Android ARM64 em aparelho real, com emulator companion como teste adicional. iOS está fora do escopo por decisão do usuário; não é tarefa pendente nem requisito de conclusão.
2. Cobrir ABI/SDK, empacotamento/assinatura, carregamento, pause/resume, tarefas, persistência e execução sem ferramentas desktop. Registrar explicitamente aparelhos/OS testados.

**F09.T03 — Exportação que não oculta falhas.**
1. Verificar bibliotecas corretas por target/configuração e impedir que falha Rust resulte em artefato apresentado como pronto. Investigar o gate no fluxo GUI; o hook atual não comprova cancelamento nativo do export.
2. Testar GUI e wrapper CLI separadamente, conteúdo do pacote, símbolos e bibliotecas ausentes. Onde a API GUI não oferecer bloqueio, resolver o fluxo público/upstream antes de declarar paridade desse caminho; não esconder a limitação com logs de sucesso.

**Gate:** cada combinação anunciada instala e executa o aplicativo exportado no seu alvo real, com evidência do candidato. Plataformas não testadas continuam sem selo de suporte; Web segue R2.

## F10 — Release estável e manutenção

**F10.T01 — Fechar os requisitos de produção.**
1. Exigir zero lacunas obrigatórias abertas para o perfil da release; revisar diferenças intencionais e bugs upstream sem converter ausência de suporte em aprovação.
2. Executar uma campanha de aceitação por usuários/projetos independentes: instalar→criar os dois tipos de Rust→usar biblioteca→cena/Resource→debug→exportar→upgrade/rollback.

**F10.T02 — Automatizar aprovação e publicação.**
1. Estender o gate atual por plataforma, ligando política, versões, source hash, evidências, baseline e conteúdo dos pacotes; missing/fail/stale continuam bloqueando.
2. Publicar artifacts imutáveis, hashes, evidências, changelog e migrações. Separar testes rápidos, integração e campanhas de release sem remover verificações obrigatórias para aprovar uma release.

**F10.T03 — Sustentar o contrato após 1.0.**
1. Publicar guias de instalação, autoria, bibliotecas Cargo, editor, debugger, workers, exportação, migração e troubleshooting, com exemplos executáveis.
2. Definir compatibilidade de API e rotina para novas versões de Godot/Rust/bindings: inventariar diferenças, adaptar, repetir matriz e só então ampliar suporte. “Definitiva” significa uma base mantida e verificável, não compatibilidade automática com engines futuras.

**Gate final:** requisitos abaixo atendidos para cada perfil anunciado; documentação e evidências correspondem exatamente ao que foi distribuído.

## Trilhas avançadas

### R1 — Troca de código nativo sem reiniciar

**R1.T01 — Arquitetura e prova:** manter host registrado na Godot estável; isolar bibliotecas de comportamento com ABI explicitamente versionada. Não atravessar o limite de unload com layout Rust instável, vtables, closures, futures ou alocações cuja destruição dependa de código descarregado.

**R1.T02 — Estado e quiescência:** definir snapshot/migração, IDs/handles, alocação/liberação, contenção de panic e validação do candidato; impedir troca enquanto callbacks/tarefas/referências ainda possam executar código antigo.

**R1.T03 — Falha e rollback:** simular incompatibilidade, migração falha e jobs ativos; preservar versão antiga até a promoção comprovada. Mudança de classes registradas/layout/host pode continuar exigindo reinício; fallback por processo permanece obrigatório.

**Gate:** prova repetida de continuidade de estado e ausência de execução em código descarregado. Se não puder ser comprovada, a trilha permanece experimental e o fluxo suportado segue por reinício. Não é pré-requisito para uma integração nativa estável com Rust.

### R2 — Web

**R2.T01 — Viabilidade versionada:** construir uma prova com a engine/bindings alvo e a configuração Wasm apropriada. O [guia upstream](https://godot-rust.github.io/book/toolchain/export-web.html) declara esse suporte experimental; sua existência não comprova compatibilidade deste plug-in.

**R2.T02 — Adaptar o runtime:** separar ferramentas desktop do jogo exportado, tratar filesystem/carregamento/threads e oferecer os caminhos permitidos no navegador. Não transportar o modelo de DLL desktop por suposição.

**R2.T03 — Qualificar:** rodar aplicações exportadas em navegadores e modos de threading anunciados, incluindo cancelamento/shutdown, persistência e empacotamento. Publicar perfil próprio; só declarar suporte após a campanha.

**Gate:** execução real no navegador com as capacidades declaradas. Enquanto pendente, não anunciar cobertura de todas as plataformas Godot.

## Definição objetiva de conclusão

O objetivo principal está atendido, por perfil suportado, quando:

- Todas as linhas obrigatórias do inventário Godot-alvo estão implementadas, testadas e rastreadas; bloqueios permanecentes não estão mascarados.
- Um projeto independente usa ambos os tipos de `.rs` e crates próprias sem caminhos/arquivos do jogo original nem edição manual de código gerado.
- Editor, runtime, cenas/Resources, Inspector, chamadas/sinais, Cargo e debugger funcionam nos fluxos declarados, com falha/recuperação previsíveis.
- Ownership e threads respeitam Rust e a engine; os testes não encontram callbacks/resultados entregues a instâncias inválidas nos cenários cobertos.
- Exportação funciona no alvo anunciado, sem depender da máquina original e sem promover falhas de build.
- Segurança, latências e budgets possuem evidência reproduzível; não há promessa de ganho de performance para todo workload.
- Pacotes são auditados, atualizáveis e vinculados ao código/CI/evidência; a documentação lista capacidades e diferenças reais.

Isso autoriza a declaração de **integração nativa estável e completa para a versão/plataforma/contrato anunciados**. Paridade de todas as plataformas exige os respectivos gates. Hot reload arbitrário, semântica idêntica entre linguagens e suporte automático a versões futuras não são consequências dessa declaração.

## Como executar cada task

1. Selecionar um ID, por exemplo `F02.T01`, e suas linhas da matriz; registrar comportamento atual, resultado esperado e escopo.
2. Preservar rollback dos arquivos autorais existentes; implementar no plug-in e em fixtures independentes, sem alterar o jogo.
3. Acrescentar a verificação que diferencia o comportamento novo do anterior; atualizar contrato e documentação na mesma entrega.
4. Rodar os testes relevantes e a campanha do perfil antes de promover um candidato. Guardar versões, hashes, logs e resultado; uma mudança gera nova evidência.
5. Marcar a task como validada somente após seu gate; publicar limitação ou bloqueio quando não passou. Estimar esforço após F01, sobretudo para debugger, threading e R1/R2, sem prometer datas de pesquisa.

## Referências e contratos existentes

- [Roadmap e estado resumido](ROADMAP.md).
- [Qualificação Linux](LINUX_QUALIFICATION.md) e [política atual](../ci/linux-release-policy.json).
- [Confiabilidade P0–P5](RELIABILITY_PLAN.md), [runtime/workers](SAFETY_WORKERS_CALLBACKS.md) e [Inspector/debugger](INSPECTOR_DEBUGGER.md).
- [Tipos de arquivos](RUST_FILE_TYPES.md), [contratos portáveis](PORTABLE_PLUGIN.md), [exportação](EXPORTING.md) e [performance](PERFORMANCE.md).
- [ScriptLanguageExtension — Godot 4.7](https://docs.godotengine.org/en/4.7/classes/class_scriptlanguageextension.html) e [ScriptExtension — Godot 4.7](https://docs.godotengine.org/en/4.7/classes/class_scriptextension.html): referências para o inventário, confirmado contra a API fixada no build.
- [Exportação Web — godot-rust](https://godot-rust.github.io/book/toolchain/export-web.html): referência de viabilidade, não evidência de suporte do plug-in.

Implementação e procedimentos F06–F08: [Cargo, debugger e métricas](ITERATION_AND_DEBUGGING.md). Batching continua experimental; ASan/TSan/Miri e backends fora de Linux não são declarados como qualificados.

Execução F09–F10: [qualificação por plataforma, exportação protegida e aceitação de release](RELEASE_ACCEPTANCE.md). Implementar o gate não aprova uma release estável; relatórios parciais de alvos anunciados, instalação Android recusada e lacunas obrigatórias continuam bloqueadores explícitos. iOS foi retirado do escopo e não bloqueia esta entrega.

## Continuação de contratos — desenvolvimento 0.1.12

O bloco descrito em [CONTRACT_COMPLETION.md](CONTRACT_COMPLETION.md) implementa serviços de linguagem, fontes embutidas em containers texto, operações LSP transacionais para módulos puros e a plataforma pública Rust (transactional) no diálogo de exportação. Acrescenta provas individuais verificáveis por contrato. Ainda há limites obrigatórios de ABI, concorrência, reentrância, ciclos, fontes somente binárias e movimentação de adapters via LSP. Implementação parcial e campanhas aprovadas não equivalem à conclusão de F09/F10. A fonte nova precisa de nova qualificação em cada alvo; o único telefone disponível é um Poco C65 e não há ambiente Apple local.

## Escopo ativo após a qualificação Linux/Android

Decisão do usuário: iOS fora do plano. Na sequência recente de quatro etapas, **3 — exportação protegida** e **4 — Android físico** estão concluídas na baseline `9cb3ebbad32fd7065260e43e13ddfa6ab4b8d08b`. O trabalho ativo passa a ser **1 — completar contratos** e **2 — produzir provas individuais**. Consulte [o backlog focado](CONTRACT_FOCUS.md).

A baseline passou na campanha Linux completa e no Poco C65/Android 15, em debug e release. Os artefatos e relatórios dessa revisão permanecem imutáveis. Esta atualização é de planejamento/política e não transfere automaticamente a qualificação para novos commits. Exportação/Android continuam como regressões das próximas releases, sem reabrir a implementação dessas etapas. Novas declarações de suporte a Windows/macOS exigem evidência própria; sua ampliação não é o foco deste bloco.
