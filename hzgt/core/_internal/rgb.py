# -*- coding: utf-8 -*-
"""颜色参数校验（core 内部实现）。"""


def _is_valid_rgb_tuple(t) -> bool:
    """判断 ``t`` 是否为合法 RGB 三元组（每项 0-255 的 int）。"""
    # 检查输入是否为RGB元组
    if not isinstance(t, tuple):
        return False
    # 检查元组长度是否为3
    if len(t) != 3:
        return False
    # 遍历每个元素进行检查
    for num in t:
        # 检查元素类型是否为整数（严格检查，排除布尔值）
        if type(num) is not int:
            return False
        # 检查数值范围是否在0~255之间
        if num < 0 or num > 255:
            return False
    return True
