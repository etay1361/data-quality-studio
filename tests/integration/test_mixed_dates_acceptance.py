"""BUG-005 end to end on the application's own sample (AppTest).

The sample's ``order_date`` mixes ISO dates with 20 US-style MM/DD/YYYY dates (as the
generator documents) and 12 missing values. The column is converted safely on the
Cleaning page (the day/month order chosen explicitly), then a monthly Trend Analysis
of the Cleaned data is checked against an independent reading of the CSV, and drawn as
existing values (no re-aggregation).
"""

import re
from collections import defaultdict
from collections.abc import Callable
from datetime import datetime
from decimal import Decimal
from pathlib import Path

import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

from core.cleaning.conversion import DayOrder, TargetType
from core.common.aggregation_types import AggFunction
from core.common.analysis_types import SourceRef, WorkArea
from core.common.chart_types import ChartSource, ChartType, PlotMode, SourceChoice, XAxis
from core.common.data_types import ImportOptions
from core.ingestion.file_reader import SourceFile, read_dataset
from state import dataset_manager, session_manager, workspace_manager
from views.analysis_trends import DRAFT_KEY

B = "cleaning.builder"
C = f"{B}.convert_type"


def check(app: AppTest) -> AppTest:
    assert not app.exception, [exception.value for exception in app.exception]
    return app


def widget(app: AppTest, kind: str, suffix: str):
    return next(w for w in getattr(app, kind) if str(w.key).endswith(suffix))


def set_value(app: AppTest, kind: str, suffix: str, value) -> AppTest:
    return check(widget(app, kind, suffix).set_value(value).run())


def click(app: AppTest, suffix: str) -> AppTest:
    return check(widget(app, "button", suffix).click().run())


def joined(app: AppTest, kind: str) -> str:
    text = "\n".join(str(element.value) for element in getattr(app, kind))
    return re.sub(r"\\(.)", r"\1", text)  # Markdown escapes removed


def independent_monthly_totals(path: Path) -> dict[str, Decimal]:
    """The CSV read with the generator's documented meaning: ISO or MM/DD/YYYY."""
    frame = pd.read_csv(path, dtype=str, keep_default_na=False)
    totals: dict[str, Decimal] = defaultdict(Decimal)
    for raw, total in zip(frame["order_date"], frame["order_total"], strict=True):
        if not raw.strip():
            continue
        day = datetime.strptime(raw, "%m/%d/%Y") if "/" in raw else datetime.fromisoformat(raw)
        totals[day.strftime("%Y-%m")] += Decimal(total) if total.strip() else Decimal(0)
    return dict(totals)


@pytest.fixture
def app(make_app: Callable[[], AppTest], project_root: Path) -> AppTest:
    path = project_root / "sample_data" / "ecommerce_sample.csv"
    store: dict = {}
    session_manager.initialize_session(store)
    dataset_manager.import_dataset(
        store, read_dataset(SourceFile(path.name, path.read_bytes()), ImportOptions())
    )
    app = make_app()
    for key, value in store.items():
        app.session_state[key] = value
    app.run()
    app.switch_page("views/cleaning_page.py")
    return check(app.run())


def test_the_sample_converts_and_its_monthly_trend_matches_the_source(app, project_root):
    original = dataset_manager.get_original(app.session_state).copy()
    # --- Cleaning: Convert type, Detect automatically --------------------------------
    set_value(app, "radio", f"{B}.category", "Values and types")
    check(app.selectbox(key=f"{B}.action.values_and_types").select("Convert type").run())
    set_value(app, "selectbox", f"{C}.target", TargetType.DATETIME)
    set_value(app, "multiselect", f"{C}.columns", ["order_date"])
    assert widget(app, "radio", f"{C}.date_mode").value == "detect"
    shown = joined(app, "markdown") + joined(app, "caption")
    assert "Choose the day/month order" in shown
    assert "7 slash dates read as two different dates" in shown  # never guessed
    assert "13 can only be read month first" in shown
    reading = next(t.value for t in app.dataframe if "Read as" in t.value.columns)
    assert dict(zip(reading["Read as"], reading["Values"], strict=True)) == {
        "YYYY-MM-DD": 968,
        "Slash dates waiting for the day/month order": 20,
        "Missing (stay missing)": 12,
    }  # each of the 1,000 values counted once
    click(app, "cleaning.preview")
    assert "day/month order must be chosen" in joined(app, "error")
    assert not any(str(b.key).startswith("cleaning.apply.") for b in app.button)  # no Apply
    # --- The order chosen explicitly: Month first ------------------------------------
    set_value(app, "selectbox", f"{C}.day_order", DayOrder.MONTH_FIRST)
    reading = next(t.value for t in app.dataframe if "Read as" in t.value.columns)
    assert dict(zip(reading["Read as"], reading["Values"], strict=True)) == {
        "YYYY-MM-DD": 968,
        "MM/DD/YYYY": 20,
        "Missing (stay missing)": 12,
    }
    click(app, "cleaning.preview")
    apply = next(b for b in app.button if str(b.key).startswith("cleaning.apply."))
    check(apply.click().run())
    cleaned = dataset_manager.get_cleaned(app.session_state)
    assert str(cleaned["order_date"].dtype) == "datetime64[us]"
    assert int(cleaned["order_date"].isna().sum()) == 12  # missing stays missing
    assert cleaned.loc[79, "order_date"] == pd.Timestamp("2025-01-30")  # "01/30/2025"
    assert cleaned.loc[84, "order_date"] == pd.Timestamp("2025-02-01")  # "02/01/2025"
    pd.testing.assert_frame_equal(dataset_manager.get_original(app.session_state), original)

    # --- Analysis: Cleaned → Trend Analysis by month, Sum of order_total -------------
    app.switch_page("views/analysis_page.py")
    check(app.run())
    set_value(app, "selectbox", ".source", SourceRef.cleaned())
    assert widget(app, "selectbox", ".trends.date").value == "order_date"  # the only date
    click(app, ".trends.add")
    prefix = f".trends.m{app.session_state[DRAFT_KEY]['measures'][-1]}"
    set_value(app, "selectbox", f"{prefix}.function", AggFunction.SUM)
    set_value(app, "selectbox", f"{prefix}.column", "order_total")
    click(app, ".trends.run")
    trend = workspace_manager.get_result(app.session_state, WorkArea.TRENDS).data
    expected = independent_monthly_totals(project_root / "sample_data" / "ecommerce_sample.csv")
    computed = {
        str(period): Decimal(str(total)).quantize(Decimal("0.01"))
        for period, total in zip(trend["Period"], trend["Sum of order_total"], strict=True)
    }
    assert computed == {month: total.quantize(Decimal("0.01")) for month, total in expected.items()}
    assert len(computed) == 12 and int(trend["Row count"].sum()) == 988

    # --- Visualizations: the trend drawn as existing values, never re-aggregated -----
    set_value(app, "selectbox", ".charts.w.source", ChartSource(SourceChoice.TRENDS))
    set_value(app, "radio", ".charts.w.type", ChartType.LINE)
    assert widget(app, "radio", ".charts.w.plot").value == PlotMode.VALUES
    set_value(app, "radio", ".charts.w.x_axis", XAxis.DATE)
    set_value(app, "selectbox", ".charts.w.x", "Period start")
    set_value(app, "selectbox", ".charts.w.y", "Sum of order_total")
    click(app, ".charts.run")
    chart = workspace_manager.get_result(app.session_state, WorkArea.VISUALIZATIONS).data
    assert len(chart) == len(trend) == 12  # one point per month
    assert [Decimal(str(v)).quantize(Decimal("0.01")) for v in chart["Sum of order_total"]] == [
        Decimal(str(v)).quantize(Decimal("0.01")) for v in trend["Sum of order_total"]
    ]


def test_the_conversion_is_reversible_by_restore_and_reset(project_root: Path) -> None:
    from core.cleaning.conversion import ConvertType
    from core.cleaning.text import TrimWhitespace
    from state import cleaning_manager as cm

    path = project_root / "sample_data" / "ecommerce_sample.csv"
    store: dict = {}
    session_manager.initialize_session(store)
    dataset_manager.import_dataset(
        store, read_dataset(SourceFile(path.name, path.read_bytes()), ImportOptions())
    )
    text_dates = dataset_manager.get_cleaned(store)["order_date"].copy()
    refused = ConvertType(("order_date",), "datetime")  # the order is not chosen
    with pytest.raises(Exception, match="day/month order must be chosen"):
        cm.create_preview(store, refused)
    assert dataset_manager.get_versions(store).cleaned == 1  # nothing changed
    trim = cm.apply_preview(store, cm.create_preview(store, TrimWhitespace(("city",))))
    convert = ConvertType(("order_date",), "datetime", day_order="month_first")
    cm.apply_preview(store, cm.create_preview(store, convert))
    assert str(dataset_manager.get_cleaned(store)["order_date"].dtype) == "datetime64[us]"
    cm.restore_step(store, trim.step_id)  # Revert the conversion
    pd.testing.assert_series_equal(dataset_manager.get_cleaned(store)["order_date"], text_dates)
    cm.apply_preview(store, cm.create_preview(store, convert))
    cm.reset_to_original(store)
    pd.testing.assert_frame_equal(
        dataset_manager.get_cleaned(store), dataset_manager.get_original(store)
    )
