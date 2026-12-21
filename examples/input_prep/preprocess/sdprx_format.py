"""
Puts GWAS summary statistics (and, when configured, genotypes, phenotypes and covariates)
into the format SDPRX expects: SNP A1 A2 N Z per population. Driven by a JSON config with
the column names of the raw files; writes to the config's output_dir.

Usage (from examples/input_prep/):
    python preprocess/sdprx_format.py --config preprocess/configs/sdprx.sample_data.json
"""
import json
import os
import sys
import pandas as pd
import re
import gzip
import zipfile
import shutil

print("Preprocessing data for SDPRX (Non-interactive mode)...")

# Composite SNP IDs (rsXXXX:BP:REF:ALT) are stripped to the plain rsID, because SDPRX matches
# SNP IDs to its rsID-based LD reference. Only rs\d+: IDs are stripped; position IDs such as
# 1:564672:A:C are left alone. Duplicates are renamed, not dropped, to keep the .bim the same
# length as the .bed.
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
    """Composite IDs encode alleles as rs:pos:REF:ALT. Return the suffix allele that is not A1 (A2).
    Returns '' if the ID has no allele suffix or A1 matches neither (the row is dropped later)."""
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
    """Some sumstats carry per-replicate columns (BETA_rep_N, SE_rep_N, P_rep_N) and no plain
    BETA/SE/P. If options.replicate (int) is set, copy the chosen replicate to plain BETA/SE/P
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
        os.symlink(os.path.abspath(src), dst)
        return "linked"
    shutil.copy2(src, dst)
    return "copied"

def load_config(config_path):
    with open(config_path, 'r') as f:
        return json.load(f)

# --- Summary statistics ---
def detect_and_rename_columns(df, pop_name, column_mappings, fixed_N=None):
    df.columns = [col.strip().upper() for col in df.columns]

    # An empty mapping value ("") means the column is not provided.
    column_mappings_upper = {str(k).upper(): (str(v).upper().strip() if v is not None else "")
                             for k, v in column_mappings.items()}

    if isinstance(fixed_N, str) and fixed_N.strip().isdigit():
        fixed_N = int(fixed_N.strip())

    detected_mapping = {}

    for std_col, actual_col in column_mappings_upper.items():
        if not actual_col:
            # N and Z can be derived; A2 can be derived from a composite SNP ID.
            if std_col not in ("N", "Z", "A2"):
                raise ValueError(f"[{pop_name}] ERROR: No mapping provided for required column '{std_col}'.")
        else:
            if actual_col in df.columns:
                detected_mapping[actual_col] = std_col
            elif std_col in ("Z", "N"):
                # Z is computed below; N falls back to fixed_N.
                pass
            else:
                raise ValueError(f"[{pop_name}] ERROR: Column '{actual_col}' not found in sumstats.")

        if std_col == "N" and "N" not in df.columns and "N" not in detected_mapping.values():
            if isinstance(fixed_N, dict) and pop_name in fixed_N:
                df["N"] = int(fixed_N[pop_name])
                detected_mapping["N"] = "N"
            elif isinstance(fixed_N, int):
                df["N"] = int(fixed_N)
                detected_mapping["N"] = "N"
            else:
                raise ValueError(f"[{pop_name}] ERROR: Missing N column and no fixed_N provided.")

    df = df.rename(columns=detected_mapping)
    df = df.loc[:, ~df.columns.duplicated()]

    if "Z" not in df.columns:
        effect_cols = {"BETA", "LOG_ODDS", "B", "EFFECT"}
        se_cols = {"SE", "STDERR", "SE_BETA"}

        effect_col = next((c for c in df.columns if c.upper() in effect_cols), None)
        se_col = next((c for c in df.columns if c.upper() in se_cols), None)

        if effect_col and se_col:
            df["Z"] = df[effect_col] / df[se_col]
            print(f"[{pop_name}] Computed Z = {effect_col}/{se_col}")
        else:
            raise ValueError(f"[{pop_name}] ERROR: Missing Z and no effect/SE available to compute it.")

    # Derive A2 from a composite SNP ID when no A2 column was mapped. This must run before
    # the IDs are stripped, which removes the allele suffix.
    if "A2" not in df.columns and {"SNP", "A1"} <= set(df.columns):
        df["A2"] = [derive_a2_from_id(s, a) for s, a in zip(df["SNP"], df["A1"])]

    REQUIRED_COLUMNS = ["SNP", "A1", "A2", "N", "Z"]
    missing = [col for col in REQUIRED_COLUMNS if col not in df.columns]
    if missing:
        raise ValueError(f"[{pop_name}] ERROR: Missing required columns after processing: {missing}")

    out = df[REQUIRED_COLUMNS].copy()
    # Drop rows whose A2 could not be derived.
    before = len(out)
    out = out[out["A2"].astype(str).str.len() > 0].copy()
    if len(out) < before:
        print(f"[{pop_name}] dropped {before - len(out)} row(s) with unresolved A2")
    stripped = [strip_composite_id(x) for x in out["SNP"]]
    n_dup = len(stripped) - len(set(stripped))
    out["SNP"] = uniquify_ids(stripped)
    print(f"[{pop_name}] sumstats: stripped composite SNP IDs, renamed {n_dup} duplicate(s)")
    return out


def read_file(filepath):
    filepath_lower = filepath.lower()
    if filepath_lower.endswith(".gz"):
        with gzip.open(filepath, 'rt') as f:
            return pd.read_csv(f, sep=None, engine="python")
    elif filepath_lower.endswith(".zip"):
        dfs = []
        with zipfile.ZipFile(filepath, 'r') as z:
            for filename in z.namelist():
                if filename.lower().endswith((".txt",".csv",".tsv",".dat",".sumstats",".gemma")):
                    with z.open(filename) as f:
                        df = pd.read_csv(f, sep=None, engine="python")
                        df["__source_file__"] = filename
                        dfs.append(df)
        if not dfs:
            raise ValueError(f"ERROR! No readable files found in ZIP: {filepath}")
        return pd.concat(dfs, ignore_index=True)
    elif filepath_lower.endswith(".csv"):
        return pd.read_csv(filepath)
    elif filepath_lower.endswith((".tsv",".txt",".dat",".sumstats",".gemma")):
        return pd.read_csv(filepath, sep=r'\s+')
    elif filepath_lower.endswith(".json"):
        return pd.read_json(filepath)
    else:
        return pd.read_csv(filepath, sep=None, engine="python")


def process_sumstats_folder(path, out_base, pop_name, column_mappings, fixed_N=None, replicate=None):
    """Process one sumstats file or folder non-interactively using config mappings."""
    def process_file(full_path):
        df = read_file(full_path)
        df = select_replicate(df, replicate)
        df = detect_and_rename_columns(df, pop_name, column_mappings, fixed_N)
        out_dir = os.path.join(out_base, "sumstats", pop_name)
        os.makedirs(out_dir, exist_ok=True)
        base = os.path.splitext(os.path.basename(full_path))[0]
        out_path = os.path.join(out_dir, f"{base}.txt")
        df.to_csv(out_path, sep="\t", index=False)
        print(f"[Sumstats] Saved: {out_path}")

    if os.path.isfile(path):
        process_file(path)
    elif os.path.isdir(path):
        for fname in os.listdir(path):
            full_path = os.path.join(path, fname)
            if os.path.isfile(full_path):
                try:
                    process_file(full_path)
                except Exception as e:
                    print(f"[Sumstats] Skipping {full_path}: {e}")
    else:
        print(f"ERROR: Invalid sumstats path {path}")


def organize_genotype_files(geno_dir, output_base, geno_cfg, pop_name):
    """
    Organize genotype files into output/genotypes/<pop_name>.
    Supports merged or per-chromosome.
    """
    file_type = geno_cfg.get("file_type", "merged")
    geno_output = os.path.join(output_base, "genotypes", pop_name)
    os.makedirs(geno_output, exist_ok=True)

    if file_type == "per_chromosome":
        files = [f for f in os.listdir(geno_dir) if f.endswith((".bed", ".bim", ".fam"))]
        bases = set(os.path.splitext(f)[0] for f in files)

        for base in bases:
            for ext in [".bed", ".bim", ".fam"]:
                src = os.path.join(geno_dir, f"{base}{ext}")
                dst = os.path.join(geno_output, f"{base}{ext}")
                if os.path.exists(src):
                    action = _place_geno_file(src, dst)
                    print(f"[Genotype] {action} ({'symlink' if action=='linked' else 'copy'}) {src} -> {dst}")

    else:  # merged
        for ext in [".bed", ".bim", ".fam"]:
            matches = [f for f in os.listdir(geno_dir) if f.endswith(ext)]
            if len(matches) == 1:
                src = os.path.join(geno_dir, matches[0])
                dst = os.path.join(geno_output, matches[0])
                action = _place_geno_file(src, dst)
                print(f"[Genotype] {action} ({'symlink' if action=='linked' else 'copy'}) {src} -> {dst}")
            elif len(matches) == 0:
                raise ValueError(f"ERROR: Missing .{ext} in {geno_dir}")
            else:
                raise ValueError(f"ERROR: Multiple .{ext} found in {geno_dir}. Check config file_type.")

    return geno_output


def process_bim_fam(geno_output):
    """Validate and standardize .bim and .fam in geno_output."""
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
                print(f"[Genotype] Processed {file} -> stripped IDs, renamed {n_dup} dup(s) (6 cols)")
            else:
                raise ValueError(f"ERROR: {file} must have 6 columns, found {df_bim.shape[1]}")

        if file.endswith(".fam"):
            df_fam = pd.read_csv(file_path, sep=r"\s+", header=None)
            if df_fam.shape[1] < 6:
                df_fam = df_fam.reindex(columns=range(6), fill_value=0)
            df_fam.to_csv(file_path, sep="\t", index=False, header=False)
            print(f"[Genotype] Processed {file} (6 cols)")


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
    """Save phenotype subsets (binary and quantitative) as specified in config."""
    pheno_out = os.path.join(output_dir, "phenotypes")
    os.makedirs(pheno_out, exist_ok=True)

    fid, iid = "FID", "IID"
    if fid not in df.columns or iid not in df.columns:
        raise ValueError(f"[{pop_name}] phenotype file must include FID and IID")

    if pheno_cfg.get("binary_traits"):
        keep = [c for c in df.columns if c.lower() in [t.lower() for t in pheno_cfg["binary_traits"]]]
        if keep:
           out_file = next_indexed_path(pheno_out, "pheno_bin", pop_name, overwrite_existing=overwrite_existing)
           df[[fid, iid] + keep].to_csv(out_file, sep="\t", index=False)
           print(f"Saved binary phenotypes: {out_file}")

    if pheno_cfg.get("quantitative_traits"):
        keep = [c for c in df.columns if c.lower() in [t.lower() for t in pheno_cfg["quantitative_traits"]]]
        if keep:
            out_file = next_indexed_path(pheno_out, "pheno_quant", pop_name, overwrite_existing=overwrite_existing)
            df[[fid, iid] + keep].to_csv(out_file, sep="\t", index=False)
            print(f"Saved quantitative phenotypes: {out_file}")

def handle_pheno_input(pheno_path, output_dir, pop_name, pheno_cfg, overwrite_existing=True):
    processed = 0

    if os.path.isfile(pheno_path):
        df = detect_pheno_file(pheno_path)
        process_pheno_file(df, output_dir, pop_name, pheno_cfg, overwrite_existing=overwrite_existing)
        return 1

    elif os.path.isdir(pheno_path):
        for f in os.listdir(pheno_path):
            full_path = os.path.join(pheno_path, f)

            if not os.path.isfile(full_path):
                continue

            ok_ext = f.lower().endswith((".txt", ".csv", ".dat", ".pheno"))

            # Also accept files named by population, such as pheno_test.AFR. The population
            # must appear as a separate token in the file name.
            f_upper = f.upper()
            pop_upper = pop_name.upper()
            token_pop = (
                f_upper.endswith(f".{pop_upper}") or
                f_upper.endswith(f"_{pop_upper}") or
                f"_{pop_upper}_" in f_upper
            )

            # Do not treat covariate files as phenotypes.
            looks_like_cov = ("COV" in f_upper)

            ok_pop = token_pop and not looks_like_cov

            if ok_ext or ok_pop:
                df = detect_pheno_file(full_path)
                process_pheno_file(df, output_dir, pop_name, pheno_cfg, overwrite_existing=overwrite_existing)
                processed += 1

        return processed


# --- Covariates ---
def process_covariate_file(cov_file, output_dir, pop_name, covariate_cols=None):
    """Process covariates based on config column list (FID + IID + selected)."""
    if not os.path.isfile(cov_file):
        print(f"Warning: Skipping missing covariate file: {cov_file}")
        return

    try:
        df = pd.read_csv(cov_file, sep=None, engine="python")
    except Exception:
        try: df = pd.read_csv(cov_file, sep="\t")
        except Exception: df = pd.read_csv(cov_file, sep=",")

    df.columns = [c.strip() for c in df.columns]

    if "IID" not in df.columns:
        raise ValueError(f"[{cov_file}] Missing IID column!")
    if "FID" not in df.columns:
        df["FID"] = df["IID"]

    if covariate_cols:
        keep = [c for c in df.columns if c.lower() in [t.lower() for t in covariate_cols]]
    else:
        keep = [c for c in df.columns if c not in ["FID","IID"]]

    if not keep:
        print(f"Warning: No covariates selected for {cov_file}.")
        return

    out_dir = os.path.join(output_dir, "phenotypes")
    os.makedirs(out_dir, exist_ok=True)
    out_file = os.path.join(out_dir, f"cov_{pop_name}.txt")
    df_out = df[["FID","IID"] + keep]
    df_out.to_csv(out_file, sep="\t", index=False)
    print(f"Saved covariates: {out_file}")

# --- Main ---
def _config_path_from_argv(argv):
    """Config path from `--config <file>` (or `--config=<file>`) or a single positional argument."""
    import argparse
    ap = argparse.ArgumentParser(description="Format input files for SDPRX from a JSON config.")
    ap.add_argument("config_pos", nargs="?", help="config file (positional form)")
    ap.add_argument("--config", dest="config_opt", help="config file")
    a = ap.parse_args(argv)
    path = a.config_opt or a.config_pos
    if not path:
        ap.error("give the config file with --config <file>")
    return path


def main():
    config = load_config(_config_path_from_argv(sys.argv[1:]))["sdprx"]["pre_processing"]
    overwrite_existing = config.get("options", {}).get("overwrite_existing", True)
    replicate = config.get("options", {}).get("replicate")

    target_population, source_population = config["target_population"], config["source_population"]
    outdir = config["output_dir"]
    colmap = config["column_mappings"]
    geno_cfg = config["genotype_config"]
    pheno_cfg = config["phenotype_config"]
    cov_cfg = config.get("covariate_config", {})

    print(f"\nProcessing sumstats for {target_population['name']} and {source_population['name']}...")

    fixed_N1 = config.get("fixed_N1")
    fixed_N2 = config.get("fixed_N2")

    if isinstance(fixed_N1, str) and fixed_N1.strip().isdigit():
        fixed_N1 = int(fixed_N1.strip())
    if isinstance(fixed_N2, str) and fixed_N2.strip().isdigit():
        fixed_N2 = int(fixed_N2.strip())

    process_sumstats_folder(target_population["sumstats_path"], outdir, target_population["name"], colmap, fixed_N1, replicate=replicate)
    process_sumstats_folder(source_population["sumstats_path"], outdir, source_population["name"], colmap, fixed_N2, replicate=replicate)

    print("\nProcessing genotypes...")
    valid_geno = 0

    if target_population.get("genotype_path") and os.path.exists(target_population["genotype_path"]):
        geno_out1 = organize_genotype_files(target_population["genotype_path"], outdir, geno_cfg, target_population["name"])
        process_bim_fam(geno_out1)
        valid_geno += 1
    else:
        print(f"Warning: Skipping genotypes for {target_population['name']} (no path provided).")

    if source_population.get("genotype_path") and os.path.exists(source_population["genotype_path"]):
        geno_out2 = organize_genotype_files(source_population["genotype_path"], outdir, geno_cfg, source_population["name"])
        process_bim_fam(geno_out2)
        valid_geno += 1
    else:
        print(f"Warning: Skipping genotypes for {source_population['name']} (no path provided).")

    if valid_geno == 0:
        print("Warning: No genotype paths provided; skipping genotype prep "
              "(OK if you are reusing already-prepared genotypes).")

    print("\nProcessing phenotypes...")
    valid_pheno = 0

    if target_population.get("phenotype_path") and os.path.exists(target_population["phenotype_path"]):
        handle_pheno_input(
            target_population["phenotype_path"],
            outdir,
            target_population["name"],
            pheno_cfg["target_population"],
            overwrite_existing=overwrite_existing
        )
        valid_pheno += 1
    else:
        print(f"Warning: Skipping phenotypes for {target_population['name']} (no path provided).")

    if source_population.get("phenotype_path") and os.path.exists(source_population["phenotype_path"]):
        handle_pheno_input(
            source_population["phenotype_path"],
            outdir,
            source_population["name"],
            pheno_cfg["source_population"],
            overwrite_existing=overwrite_existing
        )
        valid_pheno += 1
    else:
        print(f"Warning: Skipping phenotypes for {source_population['name']} (no path provided).")

    if valid_pheno == 0:
        print("Warning: No phenotype paths provided; skipping phenotype prep "
              "(OK if you are reusing already-prepared phenotypes).")

    print("\nProcessing covariates (optional)...")
    valid_cov = 0

    if target_population.get("covariate_path") and os.path.exists(target_population["covariate_path"]):
        process_covariate_file(target_population["covariate_path"], outdir, target_population["name"], cov_cfg.get("target_population"))
        valid_cov += 1
    else:
        print(f"Warning: Skipping covariates for {target_population['name']} (no path provided).")

    if source_population.get("covariate_path") and os.path.exists(source_population["covariate_path"]):
        process_covariate_file(source_population["covariate_path"], outdir, source_population["name"], cov_cfg.get("source_population"))
        valid_cov += 1
    else:
        print(f"Warning: Skipping covariates for {source_population['name']} (no path provided).")

    if valid_cov == 0:
        print("Warning: No valid covariate paths provided for any population. Proceeding without covariates.")

    print("\nAll SDPRX preprocessing complete. Output saved to:", outdir)


if __name__=="__main__":
    main()
