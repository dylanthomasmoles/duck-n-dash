"""Heatmaps, paired double-lift and exact ROC displays."""
from dataclasses import field, dataclass
from typing import Callable
from .style import PlotStyle, AxisStyle, HeatmapStyle, finish

import polars as pl
import plotly.graph_objects as go
from plotly.subplots import make_subplots

from ..views import ViewResults, operation
from ..models import BinSpec, Predicate, validate_bin_axis
from ..theme import series_color, trace_meta, neutral_color
from .base import BasePlot, _layout, _metric_names


@dataclass
class HeatmapPlot(BasePlot):
    name: str
    x: str
    y: str
    z: str
    x_bins: BinSpec | None = None
    y_bins: BinSpec | None = None
    x_levels: tuple | None = None
    y_levels: tuple | None = None
    rank_by: str | None = None
    hover_metrics: tuple[str, ...] | str = ()
    max_categories: int = 20
    show_other: bool = True
    filters: tuple[Predicate, ...] = ()
    title: str | None = None
    customise: Callable | None = None
    style: PlotStyle | None = field(default=None, kw_only=True)
    x_axis: AxisStyle | None = field(default=None, kw_only=True)
    y_axis: AxisStyle | None = field(default=None, kw_only=True)
    secondary_y_axis: AxisStyle | None = field(default=None, kw_only=True)
    height: int | None = field(default=None, kw_only=True)
    heatmap_style: HeatmapStyle | None = field(default=None, kw_only=True)
    show_values: bool = field(default=False, kw_only=True)

    def __post_init__(self):
        validate_bin_axis(self.x, self.x_bins)
        validate_bin_axis(self.y, self.y_bins)
        if self.x == self.y:
            raise ValueError('Heatmap factors must be distinct')
        self.hover_metrics = _metric_names(self.hover_metrics)
        if self.rank_by is None and ((self.x_bins is None and self.x_levels is None) or
                                     (self.y_bins is None and self.y_levels is None)):
            raise ValueError('Automatic heatmap categories require an explicit rank_by metric')

    def data_requests(self, *, chart=True):
        return {'cells': operation('heatmap', self.x, self.y, self.z, hover_metrics=self.hover_metrics,
                                   x_bins=self.x_bins, y_bins=self.y_bins, x_levels=self.x_levels, y_levels=self.y_levels,
                                   rank_by=self.rank_by, max_categories=self.max_categories,
                                   show_other=self.show_other, filters=self.filters)}

    def prepare_data(self, results, metrics):
        return results['cells']

    def figure_from_data(self, frame, metrics):
        axes = []
        for axis in ('x', 'y'):
            entries = {row[f'{axis}_order']: (row[f'{axis}_category'], row[f'{axis}_is_other'])
                       for row in frame.to_dicts()}
            axes.append([(order, 'Other' if other else ('Missing' if category is None else category))
                         for order, (category, other) in sorted(entries.items())])
        xs, ys = axes
        rows = {(row['x_order'], row['y_order']): row for row in frame.to_dicts()}
        z, custom = [], []
        for y_order, y_label in ys:
            z_row, custom_row = [], []
            for x_order, x_label in xs:
                row = rows.get((x_order, y_order), {})
                z_row.append(row.get(self.z))
                custom_row.append([x_label, y_label] + [row.get(name) for name in self.hover_metrics])
            z.append(z_row)
            custom.append(custom_row)
        metric = metrics[self.z]
        hover = '%{customdata[0]} · %{customdata[1]}<br>' + metric.label + ': %{z' + (':' + metric.format if metric.format else '') + '}'
        for index, name in enumerate(self.hover_metrics, 2):
            m = metrics[name]
            hover += '<br>' + m.label + ': %{customdata[' + str(index) + ']' + (':' + m.format if m.format else '') + '}'
        figure = go.Figure()
        if frame.height:
            figure.add_heatmap(x=[f'x:{order}' for order, _ in xs], y=[f'y:{order}' for order, _ in ys],
                               z=z, customdata=custom, hovertemplate=hover + '<extra></extra>', hoverongaps=False,
                               colorbar=dict(title=metric.label, tickformat=metric.format),
                               meta=trace_meta('heatmap',metric=self.z,source=(self.x,self.y)))
        figure.update_xaxes(title=self.x, type='category', tickmode='array',
                            tickvals=[f'x:{order}' for order, _ in xs], ticktext=[label for _, label in xs])
        figure.update_yaxes(title=self.y, type='category', tickmode='array',
                            tickvals=[f'y:{order}' for order, _ in ys], ticktext=[label for _, label in ys])
        _layout(figure, self.title or self.name)
        return finish(self, figure, metrics)



@dataclass
class DoubleLiftPlot(BasePlot):
    supports_scopes = False
    name: str
    actual: str
    base_prediction: str
    candidate_prediction: str
    exposure: str | None = None
    ranking: str = 'ratio'
    buckets: int = 10
    filters: tuple[Predicate, ...] = ()
    title: str | None = None
    customise: Callable | None = None
    style: PlotStyle | None = field(default=None, kw_only=True)
    x_axis: AxisStyle | None = field(default=None, kw_only=True)
    y_axis: AxisStyle | None = field(default=None, kw_only=True)
    secondary_y_axis: AxisStyle | None = field(default=None, kw_only=True)
    height: int | None = field(default=None, kw_only=True)
    bar_labels: str | None = field(default=None, kw_only=True)
    bar_label_orientation: str = field(default="auto", kw_only=True)
    point_labels: bool = field(default=False, kw_only=True)

    def __post_init__(self):
        if self.ranking not in ('ratio', 'difference'):
            raise ValueError('Double lift ranking must be ratio or difference')
        if isinstance(self.buckets, bool) or not isinstance(self.buckets, int) or self.buckets < 1:
            raise ValueError('Double lift buckets must be a positive integer')

    def data_requests(self, *, chart=True):
        return {'lift': operation('double_lift', self.actual, self.base_prediction, self.candidate_prediction,
                                  exposure=self.exposure, ranking=self.ranking, buckets=self.buckets,
                                  filters=self.filters)}

    def prepare_data(self, results, metrics):
        return results['lift'].buckets

    def diagnostics(self, engine, filters=()):
        _, results, _ = ViewResults(engine).prepare(self, filters, chart=False)
        return results['lift'].diagnostics

    def figure_from_results(self, frame, results, metrics):
        return self.figure_from_data(frame, diagnostics=results['lift'].diagnostics)

    def figure_from_data(self, frame, metrics=None, *, diagnostics=None):
        figure = make_subplots(specs=[[{"secondary_y": True}]])
        context = frame.select('score_min', 'score_max', 'row_count', 'exposure').rows()
        exposure_label = 'Exposure' if self.exposure is not None else 'Rows'
        figure.add_trace(go.Bar(
            x=frame['bucket'], y=frame['exposure'], name=exposure_label,
            marker_color=neutral_color(), opacity=.65, customdata=context,
            meta=trace_meta('exposure',source=self.exposure),
            hovertemplate='Bucket %{x}<br>Score: %{customdata[0]}–%{customdata[1]}'
                '<br>Rows: %{customdata[2]}<br>Exposure: %{y}<extra>%{fullData.name}</extra>',
        ), secondary_y=False)
        for index, (column, label) in enumerate((('actual', self.actual), ('base_prediction', self.base_prediction),
                                                 ('candidate_prediction', self.candidate_prediction))):
            figure.add_trace(go.Scatter(
                x=frame['bucket'], y=frame[column], name=label, mode='lines+markers',
                line=dict(color=series_color(index)), customdata=context,
                meta=trace_meta('actual' if index==0 else 'prediction',source=label),
                hovertemplate='Bucket %{x}<br>Score: %{customdata[0]}–%{customdata[1]}'
                    '<br>Rows: %{customdata[2]}<br>Exposure: %{customdata[3]}'
                    '<br>Mean: %{y}<extra>%{fullData.name}</extra>',
            ), secondary_y=True)
        figure.update_xaxes(title='Exposure bucket', type='linear')
        figure.update_yaxes(title=exposure_label, rangemode='tozero', secondary_y=False)
        figure.update_yaxes(title='Exposure-weighted mean', secondary_y=True)
        figure.update_layout(meta=dict(diagnostics or {}))
        _layout(figure, self.title or self.name)
        return finish(self, figure, metrics)

    def render_from_results(self, frame, results, metrics, *, key=None):
        import streamlit as st
        super().render_from_results(frame, results, metrics, key=key)
        d = results['lift'].diagnostics
        st.caption(f"Eligible rows: {d['eligible_rows']:,} · Excluded rows: {d['excluded_rows']:,} · "
                   f"Eligible exposure: {d['eligible_exposure']:g} · "
                   f"Excluded known exposure: {d['excluded_known_exposure']:g} · "
                   f"Unknown/non-finite exposure rows: {d['unknown_exposure_rows']:,}")



@dataclass
class ROCPlot(BasePlot):
    name: str
    actual: str
    prediction: tuple[str, ...] | str
    weight: str | None = None
    filters: tuple[Predicate, ...] = ()
    title: str | None = None
    customise: Callable | None = None
    style: PlotStyle | None = field(default=None, kw_only=True)
    x_axis: AxisStyle | None = field(default=None, kw_only=True)
    y_axis: AxisStyle | None = field(default=None, kw_only=True)
    secondary_y_axis: AxisStyle | None = field(default=None, kw_only=True)
    height: int | None = field(default=None, kw_only=True)
    point_labels: bool = field(default=False, kw_only=True)
    supports_scopes = False

    def __post_init__(self):
        self.prediction = _metric_names(self.prediction,required=True)

    def data_requests(self, *, chart=True):
        return {'roc': operation('roc', self.actual, self.prediction, weight=self.weight, filters=self.filters)}

    def prepare_data(self, results, metrics):
        return results['roc'].curves

    def auc(self, engine, filters=()):
        _, results, _ = ViewResults(engine).prepare(self, filters, chart=False)
        return results['roc'].auc

    def diagnostics(self, engine, filters=()):
        _, results, _ = ViewResults(engine).prepare(self, filters, chart=False)
        return results['roc'].diagnostics

    def figure_from_results(self, frame, results, metrics):
        result = results['roc']
        return self.figure_from_data(frame, auc=result.auc, diagnostics=result.diagnostics)

    def figure_from_data(self, frame, metrics=None, *, auc=None, diagnostics=None):
        figure = go.Figure()
        areas = dict(auc.select('model','auc').iter_rows()) if auc is not None else {}
        for prediction in self.prediction:
            data = frame.filter(pl.col('model')==prediction)
            value = areas.get(prediction)
            label = prediction + (f' · AUC {value:.4f}' if value is not None else (' · AUC undefined' if auc is not None else ''))
            figure.add_scatter(x=data['fpr'],y=data['tpr'],mode='lines',name=label,
                line=dict(color=series_color(len(figure.data))),meta=trace_meta('roc',source=prediction),
                customdata=data.select('threshold','true_positive_weight','false_positive_weight').to_numpy(order='c'),
                hovertemplate='FPR %{x:.4f}<br>TPR %{y:.4f}<br>Threshold %{customdata[0]}<extra>%{fullData.name}</extra>')
        figure.add_scatter(x=[0,1],y=[0,1],mode='lines',name='Chance',line=dict(color=neutral_color(),dash='dash'),
                           meta=trace_meta('chance'))
        figure.update_xaxes(title='False positive rate',range=[0,1])
        figure.update_yaxes(title='True positive rate',range=[0,1])
        figure.update_layout(meta=dict(diagnostics=diagnostics or {}))
        _layout(figure,self.title or self.name)
        return finish(self, figure, metrics)

    def render_from_results(self, frame, results, metrics, *, key=None):
        super().render_from_results(frame, results, metrics, key=key)
        import streamlit as st
        for model, diagnostics in results['roc'].diagnostics.items():
            st.caption(f'{model}: {diagnostics["eligible_rows"]:,} eligible / '
                       f'{diagnostics["excluded_rows"]:,} excluded; eligible weight {diagnostics["eligible_weight"]:,.2f}. '
                       +(diagnostics['reason'] or ''))

