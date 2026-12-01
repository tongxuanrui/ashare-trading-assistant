# 获取CH最新交易日 (不走缓存)
def get_ch_latest_date():
    from youzi.micro.ch import query as chq
    r=chq("SELECT max(TradeDate) FROM trans")
    d=str(r[0][0]) if r and r[0] and r[0][0] else None
    if not d:
        r=chq("SELECT max(TradeDate) FROM ngts_tick")
        d=str(r[0][0]) if r and r[0] and r[0][0] else '1970-01-01'
    return d
