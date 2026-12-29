# PapelVivo Stop Motion — arquitetura e workflow de pose

A história é dado: nenhum título, personagem ou cena de uma história real entra no código.
O exemplo de roteiro mais abaixo é uma história inventada só para mostrar o formato.

Data: 2026-12-29.
Base lida: `e:\PapelVivoNovo` (servidor em `127.0.0.1:8771`) e `E:\ComfyUI_windows_portable`.
Dados existentes em `E:\PapelVivo\dados` (biblioteca, `estado.json`, `fila.json`, brutos, thumbs) permanecem. A reforma acrescenta pastas. Não apaga nada.

## Decisões que este documento trava

1. A cadeia de poses mora no aplicativo. Cada chamada ao ComfyUI gera uma pose. O nó Story Frame Generator (ComfyUI-ZFRNodes) fica como referência de formato, não como motor: a revisão, a regeneração a partir de uma pose e a retomada precisam ver cada pose.
2. Identidade e fundo não dependem de seed fixa nem de img2img do quadro inteiro. A pose anterior fornece o esqueleto e o recorte do personagem que entra no sampler. A imagem-mestra alimenta o IP-Adapter. A colagem é em cima do prato da cena (o cenário sem o personagem que anda), nunca em cima da pose anterior: colar na pose anterior deixa o membro velho no lugar de onde ele saiu. O VAE reescreve tudo o que entra nele, mesmo na CPU. O prato não entra no sampler.
3. Um ControlNet por grafo: OpenPose. Na RX 7600 de 8 GB, dois ControlNets no mesmo grafo estouram.
4. O checkpoint de pose é SD 1.5. Nesta instalação só existem modelos de vídeo (LTX 2B e Wan 2.1 Fun InP 1.3B). SDXL, Flux e Qwen-Image ficam fora do grafo padrão: não cabem juntos de OpenPose e IP-Adapter em 8 GB com o VAE na CPU.
5. Contêiner travado em 24 fps. Omissão em twos: 2 quadros por pose, 12 poses por segundo. Threes continua válido quando a sequência declara. Hold não duplica arquivo. Acento usa 4 a 6 quadros. Respiro usa 8 ou 12. Easing é o espaçamento escrito no roteiro. Interpolação (RIFE/FILM) não entra no passe de montagem. Cem segundos só de movimento em twos são 1200 poses; com respiros, uma história de 100 s cabe nas 700 a 1000.
6. Cada projeto tem o seu `estado.sqlite` (`synchronous=FULL`, `journal_mode=WAL`, `busy_timeout` 5 s). O ComfyUI recebe um job por vez. A trava de instância única passa para `E:\PapelVivo\dados\instancia.lock` (`msvcrt`), mais o bind em `127.0.0.1:8771`. As duas pastas de código deixam de poder subir juntas: hoje cada uma trava só o próprio diretório e as duas disputam a porta e os mesmos dados.
7. Upscale e textura de papel acontecem na exportação, fora do ComfyUI. Real-ESRGAN ncnn-vulkan (Vulkan, sem passar pelo ROCm) e um ffmpeg. UltraSharp fica de fora (licença CC BY-NC-SA).

## Método

Referência de movimento: *A Fuga das Galinhas* (Aardman). Stop motion quadro a quadro de verdade: cada pose é uma imagem parada feita de propósito, montada em sequência. Não há interpolação e não há modelo de vídeo gerando movimento entre quadros. O pipeline é esse e não muda.

Todo personagem que tem sequência numa cena se move nessa cena, conforme a tabela do roteiro. Nenhum fica congelado enquanto a cena acontece. Pose que não gera (`igual`, inclusive a pose 0) é sustentação do quadro, não é personagem omitido.

Cada pose é uma imagem final. Pose ruim se refaz sozinha, sem mudar o estado das outras e sem refazer a cena inteira. A prova da cena 01 só vale com cada personagem dessa cena se movendo pelas poses da tabela dele: o Fernando acena, vira a cabeça e pisca, e a ovelha pasta. A ovelha sozinha não fecha a prova.

## O que esta máquina tem hoje

Conferido no disco, não presumido:

- Nativos do ComfyUI, usados pelo grafo: `ControlNetApplyAdvanced`, `ImageCrop`, `DifferentialDiffusion`, `GrowMask`, `FeatherMask`, `ImageCompositeMasked`, `KSampler`, `VAEEncode`, `VAEDecode`, `SaveImage`.
- `custom_nodes` só tem o exemplo. IP-Adapter e o extrator de pose (controlnet_aux) precisam ser instalados antes do modo de prova.
- Pastas vazias de verdade: `models/controlnet`, `models/upscale_models`, `models/background_removal`. Não há checkpoint SD 1.5.
- O motor já sobe com `--cpu-vae`, `--reserve-vram`, `--preview-method latent2rgb`, prioridade baixa e `PYTORCH_HIP_ALLOC_CONF=expandable_segments:True`. Isso permanece.
- O binário do Real-ESRGAN ncnn-vulkan não aparece no código do PapelVivo. O modo de prova exige o caminho configurado em disco E:. Sem o arquivo, a exportação recusa, com a mensagem do caminho esperado.

Peças a colocar em E: antes da primeira pose real (o aplicativo não baixa nada):

| Peça | Onde |
| --- | --- |
| Checkpoint SD 1.5 de ilustração, um arquivo, nome livre | `ComfyUI\models\checkpoints\` |
| ControlNet OpenPose SD 1.5 (`control_v11p_sd15_openpose`) | `ComfyUI\models\controlnet\` |
| IP-Adapter Plus SD 1.5 e o CLIP Vision que ele exige | pastas que o nó IP-Adapter documenta, sob `models\` |
| SDPose-OOD nativo, `sdpose_wholebody_fp16.safetensors` (1,92 GB) | `ComfyUI\models\checkpoints\` |
| `ComfyUI_IPAdapter_plus` | `ComfyUI\custom_nodes\` |
| `realesrgan-ncnn-vulkan.exe` | `E:\PapelVivo\ferramentas\realesrgan-ncnn-vulkan\` |
| ONNX de matting leve, para rodar na CPU | `E:\PapelVivo\ferramentas\matting\` |

FaceID e InsightFace não entram. O IP-Adapter é o Plus, peso na imagem-mestra de corpo inteiro.

O extrator de pose é o nó nativo SDPose-OOD (o blueprint "Image to Pose Map (SDPose-OOD)" já está nesta instalação; o peso não está). Ele lê desenho e papel melhor do que DWPose ou OpenPose clássico, que foram medidos em foto real. `comfyui_controlnet_aux` não entra. SDPose e o gerador não ficam residentes juntos: extrai, descarrega, gera.

SDPose estima corpo humanoide. Personagem cuja confiança fique abaixo do limiar não segue para o ControlNet: um esqueleto ruim seria obedecido. A pose para em `erro` com a linha "esqueleto sem confiança". Isso é limite do método, não um conserto por texto.

Se o IP-Adapter não carregar neste ROCm, o modo de prova registra a falha e para. Não há troca silenciosa de grafo.

---

# 1. Arquitetura

## Módulos

Oito módulos. Os nomes são os do pedido. Ao lado, o arquivo que passa a ser dono disso.

| Módulo | Arquivo | Função |
| --- | --- | --- |
| Projetos | `app/projetos.py` (novo) | Criar, abrir, arquivar, remover. Uma pasta por história. Não mistura com outra. |
| Importador de roteiro | `app/roteiro.py` (novo) | Lê o `.md`, valida, produz o plano, devolve a conferência. Campo ambíguo ou faltando vira erro com arquivo e linha. Não completa lacuna. |
| Motor de poses | `app/workflow.py` + `app/esqueleto.py` (novo) + `app/comfy.py` | Monta o grafo de uma pose, executa, grava a pose com origem, seed, keypoints e máscara. |
| Fila e estados | `app/fila.py` | SQLite, um trabalhador, lease, retomada. |
| Revisão | `static/` + rotas em `app/server.py` | Tira de filme da cena, aprovar sequência, aprovar cena, refazer uma pose, ajustar o texto da sequência. |
| Verificador de risco | `app/risco.py` | Antes de enfileirar. Avisa. Não bloqueia sozinho. Risco alto pede confirmação, como hoje. |
| Montagem | `app/pos.py` | Upscale ncnn-vulkan, ffmpeg, MP4 por cena e MP4 da história, narração pronta. |
| Vigia e segurança | `run.py` + `app/motor.py` | Instância única, fechar a janela mata servidor e ComfyUI, vigia por atividade real. |

`app/workflow_wan.py` sai do caminho de execução. O arquivo pode permanecer no disco até o aceite da limpeza; o servidor novo não o importa.

`app/biblioteca.py` deixa de ser o índice das histórias novas. Continua no código só para não quebrar uma leitura eventual da biblioteca antiga. A tela nova não lista `dados\biblioteca` como projeto de pose.

## Pastas e dados

```
E:\PapelVivo\dados\
  biblioteca\                 legado, intocado
  estado.json                 legado, intocado
  fila.json                   legado, intocado
  brutos\  thumbs\            legado
  logs\                       logs do motor continuam aqui
  motor.sqlite                fila e estados novos
  ferramentas\                realesrgan-ncnn-vulkan, matting
  projetos\
    <id>\
      roteiro.md              cópia fiel do arquivo do usuário
      plano.json              o que o importador entendeu
      projeto.json            título, estilo, caminhos, arquivado
      personagens\
        <slug>.png            imagem-mestra
        <slug>.txt            descrição visual, uma cópia do roteiro
      bases\
        cena-01.png
      esqueletos\
        c01-s01-p001.json     keypoints depois do deslocamento
        c01-s01-p001.pose.png desenho OpenPose enviado ao ControlNet
      mascaras\
        c01-s00.png           máscara da base, uma por cena
        c01-s01-p001.png      máscara usada nesta pose
      poses\
        c01-s01-p000.png      pose 0, cópia da base, sem sampler
        c01-s01-p001.png
        c01-s01-p001.json     origem, seed, prompt_id, deslocamento
      tentativas\
        c01-s01-p001-seed123.png
      textura\
        papel.png             folha única do projeto
      audio\
        narracao.wav          opcional, gravada fora do app
      export\
        cena-01.mp4
        historia.mp4
```

`<id>` é o slug do título, único na pasta `projetos`. Colisão ganha sufixo numérico. O slug não carrega conteúdo de cena.

Nome de pose: `cNN-sNN-pNNN`. Pose 0 de cada sequência que abre a cena é a base. Sequência seguinte na mesma cena continua a cadeia: a pose 0 dela é a última pose da sequência anterior, por referência de arquivo, sem segunda cópia gerada.

`plano.json` e `projeto.json` gravam com arquivo temporário, `flush`, `os.fsync` e `os.replace`.

### SQLite (`estado.sqlite` dentro do projeto)

Um arquivo por projeto, apagado junto com a pasta. `journal_mode=WAL` para a tela ler enquanto o trabalhador grava. `synchronous=FULL` para o corte de energia não deixar a fila pela metade. `busy_timeout` de 5 segundos. Uma thread é a única escritora. A interface lê por outra conexão. A GPU continua sendo uma: só um projeto tem job `gerando` em toda a máquina.

O passo do estado grava e retoma. O trabalhador desse passo só escreve o sqlite: não chama o ComfyUI e não puxa geração. Regravar o roteiro apaga o plano e este sqlite, para o estado não sobreviver a um roteiro que já mudou.

Tabelas:

- `projeto` — id, pasta, titulo, arquivado, roteiro_mtime
- `cena` — projeto, numero, titulo, estado, risco_mao, duracao_s, total_poses
- `sequencia` — cena, numero, personagem, estado, cadencia, ciclo, repeticoes
- `pose` — id estável, sequencia, indice, parent_id, deslocamento, quadros, seed, arquivo, estado, prompt_id
- `job` — pose_id, estado, lease_ate, tentativas, erro

Estados de cena e de sequência, os que o usuário vê: `nova`, `na_fila`, `gerando`, `revisao`, `pronta`, `erro`.

Estados de pose, de máquina: `nova`, `na_fila`, `gerando`, `gerada`, `invalida`, `erro`. Pose não tem aprovação própria. Aprovar a sequência cobre as poses `gerada` dela.

Transições legais:

- Importar um plano válido cria tudo em `nova`.
- Enfileirar uma cena põe a primeira pose útil em `na_fila` e a cena em `na_fila`.
- O trabalhador faz `na_fila` → `gerando` com lease de 20 minutos, grava, e só então chama o ComfyUI.
- Sucesso da pose: `gerada`. A seguinte da cadeia entra em `na_fila`.
- Falha: pose `erro`, sequência e cena `erro`. A fila para nessa cena até o usuário mandar de novo.
- Última pose da sequência gerada: sequência vai a `revisao` e o trabalhador para. A sequência seguinte só entra em `na_fila` quando esta está `pronta`. Gerar a cena inteira antes da revisão gastaria a cauda depois da primeira pose ruim. Revisar não usa a GPU; mesmo assim a cena seguinte não gera enquanto esta sequência espera, porque uma refação fura a fila.
- Aprovar sequência: `revisao` → `pronta`. Só se todas as poses dela estão `gerada`.
- Aprovar cena: todas as sequências `pronta`.
- Refazer a pose K: se o PNG existir, uma cópia vai para `tentativas\` com a seed no nome. O PNG antigo fica até a substituta existir. K volta a `na_fila` com seed nova e o texto "vai ser refeita". As outras poses não mudam de estado. A sequência de K deixa de estar pronta porque essa pose voltou ao trabalho. O resto das imagens da cena permanece.

Retomada ao abrir o aplicativo:

- Job `gerando` com lease vencido, ou processo recém-aberto: a pose volta a `na_fila`. O ComfyUI não garante imagem pela metade. Arquivo truncado é apagado.
- `na_fila` continua.
- `gerada`, `revisao` e `pronta` não são refeitas.
- `invalida` não nasce de uma refação. Se uma linha antiga estiver `invalida`, a abertura devolve essa pose a `na_fila`.

Ciclo de caminhada: as poses do ciclo são geradas uma vez. A linha do tempo (`quadros` repetidos no plano) aponta para os mesmos arquivos. Repetir o ciclo não cria pose nova.

## Contrato do Markdown

Um arquivo por história. UTF-8. O importador exige os rótulos abaixo, nesta ordem. Rótulo desconhecido é erro na linha. Rótulo obrigatório ausente é erro na seção. Número que não fecha com a conta do importador é erro: o aplicativo mostra o valor escrito e o valor contado, e não grava o plano.

O texto livre (`momento`, `acao`, descrição do personagem) é para a conferência humana. O sampler não recebe esse texto. O sampler recebe o estilo do cabeçalho mais a frase fixa do deslocamento, tirada de uma tabela genérica (`cabeca.giro +10` vira uma frase curta de giro de cabeça). Assim o roteiro não empurra um gesto largo por prosa.

### Cabeçalho

```markdown
# Titulo da historia

- estilo_visual: descricao curta para a pessoa
- prompt_estilo: frase em ingles, estavel, do visual do projeto
- negativo: frase opcional; se faltar, vale o negativo tecnico padrao
- duracao_alvo_s: numero
- fps: 24
- cadencia_padrao: threes
- acabamento: papel
- fibras: 0.035
- grao: 0.015
- blend: 0.12
- textura: texturas/papel.png
- narracao: audio/narracao.wav
- regras: uma frase do projeto
```

Obrigatórios: título, `prompt_estilo`, `duracao_alvo_s`, `fps` (só 24), `cadencia_padrao` (`threes` ou `twos`), `acabamento` (`papel` ou `nenhum`).
`textura` e `narracao` são opcionais. Sem `textura`, a montagem gera uma folha de fibras a partir de `fibras`, `grao` e `blend` e a reutiliza o projeto inteiro. Sem `narracao`, o MP4 da história sai mudo. O aplicativo não grava nem sintetiza voz.

`duracao_alvo_s` tem de ser igual à soma dos quadros de todas as cenas dividida por 24, com tolerância de um quadro.

### Personagens

```markdown
## Personagens

- Nara: mulher adulta, casaco de papel azul, cabelo curto escuro, sapatos escuros
  - mestre: personagens/nara.png
```

Cada personagem tem descrição, `corpo` (`humanoide` ou `outro`) e `mestre`. O arquivo da mestre tem de existir ao lado do roteiro no momento da conferência. Personagem sem imagem-mestra, ou sem `corpo`, é erro.

`humanoide` usa o esqueleto (SDPose, ControlNet OpenPose, vocabulário de articulações). Confiança baixa para a pose em erro. O aplicativo não inventa osso.

`outro` (animal, objeto com vida) não chama o SDPose e não recebe ControlNet. O movimento é só o que a linha declara: `desloca +X +Y` em pixels do prato, cada eixo de −24 a +24, ou `gira +N` do recorte inteiro, N de −10 a +10. Fora desses dois tokens, a linha é erro: "este deslocamento inventaria uma pose". O caminho é img2img mascarado em cadeia, denoise no máximo 0,35, em cima do recorte já deslocado no prato. A sequência fica com risco alto e pede confirmação antes da fila. O IP-Adapter, quando carrega, usa a mestre só para aparência.

### Cena

```markdown
## Cena 1 — Titulo

- momento: uma frase do ponto da historia
- base: bases/cena-01.png
- prato: bases/cena-01-prato.png
- acao: uma frase do que a cena faz
```

`base` e `prato` são obrigatórios e os arquivos têm de existir. A base é a pose 0, com o personagem. O prato é o mesmo enquadramento sem o personagem que anda. O aplicativo não fabrica o prato. A cena 1 usa o número 1, sem buraco na numeração. Fora da silhueta do personagem, base e prato podem diferir só nesse personagem; o resto é o cenário.

### Sequência

```markdown
### Sequencia 1.1 — Nome do gesto

- personagem: Nara
- cadencia: threes
- ciclo: nenhum
- repeticoes: 1

| pose | deslocamento | quadros |
| --- | --- | --- |
| 1 | cabeca.giro +10 | 3 |
| 2 | igual | 6 |
```

Um personagem por sequência, e esse nome tem de estar no cabeçalho.
`cadencia` pode omitir e herdar a padrão.
`ciclo` é `nenhum` ou um nome de ciclo genérico (`caminhada`). Ciclo não é história: é uma tabela de deslocamentos de esqueleto em `app/ciclos/caminhada.json`.
`repeticoes` é 1 quando não há ciclo. Com ciclo, as linhas da tabela são um ciclo e a linha do tempo repete essa lista N vezes.
Não há teto de poses, de cenas nem de duração. Se o arquivo trouxer 2.000 poses, o vídeo é maior e a fila é maior: o importador não trunca, não recusa e não avisa isso como erro. Ele só confere se a conta escrita fecha.

`quadros` omisso usa o passo da cadência (2 em twos, 3 em threes). Esse padrão, o acento e o respiro só valem onde a célula de quadros está vazia. Número escrito na linha vale como está, seja 2, 7 ou 100. Acento de 4 a 6 sem um sinal de vida (`palpebra` ou `respiracao`) nos 12 quadros seguintes é aviso, não erro e não recusa.

Vocabulário do deslocamento. Qualquer outro token é erro na linha:

| Token | Significado |
| --- | --- |
| `igual` | não gera; repete o PNG anterior pelos quadros |
| `cabeca.giro +N` / `-N` | graus, um passo |
| `cabeca.inclina +N` | graus |
| `tronco.giro +N` | graus |
| `braco_esq.ombro +N`, `braco_esq.cotovelo +N` | idem braço direito |
| `perna_esq.quadril +N`, `perna_esq.joelho +N` | idem perna direita |
| `palpebra.fecha`, `palpebra.abre` | sinal de vida |
| `respiracao +N` | N de 1 a 8, sobe o tórax |
| `ciclo.caminhada PASSO` | PASSO é 1..8, usa a tabela genérica |

N é inteiro de −15 a +15. Fora dessa faixa o campo é erro de "gesto amplo demais": o importador não quebra a pose em duas. A pessoa divide a linha.

A pose 0 não aparece na tabela. Ela é a `base` da cena na primeira sequência, ou a última pose da sequência anterior.

### Fecho da cena

```markdown
- duracao_s: 1.125
- total_poses: 5
- risco_mao: baixo
```

`duracao_s` = soma dos quadros / 24.
`total_poses` = linhas que geram imagem nova (exclui `igual` e exclui a pose 0).
`risco_mao` é `baixo`, `medio` ou `alto`, e tem de ser igual ao nível que o verificador calcula. Divergência é erro de conferência.

### Fecho do arquivo

```markdown
## Resumo

| cena | titulo | poses | segundos | risco_mao |
| --- | --- | --- | --- | --- |
| 1 | Titulo | 5 | 1.125 | baixo |

- duracao_total_s: 1.125
- total_poses: 5
```

A tabela e os totais têm de bater com a soma das cenas.

### Exemplo curto (história inventada)

Só formato. Não é projeto do aplicativo.

```markdown
# O Banco da Praca

- estilo_visual: papel recortado, luz de dia, fundo de praca pintado
- prompt_estilo: cut paper stop motion, matte paper, daylight, painted park backdrop
- duracao_alvo_s: 2.0
- fps: 24
- cadencia_padrao: twos
- acabamento: papel
- fibras: 0.035
- grao: 0.015
- blend: 0.12
- regras: um gesto pequeno por pose; os pes nao saem do chao fora do ciclo

## Personagens

- Nara: mulher adulta, casaco de papel azul, cabelo curto escuro
  - corpo: humanoide
  - mestre: personagens/nara.png

## Cena 1 — Olha o relogio da praca

- momento: Nara esta sentada e leva o olhar ao relogio
- base: bases/cena-01.png
- prato: bases/cena-01-prato.png
- acao: a cabeca gira em tres passos e ela pisca

### Sequencia 1.1 — Giro de cabeca

- personagem: Nara
- ciclo: nenhum
- repeticoes: 1

| pose | deslocamento | quadros |
| --- | --- | --- |
| 0 | igual | 6 |
| 1 | cabeca.giro +10 | 2 |
| 2 | cabeca.giro +10 | 2 |
| 3 | cabeca.giro +10 | 2 |
| 4 | igual | 8 |
| 5 | palpebra.fecha | 2 |
| 6 | palpebra.abre | 2 |

- duracao_s: 1.0
- total_poses: 5
- risco_mao: baixo

## Cena 2 — Um passo para o coreto

- momento: Nara se levanta do banco e da tres ciclos curtos de passo
- base: bases/cena-02.png
- prato: bases/cena-02-prato.png
- acao: caminhada contida, bracos perto do corpo

### Sequencia 2.1 — Passo curto

- personagem: Nara
- ciclo: caminhada
- repeticoes: 3

| pose | deslocamento | quadros |
| --- | --- | --- |
| 1 | ciclo.caminhada 1 | 2 |
| 2 | ciclo.caminhada 2 | 2 |
| 3 | ciclo.caminhada 3 | 2 |
| 4 | ciclo.caminhada 4 | 2 |

- duracao_s: 1.0
- total_poses: 4
- risco_mao: medio

## Resumo

| cena | titulo | poses | segundos | risco_mao |
| --- | --- | --- | --- | --- |
| 1 | Olha o relogio da praca | 5 | 1.0 | baixo |
| 2 | Um passo para o coreto | 4 | 1.0 | medio |

- duracao_total_s: 2.0
- total_poses: 9
```

A cena 1 lista a pose 0 (`igual`) para o estabelecimento ficar visível. O importador não a soma em `total_poses`. A cena 2 gera 4 arquivos e a linha do tempo repete o ciclo 3 vezes: 12 exibições, 24 quadros, 1 segundo. Os números do exemplo fecham. Duração-alvo divergente da soma é erro de conferência, com a linha apontada.

A cena 2 gera 4 poses e a linha do tempo as repete 3 vezes: 12 exibições, 4 arquivos, 24 quadros, 1 segundo. `total_poses` conta arquivo gerado, não exibição. A conferência mostra as duas contas ("4 poses, 12 exibições").

## Fluxo da pessoa

1. Abre o aplicativo. Uma instância. A lista mostra os projetos de `dados\projetos`. Arquivar tira da lista principal. Remover pede confirmação e apaga só a pasta daquele projeto.
2. Cria o projeto: título. A pasta nasce com `roteiro.md` vazio no contrato, e as pastas `bases`, `personagens`, `audio`.
3. Coloca as imagens-mestre, as imagens-base e, se quiser, a narração e a textura. Insere o `.md` (substitui o `roteiro.md` do projeto).
4. Conferência, antes de qualquer fila. A tela mostra cenas, sequências, poses, exibições de ciclo, segundos, totais e o risco calculado. Erro de campo aponta arquivo e linha. Sem erro, o botão Guardar plano aparece. Ele grava o plano e não põe nada na fila. Aviso de risco alto pede confirmação e não altera o roteiro.
5. Gerar. Uma pose por vez. A fila mostra a pose, a etapa do ComfyUI e o passo do sampler quando o WebSocket manda. No fim da sequência o trabalhador para.
6. Revisar a cena: player fixo e uma tira por sequência (a selecionada em tamanho de leitura, as outras mais baixas), scroll horizontal, sem paginar pose a pose. O play usa a cadência real, com o hold de cada pose. Aprovar a sequência libera a próxima. Marcar uma pose para refazer mantém a imagem, com o texto "vai ser refeita", e devolve só essa pose à fila. As outras poses ficam como estão. O texto do ajuste fica preso à pose, numa linha, opcional.
7. Montar e exportar. Por cena, ou a história inteira. Upscale, textura, MP4. A narração entra só no MP4 da história. O aplicativo confere duração e número de quadros com ffprobe.

Telas: lista de projetos; projeto aberto (cenas e totais); cena aberta (sequências e tira); fila com progresso real. Português. Fundo branco, tinta `#161616`, uma cor de acento `#9A3B2F` só no playhead da tira. Risco e refação são palavra, na mesma tinta. Sem gradiente, sem brilho, sem roxo, sem emoji, sem selo, sem cor por estado.

Atalhos na cena: Espaço toca e pausa; setas mudam a pose; A aprova a sequência; C aprova a cena quando todas as sequências estão prontas; R marca a pose sob o cursor para refazer; V alterna a pose anterior por cima (comparação). Não há nota, estrela nem comentário obrigatório.

## Verificador de risco

Roda na conferência e de novo ao enfileirar. Três padrões, calculados do plano, não de palavra solta:

| Padrão | Quando | Nível |
| --- | --- | --- |
| Mão livre no ar em destaque | `braco_*.ombro` positivo acumula, na sequência, o pulso acima do ombro no esqueleto | alto |
| Mais de um personagem em movimento no mesmo intervalo | duas sequências da mesma cena com personagens diferentes e quadros sobrepostos | alto, e é erro de estrutura: a segunda sequência só pode começar depois da primeira |
| Gesto amplo demais para uma pose | qualquer N com valor absoluto acima de 15, ou mais de uma articulação grande na mesma linha | alto |
| Personagem `outro` | a sequência inteira, pelo caminho sem esqueleto | alto, sempre |

Risco da cena = o maior entre as suas sequências. `medio` é perna ou braço em movimento com N até 15, sem o pulso acima do ombro. `baixo` é cabeça, pálpebra, respiração, `igual`.

O nível escrito no fecho da cena tem de coincidir. Personagens parados no quadro não geram o segundo padrão: parado não é sequência.

## Vigia

Lento e morto são sinais diferentes. Um relógio único não decide.

| Sinal | Leitura |
| --- | --- |
| WebSocket com `progress` ou `executing` | vivo |
| Processo existe, porta 8188 aberta, e o CPU da árvore do motor sobe | vivo, mesmo com log e WebSocket mudos por 45 s a 2 min. Timeout de `/system_stats` no meio do decode na CPU não é morte: o GIL atrasa o HTTP |
| Processo sumiu, ou a porta 8188 fechou | morto |
| Fora de uma pose: três `/system_stats` seguidos falhos, com processo e porta já conferidos | motor ocioso morto. Durante a pose, esta regra não corre |
| Resposta de `POST /prompt` com erro ou `node_errors` | esta pose é `erro` na hora; a fila não espera |
| `GET /history/{prompt_id}` com `status.completed == true` e `status_str == success`, e o arquivo de `outputs` copiado por `GET /view` para `poses\` | fim do job. `execution_success` no WebSocket só acorda essa consulta. Arquivo aparecido em `output\` antes disso é lixo |
| 15 minutos de parede numa pose | fusível: `POST /interrupt`, pose `erro`. O fusível não é o teste de vida |

`queue_remaining` não encerra job.

O WebSocket abre antes do `POST /prompt`, com um `client_id` por sessão do trabalhador.

Fechar a janela do Chrome (perfil `app-profile`) encerra o servidor e o processo do ComfyUI que o app subiu. Pose que estava `gerando` fica para a retomada tratar como lease vencido.

Instância única: `msvcrt.locking` em `E:\PapelVivo\dados\instancia.lock`. Porta 8771. Segundo lançamento só foca a janela. Não usar arquivo de PID como trava. O processo do ComfyUI sobe dentro de um Job Object do Windows com `KILL_ON_JOB_CLOSE`, para o filho morrer junto se o servidor cair. Antes de matar o motor, a pose `gerando` volta a `na_fila` e o sqlite recebe o commit.

Antes de cada pose, `GET /system_stats` precisa mostrar `--cpu-vae` em `system.argv`. Sem o flag, a pose não começa.

## Montagem

ffmpeg por subprocesso, no executável já procurado por `app/pos.py`. Sem MoviePy, sem ffmpeg-python.

Por cena:

1. Lista ffconcat. Cada pose vira `duration` = quadros / 24. A última imagem entra duas vezes e o comando leva `-t` com a duração certa da cena, porque o demuxer concat ignora a duração da última entrada.
2. Filtro: `fps=24`, escala para cobrir 1080×1920 e corte ao centro (as bases já devem ser 9:16; distorcer está fora).
3. Se o acabamento é papel, `overlay` da folha única com a opacidade `blend`. A folha não muda de quadro.
4. libx264, yuv420p, crf 18, preset `faster` com modo leve e `medium` sem ele, `+faststart`, sem áudio. Todas as cenas com os mesmos parâmetros, para o concat final poder usar `-c copy`.

O prato, se ainda não for 1080×1920, sobe uma vez (Lanczos) e fica em `export\prato-1080.png`. Cada pose cola o personagem nesse prato. O Real-ESRGAN ncnn-vulkan, se o binário existir, sobe só o recorte do personagem, 4×, e o Lanczos desce esse recorte ao tamanho da caixa no prato, antes da colagem. O cenário não passa de novo pelo upscale: o campo receptivo do ESRGAN mudaria o fundo perto do corpo a cada pose. Sem o binário, o recorte sobe só com Lanczos. UltraSharp continua de fora. A fila de geração não espera esse passo; ele é da exportação.

História inteira: concat demuxer com `-c copy` dos MP4 das cenas. A narração, se houver, entra nesse mux: `apad` até o fim do vídeo, `loudnorm` em duas passadas medido a −14 LUFS e −1 dBTP, 48 kHz, AAC. Áudio mais longo que o vídeo é cortado no fim do vídeo e a tela avisa o tanto cortado. `-shortest` não é usado.

Depois de cada MP4, ffprobe confere largura 1080, altura 1920, fps 24, duração e número de quadros. Saída 0 do ffmpeg sem essa conferência não conta como sucesso.

## O que muda no código atual

| Arquivo | Mudança |
| --- | --- |
| `run.py` | A trava muda de `papelvivo.lock` ao lado do código para `E:\PapelVivo\dados\instancia.lock`. Mantém porta, janela `--app` e vigia do perfil do Chrome. Passa a encerrar o motor de pose. Não apaga `dados` legado. |
| `app/config.py` | Acrescenta `projetos_dir`, caminho do sqlite, caminho do realesrgan, nome do checkpoint SD 1.5, nome do ControlNet, peso padrão do IP-Adapter. `vae_cpu` continua verdadeiro e fora da interface. Saem da trilha nova `receita_padrao` de vídeo e o atalho `--highvram`. |
| `app/server.py` | Rotas novas: projetos, importar roteiro, conferência, enfileirar cena, aprovar sequência, aprovar cena, refazer pose, ajustar texto, exportar. Mantém ping, heartbeat, token, origem local. As rotas `/api/animar*` de vídeo deixam de ser chamadas pela tela nova. |
| `app/projetos.py` | Novo. CRUD de pastas. |
| `app/roteiro.py` | Novo. Parser e validador do contrato. |
| `app/esqueleto.py` | Novo. Lê o JSON do SDPose, aplica o deslocamento numérico, desenha o PNG OpenPose sem dedo quando a confiança falha, calcula a caixa do recorte. |
| `app/fila.py` | Troca a fila JSON de cenas de vídeo pela fila SQLite de poses. Conserva um trabalhador, pausa, e o cuidado de não derrubar a thread por erro de disco. |
| `app/motor.py` | Conserva o lançamento (`--cpu-vae`, reserve-vram, threads, prioridade) e passa a exigir `--cpu-vae` no `argv` de `/system_stats`. `pecas_faltando` passa a cobrar checkpoint de imagem, SDPose, ControlNet e IP-Adapter, em vez de `ltx-video-2b`. A vigia deixa de usar só `geracao_inatividade_s` como morte. O processo filho entra num Job Object. |
| `app/comfy.py` | Abre o WebSocket antes do `/prompt`. Propaga `node_errors`. O fim do job é `GET /history/{id}` com `status.completed` e a cópia por `GET /view`. Continua um job por vez. |
| `app/workflow.py` | O grafo LTX sai. Entra o grafo de uma pose, seção 2. |
| `app/workflow_wan.py` | Fora do import. |
| `app/estilos.py` | O estilo de vídeo embutido deixa de alimentar geração. O visual vem do `prompt_estilo` do roteiro. |
| `app/risco.py` | As regras passam a ser as três da tabela. Somem exemplos de uma história específica. Continua aviso, com confirmação no alto. |
| `app/biblioteca.py` | Fora da tela nova. Arquivo permanece para o legado. |
| `app/pos.py` | `processar` de vídeo bruto vira montagem de stills, upscale, papel, narração e conferência ffprobe. `achar_ffmpeg` fica. |
| `static/index.html`, `app.js`, `style.css` | As quatro telas, no visual descrito. |
| `config.json` | Ganha as chaves novas. `dados_dir` segue `E:\PapelVivo\dados`. |

Ordem sugerida depois do aceite, cada passo utilizável sozinho:

1. Contrato, importador e tela de conferência, sem GPU.
2. SQLite, estados e retomada, com trabalhador falso.
3. Uma pose real no projeto de prova, com o teste de pixel fora da máscara.
4. Cadeia, refação e tira de filme.
5. Exportação ffmpeg com ffprobe.
6. Risco e vigia em camadas.

## Modo de prova (só depois do código)

Projeto `prova-banco`, com o roteiro do exemplo (2,0 s), duas bases, dois pratos e uma imagem-mestra fornecidos pela pessoa (a pose 0 não é gerada e o prato não é inventado). O aceite do modo de prova é:

- a conferência mostra 2 cenas, 9 poses geráveis, 2,0 s, e recusa o arquivo se uma linha for apagada;
- a pose 1 da cena 1 nasce do recorte, e um teste compara os pixels fora da máscara dilatada com o prato: diferença zero;
- refazer essa pose marca as posteriores da cena como inválidas e não mexe na cena 2;
- fechar e abrir o aplicativo no meio da cena 2 continua do job interrompido;
- o MP4 da cena passa no ffprobe (1080×1920, 24 fps, quadro a quadro com a soma dos `quadros`).

---

# 2. Workflow de pose no ComfyUI

Um prompt, uma pose. Dois passes separados quando falta dado, nunca dois modelos grandes residentes.

## Passe A — ler o esqueleto (só se a pose anterior ainda não tem JSON)

Nó nativo SDPose-OOD, blueprint já presente, peso a instalar. Um personagem. Sai o mapa e o JSON de keypoints em `esqueletos\`. Confiança abaixo do limiar do nó: não há passe B. Mão só é desenhada se a confiança da mão passar no limiar; senão grava-se o pulso e os dedos não entram no desenho. Dedo inventado pelo pré-processador seria obedecido pelo ControlNet.

O passe A termina e o modelo descarrega antes do passe B. Os dois não ficam residentes. Com `--cpu-vae`, o encode desse passe vai para a CPU e demora mais. Isso é lento, não falha.

A pose 0 não é gerada. O passe A lê a base uma vez por cena, no início, e lê a última pose quando a cadeia continua.

## Entre A e B — o aplicativo, sem GPU

1. Copia os keypoints da pose anterior.
2. Aplica o deslocamento da linha. Graus viram rotação do osso em torno da articulação pai. Comprimento do osso fica o da pose anterior. Isso é o que impede o membro de crescer.
3. Desenha `*.pose.png` no padrão de cores OpenPose (corpo), fundo preto.
4. Caixa do recorte: união da silhueta anterior com a caixa do esqueleto novo, folga de 15%, lados múltiplos de 8, no máximo 512×768. Serve só para dizer onde o sampler pode pintar. Não serve de alfa da colagem: a máscara velha não cobre o braço no lugar novo.
5. Coordenadas gravadas no JSON da pose (`x`, `y`, `w`, `h`).

O alfa da pose nova sai depois do sampler, num matting em CPU só do recorte decodificado, com o modelo descarregado. BiRefNet na GPU junto do checkpoint não cabe, e a pasta `background_removal` está vazia. Se o matting da prova grudar no cabelo ou no casaco, um passe GPU de BiRefNet entra separado, descarregado antes e depois do sampler.

## Passe B — gerar a pose

Nós, na ordem em que o grafo liga. Nomes nativos são os `class_type` desta instalação. O único custom node do grafo é o IP-Adapter.

| # | Nó | Entrada que importa |
| --- | --- | --- |
| 1 | `CheckpointLoaderSimple` | checkpoint SD 1.5 do `config.json` |
| 2 | `CLIPTextEncode` | positivo: `prompt_estilo` do roteiro + frase do deslocamento |
| 3 | `CLIPTextEncode` | negativo: o do roteiro, ou o padrão técnico de mãos e membro extra |
| 4 | `IPAdapterModelLoader` + `CLIPVisionLoader` + `IPAdapterAdvanced` | imagem = mestre do personagem; weight 0,70; weight_type linear; start 0; end 1 |
| 5 | `LoadImage` | prato da cena (destino da colagem; não entra no VAE) |
| 6 | `LoadImage` | PNG do esqueleto |
| 7 | `LoadImage` | recorte da pose anterior (o que o sampler vê) |
| 8 | `ImageCrop` | recorte da pose anterior, x y w h da caixa |
| 9 | `LoadImage` | máscara frouxa dessa caixa, só para limitar o denoise |
| 10 | `GrowMask` | expande 8 px dentro do recorte |
| 11 | `FeatherMask` | borda de 8 px |
| 12 | `ControlNetLoader` | OpenPose SD 1.5 |
| 13 | `ControlNetApplyAdvanced` | imagem = esqueleto; strength 1,0; start_percent 0,0; end_percent 0,70 |
| 14 | `DifferentialDiffusion` | model, strength 1,0 |
| 15 | `VAEEncode` | só o recorte |
| 16 | `SetLatentNoiseMask` | máscara com feather |
| 17 | `KSampler` | ver tabela de parâmetros |
| 18 | `VAEDecode` | o flag `--cpu-vae` do processo já força CPU; o nó não pede GPU |
| 19 | `ImageCompositeMasked` | destination = prato; source = recorte decodificado já com alfa do matting novo; x, y da caixa |
| 20 | `SaveImage` | prefixo único da pose; o app copia o arquivo para `poses\` e só então marca `gerada` |

Não entra segundo ControlNet. Não entra VAEDecodeTiled: o recorte cabe, e o tiled não muda o fato de o VAE estar na CPU. Não entra upscale neste grafo.

### Parâmetros e o motivo nesta placa

| Parâmetro | Valor | Motivo |
| --- | --- | --- |
| ControlNet strength | 1,0 | O esqueleto é o gesto pedido. Strength menor deixa o texto reinventar o braço. |
| ControlNet start_percent | 0,0 | O gesto entra desde o primeiro passo. |
| ControlNet end_percent | 0,70; 0,85 se `risco_mao` é alto | Faixa 0,60–0,85. Soltar antes do fim deixa o recorte casar com a textura do papel em volta. Com mão em risco, o controle fica até mais perto do fim. |
| IP-Adapter weight | 0,70 | Faixa 0,60–0,80. A imagem é a mestre do personagem, nunca a pose anterior, para o desvio de rosto não acumular na cadeia. |
| denoise | 0,40 de partida; 0,35 se todos os \|N\| ≤ 5 | A prova testa 0,30, 0,35, 0,40 e 0,45 na mesma seed e fica no menor em que o membro se move. Não passa de 0,45: nessa altura as fontes já descrevem rosto distorcido. Se o gesto não apareceu, a linha do roteiro é que se divide. O 0,87 do exemplo oficial do ComfyUI não se usa. |
| steps | 20 | Ponto de partida da prova, ainda não travado por medição nesta placa. Imagem parada, não vídeo. A prova compara 15 e 20 numa pose e grava o escolhido no config. |
| cfg | 6,5 | Ponto de partida SD 1.5 para a prova, do mesmo modo. |
| sampler / scheduler | `dpmpp_2m` / `karras` | Ponto de partida da prova. |
| recorte | 512×768, lados múltiplos de 8 | Resolução de trabalho do SD 1.5 com VAE na CPU e batch 1. O quadro 1080×1920 não entra no sampler. Se 512×768 estourar com ControlNet e IP-Adapter juntos, a prova desce o lado maior para 512 e grava no config. |
| batch | 1 | Uma pose, uma máscara, um lease. |
| seed | nova a cada tentativa, gravada no JSON da pose | Seed fixa não segura identidade. A identidade é mestre + esqueleto + colagem. A seed serve para repetir aquela tentativa. |

O fundo fica pixel a pixel porque o prato não entra no `VAEEncode`. O `ImageCompositeMasked` cola o personagem novo em cima do prato. Fora da máscara dilatada, a diferença contra o prato tem de ser zero. A faixa do feather é a única mistura. Colar em cima da pose anterior falha esse teste: o membro velho continua no cenário. Denoise baixo no quadro inteiro também falha: o VAE reescreve o que decodifica.

`DifferentialDiffusion` na borda macia evita o corte seco do recorte sem deixar o sampler andar no fundo: a máscara fora do feather é zero, e zero não é região de denoise.

### O que o grafo não faz

- Não gera a pose 0.
- Não lê o parágrafo `acao` como prompt.
- Não encadeia o IP-Adapter na pose anterior.
- Não manda 1080×1920 ao KSampler.
- Não aplica grão de papel aqui. Grão no sampler ferveria entre poses. A folha é uma só, na montagem.
- Não interpola movimento.
- Não carrega LTX nem Wan.

### Memória da RX 7600

Ordem que cabe em 8 GB com 16 GB de RAM e o Windows em uso:

1. Passe A acaba e libera.
2. Matting, se precisar, acaba e libera. Na CPU, nem ocupa a placa.
3. Passe B, humanoide: um checkpoint SD 1.5, um ControlNet, um IP-Adapter, VAE na CPU, `--reserve-vram` 1,0 (1,2 no modo leve), batch 1, recorte 512×768. Personagem `outro` tira o ControlNet e o SDPose dessa conta.
4. Prioridade abaixo do normal, como o `motor.py` já faz, para a máquina continuar utilizável.
5. `--highvram` não é ligado. Esse flag era do modelo de vídeo destilado.

O modo leve continua existindo: reserve-vram 1,2, prioridade idle, ffmpeg com menos threads. Não reduz a qualidade da pose; reduz a pressa com que a placa e o disco disputam com o uso do Windows.

## Caminho sem esqueleto (`corpo: outro`)

1. O aplicativo desloca ou gira o recorte anterior no prato, em pixels, pelo número da linha. Isso não usa a GPU.
2. O sampler vê só esse recorte, com denoise 0,30 a 0,35, máscara da silhueta nova, IP-Adapter na mestre se o nó carregou. Sem ControlNet, sem SDPose, sem frase de gesto novo.
3. A colagem volta para o prato. Fora da máscara dilatada, diferença zero contra o prato, o mesmo teste do caminho humanoide.
4. A sequência entra na revisão já marcada risco alto.

Os dois caminhos param quando o roteiro pede um movimento que não está no vocabulário. Nenhum completa a pose por conta própria.

## Aceite

Omissão em twos e o caminho duplo de corpo estão gravados. Código ainda não foi escrito. O próximo passo, depois de um sim neste documento, é a ordem da seção "O que muda no código atual": contrato e conferência primeiro, sem GPU.
