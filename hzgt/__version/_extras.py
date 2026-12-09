"""可选依赖定义：``setup.py`` 与 ``hzgt install`` 共用，避免两处维护。

``python-multipart`` 是文件上传的基础依赖，已放入 ``install_requires``，
不再作为 extras 提供。
"""

EXTRAS = {
    # MySQL：PyMySQL + cryptography（caching_sha2_password）
    "mysql": ["pymysql", "cryptography"],
    # PostgreSQL：psycopg v3（代码优先）
    "pg": ["psycopg[binary]>=3.1"],
    # PostgreSQL 旧驱动 psycopg2
    "pg2": ["psycopg2-binary"],
    # 按需能力
    "mqtt": ["paho-mqtt"],
    "ftp": ["pyftpdlib"],
    "all": [
        "pymysql", "cryptography",
        "psycopg[binary]>=3.1",
        "psycopg2-binary",
        "paho-mqtt",
        "pyftpdlib",
    ],
}
