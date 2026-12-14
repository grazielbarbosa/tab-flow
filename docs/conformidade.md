# Conformidade — uso pessoal (issue #27)

Análise prática das regras que o tab-flow encosta hoje, com as decisões de
implementação que decorrem delas. **Não é parecer jurídico.** É o registro do
que foi verificado, do risco assumido conscientemente no uso pessoal e do que
precisa mudar antes de qualquer abertura para terceiros.

Escopo atual assumido em todo o documento: **um usuário, na própria máquina
(ou servidor pessoal), sem login de terceiros, sem redistribuir nada do que
baixa.** Se qualquer premissa dessa cair, reler a seção 5 antes de seguir.

Verificado em 2026-12-14:

- Termos de Uso do Cifra Club (Studio Sol): <https://www.cifraclub.com.br/aviso-legal.html>
- `robots.txt` do Cifra Club: <https://www.cifraclub.com.br/robots.txt>
- Termos de Serviço do YouTube, seção "Permissões e restrições" (cláusula de
  download citada na seção 2).

---

## 1. Scraping do Cifra Club

### O que as regras dizem

- **Termos de Uso, item 8(b):** o usuário se compromete a nunca "usar
  quaisquer métodos de prospecção ou métodos semelhantes de extração de
  dados". Ou seja: scraping **não é autorizado pelos termos**, mesmo sendo
  uma página pública e mesmo para uso pessoal. Não há exceção para "só uma
  cifra de vez em quando".
- **`robots.txt`:** para `User-Agent: *` bloqueia caminhos internos
  (`/api/`, `/cache/`, `/ajax/*.php`, `/templates/` etc.), mas **não bloqueia
  as páginas de cifra** (`/<artista>/<musica>/`). Robots é uma convenção de
  cortesia para robôs, não uma permissão — e não anula os termos. Ele só
  indica que a página da cifra não está na lista de "não entre aqui".
- **Conteúdo:** as cifras são postadas por usuários da plataforma (item 6 dos
  termos); a letra é obra dos compositores/editoras. O Cifra Club não pode
  licenciar o que não é dele, e o item 8(a) também veda violar direitos
  autorais de terceiros.

### Risco real no uso pessoal

Baixo, mas não zero: o risco prático é bloqueio de IP/conta e, em tese,
reclamação do Studio Sol ou de editora. O que mantém o risco baixo é o
volume ser o de uma pessoa usando o site — uma página por música que o
próprio usuário escolheu — e nada ser republicado. O risco cresce com
volume, automação em lote e redistribuição, não com a existência do parser.

### Decisões de implementação (valem já)

1. **Só URL que o usuário colou.** Nada de busca, listagem, sitemap ou
   varredura de artista. Uma requisição por música pedida, nunca em lote
   programado.
2. **User-Agent identificável** (já existe no scraper:
   `TabFlow/0.1 (uso pessoal; contato via repositorio do projeto)`).
   Não fingir ser navegador. Se o repositório virar público, trocar o
   contato por uma URL/e-mail real — quem quiser bloquear ou reclamar deve
   conseguir falar com o dono.
3. **Nunca acessar os caminhos do `robots.txt`** (`/api/`, `/ajax/`, etc.),
   mesmo que um dia pareçam atalho conveniente. Só a página HTML pública
   da cifra.
4. **Sem login, sem cookies, sem contornar paywall/PRO.** Se a página pedir
   autenticação ou vier bloqueada (403/429), o job falha com erro legível —
   não tentar de novo com outra identidade, proxy ou fingerprint.
5. **Cache agressivo** (proposta na seção 4): música já processada não é
   buscada de novo. Reprocessar usa o que já está no banco.
6. **Não redistribuir cifras.** O Doc gerado é pessoal (seção 3). Nada de
   endpoint público servindo cifra, exportação em massa ou "biblioteca
   compartilhada" com conteúdo raspado.
7. **Guardar a URL de origem** junto da música (já feito: `cifra_url`), para
   atribuição e para apagar/revisar uma música específica se houver pedido.

### Alternativa limpa, se um dia incomodar

Permitir colar o texto da cifra manualmente (ou importar arquivo próprio)
como entrada equivalente à URL. Isso elimina o scraping da equação sem
perder o produto — vale considerar como funcionalidade, não só como saída
jurídica.

---

## 2. Download do YouTube via yt-dlp

### O que as regras dizem

- **Termos do YouTube, "Permissões e restrições":** é proibido "acessar,
  reproduzir, fazer download, distribuir, transmitir, exibir, vender,
  licenciar, alterar, modificar ou usar de outra forma qualquer parte do
  Serviço ou qualquer Conteúdo, exceto: (a) se autorizado de forma expressa
  pelo Serviço; ou (b) mediante uma permissão prévia por escrito do YouTube
  e, se aplicável, dos respectivos detentores dos direitos". Download pelo
  yt-dlp **não** é autorizado pelo serviço. Os caminhos autorizados são o
  download offline do Premium (dentro do app, criptografado) e baixar os
  próprios vídeos pelo YouTube Studio/Takeout.
- A mesma seção proíbe acessar o serviço "usando qualquer meio automatizado
  (como robôs, botnets ou scrapers)" sem permissão por escrito e burlar
  recursos que restrinjam cópia.
- **"Uso pessoal" não muda os termos.** Os termos são um contrato com a
  plataforma; a finalidade privada pode pesar numa discussão de direito
  autoral, mas não cria a autorização que a cláusula exige. E o download
  offline do Premium não autoriza extrair o arquivo para processar fora do
  app.
- **Direito autoral (Lei 9.610/98):** a limitação do art. 46, II cobre
  reprodução "em um só exemplar de pequenos trechos" para uso privado e sem
  intuito de lucro. Uma música inteira não é "pequeno trecho" — não dá para
  apoiar o pipeline nessa exceção com conforto. Na prática, cópia privada
  sem distribuição raramente vira litígio no Brasil, mas é tolerância, não
  direito claro.

### Risco real no uso pessoal

O risco concreto é **da conta e do IP**: bloqueio temporário, exigência de
verificação ("confirme que você não é um robô") e, em abuso repetido,
suspensão. Por isso as decisões abaixo evitam os gatilhos clássicos:
volume, login automatizado e contorno de restrição.

### Decisões de implementação (valem já)

1. **Só URL que o usuário colou**, um vídeo por job, sem playlists, canais
   ou busca. Nada de baixar "para montar acervo".
2. **Sem cookies/login do usuário no yt-dlp.** Não passar
   `--cookies-from-browser` nem conta Google: além de expor a conta ao
   bloqueio, é o que transforma download anônimo em violação vinculada à
   identidade. Vídeo privado, com restrição de idade ou só para membros
   **falha** — não contornar.
3. **Áudio é insumo descartável, não acervo.** Baixa, separa stems,
   transcreve, e o bruto/stems expiram pela política de retenção (seção 3).
   O que fica é o derivado (tabs/MIDI/Doc), não a gravação.
4. **Nunca servir o áudio.** Nenhum endpoint, link de Drive ou arquivo
   estático expõe `raw/` ou `stems/`. Se um dia houver tela de "ouvir o
   stem", ela muda a natureza do risco — tratar como decisão nova, não
   como detalhe de UI.
5. **Não hospedar nem redistribuir** áudio, stems ou vídeo, nem em grupo
   fechado de WhatsApp/Drive compartilhado.
6. **Erro de bloqueio é erro final legível** ("o YouTube recusou o
   download"), sem retry agressivo, troca de IP ou rotação de identidade.
   Retry só o normal do Celery para falha de rede, com backoff.
7. **Caminho limpo futuro:** aceitar upload de arquivo de áudio do próprio
   usuário (gravação própria, arquivo comprado, ensaio da banda) como
   entrada equivalente à URL. Para conteúdo próprio/licenciado, o pipeline
   inteiro fica sem ressalva — e é a única forma de o recurso sobreviver a
   um produto público (seção 5).

---

## 3. Retenção de arquivos e o Doc pessoal

### Prazos adotados

Implementados em `src/app/services/retention.py` (plano de limpeza +
exclusão separada com confirmação; nada é apagado sem revisão do plano):

| Artefato | Prazo padrão | Por quê |
|---|---|---|
| `raw/` (áudio bruto) | **7 dias** | Cópia integral de gravação de terceiros; só serve para reprocessar sem baixar de novo. |
| `stems/` | **7 dias** | Derivado direto da gravação (vocal isolado é quase a obra); também é o que mais pesa em disco. |
| `midi/` | **90 dias** | Derivado pequeno; permite regerar MusicXML/tabs sem refazer a transcrição. |
| `output/` (MusicXML/tabs) | **manter** | É o produto do trabalho do usuário. |
| `cifra-cache/` | **30 dias** | HTML raspado guardado só para não buscar de novo (seção 4). |
| desconhecido | **nunca apagar** | Limpeza automática não toca no que não reconhece. |

Configurável por ambiente: `TABFLOW_RETENTION_RAW_DAYS`,
`TABFLOW_RETENTION_STEMS_DAYS`, `TABFLOW_RETENTION_MIDI_DAYS`,
`TABFLOW_RETENTION_OUTPUT_DAYS`, `TABFLOW_RETENTION_CIFRA_CACHE_DAYS`
(valor `never` = manter). Quem quiser risco menor pode pôr raw/stems em
`1` ou até `0` (expira assim que o job termina e a limpeza roda) — o custo
é rebaixar a música se precisar reprocessar.

**Operação:** rodar a limpeza semanalmente (cron ou Celery beat), sempre
gerando o plano e registrando em log o que foi apagado e quanto liberou.
Antes da primeira execução real, rodar só o plano e conferir a lista.

**Backups:** backup do `storage_root` inteiro anula a retenção na prática.
Se houver backup, excluir `raw/` e `stems/` dele (ou aceitar que o prazo
real é o do backup). O banco (metadados + seções da cifra) e `output/` são
o que vale backup.

### Letras e cifras no Google Doc

- O Doc contém letra integral + acordes: é reprodução de obra protegida,
  ainda que montada para estudo pessoal. Manter **privado**: sem link
  público ("qualquer pessoa com o link"), sem publicar na web, sem
  compartilhar com lista grande.
- Compartilhar com a equipe de louvor para ensaio/culto já é distribuição
  para terceiros — comum na prática das igrejas, mas é outro patamar de
  exposição, e a execução pública no culto envolve licenciamento próprio
  da igreja (ECAD/editoras; no exterior, CCLI é o modelo conhecido). O
  tab-flow não resolve isso: quem decide compartilhar é o usuário, sabendo
  que a ferramenta não licencia nada.
- O `.mxl` no Drive segue a mesma regra: privado, sem link público.
- Se uma música for removida a pedido de titular, apagar Doc, `.mxl`,
  linha no banco e artefatos locais — a URL de origem guardada (seção 1)
  é o que permite localizar tudo.

---

## 4. Proposta: rate-limit e cache do scraper

Não implementado nesta issue (o scraper não foi editado). Desenho concreto
para quando for:

### Cache (a maior redução de requisições)

1. **Cache por URL normalizada** (sem query/fragmento, host canônico):
   antes de buscar, procurar `Track` com a mesma `cifra_url` e
   `cifra_sections` preenchido. Achou → reusa, zero requisição. Isso já é
   quase o comportamento atual de deduplicação do `POST /api/tracks`;
   falta garantir que *reprocessar* também não refaz o fetch sem pedido
   explícito (`from_step=cifra` da issue #22 é esse pedido).
2. **Cache do HTML bruto** em `cifra-cache/<hash-da-url>.html` com o
   cabeçalho da resposta (ETag/Last-Modified) ao lado, TTL de 30 dias
   (mesmo prazo da retenção). Serve para corrigir o parser e reparsear sem
   nova requisição — o caso mais comum de fetch repetido em desenvolvimento.
3. **Revalidação condicional** após o TTL: `If-None-Match` /
   `If-Modified-Since`; `304` renova o TTL sem baixar o corpo.

### Rate-limit (parecer uma pessoa, porque é uma pessoa)

1. **Intervalo mínimo global de 2 s entre fetches** ao Cifra Club, com
   jitter de ±0,5 s, serializado no worker (fila única para scraping ou
   lock no Redis). Uso pessoal nunca precisa de mais que isso; se um dia
   precisar, o desenho está errado para o escopo.
2. **Teto diário brando** (ex.: 50 fetches/dia) com erro legível ao estourar
   — proteção contra bug em loop virando martelada no site alheio.
3. **Respeitar `429` e `Retry-After`**: parar, esperar o tempo pedido
   (ou backoff exponencial a partir de 60 s) e no máximo 2 tentativas.
   `403` é final: sem retry, sem trocar User-Agent.
4. **`robots.txt` conferido e cacheado por 24 h**: se a página pedida cair
   num caminho `Disallow`, não buscar e explicar. Hoje as páginas de cifra
   não estão bloqueadas; se um dia estiverem, o comportamento correto é
   parar, não contornar.
5. **Timeout curto e único** (já é 30 s; 15 s basta) e sem requisições
   paralelas ao mesmo host — inclusive as de assets: o scraper só baixa o
   HTML, nunca imagens/CSS/JS da página.

O mesmo espírito vale para o yt-dlp: um download por vez por job, sem
paralelismo de downloads, sem retry em bloqueio.

---

## 5. Se virar produto público, muda tudo

Nada do que está acima escala para terceiros. Antes de abrir para outros
usuários — mesmo grátis, mesmo "só para a igreja" — seria preciso:

1. **Scraping:** parar ou licenciar. Produto não pode depender de extração
   que os termos do Cifra Club proíbem; o caminho viável é entrada manual/
   importação do usuário, ou acordo com a Studio Sol/editoras. Biblioteca
   compartilhada de cifras raspadas é o cenário de maior risco do projeto.
2. **YouTube:** remover o download como recurso do servidor. Opções reais:
   upload de áudio do próprio usuário (com declaração de direitos), ou
   integração oficial que não baixe conteúdo (embed/player). "O usuário
   colou o link" não transfere a responsabilidade quando quem baixa é o
   seu servidor, em escala.
3. **Letras:** exibir/distribuir letra integral exige licenciamento das
   editoras (no Brasil, via editoras/ECAD conforme o uso). Sem isso, o
   produto teria que trabalhar só com acordes/estrutura ou com conteúdo
   que o usuário fornece e assume.
4. **Dados pessoais (LGPD):** contas, e-mails, histórico e arquivos de
   terceiros viram tratamento de dados pessoais — política de privacidade,
   base legal, exclusão de conta/dados, segurança e encarregado deixam de
   ser opcionais.
5. **Infraestrutura de abuso:** rate-limit por usuário, fila justa,
   moderação, canal de denúncia/remoção (notice-and-takedown) e termos de
   uso próprios. O custo operacional disso é maior que o do pipeline.
6. **Revisão jurídica de verdade** antes de cobrar qualquer valor — este
   documento não substitui isso, só evita que a decisão seja tomada por
   acidente.

Resumo da posição atual: para uso pessoal, com volume de pessoa, sem
redistribuição e com retenção curta do que é cópia de terceiros, o risco é
baixo e consciente. As duas linhas que não se cruzam sem repensar o
projeto: **redistribuir** (cifra, letra, áudio ou stem) e **automatizar em
escala** (lote, varredura, outros usuários).
