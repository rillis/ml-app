"""Projeção (em /projecao/): agregados das vendas copiadas no ml_vendas e os botões que atualizam a cópia.

A API mantém o formato do antigo api.php ("error" com HTTP 500 nas falhas). O botão Atualizar do Full também
chama /projecao/api/atualizar.
"""
import json
import logging

from flask import Blueprint, jsonify, render_template

from app import db, vendas

log = logging.getLogger('projecao')


def _texto(valor):
    """Data/hora no formato que o PHP devolvia ('2026-11-30' ou '2026-11-30 12:11:30')."""
    if valor is None:
        return None
    return valor.strftime('%Y-%m-%d %H:%M:%S') if hasattr(valor, 'hour') else valor.isoformat()


def dados(con):
    """Agregados por dia para a tela (canceladas ficam de fora, exceto em 'cancelados')."""
    dias = db.consultar(con, """SELECT DATE(data_venda) AS dia, logistica,
            COUNT(DISTINCT COALESCE(pack_id, id)) AS vendas, SUM(total) AS faturamento
        FROM pedidos WHERE NOT cancelada GROUP BY dia, logistica ORDER BY dia""")
    cancelados = db.consultar(con, """SELECT DATE(data_venda) AS dia, logistica,
            COUNT(DISTINCT COALESCE(pack_id, id)) AS vendas, SUM(total) AS valor
        FROM pedidos WHERE cancelada GROUP BY dia, logistica ORDER BY dia""")
    skus = db.consultar(con, """SELECT DATE(p.data_venda) AS dia, i.sku, p.logistica, i.tipo_anuncio,
            SUM(i.qtd) AS unidades, SUM(i.qtd * i.preco) AS faturamento
        FROM itens i JOIN pedidos p ON p.id = i.pedido_id
        WHERE NOT p.cancelada GROUP BY dia, i.sku, p.logistica, i.tipo_anuncio ORDER BY dia""")
    # Título do anúncio mais recente de cada SKU
    titulos = {l['sku']: l['titulo'] for l in db.consultar(con, """SELECT i.sku, i.titulo FROM itens i
        JOIN pedidos p ON p.id = i.pedido_id
        JOIN (SELECT i2.sku, MAX(p2.data_venda) AS ultima FROM itens i2 JOIN pedidos p2 ON p2.id = i2.pedido_id
              GROUP BY i2.sku) u ON u.sku = i.sku AND u.ultima = p.data_venda""")}
    # Feriados nacionais cadastrados para os boletos: base da comparação por dias úteis
    feriados = [l['d'] for l in db.consultar(con, "SELECT DATE_FORMAT(data, '%Y-%m-%d') AS d FROM ml_boletos.feriados "
                                                  "WHERE data >= '2024-01-01' ORDER BY data")]
    # Anúncios que venderam e não existem mais, pelo histórico todo (cada linha: anúncio + SKU)
    extintos = db.consultar(con, """SELECT e.anuncio, e.sku, e.equivalentes,
            SUM(i.qtd) AS unidades, SUM(i.qtd * i.preco) AS faturamento, SUM(IF(p.logistica = 'full', i.qtd, 0)) AS unidades_full,
            GROUP_CONCAT(DISTINCT i.tipo_anuncio) AS tipos, DATE(MAX(p.data_venda)) AS ultima,
            SUBSTRING_INDEX(GROUP_CONCAT(i.titulo ORDER BY p.data_venda DESC SEPARATOR '\\n'), '\\n', 1) AS titulo
        FROM anuncios_extintos e
        JOIN itens i ON i.anuncio = e.anuncio AND i.sku = e.sku
        JOIN pedidos p ON p.id = i.pedido_id AND NOT p.cancelada
        GROUP BY e.anuncio, e.sku, e.equivalentes ORDER BY unidades DESC, faturamento DESC""")
    sinc = db.um(con, 'SELECT fim, modo, pedidos, erro FROM sincronizacoes WHERE fim IS NOT NULL ORDER BY id DESC LIMIT 1')
    ultima_ok = db.um(con, 'SELECT MAX(fim) AS m FROM sincronizacoes WHERE erro IS NULL')['m']
    verificado = db.um(con, 'SELECT MAX(verificado) AS m FROM anuncios_extintos')['m']
    full = lambda l: 1 if l['logistica'] == 'full' else 0  # noqa: E731
    return {
        'dias': [[_texto(d['dia']), full(d), int(d['vendas']), float(d['faturamento'])] for d in dias],
        'skus': [[_texto(s['dia']), s['sku'], full(s), 1 if s['tipo_anuncio'] == 'gold_pro' else 0, int(s['unidades']),
                  float(s['faturamento'])] for s in skus],
        'cancelados': [[_texto(c['dia']), full(c), int(c['vendas']), float(c['valor'])] for c in cancelados],
        'titulos': titulos,
        'feriados': feriados,
        'extintosVerificado': _texto(verificado),
        'extintos': [{
            'anuncio': e['anuncio'], 'sku': e['sku'], 'titulo': e['titulo'], 'tipos': str(e['tipos'] or '').split(','),
            'unidades': int(e['unidades']), 'unidadesFull': int(e['unidades_full']), 'faturamento': float(e['faturamento']),
            'ultima': _texto(e['ultima']), 'equivalentes': json.loads(e['equivalentes']),
        } for e in extintos],
        'sincronizacao': {'ultima_ok': _texto(ultima_ok),
                          'ultima': {**sinc, 'fim': _texto(sinc['fim'])} if sinc else None},
    }


def criar_blueprint():
    app = Blueprint('projecao', __name__, url_prefix='/projecao')

    @app.get('/')
    def pagina():
        return render_template('projecao.html', pagina='/projecao/')

    @app.get('/api/dados')
    def api_dados():
        with db.conectar('ml_vendas') as con:
            return jsonify(dados(con))

    @app.post('/api/atualizar')
    def api_atualizar():
        """Copia do ML o que mudou desde a última vez (pedidos, estoque Full e extintos)."""
        try:
            return jsonify(vendas.atualizar())
        except Exception as e:
            log.exception('Falha ao atualizar as vendas')
            return jsonify({'error': str(e) or 'Falha ao atualizar'}), 500

    @app.post('/api/extintos')
    def api_extintos():
        """Refaz agora a conferência dos anúncios que não existem mais."""
        try:
            return jsonify(vendas.conferir_extintos())
        except Exception as e:
            log.exception('Falha ao conferir os anúncios extintos')
            return jsonify({'error': str(e) or 'Falha ao conferir os anúncios'}), 500

    return app
