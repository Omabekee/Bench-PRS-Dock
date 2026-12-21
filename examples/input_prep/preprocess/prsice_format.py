#!/usr/bin/env python3
"""
Converts GWAS summary statistics, and optionally genotypes and phenotypes, into the
input format of PRSice-2 (SNP CHR BP A1 A2 BETA P). Column names of the raw files come
from a JSON config. Outputs go to the config's output_dir.

Usage (from examples/input_prep/):
    python preprocess/prsice_format.py --config preprocess/configs/prsice.sample_data.json
"""
import argparse
import os
import sys
import pandas as pd
import re
import gzip
import zipfile
import shutil
import json

print("Preprocessing data for PRSice (Non-interactive mode)...")

# --- Composite SNP IDs ---
# Some datasets use composite SNP IDs (rsXXXX:BP:REF:ALT). These are stripped to the plain rsID.
# Only IDs starting with rs\d+: are stripped; IDs like 1:564672:A:C are left alone.
# Duplicates are renamed (_dupN), never dropped: a .bim must keep the same length as its .bed.
COMPOSITE_RS_RE = re.compile(r"^(rs\d+):")

def strip_composite_id(snp_id):
    m = COMPOSITE_RS_RE.match(str(snp_id))
    return m.group(1) if m else snp_id

def uniquify_ids(ids):
    """Make IDs unique by renaming duplicates (append _dupN); never drops rows."""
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
    """Composite IDs encode alleles as rs:pos:REF:ALT or chr:pos:REF:ALT. Return the allele
    that is not A1 (A2), or '' if there is no allele suffix or A1 matches neither."""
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
    """Some simulated GWAS files have per-replicate columns (BETA_rep_N, SE_rep_N, P_rep_N).
    If `replicate` is set, copy the chosen replicate into plain BETA/SE/P columns when those
    are not already present. Case-insensitive."""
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
    """Symlink the .bed (large, never modified); copy the .bim (IDs are rewritten) and .fam.
    The source is never changed. Returns 'linked', 'copied' or 'skipped'."""
    if os.path.lexists(dst):
        if not overwrite:
            return "skipped"
        os.remove(dst)
    if dst.endswith(".bed"):
        os.symlink(os.path.realpath(src), dst)
        return "linked"
    shutil.copy(src, dst)
    return "copied"

def load_config(config_path):
    with open(config_path, 'r') as f:
        return json.load(f)


def detect_and_rename_columns(df, pop_name, column_mappings, replicate=None):
    """Non-interactive column mapping using config."""
    df.columns = df.columns.str.upper()

    df = select_replicate(df, replicate)

    column_mappings_upper = {k: v.upper() for k, v in column_mappings.items()}

    detected_mapping = {}

    for prsice_col, actual_col in column_mappings_upper.items():
        # A blank mapping value means unmapped, e.g. A2 when it is derived from the SNP ID below.
        if not str(actual_col).strip():
            continue
        if actual_col in df.columns:
            detected_mapping[actual_col] = prsice_col
        else:
            print(f" ERROR: Column '{actual_col}' not found in data for {pop_name}")
            print(f" Available columns: {list(df.columns)}")
            sys.exit(1)

    print(f"\n Column mapping for {pop_name}:")
    for original, mapped in detected_mapping.items():
        print(f"  - {original} -> {mapped}")

    df = df.rename(columns=detected_mapping)

    # Derive a missing A2 from the composite ID before stripping removes the allele suffix.
    if "A2" not in df.columns and "SNP" in df.columns and "A1" in df.columns:
        df = df.copy()
        df["A2"] = [derive_a2_from_id(s, a) for s, a in zip(df["SNP"], df["A1"])]

    REQUIRED_COLUMNS = ["SNP", "CHR", "BP", "A1", "A2", "BETA", "P"]
    missing_columns = [col for col in REQUIRED_COLUMNS if col not in df.columns]

    if missing_columns:
        print(f"\n ERROR: Missing required columns after mapping: {missing_columns}")
        sys.exit(1)

    df = df.copy()
    df["SNP"] = uniquify_ids([strip_composite_id(x) for x in df["SNP"]])

    return df[REQUIRED_COLUMNS]

def read_file(filepath):
    """Reads a file based on its extension and returns a DataFrame."""
    print(f"Attempting to read file: {filepath}")
    if filepath.endswith(".gz"):
        print("Reading as gzipped file.")
        with gzip.open(filepath, 'rt') as f:
            return pd.read_csv(f, sep=None, engine="python")

    elif filepath.endswith(".zip"):
        print("Reading as zip archive.")
        dfs = []
        with zipfile.ZipFile(filepath, 'r') as z:
            for filename in z.namelist():
                print(f"  - Reading file from zip: {filename}")
                if filename.lower().endswith((".txt", ".csv", ".tsv", ".dat", ".sumstats", ".gemma")):
                    with z.open(filename) as f:
                        df = pd.read_csv(f, sep=None, engine="python")
                        df["__source_file__"] = filename
                        dfs.append(df)
        if not dfs:
            raise ValueError(f"ERROR! No readable files found in ZIP: {filepath}")
        return pd.concat(dfs, ignore_index=True)

    elif filepath.endswith(".csv"):
        print("Reading as CSV file.")
        return pd.read_csv(filepath)

    elif filepath.endswith((".tsv", ".txt", ".dat", ".sumstats", ".gemma")):
        print("Reading as delimited text file.")
        return pd.read_csv(filepath, sep=r'\s+')

    elif filepath.endswith(".json"):
        print("Reading as JSON file.")
        return pd.read_json(filepath)

    else:
        print("Attempting to read with default CSV parser.")
        return pd.read_csv(filepath, sep=None, engine="python")

def process_sumstats_folder(path, out_base, pop_name, column_mappings, replicate=None):
    """Process summary statistics using config."""
    if os.path.isdir(path):
        print(f"\nDetected directory for {pop_name}: {path}")
        for fname in os.listdir(path):
            full_path = os.path.join(path, fname)
            if os.path.isfile(full_path):
                try:
                    df = read_file(full_path)
                    df = detect_and_rename_columns(df, pop_name, column_mappings, replicate)

                    out_dir = os.path.join(out_base, "sumstats", pop_name)
                    os.makedirs(out_dir, exist_ok=True)

                    base = os.path.splitext(os.path.basename(full_path))[0]
                    out_path = os.path.join(out_dir, f"{base}.txt")
                    df.to_csv(out_path, sep="\t", index=False)
                    print(f"Formatted summary statistics saved to: {out_path}")
                except Exception as e:
                    print(f"Skipping {full_path}: {e}")
    elif os.path.isfile(path):
        print(f"\nDetected file for {pop_name}: {path}")
        try:
            df = read_file(path)
            df = detect_and_rename_columns(df, pop_name, column_mappings, replicate)

            out_dir = os.path.join(out_base, "sumstats", pop_name)
            os.makedirs(out_dir, exist_ok=True)

            base = os.path.splitext(os.path.basename(path))[0]
            out_path = os.path.join(out_dir, f"{base}.txt")
            df.to_csv(out_path, sep="\t", index=False)
            print(f"Formatted summary statistics saved to: {out_path}")
        except Exception as e:
            print(f"Error processing {path}: {e}")
    else:
        print(f"ERROR: Path does not exist or is invalid: {path}")

def organize_genotype_files(geno_dir, output_base, genotype_config, target_pop_name, source_pop_name):
    """Organize genotype files using config."""
    population_reference = genotype_config["population_reference"]
    file_type = genotype_config["file_type"]

    if population_reference == "target_population":
        pop_name = target_pop_name
    elif population_reference == "source_population":
        pop_name = source_pop_name
    else:
        print(f"ERROR: Invalid population_reference: {population_reference}")
        sys.exit(1)

    geno_output = os.path.join(output_base, "genotypes", pop_name)
    os.makedirs(geno_output, exist_ok=True)

    if file_type in ("per_chromosome", "multi_chromosome"):
        print("Detected per-chromosome genotype files.")
        all_bed_files = [f for f in os.listdir(geno_dir) if f.endswith(".bed")]
        for f in all_bed_files:
            m = re.findall(r'chr([0-9]+)', f)
            if not m:
                print(f"WARNING! Could not parse chromosome from {f}; skipping")
                continue
            chrom = m[0]
            chr_dir = os.path.join(geno_output, f"chr{chrom}")
            os.makedirs(chr_dir, exist_ok=True)
            base = f[:-4]  # prefix taken from the .bed, e.g. AFR_chr22
            for ext in [".bed", ".bim", ".fam"]:
                src = os.path.join(geno_dir, base + ext)
                dst = os.path.join(chr_dir, base + ext)
                if os.path.exists(src):
                    action = _place_geno_file(src, dst)
                    print(f"{action}: {src} -> {dst}")
                else:
                    print(f"WARNING! Missing file: {src}")
    else:
        print("Detected single merged genotype file.")
        for ext in [".bed", ".bim", ".fam"]:
            matching_files = [f for f in os.listdir(geno_dir) if f.endswith(ext)]
            if len(matching_files) == 1:
                src = os.path.join(geno_dir, matching_files[0])
                dst = os.path.join(geno_output, matching_files[0])
                action = _place_geno_file(src, dst)
                print(f"{action}: {src} -> {dst}")
            elif len(matching_files) == 0:
                print(f"ERROR: Missing .{ext} genotype file in {geno_dir}")
            else:
                print(f"WARNING! Multiple .{ext} files found. Please ensure only one set is present.")

    return pop_name

def process_bim_fam(geno_output):
    """Strip composite IDs in every .bim and normalize every .fam under geno_output, in a
    merged dir or per-chromosome subdirs. Symlinks are skipped: the source is never modified."""
    n_bim = 0
    for root, _, files in os.walk(geno_output):
        for f in files:
            path = os.path.join(root, f)
            if os.path.islink(path):
                continue  # never rewrite a symlinked .bed (would corrupt the source)
            if f.endswith(".bim"):
                df_bim = pd.read_csv(path, sep=r"\s+", engine='python', header=None)
                if df_bim.shape[1] != 6:
                    print(f"ERROR: {path} must have 6 columns, found {df_bim.shape[1]}")
                    sys.exit(1)
                df_bim[2] = df_bim[2].astype(int)
                df_bim[1] = uniquify_ids([strip_composite_id(x) for x in df_bim[1]])
                df_bim.to_csv(path, sep="\t", index=False, header=False)
                n_bim += 1
            elif f.endswith(".fam"):
                df_fam = pd.read_csv(path, sep=r"\s+", engine='python', header=None)
                if df_fam.shape[1] < 6:
                    df_fam = df_fam.reindex(columns=range(6), fill_value=0)
                df_fam.to_csv(path, sep="\t", index=False, header=False)
    print(f"Processed {n_bim} .bim file(s) under {geno_output}")


def classify_pheno_columns(df):
    """Classify phenotype columns as binary or quantitative."""
    exclude_cols = {'FID', 'IID', 'SEX', 'SEX1000G', 'FAMILY.ID', 'POP', 'SUPER_POP', 'SEXCHANGE'}
    binary_cols = []
    quant_cols = []

    for col in df.columns:
        col_upper = col.upper()
        if col_upper in exclude_cols:
            continue
        unique_vals = df[col].dropna().unique()
        if all(val in [0, 1] for val in unique_vals) or all(val in [1, 2] for val in unique_vals):
            binary_cols.append(col)
        elif pd.api.types.is_numeric_dtype(df[col]):
            quant_cols.append(col)

    return binary_cols, quant_cols

def indexed_out_path(out_dir, prefix, pop_name, file_idx, overwrite_existing):
    """
    overwrite_existing=True  -> always <prefix>_<pop>.txt (overwrites)
    overwrite_existing=False -> file #1: <prefix>_<pop>.txt, file #2: ..._<pop>_2.txt, etc
    """
    if overwrite_existing or file_idx == 1:
        return os.path.join(out_dir, f"{prefix}_{pop_name}.txt")
    return os.path.join(out_dir, f"{prefix}_{pop_name}_{file_idx}.txt")


def process_pheno_file(df, output_dir, pop_name, phenotype_config, file_idx=1, overwrite_existing=True):
    """Process phenotype file using config."""
    df.columns = df.columns.str.strip()
    col_map = {col.upper(): col for col in df.columns}
    df.columns = [col.upper() for col in df.columns]

    if "FID" not in df.columns or "IID" not in df.columns:
        raise ValueError("FID or IID column missing.")

    fid = col_map["FID"]
    iid = col_map["IID"]

    binary_cols, quant_cols = classify_pheno_columns(df)

    print(f"\nProcessing phenotype file for population: {pop_name}")
    print(f"Binary phenotype columns detected: {binary_cols}")
    print(f"Quantitative phenotype columns detected: {quant_cols}")

    pheno_out_dir = os.path.join(output_dir, "phenotypes")
    os.makedirs(pheno_out_dir, exist_ok=True)

    if phenotype_config.get("binary_traits") and phenotype_config["binary_traits"]:
        config_binary_lower = [trait.lower() for trait in phenotype_config["binary_traits"]]
        selected_binary = [col for col in binary_cols if col.lower() in config_binary_lower]

        if selected_binary:
            df_bin = df[[fid, iid] + selected_binary].rename(columns=col_map)
            bin_path = indexed_out_path(pheno_out_dir, "pheno_bin", pop_name, file_idx, overwrite_existing)
            df_bin.to_csv(bin_path, sep="\t", index=False)
            print(f"Saved binary phenotypes: {bin_path}")
        else:
            print(f"WARNING: No selected binary traits found in data for {pop_name}")

    if phenotype_config.get("quantitative_traits") and phenotype_config["quantitative_traits"]:
        config_quant_lower = [trait.lower() for trait in phenotype_config["quantitative_traits"]]
        selected_quant = [col for col in quant_cols if col.lower() in config_quant_lower]

        if selected_quant:
            df_quant = df[[fid, iid] + selected_quant].rename(columns=col_map)
            quant_path = indexed_out_path(pheno_out_dir, "pheno_quant", pop_name, file_idx, overwrite_existing)
            df_quant.to_csv(quant_path, sep="\t", index=False)
            print(f"Saved quantitative phenotypes: {quant_path}")
        else:
            print(f"WARNING: No selected quantitative traits found in data for {pop_name}")


def detect_pheno_file(pheno_path):
    """Read phenotype file, detect delimiter, and enforce header presence."""
    def try_read(filepath, delimiter):
        try:
            df = pd.read_csv(filepath, sep=delimiter, engine="python")
            if df.shape[0] == 0 or df.columns.str.upper().isin(["FID", "IID"]).sum() < 2:
                raise ValueError
            return df
        except Exception:
            raise ValueError("ERROR! Failed to read phenotype file.")

    if pheno_path.endswith(".zip"):
        with zipfile.ZipFile(pheno_path, 'r') as zip_ref:
            zip_ref.extractall("temp_pheno_extracted")
            for fname in zip_ref.namelist():
                if fname.lower().endswith((".txt", ".dat", ".csv", ".eur", ".afr", ".amr", ".eas", ".sas", ".pheno")):
                    pheno_path = os.path.join("temp_pheno_extracted", fname)
                    break

    if pheno_path.endswith(".gz"):
        with gzip.open(pheno_path, 'rt') as f:
            return try_read(f, "\t")

    for delim in ["\t", r"\s+", ","]:
        try:
            return try_read(pheno_path, delim)
        except ValueError:
            continue

    raise ValueError("ERROR! Could not parse phenotype file.")

def main():
    parser = argparse.ArgumentParser(description="Preprocess inputs for PRSice.")
    parser.add_argument("--config", required=True)
    args = parser.parse_args()

    try:
        config_path = args.config
        print(f"Loading config from: {config_path}")
        config = load_config(config_path)

        print("Loading PRSice configuration...")
        prsice_config = config["prsice"]

        print("Loading pre-processing configuration...")
        pre_processing_config = prsice_config["pre_processing"]

        output_dir = pre_processing_config["output_dir"]
        column_mappings = pre_processing_config["column_mappings"]
        genotype_config = pre_processing_config["genotype_config"]
        processing_options = pre_processing_config["options"]
        overwrite_existing = processing_options.get("overwrite_existing", True)
        replicate = processing_options.get("replicate")

        target_pop = pre_processing_config["target_population"]
        print(f"\n{'='*50}")
        print(f"Processing TARGET population: {target_pop['name']}")
        print(f"{'='*50}")

        print("Processing target population summary statistics...")
        target_sumstats_path = os.path.join(os.getcwd(), target_pop["sumstats_path"])
        process_sumstats_folder(target_sumstats_path, output_dir, target_pop["name"], column_mappings, replicate)
        print("Finished processing target population summary statistics.")

        source_pop = pre_processing_config["source_population"]
        print(f"\n{'='*50}")
        print(f"Processing SOURCE population: {source_pop['name']}")
        print(f"{'='*50}")

        print("Processing source population summary statistics...")
        source_sumstats_path = os.path.join(os.getcwd(), source_pop["sumstats_path"])
        process_sumstats_folder(source_sumstats_path, output_dir, source_pop["name"], column_mappings, replicate)
        print("Finished processing source population summary statistics.")

        print("Organizing genotype files...")
        raw_gp = target_pop.get("genotype_path")
        genotype_path = os.path.join(os.getcwd(), raw_gp) if raw_gp else None
        # A missing or absent genotype path is skipped with a warning instead of failing.
        if genotype_path and os.path.exists(genotype_path):
            print(f"Organizing genotypes from {genotype_path}")
            genotype_pop_name = organize_genotype_files(genotype_path, output_dir, genotype_config, target_pop["name"], source_pop["name"])
            print("Finished organizing genotype files.")

            print("\nProcessing .bim and .fam files...")
            geno_out_path = os.path.join(output_dir, "genotypes", genotype_pop_name)
            process_bim_fam(geno_out_path)
            print("Finished processing .bim and .fam files.")
        else:
            print(f"Warning: Skipping genotypes (no valid genotype_path: {raw_gp!r}).")

        # Phenotype path may be a single file or a folder of files.
        import glob

        if processing_options.get("process_binary_phenotypes") or processing_options.get("process_quantitative_phenotypes"):
            print("\nProcessing target population phenotype...")
            target_pheno_path = os.path.join(os.getcwd(), target_pop["phenotype_path"])
            print(f"Processing target population phenotype: {target_pheno_path}")

            if os.path.isdir(target_pheno_path):
                pheno_files = sorted(glob.glob(os.path.join(target_pheno_path, "*.*")))

                if not pheno_files:
                    print(f"Warning: No phenotype files found in {target_pheno_path}")

                for idx, f in enumerate(pheno_files, start=1):
                    try:
                        print(f" -> Reading phenotype file #{idx}: {f}")
                        df = detect_pheno_file(f)
                        phenotype_config = pre_processing_config["phenotype_config"]["target_population"]
                        process_pheno_file(
                            df,
                            output_dir,
                            target_pop["name"],
                            phenotype_config,
                            file_idx=idx,
                            overwrite_existing=overwrite_existing
                        )
                    except Exception as e:
                        print(f"Error processing target phenotype file {f}: {e}")

            elif os.path.isfile(target_pheno_path):
                try:
                    print(f" -> Reading phenotype file: {target_pheno_path}")
                    df = detect_pheno_file(target_pheno_path)
                    phenotype_config = pre_processing_config["phenotype_config"]["target_population"]
                    process_pheno_file(
                        df,
                        output_dir,
                        target_pop["name"],
                        phenotype_config,
                        file_idx=1,
                        overwrite_existing=overwrite_existing
                    )
                except Exception as e:
                    print(f"Error processing target phenotype file: {e}")

            print("\nProcessing source population phenotype...")
            source_pheno_path = os.path.join(os.getcwd(), source_pop["phenotype_path"])
            print(f"Processing source population phenotype: {source_pheno_path}")

            if os.path.isdir(source_pheno_path):
                pheno_files = sorted(glob.glob(os.path.join(source_pheno_path, "*.*")))

                if not pheno_files:
                    print(f"Warning: No phenotype files found in {source_pheno_path}")

                for idx, f in enumerate(pheno_files, start=1):
                    try:
                        print(f" -> Reading phenotype file #{idx}: {f}")
                        df = detect_pheno_file(f)
                        phenotype_config = pre_processing_config["phenotype_config"]["source_population"]
                        process_pheno_file(
                            df,
                            output_dir,
                            source_pop["name"],
                            phenotype_config,
                            file_idx=idx,
                            overwrite_existing=overwrite_existing
                        )
                    except Exception as e:
                        print(f"Error processing source phenotype file {f}: {e}")

            elif os.path.isfile(source_pheno_path):
                try:
                    print(f" -> Reading phenotype file: {source_pheno_path}")
                    df = detect_pheno_file(source_pheno_path)
                    phenotype_config = pre_processing_config["phenotype_config"]["source_population"]
                    process_pheno_file(
                        df,
                        output_dir,
                        source_pop["name"],
                        phenotype_config,
                        file_idx=1,
                        overwrite_existing=overwrite_existing
                    )
                except Exception as e:
                    print(f"Error processing source phenotype file: {e}")

        print(f"\nAll preprocessing for PRSice complete and saved to: {output_dir}")

    except Exception as e:
        print(f"FATAL: An unexpected error occurred during preprocessing: {e}")
        import traceback
        traceback.print_exc()
        sys.exit(1)

if __name__ == "__main__":
    main()