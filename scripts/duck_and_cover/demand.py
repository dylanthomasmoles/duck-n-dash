"""Actual training-only sklearn pipelines and held-out binary-product probabilities."""
import json
import os
import numpy as np
import joblib
from sklearn.compose import ColumnTransformer
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler, OneHotEncoder, OrdinalEncoder
from sklearn.linear_model import LogisticRegression
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.metrics import roc_auc_score, log_loss, brier_score_loss
from threadpoolctl import threadpool_limits
from .market import ORIGIN, CHANNELS
from .schemas import BREEDS, REGIONS, COVERS, EVALUATION, write

NUMERIC = ('duck_age_months','flock_size','mdd_applied','month_index','weekday','hour',
           'log_premium_bronze','log_premium_silver','log_premium_gold','silver_to_bronze',
           'gold_to_silver','log_offered_premium','offered_to_silver')
CATEGORICAL = ('breed','region','sex','channel','pricing_model','cover_level')
VOCABULARIES = dict(breed=BREEDS, region=REGIONS, sex=('Female','Male'), channel=CHANNELS,
                    pricing_model=('Balanced v1','Balanced v1 · A','Value v2 · B','Value v2 · rollout'), cover_level=COVERS)
FEATURES = NUMERIC + CATEGORICAL


def features(columns,prices):
    n=len(prices)
    timestamp=columns['quote_datetime']
    month=timestamp.astype('datetime64[M]').astype(int)-ORIGIN.astype('datetime64[M]').astype(int)
    X=np.empty((n*3,len(FEATURES)),dtype=np.float64)
    values=[columns['duck_age_months'], columns['flock_size'], columns['mdd_applied'], month,
            (timestamp.astype('datetime64[D]').astype(int)+3)%7,
            timestamp.astype('datetime64[h]').astype(int)%24,
            *[np.log(prices[:,i]/100) for i in range(3)],prices[:,1]/prices[:,0],prices[:,2]/prices[:,1]]
    for i,value in enumerate(values): X[:,i]=np.repeat(value,3)
    X[:,11]=np.log(prices.reshape(-1)/100)
    X[:,12]=prices.reshape(-1)/np.repeat(prices[:,1],3)
    for j,name in enumerate(CATEGORICAL[:-1],len(NUMERIC)):
        lookup={v:i for i,v in enumerate(VOCABULARIES[name])}
        X[:,j]=np.repeat(np.array([lookup[v] for v in columns[name]]),3)
    X[:,-1]=np.tile(np.arange(3),n)
    return X,month


def fit_and_evaluate(output,columns,prices,choice,seed):
    os.environ.setdefault('LOKY_MAX_CPU_COUNT','1')
    X,month=features(columns,prices)
    y=(np.tile(np.arange(3),len(prices))==np.repeat(choice,3)).astype(np.int32)
    split=np.repeat(np.where(month<12,'train',np.where(month<15,'validation','out_of_time_test')),3)
    train=split=='train'
    if len(np.unique(y[train]))!=2:
        raise ValueError('Training population needs both purchased and non-purchased product rows; increase trading rows')
    numeric=list(range(len(NUMERIC)))
    categorical=list(range(len(NUMERIC),len(FEATURES)))
    logistic=Pipeline([
        ('preprocess',ColumnTransformer([('numeric',StandardScaler(),numeric),
            ('categorical',OneHotEncoder(handle_unknown='ignore',sparse_output=False),categorical)])),
        ('classifier',LogisticRegression(C=1.,max_iter=400,tol=1e-4,solver='lbfgs',random_state=seed)),
    ])
    gbm=Pipeline([
        ('preprocess',ColumnTransformer([('numeric','passthrough',numeric),
            ('categorical',OrdinalEncoder(handle_unknown='use_encoded_value',unknown_value=np.nan),categorical)])),
        ('classifier',HistGradientBoostingClassifier(loss='log_loss',max_iter=80,max_leaf_nodes=15,
            learning_rate=.08,min_samples_leaf=40,l2_regularization=5.,max_bins=127,
            categorical_features=categorical,early_stopping=False,random_state=seed)),
    ])
    predictions={}
    with threadpool_limits(limits=1):
        for name,model in [('logistic',logistic),('gbm',gbm)]:
            print(f'Fitting {name} on {int(train.sum()):,} training product rows',flush=True)
            model.fit(X[train],y[train])
            probability=np.empty(len(X))
            for start in range(0,len(X),100_000):
                probability[start:start+100_000]=model.predict_proba(X[start:start+100_000])[:,1]
            predictions[name]=probability
            joblib.dump(model,output/f'model_{name}.joblib',compress=3)
    cover=np.tile(np.array(COVERS),len(prices))
    write(output/'demand_evaluation.parquet',EVALUATION,dict(quote_id=np.repeat(columns['quote_id'],3),
        cover_level=cover,evaluation_split=split,purchased=y,
        prediction_logistic=predictions['logistic'],prediction_gbm=predictions['gbm']))
    statistics=[]
    for model_name,probability in predictions.items():
        for name in ('train','validation','out_of_time_test'):
            for product in ('all',*COVERS):
                mask=(split==name)&((cover==product) if product!='all' else True)
                target=y[mask];p=probability[mask]
                statistics.append(dict(model=model_name,split=name,cover_level=product,rows=len(target),
                    observed_total=int(target.sum()),predicted_total=float(p.sum()),
                    purchase_rate=float(target.mean()) if len(target) else None,
                    roc_auc=float(roc_auc_score(target,p)) if len(np.unique(target))==2 else None,
                    log_loss=float(log_loss(target,p,labels=[0,1])) if len(target) else None,
                    brier_score=float(brier_score_loss(target,p)) if len(target) else None))
    (output/'model_evaluation.json').write_text(json.dumps(statistics,indent=2,allow_nan=False)+'\n')
    config=dict(feature_names=FEATURES,numeric_features=NUMERIC,categorical_features=CATEGORICAL,
        input_category_codes=VOCABULARIES,training_product_rows=int(train.sum()),
        train_end_exclusive='2026-01-01',validation_end_exclusive='2026-04-01',
        train_max_timestamp=str(columns['quote_datetime'][month<12].max()),
        preprocessing_fit_split='train',fit_uses_all_training_rows=True,thread_limit=1,
        training_numeric_means=logistic.named_steps['preprocess'].named_transformers_['numeric'].mean_.tolist(),
        fitted_category_codes=[v.tolist() for v in logistic.named_steps['preprocess'].named_transformers_['categorical'].categories_],
        logistic=dict(class_name='sklearn.linear_model.LogisticRegression',solver='lbfgs',C=1.,max_iter=400,tol=1e-4,
                      n_iter=logistic.named_steps['classifier'].n_iter_.tolist(),random_state=seed),
        gbm=dict(class_name='sklearn.ensemble.HistGradientBoostingClassifier',loss='log_loss',max_iter=80,
                 max_leaf_nodes=15,learning_rate=.08,min_samples_leaf=40,l2_regularization=5.,max_bins=127,
                 early_stopping=False,random_state=seed),
        limitation='Independent fitted binary probabilities are retained and may sum above 1; do not use them as coherent scenario choice probabilities.')
    (output/'model_configuration.json').write_text(json.dumps(config,indent=2,allow_nan=False)+'\n')
    return config
