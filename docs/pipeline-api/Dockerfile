FROM registry.access.redhat.com/ubi9/python-312:9.6
WORKDIR /app
COPY app.py .
RUN pip install --no-cache-dir flask gunicorn pyyaml
EXPOSE 8080
CMD ["gunicorn", "-w", "2", "-b", "0.0.0.0:8080", "app:app"]
