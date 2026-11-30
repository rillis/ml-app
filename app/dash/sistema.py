"""Cartão Sistema da Dash: saúde e fila do ml-jrf (tabela ml_jrf.webhook_queue), tokens do ml-tokens e os logs do ml-jrf.

A fila e os logs abrem em modal; as ações (reprocessar, descartar) mexem só em job que falhou ou está esperando.
"""
import http.client
import os
import re
import socket
import struct
from datetime import datetime

import requests
from markupsafe import escape

from app import db

TIPOS = {'orders_v2': 'Venda', 'messages': 'Mensagem', 'questions': 'Pergunta', 'claims': 'Reclamação', 'debug': 'Sem handler'}
STATUS = {
    'pending': ('Pendente', 'bg-blue-900 text-blue-300'),
    'processing': ('Processando', 'bg-purple-900 text-purple-300'),
    'done': ('Enviado', 'bg-emerald-900 text-emerald-300'),
    'skipped': ('Pulado', 'bg-gray-700 text-gray-300'),
    'failed': ('Falhou', 'bg-red-900 text-red-300'),
}
DOCKER_SOCK = '/var/run/docker.sock'


def _json(url):
    try:
        r = requests.get(url, timeout=2)
        return r.json()
    except (requests.RequestException, ValueError):
        return None


def saude():
    js = _json(os.environ.get('JRF_HEALTH_URL') or '') if os.environ.get('JRF_HEALTH_URL') else None
    if not isinstance(js, dict):
        return {'ok': False, 'texto': 'ml-jrf sem resposta no /health'}
    if js.get('status') == 'ok':
        return {'ok': True, 'texto': f"ml-jrf OK · worker ativo há {int(js.get('worker_heartbeat_s') or 0)}s · token OK"}
    return {'ok': False, 'texto': '; '.join(js.get('problems') or ['ml-jrf com problema'])}


def tokens():
    """Tokens do ML guardados no ml-tokens (sem os valores): conta, app, validade e se foram recusados."""
    base = (os.environ.get('ML_TOKENS_URL') or '').rstrip('/')
    js = _json(base + '/status') if base else None
    if not isinstance(js, dict) or 'tokens' not in js:
        return {'ok': False, 'texto': 'ml-tokens sem resposta', 'tokens': []}
    lista = [{'nome': t['nome'], 'app': t['app'], 'conta': t.get('nickname') or str(t.get('user_id') or ''),
              'vence_em_s': int(t.get('vence_em_s') or 0),
              'invalido': f"recusado desde {str(t['invalido']['desde'])[:16]}" if t.get('invalido') else None}
             for t in js['tokens']]
    ruins = [t['nome'] for t in lista if t['invalido']]
    return {'ok': not ruins, 'texto': 'Token recusado: ' + ', '.join(ruins) if ruins else 'ml-tokens OK', 'tokens': lista}


# ------------------------------------------------------------------ fila do webhook

def resumo(con):
    r = db.um(con, """SELECT
          COALESCE(SUM(status = 'pending'), 0)    AS pendentes,
          COALESCE(SUM(status = 'processing'), 0) AS processando,
          COALESCE(SUM(status = 'failed'), 0)     AS falhas,
          COALESCE(SUM(status = 'done'    AND updated_at >= NOW() - INTERVAL 1 DAY), 0) AS enviados_24h,
          COALESCE(SUM(status = 'skipped' AND updated_at >= NOW() - INTERVAL 1 DAY), 0) AS pulados_24h
        FROM webhook_queue
        WHERE status IN ('pending', 'processing', 'failed')
           OR (updated_at >= NOW() - INTERVAL 1 DAY AND (note IS NULL OR note NOT LIKE 'importado%%'))""", [])
    return {k: int(v) for k, v in r.items()}


def reprocessar(con, id_=None):
    """Reprocessa uma falha (ou tenta já um pendente em espera); sem id, todas as falhas. Nunca mexe em job em processamento."""
    sql = ("UPDATE webhook_queue SET status = 'pending', attempts = 0, next_attempt_at = NOW(), last_error = NULL "
           "WHERE status IN ('failed', 'pending')")
    with con.cursor() as cur:
        return cur.execute(sql + " AND status = 'failed'") if id_ is None else cur.execute(sql + ' AND id = %s', [id_])


def descartar(con, id_, usuario):
    with con.cursor() as cur:
        return cur.execute("UPDATE webhook_queue SET status = 'skipped', note = %s, next_attempt_at = NOW() "
                           "WHERE id = %s AND status IN ('failed', 'pending')", [f'descartado no painel por {usuario}'[:255], id_])


def _link(job):
    m = re.match(r'^/orders/(\d+)', job['dedup_key'] or '')
    if job['handler'] == 'orders_v2' and m:
        return f'https://www.mercadolivre.com.br/vendas/{m.group(1)}/detalhe'
    if job['handler'] == 'claims':
        return 'https://www.mercadolivre.com.br/post-purchase/post-sales?main.filter=problems-to-manage&history.filter=true#side-menu'
    return None


def _selo(status):
    rotulo, classes = STATUS.get(status, (status, 'bg-gray-700 text-gray-300'))
    return f'<span class="{classes} text-xs font-semibold px-2 py-0.5 rounded whitespace-nowrap">{escape(rotulo)}</span>'


def _data(valor):
    return valor.strftime('%d/%m %H:%M:%S') if isinstance(valor, datetime) else '-'


def _recurso(job):
    texto, link = escape(job['dedup_key']), _link(job)
    return f'<a href="{escape(link)}" target="_blank" rel="noopener" class="text-blue-400 hover:underline">{texto}</a>' if link else str(texto)


def _corta(texto, largura=160):
    texto = texto or ''
    return texto if len(texto) <= largura else texto[:largura - 1] + '…'


def html_atencao(jobs):
    if not jobs:
        return '<p class="text-sm text-gray-500 text-center py-6">Nada precisando de atenção. 🎉</p>'
    linhas = []
    for j in jobs:
        espera = f"próxima tentativa {_data(j['next_attempt_at'])}" if j['status'] == 'pending' else f"em {_data(j['updated_at'])}"
        linhas.append(
            '<tr class="border-b border-gray-700/60 align-top">'
            f'<td class="py-2 pr-2 text-gray-400">{int(j["id"])}</td>'
            f'<td class="pr-2 whitespace-nowrap">{escape(TIPOS.get(j["handler"], j["handler"]))}</td>'
            f'<td class="pr-2 break-all">{_recurso(j)}</td>'
            f'<td class="pr-2">{_selo(j["status"])}<span class="block text-xs text-gray-500 mt-1">{int(j["attempts"])} tentativa(s) · {escape(espera)}</span></td>'
            f'<td class="pr-2 text-xs text-red-300 break-all" title="{escape(j["last_error"] or "")}">{escape(_corta(j["last_error"]))}</td>'
            '<td class="text-right whitespace-nowrap">'
            f'<button type="button" data-acao="reprocessar" data-id="{int(j["id"])}" class="px-3 py-2 md:px-2 md:py-1 rounded text-xs font-semibold bg-blue-600 hover:bg-blue-500 text-white">{"Reprocessar" if j["status"] == "failed" else "Tentar agora"}</button>'
            f'<button type="button" data-acao="descartar" data-id="{int(j["id"])}" class="px-3 py-2 md:px-2 md:py-1 rounded text-xs font-semibold bg-gray-700 hover:bg-gray-600 text-gray-200">Descartar</button>'
            '</td></tr>')
    return ('<table class="w-full text-sm"><thead class="text-xs uppercase text-gray-400 border-b border-gray-700">'
            '<tr><th class="text-left py-2 pr-2">#</th><th class="text-left pr-2">Tipo</th><th class="text-left pr-2">Recurso</th>'
            '<th class="text-left pr-2">Status</th><th class="text-left pr-2">Erro</th><th class="text-right">Ações</th></tr>'
            '</thead><tbody>' + ''.join(linhas) + '</tbody></table>')


def html_recentes(jobs):
    if not jobs:
        return '<p class="text-sm text-gray-500 text-center py-6">Nenhuma notificação ainda.</p>'
    linhas = [
        '<tr class="border-b border-gray-700/60 align-top">'
        f'<td class="py-2 pr-2 text-gray-400 whitespace-nowrap">{escape(_data(j["updated_at"]))}</td>'
        f'<td class="pr-2 whitespace-nowrap">{escape(TIPOS.get(j["handler"], j["handler"]))}</td>'
        f'<td class="pr-2 break-all">{_recurso(j)}</td>'
        f'<td class="pr-2">{_selo(j["status"])}</td>'
        f'<td class="text-xs text-gray-400">{escape(j["note"] or "")}</td></tr>'
        for j in jobs]
    return ('<table class="w-full text-sm"><thead class="text-xs uppercase text-gray-400 border-b border-gray-700">'
            '<tr><th class="text-left py-2 pr-2">Quando</th><th class="text-left pr-2">Tipo</th><th class="text-left pr-2">Recurso</th>'
            '<th class="text-left pr-2">Status</th><th class="text-left">Observação</th></tr></thead><tbody>'
            + ''.join(linhas) + '</tbody></table>')


def fila(con):
    atencao = db.consultar(con, """SELECT id, handler, dedup_key, status, attempts, next_attempt_at, last_error, updated_at
        FROM webhook_queue WHERE status = 'failed' OR (status = 'pending' AND attempts > 0)
        ORDER BY status = 'failed' DESC, updated_at DESC LIMIT 100""")
    recentes = db.consultar(con, """SELECT id, handler, dedup_key, status, attempts, note, created_at, updated_at
        FROM webhook_queue WHERE note IS NULL OR note NOT LIKE 'importado%%'
        ORDER BY updated_at DESC, id DESC LIMIT 50""", [])
    return {'saude': saude(), 'resumo': resumo(con), 'atencao': html_atencao(atencao), 'recentes': html_recentes(recentes)}


# ------------------------------------------------------------------ logs do ml-jrf

CORES = {'30': 'text-gray-500', '31': 'text-red-400', '32': 'text-green-400', '33': 'text-yellow-400', '34': 'text-blue-400',
         '35': 'text-purple-400', '36': 'text-cyan-400', '37': 'text-gray-100', '90': 'text-gray-400', '91': 'text-red-300',
         '92': 'text-green-300', '93': 'text-yellow-300', '94': 'text-blue-300', '95': 'text-purple-300', '96': 'text-cyan-300',
         '97': 'text-white'}


def ansi_html(texto):
    """Cores ANSI viram classes do Tailwind (o resto do texto é escapado)."""
    texto = str(escape(texto)).replace('\x1b[0m', '</span>')
    return re.sub(r'\x1b\[(\d+)(;\d+)?m', lambda m: f'<span class="{CORES.get(m.group(1), "text-gray-300")}">', texto)


class _UnixHTTP(http.client.HTTPConnection):
    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(10)
        self.sock.connect(DOCKER_SOCK)


def _docker_logs(container, linhas):
    """docker logs --tail pela API do Docker (socket montado no container)."""
    con = _UnixHTTP('localhost')
    con.request('GET', f'/containers/{container}/logs?stdout=1&stderr=1&tail={linhas}')
    r = con.getresponse()
    corpo = r.read()
    if r.status != 200:
        raise RuntimeError(f'Docker respondeu {r.status}')
    # Sem TTY, cada pedaço vem com 8 bytes de cabeçalho (fluxo, 3 bytes zerados, tamanho)
    saida, i = bytearray(), 0
    while i + 8 <= len(corpo) and corpo[i] in (0, 1, 2) and corpo[i + 1:i + 4] == b'\0\0\0':
        tamanho = struct.unpack('>I', corpo[i + 4:i + 8])[0]
        saida += corpo[i + 8:i + 8 + tamanho]
        i += 8 + tamanho
    return (saida if i else corpo).decode('utf-8', 'replace')


def logs(linhas=300):
    try:
        return ansi_html(_docker_logs('ml-jrf', linhas))
    except (OSError, RuntimeError, http.client.HTTPException):
        return 'Erro ao obter logs...'
