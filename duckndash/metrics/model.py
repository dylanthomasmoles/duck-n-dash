"""Binary model metrics; missing actual/prediction pairs are excluded."""
from math import isfinite
from ..models import Metric


def _pair(actual, prediction):
    from . import _quote
    return _quote(actual), _quote(prediction)


def BrierScore(name, *, actual, prediction, alias=None, format='.4f', null_value=None,
               scope=None, fill="activity", exclude_group_by=()):
    a, p = _pair(actual, prediction)
    return Metric(name, f'AVG(POWER({p} - {a}, 2)) FILTER (WHERE {a} IS NOT NULL AND {p} IS NOT NULL)',
                  alias, format, null_value, scope, fill=fill, exclude_group_by=exclude_group_by)


def Accuracy(name, *, actual, prediction, threshold=.5, alias=None, format='.1%',
             null_value=None, scope=None, fill="activity", exclude_group_by=()):
    if isinstance(threshold, bool) or not isinstance(threshold, (float, int)) or not isfinite(threshold) or not 0 <= threshold <= 1:
        raise ValueError('Accuracy threshold must be finite and in [0, 1]')
    a, p = _pair(actual, prediction)
    return Metric(name, f'AVG(CASE WHEN ({p} >= {float(threshold)!r}) = ({a} = 1) THEN 1.0 ELSE 0.0 END) '
                       f'FILTER (WHERE {a} IS NOT NULL AND {p} IS NOT NULL)',
                  alias, format, null_value, scope, fill=fill, exclude_group_by=exclude_group_by)
