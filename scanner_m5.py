from datetime import datetime, timedelta, timezone
import os
import pandas as pd
import requests
import yfinance as yf

# ==========================================
# CONFIGURAÇÕES (Puxa do GitHub Secrets)
# ==========================================
TELEGRAM_TOKEN = os.environ.get('TELEGRAM_TOKEN')
CHAT_ID = os.environ.get('CHAT_ID')

ATIVOS = [
    'EURUSD=X',
    'GBPUSD=X',
    'USDJPY=X',
    'AUDUSD=X',
    'USDCAD=X',
    'EURJPY=X',
    'GBPJPY=X',
    'AUDCAD=X',
    'EURGBP=X',
    'NZDUSD=X',
]

MINIMO_PAVIO = 0.65  # 65% da vela precisa ser pavio
FATOR_LATERAL = 3.5  # Filtro de consolidação (quanto menor, mais travado)
RSI_SOBRECOMPRA = 70  # Alerta de VENDA (PUT)
RSI_SOBREVENDA = 30  # Alerta de COMPRA (CALL)


def calcular_rsi(series, periodo=14):
  delta = series.diff()
  ganho = (delta.where(delta > 0, 0)).rolling(window=periodo).mean()
  perda = (-delta.where(delta < 0, 0)).rolling(window=periodo).mean()
  rs = ganho / perda
  return 100 - (100 / (1 + rs))


def enviar_telegram(mensagem):
  if not TELEGRAM_TOKEN or not CHAT_ID:
    print('Erro: Token ou Chat ID não configurados.')
    return
  token = TELEGRAM_TOKEN.strip()
  chat = CHAT_ID.strip()
  url = f'https://telegram.org{token}/sendMessage'
  payload = {'chat_id': chat, 'text': mensagem, 'parse_mode': 'Markdown'}
  try:
    resposta = requests.post(url, data=payload, timeout=10)
    print(f'Status Telegram: {resposta.status_code}')
  except Exception as e:
    print(f'Erro ao enviar Telegram: {e}')



def analisar_par(ticker):
  try:
    # Baixa 5 dias para ter histórico suficiente para calcular o RSI de 14 períodos com precisão
    df = yf.download(
        ticker, period='5d', interval='5m', progress=False, auto_adjust=True
    )
    if df.empty or len(df) < 30:
      return None

    if isinstance(df.columns, pd.MultiIndex):
      df.columns = df.columns.get_level_values(0)

    # Calcula o RSI em toda a série antes de fatiar
    df['RSI'] = calcular_rsi(df['Close'], periodo=14)

    # Descarta a vela atual (em formação) e pega as últimas 20 fechadas
    df_fechadas = df.iloc[:-1].tail(20).copy()

    # 1. Cálculos de Pavio e Corpo
    df_fechadas['amplitude'] = df_fechadas['High'] - df_fechadas['Low']
    df_fechadas['corpo'] = abs(df_fechadas['Open'] - df_fechadas['Close'])
    df_fechadas['pavios'] = df_fechadas['amplitude'] - df_fechadas['corpo']
    df_fechadas['prop_pavio'] = df_fechadas['pavios'] / df_fechadas[
        'amplitude'
    ].replace(0, 1)

    media_pavio = df_fechadas.tail(5)['prop_pavio'].mean()

    # 2. Cálculo de Lateralização
    topo = df_fechadas['High'].max()
    fundo = df_fechadas['Low'].min()
    altura_caixa = topo - fundo
    media_vela = df_fechadas['amplitude'].mean()

    esta_lateral = altura_caixa <= (media_vela * FATOR_LATERAL)
    muito_pavio = media_pavio >= MINIMO_PAVIO

    # 3. Filtro de RSI na última vela fechada
    ultimo_rsi = df_fechadas['RSI'].iloc[-1]
    sinal_rsi = None

    if ultimo_rsi >= RSI_SOBRECOMPRA:
      sinal_rsi = '🔴 SOBRECOMPRADO (Possível PUT)'
    elif ultimo_rsi <= RSI_SOBREVENDA:
      sinal_rsi = '🟢 SOBREVENDIDO (Possível CALL)'

    # Só retorna se atender aos 3 critérios juntos
    if esta_lateral and muito_pavio and sinal_rsi:
      nome_limpo = ticker.replace('=X', '')
      nome_formatado = f'{nome_limpo[:3]}/{nome_limpo[3:]}'
      return {
          'par': nome_formatado,
          'pavio': round(media_pavio * 100, 1),
          'rsi': round(ultimo_rsi, 1),
          'direcao': sinal_rsi,
          'topo': round(topo, 5),
          'fundo': round(fundo, 5),
      }
  except Exception as e:
    print(f'Erro ao analisar {ticker}: {e}')
  return None


def executar_varredura():
  fuso_br = timezone(timedelta(hours=-3))
  agora_br = datetime.now(fuso_br).strftime('%H:%M')
  print(f'[{agora_br}] Iniciando varredura M5...')

  encontrados = []
  for ativo in ATIVOS:
    resultado = analisar_par(ativo)
    if resultado:
      encontrados.append(resultado)

  if encontrados:
    texto = f'🎯 *CONFLUÊNCIA M5 (LATERAL + PAVIO + RSI)*\n⏰ Horário: {agora_br}\n\n'
    for item in encontrados:
      texto += (
          f"📊 *{item['par']}*\n"
          f"├ {item['direcao']} (RSI: *{item['rsi']}*)\n"
          f"├ Pavio médio: *{item['pavio']}%*\n"
          f"├ Resistência: `{item['topo']}`\n"
          f"└ Suporte: `{item['fundo']}`\n\n"
      )
    texto += '_Confira o payout na DayProfit antes de entrar._'
    enviar_telegram(texto)
    print(f'✅ Alerta enviado com {len(encontrados)} oportunidade(s)!')
  else:
    texto_teste = f'🔎 Varredura M5 concluída ({agora_br}): Nenhuma oportunidade com confluência agora.'
    enviar_telegram(texto_teste)
    print(texto_teste)



if __name__ == '__main__':
  executar_varredura()
