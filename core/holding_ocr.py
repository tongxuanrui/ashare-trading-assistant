# -*- coding: utf-8 -*-
"""
持仓截图OCR识别模块
使用easyocr进行本地OCR识别，无需外部API
"""

import re
import logging
from typing import List, Dict, Optional
from dataclasses import dataclass

logger = logging.getLogger(__name__)


@dataclass
class HoldingInfo:
    """持仓信息数据结构"""
    code: str           # 股票代码
    name: str           # 股票名称
    quantity: int       # 持仓数量
    cost_price: float   # 成本价
    current_price: float = 0.0  # 当前价
    market_value: float = 0.0   # 市值
    profit: float = 0.0         # 盈亏
    profit_pct: float = 0.0     # 盈亏比例


class HoldingOCRParser:
    """持仓截图OCR文本解析器"""
    
    @staticmethod
    def parse_ocr_text(text: str) -> List[HoldingInfo]:
        """
        从OCR识别的文本中解析持仓信息
        
        Args:
            text: OCR识别的原始文本
            
        Returns:
            List[HoldingInfo]: 解析出的持仓列表
        """
        holdings = []
        lines = text.strip().split('\n')
        
        for line in lines:
            holding = HoldingOCRParser._parse_line(line)
            if holding:
                holdings.append(holding)
        
        return holdings
    
    @staticmethod
    def _parse_line(line: str) -> Optional[HoldingInfo]:
        """解析单行文本，提取持仓信息"""
        line = line.strip()
        if not line:
            return None
        
        # 尝试匹配股票代码（6位数字）
        code_match = re.search(r'(\d{6})', line)
        if not code_match:
            return None
        
        code = code_match.group(1)
        
        # 提取股票名称（代码后面的中文）
        name_match = re.search(r'\d{6}\s*([\u4e00-\u9fa5]{2,6})', line)
        name = name_match.group(1) if name_match else '未知'
        
        # 提取数字（持仓数量、价格等）
        numbers = re.findall(r'\d+\.?\d*', line)
        if len(numbers) < 3:
            return None
        
        # 尝试识别各个字段
        quantity = 0
        cost_price = 0.0
        current_price = 0.0
        
        # 第一个6位数字是股票代码，跳过
        # 尝试找到持仓数量（通常是整数，较大）
        for num_str in numbers[1:]:
            try:
                num = float(num_str)
                if num > 1000 and quantity == 0:
                    # 可能是持仓数量
                    quantity = int(num)
                elif 1 < num < 10000 and cost_price == 0:
                    # 可能是价格
                    cost_price = num
                elif 1 < num < 10000 and current_price == 0:
                    current_price = num
            except:
                continue
        
        if quantity > 0 and cost_price > 0:
            return HoldingInfo(
                code=code,
                name=name,
                quantity=quantity,
                cost_price=cost_price,
                current_price=current_price
            )
        
        return None
    
    @staticmethod
    def format_for_display(holdings: List[HoldingInfo]) -> str:
        """格式化持仓信息用于显示"""
        if not holdings:
            return "未识别到持仓信息"
        
        lines = ["=== 识别到的持仓 ===", ""]
        for h in holdings:
            lines.append(f"{h.name} ({h.code})")
            lines.append(f"  持仓: {h.quantity}股")
            lines.append(f"  成本: {h.cost_price:.3f}元")
            if h.current_price > 0:
                lines.append(f"  现价: {h.current_price:.3f}元")
            lines.append("")
        
        return "\n".join(lines)


# 简单的OCR功能（使用easyocr，如果可用）
def recognize_image(image_path: str) -> str:
    """
    识别图片中的文字
    
    Args:
        image_path: 图片路径
        
    Returns:
        str: 识别的文本
    """
    try:
        import easyocr
        reader = easyocr.Reader(['ch_sim', 'en'])
        result = reader.readtext(image_path)
        text = '\n'.join([item[1] for item in result])
        return text
    except ImportError:
        logger.error("easyocr未安装，请运行: pip install easyocr")
        return ""
    except Exception as e:
        logger.error(f"OCR识别失败: {e}")
        return ""


if __name__ == '__main__':
    # 测试
    test_text = """
    600010 包钢股份 10000 2.789 2.88
    002261 拓维信息 2000 34.67 37.12
    600206 有研新材 5000 15.23 22.33
    """
    
    parser = HoldingOCRParser()
    holdings = parser.parse_ocr_text(test_text)
    print(parser.format_for_display(holdings))
