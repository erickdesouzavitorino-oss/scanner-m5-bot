"""Velas OTC da Safirion para o comando "Rodar análises OTC".

A Safirion usa a mesma plataforma da IQ Option (fintechfuel): login em
auth.trade.safirion.com e velas pelo WebSocket ws.trade.safirion.com.
O login vem dos segredos SAFIRION_EMAIL e SAFIRION_SENHA do GitHub (nunca do código).
A análise é a mesma lateral dos pares normais (scanner_m5).
"""
import json
import os
import time

import pandas as pd
import requests

import scanner_m5 as sc

HOST = os.environ.get('SAFIRION_HOST', 'trade.safirion.com')
URL_LOGIN = f'https://auth.{HOST}/api/v2/login'
URL_WS = f'wss://ws.{HOST}/echo/websocket'
CABECALHOS = {'Origin': f'https://{HOST}', 'User-Agent': 'Mozilla/5.0'}
VELAS_POR_ATIVO = 250
TIMEOUT_S = 15


class ErroSafirion(Exception):
  """Falha com mensagem pronta para o usuário."""


def login(email=None, senha=None):
  email = (email or os.environ.get('SAFIRION_EMAIL') or '').strip()
  senha = senha or os.environ.get('SAFIRION_SENHA') or ''
  if not email or not senha:
    raise ErroSafirion('Login da Safirion não configurado (segredos SAFIRION_EMAIL e SAFIRION_SENHA no GitHub).')
  r = requests.post(URL_LOGIN, json={'identifier': email, 'password': senha},
                    headers=CABECALHOS, timeout=TIMEOUT_S)
  try:
    dados = r.json()
  except ValueError:
    dados = {}
  ssid = dados.get('ssid') or r.cookies.get('ssid')
  if r.status_code == 200 and ssid:
    return ssid
  codigo = dados.get('code', r.status_code)
  print(f'Safirion login: HTTP {r.status_code} código {codigo}')
  if codigo == 'invalid_credentials':
    raise ErroSafirion('A Safirion recusou o login (e-mail ou senha errados nos segredos do GitHub).')
  if codigo in ('verify', '2fa', 'confirm_login') or 'token' in dados:
    raise ErroSafirion('A Safirion pediu confirmação em duas etapas; desligue o 2FA da conta para o robô entrar.')
  raise ErroSafirion(f'A Safirion não aceitou o login agora (código {codigo}).')


class Conexao:
  def __init__(self, ssid):
    import websocket  # websocket-client
    hdr = [f'{k}: {v}' for k, v in CABECALHOS.items()] + [f'Cookie: ssid={ssid}']
    self.ws = websocket.create_connection(URL_WS, header=hdr, timeout=TIMEOUT_S)
    self.n = 0
    self.ws.send(json.dumps({'name': 'ssid', 'msg': ssid, 'request_id': ''}))
    self.esperar(lambda m: m.get('name') == 'profile', 'autorização no WebSocket')

  def esperar(self, condicao, oque):
    fim = time.time() + TIMEOUT_S
    while time.time() < fim:
      m = json.loads(self.ws.recv())
      if m.get('name') == 'profile' and m.get('msg') is False:
        raise ErroSafirion('A Safirion não aceitou a sessão no servidor de cotações.')
      if condicao(m):
        return m
    raise ErroSafirion(f'A Safirion não respondeu a tempo ({oque}).')

  def pedir(self, nome, corpo, versao='1.0'):
    self.n += 1
    rid = f'r{self.n}'
    self.ws.send(json.dumps({'name': 'sendMessage', 'request_id': rid,
                             'msg': {'name': nome, 'version': versao, 'body': corpo}}))
    m = self.esperar(lambda m: m.get('request_id') == rid and m.get('name') != 'result', nome)
    return m.get('msg')

  def fechar(self):
    try:
      self.ws.close()
    except Exception:
      pass


def nome_ativo(info):
  nome = str(info.get('name') or info.get('ticker') or '')
  return nome.replace('front.', '')


def ativos_otc(init):
  """{id: 'EURUSD-OTC'} dos ativos OTC abertos (binária ou turbo), sem repetir."""
  ativos = {}
  for tipo in ('turbo', 'binary'):
    for aid, info in ((init or {}).get(tipo, {}).get('actives') or {}).items():
      nome = nome_ativo(info)
      if 'OTC' not in nome.upper():
        continue
      if info.get('enabled') is False or info.get('is_suspended'):
        continue
      ativos.setdefault(int(info.get('id', aid)), nome)
  return ativos


def velas_df(candles):
  df = pd.DataFrame(candles)
  if df.empty:
    return df
  df = df.rename(columns={'open': 'Open', 'close': 'Close', 'max': 'High', 'min': 'Low'})
  df.index = pd.to_datetime(df['from'], unit='s', utc=True)
  return df[['Open', 'High', 'Low', 'Close']].astype(float).sort_index()


def formatar_otc(nome):
  base = nome.upper().replace('-OTC', '').replace('_OTC', '').replace('/', '')
  if len(base) == 6 and base.isalpha():
    base = f'{base[:3]}/{base[3:]}'
  return f'{base} (OTC)'


def rodar_analises_otc():
  agora_utc = pd.Timestamp.now(tz='UTC')
  agora_br = agora_utc.tz_convert(sc.FUSO_BR).strftime('%H:%M')
  print(f'[{agora_br}] Rodando análises OTC (Safirion)...')
  try:
    con = Conexao(login())
  except ErroSafirion as e:
    return f'⚠️ {e}'
  except Exception as e:
    print(f'Safirion: falha ao conectar: {e}')
    return '⚠️ Não consegui conectar na Safirion agora. Tente de novo em instantes.'
  sinais, sem_dados = [], []
  try:
    ativos = ativos_otc(con.pedir('get-initialization-data', {}, '3.0'))
    print(f'{len(ativos)} ativos OTC abertos: {", ".join(sorted(ativos.values()))}')
    if not ativos:
      return f'🔎 Análise OTC ({agora_br}): a Safirion não mostrou ativos OTC abertos agora.'
    for aid, nome in sorted(ativos.items(), key=lambda x: x[1]):
      try:
        msg = con.pedir('get-candles', {'active_id': aid, 'size': sc.TIMEFRAME_MIN * 60,
                                        'to': int(time.time()), 'count': VELAS_POR_ATIVO}, '2.0')
        df = velas_df((msg or {}).get('candles', []))
        sinais.extend(sc.sinais_do_grafico(df, formatar_otc(nome), f'OTC|{aid}', agora_utc,
                                           sem_dados,
                                           analise_caixa=sc.analisar_lateral_otc))
      except Exception as e:
        print(f'{nome}: erro {e}')
        sem_dados.append(formatar_otc(nome))
  except ErroSafirion as e:
    return f'⚠️ {e}'
  finally:
    con.fechar()
  print(f'{len(sinais)} sinais OTC, {len(sem_dados)} ativos sem dados.')
  return sc.montar_mensagem(sinais, agora_br, sem_dados, origem='OTC')


if __name__ == '__main__':
  print(rodar_analises_otc())
