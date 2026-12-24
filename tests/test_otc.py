"""Comando "Rodar análises OTC" e leitura das velas da Safirion (sem acessar a internet)."""
import os
import sys

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import bot_telegram as bot  # noqa: E402
import safirion_otc as otc  # noqa: E402
import scanner_m5 as sc  # noqa: E402


@pytest.mark.parametrize('texto', ['Rodar análises OTC', '/rodar_analises_otc', 'rodar analises otc',
                                   '/rodar_analises_otc@MeuBot'])
def test_reconhece_comando_otc(texto):
  assert bot.classificar(texto) == 'otc'


def test_rodar_analises_normal_continua_normal():
  assert bot.classificar('Rodar análises') == 'analise'


def test_teclado_tem_os_dois_botoes():
  botoes = [b['text'] for linha in bot.TECLADO['keyboard'] for b in linha]
  assert botoes == ['Rodar análises', 'Rodar análises OTC']


def test_comando_otc_usa_safirion(monkeypatch):
  enviados = []
  monkeypatch.setattr(sc, 'CHAT_ID', '1')
  monkeypatch.setattr(sc, 'enviar_telegram', lambda t, k=None: enviados.append(t) or True)
  monkeypatch.setattr(sc, 'rodar_analises', lambda: 'NORMAL')
  monkeypatch.setattr(otc, 'rodar_analises_otc', lambda: 'OTC')
  assert bot.tratar({'text': 'Rodar análises OTC', 'chat': {'id': 1}, 'date': 100}, agora=100) == ['OTC']
  assert 'Safirion' in enviados[0]


def test_ativos_otc_so_pega_otc_abertos():
  init = {'turbo': {'actives': {
      '76': {'id': 76, 'name': 'front.EURUSD-OTC', 'enabled': True, 'is_suspended': False},
      '1': {'id': 1, 'name': 'front.EURUSD', 'enabled': True, 'is_suspended': False},
      '77': {'id': 77, 'name': 'front.GBPUSD-OTC', 'enabled': False},
  }}, 'binary': {'actives': {
      '76': {'id': 76, 'name': 'front.EURUSD-OTC', 'enabled': True},
      '80': {'id': 80, 'name': 'front.USDJPY-OTC', 'enabled': True, 'is_suspended': True},
  }}}
  assert otc.ativos_otc(init) == {76: 'EURUSD-OTC'}


def test_nome_otc():
  assert otc.formatar_otc('EURUSD-OTC') == 'EUR/USD (OTC)'


def test_velas_safirion_viram_grafico():
  agora = 1_800_000_000 - 1_800_000_000 % 300
  velas = [{'from': agora - 300 * (k + 1), 'to': agora - 300 * k, 'open': 1.1, 'close': 1.1001,
            'max': 1.1003, 'min': 1.0998} for k in range(100)]
  df = otc.velas_df(velas)
  assert list(df.columns) == ['Open', 'High', 'Low', 'Close']
  assert df.index.is_monotonic_increasing and str(df.index.tz) == 'UTC'
  sinais = sc.sinais_do_grafico(df, 'EUR/USD (OTC)', 'OTC|76', pd.Timestamp(agora, unit='s', tz='UTC'))
  assert isinstance(sinais, list)


def test_sem_login_avisa(monkeypatch):
  monkeypatch.delenv('SAFIRION_EMAIL', raising=False)
  monkeypatch.delenv('SAFIRION_SENHA', raising=False)
  assert 'SAFIRION_EMAIL' in otc.rodar_analises_otc()


def test_mensagem_otc_cita_safirion():
  texto = sc.montar_mensagem([], '10:00', origem='OTC')
  assert 'OTC' in texto
