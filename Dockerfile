# The always-on link (relay). See docs/always-on-link.md. No browser and no job-site passwords in here.
FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt gunicorn
COPY . .
ENV RELAY_MODE=yes PORT=8080 PYTHONUNBUFFERED=1
EXPOSE 8080
# one process: the to-do list and sign-in lockouts live in it
CMD ["gunicorn", "-w", "1", "--threads", "8", "-b", "0.0.0.0:8080", "--timeout", "120", "app:app"]
