FROM mcr.microsoft.com/playwright/python:v1.49.0-jammy
ENV PYTHONUNBUFFERED=1 PLAYWRIGHT_BROWSERS_PATH=/ms-playwright
RUN python -m pip install --no-cache-dir playwright==1.49.1 opencv-python-headless
WORKDIR /app
COPY server.py /app/server.py
EXPOSE 8788
CMD ["python", "/app/server.py"]
