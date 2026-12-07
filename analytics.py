import csv
from dataclasses import dataclass
from io import BytesIO, TextIOWrapper
from itertools import product

import numpy as np
import pandas as pd


DIMENSIONS = {
    "Category": "Category", "Campaign": "Campaign", "City": "City",
    "Product": "Product", "Sales_Channel": "Sales channel",
}
REQUIRED = (
    "Units", "Gross_Sales_INR", "Net_Sales_INR", "Unit_Cost_INR",
    "Delivery_Cost_INR", "Return_Handling_Cost_INR", "Returned",
)
OPTIONAL_NUMERIC = {
    "Customer_Rating": (1, 5),
    "Promised_Delivery_Hours": (0, np.inf),
    "Actual_Delivery_Hours": (0, np.inf),
    "List_Price_INR": (0, np.inf),
    "Discount_Pct": (0, 100),
    "Contribution_Profit_INR": (-np.inf, np.inf),
}
LEVER_LABELS = ("Discount spend reduction", "Returns prevented", "Delivery cost reduction")
MEASURE_LABELS = {
    "gross": "Gross sales",
    "discount": "Discounts",
    "refund": "Refunds",
    "revenue": "Recognized revenue",
    "product": "Product cost",
    "delivery": "Delivery cost",
    "handling": "Return handling cost",
    "profit": "Contribution profit",
    "margin": "Contribution margin",
    "return_rate": "Return rate",
}


def load_orders(raw: bytes) -> tuple[pd.DataFrame, list[str]]:
    """Validate order-level financial inputs and clean optional fields in memory."""
    try:
        # Read the header before pandas can rename duplicates or infer an index.
        reader = csv.reader(TextIOWrapper(BytesIO(raw), encoding="utf-8-sig", newline=""), strict=True)
        header = [name.strip() for name in next(reader, [])]
        if not header:
            raise ValueError("The CSV is empty. Include a header and at least one order.")
        if len(set(header)) != len(header) or "" in header:
            raise ValueError("The CSV header has duplicate or blank column names.")
        missing = [column for column in REQUIRED if column not in header]
        if missing:
            raise ValueError(f"Missing required columns: {', '.join(missing)}.")
        if any(len(row) != len(header) for row in reader if row):
            raise ValueError("Every CSV row must have the same number of fields as the header.")
        supported = set(REQUIRED) | set(DIMENSIONS) | set(OPTIONAL_NUMERIC)
        supported |= {"Order_ID", "Order_Date", "Return_Reason"}
        orders = pd.read_csv(
            BytesIO(raw), encoding="utf-8-sig", header=0, names=header,
            usecols=lambda name: name in supported, dtype="string", keep_default_na=False,
        )
    except (UnicodeError, csv.Error, pd.errors.ParserError, pd.errors.EmptyDataError) as exc:
        raise ValueError("Could not read this CSV. Use UTF-8 text with comma-separated columns.") from exc
    if orders.empty:
        raise ValueError("The CSV has headers but no orders.")

    for column in orders:
        orders[column] = orders[column].str.strip().replace("", pd.NA)
    notes = []
    if "Order_ID" in orders:
        duplicates = orders["Order_ID"].notna() & orders.duplicated()
        if duplicates.any():
            notes.append(f"Removed {int(duplicates.sum()):,} duplicate records with matching order IDs.")
            orders = orders.loc[~duplicates].copy()
        if orders["Order_ID"].dropna().duplicated().any():
            raise ValueError("Order_ID contains conflicting records. Provide one row per order.")
        orders = orders.drop(columns="Order_ID")

    for column in REQUIRED[:-1]:
        values = pd.to_numeric(orders[column], errors="coerce").astype(float)
        invalid = ~np.isfinite(values) | (values < 0)
        if column == "Units":
            invalid |= (values <= 0) | (values % 1 != 0)
        if invalid.any():
            expected = "positive whole numbers" if column == "Units" else "finite non-negative numbers"
            raise ValueError(f"{column} must contain {expected}. Check {int(invalid.sum()):,} rows.")
        orders[column] = values

    returned = orders["Returned"].str.lower().map(
        {"yes": True, "no": False, "true": True, "false": False, "1": True, "0": False}
    )
    if returned.isna().any():
        raise ValueError("Returned must be Yes/No, True/False or 1/0 on every order.")
    orders["Returned"] = returned.astype(bool)
    if (orders["Net_Sales_INR"] > orders["Gross_Sales_INR"]).any():
        raise ValueError("Net_Sales_INR must be post-discount sales before refunds and cannot exceed gross sales.")
    if (orders.loc[~orders["Returned"], "Return_Handling_Cost_INR"] > 0).any():
        raise ValueError("Return_Handling_Cost_INR must be zero on orders without a return.")

    for column, (low, high) in OPTIONAL_NUMERIC.items():
        if column in orders:
            values = pd.to_numeric(orders[column], errors="coerce").astype(float)
            valid = np.isfinite(values) & values.between(low, high)
            ignored = int((orders[column].notna() & ~valid).sum())
            if ignored:
                notes.append(f"Excluded {ignored:,} invalid {column} values from optional measures.")
            orders[column] = values.where(valid)
    if "Order_Date" in orders:
        dates = pd.to_datetime(orders["Order_Date"], format="ISO8601", errors="coerce", utc=True)
        invalid_dates = int((orders["Order_Date"].notna() & dates.isna()).sum())
        if invalid_dates:
            notes.append(f"Ignored {invalid_dates:,} invalid order dates in date filters and trends.")
        orders["Order_Date"] = dates.dt.tz_localize(None).dt.normalize()
    for column in (*DIMENSIONS, "Return_Reason"):
        if column in orders:
            orders[column] = orders[column].fillna("(Unspecified)")

    with np.errstate(over="ignore", invalid="ignore"):
        orders["product_cost"] = orders["Units"] * orders["Unit_Cost_INR"]
        orders["discount"] = orders["Gross_Sales_INR"] - orders["Net_Sales_INR"]
        orders["refund"] = orders["Net_Sales_INR"].where(orders["Returned"], 0.0)
        orders["revenue"] = orders["Net_Sales_INR"] - orders["refund"]
        orders["profit"] = (
            orders["revenue"] - orders["product_cost"]
            - orders["Delivery_Cost_INR"] - orders["Return_Handling_Cost_INR"]
        )
        financial = orders[["Gross_Sales_INR", "product_cost", "Delivery_Cost_INR", "Return_Handling_Cost_INR"]]
        total_exposure = financial.to_numpy().sum()
    if not np.isfinite(total_exposure):
        raise ValueError("The sales or cost amounts are too large to calculate reliably.")
    return orders, notes


@dataclass(frozen=True)
class Portfolio:
    orders: int
    returned: int
    gross: float
    kept_sales: float
    returned_sales: float
    kept_discounts: float
    returned_discounts: float
    product_cost: float
    delivery: float
    handling: float

    @classmethod
    def from_orders(cls, orders: pd.DataFrame):
        returned = orders["Returned"]
        return cls(
            len(orders), int(returned.sum()), float(orders["Gross_Sales_INR"].sum()),
            float(orders["revenue"].sum()), float(orders["refund"].sum()),
            float(orders.loc[~returned, "discount"].sum()), float(orders.loc[returned, "discount"].sum()),
            float(orders["product_cost"].sum()), float(orders["Delivery_Cost_INR"].sum()),
            float(orders["Return_Handling_Cost_INR"].sum()),
        )

    def evaluate(self, changes=(0.0, 0.0, 0.0)) -> dict:
        discount_cut, prevented, delivery_cut = changes
        if not all(0 <= value <= 1 for value in changes):
            raise ValueError("Each intervention must be between 0% and 100%.")
        discounts = (1 - discount_cut) * (self.kept_discounts + self.returned_discounts)
        refunds = (1 - prevented) * (self.returned_sales + discount_cut * self.returned_discounts)
        revenue = (
            self.kept_sales + discount_cut * self.kept_discounts
            + prevented * (self.returned_sales + discount_cut * self.returned_discounts)
        )
        delivery = self.delivery * (1 - delivery_cut)
        handling = self.handling * (1 - prevented)
        profit = revenue - self.product_cost - delivery - handling
        return {
            "gross": self.gross, "discount": discounts, "refund": refunds, "revenue": revenue,
            "product": self.product_cost, "delivery": delivery, "handling": handling,
            "profit": profit, "margin": profit / revenue if revenue else None,
            "return_rate": self.returned * (1 - prevented) / self.orders,
        }


def seek_goal(portfolio, metric, target, caps):
    """Find a feasible corner at the smallest common fraction of the stated limits."""
    if metric not in ("profit", "margin") or not np.isfinite(target):
        raise ValueError("Enter a finite profit or margin target.")
    if metric == "margin" and target > 1:
        raise ValueError("A contribution margin target cannot exceed 100%.")
    if len(caps) != len(LEVER_LABELS) or not all(0 <= cap <= 1 for cap in caps):
        raise ValueError("Each intervention limit must be between 0% and 100%.")

    def best_corner(fraction):
        best_value, best_changes = None, None
        for changes in product(*[(0.0, cap * fraction) for cap in caps]):
            value = portfolio.evaluate(changes)[metric]
            if value is not None and (best_value is None or value > best_value):
                best_value, best_changes = value, changes
        return best_value, best_changes

    baseline = portfolio.evaluate()[metric]
    if baseline is not None and baseline >= target:
        return (0.0,) * len(caps), baseline
    ceiling, best = best_corner(1.0)
    if ceiling is None or ceiling < target:
        return None, ceiling
    lower, upper = 0.0, 1.0
    # shortcut: finite bisection approximates effort; use exact arithmetic if strict threshold precision is required.
    for _ in range(28):
        midpoint = (lower + upper) / 2
        value, changes = best_corner(midpoint)
        if value is not None and value >= target:
            upper, best = midpoint, changes
        else:
            lower = midpoint
    return best, ceiling


def segment_summary(orders, column):
    summary = orders.groupby(column, sort=False).agg(
        Orders=("Returned", "size"), **{
            "Gross sales": ("Gross_Sales_INR", "sum"), "Revenue": ("revenue", "sum"),
            "Contribution": ("profit", "sum"), "Return rate": ("Returned", "mean"),
        },
    )
    summary["Margin"] = summary["Contribution"] / summary["Revenue"].replace(0, np.nan)
    if "Customer_Rating" in orders:
        summary["Average rating"] = orders.groupby(column)["Customer_Rating"].mean()
    return summary.sort_values("Contribution", kind="stable")
