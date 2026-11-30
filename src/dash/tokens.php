<?php
// Tokens do ML guardados no ml-tokens (sem os valores): conta, app, validade e se foram recusados.
function dash_tokens(): array
{
    $url = rtrim(getenv('ML_TOKENS_URL') ?: 'http://192.168.15.11:52004', '/') . '/status';
    $ctx = stream_context_create(['http' => ['timeout' => 2, 'ignore_errors' => true]]);
    $corpo = @file_get_contents($url, false, $ctx);
    $js = $corpo === false ? null : json_decode($corpo, true);
    if (!is_array($js) || !isset($js['tokens'])) {
        return ['ok' => false, 'texto' => 'ml-tokens sem resposta', 'tokens' => []];
    }
    $lista = array_map(fn($t) => [
        'nome'      => $t['nome'],
        'app'       => $t['app'],
        'conta'     => $t['nickname'] ?? (string) ($t['user_id'] ?? ''),
        'vence_em_s' => (int) ($t['vence_em_s'] ?? 0),
        'invalido'  => $t['invalido'] ? ('recusado desde ' . substr((string) $t['invalido']['desde'], 0, 16)) : null,
    ], $js['tokens']);
    $ruins = array_filter($lista, fn($t) => $t['invalido']);
    return [
        'ok'     => !$ruins,
        'texto'  => $ruins ? 'Token recusado: ' . implode(', ', array_column($ruins, 'nome')) : 'ml-tokens OK',
        'tokens' => $lista,
    ];
}
