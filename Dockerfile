FROM python:3.12-slim
WORKDIR /app
ENV PYTHONUNBUFFERED=1 MCP_PORT=8000
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY server.py bulky_fee.csv household_waste.csv ./
EXPOSE 8000
CMD ["python", "server.py"]
