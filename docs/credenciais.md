# Credenciais do Google

O TabFlow usa OAuth 2.0 com dois arquivos sensíveis, ambos fora do git:

| Arquivo | O que é | Permissão |
|---|---|---|
| `client_secret.json` | credenciais do **app** (Google Cloud) | 600 |
| `google_credentials.json` | token do **usuário** (refresh token) | 600, gravado atomicamente pelo app |

## Escopos mínimos

- `auth/documents` — criar/editar os Google Docs gerados.
- `auth/drive.file` — só arquivos criados pelo próprio app (upload dos
  `.mxl`). Não pedimos `auth/drive` completo: o app não enxerga o resto
  do seu Drive.

## Criar o projeto no Google Cloud

1. console.cloud.google.com → criar projeto (ex.: `tab-flow`).
2. APIs e serviços → Biblioteca → ativar **Google Docs API** e
   **Google Drive API**.
3. Tela de consentimento OAuth: tipo **Externo**, modo de teste, e adicione
   seu e-mail como usuário de teste (app em teste só autoriza quem estiver
   na lista; refresh token de app em teste expira em 7 dias — para uso
   contínuo, publique o app ou reautorize semanalmente).
4. Credenciais → Criar credenciais → ID do cliente OAuth → **Aplicativo
   da Web**. Em "URIs de redirecionamento autorizados", cadastre exatamente
   o `GOOGLE_REDIRECT_URI`:
   - local: `http://localhost:8000/api/auth/google/callback`
   - OCI/HTTPS: `https://SEU-DOMINIO/api/auth/google/callback`
5. Baixe o JSON, salve como `storage/client_secret.json` e
   `chmod 600 storage/client_secret.json`.
6. Suba o app, abra a tela inicial e clique em autorizar o Google (ou
   `GET /api/auth/google`). O token é salvo em
   `GOOGLE_CREDENTIALS_FILE` com permissão 600 e diretório 700.

## Verificar e desconectar

- `GET /api/auth/google/status` — diz se há token e se tem refresh token,
  sem expor o token.
- `DELETE /api/auth/google` — revoga o token no Google e apaga o arquivo
  local. Depois disso, publicar no Google falha até autorizar de novo.
  Também dá para revogar em myaccount.google.com/permissions.

## Rotação

- **Token do usuário vazou/suspeita:** `DELETE /api/auth/google` (revoga) e
  autorize de novo. Se o arquivo foi copiado (backup, por exemplo),
  revogar invalida a cópia também.
- **Client secret vazou:** Google Cloud → Credenciais → redefinir o
  segredo do cliente, baixar o novo JSON, substituir o arquivo e
  reautorizar (o token antigo pode parar de renovar).
- **SESSION_SECRET:** trocar invalida sessões (só o state do OAuth vive
  nela); troque e reinicie a API.
- Backups do `storage/` contêm o token: trate o backup como segredo
  (o `deploy/backup.sh` já grava com 600/700).

## Regras

- Nunca versione `.env`, `client_secret.json` nem
  `google_credentials.json` (conferir o `.gitignore`).
- Nunca cole token/segredo em issue, PR, log ou chat. Os logs do app
  redigem tokens, mas o arquivo em si é a credencial.
- Em produção (OCI), `SESSION_HTTPS_ONLY=true` e redirect URI HTTPS.
