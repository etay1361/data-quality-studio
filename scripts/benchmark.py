"""Performance and memory benchmark of the whole workflow (Milestone 6.6).

Run by hand, never by the test suite (no new dependencies):

    python scripts/benchmark.py                 # every scenario, one subprocess each
    python scripts/benchmark.py large --json out.json   # one scenario

Scenarios: ``sample`` (the built-in sample), ``rows50k`` (50,000 rows × 20 columns),
``large`` (100,000 × 20, the architecture's target workload), ``csv20mb`` (a CSV close
to the 20 MB upload limit), ``xlsx3m`` / ``xlsx20mb`` (workbooks of about 2.8 million
cells, within the import limit, and of about 3.7 million cells close to 20 MB, above
it), and ``concurrent`` (four XLSX exports, two PDFs, and a PNG at the same time).
Each scenario runs in a fresh process, so peaks never mix.

For every stage (import, profiling, quality checks and rules, cleaning, analysis,
exports) it records the elapsed time and, from the operating system (not tracemalloc,
which misses native pandas and NumPy memory):

- the current RSS of this process after the stage,
- the highest RSS of this process during the stage (sampled every 20 ms),
- the highest total RSS of its child processes during the stage (Chromium, for PNGs),

and, at the end: the process's peak RSS, the estimated memory of the datasets and of the
cleaning and analysis retention (the application's own estimates), the RSS left after
the dataset is replaced by a tiny one and garbage is collected, and the difference
between RSS and the estimated live data (memory the allocator keeps, not live objects).

A refused operation (an export over a limit, a budget) is recorded as refused, never
bypassed. Generated input files are cached in the system's temporary folder.
"""

import argparse
import ctypes
import gc
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

CACHE = Path(tempfile.gettempdir()) / "dqs-benchmark"
SCENARIOS = ("sample", "rows50k", "large", "csv20mb", "xlsx3m", "xlsx20mb", "concurrent")
MIB = 2**20


# --- Process memory from the operating system ---------------------------------------


if sys.platform == "win32":
    from ctypes import wintypes

    class _Counters(ctypes.Structure):
        _fields_ = [
            ("cb", wintypes.DWORD),
            ("PageFaultCount", wintypes.DWORD),
            ("PeakWorkingSetSize", ctypes.c_size_t),
            ("WorkingSetSize", ctypes.c_size_t),
            ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
            ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
            ("PagefileUsage", ctypes.c_size_t),
            ("PeakPagefileUsage", ctypes.c_size_t),
        ]

    class _Entry(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD),
            ("cntUsage", wintypes.DWORD),
            ("th32ProcessID", wintypes.DWORD),
            ("th32DefaultHeapID", ctypes.c_void_p),
            ("th32ModuleID", wintypes.DWORD),
            ("cntThreads", wintypes.DWORD),
            ("th32ParentProcessID", wintypes.DWORD),
            ("pcPriClassBase", ctypes.c_long),
            ("dwFlags", wintypes.DWORD),
            ("szExeFile", ctypes.c_wchar * 260),
        ]

    _psapi = ctypes.WinDLL("psapi")
    _kernel = ctypes.WinDLL("kernel32")
    _kernel.GetCurrentProcess.restype = wintypes.HANDLE
    _kernel.OpenProcess.restype = wintypes.HANDLE
    _kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    _kernel.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    _kernel.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    _kernel.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
    _kernel.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
    _kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    _psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD]

    def _counters(handle) -> _Counters:
        counters = _Counters()
        counters.cb = ctypes.sizeof(counters)
        _psapi.GetProcessMemoryInfo(handle, ctypes.byref(counters), counters.cb)
        return counters

    def rss() -> int:
        return _counters(_kernel.GetCurrentProcess()).WorkingSetSize

    def peak_rss() -> int:
        return _counters(_kernel.GetCurrentProcess()).PeakWorkingSetSize

    def children_rss() -> int:
        snapshot = _kernel.CreateToolhelp32Snapshot(2, 0)  # TH32CS_SNAPPROCESS
        parents: dict[int, int] = {}
        entry = _Entry()
        entry.dwSize = ctypes.sizeof(entry)
        ok = _kernel.Process32FirstW(snapshot, ctypes.byref(entry))
        while ok:
            parents[entry.th32ProcessID] = entry.th32ParentProcessID
            ok = _kernel.Process32NextW(snapshot, ctypes.byref(entry))
        _kernel.CloseHandle(snapshot)
        family, changed = {os.getpid()}, True
        while changed:
            changed = False
            for pid, parent in parents.items():
                if parent in family and pid not in family:
                    family.add(pid)
                    changed = True
        total = 0
        for pid in family - {os.getpid()}:
            handle = _kernel.OpenProcess(0x1000 | 0x0010, False, pid)  # query, read
            if handle:
                total += _counters(handle).WorkingSetSize
                _kernel.CloseHandle(handle)
        return total

else:

    def _status(pid: str, field: str) -> int:
        try:
            for line in Path(f"/proc/{pid}/status").read_text().splitlines():
                if line.startswith(field + ":"):
                    return int(line.split()[1]) * 1024
        except OSError:
            pass
        return 0

    def rss() -> int:
        return _status("self", "VmRSS")

    def peak_rss() -> int:
        return _status("self", "VmHWM")

    def children_rss() -> int:
        parents = {}
        for stat in Path("/proc").glob("[0-9]*/stat"):
            try:
                parents[int(stat.parent.name)] = int(stat.read_text().rsplit(")", 1)[1].split()[1])
            except (OSError, ValueError, IndexError):
                continue
        family, changed = {os.getpid()}, True
        while changed:
            changed = False
            for pid, parent in parents.items():
                if parent in family and pid not in family:
                    family.add(pid)
                    changed = True
        return sum(_status(str(pid), "VmRSS") for pid in family - {os.getpid()})


class Sampler:
    """The highest RSS of this process and of its children while a stage runs."""

    def __init__(self, children: bool) -> None:
        self.children = children
        self.peak = self.child_peak = 0
        self.running = True
        self.thread = threading.Thread(target=self._run, daemon=True)

    def _run(self) -> None:
        while self.running:
            self.peak = max(self.peak, rss())
            if self.children:
                self.child_peak = max(self.child_peak, children_rss())
            time.sleep(0.02)

    def __enter__(self) -> "Sampler":
        self.thread.start()
        return self

    def __exit__(self, *exc) -> None:
        self.running = False
        self.thread.join()
        self.peak = max(self.peak, rss())


# --- Input data ---------------------------------------------------------------------


def make_frame(rows: int, seed: int = 66) -> pd.DataFrame:
    """20 columns of mixed kinds, with the usual problems: variants, gaps, repeats."""
    rng = np.random.default_rng(seed)
    regions = np.array(["North", "South", "East", "West", " North", "south"])
    frame = pd.DataFrame(
        {
            "order_id": [f"O{n:07d}" for n in range(rows)],
            "customer_id": [f"C{n:05d}" for n in rng.integers(0, 20_000, rows)],
            "region": rng.choice(regions, rows),
            "country": rng.choice(["DE", "FR", "IT", "ES", "NL", "PL"], rows),
            "city": rng.choice([f"City {n}" for n in range(300)], rows),
            "category": rng.choice(["Books", "Toys", "Garden", "Tools", "Music"], rows),
            "quantity": rng.integers(1, 20, rows).astype(object),
            "unit_price": np.round(rng.uniform(1, 900, rows), 2),
            "discount": np.round(rng.uniform(0, 0.4, rows), 3),
            "total": np.round(rng.uniform(1, 9000, rows), 2),
            "order_date": pd.date_range("2022-01-01", periods=rows, freq="7min").strftime(
                "%Y-%m-%d"
            ),
            "ship_days": rng.integers(0, 15, rows),
            "status": rng.choice(["new", "paid", "shipped", "returned"], rows),
            "payment": rng.choice(["card", "paypal", "transfer"], rows),
            "rating": rng.integers(1, 6, rows).astype(float),
            "email": [f"user{n}@example.com" for n in rng.integers(0, 50_000, rows)],
            "note": rng.choice(["", "", "", "gift", "fragile", "call first"], rows),
            "flag": rng.choice(["True", "False"], rows),
            "score": rng.normal(50, 15, rows).round(4),
            "unused": [None] * rows,
        }
    )
    frame.loc[rng.choice(rows, rows // 50, replace=False), "unit_price"] = np.nan
    frame.loc[rng.choice(rows, rows // 100, replace=False), "rating"] = np.nan
    frame.loc[rng.choice(rows, rows // 500, replace=False), "quantity"] = "n/a"
    repeats = frame.iloc[: rows // 100]
    return pd.concat([frame, repeats], ignore_index=True)


def csv_file(name: str, rows: int) -> Path:
    path = CACHE / name
    if not path.exists():
        CACHE.mkdir(parents=True, exist_ok=True)
        make_frame(rows).to_csv(path, index=False)
    return path


def xlsx_file(name: str, cells: int) -> Path:
    """A workbook of about ``cells`` cells (20 columns), written with openpyxl."""
    import openpyxl  # noqa: PLC0415

    path = CACHE / name
    if not path.exists():
        CACHE.mkdir(parents=True, exist_ok=True)
        frame = make_frame(cells // 20 // 101 * 100)
        workbook = openpyxl.Workbook(write_only=True)
        sheet = workbook.create_sheet("Orders")
        sheet.append(list(frame.columns))
        for row in frame.itertuples(index=False):
            sheet.append([None if (isinstance(v, float) and np.isnan(v)) else v for v in row])
        workbook.save(path)
    return path


# --- The workflow -------------------------------------------------------------------


class Run:
    def __init__(self, scenario: str) -> None:
        self.scenario = scenario
        self.stages: list[dict] = []
        self.notes: list[str] = []

    def stage(self, name: str, action: Callable[[], object], *, children: bool = False):
        before = rss()
        start = time.perf_counter()
        outcome, result = "ok", None
        with Sampler(children) as sampler:
            try:
                result = action()
            except Exception as error:  # recorded, never bypassed
                outcome = f"refused or failed: {type(error).__name__}: {error}"[:300]
        self.stages.append(
            {
                "stage": name,
                "seconds": round(time.perf_counter() - start, 3),
                "rss_before_mib": round(before / MIB, 1),
                "rss_after_mib": round(rss() / MIB, 1),
                "stage_peak_rss_mib": round(sampler.peak / MIB, 1),
                "children_peak_rss_mib": round(sampler.child_peak / MIB, 1) if children else None,
                "outcome": outcome,
            }
        )
        return result


def workflow(run: Run, name: str, content: bytes, sheet: str | None) -> dict:
    from core.cleaning.conversion import ConvertType  # noqa: PLC0415
    from core.cleaning.duplicates import RemoveDuplicateRows  # noqa: PLC0415
    from core.cleaning.text import TrimWhitespace  # noqa: PLC0415
    from core.common.aggregation_types import AggFunction, GroupConfig, Measure  # noqa: PLC0415
    from core.common.analysis_types import InputChoice, SourceRef, WorkArea  # noqa: PLC0415
    from core.common.calculation_types import Calculation, Operand, Operation  # noqa: PLC0415
    from core.common.chart_types import ChartConfig, ChartType  # noqa: PLC0415
    from core.common.data_types import DatasetSource, ImportOptions  # noqa: PLC0415
    from core.common.filter_types import (  # noqa: PLC0415
        FilterCondition,
        FilterConfig,
        FilterOperator,
    )
    from core.common.quality_types import QualityConfig  # noqa: PLC0415
    from core.common.report_types import ALL_SECTIONS  # noqa: PLC0415
    from core.common.rule_types import (  # noqa: PLC0415
        RangeParams,
        RequiredParams,
        RuleType,
        UniqueParams,
    )
    from core.common.trend_types import Period, TrendConfig  # noqa: PLC0415
    from core.exporting import chart_export  # noqa: PLC0415
    from core.ingestion.file_reader import SourceFile, read_dataset  # noqa: PLC0415
    from core.profiling.profiler import profile_dataset  # noqa: PLC0415
    from state import (  # noqa: PLC0415
        cleaning_manager,
        dataset_manager,
        export_manager,
        quality_manager,
        session_manager,
        workspace_manager,
    )
    from ui.visualizations import export_figure  # noqa: PLC0415

    store: dict = {}
    session_manager.initialize_session(store)
    baseline = rss()
    parsed = run.stage(
        "import (read)",
        lambda: read_dataset(SourceFile(name, content), ImportOptions(sheet_name=sheet)),
    )
    if parsed is None:
        return {"baseline_rss_mib": round(baseline / MIB, 1)}
    run.stage("import (commit)", lambda: dataset_manager.import_dataset(store, parsed))
    parsed = None  # the commit keeps what it needs
    original = dataset_manager.get_original(store)
    run.notes.append(f"{name}: {original.shape[0]:,} rows × {original.shape[1]:,} columns")
    run.stage("profiling", lambda: profile_dataset(original))
    run.stage(
        "quality checks",
        lambda: quality_manager.run_checks(store, DatasetSource.CLEANED, QualityConfig()),
    )
    columns = set(original.columns)

    def rules() -> None:
        first = str(original.columns[0])
        quality_manager.create_rule(store, RuleType.UNIQUE, first, UniqueParams())
        quality_manager.create_rule(store, RuleType.REQUIRED, first, RequiredParams(), name="Req")
        if "total" in columns:
            quality_manager.create_rule(
                store, RuleType.RANGE, "total", RangeParams(minimum=0, maximum=10_000)
            )
        quality_manager.run_enabled_rules(store, DatasetSource.CLEANED)

    run.stage("custom rules (3)", rules)

    def apply(operation) -> None:
        cleaning_manager.apply_preview(store, cleaning_manager.create_preview(store, operation))

    run.stage("cleaning: remove duplicates", lambda: apply(RemoveDuplicateRows()))
    text = [c for c in ("region", "customer_segment", "product_category") if c in columns]
    run.stage("cleaning: trim", lambda: apply(TrimWhitespace(tuple(text))))
    date = "order_date" if "order_date" in columns else None
    if date:
        run.stage("cleaning: convert date", lambda: apply(ConvertType((date,), "datetime")))
    history = cleaning_manager.get_history(store)
    if len(history) > 1:
        run.stage(
            "cleaning: restore step 1",
            lambda: cleaning_manager.restore_step(store, history[1].step_id),
        )
    if date:  # restore dropped the date conversion: redo it for the analysis
        run.stage("cleaning: convert date again", lambda: apply(ConvertType((date,), "datetime")))

    cleaned_ref = SourceRef.cleaned()
    number = next(c for c in ("total", "unit_price", "quantity") if c in columns)
    group_col = next(c for c in ("region", "country", "payment_method") if c in columns)

    def enriched() -> None:
        workspace_manager.create_enriched(store, cleaned_ref)
        workspace_manager.add_calculated_column(
            store,
            "With tax",
            Calculation(Operation.MULTIPLY, (Operand(column=number), Operand(value="1.2"))),
        )

    run.stage("analysis: enriched + column", enriched)
    run.stage(
        "analysis: filters",
        lambda: workspace_manager.run_filters(
            store,
            cleaned_ref,
            FilterConfig(
                conditions=(FilterCondition(group_col, FilterOperator.NOT_EQUALS, value="West"),)
            ),
        ),
    )
    group = GroupConfig(
        (group_col,), (Measure(AggFunction.SUM, number, "Sum"),), InputChoice.SOURCE
    )
    run.stage(
        "analysis: group by", lambda: workspace_manager.run_group_by(store, cleaned_ref, group)
    )
    run.stage(
        "analysis: save table",
        lambda: workspace_manager.save_table(store, WorkArea.GROUP_BY, "Grouped"),
    )
    if date:
        trend = TrendConfig(date, Period.MONTH, (Measure(AggFunction.ROW_COUNT, None, "Rows"),))
        run.stage("analysis: trend", lambda: workspace_manager.run_trend(store, cleaned_ref, trend))
    bar = ChartConfig(
        ChartType.BAR, category=group_col, measure=Measure(AggFunction.ROW_COUNT, None, "n")
    )
    run.stage("analysis: chart", lambda: workspace_manager.run_chart(store, cleaned_ref, bar))
    chart = run.stage("analysis: save chart", lambda: workspace_manager.save_chart(store, "Chart"))

    run.stage("export: CSV (Cleaned)", lambda: export_manager.downloader(store, "cleaned", "csv")())
    run.stage(
        "export: XLSX (Cleaned)", lambda: export_manager.downloader(store, "cleaned", "xlsx")()
    )
    if chart is not None and chart_export.png_status().available:
        key = f"artifact:{chart.artifact_id}"
        run.stage(
            "export: PNG",
            lambda: export_manager.png_downloader(store, key, export_figure)(),
            children=True,
        )
    inputs = export_manager.report_inputs(store)
    run.stage(
        "export: PDF (all sections)",
        lambda: export_manager.report_downloader(inputs, ALL_SECTIONS)(),
    )
    inputs = None

    dataset = dataset_manager.get_dataset(store)
    live = sum(
        int(frame.memory_usage(deep=True).sum()) for frame in (dataset.original, dataset.cleaned)
    )
    history_usage = cleaning_manager.get_usage(store)
    analysis_usage = workspace_manager.get_usage(store)
    dataset = original = None
    gc.collect()
    end = rss()
    estimated = live + history_usage.retained_bytes + analysis_usage.retained_bytes
    run.stage(
        "replace with a tiny dataset",
        lambda: dataset_manager.import_dataset(
            store,
            read_dataset(SourceFile("tiny.csv", b"a\n1\n"), ImportOptions()),
            confirm_replace=True,
        ),
    )
    gc.collect()
    after_replacement = rss()
    live_objects = live_data_bytes()
    return {
        "baseline_rss_mib": round(baseline / MIB, 1),
        "rss_end_of_workflow_mib": round(end / MIB, 1),
        "estimated_live_data_mib": round(estimated / MIB, 1),
        "of_which_datasets_mib": round(live / MIB, 1),
        "of_which_cleaning_history_mib": round(history_usage.retained_bytes / MIB, 1),
        "of_which_analysis_mib": round(analysis_usage.retained_bytes / MIB, 1),
        "rss_minus_estimate_mib": round((end - baseline - estimated) / MIB, 1),
        "rss_after_replacement_mib": round(after_replacement / MIB, 1),
        "live_pandas_numpy_after_replacement_mib": round(live_objects / MIB, 1),
        "allocator_retained_after_replacement_mib": round(
            (after_replacement - baseline - live_objects) / MIB, 1
        ),
        "after_replacement_vs_baseline_pct": round(
            100 * (after_replacement - baseline) / baseline, 1
        ),
    }


def live_data_bytes() -> int:
    """The memory of the pandas and NumPy objects still alive (found through the garbage
    collector): data really retained, as opposed to memory the allocator keeps."""
    seen: set[int] = set()
    total = 0
    for item in gc.get_objects():
        if isinstance(item, pd.DataFrame) and id(item) not in seen:
            seen.add(id(item))
            total += int(item.memory_usage(deep=True).sum())
        elif isinstance(item, pd.Series) and id(item) not in seen:
            seen.add(id(item))
            total += int(item.memory_usage(deep=True))
    arrays = [a for a in gc.get_objects() if isinstance(a, np.ndarray) and a.base is None]
    return total + sum(a.nbytes for a in arrays if a.nbytes > 64 * 1024)


def concurrent_exports(run: "Run") -> dict:
    """Several heavy exports at once on the 100,000 × 20 dataset (Milestone 6.6, D6)."""
    from core.cleaning.duplicates import RemoveDuplicateRows  # noqa: PLC0415
    from core.common.aggregation_types import AggFunction, Measure  # noqa: PLC0415
    from core.common.analysis_types import SourceRef  # noqa: PLC0415
    from core.common.chart_types import ChartConfig, ChartType  # noqa: PLC0415
    from core.common.data_types import ImportOptions  # noqa: PLC0415
    from core.common.report_types import ALL_SECTIONS  # noqa: PLC0415
    from core.exporting import chart_export  # noqa: PLC0415
    from core.ingestion.file_reader import SourceFile, read_dataset  # noqa: PLC0415
    from state import (  # noqa: PLC0415
        cleaning_manager,
        dataset_manager,
        export_manager,
        session_manager,
        workspace_manager,  # noqa: PLC0415
    )
    from ui.visualizations import export_figure  # noqa: PLC0415

    store: dict = {}
    session_manager.initialize_session(store)
    content = csv_file("large.csv", 100_000).read_bytes()
    dataset_manager.import_dataset(
        store, read_dataset(SourceFile("large.csv", content), ImportOptions())
    )
    preview = cleaning_manager.create_preview(store, RemoveDuplicateRows())
    cleaning_manager.apply_preview(store, preview)  # 100,000 × 20: within the XLSX limit
    bar = ChartConfig(
        ChartType.BAR, category="region", measure=Measure(AggFunction.ROW_COUNT, None, "n")
    )
    workspace_manager.run_chart(store, SourceRef.cleaned(), bar)
    chart = workspace_manager.save_chart(store, "Chart")
    builders = [export_manager.downloader(store, "cleaned", "xlsx") for _ in range(4)]
    inputs = export_manager.report_inputs(store)
    builders += [export_manager.report_downloader(inputs, ALL_SECTIONS) for _ in range(2)]
    if chart_export.png_status().available:
        key = f"artifact:{chart.artifact_id}"
        builders.append(export_manager.png_downloader(store, key, export_figure))
    baseline = rss()
    outcomes: list[str] = []

    def work(build) -> None:
        try:
            build()
            outcomes.append("ok")
        except Exception as error:
            outcomes.append(type(error).__name__)

    def together() -> None:
        threads = [threading.Thread(target=work, args=(b,)) for b in builders]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

    run.stage(f"{len(builders)} exports at once (4 XLSX, 2 PDF, PNG)", together, children=True)
    return {
        "baseline_rss_mib": round(baseline / MIB, 1),
        "outcomes": outcomes,
        "process_peak_rss_mib": round(peak_rss() / MIB, 1),
    }


def scenario_input(scenario: str) -> tuple[str, bytes, str | None]:
    if scenario == "sample":
        path = ROOT / "sample_data" / "ecommerce_sample.csv"
        return path.name, path.read_bytes(), None
    if scenario == "rows50k":
        return "rows50k.csv", csv_file("rows50k.csv", 50_000).read_bytes(), None
    if scenario == "large":
        return "large.csv", csv_file("large.csv", 100_000).read_bytes(), None
    if scenario == "csv20mb":
        return "csv20mb.csv", csv_file("csv20mb.csv", 135_000).read_bytes(), None
    if scenario == "xlsx3m":
        return "xlsx3m.xlsx", xlsx_file("xlsx3m.xlsx", 3_000_000).read_bytes(), "Orders"
    if scenario == "xlsx20mb":
        return "xlsx20mb.xlsx", xlsx_file("xlsx20mb.xlsx", 3_700_000).read_bytes(), "Orders"
    raise ValueError(scenario)


def warm_up() -> None:
    """Run the workflow once on the sample, so the libraries it loads (pandas engines,
    ReportLab, Plotly, Kaleido) are in memory before the baseline is taken: what grows
    afterwards is data, not code."""
    path = ROOT / "sample_data" / "ecommerce_sample.csv"
    workflow(Run("warm-up"), path.name, path.read_bytes(), None)
    gc.collect()


def run_one(scenario: str) -> dict:
    warm_up()
    run = Run(scenario)
    if scenario == "concurrent":
        summary = concurrent_exports(run)
        return {"scenario": scenario, "stages": run.stages, "summary": summary, "notes": []}
    name, content, sheet = scenario_input(scenario)
    run.notes.append(f"input file: {len(content) / MIB:.1f} MiB")
    summary = workflow(run, name, content, sheet)
    summary["process_peak_rss_mib"] = round(peak_rss() / MIB, 1)
    return {"scenario": scenario, "stages": run.stages, "summary": summary, "notes": run.notes}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("scenario", nargs="?", choices=(*SCENARIOS, "all"), default="all")
    parser.add_argument("--json", type=Path)
    parser.add_argument("--prepare", action="store_true", help="only generate the input files")
    args = parser.parse_args()
    if args.prepare:
        for scenario in SCENARIOS[:-1]:
            scenario_input(scenario)
        return
    if args.scenario != "all":
        result = run_one(args.scenario)
        text = json.dumps(result, indent=2)
        if args.json:
            args.json.write_text(text, encoding="utf-8")
        print(text)
        return
    results = []
    for scenario in SCENARIOS:
        out = CACHE / f"result-{scenario}.json"
        out.unlink(missing_ok=True)  # never read a previous run's result
        completed = subprocess.run(
            [sys.executable, __file__, scenario, "--json", str(out)],
            capture_output=True,
            text=True,
            check=False,
        )
        if completed.returncode != 0 or not out.exists():
            results.append({"scenario": scenario, "error": completed.stderr[-2000:]})
        else:
            results.append(json.loads(out.read_text(encoding="utf-8")))
    text = json.dumps(results, indent=2)
    if args.json:
        args.json.write_text(text, encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()
