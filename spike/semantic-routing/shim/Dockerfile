# classify-shim: the gRPC -> HTTP seam in front of llm-d-sc.
#
# llm-d-sc speaks gRPC (classify.Classify, port 50051). Praxis http_callout
# speaks HTTP. This image is the translation, and nothing else.

FROM registry.access.redhat.com/ubi9/python-312:9.6

WORKDIR /opt/app-root/src

COPY requirements.txt .
# The UBI Python image runs inside a preconfigured virtualenv at /opt/app-root,
# so pip installs there directly; `--user` is rejected by that venv.
RUN pip install --no-cache-dir -r requirements.txt

COPY classify_pb2.py classify_pb2_grpc.py app.py ./

EXPOSE 8081

CMD ["python3", "app.py"]
