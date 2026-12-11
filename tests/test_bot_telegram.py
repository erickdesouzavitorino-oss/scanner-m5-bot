"""Testes do comando "Rodar análises" (sem acessar Telegram nem Yahoo)."""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import bot_telegram as bot  # noqa: E402
import scanner_m5 as sc  # noqa: E402

AGORA = 1_800_000_000


@pytest.mark.parametrize('texto', [
    'Rodar análises', 'rodar analises', '/rodar_analises', '/rodar_analises@MeuBot',
    '  RODAR   ANÁLISES ', 'Rodar análise',
])
def test_reconhece_comando(texto):
  assert bot.classificar(texto) == 'analise'


@pytest.mark.parametrize('texto', ['oi', '', None, 'rodar análises amanhã'])
def test_ignora_outros_textos(texto):
  assert bot.classificar(texto) is None


@pytest.fixture
def telegram(monkeypatch):
  enviados = []
  monkeypatch.setattr(sc, 'CHAT_ID', '123')
  monkeypatch.setattr(sc, 'enviar_telegram', lambda txt, teclado=None: enviados.append(txt) or True)
  monkeypatch.setattr(sc, 'rodar_analises', lambda: 'RESULTADO')
  return enviados


def msg(texto, chat=123, idade=0):
  return {'text': texto, 'chat': {'id': chat}, 'date': AGORA - idade}


def test_comando_roda_analises(telegram):
  bot.tratar(msg('Rodar análises'), agora=AGORA)
  assert telegram == ['⏳ Rodando análises...', 'RESULTADO']


def test_ignora_outro_chat(telegram):
  assert bot.tratar(msg('Rodar análises', chat=999), agora=AGORA) == []
  assert telegram == []


def test_comando_antigo_nao_roda(telegram):
  bot.tratar(msg('Rodar análises', idade=3600), agora=AGORA)
  assert 'RESULTADO' not in telegram
  assert len(telegram) == 1


def test_mensagem_sem_sinais():
  texto = sc.montar_mensagem([], '09:00', ['EURUSD=X'])
  assert 'nenhuma oportunidade' in texto
  assert 'EUR/USD' in texto


def test_scanner_nao_envia_alerta_automatico():
  assert not hasattr(sc, 'executar_varredura')
