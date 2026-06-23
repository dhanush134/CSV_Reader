# Myntra Feed Explorer

A local, dependency-light CSV explorer for very large Myntra product feed files. It streams the semicolon-delimited CSV into SQLite, derives useful browsing fields, then serves a fast UI for filtering and summarizing the feed like a small product database.

## Run

```powershell
python app.py
```

Open:

```text
http://127.0.0.1:8765
```

The default CSV source is:

```text
C:\Users\dhanu\Downloads\myntra-cps-in_products_20260616_091413.csv
```

The generated database is stored at:

```text
D:\CSV Reader\data\myntra_feed.sqlite3
```

The first run imports the CSV and builds indexes. Later runs reuse the database unless you click **Reimport**.
