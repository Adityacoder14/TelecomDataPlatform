// =====================================================================
// Power Query (M) for the gold layer - paste into Power BI Desktop.
//
// 1. Home > Transform data > Manage Parameters > New parameter:
//        Name: GoldFolder   Type: Text
//        Current value: the full path of data_platform\data\gold, e.g.
//        C:\Users\you\Downloads\TelecomManagementSystem_phase1_fixes\data_platform\data\gold
// 2. For each table below: New Source > Blank Query > Advanced Editor,
//    paste the 3 lines, and rename the query to the table name (e.g. dim_customer).
// 3. Close & Apply. After each pipeline run, just click Refresh.
// =====================================================================

// ---- dim_date ----
let
    Source = Parquet.Document(File.Contents(GoldFolder & "\dim_date.parquet"))
in
    Source

// Repeat the same 3 lines for each of these files (change only the file name):
//   dim_customer.parquet      dim_plan.parquet        dim_sim.parquet       dim_cell.parquet
//   fct_usage_daily.parquet   fct_cell_daily.parquet  fct_recharges.parquet
//   fct_bills.parquet         fct_payments.parquet    fct_tickets.parquet
//   mart_revenue_monthly.parquet   mart_churn_monthly.parquet   mart_cell_quality_30d.parquet
//   mart_plan_utilisation.parquet  mart_customer_360.parquet

// ---- Optional: load ALL gold files at once as one query per file ----
// New Source > Blank Query > Advanced Editor, paste this, then in the result
// click "Table" in each row to open it (Power BI creates one query per table):
let
    Files = Folder.Files(GoldFolder),
    Parquet = Table.SelectRows(Files, each [Extension] = ".parquet"),
    Tables = Table.AddColumn(Parquet, "Table", each Parquet.Document([Content])),
    Result = Table.SelectColumns(Tables, {"Name", "Table"})
in
    Result
