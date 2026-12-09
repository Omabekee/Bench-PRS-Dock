# chiomab/prscsx - PRS-CSx with every input pinned, so a rebuild gives the same software.
#   base image : python:3.8-slim by digest (Python 3.8.20, Debian 12)
#   apt        : Debian snapshot archive at 20241025
#   packages   : requirements.txt, exact versions (== those in the published v1.3 image)
#   PRS-CSx    : getian107/PRScsx at a fixed commit (the code in the published v1.3 image)
#   plink      : 1.9 release 20241013
# Test/example data is not kept in the image.
FROM python:3.8-slim@sha256:1d52838af602b4b5a831beb13a0e4d073280665ea7be7f69ce2382f29c5a613f

LABEL maintainer="Chioma <chiomabonyido@gmail.com>"

ENV DEBIAN_FRONTEND=noninteractive
ARG PRSCSX_COMMIT=9a77968755e576d58aa43ed205b9d0f02eac6468
LABEL prscsx.commit="${PRSCSX_COMMIT}"

# apt reads the Debian snapshot archive frozen at APT_SNAPSHOT (the date the published image's apt layer was built).
ARG APT_SNAPSHOT=20241025T220000Z
RUN sed -i "s|URIs: http://deb.debian.org/debian-security|URIs: http://snapshot.debian.org/archive/debian-security/${APT_SNAPSHOT}|; s|URIs: http://deb.debian.org/debian$|URIs: http://snapshot.debian.org/archive/debian/${APT_SNAPSHOT}|" /etc/apt/sources.list.d/debian.sources
RUN apt-get -o Acquire::Check-Valid-Until=false update && apt-get install -y --no-install-recommends \
    wget \
    unzip \
    && rm -rf /var/lib/apt/lists/* \
    && wget https://s3.amazonaws.com/plink1-assets/plink_linux_x86_64_20241013.zip \
    && unzip plink_linux_x86_64_20241013.zip plink \
    && mv plink /usr/local/bin/ \
    && apt-get clean \
    && rm plink_linux_x86_64_20241013.zip

WORKDIR /PRS-CSx

COPY requirements.txt .

RUN pip install --no-cache-dir -r requirements.txt

RUN wget -O PRScsx.zip https://github.com/getian107/PRScsx/archive/${PRSCSX_COMMIT}.zip \
    && unzip PRScsx.zip \
    && mv PRScsx-${PRSCSX_COMMIT}/* ./ \
    && rm -rf PRScsx-${PRSCSX_COMMIT} PRScsx.zip ./test_data \
    && mkdir -p /PRS-CSx/out \
    && chmod +x /PRS-CSx/PRScsx.py

COPY --chmod=0755 prscsx-help.sh /usr/local/bin/prscsx-help
COPY goss.yaml /goss.yaml
ADD --chmod=0755 https://github.com/goss-org/goss/releases/download/v0.4.9/goss-linux-amd64 /usr/local/bin/goss
RUN useradd -m -u 1000 appuser
USER appuser
CMD ["prscsx-help"]
