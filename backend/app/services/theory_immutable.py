"""Shared, read-only JSON records for prepared charts and verified publications."""
from copy import deepcopy


class _FrozenRecord(dict):
    """JSON-compatible immutable input record; response copies are ordinary dicts."""

    def _immutable(self, *args, **kwargs):
        raise TypeError("已冻结三理论数据不可修改")

    __setitem__ = __delitem__ = clear = pop = popitem = setdefault = update = __ior__ = _immutable

    def __deepcopy__(self, memo):
        return {deepcopy(k, memo): deepcopy(v, memo) for k, v in self.items()}


class _FrozenRows(list):
    """Retain list wire semantics while preventing shared chart mutation."""

    def _immutable(self, *args, **kwargs):
        raise TypeError("已冻结三理论数据不可修改")

    __setitem__ = __delitem__ = append = clear = extend = insert = pop = remove = reverse = sort = __iadd__ = __imul__ = _immutable

    def __deepcopy__(self, memo):
        return [deepcopy(value, memo) for value in self]


def freeze(value):
    if isinstance(value, (_FrozenRecord, _FrozenRows)):
        return value
    if isinstance(value, dict):
        return _FrozenRecord((k, freeze(v)) for k, v in value.items())
    if isinstance(value, list):
        return _FrozenRows(freeze(v) for v in value)
    return value


def freeze_rows(rows):
    # The admitted OHLC and factor record schemas contain scalar values only.
    if isinstance(rows, _FrozenRows):
        return rows
    return _FrozenRows(row if isinstance(row, _FrozenRecord) else _FrozenRecord(row) for row in rows)
