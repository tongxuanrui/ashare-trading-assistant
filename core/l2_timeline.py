"""个股分时段L2分析工具 v3 (PostgreSQL/TimescaleDB)"""
from datetime import date as _date
from core.l2_pg import fetchone

def stock_l2_timeline(code, date=None, fine=False):
    code = str(code).split(".",1)[0]
    date = date or _date.today().isoformat()
    
    # trade_time is integer: 93000000 = 9:30:00.000
    if fine:
        # 5分钟粒度
        segments=[]
        for h,start_min,end_min in [(9,30,0),(10,0,0),(10,30,0),(11,0,30),(13,0,0),(13,30,0),(14,0,0),(14,30,0)]:
            if end_min: continue  # not used in fine mode
            base=h*10000000+start_min*100000
            for m in range(start_min, start_min+30, 5):
                t_start=base+m*100000-(start_min*100000)
                t_end=t_start+500000
                hh=h+m//60; mm=(m%60)+5
                if mm>=60: hh+=1; mm-=60
                label=f'{h:02d}:{m%60:02d}-{hh:02d}:{mm:02d}'
                segments.append((t_start,t_end,label))
        segments=[]
        for start_h,start_m,end_h,end_m in ((9,30,11,30),(13,0,15,0)):
            cursor=start_h*60+start_m; end_cursor=end_h*60+end_m
            while cursor<end_cursor:
                next_cursor=cursor+5
                h,m=divmod(cursor,60); eh,em=divmod(next_cursor,60)
                segments.append((h*10000000+m*100000,eh*10000000+em*100000,
                                 f'{h:02d}:{m:02d}-{eh:02d}:{em:02d}'))
                cursor=next_cursor
    else:
        segments=[
            ( 93000000, 100000000, '09:30-10:00'),
        (100000000, 103000000, '10:00-10:30'),
        (103000000, 110000000, '10:30-11:00'),
        (110000000, 113000000, '11:00-11:30'),
        (130000000, 133000000, '13:00-13:30'),
        (133000000, 140000000, '13:30-14:00'),
        (140000000, 143000000, '14:00-14:30'),
        (143000000, 150000000, '14:30-15:00'),
    ]
    
    print(f"{'时段':<14s}{'笔数':>6s}{'B%':>6s}{'净流向':>10s}{'大单B':>10s}{'大单S':>10s}{'方向'}")
    print("-"*65)
    
    prev_bp=50
    for start,end,label in segments:
        r=fetchone(f"""SELECT COUNT(*),
            SUM(CASE WHEN bs_flag='B' THEN 1 ELSE 0 END),
            SUM(CASE WHEN bs_flag='S' THEN 1 ELSE 0 END),
            SUM(CASE WHEN bs_flag='B' THEN trade_amount ELSE 0 END)-SUM(CASE WHEN bs_flag='S' THEN trade_amount ELSE 0 END),
            SUM(CASE WHEN bs_flag='B' AND trade_amount>=300000 THEN trade_amount ELSE 0 END),
            SUM(CASE WHEN bs_flag='S' AND trade_amount>=300000 THEN trade_amount ELSE 0 END)
            FROM l2_trans WHERE code=%s AND trade_date=%s
            AND bs_flag IN ('B','S')
            AND trade_time::bigint>=%s AND trade_time::bigint<%s """,
            (code,date,start,end))
        if r[0]:
            bp=r[1]*100.0/(r[1]+r[2]) if(r[1]+r[2]) else 50
            net=(r[3] or 0)
            bb=(r[4] or 0); ss=(r[5] or 0)
            if bp>=55: d='买'
            elif bp<=45: d='卖'
            else: d='平'
            turn='' if bp>=prev_bp else ' <<拐'
            print(f"{label:<14s}{r[0]:>6d}{bp:>5.1f}%{net/10000:>+9,.0f}万{bb/10000:>9,.0f}万{ss/10000:>9,.0f}万  {d}{turn}")
            prev_bp=bp
        else:
            print(f"{label:<14s}     -")
    
    r=fetchone(f"""SELECT COUNT(*),
        SUM(CASE WHEN bs_flag='B' THEN 1 ELSE 0 END),SUM(CASE WHEN bs_flag='S' THEN 1 ELSE 0 END),
        SUM(CASE WHEN bs_flag='B' THEN trade_amount ELSE 0 END)-SUM(CASE WHEN bs_flag='S' THEN trade_amount ELSE 0 END)
        FROM l2_trans WHERE code=%s AND trade_date=%s
        AND bs_flag IN ('B','S')""",(code,date))
    if not r or not r[0]:
        print("无当日L2成交数据")
        return None
    all_bp=r[1]*100.0/(r[1]+r[2]) if(r[1]+r[2]) else 50
    all_net=(r[3] or 0)
    print(f"{'全天':<14s}{r[0]:>6d}{all_bp:>5.1f}%{all_net/10000:>+9,.0f}万")

if __name__=='__main__':
    import sys
    code=sys.argv[1] if len(sys.argv)>1 else '603019'
    fine='--fine' in sys.argv or '-f' in sys.argv
    stock_l2_timeline(code, fine=fine)
