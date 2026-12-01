# A 股智能交易助手的早期架构

## 1. 系统架构图

```
┌─────────────────────────────────────────────────────────────┐
│                        用户交互层                            │
│  ┌─────────┐  ┌─────────┐  ┌─────────┐  ┌─────────┐        │
│  │ 飞书群聊 │  │ 心跳触发 │  │ 主动推送 │  │ 指令响应 │        │
│  └────┬────┘  └────┬────┘  └────┬────┘  └────┬────┘        │
└───────┼────────────┼────────────┼────────────┼─────────────┘
        │            │            │            │
        └────────────┴──────┬─────┴────────────┘
                            │
┌───────────────────────────▼─────────────────────────────────┐
│                      业务逻辑层                              │
│  ┌─────────────┐  ┌─────────────┐  ┌─────────────┐         │
│  │  分析引擎    │  │  决策引擎    │  │  推送引擎    │         │
│  │  - 技术分析  │  │  - 买卖决策  │  │  - 预警推送  │         │
│  │  - 资金分析  │  │  - 仓位管理  │  │  - 简报生成  │         │
│  │  - 新闻分析  │  │  - 风险控制  │  │  - 复盘报告  │         │
│  └──────┬──────┘  └──────┬──────┘  └──────┬──────┘         │
└─────────┼────────────────┼────────────────┼─────────────────┘
          │                │                │
          └────────────────┼────────────────┘
                           │
┌──────────────────────────▼─────────────────────────────────┐
│                      数据处理层                              │
│  ┌─────────────┐  ┌─────────────┐  ┌─────────────┐         │
│  │  数据获取    │  │  数据计算    │  │  数据存储    │         │
│  │  - Tushare  │  │  - 指标计算  │  │  - SQLite   │         │
│  │  - 实时接口  │  │  - 评分计算  │  │  - 缓存管理  │         │
│  │  - 历史数据  │  │  - 信号生成  │  │  - 状态持久  │         │
│  └─────────────┘  └─────────────┘  └─────────────┘         │
└─────────────────────────────────────────────────────────────┘
```

## 2. 模块详解

### 2.1 数据获取层

#### 2.1.1 Tushare接口封装
```python
# core/data_provider.py
class TushareProvider:
    """Tushare数据提供者"""
    
    # 实时行情（盘中使用）
    def get_rt_k(ts_code: str) -> DataFrame
        """获取实时日线"""
        
    def get_moneyflow(ts_code: str) -> DataFrame  
        """获取资金流向"""
        
    # 历史数据（盘后使用）
    def get_daily(ts_code: str, start: str, end: str) -> DataFrame
        """获取历史日线"""
        
    def get_daily_basic(trade_date: str) -> DataFrame
        """获取每日指标（PE/PB/市值）"""
        
    # 板块数据
    def get_ths_daily() -> DataFrame
        """获取同花顺板块行情"""
        
    # 市场情绪
    def get_limit_list(trade_date: str) -> DataFrame
        """获取涨跌停数据"""
        
    def get_moneyflow_hsgt() -> DataFrame
        """获取北向资金"""
```

#### 2.1.2 数据缓存策略
```python
# core/cache_manager.py
class CacheManager:
    """数据缓存管理"""
    
    CACHE_DURATION = {
        'rt_k': 60,        # 实时行情缓存60秒
        'moneyflow': 120,  # 资金流向缓存120秒
        'daily': 86400,    # 日线数据缓存1天
        'index': 300,      # 指数数据缓存5分钟
    }
    
    def get(self, key: str) -> Optional[DataFrame]
    def set(self, key: str, data: DataFrame, ttl: int)
    def invalidate(self, key: str)
```

### 2.2 数据处理层

#### 2.2.1 技术指标计算
```python
# core/technical_indicators.py
class TechnicalIndicators:
    """技术指标计算器"""
    
    @staticmethod
    def calculate_ma(data: DataFrame, periods: List[int]) -> DataFrame:
        """计算移动平均线 MA5/10/20/60 """
        
    @staticmethod  
    def calculate_macd(data: DataFrame) -> Dict:
        """计算MACD指标
        Returns: {dif, dea, hist, signal}
        """
        
    @staticmethod
    def calculate_rsi(data: DataFrame, periods: List[int]) -> DataFrame:
        """计算RSI指标 RSI6/12/24 """
        
    @staticmethod
    def calculate_kdj(data: DataFrame) -> Dict:
        """计算KDJ指标
        Returns: {k, d, j, signal}
        """
        
    @staticmethod
    def calculate_bollinger(data: DataFrame) -> Dict:
        """计算布林带
        Returns: {upper, middle, lower, width}
        """
```

#### 2.2.2 五维评分系统
```python
# core/scoring_system.py
class FiveDimensionScoring:
    """五维综合评分系统"""
    
    MAX_SCORE = 16  # 满分16分
    
    def calculate(self, stock_data: Dict) -> Dict:
        """
        评分构成:
        - 技术面: 6分 (均线/形态/量能)
        - 资金面: 4分 (主力流向/换手)
        - 板块面: 2分 (板块强度)
        - 大盘面: ±2分 (市场环境)
        - 情绪面: ±2分 (市场情绪)
        """
        return {
            'total': float,      # 总分
            'technical': float,  # 技术面得分
            'capital': float,    # 资金面得分
            'sector': float,     # 板块面得分
            'market': float,     # 大盘面得分
            'sentiment': float,  # 情绪面得分
            'signal': str,       # 信号: strong_buy/buy/hold/sell/strong_sell
        }
    
    def interpret_score(self, score: float) -> str:
        """评分解读"""
        if score >= 8: return '强烈推荐'
        if score >= 5: return '可以关注'
        if score >= 3: return '观望'
        if score >= 0: return '回避'
        return '强烈回避'
```

### 2.3 分析引擎层

#### 2.3.1 趋势分析器
```python
# core/trend_analyzer.py
class TrendAnalyzer:
    """趋势分析引擎"""
    
    def analyze(self, ts_code: str) -> Dict:
        """完整趋势分析"""
        return {
            'trend': str,           # up/down/sideways
            'strength': float,      # 0-1 趋势强度
            'ma_alignment': bool,   # 均线是否多头排列
            'support': float,       # 支撑位
            'resistance': float,    # 压力位
            'signals': List[str],   # 技术信号列表
        }
    
    def detect_breakout(self, data: DataFrame) -> Optional[Dict]:
        """检测突破信号"""
        
    def detect_reversal(self, data: DataFrame) -> Optional[Dict]:
        """检测反转信号"""
```

#### 2.3.2 资金流向分析
```python
# core/capital_analyzer.py
class CapitalAnalyzer:
    """资金流向分析器"""
    
    def analyze_moneyflow(self, ts_code: str, days: int = 5) -> Dict:
        """分析资金流向"""
        return {
            'net_inflow': float,        # 净流入金额
            'main_force_ratio': float,  # 主力占比
            'retail_ratio': float,      # 散户占比
            'trend': str,               # increasing/decreasing/stable
            'signal': str,              # strong_in/moderate_in/neutral/out
        }
    
    def detect_accumulation(self, ts_code: str) -> bool:
        """检测主力吸筹"""
        
    def detect_distribution(self, ts_code: str) -> bool:
        """检测主力出货"""
```

#### 2.3.3 新闻分析器
```python
# core/news_analyzer.py
class NewsAnalyzer:
    """新闻分析引擎"""
    
    def analyze_impact(self, news: Dict) -> Dict:
        """分析新闻影响力"""
        return {
            'impact_score': int,      # 0-100 影响力分数
            'sentiment': str,         # positive/negative/neutral
            'sectors': List[str],     # 关联板块
            'stocks': List[str],      # 关联股票
            'urgency': str,           # immediate/high/medium/low
        }
    
    def calculate_impact_score(self, news: Dict) -> int:
        """
        五维评分:
        - 主题权重 (政策/业绩/重组等)
        - 措辞强度 (肯定/预期/传闻)
        - 情绪极性 (利好/利空)
        - 关联度 (与监控池的关联)
        - 时效衰减 (越新分数越高)
        """
```

### 2.4 决策引擎层

#### 2.4.1 买卖决策器
```python
# core/decision_engine.py
class DecisionEngine:
    """买卖决策引擎"""
    
    def make_decision(self, context: Dict) -> Dict:
        """生成交易决策"""
        return {
            'action': str,          # buy/sell/hold/add/reduce
            'confidence': float,    # 0-1 置信度
            'price_range': Tuple,   # (买入价, 卖出价)
            'position_size': str,   # 仓位建议: light/medium/heavy
            'stop_loss': float,     # 止损位
            'take_profit': float,   # 止盈位
            'reasoning': str,       # 决策理由
        }
    
    def validate_constraints(self, decision: Dict) -> bool:
        """验证交易约束"""
        # 检查:
        # - 开盘15分钟内不建仓
        # - 涨幅>2%不追高
        # - 单股仓位≤2成
        # - 周五下午谨慎
        pass
```

#### 2.4.2 仓位管理器
```python
# core/position_manager.py
class PositionManager:
    """仓位管理器"""
    
    MAX_POSITION_PER_STOCK = 0.2  # 单股最大20%
    MAX_TOTAL_POSITION = 0.8      # 总仓位最大80%
    
    def calculate_position(self, signal_strength: float, 
                          risk_level: str) -> float:
        """计算建议仓位"""
        
    def check_risk_exposure(self, holdings: List[Dict]) -> Dict:
        """检查风险敞口"""
        return {
            'total_exposure': float,
            'sector_concentration': Dict,
            'risk_score': float,
        }
```

### 2.5 推送引擎层

#### 2.5.1 预警生成器
```python
# core/alert_generator.py
class AlertGenerator:
    """预警生成器"""
    
    ALERT_TYPES = [
        'price_change',      # 价格异动
        'volume_spike',      # 成交量异动
        'capital_flow',      # 资金流向异动
        'breakout',          # 突破信号
        'stop_loss',         # 止损提醒
        'take_profit',       # 止盈提醒
        'news_impact',       # 新闻影响
    ]
    
    def generate_alert(self, alert_type: str, data: Dict) -> str:
        """生成预警消息"""
        
    def should_alert(self, ts_code: str, alert_type: str) -> bool:
        """判断是否该推送（去重逻辑）"""
        # 同股同类预警每日只推一次
```

#### 2.5.2 简报生成器
```python
# core/report_generator.py
class ReportGenerator:
    """报告生成器"""
    
    def generate_premarket(self) -> str:
        """生成盘前简报"""
        
    def generate_noon_summary(self) -> str:
        """生成午间小结"""
        
    def generate_close_report(self) -> str:
        """生成收盘复盘"""
        
    def format_feishu_card(self, content: Dict) -> Dict:
        """格式化为飞书卡片"""
```

### 2.6 数据存储层

#### 2.6.1 数据库模型
```sql
-- 持仓表
CREATE TABLE holdings (
    id INTEGER PRIMARY KEY,
    ts TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    code TEXT NOT NULL,
    name TEXT NOT NULL,
    action TEXT,           -- buy/sell
    quantity INTEGER,
    price REAL,
    cost_price REAL,
    reason TEXT,
    total_after INTEGER
);

-- 监控池表
CREATE TABLE watchlist (
    id INTEGER PRIMARY KEY,
    code TEXT UNIQUE,
    name TEXT,
    sector TEXT,
    added_date TEXT,
    notes TEXT
);

-- 新闻记录表
CREATE TABLE news_records (
    id INTEGER PRIMARY KEY,
    source_id TEXT UNIQUE,
    title TEXT,
    content TEXT,
    publish_time TIMESTAMP,
    impact_score INTEGER,
    sentiment TEXT,
    related_sectors TEXT,
    related_stocks TEXT,
    is_pushed BOOLEAN DEFAULT 0,
    verified BOOLEAN DEFAULT 0
);

-- 错误日志表
CREATE TABLE error_log (
    id INTEGER PRIMARY KEY,
    ts TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    error_type TEXT,
    description TEXT,
    context TEXT,
    lesson TEXT
);
```

#### 2.6.2 状态持久化
```python
# core/state_persistence.py
class StatePersistence:
    """状态持久化"""
    
    def save_daily_state(self, state: Dict):
        """保存每日状态到 today-state.md """
        
    def load_daily_state(self) -> Dict:
        """加载每日状态"""
        
    def record_trade(self, trade: Dict):
        """记录交易到数据库"""
```

## 3. 核心工作流

### 3.1 心跳工作流
```
心跳触发
    ↓
检查是否交易日/交易时段
    ↓
获取监控池实时行情
    ↓
检查预警条件
    ↓
分析建仓机会
    ↓
检查高影响新闻
    ↓
推送需要的内容
    ↓
保存状态
```

### 3.2 分析工作流
```
用户查询股票
    ↓
获取实时行情 + 历史数据
    ↓
计算技术指标
    ↓
分析资金流向
    ↓
五维评分
    ↓
生成决策建议
    ↓
格式化为飞书消息
    ↓
返回给用户
```

### 3.3 新闻工作流
```
定时采集新闻
    ↓
分析影响力评分
    ↓
关联监控池股票
    ↓
过滤高影响新闻(≥60分)
    ↓
推送到飞书
    ↓
收盘后验证效果
    ↓
更新评分参数
```

## 4. 约束系统

### 4.1 交易约束（代码强制）
```python
# rules/trading_constraints.py
CONSTRAINTS = {
    'no_trade_first_15min': True,    # 开盘15分钟内不建仓
    'no_chase_above_2pct': True,     # 涨幅>2%不追高
    'max_position_per_stock': 0.2,   # 单股最大20%
    'friday_afternoon_caution': True,# 周五下午谨慎
    'use_realtime_api_only': True,   # 盘中只用实时接口
}

def validate_decision(decision: Dict, market_time: datetime) -> Tuple[bool, str]:
    """验证决策是否合规"""
```

### 4.2 数据红线
```python
# rules/data_constraints.py
DATA_RULES = {
    'no_fake_data': True,           # 绝不编造数据
    'verify_before_advice': True,   # 建议前必须核实数据
    'realtime_only_intraday': True, # 盘中只用实时接口
}
```

## 5. 部署架构

```
┌─────────────────────────────────────────┐
│           Windows 10 主机                │
│  ┌─────────────────────────────────┐   │
│  │        OpenClaw Agent           │   │
│  │  ┌─────────┐    ┌─────────┐    │   │
│  │  │ 主会话   │    │ 心跳会话 │    │   │
│  │  │        │    │(15分钟) │    │   │
│  │  └────┬────┘    └────┬────┘    │   │
│  │       └────────┬─────┘         │   │
│  │                ↓               │   │
│  │       ┌─────────────────┐      │   │
│  │       │   技能调用层     │      │   │
│  │       │ - tushare-data  │      │   │
│  │       │ - multi-search  │      │   │
│  │       │ - web_search    │      │   │
│  │       └─────────────────┘      │   │
│  └─────────────────────────────────┘   │
│                  │                      │
│  ┌───────────────▼───────────────┐     │
│  │      SQLite Database          │     │
│  │   ./data/openclaw.db│     │
│  └───────────────────────────────┘     │
│                  │                      │
│  ┌───────────────▼───────────────┐     │
│  │      飞书机器人推送           │     │
│  └───────────────────────────────┘     │
└─────────────────────────────────────────┘
```

## 6. 技术栈

| 层级 | 技术 |
|:---|:---|
| 编程语言 | Python 3.11 |
| 数据处理 | Pandas, NumPy |
| 数据库 | SQLite3 |
| 数据源 | Tushare Pro API |
| 消息推送 | 飞书 Bot API |
| 定时任务 | OpenClaw Heartbeat |
| 版本控制 | Git |

---

主人，这是完整的技术架构体系。有什么需要优化或补充的吗？📊
