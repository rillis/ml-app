"""Envio de mensagens ao Discord por webhook (Etiquetas, Boletos e, depois, Férias)."""
import logging

import requests

log = logging.getLogger('discord')


def enviar(webhook, corpo, levantar=False):
    """Manda o corpo (content, embeds, allowed_mentions...) ao webhook. Devolve True se o Discord aceitou.

    Sem webhook, só registra no log. levantar=True deixa o erro subir (quem chama decide o que fazer).
    """
    if not webhook:
        log.warning('Webhook do Discord vazio; mensagem não enviada: %s', str(corpo.get('content', ''))[:200])
        return False
    try:
        r = requests.post(webhook, json=corpo, timeout=15)
        r.raise_for_status()
        return True
    except requests.RequestException as err:
        log.error('Falha ao enviar ao Discord: %s', err)
        if levantar:
            raise
        return False
