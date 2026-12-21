#!/usr/bin/env python3
"""
Puts GWAS summary statistics (and, when configured, genotypes and phenotypes)
into the format PRS-CSx expects: SNP A1 A2 BETA P. Driven by a JSON config with
the column names of the raw files; writes to the config's output_dir.

Usage (from examples/input_prep/):
    python preprocess/prscsx_format.py --config preprocess/configs/prscsx.sample_data.json
"""
import os
import sys
import json
import re
import shutil
import gzip
import zipfile
import pandas as pd
import numpy as np
import tarfile

# --- Composite SNP IDs ---
# Some datasets use composite SNP IDs (rsXXXX:BP:REF:ALT). The LD reference uses plain rsIDs,
# so the suffix is stripped. Only rs\d+: IDs are stripped; IDs like 1:564672:A:C are left alone.
# Duplicates are renamed (append _dupN), never dropped, so a .bim keeps the length of its .bed.
COMPOSITE_RS_RE = re.compile(r"^(rs\d+):")


def strip_composite_id(snp_id):
    m = COMPOSITE_RS_RE.match(str(snp_id))
    return m.group(1) if m else snp_id


def uniquify_ids(ids):
    """Make IDs unique by RENAMING duplicates (append _dupN); never drops rows."""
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
    """Return A2 from a composite ID (rs:pos:REF:ALT or chr:pos:REF:ALT): the allele that is not A1.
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
    If `replicate` is set and those columns exist, copy the chosen one to plain BETA/SE/P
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


def _add_dataset_prefix(path: str) -> str:
    """Paths in the config are used as given (whitespace stripped), relative to the working directory."""
    return path.strip() if isinstance(path, str) else path


def _apply_dataset_prefix_to_prscsx(config: dict) -> None:
    """Clean the path fields of the PRS-CSx pre-processing config in place."""
    prscsx_cfg = config.get("prscsx")
    if not isinstance(prscsx_cfg, dict):
        return

    pre_proc = prscsx_cfg.get("pre_processing")
    if not isinstance(pre_proc, dict):
        return

    populations = pre_proc.get("populations")
    if isinstance(populations, list):
        for pop in populations:
            if not isinstance(pop, dict):
                continue
            for key in ("sumstats_path", "genotype_path", "phenotype_path", "covariate_path"):
                val = pop.get(key)
                if isinstance(val, str) and val.strip():
                    pop[key] = _add_dataset_prefix(val)

    pheno_cfg = pre_proc.get("phenotype_config")
    if isinstance(pheno_cfg, dict):
        cov_file = pheno_cfg.get("covariate_file")
        if isinstance(cov_file, str) and cov_file.strip():
            pheno_cfg["covariate_file"] = _add_dataset_prefix(cov_file)

        by_pop = pheno_cfg.get("by_population")
        if isinstance(by_pop, dict):
            for pop_cfg in by_pop.values():
                if not isinstance(pop_cfg, dict):
                    continue
                cov = pop_cfg.get("covariate_file")
                if isinstance(cov, str) and cov.strip():
                    pop_cfg["covariate_file"] = _add_dataset_prefix(cov)
                cov_path = pop_cfg.get("covariate_path")
                if isinstance(cov_path, str) and cov_path.strip():
                    pop_cfg["covariate_path"] = _add_dataset_prefix(cov_path)


# --- Utilities ---

def extract_if_compressed(input_path, category, output_base, pop_name=None):
    """Decompress genotype archives into <output_base>/<category>/<pop_name>; the input is never modified.

    A directory is copied, then archives inside the copy are decompressed.
    A .zip, .tar.gz or .gz file is copied, extracted, and the copy is deleted.
    Returns the extraction directory.
    """
    if not os.path.exists(input_path):
        raise FileNotFoundError(f"Input path not found: {input_path}")

    target_dir = os.path.join(output_base, category)
    if pop_name:
        target_dir = os.path.join(target_dir, pop_name)
    os.makedirs(target_dir, exist_ok=True)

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

                elif low.endswith(".zip"):
                    with zipfile.ZipFile(fpath, "r") as z:
                        z.extractall(root)
                    os.remove(fpath)

                elif low.endswith((".tar.gz", ".tgz")):
                    with tarfile.open(fpath, "r:gz") as tar:
                        tar.extractall(root)
                    os.remove(fpath)

        # Flatten one-level subfolders that contain only files.
        for sub in [os.path.join(directory, d) for d in os.listdir(directory)
                    if os.path.isdir(os.path.join(directory, d))]:
            inner = os.listdir(sub)
            if len(inner) > 0 and all(os.path.isfile(os.path.join(sub, x)) for x in inner):
                for item in inner:
                    shutil.move(os.path.join(sub, item), directory)
                shutil.rmtree(sub)

    if os.path.isdir(input_path):
        for item in os.listdir(input_path):
            src = os.path.join(input_path, item)
            dst = os.path.join(target_dir, item)
            if os.path.isdir(src):
                shutil.copytree(src, dst, dirs_exist_ok=True)
            else:
                shutil.copy2(src, dst)
        decompress_all_in_dir(target_dir)
        print(f"Copied & processed genotype directory for {pop_name} -> {target_dir}")
        return target_dir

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

    os.remove(copied_file)

    # Nested archives.
    decompress_all_in_dir(target_dir)
    print(f"Extracted and cleaned genotype archive for {pop_name} -> {target_dir}")
    return target_dir


# Matches a Windows drive path written with a leading slash, e.g. "/C:/path".
_def_drive_pattern = re.compile(r"^/[A-Za-z]:/")

def normalize_path(p: str) -> str:
    if not isinstance(p, str) or not p:
        return p
    s = p.strip()
    if _def_drive_pattern.match(s):
        s = s[1:]
    s = os.path.expanduser(s)
    if not os.path.isabs(s):
        s = os.path.join(os.getcwd(), s)
    return os.path.normpath(s)


def resolve_placeholders(value, global_cfg):
    if isinstance(value, str):
        resolved = value.format(**global_cfg)
        return normalize_path(resolved)
    if isinstance(value, list):
        return [resolve_placeholders(v, global_cfg) for v in value]
    if isinstance(value, dict):
        return {k: resolve_placeholders(v, global_cfg) for k, v in value.items()}
    return value


def read_file(path):
    """Read a delimited text table; .gz and .zip are supported."""
    if path.endswith(".gz"):
        with gzip.open(path, "rt") as f:
            return pd.read_csv(f, sep=None, engine="python")
    if path.endswith(".zip"):
        with zipfile.ZipFile(path) as z:
            names = z.namelist()
            with z.open(names[0]) as f:
                return pd.read_csv(f, sep=None, engine="python")
    return pd.read_csv(path, sep=None, engine="python")


def find_column(df, target_name):
    """Case-insensitive lookup; returns the actual column name or None."""
    target = target_name.strip().lower()
    for col in df.columns:
        if col.strip().lower() == target:
            return col
    return None


def apply_column_mappings(df, mappings, skip_missing=False):
    """Rename columns to standardized names. Keys are standardized names (e.g. "SNP"),
    values are source column names (e.g. "rs")."""
    df = df.copy()
    new_names = {}
    missing = []
    for std_name, src_name in mappings.items():
        # A blank value means unmapped (e.g. A2 is derived later from the composite SNP ID).
        if src_name is None or str(src_name).strip() == "":
            continue
        actual = find_column(df, src_name)
        if actual is None:
            missing.append(src_name)
        else:
            new_names[actual] = std_name
    if missing and not skip_missing:
        raise ValueError(f"Missing required columns in sumstats: {missing}")
    df.rename(columns=new_names, inplace=True)
    return df


def ensure_dir(path):
    os.makedirs(path, exist_ok=True)


# --- Sumstats ---

def extract_if_compressed_sumstats(input_path, category, output_base, pop_name=None):
    """Decompress sumstats archives into <output_base>/<category>/<pop_name>; the input is never modified.

    A directory is copied, then archives inside the copy are decompressed.
    A .zip, .tar.gz or .gz file is copied, extracted, and the copy is deleted.
    A plain file is returned unchanged. Otherwise returns the extraction directory.
    """
    if not os.path.exists(input_path):
        raise FileNotFoundError(f"Input path not found: {input_path}")

    target_dir = os.path.join(output_base, category)
    if pop_name:
        target_dir = os.path.join(target_dir, pop_name)
    os.makedirs(target_dir, exist_ok=True)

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

        # Flatten one-level subfolders that contain only files.
        for sub in [os.path.join(directory, d) for d in os.listdir(directory)
                    if os.path.isdir(os.path.join(directory, d))]:
            inner = os.listdir(sub)
            if len(inner) > 0 and all(os.path.isfile(os.path.join(sub, x)) for x in inner):
                for item in inner:
                    shutil.move(os.path.join(sub, item), directory)
                shutil.rmtree(sub)
                print(f"Flattened: {sub}")

    if os.path.isdir(input_path):
        for item in os.listdir(input_path):
            src = os.path.join(input_path, item)
            dst = os.path.join(target_dir, item)
            if os.path.isdir(src):
                shutil.copytree(src, dst, dirs_exist_ok=True)
            else:
                shutil.copy2(src, dst)
        decompress_all_in_dir(target_dir)
        print(f"Copied & processed sumstats directory for {pop_name} -> {target_dir}")
        return target_dir

    lower = input_path.lower()
    if not lower.endswith((".zip", ".tar.gz", ".tgz", ".gz")):
        print(f"Plain sumstats file for {pop_name} (no extraction needed): {input_path}")
        return input_path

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

    os.remove(copied_file)

    # Nested archives.
    decompress_all_in_dir(target_dir)
    print(f"Extracted and cleaned sumstats archive for {pop_name} -> {target_dir}")
    return target_dir


def process_sumstats(pop_cfg, out_base, mappings_by_pop, options, global_cfg):
    """Standardize one population's sumstats (single file, directory or archive;
    merged or per-chromosome) to SNP A1 A2 BETA P."""
    pop_name = pop_cfg["name"]
    print(f"\nProcessing sumstats for {pop_name}")

    raw_sumstats = resolve_placeholders(pop_cfg["sumstats_path"], global_cfg)
    if not os.path.exists(raw_sumstats):
        raise FileNotFoundError(f"Sumstats not found for {pop_name}: {raw_sumstats}")

    sumstats_root = extract_if_compressed_sumstats(raw_sumstats, "sumstats_raw", out_base, pop_name)
    out_root = os.path.join(out_base, "sumstats", pop_name)
    ensure_dir(out_root)

    if os.path.isdir(sumstats_root):
        files = [os.path.join(sumstats_root, f) for f in os.listdir(sumstats_root)
                 if os.path.isfile(os.path.join(sumstats_root, f)) and not f.startswith(".")]
    else:
        files = [sumstats_root]

    pop_map = (mappings_by_pop or {}).get(pop_name)
    if not pop_map:
        raise KeyError(f"Missing column_mappings.by_population for '{pop_name}'")

    skip_missing = options.get("skip_missing_columns", False)
    overwrite = options.get("overwrite_existing", True)
    chrom_filter = options.get("chrom", None)
    replicate = options.get("replicate", None)

    # A chr/chrom prefix is required; otherwise plain words match (the "y" in "summary").
    chrom_pattern = re.compile(r'(?:chr|chrom)[_.\-]?([0-9XYMT]{1,2})(?:[._\-]|$)', re.IGNORECASE)
    per_chrom_detected = any(chrom_pattern.search(os.path.basename(f)) for f in files)

    for f in files:
        try:
            base = os.path.basename(f)
            chrom_match = chrom_pattern.search(base)
            chrom_label = None

            if chrom_match:
                chrom_label = chrom_match.group(1).upper()
                if chrom_label in ["X", "Y", "MT"]:
                    print(f"Skipping non-autosomal chromosome: {chrom_label} in {base}")
                    continue

            df = read_file(f)
            df = select_replicate(df, replicate)
            df = apply_column_mappings(df, pop_map, skip_missing=skip_missing)

            # Derive A2 from the composite ID before stripping removes the allele suffix.
            if "A2" not in df.columns and "SNP" in df.columns and "A1" in df.columns:
                df["A2"] = [derive_a2_from_id(s, a) for s, a in zip(df["SNP"], df["A1"])]

            if "SNP" in df.columns:
                df["SNP"] = uniquify_ids([strip_composite_id(x) for x in df["SNP"]])

            if chrom_filter is not None and "CHR" in df.columns:
                df["CHR"] = pd.to_numeric(df["CHR"], errors="coerce")
                df = df[df["CHR"] == pd.to_numeric(chrom_filter, errors="coerce")]

            required = ["SNP", "A1", "A2", "BETA", "P"]
            missing_std = [c for c in required if c not in df.columns]
            if missing_std and not skip_missing:
                raise ValueError(f"{pop_name}: Missing standardized columns: {missing_std}")

            if "A1" in df.columns:
                df["A1"] = df["A1"].astype(str).str.upper().str.replace(r"[^ACGT]", "", regex=True)
            if "A2" in df.columns:
                df["A2"] = df["A2"].astype(str).str.upper().str.replace(r"[^ACGT]", "", regex=True)
            if "BETA" in df.columns:
                df["BETA"] = pd.to_numeric(df["BETA"], errors="coerce")
            if "P" in df.columns:
                df["P"] = pd.to_numeric(df["P"], errors="coerce")

            before_rows = len(df)
            df = df.dropna(subset=["SNP", "A1", "A2", "BETA", "P"])
            df = df[(df["P"] > 0) & (df["P"] <= 1)]
            df = df[np.isfinite(df["BETA"]) & np.isfinite(df["P"])]
            df = df.drop_duplicates(subset=["SNP"])
            after_rows = len(df)

            clean_base = re.sub(r'\.(gz|zip|tar\.gz|tgz)$', '', base)
            safe_name = clean_base.replace("/", "_").replace("\\", "_")
            out_file = os.path.join(out_root, f"{safe_name}.txt")
            if os.path.exists(out_file) and not overwrite:
                print(f"Warning: Skipping existing (overwrite=False): {out_file}")
                continue

            df[required].to_csv(out_file, sep="\t", index=False)
            tag = f"chr{chrom_label}" if chrom_label else "merged"
            print(f"Saved standardized sumstats ({tag}) for {pop_name}: "
                  f"{os.path.basename(out_file)} ({after_rows}/{before_rows} SNPs)")

        except Exception as e:
            print(f"Error processing {f}: {e}")

    if per_chrom_detected:
        print(f"Per-chromosome sumstats detected and organized for {pop_name}")
    else:
        print(f"Single/merged sumstats processed for {pop_name}")


# --- Genotypes ---

def _place_geno_file(src, dst, overwrite=True):
    """Symlink the .bed (large, never modified); copy the .bim and .fam, which are edited in place.
    Returns 'linked', 'copied' or 'skipped'."""
    if os.path.lexists(dst):
        if not overwrite:
            return "skipped"
        os.remove(dst)
    if dst.endswith(".bed"):
        os.symlink(os.path.realpath(src), dst)
        return "linked"
    shutil.copy(src, dst)
    return "copied"


def organize_genotype_files(pop_cfg, out_base, genotype_cfg, options, global_cfg):
    """Detect merged or per-chromosome genotype panels, place them and normalize .bim/.fam."""
    pop_name = pop_cfg["name"]
    geno_src = resolve_placeholders(pop_cfg["genotype_path"], global_cfg)
    out_dir = os.path.join(out_base, "genotypes", pop_name)
    ensure_dir(out_dir)

    # Read from the source directory to symlink the .bed; extract only when it holds archives.
    if any(f.lower().endswith((".gz", ".zip", ".tgz", ".tar.gz")) for f in os.listdir(geno_src)):
        geno_src = extract_if_compressed(geno_src, "genotypes", out_base, pop_name)

    mode = (genotype_cfg or {}).get("file_type", "auto").lower()
    all_bed = [f for f in os.listdir(geno_src) if f.endswith(".bed")]

    if mode == "auto":
        chrom_pattern = re.compile(r'(?:chr|chrom)[_.\-]?([0-9XYMT]{1,2})(?:[._\-]|$)', re.I)
        has_chr = any(chrom_pattern.search(f) for f in all_bed)
        mode = "per_chrom" if has_chr else "merged"

    overwrite = options.get("overwrite_existing", True)

    if mode == "merged":
        print(f"[{pop_name}] Detected merged genotype panel")
        for ext in [".bed", ".bim", ".fam"]:
            files = [f for f in os.listdir(geno_src) if f.endswith(ext)]
            if not files:
                print(f"Error: Missing {ext} in {geno_src}")
                continue
            src = os.path.join(geno_src, files[0])
            dst = os.path.join(out_dir, files[0])
            action = _place_geno_file(src, dst, overwrite)
            print(f"{action} {ext}: {files[0]}")

    elif mode in ["per_chrom", "per_chromosome", "multi_chromosome"]:
        print(f"[{pop_name}] Detected per-chromosome genotype panel")
        for chrom in [str(i) for i in range(1, 23)]:
            chr_dir = os.path.join(out_dir, f"chr{chrom}")
            ensure_dir(chr_dir)
            for ext in [".bed", ".bim", ".fam"]:
                pattern = f"chr{chrom}{ext}"
                cand = [f for f in os.listdir(geno_src) if pattern in f]
                if not cand:
                    continue
                src = os.path.join(geno_src, cand[0])
                dst = os.path.join(chr_dir, cand[0])
                _place_geno_file(src, dst, overwrite)
        print(f"Placed per-chromosome genotype for {pop_name} (.bed symlinked, .bim/.fam copied)")

    else:
        print(f"Warning: Unknown file_type '{mode}' for {pop_name}")

    process_bim_fam(out_dir)
    return out_dir


def process_bim_fam(geno_out_dir):
    """Normalize .bim/.fam for merged or per-chrom directories."""
    for root, _, files in os.walk(geno_out_dir):
        for f in files:
            path = os.path.join(root, f)
            if os.path.islink(path):
                continue  # a symlinked .bed points at the source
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
    print(f"Normalized .bim/.fam in {geno_out_dir}")


# --- Phenotypes ---

def list_pheno_files(pheno_path):
    """Return [pheno_path] for a file, or the sorted phenotype-like files in a directory."""
    if not pheno_path:
        return []

    if os.path.isfile(pheno_path):
        return [pheno_path]

    if os.path.isdir(pheno_path):
        exts = (".txt", ".dat", ".csv", ".pheno", ".gz", ".zip")
        files = [
            os.path.join(pheno_path, f)
            for f in os.listdir(pheno_path)
            if os.path.isfile(os.path.join(pheno_path, f)) and f.lower().endswith(exts)
        ]
        return sorted(files)

    return []


def select_columns_ci(df, names):
    """Select columns by case-insensitive name."""
    if df is None or df.empty:
        raise ValueError("Phenotype file is empty or unreadable")
    col_map = {c.lower(): c for c in df.columns}
    selected = []
    for n in names:
        c = col_map.get(n.lower())
        if c:
            selected.append(c)
    return df[selected]


def next_indexed_path(out_dir, prefix, pop_name, overwrite_existing=False):
    """Return <prefix>_<pop>.txt, or the first free <prefix>_<pop>_<i>.txt for i >= 2."""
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


def process_phenotypes(pop_key, pop_cfg, pheno_cfg, out_base, options, global_cfg):
    pop_name = pop_cfg["name"]
    pheno_path = pop_cfg.get("phenotype_path")
    pheno_path = resolve_placeholders(pheno_path, global_cfg) if pheno_path else None
    if not pheno_path:
        return

    out_dir = os.path.join(out_base, "phenotypes")
    ensure_dir(out_dir)

    overwrite_existing = options.get("overwrite_existing", True)

    pheno_cfg_safe = pheno_cfg or {}
    traits_cfg = (pheno_cfg_safe.get("by_population", {}) or {}).get(pop_name, {})

    id_map = pheno_cfg_safe.get("covariate_id_mapping", {})
    fid_hint = id_map.get("fid")
    iid_hint = id_map.get("iid")

    pheno_files = list_pheno_files(pheno_path)
    if not pheno_files:
        print(f"Warning: [{pop_name}] No phenotype files found at: {pheno_path}")
        return

    for fpath in pheno_files:
        try:
            df = read_file(fpath)

            fid_col = find_column(df, fid_hint) if fid_hint else None
            if fid_col is None:
                fid_col = find_column(df, "FID") or find_column(df, "fid")

            iid_col = find_column(df, iid_hint) if iid_hint else None
            if iid_col is None:
                iid_col = find_column(df, "IID") or find_column(df, "iid")

            if fid_col is None or iid_col is None:
                raise ValueError(f"FID/IID columns not found in phenotype file: {fpath}")

            base_df = df[[fid_col, iid_col]].copy()
            base_df.columns = ["FID", "IID"]

            if options.get("process_binary_phenotypes", True):
                bin_traits = traits_cfg.get("binary_traits", [])
                if bin_traits:
                    sel = select_columns_ci(df, bin_traits)
                    sel.columns = [c.upper() for c in sel.columns]
                    df_bin = pd.concat([base_df, sel], axis=1)

                    out_bin = next_indexed_path(
                        out_dir=out_dir,
                        prefix="pheno_bin",
                        pop_name=pop_name,
                        overwrite_existing=overwrite_existing
                    )

                    if os.path.exists(out_bin) and not overwrite_existing:
                        print(f"Warning: Skipping existing (overwrite_existing=False): {out_bin}")
                    else:
                        df_bin.to_csv(out_bin, sep="\t", index=False)
                        print(f"Saved binary phenotypes for {pop_name}: {out_bin}")

            if options.get("process_quantitative_phenotypes", True):
                qt_traits = traits_cfg.get("quantitative_traits", [])
                if qt_traits:
                    sel = select_columns_ci(df, qt_traits)
                    sel.columns = [c.upper() for c in sel.columns]
                    df_qt = pd.concat([base_df, sel], axis=1)

                    out_qt = next_indexed_path(
                        out_dir=out_dir,
                        prefix="pheno_quant",
                        pop_name=pop_name,
                        overwrite_existing=overwrite_existing
                    )

                    if os.path.exists(out_qt) and not overwrite_existing:
                        print(f"Warning: Skipping existing (overwrite_existing=False): {out_qt}")
                    else:
                        df_qt.to_csv(out_qt, sep="\t", index=False)
                        print(f"Saved quantitative phenotypes for {pop_name}: {out_qt}")

        except Exception as e:
            print(f"Error: [{pop_name}] Error processing phenotype file {fpath}: {e}")


# --- Main ---

def _config_path_from_argv(argv):
    """Config path from `--config <file>` (or `--config=<file>`) or a single positional argument."""
    import argparse
    ap = argparse.ArgumentParser(description="Format input files for PRS-CSx from a JSON config.")
    ap.add_argument("config_pos", nargs="?", help="config file (positional form)")
    ap.add_argument("--config", dest="config_opt", help="config file")
    a = ap.parse_args(argv)
    path = a.config_opt or a.config_pos
    if not path:
        ap.error("give the config file with --config <file>")
    return path


def main():
    config_path = normalize_path(_config_path_from_argv(sys.argv[1:]))

    with open(config_path) as f:
        config = json.load(f)

    _apply_dataset_prefix_to_prscsx(config)

    prscsx_cfg = config.get("prscsx", {})
    pre = prscsx_cfg.get("pre_processing")
    if not pre:
        raise KeyError("Missing prscsx.pre_processing in config")

    output_dir = pre.get("output_dir")
    if output_dir and str(output_dir).strip():
        output_dir = normalize_path(output_dir)
    else:
        output_dir = os.path.join(os.getcwd(), "results", "preprocessed_data", "preprocessed_prscsx_output")

    ensure_dir(output_dir)

    cm = pre.get("column_mappings", {})
    mappings_by_pop = cm.get("by_population")
    if not mappings_by_pop or not isinstance(mappings_by_pop, dict):
        raise KeyError("Missing prscsx.pre_processing.column_mappings.by_population")

    phenotype_cfg = pre.get("phenotype_config", {})
    genotype_cfg = pre.get("genotype_config", {})
    options = pre.get("options", {})

    populations = pre.get("populations")
    if not populations or not isinstance(populations, list):
        raise KeyError("prscsx.pre_processing.populations (array) is required")

    targets = [p for p in populations if str(p.get("type", "")).lower() == "target"]
    if len(targets) != 1:
        raise KeyError("Exactly one population in prscsx.pre_processing.populations must have type='target'")
    target_pop = targets[0]
    # If genotype_path is missing, infer <dataset root>/geno from phenotype_path.
    if not target_pop.get("genotype_path") and target_pop.get("phenotype_path"):
        pheno_path_norm = resolve_placeholders(target_pop["phenotype_path"], {})
        parent_dir = os.path.dirname(os.path.dirname(pheno_path_norm))
        inferred_geno = os.path.join(parent_dir, "geno")
        target_pop["genotype_path"] = inferred_geno
    if not target_pop.get("genotype_path") or not target_pop.get("phenotype_path"):
        raise KeyError("Target population must include genotype_path and phenotype_path (genotype_path can be inferred from phenotype_path)")

    global_cfg = {
        "base_pop": config.get("base_pop"),
        "target_pop": config.get("target_pop") or target_pop.get("name"),
    }

    print("Starting PRS-CSx noninteractive preprocessing...")

    for pop in populations:
        if not pop.get("name") or not pop.get("sumstats_path"):
            raise KeyError("Each population must have 'name' and 'sumstats_path'")
        process_sumstats(pop, output_dir, mappings_by_pop, options, global_cfg)

    # Genotypes are optional: a missing path is skipped with a warning.
    for pop in populations:
        gp = pop.get("genotype_path")
        gp_resolved = resolve_placeholders(gp, global_cfg) if gp else None
        if gp_resolved and os.path.exists(gp_resolved):
            geno_out = organize_genotype_files(pop, output_dir, genotype_cfg, options, global_cfg)
            process_bim_fam(geno_out)
        elif gp:
            print(f"Warning: Skipping genotypes for {pop.get('name')} (genotype path not found: {gp_resolved!r}).")

    for pop in populations:
        if pop.get("phenotype_path"):
            process_phenotypes(pop.get("name"), pop, phenotype_cfg, output_dir, options, global_cfg)

    # Remove the decompressed raw sumstats.
    sumstats_raw_dir = os.path.join(output_dir, "sumstats_raw")
    if os.path.exists(sumstats_raw_dir):
        print(f"Cleaning up raw sumstats directory: {sumstats_raw_dir}")
        shutil.rmtree(sumstats_raw_dir)
    else:
        print("No sumstats_raw directory found to clean.")
    print("All files processed for PRS-CSx and saved to:", output_dir)


if __name__ == "__main__":
    main()
