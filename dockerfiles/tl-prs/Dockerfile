# chiomab/tl-prs - TL-PRS with every input pinned, so a rebuild gives the same software.
#   base image : ubuntu:jammy-20250714 by digest (the base of the published v1.3 image)
#   apt        : Ubuntu snapshot archive at 20250804 (the date the v1.3 apt layer was built)
#   R packages : r-packages.lock, exact versions (== the published v1.3 image), incl. lassosum and TLPRS at fixed commits
#   plink      : 1.9 release 20241013
# Test/example data is not kept in the image (only the plink binary is unpacked).

# Stage 1 only provides Ubuntu's CA bundle, so apt can verify TLS to the snapshot archive below.
FROM ubuntu:jammy-20250714@sha256:1ec65b2719518e27d4d25f104d93f9fac60dc437f81452302406825c46fcc9cb AS cacerts
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates

FROM ubuntu:jammy-20250714@sha256:1ec65b2719518e27d4d25f104d93f9fac60dc437f81452302406825c46fcc9cb
LABEL maintainer="Chioma <chiomabonyido@gmail.com>" \
      tlprs.commit="6c8d8905f91ce902f0cca8d5465f9952b0b3e274" \
      lassosum.commit="0e44b530c77e862f1b88f9e1fad88fdab44e7827"

# Avoid user interaction during build
ENV DEBIAN_FRONTEND=noninteractive

# System libraries + R 4.1.2, from the Ubuntu snapshot archive frozen at APT_SNAPSHOT
# (https verified with the stage-1 CA bundle, which is deleted afterwards).
ARG APT_SNAPSHOT=20250804T140000Z
COPY --from=cacerts /etc/ssl/certs/ca-certificates.crt /tmp/snapshot-ca.crt
RUN sed -i "s|http://archive.ubuntu.com/ubuntu/|https://snapshot.ubuntu.com/ubuntu/${APT_SNAPSHOT}/|; s|http://security.ubuntu.com/ubuntu/|https://snapshot.ubuntu.com/ubuntu/${APT_SNAPSHOT}/|" /etc/apt/sources.list \
    && apt-get -o Acquire::Check-Valid-Until=false -o Acquire::https::CAInfo=/tmp/snapshot-ca.crt update \
    && apt-get -o Acquire::https::CAInfo=/tmp/snapshot-ca.crt install -y \
    build-essential cmake wget unzip git gcc \
    libcurl4-openssl-dev libxml2-dev libfontconfig1-dev libfreetype6-dev \
    libharfbuzz-dev libfribidi-dev libssl-dev libudunits2-dev libgdal-dev \
    libproj-dev libxt-dev libv8-dev libpng-dev libjpeg-dev libtiff-dev \
    libgfortran5 python3 python3-pip r-base sudo curl \
    && apt-get clean && rm -rf /var/lib/apt/lists/* /tmp/snapshot-ca.crt \
    && wget https://s3.amazonaws.com/plink1-assets/plink_linux_x86_64_20241013.zip \
    && unzip plink_linux_x86_64_20241013.zip plink \
    && mv plink /usr/local/bin/ \
    && ln -s /usr/local/bin/plink /usr/local/bin/plink-1.9 \
    && rm plink_linux_x86_64_20241013.zip

# Set working directory
RUN useradd -m -d /TL-PRS user
WORKDIR /TL-PRS

# R packages at exact versions (dependencies first; nothing resolved at build time),
# lassosum and TLPRS at their commits
COPY install_r_lock.R r-packages.lock /tmp/
RUN Rscript /tmp/install_r_lock.R /tmp/r-packages.lock && rm -rf /tmp/install_r_lock.R /tmp/r-packages.lock /tmp/Rtmp*

# Use non-root user for safer runtime
RUN chown -R user:user /TL-PRS

COPY --chmod=0755 tl-prs-help.sh /usr/local/bin/tl-prs-help
COPY goss.yaml /goss.yaml
ADD --chmod=0755 https://github.com/goss-org/goss/releases/download/v0.4.9/goss-linux-amd64 /usr/local/bin/goss
COPY run_tlprs.R /usr/local/bin/run_tlprs.R
USER user
CMD ["tl-prs-help"]
