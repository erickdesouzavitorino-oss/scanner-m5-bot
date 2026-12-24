"""Lateral OTC: o AUD/CAD da foto (22/12 07:05–08:00, dados da Safirion) tem que passar."""
import os
import sys

import numpy as np
import pandas as pd

AQUI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(AQUI))
import safirion_otc as otc  # noqa: E402
import scanner_m5 as sc  # noqa: E402


def foto():
  return pd.read_csv(os.path.join(AQUI, 'dados_foto_audcad.csv'), index_col=0, parse_dates=True)


def test_grafico_da_foto_passa():
  r = sc.analisar_lateral_otc(foto())
  assert len(r) == 1 and r[0]['radar'] == 'PAR' and r[0]['nota'] >= 80


def test_foto_inclinada_nao_passa():
  df = foto().copy()
  passo = (df['High'] - df['Low']).tail(12).mean() * 0.25
  drift = np.r_[np.zeros(len(df) - 12), np.arange(12) * passo]
  for col in ('Open', 'High', 'Low', 'Close'):
    df[col] = df[col] + drift
  assert sc.analisar_lateral_otc(df) == []


def test_escada_nao_passa():
  df = foto().copy()
  ult = df.tail(12)
  mv = (ult['High'] - ult['Low']).mean()
  sobe = np.r_[np.zeros(len(df) - 12), np.linspace(0, 3 * mv, 12)]
  for col in ('Open', 'High', 'Low', 'Close'):
    df[col] = df[col] + sobe
  assert sc.analisar_lateral_otc(df) == []


def test_velas_sem_pavio_nao_passam():
  df = foto().copy()
  df.loc[df.index[-12:], 'High'] = df[['Open', 'Close']].max(axis=1).iloc[-12:]
  df.loc[df.index[-12:], 'Low'] = df[['Open', 'Close']].min(axis=1).iloc[-12:]
  assert sc.analisar_lateral_otc(df) == []


def test_otc_usa_analise_da_foto(monkeypatch):
  vistos = []
  monkeypatch.setattr(sc, 'sinais_do_grafico',
                      lambda *a, **k: vistos.append(k.get('analise_caixa')) or [])

  class Falsa:
    def pedir(self, nome, corpo, versao='1.0'):
      if nome == 'get-initialization-data':
        return {'turbo': {'actives': {'86': {'id': 86, 'name': 'front.AUDCAD-OTC', 'enabled': True}}}}
      return {'candles': []}

    def fechar(self):
      pass

  monkeypatch.setattr(otc, 'login', lambda: 'x')
  monkeypatch.setattr(otc, 'Conexao', lambda ssid: Falsa())
  otc.rodar_analises_otc()
  assert vistos == [sc.analisar_lateral_otc]


def test_mercado_aberto_usa_analise_da_foto(monkeypatch):
  """O "Rodar análises" do mercado aberto usa o mesmo filtro calibrado na foto que o OTC."""
  vistos = []
  monkeypatch.setattr(sc, 'analisar_lateral_aberto', lambda df: vistos.append(len(df)) or [])
  monkeypatch.setattr(sc, 'analisar_niveis', lambda df: [])
  monkeypatch.setattr(sc, 'baixar_velas', lambda t: foto())
  agora = foto().index[-1] + pd.Timedelta(minutes=5)
  sc.analisar_par('AUDCAD=X', agora)
  assert vistos, 'mercado aberto não chamou a análise da foto'
  assert not hasattr(sc, 'analisar_par_lateral')


def test_foto_aprovada_no_mercado_aberto(monkeypatch):
  monkeypatch.setattr(sc, 'analisar_niveis', lambda df: [])
  monkeypatch.setattr(sc, 'baixar_velas', lambda t: foto())
  agora = foto().index[-1] + pd.Timedelta(minutes=5)
  r = sc.analisar_par('AUDCAD=X', agora)
  assert [s['radar'] for s in r] == ['PAR'] and r[0]['nota'] >= 80


def eth_otc():
  return pd.read_csv(os.path.join(AQUI, 'dados_eth_otc.csv'), index_col=0, parse_dates=True)


def test_limites_do_aberto_mantidos():
  assert sc.LIMITES_ABERTO == {'inclinacao': 0.15, 'metades': 0.12, 'desloc': 0.30, 'toques': 3,
                               'pavio': 0.65, 'corpo': 0.20, 'fechamentos': 0.45, 'atividade': 0.80}


def test_limites_otc_afrouxados_so_nos_quatro():
  diferentes = {k for k in sc.LIMITES_OTC if sc.LIMITES_OTC[k] != sc.LIMITES_ABERTO[k]}
  assert diferentes == {'pavio', 'corpo', 'fechamentos', 'desloc'}
  assert (sc.LIMITES_OTC['pavio'], sc.LIMITES_OTC['corpo'], sc.LIMITES_OTC['fechamentos'],
          sc.LIMITES_OTC['desloc']) == (0.60, 0.25, 0.50, 0.35)


def test_eth_otc_de_24_12_passa_no_otc():
  """ETH/USD OTC 24/12 18h15–19h10 (print do usuário): tem que aparecer no OTC."""
  r = sc.analisar_lateral_otc(eth_otc())
  assert len(r) == 1 and r[0]['radar'] == 'PAR'


def test_eth_otc_nao_passa_no_aberto():
  assert sc.analisar_lateral_aberto(eth_otc()) == []


def test_foto_passa_nos_dois():
  assert sc.analisar_lateral_otc(foto()) and sc.analisar_lateral_aberto(foto())
