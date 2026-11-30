"""Ambiente dos testes: pasta de dados temporária e nada de rede (ml-tokens, Discord ou PHP de verdade)."""
import os
import tempfile
from pathlib import Path

# Antes de importar o app: os módulos leem as pastas de dados do ambiente ao carregar
_DADOS = Path(tempfile.mkdtemp(prefix='ml-app-testes-'))
os.environ['DADOS'] = str(_DADOS)
os.environ['FERRAMENTAS_DADOS'] = str(_DADOS / 'ferramentas')
os.environ['HEARTBEAT_FILE'] = str(_DADOS / 'heartbeat')
os.environ['PHP_URL'] = 'http://127.0.0.1:9'
os.environ['PAINEL_URL'] = 'https://painel.example'  # porta fechada; o teste do repasse sobe um PHP falso
for chave in ('ML_TOKENS_URL', 'ML_TOKEN_NOME', 'ETIQUETAS_DISCORD_WEBHOOK', 'BOLETOS_DISCORD_WEBHOOK'):
    os.environ[chave] = ''

import pytest  # noqa: E402

from app import web  # noqa: E402


@pytest.fixture(scope='session')
def dados():
    return _DADOS


@pytest.fixture()
def cliente():
    app = web.create_app()
    app.config['TESTING'] = True
    return app.test_client()
