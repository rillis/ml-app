<?php
// Nome do container do PHP, para as tarefas que rodam pela linha de comando (docker exec <container> php ...).
// No servidor é ml-app-php; um ambiente de teste pode mudar com PHP_CONTAINER.
function php_container(): string
{
    $nome = getenv('PHP_CONTAINER') ?: 'ml-app-php';
    return escapeshellarg($nome);
}
