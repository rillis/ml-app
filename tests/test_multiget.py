import pytest

from app.ferramentas.comum import ml


class Cliente:
    """Responde o multiget com o status pedido e o /items/{id} normal (404 para MLB0000000404)."""

    def __init__(self, status_lote):
        self.status_lote = status_lote
        self.chamadas = []

    def get(self, caminho, params=None, repetir_403=True):
        self.chamadas.append(caminho)
        if caminho == '/items':
            if self.status_lote:
                raise ml.MLError(self.status_lote, caminho, '{"error":"ResourceDeprecated"}')
            return [{'code': 200, 'body': {'id': i}} for i in params['ids'].split(',')]
        iid = caminho.rsplit('/', 1)[1]
        if iid == 'MLB0000000404':
            raise ml.MLError(404, caminho, 'not found')
        return {'id': iid}


def test_multiget_lote_ok():
    c = Cliente(None)
    r = ml.multiget(c, ['MLB0000000001', 'MLB0000000002'], 'id')
    assert [x['body']['id'] for x in r] == ['MLB0000000001', 'MLB0000000002']
    assert c.chamadas == ['/items']


def test_multiget_403_le_um_por_um():
    c = Cliente(403)
    r = ml.multiget(c, ['MLB0000000001', 'MLB0000000404'], 'id')
    assert r == [{'code': 200, 'body': {'id': 'MLB0000000001'}}, {'code': 404, 'body': {'id': 'MLB0000000404'}}]
    assert c.chamadas == ['/items', '/items/MLB0000000001', '/items/MLB0000000404']


def test_multiget_outro_erro_sobe():
    with pytest.raises(ml.MLError):
        ml.multiget(Cliente(500), ['MLB0000000001'], 'id')
