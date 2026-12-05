from dataclasses import replace
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import polars as pl
from polars.testing import assert_frame_equal
from streamlit.testing.v1 import AppTest

import duckndash as d


def independent_auc(actual,score,weight):
    positive=[(s,w) for a,s,w in zip(actual,score,weight) if a==1 and s is not None and w is not None and w>0]
    negative=[(s,w) for a,s,w in zip(actual,score,weight) if a==0 and s is not None and w is not None and w>0]
    total=sum(w for _,w in positive)*sum(w for _,w in negative)
    return sum(wp*wn*((sp>sn)+.5*(sp==sn)) for sp,wp in positive for sn,wn in negative)/total


class ROCTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.path=Path(self.temp.name)/'facts.parquet'

    def tearDown(self): self.temp.cleanup()

    def write(self, actual, score, weight=None, **extra):
        self.actual=actual;self.score=score;self.weight=weight or [1.]*len(actual)
        pl.DataFrame({'actual':actual,'score':score,'weight':self.weight,**extra},
                     schema_overrides={'actual':pl.Float64,'score':pl.Float64,'weight':pl.Float64}).write_parquet(self.path)
        return d.Dataset(str(self.path))

    def test_perfect_reversed_ties_and_constant_exact_endpoints(self):
        for scores,expected in (([.1,.2,.8,.9],1.),([.9,.8,.2,.1],0.),([.5]*4,.5),([.1,.5,.5,.9],.875)):
            with self.subTest(scores=scores):
                with d.DuckDBEngine(self.write([0,0,1,1],scores)) as e:
                    r=e.roc('actual','score')
                    self.assertEqual(r.auc['auc'][0],expected)
                    self.assertEqual(r.curves.height,len(set(scores))+1)
                    self.assertEqual(r.curves['threshold'][0],float('inf'))
                    self.assertEqual((r.curves['fpr'][0],r.curves['tpr'][0]),(0.,0.))
                    self.assertEqual((r.curves['fpr'][-1],r.curves['tpr'][-1]),(1.,1.))
                    self.assertEqual(r.auc['auc'][0],independent_auc(self.actual,self.score,self.weight))

    def test_weights_null_pairs_zero_weights_and_per_model_eligibility(self):
        ds=self.write([0,1,0,1,None,1],[.2,.8,.8,None,.4,.1],[2,3,4,5,6,0],second=[.2,.8,None,.7,.4,.1])
        with d.DuckDBEngine(ds) as e:
            r=e.roc('actual',('score','second'),weight='weight')
            self.assertAlmostEqual(r.auc['auc'][0],independent_auc(self.actual,self.score,self.weight))
            self.assertEqual(r.diagnostics['score']['eligible_rows'],3)
            self.assertEqual(r.diagnostics['score']['eligible_weight'],9.)
            self.assertEqual(r.diagnostics['score']['excluded_known_weight'],11.)
            self.assertEqual(r.diagnostics['score']['total_known_weight'],20.)
            self.assertEqual(r.diagnostics['score']['excluded_rows'],3)
            self.assertEqual(r.diagnostics['score']['zero_weight_rows'],1)
            self.assertEqual(r.diagnostics['second']['eligible_weight'],10.)
            self.assertEqual(r.diagnostics['score']['null_pair_rows'],2)
            r.diagnostics['score']['eligible_rows']=-1
            self.assertEqual(e.roc('actual',('score','second'),weight='weight').diagnostics['score']['eligible_rows'],3)

    def test_single_class_empty_and_zero_weight_are_explanatory(self):
        for actual,score,weights in (([1,1],[.2,.7],[1,1]),([0,0],[.3,.8],[1,1]),([0,1],[.3,.8],[0,0])):
            with d.DuckDBEngine(self.write(actual,score,weights)) as e:
                r=e.roc('actual','score',weight='weight')
                self.assertIsNone(r.auc['auc'][0]);self.assertEqual(r.curves.height,0)
                self.assertIn('undefined',r.diagnostics['score']['reason'])
                fig=d.ROCPlot('ROC','actual','score',weight='weight').figure(e)
                self.assertIn('undefined',fig.data[0].name)
                empty=e.roc('actual','score',filters=(d.Predicate('actual','eq',9),))
                self.assertEqual(empty.diagnostics['score']['eligible_rows'],0)

    def test_invalid_non_null_values_raise_clearly(self):
        cases=(([0,2],[.1,.9],[1,1],'binary'),([0,float('inf')],[.1,.9],[1,1],'binary'),
               ([0,1],[.1,1.2],[1,1],'probabilities'),([0,1],[.1,float('nan')],[1,1],'probabilities'),
               ([0,1],[.1,.9],[1,-1],'weights'),([0,1],[.1,.9],[1,float('inf')],'weights'))
        for a,p,w,message in cases:
            with self.subTest(message=message), d.DuckDBEngine(self.write(a,p,w)) as e:
                with self.assertRaisesRegex(ValueError,message): e.roc('actual','score',weight='weight')

    def test_filters_stages_scopes_and_prepared_plot_tables(self):
        ds=self.write([0,1,0,1],[.1,.8,.3,.9],group=['A','A','B','B'])
        ds=replace(ds,columns=(d.Column('copy','score'),),post_filter_columns=(d.Column('relative','copy / MAX(copy) OVER ()'),))
        plot=d.ROCPlot('ROC','actual',('copy','relative'),filters=(d.Predicate('group','eq','A'),),
                       customise=lambda f: f.update_layout(title='Author'))
        with d.DuckDBEngine(ds) as e:
            r=e.roc('actual',('copy','relative'),filters=plot.filters)
            self.assertEqual(r.diagnostics['copy']['eligible_rows'],2)
            self.assertEqual(r.auc['auc'].to_list(),[1.,1.])
            self.assertEqual(r.curves.filter(pl.col('model')=='relative')['threshold'].to_list(),[float('inf'),1.,.125])
            assert_frame_equal(d.DataTable.from_plot('thresholds',plot).data(e),r.curves)
            with patch.object(e,'roc',side_effect=AssertionError('Prepared figure queried')):
                figure = plot.figure_from_data(r.curves, auc=r.auc)
                self.assertEqual(figure.layout.title.text, 'Author')
                expected = r.curves.filter(pl.col('model') == 'relative').select(
                    'threshold', 'true_positive_weight', 'false_positive_weight')
                self.assertEqual(figure.data[1].customdata.tolist(), expected.to_numpy().tolist())
            with self.assertRaisesRegex(ValueError,'scoped'):
                e.roc('actual','score',filters=(d.Predicate('group','eq','A',scope='s'),))

    def test_random_weighted_auc_independently(self):
        import numpy as np
        rng=np.random.default_rng(7)
        actual=rng.integers(0,2,100).tolist();score=(rng.integers(0,6,100)/5).tolist();weight=rng.uniform(.1,3,100).tolist()
        with d.DuckDBEngine(self.write(actual,score,weight)) as e:
            self.assertAlmostEqual(e.roc('actual','score',weight='weight').auc['auc'][0],independent_auc(actual,score,weight),places=12)

    def test_roc_dashboard_grid_and_hidden_suppression(self):
        ds=self.write([0,0,1,1],[.1,.2,.8,.9])
        code=f"""
import duckndash as d
d.Dashboard('ROC',d.Dataset({str(self.path)!r}),(),
    plots=(d.PlotGroup('models',d.ROCPlot('ROC','actual','score')),)).render()
"""
        app=AppTest.from_string(code).run()
        self.assertFalse(app.exception);self.assertEqual(len(app.get('plotly_chart')),1)
        with patch.object(d.DuckDBEngine,'roc',side_effect=AssertionError('Hidden ROC queried')):
            app.multiselect(key='ROC:plots').set_value([]).run()
        self.assertFalse(app.exception)
        app.session_state['dashboard:ROC:engine'][1].close()


if __name__=='__main__': unittest.main()
