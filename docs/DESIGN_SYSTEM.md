# Data Quality & Analysis Studio
## Design System — v1.1

- **Status:** Approved — v1.1
- **Product Specification:** PRODUCT_SPEC.md v1.1 — Approved
- **Technical Architecture:** ARCHITECTURE.md v1.2 — Approved
- **Development Plan:** DEVELOPMENT_PLAN.md v1.1 — Approved
- **Visual direction:** Dark Analytics + Professional Minimal

---

## 1. Design Philosophy

Data Quality & Analysis Studio should feel like a professional analytics workspace.

The interface must prioritize clarity, data readability, consistent interaction patterns, and user confidence.

Design principles:

1. Data first: tables, metrics, and charts take priority over decoration.
2. Professional minimalism: avoid unnecessary visual effects and excessive styling.
3. Consistency: shared components should behave and look alike across pages.
4. Transparency: make data states, validation results, and changes understandable.
5. Accessibility: use readable typography, sufficient contrast, and clear control labels.
6. Scalability: establish semantic design tokens that can support future themes.

The MVP uses Dark Mode only. Light Mode is not an MVP feature.

## 2. Color System

### 2.1 Core Palette

| Token | Hex | Purpose |
|---|---|---|
| `background` | `#0B1220` | Main application background |
| `sidebar` | `#101B2D` | Left navigation sidebar |
| `surface` | `#172438` | Cards and primary content surfaces |
| `surface_elevated` | `#203149` | Active states and elevated surfaces |
| `border` | `#29394D` | Subtle separators and borders |
| `primary` | `#38BDF8` | Primary accent and interactive emphasis |
| `secondary` | `#2DD4BF` | Secondary accent |
| `text_primary` | `#F1F5F9` | Main text |
| `text_muted` | `#9BAEC4` | Secondary text |

### 2.2 Semantic Colors

Use distinct semantic colors for success, warning, error, and informational states.

| Token | Hex | Purpose | Contrast on `surface` |
|---|---|---|---|
| `success` | `#0CA30C` | Successful operations and passed checks | 4.65:1 |
| `warning` | `#FAB219` | Warnings and Outdated states | 8.51:1 |
| `error` | `#D03B3B` | Errors and failed checks | 3.25:1 |
| `info` | `#38BDF8` | Informational messages (same value as `primary`) | 7.28:1 |

Semantic colors are intended for icons, borders, and indicators. Message text uses `text_primary` or `text_muted`, not the semantic color.

Semantic colors must not be the only indicator of meaning. Pair them with labels or icons.

Do not use bright accent colors for large background areas.

### 2.3 Theme Tokens

Define colors through reusable semantic tokens rather than scattering hexadecimal values throughout the application.

Prefer native Streamlit theme configuration for supported settings.

Use custom CSS only where necessary and avoid fragile internal DOM selectors.

## 3. Typography

Use Inter where available, with system sans-serif fallbacks.

Recommended scale:

| Element | Size |
|---|---|
| Page title | 28–32 px |
| Section heading | 18–22 px |
| Body text | 14–16 px |
| Labels and metadata | 12–13 px |
| KPI values | 24–32 px |

Use font weight, spacing, and contrast to establish hierarchy.

Avoid decorative typefaces and excessive use of uppercase text.

Numbers in KPI cards and statistical summaries should be easy to scan and compare.

## 4. Spacing and Layout

Use a consistent spacing scale:

`4 / 8 / 12 / 16 / 24 / 32 px`

Recommended corner radius:

`8–12 px`

Guidelines:

- Prefer generous spacing between major sections.
- Use tighter spacing inside related controls.
- Keep cards flat with subtle borders.
- Avoid heavy shadows.
- Align labels, inputs, and results consistently.
- Do not crowd wide tables or analytical controls into narrow cards.

## 5. Application Shell

The application uses a desktop-first layout.

### Sidebar

- Located on the left.
- Narrow and visually distinct from the main content.
- Contains the application identity and seven navigation items: Home (Version 1.1.0), then the six workflow pages.
- Uses consistent icons and labels.
- Clearly highlights the active page.
- Avoids unnecessary nested navigation.

### Main Content

- Provides a clear page title and short supporting description.
- Uses consistent horizontal margins.
- Allows sufficient width for analytical tables and charts.
- Organizes content into understandable sections.
- Uses progressive disclosure for complex controls.

Use native Streamlit navigation through `st.navigation` and `st.Page`.

## 6. Reusable UI Components

Create reusable components when they provide meaningful consistency.

Recommended components:

- Page headers.
- KPI cards.
- Section headers.
- Dataset status indicators.
- Validation messages.
- Empty states.
- Confirmation patterns.
- Loading and progress indicators.
- Outdated artifact warnings.
- Consistent chart containers.

Do not build a custom component framework unnecessarily.

## 7. KPI Cards

KPI cards should:

- Display one primary metric.
- Include a short descriptive label.
- Use readable, prominent values.
- Apply consistent padding and alignment.
- Use semantic indicators only when useful.
- Avoid decorative charts that do not add information.

Metrics must clearly identify their units and denominators where relevant.

## 8. Tables and Data Previews

Tables are central to the product.

Requirements:

- Prioritize readability and usable column widths.
- Support scrolling for wide datasets.
- Clearly distinguish column names from values.
- Display missing values consistently.
- Use appropriate numeric formatting.
- Show row counts and preview limitations.
- Make filtering, sorting, and selection controls understandable.
- Preserve access to full data through supported operations and exports.

Do not truncate underlying results merely because the UI displays a limited preview.

Prefer native Streamlit dataframe and table components where suitable.

## 9. Charts and Visualizations

Use Plotly with a consistent dark theme.

Guidelines:

- Use the approved color palette.
- Maintain readable axis labels and legends.
- Provide descriptive chart titles.
- Avoid unnecessary 3D effects and animation.
- Use tooltips where they improve interpretation.
- Make missing values and aggregation choices transparent.
- Handle high-cardinality categories explicitly.
- Ensure chart colors are distinguishable.

### Chart Palette

Assign categorical series colors in this fixed order. Do not cycle the palette or generate additional colors.

| Slot | Hue | Hex |
|---|---|---|
| 1 | Blue | `#3987E5` |
| 2 | Orange | `#D95926` |
| 3 | Aqua | `#199E70` |
| 4 | Yellow | `#C98500` |
| 5 | Magenta | `#D55181` |
| 6 | Green | `#008300` |
| 7 | Violet | `#9085E9` |
| 8 | Red | `#E66767` |

Rules:

- Render chart plot areas on `surface` or `background`. All eight slots meet at least 3:1 contrast on both; slot 6 falls below 3:1 on `surface_elevated`.
- A single-series chart uses slot 1.
- Charts with more than eight series fold the remainder into a visible Other category, consistent with high-cardinality handling.
- Scatter charts distinguish at most three series by color; beyond that, use Other or separate charts.
- Charts with two or more series show a legend, so identity never depends on color alone.
- Semantic colors are reserved for status and are not used as series colors.
- Axis labels, legends, and values use text tokens, not series colors.

The six supported chart types are Bar, Line, Scatter, Histogram, Box, and Donut.

Chart configuration must be based on user-selected compatible columns and data sources.

## 10. Forms and Controls

Prefer native Streamlit controls.

Guidelines:

- Group related inputs logically.
- Use descriptive labels.
- Provide helpful defaults without hiding important decisions.
- Disable invalid actions when appropriate.
- Explain why an action is unavailable.
- Validate inputs before executing operations.
- Require explicit action for expensive processing.
- Use confirmation before destructive changes.

Complex forms may use collapsible sections, tabs, or clearly separated steps.

## 11. Feedback and Status States

The interface must consistently communicate:

- Success.
- Warning.
- Error.
- Information.
- Loading.
- Empty results.
- Outdated saved artifacts.

Feedback should be concise and actionable.

### Outdated State

An outdated saved artifact must have:

- A visible Outdated label.
- A short explanation of why it is outdated.
- A clear indication that it remains a historical snapshot.
- A warning when the artifact is viewed or exported.

The same Outdated treatment applies to quality evaluation results and enriched workspace results produced from an older dataset version.

Results on the Profiling and Quality pages identify the selected dataset (Original or Cleaned) and its version.

### Empty States

Empty states should explain:

1. What is missing.
2. Why the current page or section cannot proceed.
3. What the user should do next.

## 12. Page-Specific Design Patterns

### Home (Version 1.1.0)

- Top to bottom, in the page's main column: the product identity in small capitals in the primary color, the headline as the page title, a one-line summary, then the two starting actions side by side (Get Started as the primary button, Try Sample Dataset as a secondary one), wrapping on narrow screens.
- The walkthrough section has a heading, a sentence, a caption with the duration, the video at 16:9 (up to 880 px wide, the page width on smaller screens), a "Watch on YouTube" link, and a caption saying which version the video shows.
- The workflow overview is a grid of bordered cards, three per row (one per row on narrow screens), each with the stage's own sidebar icon, its name, and one sentence. The cards are not links: navigation stays in the sidebar.
- The figures are bordered metric cards in one row that wraps. The footer is a divider, a caption, and links with icons.
- Home uses only native Streamlit elements and the theme's colors; it adds no CSS.

### Import

Use a clear upload area, file configuration controls, and a preview section.

- CSV column types are reviewed in a compact editable table (Column, Read as, Import as) inside an expander, opened automatically when a column was kept as text to protect its values. Full explanations of why columns stay text are available from a "Why these columns stay Text" popover above the table, closed by default (a popover rather than a nested expander, which Streamlit does not support).
- A type choice that changes values is shown as a warning callout directly below the type table, naming the column and giving before → after examples. The acceptance checkbox sits in the confirmation step, and the import button stays disabled until the user accepts the change.

### Profiling

Use a KPI summary followed by searchable column details and visual summaries.

- Show the stored type and the likely type as separate badges; the likely type uses the info color only when it was inferred from the values.
- State the recognition percentage and explain mismatching values with reasons and examples.
- Label statistics computed from recognized values with the number of values included and excluded.
- Present conversion recommendations as informational callouts, never as buttons, until Cleaning implements the conversion.
- Profiling charts show one series in palette slot 1 and are accompanied by a table with the same data.
- Axis titles are specific, and charts, hover text, and tables use the same terms. Numeric distributions plot the column name against Frequency. Category charts plot Count against the column name. Date distributions plot the time unit (Date, Month, or Year) against Record Count. "Rows" is not used as a generic axis title.
- The histogram range control (Full Range / Focused Range) is a horizontal radio next to the chart. When the focused view is unavailable, the control is disabled and the reason is shown. A caption always states the range shown and how many values fall outside it.
- Identifier columns use KPI cards and a small table of the most repeated identifiers, not a frequency chart.
- Long lists, such as all values that do not match a likely type, show a five-row preview with the full list paginated in an expander.

### Quality

Organize automatic findings and custom rules into clearly differentiated sections.

- Checks run only from an explicit primary button; the check selection sits in an expander above it, open until the first run.
- Three levels in order: Quality Overview (four KPI cards with a coverage caption and a "How the score is calculated" expander), Check Results (one table row per check), and the Issue Explorer.
- Severity uses a text label with an icon, never colour alone: Issue in the warning colour, Review in the info colour. Failed checks use an error callout; partial coverage and Outdated results use warning callouts.
- The Issue Explorer places search and filters above a 25-row table with a pinned Select column, tall enough to show the whole page without inner scrolling. Text columns are sized to their content within caps, so column names are shown whole and a page fits a desktop window; narrow screens scroll the table sideways inside its frame, never the page. A caption below states how many findings are selected (and how many on other pages), next to "Select all on this page" and "Clear selection". Review actions apply to the selection or to all filtered findings and are confirmed in an inline callout that states exactly how many findings change.
- Finding details show title, explanation, an **Evidence** table (Affected Rows, Affected Cells, Total Dataset Rows: never two values with the same label), **Suggested handling** under its own heading as an informational callout (never a button), single review buttons, a divider, and **Affected rows** with every column.
- Finding titles, explanations, and values come from user data and are rendered literally.
- Custom Rules form their own section below the Issue Explorer, after a divider, and are available before any automatic run. Its toolbar has "Add rule" and "Run enabled rules (N)" (secondary buttons; the page's only primary button stays Run Quality Checks).
- The rules table has seven columns that fit a desktop window: Rule (pinned), Type, Column, Enabled, Validity, Result, and Failed. Result includes freshness ("Failed · Outdated"). Settings, revision, run time, and all counts are in the selected rule's panel.
- The rule panel shows the rule's settings, an Enabled toggle, Run, Edit, and Delete (with an inline confirmation), an Invalid warning callout with the reason, outcome and Current/Outdated badges, four KPI cards (Checked, Passed, Failed, Not Evaluated), failure counts by reason, and failing rows, 25 per page. In the failing rows, the rule's column keeps its place and name but its header is prefixed with ⚠ (with a tooltip) and its cells carry a subtle warning tint (the warning colour at 16% opacity); the caption above the table names the column, so the highlight never relies on colour alone. A disabled rule's run button reads "Run once (rule is disabled)" with a caption that it stays disabled. Outdated results keep their counts in a warning callout and show no rows.
- The rule builder sits in a bordered container and shows only the settings of the selected rule type, compatible columns, how typed values are read, and a warning before saving when the rule would be Invalid. Validation errors are listed in an error callout and the builder stays open.

### Cleaning

Use a guided Configure → Validate → Preview → Confirm & Apply workflow, with visible applied-step history.

### Analysis

Organize the five work areas into collapsible sections. Keep configuration controls separate from generated results. Place quick CSV/XLSX export controls with the current table result.

### Export

Show available artifacts and relevant export formats. Clearly identify outdated artifacts and report-section selections.

- Four sections with subheaders, in a fixed order: Datasets, Saved analysis tables, Saved charts, Data quality report. Each starts with a one-line caption.
- A section with items shows an overview table (Name, Source, Rows × columns, Freshness, Saved or Built in UTC), then the choice of one item (a horizontal radio for the few datasets, a selectbox for saved artifacts), then a bordered card: bold name and type, a caption with provenance, size, and saved time, the freshness badge, and for Outdated items the warning callout with every reason.
- Download buttons sit in the card, one per format, with the format's notes or the reason it is unavailable as captions below; a disabled button is never shown without its reason. Saved charts show **Chart data** and **Chart image** groups.
- An empty section is a bordered container with a neutral badge ("No saved tables") and what to do next.
- Search and the freshness filter appear only when a section holds six or more items.
- The report section shows the section multiselect, a table of the seven sections with Included (Yes/No) and what each will contain, the PDF button, and its notes.

## 13. Responsive Behavior

Desktop is the primary target.

On smaller screens:

- Allow content sections to stack.
- Avoid horizontal overflow in general layout.
- Permit internal scrolling for wide data tables.
- Keep primary navigation accessible.
- Preserve clear labels and controls.

The MVP does not require a separately designed mobile application.

## 14. Accessibility

Accessibility guidelines:

- Maintain readable contrast.
- Do not communicate status through color alone.
- Use clear text labels.
- Preserve visible focus indicators where supported.
- Use sensible heading hierarchy.
- Avoid excessive motion.
- Prefer native controls with built-in keyboard behavior.
- Ensure errors identify the affected field or action.

Accessibility must be considered during implementation rather than added only at the end.

## 15. Implementation Constraints

- UI language is English only.
- Interface direction is left-to-right.
- Dark Mode is the only supported MVP theme.
- Design tokens should support a future Light Mode.
- Prefer Streamlit-native components and theme settings.
- Custom CSS must remain minimal and maintainable.
- Do not rely on undocumented Streamlit DOM structure.
- Keep styling logic within `ui/` and approved configuration files.
- Do not place presentation-specific styling inside `core/`.

## 16. Design Acceptance Criteria

The design implementation is acceptable when:

1. All six pages use a consistent visual language.
2. The sidebar is clear, narrow, and easy to navigate.
3. Text, tables, and charts are readable.
4. KPI cards and status indicators are consistent.
5. Cleaning and analysis workflows are understandable.
6. Outdated results and destructive actions are clearly communicated.
7. The interface remains usable with wider datasets.
8. Styling is maintainable and does not depend on fragile CSS hacks.
9. The application uses the approved palette and typography.
10. The UI remains entirely in English and left-to-right.

**Final principle:** The interface should look professional because it is clear, consistent, and useful—not because it contains unnecessary visual effects.
