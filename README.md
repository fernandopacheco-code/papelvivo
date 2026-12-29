# PapelVivo

Estúdio local de stop motion digital. O PapelVivo transforma uma história escrita num arquivo de roteiro em Markdown numa animação quadro a quadro, sem redesenhar os personagens.

## Objetivo

Produzir animações ilustradas de histórias bíblicas para crianças e famílias, feitas por uma pessoa só, num computador caseiro, com tudo rodando localmente.

O problema que o projeto resolve: modelos de vídeo e de imagem redesenham o personagem a cada quadro. O rosto muda, a mão deforma, a identidade se perde. Stop motion de verdade funciona ao contrário: é o mesmo boneco em todas as fotos, movido um pouco de cada vez.

O PapelVivo aplica esse princípio ao desenho digital:

1. Cada cena tem uma imagem base pintada e um prato, que é a mesma cena sem os personagens.
2. Cada personagem é recortado uma única vez e dividido em partes pelas juntas do corpo: cabeça, tronco, braços, antebraços, pernas.
3. O roteiro manda nas poses com um vocabulário fechado de movimentos, por exemplo `cabeca.giro +3` ou `braco_dir.ombro -10`.
4. O motor monta cada pose movendo os pixels originais das partes sobre o prato. O personagem nunca é gerado de novo, então o rosto é o mesmo do primeiro ao último quadro.
5. As poses entram numa fila com revisão e aprovação, sequência por sequência, e o filme é exportado em vídeo vertical com a narração do autor.

## Como funciona

- O episódio entra como um arquivo Markdown de roteiro, num contrato próprio: cenas, sequências, poses, cadência (ones, twos, threes) e duração. O que manda no tempo é o arquivo, não um limite do programa.
- Uma tela de conferência valida o roteiro contra as imagens do projeto antes de qualquer geração.
- O estado de cada projeto fica num banco SQLite próprio: fila de poses, tentativas, aprovações e refações. Refazer uma pose invalida só ela e as seguintes da mesma sequência.
- O esqueleto de cada personagem é lido por visão computacional (SDPose) e o recorte é feito por matting local (ISNet). Tudo roda na máquina do usuário, com a GPU dele.
- A exportação monta cada cena e o filme completo com ffmpeg, com acabamento de papel, grão e a narração mixada no filme inteiro.

## Estado do projeto

Em desenvolvimento ativo. O núcleo (roteiro, conferência, fila, estado) está pronto e testado. Um primeiro motor de poses por repintura com difusão foi construído, medido e rejeitado: ele preservava o fundo, mas não entregava o gesto e alterava o rosto. O motor geométrico de partes, descrito no objetivo acima, está em implementação. O documento de arquitetura em `docs/` ainda descreve o plano original, incluindo o motor rejeitado, e será atualizado quando o motor novo passar na prova de pose. A árvore também guarda código do estúdio anterior, baseado em modelos de vídeo, mantido como referência.

## Estrutura

- `run.py` e `iniciar.bat`: entrada do programa.
- `app/`: servidor local, roteiro, fila, estado, motor de poses, matting, esqueleto e exportação.
- `static/`: a interface do estúdio.
- `tests/`: testes do roteiro, do estado e da lógica de poses.
- `docs/`: a arquitetura completa do sistema.
- `LEIA-ME-INSTALACAO.md`: como instalar e rodar.

## Requisitos

Windows, Python e ffmpeg. A parte de visão computacional usa um ComfyUI local com os modelos indicados na arquitetura. Os dados de cada história (imagens, roteiros e narração) ficam fora deste repositório, na máquina do autor.

## Licença

MIT. Veja [LICENSE](LICENSE).
