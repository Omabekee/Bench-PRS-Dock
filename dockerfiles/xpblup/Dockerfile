# chiomab/xpblup - XP-BLUP with every input pinned, so a rebuild gives the same software.
#   base image : ubuntu:jammy-20250404 by digest (the base of the published v1.1 image)
#   apt        : Ubuntu snapshot archive at 2025-04-24 (the date the v1.1 apt layer was built)
#   XP-BLUP    : tanglab/XP-BLUP at a fixed commit (the code in the published v1.1 image)
#   plink      : 1.9 release 20241013;  GCTA : 1.94.4
# Test/example data is not kept in the image (only the plink and gcta64 binaries are unpacked).
# Stage 1 only provides Ubuntu's CA bundle, so apt can verify TLS to the snapshot archive below.
FROM ubuntu:jammy-20250404@sha256:d80997daaa3811b175119350d84305e1ec9129e1799bba0bd1e3120da3ff52c3 AS cacerts
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates

FROM ubuntu:jammy-20250404@sha256:d80997daaa3811b175119350d84305e1ec9129e1799bba0bd1e3120da3ff52c3
ARG XPBLUP_COMMIT=1e61724bed4b16f0a2287a18bcc03c4bd6b5e58f

LABEL maintainer="Chioma <chiomabonyido@gmail.com>"
LABEL xpblup.commit="${XPBLUP_COMMIT}"

# Set environment variable for non-interactive installation
ENV DEBIAN_FRONTEND=noninteractive

# Update system and install necessary dependencies.
# apt reads the Ubuntu snapshot archive frozen at APT_SNAPSHOT (the date the published v1.1 apt layer was
# built), over https verified with the stage-1 CA bundle, which is deleted afterwards.
ARG APT_SNAPSHOT=20250424T180000Z
COPY --from=cacerts /etc/ssl/certs/ca-certificates.crt /tmp/snapshot-ca.crt
RUN sed -i "s|http://archive.ubuntu.com/ubuntu/|https://snapshot.ubuntu.com/ubuntu/${APT_SNAPSHOT}/|; s|http://security.ubuntu.com/ubuntu/|https://snapshot.ubuntu.com/ubuntu/${APT_SNAPSHOT}/|" /etc/apt/sources.list \
    && apt-get -o Acquire::Check-Valid-Until=false -o Acquire::https::CAInfo=/tmp/snapshot-ca.crt update \
    && apt-get -o Acquire::https::CAInfo=/tmp/snapshot-ca.crt install -y \
    wget \
    unzip \
    sudo \
    && rm -rf /var/lib/apt/lists/* /tmp/snapshot-ca.crt

# Set working directory
RUN useradd -m -d /xpblup user
WORKDIR /xpblup

# Download and install Plink
RUN wget https://s3.amazonaws.com/plink1-assets/plink_linux_x86_64_20241013.zip \
    && unzip plink_linux_x86_64_20241013.zip plink \
    && mv plink /usr/local/bin/ \
    && rm plink_linux_x86_64_20241013.zip

# Download and install GCTA
RUN wget https://yanglab.westlake.edu.cn/software/gcta/bin/gcta-1.94.4-linux-kernel-3-x86_64.zip \
    && unzip gcta-1.94.4-linux-kernel-3-x86_64.zip \
    && mv gcta-1.94.4-linux-kernel-3-x86_64/gcta64 /usr/local/bin/ \
    && rm -rf gcta-1.94.4-linux-kernel-3-x86_64.zip gcta-1.94.4-linux-kernel-3-x86_64 __MACOSX

# Download XP-BLUP
RUN wget -O xp-blup.zip https://github.com/tanglab/XP-BLUP/archive/${XPBLUP_COMMIT}.zip \
    && unzip xp-blup.zip \
    && mv XP-BLUP-${XPBLUP_COMMIT}/* ./ \
    && rm -rf xp-blup.zip XP-BLUP-${XPBLUP_COMMIT} example_data

# Make bash script executable
RUN chmod +x xpblup.sh

# Adjust ownership and switch to non-root user
RUN chown -R user:user /xpblup
USER user

# Default command to start a bash shell

COPY --chmod=0755 xpblup-help.sh /usr/local/bin/xpblup-help
COPY goss.yaml /goss.yaml
ADD --chmod=0755 https://github.com/goss-org/goss/releases/download/v0.4.9/goss-linux-amd64 /usr/local/bin/goss
USER user
CMD ["xpblup-help"]
