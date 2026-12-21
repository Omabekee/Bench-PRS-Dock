# Install R packages listed in a lock file at exact versions, in the order given (dependencies first).
# Lines: "pkg@version" (CRAN, incl. archived versions) or "github:user/repo@commit". '#' lines are comments.
# Nothing is resolved at build time: dependencies=FALSE everywhere, then every version is checked.
# Each package is installed in a child R process and checked against its pinned version/commit right away.
# A failed install is retried (same pinned version/commit, up to 3 attempts, 30 s apart) ONLY when its
# output shows a network error (or one of the two remotes messages that a failed download produces);
# any other failure, or 3 failed attempts, stops the build.
args <- commandArgs(trailingOnly = TRUE); lock <- args[1]; cran <- "https://cloud.r-project.org"
tries <- 3L; wait <- 30
net_re <- paste("Timeout was reached", "Resolving timed out", "Could not resolve", "Couldn't resolve",
                "Failed to connect", "Couldn't connect", "Connection timed out", "Connection reset",
                "Connection refused", "Recv failure", "SSL connect error", "cannot open URL",
                # remotes 2.5.0 hides a failed CRAN index/archive download behind these two messages
                "is invalid for package", "couldn't find package", sep = "|")
lk <- grep("^[^#[:space:]]", readLines(lock), value = TRUE)
rv <- sub(".*@", "", grep("^remotes@", lk, value = TRUE))
if (!length(rv)) stop("lock must pin remotes")

# Bootstrap remotes at its pinned version (current CRAN path, then the Archive path).
src <- c(sprintf("%s/src/contrib/remotes_%s.tar.gz", cran, rv), sprintf("%s/src/contrib/Archive/remotes/remotes_%s.tar.gz", cran, rv))
tf <- tempfile(fileext = ".tar.gz"); ok <- FALSE
for (a in seq_len(tries)) {
  for (u in src) if (!inherits(try(download.file(u, tf, quiet = TRUE), silent = TRUE), "try-error")) { ok <- TRUE; break }
  if (ok) { cat(sprintf("remotes: downloaded on attempt %d/%d\n", a, tries)); break }
  if (a < tries) { cat(sprintf("remotes: download failed on attempt %d/%d, retrying in %d s\n", a, tries, wait)); Sys.sleep(wait) }
}
if (!ok) stop("cannot download remotes ", rv, " after ", tries, " attempts")
install.packages(tf, repos = NULL, type = "source")

# TRUE only if the package is installed at exactly the pinned version (CRAN) or commit (GitHub).
pinned_ok <- function(x) {
  if (startsWith(x, "github:")) {
    r <- sub("^github:", "", x); pkg <- sub("@.*", "", sub(".*/", "", r)); sha <- sub(".*@", "", r)
    d <- suppressWarnings(packageDescription(pkg))
    is.list(d) && identical(d$RemoteSha, sha)
  } else {
    p <- strsplit(x, "@")[[1]]
    d <- suppressWarnings(packageDescription(p[1]))
    is.list(d) && package_version(d$Version) == package_version(p[2])
  }
}

rscript <- file.path(R.home("bin"), "Rscript")
for (x in lk) {
  if (startsWith(x, "github:")) {
    r <- sub("^github:", "", x); name <- sub("@.*", "", sub(".*/", "", r))
    cmd <- sprintf('remotes::install_github("%s", dependencies = FALSE, upgrade = "never", force = TRUE)', r)
  } else {
    p <- strsplit(x, "@")[[1]]; name <- p[1]
    if (name == "remotes") next
    cmd <- sprintf('remotes::install_version("%s", version = "%s", repos = "%s", dependencies = FALSE, upgrade = "never")', p[1], p[2], cran)
  }
  for (a in seq_len(tries)) {
    out <- suppressWarnings(system2(rscript, c("-e", shQuote(cmd)), stdout = TRUE, stderr = TRUE))
    writeLines(out)
    if (pinned_ok(x)) { cat(sprintf("%s: installed on attempt %d/%d\n", name, a, tries)); break }
    if (!any(grepl(net_re, out))) stop(name, ": install failed with no network error in its output; stopping")
    if (a == tries) stop(name, ": install failed on network errors in all ", tries, " attempts; stopping")
    cat(sprintf("%s: network error on attempt %d/%d, retrying in %d s\n", name, a, tries, wait))
    Sys.sleep(wait)
  }
}

for (x in lk) {
  if (startsWith(x, "github:")) {
    r <- sub("^github:", "", x); pkg <- sub("@.*", "", sub(".*/", "", r)); sha <- sub(".*@", "", r)
    if (!identical(packageDescription(pkg)$RemoteSha, sha)) stop("commit mismatch: ", pkg)
  } else {
    p <- strsplit(x, "@")[[1]]
    if (packageVersion(p[1]) != package_version(p[2])) stop("version mismatch: ", p[1])
  }
}
cat("all", length(lk), "locked R packages installed at the pinned versions\n")
