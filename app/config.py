"""Configuração geral do ml-app, lida do ambiente (.env via docker compose).

Cada parte tem a sua: app/etiquetas/config.py e app/ferramentas/comum (ml.py e env.py).
"""
import os
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
DADOS = Path(os.getenv('DADOS') or RAIZ / 'data')
MENU = Path(__file__).resolve().parent / 'menu.json'
USUARIO = 'rillis'  # painel de um usuário só: o nome vai nos registros de quem alterou

HEARTBEAT = os.getenv('HEARTBEAT_FILE') or '/tmp/ml-app-worker.heartbeat'

# Banco MySQL
DB_HOST = os.getenv('DB_HOST', '')
DB_PORT = int(os.getenv('DB_PORT') or 3306)
DB_USER = os.getenv('DB_USER', '')
DB_PASS = os.getenv('DB_PASS', '')

PAINEL_URL = (os.getenv('PAINEL_URL') or '').rstrip('/')  # vazio = mensagens do Discord sem link

# Agendador do worker: desligado no ambiente de teste para não mandar nada ao Discord
AGENDADOR_ATIVO = (os.getenv('AGENDADOR_ATIVO') or '1') == '1'

# Alerta dos boletos no Discord (08:00 e lembrete às 14:00 se houver crítico)
BOLETOS_DISCORD_WEBHOOK = os.getenv('BOLETOS_DISCORD_WEBHOOK', '')
BOLETOS_CARGO_CRITICO = os.getenv('BOLETOS_CARGO_CRITICO', '')
BOLETOS_CARGO_URGENTE = os.getenv('BOLETOS_CARGO_URGENTE', '')
BOLETOS_CARGO_ATENCAO = os.getenv('BOLETOS_CARGO_ATENCAO', '')

# Férias: resumo de cada rodada no Discord e cargo marcado quando há falha
FERIAS_DISCORD_WEBHOOK = os.getenv('FERIAS_DISCORD_WEBHOOK', '')
FERIAS_DISCORD_MENCAO = os.getenv('FERIAS_DISCORD_MENCAO', '')

# Full: aviso quando o lote do preço antigo acaba, com o cargo marcado
FULL_DISCORD_WEBHOOK = os.getenv('FULL_DISCORD_WEBHOOK', '')
FULL_DISCORD_CARGO = os.getenv('FULL_DISCORD_CARGO', '')
