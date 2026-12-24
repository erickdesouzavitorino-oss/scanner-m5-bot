"""Baixa histórico M5 da Safirion (todos os ativos OTC + AUD/CAD da foto) para calibrar a análise."""
import json, time, gzip, sys
sys.path.insert(0, '.')
import safirion_otc as o

con = o.Conexao(o.login())
init = con.pedir('get-initialization-data', {}, '3.0')
todos = {}
for tipo in ('turbo', 'binary', 'digital'):
  for aid, info in ((init or {}).get(tipo, {}).get('actives') or {}).items():
    todos.setdefault(int(info.get('id', aid)), o.nome_ativo(info))
otc = o.ativos_otc(init)
extra = {a: n for a, n in todos.items() if n.upper().startswith('AUDCAD')}
print('OTC', len(otc), 'AUDCAD', extra)
saida = {}
agora = int(time.time())
for aid, nome in list(otc.items()) + list(extra.items()):
  velas, to = [], agora
  for _ in range(4):
    try:
      m = con.pedir('get-candles', {'active_id': aid, 'size': 300, 'to': to, 'count': 1000}, '2.0')
    except Exception as e:
      print(nome, 'erro', e); break
    cs = (m or {}).get('candles', [])
    if not cs: break
    velas = cs + velas
    to = cs[0]['from'] - 1
  saida[nome] = [[v['from'], v['open'], v['max'], v['min'], v['close']] for v in velas]
  print(nome, len(velas))
# janela da foto: 22/12 07:00–08:05 BRT = 10:00–11:05 UTC
foto = {}
for aid, nome in extra.items():
  try:
    m = con.pedir('get-candles', {'active_id': aid, 'size': 300, 'to': 1797940800, 'count': 60}, '2.0')
    foto[nome] = [[v['from'], v['open'], v['max'], v['min'], v['close']] for v in (m or {}).get('candles', [])]
    print('foto', nome, len(foto[nome]))
  except Exception as e:
    print('foto', nome, 'erro', e)
con.fechar()
with gzip.open('otc_hist.json.gz', 'wt') as f:
  json.dump({'hist': saida, 'foto': foto}, f)
