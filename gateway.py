import time
import re
import json
import requests
import redis
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import StreamingResponse
from prometheus_client import Counter, Histogram, generate_latest, CONTENT_TYPE_LATEST
from sentence_transformers import SentenceTransformer

app = FastAPI(title="ShadowRoute-LLM Production Gateway")

# --- PARAMETER CONFIGURATIONS ---
OLLAMA_BASE_URL = "http://localhost:11434/api/chat"
SMALL_SPEED_MODEL = "llama3.2:1b"
LARGE_REASONING_MODEL = "qwen2.5:7b"

# --- INITIALIZE LIGHTWEIGHT LOCAL EMBEDDING MODEL ---
# Runs natively and rapidly on macOS memory clusters
encoder = SentenceTransformer('all-MiniLM-L6-v2')

# --- CONNECT TO REDIS CONTAINER SECURITY CACHE ---
r = redis.Redis(host='localhost', port=6379, db=0, decode_responses=False)

# --- PROMETHEUS TELEMETRY METRICS ---
ROUTE_CASCADES = Counter("shadowroute_cascades_total", "Total requests routed", ["target_model", "routing_reason"])
INFERENCE_LATENCY = Histogram("shadowroute_inference_latency_seconds", "Inference latency", ["target_model"])
FIREWALL_VIOLATIONS = Counter("shadowroute_egress_violations_total", "Firewall blocks", ["target_model", "violation_type"])
CACHE_HITS = Counter("shadowroute_cache_hits_total", "Total requests resolved via semantic cache matching")

# --- SECURITY FUNCTION: EGRESS FIREWALL RULE ---
def check_egress_rate_limit(session_id: str, max_tokens: int = 80, window_seconds: int = 5) -> bool:
    current_time = time.time()
    redis_key = f"egress:{session_id}"
    pipe = r.pipeline()
    pipe.zremrangebyscore(redis_key, 0, current_time - window_seconds)
    pipe.zcard(redis_key)
    _, total_tokens = pipe.execute()
    return total_tokens <= max_tokens

# --- SEMANTIC CACHE CORE LOGIC ---
def check_semantic_cache(prompt: str, threshold: float = 0.92) -> str | None:
    """Queries Redis to check for semantically equivalent past answers."""
    try:
        query_vector = encoder.encode(prompt).tolist()
        # Search Redis keyspace for existing vector records
        keys = r.keys("cache:*")
        for key in keys:
            cache_data = json.loads(r.get(key).decode('utf-8'))
            saved_vector = cache_data["vector"]
            
            # Fast manual Cosine Similarity calculation
            dot_product = sum(a*b for a, b in zip(query_vector, saved_vector))
            norm_a = sum(a*a for a in query_vector) ** 0.5
            norm_b = sum(b*b for b in saved_vector) ** 0.5
            similarity = dot_product / (norm_a * norm_b)
            
            if similarity >= threshold:
                return cache_data["response"]
    except Exception as e:
        print(f"Cache read mismatch: {e}")
    return None

def write_to_semantic_cache(prompt: str, response_text: str):
    """Stores a prompt embedding vector and response text in Redis."""
    try:
        vector = encoder.encode(prompt).tolist()
        cache_key = f"cache:{hash(prompt)}"
        r.set(cache_key, json.dumps({"vector": vector, "response": response_text}))
        r.expire(cache_key, 3600) # Cache lives for 1 hour
    except Exception as e:
        print(f"Cache write mismatch: {e}")

# --- ROUTING LOGIC: COMPLEXITY CLASSIFIER ---
def evaluate_query_complexity(prompt: str) -> tuple[str, str]:
    clean_prompt = prompt.strip()
    if len(clean_prompt.split()) > 40: return LARGE_REASONING_MODEL, "high_word_count"
    code_patterns = [r"(def\s+\w+\(|function\s+\w+\()", r"(SELECT\s+.+\s+FROM|INSERT\s+INTO)", r"([{][\s\S]*[:][\s\S]*[}])"]
    for pattern in code_patterns:
        if re.search(pattern, clean_prompt, re.IGNORECASE):
            return LARGE_REASONING_MODEL, "code_syntax_detected"
    return SMALL_SPEED_MODEL, "low_complexity_conversational"

@app.get("/metrics")
def get_metrics():
    return StreamingResponse(iter([generate_latest()]), media_type=CONTENT_TYPE_LATEST)

# --- UNIFIED SECURED INFERENCE COMPLETIONS ENDPOINT ---
@app.post("/v1/chat/completions")
async def chat_completions(request: Request):
    payload = await request.json()
    messages = payload.get("messages", [])
    if not messages: raise HTTPException(status_code=400, detail="Empty messages.")
        
    last_user_message = messages[-1].get("content", "")
    client_ip = request.client.host
    
    # 1. PILLAR ONE: Check Semantic Cache first (Bypass LLM completely)
    cached_response = check_semantic_cache(last_user_message)
    if cached_response:
        print("[CACHE HIT] Found semantically matching record in Redis. Bypassing GPU computation.")
        CACHE_HITS.inc()
        simulated_chunk = {"message": {"content": cached_response}}
        return StreamingResponse(iter([json.dumps(simulated_chunk).encode('utf-8') + b"\n"]), media_type="application/x-ndjson")
        
    # 2. PILLAR TWO: Run Complexity Routing
    target_model, reason = evaluate_query_complexity(last_user_message)
    ROUTE_CASCADES.labels(target_model=target_model, routing_reason=reason).inc()
    
    ollama_payload = {"model": target_model, "messages": messages, "stream": True}
    
    def stream_with_security_shield():
        start_time = time.time()
        full_response_text = []
        try:
            response = requests.post(OLLAMA_BASE_URL, json=ollama_payload, stream=True)
            for line in response.iter_lines():
                if line:
                    chunk_data = json.loads(line.decode('utf-8'))
                    message_chunk = chunk_data.get("message", {}).get("content", "")
                    
                    if message_chunk:
                        full_response_text.append(message_chunk)
                        current_timestamp = time.time()
                        
                        # 3. PILLAR THREE: Outbound Rate Limiting Firewall
                        r.zadd(f"egress:{client_ip}", {f"{current_timestamp}-{hash(message_chunk)}": current_timestamp})
                        r.expire(f"egress:{client_ip}", 60)
                        
                        if not check_egress_rate_limit(client_ip, max_tokens=40, window_seconds=3):
                            print(f"[FIREWALL] Security breach caught on session: {client_ip}. Severing pipeline.")
                            FIREWALL_VIOLATIONS.labels(target_model=target_model, violation_type="token_exfiltration_spike").inc()
                            yield json.dumps({"message": {"content": "\n\n[SECURITY DISCONNECT: Outbound token limit exceeded.]"}}).encode('utf-8') + b"\n"
                            return
                    yield line + b"\n"
            
            # Save successful completions to semantic cache store
            if full_response_text:
                write_to_semantic_cache(last_user_message, "".join(full_response_text))
                
            INFERENCE_LATENCY.labels(target_model=target_model).observe(time.time() - start_time)
        except Exception as e:
            print(f"Connection error: {e}")
            
    return StreamingResponse(stream_with_security_shield(), media_type="application/x-ndjson")