"""Etiquetas: página, lista das vendas, processamento em lote e os PDFs (em /etiquetas/)."""
import io
import logging
import re
import threading
import time

from flask import Blueprint, abort, jsonify, render_template, request, send_file, send_from_directory

from app.etiquetas import config, mensagem, pdfs, processamento, vendas
from app import ml
from app.etiquetas.ml import MLClient, MLError
from app.ferias import contas as ml_contas

log = logging.getLogger('web')
RE_PASTA = re.compile(r'^\d{8}-\d{4}\d{0,2}$')

_clientes = {}  # conta (token do ml-tokens) -> MLClient
_cache = {}     # conta -> {'quando', 'vendas'}
_cache_lock = threading.Lock()


def _cliente(conta=''):
    conta = conta or ml.token_padrao()
    with _cache_lock:
        if conta not in _clientes:
            _clientes[conta] = MLClient(token=conta or None)
        return _clientes[conta]


def _listar(forcar=False, conta=''):
    """Vendas da conta (sem conta, a padrão), com cache curto por conta."""
    conta = conta or ml.token_padrao()
    cliente = _cliente(conta)
    with _cache_lock:
        c = _cache.setdefault(conta, {'quando': 0.0, 'vendas': None})
        if forcar or c['vendas'] is None or time.time() - c['quando'] > config.CACHE_VENDAS_SEGUNDOS:
            c['vendas'] = vendas.listar(cliente)
            c['quando'] = time.time()
        return c['vendas'], c['quando']


class ContaInvalida(Exception):
    pass


def _conta_pedida():
    """Conta do pedido (`conta` na URL ou no JSON); sem ela, a padrão do ml-app."""
    corpo = request.get_json(silent=True) if request.is_json else None
    conta = str(request.args.get('conta') or (corpo or {}).get('conta') or ml.token_padrao()).strip()
    lista, _ = ml_contas.listar()
    if conta != ml.token_padrao() and all(c['conta'] != conta for c in lista):
        raise ContaInvalida(f'Conta {conta} não está no ml-tokens.')
    return conta


def criar_blueprint():
    app = Blueprint('etiquetas', __name__, url_prefix='/etiquetas')

    def _exigir_json():
        if not request.is_json:
            abort(415)

    @app.get('/')
    def index():
        return render_template('etiquetas.html', pagina='/etiquetas/')

    @app.errorhandler(ContaInvalida)
    def conta_invalida(err):
        return jsonify({'erro': str(err)}), 400

    @app.get('/api/contas')
    def api_contas():
        lista, aviso = ml_contas.listar()
        return jsonify({'contas': lista, 'padrao': ml.token_padrao(), 'aviso': aviso})

    @app.get('/api/vendas')
    def api_vendas():
        conta = _conta_pedida()
        try:
            lista, quando = _listar(forcar=request.args.get('atualizar') == '1', conta=conta)
        except MLError as err:
            log.error('Falha ao listar vendas: %s', err)
            return jsonify({'erro': str(err)}), 502
        job = processamento.em_andamento()
        em_lote = {v['venda'] for v in job['vendas']} if job else set()
        return jsonify({
            'conta': conta,
            'atualizado_em': quando,
            'vendas': [{**v, 'em_processamento': v['venda'] in em_lote} for v in lista],
        })

    @app.post('/api/personalizado')
    def api_personalizado():
        """Confere os códigos colados para o lote personalizado (só leitura)."""
        _exigir_json()
        cods = vendas.codigos((request.get_json(silent=True) or {}).get('texto'))
        if not cods:
            return jsonify({'erro': 'Cole os códigos das vendas, separados por vírgula.'}), 400
        if len(cods) > vendas.MAX_PERSONALIZADO:
            return jsonify({'erro': f'No máximo {vendas.MAX_PERSONALIZADO} vendas por lote.'}), 400
        try:
            achadas, problemas = vendas.buscar(_cliente(_conta_pedida()), cods)
        except MLError as err:
            return jsonify({'erro': str(err)}), 502
        job = processamento.em_andamento()
        em_lote = {str(v['venda']) for v in job['vendas']} if job else set()
        return jsonify({'vendas': [{**v, 'em_processamento': str(v['venda']) in em_lote} for v in achadas],
                        'problemas': problemas})

    @app.post('/api/processar')
    def api_processar():
        _exigir_json()
        dados = request.get_json(silent=True) or {}
        ordem = list(dict.fromkeys(str(x) for x in dados.get('vendas') or []))
        pedidas = set(ordem)
        if not pedidas:
            return jsonify({'erro': 'Nenhuma venda selecionada.'}), 400
        conta = _conta_pedida()
        try:
            if dados.get('personalizado'):  # confere de novo, venda por venda, inclusive as já impressas
                if len(pedidas) > vendas.MAX_PERSONALIZADO:
                    return jsonify({'erro': f'No máximo {vendas.MAX_PERSONALIZADO} vendas por lote.'}), 400
                lista, _ = vendas.buscar(_cliente(conta), ordem)
            else:
                lista, _ = _listar(forcar=True, conta=conta)  # confere com a situação atual antes de emitir
        except MLError as err:
            return jsonify({'erro': str(err)}), 502
        pedidas_lista = [v for v in lista if str(v['venda']) in pedidas]
        escolhidas = [v for v in pedidas_lista if not v.get('sem_dados_fiscais')]
        if pedidas_lista and not escolhidas:
            return jsonify({'erro': 'Anúncio sem dados fiscais: corrija o anúncio no ML antes de emitir a NF.'}), 409
        if not escolhidas:
            return jsonify({'erro': 'As vendas selecionadas não estão mais pendentes. Atualize a lista.'}), 409
        try:
            job = processamento.criar(escolhidas, conta, ml_contas.rotulo(conta))
        except processamento.LoteEmAndamento as err:
            return jsonify({'erro': str(err)}), 409
        return jsonify(job), 202

    @app.post('/api/copiar')
    def api_copiar():
        """Texto da mensagem (sem a saudação) das vendas selecionadas, na ordem da lista."""
        _exigir_json()
        pedidas = {str(x) for x in (request.get_json(silent=True) or {}).get('vendas') or []}
        if not pedidas:
            return jsonify({'erro': 'Nenhuma venda selecionada.'}), 400
        try:
            lista, _ = _listar(conta=_conta_pedida())
        except MLError as err:
            return jsonify({'erro': str(err)}), 502
        escolhidas = [v for v in lista if str(v['venda']) in pedidas]
        if not escolhidas:
            return jsonify({'erro': 'As vendas selecionadas não estão mais na lista. Atualize.'}), 409
        return jsonify({'texto': mensagem.texto_para_copiar(escolhidas)})

    @app.post('/api/emitir')
    def api_emitir():
        """Só pede a NF das vendas aguardando NF, sem processamento."""
        _exigir_json()
        pedidas = {str(x) for x in (request.get_json(silent=True) or {}).get('vendas') or []}
        if not pedidas:
            return jsonify({'erro': 'Nenhuma venda selecionada.'}), 400
        conta = _conta_pedida()
        try:
            lista, _ = _listar(forcar=True, conta=conta)  # confere a situação atual antes de emitir
        except MLError as err:
            return jsonify({'erro': str(err)}), 502
        job = processamento.em_andamento()
        em_lote = {str(v['venda']) for v in job['vendas']} if job else set()
        escolhidas = [v for v in lista if str(v['venda']) in pedidas and str(v['venda']) not in em_lote
                      and v['situacao'] == vendas.NF_PENDENTE and not v.get('sem_dados_fiscais')]
        if not escolhidas:
            return jsonify({'erro': 'Nenhuma das vendas selecionadas está aguardando NF. Atualize a lista.'}), 409
        resultado = processamento.emitir_avulso(_cliente(conta), escolhidas)
        with _cache_lock:
            _cache.pop(conta, None)  # a próxima lista já mostra as notas pedidas
        return jsonify({'resultado': resultado})

    @app.get('/api/job')
    def api_job():
        job = processamento.job_atual()
        pasta = ((job or {}).get('resultado') or {}).get('pasta')
        if pasta:
            job['resultado']['baixas'] = processamento.baixas_de(pasta)
        return jsonify(job)

    @app.post('/api/baixa')
    def api_baixa():
        _exigir_json()
        dados = request.get_json(silent=True) or {}
        pasta, chave = str(dados.get('pasta') or ''), str(dados.get('chave') or '')
        if not RE_PASTA.match(pasta) or not chave or len(chave) > 300:
            return jsonify({'erro': 'Dados inválidos'}), 400
        baixas = processamento.marcar_baixa(pasta, chave, bool(dados.get('feito')))
        if baixas is None:
            return jsonify({'erro': 'Lote não encontrado'}), 404
        return jsonify({'baixas': baixas})

    @app.post('/api/job/retentar')
    def api_job_retentar():
        _exigir_json()
        venda = str((request.get_json(silent=True) or {}).get('venda') or '')
        if not venda.isdigit():
            return jsonify({'erro': 'Venda inválida.'}), 400
        try:
            processamento.retentar(venda)
        except (processamento.LoteEmAndamento, ValueError) as err:
            return jsonify({'erro': str(err)}), 409
        return jsonify({'ok': True}), 202

    @app.post('/api/job/cancelar')
    def api_job_cancelar():
        _exigir_json()
        try:
            processamento.cancelar()
        except processamento.LoteEmAndamento as err:
            return jsonify({'erro': str(err)}), 409
        return jsonify({'ok': True}), 202

    @app.post('/api/job/visto')
    def api_job_visto():
        _exigir_json()
        processamento.marcar_visto()
        return jsonify({'ok': True})

    @app.get('/api/historico')
    def api_historico():
        return jsonify(processamento.historico(_conta_pedida()))

    @app.get('/arquivos/<pasta>/<nome>')
    def arquivo(pasta, nome):
        if not RE_PASTA.match(pasta) or '/' in nome or nome.startswith('.') or not nome.endswith('.pdf'):
            abort(404)
        if request.args.get('so_etiquetas') == '1':  # sem as páginas de resumo do ML
            caminho = config.OUTPUT_DIR / pasta / nome
            if not caminho.is_file():
                abort(404)
            return send_file(io.BytesIO(pdfs.so_etiquetas(caminho)), mimetype='application/pdf', as_attachment=True,
                             download_name=nome[:-4] + '_so_etiquetas.pdf')
        return send_from_directory(config.OUTPUT_DIR / pasta, nome, as_attachment=True)


    return app
