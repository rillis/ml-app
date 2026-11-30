"""Férias (em /ferias/): agendar, alterar o dia final, encerrar e rodar de novo, por conta. Banco ml_vendas.

A conta vem em `conta` (nome do token no ml-tokens; sem ela, o token padrão do ml-app). Cada conta tem as suas férias.

Os botões disparam a rodada num processo separado (pode levar minutos). A API mantém o formato do antigo api.php
("error" com o código HTTP nas falhas).
"""
import json
import subprocess
import sys
from datetime import date, timedelta

from flask import Blueprint, jsonify, render_template, request

from app import config, db, ml
from app.ferias import contas, rodada

EM_ANDAMENTO = ('agendada', 'ativa', 'encerrando')
MAX_ESTOQUE = 9999


def _texto(valor):
    if valor is None:
        return None
    return valor.strftime('%Y-%m-%d %H:%M:%S') if hasattr(valor, 'hour') else valor.isoformat()


def _linha(l):
    return {k: _texto(v) if isinstance(v, date) else v for k, v in l.items()} if l else None


class Recusado(Exception):
    def __init__(self, texto, codigo=400):
        super().__init__(texto)
        self.codigo = codigo


def disparar_rodada(conta):
    """A rodada da conta roda em segundo plano, num processo à parte (o resultado fica no banco)."""
    saida = open(config.DADOS / 'ferias.log', 'a')
    subprocess.Popen([sys.executable, '-m', 'app.ferias', '--forcar', f'--conta={conta}'], cwd=config.RAIZ, stdout=saida,
                     stderr=saida, start_new_session=True)


def lista_contas(con):
    """(contas, aviso): as do ml-tokens mais as que têm férias em andamento no banco, cada uma com as férias atuais."""
    lista, aviso = contas.listar()
    andamento = {l['conta']: l for l in db.consultar(
        con, 'SELECT conta, status, inicio, dias FROM ferias WHERE status IN (%s, %s, %s) ORDER BY id', list(EM_ANDAMENTO))}
    for c in andamento:
        if all(x['conta'] != c for x in lista):
            lista.append({'conta': c, 'rotulo': c, 'invalido': False, 'fora_do_ml_tokens': True})
    for c in lista:
        f = andamento.get(c['conta'])
        c['ferias'] = {'status': f['status'], 'inicio': _texto(f['inicio']), 'dias': int(f['dias'])} if f else None
    return lista, aviso


def conta_pedida(con):
    """Conta do pedido (`conta` na URL ou no formulário); sem ela, a padrão do ml-app."""
    conta = (request.values.get('conta') or ml.token_padrao()).strip()
    if not conta:
        raise Recusado('Escolha a conta.')
    lista, _ = lista_contas(con)
    c = next((x for x in lista if x['conta'] == conta), None)
    if c is None:
        raise Recusado(f'Conta {conta} não encontrada no ml-tokens.', 404)
    return c


def _data(campo):
    try:
        return date.fromisoformat(str(request.form.get(campo) or ''))
    except ValueError:
        return None


def _dias(inicio):
    """Dias de prazo no início: do início ao dia final (o último dia fora, com prazo 1), contando os dois."""
    fim = _data('fim')
    if fim is None or fim < inicio:
        raise Recusado('Dia final inválido (igual ou depois do início).')
    dias = (fim - inicio).days + 1
    if dias > rodada.MAX_DIAS:
        raise Recusado(f'No máximo {rodada.MAX_DIAS} dias contando o início (limite do ML).')
    return dias


def estado(con, conta):
    f = rodada.atual(con, conta) or db.um(con, 'SELECT * FROM ferias WHERE conta = %s ORDER BY id DESC LIMIT 1', [conta])
    rodadas, erros, resumo = [], [], None
    if f:
        rodadas = db.consultar(con, 'SELECT id, dia, prazo, inicio, fim, total, feitos, atualizados, iguais, pulados, zerados, '
                                    'repostos, falhas, erro '
                                    'FROM ferias_rodadas WHERE ferias_id = %s ORDER BY id DESC LIMIT 30', [f['id']])
        erros = db.consultar(con, 'SELECT user_product, tipo, anuncios, titulo, original, atual, estoque_atual, erro '
                                  'FROM ferias_produtos '
                                  'WHERE ferias_id = %s AND erro IS NOT NULL ORDER BY titulo LIMIT 200', [f['id']])
        res = db.um(con, 'SELECT COUNT(*) AS produtos, SUM(atual IS NOT NULL) AS com_prazo, SUM(original IS NOT NULL) AS com_original, '
                         "SUM(tipo = 'zerar' AND estoque_atual = 0) AS zerados, SUM(reposto_em IS NOT NULL) AS repostos "
                         'FROM ferias_produtos WHERE ferias_id = %s', [f['id']])
        resumo = {k: int(v or 0) for k, v in res.items()}
    lista, aviso = lista_contas(con)
    volta = db.um(con, 'SELECT estoque_volta FROM ferias_contas WHERE conta = %s', [conta])
    return {
        'conta': conta, 'contas': lista, 'avisoContas': aviso, 'estoqueVolta': int(volta['estoque_volta']) if volta else None,
        'maxEstoque': MAX_ESTOQUE,
        'hoje': rodada.hoje().isoformat(), 'maxDias': rodada.MAX_DIAS, 'ferias': _linha(f), 'resumo': resumo,
        'rodadas': [_linha(r) for r in rodadas],
        'erros': [{**p, 'anuncios': json.loads(p['anuncios'])} for p in erros],
    }


def ativar(con, c):
    if c['invalido']:
        raise Recusado(f"O ML recusou o token da conta {c['rotulo']}: reautorize com  {ml.reautorizar(c['conta'])}", 409)
    if c.get('fora_do_ml_tokens'):
        raise Recusado(f"A conta {c['conta']} não está mais no ml-tokens.", 409)
    if rodada.atual(con, c['conta']):
        raise Recusado('Já existem férias em andamento nesta conta. Encerre ou cancele antes.', 409)
    if not db.um(con, 'SELECT estoque_volta FROM ferias_contas WHERE conta = %s', [c['conta']]):
        raise Recusado('Defina antes o estoque da volta desta conta.')
    inicio = _data('inicio')
    if inicio is None or inicio < rodada.hoje():
        raise Recusado('Data de início inválida (hoje ou depois).')
    dias = _dias(inicio)
    with con.cursor() as cur:
        cur.execute("INSERT INTO ferias (conta, inicio, dias, status, criada_em) VALUES (%s, %s, %s, 'agendada', %s)",
                    [c['conta'], inicio, dias, rodada.agora()])
    return inicio == rodada.hoje()


def alterar(con, c):
    f = rodada.atual(con, c['conta'])
    if not f or f['status'] == 'encerrando':
        raise Recusado('Nenhuma férias para alterar.', 409)
    dias = _dias(f['inicio'])
    # Ativa: o dia final não pode ficar no passado (para tirar o prazo hoje existe o Encerrar)
    if f['status'] == 'ativa' and f['inicio'] + timedelta(days=dias - 1) < rodada.hoje():
        raise Recusado('O dia final precisa ser hoje ou depois. Para tirar o prazo agora, use Encerrar agora.')
    with con.cursor() as cur:
        cur.execute('UPDATE ferias SET dias = %s WHERE id = %s', [dias, f['id']])
    return f['status'] == 'ativa'


def encerrar(con, c):
    """Tira o prazo agora (ou cancela, se ainda não começou)."""
    f = rodada.atual(con, c['conta'])
    if not f:
        raise Recusado('Nenhuma férias em andamento.', 409)
    with con.cursor() as cur:
        if f['status'] == 'agendada':
            cur.execute("UPDATE ferias SET status = 'cancelada', encerrada_em = %s WHERE id = %s", [rodada.agora(), f['id']])
            return False
        cur.execute("UPDATE ferias SET status = 'encerrando' WHERE id = %s", [f['id']])
    return True


def rodar(con, c):
    """Refaz a rodada de hoje (ex.: depois de falhas)."""
    f = rodada.atual(con, c['conta'])
    if not f or f['status'] == 'agendada':
        raise Recusado('Nenhuma férias ativa.', 409)
    return True


def estoque(con, c):
    """Estoque local que todos os produtos da conta recebem na volta (vale também para as férias em andamento)."""
    try:
        valor = int(str(request.form.get('estoque') or '').strip())
    except ValueError:
        valor = -1
    if not 1 <= valor <= MAX_ESTOQUE:
        raise Recusado(f'Estoque da volta inválido (de 1 a {MAX_ESTOQUE}).')
    with con.cursor() as cur:
        cur.execute('INSERT INTO ferias_contas (conta, estoque_volta, atualizado_em) VALUES (%s, %s, %s) '
                    'ON DUPLICATE KEY UPDATE estoque_volta = VALUES(estoque_volta), atualizado_em = VALUES(atualizado_em)',
                    [c['conta'], valor, rodada.agora()])
    return False


ACOES = {'ativar': ativar, 'alterar': alterar, 'encerrar': encerrar, 'rodar': rodar, 'estoque': estoque}


def criar_blueprint():
    app = Blueprint('ferias', __name__, url_prefix='/ferias')

    @app.get('/')
    def pagina():
        return render_template('ferias.html', pagina='/ferias/')

    @app.get('/api/estado')
    def api_estado():
        try:
            with db.conectar('ml_vendas') as con:
                return jsonify(estado(con, conta_pedida(con)['conta']))
        except Recusado as e:
            return jsonify({'error': str(e)}), e.codigo

    @app.post('/api/<acao>')
    def api_acao(acao):
        if acao not in ACOES:
            return jsonify({'error': 'Ação inválida'}), 400
        try:
            with db.transacao('ml_vendas') as con:
                c = conta_pedida(con)
                rodando = ACOES[acao](con, c)
        except Recusado as e:
            return jsonify({'error': str(e)}), e.codigo
        if rodando:
            try:
                disparar_rodada(c['conta'])
            except OSError as e:
                return jsonify({'error': f'Não consegui iniciar a rodada: {e}'}), 500
        return jsonify({'ok': True, 'rodando': rodando})

    return app
