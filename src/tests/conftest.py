"""Stubs mínimos das dependências pesadas de áudio, só quando ausentes.

O CI leve (requirements-dev.txt) não instala librosa/music21 (numpy é leve e entra no requirements-dev; stub dele quebra o pydantic), mas
`app.services.audio_processor` os importa no topo. Sem estes stubs, testes
que importam o pipeline (solo/tabs persistidos, tasks) nem coletam.
Quando as dependências reais estão instaladas, nada é stubado.
"""

import importlib.util
import sys
import types

for _name in ("librosa", "music21"):
    if _name not in sys.modules and importlib.util.find_spec(_name) is None:
        sys.modules[_name] = types.ModuleType(_name)

_music21 = sys.modules.get("music21")
if _music21 is not None and not hasattr(_music21, "stream"):
    _music21.stream = types.SimpleNamespace(Score=object)
