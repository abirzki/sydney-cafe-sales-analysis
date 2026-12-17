# Sydney café | What to stock and when to staff
**Data analyst case study · Python · Pandas · Matplotlib · Scikit-learn**  
December 2025 to November 2026 | Sydney local time | AUD

A café changed tills halfway through the year. Its delivery platforms exported one row per basket, while both tills exported one row per item. I reconciled the three sales feeds against a product catalogue and turned them into a daily forecast and a staffing review.

![Monthly sales and forecast](charts/01_monthly.png)

## The decision
Plan for **A$63,173 in December 2026** assuming a Christmas closure. Check sales against the daily plan after two weekends. Saturday 11 am averages 17.5 orders, so prepare lunch stock earlier and track waiting times. Evening demand is lower, but staffing decisions need rosters and closing-task data.

## Evidence
- I removed 663 exact POS repeats, reconstructed 267 till amounts and 70 app payouts, and kept signed returns. After splitting baskets, the dataset contains 56,261 lines. Per-order reconciliation checks preserve app totals.
- Avocado Toast led revenue at A$96,974. Flat White led volume at 15,001 units. These rankings support separate purchasing decisions for food and coffee.
- Delivery payouts contributed 10.9% of receipts. App fees averaged 28.2% of delivery sales. Product-level delivery amounts use reference-price weights.
- I tested weekday regression on six consecutive unseen months. Mean absolute percentage error was 4.70% versus 4.99% for the previous month's daily rate. The six tests do not capture a second holiday season.

![Ticket traffic](charts/04_hours.png)
![Rolling monthly tests](charts/06_backtest.png)

## Explore the work
Read Sales_Brief.pdf for a one-page decision memo. Cafe_Sales.ipynb includes executed analysis and all six charts. The portfolio edition omits raw data and row-level outputs. Run the code with authorised inputs only. The full project includes the private exports and clean_sales.csv.

## Monthly refresh
Use Python 3.12 from the extracted folder. Install JupyterLab separately if you want to edit the notebook.

```bash
python -m pip install -r requirements.txt
python refresh.py --raw raw --end 2026-11-30 --out results
```

Put non-overlapping exports in raw/. Keep Product_List.csv, the original legacy POS_Export*.xlsx and the history. Add POS_Export*.csv and Online_Orders*.csv using the same headers as the current exports. Replace overlapping exports with complete versions. The supplied November files already include 1 December. Replace them with corrected files or add only subsequent dates after checking that day is complete. Keep order references unique across dates. Update the product list and aliases for new items. For December close, use `--end 2026-12-31 --out results_dec`. Confirm coverage through month-end in both channels and check audit.csv. Missing dates need manual review. Adjust Christmas assumptions in predict() if opening plans change.

The script regenerates CSV tables, daily projections and charts. Refresh the written narrative separately. Use a full year or more. Seasonal totals pool available dates for each season. Compare means if periods differ.

## Data dictionary
- date, time, order_id, line — local date, time and unique order-line pair. Line numbers are generated after cleaning.
- source, channel — till generation or app feed, then store or platform.
- product_id, product, category, units — catalogue fields and signed quantity.
- sales, fee, receipts — sales after store discounts and returns, app fees and recorded or reconstructed receipts. Store receipts equal store sales. Operating costs are excluded.
- reconstructed, closure_check — missing amount filled or Christmas record requiring review.
- hourly.csv uses weekday 0 for Monday through 6 for Sunday.

## Limits
No original line ID distinguishes identical valid purchases from duplicated rows. Seven Christmas app orders require verification. Sales after fees are not profit. One observed year cannot establish a recurring seasonal effect. Obtain permission before publishing commercial metrics.
