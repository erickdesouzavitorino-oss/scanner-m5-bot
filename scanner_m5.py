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
    # Pares Principais (Majors)
    'EURUSD=X',
    'GBPUSD=X',
    'USDJPY=X',
    'AUDUSD=X',
    'USDCAD=X',
    'USDCHF=X',
    'NZDUSD=X',
    # Pares Cruzados (Minors / Cruzamentos)
    'EURJPY=X',
    'GBPJPY=X',
    'AUDJPY=X',
    'CADJPY=X',
    'CHFJPY=X',
    'NZDJPY=X',
    'EURGBP=X',
    'EURAUD=X',
    'EURCAD=X',
    'EURCHF=X',
    'GBPAUD=X',
    'GBPCAD=X',
    'GBPCHF=X',
    'AUDCAD=X',
    'AUDCHF=X',
    'AUDNZD=X',
    # Ouro e Cripto (caso opere mercado aberto)
    'GC=F',
    'BTC-USD',
    'ETH-USD',
]

# ==========================================
# PARÂMETROS DOS FILTROS
# ==========================================
MINIMO_PAVIO = 0.65  # 65% da vela precisa ser pavio
FATOR_LATERAL = 3.5  # Filtro de consolidação (quanto menor, mais travado)
RSI_SOBRECOMPRA = 70  # Nível para PUT
RSI_SOBREVENDA = 30  # Nível para CALL
MARGEM_TOQUE = (
    0.15  # Tolerância de 15% da altura do canal para considerar "toque" na borda
)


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
  endereco = 'https://' + 'api.telegram.org' + '/bot' + token + '/sendMessage'
  payload = {'chat_id': chat, 'text': mensagem, 'parse_mode': 'Markdown'}
  try:
    resposta = requests.post(endereco, data=payload, timeout=10)
    print(f'Status Telegram: {resposta.status_code}')
  except Exception as e:
    print(f'Erro ao enviar Telegram: {e}')


def analisar_par(ticker):
  try:
    df = yf.download(
        ticker, period='5d', interval='5m', progress=False, auto_adjust=True
    )
    if df.empty or len(df) < 30:
      return None

    if isinstance(df.columns, pd.MultiIndex):
      df.columns = df.columns.get_level_values(0)

    df['RSI'] = calcular_rsi(df['Close'], periodo=14)
    df_fechadas = df.iloc[:-1].tail(20).copy()

    # 1. Cálculos de Pavio e Corpo
    df_fechadas['amplitude'] = df_fechadas['High'] - df_fechadas['Low']
    df_fechadas['corpo'] = abs(df_fechadas['Open'] - df_fechadas['Close'])
    df_fechadas['pavios'] = df_fechadas['amplitude'] - df_fechadas['corpo']
    df_fechadas['prop_pavio'] = df_fechadas['pavios'] / df_fechadas[
        'amplitude'
    ].replace(0, 1)

    media_pavio = df_fechadas.tail(5)['prop_pavio'].mean()

    # 2. Cálculo de Lateralização (Canal das últimas 20 velas)
    topo = df_fechadas['High'].max()
    fundo = df_fechadas['Low'].min()
    altura_caixa = topo - fundo
    media_vela = df_fechadas['amplitude'].mean()

    if altura_caixa == 0:
      return None

    esta_lateral = altura_caixa <= (media_vela * FATOR_LATERAL)
    muito_pavio = media_pavio >= MINIMO_PAVIO

    # 3. Filtro de Toque na Extremidade (na última vela fechada)
    ultima_vela = df_fechadas.iloc[-1]
    zona_tolerancia = altura_caixa * MARGEM_TOQUE

    tocou_topo = ultima_vela['High'] >= (topo - zona_tolerancia)
    tocou_fundo = ultima_vela['Low'] <= (fundo + zona_tolerancia)

    # 4. Filtro de RSI alinhado com o toque na extremidade
    ultimo_rsi = ultima_vela['RSI']
    sinal_final = None

    if tocou_topo and ultimo_rsi >= RSI_SOBRECOMPRA:
      sinal_final = '🔴 TOQUE NO TOPO + SOBRECOMPRA (Possível PUT)'
    elif tocou_fundo and ultimo_rsi <= RSI_SOBREVENDA:
      sinal_final = '🟢 TOQUE NO FUNDO + SOBREVENDA (Possível CALL)'

    if esta_lateral and muito_pavio and sinal_final:
      nome_formatado = ticker.replace('=X', '').replace('=F', '')
      if len(nome_formatado) == 6 and '-' not in nome_formatado:
        nome_formatado = f'{nome_formatado[:3]}/{nome_formatado[3:]}'

      return {
          'par': nome_formatado,
          'pavio': round(media_pavio * 100, 1),
          'rsi': round(ultimo_rsi, 1),
          'direcao': sinal_final,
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
    texto = f'🎯 *CONFLUÊNCIA EXTREMA M5 (BORDA + PAVIO + RSI)*\n⏰ Horário: {agora_br}\n\n'
    for item in encontrados:
      texto += (
          f"📊 *{item['par']}*\n"
          f"├ {item['direcao']}\n"
          f"├ RSI: *{item['rsi']}* | Pavio médio: *{item['pavio']}%*\n"
          f"├ Resistência: `{item['topo']}`\n"
          f"└ Suporte: `{item['fundo']}`\n\n"
      )
    texto += '_Confira o payout na DayProfit antes de entrar._'
    enviar_telegram(texto)
    print(f'✅ Alerta enviado com {len(encontrados)} oportunidade(s)!')
  else:
    print(
        f'🔎 Varredura M5 concluída ({agora_br}): Nenhuma oportunidade na borda agora.'
    )


if __name__ == '__main__':
  executar_varredura()
