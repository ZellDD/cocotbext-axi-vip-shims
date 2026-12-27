# Development environment:
#   Ubuntu 26.04
#       - Python 3.13
#           - packages (requirements.txt)
#       - Verilator
#
# Build the docker image:
#   docker build -t cocotbext-axi-vip-shims .
#
# Open a shell in the repo (same path as on the host, as CMake caches it):
#   docker run --rm -it --user "$(id -u):$(id -g)" -v "$PWD:$PWD" -w "$PWD" cocotbext-axi-vip-shims
FROM ubuntu:26.04

ARG PYTHON_VERSION=3.13
ARG VERILATOR_VERSION=5.054

ENV DEBIAN_FRONTEND=noninteractive

# Build tools for Verilator, its models and the DPI-C libraries
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        autoconf \
        bison \
        build-essential \
        ca-certificates \
        cmake \
        flex \
        git \
        help2man \
        libfl-dev \
        libfl2 \
        perl \
        python3 \
        software-properties-common \
        zlib1g-dev \
    && rm -rf /var/lib/apt/lists/*

# Ubuntu 26.04 ships Python 3.14; other versions come from the deadsnakes PPA.
# The -dev package has the shared libpython that cocotb needs.
RUN add-apt-repository -y ppa:deadsnakes/ppa \
    && apt-get update \
    && apt-get install -y --no-install-recommends \
        python${PYTHON_VERSION} \
        python${PYTHON_VERSION}-dev \
        python${PYTHON_VERSION}-venv \
    && rm -rf /var/lib/apt/lists/*

# Verilator from source: any release, without the leading "v"
RUN git clone --depth 1 --branch "v${VERILATOR_VERSION}" \
        https://github.com/verilator/verilator /tmp/verilator \
    && cd /tmp/verilator \
    && autoconf \
    && ./configure \
    && make -j"$(nproc)" \
    && make install \
    && rm -rf /tmp/verilator

# Ubuntu images ship a user "ubuntu" with UID 1000, so remove it
RUN userdel -r ubuntu 2>/dev/null || true

# Build with --build-arg UID=... --build-arg GID=... if yours aren't 1000
ARG UID=1000
ARG GID=1000
RUN groupadd -g "$GID" user && useradd -m -u "$UID" -g "$GID" -s /bin/bash user

# Everything from here on belongs to the user, not root
USER user

# The venv comes first on PATH, so python, pip and pytest are the 3.13 ones.
# Shell finds the python bin in userspace before the system python bin.
ENV VIRTUAL_ENV=/home/user/venv
ENV PATH=${VIRTUAL_ENV}/bin:${PATH}
COPY --chown=user:user requirements.txt /home/user/requirements.txt
RUN python${PYTHON_VERSION} -m venv "$VIRTUAL_ENV" \
    && pip install --no-cache-dir -r /home/user/requirements.txt

CMD ["bash"]
