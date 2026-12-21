# Input preparation

These scripts put GWAS summary statistics into the input format of each tool.
Some also copy the genotype and phenotype files a tool needs. Each script reads
one JSON config in `preprocess/configs/` and writes to `data/preprocessed/<tool>/`.

The configs use the public sample data described below. To use your own data,
copy a config and change its paths and column names.

## Requirements

- Python 3 with pandas and numpy.
- plink2, for XP-BLUP. It merges the per-chromosome genotypes. Put plink2 on
  `PATH` or set `plink2_path` in the XP-BLUP config.
- plink 1.9, only for two optional steps: TL-PRS genotype missingness handling
  and the XPASS genome-wide genotype merge. Set `PLINK` or put plink on `PATH`.
- The `bed_reader` Python package, only for TL-PRS when missing genotypes are
  filled in.

## Sample data

The sample data are simulated genotypes, phenotypes and GWAS summary statistics
for an African (`pop_AFR`) and a European (`pop_EUR`) population. They come
from the `data/` folder of [BridgePRS](https://github.com/clivehoggart/BridgePRS)
(MIT licence) at a fixed commit. Run every command on this page from this
folder (`examples/input_prep/`).

```bash
mkdir -p data
git clone --filter=blob:none --no-checkout https://github.com/clivehoggart/BridgePRS.git data/bridgeprs_src
git -C data/bridgeprs_src sparse-checkout set --no-cone /data/pop_AFR/ /data/pop_EUR/ /data/1000G_sample/
git -C data/bridgeprs_src checkout 618466fb89cec63bd53148a50c0bf2bdd8931d1a
mv data/bridgeprs_src/data data/sample_data && rm -rf data/bridgeprs_src
```

This is about 34 MB in 294 files. To check the download, this command should
print `a7fe0f8feea20097f1a7d1404e049c2d`:

```bash
(cd data/sample_data && find . -type f | sort | xargs md5sum | md5sum)
```

The GWAS files are plink 2 output, one per chromosome
(`pop_AFR/sumstats/AFR.chr1.glm.linear.gz` to `chr22`).

## Example: PRS-CSx

PRS-CSx reads one summary statistics file per population with the columns
`SNP A1 A2 BETA P`.

```bash
python preprocess/prscsx_format.py --config preprocess/configs/prscsx.sample_data.json
```

A line of the raw AFR GWAS (`AFR.chr1.glm.linear.gz`):

```
#CHROM POS ID REF ALT A1 A1_FREQ TEST OBS_CT BETA SE T_STAT P ERRCODE
1 1062638 rs9442373 A C C 0.521075 ADD 20000 0.00378199 0.0100226 0.377349 0.705919 .
```

The same SNP in the PRS-CSx file (`data/preprocessed/prscsx/sumstats/AFR/AFR.chr1.glm.linear.txt`):

```
SNP        A1  A2  BETA        P
rs9442373  C   A   0.00378199  0.705919
```

The script writes:

```
data/preprocessed/prscsx/
├── sumstats/AFR/   AFR.chr<N>.glm.linear.txt, one per chromosome
├── sumstats/EUR/   EUR.chr<N>.glm.linear.txt, one per chromosome
└── genotypes/AFR/  chr<N>/chr<N>.{bed,bim,fam}, the target genotypes
```

The config maps the GWAS columns to the names PRS-CSx needs
(`"SNP": "id"`, `"A1": "a1"`, `"A2": "ref"`, `"BETA": "beta"`, `"P": "p"`).

## Other tools

| Tool | Command | Summary statistics written |
|---|---|---|
| PRSice-2 | `python preprocess/prsice_format.py --config preprocess/configs/prsice.sample_data.json` | `SNP CHR BP A1 A2 BETA P`, plus target genotypes |
| XPASS and XPASS+ | `python preprocess/xpass_format.py --config preprocess/configs/xpass.sample_data.json` | `SNP A1 A2 N Z`, plus genotypes. One script serves both tools. |
| TL-PRS | `python preprocess/tlprs_format.py --config preprocess/configs/tlprs.sample_data.json` | `SNP A1 beta N p` |
| JointPRS | `python preprocess/jointprs_format.py --config preprocess/configs/jointprs.sample_data.json` | `SNP A1 A2 BETA P` |
| BridgePRS | `python preprocess/bridgeprs_format.py --config preprocess/configs/bridgeprs.sample_data.json` | `CHR ID PS A1 REF BETA SE P N`, plus genotypes and phenotypes |
| CT-SLEB | `python preprocess/ctsleb_format.py --config preprocess/configs/ctsleb.sample_data.json` | `CHR SNP BP A1 BETA SE P rs_id` |
| SDPRX | `python preprocess/sdprx_format.py --config preprocess/configs/sdprx.sample_data.json` | `SNP A1 A2 N Z`, plus target genotypes and phenotypes |
| XP-BLUP | `python preprocess/xpblup_format.py --config preprocess/configs/xpblup.sample_data.json` | None. See below. |

### XP-BLUP

XP-BLUP uses individual-level data and no summary statistics. Its script merges
the per-chromosome genotypes of each population into one file, keeps the
phenotypes of the people in the target genotypes, and copies a SNP list. The
SNP list defines the SNP set XP-BLUP calls C1. The script does not make it.

For the sample data, C1 is the SNPs of the European GWAS with P below 5e-05
that are also in the African genotypes. Make it before running the script:

```bash
python - <<'EOF'
import glob
import pandas as pd

bim = pd.concat(pd.read_csv(f, sep=r"\s+", header=None, usecols=[1])
                for f in glob.glob("data/sample_data/pop_AFR/genotypes/chr*.bim"))[1]
gwas = pd.concat(pd.read_csv(f, sep=r"\s+", usecols=["ID", "P"])
                 for f in glob.glob("data/sample_data/pop_EUR/sumstats/EUR.chr*.glm.linear.gz"))
c1 = gwas.loc[(gwas.P < 5e-5) & gwas.ID.isin(bim), "ID"].drop_duplicates()
c1.to_csv("data/xpblup_c1_snplist.txt", index=False, header=False)
print(f"{len(c1)} SNPs written to data/xpblup_c1_snplist.txt")
EOF
```

This writes 327 SNPs. The script then writes:

```
data/preprocessed/xpblup/
├── genotypes/AFR/  AFR_combined.{bed,bim,fam}, all chromosomes in one file
├── genotypes/EUR/  EUR_combined.{bed,bim,fam}
├── phenotypes/     AFR_phenotype.tsv (FID IID y.binary)
└── snp_list.txt    the C1 SNP list
```
