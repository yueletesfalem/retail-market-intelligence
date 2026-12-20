FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PIP_NO_CACHE_DIR=1 HOME=/tmp
WORKDIR /srv/retail
COPY requirements.txt .
RUN pip install --no-compile -r requirements.txt && groupadd -r retail && useradd -r -g retail retail
COPY --chown=retail:retail . .
USER retail
EXPOSE 8501
CMD ["streamlit","run","app.py","--server.address=0.0.0.0","--server.port=8501","--server.headless=true"]
