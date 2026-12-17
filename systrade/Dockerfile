FROM python:3.12-slim
WORKDIR /app
COPY pyproject.toml ./
COPY src ./src
RUN pip install --no-cache-dir .
COPY app ./app
ENV PYTHONUNBUFFERED=1
ENTRYPOINT ["python", "app/trade.py"]
