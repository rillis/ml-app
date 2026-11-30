"""Boletos: regras de vencimento e nível, formato da API, validações da gravação e o resumo da home."""
from datetime import date, datetime
from decimal import Decimal

import pytest

from app.boletos import regras, rotas


def test_regras_iguais_as_do_php():
    sabado, feriado = date(2026, 11, 28), date(2026, 11, 30)
    assert regras.vencimento_real(sabado, {feriado}) == date(2026, 12, 1)
    assert regras.dias_ate(date(2026, 12, 1), date(2026, 11, 30)) == 1
    casos = [((True, False, -5), 'pago'), ((False, True, -1), 'critico'), ((False, False, 3), 'urgente'),
             ((False, False, 7), 'atencao'), ((False, True, 0), 'atencao'), ((False, True, 1), 'ok'),
             ((False, False, 8), 'ok')]
    for args, esperado in casos:
        assert regras.nivel(*args) == esperado


class _Con:
    """Conexão falsa: responde às consultas pela ordem das regras e guarda os comandos."""

    def __init__(self, respostas=None):
        self.respostas, self.comandos = respostas or {}, []

    def cursor(self):
        con = self

        class C:
            def __enter__(s):
                return s

            def __exit__(s, *a):
                pass

            def execute(s, sql, args=None):
                con.comandos.append((sql, args))
                s.r = next((v for k, v in con.respostas.items() if k in sql), [])

            def fetchone(s):
                return s.r[0] if s.r else None

            def fetchall(s):
                return s.r
        return C()


def test_listar_no_formato_do_php():
    con = _Con({'FROM boletos': [{'id': 7, 'data_vencimento': date(2026, 11, 28), 'valor': Decimal('10.5'),
                                  'agendado': 0, 'pago': 0, 'created_at': datetime(2026, 11, 1, 8, 5, 3),
                                  'deleted_at': None}],
                'feriados': [{'data': date(2026, 11, 30)}]})
    [b] = rotas.listar(con, dia=date(2026, 11, 27))
    assert b['valor'] == '10.50' and b['created_at'] == '2026-11-01 08:05:03' and b['data_vencimento'] == '2026-11-28'
    assert b['data_vencimento_real'] == '2026-12-01' and b['dias'] == 4 and b['nivel'] == 'atencao'


def test_adicionar_valida_tudo_antes_de_gravar():
    con = _Con({'codigo_boleto = %s': [{'id': 1}]})
    r = rotas.adicionar(con, [{'codigo_boleto': 'A'}, {'codigo_boleto': 'B'}, {'codigo_boleto': 'B'}])
    assert r['erro'] == 'Corrija os boletos indicados. Nada foi salvo.'
    assert [e['indice'] for e in r['erros']] == [0, 1, 2]
    assert not any(s.startswith(('INSERT', 'UPDATE')) for s, _ in con.comandos)
    assert rotas.adicionar(con, []) == {'erro': 'Nenhum boleto informado.'}


def test_adicionar_e_preencher_placeholder():
    con = _Con({'pago = 0 AND valor = 0': [{'id': 9}]})
    novos = [{'data_vencimento': '2026-12-10', 'descricao': 'Luz', 'codigo_boleto': '', 'valor': '50'},
             {'data_vencimento': '2026-12-11', 'descricao': 'Água', 'codigo_boleto': 'X1', 'valor': '30', 'placeholder_id': 9}]
    assert rotas.adicionar(con, novos) == {'sucesso': True, 'quantidade': 2}
    gravados = [(s.split()[0], a) for s, a in con.comandos if s.startswith(('INSERT', 'UPDATE'))]
    assert gravados == [('INSERT', ['2026-12-10', 'Luz', None, '50', 'rillis']),
                        ('UPDATE', ['2026-12-11', 'Água', 'X1', '30', 'rillis', 9])]


def test_status_pago_marca_agendado_e_campo_fixo():
    con = _Con()
    rotas.mudar_status(con, {'id': 3, 'campo': 'pago', 'valor': 1})
    rotas.mudar_status(con, {'id': 3, 'campo': 'qualquer; DROP', 'valor': 0})
    assert con.comandos[0][0].startswith('UPDATE boletos SET pago = 1, agendado = 1')
    assert con.comandos[1][0].startswith('UPDATE boletos SET agendado = %s')


def test_acao_invalida(cliente):
    assert cliente.post('/boletos/api/sumir', json={}).get_json() == {'erro': 'Ação inválida'}


def test_resumo_da_home_so_na_rede_local(cliente, monkeypatch):
    monkeypatch.setattr(rotas, 'resumo_home', lambda con: {'ok': True})

    class _Abre:
        def __enter__(self):
            return None

        def __exit__(self, *a):
            pass
    monkeypatch.setattr(rotas.db, 'conectar', lambda banco: _Abre())
    assert cliente.get('/home/resumo.php').get_json() == {'ok': True}
    assert cliente.get('/home/resumo.php', headers={'CF-Ray': 'x'}).status_code == 404
    assert cliente.get('/home/resumo.php', environ_base={'REMOTE_ADDR': '8.8.8.8'}).status_code == 404


def test_resumo_conta_niveis(monkeypatch):
    con = _Con({'FROM ml_boletos.boletos': [{'data_vencimento': date(2026, 11, 20), 'agendado': 0},
                                             {'data_vencimento': date(2026, 12, 2), 'agendado': 0},
                                             {'data_vencimento': date(2026, 12, 30), 'agendado': 0}],
                'meses_salvos': [{'ok': 1}], 'ml_vendas.pedidos': [{'hoje': 1, 'mes': 9}],
                'sincronizacoes': [{'fim': datetime(2026, 11, 30, 10, 0)}]})
    r = rotas.resumo_home(con, datetime(2026, 11, 30, 12, tzinfo=regras.FUSO))
    assert r['boletos'] == {'critico': 1, 'urgente': 1, 'atencao': 0}
    assert r['contas'] == {'mes': '2026-11-01', 'rotulo': 'nov/26', 'salvo': True}
    assert r['vendas'] == {'hoje': 1, 'mes': 9, 'atualizado': '2026-11-30 10:00:00'}


@pytest.mark.parametrize('caminho', ['/boletos/', '/boletos/insights/'])
def test_paginas(cliente, caminho):
    r = cliente.get(caminho)
    assert r.status_code == 200 and 'href="/boletos/" aria-current="page"' in r.get_data(as_text=True)


def test_arquivos_e_enderecos_antigos(cliente):
    assert cliente.get('/boletos/boleto-pdf.js').status_code == 200
    assert cliente.get('/boletos/vendor/pdfjs/pdf.min.js').status_code == 200  # as Contas também usam
    assert cliente.get('/boletos/insights.php').headers['Location'].endswith('/boletos/insights/')
