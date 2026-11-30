bind = '0.0.0.0:8000'
workers = 1  # a tarefa da Margem e o cache das Etiquetas ficam na memória deste processo
threads = 8  # o Atualizar da Projeção e o processamento das tarefas seguram uma requisição por um tempo
timeout = 120
accesslog = None
errorlog = '-'
loglevel = 'warning'
