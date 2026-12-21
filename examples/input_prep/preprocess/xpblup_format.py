#!/usr/bin/env python3
"""
Prepares the inputs XP-BLUP needs: a merged PLINK1 genotype per population
(<canonical_genotype_dir>/<pop>/<pop>_combined.bed/.bim/.fam), a target phenotype
file (FID IID <trait>) restricted to individuals in the target .fam, and a SNP list.
The SNP list is copied as given; choosing the SNPs is a study-design step.

Usage (from examples/input_prep/):
    python preprocess/xpblup_format.py --config preprocess/configs/xpblup.sample_data.json
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pandas as pd


def load_config(path: str) -> dict:
    with open(path) as f:
        return json.load(f)


def find_per_chrom_prefixes(geno_dir: Path, pop_name: str) -> list[Path]:
    """Return sorted per-chromosome PLINK1 prefixes (no extension)."""
    # Accept both "<pop>_chr<N>.bed" and bare "chr<N>.bed" file names.
    pat = re.compile(rf"^(?:{re.escape(pop_name)}_)?chr(\d+)\.bed$")
    chr_files: dict[int, Path] = {}
    for f in geno_dir.iterdir():
        m = pat.match(f.name)
        if m:
            chr_files[int(m.group(1))] = f.with_suffix("")
    if not chr_files:
        raise FileNotFoundError(f"No {pop_name}_chr<N>.bed files found in {geno_dir}")
    prefixes = []
    for chrom in sorted(chr_files):
        prefix = chr_files[chrom]
        for ext in (".bed", ".bim", ".fam"):
            if not prefix.with_suffix(ext).exists():
                raise FileNotFoundError(f"missing {prefix.name}{ext}")
        prefixes.append(prefix)
    return prefixes


def merge_to_bed(prefixes: list[Path], out_prefix: Path, plink2_path: str) -> None:
    """Run plink2 --pmerge-list to produce <out_prefix>.{bed,bim,fam}, overwriting any existing output."""
    out_prefix.parent.mkdir(parents=True, exist_ok=True)

    for ext in (".bed", ".bim", ".fam", ".log"):
        p = Path(str(out_prefix) + ext)
        if p.exists():
            p.unlink()

    with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False) as tf:
        for p in prefixes:
            tf.write(f"{p}\n")
        list_path = tf.name

    print(f"  plink2 --pmerge-list ({len(prefixes)} chromosomes) -> {out_prefix}")
    try:
        cmd = [
            plink2_path,
            "--pmerge-list", list_path, "bfile",
            "--make-bed",
            "--out", str(out_prefix),
        ]
        res = subprocess.run(cmd, capture_output=True, text=True)
        if res.returncode != 0:
            raise RuntimeError(
                f"plink2 --pmerge-list failed (rc={res.returncode}):\n"
                f"--- stdout ---\n{res.stdout}\n--- stderr ---\n{res.stderr}"
            )
    finally:
        os.unlink(list_path)

    for ext in (".bed", ".bim", ".fam"):
        if not Path(str(out_prefix) + ext).exists():
            raise RuntimeError(f"plink2 succeeded but {out_prefix}{ext} is missing")


def _resolve_merged_prefix(pop: dict):
    """Return the prefix given in `merged_genotype_path` (a prefix or a .bed path) when its
    .bed/.bim/.fam all exist, so the merge can be skipped. Returns None otherwise, and the
    per-chromosome files are merged. An existing <pop>_combined is never reused implicitly."""
    mp = pop.get("merged_genotype_path")
    if not mp:
        return None
    mp = Path(mp)
    if mp.suffix == ".bed":
        mp = mp.with_suffix("")
    if all(Path(str(mp) + ext).exists() for ext in (".bed", ".bim", ".fam")):
        return mp
    print(f"Warning: merged_genotype_path set but incomplete ({mp}.*); falling back to per-chr merge")
    return None


def place_merged_genotype(src_prefix: Path, out_prefix: Path) -> None:
    """Symlink a pre-merged .bed to <out_prefix>.bed (large, never modified) and copy the .bim/.fam."""
    out_prefix.parent.mkdir(parents=True, exist_ok=True)
    for ext in (".bed", ".bim", ".fam"):
        s = Path(str(src_prefix) + ext)
        if not s.exists():
            raise FileNotFoundError(f"pre-merged genotype missing {s}")
        d = Path(str(out_prefix) + ext)
        if d.is_symlink() or d.exists():
            d.unlink()
        if ext == ".bed":
            os.symlink(os.path.abspath(s), d)
        else:
            shutil.copy2(s, d)
    print(f"  reused pre-merged genotype (.bed symlinked, .bim/.fam copied): {src_prefix} -> {out_prefix}")


def read_pheno_file(path: str) -> pd.DataFrame:
    if path.endswith(".csv"):
        return pd.read_csv(path)
    return pd.read_csv(path, sep=r"\s+", engine="c")


def read_cohort_iids(genotype_dir: Path, pop_name: str) -> set[str]:
    fams = sorted(genotype_dir.glob(f"{pop_name}_chr*.fam")) or sorted(genotype_dir.glob("chr*.fam"))
    if not fams:
        raise FileNotFoundError(f"no {pop_name}_chr*.fam or chr*.fam found in {genotype_dir}")
    iids: set[str] = set()
    with fams[0].open() as f:
        for line in f:
            parts = line.split()
            if len(parts) >= 2:
                iids.add(str(parts[1]))
    return iids


def process_phenotype(input_path: str, output_root: Path, target_pop_name: str,
                      pheno_cfg: dict, options: dict, cohort_iids: set[str]) -> None:
    process_bin = options.get("process_binary_phenotypes", False)
    process_quant = options.get("process_quantitative_phenotypes", True)
    overwrite = options.get("overwrite_existing", True)

    if not (process_bin or process_quant):
        raise ValueError("xpblup preprocessor needs at least one of binary/quantitative trait processing enabled")

    if not os.path.exists(input_path):
        raise FileNotFoundError(f"phenotype path not found: {input_path}")

    if os.path.isfile(input_path):
        candidates = [input_path]
    else:
        candidates = sorted(
            os.path.join(input_path, f) for f in os.listdir(input_path)
            if os.path.isfile(os.path.join(input_path, f))
        )

    out_dir = output_root / "phenotypes"
    out_dir.mkdir(parents=True, exist_ok=True)

    for f in candidates:
        df = read_pheno_file(f)
        df.columns = [c.strip() for c in df.columns]

        id_cols = [c for c in df.columns if c.upper() in ("FID", "IID")]
        if len(id_cols) < 2:
            raise ValueError(f"phenotype file {f} missing FID/IID columns")
        df = df.rename(columns={c: c.upper() for c in id_cols})

        chosen_traits: list[str] = []
        if process_quant:
            chosen_traits += [t for t in pheno_cfg.get("quantitative_traits", []) if t and t in df.columns]
        if process_bin:
            chosen_traits += [t for t in pheno_cfg.get("binary_traits", []) if t and t in df.columns]
        if not chosen_traits:
            raise ValueError(
                f"No configured trait found in {f}; configured binary={pheno_cfg.get('binary_traits')}, "
                f"quantitative={pheno_cfg.get('quantitative_traits')}; columns: {list(df.columns)}"
            )

        before = len(df)
        in_cohort = df["IID"].astype(str).isin(cohort_iids)
        df = df.loc[in_cohort].reset_index(drop=True)
        n_dropped = before - len(df)
        if n_dropped:
            print(f"  filtered {n_dropped} pheno rows not in cohort ({before} -> {len(df)})")

        out_df = df[["FID", "IID"] + chosen_traits]
        out_file = out_dir / f"{target_pop_name}_phenotype.tsv"
        if out_file.exists() and not overwrite:
            print(f"[{target_pop_name}] skip existing: {out_file}")
            continue
        out_df.to_csv(out_file, sep="\t", index=False)
        print(f"[{target_pop_name}] -> {out_file} (rows={len(out_df)}, traits={chosen_traits})")


def copy_snp_list(snp_list_path: str, output_root: Path, options: dict) -> None:
    if not snp_list_path:
        raise KeyError("xpblup.pre_processing.snp_list_path is required")
    if not os.path.isfile(snp_list_path):
        raise FileNotFoundError(f"snp_list_path not found: {snp_list_path}")

    overwrite = options.get("overwrite_existing", True)
    dst = output_root / "snp_list.txt"
    if dst.exists() and not overwrite:
        print(f"snp list: skip existing {dst}")
        return

    n_snps = 0
    with open(snp_list_path) as f_in, dst.open("w") as f_out:
        for line in f_in:
            line = line.strip()
            if line:
                f_out.write(line + "\n")
                n_snps += 1
    print(f"snp list: {snp_list_path} -> {dst} ({n_snps} SNPs)")


def _config_path_from_argv(argv):
    """Config path from `--config <file>` (or `--config=<file>`) or a single positional argument."""
    import argparse
    ap = argparse.ArgumentParser(description="Format input files for XP-BLUP from a JSON config.")
    ap.add_argument("config_pos", nargs="?", help="config file (positional form)")
    ap.add_argument("--config", dest="config_opt", help="config file")
    a = ap.parse_args(argv)
    path = a.config_opt or a.config_pos
    if not path:
        ap.error("give the config file with --config <file>")
    return path


def main() -> int:
    config = load_config(_config_path_from_argv(sys.argv[1:]))
    pre = config["xpblup"]["pre_processing"]
    options = pre.get("options", {})

    plink2_path = options.get("plink2_path") or shutil.which("plink2")
    if not plink2_path:
        raise RuntimeError("plink2 not found on PATH; set options.plink2_path or install plink2")

    output_root = Path(pre["output_dir"])
    output_root.mkdir(parents=True, exist_ok=True)

    target_pop = pre["target_population"]
    source_pop = pre["source_population"]

    canonical_dir = Path(
        pre.get("canonical_genotype_dir") or Path(target_pop["genotype_path"]).parent
    )

    # Use a supplied pre-merged fileset if given, else merge the per-chromosome files.
    print(f"=== {target_pop['name']} (target): genome-wide genotype ===")
    target_geno = Path(target_pop["genotype_path"])
    target_out = canonical_dir / target_pop["name"] / f"{target_pop['name']}_combined"
    target_merged = _resolve_merged_prefix(target_pop)
    if target_merged is not None:
        place_merged_genotype(target_merged, target_out)
    else:
        target_prefixes = find_per_chrom_prefixes(target_geno, target_pop["name"])
        merge_to_bed(target_prefixes, target_out, plink2_path)
    print(f"  {target_out}.{{bed,bim,fam}}")

    print(f"=== {source_pop['name']} (source): genome-wide genotype ===")
    source_geno = Path(source_pop["genotype_path"])
    source_out = canonical_dir / source_pop["name"] / f"{source_pop['name']}_combined"
    source_merged = _resolve_merged_prefix(source_pop)
    if source_merged is not None:
        place_merged_genotype(source_merged, source_out)
    else:
        source_prefixes = find_per_chrom_prefixes(source_geno, source_pop["name"])
        merge_to_bed(source_prefixes, source_out, plink2_path)
    print(f"  {source_out}.{{bed,bim,fam}}")

    # XP-BLUP needs the phenotype of the target (test) cohort only.
    print(f"=== {target_pop['name']}: phenotype ===")
    target_iids = read_cohort_iids(target_geno, target_pop["name"])
    print(f"  cohort size (from .fam): {len(target_iids)}")
    pheno_cfg_root = pre.get("phenotype_config", {})
    process_phenotype(
        target_pop["phenotype_path"], output_root, target_pop["name"],
        pheno_cfg_root.get("target_population", {}), options, target_iids,
    )

    print("=== SNP list ===")
    copy_snp_list(pre.get("snp_list_path"), output_root, options)

    print(f"\nXP-BLUP preprocessing complete. Output: {output_root}")
    print(f"   Merged genotypes (canonical): {canonical_dir}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
