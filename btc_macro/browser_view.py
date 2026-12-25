"""Keep the last edited chart in this browser across Streamlit sessions."""

import streamlit as st

from btc_macro.share import PARAM_NAMES


_storage = st.components.v2.component(
    "asset_tracker_view",
    js="""
    export default function({data, setTriggerValue}) {
        const key = "asset-tracker.chart.v1";
        try {
            if (data.read) {
                const saved = localStorage.getItem(key);
                setTriggerValue("saved", saved ? JSON.parse(saved) || {} : {});
            } else {
                localStorage.setItem(key, JSON.stringify(data.params));
            }
        } catch {
            if (data.read) setTriggerValue("saved", {});
        }
    }
    """,
)


def read_view() -> dict[str, list[str]]:
    result = _storage(key="read_chart", data={"read": True}, on_saved_change=lambda: None)
    saved = result.saved
    if saved is None:
        st.stop()
    if not isinstance(saved, dict) or not saved.get("asset"):
        return {}
    if not all(
        key in PARAM_NAMES and isinstance(values, list)
        and all(isinstance(value, str) for value in values)
        for key, values in saved.items()
    ):
        return {}
    return saved


def save_view(params: dict[str, list[str]]) -> None:
    _storage(key="save_chart", data={"params": params})
