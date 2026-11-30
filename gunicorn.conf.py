bind = '0.0.0.0:8000'
workers = 1  # a tarefa da Margem e o cache das Etiquetas ficam na memória deste processo
threads = 16  # parte das requisições só passa pelo repasse ao PHP
timeout = 120
accesslog = None
errorlog = '-'
loglevel = 'warning'
