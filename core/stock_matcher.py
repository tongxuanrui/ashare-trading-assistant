"""
股票关联识别模块

根据新闻内容智能识别关联的股票
"""
import re
from typing import List, Set

# 关键词到股票的映射（越具体的词优先级越高）
KEYWORD_STOCK_MAP = {
    # AI算力（华为鲲鹏/昇腾生态）
    "华为鲲鹏": ["拓维信息"],
    "华为昇腾": ["拓维信息"],
    "华为算力": ["拓维信息"],
    "华为云": ["拓维信息"],
    "华为汽车": ["赛力斯", "长安汽车", "北汽蓝谷"],
    "华为智选": ["赛力斯", "长安汽车"],
    "算力": ["拓维信息", "中科曙光", "中国软件", "汉得信息"],
    "AI": ["拓维信息", "中科曙光", "中国软件", "汉得信息"],
    "人工智能": ["拓维信息", "中科曙光", "中国软件"],
    "大模型": ["拓维信息", "汉得信息"],
    
    # 自动驾驶/汽车
    "自动驾驶": ["赛力斯", "长安汽车", "北汽蓝谷"],
    "智能驾驶": ["赛力斯", "长安汽车", "北汽蓝谷"],
    "L3": ["赛力斯", "长安汽车", "北汽蓝谷"],
    "L2": ["赛力斯", "长安汽车", "北汽蓝谷"],
    "汽车": ["赛力斯", "长安汽车", "北汽蓝谷"],
    "新能源车": ["赛力斯", "长安汽车", "北汽蓝谷"],
    "造车": ["赛力斯", "长安汽车", "北汽蓝谷"],
    
    # 稀土/有色
    "稀土": ["包钢股份", "北方稀土", "有研新材"],
    "钢铁": ["包钢股份", "宝钢股份"],
    "有色": ["有研新材", "紫金矿业", "西藏矿业"],
    "矿产": ["包钢股份", "紫金矿业", "西藏矿业"],
    "矿业": ["包钢股份", "紫金矿业", "西藏矿业"],
    
    # 固态电池
    "固态电池": ["有研新材", "赣锋锂业", "宁德时代"],
    "电池": ["有研新材", "宁德时代", "比亚迪"],
    "锂电": ["有研新材", "宁德时代", "赣锋锂业"],
    
    # 机器人
    "机器人": ["中大力德", "埃斯顿", "汇川技术"],
    "人形机器人": ["中大力德", "埃斯顿"],
    "减速器": ["中大力德"],
    
    # 软件/信创
    "软件": ["中国软件", "汉得信息", "拓维信息"],
    "信创": ["中国软件", "中科曙光"],
    "操作系统": ["中国软件"],
    "数据库": ["汉得信息"],
    
    # 芯片/半导体
    "芯片": ["有研新材", "中科曙光"],
    "半导体": ["有研新材", "中科曙光"],
    "光刻": ["有研新材"],
    
    # 金融
    "证券": ["东方财富", "中信证券"],
    "银行": ["招商银行", "平安银行"],
    "保险": ["中国平安", "中国人寿"],
}

# 监控池股票列表（用于过滤）
WATCHLIST_STOCKS = [
    "包钢股份", "拓维信息", "有研新材", "西藏矿业",
    "汉得信息", "中国软件", "中科曙光", "中孚实业",
    "中大力德", "紫金矿业"
]


def extract_keywords(text: str) -> Set[str]:
    """从文本中提取关键词"""
    keywords = set()
    text = text.lower()
    
    for keyword in KEYWORD_STOCK_MAP.keys():
        if keyword in text:
            keywords.add(keyword)
    
    return keywords


def find_related_stocks(title: str, content: str, min_impact: int = 50, strict_mode: bool = True) -> List[str]:
    """
    根据新闻内容智能识别关联股票 - 保守模式
    
    严格模式(strict_mode=True)：
    - 只显示内容中明确提到的监控池股票
    - 关键词匹配的股票不显示（避免误判）
    
    宽松模式(strict_mode=False)：
    - 内容中提到的 + 关键词匹配的都显示
    
    Args:
        title: 新闻标题
        content: 新闻内容
        min_impact: 最小影响力才显示关联股票
        strict_mode: 是否使用严格模式（默认True）
    
    Returns:
        关联股票列表（只返回监控池中的股票）
    """
    full_text = f"{title} {content}"
    result = []
    seen = set()
    
    # 第1步：优先匹配内容中明确提到的监控池股票（100%准确）
    for stock in WATCHLIST_STOCKS:
        if stock in full_text and stock not in seen:
            result.append(stock)
            seen.add(stock)
    
    # 严格模式下，不添加关键词匹配的股票
    if not strict_mode:
        # 第2步：关键词匹配（补充，可能有误差）
        keywords = extract_keywords(full_text)
        for keyword in keywords:
            for stock in KEYWORD_STOCK_MAP.get(keyword, []):
                if stock in WATCHLIST_STOCKS and stock not in seen:
                    result.append(stock)
                    seen.add(stock)
    
    return result[:5]  # 最多返回5只


def get_stock_by_code(code: str) -> str:
    """根据代码获取股票名称"""
    code_map = {
        "600010": "包钢股份",
        "002261": "拓维信息",
        "600206": "有研新材",
        "000762": "西藏矿业",
        "300170": "汉得信息",
        "600536": "中国软件",
        "603019": "中科曙光",
        "600595": "中孚实业",
        "002896": "中大力德",
        "601899": "紫金矿业",
    }
    return code_map.get(code, "")


# 测试
if __name__ == "__main__":
    # 测试1: 华为自动驾驶
    title1 = "【华为靳玉志：L3是必经阶段 2026年或为全球自动驾驶元年】"
    content1 = "华为智能汽车解决方案BU CEO靳玉志表示，L3是走向完全自动驾驶的必经阶段。"
    stocks1 = find_related_stocks(title1, content1)
    print(f"华为自动驾驶新闻关联: {stocks1}")
    
    # 测试2: 稀土
    title2 = "【稀土价格大涨 供需紧张持续】"
    content2 = "近期稀土价格持续上涨，氧化镨钕报价突破50万元/吨。"
    stocks2 = find_related_stocks(title2, content2)
    print(f"稀土新闻关联: {stocks2}")
    
    # 测试3: 算力
    title3 = "【AI算力需求爆发 服务器厂商订单饱满】"
    content3 = "随着大模型训练需求增长，AI算力芯片供不应求。"
    stocks3 = find_related_stocks(title3, content3)
    print(f"算力新闻关联: {stocks3}")
