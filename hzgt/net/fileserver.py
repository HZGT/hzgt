"""简易 HTTP 文件服务（目录浏览 + 上传）。

``file_server`` 返回 ``(httpd, urls)``；支持 IPv4/IPv6 双栈、HTTPS、
上传路径限制与可选的阻塞运行。
"""

import datetime
import email
import functools
import io
import mimetypes
import os
import posixpath
import socket
import ssl
import sys
import threading
import traceback
import urllib
import urllib.parse
from http import HTTPStatus
from http.server import SimpleHTTPRequestHandler, HTTPServer
from socketserver import ThreadingTCPServer, ThreadingMixIn

from ..core.fileop import ensure_dir
from ..config.ini import readini
from ._internal import (
    _ul_li_css,
    _ul_li_js,
    _list2ul_li,
    _convert_favicon_to_base64,
)
from ..core.log import set_log

__all__ = ["file_server"]

_LOGGER = None


def _get_logger():
    """延迟创建文件服务器日志器（避免 import 时就创建日志文件）。

    日志统一写入 ``~/.hzgt/logs/fs/fs.log``，与 ``hzgt fs`` 共用同一个组件名。
    """
    global _LOGGER
    if _LOGGER is None:
        log_dir = os.path.join(os.path.expanduser("~"), ".hzgt", "logs", "fs")
        _LOGGER = set_log("hzgt.fs", fpath=log_dir, fname="fs.log")
    return _LOGGER


class _EnhancedHTTPRequestHandler(SimpleHTTPRequestHandler):
    @staticmethod
    def get_default_extensions_map():
        """
        返回提供文件的默认 MIME 类型映射
        """

        extensions_map = readini(os.path.join(
            os.path.dirname(os.path.dirname(__file__)),
            "resources", "fileserver", "extensions_map.ini",
        ))["default"]
        # 不能直接用相对路径, 不然经过多脚本接连调用后会报错
        # FileNotFoundError: [Errno 2] No such file or directory: 'extensions_map.ini'

        return extensions_map

    def __init__(self, *args, inline=False, **kwargs):
        self.inline = inline
        self.extensions_map = self.get_default_extensions_map()
        super().__init__(*args, **kwargs)

    def log_message(self, fmt, *args):
        """把 HTTP 请求日志交给服务器注入的 logger，而不是直接写 stderr。"""
        lock = getattr(self.server, "stats_lock", None)
        if lock is not None:
            with lock:
                self.server.request_count += 1
        logger = getattr(self.server, "logger", None) or _get_logger()
        logger.info(fmt, *args)

    def handle_one_request(self):
        """处理单个 HTTP 请求，吞掉客户端提前断开与其它异常。

        基类在客户端中断连接时会抛出 ``ConnectionError``；这里统一捕获并
        置 ``close_connection=True``，避免线程里打印无意义的堆栈。
        """
        try:
            super().handle_one_request()
        except ConnectionError:
            # 客户端提前断开连接，直接忽略，不打印任何错误
            self.close_connection = True
        except Exception:
            # 其他未预期的错误记录日志，并关闭当前连接
            self.log_error("Request handling error: %s", traceback.format_exc())
            self.close_connection = True

    def do_POST(self):
        """处理文件上传的 POST 请求（``multipart/form-data``）。

        表单中可携带 ``filename`` 字段指定保存名；文件按 8KB 分块流式落盘，
        最终路径必须位于共享根目录内（防路径穿越）。成功返回 200 与文件名，
        缺少文件返回 400，其它异常返回 500。
        """
        try:
            # ---------- 1. 检查 Content-Type ----------
            content_type = self.headers.get('Content-Type', '')
            if not content_type.startswith('multipart/form-data'):
                self.send_error(400, "Invalid Content-Type")
                return

            # ---------- 2. 准备变量 ----------
            # 用于存储普通字段（如 filename）
            form_fields = {}
            # 用于传递文件保存路径（在回调中设置）
            save_path = None

            # ---------- 3. 定义字段回调 ----------
            def on_field(field):
                # field.field_name 是 bytes，field.value 也是 bytes
                name = field.field_name.decode('utf-8')
                value = field.value.decode('utf-8')
                form_fields[name] = value

            # ---------- 4. 定义文件回调（流式写入，不占用大量内存） ----------
            def on_file(file_obj):
                nonlocal save_path  # 声明 nonlocal

                # 获取原始文件名（bytes -> str）
                raw_filename = file_obj.file_name.decode('utf-8') if file_obj.file_name else 'unnamed'

                # 如果表单中有 'filename' 字段，则使用它作为保存名，否则用原始文件名
                save_name = form_fields.get('filename', raw_filename)
                safe_filename = os.path.basename(save_name)  # 安全处理，防止路径遍历

                # 构建保存目录
                # 根据请求路径决定保存位置：如果路径以 '/upload' 结尾，则去除
                current_dir = self.path
                if current_dir.endswith('/upload'):
                    current_dir = current_dir[:-7]  # 去掉 '/upload'
                elif current_dir.endswith('upload'):
                    current_dir = current_dir[:-6]  # 去掉 'upload'
                base_path = self.translate_path(current_dir)
                ensure_dir(base_path)

                # 最终完整路径（限制在共享根目录内，防止路径穿越）
                full_path = os.path.join(base_path, safe_filename)
                try:
                    root = os.path.realpath(self.directory)
                    target = os.path.realpath(full_path)
                    if os.path.commonpath([root, target]) != root:
                        raise PermissionError(f"上传路径越界: {full_path}")
                except ValueError as err:
                    # Windows 下不同盘符时 commonpath 会抛 ValueError
                    raise PermissionError(f"上传路径越界: {full_path}") from err

                save_path = full_path  # 保存到外部变量，供后续使用

                # 从 file_obj.file_object 读取并流式写入磁盘
                # file_obj.file_object 是类文件对象（如 BytesIO 或临时文件）
                file_obj.file_object.seek(0)  # 确保从开头读
                with open(full_path, 'wb') as f:
                    while True:
                        chunk = file_obj.file_object.read(8192)  # 8KB 块
                        if not chunk:
                            break
                        f.write(chunk)

            # ---------- 5. 调用解析函数 ----------
            # multipart 仅在真正处理上传时导入
            from python_multipart import parse_form
            parse_form(self.headers, self.rfile, on_field, on_file)

            # ---------- 6. 检查是否成功接收到文件 ----------
            if save_path is None:
                self.send_error(400, "No file uploaded")
                return

            # ---------- 7. 返回成功响应 ----------
            self.send_response(200)
            self.send_header('Content-Type', 'text/plain; charset=utf-8')
            self.end_headers()
            # 成功消息
            self.wfile.write(f'成功上传文件: {os.path.basename(save_path)}'.encode('utf-8'))
            lock = getattr(self.server, "stats_lock", None)
            if lock is not None:
                with lock:
                    self.server.upload_count += 1

        except Exception as e:
            # ---------- 8. 异常处理（避免编码错误） ----------
            logger = getattr(self.server, "logger", None) or _get_logger()
            logger.error(f"上传错误: {e}\n{traceback.format_exc()}")
            # 发送简单的英文错误，避免 UnicodeEncodeError
            self.send_error(500, "Internal Server Error")

    def send_head(self):
        """决定 GET/HEAD 请求的响应头。

        目录：补全尾部 ``/`` 或查找 index.html/index.htm，否则列出目录内容；
        文件：以附件形式下载，同时提供 ASCII 与 ``filename*`` 两套文件名；
        其余情况按浏览器缓存语义（If-Modified-Since）返回 304 或 404。

        Returns:
            可读取的文件对象（由基类负责发送），或 ``None``（已直接写出响应）。
        """
        path = self.translate_path(self.path)
        # print(self.path, path)

        if os.path.isdir(path):
            parts = urllib.parse.urlsplit(self.path)
            if not parts.path.endswith('/'):
                # redirect browser - doing basically what apache does
                self.send_response(HTTPStatus.MOVED_PERMANENTLY)
                new_parts = (parts[0], parts[1], parts[2] + '/',
                             parts[3], parts[4])
                new_url = urllib.parse.urlunsplit(new_parts)
                self.send_header("Location", new_url)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return None
            for index in "index.html", "index.htm":
                index = os.path.join(path, index)
                if os.path.isfile(index):
                    path = index
                    break
            else:
                return self.list_directory(path)

        # 文件下载处理
        if os.path.isfile(path):
            try:
                f = open(path, 'rb')
                fs = os.fstat(f.fileno())

                self.send_response(200)
                self.send_header("Content-Type", self.guess_type(path))
                if not self.inline:
                    filename = os.path.basename(path)
                    # 生成兼容 ASCII 的备选文件名（移除所有非 ASCII 字符）
                    ascii_name = filename.encode('ascii', 'ignore').decode('ascii')
                    # 对原始文件名进行百分号编码，用于 filename* 参数
                    encoded_filename = urllib.parse.quote(filename, safe='')
                    # 同时设置 filename（后备）和 filename*（推荐）
                    disposition = f"attachment; filename=\"{ascii_name}\"; filename*=utf-8''{encoded_filename}"
                    self.send_header("Content-Disposition", disposition)

                self.send_header("Content-Length", str(fs.st_size))
                self.send_header("Last-Modified",
                                 self.date_time_string(int(fs.st_mtime)))
                self.end_headers()
                return f
            except OSError:
                self.send_error(404, "File not found")
            except Exception as e:
                self.send_error(500, str(e))

        ctype = self.guess_type(path)
        # check for trailing "/" which should return 404. See Issue17324
        # The test for this was added in test_httpserver.py
        # However, some OS platforms accept a trailingSlash as a filename
        # See discussion on python-dev and Issue34711 regarding
        # parsing and rejection of filenames with a trailing slash
        if path.endswith("/"):
            self.send_error(HTTPStatus.NOT_FOUND, "File not found")
            return None
        try:
            f = open(path, 'rb')
        except OSError:
            self.send_error(HTTPStatus.NOT_FOUND, "File not found")
            return None

        try:
            fs = os.fstat(f.fileno())
            # Use browser cache if possible
            if ("If-Modified-Since" in self.headers
                    and "If-None-Match" not in self.headers):
                # compare If-Modified-Since and time of last file modification
                try:
                    ims = email.utils.parsedate_to_datetime(
                        self.headers["If-Modified-Since"])
                except (TypeError, IndexError, OverflowError, ValueError):
                    # ignore ill-formed values
                    pass
                else:
                    if ims.tzinfo is None:
                        # obsolete format with no timezone, cf.
                        # https://tools.ietf.org/html/rfc7231#section-7.1.1.1
                        ims = ims.replace(tzinfo=datetime.timezone.utc)
                    if ims.tzinfo is datetime.timezone.utc:
                        # compare to UTC datetime of last modification
                        last_modif = datetime.datetime.fromtimestamp(
                            fs.st_mtime, datetime.timezone.utc)
                        # remove microseconds, like in If-Modified-Since
                        last_modif = last_modif.replace(microsecond=0)

                        if last_modif <= ims:
                            self.send_response(HTTPStatus.NOT_MODIFIED)
                            self.end_headers()
                            f.close()
                            return None

            self.send_response(HTTPStatus.OK)
            self.send_header("Content-type", ctype)
            self.send_header("Content-Length", str(fs[6]))
            self.send_header("Last-Modified",
                             self.date_time_string(int(fs.st_mtime)))
            self.end_headers()
            return f
        except Exception:
            f.close()
            raise

    def list_directory(self, path):
        """生成目录列表 HTML 页面。

        Args:
            path: 待列出的本地目录路径。

        Returns:
            包含页面内容的 ``io.BytesIO``（UTF-8 编码），或者在目录不可读
            时返回 ``None``（此时已发送 403/404/500 响应）。
        """
        try:
            _list = os.listdir(path)
        except PermissionError as err:
            self.send_error(
                HTTPStatus.FORBIDDEN,
                ''.join([c for c in f"{type(err).__name__}: {err}" if ord(c) < 128]))
            return None
        except OSError as err:
            self.send_error(
                HTTPStatus.NOT_FOUND,
                ''.join([c for c in f"{type(err).__name__}: {err}" if ord(c) < 128]))
            return None
        except Exception as err:
            self.send_error(
                HTTPStatus.INTERNAL_SERVER_ERROR,
                ''.join([c for c in f"{type(err).__name__}: {err}" if ord(c) < 128]))
            return None
        _list.sort(key=lambda a: a.lower())
        r = []
        # 强制使用UTF-8编码生成响应
        enc = 'utf-8'
        r.append(f'<meta charset="{enc}">')
        r.append(f'<meta http-equiv="Content-Type" content="text/html; charset={enc}">')

        # 路径显示处理
        try:
            displaypath = urllib.parse.unquote(self.path, encoding=enc, errors='replace')
        except Exception:
            displaypath = urllib.parse.unquote(self.path)

        # enc = sys.getfilesystemencoding()

        ico_base64 = _convert_favicon_to_base64()
        title, li_list = _list2ul_li(displaypath, path, _list)  # 显示在浏览器窗口

        r.append('<!DOCTYPE HTML>')
        r.append('<html lang="zh">')
        r.append('<head>')
        r.append(f'<meta charset="{enc}">\n<title>HZGT 文件服务器 {displaypath}</title>\n')  # 显示在浏览器标题栏
        r.append('<meta name="viewport" content="width=device-width, initial-scale=1.0">')
        r.append(f'''<link rel="icon" href="data:image/x-icon;base64,{ico_base64}" type="image/x-icon">''')
        r.append('<style>')
        r.append(_ul_li_css(ico_base64))
        r.append('</style>')

        r.append('</head>')
        r.append('<body>\n')

        r.append(title)  # 标题
        r.append('<hr>\n<ul class="custom-list">')
        for _li in li_list:
            r.append(_li)
        r.append('</ul>\n<hr>\n')

        r.append("<script>")
        r.append(_ul_li_js())
        r.append("</script>")

        r.append('</body>\n</html>\n')
        encoded = '\n'.join(r).encode(enc, 'replace')  # 使用错误替换策略

        f = io.BytesIO()
        f.write(encoded)
        f.seek(0)
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-type", "text/html; charset=%s" % enc)
        self.send_header("Content-Length", str(len(encoded)))
        self.end_headers()
        return f

    def guess_type(self, path):
        """Guess the type of file.

                Argument is a PATH (a filename).

                Return value is a string of the form type/subtype,
                usable for a MIME Content-type header.

                The default implementation looks the file's extension
                up in the table self.extensions_map, using application/octet-stream
                as a default; however it would be permissible (if
                slow) to look inside the data to make a better guess.

                """
        base, ext = posixpath.splitext(path)

        if ext in self.extensions_map:
            return self.extensions_map[ext]
        ext = ext.lower()
        if ext in self.extensions_map:
            return self.extensions_map[ext]
        guess, _ = mimetypes.guess_type(path)
        if guess:
            return guess
        return 'application/octet-stream'


def _fix_path(_path):
    if os.name == 'nt':  # Windows系统
        if not _path.endswith('\\'):
            _path = _path + '\\'
    else:  # 类UNIX系统（Linux、Mac等）
        if not _path.endswith('/'):
            _path = _path + '/'
    return _path


def _resolve_share_path(path: str) -> str:
    """规范化共享目录并校验其可读性。"""
    path = _fix_path(path)
    # 兼容 Unicode 路径：先按 UTF-8 往返，失败时退回原路径
    try:
        path = os.path.abspath(path).encode('utf-8').decode(sys.getfilesystemencoding())
    except UnicodeEncodeError:
        path = os.path.abspath(path)
    try:
        os.listdir(path)
    except Exception as err:
        raise ValueError(f"无效的共享目录路径: {path}") from err
    return path


def _create_http_server(host: str, port: int, handler, is_ipv6_wildcard: bool):
    """创建支持双栈的回退服务器；IPv6 不可用时退回 IPv4。"""

    class DualStackServer(ThreadingMixIn, HTTPServer):
        address_family = socket.AF_INET6 if is_ipv6_wildcard else socket.AF_INET
        # 请求处理线程设为守护线程，server_close 不等待长连接，避免 Ctrl+C 后卡住
        daemon_threads = True
        block_on_close = False

        def server_bind(self):
            """绑定端口，并按需开启 IPv4/IPv6 双栈。

            ``address_family`` 为 ``AF_INET6`` 且监听通配地址 ``::`` 时，
            关闭 ``IPV6_V6ONLY`` 以同时接受 IPv4 连接。
            """
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            if is_ipv6_wildcard:
                # 启用 IPv6 双栈，允许同时处理 IPv4 连接
                self.socket.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
            super().server_bind()

    server_address = (host, port)
    try:
        return DualStackServer(server_address, handler)
    except Exception as exc:
        if "Address family not supported" in str(exc) and is_ipv6_wildcard:
            # IPv6 不可用时回退到 IPv4
            return ThreadingTCPServer(server_address, handler)
        raise exc from None


def _configure_http_server(httpd, logger) -> None:
    """设置守护线程、缓冲区、日志与统计字段。"""
    # 兜底分支（ThreadingTCPServer）同样使用守护线程，保证关闭不阻塞
    httpd.daemon_threads = True
    httpd.block_on_close = False
    httpd.max_buffer_size = 1024 * 1024 * 100  # 100MB 缓冲区
    httpd.logger = logger or _get_logger()
    httpd.request_count = 0
    httpd.upload_count = 0
    httpd.stats_lock = threading.Lock()


def _log_server_urls(httpd, urls: list, protocol: str, logger) -> None:
    """未注入 logger 时（纯库用法）把可访问地址写入日志。"""
    if logger is not None:
        return
    if urls:
        httpd.logger.info(f"{protocol.upper()} 服务可通过以下地址访问：")
        for url in urls:
            httpd.logger.info(f"  {url}")
    else:
        httpd.logger.info("未找到可访问的地址，请检查网络配置。")


def file_server(path: str = ".", host: str = None, port: int = 5001,
                bool_run: bool = True,
                bool_https: bool = False, certfile="cert.pem", keyfile="privkey.pem",
                inline: bool = False, logger=None):
    """
    快速构建文件服务器，返回配置好的 HTTP 服务器实例。

    调用后需要自行启动服务器(bool_run为False的情况下)：
      - 阻塞方式：`httpd.serve_forever()`
      - 非阻塞方式（多线程）：`threading.Thread(target=httpd.serve_forever, daemon=True).start()`

    默认使用 HTTP。

    >>> from hzgt.tools import file_server as fs
    >>> httpserver, server_urls = fs(bool_run=False)        # 在当前目录创建服务器（不启动）
    >>> httpserver.serve_forever()             # 启动（阻塞）

    # 多线程方式启动

    >>> import threading
    >>> from hzgt.tools import file_server as fs
    >>> httpserver, server_urls = fs(bool_run=False)        # 在当前目录创建服务器（不启动）
    >>> threading.Thread(target=httpserver.serve_forever, daemon=True).start()

    :param path: 工作目录(共享目录路径)
    :param host: IP 默认为本地计算机的IPv4地址 (通过 getip 获取)
    :param port: 端口 默认为5001
    :param bool_run: 是否在函数内直接启动服务器
    :param bool_https: 是否启用HTTPS. 默认为False
    :param certfile: SSL证书文件路径. 默认同目录下的 cert.pem
    :param keyfile: SSL私钥文件路径. 默认同目录下的 privkey.pem
    :param inline: 为 True 时不发送 Content-Disposition: attachment，
                   浏览器直接渲染 HTML/CSS/JS（适合文档站点）；默认 False 下载
    :param logger: 可选 logger；默认使用 ``hzgt.fileserver``。CLI 可注入画布日志器。
    :return: HTTP服务器实例, 生成的url列表
    """
    # 确定主机地址（网络相关依赖仅在真正启动文件服务时导入）
    from ..core.ipss import getip, get_server_urls
    host = host or getip(-1, family="ipv4", ignore_link_local=True)
    port = port or 5001
    path = _resolve_share_path(path)

    # 通过 directory 参数指定共享目录，不再修改进程级 cwd
    handler = functools.partial(_EnhancedHTTPRequestHandler, directory=path, inline=inline)
    httpd = _create_http_server(host, port, handler, host == "::")

    # HTTPS 配置
    protocol = "http"
    if bool_https:
        protocol = "https"
        try:
            context = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
            context.load_cert_chain(certfile, keyfile)
            httpd.socket = context.wrap_socket(httpd.socket, server_side=True)
        except Exception as e:
            raise RuntimeError(f"无法启用 HTTPS，请检查证书文件：{e}") from e

    _configure_http_server(httpd, logger)
    urls = get_server_urls(host=host, port=port, protocol=protocol, include_ipv4=True)
    _log_server_urls(httpd, urls, protocol, logger)

    if bool_run:
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd, urls
