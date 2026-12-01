#!/usr/bin/env python3
"""
持仓人自动判断模块
根据飞书sender_id自动判断是谁在对话，返回对应的持仓
"""

# 持仓人映射表
OWNER_MAP = {
    # 童心（你）
    '': 'tongxin',
    # 可以添加更多用户...
}

def get_owner_by_sender(sender_id):
    """
    根据sender_id获取持仓人标识
    
    Returns:
        str: 'tongxin' 或 'default'
    """
    return OWNER_MAP.get(sender_id, 'default')


def get_owner_name(owner):
    """
    获取持仓人显示名称
    """
    names = {
        'tongxin': '童心',
        'default': '阿姨'
    }
    return names.get(owner, owner)


if __name__ == '__main__':
    # 测试
    test_id = ''
    owner = get_owner_by_sender(test_id)
    print(f"Sender: {test_id}")
    print(f"Owner: {owner}")
    print(f"Name: {get_owner_name(owner)}")
