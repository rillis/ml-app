"""Importação do CSV da extensão na última busca da Margem."""
import io
import json

import pytest

from app.ferramentas import jobs
from app.ferramentas.margem import coleta, editar, importar

CAB = 'codigo;sku;preco;tarifa;frete_gratis;custo_envio\r\n'


def csv_de(*linhas):
    return ('\ufeff' + CAB + ''.join(f'"{l.replace(";", chr(34) + ";" + chr(34))}"\r\n' for l in linhas)).encode()


@pytest.fixture()
def banco():
    path = coleta.DADOS / 'margem.db'
    path.unlink(missing_ok=True)
    db = coleta.abrir_db(path)
    for n, (i, preco, taxa, adc, frete) in enumerate([
            ('MLB0000000001', 100, 12, 0, 20), ('MLB0000000002', 50, 12, 6.5, 0), ('MLB0000000003', 60.3, 12, 8.5, 0)]):
        db.execute('INSERT INTO itens (id, ordem, sku, preco, taxa, adc, frete, ok) VALUES (?,?,?,?,?,?,?,1)',
                   (i, n, 'ABC-001', preco, taxa, adc, frete))
    coleta.meta(db, 'concluida', 1)
    yield db
    db.close()
    for p in (path, importar.RECEBIDO, importar.DIVERGENTE, editar.HISTORICO):
        p.unlink(missing_ok=True)


def valores(db, item):
    return tuple(db.execute('SELECT preco, taxa, adc, frete FROM itens WHERE id=?', (item,)).fetchone())


def test_numero():
    assert [importar.numero(x) for x in ('1.234,56', '120,5', '29', '1.234', 'R$ 10', '-', '')] == [1234.56, 120.5, 29, 1234, 10, None, None]
    with pytest.raises(ValueError):
        importar.numero('abc')


def test_percentual_volta_a_tarifa_inteira():
    assert importar.percentual(14.82, 123.46) == 12
    assert importar.percentual(34.02, 200.1) == 17


def test_so_as_diferencas(banco):
    r = importar.comparar(banco, csv_de('MLB0000000001;X;110;15,4;sim;20', 'MLB0000000002;X;50;6;sim;7',
                                        'MLB0000000003;X;60,3;7,24;não;8,5', 'MLB0000000009;X;10;1;não;5'))
    assert {m['item']: m['novos'] for m in r['mudancas']} == {
        'MLB0000000001': {'preco': 110, 'taxa': 14}, 'MLB0000000002': {'frete': 7, 'adc': 0}}
    assert r['fora'] == ['MLB0000000009'] and r['sem_csv'] == 0 and not r['problemas']


def test_vazio_nao_muda(banco):
    r = importar.comparar(banco, csv_de('MLB0000000001;X;;-;sim;', 'MLB0000000002;X;50;6;;9'))
    assert r['mudancas'] == [] and len(r['problemas']) == 2 and r['sem_csv'] == 1


def test_previa_nao_grava_e_aplicar_grava(cliente, banco):
    importar.DIVERGENTE.write_text(json.dumps([{'codigo': 'MLB0000000001', 'campo': 'frete', 'painel': 30}]))
    dados = csv_de('MLB0000000001;X;100;12;sim;25,5')
    r = cliente.post('/ferramentas/api/margem/importar', data={'arquivo': (io.BytesIO(dados), 'anuncios.csv')})
    assert r.status_code == 200 and len(r.json['mudancas']) == 1
    assert valores(banco, 'MLB0000000001') == (100, 12, 0, 20)
    importar.aplicar(importar.RECEBIDO.read_bytes())
    assert valores(banco, 'MLB0000000001') == (100, 12, 0, 25.5)
    assert json.loads(editar.HISTORICO.read_text())[0]['origem'] == 'csv'
    assert json.loads(importar.DIVERGENTE.read_text())[0]['painel'] == 25.5
    with pytest.raises(SystemExit):
        importar.aplicar(dados)


def test_recusa_arquivo_errado(cliente, banco):
    for nome, dados in (('a.xlsx', b'x'), ('a.csv', b'a;b\r\n1;2\r\n'), ('a.csv', b'')):
        assert cliente.post('/ferramentas/api/margem/importar', data={'arquivo': (io.BytesIO(dados), nome)}).status_code == 400
    assert cliente.post('/ferramentas/api/job', json={'tipo': 'importar', 'id': '../x'}).status_code == 400


def test_tarefa_chama_o_modulo():
    assert jobs._passos('importar', {'id': 'a' * 16})[0][1]() == ['-m', 'app.ferramentas.margem.importar', '--id', 'a' * 16]
