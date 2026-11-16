"""Custom Rules section of the Quality page (a page helper, not a page).

A separate workflow below the Issue Explorer: rules never change the Quality Score,
findings, or review statuses. Rules run only on request: one rule from its panel (also
when disabled, as an explicit one-off run) or all enabled rules. Creating, editing, or
enabling a rule never runs it. Results belong to the source selected at the top of the
page; deleting a rule needs confirmation.
"""

from typing import Final

import streamlit as st

from core.common.data_types import DatasetSource
from core.common.exceptions import NoActiveDatasetError, RuleNotFoundError
from core.common.quality_types import Freshness
from core.common.rule_types import QualityRule
from state import dataset_manager, quality_manager, session_manager
from ui import components
from ui import quality_rules as rules_ui
from views import quality_rule_builder

BUILDER_KEY: Final = session_manager.dataset_scoped_key("quality.rules.builder")
DELETE_KEY: Final = session_manager.dataset_scoped_key("quality.rules.pending_delete")
FLASH_KEY: Final = "quality.rules.flash"
SELECTED_KEY: Final = "quality.rules.selected"


def render(source: DatasetSource) -> None:
    store = st.session_state
    st.subheader("Custom Rules")
    st.caption(
        "Your own expectations for single columns. Rules run only when you ask, on the "
        "dataset selected above. They do not change the Quality Score, findings, or "
        "review statuses."
    )
    _render_flash()
    selected = dataset_manager.get_source(store, source)
    rules = quality_manager.list_rules(store)
    enabled = [rule for rule in rules if rule.enabled]

    toolbar = st.container(horizontal=True, gap="small")
    if toolbar.button("Add rule", icon=":material/add:", key="quality.rules.add"):
        store[BUILDER_KEY] = {"rule_id": None}
    if toolbar.button(
        f"Run enabled rules ({len(enabled):,})",
        icon=":material/play_arrow:",
        key="quality.rules.run_enabled",
        disabled=not enabled,
        help="Runs every enabled rule on the selected dataset. Disabled rules are skipped.",
    ):
        runs = quality_manager.run_enabled_rules(store, source)
        _flash(
            f"Ran {len(runs):,} enabled rule{'s' if len(runs) != 1 else ''} on {selected.label}."
        )
        st.rerun()

    _render_builder(source)

    if not rules:
        st.info(
            "No custom rules yet. Click **Add rule** to define one, for example that "
            "`order_id` is unique or that `quantity` is between 1 and 100.",
            icon=":material/rule:",
        )
        return

    validities = {
        rule.rule_id: quality_manager.rule_validity(store, rule, source) for rule in rules
    }
    results = {}
    for rule in rules:
        run = quality_manager.get_rule_run(store, rule.rule_id, source)
        if run is not None:
            freshness = quality_manager.rule_freshness(store, run)
            results[rule.rule_id] = (run.result, run.run_at, freshness.freshness)
    rules_ui.rules_table(rules_ui.rules_frame(rules, validities, results))
    st.caption(
        f"Validity and results refer to {selected.label}. Switch the dataset at the top of "
        "the page to see the other source."
    )
    _render_rule_panel(source, rules, validities, selected.label)


# --- Builder -------------------------------------------------------------------------


def _render_builder(source: DatasetSource) -> None:
    store = st.session_state
    request = store.get(BUILDER_KEY)
    if request is None:
        return
    rule = None
    if request["rule_id"] is not None:
        try:
            rule = quality_manager.get_rule(store, request["rule_id"])
        except RuleNotFoundError:
            store.pop(BUILDER_KEY, None)
            return

    def saved(rule: QualityRule, created: bool) -> None:
        store.pop(BUILDER_KEY, None)
        store[SELECTED_KEY] = rule.rule_id
        _flash(f"Rule {'saved' if created else 'updated'}: {rule.label}. It has not been run.")
        st.rerun()

    def cancelled() -> None:
        store.pop(BUILDER_KEY, None)
        st.rerun()

    quality_rule_builder.render(source, rule, on_saved=saved, on_cancel=cancelled)


# --- Selected rule -------------------------------------------------------------------


def _render_rule_panel(source, rules, validities, source_label: str) -> None:
    store = st.session_state
    ids = [rule.rule_id for rule in rules]
    if store.get(SELECTED_KEY) not in ids:
        store.pop(SELECTED_KEY, None)
    labels = {rule.rule_id: rule.label for rule in rules}
    rule_id = st.selectbox(
        "Rule",
        ids,
        index=None,
        format_func=lambda item: labels[item],
        placeholder="Choose a rule to inspect, run, edit, or delete",
        key=SELECTED_KEY,
    )
    if store.get(DELETE_KEY) not in (None, rule_id):
        # A delete confirmation belongs to the rule it was opened for; choosing another
        # rule (or none) cancels it, so it never reappears later unexpectedly.
        store.pop(DELETE_KEY, None)
    if rule_id is None:
        return
    rule = next(rule for rule in rules if rule.rule_id == rule_id)
    with st.container(border=True):
        st.markdown(f"**{components.literal(rule.label)}**")
        st.caption(
            f"{rule.rule_type.label} · column {components.inline_code(rule.column)} · "
            f"{components.literal(rules_ui.rule_summary(rule))} · revision {rule.revision}"
        )
        st.toggle(
            "Enabled",
            value=rule.enabled,
            key=f"quality.rules.enabled.{rule.rule_id}.{rule.enabled}",
            on_change=_toggle,
            args=(rule.rule_id, not rule.enabled),
            help="Disabled rules are skipped by Run enabled rules. Enabling a rule does "
            "not run it.",
        )
        rules_ui.validity_callout(rule, validities[rule.rule_id], source_label)
        _render_actions(source, rule, source_label)
        st.divider()
        _render_result(source, rule, source_label)


def _render_actions(source: DatasetSource, rule: QualityRule, source_label: str) -> None:
    store = st.session_state
    actions = st.container(horizontal=True, gap="small")
    run_label = "Run this rule" if rule.enabled else "Run once (rule is disabled)"
    if actions.button(
        run_label, icon=":material/play_arrow:", key=f"quality.rules.run.{rule.rule_id}"
    ):
        quality_manager.run_rule(store, rule.rule_id, source)
        note = "" if rule.enabled else " This was a manual run; the rule stays disabled."
        _flash(f"Ran {rule.label} on {source_label}.{note}")
        st.rerun()
    if actions.button("Edit", icon=":material/edit:", key=f"quality.rules.edit.{rule.rule_id}"):
        store[BUILDER_KEY] = {"rule_id": rule.rule_id}
        st.rerun()
    if actions.button(
        "Delete", icon=":material/delete:", key=f"quality.rules.delete.{rule.rule_id}"
    ):
        store[DELETE_KEY] = rule.rule_id
    if not rule.enabled:
        st.caption(
            "This rule is disabled, so **Run enabled rules** skips it. **Run once** runs it "
            "manually this one time; it stays disabled."
        )
    if store.get(DELETE_KEY) == rule.rule_id:
        st.warning(
            f"**Delete {components.literal(rule.label)}?** The rule and its results on both "
            "Original and Cleaned are removed. This cannot be undone.",
            icon=":material/delete:",
        )
        confirm, cancel = st.columns(2)
        if confirm.button("Delete rule", type="primary", key="quality.rules.delete.confirm"):
            quality_manager.delete_rule(store, rule.rule_id)
            store.pop(DELETE_KEY, None)
            store.pop(SELECTED_KEY, None)
            if (store.get(BUILDER_KEY) or {}).get("rule_id") == rule.rule_id:
                store.pop(BUILDER_KEY, None)
            _flash(f"Deleted {rule.label}.")
            st.rerun()
        if cancel.button("Cancel", key="quality.rules.delete.cancel"):
            store.pop(DELETE_KEY, None)
            st.rerun()


def _render_result(source: DatasetSource, rule: QualityRule, source_label: str) -> None:
    store = st.session_state
    run = quality_manager.get_rule_run(store, rule.rule_id, source)
    if run is None:
        rules_ui.rule_result(None, None, None, None, None, source_label=source_label, page_key="")
        return
    freshness = quality_manager.rule_freshness(store, run)
    data = None
    if freshness.freshness is Freshness.CURRENT:
        try:
            data = dataset_manager.get_source(store, source).data
        except NoActiveDatasetError:
            data = None
    rules_ui.rule_result(
        run.result,
        run.run_at,
        freshness.freshness,
        freshness.reason.value if freshness.reason else None,
        data,
        source_label=source_label,
        page_key=f"quality.rules.rows.{rule.rule_id}.{rule.revision}.{source.value}",
    )


# --- Helpers -------------------------------------------------------------------------


def _toggle(rule_id: str, enabled: bool) -> None:
    try:
        rule = quality_manager.set_rule_enabled(st.session_state, rule_id, enabled)
    except RuleNotFoundError:
        return
    state = "enabled" if rule.enabled else "disabled"
    _flash(f"{rule.label} {state}. It was not run.")


def _flash(message: str) -> None:
    st.session_state[FLASH_KEY] = message


def _render_flash() -> None:
    message = st.session_state.pop(FLASH_KEY, None)
    if message:
        st.success(components.literal(message), icon=":material/check_circle:")
