# Próximos blocos de integração Rust

A prioridade continua sendo o plugin reutilizável. Jogos são consumidores; bibliotecas Cargo do usuário e fontes próprias devem ser preservadas. iOS permanece fora do escopo. A baseline qualificada e seus pacotes não são substituídos por resultados de outra revisão.

## Retomada ativa — autorização mais recente

O usuário autorizou **1 — núcleo; 2 — interfaces nativas; 3 — multithreading;
4 — persistência/recursos/editor/defaults/estáticas**. A run dev.6 está em execução.
Há 15 interfaces dedicadas, três provas ABI novas e workflows parciais de thread
groups/grafos; os quatro blocos ainda têm pendências. Leia o
[handoff](HANDOFF_1_3.md) e o [contrato novo](NATIVE_ENDPOINTS.md).

As seções numeradas abaixo preservam a organização histórica do documento; não
são uma redefinição dos quatro blocos autorizados.

## 1. Operações sobre arquivos com identidade Godot

O perfil opcional `contracts-v2` expõe o atualizador nativo de dependências. O plugin prepara cópias em um projeto temporário contendo somente código de controle do fornecedor. A engine atualiza os formatos nativos; o plugin verifica dependências e publica fontes, UIDs e dependentes usando snapshots de bytes, journal e o mesmo lock do build. Undo restaura bytes originais, inclusive arquivos comprimidos; conflitos retêm o journal e os arquivos externos.

O formato de journal é separado e sua recuperação também é chamada pelo início normal do build/editor. Um marcador compatível com a pasta antiga faz builders anteriores recusarem uma transação pendente em um downgrade, em vez de ignorarem uma publicação incompleta. O perfil oficial mantém as recusas anteriores para arquivos anexados/UIDs. O perfil v1 continua separado e reproduzível.

O incremento `0.1.12-dev.4` executa os quatro passos do bloco de arquivos: preparação assíncrona cancelável, commit curto revalidado, operações ampliadas e testes de falhas/distribuição. O [contrato detalhado](WORKSPACE_TRANSACTIONS.md) registra o fluxo, os limites e os comandos de reprodução.

- Renomeações encadeadas e permutações preservam a identidade original dos scripts/UIDs.
- Exclusões de arquivos fechados são permitidas sem referências retidas nem instâncias Rust anexadas. Autoloads têm atualização transacional restrita aos valores declarados.
- Além dos quatro formatos nativos fixados, há adaptadores lexicais para referências GDScript, diretivas de pai Rust e includes de shader. Outros loaders e caminhos dinâmicos não são prometidos.
- Preparação não publica arquivos autorais e libera o lock de build durante staging. Cancelamento/shutdown e morte do editor retiram processos próprios; o commit revalida buffers, catálogo, UIDs, arquivos e Project Settings.
- Testes cobrem alterações concorrentes, escrita/rollback com falha, encerramentos abruptos sem finally, recuperação por novo processo, undo/redo, caches e identidades após rescan.

O inventário permanece parcial para operações gerais sobre recursos. São necessários testes próprios de escala/latência dos catálogos, fluxos de loaders adicionais quando solicitados e qualificação completa dos perfis antes de ampliar suporte de distribuição. Provas de uma revisão anterior não são atribuídas ao ZIP novo.

## 2. Ownership e chamadas nativas com buffers

O inventário tem 23 interfaces obrigatórias de ponteiros: 12 consultas de espaço de física, quatro callbacks de servidores de física, três de áudio, um de MovieWriter e três de texto. Um endereço inteiro recebido por Variant não prova a origem, o comprimento ou o lifetime de um buffer.

A dev.6 implementa as 12 consultas de espaços e as três interfaces de áudio por caminhos nativos dedicados. Restam quatro callbacks de PhysicsServer, MovieWriter e três retornos de glifos. A qualificação de cada nova fonte continua separada.

Sequência e critérios: consultas de física com contextos emprestados tipados e origem nativa comprovada; demais callbacks de física; áudio com estado próprio `Send` e sem referências de editor na thread de mixagem; MovieWriter com limites de amostras; texto com armazenamento de glifos cuja duração cubra o uso pela engine. Cada interface só sai de bloqueada após invocação real, teste de limites, cancelamento/shutdown e prova individual. Os caminhos gerais de scripts não devem aceitar ponteiros como slices seguros.

## 3. Agendamento e persistência

Projetar behavior/contexto próprios para thread groups e criação em background, sem mover `Rc` ou owners exclusivos entre threads. Preservar o caminho principal e o fallback individual. Reentrância precisa de um contrato explícito de estado compartilhado compatível com empréstimos Rust; não pode criar aliases mutáveis para imitar outra linguagem.

Persistência de ciclos precisa de reconstrução de grafo com identidade ou correção específica da engine/formato, incluindo GDScript e Rust no teste comparativo. Testar root/back-reference, arrays/dicionários, duplicação, ciclos compartilhados e liberação explícita. Não confundir salvar sem erro com round-trip correto.

## 4. Provas e distribuição

Ampliar as provas individuais dos protocolos já implementados: criação/liberação, métodos, notificações, propriedades, reflexão e refcount, depois callbacks de GUI/física/animação/sinais. Só eventos efetivamente observados qualificam um ID; presença de código não é evidência. Não introduzir contadores permanentes nos callbacks quentes.

Congelar commit/ZIP e repetir regressões em projetos descartáveis. Os perfis oficial, v1 e v2 mantêm provas distintas de engine, patch e binário. Qualificação integral Linux, exports correspondentes e regressão Android precedem qualquer ampliação de suporte declarado. Os perfis modificados ainda não têm templates de exportação qualificados; o guard de exportação permanece. Batching continua experimental e código nativo atualizado exige novo processo.

Veja [matriz](SCRIPT_CONTRACT_MATRIX.md), [perfil opcional](CUSTOM_ENGINE_PROFILE.md), [conclusão de contratos](CONTRACT_COMPLETION.md) e [aceitação de release](RELEASE_ACCEPTANCE.md).
