"""
飞书消息适配器 - 适配器模式实现
统一转换各种消息格式为飞书可用的格式
"""

from abc import ABC, abstractmethod
from typing import Dict, Any, List, Optional
from datetime import datetime
import logging

logger = logging.getLogger("scheduled_push.adapter")


# ═══════════════════════════════════════════════════════════
# 工具函数
# ═══════════════════════════════════════════════════════════

# 简单的股票代码到名称映射（常用股票）
_STOCK_NAME_MAP = {
    # 石油
    "601857": "中国石油",
    "600028": "中国石化",
    # 银行
    "601398": "工商银行",
    "601288": "农业银行",
    "601939": "建设银行",
    "601988": "中国银行",
    # AI算力
    "002261": "拓维信息",
    "603019": "中科曙光",
    # 低空经济
    "002085": "万丰奥威",
    # 机器人
    "002896": "中大力德",
    # 固态电池
    "600206": "有研新材",
    # 稀土/钢铁
    "600010": "包钢股份",
    "600111": "北方稀土",
    # 锂矿
    "000762": "西藏矿业",
    "002460": "赣锋锂业",
    "002466": "天齐锂业",
    # 有色
    "601899": "紫金矿业",
    "600362": "江西铜业",
    # AI应用
    "300170": "汉得信息",
    # 软件
    "600536": "中国软件",
    # 电解铝
    "600595": "中孚实业",
}


def _get_stock_name(code: str) -> str:
    """获取股票名称，优先从本地映射，失败返回None"""
    if not code:
        return ""
    # 清理代码
    code = code.strip()
    # 先从本地映射查找
    if code in _STOCK_NAME_MAP:
        return _STOCK_NAME_MAP[code]
    # 尝试从数据库获取（如果可用）
    try:
        import sys
        sys.path.insert(0, '.')
        from core.database import get_stock_name
        name = get_stock_name(code)
        if name:
            return name
    except Exception:
        pass
    return ""


# ═══════════════════════════════════════════════════════════
# 目标接口 - 飞书消息格式
# ═══════════════════════════════════════════════════════════

class FeishuMessage(ABC):
    """飞书消息抽象基类"""
    
    @abstractmethod
    def to_payload(self) -> Dict[str, Any]:
        """转换为飞书 API 可用的 payload"""
        pass
    
    @abstractmethod
    def is_valid(self) -> bool:
        """检查消息是否有效"""
        pass


class FeishuTextMessage(FeishuMessage):
    """飞书文本消息"""
    
    def __init__(self, content: str):
        self.content = content
    
    def to_payload(self) -> Dict[str, Any]:
        return {
            "msg_type": "text",
            "content": {"text": self.content}
        }
    
    def is_valid(self) -> bool:
        return bool(self.content and len(self.content.strip()) > 0)


class FeishuCardMessage(FeishuMessage):
    """飞书卡片消息"""
    
    def __init__(self, title: str, elements: List[Dict], header_color: str = "blue"):
        self.title = title
        self.elements = elements
        self.header_color = header_color
    
    def to_payload(self) -> Dict[str, Any]:
        return {
            "msg_type": "interactive",
            "card": {
                "header": {
                    "title": {"tag": "plain_text", "content": self.title},
                    "template": self.header_color
                },
                "elements": self.elements
            }
        }
    
    def is_valid(self) -> bool:
        return bool(self.title and self.elements)


# ═══════════════════════════════════════════════════════════
# 源接口 - 各种输入格式
# ═══════════════════════════════════════════════════════════

class NewsItem:
    """新闻条目"""
    def __init__(self, title: str, summary: str = "", time: str = "", 
                 impact_score: int = 0, related_stocks: List[str] = None, source: str = ""):
        self.title = title
        self.summary = summary
        self.time = time
        self.impact_score = impact_score
        self.related_stocks = related_stocks or []
        self.source = source


class AlertItem:
    """预警条目"""
    def __init__(self, stock_name: str, stock_code: str, current_price: float,
                 change_pct: float, alert_type: str, message: str, reason: str = "", suggestion: str = ""):
        self.stock_name = stock_name
        self.stock_code = stock_code
        self.current_price = current_price
        self.change_pct = change_pct
        self.alert_type = alert_type
        self.message = message
        self.reason = reason
        self.suggestion = suggestion


class ReportItem:
    """报告条目"""
    def __init__(self, title: str, content: str, report_type: str = "summary"):
        self.title = title
        self.content = content
        self.report_type = report_type


# ═══════════════════════════════════════════════════════════
# 适配器 - 各种格式转飞书格式
# ═══════════════════════════════════════════════════════════

class NewsAdapter:
    """新闻列表适配器 - 转为飞书卡片"""
    
    @staticmethod
    def adapt(news_list: List[NewsItem], title: str = "📰 新闻快讯") -> FeishuMessage:
        """将新闻列表转为飞书卡片消息"""
        if not news_list:
            return FeishuTextMessage("暂无新闻")
        
        elements = []
        all_stocks = set()
        total_impact = 0
        
        for i, news in enumerate(news_list, 1):
            total_impact += news.impact_score
            if news.related_stocks:
                all_stocks.update(news.related_stocks)
            
            # 重要性标识
            is_major = any(kw in news.title for kw in ["央行", "证监会", "美联储", "降准", "降息"])
            level_emoji = "🔴" if is_major else "🟠" if news.impact_score >= 60 else "🔵"
            
            # 构建新闻行
            stock_str = ""
            if news.related_stocks:
                # 尝试获取股票名称，如果失败则只显示代码
                stock_display_list = []
                for code in news.related_stocks:
                    name = _get_stock_name(code)
                    if name:
                        stock_display_list.append(f"{name}({code})")
                    else:
                        stock_display_list.append(code)
                stock_str = f" | 关联: `{'` `'.join(stock_display_list)}`"
            
            news_line = f"**{i}.** {level_emoji} 【{news.title}】\n⏰ {news.time} | 影响力: {news.impact_score}/100{stock_str}"
            elements.append({"tag": "div", "text": {"tag": "lark_md", "content": news_line}})
            
            # 摘要（如果有）
            if news.summary:
                summary_text = news.summary[:80] + "..." if len(news.summary) > 80 else news.summary
                elements.append({"tag": "div", "text": {"tag": "lark_md", "content": f"> 💡 {summary_text}"}})
            
            # 分隔
            if i < len(news_list):
                elements.append({"tag": "div", "text": {"tag": "plain_text", "content": " "}})
        
        # 底部汇总
        elements.append({"tag": "hr"})
        avg_impact = int(total_impact / len(news_list))
        level_text = "🔴 重大" if avg_impact >= 80 else "🟠 重要" if avg_impact >= 60 else "🔵 一般"
        footer = f"📅 {datetime.now().strftime('%Y-%m-%d')} | {level_text} | 平均影响力: {avg_impact}/100"
        if all_stocks:
            # 底部汇总也显示名称+代码
            stock_summary_list = []
            for code in sorted(all_stocks):
                name = _get_stock_name(code)
                if name:
                    stock_summary_list.append(f"{name}({code})")
                else:
                    stock_summary_list.append(code)
            footer += f"\n`{'` `'.join(stock_summary_list)}`"
        elements.append({"tag": "div", "text": {"tag": "lark_md", "content": footer}})
        
        # 确定卡片颜色
        header_color = "red" if avg_impact >= 80 else "orange" if avg_impact >= 70 else "yellow" if avg_impact >= 60 else "blue"
        
        return FeishuCardMessage(title=f"{title} ({len(news_list)}条)", elements=elements, header_color=header_color)


class AlertAdapter:
    """预警适配器 - 转为飞书卡片"""
    
    @staticmethod
    def adapt(alert: AlertItem) -> FeishuMessage:
        """将预警转为飞书卡片消息"""
        # 涨跌标识
        change_emoji = "📈" if alert.change_pct > 0 else "📉"
        change_str = f"{alert.change_pct:+.2f}%"
        
        # 预警类型标识
        alert_emojis = {
            "大涨": "🔥", "异动": "⚡", "回调": "📉",
            "大跌": "❄️", "涨停": "🚀", "跌停": "💥",
            "止损": "🚨", "止盈": "💰", "加仓": "📥", "减仓": "📤"
        }
        alert_emoji = alert_emojis.get(alert.alert_type, "🔔")
        
        # 构建内容
        content = f"**{alert.stock_name} ({alert.stock_code})**\n"
        content += f"现价: {alert.current_price:.2f} | 涨跌: {change_str} {change_emoji}\n\n"
        content += f"{alert_emoji} {alert.message}"
        
        if alert.reason:
            content += f"\n\n💬 **原因**: {alert.reason}"
        if alert.suggestion:
            content += f"\n💡 **建议**: {alert.suggestion}"
        
        elements = [
            {"tag": "div", "text": {"tag": "lark_md", "content": content}},
            {"tag": "hr"},
            {"tag": "note", "elements": [{"tag": "plain_text", "content": f"推送时间: {datetime.now().strftime('%m-%d %H:%M:%S')}"}]}
        ]
        
        # 卡片颜色根据涨跌
        header_color = "red" if alert.change_pct >= 5 else "green" if alert.change_pct <= -5 else "orange"
        
        return FeishuCardMessage(title=f"{alert_emoji} {alert.stock_name} {alert.alert_type}", elements=elements, header_color=header_color)


class ReportAdapter:
    """报告适配器 - 转为飞书卡片或文本"""
    
    @staticmethod
    def adapt(report: ReportItem) -> FeishuMessage:
        """将报告转为飞书消息"""
        # 简单报告用文本，复杂报告用卡片
        if len(report.content) < 200 and "\n" not in report.content:
            # 简单内容，直接文本
            return FeishuTextMessage(f"**{report.title}**\n\n{report.content}")
        
        # 复杂内容，用卡片
        elements = [
            {"tag": "div", "text": {"tag": "lark_md", "content": report.content}},
            {"tag": "hr"},
            {"tag": "note", "elements": [{"tag": "plain_text", "content": f"📅 {datetime.now().strftime('%Y-%m-%d %H:%M')}"}]}
        ]
        
        # 根据报告类型确定颜色
        color_map = {
            "premarket": "blue", "summary": "blue", "alert": "red",
            "closing": "green", "analysis": "orange"
        }
        header_color = color_map.get(report.report_type, "blue")
        
        return FeishuCardMessage(title=report.title, elements=elements, header_color=header_color)


class TextAdapter:
    """纯文本适配器 - 兜底方案"""
    
    @staticmethod
    def adapt(content: str, title: str = "") -> FeishuMessage:
        """将任意文本转为飞书文本消息"""
        if title:
            content = f"**{title}**\n\n{content}"
        return FeishuTextMessage(content)


# ═══════════════════════════════════════════════════════════
# 适配器工厂 - 统一入口
# ═══════════════════════════════════════════════════════════

class FeishuAdapterFactory:
    """飞书适配器工厂 - 统一入口"""
    
    @staticmethod
    def adapt(data: Any, message_type: str = "auto", **kwargs) -> FeishuMessage:
        """
        统一适配入口
        
        Args:
            data: 输入数据（新闻列表、预警对象、报告对象、纯文本等）
            message_type: 消息类型 (news/alert/report/text/auto)
            **kwargs: 额外参数（如 title 等）
        
        Returns:
            FeishuMessage: 适配后的飞书消息对象
        """
        try:
            # 自动检测类型
            if message_type == "auto":
                message_type = FeishuAdapterFactory._detect_type(data)
            
            # 根据类型选择适配器
            if message_type == "news":
                if isinstance(data, list):
                    return NewsAdapter.adapt(data, title=kwargs.get("title", "📰 新闻快讯"))
                elif isinstance(data, NewsItem):
                    return NewsAdapter.adapt([data], title=kwargs.get("title", "📰 新闻快讯"))
            
            elif message_type == "alert":
                if isinstance(data, AlertItem):
                    return AlertAdapter.adapt(data)
            
            elif message_type == "report":
                if isinstance(data, ReportItem):
                    return ReportAdapter.adapt(data)
            
            elif message_type == "text":
                if isinstance(data, str):
                    return TextAdapter.adapt(data, title=kwargs.get("title", ""))
            
            # 未知类型，尝试文本兜底
            logger.warning(f"未知消息类型: {message_type}，使用文本兜底")
            return TextAdapter.adapt(str(data), title=kwargs.get("title", "消息"))
            
        except Exception as e:
            logger.error(f"适配失败: {e}")
            # 适配失败，返回文本兜底
            return TextAdapter.adapt(str(data) if data else "消息处理失败", title="⚠️ 消息适配失败")
    
    @staticmethod
    def _detect_type(data: Any) -> str:
        """自动检测数据类型"""
        if isinstance(data, list) and len(data) > 0:
            if isinstance(data[0], NewsItem):
                return "news"
        elif isinstance(data, NewsItem):
            return "news"
        elif isinstance(data, AlertItem):
            return "alert"
        elif isinstance(data, ReportItem):
            return "report"
        elif isinstance(data, str):
            return "text"
        return "text"


# ═══════════════════════════════════════════════════════════
# 便捷函数 - 直接使用
# ═══════════════════════════════════════════════════════════

def adapt_message(data: Any, message_type: str = "auto", **kwargs) -> Dict[str, Any]:
    """
    便捷函数 - 直接返回飞书 API 可用的 payload
    
    使用示例:
        # 新闻列表
        news_list = [NewsItem(title="...", ...), ...]
        payload = adapt_message(news_list, "news", title="📰 财联社快讯")
        
        # 预警
        alert = AlertItem(stock_name="包钢股份", ...)
        payload = adapt_message(alert, "alert")
        
        # 报告
        report = ReportItem(title="盘前简报", content="...")
        payload = adapt_message(report, "report")
        
        # 纯文本兜底
        payload = adapt_message("简单消息", "text")
    """
    message = FeishuAdapterFactory.adapt(data, message_type, **kwargs)
    return message.to_payload()


# 兼容性别名 - 保持原有接口
format_news_card = lambda news_list, **kw: adapt_message(news_list, "news", **kw)
format_alert_card = lambda alert, **kw: adapt_message(alert, "alert", **kw)
format_report_card = lambda report, **kw: adapt_message(report, "report", **kw)
