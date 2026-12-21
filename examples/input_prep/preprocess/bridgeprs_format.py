#!/usr/bin/env python3
"""
Puts GWAS summary statistics of the target and auxiliary populations into the
format BridgePRS reads (CHR ID PS A1 REF BETA SE P N, one file per input file),
and, when configured, places genotypes (.bed linked, .bim/.fam copied) and
writes phenotype files with the chosen traits. Driven by a JSON config with the
column names of the raw files; writes to the config's output_dir.

Usage (from examples/input_prep/):
    python preprocess/bridgeprs_format.py --config preprocess/configs/bridgeprs.sample_data.json
"""
import argparse
import json
import os
import pandas as pd
import re
import gzip
import zipfile
import shutil

print("Preprocessing data for BridgePRS (Non-interactive mode)...")

# Composite SNP IDs (rsXXXX:BP:REF:ALT) are stripped to the plain rsID, because BridgePRS
# clumps against an rsID-based reference. Only rs\d+: IDs are stripped; position IDs such as
# 1:564672:A:C are left alone, since stripping them would leave only the chromosome number.
COMPOSITE_RS_RE = re.compile(r"^(rs\d+):")

def strip_composite_id(snp_id):
    m = COMPOSITE_RS_RE.match(str(snp_id))
    return m.group(1) if m else snp_id

def uniquify_ids(ids):
    """Make IDs unique by renaming duplicates (append _dupN); never drops rows.
    This keeps the .bim the same length as the .bed. A renamed ID does not match the
    LD reference and is therefore left out of clumping."""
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

def derive_allele_from_id(snp_id, a1):
    """Composite IDs encode alleles as rs:pos:REF:ALT. Return the suffix allele that is not A1
    (the other allele). Returns '' if the ID has no allele suffix or A1 matches neither."""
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
    """Some simulated GWAS files carry per-replicate columns (BETA_rep_N, SE_rep_N, P_rep_N) and no
    plain BETA/SE/P. If options.replicate (int) is set, copy the chosen replicate to plain BETA/SE/P
    when the plain column is absent. Case-insensitive; no change without per-replicate columns."""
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

# The .bed is not modified, so it is symlinked to the source. The .bim/.fam are copied, because
# the .bim IDs are rewritten. The source is never changed. Returns 'linked', 'copied' or 'skipped'.
def _place_geno_file(src, dst, overwrite=True):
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

def load_config(config_path):
    with open(config_path, 'r') as f:
        return json.load(f)

# --- Summary statistics ---
def detect_and_rename_columns(df, pop_name, column_mappings, fixed_N=None):
    df.columns = [col.upper() for col in df.columns]
    column_mappings_upper = {k.upper(): v.upper() for k, v in column_mappings.items()}

    detected_mapping = {}
    for std_col, actual_col in column_mappings_upper.items():
        blank = not str(actual_col).strip()
        # N can come from fixed_N when its column is blank or absent. This is checked before
        # the blank skip below.
        if std_col == "N" and (blank or actual_col not in df.columns) and fixed_N is not None:
            df["N"] = int(fixed_N)
            detected_mapping["N"] = "N"
            continue
        # A blank mapping value means unmapped. Only REF can be derived (from a composite
        # SNP ID); any other blank required column fails the check below.
        if blank:
            continue
        if actual_col in df.columns:
            detected_mapping[actual_col] = std_col
        else:
            raise ValueError(f"ERROR: Column '{actual_col}' not found in {pop_name} sumstats.")

    df = df.rename(columns=detected_mapping)
    df = df.loc[:, ~df.columns.duplicated()]

    # Derive REF (the non-A1 allele) from a composite SNP ID when no REF column was mapped.
    # This must run before the IDs are stripped.
    if "REF" not in df.columns and {"ID", "A1"} <= set(df.columns):
        df["REF"] = [derive_allele_from_id(s, a) for s, a in zip(df["ID"], df["A1"])]

    REQUIRED_COLUMNS = ["CHR", "ID", "PS", "A1", "REF", "BETA", "SE", "P", "N"]
    missing = [col for col in REQUIRED_COLUMNS if col not in df.columns]
    if missing:
        raise ValueError(f"ERROR: Missing required columns after renaming: {missing}")

    out = df[REQUIRED_COLUMNS].copy()
    # Drop rows whose REF could not be derived.
    before = len(out)
    out = out[out["REF"].astype(str).str.len() > 0].copy()
    if len(out) < before:
        print(f"  [{pop_name}] dropped {before - len(out)} row(s) with unresolved REF")
    stripped = [strip_composite_id(x) for x in out["ID"]]
    n_dup = len(stripped) - len(set(stripped))
    out["ID"] = uniquify_ids(stripped)
    print(f"  [{pop_name}] sumstats: stripped composite IDs, renamed {n_dup} duplicate rsID(s)")
    return out

def read_file(filepath):
    if filepath.endswith(".gz"):
        with gzip.open(filepath, 'rt') as f:
            return pd.read_csv(f, sep=None, engine="python")
    elif filepath.endswith(".zip"):
        dfs = []
        with zipfile.ZipFile(filepath, 'r') as z:
            for filename in z.namelist():
                if filename.lower().endswith((".txt", ".csv", ".tsv", ".dat", ".sumstats", ".gemma")):
                    with z.open(filename) as f:
                        df = pd.read_csv(f, sep=None, engine="python")
                        dfs.append(df)
        return pd.concat(dfs, ignore_index=True)
    elif filepath.endswith(".csv"):
        return pd.read_csv(filepath)
    elif filepath.endswith((".tsv", ".txt", ".dat", ".sumstats", ".gemma")):
        return pd.read_csv(filepath, sep=r'\s+')
    else:
        return pd.read_csv(filepath, sep=None, engine="python")

def process_sumstats_folder(path, out_base, pop_name, column_mappings, fixed_N=None, replicate=None):
    if os.path.isfile(path):
        df = read_file(path)
        df = select_replicate(df, replicate)
        df = detect_and_rename_columns(df, pop_name, column_mappings, fixed_N)
        out_dir = os.path.join(out_base, "sumstats", pop_name)
        os.makedirs(out_dir, exist_ok=True)
        base = os.path.splitext(os.path.basename(path))[0]
        df.to_csv(os.path.join(out_dir, f"{base}.txt"), sep="\t", index=False)
    elif os.path.isdir(path):
        for fname in os.listdir(path):
            full_path = os.path.join(path, fname)
            if not os.path.isfile(full_path): continue
            df = read_file(full_path)
            df = select_replicate(df, replicate)
            df = detect_and_rename_columns(df, pop_name, column_mappings, fixed_N)
            out_dir = os.path.join(out_base, "sumstats", pop_name)
            os.makedirs(out_dir, exist_ok=True)
            base = os.path.splitext(fname)[0]
            df.to_csv(os.path.join(out_dir, f"{base}.txt"), sep="\t", index=False)

# --- Genotypes ---
def organize_genotype_files(geno_dir, output_base, genotype_config, pop_name):
    """
    Organize genotype files into output/genotypes/<pop_name>.
    Supports per-chromosome or merged formats. Per-chromosome files are grouped by
    basename; no 'chrN' naming is assumed.
    """
    file_type = genotype_config.get("file_type", "merged")
    geno_output = os.path.join(output_base, "genotypes", pop_name)
    os.makedirs(geno_output, exist_ok=True)

    if file_type in ("per_chromosome", "per_chrom", "multi_chromosome"):
        files = [f for f in os.listdir(geno_dir) if f.endswith((".bed", ".bim", ".fam"))]
        basenames = set(os.path.splitext(f)[0] for f in files)

        for base in basenames:
            trio = [f"{base}{ext}" for ext in [".bed", ".bim", ".fam"]]
            missing = [fn for fn in trio if not os.path.exists(os.path.join(geno_dir, fn))]
            if missing:
                print(f"WARNING: Missing {missing} for {base}")
                continue
            for fn in trio:
                src = os.path.join(geno_dir, fn)
                dst = os.path.join(geno_output, fn)
                action = _place_geno_file(src, dst)
                print(f"{action} ({'symlink' if action=='linked' else 'copy'}): {src} -> {dst}")

    else:  # merged
        for ext in [".bed", ".bim", ".fam"]:
            matches = [f for f in os.listdir(geno_dir) if f.endswith(ext)]
            if len(matches) == 1:
                src = os.path.join(geno_dir, matches[0])
                dst = os.path.join(geno_output, matches[0])
                action = _place_geno_file(src, dst)
                print(f"{action} ({'symlink' if action=='linked' else 'copy'}): {src} -> {dst}")
            elif len(matches) == 0:
                raise ValueError(f"ERROR: Missing .{ext} genotype file in {geno_dir}")
            else:
                raise ValueError(f"ERROR: Multiple .{ext} files found in {geno_dir}. Please specify file_type=per_chromosome")

    return geno_output


def process_bim_fam(geno_output):
    """Validate and standardize .bim and .fam files in geno_output."""
    for file in os.listdir(geno_output):
        file_path = os.path.join(geno_output, file)

        # A symlinked .bed points at the source; only copied files are rewritten.
        if os.path.islink(file_path):
            continue

        if file.endswith(".bim"):
            df_bim = pd.read_csv(file_path, sep=r"\s+", header=None)
            if df_bim.shape[1] == 6:
                df_bim[2] = df_bim[2].astype(int)
                stripped = [strip_composite_id(x) for x in df_bim[1]]
                n_dup = len(stripped) - len(set(stripped))
                df_bim[1] = uniquify_ids(stripped)
                df_bim.to_csv(file_path, sep="\t", index=False, header=False)
                print(f"[Genotype] Processed {file} -> stripped IDs, renamed {n_dup} duplicate(s), 6 cols")
            else:
                raise ValueError(f"ERROR: {file} must have 6 columns, found {df_bim.shape[1]}")

        if file.endswith(".fam"):
            df_fam = pd.read_csv(file_path, sep=r"\s+", header=None)
            if df_fam.shape[1] < 6:
                df_fam = df_fam.reindex(columns=range(6), fill_value=0)
            df_fam.to_csv(file_path, sep="\t", index=False, header=False)
            print(f"[Genotype] Processed {file} -> standardized to 6 columns")

# --- Phenotypes ---
def detect_pheno_file(pheno_path):
    # Whitespace first (PLINK-style files), then tab and comma.
    try:
        return pd.read_csv(pheno_path, sep=r"\s+", engine="python")
    except Exception:
        pass

    for delim in ["\t", ","]:
        try:
            return pd.read_csv(pheno_path, sep=delim, engine="python")
        except Exception:
            continue

    raise ValueError(f"Could not parse phenotype file: {pheno_path}")

def next_indexed_path(out_dir, prefix, pop_name, overwrite_existing=True):
    """
    If overwrite_existing=True: always return <prefix>_<pop>.txt.
    If overwrite_existing=False:
      - use <prefix>_<pop>.txt if free
      - else <prefix>_<pop>_2.txt, _3.txt ...
    """
    base = os.path.join(out_dir, f"{prefix}_{pop_name}.txt")

    if overwrite_existing:
        return base

    if not os.path.exists(base):
        return base

    i = 2
    while True:
        cand = os.path.join(out_dir, f"{prefix}_{pop_name}_{i}.txt")
        if not os.path.exists(cand):
            return cand
        i += 1

def process_pheno_file(df, output_dir, pop_name, pheno_cfg, overwrite_existing=True):
    pheno_out = os.path.join(output_dir, "phenotypes")
    os.makedirs(pheno_out, exist_ok=True)
    fid, iid = "FID", "IID"

    if pheno_cfg.get("binary_traits"):
        keep = [c for c in df.columns if c.lower() in [t.lower() for t in pheno_cfg["binary_traits"]]]
        if keep:
            out_file = next_indexed_path(pheno_out, "pheno_bin", pop_name, overwrite_existing=overwrite_existing)
            df[[fid, iid] + keep].to_csv(out_file, sep="\t", index=False)
            print(f"[{pop_name}] Saved binary phenotype(s): {keep} -> {out_file}")

        else:
            print(f"[{pop_name}] No matching binary traits found in phenotype file.")

    if pheno_cfg.get("quantitative_traits"):
        keep = [c for c in df.columns if c.lower() in [t.lower() for t in pheno_cfg["quantitative_traits"]]]
        if keep:
            out_file = next_indexed_path(pheno_out, "pheno_quant", pop_name, overwrite_existing=overwrite_existing)
            df[[fid, iid] + keep].to_csv(out_file, sep="\t", index=False)
            print(f"[{pop_name}] Saved quantitative phenotype(s): {keep} -> {out_file}")

        else:
            print(f"[{pop_name}] No matching quantitative traits found in phenotype file.")


def handle_pheno_input(pheno_path, output_dir, pop_name, pheno_cfg, overwrite_existing=True):
    if os.path.isfile(pheno_path):
        df = detect_pheno_file(pheno_path)
        process_pheno_file(df, output_dir, pop_name, pheno_cfg, overwrite_existing=overwrite_existing)
    elif os.path.isdir(pheno_path):
        for f in os.listdir(pheno_path):
            full_path = os.path.join(pheno_path,f)
            if f.endswith((".txt",".csv",".dat",".pheno")):
                df = detect_pheno_file(full_path)
                process_pheno_file(df, output_dir, pop_name, pheno_cfg, overwrite_existing=overwrite_existing)

# --- Main ---
def main():
    parser = argparse.ArgumentParser(description="Preprocess GWAS, genotypes and phenotypes for BridgePRS")
    parser.add_argument("--config", required=True, help="JSON config, see preprocess/configs/bridgeprs.sample_data.json")
    args = parser.parse_args()
    config = load_config(args.config)["bridgeprs"]["pre_processing"]

    overwrite_existing = config.get("options", {}).get("overwrite_existing", True)
    replicate = config.get("options", {}).get("replicate")

    target_population, source_population = config["target_population"], config["source_population"]
    outdir = config["output_dir"]
    colmap = config["column_mappings"]
    # N for GWAS files without a sample-size column: per population, else one for both.
    fixed_N1 = config.get("fixed_N1", config.get("fixed_N"))
    fixed_N2 = config.get("fixed_N2", config.get("fixed_N"))
    geno_cfg, pheno_cfg = config["genotype_config"], config["phenotype_config"]

    print(f"\nProcessing sumstats for {target_population['name']} and {source_population['name']}...")

    process_sumstats_folder(target_population["sumstats_path"], outdir, target_population["name"], colmap, fixed_N1, replicate=replicate)
    process_sumstats_folder(source_population["sumstats_path"], outdir, source_population["name"], colmap, fixed_N2, replicate=replicate)

    print("\nProcessing genotypes...")
    # A population without a valid genotype directory is skipped with a warning.
    for pop in (target_population, source_population):
        gpath = pop.get("genotype_path")
        if gpath and os.path.isdir(gpath):
            print(f"Processing genotypes for {pop['name']}...")
            geno_out = organize_genotype_files(gpath, outdir, geno_cfg, pop["name"])
            process_bim_fam(geno_out)
        else:
            print(f"Skipping genotypes for {pop['name']} (no valid genotype_path: {gpath!r}).")

    print("\nProcessing phenotypes...")
    handle_pheno_input(
        target_population["phenotype_path"], outdir, target_population["name"],
        pheno_cfg["target_population"], overwrite_existing=overwrite_existing
    )
    handle_pheno_input(
        source_population["phenotype_path"], outdir, source_population["name"],
        pheno_cfg["source_population"], overwrite_existing=overwrite_existing
    )

    print(f"\nAll preprocessing for BridgePRS complete. Results saved to: {outdir}")

if __name__=="__main__":
    main()