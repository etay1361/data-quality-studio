"""Import page (PRODUCT_SPEC.md, section 4). Functionality arrives in Phase 2."""

from typing import Final

from ui import components

TITLE: Final = "Import"
ICON: Final = ":material/upload_file:"
# Import is the default page; Streamlit always serves the default page at the root URL.
URL_PATH: Final = ""
DESCRIPTION: Final = "Upload a CSV or XLSX file and confirm how it should be read."

PLANNED_CAPABILITIES: Final = (
    "Upload CSV and XLSX files up to 20 MB.",
    "Select the Excel worksheet and the row that contains column headers.",
    "Preview the first 10 data rows before confirming the import.",
    "Review file and dataset metadata.",
    "Load a synthetic e-commerce sample dataset with realistic quality issues.",
    "Confirm before replacing an existing active dataset.",
)


def render() -> None:
    components.page_header(TITLE, DESCRIPTION)
    components.not_yet_available(
        feature="Dataset import",
        phase=2,
        explanation=(
            "CSV and XLSX import, worksheet and header-row selection, and the sample "
            "dataset are scheduled for Phase 2 of the development plan. No data can be "
            "loaded in this build."
        ),
    )
    components.planned_capabilities(PLANNED_CAPABILITIES)


if __name__ == "__main__":
    render()
