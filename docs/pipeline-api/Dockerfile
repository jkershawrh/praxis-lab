FROM registry.access.redhat.com/ubi9/python-312:9.6
WORKDIR /app
COPY app.py .
RUN pip install --no-cache-dir flask gunicorn pyyaml && \
    dnf install -y git helm 2>/dev/null || yum install -y git 2>/dev/null || microdnf install -y git 2>/dev/null || true
# gh CLI (optional, fallback to git push with token)
RUN curl -fsSL https://cli.github.com/packages/rpm/gh-cli.repo -o /etc/yum.repos.d/gh-cli.repo 2>/dev/null || true
RUN dnf install -y gh 2>/dev/null || yum install -y gh 2>/dev/null || true
EXPOSE 8080
CMD ["gunicorn", "-w", "1", "-b", "0.0.0.0:8080", "app:app", "--timeout", "120"]
