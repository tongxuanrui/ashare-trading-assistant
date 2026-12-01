"""
python -m scheduled_push
"""
import sys
import signal
import logging
from pathlib import Path

sys.path.insert(0, ".")

from .config import LOG_FILE


def setup_logging():
    Path(LOG_FILE).parent.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
        handlers=[
            logging.FileHandler(LOG_FILE, encoding="utf-8"),
            logging.StreamHandler(),
        ],
    )


def patch_feishu_bot():
    """
    Monkey-patch core.feishu_bot，让现有 task 函数的推送
    全部走 pusher.py 直推招财进宝群 webhook。
    
    使用适配器模式统一格式转换
    """
    from . import pusher
    import core.feishu_bot as bot

    # 文本推送 - 使用适配器
    bot.send_text_message = lambda content, group="default": pusher.push_text(content)
    
    # 新闻批量推送 - 使用适配器转换为卡片
    bot.send_card_batch = lambda title, news_list, **kw: pusher.push_card_batch(title, news_list, **kw)
    
    # 多群文本推送 - 统一走单群
    bot.send_text_to_groups = lambda content, groups=None: pusher.push_text(content)
    
    # 多群卡片推送 - 统一走单群，使用适配器
    bot.send_card_to_groups = lambda title="", content="", **kw: pusher.push_report(title, content) if title and content else pusher.push_text(content or title)
    
    # 多群新闻批量推送
    bot.send_card_batch_to_groups = lambda title, news_list, **kw: pusher.push_card_batch(title, news_list, **kw)
    
    # 市场预警 - 使用适配器
    bot.send_market_alert = lambda **kw: pusher.push_alert(
        stock_name=kw.get("stock_name", ""),
        stock_code=kw.get("stock_code", ""),
        current_price=kw.get("current_price", 0),
        change_pct=kw.get("change_pct", 0),
        alert_type=kw.get("alert_type", "异动"),
        message=kw.get("message", ""),
        reason=kw.get("reason", ""),
        suggestion=kw.get("suggestion", "")
    ) if kw.get("stock_name") else pusher.push_text(kw.get("message", ""))
    
    # 市场汇总 - 使用适配器
    bot.send_market_summary = lambda summary_type="", content="", **kw: pusher.push_report(
        title=summary_type or "市场报告",
        content=content,
        report_type=summary_type.lower().replace(" ", "_") if summary_type else "summary"
    )
    
    # 卡片消息 - 兼容旧格式
    bot.send_card_message = lambda card, group="default": pusher.push_card(card)
    
    # 通用原始推送接口 - 使用适配器自动转换
    bot.push_raw = pusher.push_raw

    logging.getLogger("scheduled_push").info("feishu_bot 已 patch，所有推送走适配器 -> 招财进宝群 webhook")


def main():
    setup_logging()
    logger = logging.getLogger("scheduled_push")
    logger.info("=== 定时推送模块启动 ===")

    # 先patch，再清理已导入的模块缓存
    patch_feishu_bot()
    
    # 清理heartbeat_tasks的缓存，强制重新导入以使用patch后的函数
    import sys
    modules_to_remove = [key for key in sys.modules.keys() if 'heartbeat_tasks' in key]
    for mod in modules_to_remove:
        del sys.modules[mod]
        logger.info(f"清理模块缓存: {mod}")

    from .scheduler import TaskRunner

    runner = TaskRunner()

    def shutdown(sig, frame):
        logger.info(f"收到信号 {sig}，正在停止...")
        runner.stop()
        sys.exit(0)

    signal.signal(signal.SIGINT, shutdown)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, shutdown)

    runner.start()
    logger.info("所有任务已调度，Ctrl+C 停止")

    try:
        while True:
            import time
            time.sleep(60)
    except KeyboardInterrupt:
        runner.stop()


if __name__ == "__main__":
    main()
