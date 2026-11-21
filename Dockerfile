# syntax=docker/dockerfile:1
FROM mcr.microsoft.com/playwright/python:v1.62.0-noble@sha256:aa81288e738725378becba5b3e06cb0f3a7f012a610e87e8d767a090ea3f740d
ENV DEBIAN_FRONTEND=noninteractive PIP_BREAK_SYSTEM_PACKAGES=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /opt/epubcdr
RUN --mount=type=bind,source=.,target=/src,readonly --mount=type=secret,id=build_ca \
    set -eu; \
    if test -f /run/secrets/build_ca; then export SSL_CERT_FILE=/run/secrets/build_ca PIP_CERT=/run/secrets/build_ca; fi; \
    apt-get update -qq; \
    apt-get install -y --no-install-recommends openjdk-21-jdk-headless=21.0.13.1+2-1~24.04.1 libjpeg-turbo-progs=2.1.5-2ubuntu2; \
    rm -rf /var/lib/apt/lists/*; \
    cp -R /src/. .; \
    pip install --no-cache-dir --require-hashes -r locks/python-3.12-linux-x86_64.txt; \
    python tools/bootstrap.py /opt/epubcdr-tools; \
    chmod -R a+rX /opt/epubcdr /opt/epubcdr-tools; \
    pip install --no-deps --no-build-isolation .
ENTRYPOINT ["python","-B","-m","epubcdr"]
