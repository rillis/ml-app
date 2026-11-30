"""Compara as respostas de leitura do PHP e do Flask, para migrar uma aba sem mudar o que a tela recebe.

Roda dentro do container ml-app, que alcança os dois (o PHP só existe na rede interna):

    docker exec -i ml-app python - boletos < scripts/paridade.py

Cada caso é (nome, URL no PHP, URL no Flask, ajuste). O ajuste normaliza diferenças esperadas
(ex.: o PHP devolvia o SKU já escapado para HTML). Só GET: o que grava é testado no pytest.
Some junto com o container do PHP, no fim da migração.
"""
import html
import json
import sys
import urllib.request

PHP = 'http://php'
FLASK = 'http://127.0.0.1:8000'


def _sem_escape(dados):
    """O PHP escapava texto para HTML na API; o Flask devolve o texto puro e a tela escapa."""
    if isinstance(dados, list):
        return [_sem_escape(x) for x in dados]
    if isinstance(dados, dict):
        return {k: _sem_escape(v) for k, v in dados.items()}
    return html.unescape(dados) if isinstance(dados, str) else dados


def _sem_hora_saude(d):
    """O heartbeat do ml-jrf muda de um segundo para o outro."""
    import re as _re
    d['saude']['texto'] = _re.sub(r'há \d+s', 'há Ns', d['saude']['texto'])
    for t in d['tokens']['tokens']:
        t['vence_em_s'] = t['vence_em_s'] // 60
    return d


def _html_fila(d):
    import re as _re
    d = _sem_hora_saude({**d, 'tokens': {'tokens': []}})
    for k in ('atencao', 'recentes'):
        d[k] = _re.sub(r'>\s+<', '><', d[k]).strip()
    d.pop('tokens')
    return d


def _sem_quando(d):
    """Cada lado consultou o ML num instante diferente."""
    return {k: v for k, v in d.items() if k not in ('quando', 'cache')}


def _logs(d):
    """Só as últimas linhas, sem a que estiver sendo escrita agora."""
    return {'linhas': d['logs'].splitlines()[-280:-20]}


CASOS = {
    # Abas já trocadas saem daqui junto com o PHP delas (todas as outras abas já saíram)
    'contas': [
        ('mes', '/contas/api.php?action=mes', '/contas/api/mes', None),
        ('mes anterior', '/contas/api.php?action=mes&mes=2026-10', '/contas/api/mes?mes=2026-10', None),
        ('contas', '/contas/api.php?action=contas', '/contas/api/contas', None),
        ('parcelamentos', '/contas/api.php?action=parcelamentos', '/contas/api/parcelamentos', None),
        ('assinaturas', '/contas/api.php?action=assinaturas', '/contas/api/assinaturas', None),
        ('insights', '/contas/api.php?action=insights', '/contas/api/insights', None),
    ],
}


def _get(url):
    with urllib.request.urlopen(url, timeout=60) as r:
        return json.loads(r.read().decode('utf-8'))


def _ordenar(dados):
    """Listas sem ordem garantida no SQL: compara ordenando pelo JSON de cada item."""
    if isinstance(dados, list) and dados and all(isinstance(x, dict) for x in dados):
        return sorted(dados, key=lambda x: json.dumps(x, sort_keys=True, ensure_ascii=False))
    return dados


def comparar(aba):
    falhas = 0
    for nome, url_php, url_flask, ajuste in CASOS[aba]:
        php, flask = _get(PHP + url_php), _get(FLASK + url_flask)
        if ajuste:
            php, flask = ajuste(php), ajuste(flask)
        php, flask = _ordenar(php), _ordenar(flask)
        if php == flask:
            print(f'OK    {aba}/{nome} ({len(php) if hasattr(php, "__len__") else "-"} itens)')
            continue
        falhas += 1
        print(f'DIFERE {aba}/{nome}')
        if isinstance(php, list) and isinstance(flask, list):
            so_php = [x for x in php if x not in flask][:5]
            so_flask = [x for x in flask if x not in php][:5]
            print('  só no PHP:  ', json.dumps(so_php, ensure_ascii=False))
            print('  só no Flask:', json.dumps(so_flask, ensure_ascii=False))
        else:
            print('  PHP:  ', json.dumps(php, ensure_ascii=False)[:500])
            print('  Flask:', json.dumps(flask, ensure_ascii=False)[:500])
    return falhas


if __name__ == '__main__':
    abas = sys.argv[1:] or list(CASOS)
    sys.exit(1 if sum(comparar(a) for a in abas) else 0)
