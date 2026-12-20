"""Regras do radar de lateral (única análise do robô)."""
import os
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import scanner_m5 as sc  # noqa: E402

BASE, TOPO = 1.1000, 1.1020


def montar(closes, highs=None, lows=None, opens=None):
  c = np.array(closes, float)
  o = np.array(opens if opens is not None else np.r_[c[0], c[:-1]], float)
  h = np.array(highs if highs is not None else np.maximum(o, c) + 0.0003, float)
  l = np.array(lows if lows is not None else np.minimum(o, c) - 0.0003, float)
  idx = pd.date_range('2026-12-14 10:00', periods=len(c), freq='5min', tz='UTC')
  return pd.DataFrame({'Open': o, 'High': h, 'Low': l, 'Close': c}, index=idx)


def caixa_com_pavios(final=1.10165, toques_topo=6, toques_fundo=3):
  """60 velas: 36 de aquecimento + caixa de 2h com pavios no topo e no fundo, fechando perto do topo."""
  n = 60
  c = np.full(n, 1.1010); o = c.copy(); h = c + 0.0004; l = c - 0.0004
  caixa = range(n - 24, n)
  for k, i in enumerate(caixa):
    o[i] = 1.1008 + 0.0004 * (k % 2); c[i] = 1.1012 - 0.0004 * (k % 2)
    h[i] = max(o[i], c[i]) + 0.0003; l[i] = min(o[i], c[i]) - 0.0003
  for i in list(caixa)[1:2 * toques_topo:2]:        # pavios no topo, fechando no meio
    h[i] = TOPO
  for i in list(caixa)[2:2 * toques_fundo + 1:2]:    # pavios no fundo
    l[i] = BASE
  for i, v in zip(range(n - 4, n), [1.1010, 1.1013, 1.1015, final]):  # subida final (RSI alto)
    o[i] = v - 0.0003; c[i] = v; h[i] = max(h[i], v + 0.0003); l[i] = min(l[i], o[i] - 0.0003)
  h[-1] = max(h[-1], c[-1] + 0.0002)
  return montar(c, h, l, o)


def test_lateral_com_pavios_gera_put_no_topo():
  sinais = sc.analisar_niveis(caixa_com_pavios())
  assert [s['lado'] for s in sinais] == ['topo']
  s = sinais[0]
  assert s['nivel'] == TOPO and s['toques'] >= sc.LAT_TOQUES_MIN
  assert s['oposta'] >= sc.LAT_TOQUES_OPOSTA and s['rsi'] >= sc.LAT_RSI_MIN


def test_sem_sinal_com_poucas_rejeicoes():
  assert sc.analisar_niveis(caixa_com_pavios(toques_topo=3)) == []


def test_exige_toques_na_borda_oposta(monkeypatch):
  oposta = sc.analisar_niveis(caixa_com_pavios())[0]['oposta']
  monkeypatch.setattr(sc, 'LAT_TOQUES_OPOSTA', oposta + 1)
  assert sc.analisar_niveis(caixa_com_pavios()) == []


def test_sem_sinal_com_preco_no_meio_da_caixa(monkeypatch):
  monkeypatch.setattr(sc, 'LAT_RSI_MIN', 0)  # isola a regra da distância
  assert sc.analisar_niveis(caixa_com_pavios(final=1.1009)) == []


def test_sem_sinal_com_pouco_pavio():
  df = caixa_com_pavios()
  df['Open'] = df['Low'] + 0.00001
  df['Close'] = df['High'] - 0.00001
  assert sc.analisar_niveis(df) == []


def test_so_restou_a_lateral():
  assert set(sc.NOMES_RADAR) == {'LAT'}
  for nome in ('FR_IDADE_MIN', 'DT_JANELA', '_fractais', '_em_v'):
    assert not hasattr(sc, nome)


def test_mensagem_da_lateral():
  s = sc.analisar_niveis(caixa_com_pavios())[0]
  s.update(par='EUR/CHF', nivel_txt='1.10200', preco_txt='1.10165', caixa_txt='1.10000 – 1.10200')
  texto = sc.montar_mensagem([s], '09:00')
  assert 'LATERAL' in texto and 'PUT' in texto and 'Retração no topo' in texto
  assert 'Falso rompimento' not in texto and 'duplo' not in texto
