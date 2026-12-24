"""Garante que o radar de lateral fica desligado só em EUR/USD, AUD/USD e NZD/USD."""
import os
import sys

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import scanner_m5 as sc  # noqa: E402

DESLIGADOS = ['EURUSD=X', 'AUDUSD=X', 'NZDUSD=X']
LIGADOS = [t for t in sc.ATIVOS if t not in DESLIGADOS]
AGORA = pd.Timestamp('2026-12-11 12:01', tz='UTC')


def velas_frescas(n=120):
  """Velas M5 fechadas até a vela das 11:55 UTC, para passar no filtro de dado atrasado."""
  idx = pd.date_range(end=AGORA - pd.Timedelta(minutes=6), periods=n, freq='5min')
  idx = idx.floor('5min')
  base = np.full(n, 1.1)
  return pd.DataFrame({'Open': base, 'High': base + 0.001, 'Low': base - 0.001,
                       'Close': base, 'Volume': 0}, index=idx)


def sinais_falsos(df):
  nivel = df['Close'].iloc[-1]
  return [
      {'radar': 'LAT', 'lado': 'topo', 'nivel': nivel + 0.0005, 'ref': None,
       'toques': 5, 'oposta': 2, 'pavio': 0.5, 'rsi': 60.0, 'dist': 0.1,
       'caixa': (nivel - 0.002, nivel + 0.0005), 'preco': nivel, 'mv': 0.002, 'conf': []},
  ]


@pytest.fixture
def scanner_simulado(monkeypatch):
  monkeypatch.setattr(sc, 'baixar_velas', lambda ticker: velas_frescas())
  monkeypatch.setattr(sc, 'analisar_niveis', sinais_falsos)
  monkeypatch.setattr(sc, 'analisar_lateral_aberto', pares_falsos)


def pares_falsos(df):
  nivel = df['Close'].iloc[-1]
  return [{'radar': 'PAR', 'lado': 'caixa', 'nivel': nivel + 0.0005, 'ref': None,
           'toques': 4, 'oposta': 4, 'pavio': 0.75, 'desloc': 0.1, 'posicao': 0.5,
           'dist': 0.25, 'caixa': (nivel - 0.0005, nivel + 0.0005), 'preco': nivel,
           'mv': 0.0004, 'conf': []}]


def test_lista_de_desligados_e_exatamente_os_tres_pares():
  assert sc.LAT_DESLIGADO == set(DESLIGADOS)


def test_desligados_estao_na_lista_de_ativos():
  for t in DESLIGADOS:
    assert t in sc.ATIVOS


@pytest.mark.parametrize('ticker', DESLIGADOS)
def test_lateral_desligada(scanner_simulado, ticker):
  radares = [s['radar'] for s in sc.analisar_par(ticker, AGORA)]
  assert radares == []


@pytest.mark.parametrize('ticker', LIGADOS)
def test_lateral_ligada_nos_demais(scanner_simulado, ticker):
  radares = [s['radar'] for s in sc.analisar_par(ticker, AGORA)]
  assert radares == ['LAT', 'PAR']
