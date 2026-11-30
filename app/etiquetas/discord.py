"""Mensagens das Etiquetas no Discord (o envio é o comum do ml-app, app/discord.py)."""
from app import discord as discord_comum
from app.etiquetas import config


def enviar(texto, titulo=None, descricao=None, pingar=False):
    cargo = config.DISCORD_ROLE_ID if pingar else None
    corpo = {
        'username': 'ML Etiquetas',
        'content': (f'<@&{cargo}> | ' if cargo else '') + texto,
        'allowed_mentions': {'roles': [cargo] if cargo else []},
    }
    if titulo or descricao:
        corpo['embeds'] = [{'title': titulo, 'description': descricao, 'color': config.DISCORD_COR,
                            **({'url': config.SITE_URL} if config.SITE_URL else {})}]
    return discord_comum.enviar(config.DISCORD_WEBHOOK_URL, corpo)
