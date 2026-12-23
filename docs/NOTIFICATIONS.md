# 飞书与 Lark 通知｜收到回执后怎么处理

`queue` 把报告存到本机，`dispatch` 才会请求群机器人。下面以默认目录 `var/notifications` 为例。自定义目录时，入队、派送和人工确认要使用相同的 `--dir`。

## 先看派送结果

| `dispatch` 返回值 | 含义 | 下一步 |
| --- | --- | --- |
| `sent` | 本轮机器人接口明确确认成功 | 可到群内查看消息。接口确认不能证明群成员已读。 |
| `unconfirmed` | 本轮新增待核实的条数 | 到群内查收。系统不会自动重发这条消息。 |
| `awaiting_review` | 本轮结束时仍待核实的总条数，包含之前中断的请求 | 查看 `unconfirmed/` 目录，逐条处理。 |
| `retried` | 本轮收到明确失败码，已经安排下次尝试 | 查看 `pending/` 内的 `next_attempt_at`。到期后需再次执行 `dispatch` 或等待后台派送。 |
| `pending` | 当前排队和等待重试的总条数 | 检查待派送报告和重试时间。 |
| `deadletter` | 本轮达到重试上限或消息文件无效 | 查阅 `deadletter/`，排查配置和文件内容。 |
| `suppressed`、`expired` | 本轮因审核、策略、重复或过期而跳过 | 在 `sent/年月日/` 的归档里查看 `outcome`。此目录也收录跳过的记录。 |

## 处理待核实的报告

例如，机器人已经在群里发出报告，但本机在收到回执前断网。重新入队可能让群里出现两份报告。

1. 等待本轮派送结束，打开 `var/notifications/unconfirmed/` 里的 JSON。核对 `attempted_at`、`payload` 和目标群里的消息。文件含报告正文，请留在本机。
2. 复制 JSON 的 `id`，即去掉 `.json` 的文件名。把下面命令中的 `MESSAGE_ID` 换成这个编号。
3. 根据核对结果只执行对应的一条。暂时不能确定时，保留原文件，稍后再查。

**已在群里找到消息**，记录确认并归档。

~~~sh
python -m ashare_assistant resolve --dir var/notifications --id MESSAGE_ID --outcome received
~~~

**确认没有收到消息**，把同一条记录放回待发送队列。

~~~sh
python -m ashare_assistant resolve --dir var/notifications --id MESSAGE_ID --outcome not-received
~~~

`resolve` 只改本地记录，无需配置机器人地址。返回 `confirmed` 表示已归档，返回 `requeued` 表示已重新排队。下一次派送仍会检查过期时间、审核和去重规则。若有后台派送进程，重新排队后可能很快发出。

在 Python 项目里可以执行同一个本地操作。

~~~python
from pathlib import Path
from services.supervisor.notification_dispatcher import NotificationDispatcher

queue = Path("var/notifications")
sender = NotificationDispatcher(queue_root=queue, state_path=queue / "dispatcher_state.json")
sender.resolve_unconfirmed("MESSAGE_ID", delivered=True)  # 已收到。确认未收到时改为 False。
~~~

## 成功和重试的判定

[飞书自定义机器人指南](https://open.feishu.cn/document/client-docs/bot-v3/add-custom-bot?lang=zh-CN)和 [Lark 自定义机器人指南](https://open.larksuite.com/document/uAjLw4CM/ukTMukTMukTM/bot-v3/use-custom-bots-in-a-group)均以整数 `code` 表示结果。派送器要求 HTTP 2xx 且 `code` 为整数 0。兼容仅返回整数 `StatusCode` 的旧回执。两个字段同时出现时，值必须一致。

明确的非零业务码才会触发自动重试。默认最多尝试 8 次，间隔从 2 秒起逐步加倍，最长 300 秒。空响应、非 JSON、重复或冲突字段、字符串 `"0"`、布尔值、超时及没有明确失败码的 HTTP 错误都转入待核实。

每次请求前，派送器先把文件移到 `unconfirmed/`。如果程序此时中断，即使请求尚未发出，也需要人工核实。

系统默认用消息来源、事件类型和内容生成去重键。在待核实期间，系统会拦下相同键的副本。重试前若发现另一份副本已成功，就跳过重试。重试成功后，也会拦下仍在队列中的副本。日常发送按设置的冷却时间去重，默认冷却时间为零。请勿把同一个自定义键长期用于多条不同通知。

这些规则用于本地队列和共用派送器的后台服务。请让每个队列对应一个群，保留本地状态文件和待核实目录。同一时间只允许一个派送或核实操作，遇到队列锁提示时请等待前一次操作结束。
