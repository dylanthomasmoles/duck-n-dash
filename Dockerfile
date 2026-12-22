FROM python:3.12-slim
COPY --from=ghcr.io/astral-sh/uv:0.9.21 /uv /usr/local/bin/uv
WORKDIR /app
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --locked --no-dev --no-install-project --group dashboard && useradd --create-home dashboard
COPY main.py pricing.py fixtures.py ./
COPY duckndash duckndash
COPY data/plan.parquet data/plan.parquet
COPY data/quotes.parquet data/quotes.parquet
USER dashboard
ENV PORT=8080
ENV STREAMLIT_RUNNER_FAST_RERUNS=false
EXPOSE 8080
CMD ["sh", "-c", "exec .venv/bin/streamlit run main.py --server.address=0.0.0.0 --server.port=\"$PORT\" --server.headless=true"]
