"""Lista de pares laterais com muito pavio na última 1h."""
import os
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import scanner_m5 as sc  # noqa: E402


def velas(n=200, ultima_hora=None):
  """Aquecimento com velas normais + 12 velas da última hora."""
  rng = np.random.default_rng(1)
  c = 1.1 + np.cumsum(rng.normal(0, 0.0002, n))
  o = np.r_[c[0], c[:-1]]
  h = np.maximum(o, c) + 0.0002
  l = np.minimum(o, c) - 0.0002
  if ultima_hora is not None:
    for k, (oo, hh, ll, cc) in enumerate(ultima_hora):
      i = n - 12 + k
      o[i], h[i], l[i], c[i] = oo, hh, ll, cc
  idx = pd.date_range('2026-12-14 10:00', periods=n, freq='5min', tz='UTC')
  return pd.DataFrame({'Open': o, 'High': h, 'Low': l, 'Close': c}, index=idx)


def lateral_com_pavios(desloc=0.0):
  """12 velas com corpo pequeno, pavios até 1.1010 e 1.1000, alternando as bordas."""
  vs = []
  for k in range(12):
    meio = 1.1005 + desloc * k / 11
    o, c = meio - 0.00005, meio + 0.00005
    if k % 2:
      vs.append((o, 1.1010 + desloc * k / 11, meio - 0.0002, c))
    else:
      vs.append((o, meio + 0.0002, 1.1000 + desloc * k / 11, c))
  return vs


def test_lateral_com_muito_pavio_entra_na_lista():
  pares = sc.analisar_par_lateral(velas(ultima_hora=lateral_com_pavios()))
  assert len(pares) == 1
  p = pares[0]
  assert p['radar'] == 'PAR' and p['pavio'] >= sc.PAR_PAVIO_MIN
  assert p['toques'] >= sc.PAR_TOQUES_MIN and p['oposta'] >= sc.PAR_TOQUES_MIN


def test_velas_de_corpo_cheio_nao_entram():
  vs = [(1.1001, 1.1010, 1.1000, 1.1009) if k % 2 == 0 else (1.1009, 1.1010, 1.1000, 1.1001)
        for k in range(12)]
  assert sc.analisar_par_lateral(velas(ultima_hora=vs)) == []


def test_tendencia_nao_entra():
  assert sc.analisar_par_lateral(velas(ultima_hora=lateral_com_pavios(desloc=0.003))) == []


def test_feed_travado_nao_entra():
  vs = [(1.1005, 1.1005, 1.1005, 1.1005)] * 12
  assert sc.analisar_par_lateral(velas(ultima_hora=vs)) == []


def test_mensagem_lista_pares_sem_sinal_de_entrada():
  p = sc.analisar_par_lateral(velas(ultima_hora=lateral_com_pavios()))[0]
  p.update(par='AUD/CAD', caixa_txt='1.10000 – 1.10100', preco_txt='1.10055')
  texto = sc.montar_mensagem([p], '09:00')
  assert 'PARES LATERAIS COM PAVIO' in texto and 'AUD/CAD' in texto
  assert 'Nenhuma retração na borda agora' in texto
