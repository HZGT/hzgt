# 装饰器：`gettime` / `vargs` / `dual_support`

三个常用装饰器：`gettime` 输出函数开始/结束时间与耗时，`vargs` 校验并捕获实参，
`dual_support` 让装饰器同时支持带参数和不带参数两种写法。

导入：

```python
from hzgt.core import gettime, vargs, dual_support
```

## `gettime`

```python
@gettime                      # 使用默认 precision=6
@gettime(3)                   # 只传精度
@gettime(precision=3, date_format="%H:%M:%S")
```

打印函数开始/结束时间与耗时；函数异常时也会输出结束信息，再把异常原样抛出。

| 参数 | 说明 |
|---|---|
| `precision` | 耗时保留小数位，允许 0-9，越界抛 `ValueError` |
| `date_format` | 时间格式 |

```python
@gettime(3)
def work():
    ...
```

## `vargs`

```python
@vargs({"mode": {"I", "A"}, "count": (1, 2, 3)})
def run(mode="I", count=1):
    ...
```

参数校验装饰器：字典的键是参数名，值是允许值集合 / 序列；传入不在集合内的值抛 `ValueError`。
只校验声明过的参数，未声明的参数保持原样。

```python
@vargs({"port": range(1, 65536)})
def listen(port=8000):
    ...
```

## `dual_support`

让装饰器同时支持两种写法：

```python
@deco
def f(): ...

@deco(arg=1)
def g(): ...
```

用于包装“装饰器工厂”：被装饰对象可调用时视为直接使用，否则视为工厂参数。

```python
from hzgt.core import dual_support

@dual_support
def repeat(times=2):
    def deco(fn):
        def inner(*a, **k):
            return fn(*a, **k) * times
        return inner
    return deco

@repeat
def double(x):
    return x * 2

@repeat(times=3)
def triple(x):
    return x * 2
```
