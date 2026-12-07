from datetime import datetime, timedelta, timezone
import json
import os
import time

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
    'EURUSD=X', 'GBPUSD=X', 'USDJPY=X', 'AUDUSD=X', 'USDCAD=X', 'USDCHF=X',
    'NZDUSD=X',
    # Pares Cruzados (Minors / Cruzamentos)
    'EURJPY=X', 'GBPJPY=X', 'AUDJPY=X', 'CADJPY=X', 'CHFJPY=X', 'NZDJPY=X',
    'EURGBP=X', 'EURAUD=X', 'EURCAD=X', 'EURCHF=X', 'GBPAUD=X', 'GBPCAD=X',
    'GBPCHF=X', 'AUDCAD=X', 'AUDCHF=X', 'AUDNZD=X',
    # Ouro e Cripto (Mercado Aberto)
    'GC=F', 'BTC-USD', 'ETH-USD',
]

# ==========================================
# PARÂMETROS GERAIS
# ==========================================
TIMEFRAME_MIN = 5
VELA_MAX_ATRASO_MIN = 12  # Ignora o ativo se a última vela fechada for mais velha que isso (dado travado/atrasado)
ARQUIVO_ESTADO = 'estado_alertas.json'  # Guarda sinais já enviados (persistido via cache do Actions)
RETER_ESTADO_HORAS = 24
TENTATIVAS_DOWNLOAD = 3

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
PAVIO_DIR_ROMPIMENTO = 0.50  # 50% da vela precisa ser pavio EXCLUSIVAMENTE na ponta rompida
FATOR_RECUO_PICO = 2.5  # Recuo mínimo de 2.5x a vela média para formar pico pontudo
RSI_ROMPIMENTO_ALTA = 65  # Exige exaustão mínima no topo
RSI_ROMPIMENTO_BAIXA = 35  # Exige exaustão mínima no fundo

# ==========================================
# PARÂMETROS - RADAR 3 (DUPLO TOPO / DUPLO FUNDO)
# ==========================================
DT_VELAS_MIN = 6  # Topo/fundo anterior entre 30 min...
DT_VELAS_MAX = 30  # ...e 2h30 atrás
DT_TOLERANCIA = 0.35  # Distância máxima do nível, em velas médias
DT_RECUO_MIN = 2.0  # Recuo mínimo entre os dois toques, em velas médias
DT_PAVIO_MIN = 0.40  # Pavio de rejeição mínimo na vela do segundo toque
DT_RSI_TOPO = 60  # RSI mínimo no duplo topo (PUT)
DT_RSI_FUNDO = 40  # RSI máximo no duplo fundo (CALL)

FUSO_BR = timezone(timedelta(hours=-3))


def calcular_rsi(series, periodo=14):
  """RSI com suavização de Wilder (igual MT4/MT5, TradingView e a maioria das corretoras)."""
  delta = series.diff()
  ganho = delta.clip(lower=0)
  perda = -delta.clip(upper=0)
  media_ganho = ganho.ewm(alpha=1 / periodo, min_periods=periodo, adjust=False).mean()
  media_perda = perda.ewm(alpha=1 / periodo, min_periods=periodo, adjust=False).mean()
  rs = media_ganho / media_perda
  rsi = 100 - (100 / (1 + rs))
  # Sem perdas no período = RSI 100
  return rsi.where(media_perda != 0, 100)


# ==========================================
# ESTADO (evita alerta repetido)
# ==========================================
def carregar_estado():
  try:
    with open(ARQUIVO_ESTADO, 'r', encoding='utf-8') as f:
      return json.load(f)
  except (FileNotFoundError, json.JSONDecodeError):
    return {}


def salvar_estado(estado):
  limite = (datetime.now(timezone.utc) - timedelta(hours=RETER_ESTADO_HORAS)).isoformat()
  estado = {k: v for k, v in estado.items() if v >= limite}
  with open(ARQUIVO_ESTADO, 'w', encoding='utf-8') as f:
    json.dump(estado, f, indent=2)


# ==========================================
# TELEGRAM
# ==========================================
def enviar_telegram(mensagem):
  if not TELEGRAM_TOKEN or not CHAT_ID:
    print('Erro: Token ou Chat ID não configurados.')
    return False
  token = TELEGRAM_TOKEN.strip()
  chat = CHAT_ID.strip()
  endereco = f'https://api.telegram.org/bot{token}/sendMessage'

  # Telegram aceita no máximo 4096 caracteres por mensagem
  partes, atual = [], ''
  for bloco in mensagem.split('\n\n'):
    if len(atual) + len(bloco) + 2 > 4000:
      partes.append(atual)
      atual = ''
    atual += bloco + '\n\n'
  if atual.strip():
    partes.append(atual)

  ok = True
  for parte in partes:
    payload = {'chat_id': chat, 'text': parte.strip(), 'parse_mode': 'Markdown'}
    try:
      resposta = requests.post(endereco, data=payload, timeout=10)
      print(f'Status Telegram: {resposta.status_code}')
      if resposta.status_code != 200:
        print(resposta.text)
        # Se o Markdown quebrar, manda em texto puro para não perder o sinal
        payload.pop('parse_mode')
        resposta = requests.post(endereco, data=payload, timeout=10)
        ok = ok and resposta.status_code == 200
    except Exception as e:
      print(f'Erro ao enviar Telegram: {e}')
      ok = False
  return ok


def formatar_nome(ticker):
  nome = ticker.replace('=X', '').replace('=F', '')
  if nome == 'GC':
    return 'XAU/USD (Ouro)'
  if len(nome) == 6 and '-' not in nome:
    return f'{nome[:3]}/{nome[3:]}'
  return nome


# ==========================================
# DADOS
# ==========================================
def baixar_velas(ticker):
  for tentativa in range(1, TENTATIVAS_DOWNLOAD + 1):
    try:
      df = yf.download(
          ticker, period='5d', interval='5m', progress=False, auto_adjust=True
      )
      if df is not None and not df.empty:
        if isinstance(df.columns, pd.MultiIndex):
          df.columns = df.columns.get_level_values(0)
        return df
    except Exception as e:
      print(f'{ticker}: falha no download (tentativa {tentativa}): {e}')
    time.sleep(2 * tentativa)
  return None


def somente_velas_fechadas(df, agora_utc):
  """Remove a vela em formação usando o horário, em vez de sempre cortar a última linha."""
  idx = df.index
  if idx.tz is None:
    idx = idx.tz_localize('UTC')
  else:
    idx = idx.tz_convert('UTC')
  df = df.copy()
  df.index = idx
  fechamento = df.index + pd.Timedelta(minutes=TIMEFRAME_MIN)
  return df[fechamento <= agora_utc]


def analisar_par(ticker, agora_utc):
  try:
    df = baixar_velas(ticker)
    if df is None:
      print(f'{ticker}: sem dados.')
      return None, None, None

    df = df.dropna(subset=['Open', 'High', 'Low', 'Close'])
    df['RSI'] = calcular_rsi(df['Close'], periodo=14)
    df = somente_velas_fechadas(df, agora_utc)
    if len(df) < 55:
      return None, None, None

    df_hist = df.tail(50).copy()
    ultima_vela = df_hist.iloc[-1]
    hora_vela = df_hist.index[-1]

    # Dado atrasado/travado (mercado fechado, Yahoo atrasado) -> não gera sinal velho
    fechamento_ultima = hora_vela + pd.Timedelta(minutes=TIMEFRAME_MIN)
    if agora_utc - fechamento_ultima > pd.Timedelta(minutes=VELA_MAX_ATRASO_MIN):
      print(f'{ticker}: última vela fechada às {fechamento_ultima} (atrasada), ignorando.')
      return None, None, None

    df_hist['amplitude'] = df_hist['High'] - df_hist['Low']
    df_hist['corpo'] = (df_hist['Open'] - df_hist['Close']).abs()
    df_hist['pavios'] = df_hist['amplitude'] - df_hist['corpo']
    df_hist['prop_pavio'] = df_hist['pavios'] / df_hist['amplitude'].replace(0, 1)
    ultima_vela = df_hist.iloc[-1]

    nome_ativo = formatar_nome(ticker)
    hora_vela_br = hora_vela.tz_convert(FUSO_BR).strftime('%H:%M')
    chave_vela = hora_vela.isoformat()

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
    ultimo_rsi = ultima_vela['RSI']

    if altura_caixa > 0 and pd.notna(ultimo_rsi):
      esta_lateral = altura_caixa <= (media_vela * FATOR_LATERAL)
      muito_pavio = media_pavio >= MINIMO_PAVIO
      zona_tolerancia = altura_caixa * MARGEM_TOQUE

      tocou_topo = ultima_vela['High'] >= (topo_20 - zona_tolerancia)
      tocou_fundo = ultima_vela['Low'] <= (fundo_20 + zona_tolerancia)

      direcao_lat = None
      if tocou_topo and ultimo_rsi >= RSI_SOBRECOMPRA:
        direcao_lat = '🔴 TOQUE NO TOPO + SOBRECOMPRA (Possível PUT)'
      elif tocou_fundo and ultimo_rsi <= RSI_SOBREVENDA:
        direcao_lat = '🟢 TOQUE NO FUNDO + SOBREVENDA (Possível CALL)'

      if esta_lateral and muito_pavio and direcao_lat:
        sinal_lateral = {
            'chave': f'LAT|{ticker}|{chave_vela}',
            'par': nome_ativo,
            'vela': hora_vela_br,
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
    janela_meio = df_hist.iloc[-(VELAS_MIN_3H - 1):-1]

    topo_3h = janela_3h['High'].max()
    fundo_3h = janela_3h['Low'].min()

    # 1. Garante isolamento (preço não rompeu no meio do caminho)
    topo_isolado = janela_meio['High'].max() < topo_3h
    fundo_isolado = janela_meio['Low'].min() > fundo_3h

    # 2. Garante que o pico de 3h é "pontudo" (houve recuo claro no meio do caminho)
    distancia_recuo_topo = topo_3h - janela_meio['Low'].min()
    distancia_recuo_fundo = janela_meio['High'].max() - fundo_3h

    pico_topo_valido = topo_isolado and distancia_recuo_topo >= media_vela * FATOR_RECUO_PICO
    pico_fundo_valido = fundo_isolado and distancia_recuo_fundo >= media_vela * FATOR_RECUO_PICO

    # 3. Pavio EXCLUSIVO da ponta superior e inferior da última vela
    amp_ultima = ultima_vela['amplitude']
    if amp_ultima > 0 and pd.notna(ultimo_rsi):
      pavio_superior = (ultima_vela['High'] - max(ultima_vela['Open'], ultima_vela['Close'])) / amp_ultima
      pavio_inferior = (min(ultima_vela['Open'], ultima_vela['Close']) - ultima_vela['Low']) / amp_ultima

      if (
          pico_topo_valido
          and ultima_vela['High'] > topo_3h
          and ultima_vela['Close'] < topo_3h
          and pavio_superior >= PAVIO_DIR_ROMPIMENTO
          and ultimo_rsi >= RSI_ROMPIMENTO_ALTA
      ):
        sinal_falso_rompimento = {
            'chave': f'ROMP|{ticker}|{chave_vela}',
            'par': nome_ativo,
            'vela': hora_vela_br,
            'tipo': '🔴 FALSO ROMPIMENTO DE TOPO 3H (Possível PUT)',
            'nivel': round(topo_3h, 5),
            'pavio': round(pavio_superior * 100, 1),
            'rsi': round(ultimo_rsi, 1),
        }
      elif (
          pico_fundo_valido
          and ultima_vela['Low'] < fundo_3h
          and ultima_vela['Close'] > fundo_3h
          and pavio_inferior >= PAVIO_DIR_ROMPIMENTO
          and ultimo_rsi <= RSI_ROMPIMENTO_BAIXA
      ):
        sinal_falso_rompimento = {
            'chave': f'ROMP|{ticker}|{chave_vela}',
            'par': nome_ativo,
            'vela': hora_vela_br,
            'tipo': '🟢 FALSO ROMPIMENTO DE FUNDO 3H (Possível CALL)',
            'nivel': round(fundo_3h, 5),
            'pavio': round(pavio_inferior * 100, 1),
            'rsi': round(ultimo_rsi, 1),
        }

    # ---------------------------------------------------------
    # RADAR 3: DUPLO TOPO / DUPLO FUNDO (RETRAÇÃO M5)
    # ---------------------------------------------------------
    sinal_duplo = None
    anteriores = df_hist.iloc[-(DT_VELAS_MAX + 1):-DT_VELAS_MIN]
    recentes = df_hist.iloc[-DT_VELAS_MIN:-1]
    tol = media_vela * DT_TOLERANCIA
    if amp_ultima > 0 and pd.notna(ultimo_rsi) and media_vela > 0:
      nivel_topo = anteriores['High'].max()
      nivel_fundo = anteriores['Low'].min()
      apos_topo = df_hist.loc[anteriores['High'].idxmax():].iloc[:-1]
      apos_fundo = df_hist.loc[anteriores['Low'].idxmin():].iloc[:-1]
      recuo_topo = nivel_topo - apos_topo['Low'].min()
      recuo_fundo = apos_fundo['High'].max() - nivel_fundo

      if (
          abs(ultima_vela['High'] - nivel_topo) <= tol
          and recentes['High'].max() < nivel_topo - tol * 0.5
          and recuo_topo >= media_vela * DT_RECUO_MIN
          and pavio_superior >= DT_PAVIO_MIN
          and ultima_vela['Close'] < nivel_topo
          and ultimo_rsi >= DT_RSI_TOPO
      ):
        sinal_duplo = {
            'chave': f'DUPLO|{ticker}|{chave_vela}',
            'par': nome_ativo,
            'vela': hora_vela_br,
            'tipo': '🔴 DUPLO TOPO (Possível PUT)',
            'nivel': round(nivel_topo, 5),
            'pavio': round(pavio_superior * 100, 1),
            'rsi': round(ultimo_rsi, 1),
        }
      elif (
          abs(ultima_vela['Low'] - nivel_fundo) <= tol
          and recentes['Low'].min() > nivel_fundo + tol * 0.5
          and recuo_fundo >= media_vela * DT_RECUO_MIN
          and pavio_inferior >= DT_PAVIO_MIN
          and ultima_vela['Close'] > nivel_fundo
          and ultimo_rsi <= DT_RSI_FUNDO
      ):
        sinal_duplo = {
            'chave': f'DUPLO|{ticker}|{chave_vela}',
            'par': nome_ativo,
            'vela': hora_vela_br,
            'tipo': '🟢 DUPLO FUNDO (Possível CALL)',
            'nivel': round(nivel_fundo, 5),
            'pavio': round(pavio_inferior * 100, 1),
            'rsi': round(ultimo_rsi, 1),
        }

    return sinal_lateral, sinal_falso_rompimento, sinal_duplo

  except Exception as e:
    print(f'Erro ao analisar {ticker}: {e}')
    return None, None, None


def executar_varredura():
  agora_utc = pd.Timestamp.now(tz='UTC')
  agora_br = agora_utc.tz_convert(FUSO_BR).strftime('%H:%M')
  print(f'[{agora_br}] Iniciando varredura M5...')

  estado = carregar_estado()

  # Aviso diário: na primeira varredura do dia (horário de Brasília), confirma que o robô está rodando
  chave_aviso = f"aviso_ativo_{agora_utc.tz_convert(FUSO_BR).strftime('%Y-%m-%d')}"
  if chave_aviso not in estado:
    if enviar_telegram('Scanner ativo ✅'):
      estado[chave_aviso] = datetime.now(timezone.utc).isoformat()
      print('Aviso diário enviado: Scanner ativo ✅')

  lista_laterais = []
  lista_rompimentos = []
  lista_duplos = []

  for ativo in ATIVOS:
    res_lat, res_romp, res_duplo = analisar_par(ativo, agora_utc)
    for sinal, lista in ((res_lat, lista_laterais), (res_romp, lista_rompimentos), (res_duplo, lista_duplos)):
      if not sinal:
        continue
      if sinal['chave'] in estado:
        print(f"Sinal repetido ignorado: {sinal['chave']}")
        continue
      lista.append(sinal)

  mensagens_para_enviar = []

  if lista_laterais:
    msg1 = f'🎯 *CONFLUÊNCIA LATERAL M5 (BORDA + PAVIO + RSI)*\n⏰ Horário: {agora_br}\n\n'
    for item in lista_laterais:
      msg1 += (
          f"📊 *{item['par']}* (vela {item['vela']})\n"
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
          f"📊 *{item['par']}* (vela {item['vela']})\n"
          f"├ {item['tipo']}\n"
          f"├ Zona 3H: `{item['nivel']}`\n"
          f"└ Pavio ponta: *{item['pavio']}%* | RSI: *{item['rsi']}*\n\n"
      )
    mensagens_para_enviar.append(msg2)

  if lista_duplos:
    msg3 = f'🔁 *DUPLO TOPO / FUNDO M5 (RETRAÇÃO)*\n⏰ Horário: {agora_br}\n\n'
    for item in lista_duplos:
      msg3 += (
          f"📊 *{item['par']}* (vela {item['vela']})\n"
          f"├ {item['tipo']}\n"
          f"├ Nível: `{item['nivel']}`\n"
          f"└ Pavio: *{item['pavio']}%* | RSI: *{item['rsi']}*\n\n"
      )
    mensagens_para_enviar.append(msg3)

  if mensagens_para_enviar:
    texto_final = '\n'.join(mensagens_para_enviar) + '_Confira o payout na DayProfit antes de entrar._'
    if enviar_telegram(texto_final):
      agora_iso = datetime.now(timezone.utc).isoformat()
      for item in lista_laterais + lista_rompimentos + lista_duplos:
        estado[item['chave']] = agora_iso
    print(f'✅ Alerta enviado! ({len(lista_laterais)} laterais, {len(lista_rompimentos)} falsos rompimentos, {len(lista_duplos)} duplos)')
  else:
    print(f'🔎 Varredura M5 concluída ({agora_br}): Nenhuma oportunidade agora.')

  salvar_estado(estado)


if __name__ == '__main__':
  executar_varredura()
