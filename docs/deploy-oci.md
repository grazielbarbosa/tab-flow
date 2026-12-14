# Deploy do tab-flow na Oracle Cloud (Always Free ARM)

Guia para rodar o tab-flow 24h numa VM ARM gratuita da Oracle Cloud
Infrastructure (OCI), com HTTPS automático via Caddy/Let's Encrypt,
backup diário e custo zero — desde que tudo fique dentro dos limites
Always Free.

> **Antes de começar, o aviso mais importante:** o tab-flow é de uso
> pessoal e **não tem login próprio**. Publicado aberto na internet,
> qualquer pessoa que descobrir a URL pode enfileirar processamentos
> (queimando CPU da VM) e gerar documentos usando o token do Google que
> você autorizou. Ative a proteção no `Caddyfile` (senha ou só o seu IP)
> antes de apontar o DNS. Ver `deploy/Caddyfile.example`.

## 1. Limites do Always Free (confira no console — podem mudar)

Na data deste guia, a conta Always Free da OCI inclui, sem custo:

- **Compute ARM (Ampere A1):** até **4 OCPUs e 24 GB de RAM** no total,
  divididos em até 4 VMs (shape `VM.Standard.A1.Flex`). É o que interessa:
  o worker com Demucs/Basic Pitch precisa de RAM que as VMs x86 gratuitas
  (1 GB) não têm.
- **Block storage:** 200 GB no total (boot volumes + volumes de dados).
- **Rede:** 10 TB de egress por mês; IP público reservado gratuito
  (1 por conta no Always Free — confirme no console).
- **Object Storage:** 20 GB — serve como destino de backup fora da VM.

Cuidados para continuar em custo zero:

- Crie **só** recursos marcados "Always Free" no console. Ao dimensionar
  a VM A1, não passe de 4 OCPUs/24 GB somando todas as VMs ARM.
- A disponibilidade de A1 gratuito varia por região e às vezes falta
  capacidade ("Out of host capacity"): tente outra região na criação da
  conta (a região principal não muda depois) ou repita em outro horário.
  Contas com upgrade para Pay As You Go costumam conseguir capacidade
  mais fácil e **continuam sem pagar pelos recursos Always Free**, mas
  qualquer recurso fora do limite passa a ser cobrado — se fizer o
  upgrade, crie um **alerta de orçamento** (Billing → Budgets) de valor
  baixo para ser avisado.
- VM Always Free ociosa por muito tempo pode ser recuperada pela Oracle
  segundo a política de idle da conta gratuita; uso regular (o worker
  processando) evita isso. Não conte com a VM como único lugar dos dados:
  backup fora dela (seção 7).

## 2. Criar a VM

1. Conta em <https://www.oracle.com/cloud/free/> (pede cartão para
   verificação; recursos Always Free não são cobrados).
2. Console → **Compute → Instances → Create instance**:
   - **Image:** Canonical Ubuntu 24.04 (a variante **aarch64/ARM**).
   - **Shape:** `VM.Standard.A1.Flex`, **4 OCPUs / 24 GB** (ou menos, se
     quiser guardar margem para outra VM; para o Demucs, 24 GB é o
     confortável).
   - **Boot volume:** 100–200 GB (dentro dos 200 GB Always Free). Áudios
     e stems ocupam espaço; comece com 150 GB se não for usar o resto.
   - **SSH keys:** gere um par novo ou envie sua chave pública. Guarde a
     privada fora da VM.
   - **Rede:** aceite a VCN padrão criada pelo assistente, com IP público.
3. Depois de criada, **reserve o IP público** (Networking → Reserved
   Public IPs) e associe à VM, para o endereço não mudar em recriações.
4. **Firewall da OCI:** na Security List da subnet (ou num Network
   Security Group), libere entrada apenas:
   - `22/tcp` — SSH, idealmente só do seu IP (`SEU_IP/32`);
   - `80/tcp` — HTTP (desafio do Let's Encrypt + redirecionamento);
   - `443/tcp` e `443/udp` — HTTPS/HTTP3.
   Nada de 8000 (API) nem 6379 (Redis): eles só existem na rede interna
   do Docker.
5. Acesse: `ssh ubuntu@IP_DA_VM` e atualize o sistema:
   `sudo apt update && sudo apt upgrade -y`.

> **Armadilha clássica da OCI:** as imagens Ubuntu da Oracle vêm com
> regras de `iptables` locais que bloqueiam portas além da 22, mesmo com
> a Security List aberta. Se o site não responder com tudo "aberto" no
> console, libere no host (ou instale o `ufw` e gerencie por ele):
>
> ```bash
> sudo iptables -I INPUT -p tcp --dport 80 -j ACCEPT
> sudo iptables -I INPUT -p tcp --dport 443 -j ACCEPT
> sudo iptables -I INPUT -p udp --dport 443 -j ACCEPT
> sudo netfilter-persistent save   # pacote iptables-persistent
> ```

## 3. Domínio (próprio ou DuckDNS gratuito)

O Let's Encrypt precisa de um nome DNS apontando para a VM.

- **Domínio próprio:** crie um registro `A` (ex.: `tabflow.seudominio.com`)
  para o IP reservado da VM.
- **DuckDNS (grátis):** crie um subdomínio em <https://www.duckdns.org>,
  aponte para o IP da VM. Como o IP reservado é fixo, nem precisa do
  atualizador; se usar IP efêmero, agende o update do DuckDNS no cron
  da VM com o token da sua conta (token fora do git, no crontab do
  usuário ou num arquivo `chmod 600`).

Guarde o nome escolhido: ele vira a variável `DOMAIN` e entra no
callback do OAuth do Google.

## 4. Instalar Docker e baixar o projeto

```bash
# Docker Engine + plugin Compose (repositório oficial)
curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker "$USER"   # saia e entre de novo no SSH

sudo mkdir -p /opt/tab-flow && sudo chown "$USER" /opt/tab-flow
git clone https://github.com/grazielbarbosa/tab-flow.git /opt/tab-flow
cd /opt/tab-flow
```

O repositório é privado: use uma **deploy key somente leitura** do
GitHub (Settings do repo → Deploy keys) com uma chave gerada na VM, ou
clone via HTTPS com um token de acesso pessoal de escopo mínimo. Não
reaproveite sua chave SSH pessoal na VM.

> **ARM de verdade:** a imagem do projeto é construída na VM (aarch64).
> Dependências pesadas de áudio (Demucs, Basic Pitch e afins) nem sempre
> publicam wheels para ARM/Linux — o primeiro `docker compose build` é o
> teste real. Se alguma dependência não tiver wheel e a compilação
> falhar/for inviável, as alternativas são ajustar a dependência/pin
> para uma versão com suporte ARM ou rodar o worker em outra máquina.
> Não presuma que funciona sem esse build passar.

## 5. Configurar segredos e variáveis

Crie `/opt/tab-flow/.env` (nunca versionado — confira se está no
`.gitignore`) com, no mínimo:

```dotenv
DOMAIN=tabflow.seudominio.com
DATABASE_URL=sqlite:////app/storage/tabflow.db
REDIS_URL=redis://redis:6379/0
GOOGLE_CLIENT_SECRETS_FILE=/app/storage/client_secret.json
GOOGLE_CREDENTIALS_FILE=/app/storage/google_credentials.json
GOOGLE_REDIRECT_URI=https://tabflow.seudominio.com/api/auth/google/callback
```

Ajuste nomes/caminhos aos que o `docker-compose.yml` e o código
realmente esperam (o compose de produção só injeta o `.env` e força o
`GOOGLE_REDIRECT_URI` a partir do `DOMAIN`). Depois:

```bash
chmod 600 .env
```

E no **Google Cloud Console** (APIs & Services → Credentials → seu
OAuth client), adicione o redirect URI de produção exatamente igual:
`https://SEU_DOMINIO/api/auth/google/callback`. Sem isso, a autorização
do Google falha com `redirect_uri_mismatch`. O arquivo
`client_secret.json` vai para dentro do volume de dados (seção 6) ou
para onde `GOOGLE_CLIENT_SECRETS_FILE` apontar — também fora do git.

## 6. Subir em produção (Caddy + HTTPS)

```bash
cd /opt/tab-flow
cp deploy/Caddyfile.example deploy/Caddyfile
# Edite deploy/Caddyfile: descomente a proteção (senha ou seu IP).
cp deploy/docker-compose.prod.yml.example docker-compose.prod.yml

docker compose -f docker-compose.yml -f docker-compose.prod.yml build
docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d
docker compose -f docker-compose.yml -f docker-compose.prod.yml ps
```

O que o override de produção faz (ver comentários no arquivo):
`restart: unless-stopped`, healthchecks, limites de memória (worker com
12 GB para o Demucs), rotação de logs, volumes nomeados
(`tabflow_data`, `redis_data`, `caddy_data`, `caddy_config`) e — o mais
importante — **remove a publicação das portas 8000/6379**: só o Caddy
expõe 80/443 e faz proxy para a API na rede interna.

Se o `client_secret.json` precisa entrar no volume `tabflow_data`:

```bash
docker compose -f docker-compose.yml -f docker-compose.prod.yml \
  cp ./client_secret.json api:/app/storage/client_secret.json
rm ./client_secret.json   # não deixe cópia solta no disco
```

Confira: `https://SEU_DOMINIO` abre com cadeado válido (o Caddy emite o
certificado sozinho no primeiro acesso), autorize o Google pela tela e
processe uma música de teste de ponta a ponta.

Dica de operação: crie um alias para não repetir os `-f`:

```bash
echo "alias tf='docker compose -f /opt/tab-flow/docker-compose.yml -f /opt/tab-flow/docker-compose.prod.yml'" >> ~/.bashrc
```

## 7. Backup (SQLite + arquivos) e cópia fora da VM

O script `deploy/backup.sh` faz cópia consistente do SQLite
(`sqlite3 .backup`, segura com a API no ar), junta os arquivos de dados
num `.tar.gz` com permissão 600 e apaga backups com mais de 14 dias —
só dentro do diretório de destino. Os dados vivem no volume nomeado;
descubra o caminho no host e agende no cron:

```bash
sudo apt install -y sqlite3
docker volume inspect tab-flow_tabflow_data   # ajuste o prefixo do projeto
mkdir -p /opt/tab-flow/backups && chmod 700 /opt/tab-flow/backups
crontab -e
```

```cron
# Backup diário às 03:30 (horário da VM — confira com `date`; ajuste o fuso se quiser)
30 3 * * * TABFLOW_DB=/var/lib/docker/volumes/tab-flow_tabflow_data/_data/tabflow.db TABFLOW_DATA_DIR=/var/lib/docker/volumes/tab-flow_tabflow_data/_data BACKUP_DIR=/opt/tab-flow/backups /opt/tab-flow/deploy/backup.sh >> /opt/tab-flow/backups/backup.log 2>&1
```

Ajuste os caminhos ao volume real e ao nome do arquivo do banco. Note
que o backup **contém o token do Google** (fica em `storage/`): trate o
arquivo como segredo.

**Cópia fora da VM** (a VM gratuita pode sumir): sincronize
`/opt/tab-flow/backups` para fora com `rclone` — para o Object Storage
da própria OCI (20 GB Always Free, via S3-compatible), Google Drive ou
outro destino:

```bash
rclone config   # uma vez, interativo; credenciais ficam fora do git
# depois do backup, no cron:
rclone sync /opt/tab-flow/backups remoto:tab-flow-backups --max-age 15d
```

**Restaurar:** pare os serviços (`tf down`), extraia o `.tar.gz`,
coloque o `tabflow.db` do backup e os arquivos de volta no volume
(`docker compose cp` ou direto no caminho do volume, com os serviços
parados), suba de novo (`tf up -d`) e confira a biblioteca. Teste a
restauração uma vez antes de precisar dela.

## 8. Atualizar e voltar atrás

```bash
cd /opt/tab-flow
# 1) Backup antes de atualizar (banco pode migrar)
TABFLOW_DB=... TABFLOW_DATA_DIR=... BACKUP_DIR=/opt/tab-flow/backups ./deploy/backup.sh
# 2) Atualiza para a versão desejada (prefira tag/commit conhecido)
git fetch && git checkout <tag-ou-commit>
tf build && tf up -d
tf ps && tf logs -f api worker   # confira saúde e erros
```

**Rollback:** `git checkout <versão-anterior> && tf build && tf up -d`.
Se a versão nova migrou o banco de forma incompatível, restaure também
o backup feito no passo 1. Nunca atualize direto para um commit que
você não revisou — o fluxo do projeto é PR revisado antes do merge.

Limpeza periódica de imagens antigas: `docker image prune -f`
(não use `docker system prune --volumes`: apagaria os dados).

## 9. Checklist de segurança

- [ ] Proteção ativada no Caddy (senha forte com hash ou IP allowlist) —
      a app não tem login próprio.
- [ ] Security List da OCI só com 22 (seu IP), 80 e 443; API/Redis sem
      porta publicada (conferir com `tf ps` e, de fora, um scan rápido).
- [ ] SSH só por chave; `PasswordAuthentication no` no
      `/etc/ssh/sshd_config`; considerar `fail2ban`.
- [ ] `.env`, `client_secret.json`, token do Google e backups fora do
      git, com `chmod 600` (diretórios 700).
- [ ] Deploy key do GitHub somente leitura e exclusiva desta VM.
- [ ] Redirect URI do Google exatamente o de produção; nenhum segredo
      em logs, prints ou issues.
- [ ] Atualizações do Ubuntu em dia (`apt upgrade` regular; avaliar
      `unattended-upgrades` para patches de segurança).
- [ ] Alerta de orçamento na OCI se a conta for Pay As You Go.
- [ ] Backup diário rodando + cópia fora da VM + restauração testada.
- [ ] Espaço em disco monitorado (`df -h`): áudios/stems crescem;
      limpe artefatos antigos conforme a retenção do projeto.

## 10. Problemas comuns

| Sintoma | Causa provável |
|---|---|
| Site não abre, VM responde no SSH | `iptables` local da imagem OCI bloqueando 80/443 (seção 2) ou Security List sem as regras |
| Caddy não emite certificado | DNS ainda não aponta para a VM, porta 80 fechada, ou `DOMAIN` errado no `.env` |
| `redirect_uri_mismatch` no Google | Redirect URI no console diferente do `GOOGLE_REDIRECT_URI` (esquema/domínio/caminho) |
| Build falha numa dependência de áudio | Sem wheel ARM para aquela versão — ajustar pin/dependência (seção 4) |
| Worker morto sem erro claro | OOM: limite de memória do worker ou RAM da VM; veja `tf logs worker` e `dmesg` |
| "Out of host capacity" ao criar a VM | Falta de A1 gratuito na região no momento; tentar de novo/outra região |
