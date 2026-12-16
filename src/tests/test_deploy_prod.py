"""Alinhamento do deploy de produção (issue #25) com o compose base.

O override em deploy/docker-compose.prod.yml.example já divergiu do
src/docker-compose.yml real (volume em /app/storage, compose na raiz),
o que faria o backup pegar um volume vazio e os comandos do guia
falharem. Estes testes são de texto de propósito: a suíte leve não tem
parser YAML, e o que precisa travar é o contrato entre os arquivos.
Não validam a OCI — isso continua sendo o build/smoke em ARM da #25.
"""

from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
BASE = (REPO / "src" / "docker-compose.yml").read_text(encoding="utf-8")
PROD = (REPO / "deploy" / "docker-compose.prod.yml.example").read_text(
    encoding="utf-8"
)
GUIA = (REPO / "docs" / "deploy-oci.md").read_text(encoding="utf-8")
GITIGNORE = (REPO / ".gitignore").read_text(encoding="utf-8")


def test_volume_de_producao_no_mesmo_destino_do_base():
    # O base fixa STORAGE_ROOT=/storage e monta ./storage:/storage; o
    # override precisa substituir esse mount, não criar outro destino.
    assert "STORAGE_ROOT: /storage" in BASE
    assert "./storage:/storage" in BASE
    assert "tabflow_data:/storage" in PROD
    assert "/app/storage" not in PROD
    assert "/app/storage" not in GUIA


def test_override_copiado_para_src_e_caddyfile_relativo():
    assert "src/docker-compose.prod.yml" in PROD
    assert "../deploy/Caddyfile:/etc/caddy/Caddyfile:ro" in PROD
    assert "cp ../deploy/docker-compose.prod.yml.example" in GUIA


def test_portas_publicas_so_no_caddy():
    # api e redis perdem as portas do base; só o Caddy expõe 80/443.
    assert PROD.count("ports: !override []") == 2
    assert '"443:443"' in PROD


def test_sessao_https_e_callback_publico():
    assert 'SESSION_HTTPS_ONLY: "true"' in PROD
    assert "https://${DOMAIN}/api/auth/google/callback" in PROD


def test_healthcheck_sem_pgrep():
    # python:3.11-slim não traz procps/pgrep.
    assert "pgrep -f" not in PROD
    assert "http://localhost:8000/health" in PROD


def test_config_local_de_producao_fora_do_git():
    assert "deploy/Caddyfile" in GITIGNORE
    assert "src/docker-compose.prod.yml" in GITIGNORE
