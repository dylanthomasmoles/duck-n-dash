"""Small metric constructors; bespoke aggregate expressions still use Metric."""
from ..models import Metric
from . import model


def _quote(column):
    if not isinstance(column, str) or not column:
        raise ValueError('Expected a column name')
    return '"' + column.replace('"', '""') + '"'


def Count(name, column=None, alias=None, format=',.0f', *, null_value=None, additive=True, scope=None):
    """Count rows, or non-null column values."""
    return Metric(name, f'COUNT({_quote(column) if column is not None else "*"})',
                  alias, format, null_value, additive, scope)


def Sum(name, column, alias=None, format=None, *, null_value=None, additive=True, scope=None):
    return Metric(name, f'SUM({_quote(column)})', alias, format, null_value, additive, scope)


def Mean(name, column, alias=None, format=None, *, null_value=None, additive=False, scope=None):
    return Metric(name, f'AVG({_quote(column)})', alias, format, null_value, additive, scope)


__all__ = ['Count', 'Sum', 'Mean', 'model']
