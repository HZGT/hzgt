# -*- coding: utf-8 -*-
"""SMTP 邮件发送封装。

支持纯文本 / HTML / alternative 正文、多收件人（To/Cc/Bcc）、附件、
SSL 与一次性发送 ``send_mail``。
"""

import logging
import mimetypes
import os
import smtplib
from email import encoders
from email.mime.base import MIMEBase
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from typing import Dict, List, Optional

from ..core.log import set_log

# 标准 SMTP 端口 → 是否隐式 SSL 的映射
_STANDARD_PORTS = {465: True, 587: False, 25: False}

class Smtpop:
    """
    基于 smtplib 封装的 SMTP 邮件发送客户端. 
    支持 TLS/SSL 加密、附件、HTML/纯文本正文、抄送/密送, 并提供上下文管理器. 
    """

    def __init__(
            self,
            host: str,
            port: int,
            user: str,
            passwd: str,
            use_ssl: Optional[bool] = None,
            logger: Optional[logging.Logger] = None,
            timeout: float = 30.0,
    ):
        """
        初始化 SMTP 客户端.

        :param host: SMTP 服务器地址, 例如 "smtp.qq.com"
        :param port: SMTP 服务器端口, 例如 587(TLS)或 465(SSL)
        :param user: 登录用户名(邮箱地址)
        :param passwd: 授权码或密码
        :param use_ssl: 是否使用 SSL 直连。为 None 时按端口自动判断;
                        标准端口(465/587/25)下该参数会被忽略并自动纠正
        :param logger: 外部传入的日志记录器
        :param timeout: 连接与读写超时(秒), 默认 30
        """
        self.host = host
        self.port = int(port)
        self.user = user
        self.passwd = passwd
        self.timeout = timeout

        # 内部状态
        self._server = None
        self._recipients: Dict[str, List[str]] = {
            "to": [],
            "cc": [],
            "bcc": [],
        }
        self._attachments: List[str] = []

        # 日志设置
        if logger is None:
            self._logger = set_log("hzgt.smtp", fpath="logs", fname="smtp")
        else:
            self._logger = logger

        # 端口优先决定加密方式; 非标准端口才尊重 use_ssl 参数
        if self.port in _STANDARD_PORTS:
            expected = _STANDARD_PORTS[self.port]
            if use_ssl is not None and use_ssl != expected:
                self._logger.warning(
                    f"端口 {self.port} 与 use_ssl={use_ssl} 不匹配, "
                    f"已按端口自动纠正为 use_ssl={expected}"
                )
            self.use_ssl = expected
        else:
            self.use_ssl = bool(use_ssl) if use_ssl is not None else False

        self._logger.info(
            f"SMTP 客户端初始化完成 (host={host}, port={port}, use_ssl={self.use_ssl})"
        )

    def __enter__(self):
        """上下文管理器入口：自动登录. """
        self.login()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        """上下文管理器出口：自动关闭连接. """
        self.close()

    def login(self) -> None:
        """
        登录 SMTP 服务器.
        use_ssl=True 时使用 SMTP_SSL(隐式 TLS), 否则使用 SMTP + STARTTLS(显式 TLS).
        """
        try:
            if self.use_ssl:
                self._server = smtplib.SMTP_SSL(
                    self.host, self.port, timeout=self.timeout
                )
            else:
                self._server = smtplib.SMTP(
                    self.host, self.port, timeout=self.timeout
                )
                self._server.ehlo()
                self._server.starttls()
                self._server.ehlo()

            self._server.login(self.user, self.passwd)
            self._logger.info(f"SMTP 登录成功, 账号: {self.user}")

        except smtplib.SMTPAuthenticationError as e:
            # 535: 授权码错误 / 频率限制 / 服务未开启, 必须暴露真实原因
            raw = e.smtp_error
            detail = raw.decode(errors="ignore") if isinstance(raw, bytes) else str(raw)
            self._logger.error(f"SMTP 认证失败(535): {e.smtp_code} {detail}")
            self._cleanup_server()
            raise RuntimeError(f"SMTP 认证失败({e.smtp_code}): {detail}") from e

        except (smtplib.SMTPConnectError, smtplib.SMTPServerDisconnected) as e:
            self._logger.error(f"SMTP 连接失败: {e}")
            self._cleanup_server()
            raise RuntimeError(f"SMTP 连接失败: {e}") from e

        except Exception as e:
            self._logger.error(f"SMTP 登录失败: {e}")
            self._cleanup_server()
            raise RuntimeError(f"SMTP 登录失败: {e}") from e

    def _cleanup_server(self) -> None:
        """安全释放内部连接: quit 失败时用 close 兜底, 不抛异常."""
        if not self._server:
            return
        try:
            self._server.quit()
        except Exception:
            try:
                self._server.close()
            except Exception:
                pass
        finally:
            self._server = None

    def close(self) -> None:
        """关闭 SMTP 连接."""
        if self._server:
            try:
                self._server.quit()
                self._logger.info("SMTP 连接已关闭")
            except Exception as e:
                self._logger.warning(f"关闭 SMTP 连接时出现异常: {e}")
            finally:
                self._server = None

    # ---------- 收件人管理 ----------
    def add_to(self, *recipients: str) -> None:
        """
        添加主要收件人(To), 支持多个邮箱地址, 自动去重.
        :param recipients: 一个或多个邮箱地址字符串
        """
        self._add_unique("to", recipients)

    def add_recipient(self, *recipients: str) -> None:
        """
        添加主要收件人(To), 支持多个邮箱地址, 自动去重. 

        :param recipients: 一个或多个邮箱地址字符串
        """
        self.add_to(*recipients)

    def add_cc(self, *recipients: str) -> None:
        """
        添加抄送收件人(Cc), 支持多个邮箱地址, 自动去重. 

        :param recipients: 一个或多个邮箱地址字符串
        """
        self._add_unique("cc", recipients)

    def add_bcc(self, *recipients: str) -> None:
        """
        添加密送收件人(Bcc), 支持多个邮箱地址, 自动去重. 
        注意：Bcc 收件人不会出现在邮件头部, 但会实际收到邮件. 

        :param recipients: 一个或多个邮箱地址字符串
        """
        self._add_unique("bcc", recipients)

    def _add_unique(self, recipient_type: str, new_recipients: tuple) -> None:
        """按类型将新收件人去重后添加(保持首次出现顺序). """
        target_list = self._recipients[recipient_type]
        seen = set(target_list)
        added = []
        for r in new_recipients:
            if not isinstance(r, str):
                raise TypeError(f"邮箱地址必须是字符串, 得到 {type(r).__name__}")
            if r not in seen:
                seen.add(r)
                target_list.append(r)
                added.append(r)
        if added:
            self._logger.info(
                f"添加 {recipient_type.upper()} 收件人: {added}"
            )

    def clear_recipients(self) -> None:
        """清空所有收件人(To/Cc/Bcc). """
        for recipients in self._recipients.values():
            recipients.clear()
        self._logger.info("已清空所有收件人")

    # ---------- 附件管理 ----------
    def add_file(self, file_path: str) -> None:
        """
        添加附件文件, 自动判断 MIME 类型, 重复添加会自动忽略. 

        :param file_path: 文件路径
        """
        if not os.path.isfile(file_path):
            raise FileNotFoundError(f"附件文件不存在: {file_path}")
        if file_path in self._attachments:
            self._logger.warning(f"附件已存在, 忽略重复添加: {file_path}")
            return
        self._attachments.append(file_path)
        self._logger.info(f"已添加附件: {file_path}")

    def del_file(self, file_path: str) -> None:
        """
        删除附件文件, 如果文件不存在则忽略.
        :param file_path: 文件路径
        """
        if file_path in self._attachments:
            self._attachments.remove(file_path)
            self._logger.info(f"已删除附件: {file_path}")
        else:
            self._logger.warning(f"附件不存在, 忽略删除: {file_path}")

    def clear_attachments(self) -> None:
        """清空附件列表. """
        self._attachments.clear()
        self._logger.info("已清空所有附件")

    def clear_all(self) -> None:
        """清空收件人和附件, 重置所有状态. """
        self.clear_recipients()
        self.clear_attachments()

    # ---------- 邮件发送 ----------
    def send(
        self,
        subject: str,
        body_plain: str = "",
        body_html: str = "",
    ) -> None:
        """
        发送邮件. 每次调用都会重新构建邮件对象, 避免内容累积. 

        :param subject: 邮件主题
        :param body_plain: 纯文本正文(可选), 若同时提供 body_html, 则邮件将包含 alternative 版本
        :param body_html: HTML 正文(可选), 若同时提供 body_plain, 则二者互为备用
        """
        if not self._server:
            raise ConnectionError("SMTP 服务器未登录, 请先调用 login() 或使用上下文管理器")

        # 合并所有收件人(To + Cc + Bcc)用于实际发送
        all_recipients = [
            recipient
            for recipient_type in ("to", "cc", "bcc")
            for recipient in self._recipients[recipient_type]
        ]
        if not all_recipients:
            raise ValueError("至少需要一个收件人")

        # 1. 创建邮件容器
        msg = MIMEMultipart()
        msg["From"] = self.user
        msg["To"] = ", ".join(self._recipients["to"])
        if self._recipients["cc"]:
            msg["Cc"] = ", ".join(self._recipients["cc"])
        # Bcc 不写入头部, 但包含在发送列表中
        msg["Subject"] = subject

        # 2. 构造正文(支持纯文本和 HTML 的 alternative)
        self._build_body(msg, body_plain, body_html)

        # 3. 添加附件
        for path in self._attachments:
            self._attach_file(msg, path)

        # 4. 发送邮件
        try:
            self._server.sendmail(self.user, all_recipients, msg.as_string())
            self._logger.info(
                f"邮件发送成功, 主题: {subject}, 收件人: {all_recipients}"
            )
        except Exception as e:
            self._logger.error(f"邮件发送失败: {e}")
            raise RuntimeError(f"邮件发送失败: {e}") from e

    def send_mail(self, subject: str, body_plain: str = "", body_html: str = "",
                  to=(), cc=(), bcc=(), files=()) -> None:
        """一次性发送邮件（新方法）。

        临时添加收件人与附件，发送完成后恢复调用前的状态，
        因此不会影响后续 :meth:`send` 的收件人/附件列表。

        :param subject: 邮件主题
        :param body_plain: 纯文本正文
        :param body_html: HTML 正文
        :param to: 主要收件人（可迭代）
        :param cc: 抄送（可迭代）
        :param bcc: 密送（可迭代）
        :param files: 附件路径（可迭代）
        """
        saved_recipients = {
            recipient_type: recipients.copy()
            for recipient_type, recipients in self._recipients.items()
        }
        saved_files = list(self._attachments)
        try:
            if to:
                self.add_to(*to)
            if cc:
                self.add_cc(*cc)
            if bcc:
                self.add_bcc(*bcc)
            for file_path in files:
                self.add_file(file_path)
            self.send(subject, body_plain, body_html)
        finally:
            for recipient_type, recipients in saved_recipients.items():
                self._recipients[recipient_type][:] = recipients
            self._attachments[:] = saved_files

    def _build_body(self, msg: MIMEMultipart, body_plain: str, body_html: str) -> None:
        """把纯文本 / HTML 正文挂到邮件对象上(二者都提供时使用 multipart/alternative). """
        if body_plain and body_html:
            alt_part = MIMEMultipart("alternative")
            alt_part.attach(MIMEText(body_plain, "plain"))
            alt_part.attach(MIMEText(body_html, "html"))
            msg.attach(alt_part)
        elif body_html:
            msg.attach(MIMEText(body_html, "html"))
        elif body_plain:
            msg.attach(MIMEText(body_plain, "plain"))
        else:
            raise ValueError("必须提供 body_plain 或 body_html 至少一个")

    def _attach_file(self, msg: MIMEMultipart, file_path: str) -> None:
        """
        将单个文件作为附件添加到邮件对象中, 自动识别 MIME 类型. 
        """
        # 推测 MIME 类型
        ctype, encoding = mimetypes.guess_type(file_path)
        if ctype is None:
            ctype = "application/octet-stream"
        maintype, subtype = ctype.split("/", 1)

        with open(file_path, "rb") as f:
            part = MIMEBase(maintype, subtype)
            part.set_payload(f.read())
            encoders.encode_base64(part)

        # 设置附件文件名（RFC 2231 编码，兼容中文/非 ASCII 文件名）
        filename = os.path.basename(file_path)
        part.add_header(
            "Content-Disposition",
            "attachment",
            filename=("utf-8", "", filename),
        )
        msg.attach(part)
