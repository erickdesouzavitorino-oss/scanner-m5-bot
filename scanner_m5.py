from datetime import datetime, timedelta, timezone
import json
import os
import time

import numpy as np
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
    'GBPCHF=X', 'AUDCAD=X', 'AUDCHF=X', 'AUDNZD=X', 'NZDCAD=X',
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
# RADARES DE RETRAÇÃO M5 (pré-alerta: entrada no toque do nível na vela em formação)
# Níveis no estilo do indicador RETRACAOST: topos/fundos fractais (2 velas de cada lado)
# e máximas/mínimas de 10, 30, 60, 100, 150 e 200 velas.
# ==========================================
# Parâmetros (medidos em "velas médias" = amplitude média das últimas 20 velas)
ALCANCE = 0.6            # preço atual a no máximo 1 vela média do nível
TOL_NIVEL = 0.30         # tolerância para considerar dois toques no mesmo nível
FATOR_V = 1.5            # profundidade mínima do "V" de cada lado do topo/fundo
FR_IDADE_MIN = 36        # falso rompimento: nível com pelo menos 3h (36 velas)...
FR_IDADE_MAX = 72        # ...e no máximo 6h
DT_JANELA = 36           # duplo topo/fundo: os dois toques nas últimas 3h
DT_SEPARACAO = 4         # mínimo de velas entre os dois toques
DT_RECUO = 2.0           # recuo mínimo entre os dois toques
LAT_VELAS = 12           # lateral: caixa da última 1h (12 velas)
LAT_ALTURA_MAX = 3.5     # altura máxima da caixa
LAT_TOQUES_MIN = 4       # pavios encostando no nível (backtest 60d: 3 -> 4 corta ~34% dos alertas de lateral)
LAT_PAVIO_MIN = 0.35     # pavio médio das últimas 10 velas
LAT_DESLIGADO = {'EURUSD=X', 'AUDUSD=X', 'NZDUSD=X'}  # feed do Yahoo sem pavio nesses pares: lateral desligada


def _fractais(h, l, lado):
  """Mesma regra do indicador RETRACAOST: vela maior/menor que as 2 anteriores e as 2 seguintes."""
  idx = []
  for i in range(2, len(h) - 2):
    if lado == 'topo':
      if h[i] >= h[i-1] and h[i] >= h[i-2] and h[i] >= h[i+1] and h[i] >= h[i+2]:
        idx.append(i)
    else:
      if l[i] <= l[i-1] and l[i] <= l[i-2] and l[i] <= l[i+1] and l[i] <= l[i+2]:
        idx.append(i)
  return idx


def _em_v(h, l, i, lado, mv):
  a, b = max(0, i - 6), min(len(h), i + 7)
  if lado == 'topo':
    return h[i] - l[a:i].min() >= FATOR_V * mv and h[i] - l[i+1:b].min() >= FATOR_V * mv
  return h[a:i].max() - l[i] >= FATOR_V * mv and h[i+1:b].max() - l[i] >= FATOR_V * mv


def confluencia(df, nivel, mv):
  """Linhas HH/LL do indicador (10, 30, 60, 100, 150, 200 velas) que coincidem com o nível."""
  nomes = []
  for n in (10, 30, 60, 100, 150, 200):
    if len(df) > n:
      if abs(df['High'].iloc[-n-1:-1].max() - nivel) <= TOL_NIVEL * mv:
        nomes.append(f'HH{n}')
      if abs(df['Low'].iloc[-n-1:-1].min() - nivel) <= TOL_NIVEL * mv:
        nomes.append(f'LL{n}')
  return nomes


def analisar_niveis(df):
  """df = velas M5 já fechadas. Retorna lista de sinais (pré-alerta para retração M5 na próxima vela)."""
  if len(df) < FR_IDADE_MAX + 10:
    return []
  h, l = df['High'].values, df['Low'].values
  o, c = df['Open'].values, df['Close'].values
  n = len(df)
  amp = h - l
  mv = amp[-20:].mean()
  if mv <= 0:
    return []
  preco = c[-1]
  sinais = []
  usados = set()

  for lado in ('topo', 'fundo'):
    sentido = 1 if lado == 'topo' else -1  # topo -> PUT, fundo -> CALL
    ext = h if lado == 'topo' else l

    def no_alcance(nivel):
      dist = (nivel - preco) * sentido
      return 0 < dist <= ALCANCE * mv

    def intacto(desde, nivel, folga=0.0):
      if desde >= n:
        return True
      return (ext[desde:] * sentido).max() < (nivel + folga * sentido) * sentido

    piv = _fractais(h, l, lado)

    # ---- Radar 2: falso rompimento de topo/fundo com 3h+ ----
    cand = [i for i in piv if FR_IDADE_MIN <= n - 1 - i <= FR_IDADE_MAX
            and _em_v(h, l, i, lado, mv) and intacto(i + 1, ext[i]) and no_alcance(ext[i])]
    if cand:
      i = min(cand, key=lambda k: abs(ext[k] - preco))
      sinais.append({'radar': 'FR', 'lado': lado, 'nivel': ext[i], 'ref': df.index[i],
                     })
      usados.add(lado)
      continue

    # ---- Radar 3: duplo topo/fundo em V -> terceiro toque ----
    rec = [i for i in piv if n - 1 - i <= DT_JANELA and _em_v(h, l, i, lado, mv)]
    achou = None
    for b in reversed(rec):
      for a in reversed([k for k in rec if k <= b - DT_SEPARACAO]):
        if abs(ext[a] - ext[b]) > TOL_NIVEL * mv:
          continue
        nivel = max(ext[a], ext[b]) if lado == 'topo' else min(ext[a], ext[b])
        meio = l[a:b+1].min() if lado == 'topo' else h[a:b+1].max()
        if abs(nivel - meio) < DT_RECUO * mv:
          continue
        if not intacto(a + 1, nivel, TOL_NIVEL * mv * 0.5) or not no_alcance(nivel):
          continue
        achou = (a, b, nivel)
        break
      if achou:
        break
    if achou:
      a, b, nivel = achou
      sinais.append({'radar': 'DT', 'lado': lado, 'nivel': nivel, 'ref': df.index[a],
                     't1': df.index[a], 't2': df.index[b]})
      usados.add(lado)
      continue

    # ---- Radar 1: lateral com muito pavio -> toque na borda ----
    cx_h, cx_l, cx_c = h[-LAT_VELAS:], l[-LAT_VELAS:], c[-LAT_VELAS:]
    if cx_h.max() - cx_l.min() > LAT_ALTURA_MAX * mv:
      continue
    cx_ext = cx_h if lado == 'topo' else cx_l
    nivel = cx_ext.max() if lado == 'topo' else cx_ext.min()
    toque = np.abs(cx_ext - nivel) <= TOL_NIVEL * mv
    rejeitou = toque & ((nivel - cx_c) * sentido >= TOL_NIVEL * mv * 0.5)
    corpo = np.abs(o - c)[-10:]
    pavio = ((amp[-10:] - corpo) / np.where(amp[-10:] == 0, 1, amp[-10:])).mean()
    if toque.sum() >= LAT_TOQUES_MIN and rejeitou.sum() >= LAT_TOQUES_MIN and pavio >= LAT_PAVIO_MIN and no_alcance(nivel):
      sinais.append({'radar': 'LAT', 'lado': lado, 'nivel': nivel, 'ref': None,
                     'toques': int(toque.sum()), 'pavio': pavio})
  for s in sinais:
    s['conf'] = confluencia(df, s['nivel'], mv)
    s['mv'] = mv
    s['preco'] = preco
  return sinais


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

NOMES_RADAR = {
    'FR': '⚡ Falso rompimento (topo/fundo de 3h+)',
    'DT': '🔁 Topo/fundo duplo em V → 3º toque',
    'LAT': '📦 Lateral com pavios → borda',
}


def hora_br(ts):
  return pd.Timestamp(ts).tz_convert(FUSO_BR).strftime('%H:%M')


def analisar_par(ticker, agora_utc):
  try:
    df = baixar_velas(ticker)
    if df is None:
      print(f'{ticker}: sem dados.')
      return []
    df = df.dropna(subset=['Open', 'High', 'Low', 'Close'])
    df = somente_velas_fechadas(df, agora_utc)
    if len(df) < FR_IDADE_MAX + 10:
      return []

    hora_vela = df.index[-1]
    fechamento_ultima = hora_vela + pd.Timedelta(minutes=TIMEFRAME_MIN)
    if agora_utc - fechamento_ultima > pd.Timedelta(minutes=VELA_MAX_ATRASO_MIN):
      print(f'{ticker}: última vela fechada às {fechamento_ultima} (atrasada), ignorando.')
      return []

    sinais = analisar_niveis(df.tail(250))
    if ticker in LAT_DESLIGADO:
      sinais = [s for s in sinais if s['radar'] != 'LAT']
    casas = 3 if df['Close'].iloc[-1] > 20 else 5
    for s in sinais:
      s['par'] = formatar_nome(ticker)
      s['entrada'] = hora_br(fechamento_ultima)
      s['chave'] = f"{s['radar']}|{ticker}|{s['lado']}|{round(s['nivel'], casas)}"
      s['nivel_txt'] = f"{s['nivel']:.{casas}f}"
      s['preco_txt'] = f"{s['preco']:.{casas}f}"
    return sinais

  except Exception as e:
    print(f'Erro ao analisar {ticker}: {e}')
    return []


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

  novos = []
  for ativo in ATIVOS:
    for sinal in analisar_par(ativo, agora_utc):
      if sinal['chave'] in estado:
        print(f"Nível já avisado: {sinal['chave']}")
        continue
      novos.append(sinal)

  if not novos:
    print(f'🔎 Varredura M5 concluída ({agora_br}): Nenhuma oportunidade agora.')
    salvar_estado(estado)
    return

  ordem = {'FR': 0, 'DT': 1, 'LAT': 2}
  novos.sort(key=lambda s: ordem[s['radar']])
  texto = f"🎯 *RETRAÇÃO M5* — vela das {novos[0]['entrada']}\n\n"
  for s in novos:
    direcao = '🔴 PUT' if s['lado'] == 'topo' else '🟢 CALL'
    if s['radar'] == 'FR':
      detalhe = f"{'Topo' if s['lado'] == 'topo' else 'Fundo'} das {hora_br(s['ref'])}, intacto desde então"
    elif s['radar'] == 'DT':
      detalhe = f"Toques às {hora_br(s['t1'])} e {hora_br(s['t2'])}"
    else:
      detalhe = f"{s['toques']} pavios no nível, pavio médio {s['pavio']:.0%}"
    conf = f"\n├ Confluência: {', '.join(s['conf'])}" if s['conf'] else ''
    texto += (
        f"📊 *{s['par']}* — {direcao} no toque em `{s['nivel_txt']}`\n"
        f"├ {NOMES_RADAR[s['radar']]}\n"
        f"├ {detalhe}{conf}\n"
        f"└ Preço agora: `{s['preco_txt']}`\n\n"
    )
  texto += '_Entre só se o preço tocar o nível nesta vela. Confira o nível no gráfico e o payout na DayProfit._'

  if enviar_telegram(texto):
    agora_iso = datetime.now(timezone.utc).isoformat()
    for s in novos:
      estado[s['chave']] = agora_iso
    print(f'✅ Alerta enviado! ({len(novos)} sinais)')

  salvar_estado(estado)


if __name__ == '__main__':
  executar_varredura()
