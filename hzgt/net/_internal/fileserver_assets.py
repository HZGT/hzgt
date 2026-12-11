# -*- coding: utf-8 -*-
"""文件服务器页面资源与目录列表渲染（``hzgt.net`` 内部实现）。"""

import base64
import datetime
import functools
import html
import os
import urllib.parse

from ...core.fileop import bitconv


_CSS_TEMPLATE = """
    body {
        background-color: #808080;
    }

    .header-container {
        position: fixed;
        top: 0;
        left: 0;
        width: 100%;
        height: 20%;
        background-color: #808080;
        display: flex;
        align-items: center;
    }
    .fixed-title {
        display: left;
        font-size: 14px;
        margin-left: 0;
        display: inline-block;
        vertical-align: middle;
        overflow-wrap: break-word;
        max-width: 36%;
    }
    .form-container {
        display: right;
        justify-content: flex-end;
        align-items: flex-start;
    }

    input[type = "file"] {
        display: inline-block;
        background-color: #c0c0c0;
        color: black;
        border: none;
        border-radius: 10%;
        padding: 0 0;
        cursor: pointer;
        max-width: 170px;
    }

    .clear-input {
        display: inline-block;
        background-color: red;
        color: black;
        border: none;
        border-radius: 5%;
        padding: 4px 8px;
        cursor: pointer;
    }
    .clear-input:hover {
        background-color: #218838;
        box-shadow: 0 0 5px rgba(0, 0, 0, 0.2);
    }

    .upload-button {
        background-color: #28a745;
        color: black;
        border: none;
        border-radius: 5%;
        padding: 4px 8px;
        cursor: pointer;
    }
    .upload-button:hover {
        background-color: #218838;
        box-shadow: 0 0 5px rgba(0, 0, 0, 0.2);
    }

    :root {
        --icon-size: 48px;
    }
    #icon-div {
        width: var(--icon-size);
        height: var(--icon-size);
        background-image: url('data:image/x - icon;base64,__FAVICON_BASE64__');
        /* background-size: cover;  调整背景图像大小以适应div */
        margin: 0;
        z-index: 2;
    }


    ul.custom-list {
        list-style: none;
        padding-left: 0;
    }
    ul.custom-list li.folder::before {
        content: "\\1F4C1"; /* Unicode 文件夹符号 */
        margin-right: 10px;
        color: blue;
        display: inline-flex;
    }
    ul.custom-list li.file::before {
        content: "\\1F4C4"; /* Unicode 文件符号 */
        margin-right: 10px;
        color: gray;
        display: inline-flex;
    }

    li:hover {
        color: #ff6900;
        background-color: #f0f000; /* 悬停时的背景色 */
        text-decoration: underline; /* 悬停时添加下划线 */

        animation: li_hover_animation 1s;
    }
    @keyframes li_hover_animation {
        from { background-color: #ffffff; }
        to { background-color: #f0f000; }
    }

    li:active {
        color: #0066cc;
        background-color: #c0c0c0;
    }

    li {
        flex: 1 0 auto;
        margin: 1%;
        color: blue;
        background-color: #c0c0c0;
        border-style: dotted;
        border-color: gray;
        border-radius: 8px;
        display: flex;
        align-items: center;          /* 垂直居中 */
        padding: 6px 12px;
        gap: 10px;
        flex-wrap: nowrap;
        /* 去掉 justify-content，默认为 flex-start，使 a 靠左 */
    }

    li a {
        display: inline-block;        /* 保持内联，不独占一行 */
        padding: 3px;
        text-decoration: none;
        font-size: 15px;
        color: #000080;
        white-space: nowrap;
        overflow: hidden;
        text-overflow: ellipsis;
        max-width: 60%;              /* 防止文件名过长 */
        flex-shrink: 1;
    }

    /* 文件信息（大小 + 修改时间），靠右显示 */
    .file-info {
        font-size: 13px;
        color: #333;
        display: flex;
        gap: 15px;
        flex-shrink: 0;
        align-items: center;
        white-space: nowrap;
        margin-left: auto;           /* 自动靠右 */
    }
"""


def _ul_li_css(_ico_base64):
    """
    返回目录页的 CSS 文本。

    :param _ico_base64: favicon 的 base64 字符串，用于内嵌图标
    :return: 完整 CSS 文本
    """
    return _CSS_TEMPLATE.replace("__FAVICON_BASE64__", _ico_base64)


_JS_TEMPLATE = """
    var rtpathdivElement = document.getElementById('rtpath');
    // 设置元素的style的display属性为none来隐藏div
    rtpathdivElement.style.display = 'none';

    const ul = document.querySelector('ul');
    const items = document.querySelectorAll('li');
    const loadThreshold = 0.5; // 当元素进入视口50%时加载

    const observer = new IntersectionObserver((entries) => {
        entries.forEach((entry) => {
            if (entry.isIntersecting) {
                observer.unobserve(entry.target);
            }
        });
    }, {
        root: null,
        rootMargin: '0px',
        threshold: loadThreshold
    });

    items.forEach((item) => {
        observer.observe(item);
    });

    const ulcl = document.querySelector('ul.custom-list');
    ulcl.addEventListener('click', function (event) {
        const target = event.target;
        let link;
        if (target.tagName === 'LI') {
            link = target.querySelector('a');
        } else if (target.tagName === 'A') {
            link = target;
        }
        if (link) {
            link.click();
        }
    });


    document.addEventListener('DOMContentLoaded', function () {
        const h1Element = document.querySelector('div.header-container');
        const h1Height = h1Element.offsetHeight;
        const ulElement = document.querySelector('ul.custom-list');
        ulElement.style.marginTop = `${h1Height + 20}px`;
    });

    const uploadForm = document.getElementById('uploadForm');
    const fileInput = document.getElementById('file-input');
    const uploadProgress = document.getElementById('uploadProgress');
    const fileUploadpg = document.getElementById('file-uploadpg');
    let totalSize = 0;
    let uploadedSizes = []; // 存储每个文件的上传进度
    let completedCount = 0; // 完成上传的文件数

    function formatSize(size) {
        return size >= 1024 * 1024 
            ? `${(size / (1024 * 1024)).toFixed(2)}MB` 
            : `${(size / 1024).toFixed(2)}KB`;
    }

    function updateProgress() {
        const totalUploaded = uploadedSizes.reduce((acc, cur) => acc + cur, 0);
        const percent = Math.min(100, (totalUploaded / totalSize * 100).toFixed(2));
        const totalSizeFormatted = formatSize(totalSize);
        const uploadedFormatted = formatSize(totalUploaded);

        fileUploadpg.textContent = `${percent}% [${uploadedFormatted}/${totalSizeFormatted}]`;
        uploadProgress.value = percent;
    }

    function submitFile() {
        const files = fileInput.files;
        completedCount = 0;
        uploadedSizes = new Array(files.length).fill(0);

        Array.from(files).forEach((file, index) => {
            const xhr = new XMLHttpRequest();
            const formData = new FormData();
            const path = document.getElementById('rtpath').textContent;

            formData.append('file', file);
            formData.append('filename', path + file.name);

            xhr.upload.onprogress = e => {
                if (e.lengthComputable) {
                    uploadedSizes[index] = e.loaded;
                    updateProgress();
                }
            };

            xhr.onload = () => {
                completedCount++;
                if (completedCount === files.length) {
                    if (xhr.status === 200) {
                        // 所有文件完成后更新最终状态
                        uploadedSizes[index] = file.size;
                        updateProgress();
                        setTimeout(() => {
                            alert("所有文件上传成功");
                            location.reload();
                        }, 500);
                    } else {
                        alert(`文件 ${file.name} 上传失败`);
                    }
                }
            };

            xhr.onerror = () => {
                alert(`文件 ${file.name} 上传失败`);
                uploadedSizes[index] = 0; // 失败时重置进度
            };

            xhr.open('POST', window.location.pathname + 'upload');
            xhr.send(formData);
        });

        return false;
    }

    const clearButton = document.getElementById('clearselected');
    clearButton.addEventListener('click', function () {
        location.reload();
    });

    document.getElementById('uploadForm').addEventListener('submit', function (e) {
        e.preventDefault();
        submitFile();
    });

    let timer;
    // 设置初始的定时器
    timer = setTimeout(function () {
        location.reload();
    }, 60000);

    fileInput.addEventListener('click', function () {
        // 清除定时器
        clearTimeout(timer);
    });
    fileInput.addEventListener('change', function () {
        const files = this.files;
        totalSize = Array.from(files).reduce((acc, file) => acc + file.size, 0);
        uploadProgress.value = 0;
        fileUploadpg.textContent = '0% [0.00KB/0.00KB]';
        // 清除定时器
        clearTimeout(timer);
    });
    fileInput.addEventListener('input', function () {
        // 清除定时器
        clearTimeout(timer);
    });
    """


def _ul_li_js():
    """
    返回目录页的 JavaScript 文本（上传、清空输入等交互）。

    :return: 完整 JS 文本
    """
    return _JS_TEMPLATE


def _list2ul_li(titlepath: str, _path: str, pathlist: list):
    """
    把目录条目渲染为 HTML 列表。

    :param titlepath: 当前目录的相对路径，用于生成面包屑导航
    :param _path: 当前目录在磁盘上的实际路径
    :param pathlist: 当前目录下的条目名称列表
    :return: 包含面包屑、上传表单和 ``<ul><li>`` 文件列表的 HTML 片段
    """
    _r = []
    parts = titlepath.split('/')
    result = []
    current_path = ''
    for part in parts:
        if part:
            current_path += '/' + part
            link = f"<a href='{current_path}' style='color: #40E0D0;'>{part}</a>"
            result.append(link)

    common_part = "<a href='/' style='color: #40E0D0;'>...</a>/"
    if result:
        end_title = common_part + '/'.join(result) + "/"
    else:
        end_title = common_part

    for name in pathlist:
        fullname = os.path.join(_path, name)
        displayname = linkname = name
        is_dir = os.path.isdir(fullname)
        is_link = os.path.islink(fullname)

        if is_dir:
            displayname = name + '/'
            linkname = name + '/'
        if is_link:
            displayname = name + "@"

        # 获取文件信息
        try:
            stat = os.stat(fullname)
            mtime = datetime.datetime.fromtimestamp(stat.st_mtime).strftime('%Y-%m-%d %H:%M:%S')
            if is_dir:
                size_str = "文件夹"
            else:
                size_value, size_unit, _ = bitconv(stat.st_size)
                size_str = (f"{size_value} B" if size_unit == "Byte"
                            else f"{size_value:.2f} {size_unit}")
        except Exception:
            mtime = "未知"
            size_str = "未知"

        link_href = urllib.parse.quote(linkname, encoding='utf-8', errors='surrogatepass')
        link_text = html.escape(displayname, quote=False)

        # ✅ 关键修改：根据 is_dir 设置 li 的 class
        li_class = "folder" if is_dir else "file"
        item_html = f"""
        <li class="{li_class}">
            <a href="{link_href}">{link_text}</a>
            <div class="file-info">
                <span>大小: {size_str}</span>
                <span>修改: {mtime}</span>
            </div>
        </li>
        """
        _r.append(item_html)

    return f"""
    <div id="rtpath">{_path}</div>
    <div class="header-container">
        <div id="icon-div"></div>
        <div class="fixed-title">
            HZGT文件服务器
            <br>
            当前路径: {end_title}
        </div>
        <div class="form-container">
            <form id="uploadForm" action="/upload" enctype="multipart/form-data" method="post">
                <div>
                    <input type="file" name="file" multiple id="file-input">
                </div>
                <div>
                    <input type="submit" value="上传文件" class="upload-button">
                    <span id="file-uploadpg">0%</span>
                </div>
                <progress id="uploadProgress" value="0" max="100"></progress>
            </form>
            <div>
                <input type="submit" value="清除选择" class="clear-input" id="clearselected">
            </div>
        </div>
    </div>""", _r


@functools.lru_cache(maxsize=1)
def _convert_favicon_to_base64():
    """读取 favicon.ico 并返回 base64 字符串（结果缓存，避免每次列目录都读盘）。"""
    with open(os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(__file__))), 'resources', 'fileserver', 'favicon.ico'), 'rb') as f:
        data = f.read()
        b64_data = base64.b64encode(data).decode('utf-8')
    return b64_data
