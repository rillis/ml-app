"""Regras dos boletos: vencimento real (dia útil), dias até vencer e nível de alerta.

Valem para a tela dos Boletos, a Dash, o resumo da home e o aviso do Discord.

    critico  vencido (agendado ou não)
    urgente  não agendado, vence em 0 a 3 dias
    atencao  não agendado, vence em 4 a 7 dias; ou agendado e vence hoje
    ok       o resto
    pago     já pago (fica fora dos níveis)
"""
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

FUSO = ZoneInfo('America/Sao_Paulo')

# Classes Tailwind de cada nível (borda esquerda, fundo e selo). As cores batem com as do Discord.
NIVEIS = {
    'critico': {'rotulo': 'Crítico', 'borda': 'border-l-red-500', 'fundo': 'bg-red-900/30', 'selo': 'bg-red-500 text-white animate-pulse'},
    'urgente': {'rotulo': 'Urgente', 'borda': 'border-l-orange-500', 'fundo': 'bg-orange-900/25', 'selo': 'bg-orange-500 text-white'},
    'atencao': {'rotulo': 'Atenção', 'borda': 'border-l-yellow-500', 'fundo': 'bg-yellow-900/20', 'selo': 'bg-yellow-500 text-gray-900'},
    'ok': {'rotulo': 'Ok', 'borda': 'border-l-blue-500', 'fundo': 'bg-gray-800', 'selo': 'bg-blue-500/15 text-blue-300'},
    'pago': {'rotulo': 'Pago', 'borda': 'border-l-gray-600', 'fundo': 'bg-gray-800', 'selo': 'bg-gray-700 text-gray-400'},
}


def hoje():
    """Data de hoje no fuso da loja."""
    return datetime.now(FUSO).date()


def vencimento_real(data_base, feriados):
    """Passa para o próximo dia útil se cair em fim de semana ou feriado (feriados: conjunto de date)."""
    d = data_base
    while d.weekday() >= 5 or d in feriados:
        d += timedelta(days=1)
    return d


def dias_ate(vencimento, dia=None):
    """Dias entre hoje e o vencimento: negativo = vencido, 0 = hoje."""
    return (vencimento - (dia or hoje())).days


def nivel(pago, agendado, dias):
    if pago:
        return 'pago'
    if dias < 0:
        return 'critico'
    if not agendado and dias <= 3:
        return 'urgente'
    if not agendado and dias <= 7:
        return 'atencao'
    if agendado and dias == 0:
        return 'atencao'
    return 'ok'


def prazo_texto(dias):
    """Texto curto do prazo: "venceu há 2d", "hoje", "amanhã", "em 5d"."""
    if dias < 0:
        return f'venceu há {abs(dias)}d'
    if dias == 0:
        return 'hoje'
    if dias == 1:
        return 'amanhã'
    return f'em {dias}d'


def feriados(con):
    """Feriados da tabela ml_boletos.feriados, como conjunto de date."""
    with con.cursor() as cur:
        cur.execute('SELECT data FROM ml_boletos.feriados')
        return {l['data'] if isinstance(l, dict) else l[0] for l in cur.fetchall()}


def para_data(valor):
    return valor if isinstance(valor, date) else date.fromisoformat(str(valor))
