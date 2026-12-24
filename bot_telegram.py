"""Bot do Telegram: escuta o comando "Rodar análises" e responde com os sinais dos radares.

Roda dentro do GitHub Actions por DURACAO_MIN minutos (o cron-job.org inicia uma nova
escuta a cada hora). Só responde ao chat configurado em CHAT_ID.
"""
import os
import time
import unicodedata

import requests

import safirion_otc as otc
import scanner_m5 as sc

DURACAO_MIN = int(os.environ.get('DURACAO_MIN', '55'))
IDADE_MAX_COMANDO_S = 10 * 60  # comando mais velho que isso chegou fora do horário de escuta

COMANDOS_ANALISE = {'rodar analises', 'rodar analise', 'rodar', 'analises', 'analisar'}
COMANDOS_OTC = {'rodar analises otc', 'rodar analise otc', 'otc', 'analises otc'}
COMANDOS_AJUDA = {'start', 'ajuda', 'help'}

TECLADO = {
    'keyboard': [[{'text': 'Rodar análises'}], [{'text': 'Rodar análises OTC'}]],
    'resize_keyboard': True,
    'is_persistent': True,
}

AJUDA = (
    'Toque em *Rodar análises* (ou envie /rodar\\_analises) e eu rodo a análise '
    'de lateral com pavios nos ativos agora.\n'
    'Toque em *Rodar análises OTC* (ou /rodar\\_analises\\_otc) para a mesma análise '
    'nos ativos OTC da Safirion.'
)


def normalizar(texto):
  """'/Rodar_Análises@MeuBot' -> 'rodar analises'."""
  texto = (texto or '').strip().split('@')[0].lstrip('/')
  texto = unicodedata.normalize('NFKD', texto).encode('ascii', 'ignore').decode()
  return ' '.join(texto.lower().replace('_', ' ').split())


def classificar(texto):
  n = normalizar(texto)
  if n in COMANDOS_ANALISE:
    return 'analise'
  if n in COMANDOS_OTC:
    return 'otc'
  if n in COMANDOS_AJUDA:
    return 'ajuda'
  return None


def chat_autorizado(mensagem, chat_id):
  return str(mensagem.get('chat', {}).get('id')) == str(chat_id).strip()


def api(metodo, **params):
  token = (sc.TELEGRAM_TOKEN or '').strip()
  r = requests.post(f'https://api.telegram.org/bot{token}/{metodo}', json=params,
                    timeout=params.get('timeout', 0) + 15)
  dados = r.json()
  if not dados.get('ok'):
    print(f'Telegram {metodo}: {dados}')
  return dados


def tratar(mensagem, agora=None):
  """Decide a resposta para uma mensagem. Devolve a lista de textos enviados (útil nos testes)."""
  agora = agora or time.time()
  if not chat_autorizado(mensagem, sc.CHAT_ID):
    return []
  tipo = classificar(mensagem.get('text'))
  if tipo == 'ajuda':
    sc.enviar_telegram(AJUDA, TECLADO)
    return [AJUDA]
  if tipo not in ('analise', 'otc'):
    return []
  if agora - mensagem.get('date', agora) > IDADE_MAX_COMANDO_S:
    botao = 'Rodar análises OTC' if tipo == 'otc' else 'Rodar análises'
    aviso = f'Recebi seu pedido fora do horário em que eu estava escutando. Toque em *{botao}* de novo.'
    sc.enviar_telegram(aviso, TECLADO)
    return [aviso]
  if tipo == 'otc':
    sc.enviar_telegram('⏳ Rodando análises OTC na Safirion...')
    resultado = otc.rodar_analises_otc()
  else:
    sc.enviar_telegram('⏳ Rodando análises...')
    resultado = sc.rodar_analises()
  sc.enviar_telegram(resultado, TECLADO)
  return [resultado]


def main():
  if not sc.TELEGRAM_TOKEN or not sc.CHAT_ID:
    print('Erro: TELEGRAM_TOKEN ou CHAT_ID não configurados.')
    return
  api('setMyCommands', commands=[
      {'command': 'rodar_analises', 'description': 'Rodar análises'},
      {'command': 'rodar_analises_otc', 'description': 'Rodar análises OTC (Safirion)'},
      {'command': 'ajuda', 'description': 'Como usar'},
  ])
  fim = time.time() + DURACAO_MIN * 60
  offset = None
  print(f'Escutando comandos por {DURACAO_MIN} min...')
  while True:
    restante = int(fim - time.time())
    if restante <= 0:
      break
    try:
      params = {'timeout': min(50, restante), 'allowed_updates': ['message']}
      if offset is not None:
        params['offset'] = offset
      dados = api('getUpdates', **params)
    except Exception as e:
      print(f'Falha ao buscar mensagens: {e}')
      time.sleep(5)
      continue
    for upd in dados.get('result', []):
      offset = upd['update_id'] + 1
      msg = upd.get('message')
      if msg:
        try:
          tratar(msg)
        except Exception as e:
          print(f'Erro ao tratar comando: {e}')
          sc.enviar_telegram('⚠️ Não consegui rodar as análises agora. Tente de novo em instantes.', TECLADO)
  # Confirma as mensagens já lidas para a próxima escuta não repetir a resposta
  if offset is not None:
    api('getUpdates', offset=offset, timeout=0)
  print('Escuta encerrada.')


if __name__ == '__main__':
  main()
