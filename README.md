# Grid-Aware EV Charging

Hackathon demo: shared site power limit + live optimizer + Streamlit UI.

## Run

```bat
run.bat
```

Or:

```bat
cd C:\Users\DELL\grid-aware-ev-charging
.venv\Scripts\streamlit run app.py
```

Open http://localhost:8501

## Demo flow (sidebar)

1. **Optimize power** — PuLP allocates kW under site cap  
2. **Advance time** — simulator raises SoC / kWh  
3. **Run full demo cycle** — optimize + simulate + invoices  
4. **Reset demo data** — fresh seed anytime  

Tabs: Live Board · Plug In · Fleet · Billing · ML

## Pipeline

Plug-in → Session → Optimizer (site kW cap) → Board / charts → Bill kWh

## Stack

Streamlit · Python · PuLP · scikit-learn · SQLite · Plotly
