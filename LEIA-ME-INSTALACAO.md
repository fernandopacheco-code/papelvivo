# PapelVivo NOVO — instalação ao lado do atual

Este pacote é o PapelVivo refeito (base do app atual + correções
F1–F25 da auditoria + as três novidades: verificador de risco de
comando, tentativas com seed e portão de qualidade com revisão).
Ele instala numa pasta NOVA e lê os MESMOS dados do app atual:
nenhuma história, bruto ou estado se perde.

## Instalação (5 minutos)

1. Crie a pasta `E:\PapelVivoNovo`.
2. Copie TODO o conteúdo deste pacote para dentro dela
   (`run.py`, `iniciar.bat`, `config.json`, `app\`, `static\`).
   NÃO copie a pasta `dados` nem a pasta `app-profile` do app
   antigo: os dados são lidos no lugar e o perfil é próprio.
3. Troque o `config.json` pelo conteúdo de `config.exemplo.json`
   (que já vem neste pacote). As duas chaves que fazem o
   compartilhamento são:
   - `"dados_dir": "E:\\PapelVivo\\dados"` — daqui o app deriva
     sozinho `estado.json`, `brutos`, `thumbs`, `logs` e `estilos`.
   - `"biblioteca_dir": "E:\\PapelVivo\\dados\\biblioteca"` — as
     histórias (ovelha, dracma, filho) moram aqui.
   As outras chaves do exemplo mantêm o comportamento atual:
   `saida_dir` na pasta Vídeos editados da Área de Trabalho,
   `comfy_dir` no ComfyUI portátil, `app_port` 8771 (não mude:
   o `run.py` abre a janela nesse endereço).
   - Alternativa: copiar o `config.json` de `E:\PapelVivo` (ele
     guarda as preferências de receita/estilo escolhidas na tela)
     e só acrescentar as duas chaves de caminho acima.
4. Crie um atalho na Área de Trabalho para
   `E:\PapelVivoNovo\iniciar.bat`.

## Regra de convivência (importante)

- Os dois apps usam a MESMA porta (8771) e os MESMOS dados.
  Nunca abra os dois ao mesmo tempo: feche o PapelVivo antigo
  (a janela do app) antes de abrir o novo, e vice-versa.
- O app novo tem perfil de janela próprio
  (`E:\PapelVivoNovo\app-profile`) e trava de instância própria,
  então ele não briga com o perfil do antigo — a porta é o único
  ponto de conflito.
- O decode do VAE na CPU (proteção da VRAM da RX 7600) continua:
  é padrão do código, não depende de configuração.

## Primeira abertura — o que conferir

1. As 3 histórias aparecem na prateleira com os mesmos status de
   antes (o `estado.json` é o mesmo arquivo).
2. A cena 01 da Ovelha continua "pronta" e o vídeo dela toca no
   monitor do inspetor.
3. A faixa de revisão NÃO aparece (ninguém aguardando revisão).
4. O selo do motor responde (parado/adotado) como no app atual.
5. Teste rápido do verificador: abra o editor de comando da cena
   01 da Ovelha (comando original, do aceno amplo) — a caixa de
   risco mostra RISCO ALTO com os termos encontrados. Numa cena
   de comando contido, mostra RISCO MÉDIO ou BAIXO.

## O que mudou no uso

- **Geração terminou ≠ cena pronta.** A cena vai para
  "Aguardando revisão": o vídeo fica guardado em
  `dados\brutos\tentativas\<historia>\` e NADA vai para a pasta
  Vídeos editados ainda.
- **Revisão:** faixa âmbar no topo da tela (e painel no inspetor
  da cena) com 3 quadros do vídeo, a seed usada e três botões:
  - **Aprovar** — publica o vídeo em Vídeos editados e a cena
    vira "pronta".
  - **Nova tentativa** — gera de novo com outra seed; a tentativa
    anterior fica no histórico como rejeitada.
  - **Rejeitar** — descarta a tentativa (o arquivo fica no
    histórico); se já havia um vídeo aprovado antes, a cena
    volta a ser aquela "pronta" antiga.
- **Histórico de tentativas** no inspetor da cena: seed, data,
  veredito e os 3 quadros de cada tentativa.
- **Verificador de risco:** o editor de comando analisa o texto
  ao abrir e no botão "Verificar comando". Ele AVISA (nunca
  bloqueia): aceno amplo, braço levantado, mão perto da câmera,
  correr, pular, personagem que não está na imagem etc. Ao clicar
  ANIMAR com risco alto, o app pede uma confirmação extra antes
  de enfileirar.
