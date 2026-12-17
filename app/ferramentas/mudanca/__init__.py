"""Mudança em massa por planilha, como no painel do ML: baixa os anúncios num xlsx, você edita e sobe de volta.

- mudanca.baixar: gera mudanca/saidas/mudanca-AAAA-MM-DD_HHMM.xlsx e guarda o retrato do que foi baixado
- mudanca.comparar: lê a planilha editada, compara com o retrato e monta o plano (só o que mudou)
- mudanca.aplicar: grava o plano no ML, conferindo antes que nada mudou por fora

A planilha tem duas abas: "Anúncios" (uma linha por anúncio: status e preço) e "Produtos" (uma linha por
user product: SKU, estoque local e prazo, que valem para todos os anúncios do produto).
"""
import json
import os
from datetime import datetime

from app.ferramentas.comum.ml import BASE

SAIDAS = BASE / 'mudanca' / 'saidas'          # planilhas para baixar
DADOS = BASE / 'data' / 'mudanca'             # retratos, planos e resultados
STATUS = {'active': 'Ativo', 'paused': 'Pausado', 'under_review': 'Em revisão', 'inactive': 'Inativo',
          'closed': 'Encerrado'}
EDITAVEL_STATUS = {'active', 'paused'}        # o vendedor só troca entre ativo e pausado
TIPOS = {'gold_special': 'Clássico', 'gold_pro': 'Premium'}
PRAZO_MAX = 60                                # dias, limite do ML

# colunas: (título, chave, editável, largura). ID (MLB) e Produto sempre vão: ligam a planilha de volta.
COLS_ANUNCIOS = [('ID (MLB)', 'codigo', False, 16), ('Produto', 'up', False, 17), ('SKU (do produto)', 'sku_ref', False, 24),
                 ('Título', 'titulo', False, 50), ('Marca', 'marca', False, 16),
                 ('Modelo', 'modelo', False, 18), ('Tipo', 'tipo', False, 10), ('Full', 'full', False, 6),
                 ('Status', 'status', True, 12), ('Preço', 'preco', True, 11)]
COLS_PRODUTOS = [('Produto', 'up', False, 17), ('Anúncios', 'anuncios', False, 32), ('Título', 'titulo', False, 50),
                 ('Marca', 'marca', False, 16), ('Modelo', 'modelo', False, 18),
                 ('Full', 'full', False, 6), ('Estoque Full', 'estoque_full', False, 12), ('SKU', 'sku', True, 24),
                 ('Estoque local', 'estoque_local', True, 13), ('Prazo (dias)', 'prazo', True, 12)]
FIXAS = {'Anúncios': 'codigo', 'Produtos': 'up'}
# o que dá para escolher no download (a chave vale nas duas abas quando existe nas duas)
OPCIONAIS = ['up', 'sku_ref', 'titulo', 'marca', 'modelo', 'tipo', 'full', 'anuncios', 'estoque_full', 'status', 'preco', 'sku',
             'estoque_local', 'prazo']


def colunas(cols, escolhidas, aba):
    """Colunas da aba que vão para a planilha: a fixa e as escolhidas, na ordem de sempre."""
    return [c for c in cols if c[1] == FIXAS[aba] or c[1] in escolhidas]


def agora():
    return datetime.now().isoformat(timespec='seconds')


def ler_json(arq, padrao=None):
    try:
        return json.loads(arq.read_text(encoding='utf-8'))
    except (FileNotFoundError, ValueError):
        return padrao


def gravar_json(arq, dados):
    arq.parent.mkdir(parents=True, exist_ok=True)
    tmp = arq.with_suffix('.tmp')
    tmp.write_text(json.dumps(dados, ensure_ascii=False, indent=1), encoding='utf-8')
    os.replace(tmp, arq)


def retrato(id_):
    return ler_json(DADOS / f'retrato-{id_}.json')


def conta_de(dados):
    """Token (conta) do download, do plano ou do resultado; os antigos, sem conta, eram do token padrão."""
    from app import ml
    return (dados or {}).get('conta') or ml.token_padrao()


def conferir_conta(conta, user_id):
    """Para antes de gravar se o token da conta agora é de outro vendedor (ex.: token recriado com o mesmo nome)."""
    from app.ferramentas.comum import ml
    atual = ml.read_tokens(conta).get('user_id')
    if user_id and atual and str(atual) != str(user_id):
        raise SystemExit(f'O token {conta} agora é de outro vendedor ({atual}, a planilha é de {user_id}): nada foi gravado')
    return atual


def atributo(b, id_):
    """Valor do atributo do anúncio (ex.: BRAND, MODEL) ou vazio."""
    return next((a.get('value_name') or '' for a in b.get('attributes') or [] if a.get('id') == id_), '')


def prazo_de(b):
    """Dias do MANUFACTURING_TIME do anúncio (vale para o produto todo) ou None."""
    for t in b.get('sale_terms') or []:
        if t.get('id') == 'MANUFACTURING_TIME':
            num = (t.get('value_struct') or {}).get('number')
            if num is None and t.get('value_name'):
                try:
                    num = float(str(t['value_name']).split()[0].replace(',', '.'))
                except ValueError:
                    num = None
            return int(num) if num is not None else None
    return None


def ler_itens(c, ids, campos, ao_avancar=None):
    """Anúncios em lotes de 20; se o lote falhar (o multiget às vezes responde 403 "deprecated"),
    busca um por um. Lote de um anúncio só já vai direto no /items/{id}."""
    from app.ferramentas.comum import ml
    from app.ferramentas.comum.ml import LOTE
    itens = []
    for n in range(0, len(ids), LOTE):
        lote = ids[n:n + LOTE]
        if len(lote) == 1:  # um anúncio só: a leitura direta custa 1 e não tem o 403 do lote
            try:
                itens.append(c.get(f'/items/{lote[0]}', {'attributes': campos}))
            except ml.MLError as e:
                if e.status != 404:
                    raise
            if ao_avancar:
                ao_avancar(1)
            continue
        try:
            itens += [x['body'] for x in c.get('/items', {'ids': ','.join(lote), 'attributes': campos}, repetir_403=False)
                      if x.get('code') == 200 and x.get('body')]
        except ml.MLError as e:
            if e.status != 403:
                raise
            for i in lote:
                try:
                    itens.append(c.get(f'/items/{i}', {'attributes': campos}))
                except ml.MLError as e2:
                    if e2.status != 404:
                        raise
        if ao_avancar:
            ao_avancar(len(lote))
    return itens
