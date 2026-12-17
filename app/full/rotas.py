"""Full (em /full/): estoque dos anúncios no Full e as vendas pelo Full, para a sugestão de envio (feita na tela).

Lê as tabelas que a cópia do ML (app/vendas) grava. O botão Atualizar da tela chama /projecao/api/atualizar.
A foto do preço antigo e os avisos de estoque ficam em app/full/lote.py.
"""
import json
import logging

from flask import Blueprint, jsonify, render_template

from app import db, vendas
from app.full import lote

log = logging.getLogger('full')


def _texto(valor):
    if valor is None:
        return None
    return valor.strftime('%Y-%m-%d %H:%M:%S') if hasattr(valor, 'hour') else valor.isoformat()


def dados(con):
    # Uma linha por anúncio (e variação). Anúncios que dividem o mesmo estoque levam a lista dos outros.
    anuncios = []
    for e in db.consultar(con, 'SELECT inventory_id, disponivel, indisponivel, anuncios FROM full_anuncios'):
        lista = json.loads(e['anuncios'] or '[]') or []
        for a in lista:
            anuncios.append({
                'inventory': e['inventory_id'], 'anuncio': a['id'], 'variacao': a.get('variacao'),
                'sku': a.get('sku') or '', 'titulo': a.get('titulo') or '', 'ativo': a.get('status') == 'active',
                'subStatus': a.get('sub_status'), 'disponivel': int(e['disponivel']), 'indisponivel': int(e['indisponivel']),
                'compartilha': [x['id'] for x in lista if x['id'] != a['id']],
            })
    # Unidades vendidas pelo Full por anúncio, variação e dia, nos últimos 90 dias (canceladas fora)
    vendas = db.consultar(con, """SELECT i.anuncio, i.variacao, DATE(p.data_venda) AS dia, SUM(i.qtd) AS unidades
        FROM itens i JOIN pedidos p ON p.id = i.pedido_id
        WHERE NOT p.cancelada AND p.logistica = 'full' AND p.data_venda >= CURDATE() - INTERVAL 90 DAY
        GROUP BY i.anuncio, i.variacao, dia ORDER BY dia""")
    # Estoque local (aba Estoque), para saber se dá para mandar o que for sugerido
    local = {l['sku'].upper(): int(l['qtd']) for l in db.consultar(con, 'SELECT sku, qtd FROM ml_estoque.estoque')}
    ultima_ok = db.um(con, 'SELECT MAX(fim) AS m FROM sincronizacoes WHERE erro IS NULL')['m']
    estoque_em = db.um(con, 'SELECT MAX(COALESCE(lido_em, atualizado_em)) AS m FROM full_anuncios')['m']
    # Lote do preço antigo por estoque e avisos dos últimos 30 dias
    lotes = {l['inventory_id']: {'qtd': int(l['qtd']), 'vendidas': int(l['vendidas']), 'acabouEm': _texto(l['acabou_em']),
                                 'avisadoEm': _texto(l['avisado_em']), 'precoMudadoEm': _texto(l['preco_mudado_em'])}
             for l in db.consultar(con, 'SELECT * FROM full_lote_antigo')}
    foto_em = db.um(con, 'SELECT MAX(foto_em) AS m FROM full_lote_antigo')['m']
    avisos = [{'em': _texto(a['criado_em']), 'inventory': a['inventory_id'], 'tipo': a['tipo'],
               'qtd': None if a['qtd'] is None else int(a['qtd']), 'anuncio': a['anuncio'], 'sku': a['sku']}
              for a in db.consultar(con, 'SELECT * FROM full_avisos WHERE criado_em >= NOW() - INTERVAL 30 DAY '
                                         'ORDER BY criado_em DESC, id DESC LIMIT 300')]
    return {
        'anuncios': anuncios,
        'vendas': [[v['anuncio'], None if v['variacao'] is None else int(v['variacao']), _texto(v['dia']), int(v['unidades'])]
                   for v in vendas],
        'local': local,
        'sincronizacao': {'ultima_ok': _texto(ultima_ok), 'estoque_em': _texto(estoque_em)},
        'lote': lotes, 'fotoEm': _texto(foto_em), 'avisos': avisos,
    }


def criar_blueprint():
    app = Blueprint('full', __name__, url_prefix='/full')

    @app.get('/')
    def pagina():
        return render_template('full.html', pagina='/full/')

    @app.get('/api/dados')
    def api_dados():
        with db.conectar('ml_vendas') as con:
            return jsonify(dados(con))

    @app.post('/api/foto')
    def api_foto():
        """Atualiza tudo e tira a foto do preço antigo com o estoque disponível de agora (substitui a anterior)."""
        try:
            r = vendas.atualizar()
            if (r.get('full') or {}).get('erro'):
                return jsonify({'error': 'O estoque Full não atualizou: ' + r['full']['erro']}), 502
            with db.conectar('ml_vendas', autocommit=True) as con:
                return jsonify(lote.tirar_foto(con))
        except Exception as e:
            log.exception('Falha na foto do preço antigo')
            return jsonify({'error': str(e) or 'Falha na foto'}), 500

    return app
