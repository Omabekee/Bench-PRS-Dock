# chiomab/jointprs - JointPRS with every input pinned, so a rebuild gives the same software.
#   base image : python:3.8-slim by digest (Python 3.8.20, Debian 12)
#   apt        : Debian snapshot archive at 20260629
#   packages   : exact versions (== those in the published v1.1 image)
#   JointPRS   : LeqiXu/JointPRS at a fixed commit (the code in the published v1.1 image)
#   plink2     : alpha6 build 20250129
# Test/example data is not kept in the image.
FROM python:3.8-slim@sha256:1d52838af602b4b5a831beb13a0e4d073280665ea7be7f69ce2382f29c5a613f
ARG JOINTPRS_COMMIT=b9a511dad0f79555201382312a5deda6cbe76c36
LABEL jointprs.commit="${JOINTPRS_COMMIT}"

# apt reads the Debian snapshot archive frozen at APT_SNAPSHOT (the date the published image's apt layer was built).
ARG APT_SNAPSHOT=20260629T170000Z
RUN sed -i "s|URIs: http://deb.debian.org/debian-security|URIs: http://snapshot.debian.org/archive/debian-security/${APT_SNAPSHOT}|; s|URIs: http://deb.debian.org/debian$|URIs: http://snapshot.debian.org/archive/debian/${APT_SNAPSHOT}|" /etc/apt/sources.list.d/debian.sources
RUN apt-get -o Acquire::Check-Valid-Until=false update && apt-get install -y --no-install-recommends \
      gcc g++ make wget unzip git ca-certificates time \
  && rm -rf /var/lib/apt/lists/*

# plink2 (unzip properly)
RUN wget -q https://s3.amazonaws.com/plink2-assets/alpha6/plink2_linux_x86_64_20250129.zip -O /tmp/plink2.zip \
  && unzip -o /tmp/plink2.zip -d /usr/local/bin/ \
  && chmod +x /usr/local/bin/plink2 \
  && rm /tmp/plink2.zip

# Python deps (scipy<1.12 for legacy numpy aliases used by JointPRS/PRScsx code)
RUN pip install --no-cache-dir Cython==3.2.6 h5py==3.11.0 numpy==1.24.4 scipy==1.10.1 setuptools==57.5.0

# Clone at the pinned commit + build JointPRS cython extension
RUN git clone https://github.com/LeqiXu/JointPRS.git /jointprs \
  && cd /jointprs \
  && git checkout -q ${JOINTPRS_COMMIT} \
  && rm -rf example_data \
  && python setup.py build_ext --inplace

WORKDIR /jointprs

COPY --chmod=0755 jointprs-help.sh /usr/local/bin/jointprs-help
COPY goss.yaml /goss.yaml
ADD --chmod=0755 https://github.com/goss-org/goss/releases/download/v0.4.9/goss-linux-amd64 /usr/local/bin/goss
RUN useradd -m -u 1000 appuser
USER appuser
CMD ["jointprs-help"]
