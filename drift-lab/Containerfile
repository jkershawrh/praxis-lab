ARG PY_BASE=registry.access.redhat.com/ubi9/python-312:9.6

FROM ${PY_BASE} AS drift-canary
WORKDIR /app
COPY src/drift-canary/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY src/drift-canary/ ./
USER 1001
EXPOSE 8080
CMD ["python3", "-u", "server.py"]

FROM ${PY_BASE} AS semantic-routing
WORKDIR /app
COPY src/semantic-routing/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY src/semantic-routing/ ./
USER 1001
EXPOSE 8080
CMD ["python3", "-u", "server.py"]

FROM ${PY_BASE} AS frontend
WORKDIR /app
COPY frontend/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY frontend/app.py ./
USER 1001
EXPOSE 7860
ENV GRADIO_SERVER_NAME=0.0.0.0 GRADIO_SERVER_PORT=7860
CMD ["python3", "app.py"]
