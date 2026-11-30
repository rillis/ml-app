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
    opcoes = {}
    for arg in sys.argv[1:]:
        if arg == '--forcar':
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
    momento = datetime.now(rodada.FUSO).strftime('%Y-%m-%d %H:%M:%S')
    try:
        resultado = ferias.rodar(**opcoes)
    except Exception as e:
        print(f'[{momento}] Erro: {e}', file=sys.stderr)
        sys.exit(1)
    print(f'[{momento}] {json.dumps(resultado, ensure_ascii=False)}')
