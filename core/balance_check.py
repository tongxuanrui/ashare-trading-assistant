"""每日余额检查+推群"""
import requests,os
from core.notification_gateway import enqueue_webhook

WEBHOOK = None

def check_and_push() -> dict:
    """查余额并推群"""
    # DeepSeek
    ds_key = os.getenv('DEEPSEEK_API_KEY','')
    ds = requests.get('https://api.deepseek.com/user/balance',
        headers={'Authorization':'Bearer '+ds_key},timeout=10).json()
    ds_bal = float(ds.get('balance_infos',[{}])[0].get('total_balance',0))

    # Kimi
    kimi_key = os.getenv('KIMI_API_KEY','')
    kimi = requests.get('https://api.moonshot.cn/v1/users/me/balance',
        headers={'Authorization':'Bearer '+kimi_key},timeout=10).json()
    kimi_bal = float(kimi.get('data',{}).get('available_balance',0))

    # 推送
    ds_color = 'red' if ds_bal < 50 else ('yellow' if ds_bal < 200 else 'green')
    card = {
        'msg_type': 'interactive',
        'card': {
            'header': {'title': {'tag': 'plain_text', 'content': 'API余额 5/14'}, 'template': ds_color},
            'elements': [
                {'tag': 'div', 'text': {'tag': 'lark_md', 'content': 
                    'DeepSeek: ¥%.2f %s\nKimi: ¥%.2f %s\n\n%s' % (
                    ds_bal, '即将耗尽' if ds_bal<50 else '正常',
                    kimi_bal, '正常' if kimi_bal>100 else '偏低',
                    'DeepSeek今日可能用完,建议充值' if ds_bal<50 else ''
                )}},
                {'tag': 'note', 'elements': [{'tag': 'plain_text', 'content': '每日08:00 | DS+Kimi直查'}]}
            ]
        }
    }
    enqueue_webhook(WEBHOOK, json=card, source=__name__)
    return {'ds': ds_bal, 'kimi': kimi_bal}

if __name__ == '__main__':
    r = check_and_push()
    print('DS:%.2f Kimi:%.2f' % (r['ds'], r['kimi']))
