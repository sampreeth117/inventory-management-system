# Inventory Management System

An interactive web application for managing real-time stock flow between warehouses, built with **Python**, **Flask**, **SQLite**, **HTML**, and **CSS**.

## Features

- **Real-Time Stock Flow:** Record incoming shipments (`IN`), dispatches (`OUT`), and atomic warehouse-to-warehouse transfers (`TRANSFER`) with live available-stock validation.
- **Dashboard Overview:** KPI cards for total products, active warehouses, total units, and inventory value, plus warehouse capacity bars and low-stock alerts.
- **Product Catalog:** Add, search, filter, and delete SKUs with per-warehouse stock breakdowns.
- **Warehouse Management:** Track storage capacity, utilization percentage, and stored items per facility.
- **Movement Audit Log:** Filterable history of all stock transactions with timestamps and notes.

## Tech Stack

- **Backend:** Python, Flask
- **Database:** SQLite (`inventory.db`, auto-initialized with sample data on first run)
- **Frontend:** HTML5 (Jinja2 templates), CSS3, Vanilla JavaScript (`fetch` for live stock lookup)

## Getting Started

```bash
# 1. Create and activate a virtual environment
python -m venv venv
# Windows:
venv\Scripts\activate
# macOS/Linux:
source venv/bin/activate

# 2. Install dependencies
pip install -r requirements.txt

# 3. Run the application
python app.py
```

Then open [http://127.0.0.1:5000](http://127.0.0.1:5000) in your browser.
