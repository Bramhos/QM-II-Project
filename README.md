# Commerce Profitability

A Streamlit dashboard for investigating contribution profit, comparing operating scenarios, and finding a feasible plan for a profit or margin target.

## Run locally

Use Python **3.11**. If the project already contains a working isolated `.venv`, reuse it. Otherwise run one of the setup commands below from the project directory.

Windows PowerShell

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m streamlit run app.py
```

If the Windows Python launcher cannot find Python, substitute the path to your installed Python 3.11 executable in the first command.

macOS or Linux

```bash
python3.11 -m venv .venv
./.venv/bin/python -m pip install -r requirements.txt
./.venv/bin/python -m streamlit run app.py
```

Open [the local dashboard](http://localhost:8501). Upload a UTF-8, comma-separated CSV up to 25 MB using the sidebar. The filename is flexible. Avoid confidential information and personal data on the public classroom app. Uploads are processed in the active session’s memory. Replacing or removing the file resets analysis controls.

## CSV layout

Use one row per order with INR amounts and these required columns.

| Column | Meaning |
| --- | --- |
| `Units` | Positive whole units sold |
| `Gross_Sales_INR` | Pre-discount order sales |
| `Net_Sales_INR` | Post-discount order sales before any refund |
| `Unit_Cost_INR` | Product cost per unit |
| `Delivery_Cost_INR` | Original delivery cost per order |
| `Return_Handling_Cost_INR` | Additional cost per returned order. Use zero on other orders |
| `Returned` | Yes/No, True/False or 1/0 |

Optional segment columns are `Category`, `Campaign`, `City`, `Product`, and `Sales_Channel`. Add `Order_Date` in ISO format for dates and trends, `Customer_Rating` on a 1–5 scale for satisfaction, and `Promised_Delivery_Hours` and `Actual_Delivery_Hours` for on-time delivery. The app also recognizes `Return_Reason`, `Order_ID`, `List_Price_INR`, `Discount_Pct` on a 0–100 scale, and `Contribution_Profit_INR`. Duplicate records with the same supplied order ID are dropped. Conflicting repeated IDs require correction before upload.

## How to read the results

Gross sales less observed discounts gives post-discount sales. Returned orders are fully refunded. Contribution profit equals recognized revenue after refunds less product, delivery, and return handling costs. Product cost is units × unit cost and remains on returned orders. Contribution margin divides profit by recognized revenue and is unavailable at zero revenue. Other expenses and cost recovery require additional data. The app checks the reported contribution column against its own calculation when supplied.

The scenario lab changes discount amounts, the fraction of observed returns prevented, and delivery cost. It holds volumes and product costs fixed, avoids handling costs only on prevented returns, and applies adjusted post-discount sales when those orders are kept. The goal tool checks the corners of the allowed intervention ranges to establish attainable limits and uses bisection to find a feasible plan near the smallest common fraction of the limits. Treat scenario values as estimates before implementation costs, and treat observed segment or delivery differences as associations.

## Test and deploy

Run the tests from the project directory with `.\.venv\Scripts\python.exe -m unittest -v` on Windows or `./.venv/bin/python -m unittest -v` on macOS or Linux. Tests exercise the calculations and Streamlit interface with in-memory inputs.

When ready to deploy, publish the application source, `requirements.txt`, and `.streamlit/config.toml` to GitHub. Keep order datasets, credentials and the virtual environment local. In Streamlit Community Cloud, choose that repository and branch, set `app.py` as the entry point, and choose **Python 3.11** under Advanced settings. The app requires no service credentials. [Streamlit deployment guide](https://docs.streamlit.io/deploy/streamlit-community-cloud/deploy-your-app/deploy)
