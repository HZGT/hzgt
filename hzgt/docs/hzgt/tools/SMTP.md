# 邮件：`Smtpop`

封装 SMTP 邮件发送，支持 SSL / STARTTLS 与常见邮件内容。

导入：

```python
from hzgt.tools import Smtpop
```

## 构造

```python
Smtpop(host, port, user, passwd, use_ssl=None, logger=None, timeout=30.0)
```

| 参数 | 说明 |
|---|---|
| `host` / `port` | SMTP 服务器与端口 |
| `user` / `passwd` | 登录账号 / 授权码或密码 |
| `use_ssl` | `True` 用 `SMTP_SSL`（常见 465）；`False` 用 STARTTLS（常见 587）；`None` 时按端口推断（465 为 SSL，587/25 为 STARTTLS） |
| `logger` | 自定义 logger，默认 `set_log("hzgt.smtp", logs/smtp)` |
| `timeout` | 连接超时秒数，默认 `30.0` |

标准端口与 `use_ssl` 冲突时以端口为准，并记录一条 `warning` 自动纠正。

## 方法

| 方法 | 返回 | 说明 |
|---|---|---|
| `login()` | None | 连接并登录；失败抛 `RuntimeError` |
| `add_to(*recipients)` / `add_recipient(*recipients)` | None | 主收件人（去重） |
| `add_cc(*recipients)` / `add_bcc(*recipients)` | None | 抄送 / 密送（去重） |
| `add_file(file_path)` / `del_file(file_path)` | None | 添加 / 移除附件；文件不存在抛 `FileNotFoundError` |
| `clear_recipients()` | None | 清空 To/Cc/Bcc |
| `clear_attachments()` | None | 清空附件 |
| `clear_all()` | None | 清空收件人与附件 |
| `send(subject, body_plain="", body_html="")` | None | 使用当前收件人/附件发送；未登录抛 `ConnectionError` |
| `send_mail(subject, body_plain="", body_html="", to=(), cc=(), bcc=(), files=())` | None | 一次性发送，发送后恢复原状态 |
| `close()` | None | 退出连接（未登录时静默） |

- 收件人/附件状态跨 `send` 保留。
- 附件名使用 RFC 2231 编码，中文文件名正常显示。
- 支持上下文管理器：`with Smtpop(...) as mail:` 自动 `login()` / `close()`。

## 示例

```python
from hzgt.tools import Smtpop

with Smtpop("smtp.qq.com", 587, "me@example.com", "授权码") as mail:
    mail.add_to("a@example.com")
    mail.add_cc("b@example.com")
    mail.add_file("./report.xlsx")
    mail.send("周报", "见附件")
```

一次性发送：

```python
mail = Smtpop("smtp.example.com", 465, "me@example.com", "token", use_ssl=True)
mail.send_mail("周报", "见附件", to=["a@example.com"], files=["./report.xlsx"])
mail.close()
```

未登录直接 `send` / `send_mail` 会抛 `ConnectionError`，不会静默丢信。
