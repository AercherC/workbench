"""為舊版 dateutil 在 Python 3.13 下恢復已移至 collections.abc 的別名。"""
import collections
import collections.abc

if not hasattr(collections, "Callable"):
    collections.Callable = collections.abc.Callable
