# chiomab/sdprx - SDPRX with every input pinned, so a rebuild gives the same software.
#   base image : continuumio/miniconda3:25.1.1-2 by digest (the base of the published v1.1 image)
#   apt        : Debian snapshot archive at 20250425 (the date the published v1.1 apt layer was built)
#   conda      : explicit lock files with md5 (base env and sdprx_env == those in the published v1.1 image)
#   SDPRX      : eldronzhou/SDPRX at a fixed commit (the code in the published v1.1 image)
#   plink      : 1.9 release 20241013
# Test/example data is not kept in the image.
FROM continuumio/miniconda3:25.1.1-2@sha256:0c1494093f919a36ba4cf543abf5e2e426deb3e8aa61c9d4074bcc267d264fe5
ARG SDPRX_COMMIT=0c077cf5679d746aa353a5c80e334e9bc2051799

LABEL maintainer="Chioma <chiomabonyido@gmail.com>"
LABEL sdprx.commit="${SDPRX_COMMIT}"

# Set environment variable for non-interactive installation
ENV DEBIAN_FRONTEND=noninteractive

# Update and install essential system libraries and Python
ARG APT_SNAPSHOT=20250425T150000Z
RUN sed -i "s|URIs: http://deb.debian.org/debian-security|URIs: http://snapshot.debian.org/archive/debian-security/${APT_SNAPSHOT}|; s|URIs: http://deb.debian.org/debian$|URIs: http://snapshot.debian.org/archive/debian/${APT_SNAPSHOT}|" /etc/apt/sources.list.d/debian.sources
RUN apt-get -o Acquire::Check-Valid-Until=false update && apt-get install -y --no-install-recommends \
    wget \
    unzip \
    libcurl4-openssl-dev \
    libssl-dev \
    libffi-dev \
    build-essential \
    python3-dev \
    python3-pip \
    && apt-get clean && rm -rf /var/lib/apt/lists/*

# Download and install Plink
RUN wget https://s3.amazonaws.com/plink1-assets/plink_linux_x86_64_20241013.zip \
    && unzip plink_linux_x86_64_20241013.zip plink \
    && mv plink /usr/local/bin/ \
    && rm plink_linux_x86_64_20241013.zip

# Conda environments from explicit lock files (exact builds + md5): base (conda/mamba as in v1.1) and sdprx_env
# (Python 3.9.22, numpy 1.26.4, scipy 1.13.1, pandas 1.1.5, joblib 1.4.2).
COPY conda_base.lock.txt sdprx_env.lock.txt /tmp/
RUN conda install -y -n base --file /tmp/conda_base.lock.txt && \
    conda create -y -n sdprx_env --file /tmp/sdprx_env.lock.txt && \
    conda clean -afy && rm /tmp/conda_base.lock.txt /tmp/sdprx_env.lock.txt

# Add non-root user
RUN useradd -m -s /bin/bash user

# Make sure conda is initialized for bash and available in user shell
RUN echo ". /opt/conda/etc/profile.d/conda.sh" >> /home/user/.bashrc && \
    echo "conda activate sdprx_env" >> /home/user/.bashrc && \
    chown -R user:user /home/user

# Set working directory
WORKDIR /sdprx

# Download sdprx zipped file
RUN wget -O sdprx.zip https://github.com/eldronzhou/SDPRX/archive/${SDPRX_COMMIT}.zip \
    && unzip sdprx.zip \
    && mv SDPRX-${SDPRX_COMMIT}/* ./ \
    && rm -rf SDPRX-${SDPRX_COMMIT} sdprx.zip ./test

# Make Python script executable
RUN chmod +x SDPRX.py

# Adjust ownership and switch to non-root user
RUN chown -R user:user /sdprx
USER user

# Start interactive bash shell with env activated

COPY --chmod=0755 sdprx-help.sh /usr/local/bin/sdprx-help
COPY goss.yaml /goss.yaml
ADD --chmod=0755 https://github.com/goss-org/goss/releases/download/v0.4.9/goss-linux-amd64 /usr/local/bin/goss
USER user
CMD ["sdprx-help"]
