# ⚡ ShadowRoute-LLM: Adaptive Inference Gateway & Egress Firewall

A high-performance, intelligent proxy gateway built with **FastAPI**, **Redis**, and **Ollama** designed to solve cold-start latencies, infrastructure costs, and token exfiltration attacks in enterprise LLM deployments.

Optimized directly for local execution on **macOS (Apple Silicon via Metal)**.

---

## 💎 Key Features & Architecture

Instead of routing every single query to an expensive, compute-heavy reasoning model, **ShadowRoute-LLM** sits in front of your model cluster as a single-file intelligent gatekeeper processing three critical defensive and optimization pillars:

1. **Semantic Vector Caching (Pillar 1):** Intercepts requests and checks a local Redis database using `all-MiniLM-L6-v2` vector similarity embeddings. If a semantically matching query exists (>0.92 match), it returns the response instantly (<5ms), bypassing the LLM entirely.
2. **Adaptive Model Cascading (Pillar 2):** If a cache miss occurs, a microsecond-fast heuristic engine analyzes code structures, text patterns, and lengths. Simple chat is routed to an ultra-fast `Llama-3.2:1b` model, while complex engineering logic or SQL cascades up to a `Qwen-2.5:7b` engine.
3. **Outbound Egress Token Firewall (Pillar 3):** Monitors response stream velocity chunks in real-time. Utilizing a sliding-window token logger inside atomic Redis sorted sets, it severs the network pipeline mid-flight if a session attempts high-frequency prompt exfiltration or token scraping attacks.

---

## 🏗️ Architecture Design & Cognitive Workflow

```text
                       [ Incoming Concurrency Workload ]
                                      │
                                      ▼
                      ┌──────────────────────────────┐
                      │   ShadowRoute Proxy Gateway   │
                      └──────────────┬───────────────┘
                                     │
      ┌──────────────────────────────┴──────────────────────────────┐
      ▼ (Route A: Metric Classification)                            ▼ (Route B: Egress Firewall)
┌──────────────────────────────────────────┐                  ┌──────────────────────────────┐
│  Lightweight Routing Classifier          │                  │ Outbound Token Rate Limiter   │
│  Fast text complexity analysis           │                  │ (Sliding-window check on     │
│  with local embeddings/regex rules       │                  │  returned completion lengths)│
└─────────────┬──────────────────┬─────────┘                  └──────────────┬───────────────┘
              │                  │                                           │
              ▼ (Simple Intent)  ▼ (Complex/Code Intent)                     ▼
       ┌─────────────┐    ┌──────────────┐                            ┌──────────────┐
       │ Small Model │    │ Large Model  │                            │ Redis Cache  │
       │ (3B Target) │    │ (70B Target) │                            │ Deduplication│
       └─────────────┘    └──────────────┘                            └──────────────┘
```

## 🛠 Complete Installation & Local Setup

### 📋 Prerequisites
* macOS with **Ollama** installed and running natively.
* Docker Desktop installed, configured, and active.

### 1. Clone & Initialize the Project Workspace
```bash
git clone [https://github.com/your-username/shadowroute-llm.git](https://github.com/your-username/shadowroute-llm.git)
cd shadowroute-llm
```

### 2. Configure Python Virtual Environment
```bash
python3 -m venv venv
source venv/bin/activate
```

### 3. Install Package Dependencies
```bash
pip install -r requirements.txt
```

### 4. Pull Native LLM Local Model Weights
Open your native terminal and pull down your dual-model engine assets directly into Ollama:
```bash
ollama pull llama3.2:1b
ollama pull qwen2.5:7b
```

### 5. Spin Up Infrastructure Docker Stores
Ensure your Docker Desktop daemon application is loaded and active, then bring the cache and metric clusters online in the background:

```bash
docker-compose up -d
```

(Verify by executing docker ps to ensure both shadowroute-redis-store and shadowroute-prometheus show a status of Up).

### 6. Running the Gateway Execution Loop
To start your intelligent cascading proxy engine on port 8000 under hot-reload monitoring mode, execute:
```bash
uvicorn gateway:app --host 0.0.0.0 --port 8000 --reload
```