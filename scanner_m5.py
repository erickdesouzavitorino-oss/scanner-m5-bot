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
    # Ouro e Cripto (Mercado Aberto)
    'GC=F',
    'BTC-USD',
    'ETH-USD',
]

# ==========================================
# PARÂMETROS - RADAR 1 (LATERAL + PAVIO + RSI)
# ==========================================
MINIMO_PAVIO = 0.65  # 65% de pavio médio nas últimas 5 velas
FATOR_LATERAL = 3.5  # Filtro de consolidação (quanto menor, mais travado)
RSI_SOBRECOMPRA = 70  # Nível para PUT
RSI_SOBREVENDA = 30  # Nível para CALL
MARGEM_TOQUE = 0.15  # Tolerância de 15% nas extremidades do canal

# ==========================================
# PARÂMETROS - RADAR 2 (FALSO ROMPIMENTO 3H - CALIBRADO)
# ==========================================
VELAS_MIN_3H = 32  # 2h40 atrás
VELAS_MAX_3H = 40  # 3h20 atrás
PAVIO_DIR_ROMPIMENTO = (
    0.50  # 50% da vela precisa ser pavio EXCLUSIVAMENTE na ponta rompida
)
FATOR_RECUO_PICO = 2.5  # Recuo mínimo de 2.5x a vela média para formar pico pontudo
RSI_ROMPIMENTO_ALTA = 65  # Exige exaustão mínima no topo
RSI_ROMPIMENTO_BAIXA = 35  # Exige exaustão mínima no fundo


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


def formatar_nome(ticker):
  nome = ticker.replace('=X', '').replace('=F', '')
  if len(nome) == 6 and '-' not in nome:
    return f'{nome[:3]}/{nome[3:]}'
  return nome


def analisar_par(ticker):
  try:
    df = yf.download(
        ticker, period='5d', interval='5m', progress=False, auto_adjust=True
    )
    if df.empty or len(df) < 55:
      return None, None

    if isinstance(df.columns, pd.MultiIndex):
      df.columns = df.columns.get_level_values(0)

    df['RSI'] = calcular_rsi(df['Close'], periodo=14)
    # Descarta a vela atual (em formação) e pega as últimas 50 fechadas
    df_hist = df.iloc[:-1].tail(50).copy()

    df_hist['amplitude'] = df_hist['High'] - df_hist['Low']
    df_hist['corpo'] = abs(df_hist['Open'] - df_hist['Close'])
    df_hist['pavios'] = df_hist['amplitude'] - df_hist['corpo']
    df_hist['prop_pavio'] = df_hist['pavios'] / df_hist['amplitude'].replace(
        0, 1
    )

    ultima_vela = df_hist.iloc[-1]
    nome_ativo = formatar_nome(ticker)

    # ---------------------------------------------------------
    # RADAR 1: LATERALIDADE + PAVIO + RSI + TOQUE NA BORDA
    # ---------------------------------------------------------
    sinal_lateral = None
    df_20 = df_hist.tail(20)
    media_pavio = df_20.tail(5)['prop_pavio'].mean()
    topo_20 = df_20['High'].max()
    fundo_20 = df_20['Low'].min()
    altura_caixa = topo_20 - fundo_20
    media_vela = df_20['amplitude'].mean()

    if altura_caixa > 0:
      esta_lateral = altura_caixa <= (media_vela * FATOR_LATERAL)
      muito_pavio = media_pavio >= MINIMO_PAVIO
      zona_tolerancia = altura_caixa * MARGEM_TOQUE

      tocou_topo = ultima_vela['High'] >= (topo_20 - zona_tolerancia)
      tocou_fundo = ultima_vela['Low'] <= (fundo_20 + zona_tolerancia)
      ultimo_rsi = ultima_vela['RSI']

      direcao_lat = None
      if tocou_topo and ultimo_rsi >= RSI_SOBRECOMPRA:
        direcao_lat = '🔴 TOQUE NO TOPO + SOBRECOMPRA (Possível PUT)'
      elif tocou_fundo and ultimo_rsi <= RSI_SOBREVENDA:
        direcao_lat = '🟢 TOQUE NO FUNDO + SOBREVENDA (Possível CALL)'

      if esta_lateral and muito_pavio and direcao_lat:
        sinal_lateral = {
            'par': nome_ativo,
            'pavio': round(media_pavio * 100, 1),
            'rsi': round(ultimo_rsi, 1),
            'direcao': direcao_lat,
            'topo': round(topo_20, 5),
            'fundo': round(fundo_20, 5),
        }

    # ---------------------------------------------------------
    # RADAR 2: FALSO ROMPIMENTO DE TOPO/FUNDO ISOLADO (~3 HORAS)
    # ---------------------------------------------------------
    sinal_falso_rompimento = None

    janela_3h = df_hist.iloc[-VELAS_MAX_3H:-VELAS_MIN_3H]
    janela_meio = df_hist.iloc[-(VELAS_MIN_3H - 1) : -1]

    topo_3h = janela_3h['High'].max()
    fundo_3h = janela_3h['Low'].min()

    # 1. Garante isolamento (preço não rompeu no meio do caminho)
    topo_isolado = janela_meio['High'].max() < topo_3h
    fundo_isolado = janela_meio['Low'].min() > fundo_3h

    # 2. Garante que o pico de 3h é "pontudo" (houve recuo claro no meio do caminho)
    distancia_recuo_topo = topo_3h - janela_meio['Low'].min()
    distancia_recuo_fundo = janela_meio['High'].max() - fundo_3h

    pico_topo_valido = topo_isolado and (
        distancia_recuo_topo >= media_vela * FATOR_RECUO_PICO
    )
    pico_fundo_valido = fundo_isolado and (
        distancia_recuo_fundo >= media_vela * FATOR_RECUO_PICO
    )

    # 3. Calcula o pavio EXCLUSIVO da ponta superior e inferior da última vela
    amp_ultima = ultima_vela['amplitude']
    if amp_ultima > 0:
      pavio_superior = (
          ultima_vela['High'] - max(ultima_vela['Open'], ultima_vela['Close'])
      ) / amp_ultima
      pavio_inferior = (
          min(ultima_vela['Open'], ultima_vela['Close']) - ultima_vela['Low']
      ) / amp_ultima

      # Falso rompimento de TOPO isolado
      if (
          pico_topo_valido
          and ultima_vela['High'] > topo_3h
          and ultima_vela['Close'] < topo_3h
          and pavio_superior >= PAVIO_DIR_ROMPIMENTO
          and ultima_vela['RSI'] >= RSI_ROMPIMENTO_ALTA
      ):
        sinal_falso_rompimento = {
            'par': nome_ativo,
            'tipo': '🔴 FALSO ROMPIMENTO DE TOPO 3H (Possível PUT)',
            'nivel': round(topo_3h, 5),
            'pavio': round(pavio_superior * 100, 1),
            'rsi': round(ultima_vela['RSI'], 1),
        }

      # Falso rompimento de FUNDO isolado
      elif (
          pico_fundo_valido
          and ultima_vela['Low'] < fundo_3h
          and ultima_vela['Close'] > fundo_3h
          and pavio_inferior >= PAVIO_DIR_ROMPIMENTO
          and ultima_vela['RSI'] <= RSI_ROMPIMENTO_BAIXA
      ):
        sinal_falso_rompimento = {
            'par': nome_ativo,
            'tipo': '🟢 FALSO ROMPIMENTO DE FUNDO 3H (Possível CALL)',
            'nivel': round(fundo_3h, 5),
            'pavio': round(pavio_inferior * 100, 1),
            'rsi': round(ultima_vela['RSI'], 1),
        }

    return sinal_lateral, sinal_falso_rompimento

  except Exception as e:
    print(f'Erro ao analisar {ticker}: {e}')
    return None, None


def executar_varredura():
  fuso_br = timezone(timedelta(hours=-3))
  agora_br = datetime.now(fuso_br).strftime('%H:%M')
  print(f'[{agora_br}] Iniciando varredura M5...')

  lista_laterais = []
  lista_rompimentos = []

  for ativo in ATIVOS:
    res_lat, res_romp = analisar_par(ativo)
    if res_lat:
      lista_laterais.append(res_lat)
    if res_romp:
      lista_rompimentos.append(res_romp)

  mensagens_para_enviar = []

  if lista_laterais:
    msg1 = f'🎯 *CONFLUÊNCIA LATERAL M5 (BORDA + PAVIO + RSI)*\n⏰ Horário: {agora_br}\n\n'
    for item in lista_laterais:
      msg1 += (
          f"📊 *{item['par']}*\n"
          f"├ {item['direcao']}\n"
          f"├ RSI: *{item['rsi']}* | Pavio médio: *{item['pavio']}%*\n"
          f"├ Resistência: `{item['topo']}`\n"
          f"└ Suporte: `{item['fundo']}`\n\n"
      )
    mensagens_para_enviar.append(msg1)

  if lista_rompimentos:
    msg2 = f'⚡ *FALSO ROMPIMENTO M5 (ZONA ISOLADA ~3H)*\n⏰ Horário: {agora_br}\n\n'
    for item in lista_rompimentos:
      msg2 += (
          f"📊 *{item['par']}*\n"
          f"├ {item['tipo']}\n"
          f"├ Zona 3H: `{item['nivel']}`\n"
          f"└ Pavio ponta: *{item['pavio']}%* | RSI: *{item['rsi']}*\n\n"
      )
    mensagens_para_enviar.append(msg2)

  if mensagens_para_enviar:
    texto_final = (
        '\n'.join(mensagens_para_enviar)
        + '_Confira o payout na DayProfit antes de entrar._'
    )
    enviar_telegram(texto_final)
    print(
        f'✅ Alerta enviado! ({len(lista_laterais)} laterais,'
        f' {len(lista_rompimentos)} falsos rompimentos)'
    )
  else:
    print(f'🔎 Varredura M5 concluída ({agora_br}): Nenhuma oportunidade agora.')


if __name__ == '__main__':
  executar_varredura()
