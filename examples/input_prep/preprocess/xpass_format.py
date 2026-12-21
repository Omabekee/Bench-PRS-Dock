#!/usr/bin/env python3
"""
Converts GWAS summary statistics, and optionally genotypes and covariates, into the
input format of XPASS and XPASS+ (SNP A1 A2 N Z). Settings are read from the "xpass" or
"xpass_plus" key of a JSON config. Outputs go to the config's output_dir.

Usage (from examples/input_prep/):
    python preprocess/xpass_format.py --config preprocess/configs/xpass.sample_data.json
"""
import os
import gzip
import shutil
import pandas as pd
import re
import zipfile
import json
import argparse
import tarfile
import subprocess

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

def _place_geno_file(src, dst, overwrite=True):
    """Symlink the .bed (large, never modified); copy the .bim (IDs are rewritten) and .fam.
    The source is never changed. Returns 'linked', 'copied' or 'skipped'."""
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


def extract_if_compressed(input_path, category, output_base, pop_name=None):
    """
    Extracts or decompresses compressed inputs (.zip, .tar.gz, .tgz, .gz) recursively.
    Automatically flattens single-folder zips/tars and decompresses nested .gz files.
    Works for sumstats, genotypes, and covariates.
    """
    if not os.path.exists(input_path):
        raise FileNotFoundError(f"Input path not found: {input_path}")

    target_dir = os.path.join(output_base, category)
    if pop_name:
        target_dir = os.path.join(target_dir, pop_name)
    os.makedirs(target_dir, exist_ok=True)

    # Recursive decompression inside target_dir only.
    def decompress_all_in_dir(directory):
        for root, _, files in os.walk(directory):
            for f in files:
                fpath = os.path.join(root, f)
                low = f.lower()

                if low.endswith(".gz") and not low.endswith(".tar.gz"):
                    dst = os.path.join(root, os.path.splitext(f)[0])
                    with gzip.open(fpath, "rb") as f_in, open(dst, "wb") as f_out:
                        shutil.copyfileobj(f_in, f_out)
                    os.remove(fpath)
                    print(f"Decompressed: {fpath}")

                elif low.endswith(".zip"):
                    with zipfile.ZipFile(fpath, "r") as z:
                        z.extractall(root)
                    os.remove(fpath)
                    print(f"Extracted ZIP: {fpath}")

                elif low.endswith((".tar.gz", ".tgz")):
                    with tarfile.open(fpath, "r:gz") as tar:
                        tar.extractall(root)
                    os.remove(fpath)
                    print(f"Extracted TAR.GZ: {fpath}")

        # Flatten single-folder structures
        for sub in [os.path.join(directory, d) for d in os.listdir(directory)
                    if os.path.isdir(os.path.join(directory, d))]:
            inner = os.listdir(sub)
            if len(inner) > 0 and all(os.path.isfile(os.path.join(sub, x)) for x in inner):
                for item in inner:
                    shutil.move(os.path.join(sub, item), directory)
                shutil.rmtree(sub)
                print(f"Flattened: {sub}")

    # --- Case 1: input_path is a directory ---
    if os.path.isdir(input_path):
        for item in os.listdir(input_path):
            src = os.path.join(input_path, item)
            dst = os.path.join(target_dir, item)
            if os.path.isdir(src):
                shutil.copytree(src, dst, dirs_exist_ok=True)
            else:
                shutil.copy2(src, dst)
        decompress_all_in_dir(target_dir)
        print(f"Copied & processed directory for {pop_name} -> {target_dir}")
        return target_dir

    # --- Case 2: input_path is a compressed file ---
    lower = input_path.lower()
    copied_file = os.path.join(target_dir, os.path.basename(input_path))
    shutil.copy2(input_path, copied_file)

    if lower.endswith(".zip"):
        with zipfile.ZipFile(copied_file, "r") as z:
            z.extractall(target_dir)
    elif lower.endswith((".tar.gz", ".tgz")):
        with tarfile.open(copied_file, "r:gz") as tar:
            tar.extractall(target_dir)
    elif lower.endswith(".gz"):
        decompressed_name = os.path.splitext(os.path.basename(copied_file))[0]
        out_file = os.path.join(target_dir, decompressed_name)
        with gzip.open(copied_file, "rb") as f_in, open(out_file, "wb") as f_out:
            shutil.copyfileobj(f_in, f_out)
    else:
        # Not compressed: the staged copy is the data itself and must be kept.
        copied_file = None

    if copied_file and os.path.exists(copied_file):
        os.remove(copied_file)  # staged archive only, after extraction
    decompress_all_in_dir(target_dir)
    print(f"Extracted and cleaned compressed file for {pop_name} -> {target_dir}")
    return target_dir


def read_file(filepath):
    """
    Reads a file based on its extension and returns a DataFrame.
    Supports: .gz, .zip (multi-file), .csv, .tsv, .txt, .dat, .json, .sumstats, .gemma
    """

    filepath_lower = filepath.lower()

    if filepath_lower.endswith(".gz"):
        with gzip.open(filepath, 'rt') as f:
            return pd.read_csv(f, sep=None, engine="python")

    elif filepath_lower.endswith(".zip"):
        dfs = []
        with zipfile.ZipFile(filepath, 'r') as z:
            for filename in z.namelist():
                if filename.lower().endswith((".txt", ".csv", ".tsv", ".dat", ".sumstats", ".gemma")):
                    with z.open(filename) as f:
                        df = pd.read_csv(f, sep=None, engine="python")
                        df["__source_file__"] = filename
                        dfs.append(df)
        if not dfs:
            raise ValueError(f"ERROR! No readable files found in ZIP: {filepath}")
        return pd.concat(dfs, ignore_index=True)

    elif filepath_lower.endswith(".csv"):
        return pd.read_csv(filepath)

    elif filepath_lower.endswith((".tsv", ".txt", ".dat", ".sumstats", ".gemma")):
        return pd.read_csv(filepath, sep=r'\s+')

    elif filepath_lower.endswith(".json"):
        return pd.read_json(filepath)

    else:
        return pd.read_csv(filepath, sep=None, engine="python")

def _norm(p):
    if not isinstance(p, str) or not p.strip():
        return p
    p = os.path.expanduser(p.strip())
    if not os.path.isabs(p):
        p = os.path.normpath(os.path.join(os.getcwd(), p))
    return p

def _apply_dataset_prefix_to_xpass(cfg):
    """Normalize relative dataset paths to absolute paths."""
    # XPASS uses the "xpass" key; XPASS+ uses "xpass_plus".
    xcfg = cfg.get("xpass") or cfg.get("xpass_plus") or {}
    pre = xcfg.get("pre_processing", {})
    pops = pre.get("populations", [])
    for pop in pops:
        for k in ("sumstats_path", "genotype_path"):
            v = pop.get(k)
            if isinstance(v, str) and v and not os.path.isabs(v):
                pop[k] = os.path.normpath(os.path.join(os.getcwd(), v))

    cov_cfg = pre.get("covariate_config", {})
    for key in ["target_population", "auxiliary_population", "validation_population"]:
        v = cov_cfg.get(key)
        if isinstance(v, str) and v and not os.path.isabs(v):
            cov_cfg[key] = os.path.normpath(os.path.join(os.getcwd(), v))

    outd = pre.get("output_dir")
    if isinstance(outd, str) and outd and not os.path.isabs(outd):
        pre["output_dir"] = os.path.normpath(os.path.join(os.getcwd(), outd))

def load_xpass_config():
    parser = argparse.ArgumentParser(
        description="XPASS non-interactive preprocessing",
        formatter_class=argparse.RawTextHelpFormatter
    )
    parser.add_argument("--config", required=True, help="Path to XPASS config.json")
    args = parser.parse_args()

    with open(_norm(args.config), "r") as f:
        config = json.load(f)

    _apply_dataset_prefix_to_xpass(config)

    xcfg = config.get("xpass") or config.get("xpass_plus") or {}
    pre = xcfg.get("pre_processing")
    if not isinstance(pre, dict):
        raise KeyError("Missing xpass.pre_processing (or xpass_plus.pre_processing) in config")

    populations = pre.get("populations", [])
    if len(populations) < 2:
        raise ValueError("At least two populations (target, auxiliary) are required")

    mappings_by_pop = (pre.get("column_mappings") or {}).get("by_population", {})
    geno_cfg = pre.get("genotype_config", {}) or {}
    cov_cfg = pre.get("covariate_config", {}) or {}
    opts = pre.get("options", {}) or {}
    out_dir = pre.get("output_dir") or os.path.join(os.getcwd(), "results", "preprocessed_data", "preprocessed_xpass_output")

    os.makedirs(out_dir, exist_ok=True)

    fixed_N = {
        "fixed_N1": pre.get("fixed_N1", ""),
        "fixed_N2": pre.get("fixed_N2", ""),
        "fixed_N3": pre.get("fixed_N3", "")
    }

    for k in ["target_population", "auxiliary_population", "validation_population"]:
        v = cov_cfg.get(k, "")
        cov_cfg[k] = _norm(v) if v else ""

    return {
        "pre": pre,
        "populations": populations,
        "mappings_by_pop": mappings_by_pop,
        "fixed_N": fixed_N,
        "geno_cfg": geno_cfg,
        "cov_cfg": cov_cfg,
        "options": opts,
        "output_dir": out_dir,
        "config": config
    }


print("Preprocessing data for XPASS...")


def detect_and_rename_columns(df, pop_name, mapping, fixed_N_value=None, skip_missing=False):
    """
    Non-interactive: standardize columns for XPASS preprocessing using provided mapping
    and optional fixed_N_value if N column is absent.
    """

    df.columns = [c.upper() for c in df.columns]
    REQUIRED = ["SNP", "A1", "A2", "N", "Z"]

    renamed = {}
    for std_col, src_col in mapping.items():
        if not src_col:
            continue
        src_upper = src_col.upper()
        if src_upper in df.columns:
            renamed[src_upper] = std_col

    df = df.rename(columns=renamed)

    # --- Handle missing N ---
    if "N" not in df.columns:
        if fixed_N_value:
            try:
                df["N"] = int(fixed_N_value)
                print(f"[{pop_name}] Added fixed N = {fixed_N_value}")
            except ValueError:
                raise ValueError(f"[{pop_name}] Invalid fixed_N value: {fixed_N_value}")
        elif not skip_missing:
            raise ValueError(f"[{pop_name}] Missing N column and no fixed_N provided.")
        else:
            print(f"[{pop_name}] Skipping missing N (skip_missing_columns=True)")

    # --- Compute Z if absent ---
    if "Z" not in df.columns:
        effect_candidates = ["BETA", "EFFECT", "B", "LOG_ODDS"]
        se_candidates = ["SE", "STDERR", "LOG_ODDS_SE"]
        eff = next((c for c in effect_candidates if c in df.columns), None)
        se = next((c for c in se_candidates if c in df.columns), None)
        if eff and se:
            df["Z"] = df[eff].astype(float) / df[se].astype(float)
            print(f"[{pop_name}] Computed Z = {eff}/{se}")
        elif not skip_missing:
            raise ValueError(f"[{pop_name}] Missing Z and no (BETA,SE) found for computation.")
        else:
            print(f"[{pop_name}] Skipping Z computation (skip_missing_columns=True)")

    # Derive a missing A2 from the composite ID before stripping removes the allele suffix.
    if "A2" not in df.columns and "SNP" in df.columns and "A1" in df.columns:
        df["A2"] = [derive_a2_from_id(s, a) for s, a in zip(df["SNP"], df["A1"])]
        print(f"[{pop_name}] Derived A2 from composite SNP IDs")

    # Strip composite SNP IDs to plain rsIDs.
    if "SNP" in df.columns:
        df["SNP"] = uniquify_ids([strip_composite_id(x) for x in df["SNP"]])

    # --- Final validation ---
    missing_final = [c for c in REQUIRED if c not in df.columns]
    if missing_final and not skip_missing:
        raise ValueError(f"[{pop_name}] Missing required columns after processing: {missing_final}")
    elif missing_final:
        print(f"[{pop_name}] Warning: Missing columns ignored: {missing_final}")

    df = df.drop_duplicates(subset=["SNP"]).dropna(subset=["SNP", "A1", "A2"])
    return df[[c for c in REQUIRED if c in df.columns]]

def select_replicate(df, replicate):
    """Some simulated GWAS files have per-replicate columns (BETA_rep_N, SE_rep_N, P_rep_N).
    If `options.replicate` is set, copy the chosen replicate into plain BETA/SE/P columns when
    those are not already present. Z can then be computed. Case-insensitive."""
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


def process_sumstats_folder(path, out_base, pop_name, mapping, fixed_N_value=None,
                            skip_missing=False, overwrite=True, merge_per_chr=False,
                            replicate=None):
    """
    Process and save XPASS-ready summary statistics non-interactively.

    merge_per_chr: when the input is several per-chromosome files, also write one
    genome-wide file <pop>_genomewide.txt. XPASS needs genome-wide sumstats. The
    per-chromosome outputs are still written.
    """
    if not os.path.exists(path):
        raise FileNotFoundError(f"Sumstats path not found for {pop_name}: {path}")

    out_dir = os.path.join(out_base, "sumstats", pop_name)
    os.makedirs(out_dir, exist_ok=True)

    if os.path.isdir(path):
        files = [os.path.join(path, f) for f in os.listdir(path)
                 if os.path.isfile(os.path.join(path, f))]
    else:
        files = [path]

    merged_frames = []
    for f in files:
        try:
            df = read_file(f)
            df = select_replicate(df, replicate)
            df_std = detect_and_rename_columns(df, pop_name, mapping,
                                            fixed_N_value=fixed_N_value,
                                            skip_missing=skip_missing)
            merged_frames.append(df_std)

            # Keep the full multi-dot base name but strip known extensions (avoids ".txt.txt").
            base = os.path.basename(f)
            for ext in [".tar.gz", ".tgz", ".gz", ".zip", ".tar",
                        ".txt", ".tsv", ".csv", ".dat", ".sumstats", ".gemma"]:
                if base.endswith(ext):
                    base = base[: -len(ext)]
            out_file = os.path.join(out_dir, f"{base}.txt")
            if os.path.exists(out_file) and not overwrite:
                print(f"Warning: Skipping existing file (overwrite=False): {out_file}")
                continue

            df_std.to_csv(out_file, sep="\t", index=False)
            print(f"Saved standardized sumstats for {pop_name}: {out_file} "
                f"({df_std.shape[0]} SNPs)")

        except Exception as e:
            print(f"Error processing {f}: {e}")

    # Concatenate per-chromosome sumstats into one genome-wide file.
    if merge_per_chr and len(merged_frames) > 1:
        merged = pd.concat(merged_frames, ignore_index=True).drop_duplicates(subset=["SNP"])
        mfile = os.path.join(out_dir, f"{pop_name}_genomewide.txt")
        merged.to_csv(mfile, sep="\t", index=False)
        print(f"[{pop_name}] merged {len(merged_frames)} per-chr sumstats -> {mfile} "
              f"({merged.shape[0]} SNPs)")

def process_covariates_noninteractive(cfg):
    """
    Non-interactive covariate preprocessing for XPASS.
    Handles headers, ID columns, intercepts, and saves numeric-only matrix.
    """
    cov_cfg = cfg["cov_cfg"]
    out_dir = os.path.join(cfg["output_dir"], "covariates")

    has_cov = any(os.path.isfile(cov_cfg.get(k, "")) for k in [
        "target_population", "auxiliary_population", "validation_population"
    ])
    if not has_cov:
        print("No covariate files provided - skipping covariate preprocessing.\n")
        return
    os.makedirs(out_dir, exist_ok=True)

    fam_root = os.path.join(cfg["output_dir"], "genotypes")
    processed = False

    for label, path in [
        ("target_population", cov_cfg.get("target_population", "")),
        ("auxiliary_population", cov_cfg.get("auxiliary_population", "")),
        ("validation_population", cov_cfg.get("validation_population", ""))
    ]:
        if not path or not os.path.isfile(path):
            print(f"No covariate file provided for {label}. Skipping.")
            continue

        processed = True
        pop_key = label.replace("_population", "").upper()

        # Find the matching .fam
        fam_file = None
        if os.path.isdir(fam_root):
            for root, _, files in os.walk(fam_root):
                for f in files:
                    if f.endswith(".fam") and pop_key in root.upper():
                        fam_file = os.path.join(root, f)
                        break
                if fam_file:
                    break

        try:
            df_cov = pd.read_csv(path, sep=None, engine="python", dtype=str)
        except Exception as e:
            print(f"ERROR reading {path}: {e}")
            continue

        drop_candidates = [c for c in df_cov.columns if re.search(r'fid|iid|sample|id', c, re.I)]
        if drop_candidates:
            print(f"Dropping ID-like columns: {drop_candidates}")
            df_cov = df_cov.drop(columns=drop_candidates, errors="ignore")

        # Non-numeric values become NaN; text-only columns, intercept columns (all 1s)
        # and empty rows are dropped.
        df_cov = df_cov.apply(pd.to_numeric, errors="coerce")
        df_cov = df_cov.dropna(axis=1, how="all")
        df_cov = df_cov.loc[:, (df_cov != 1).any()]
        df_cov = df_cov.dropna(how="all")

        if df_cov.empty:
            print(f"Warning: {label} covariate file became empty after cleaning - skipping save.")
            continue

        if fam_file:
            try:
                fam_rows = sum(1 for _ in open(fam_file))
                if fam_rows != len(df_cov):
                    print(f"Warning: Row count mismatch: {len(df_cov)} (cov) vs {fam_rows} (.fam)")
                else:
                    print(f"Row count matches FAM ({fam_rows}) for {label}")
            except Exception as e:
                print(f"Warning: Could not read .fam for {label}: {e}")

        base_name = _preserve_multi_dot_name(os.path.basename(path))
        cov_out = os.path.join(out_dir, f"{label}_{base_name}")
        df_cov.to_csv(cov_out, sep="\t", header=False, index=False)
        print(f"Saved cleaned covariate file ({df_cov.shape[0]}x{df_cov.shape[1]}): {cov_out}\n")

    if not processed:
        print("No valid covariate files processed (none provided).\n")
    else:
        print("Covariate preprocessing complete.\n")


# --- Genotypes / reference panels ---
def _preserve_multi_dot_name(filename):
    """
    Removes only compression extensions (.gz, .zip, .tar, .tar.gz, .tgz)
    and preserves everything else in the filename.
    """
    base = os.path.basename(filename)
    for ext in [".gz", ".zip", ".tar", ".tar.gz", ".tgz"]:
        if base.endswith(ext):
            base = base[: -len(ext)]
            break
    return base

def _merge_per_chr_genotype(geno_out, pop_name, plink_bin="plink"):
    """Used when options.merge_per_chr_genotype is set. Merges the per-chromosome filesets
    under geno_out/chr*/ with plink --merge-list into geno_out/<pop>_genomewide.{bed,bim,fam}.
    XPASS needs a single genome-wide genotype. The merged .bed can be very large and needs
    enough RAM and disk. Returns the merged prefix, or None on skip or failure."""
    import glob
    prefixes = []
    for c in range(1, 23):
        beds = sorted(glob.glob(os.path.join(geno_out, f"chr{c}", "*.bed")))
        if beds:
            prefixes.append(beds[0][:-4])
    if len(prefixes) < 2:
        print(f"Warning: [{pop_name}] merge_per_chr_genotype: found <2 per-chr filesets, skipping merge")
        return None
    mergelist = os.path.join(geno_out, f"{pop_name}_mergelist.txt")
    with open(mergelist, "w") as fh:
        fh.write("\n".join(prefixes) + "\n")
    out_prefix = os.path.join(geno_out, f"{pop_name}_genomewide")
    cmd = [plink_bin, "--merge-list", mergelist, "--make-bed", "--out", out_prefix]
    print(f"[{pop_name}] merging {len(prefixes)} per-chr filesets -> {out_prefix} (plink) ...")
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        print(f"Error: [{pop_name}] plink merge failed (rc={r.returncode}):\n{r.stdout[-1500:]}\n{r.stderr[-1500:]}")
        return None
    print(f"[{pop_name}] merged genome-wide genotype: {out_prefix}.{{bed,bim,fam}}")
    return out_prefix


def process_genotype_ref_panels(cfg):
    """
    Organize and standardize genotype/reference panel files for XPASS.
    Handles compressed inputs (.zip, .tar.gz, .gz) and preserves multi-dot names.
    Automatically detects merged vs per-chromosome formats and avoids duplicates.
    Only works with autosomal chromosomes (1-22).
    """

    geno_cfg = cfg["geno_cfg"]
    file_type = geno_cfg.get("file_type", "auto").lower()
    out_dir = os.path.join(cfg["output_dir"], "genotypes")
    os.makedirs(out_dir, exist_ok=True)

    populations = cfg["populations"]
    overwrite = cfg["options"].get("overwrite_existing", True)
    do_merge = cfg["options"].get("merge_per_chr_genotype", False)
    plink_bin = geno_cfg.get("plink_bin", "plink")

    for pop in populations:
        pop_name = pop["name"]
        geno_src = pop.get("genotype_path", "")
        if not geno_src or not os.path.exists(geno_src):
            print(f"Warning: No genotype/reference directory found for {pop_name}. Skipping.")
            continue

        # Genotypes are read from the source to allow symlinking the .bed. Archives are extracted first.
        if any(f.lower().endswith((".gz", ".zip", ".tgz", ".tar.gz")) for f in os.listdir(geno_src)):
            geno_src = extract_if_compressed(geno_src, "genotypes", cfg["output_dir"], pop_name)
        print(f"Using genotype source for {pop_name}: {geno_src}")

        geno_out = os.path.join(out_dir, pop_name)
        os.makedirs(geno_out, exist_ok=True)
        print(f"\nProcessing reference panel for: {pop_name}")

        # Detect merged vs per-chromosome files (autosomes 1-22 only).
        all_bed = [f for f in os.listdir(geno_src) if f.endswith(".bed")]
        mode = file_type
        if file_type == "auto":
            chr_files = [f for f in all_bed if re.search(r'chr([1-9]|1[0-9]|2[0-2])', f, re.IGNORECASE)]
            if len(chr_files) >= 5:
                mode = "per_chromosome"
            else:
                mode = "merged"
        print(f"Mode detected for {pop_name}: {mode}")

        if mode == "merged":
            print(f"Detected merged genotype panel for {pop_name}")
            for ext in [".bed", ".bim", ".fam"]:
                files = [f for f in os.listdir(geno_src) if f.endswith(ext)]
                if not files:
                    print(f"Error: Missing {ext} in {geno_src}")
                    continue
                src = os.path.join(geno_src, files[0])
                base = _preserve_multi_dot_name(files[0])
                dst = os.path.join(geno_out, base)

                try:
                    if os.path.exists(dst) and os.path.samefile(src, dst):
                        print(f"Skipping copy (same file): {src}")
                        continue
                except FileNotFoundError:
                    pass

                if os.path.exists(dst) and not overwrite:
                    print(f"Warning: Skipping existing {dst}")
                    continue

                action = _place_geno_file(src, dst, overwrite=overwrite)
                print(f"{action} (.bed symlinked, .bim/.fam copied): {src} -> {dst}")

        elif mode in ("per_chromosome", "per_chrom", "multi_chromosome"):
            print(f"Detected per-chromosome genotype panel for {pop_name}")
            chroms = [str(i) for i in range(1, 23)]
            for chrom in chroms:
                chr_dir = os.path.join(geno_out, f"chr{chrom}")
                os.makedirs(chr_dir, exist_ok=True)
                for ext in [".bed", ".bim", ".fam"]:
                    pattern = f"chr{chrom}{ext}"
                    candidates = [f for f in os.listdir(geno_src) if pattern in f]
                    if not candidates:
                        continue
                    src = os.path.join(geno_src, candidates[0])
                    base = _preserve_multi_dot_name(candidates[0])
                    dst = os.path.join(chr_dir, base)

                    try:
                        if os.path.exists(dst) and os.path.samefile(src, dst):
                            print(f"Skipping copy (same file): {src}")
                            continue
                    except FileNotFoundError:
                        pass

                    if os.path.exists(dst) and not overwrite:
                        continue

                    action = _place_geno_file(src, dst, overwrite=overwrite)
                    print(f"{action} (.bed symlinked, .bim/.fam copied): {src} -> {dst}")

            # Remove stray flat chr files in the output folder (a symlink removal leaves the source intact).
            for f in os.listdir(geno_out):
                if re.match(r'chr\d+\.(bed|bim|fam)$', f, re.IGNORECASE):
                    os.remove(os.path.join(geno_out, f))
                    print(f"Removed duplicate flat file: {f}")

        else:
            print(f"Warning: Unknown genotype file_type '{file_type}' for {pop_name}. Skipping.")
            continue

        print(f"Normalizing .bim/.fam structure for {pop_name} ...")
        for root, _, files in os.walk(geno_out):
            for f in files:
                path = os.path.join(root, f)
                # Never rewrite a symlink: it points at the source .bed.
                if os.path.islink(path):
                    continue
                try:
                    if f.endswith(".bim"):
                        df = pd.read_csv(path, sep=r"\s+", header=None, engine="python")
                        if df.shape[1] != 6:
                            print(f"Error: {path} malformed ({df.shape[1]} cols)")
                            continue
                        df[1] = uniquify_ids([strip_composite_id(x) for x in df[1]])
                        df.to_csv(path, sep="\t", index=False, header=False)
                    elif f.endswith(".fam"):
                        df = pd.read_csv(path, sep=r"\s+", header=None, engine="python")
                        if df.shape[1] < 6:
                            df = df.reindex(columns=range(6), fill_value=0)
                        df.to_csv(path, sep="\t", index=False, header=False)
                except Exception as e:
                    print(f"Error fixing genotype file {f}: {e}")

        if do_merge and mode == "per_chromosome":
            _merge_per_chr_genotype(geno_out, pop_name, plink_bin)

        print(f"Reference panel preprocessing complete for {pop_name}\n")

if __name__ == "__main__":
    print("\nStarting XPASS Non-Interactive Preprocessing...\n")

    cfg = load_xpass_config()
    print(f"Loaded configuration. Output directory: {cfg['output_dir']}\n")

    # Step 1 stages and decompresses sumstats only; genotypes are read from source in Step 2.
    print("Staging sumstats (genotypes are symlinked from source in Step 2)...\n")
    for pop in cfg["populations"]:
        path = pop.get("sumstats_path", "")
        if path and os.path.exists(path):
            new_path = extract_if_compressed(path, "sumstats", cfg["output_dir"], pop["name"])
            pop["sumstats_path"] = new_path
        elif path:
            print(f"Warning: sumstats_path not found for {pop['name']}: {path}")

    print("\n=== Step 2: Reference Panel / Genotype Preprocessing ===")
    process_genotype_ref_panels(cfg)

    print("\n=== Step 3: Covariate Preprocessing ===")
    process_covariates_noninteractive(cfg)

    print("\n=== Step 4: Summary Statistics Preprocessing ===")
    for idx, pop in enumerate(cfg["populations"]):
        pop_name = pop["name"]
        mapping = cfg["mappings_by_pop"].get(pop_name, {})
        fixed_N_val = cfg["fixed_N"].get(f"fixed_N{idx+1}", "")
        print(f"\nProcessing sumstats for {pop_name}")
        process_sumstats_folder(
            pop["sumstats_path"],
            cfg["output_dir"],
            pop_name,
            mapping,
            fixed_N_value=fixed_N_val,
            skip_missing=cfg["options"].get("skip_missing_columns", False),
            overwrite=cfg["options"].get("overwrite_existing", True),
            merge_per_chr=cfg["options"].get("merge_per_chr_sumstats", False),
            replicate=cfg["options"].get("replicate")
        )

    print("\nXPASS Preprocessing Completed Successfully!\n")
    print("Output structure:")
    print(f"  - {os.path.join(cfg['output_dir'], 'sumstats')}")
    print(f"  - {os.path.join(cfg['output_dir'], 'genotypes')}")
    print(f"  - {os.path.join(cfg['output_dir'], 'covariates')}\n")
    print("All XPASS inputs are now standardized and ready for analysis.\n")