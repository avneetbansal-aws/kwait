# kwait with kubectl, for runners and clusters without Python.
# Build: docker build -t kwait --build-arg KWAIT_VERSION=0.1.4 .
FROM python:3.12-slim

ARG KWAIT_VERSION=0.1.4
ARG KUBECTL_VERSION=v1.35.0

RUN apt-get update \
    && apt-get install -y --no-install-recommends curl ca-certificates \
    && ARCH="$(dpkg --print-architecture)" \
    && curl -fsSLO "https://dl.k8s.io/release/${KUBECTL_VERSION}/bin/linux/${ARCH}/kubectl" \
    && curl -fsSLO "https://dl.k8s.io/release/${KUBECTL_VERSION}/bin/linux/${ARCH}/kubectl.sha256" \
    && echo "$(cat kubectl.sha256)  kubectl" | sha256sum --check \
    && install -m 0755 kubectl /usr/local/bin/kubectl \
    && rm kubectl kubectl.sha256 \
    && apt-get purge -y curl && apt-get autoremove -y \
    && rm -rf /var/lib/apt/lists/*

RUN pip install --no-cache-dir "kwait==${KWAIT_VERSION}"

RUN useradd --create-home --uid 10001 kwait
USER kwait
ENTRYPOINT ["kwait"]
