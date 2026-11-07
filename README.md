# Pricing portfolio PoC

Streamlit serves two Plotly comparisons: monthly earned premium versus plan, and incurred loss ratio versus target. BigQuery supplies synthetic actuals for Home, Motor and Travel from 2024 to 2026. The container ships a synthetic Parquet plan. DuckDB joins them on month and product line and computes the charts and KPI cards.

## Run locally

```sh
uv sync --locked
uv run --locked streamlit run main.py
uv run --locked python -m unittest discover -s tests
```

Open http://localhost:8501. With `BQ_TABLE` unset, the app uses deterministic local actuals and the same DuckDB join as the cloud version. Regenerate the bundled plan with `uv run --locked python fixtures.py`. Restart the app to see regenerated data immediately.

Optional container smoke test with Docker:

```sh
docker build -t pricing-poc .
docker run --rm -p 127.0.0.1:8080:8080 pricing-poc
```

Open http://localhost:8080. Cloud Run source deployment builds the same Dockerfile remotely, so local Docker is optional.

## 1. Set up Google Cloud on macOS

Install the CLI with Homebrew, then sign in with the Google identity you use for the sandbox. Open a new Terminal window if the command is unavailable immediately after installation. See the [Google Cloud Homebrew guide](https://docs.cloud.google.com/sdk/docs/downloads-homebrew).

```sh
brew install --cask gcloud-cli
gcloud --version
bq version
gcloud init
```

In Google Cloud Console, create or select a dedicated project in your personal organisation and link an active Cloud Billing account. Check **IAM & Admin → Manage resources** for the organisation and **Billing → My projects** for the billing link. A Google account alone is insufficient. Eligible Free Trial credits and Free Tier allowances can cover usage within their terms. Cloud Run, BigQuery, Cloud Build and Artifact Registry have separate usage limits. Set a small budget alert if desired. Budget alerts notify you about spend. [Free Program](https://docs.cloud.google.com/free/docs/free-cloud-features) · [Cloud Run pricing](https://cloud.google.com/run/pricing)

Create or identify a Google group in your organisation and add the test viewer. Keep a second organisation account outside that group for the denial check. If the project shows **No organisation**, follow Google's custom OAuth setup for that project before adding IAP viewers. [IAP setup](https://docs.cloud.google.com/run/docs/securing/identity-aware-proxy-cloud-run)

From this repository, set these values in the same shell you will use for deployment:

```sh
PROJECT_ID=replace-with-project-id
REGION=europe-west2
BQ_LOCATION=europe-west2
DATASET=pricing_poc
SERVICE=pricing-poc
PILOT_GROUP=replace-with-group-email
RUNTIME_SA="pricing-poc@${PROJECT_ID}.iam.gserviceaccount.com"

gcloud config set project "$PROJECT_ID"
gcloud billing projects describe "$PROJECT_ID"
gcloud services enable run.googleapis.com cloudbuild.googleapis.com \
  artifactregistry.googleapis.com bigquery.googleapis.com iap.googleapis.com \
  compute.googleapis.com iam.googleapis.com --project="$PROJECT_ID"
```

Confirm the billing command reports `billingEnabled: true`. If you need delegated permissions, see [source deployment IAM](https://docs.cloud.google.com/run/docs/deploying-source-code) and [IAP IAM](https://docs.cloud.google.com/run/docs/securing/identity-aware-proxy-cloud-run).

## 2. Seed BigQuery and configure identities

```sh
bq --project_id="$PROJECT_ID" --location="$BQ_LOCATION" mk --dataset "$PROJECT_ID:$DATASET"
sed "s/YOUR_PROJECT.YOUR_DATASET/${PROJECT_ID}.${DATASET}/g" data/seed_bigquery.sql |
  bq --project_id="$PROJECT_ID" --location="$BQ_LOCATION" query --use_legacy_sql=false

gcloud iam service-accounts create pricing-poc --project="$PROJECT_ID"
gcloud projects add-iam-policy-binding "$PROJECT_ID" \
  --member="serviceAccount:$RUNTIME_SA" --role=roles/bigquery.jobUser
bq --project_id="$PROJECT_ID" add-iam-policy-binding \
  --member="serviceAccount:$RUNTIME_SA" --role=roles/bigquery.dataViewer \
  "$PROJECT_ID:$DATASET.pricing_actuals"

BUILD_SA=$(gcloud builds get-default-service-account --project="$PROJECT_ID")
gcloud projects add-iam-policy-binding "$PROJECT_ID" \
  --member="serviceAccount:$BUILD_SA" --role=roles/run.builder
```

If your deployer is delegated, grant it Service Account User on the runtime service account. Allow time for IAM changes to propagate. Cloud Run supplies Application Default Credentials for the runtime service account. For an optional local live query, run `gcloud auth application-default login` and set `BQ_PROJECT`, `BQ_LOCATION`, and `BQ_TABLE` as below before running Streamlit. [Service identity](https://docs.cloud.google.com/run/docs/securing/service-identity)

## 3. Deploy and grant IAP access

```sh
gcloud run deploy "$SERVICE" --project="$PROJECT_ID" --region="$REGION" \
  --source=. --service-account="$RUNTIME_SA" --iap --no-allow-unauthenticated \
  --min=0 --max=1 --concurrency=10 --timeout=3600 --cpu=1 --memory=1Gi \
  --set-env-vars="BQ_PROJECT=$PROJECT_ID,BQ_LOCATION=$BQ_LOCATION,BQ_TABLE=$PROJECT_ID.$DATASET.pricing_actuals"

PROJECT_NUMBER=$(gcloud projects describe "$PROJECT_ID" --format='value(projectNumber)')
gcloud run services add-iam-policy-binding "$SERVICE" \
  --project="$PROJECT_ID" --region="$REGION" \
  --member="serviceAccount:service-${PROJECT_NUMBER}@gcp-sa-iap.iam.gserviceaccount.com" \
  --role=roles/run.invoker

gcloud iap web add-iam-policy-binding --project="$PROJECT_ID" \
  --region="$REGION" --resource-type=cloud-run --service="$SERVICE" \
  --member="group:$PILOT_GROUP" --role=roles/iap.httpsResourceAccessor

gcloud run services describe "$SERVICE" --project="$PROJECT_ID" --region="$REGION"
```

Confirm IAP is enabled and open the URL shown in the service details. If the first deployment reports a missing IAP service agent, enable IAP in the console or create its service identity with `gcloud beta services identity create --service=iap.googleapis.com --project="$PROJECT_ID"`, then retry. [Direct Cloud Run IAP](https://docs.cloud.google.com/run/docs/securing/identity-aware-proxy-cloud-run)

## 4. Verify and tear down

- In separate browser profiles, confirm the pilot viewer can change filters and the signed-in nonmember is denied.
- Select 2024, Home and Motor. For January, BigQuery should yield £52,800 earned premium and £27,400 incurred claims. The corresponding Parquet rows should total £55,200 planned premium, with target ratio `(23350 × 0.55 + 31850 × 0.59) / 55200`. Compare with the chart tooltips.
- Check Cloud Run logs for the BigQuery job ID and bytes billed. Resubmit the same filters within five minutes on the same instance and verify no new BigQuery job appears. The per-query on-demand cap is 1 GiB.
- Use three simultaneous browser sessions and disconnect one. Record initial load time, filter response time, and whether filters survive reconnect. WebSockets are subject to Cloud Run's request timeout and keep the instance active while connected. [Cloud Run WebSockets](https://docs.cloud.google.com/run/docs/triggering/websockets)

For a dedicated disposable project, deleting the project removes all its resources. For a shared sandbox, delete the Cloud Run service, the synthetic BigQuery table and its dataset if empty, and the pilot image versions in Artifact Registry. Remove the pilot runtime service account and its IAM bindings. Remove the build role only if it was added solely for this PoC.

For company rollout, hand off to the company platform team. Use its approved employee identity group, deployment environment, aggregate dataset and data-sharing policy. All IAP-authorised viewers in this design share the same data access.
