FROM python:3.13-slim
WORKDIR /app
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 TZ=Asia/Ho_Chi_Minh
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY etl ./etl
COPY sql ./sql
COPY tests ./tests
COPY data ./data
RUN useradd --no-create-home etl && mkdir inbox
USER etl
ENTRYPOINT ["python", "-m", "etl"]
CMD ["run"]
