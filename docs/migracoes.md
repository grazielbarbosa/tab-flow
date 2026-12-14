# Migrações de banco (Alembic) — issue #13

O schema passa a ser versionado com Alembic, substituindo a migração
leve `ensure_schema()` de `app.core.database`. Estrutura (a partir da
raiz do repositório):

```
src/alembic.ini                 # sem URL/segredo: a URL vem do app
src/migrations/env.py           # lê DATABASE_URL / settings.database_url
src/migrations/script.py.mako   # template de revisão nova
src/migrations/versions/
  0001_schema_inicial.py        # tracks + setlists + setlist_items (schema atual)
  0002_celery_task_id_e_cancelled.py
                                # coluna celery_task_id + status CANCELLED (#22)
```

Todos os comandos rodam **de dentro de `src/`** (onde está o
`alembic.ini`), com o mesmo ambiente/`DATABASE_URL` do app:

```bash
cd src
alembic current        # revisão aplicada no banco
alembic history        # revisões conhecidas
alembic upgrade head   # aplica tudo que falta
alembic downgrade -1   # volta uma revisão
```

Para apontar para outro banco sem mexer na configuração do app,
defina `DATABASE_URL` no ambiente — ela tem prioridade sobre
`settings.database_url` (útil em teste/CI).

## Banco novo

```bash
cd src && alembic upgrade head
```

Cria as três tabelas já com `celery_task_id` e o `CHECK` do enum
incluindo `CANCELLED`.

## Banco existente (adoção)

Banco criado pelo app atual (`create_all` + `ensure_schema()`) já tem
o schema da revisão `0001`, mas não tem a tabela `alembic_version`.
Adoção em dois passos, **com backup do arquivo SQLite antes**:

```bash
cd src
alembic stamp 0001     # registra "já estou na 0001" sem rodar DDL
alembic upgrade head   # aplica a 0002 (celery_task_id + CANCELLED)
```

Pré-condição do `stamp`: o banco precisa estar com todas as colunas
atuais (rode o app uma vez antes, para o `ensure_schema()` completar
colunas antigas, e confira com `alembic current` depois).

Detalhe: o `create_all` atual **não** cria `CHECK` para o enum
`status` (vira só `VARCHAR(12)`). A revisão `0001` declara o `CHECK`
(`create_constraint=True`) e a `0002`, ao recriar a tabela em batch
mode, passa a impô-lo também no banco adotado — a partir daí status
inválido é rejeitado pelo banco, não só pelo Python.

## Revisão nova

1. Altere o modelo em `src/app/models/`.
2. Gere a revisão a partir do diff modelo × banco:

   ```bash
   cd src && alembic revision --autogenerate -m "descrição curta"
   ```

3. **Revise o arquivo gerado** antes de aplicar: autogenerate não
   detecta tudo (renomeação vira drop+add, mudança de valor de enum
   no SQLite precisa de batch mode manual como na `0002`, server
   defaults podem divergir). Ajuste à mão quando preciso.
4. Aplique num banco de teste e confira `upgrade` **e** `downgrade`:

   ```bash
   DATABASE_URL=sqlite:////tmp/teste.db alembic upgrade head
   DATABASE_URL=sqlite:////tmp/teste.db alembic downgrade -1
   ```

Regras: nunca editar revisão já aplicada em algum banco (crie outra
por cima); toda revisão precisa de `downgrade()` funcional ou
justificativa explícita no arquivo.

## Relação com `ensure_schema()`

Transição em duas etapas:

1. **Agora**: Alembic entra, mas `ensure_schema()` continua no
   startup como rede de segurança para bancos ainda não adotados.
   Ele só adiciona colunas que faltam; não conflita com as revisões.
2. **Depois que todo banco conhecido estiver adotado** (`stamp` +
   `upgrade head`): remover `ensure_schema()` e o `_ADDED_COLUMNS`
   do startup, e passar a rodar `alembic upgrade head` como passo
   explícito de deploy/subida (não automático dentro do request).
   A partir daí, mudança de schema sem revisão não entra.

Enquanto a etapa 2 não acontece, coluna nova precisa entrar **nos
dois lugares**? Não: só na revisão Alembic e no modelo. O
`_ADDED_COLUMNS` fica congelado como está (só para bancos antigos
chegarem ao schema da `0001`).

## Downgrade da 0002

Volta o `CHECK` sem `CANCELLED` e remove `celery_task_id`. Se existir
música com status `CANCELLED`, o downgrade **falha** na cópia da
tabela (o `CHECK` antigo rejeita a linha) — reclassifique essas
músicas antes (`UPDATE tracks SET status='FAILED' WHERE
status='CANCELLED'`).
