FROM python:3.12-alpine

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

ARG APP_RELEASE=dev
ENV APP_RELEASE=$APP_RELEASE

COPY app.py .

EXPOSE 8000
CMD ["python", "-u", "app.py"]