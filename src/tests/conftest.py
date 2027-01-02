"""Stubs mínimos das dependências pesadas de áudio, só quando ausentes.

O CI leve (requirements-dev.txt) não instala librosa/music21 (numpy é leve e entra no requirements-dev; stub dele quebra o pydantic), mas
`app.services.audio_processor` os importa no topo. Sem estes stubs, testes
que importam o pipeline (solo/tabs persistidos, tasks) nem coletam.
Quando as dependências reais estão instaladas, nada é stubado.
"""

import importlib.util
import os
import sys
import types

# Segredo descartável só de teste, longo o bastante para o validador de
# SESSION_SECRET (config.py) aceitar sem a exceção ALLOW_INSECURE_*.
if len(os.environ.get("SESSION_SECRET", "")) < 32:
    # Ambiente de teste/CI pode trazer um valor curto descartável; o
    # validador de produção o recusaria, então os testes usam o deles.
    os.environ["SESSION_SECRET"] = "test-only-disposable-secret-0123456789abcdef"

# A suíte inteira bate na API pelo mesmo IP de teste (TestClient): sem
# isto, o rate limit de produção (#65) barraria testes legítimos no meio
# da corrida. Os testes do limiter instanciam o middleware com tetos
# próprios; aqui só o ambiente de teste sobe os tetos.
# O TestClient usa Host "testserver"; sem isto o TrustedHost (#64)
# recusaria a suíte inteira. Produção/local segue no padrão
# localhost,127.0.0.1 — "testserver" só entra no ambiente de teste.
os.environ.setdefault("TRUSTED_HOSTS", "testserver,localhost,127.0.0.1")
os.environ.setdefault("RATE_LIMIT_MUTATING_PER_WINDOW", "100000")
os.environ.setdefault("RATE_LIMIT_EXPENSIVE_PER_WINDOW", "100000")

for _name in ("librosa", "music21"):
    if _name not in sys.modules and importlib.util.find_spec(_name) is None:
        sys.modules[_name] = types.ModuleType(_name)

_music21 = sys.modules.get("music21")
if _music21 is not None and not hasattr(_music21, "stream"):
    _music21.stream = types.SimpleNamespace(Score=object)
