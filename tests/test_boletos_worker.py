"""Aviso dos boletos (níveis, menções e lembrete) e o agendador do worker."""
import json
from datetime import date, datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

from app import worker
from app.boletos import alerta as boletos

FUSO = ZoneInfo('America/Sao_Paulo')


def test_classificar():
    assert boletos.classificar(False, -1) == 'critico'
    assert boletos.classificar(True, -1) == 'critico'
    assert boletos.classificar(False, 3) == 'urgente'
    assert boletos.classificar(False, 7) == 'atencao'
    assert boletos.classificar(True, 0) == 'atencao'
    assert boletos.classificar(True, 3) is None
    assert boletos.classificar(False, 8) is None


def test_vencimento_pula_fim_de_semana_e_feriado():
    sabado = date(2026, 11, 28)
    assert boletos.calcular_vencimento_real(sabado, set()) == date(2026, 11, 30)
    assert boletos.calcular_vencimento_real(sabado, {date(2026, 11, 30)}) == date(2026, 12, 1)


def _boleto(desc, venc, agendado=0, valor='10.00'):
    return {'descricao': desc, 'data_vencimento': venc, 'agendado': agendado, 'valor': Decimal(valor)}


def test_processar_menciona_em_cascata(monkeypatch, capsys):
    monkeypatch.setattr(boletos, 'buscar_dados', lambda: ([_boleto('Luz', date(2020, 1, 2))], set()))
    monkeypatch.setattr(boletos.config, 'BOLETOS_CARGO_CRITICO', '1')
    monkeypatch.setattr(boletos.config, 'BOLETOS_CARGO_URGENTE', '2')
    monkeypatch.setattr(boletos.config, 'BOLETOS_CARGO_ATENCAO', '3')
    monkeypatch.setattr(boletos, 'NIVEIS', [{**n, 'cargo': c} for n, c in zip(boletos.NIVEIS, '123')])
    boletos.processar(dry_run=True)
    payload = json.loads(capsys.readouterr().out)
    assert payload['allowed_mentions']['roles'] == ['1', '2', '3']  # crítico marca todos os cargos abaixo
    assert payload['content'].endswith('<@&1> <@&2> <@&3>')
    assert 'CRÍTICO' in payload['embeds'][0]['title'] and 'Luz' in payload['embeds'][0]['description']


def test_lembrete_sem_critico_nao_envia(monkeypatch):
    monkeypatch.setattr(boletos, 'buscar_dados', lambda: ([], set()))
    monkeypatch.setattr(boletos.discord, 'enviar', lambda *a, **k: (_ for _ in ()).throw(AssertionError('enviou')))
    boletos.processar(lembrete=True)


def test_agendador_hora_tolerancia_e_uma_vez_por_dia():
    agenda = [('a', '08:00', None), ('b', '14:00', None)]
    dia = datetime(2026, 11, 30, 7, 59, tzinfo=FUSO)
    assert worker.pendentes(dia, {}, agenda) == []
    assert [n for n, _ in worker.pendentes(dia.replace(hour=8, minute=0), {}, agenda)] == ['a']
    assert [n for n, _ in worker.pendentes(dia.replace(hour=9, minute=30), {}, agenda)] == ['a']
    assert worker.pendentes(dia.replace(hour=10, minute=1), {}, agenda) == []  # passou da tolerância
    assert worker.pendentes(dia.replace(hour=8, minute=5), {'a': '2026-11-30'}, agenda) == []
    assert [n for n, _ in worker.pendentes(dia.replace(hour=15), {'a': '2026-11-30'}, agenda)] == ['b']
