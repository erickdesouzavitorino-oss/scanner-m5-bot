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
  """12 velas lado a lado: corpo pequeno no meio e pavios longos até 1.1010 e 1.1000."""
  vs = []
  for k in range(12):
    meio = 1.1005 + desloc * k / 11
    o, c = (meio - 0.00005, meio + 0.00005) if k % 2 else (meio + 0.00005, meio - 0.00005)
    topo = 1.1010 + desloc * k / 11 - (0.00015 if k % 3 == 1 else 0)
    fundo = 1.1000 + desloc * k / 11 + (0.00015 if k % 3 == 2 else 0)
    vs.append((o, topo, fundo, c))
  return vs


def escada_subindo():
  """Velas em escada (como o AUD/NZD de 22/12): cada vela um pouco acima da anterior."""
  vs = []
  for k in range(12):
    meio = 1.1000 + 0.00009 * k
    o, c = meio - 0.00002, meio + 0.00002
    vs.append((o, meio + 0.0003, meio - 0.0003, c))
  return vs


def test_lateral_com_muito_pavio_entra_na_lista():
  pares = sc.analisar_lateral_aberto(velas(ultima_hora=lateral_com_pavios()))
  assert len(pares) == 1
  p = pares[0]
  assert p['radar'] == 'PAR' and p['pavio'] >= sc.LIMITES_ABERTO["pavio"]
  assert p['toques'] >= sc.LIMITES_ABERTO["toques"] and p['oposta'] >= sc.LIMITES_ABERTO["toques"]


def test_velas_de_corpo_cheio_nao_entram():
  vs = [(1.1001, 1.1010, 1.1000, 1.1009) if k % 2 == 0 else (1.1009, 1.1010, 1.1000, 1.1001)
        for k in range(12)]
  assert sc.analisar_lateral_aberto(velas(ultima_hora=vs)) == []


def test_tendencia_nao_entra():
  assert sc.analisar_lateral_aberto(velas(ultima_hora=lateral_com_pavios(desloc=0.003))) == []


def test_feed_travado_nao_entra():
  vs = [(1.1005, 1.1005, 1.1005, 1.1005)] * 12
  assert sc.analisar_lateral_aberto(velas(ultima_hora=vs)) == []


def test_mensagem_lista_pares_sem_sinal_de_entrada():
  p = sc.analisar_lateral_aberto(velas(ultima_hora=lateral_com_pavios()))[0]
  p.update(par='AUD/CAD', caixa_txt='1.10000 – 1.10100', preco_txt='1.10055')
  texto = sc.montar_mensagem([p], '09:00')
  assert 'PARES LATERAIS COM PAVIO' in texto and 'AUD/CAD' in texto
  assert 'Nenhuma retração na borda agora' in texto


def test_escada_subindo_nao_entra():
  """Pavio grande, mas as velas sobem em escada: não é lateral."""
  assert sc.analisar_lateral_aberto(velas(ultima_hora=escada_subindo())) == []


def test_corpos_espalhados_pela_caixa_nao_entram():
  vs = lateral_com_pavios()
  for k in range(0, 12, 2):
    o, hh, ll, c = vs[k]
    vs[k] = (1.1001, hh, ll, 1.1009) if k % 4 == 0 else (1.1009, hh, ll, 1.1001)
  assert sc.analisar_lateral_aberto(velas(ultima_hora=vs)) == []


def test_mais_lateral_vem_primeiro():
  p = sc.analisar_lateral_aberto(velas(ultima_hora=lateral_com_pavios()))[0]
  a = dict(p, par='AUD/CAD', caixa_txt='x', preco_txt='y', nota=90)
  b = dict(p, par='GBP/CHF', caixa_txt='x', preco_txt='y', nota=60)
  texto = sc.montar_mensagem([b, a], '09:00')
  assert texto.index('AUD/CAD') < texto.index('GBP/CHF')
  assert 'lateralidade 90/100' in texto
