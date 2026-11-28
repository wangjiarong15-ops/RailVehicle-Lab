from io import BytesIO
import json

import pandas as pd
import plotly.graph_objects as go
import pyarrow.ipc
import pytest
from pypdf import PdfReader
from streamlit.testing.v1 import AppTest

from rail_vehicle.pages.workbench_research import _pdf
from rail_vehicle.presentation import SYNTHETIC_BADGE, format_number, is_synthetic_batch


@pytest.mark.parametrize(("value", "expected"), [
    (0, "0"), (-0.0, "0"), (1e-14, "0"), (-9e-10, "0"),
    (1e-9, "1.000e-09"), (-0.000123456, "-1.235e-04"),
    (0.001, "0.001"), (-123.456, "-123.5"), (32123, "32120"),
    (1e6, "1000000"), (1_000_001, "1.000e+06"), (1e18, "1.000e+18"),
    (None, "—"), (pd.NA, "—"), (float("nan"), "—"), (float("inf"), "—"),
])
def test_number_display(value, expected):
    assert format_number(value) == expected


def test_table_uses_formatted_display_alongside_original_numeric_arrow_data():
    app = AppTest.from_string("""
import pandas as pd
from rail_vehicle.ui import data_table
frame = pd.DataFrame({"samples": [1, 25], "rmse": [1e-14, 0.123456789], "correlation": [None, .75]})
data_table(frame)
st_value = frame.iloc[0]["rmse"]
assert st_value == 1e-14
""").run()
    assert not app.exception
    table = app.dataframe[0]
    assert table.value["rmse"].tolist() == [1e-14, 0.123456789]
    columns = json.loads(table.proto.columns)
    assert columns["rmse"]["label"] == "均方根误差(RMSE)"
    assert columns["correlation"]["help"]
    display = pyarrow.ipc.open_stream(table.proto.arrow_data.styler.display_values).read_pandas()
    assert display["rmse"].tolist() == ["0", "0.1235"]
    assert display["correlation"].tolist() == ["—", "0.75"]


def test_synthetic_annotation_is_in_exportable_figure_only(monkeypatch):
    from rail_vehicle import ui

    figure = go.Figure(go.Scatter(y=[0.00000000000001, 2]))
    monkeypatch.setattr(ui.st, "plotly_chart", lambda figure, **kwargs: figure)
    exported = ui.plot_chart(figure, synthetic=True)
    assert exported.layout.annotations[0].text == SYNTHETIC_BADGE
    assert list(exported.data[0].y) == [1e-14, 2]
    assert not figure.layout.annotations


def test_declared_sources_and_archived_pdf_label():
    assert is_synthetic_batch({"source_kind": "synthetic"})
    assert is_synthetic_batch({"engineering_json": '{"manifest":{"source_kind":"synthetic"}}'})
    assert not is_synthetic_batch({"source_kind": "measurement", "file_name": "synthetic.csv"})
    record = {"title": "测试", "id": "fixture", "status": "complete", "steps": []}
    for source, wanted in (("synthetic", True), ("measurement", False), ("unknown", False)):
        record["context"] = {"data": {"source": "history", "batch": {"source_kind": source}}}
        pdf = PdfReader(BytesIO(_pdf(record, {})))
        assert (SYNTHETIC_BADGE in pdf.pages[0].extract_text()) is wanted
