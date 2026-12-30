# The web app for the online version. See docs/online.md.
FROM python:3.14.2-slim
WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt waitress==3.0.2
COPY app app
COPY online.py .
USER nobody
CMD ["python", "online.py"]
