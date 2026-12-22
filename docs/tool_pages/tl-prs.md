# TL-PRS

**Image:** `chiomab/tl-prs:v1.5`  
**Method:** Transfer learning  
**Authors:** Zhangchen Zhao, Lars G. Fritsche, Jennifer A. Smith, Bhramar Mukherjee, Seunggeun Lee  
**GitHub:** https://github.com/ZhangchenZhao/TLPRS  
**Paper:** [The Construction of Multi-ethnic Polygenic Risk Score using Transfer Learning (medRxiv, 2022)](https://www.medrxiv.org/content/10.1101/2022.03.29.22273213)

## Overview
TL-PRS uses transfer learning to adapt a source-population polygenic score to a target population, improving multi-ethnic polygenic prediction.

## Included software

| Component | Version |
|-----------|---------|
| TLPRS | 1.0.0 |
| R | 4.1.2 |
| R packages | lassosum, data.table |
| Utilities | PLINK 1.9 |

## Pull the image
```bash
docker pull chiomab/tl-prs:v1.5
```

## Usage
The image bundles an executable usage helper, `tl-prs-help.sh` - a usage guide adapted from the tool's original GitHub repository - set as the default command, so it prints when you run the image with no arguments:
```bash
docker run --rm chiomab/tl-prs:v1.5
```
To run TL-PRS on your own data, mount your input and output directories and call the tool:
```bash
docker run --rm \
  -v /path/data:/data -v "$PWD/out":/work \
  chiomab/tl-prs:v1.5 \
  Rscript /usr/local/bin/run_tlprs.R \
    /data/pheno.ped Covar Y B /data/train /data/test \
    /data/EUR_base_ss.txt /data/AFR_target_ss.txt AFR.hg19 \
    /usr/local/bin/plink /data/AFR_geno /data/AFR_pheno.txt /work/tlprs
```

## Passing tool parameters
The image does not change how the tool works. You can use any option listed in the tool's own documentation.

The Usage command above runs `run_tlprs.R`, a short script added to this image. It passes every TL-PRS setting to the `TL_PRS()` function. Each setting is one value in the command, in a fixed order. For example, the 4th value is the outcome type: `C` (continuous) or `B` (binary). The 9th value is the LD blocks: `EUR.hg19`, `AFR.hg19` or `ASN.hg19`. For a continuous outcome, change the 4th value to `C`:
```bash
docker run --rm \
  -v /path/data:/data -v "$PWD/out":/work \
  chiomab/tl-prs:v1.5 \
  Rscript /usr/local/bin/run_tlprs.R \
    /data/pheno.ped Covar Y C /data/train /data/test \
    /data/EUR_base_ss.txt /data/AFR_target_ss.txt AFR.hg19 \
    /usr/local/bin/plink /data/AFR_geno /data/AFR_pheno.txt /work/tlprs
```
The TL-PRS version in this image (1.0.0, commit 6c8d890) only accepts LD blocks for the hg19 genome build. This is how TL-PRS works as published by its authors: their [README](https://github.com/ZhangchenZhao/TLPRS) lists `EUR.hg19`, `AFR.hg19` and `ASN.hg19` as the supported LD blocks, and this image does not change that. TL-PRS places each SNP in an LD block using the positions in the `.bim` file of the training genotypes. If your genotype data uses another build, for example hg38, convert those positions to hg19 first.

## Self-check
```bash
docker run --rm chiomab/tl-prs:v1.5 goss -g /goss.yaml validate
```

## Citation
If you use this image, please cite the original method: [The Construction of Multi-ethnic Polygenic Risk Score using Transfer Learning (medRxiv, 2022)](https://www.medrxiv.org/content/10.1101/2022.03.29.22273213).
  
Upstream contact: Zhangchen Zhao <zczhao@umich.edu>.

## Maintainer
Chioma Oselu - chiomabonyido@gmail.com  ·  Docker Hub: https://hub.docker.com/r/chiomab/tl-prs
