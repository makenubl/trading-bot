import sys; sys.path.insert(0,'.')
from core.exchange import BinanceExchange
ex = BinanceExchange()
algo = ex.get_algo_orders()
print(f'Remaining: {len(algo)}')
for o in algo:
    sym = o['symbol']
    aid = o['algoId']
    print(f'  Cancelling {sym} algoId={aid}')
    ex.cancel_algo_order(sym, aid)
algo2 = ex.get_algo_orders()
print(f'After: {len(algo2)}')
