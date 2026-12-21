#!/usr/bin/env python3
"""
Puts GWAS summary statistics (and, when configured, genotypes and phenotypes)
into the format TL-PRS expects: SNP A1 beta N p (target) and SNP A1 BETA (base GWAS).
Driven by a JSON config with the column names of the raw files; writes to the config's output_dir.

Usage (from examples/input_prep/):
    python preprocess/tlprs_format.py --config preprocess/configs/tlprs.sample_data.json
"""
import os
import sys
import json
import re
import shutil
import tempfile
import gzip
import zipfile
import pandas as pd
import subprocess


def load_config(config_path):
    with open(config_path, "r") as f:
        return json.load(f)


def read_file(filepath):
    filepath_lower = filepath.lower()

    if filepath_lower.endswith(".gz"):
        with gzip.open(filepath, "rt") as f:
            return pd.read_csv(f, sep=None, engine="python")

    elif filepath_lower.endswith(".zip"):
        dfs = []
        with zipfile.ZipFile(filepath, "r") as z:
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
        return pd.read_csv(filepath, sep=r"\s+", engine="python")

    elif filepath_lower.endswith(".json"):
        return pd.read_json(filepath)

    return pd.read_csv(filepath, sep=None, engine="python")


# --- Summary statistics ---
def standardize_sumstats_noninteractive(df, pop_name, mapping_std_to_src, required_cols, fixed_N=None, skip_missing=False):
    """
    mapping_std_to_src: dict e.g. {"SNP":"ID", "A1":"A1", "BETA":"BETA", "P":"P", "N":"N"}
    required_cols: list like ["SNP","A1","BETA"] or ["SNP","A1","BETA","N","P"]
    fixed_N: int or None (used only if N required but missing)
    """
    df.columns = [str(c).strip().upper() for c in df.columns]

    std_to_src = {}
    for std, src in (mapping_std_to_src or {}).items():
        if not src:
            continue
        std_to_src[str(std).strip().upper()] = str(src).strip().upper()

    rename_map = {}
    for std, src in std_to_src.items():
        if src in df.columns:
            rename_map[src] = std

    df = df.rename(columns=rename_map)
    df = df.loc[:, ~df.columns.duplicated()]

    req_upper = [c.upper() for c in required_cols]
    if "N" in req_upper and "N" not in df.columns:
        if fixed_N is None or str(fixed_N).strip() == "":
            if not skip_missing:
                raise ValueError(f"[{pop_name}] Missing N and fixed_N not provided.")
        else:
            df["N"] = int(fixed_N)

    missing = [c for c in req_upper if c not in df.columns]
    if missing and not skip_missing:
        raise ValueError(
            f"[{pop_name}] Missing required columns after mapping: {missing}. "
            f"Available: {list(df.columns)}. Mapping: {mapping_std_to_src}"
        )

    # TL-PRS target file uses lowercase beta and p.
    if "BETA" in df.columns:
        df = df.rename(columns={"BETA": "beta"})
    if "P" in df.columns:
        df = df.rename(columns={"P": "p"})

    # Keep only the required columns that exist (some may be absent when skip_missing is True).
    keep = []
    for c in req_upper:
        if c == "BETA" and "beta" in df.columns:
            keep.append("beta")
        elif c == "P" and "p" in df.columns:
            keep.append("p")
        elif c in df.columns:
            keep.append(c)

    return df[keep]


def process_sumstats_path_noninteractive(path, out_base, pop_name, mapping, required_cols, fixed_N=None,
                                        overwrite_existing=False, skip_missing=False):
    """
    Works for a file or a folder.
    Writes: out_base/sumstats/<pop_name>/<basename>.txt
    """
    out_dir = os.path.join(out_base, "sumstats", pop_name)
    os.makedirs(out_dir, exist_ok=True)

    if not os.path.exists(path):
        raise FileNotFoundError(f"[{pop_name}] sumstats_path not found: {path}")

    if os.path.isdir(path):
        files = [os.path.join(path, f) for f in os.listdir(path) if os.path.isfile(os.path.join(path, f))]
    else:
        files = [path]

    for f in files:
        try:
            df = read_file(f)
            df_std = standardize_sumstats_noninteractive(
                df=df,
                pop_name=pop_name,
                mapping_std_to_src=mapping,
                required_cols=required_cols,
                fixed_N=fixed_N,
                skip_missing=skip_missing
            )

            base = os.path.splitext(os.path.basename(f))[0]
            out_path = os.path.join(out_dir, f"{base}.txt")

            if os.path.exists(out_path) and not overwrite_existing:
                print(f"Warning: Skipping existing (overwrite_existing=False): {out_path}")
                continue

            df_std.to_csv(out_path, sep="\t", index=False)
            print(f"Saved TL-PRS sumstats for {pop_name}: {out_path} ({df_std.shape[0]} rows)")

        except Exception as e:
            print(f"Error: Skipping sumstats file {f} for {pop_name}: {e}")


# --- Genotypes ---
def _detect_genotype_mode_auto(geno_dir):
    """Per-chromosome if at least 5 .bed files carry a chrN pattern, else merged."""
    beds = [f for f in os.listdir(geno_dir) if f.lower().endswith(".bed")]
    pat = re.compile(r'chr(2[0-2]|1[0-9]|[1-9])', re.IGNORECASE)

    chr_like = [f for f in beds if pat.search(f)]
    if len(chr_like) >= 5:
        return "per_chromosome"
    return "merged"


def _place_geno_file(src, dst, overwrite=True, allow_symlink=True):
    """Place one genotype file. With allow_symlink, the .bed is symlinked to the source; all
    other files are copied. The source is never changed. Returns 'linked', 'copied' or 'skipped'."""
    try:
        if os.path.exists(dst) and os.path.samefile(src, dst):
            return "skipped"
    except (FileNotFoundError, OSError):
        pass
    if os.path.lexists(dst):
        if not overwrite:
            return "skipped"
        os.remove(dst)
    if allow_symlink and dst.endswith(".bed"):
        os.symlink(os.path.realpath(src), dst)
        return "linked"
    shutil.copy2(src, dst)
    return "copied"


def organize_genotype_files_noninteractive(geno_dir, output_base, pop_name, genotype_cfg,
                                           overwrite_existing=False, symlink_bed=False):
    """
    Place genotype files into <output_base>/genotypes/<pop_name>/.
    Supports merged or per-chromosome layouts (file_type auto, merged or per_chromosome).

    symlink_bed: symlink the .bed instead of copying it. Only safe when the .bed is not
    rewritten later; missingness handling (drop/fill) rewrites it.
    """
    if not os.path.isdir(geno_dir):
        raise FileNotFoundError(f"[{pop_name}] genotype_path is not a directory: {geno_dir}")

    out_pop_dir = os.path.join(output_base, "genotypes", pop_name)
    os.makedirs(out_pop_dir, exist_ok=True)

    file_type = (genotype_cfg or {}).get("file_type", "auto").lower()
    if file_type == "auto":
        mode = _detect_genotype_mode_auto(geno_dir)
    else:
        mode = file_type

    print(f"[{pop_name}] Genotype mode: {mode}")

    if mode == "merged":
        for ext in [".bed", ".bim", ".fam"]:
            matches = [f for f in os.listdir(geno_dir) if f.lower().endswith(ext)]
            if len(matches) == 0:
                raise ValueError(f"[{pop_name}] Missing {ext} in {geno_dir}")
            if len(matches) > 1:
                raise ValueError(f"[{pop_name}] Multiple {ext} found in {geno_dir}. Set file_type=per_chromosome or clean folder.")

            src = os.path.join(geno_dir, matches[0])
            dst = os.path.join(out_pop_dir, matches[0])
            if os.path.exists(dst) and not overwrite_existing:
                print(f"Warning: [{pop_name}] Skipping existing (overwrite_existing=False): {dst}")
                continue
            action = _place_geno_file(src, dst, overwrite=True, allow_symlink=symlink_bed)
            print(f"[{pop_name}] {action} ({'symlink' if action=='linked' else 'copy'}): {src} -> {dst}")

    elif mode in ("per_chromosome", "per_chrom", "multi_chromosome"):
        beds = [f for f in os.listdir(geno_dir) if f.lower().endswith(".bed")]
        chroms = []
        chrom_pat = re.compile(r'chr(2[0-2]|1[0-9]|[1-9])', re.IGNORECASE)

        for f in beds:
            m = chrom_pat.search(f)
            if m:
                chroms.append(m.group(1))

        chroms = sorted(set(chroms), key=lambda x: int(x))
        if not chroms:
            raise ValueError(f"[{pop_name}] No chr*.bed found in {geno_dir} but file_type=per_chromosome")

        for chrom in chroms:
            chr_dir = os.path.join(out_pop_dir, f"chr{chrom}")
            os.makedirs(chr_dir, exist_ok=True)

            for ext in [".bed", ".bim", ".fam"]:
                # Match chr{chrom} but not chr{chrom}0 (chr1 must not match chr10).
                pat = re.compile(rf'chr{chrom}(?!\d)', re.IGNORECASE)

                candidates = [f for f in os.listdir(geno_dir)
                            if f.lower().endswith(ext) and pat.search(f)]

                if not candidates:
                    print(f"Warning: [{pop_name}] Missing chr{chrom}{ext} in {geno_dir}")
                    continue

                src = os.path.join(geno_dir, candidates[0])
                dst = os.path.join(chr_dir, candidates[0])

                if os.path.exists(dst) and not overwrite_existing:
                    continue

                action = _place_geno_file(src, dst, overwrite=True, allow_symlink=symlink_bed)
                print(f"[{pop_name}] {action} ({'symlink' if action=='linked' else 'copy'}): {src} -> {dst}")

    else:
        raise ValueError(f"[{pop_name}] Unknown genotype file_type: {mode}")

    return out_pop_dir


def process_bim_fam_in_place(geno_pop_dir):
    """Standardize .bim and .fam in a population genotype output folder (merged or per-chromosome)."""
    if not os.path.isdir(geno_pop_dir):
        raise FileNotFoundError(f"Genotype output dir not found: {geno_pop_dir}")

    for root, _, files in os.walk(geno_pop_dir):
        for f in files:
            path = os.path.join(root, f)

            # A symlinked .bed points at the source; only copied files are rewritten.
            if os.path.islink(path):
                continue

            if f.lower().endswith(".bim"):
                df_bim = pd.read_csv(path, sep=r"\s+", engine="python", header=None)
                if df_bim.shape[1] != 6:
                    raise ValueError(f"Malformed BIM (needs 6 cols): {path} (found {df_bim.shape[1]})")
                df_bim[2] = df_bim[2].astype(int, errors="ignore")
                df_bim.to_csv(path, sep="\t", index=False, header=False)

            elif f.lower().endswith(".fam"):
                df_fam = pd.read_csv(path, sep=r"\s+", engine="python", header=None)
                if df_fam.shape[1] < 6:
                    df_fam = df_fam.reindex(columns=range(6), fill_value=0)
                df_fam.to_csv(path, sep="\t", index=False, header=False)

    print(f"Normalized .bim/.fam in: {geno_pop_dir}")


# --- Genotype missingness ---
# TL-PRS needs a complete genotype: it computes cor() on genotype blocks, and any missing call
# gives NA in the correlation matrix and a crash. options.genotype_missingness selects:
#   "none"      : leave as is (default)
#   "drop"      : plink --geno 0 (drop SNPs with any missing call)
#   "fill_mean" : per-SNP mean dosage, rounded to the nearest hard call (0/1/2)
#   "fill_mode" : per-SNP most common hard call
# TL-PRS does not prescribe a fill method. Fill uses bed-reader, imported only when needed.

def _find_bed_prefixes(geno_pop_dir):
    """Return all plink prefixes (paths minus .bed) under a population genotype dir."""
    prefixes = []
    for root, _, files in os.walk(geno_pop_dir):
        for f in files:
            if f.lower().endswith(".bed"):
                prefixes.append(os.path.join(root, f[:-4]))
    return sorted(prefixes)


def _resolve_plink_bin(opts):
    return opts.get("plink_bin") or os.environ.get("PLINK") or shutil.which("plink") or "plink"


def _genotype_drop_missing(prefix, plink_bin):
    """Run plink --geno 0 and replace the fileset in place."""
    tmp = prefix + ".__geno0"
    rc = subprocess.run([plink_bin, "--bfile", prefix, "--geno", "0", "--make-bed", "--out", tmp],
                        capture_output=True, text=True)
    if rc.returncode != 0 or not os.path.exists(tmp + ".bed"):
        raise RuntimeError(f"plink --geno 0 failed for {prefix}: {rc.stderr[-400:]}")
    for ext in (".bed", ".bim", ".fam"):
        shutil.move(tmp + ext, prefix + ext)
    for ext in (".log", ".nosex", ".hh", ".irem"):
        if os.path.exists(tmp + ext):
            os.remove(tmp + ext)


def _genotype_fill_missing(prefix, method):
    """Fill missing calls with the per-SNP rounded mean or mode, written back as a hard-call .bed."""
    import numpy as np
    from bed_reader import open_bed, to_bed
    with open_bed(prefix + ".bed") as bed:
        val = bed.read(dtype="float32")  # samples x variants; NaN = missing
        props = {"fid": bed.fid, "iid": bed.iid, "father": bed.father, "mother": bed.mother,
                 "sex": bed.sex, "pheno": bed.pheno, "chromosome": bed.chromosome,
                 "sid": bed.sid, "cm_position": bed.cm_position, "bp_position": bed.bp_position,
                 "allele_1": bed.allele_1, "allele_2": bed.allele_2}
    for j in range(val.shape[1]):
        col = val[:, j]; miss = np.isnan(col)
        if not miss.any():
            continue
        obs = col[~miss]
        if obs.size == 0:
            fillv = 0.0
        elif method == "fill_mode":
            vals, counts = np.unique(obs.astype(int), return_counts=True)
            fillv = float(vals[counts.argmax()])
        else:  # fill_mean
            fillv = float(np.round(obs.mean()))
        col[miss] = fillv
        val[:, j] = col
    to_bed(prefix + ".bed", val.astype(np.int8), properties=props)


def handle_genotype_missingness(geno_pop_dir, mode, opts):
    mode = (mode or "none").lower()
    if mode == "none":
        return
    plink_bin = _resolve_plink_bin(opts)
    for prefix in _find_bed_prefixes(geno_pop_dir):
        if mode == "drop":
            _genotype_drop_missing(prefix, plink_bin)
        elif mode in ("fill_mean", "fill_mode"):
            _genotype_fill_missing(prefix, mode)
        else:
            raise ValueError(f"Unknown genotype_missingness '{mode}' (use none/drop/fill_mean/fill_mode)")
        print(f"  genotype_missingness='{mode}' applied: {os.path.basename(prefix)}")
    print(f"Genotype missingness handled ({mode}) in: {geno_pop_dir}")


# --- Phenotypes ---
def _read_pheno_file_robust(path):
    """Read a phenotype file with whitespace, tab or comma separators. Needs a header with FID and IID."""
    for sep in [r"\s+", "\t", ","]:
        try:
            df = pd.read_csv(path, sep=sep, engine="python")
            cols = [c.upper() for c in df.columns]
            if "FID" in cols and "IID" in cols and len(df) > 0:
                return df
        except Exception:
            continue
    raise ValueError(f"Could not parse phenotype file (needs header with FID & IID): {path}")


def detect_pheno_file_noninteractive(pheno_path, tmp_root):
    """
    Supports .txt/.dat/.csv, .gz and .zip; returns a dataframe.
    A .gz is decompressed and a .zip extracted into tmp_root; for a .zip the first valid file is read.
    """
    low = pheno_path.lower()

    if low.endswith(".gz"):
        with gzip.open(pheno_path, "rt") as f:
            tmp_file = os.path.join(tmp_root, "pheno_decompressed.txt")
            with open(tmp_file, "w", encoding="utf-8") as out:
                out.write(f.read())
        return _read_pheno_file_robust(tmp_file)

    if low.endswith(".zip"):
        with zipfile.ZipFile(pheno_path, "r") as z:
            z.extractall(tmp_root)
        candidates = []
        for root, _, files in os.walk(tmp_root):
            for f in files:
                if f.lower().endswith((".txt", ".dat", ".csv", ".pheno")):
                    candidates.append(os.path.join(root, f))
        if not candidates:
            raise ValueError(f"No readable pheno files found in ZIP: {pheno_path}")
        last_err = None
        for c in candidates:
            try:
                return _read_pheno_file_robust(c)
            except Exception as e:
                last_err = e
        raise ValueError(f"ZIP extracted but no valid pheno with FID/IID found. Last error: {last_err}")

    return _read_pheno_file_robust(pheno_path)


def _ci_pick_columns(df_cols, requested_cols):
    """Case-insensitive column lookup: return the actual df column names that match the requested list."""
    if not requested_cols:
        return []
    lookup = {c.lower(): c for c in df_cols}
    picked = []
    for r in requested_cols:
        if not isinstance(r, str):
            continue
        key = r.strip().lower()
        if key in lookup:
            picked.append(lookup[key])
    return picked


def _next_indexed_path(out_dir, prefix, pop_name, overwrite_existing=False):
    """
    Returns a path like:
      pheno_bin_AFR.txt (if available)
      pheno_bin_AFR_2.txt (next)
      pheno_bin_AFR_3.txt ...
    """
    base = os.path.join(out_dir, f"{prefix}_{pop_name}.txt")

    if overwrite_existing:
        return base

    if not os.path.exists(base):
        return base

    i = 2
    while True:
        candidate = os.path.join(out_dir, f"{prefix}_{pop_name}_{i}.txt")
        if not os.path.exists(candidate):
            return candidate
        i += 1


def _recode_binary_01_series(s):
    """Recode a binary trait from PLINK 1/2 coding to 0/1 (1=control->0, 2=case->1).
    Other values (0, -9, NA, blanks) become NA. No change if already 0/1. TL-PRS glm(binomial) needs 0/1."""
    num = pd.to_numeric(s, errors="coerce")
    present = set(int(v) for v in num.dropna().unique())
    if present <= {0, 1}:
        return num
    return num.map({2: 1, 1: 0})


def process_pheno_file_noninteractive(df, output_dir, pop_name, pop_pheno_cfg, overwrite_existing=False):
    """
    Naming rule:
      - First file for pop: pheno_bin_<POP>.txt / pheno_quant_<POP>.txt
      - Additional files:  pheno_bin_<POP>_2.txt, _3.txt ... (same for quant)
    Each output holds FID IID, the trait(s) and the covariate(s).
    """
    pheno_out_dir = os.path.join(output_dir, "phenotypes")
    os.makedirs(pheno_out_dir, exist_ok=True)

    df.columns = [str(c).strip() for c in df.columns]
    cols_upper = [c.upper() for c in df.columns]

    if "FID" not in cols_upper or "IID" not in cols_upper:
        raise ValueError(f"[{pop_name}] phenotype must contain FID and IID. Found: {list(df.columns)}")

    fid_col = df.columns[cols_upper.index("FID")]
    iid_col = df.columns[cols_upper.index("IID")]

    binary_traits = _ci_pick_columns(df.columns, pop_pheno_cfg.get("binary_traits", []))
    quant_traits  = _ci_pick_columns(df.columns, pop_pheno_cfg.get("quantitative_traits", []))
    covariates    = _ci_pick_columns(df.columns, pop_pheno_cfg.get("covariates", []))

    if binary_traits:
        out_bin = _next_indexed_path(
            out_dir=pheno_out_dir,
            prefix="pheno_bin",
            pop_name=pop_name,
            overwrite_existing=overwrite_existing
        )
        df_out = df[[fid_col, iid_col] + binary_traits + covariates].copy()
        for tcol in binary_traits:
            df_out[tcol] = _recode_binary_01_series(df_out[tcol])
        print(f"  binary trait(s) {binary_traits} coded 0/1 (1->0, 2->1; required by TL_PRS)")
        df_out.to_csv(out_bin, sep="\t", index=False)
        print(f"Saved binary pheno (+covariates) for {pop_name}: {out_bin}")
    else:
        print(f"[{pop_name}] No binary traits found from config in phenotype file.")

    if quant_traits:
        out_q = _next_indexed_path(
            out_dir=pheno_out_dir,
            prefix="pheno_quant",
            pop_name=pop_name,
            overwrite_existing=overwrite_existing
        )
        df_out = df[[fid_col, iid_col] + quant_traits + covariates]
        df_out.to_csv(out_q, sep="\t", index=False)
        print(f"Saved quantitative pheno (+covariates) for {pop_name}: {out_q}")
    else:
        print(f"[{pop_name}] No quantitative traits found from config in phenotype file.")


def handle_pheno_input_noninteractive(pheno_path, output_dir, pop_name, pop_pheno_cfg, overwrite_existing=False):
    """
    A file is processed once; each file in a folder is processed separately (no merge).
    Repeated outputs get numeric suffixes: pheno_bin_POP.txt, pheno_bin_POP_2.txt, ...
    """
    tmp_root = tempfile.mkdtemp(prefix=f"tlprs_pheno_{pop_name}_", dir=output_dir)

    try:
        if os.path.isfile(pheno_path):
            df = detect_pheno_file_noninteractive(pheno_path, tmp_root)
            process_pheno_file_noninteractive(
                df=df,
                output_dir=output_dir,
                pop_name=pop_name,
                pop_pheno_cfg=pop_pheno_cfg,
                overwrite_existing=overwrite_existing
            )
            return

        if os.path.isdir(pheno_path):
            files = [os.path.join(pheno_path, f) for f in os.listdir(pheno_path)
                     if os.path.isfile(os.path.join(pheno_path, f))
                     and f.lower().endswith((".txt", ".dat", ".csv", ".pheno", ".gz", ".zip"))]

            if not files:
                print(f"Warning: [{pop_name}] No phenotype files found in folder: {pheno_path}")
                return

            for f in sorted(files):
                try:
                    df = detect_pheno_file_noninteractive(f, tmp_root)
                    process_pheno_file_noninteractive(
                        df=df,
                        output_dir=output_dir,
                        pop_name=pop_name,
                        pop_pheno_cfg=pop_pheno_cfg,
                        overwrite_existing=overwrite_existing
                    )
                except Exception as e:
                    print(f"Error: [{pop_name}] Skipping phenotype file {f}: {e}")
            return

        print(f"Warning: [{pop_name}] phenotype_path not found: {pheno_path}")

    finally:
        shutil.rmtree(tmp_root, ignore_errors=True)


# --- Main ---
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


def main():
    cfg = load_config(_config_path_from_argv(sys.argv[1:]))["tlprs"]["pre_processing"]

    out_dir = cfg["output_dir"]
    os.makedirs(out_dir, exist_ok=True)

    pops = cfg["populations"]
    mappings = cfg["column_mappings"]["by_population"]
    fixedN = (cfg.get("fixed_N", {}).get("by_population", {}) or {})
    opts = cfg.get("options", {}) or {}

    base_pop = next((p for p in pops if p.get("type", "").lower() == "base"), None)
    target_pop = next((p for p in pops if p.get("type", "").lower() == "target"), None)

    if not base_pop or not target_pop:
        raise ValueError("TL-PRS config must include one population with type=base and one with type=target.")

    REQUIRED_BASE = ["SNP", "A1", "BETA"]
    REQUIRED_TARGET = ["SNP", "A1", "BETA", "N", "P"]

    process_sumstats_path_noninteractive(
        path=base_pop["sumstats_path"],
        out_base=out_dir,
        pop_name=base_pop["name"],
        mapping=mappings.get(base_pop["name"], {}),
        required_cols=REQUIRED_BASE,
        fixed_N=None,
        overwrite_existing=opts.get("overwrite_existing", False),
        skip_missing=opts.get("skip_missing_columns", False)
    )

    process_sumstats_path_noninteractive(
        path=target_pop["sumstats_path"],
        out_base=out_dir,
        pop_name=target_pop["name"],
        mapping=mappings.get(target_pop["name"], {}),
        required_cols=REQUIRED_TARGET,
        fixed_N=fixedN.get(target_pop["name"], ""),
        overwrite_existing=opts.get("overwrite_existing", False),
        skip_missing=opts.get("skip_missing_columns", False)
    )

    print(f"\nTL-PRS sumstats preprocessing complete. Outputs in: {out_dir}")

    geno_cfg = cfg.get("genotype_config", {}) or {}
    overwrite = bool(opts.get("overwrite_existing", False))
    # The .bed is symlinked only when no missingness rewrite follows; drop/fill regenerate it.
    miss_mode = str(opts.get("genotype_missingness", "none")).lower()
    symlink_bed = (miss_mode == "none")

    print(f"\n=== Step: Genotype preprocessing (.bed {'symlinked' if symlink_bed else 'copied'} + normalize) ===")

    for pop in pops:
        pop_name = pop["name"]
        geno_path = pop.get("genotype_path", "")
        if not geno_path:
            print(f"Warning: [{pop_name}] No genotype_path provided. Skipping.")
            continue

        out_pop_geno = organize_genotype_files_noninteractive(
            geno_dir=geno_path,
            output_base=out_dir,
            pop_name=pop_name,
            genotype_cfg=geno_cfg,
            overwrite_existing=overwrite,
            symlink_bed=symlink_bed
        )
        process_bim_fam_in_place(out_pop_geno)
        handle_genotype_missingness(out_pop_geno, opts.get("genotype_missingness", "none"), opts)

    print("\n=== Step: Phenotype preprocessing (traits + covariates inside output) ===")

    pheno_by_pop = (cfg.get("phenotype_config", {}).get("by_population", {}) or {})

    if opts.get("process_binary_phenotypes") or opts.get("process_quantitative_phenotypes"):
        for pop in pops:
            pop_name = pop["name"]
            pheno_path = pop.get("phenotype_path", "")

            if not pheno_path:
                print(f"Warning: [{pop_name}] No phenotype_path provided. Skipping.")
                continue

            pop_ph_cfg = pheno_by_pop.get(pop_name, {})
            if not pop_ph_cfg:
                print(f"Warning: [{pop_name}] No phenotype_config.by_population entry found. Skipping.")
                continue

            handle_pheno_input_noninteractive(
                pheno_path=pheno_path,
                output_dir=out_dir,
                pop_name=pop_name,
                pop_pheno_cfg=pop_ph_cfg,
                overwrite_existing=overwrite
            )
    else:
        print("Phenotype processing disabled by options.")


if __name__ == "__main__":
    main()
