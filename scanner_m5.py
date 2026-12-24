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
TENTATIVAS_DOWNLOAD = 3

# ==========================================
# RADAR LATERAL (retração M5 na borda de uma caixa lateral com muitos pavios)
# Backtest de 60 dias (Yahoo M5, 24 ativos): a caixa de 2h com estas regras acertou ~83%
# das retrações em que o preço tocou a borda, contra ~59% de qualquer borda de 2h sem filtro.
# As medidas são em % da altura da própria caixa, então valem igual para todos os ativos.
# ==========================================
LAT_VELAS = 24           # caixa das últimas 2h (24 velas M5)
LAT_FAIXA_BORDA = 0.15   # "toque" = pavio nos 15% de cima (topo) ou de baixo (fundo) da caixa
LAT_REJEICAO = 0.30      # rejeição = vela que tocou e fechou a 30%+ da caixa longe da borda
LAT_TOQUES_MIN = 5       # mínimo de toques rejeitados na borda do sinal
LAT_TOQUES_OPOSTA = 2    # mínimo de toques na borda oposta (confirma que é lateral, não tendência)
LAT_DIST_MAX = 0.25      # preço atual no quarto da caixa mais perto da borda
LAT_PAVIO_MIN = 0.45     # pavio médio das últimas 10 velas (45% da vela é pavio)
LAT_RSI_MIN = 55         # RSI(14) >= 55 no topo (PUT) / <= 45 no fundo (CALL)
LAT_DESLIGADO = {'EURUSD=X', 'AUDUSD=X', 'NZDUSD=X'}  # feed do Yahoo sem pavio nesses pares: lateral desligada
TOL_CONFLUENCIA = 0.30   # em velas médias: linhas HH/LL que coincidem com a borda
MIN_VELAS = 60

# ==========================================
# PARES LATERAIS COM PAVIO (última 1h) — lista os pares que estão "andando de lado" agora:
# velas lado a lado (uma em cima da outra), corpos pequenos concentrados no meio da caixa,
# muito pavio e nenhuma inclinação (referência: AUD/CAD de 22/12 às 08h; AUD/NZD em escada
# subindo no mesmo horário NÃO deve entrar). Não é sinal de entrada: mostra onde olhar.
# Backtest 60 dias (Yahoo M5, 24 ativos, 07h–12h dias úteis): a retração na borda deu certo
# em ~86% dos toques (contra ~83% do filtro anterior e ~71% sem filtro), com menos pares.
# 22/12: limites de lateralidade afrouxados levemente (inclinação, metades, corpos,
# sobreposição e deslocamento): ~2x mais pares por análise, acerto ~79% vs ~80% (3 velas).
# ==========================================
PAR_VELAS = 12            # última 1h (12 velas M5)
PAR_PAVIO_MIN = 0.75      # pavio médio das 12 velas (75% da vela é pavio)
PAR_TOQUES_MIN = 4        # mínimo de velas tocando cada borda (topo e fundo)
PAR_FAIXA_BORDA = 0.20    # "toque" = pavio nos 20% de cima/baixo da caixa
PAR_DESLOC_MAX = 0.50     # quanto o preço andou na 1h, em % da altura da caixa
PAR_ALTURA_MAX = 3.0      # altura da caixa em velas médias (caixa estreita)
PAR_ATIVIDADE_MIN = 0.80  # tamanho médio das velas vs. as últimas 200 (descarta mercado parado)
PAR_INCLINACAO_MAX = 0.20 # linha de tendência do meio das velas anda no máx. 20% da caixa em 1h
PAR_METADES_MAX = 0.15    # 1ª meia hora e 2ª meia hora no mesmo nível (máx. 15% da caixa)
PAR_CORPOS_MAX = 0.40     # corpos das velas ocupam no máx. 40% da altura da caixa (no meio)
PAR_SOBREPOSICAO_MIN = 0.80  # cada vela repete em média 80%+ da faixa da vela anterior
PAR_MAX_VELAS_PARADAS = 2 # velas sem movimento (feed travado) toleradas na 1h


def confluencia(df, nivel, mv):
  """Linhas HH/LL do indicador (10, 30, 60, 100, 150, 200 velas) que coincidem com o nível."""
  nomes = []
  for n in (10, 30, 60, 100, 150, 200):
    if len(df) > n:
      if abs(df['High'].iloc[-n-1:-1].max() - nivel) <= TOL_CONFLUENCIA * mv:
        nomes.append(f'HH{n}')
      if abs(df['Low'].iloc[-n-1:-1].min() - nivel) <= TOL_CONFLUENCIA * mv:
        nomes.append(f'LL{n}')
  return nomes


def analisar_niveis(df):
  """df = velas M5 já fechadas. Retorna os sinais de lateral (retração M5 na borda)."""
  if len(df) < MIN_VELAS:
    return []
  h, l = df['High'].values, df['Low'].values
  o, c = df['Open'].values, df['Close'].values
  amp = h - l
  mv = amp[-20:].mean()
  cx_h, cx_l, cx_c = h[-LAT_VELAS:], l[-LAT_VELAS:], c[-LAT_VELAS:]
  topo, fundo = cx_h.max(), cx_l.min()
  altura = topo - fundo
  if mv <= 0 or altura <= 0:
    return []
  preco = c[-1]
  corpo = np.abs(o - c)[-10:]
  pavio = ((amp[-10:] - corpo) / np.where(amp[-10:] == 0, 1, amp[-10:])).mean()
  if pavio < LAT_PAVIO_MIN:
    return []
  rsi = calcular_rsi(pd.Series(c)).iloc[-1]
  faixa = LAT_FAIXA_BORDA * altura
  toca_topo = cx_h >= topo - faixa
  toca_fundo = cx_l <= fundo + faixa
  sinais = []
  for lado in ('topo', 'fundo'):
    if lado == 'topo':
      nivel, toques, oposta = topo, toca_topo, toca_fundo.sum()
      rejeitou = toques & (cx_c <= topo - LAT_REJEICAO * altura)
      dist = (topo - preco) / altura
      rsi_ok = rsi >= LAT_RSI_MIN
    else:
      nivel, toques, oposta = fundo, toca_fundo, toca_topo.sum()
      rejeitou = toques & (cx_c >= fundo + LAT_REJEICAO * altura)
      dist = (preco - fundo) / altura
      rsi_ok = rsi <= 100 - LAT_RSI_MIN
    if (rejeitou.sum() >= LAT_TOQUES_MIN and oposta >= LAT_TOQUES_OPOSTA
        and 0 <= dist <= LAT_DIST_MAX and rsi_ok):
      sinais.append({'radar': 'LAT', 'lado': lado, 'nivel': nivel, 'ref': None,
                     'toques': int(rejeitou.sum()), 'oposta': int(oposta), 'pavio': pavio,
                     'rsi': float(rsi), 'dist': float(dist),
                     'caixa': (fundo, topo)})
  for s in sinais:
    s['conf'] = confluencia(df, s['nivel'], mv)
    s['mv'] = mv
    s['preco'] = preco
  return sinais


def metricas_lateralidade(o, h, l, c):
  """Medidas de "velas lado a lado", em % da altura da caixa."""
  topo, fundo = h.max(), l.min()
  altura = topo - fundo
  meio = (h + l) / 2
  x = np.arange(len(meio))
  inclinacao = np.polyfit(x, meio, 1)[0] * (len(meio) - 1) / altura
  metade = len(meio) // 2
  metades = abs(meio[metade:].mean() - meio[:metade].mean()) / altura
  topo_corpo, base_corpo = np.maximum(o, c), np.minimum(o, c)
  corpos = (np.percentile(topo_corpo, 90) - np.percentile(base_corpo, 10)) / altura
  amp = np.where(h - l == 0, 1e-12, h - l)
  sobre = np.maximum(0, np.minimum(h[1:], h[:-1]) - np.maximum(l[1:], l[:-1])) / amp[1:]
  return {'inclinacao': float(inclinacao), 'metades': float(metades),
          'corpos': float(corpos), 'sobreposicao': float(sobre.mean())}


def analisar_par_lateral(df):
  """Lateral curta com muitos pavios na última 1h. Retorna [dict] ou []."""
  if len(df) < MIN_VELAS:
    return []
  h, l = df['High'].values, df['Low'].values
  o, c = df['Open'].values, df['Close'].values
  amp = h - l
  n = PAR_VELAS
  ja, jh, jl, jo, jc = amp[-n:], h[-n:], l[-n:], o[-n:], c[-n:]
  if (ja == 0).sum() > PAR_MAX_VELAS_PARADAS:
    return []
  topo, fundo = jh.max(), jl.min()
  altura = topo - fundo
  mv = ja.mean()
  base = amp[-200:].mean()
  if altura <= 0 or mv <= 0 or base <= 0:
    return []
  corpo = np.abs(jo - jc)
  pavio = ((ja - corpo) / np.where(ja == 0, 1, ja)).mean()
  desloc = abs(jc[-1] - jo[0]) / altura
  toques_topo = int((jh >= topo - PAR_FAIXA_BORDA * altura).sum())
  toques_fundo = int((jl <= fundo + PAR_FAIXA_BORDA * altura).sum())
  med = metricas_lateralidade(jo, jh, jl, jc)
  if (pavio >= PAR_PAVIO_MIN and toques_topo >= PAR_TOQUES_MIN
      and toques_fundo >= PAR_TOQUES_MIN and desloc <= PAR_DESLOC_MAX
      and altura / mv <= PAR_ALTURA_MAX and mv / base >= PAR_ATIVIDADE_MIN
      and abs(med['inclinacao']) <= PAR_INCLINACAO_MAX and med['metades'] <= PAR_METADES_MAX
      and med['corpos'] <= PAR_CORPOS_MAX and med['sobreposicao'] >= PAR_SOBREPOSICAO_MIN):
    # nota 0–100: quanto mais plana, sobreposta e com pavio, maior
    nota = 100 * (0.35 * pavio + 0.25 * med['sobreposicao']
                  + 0.20 * (1 - abs(med['inclinacao']) / PAR_INCLINACAO_MAX)
                  + 0.20 * (1 - med['corpos'] / PAR_CORPOS_MAX))
    return [{'radar': 'PAR', 'lado': 'caixa', 'nivel': topo, 'ref': None,
             'toques': toques_topo, 'oposta': toques_fundo, 'pavio': float(pavio),
             'desloc': float(desloc), 'posicao': float((c[-1] - fundo) / altura),
             'dist': 1 - float(pavio), 'caixa': (fundo, topo), 'preco': c[-1],
             'mv': mv, 'conf': [], 'nota': float(nota), **med}]
  return []


# ---- Lateral OTC (Safirion): medidas tiradas do AUD/CAD de 22/12 07:05–08:00 (foto de referência) ----
OTC_VELAS = 12              # última 1h
OTC_INCLINACAO_MAX = 0.15   # referência 0.05: meio das velas quase reto
OTC_METADES_MAX = 0.12      # referência 0.05: 1ª e 2ª meia hora no mesmo nível
OTC_DESLOC_MAX = 0.30       # referência 0.08: preço termina onde começou
OTC_TOQUES_MIN = 3          # referência 3 no topo e 7 no fundo (pavios nos 20% de cada borda)
OTC_PAVIO_MIN = 0.65        # referência 0.74 (só ~5% dos gráficos OTC têm isso)
OTC_CORPO_MAX = 0.20        # corpo médio em % da caixa (referência 0.12): velas pequenas lado a lado
OTC_FECHAMENTOS_MAX = 0.45  # fechamentos concentrados no meio da caixa (referência 0.29)
OTC_ATIVIDADE_MIN = 0.80    # descarta mercado parado
OTC_MAX_VELAS_PARADAS = 1


def medidas_otc(o, h, l, c):
  amp = h - l
  topo, fundo = h.max(), l.min()
  altura = topo - fundo
  corpo = np.abs(o - c)
  ampz = np.where(amp == 0, 1, amp)
  m = metricas_lateralidade(o, h, l, c)
  m.update({
      'pavio': float(((amp - corpo) / ampz).mean()),
      'corpo_rel': float((corpo / altura).mean()),
      'fechamentos': float((np.percentile(c, 90) - np.percentile(c, 10)) / altura),
      'desloc': float(abs(c[-1] - o[0]) / altura),
      'toques_topo': int((h >= topo - PAR_FAIXA_BORDA * altura).sum()),
      'toques_fundo': int((l <= fundo + PAR_FAIXA_BORDA * altura).sum()),
      'pavio_cima': float(((h - np.maximum(o, c)) > 0.25 * amp).mean()),
      'pavio_baixo': float(((np.minimum(o, c) - l) > 0.25 * amp).mean()),
  })
  return m


def analisar_lateral_otc(df):
  """Gráfico OTC parecido com a foto: caixa reta, velas pequenas lado a lado e muito pavio."""
  if len(df) < MIN_VELAS:
    return []
  h, l = df['High'].values, df['Low'].values
  o, c = df['Open'].values, df['Close'].values
  amp = h - l
  n = OTC_VELAS
  jo, jh, jl, jc, ja = o[-n:], h[-n:], l[-n:], c[-n:], amp[-n:]
  if (ja == 0).sum() > OTC_MAX_VELAS_PARADAS:
    return []
  topo, fundo = jh.max(), jl.min()
  altura, mv, base = topo - fundo, ja.mean(), amp[-200:].mean()
  if altura <= 0 or mv <= 0 or base <= 0:
    return []
  m = medidas_otc(jo, jh, jl, jc)
  if not (abs(m['inclinacao']) <= OTC_INCLINACAO_MAX and m['metades'] <= OTC_METADES_MAX
          and m['desloc'] <= OTC_DESLOC_MAX and m['toques_topo'] >= OTC_TOQUES_MIN
          and m['toques_fundo'] >= OTC_TOQUES_MIN and m['pavio'] >= OTC_PAVIO_MIN
          and m['corpo_rel'] <= OTC_CORPO_MAX and m['fechamentos'] <= OTC_FECHAMENTOS_MAX
          and mv / base >= OTC_ATIVIDADE_MIN):
    return []
  # nota 0–100: semelhança com a foto (quanto mais pavio, reto e com velas no meio, maior)
  nota = 100 * (0.30 * min(1, m['pavio'] / 0.74)
                + 0.20 * (1 - abs(m['inclinacao']) / OTC_INCLINACAO_MAX)
                + 0.15 * (1 - m['metades'] / OTC_METADES_MAX)
                + 0.20 * min(1, (OTC_FECHAMENTOS_MAX - m['fechamentos']) / (OTC_FECHAMENTOS_MAX - 0.29))
                + 0.15 * min(1, (OTC_CORPO_MAX - m['corpo_rel']) / (OTC_CORPO_MAX - 0.115)))
  return [{'radar': 'PAR', 'lado': 'caixa', 'nivel': topo, 'ref': None,
           'toques': m['toques_topo'], 'oposta': m['toques_fundo'], 'pavio': m['pavio'],
           'desloc': m['desloc'], 'posicao': float((c[-1] - fundo) / altura),
           'dist': 1 - m['pavio'], 'caixa': (fundo, topo), 'preco': c[-1],
           'mv': mv, 'conf': [], 'nota': float(max(0, nota)), **m}]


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
# TELEGRAM
# ==========================================
def enviar_telegram(mensagem, reply_markup=None):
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
    if reply_markup:
      payload['reply_markup'] = json.dumps(reply_markup)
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
    'LAT': '📦 Lateral com pavios (caixa de 2h)',
}


def hora_br(ts):
  return pd.Timestamp(ts).tz_convert(FUSO_BR).strftime('%H:%M')


def sinais_do_grafico(df, nome, chave_base, agora_utc, atrasados=None, desligar_lateral=False,
                      analise_caixa=None):
  """Roda a análise lateral num gráfico M5 (Yahoo ou OTC da Safirion) e formata os sinais."""
  if df is None or df.empty:
    if atrasados is not None:
      atrasados.append(nome)
    return []
  df = df.dropna(subset=['Open', 'High', 'Low', 'Close'])
  df = somente_velas_fechadas(df, agora_utc)
  if len(df) < MIN_VELAS:
    return []

  hora_vela = df.index[-1]
  fechamento_ultima = hora_vela + pd.Timedelta(minutes=TIMEFRAME_MIN)
  if agora_utc - fechamento_ultima > pd.Timedelta(minutes=VELA_MAX_ATRASO_MIN):
    print(f'{nome}: última vela fechada às {fechamento_ultima} (atrasada), ignorando.')
    if atrasados is not None:
      atrasados.append(nome)
    return []

  analise_caixa = analise_caixa or analisar_par_lateral
  sinais = analisar_niveis(df.tail(250)) + analise_caixa(df.tail(250))
  if desligar_lateral:
    sinais = [s for s in sinais if s['radar'] not in ('LAT', 'PAR')]
  casas = 3 if df['Close'].iloc[-1] > 20 else 5
  for s in sinais:
    s['par'] = nome
    s['entrada'] = hora_br(fechamento_ultima)
    s['chave'] = f"{s['radar']}|{chave_base}|{s['lado']}|{round(s['nivel'], casas)}"
    s['nivel_txt'] = f"{s['nivel']:.{casas}f}"
    s['preco_txt'] = f"{s['preco']:.{casas}f}"
    s['caixa_txt'] = f"{s['caixa'][0]:.{casas}f} – {s['caixa'][1]:.{casas}f}"
  return sinais


def analisar_par(ticker, agora_utc, atrasados=None):
  try:
    df = baixar_velas(ticker)
    if df is None:
      print(f'{ticker}: sem dados.')
    sem = []
    sinais = sinais_do_grafico(df, formatar_nome(ticker), ticker, agora_utc, sem,
                               desligar_lateral=ticker in LAT_DESLIGADO)
    if sem and atrasados is not None:
      atrasados.append(ticker)
    return sinais
  except Exception as e:
    print(f'Erro ao analisar {ticker}: {e}')
    return []


def montar_mensagem(sinais, agora_br, sem_dados=(), origem=''):
  """Texto do Telegram com o resultado de uma análise pedida pelo comando "Rodar análises"."""
  rodape_dados = ''
  if sem_dados:
    nomes = ', '.join(formatar_nome(t) for t in sem_dados)
    rodape_dados = f"\n\n_Sem dados atuais (mercado fechado ou feed atrasado): {nomes}_"

  titulo = f' {origem}' if origem else ''
  pares = sorted([s for s in sinais if s['radar'] == 'PAR'], key=lambda s: -s.get('nota', 0))
  sinais = [s for s in sinais if s['radar'] != 'PAR']
  if not sinais and not pares:
    return f"🔎 Análise{titulo} concluída ({agora_br}): nenhuma oportunidade agora.{rodape_dados}"

  bloco_pares = ''
  if pares:
    bloco_pares = f"📦 *PARES LATERAIS COM PAVIO{titulo.upper()} (última 1h)* — {agora_br}\n\n"
    for p in pares:
      if p['posicao'] >= 0.75:
        onde = 'perto do topo (olhar PUT)'
      elif p['posicao'] <= 0.25:
        onde = 'perto do fundo (olhar CALL)'
      else:
        onde = 'no meio da caixa (esperar borda)'
      bloco_pares += (
          f"• *{p['par']}* — lateralidade {p.get('nota', 0):.0f}/100 · pavio {p['pavio']:.0%} · "
          f"{p['toques']} toques no topo, {p['oposta']} no fundo\n"
          f"   Caixa `{p['caixa_txt']}` · preço `{p['preco_txt']}` {onde}\n"
      )
    bloco_pares += '\n'

  if not sinais:
    return (bloco_pares + '_Nenhuma retração na borda agora; acompanhe esses pares no gráfico._'
            + rodape_dados)

  sinais = sorted(sinais, key=lambda s: s['dist'])
  texto = bloco_pares + f"🎯 *SINAIS M5 — LATERAL{titulo.upper()}* — análise das {agora_br}\n\n"
  for s in sinais:
    direcao = '🔴 PUT' if s['lado'] == 'topo' else '🟢 CALL'
    borda = 'topo' if s['lado'] == 'topo' else 'fundo'
    detalhe = (f"{s['toques']} rejeições no {borda}, {s['oposta']} toques na borda oposta · "
               f"pavio médio {s['pavio']:.0%} · RSI {s['rsi']:.0f}")
    conf = f"\n├ Confluência: {', '.join(s['conf'])}" if s['conf'] else ''
    texto += (
        f"📊 *{s['par']}* — {direcao}\n"
        f"├ {NOMES_RADAR[s['radar']]}\n"
        f"├ {detalhe}{conf}\n"
        f"├ Caixa: `{s['caixa_txt']}`\n"
        f"└ Retração no {borda}: `{s['nivel_txt']}` · Preço agora: `{s['preco_txt']}`\n\n"
    )
  corretora = 'Safirion' if origem == 'OTC' else 'DayProfit'
  texto += f'_Confira o padrão no gráfico e o payout na {corretora}._'
  return texto + rodape_dados


def rodar_analises():
  """Roda o radar de lateral nos ativos agora e devolve o texto pronto para o Telegram.
  Não guarda estado: cada pedido mostra todos os sinais válidos no momento."""
  agora_utc = pd.Timestamp.now(tz='UTC')
  agora_br = agora_utc.tz_convert(FUSO_BR).strftime('%H:%M')
  print(f'[{agora_br}] Rodando análises a pedido...')
  sinais, sem_dados = [], []
  for ativo in ATIVOS:
    sinais.extend(analisar_par(ativo, agora_utc, sem_dados))
  print(f'{len(sinais)} sinais, {len(sem_dados)} ativos sem dados atuais.')
  return montar_mensagem(sinais, agora_br, sem_dados)


if __name__ == '__main__':
  # Execução manual (sem Telegram): mostra o resultado no terminal
  print(rodar_analises())
