from html import escape

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

from analytics import DIMENSIONS, LEVER_LABELS, MEASURE_LABELS, REQUIRED, Portfolio, load_orders, seek_goal, segment_summary


TEAL = "#09685c"
RED = "#b6493d"
KEY_PREFIX = "analysis_"
SEGMENT_COLUMNS = {
    "Gross sales": st.column_config.NumberColumn(format="₹ %.0f"),
    "Revenue": st.column_config.NumberColumn(format="₹ %.0f"),
    "Contribution": st.column_config.NumberColumn(format="₹ %.0f"),
    "Return rate": st.column_config.NumberColumn(format="percent"),
    "Margin": st.column_config.NumberColumn(format="percent"),
    "Average rating": st.column_config.NumberColumn(format="%.2f"),
}


def money(value):
    sign = "−" if value < 0 else ""
    return f"{sign}₹{abs(value):,.2f}"


def compact_money(value):
    sign = "−" if value < 0 else ""
    for scale, label in ((1e9, "B"), (1e6, "M"), (1e3, "K")):
        if abs(value) >= scale * (10 if label == "K" else 1):
            return f"{sign}₹{abs(value) / scale:,.2f}{label}"
    return money(value)


def percent(value):
    return f"{value:.2%}" if value is not None else "Unavailable"


def clear_analysis():
    for key in list(st.session_state):
        if key.startswith(KEY_PREFIX):
            del st.session_state[key]


def filter_orders(orders):
    st.sidebar.header("Filter orders")
    filtered = orders
    if "Order_Date" in orders and orders["Order_Date"].notna().any():
        first = orders["Order_Date"].min().date()
        last = orders["Order_Date"].max().date()
        use_dates = st.sidebar.checkbox("Filter by order date", key=KEY_PREFIX + "use_dates")
        if use_dates:
            selected = st.sidebar.date_input(
                "Order dates", (first, last), min_value=first, max_value=last, key=KEY_PREFIX + "dates",
            )
            if len(selected) != 2:
                st.info("Select both a start and an end date.")
                st.stop()
            start, end = map(pd.Timestamp, selected)
            filtered = filtered.loc[filtered["Order_Date"].between(start, end)]
    for column, label in DIMENSIONS.items():
        if column in orders:
            choices = st.sidebar.multiselect(
                label, sorted(orders[column].unique()), placeholder="All", key=KEY_PREFIX + column,
            )
            if choices:
                filtered = filtered.loc[filtered[column].isin(choices)]
    status = st.sidebar.selectbox("Order outcome", ("All orders", "Kept", "Returned"), key=KEY_PREFIX + "outcome")
    if status != "All orders":
        filtered = filtered.loc[filtered["Returned"] == (status == "Returned")]
    return filtered


def delivery_metrics(orders):
    if {"Promised_Delivery_Hours", "Actual_Delivery_Hours"} <= set(orders):
        timed = orders.dropna(subset=["Promised_Delivery_Hours", "Actual_Delivery_Hours"]).copy()
        timed["On time"] = timed["Actual_Delivery_Hours"] <= timed["Promised_Delivery_Hours"]
        return timed
    return pd.DataFrame()


def profit_bridge(baseline):
    steps = ("gross", "discount", "refund", "revenue", "product", "delivery", "handling", "profit")
    values = [
        baseline["gross"], -baseline["discount"], -baseline["refund"], 0,
        -baseline["product"], -baseline["delivery"], -baseline["handling"], 0,
    ]
    actual = [baseline[key] for key in steps]
    figure = go.Figure(go.Waterfall(
        measure=["absolute", "relative", "relative", "total", "relative", "relative", "relative", "total"],
        x=[MEASURE_LABELS[key] for key in steps], y=values, customdata=actual,
        hovertemplate="%{x}<br>₹%{customdata:,.2f}<extra></extra>",
        increasing={"marker": {"color": TEAL}}, decreasing={"marker": {"color": RED}},
        totals={"marker": {"color": "#345653"}}, connector={"line": {"color": "#829791"}},
    ))
    figure.update_layout(height=385, margin=dict(t=12, b=18), showlegend=False, yaxis_title="INR")
    st.plotly_chart(figure, config={"displayModeBar": False})


def overview(orders, portfolio, baseline, timed):
    columns = st.columns(4)
    for column, key in zip(columns, ("gross", "revenue", "profit")):
        column.metric(MEASURE_LABELS[key], compact_money(baseline[key]), help=money(baseline[key]))
    columns[3].metric("Contribution margin", percent(baseline["margin"]))
    columns = st.columns(4)
    columns[0].metric("Return rate", percent(baseline["return_rate"]), help=f"{portfolio.returned:,} returned orders.")
    ratings = orders["Customer_Rating"].dropna() if "Customer_Rating" in orders else pd.Series(dtype=float)
    rating = f"{ratings.mean():.2f} / 5" if not ratings.empty else "Unavailable"
    columns[1].metric("Customer rating", rating, help=f"{len(ratings):,} rated orders out of {len(orders):,}.")
    on_time = timed["On time"].mean() if not timed.empty else None
    columns[2].metric("Delivered on time", percent(on_time), help=f"{len(timed):,} orders with both delivery times.")
    actual = orders["Actual_Delivery_Hours"].dropna() if "Actual_Delivery_Hours" in orders else pd.Series(dtype=float)
    columns[3].metric("Median delivery time", f"{actual.median():,.1f} h" if not actual.empty else "Unavailable")

    st.subheader("Sales to contribution")
    profit_bridge(baseline)
    if "Order_Date" in orders and orders["Order_Date"].nunique() > 1:
        trend = orders.groupby("Order_Date")[["revenue", "profit"]].sum().rename(
            columns={"revenue": "Recognized revenue", "profit": "Contribution profit"}
        )
        st.subheader("Daily revenue and contribution")
        chart = px.line(trend, color_discrete_sequence=[TEAL, "#87652c"], labels={"value": "INR", "Order_Date": "Order date"})
        chart.update_layout(legend_title_text="", margin=dict(t=12), height=305)
        st.plotly_chart(chart, config={"displayModeBar": False})


def diagnostics(orders, portfolio, baseline, timed):
    dimensions = [column for column in DIMENSIONS if column in orders]
    st.subheader("Management Insights")
    returned = orders.loc[orders["Returned"]]
    if not returned.empty:
        return_loss = -float(returned["profit"].sum())
        st.write(
            f"**Investigate returns.** {len(returned):,} orders were returned ({baseline['return_rate']:.2%}). "
            f"These orders recorded {money(return_loss)} in product, delivery and handling costs and zero recognized revenue."
        )
        if "Return_Reason" in returned:
            reasons = returned.loc[returned["Return_Reason"] != "(Unspecified)", "Return_Reason"].value_counts()
            if not reasons.empty:
                st.text(f"Most reported reason: {str(reasons.index[0])[:90]} ({reasons.iloc[0]:,} of {reasons.sum():,} reported).")
    else:
        st.write("The selected orders contain no returns.")

    if not timed.empty and timed["On time"].nunique() == 2:
        rates = timed.groupby("On time")["Returned"].agg(["mean", "size"])
        st.write(
            f"**Compare delivery outcomes.** Late orders had a {rates.loc[False, 'mean']:.2%} return rate "
            f"({int(rates.loc[False, 'size']):,} orders), versus {rates.loc[True, 'mean']:.2%} "
            f"for on-time orders ({int(rates.loc[True, 'size']):,}). "
            "This comparison is an association. Use a pilot to assess whether delivery changes affect returns."
        )

    priorities = []
    actions = ("Pilot tighter promotions", "Investigate return reasons and test prevention", "Test lower-cost delivery options")
    for index, (label, action) in enumerate(zip(LEVER_LABELS, actions)):
        changes = tuple(0.1 if index == lever else 0.0 for lever in range(len(LEVER_LABELS)))
        improvement = portfolio.evaluate(changes)["profit"] - baseline["profit"]
        priorities.append({"Pilot to evaluate": action, "10% change": label, "Estimated upside": improvement})
    st.write("**Prioritize pilots.** The table ranks one-at-a-time changes by modeled contribution upside before implementation costs.")
    st.dataframe(
        pd.DataFrame(priorities).sort_values("Estimated upside", ascending=False),
        hide_index=True, column_config={"Estimated upside": st.column_config.NumberColumn(format="₹ %.0f")},
    )

    if dimensions:
        st.subheader("Profitability by segment")
        dimension = st.selectbox("Group by", dimensions, format_func=DIMENSIONS.__getitem__, key=KEY_PREFIX + "group")
        summary = segment_summary(orders, dimension)
        weakest = summary.iloc[0]
        if weakest["Contribution"] < 0:
            st.text(f"Largest contribution loss: {str(weakest.name)[:90]} ({money(weakest['Contribution'])}).")
            st.write("Review this segment’s pricing and cost breakdown before expanding spend.")
        else:
            strongest = summary.iloc[-1]
            st.text(f"Largest contribution: {str(strongest.name)[:90]} ({money(strongest['Contribution'])}).")
        extremes = summary if len(summary) <= 12 else pd.concat((summary.head(6), summary.tail(6)))
        figure = go.Figure(go.Bar(
            x=extremes["Contribution"], y=[escape(str(label)) for label in extremes.index],
            orientation="h", marker_color=[TEAL if value >= 0 else RED for value in extremes["Contribution"]],
            hovertemplate="%{y}<br>Contribution ₹%{x:,.2f}<extra></extra>",
        ))
        figure.update_layout(
            yaxis={"autorange": "reversed", "type": "category"}, xaxis_title="Contribution profit (INR)",
            height=max(250, len(extremes) * 30 + 67), margin=dict(t=8, b=10),
        )
        st.plotly_chart(figure, config={"displayModeBar": False})
        if len(summary) > len(extremes):
            st.caption("Chart shows the six lowest and six highest contributors. The table includes every segment.")
        st.dataframe(summary, column_config=SEGMENT_COLUMNS)
    else:
        st.info("Add segment columns such as Category or Sales_Channel to compare different parts of the business.")


def compare(baseline, scenario):
    rows = []
    for metric, label in MEASURE_LABELS.items():
        first, second = baseline[metric], scenario[metric]
        if metric in ("margin", "return_rate"):
            delta = f"{(second - first) * 100:+.2f} pp" if first is not None and second is not None else "Unavailable"
            rows.append((label, percent(first), percent(second), delta))
        else:
            delta = second - first
            rows.append((label, money(first), money(second), f"+{money(delta)}" if delta > 0 else money(delta)))
    st.dataframe(pd.DataFrame(rows, columns=["Measure", "Historical", "Hypothetical", "Change"]), hide_index=True)


def scenario_lab(portfolio, baseline):
    st.subheader("Compare a scenario")
    st.caption("Estimates use the selected orders. Pilot interventions and validate their costs and demand effects before rollout.")
    descriptions = (
        "Percentage reduction in the observed discount amount on each order.",
        "Fraction of historical returns expected to be kept, at the modeled post-discount price.",
        "Percentage reduction in delivery spending on all selected orders.",
    )
    changes = tuple(
        column.slider(label, min_value=0, max_value=100, value=0, format="%d%%",
                      help=help_text, key=KEY_PREFIX + f"change_{index}") / 100
        for index, (column, label, help_text) in enumerate(zip(st.columns(3), LEVER_LABELS, descriptions))
    )
    scenario = portfolio.evaluate(changes)
    st.metric(
        "Hypothetical contribution", compact_money(scenario["profit"]),
        delta=compact_money(scenario["profit"] - baseline["profit"]), help=money(scenario["profit"]),
    )
    compare(baseline, scenario)

    st.subheader("Find a plan that reaches a target")
    st.caption("Set the largest change you would consider for each lever. Goal-seeking uses the historical baseline and these limits.")
    with st.form(KEY_PREFIX + "goal"):
        left, right = st.columns(2)
        metric_label = left.selectbox("Goal measure", ("Contribution profit", "Contribution margin"), key=KEY_PREFIX + "goal_metric")
        target = right.number_input("Target (INR for profit, % for margin)", value=None, key=KEY_PREFIX + "target")
        limits = tuple(
            column.number_input(f"{label} limit (%)", min_value=0, max_value=100, value=default,
                                key=KEY_PREFIX + f"cap_{index}") / 100
            for index, (column, label, default) in enumerate(zip(st.columns(3), LEVER_LABELS, (15, 30, 15)))
        )
        submitted = st.form_submit_button("Find a feasible plan", type="primary")
    if submitted:
        if target is None:
            st.error("Enter a target to search for a feasible plan.")
        else:
            metric = "profit" if metric_label == "Contribution profit" else "margin"
            format_target = money if metric == "profit" else percent
            try:
                solution, ceiling = seek_goal(portfolio, metric, target if metric == "profit" else target / 100, limits)
            except ValueError as exc:
                st.error(str(exc))
            else:
                if solution is None:
                    if ceiling is None:
                        st.warning("The target is unattainable in this model. Every allowed plan has zero recognized revenue, so the margin is undefined.")
                    else:
                        st.warning(f"Target is unattainable in this model within the stated limits. The highest achievable value is {format_target(ceiling)}.")
                else:
                    estimate = portfolio.evaluate(solution)
                    if any(solution):
                        st.success(f"Feasible plan in the model. Estimated {metric_label.lower()} is {format_target(estimate[metric])}.")
                        st.dataframe(pd.DataFrame({
                            "Intervention": LEVER_LABELS,
                            "Change": [f"{value:.6%}" for value in solution],
                        }), hide_index=True)
                        compare(baseline, estimate)
                    else:
                        st.success(f"The historical baseline already meets this target ({format_target(estimate[metric])}).")

    with st.expander("Scenario and goal-seeking assumptions"):
        st.markdown(
            "- Order volumes, unit costs and product mix stay fixed. A smaller discount has no modeled demand effect.\n"
            "- The same fraction of observed returns is prevented across the selection. Kept orders recover post-discount sales and avoid return handling. "
            "Product and original delivery costs remain. The delivery lever reduces those delivery costs independently.\n"
            "- With both discount and return changes, recovered sales use the adjusted post-discount amount. Remaining returns still receive full refunds.\n"
            "- Profit is affine in each lever when the others are fixed. For a margin target, the same property holds for profit minus target margin times revenue. "
            "Evaluating the limit combinations establishes whether the goal is attainable within the model. Margin requires a positive denominator. "
            "For a feasible goal, bisection finds a plan near the smallest common fraction of the chosen limits.\n"
            "- Implementation costs, demand responses and causal effects are outside the model. Scenario benefits are estimates."
        )


def methodology(orders, notes):
    with st.expander("Financial definitions and data quality"):
        st.markdown(
            "- **Gross sales** are pre-discount order sales. Discounts are gross sales less recorded post-discount net sales.\n"
            "- **Recognized revenue** is post-discount net sales less full refunds on returned orders.\n"
            "- **Contribution profit** is recognized revenue less units × unit cost, delivery and return handling. Product and original delivery costs remain on returned orders. "
            "Overhead, taxes, fees and other expenses are outside the calculation unless already included in the supplied costs.\n"
            "- **Contribution margin** divides contribution profit by recognized revenue and is undefined when revenue is zero. "
            "**Return rate** divides returned orders by all selected orders.\n"
            "- **Customer rating** averages available ratings on the 1–5 scale. **On-time delivery** uses orders with both delivery times and checks actual hours against promised hours.\n"
            "- Currency is INR. Recorded gross and post-discount sales drive the calculation. Optional list price and discount percentages are reconciliation checks."
        )
        for note in notes:
            st.write(note)
        if "Contribution_Profit_INR" in orders:
            reported = orders.dropna(subset=["Contribution_Profit_INR"])
            if not reported.empty:
                difference = (reported["Contribution_Profit_INR"] - reported["profit"]).abs()
                mismatches = int((difference > 0.010001).sum())
                st.write(f"Reported contribution reconciles within ₹0.01 on {len(reported) - mismatches:,} of {len(reported):,} comparable orders.")
                if mismatches:
                    st.warning("Some reported contribution values disagree with the stated accounting model. The dashboard uses the reconciled formula above.")
        if "List_Price_INR" in orders:
            comparable = orders.dropna(subset=["List_Price_INR"])
            if not comparable.empty:
                delta = (comparable["Gross_Sales_INR"] - comparable["Units"] * comparable["List_Price_INR"]).abs()
                st.write(f"Gross sales agrees with list price × units within ₹0.01 on {int((delta <= 0.010001).sum()):,} of {len(comparable):,} comparable orders.")
        if "Discount_Pct" in orders:
            comparable = orders.dropna(subset=["Discount_Pct"])
            if not comparable.empty:
                implied = comparable["Gross_Sales_INR"] * (1 - comparable["Discount_Pct"] / 100)
                largest = float((comparable["Net_Sales_INR"] - implied).abs().max())
                st.write(f"The largest difference between recorded post-discount sales and the listed percentage calculation is {money(largest)}.")


def main():
    st.set_page_config(page_title="Commerce Profitability", layout="wide")
    st.title("Commerce Profitability")
    st.caption("Review historical performance, diagnose contribution losses, and evaluate improvement targets.")
    st.sidebar.header("Order data")
    st.sidebar.caption("Public classroom app. Do not upload confidential information or personal data.")
    uploaded = st.sidebar.file_uploader("Order CSV", type=["csv"], on_change=clear_analysis)
    if uploaded is None:
        st.info("Upload a compatible order CSV in the sidebar to start.")
        st.subheader("Required columns")
        st.code(", ".join(REQUIRED), language=None, wrap_lines=True)
        st.stop()
    try:
        orders, notes = load_orders(uploaded.getvalue())
    except ValueError as exc:
        st.error(str(exc))
        st.stop()
    filtered = filter_orders(orders)
    st.caption(f"{len(filtered):,} of {len(orders):,} orders selected")
    if filtered.empty:
        st.warning("No orders match these filters. Clear a filter or choose a wider range.")
        st.stop()
    portfolio = Portfolio.from_orders(filtered)
    baseline = portfolio.evaluate()
    timed = delivery_metrics(filtered)
    dashboard, drivers, lab = st.tabs(("Performance", "Drivers and priorities", "Scenario lab"))
    with dashboard:
        overview(filtered, portfolio, baseline, timed)
    with drivers:
        diagnostics(filtered, portfolio, baseline, timed)
    with lab:
        scenario_lab(portfolio, baseline)
    methodology(filtered, notes)


if __name__ == "__main__":
    main()
