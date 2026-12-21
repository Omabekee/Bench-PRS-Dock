#!/usr/bin/env python3
"""
Puts GWAS summary statistics into the format JointPRS expects: five tab-delimited
columns SNP A1 A2 BETA P, one folder per population. When configured, it also
writes phenotype files and places genotypes with plain rsIDs in the .bim.
Sample size, LD reference and MCMC settings are given to JointPRS at run time.

Usage (from examples/input_prep/):
    python preprocess/jointprs_format.py --config preprocess/configs/jointprs.sample_data.json
"""
from __future__ import annotations

import json
import os
import re
import shutil
import sys
from pathlib import Path

import pandas as pd


REQUIRED_OUTPUT_COLS = ["SNP", "A1", "A2", "BETA", "P"]
SUMSTATS_EXTS = (".txt", ".tsv", ".dat", ".sumstats", ".gemma", ".csv",
                 ".gz", ".zip", ".glm", ".linear", ".logistic", ".assoc", ".ma")


# --- Composite SNP IDs and genotype placement ---
# Some files carry composite SNP IDs (rsXXXX:BP:REF:ALT). JointPRS keeps only SNPs present in the
# genotype .bim, the LD reference and the sumstats, so IDs are stripped to plain rsIDs. The .bed is
# symlinked to the source; the .bim and .fam are copied and edited. Plain rsID data is unchanged.
COMPOSITE_RS_RE = re.compile(r"^(rs\d+):")


def strip_composite_id(snp_id):
    m = COMPOSITE_RS_RE.match(str(snp_id))
    return m.group(1) if m else snp_id


def uniquify_ids(ids):
    """Make IDs unique by renaming duplicates (append _dupN); never drops rows, so a .bim keeps
    the length of its .bed."""
    seen, out = {}, []
    for v in ids:
        v = str(v)
        if v in seen:
            seen[v] += 1
            out.append(f"{v}_dup{seen[v]}")
        else:
            seen[v] = 0
            out.append(v)
    return out


def derive_a2_from_id(snp_id, a1):
    """Return A2 from a composite ID (rs:pos:REF:ALT): the allele that is not A1.
    Returns '' if the ID has no allele suffix or A1 matches neither allele; the row is then dropped."""
    parts = str(snp_id).split(":")
    if len(parts) < 4:
        return ""
    ref, alt = parts[-2].upper(), parts[-1].upper()
    a1 = str(a1).upper()
    if a1 == ref:
        return alt
    if a1 == alt:
        return ref
    return ""


def select_replicate(df, replicate):
    """Some simulated GWAS files carry per-replicate columns (BETA_rep_N, SE_rep_N, P_rep_N).
    If `options.replicate` is set and those columns exist, copy the chosen one to plain BETA/SE/P
    when no plain column is present. Case-insensitive."""
    if replicate in (None, ""):
        return df
    try:
        n = int(replicate)
    except (TypeError, ValueError):
        return df
    lower = {c.lower(): c for c in df.columns}
    for base in ("BETA", "SE", "P", "OR", "Z"):
        rep_col = lower.get(f"{base.lower()}_rep_{n}")
        if rep_col is not None and base not in df.columns:
            df[base] = df[rep_col]
    return df


def _place_geno_file(src, dst, overwrite=True):
    """Symlink the .bed (large, never modified); copy the .bim and .fam, which are edited in place.
    Returns 'linked', 'copied' or 'skipped'."""
    try:
        if os.path.exists(dst) and os.path.samefile(src, dst):
            return "skipped"
    except (FileNotFoundError, OSError):
        pass
    if os.path.lexists(dst):
        if not overwrite:
            return "skipped"
        os.remove(dst)
    if dst.endswith(".bed"):
        os.symlink(os.path.realpath(src), dst)
        return "linked"
    shutil.copy2(src, dst)
    return "copied"


def _process_bim_fam(geno_out_dir):
    """Strip composite IDs in .bim column 2 and pad .fam to 6 columns. Symlinks are skipped."""
    for root, _, files in os.walk(geno_out_dir):
        for f in files:
            path = os.path.join(root, f)
            if os.path.islink(path):
                continue
            try:
                if f.endswith(".bim"):
                    df = pd.read_csv(path, sep=r"\s+", header=None, engine="python")
                    if df.shape[1] != 6:
                        print(f"Warning: {path} malformed ({df.shape[1]} cols)")
                        continue
                    df[1] = uniquify_ids([strip_composite_id(x) for x in df[1]])
                    df.to_csv(path, sep="\t", index=False, header=False)
                elif f.endswith(".fam"):
                    df = pd.read_csv(path, sep=r"\s+", header=None, engine="python")
                    if df.shape[1] < 6:
                        df = df.reindex(columns=range(6), fill_value=0)
                    df.to_csv(path, sep="\t", index=False, header=False)
            except Exception as e:
                print(f"Error fixing {path}: {e}")


def organize_genotype_files(geno_dir, output_root, pop_name, geno_cfg=None):
    """Place a population's genotype (merged or per-chromosome) into <output_root>/genotypes/<pop>."""
    geno_dir = str(geno_dir)
    out_dir = os.path.join(str(output_root), "genotypes", pop_name)
    os.makedirs(out_dir, exist_ok=True)

    mode = ((geno_cfg or {}).get("file_type", "auto")).lower()
    all_bed = [f for f in os.listdir(geno_dir) if f.endswith(".bed")]
    if mode == "auto":
        chrom_pattern = re.compile(r"(?:chr|chrom)[_.\-]?([0-9XYMT]{1,2})(?:[._\-]|$)", re.I)
        mode = "per_chrom" if any(chrom_pattern.search(f) for f in all_bed) else "merged"

    if mode == "merged":
        print(f"[{pop_name}] merged genotype panel")
        for ext in (".bed", ".bim", ".fam"):
            files = [f for f in os.listdir(geno_dir) if f.endswith(ext)]
            if not files:
                print(f"Error: Missing {ext} in {geno_dir}")
                continue
            _place_geno_file(os.path.join(geno_dir, files[0]), os.path.join(out_dir, files[0]))
    elif mode in ("per_chrom", "per_chromosome", "multi_chromosome"):
        print(f"[{pop_name}] per-chromosome genotype panel")
        for chrom in [str(i) for i in range(1, 23)]:
            chr_dir = os.path.join(out_dir, f"chr{chrom}")
            os.makedirs(chr_dir, exist_ok=True)
            for ext in (".bed", ".bim", ".fam"):
                cand = [f for f in os.listdir(geno_dir) if f"chr{chrom}{ext}" in f]
                if not cand:
                    continue
                _place_geno_file(os.path.join(geno_dir, cand[0]), os.path.join(chr_dir, cand[0]))
    else:
        print(f"Warning: Unknown genotype file_type '{mode}' for {pop_name}")
        return out_dir

    _process_bim_fam(out_dir)
    print(f"Genotype placed for {pop_name} (.bed symlinked, .bim stripped, .fam normalized) -> {out_dir}")
    return out_dir


def load_config(path: str) -> dict:
    with open(path) as f:
        return json.load(f)


def find_column(df: pd.DataFrame, name: str) -> str | None:
    """Case-insensitive column lookup."""
    if name in df.columns:
        return name
    lower = {c.lower(): c for c in df.columns}
    return lower.get(name.lower())


def read_sumstats_file(path: str) -> pd.DataFrame:
    if path.endswith(".gz"):
        return pd.read_csv(path, sep=None, engine="python", compression="gzip")
    if path.endswith(".csv"):
        return pd.read_csv(path)
    return pd.read_csv(path, sep=r"\s+", engine="c")


def apply_column_mappings(df: pd.DataFrame, mappings: dict, skip_missing: bool) -> pd.DataFrame:
    """Rename source columns to standardized names."""
    rename = {}
    missing = []
    for std_name, src_name in mappings.items():
        # A blank value means unmapped (e.g. A2 is derived later from the composite SNP ID).
        if src_name is None or str(src_name).strip() == "":
            continue
        actual = find_column(df, src_name)
        if actual is None:
            missing.append(src_name)
        else:
            rename[actual] = std_name
    if missing and not skip_missing:
        raise ValueError(f"Missing columns in sumstats: {missing}")
    return df.rename(columns=rename)


def clean_sumstats(df: pd.DataFrame, pop_name: str) -> pd.DataFrame:
    """Coerce types, drop bad rows, dedupe SNPs. Returns the 5 output columns."""
    # Without an A2 column, derive A2 from the composite ID before stripping the ID.
    if ("A2" not in df.columns or df["A2"].isna().all()) and {"SNP", "A1"} <= set(df.columns):
        df = df.copy()
        df["A2"] = [derive_a2_from_id(s, a) for s, a in zip(df["SNP"], df["A1"])]
    if "SNP" in df.columns:
        df = df.copy()
        df["SNP"] = uniquify_ids([strip_composite_id(x) for x in df["SNP"]])

    missing_std = [c for c in REQUIRED_OUTPUT_COLS if c not in df.columns]
    if missing_std:
        raise ValueError(f"{pop_name}: missing standardized columns after rename: {missing_std}")

    df = df[REQUIRED_OUTPUT_COLS].copy()
    df["A1"] = df["A1"].astype(str).str.upper().str.replace(r"[^ACGT]", "", regex=True)
    df["A2"] = df["A2"].astype(str).str.upper().str.replace(r"[^ACGT]", "", regex=True)
    df["BETA"] = pd.to_numeric(df["BETA"], errors="coerce")
    df["P"] = pd.to_numeric(df["P"], errors="coerce")

    before = len(df)
    df = df.dropna(subset=REQUIRED_OUTPUT_COLS)
    df = df[(df["A1"].str.len() == 1) & (df["A2"].str.len() == 1)]
    df = df[(df["P"] > 0) & (df["P"] <= 1)]
    df = df.drop_duplicates(subset=["SNP"])
    after = len(df)
    print(f"[{pop_name}] cleaned sumstats: {after}/{before} SNPs kept")
    return df


def process_sumstats(input_path: str, output_root: Path, pop_name: str,
                     mappings: dict, options: dict) -> None:
    skip_missing = options.get("skip_missing_columns", False)
    overwrite = options.get("overwrite_existing", True)

    if os.path.isfile(input_path):
        files = [input_path]
    elif os.path.isdir(input_path):
        files = sorted(
            os.path.join(input_path, f) for f in os.listdir(input_path)
            if os.path.isfile(os.path.join(input_path, f)) and f.endswith(SUMSTATS_EXTS)
        )
        if not files:
            raise FileNotFoundError(f"No sumstats files found in {input_path}")
    else:
        raise FileNotFoundError(f"sumstats path not found: {input_path}")

    out_dir = output_root / "sumstats" / pop_name
    out_dir.mkdir(parents=True, exist_ok=True)

    for f in files:
        base = os.path.basename(f)
        out_file = out_dir / re.sub(r"\.(gz|zip|tar\.gz|tgz)$", "", base)
        out_file = out_file.with_suffix(".txt")
        if out_file.exists() and not overwrite:
            print(f"[{pop_name}] skip existing: {out_file}")
            continue

        df = read_sumstats_file(f)
        df = select_replicate(df, options.get("replicate"))
        df = apply_column_mappings(df, mappings, skip_missing=skip_missing)
        df = clean_sumstats(df, pop_name)
        df.to_csv(out_file, sep="\t", index=False)
        print(f"[{pop_name}] -> {out_file} ({len(df)} SNPs)")


def read_pheno_file(path: str) -> pd.DataFrame:
    if path.endswith(".csv"):
        return pd.read_csv(path)
    return pd.read_csv(path, sep=r"\s+", engine="c")


def process_phenotype(input_path: str, output_root: Path, pop_name: str,
                      pheno_cfg: dict, options: dict) -> None:
    process_bin = options.get("process_binary_phenotypes", False)
    process_quant = options.get("process_quantitative_phenotypes", True)
    overwrite = options.get("overwrite_existing", True)

    if not (process_bin or process_quant):
        return

    if not os.path.exists(input_path):
        raise FileNotFoundError(f"phenotype path not found: {input_path}")

    if os.path.isfile(input_path):
        candidates = [input_path]
    else:
        exts = (".txt", ".csv", ".tsv", ".dat", ".pheno", ".phen")
        candidates = sorted(
            os.path.join(input_path, f) for f in os.listdir(input_path)
            if os.path.isfile(os.path.join(input_path, f)) and f.lower().endswith(exts)
        )
        if not candidates:
            # Phenotype files sometimes have no extension.
            candidates = sorted(
                os.path.join(input_path, f) for f in os.listdir(input_path)
                if os.path.isfile(os.path.join(input_path, f))
            )

    out_dir = output_root / "phenotypes"
    out_dir.mkdir(parents=True, exist_ok=True)

    for f in candidates:
        df = read_pheno_file(f)
        df.columns = [c.strip() for c in df.columns]

        keep_id_cols = [c for c in df.columns if c.upper() in ("FID", "IID")]
        if not keep_id_cols:
            raise ValueError(f"phenotype file {f} missing FID/IID columns")

        if process_quant:
            quant_traits = [t for t in pheno_cfg.get("quantitative_traits", []) if t]
            quant_present = [t for t in quant_traits if t in df.columns]
            if quant_present:
                out_file = out_dir / f"pheno_quant_{pop_name}.txt"
                if not (out_file.exists() and not overwrite):
                    df[keep_id_cols + quant_present].to_csv(out_file, sep="\t", index=False)
                    print(f"[{pop_name}] -> {out_file} (quantitative: {quant_present})")

        if process_bin:
            bin_traits = [t for t in pheno_cfg.get("binary_traits", []) if t]
            bin_present = [t for t in bin_traits if t in df.columns]
            if bin_present:
                out_file = out_dir / f"pheno_binary_{pop_name}.txt"
                if not (out_file.exists() and not overwrite):
                    df[keep_id_cols + bin_present].to_csv(out_file, sep="\t", index=False)
                    print(f"[{pop_name}] -> {out_file} (binary: {bin_present})")


def _config_path_from_argv(argv):
    """Config path from `--config <file>` (or `--config=<file>`) or a single positional argument."""
    import argparse
    ap = argparse.ArgumentParser(description="Non-interactive preprocessing driven by a JSON config.")
    ap.add_argument("config_pos", nargs="?", help="config file (positional form)")
    ap.add_argument("--config", dest="config_opt", help="config file")
    a = ap.parse_args(argv)
    path = a.config_opt or a.config_pos
    if not path:
        ap.error("give the config file with --config <file>")
    return path


def main() -> int:
    config = load_config(_config_path_from_argv(sys.argv[1:]))
    pre = config["jointprs"]["pre_processing"]

    output_root = Path(pre["output_dir"])
    output_root.mkdir(parents=True, exist_ok=True)
    options = pre.get("options", {})

    target_pop = pre["target_population"]
    source_pop = pre["source_population"]

    cm = pre.get("column_mappings", {})
    if not cm:
        raise KeyError("jointprs.pre_processing.column_mappings is required")

    print(f"=== Sumstats: {target_pop['name']} (target) ===")
    process_sumstats(target_pop["sumstats_path"], output_root,
                     target_pop["name"], cm, options)

    print(f"=== Sumstats: {source_pop['name']} (source) ===")
    process_sumstats(source_pop["sumstats_path"], output_root,
                     source_pop["name"], cm, options)

    pheno_cfg = pre.get("phenotype_config", {})
    if pheno_cfg:
        print(f"=== Phenotype: {target_pop['name']} (target) ===")
        process_phenotype(target_pop["phenotype_path"], output_root,
                          target_pop["name"],
                          pheno_cfg.get("target_population", {}), options)
        print(f"=== Phenotype: {source_pop['name']} (source) ===")
        process_phenotype(source_pop["phenotype_path"], output_root,
                          source_pop["name"],
                          pheno_cfg.get("source_population", {}), options)

    # Genotypes are optional: placed only when a genotype_path is configured.
    geno_cfg = pre.get("genotype_config", {})
    seen_geno = set()
    for pop in (target_pop, source_pop):
        gp = pop.get("genotype_path")
        if gp and pop["name"] not in seen_geno and os.path.isdir(gp):
            seen_geno.add(pop["name"])
            print(f"=== Genotype: {pop['name']} ===")
            organize_genotype_files(gp, output_root, pop["name"], geno_cfg)

    print(f"\nJointPRS preprocessing complete. Output: {output_root}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
