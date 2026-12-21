# chiomab/xpass - XPASS / XPASS+ with every input pinned, so a rebuild gives the same software.
#   base image : ubuntu:jammy-20250714 by digest (the base of the published v1.4 image)
#   apt        : Ubuntu snapshot archive at the dates the v1.4 apt layers were built
#   R packages : r-packages.lock, exact versions (== the published v1.4 image), incl. XPASS at a fixed commit
#   plink      : 1.9 release 20241013
#   LD blocks  : LDetect hg19 AFR/EUR/EAS (see LDBLOCKS_PROVENANCE.md). v1.2-v1.4 had a copy of EUR as AFR.
# Test/example data is not kept in the image.

# Stage 1 only provides Ubuntu's CA bundle, so apt can verify TLS to the snapshot archive below.
FROM ubuntu:jammy-20250714@sha256:1ec65b2719518e27d4d25f104d93f9fac60dc437f81452302406825c46fcc9cb AS cacerts
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates

FROM ubuntu:jammy-20250714@sha256:1ec65b2719518e27d4d25f104d93f9fac60dc437f81452302406825c46fcc9cb
LABEL maintainer="Chioma <chiomabonyido@gmail.com>" \
      org.opencontainers.image.version="v1.5" \
      xpass.commit="65877ffba60dce69e0a6aa31c2e61045bf36dc40" \
      ldblocks.AFR.source="https://bitbucket.org/nygcresearch/ldetect-data AFR/fourier_ls-all.bed" \
      ldblocks.AFR.commit="ac125e47bf7ff3e90be31f278a7b6a61daaba0dc" \
      ldblocks.AFR.sha256="538cbc7d33ef1238774bb313589906a1c81b5fb414d35fcd6269ab550887ffea" \
      ldblocks.build="hg19 (GRCh37), all populations" \
      ldblocks.license="MIT, Copyright (c) 2015 Tomaz Berisa"
ENV DEBIAN_FRONTEND=noninteractive

# System libraries + R 4.1.2, from the Ubuntu snapshot archive frozen at APT_SNAPSHOT
# (https verified with the stage-1 CA bundle, which is deleted afterwards).
ARG APT_SNAPSHOT=20250723T100000Z
COPY --from=cacerts /etc/ssl/certs/ca-certificates.crt /tmp/snapshot-ca.crt
RUN sed -i "s|http://archive.ubuntu.com/ubuntu/|https://snapshot.ubuntu.com/ubuntu/${APT_SNAPSHOT}/|; s|http://security.ubuntu.com/ubuntu/|https://snapshot.ubuntu.com/ubuntu/${APT_SNAPSHOT}/|" /etc/apt/sources.list \
    && apt-get -o Acquire::Check-Valid-Until=false -o Acquire::https::CAInfo=/tmp/snapshot-ca.crt update \
    && apt-get -o Acquire::https::CAInfo=/tmp/snapshot-ca.crt install -y \
    build-essential cmake wget unzip git gcc \
    libcurl4-openssl-dev libxml2-dev libfontconfig1-dev libfreetype6-dev \
    libharfbuzz-dev libfribidi-dev libssl-dev libudunits2-dev libgdal-dev \
    libproj-dev libxt-dev libv8-dev libpng-dev libjpeg-dev libtiff-dev \
    libgfortran5 r-base sudo curl \
    && apt-get clean && rm -rf /var/lib/apt/lists/* /tmp/snapshot-ca.crt

RUN useradd -m -d /xpass user
WORKDIR /xpass

# R packages at exact versions (dependencies first; nothing resolved at build time), XPASS at its commit
COPY install_r_lock.R r-packages.lock /tmp/
RUN Rscript /tmp/install_r_lock.R /tmp/r-packages.lock && rm -rf /tmp/install_r_lock.R /tmp/r-packages.lock /tmp/Rtmp*

# plink 1.9 (XPASS+ clumping); only the binary is unpacked
RUN wget https://s3.amazonaws.com/plink1-assets/plink_linux_x86_64_20241013.zip \
    && unzip plink_linux_x86_64_20241013.zip plink && mv plink /usr/local/bin/ \
    && rm plink_linux_x86_64_20241013.zip

# LDetect LD-block files (hg19) in the XPASS package extdata (block-wise posterior means; sd_method='LD_block')
RUN mkdir -p /usr/local/lib/R/site-library/XPASS/extdata
COPY --chmod=0644 AFR_fourier_ls-all.bed EUR_fourier_ls-all.bed EAS_fourier_ls-all.bed LDETECT_LICENSE.txt /usr/local/lib/R/site-library/XPASS/extdata/
RUN chown -R user:user /xpass

# Use OpenBLAS for BLAS/LAPACK (via update-alternatives; no R recompile), from the snapshot at the v1.4 layer date
ARG APT_SNAPSHOT_BLAS=20260622T020000Z
RUN sed -i "s|https://snapshot.ubuntu.com/ubuntu/[0-9TZ]*/|https://snapshot.ubuntu.com/ubuntu/${APT_SNAPSHOT_BLAS}/|" /etc/apt/sources.list \
    && apt-get -o Acquire::Check-Valid-Until=false update && apt-get install -y --no-install-recommends libopenblas0-pthread && \
    update-alternatives --set libblas.so.3-x86_64-linux-gnu /usr/lib/x86_64-linux-gnu/openblas-pthread/libblas.so.3 && \
    update-alternatives --set liblapack.so.3-x86_64-linux-gnu /usr/lib/x86_64-linux-gnu/openblas-pthread/liblapack.so.3 && \
    apt-get clean && rm -rf /var/lib/apt/lists/*

COPY --chmod=0755 xpass-help.sh /usr/local/bin/xpass-help
COPY goss.yaml /goss.yaml
ADD --chmod=0755 https://github.com/goss-org/goss/releases/download/v0.4.9/goss-linux-amd64 /usr/local/bin/goss
COPY run_xpass.R /usr/local/bin/run_xpass.R
USER user
CMD ["xpass-help"]
