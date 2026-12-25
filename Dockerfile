FROM mcr.microsoft.com/playwright/python:v1.49.0-jammy
ENV PYTHONUNBUFFERED=1
WORKDIR /app
COPY server.py /app/server.py
EXPOSE 8788
CMD ["python", "/app/server.py"]
