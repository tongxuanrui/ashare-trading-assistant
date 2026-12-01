# -*- coding: utf-8 -*-
"""
v5.2 输出增强层 — 给GREEN候选自动挂活跃标签+出场线
不修改v5.2核心代码, 只做输出后处理
"""
import sys,io,os,json
sys.path.insert(0,os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.stdout=io.TextIOWrapper(sys.stdout.buffer,encoding='utf-8')

def annotate_candidates(candidates: list) -> list:
    """
    输入: [{code, name, score, price, ...}, ...]
    输出: 每只加 runner/is_core, hard_stop, trail_arm
    """
    from core.v52_exit import is_runner_stock, compute_exit_lines
    
    annotated=[]
    for c in candidates:
        code=c.get('code','')
        price=c.get('price',0)
        runner=is_runner_stock(code)
        if not runner:
            lines=compute_exit_lines(price)
            c['is_core']=True
            c['hard_stop']=lines['hard_stop']
            c['trail_arm']=lines['trail_arm']
            c['tag']='核心'
        else:
            c['is_core']=False
            c['hard_stop']=None
            c['trail_arm']=None
            c['tag']='⚠️活跃'
        annotated.append(c)
    return annotated

def format_v52_output(annotated: list) -> str:
    """格式化输出"""
    lines=[]
    lines.append(f"\n{'='*50}")
    lines.append(f"  v5.2 GREEN 候选 (附出场线)")
    lines.append(f"{'='*50}")
    
    for c in annotated:
        code=c.get('code','')
        name=c.get('name','')
        score=c.get('score',0)
        price=c.get('price',0)
        tag=c.get('tag','')
        hard=c.get('hard_stop')
        trail=c.get('trail_arm')
        
        if tag=='⚠️活跃':
            lines.append(f"  {code} {name} 评分{score} ⚠️波动大 机会大风险也大")
        else:
            lines.append(f"  {code} {name} 评分{score} 现价{price} 硬止{hard} 移启{trail}")
    
    core=[c for c in annotated if c.get('is_core')]
    runner=[c for c in annotated if not c.get('is_core')]
    lines.append(f"\n  核心{len(core)}只 活跃{len(runner)}只(已标注跳过)")
    lines.append(f"{'='*50}\n")
    return '\n'.join(lines)

if __name__=='__main__':
    # 测试
    test=[{'code':'603728','name':'鸣志电器','score':83,'price':62.5},
          {'code':'002463','name':'沪电股份','score':85,'price':147.0},
          {'code':'300476','name':'胜宏科技','score':81,'price':345.0}]
    ann=annotate_candidates(test)
    print(format_v52_output(ann))
