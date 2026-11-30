"""Linha de comando da rodada das Férias (ver app/ferias/__init__.py). Imprime o resultado em JSON."""
import json
import logging
import re
import sys
from datetime import datetime

from app import ferias
from app.ferias import rodada

if __name__ == '__main__':
    logging.basicConfig(level=logging.WARNING, format='%(asctime)s %(levelname)s %(name)s: %(message)s')
    opcoes, conta = {}, None
    for arg in sys.argv[1:]:
        if arg.startswith('--conta='):
            conta = arg[8:].strip() or None
        elif arg == '--forcar':
            opcoes['forcar'] = True
        elif arg == '--sem-discord':
            opcoes['sem_discord'] = True
        elif arg.startswith('--so='):
            opcoes['so'] = [x.strip() for x in arg[5:].split(',') if x.strip()]
        elif re.fullmatch(r'--hoje=\d{4}-\d{2}-\d{2}', arg):
            opcoes['dia'] = rodada.para_data(arg[7:])
        else:
            print(f'Opção desconhecida: {arg}', file=sys.stderr)
            sys.exit(2)
    if 'so' in opcoes and not conta:
        print('Use --conta junto com --so.', file=sys.stderr)
        sys.exit(2)
    momento = datetime.now(rodada.FUSO).strftime('%Y-%m-%d %H:%M:%S')
    try:
        lista = [conta] if conta else ferias.contas_em_andamento()
    except Exception as e:
        print(f'[{momento}] Erro: {e}', file=sys.stderr)
        sys.exit(1)
    if not lista:
        print(f'[{momento}] {json.dumps({"pulado": "Sem férias em andamento"}, ensure_ascii=False)}')
    falhou = False
    for c in lista:  # uma conta com erro não impede as outras
        try:
            resultado = ferias.rodar(c, **opcoes)
        except Exception as e:
            print(f'[{momento}] {c}: Erro: {e}', file=sys.stderr)
            falhou = True
            continue
        print(f'[{momento}] {c}: {json.dumps(resultado, ensure_ascii=False)}')
    sys.exit(1 if falhou else 0)
