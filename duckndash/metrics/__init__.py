"""Small metric constructors; bespoke aggregate expressions still use Metric."""
from ..models import Metric
from . import model


def _quote(column):
    if not isinstance(column, str) or not column:
        raise ValueError('Expected a column name')
    return '"' + column.replace('"', '""') + '"'


def Count(name, column=None, alias=None, format=',.0f', *, null_value=None, scope=None, fill="activity"):
    """Count rows, or non-null column values."""
    return Metric(name, f'COUNT({_quote(column) if column is not None else "*"})',
                  alias, format, null_value, scope, fill=fill)


def Sum(name, column, alias=None, format=None, *, null_value=None, scope=None, fill="activity"):
    return Metric(name, f'SUM({_quote(column)})', alias, format, null_value, scope, fill=fill)


def CountDistinct(name, column, alias=None, format=',.0f', *, null_value=None, scope=None, fill="activity"):
    """Count distinct non-null values."""
    return Metric(name, f'COUNT(DISTINCT {_quote(column)})',
                  alias, format, null_value, scope, fill=fill)


def Mean(name, column, alias=None, format=None, *, null_value=None, scope=None, fill="activity"):
    return Metric(name, f'AVG({_quote(column)})', alias, format, null_value, scope, fill=fill)


__all__ = ['Count', 'CountDistinct', 'Sum', 'Mean', 'model']
