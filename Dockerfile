# kwait with kubectl, for runners and clusters without Python.
# Build from the repository root: docker build -t kwait .
# The image is built from this source tree, so its kwait version always matches the tag it was built from.
# Only linux/amd64 is built and tested.

# python:3.12-slim, pinned by digest. Update the digest and the tag together.
ARG PYTHON_IMAGE=python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016

FROM ${PYTHON_IMAGE} AS build
ARG KUBECTL_VERSION=v1.35.12
ARG KUBECTL_SHA256_AMD64=8f92535a14b567adbda5b48f8192105ad42f53027d9b5f9edb869451809917e6
RUN apt-get update \
    && apt-get install -y --no-install-recommends curl ca-certificates \
    && test "$(dpkg --print-architecture)" = "amd64" \
    && curl -fsSLo /kubectl "https://dl.k8s.io/release/${KUBECTL_VERSION}/bin/linux/amd64/kubectl" \
    && echo "${KUBECTL_SHA256_AMD64}  /kubectl" | sha256sum --check \
    && chmod 0755 /kubectl
COPY pyproject.toml README.md LICENSE /src/
COPY src /src/src
RUN pip wheel --no-cache-dir --no-deps --wheel-dir /wheels /src

FROM ${PYTHON_IMAGE}
LABEL org.opencontainers.image.source="https://github.com/avneetbansal-aws/kwait" \
      org.opencontainers.image.description="Wait until a Kubernetes resource is ready, and say why when it is not." \
      org.opencontainers.image.licenses="MIT"
# Debian security updates. Remove once the base digest carries the fixes (issue #50).
RUN apt-get update \
    && apt-get upgrade -y --no-install-recommends \
    && apt-get clean \
    && rm -rf /var/lib/apt/lists/*
COPY --from=build /kubectl /usr/local/bin/kubectl
RUN --mount=type=bind,from=build,source=/wheels,target=/wheels \
    pip install --no-cache-dir --no-index --find-links /wheels kwait \
    && useradd --create-home --uid 10001 kwait
USER 10001
ENTRYPOINT ["kwait"]
