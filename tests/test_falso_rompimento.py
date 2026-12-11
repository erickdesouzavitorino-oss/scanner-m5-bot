"""Garante que o falso rompimento só sai perto de um topo/fundo de 3h+ ainda não rompido."""
import os
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import scanner_m5 as sc  # noqa: E402

BASE = 1.1000
PICO = 0.0040   # altura do topo em V acima da base
N = 120
I_TOPO = N - 50  # topo com ~4h, dentro da janela de 3h a 6h


def velas(fechamento_final, ultimas=8):
  """Mercado parado na base, um topo em V há ~4h e, nas últimas velas, o preço indo até `fechamento_final`."""
  c = np.full(N, BASE)
  for k in range(1, 7):  # rampa de subida e descida do V
    c[I_TOPO - k] = BASE + PICO * (1 - k / 7)
    c[I_TOPO + k] = BASE + PICO * (1 - k / 7)
  c[I_TOPO] = BASE + PICO
  c[-ultimas:] = np.linspace(BASE, fechamento_final, ultimas)
  idx = pd.date_range('2026-12-11 02:00', periods=N, freq='5min', tz='UTC')
  return pd.DataFrame({'Open': c, 'High': c + 0.0005, 'Low': c - 0.0005, 'Close': c}, index=idx)


def fr_topo(df):
  return [s for s in sc.analisar_niveis(df) if s['radar'] == 'FR' and s['lado'] == 'topo']


def nivel_topo():
  return BASE + PICO + 0.0005


def test_sinal_quando_preco_esta_perto_do_topo_intacto():
  # vela média ~0.001; fecha a ~1 vela média abaixo do topo
  sinais = fr_topo(velas(nivel_topo() - 0.0010))
  assert len(sinais) == 1
  assert abs(sinais[0]['nivel'] - nivel_topo()) < 1e-9
  assert sinais[0]['dist'] <= sc.FR_DIST_MAX


def test_sem_sinal_quando_preco_esta_longe_do_topo():
  assert fr_topo(velas(BASE + 0.0005)) == []


def test_sem_sinal_quando_topo_ja_foi_rompido():
  df = velas(nivel_topo() - 0.0010)
  df.iloc[-3, df.columns.get_loc('High')] = nivel_topo() + 0.0003  # pavio passou do topo
  assert fr_topo(df) == []


def test_mensagem_mostra_distancia_e_nivel_nao_rompido():
  df = velas(nivel_topo() - 0.0010)
  s = fr_topo(df)[0]
  s.update(par='EUR/GBP', nivel_txt='1.10450', preco_txt='1.10300')
  texto = sc.montar_mensagem([s], '09:00')
  assert 'ainda não rompido' in texto
  assert 'vela média do nível' in texto
