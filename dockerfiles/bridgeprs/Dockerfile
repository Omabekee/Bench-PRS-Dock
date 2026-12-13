# chiomab/bridgeprs - BridgePRS with every input pinned, so a rebuild gives the same software.
#   base image : ubuntu:jammy-20250530 by digest (the base of the published v1.6 image)
#   apt        : Ubuntu snapshot archive at 20250622 (the date the v1.6 apt layer was built)
#   Python     : requirements.txt, exact versions (== the published v1.6 image)
#   R packages : r-packages.lock, exact versions (== the published v1.6 image)
#   BridgePRS  : clivehoggart/BridgePRS at a fixed commit (the code in the published v1.6 image)
#   plink      : 1.9 release 20241013
# Test/example data is not kept in the image.

# Stage 1 only provides Ubuntu's CA bundle, so apt can verify TLS to the snapshot archive below.
FROM ubuntu:jammy-20250530@sha256:01a3ee0b5e413cefaaffc6abe68c9c37879ae3cced56a8e088b1649e5b269eee AS cacerts
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates

FROM ubuntu:jammy-20250530@sha256:01a3ee0b5e413cefaaffc6abe68c9c37879ae3cced56a8e088b1649e5b269eee
ARG BRIDGEPRS_COMMIT=bf3d2080a1cfbf122b9b3fa6b3c4deed02fd8334

# Metadata
LABEL maintainer="Chioma <chiomabonyido@gmail.com>"
LABEL bridgeprs.commit="${BRIDGEPRS_COMMIT}"

# Avoid tzdata prompt during install
ENV DEBIAN_FRONTEND=noninteractive

# System libraries + R 4.1.2, from the Ubuntu snapshot archive frozen at APT_SNAPSHOT
# (https verified with the stage-1 CA bundle, which is deleted afterwards).
ARG APT_SNAPSHOT=20250622T070000Z
COPY --from=cacerts /etc/ssl/certs/ca-certificates.crt /tmp/snapshot-ca.crt
RUN sed -i "s|http://archive.ubuntu.com/ubuntu/|https://snapshot.ubuntu.com/ubuntu/${APT_SNAPSHOT}/|; s|http://security.ubuntu.com/ubuntu/|https://snapshot.ubuntu.com/ubuntu/${APT_SNAPSHOT}/|" /etc/apt/sources.list \
    && apt-get -o Acquire::Check-Valid-Until=false -o Acquire::https::CAInfo=/tmp/snapshot-ca.crt update \
    && apt-get -o Acquire::https::CAInfo=/tmp/snapshot-ca.crt install -y \
    wget \
    unzip \
    libcurl4-openssl-dev \
    libssl-dev \
    libxml2-dev \
    libxt-dev \
    build-essential \
    python3 \
    python3-pip \
    r-base \
    file \
    && rm -rf /var/lib/apt/lists/* /tmp/snapshot-ca.crt \
    && wget https://s3.amazonaws.com/plink1-assets/plink_linux_x86_64_20241013.zip \
    && unzip plink_linux_x86_64_20241013.zip plink \
    && mv plink /usr/local/bin/ \
    && rm plink_linux_x86_64_20241013.zip

# Python dependencies at exact versions
COPY requirements.txt /tmp/requirements.txt
RUN pip3 install --no-deps -r /tmp/requirements.txt && rm /tmp/requirements.txt

# R dependencies at exact versions (dependencies first; nothing resolved at build time).
# remotes is only needed to install them, so it is removed again (v1.6 did not contain it).
COPY install_r_lock.R r-packages.lock /tmp/
RUN Rscript /tmp/install_r_lock.R /tmp/r-packages.lock \
    && Rscript -e 'remove.packages("remotes")' \
    && rm -rf /tmp/install_r_lock.R /tmp/r-packages.lock /tmp/Rtmp*

# Create a non-root user and workspace
RUN useradd -m user && \
    mkdir -p /BridgePRS && \
    chown -R user:user /BridgePRS

USER user

WORKDIR /BridgePRS

# BridgePRS at the pinned commit (example data and tests removed; the example run scripts are kept as usage docs)
RUN wget -O bridgeprs.zip https://github.com/clivehoggart/BridgePRS/archive/${BRIDGEPRS_COMMIT}.zip && \
    unzip bridgeprs.zip && \
    mv BridgePRS-${BRIDGEPRS_COMMIT}/* ./ && \
    rm -rf bridgeprs.zip BridgePRS-${BRIDGEPRS_COMMIT} ./data ./tests && \
    chmod +x bridgePRS

COPY --chmod=0755 bridgeprs-help.sh /usr/local/bin/bridgeprs-help
COPY goss.yaml /goss.yaml
ADD --chmod=0755 https://github.com/goss-org/goss/releases/download/v0.4.9/goss-linux-amd64 /usr/local/bin/goss
USER user
CMD ["bridgeprs-help"]
