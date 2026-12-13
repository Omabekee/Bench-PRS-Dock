# chiomab/prsice - PRSice-2 with every input pinned, so a rebuild gives the same software.
#   base image : rocker/r-ver:4.1.2 by digest (R 4.1.2, Ubuntu 20.04)
#   apt        : Ubuntu snapshot archive at 20261203 (the date the v1.2 apt layer was built)
#   R packages : r-packages.lock, exact versions
#   PRSice     : release 2.3.5
# Test/example data is not kept in the image.
FROM rocker/r-ver:4.1.2@sha256:6ae57bef96a03da4ce94c16d30458166213ec8423dd2eb820de7c818f9f825b1

ARG APT_SNAPSHOT=20261203T060000Z
RUN sed -i "s|http://archive.ubuntu.com/ubuntu/|https://snapshot.ubuntu.com/ubuntu/${APT_SNAPSHOT}/|; s|http://security.ubuntu.com/ubuntu/|https://snapshot.ubuntu.com/ubuntu/${APT_SNAPSHOT}/|" /etc/apt/sources.list \
    && apt-get -o Acquire::Check-Valid-Until=false update && apt-get install -y --no-install-recommends \
        wget unzip ca-certificates time && rm -rf /var/lib/apt/lists/*

# PRSice R dependencies, bundled at build time so nothing is fetched at runtime.
# PRSice.R loads: ggplot2, data.table, optparse, methods, tools, grDevices, RColorBrewer.
# If one is missing, PRSice.R's UsePackage() silently install.packages() it from CRAN
# into <--dir>/lib on first run (v1.1 fetched optparse this way).
# r-packages.lock pins every package to an exact version (the v1.1 site-library plus
# optparse 1.8.2, the version v1.1 fetched at runtime); each is installed with
# dependencies=FALSE in lock order, so CRAN changes cannot alter the image.
COPY r-packages.lock /tmp/r-packages.lock
RUN R -e "install.packages('remotes', repos='https://cloud.r-project.org')" \
 && Rscript -e "lk <- grep('^[^#]', readLines('/tmp/r-packages.lock'), value=TRUE); for (x in strsplit(lk, '@')) remotes::install_version(x[1], version=x[2], repos='https://cloud.r-project.org', dependencies=FALSE, upgrade='never'); for (x in strsplit(lk, '@')) if (packageVersion(x[1]) != package_version(x[2])) stop('version mismatch: ', x[1])" \
 && R -e "remove.packages('remotes')" \
 && Rscript -e "pk <- c('ggplot2','data.table','optparse','methods','tools','grDevices','RColorBrewer'); for (p in pk) suppressMessages(library(p, character.only=TRUE)); cat('all PRSice.R packages load\n')" \
 && rm /tmp/r-packages.lock

# PRSice-2 release (binary + R wrapper). The zip stores them owner-only executable (root);
# chmod 0755 so the non-root user can run both the /opt copy and the /usr/local/bin copy.
WORKDIR /opt/prsice
RUN wget -q https://github.com/choishingwan/PRSice/releases/download/2.3.5/PRSice_linux.zip -O PRSice_linux.zip \
    && unzip -oq PRSice_linux.zip \
    && chmod 0755 PRSice_linux PRSice.R \
    && cp PRSice_linux /usr/local/bin/PRSice \
    && cp PRSice.R   /usr/local/bin/PRSice.R \
    && rm -f PRSice_linux.zip TOY_*


COPY --chmod=0755 prsice-help.sh /usr/local/bin/prsice-help
COPY goss.yaml /goss.yaml
ADD --chmod=0755 https://github.com/goss-org/goss/releases/download/v0.4.9/goss-linux-amd64 /usr/local/bin/goss
RUN useradd -m -u 1000 appuser
USER appuser
CMD ["prsice-help"]
