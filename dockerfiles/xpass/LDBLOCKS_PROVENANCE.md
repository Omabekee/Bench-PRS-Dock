# XPASS LD-block files

XPASS selects its LD-block file by population name: `<pop>_fourier_ls-all.bed` in the package `extdata`
(used for the block-wise posterior means and for `sd_method = "LD_block"`).

| File | Source | Commit | Blocks | Build | md5 | sha256 |
|---|---|---|---|---|---|---|
| AFR_fourier_ls-all.bed | LDetect data, `AFR/fourier_ls-all.bed` | ac125e47bf7ff3e90be31f278a7b6a61daaba0dc | 2,583 | hg19 | 2b3a70b122b6d434aee82713d099109e | 538cbc7d33ef1238774bb313589906a1c81b5fb414d35fcd6269ab550887ffea |
| EUR_fourier_ls-all.bed | LDetect data, `EUR/fourier_ls-all.bed` (identical to the file shipped by XPASS) | ac125e47bf7ff3e90be31f278a7b6a61daaba0dc | 1,703 | hg19 | 10167be5c416895f27aedf7485db05ae | b6cb0a108b88bc56d4a4b19f3e5c5a4b75562e346d0e096d286c228d4d6a1561 |
| EAS_fourier_ls-all.bed | LDetect data, `ASN/fourier_ls-all.bed` (identical to the file shipped by XPASS) | ac125e47bf7ff3e90be31f278a7b6a61daaba0dc | 1,445 | hg19 | 61e2a712d2973d39133b4e7306f371eb | 7b2f7ad8b15e586af4d0c1e2a9c8db758c95ae4b0f9b940ae13838ebe0793655 |

Source: https://bitbucket.org/nygcresearch/ldetect-data (Berisa T, Pickrell JK. Approximately independent
linkage disequilibrium blocks in human populations. Bioinformatics 2016;32:283-285).
Licence: MIT, Copyright (c) 2015 Tomaz Berisa (LDETECT_LICENSE.txt).

Image history: chiomab/xpass v1.2-v1.4 contain a copy of the EUR file under the AFR name;
v1.5 contains the LDetect AFR file above.

All blocks are hg19 (GRCh37). Data on another genome build needs blocks on that build.
