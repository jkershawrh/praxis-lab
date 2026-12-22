"""Gradio journey UI for drift-lab: drift-canary semantic-routing -> Backend."""
import os, requests, gradio as gr
LAB_URL = os.environ.get("LAB_URL", "http://127.0.0.1:8080")
STAGES = ["drift-canary", "semantic-routing"]
CSS = ".gradio-container { max-width: 980px !important; } footer { display:none !important; }"
def ask(caller, prompt):
    caller = (caller or "alice").strip() or "alice"
    if not prompt.strip():
        return ("Enter a prompt.",) + tuple("" for _ in STAGES) + ("",)
    headers = {"X-Lab-Caller": caller, "Content-Type": "application/json"}
    try:
        r = requests.post(f"{LAB_URL}/v1/chat/completions", headers=headers,
            json={"model": os.environ.get("LAB_MODEL","lab-model"), "messages": [{"role":"user","content":prompt}], "max_tokens":256}, timeout=60)
        bodies = []
        for stage in STAGES:
            hdr_map = {"router":"X-Router-Label","meter":"X-Meter-Cost","gate":"X-Gate-Verdict"}
            key = hdr_map.get(stage, f"X-{stage}")
            bodies.append(f"**{stage}:** {r.headers.get(key, r.headers.get(f'X-{stage.capitalize()}-Label','?'))}")
        answer = r.json()["choices"][0]["message"]["content"] if r.headers.get("Content-Type","").count("json") else r.text
        if r.status_code >= 400:
            answer = f"**{r.status_code}** {r.text}"
        # ledger + audit links
        extra = ""
        try:
            spend = requests.get(f"{LAB_URL}/spend/{caller}", timeout=10).json()
            extra += f"Ledger: ${spend.get('cost',0):.4f} · {spend.get('tokens',0)} tokens\n"
        except Exception: pass
        try:
            audit = requests.get(f"{LAB_URL}/gate/audit?caller={caller}", timeout=10).json()
            if isinstance(audit, list) and audit: extra += f"Audit: {audit[-1].get('verdict','')} — {audit[-1].get('reason','')}"
        except Exception: pass
        return (str(answer),) + tuple(bodies) + (extra,)
    except Exception as e:
        return (f"Error: {e}",) + tuple("" for _ in STAGES) + ("",)

with gr.Blocks(css=CSS, title="Drift Lab") as demo:
    gr.Markdown("# Drift Lab\nComposing drift-canary semantic-routing — one endpoint, 2 guarantees.")
    gr.Markdown("Try: each prompt traverses all 2 stages. Headers X-Router-Label → X-Meter-Cost → X-Gate-Verdict flow end-to-end.")
    with gr.Row():
        caller = gr.Textbox(label="Caller (X-Lab-Caller)", value="alice", scale=1)
    prompt = gr.Textbox(label="Prompt", lines=4, placeholder="Write a Python function…")
    btn = gr.Button("Send through drift pipeline", variant="primary")
    answer = gr.Markdown(label="Response")
    stage_boxes = [gr.Markdown(label=s) for s in STAGES]
    ledger_box = gr.Markdown(label="Ledger + Audit")
    gr.Markdown("_Endpoints: `/spend/{caller}` · `/gate/audit` — templated via \${inference_endpoint}, no hard-coded hosts._")
    btn.click(ask, [caller, prompt], [answer] + stage_boxes + [ledger_box])
    prompt.submit(ask, [caller, prompt], [answer] + stage_boxes + [ledger_box])
if __name__ == "__main__":
    demo.launch(server_name="0.0.0.0", server_port=7860)
