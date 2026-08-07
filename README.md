# Rupyz AI Outreach Platform

A production-ready AI-powered B2B Outreach Platform consisting of:

- **rupyz_agent** – AI Multi-Agent Backend
- **rupyz_studio** – Streamlit Dashboard

---

## Documentation

- 📖 Backend Documentation: `rupyz_agent/README.md`
- 📖 Studio Documentation: `rupyz_studio/README.md`

---

# Installation

```bash
# Clone the repository
git clone https://github.com/harshsingh-prog/rupyz-outreach-agent.git

# Navigate to the project
cd rupyz_project

# Create virtual environment
python -m venv .venv

# Activate virtual environment

# Windows
.venv\Scripts\activate

# Linux / macOS
source .venv/bin/activate

# Install Backend Dependencies
pip install -r rupyz_agent/requirements.txt

# Install Studio Dependencies
pip install -r rupyz_studio/requirements.txt
```

---

# Configure Environment Variables

```bash
cp rupyz_agent/.env.example rupyz_agent/.env
```

Update the `.env` file with your API keys and credentials.

---

# Run Backend

```bash
cd rupyz_agent

python pipeline.py --csv data/sample_clients.csv --mode full
```

---

# Run Streamlit Studio

```bash
cd rupyz_studio

streamlit run app.py
```

The application will be available at:

```
http://localhost:8501
```

---

## Project Structure

```
rupyz_project/
│
├── rupyz_agent/
│   └── README.md
│
├── rupyz_studio/
│   └── README.md
│
├── backend_manifest.json
├── verify_backend_integrity.py
└── README.md
```

---

For detailed backend architecture, pipeline workflow, agent documentation, Streamlit pages, configuration, and advanced usage, refer to the respective README files inside `rupyz_agent` and `rupyz_studio`.
