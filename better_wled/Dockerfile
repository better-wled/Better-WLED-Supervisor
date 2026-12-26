FROM python:3.14-alpine
RUN pip install --no-cache-dir "aiohttp>=3.13,<4"
WORKDIR /app
COPY app.py index.html problem.html ./
COPY ui ./ui
ENV PYTHONUNBUFFERED=1
HEALTHCHECK --start-period=30s CMD wget -q -O /dev/null http://127.0.0.1:8099/ || exit 1
CMD ["python", "app.py"]
