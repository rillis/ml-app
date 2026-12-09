"""Configuração das Etiquetas, lida do ambiente (.env do ml-app via docker compose)."""
import os
from datetime import time
from pathlib import Path


def _env(nome, padrao=None, tipo=str):
    valor = os.getenv(nome)
    if valor is None or valor == '':
        return padrao
    return tipo(valor)


def _hora(texto):
    h, m = texto.split(':')
    return time(int(h), int(m))


BASE = Path(__file__).resolve().parents[2]  # raiz do ml-app
DATA_DIR = Path(_env('DADOS', str(BASE / 'data'))) / 'etiquetas'
ESTADO_DIR = DATA_DIR / 'estado'
OUTPUT_DIR = DATA_DIR / 'output'
TIMEZONE = 'America/Sao_Paulo'

# Mercado Livre (token do ml-tokens)
ML_API_URL = 'https://api.mercadolibre.com'
ML_TOKENS_URL = (_env('ML_TOKENS_URL', '') or '').rstrip('/')
ML_TOKEN_NOME = _env('ML_TOKEN_NOME', '')

# Vendas
DIAS_BUSCA = _env('ETIQUETAS_DIAS_BUSCA', 15, int)                    # dias para trás na busca de pedidos (pela data do pagamento)
CACHE_VENDAS_SEGUNDOS = _env('ETIQUETAS_CACHE_VENDAS_SEGUNDOS', 30, int)

# Processamento
INTERVALO_CONSULTA = _env('ETIQUETAS_INTERVALO_CONSULTA', 20, int)    # segundos entre consultas de NF/etiqueta
AVISO_DEMORA_MIN = _env('ETIQUETAS_AVISO_DEMORA_MIN', 30, int)        # avisa no Discord se passar disso
HISTORICO_DIAS = _env('ETIQUETAS_HISTORICO_DIAS', 30, int)

# Alerta
ALERTA_ATIVO = _env('ETIQUETAS_ALERTA_ATIVO', '1') == '1'
ALERTA_INICIO = _hora(_env('ETIQUETAS_ALERTA_INICIO', '09:30'))
ALERTA_FIM = _hora(_env('ETIQUETAS_ALERTA_FIM', '16:00'))
ALERTA_INTERVALO_MIN = _env('ETIQUETAS_ALERTA_INTERVALO_MIN', 10, int)
ALERTA_LIMITE = _env('ETIQUETAS_ALERTA_LIMITE', 2, int)               # pinga quando passar disso
ALERTA_LEMBRETE_MIN = _env('ETIQUETAS_ALERTA_LEMBRETE_MIN', 120, int)

# Discord
DISCORD_WEBHOOK_URL = _env('ETIQUETAS_DISCORD_WEBHOOK', '')
DISCORD_ROLE_ID = _env('ETIQUETAS_DISCORD_CARGO', '')
DISCORD_COR = 0x0043ff
_PAINEL = (_env('PAINEL_URL', '') or '').rstrip('/')
SITE_URL = _PAINEL + '/etiquetas/' if _PAINEL else ''  # link do painel nas mensagens (vazio = sem link)

# Estoque de devoluções (MySQL, só leitura)
DB_HOST = _env('DB_HOST', '')
DB_PORT = _env('DB_PORT', 3306, int)
DB_USER = _env('DB_USER', '')
DB_PASS = _env('DB_PASS', '')
DB_NAME = _env('ESTOQUE_DB', 'ml_estoque')
DB_SSL_CA = _env('DB_SSL_CA', '')
ESTOQUE_TABELA = 'estoque'
ESTOQUE_TIMEOUT = 5

