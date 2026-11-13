# Próximos blocos de integração Rust

A prioridade continua sendo o plugin reutilizável. Jogos são consumidores; bibliotecas Cargo do usuário e fontes próprias devem ser preservadas. iOS permanece fora do escopo. A baseline qualificada e seus pacotes não são substituídos por resultados de outra revisão.

## 1. Operações sobre arquivos com identidade Godot

O perfil opcional `contracts-v2` expõe o atualizador nativo de dependências. O plugin prepara cópias em um projeto temporário contendo somente código de controle do fornecedor. A engine atualiza os formatos nativos; o plugin verifica dependências e publica fontes, UIDs e dependentes usando snapshots de bytes, journal e o mesmo lock do build. Undo restaura bytes originais, inclusive arquivos comprimidos; conflitos retêm o journal e os arquivos externos.

O formato de journal é separado e sua recuperação também é chamada pelo início normal do build/editor. Um marcador compatível com a pasta antiga faz builders anteriores recusarem uma transação pendente em um downgrade, em vez de ignorarem uma publicação incompleta. O perfil oficial mantém as recusas anteriores para arquivos anexados/UIDs. O perfil v1 continua separado e reproduzível.

Limites deste incremento:

- Moves um a um, sem substituir destinos existentes; fontes precisam estar salvas.
- Dependentes `.tscn`/`.tres` formato 3 e `.scn`/`.res` formato 6, incluindo compressão; nenhuma conversão antiga por load/resave.
- Snapshots totais limitados a 8 MiB; 256 dependentes, catálogo de 8192 arquivos, retenção de 64 journals / 32 MiB.
- Exclusão nativa de adapters/UIDs, moves encadeados/cíclicos, autoloads e outros loaders dependentes continuam recusados.
- Operações sobre arquivos permanecem **parciais** no inventário até esses fluxos restantes estarem implementados e comprovados. O teste positivo de um move não aprova os outros casos.

Antes de ampliar esse suporte: separar preparação assíncrona/cancelável do commit curto (a preparação atual desta ação explícita é síncrona e limitada); completar atualização transacional de Project Settings/autoloads, excluir somente com análise explícita de referências e atualizar cada loader dependente com seu próprio contrato. Cobrir cancelamento, falha de staging/publicação, restart no meio da operação, undo/redo e edição externa.

## 2. Ownership e chamadas nativas com buffers

Restam 23 interfaces de ponteiros: 12 consultas de espaço de física, quatro callbacks de servidores de física, três de áudio, um de MovieWriter e três de texto. Um endereço inteiro recebido por Variant não prova a origem, o comprimento ou o lifetime de um buffer.

Sequência: consultas de física com contextos emprestados tipados e origem nativa comprovada; demais callbacks de física; áudio com estado próprio `Send` e sem referências de editor na thread de mixagem; MovieWriter com limites de amostras; texto com armazenamento de glifos cuja duração cubra o uso pela engine. Cada interface só sai de bloqueada após invocação real, teste de limites, cancelamento/shutdown e prova individual. Os caminhos gerais de scripts não devem aceitar ponteiros como slices seguros.

## 3. Agendamento e persistência

Projetar behavior/contexto próprios para thread groups e criação em background, sem mover `Rc` ou owners exclusivos entre threads. Preservar o caminho principal e o fallback individual. Reentrância precisa de um contrato explícito de estado compartilhado compatível com empréstimos Rust; não pode criar aliases mutáveis para imitar outra linguagem.

Persistência de ciclos precisa de reconstrução de grafo com identidade ou correção específica da engine/formato, incluindo GDScript e Rust no teste comparativo. Testar root/back-reference, arrays/dicionários, duplicação, ciclos compartilhados e liberação explícita. Não confundir salvar sem erro com round-trip correto.

## 4. Provas e distribuição

Ampliar as provas individuais dos protocolos já implementados: criação/liberação, métodos, notificações, propriedades, reflexão e refcount, depois callbacks de GUI/física/animação/sinais. Só eventos efetivamente observados qualificam um ID; presença de código não é evidência. Não introduzir contadores permanentes nos callbacks quentes.

Congelar commit/ZIP e repetir regressões em projetos descartáveis. Os perfis oficial, v1 e v2 mantêm provas distintas de engine, patch e binário. Qualificação integral Linux, exports correspondentes e regressão Android precedem qualquer ampliação de suporte declarado. Os perfis modificados ainda não têm templates de exportação qualificados; o guard de exportação permanece. Batching continua experimental e código nativo atualizado exige novo processo.

Veja [matriz](SCRIPT_CONTRACT_MATRIX.md), [perfil opcional](CUSTOM_ENGINE_PROFILE.md), [conclusão de contratos](CONTRACT_COMPLETION.md) e [aceitação de release](RELEASE_ACCEPTANCE.md).
