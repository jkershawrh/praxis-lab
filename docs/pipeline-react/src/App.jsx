import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import ReactFlow, {
  Background,
  Controls,
  MiniMap,
  Handle,
  Position,
  useNodesState,
  useEdgesState,
} from "reactflow";
import "reactflow/dist/style.css";

const API = "https://praxis-pipeline-api-praxis-ai-gateway.apps.rhgaudi3s2.fm2aihpcsed.com/api/prompt";
const PLACEHOLDER = "Transcribing customer service calls into text on cpu, running extract, classification, extraction";
const EXAMPLE = {
  slug: "drift-canary",
  h1: "Drift Canary — audio transcription + extraction on CPU",
  shortDesc: "Transcribing customer service calls into text on CPU, running extract, classification, extraction",
  qsRepo: "https://github.com/rh-praxis/drift-canary-quickstart",
  labRepo: "https://github.com/rh-praxis/transcribing-lab",
  liveRoute: "https://transcribing-lab-praxis-ai-gateway.apps.rhgaudi3s2.fm2aihpcsed.com/v1/completions",
  orderLink: "https://launchpad-candidate.apps.flightpath.fm2aihpcsed.com",
  orderCurlApi: `curl -k -X POST https://launchpad-candidate.apps.flightpath.fm2aihpcsed.com/api/order \\
  -H "Content-Type: application/json" \\
  -d '{"lab":"transcribing-lab","plan":"starter"}'`,
};

function statusColor(s) {
  if (s === "green" || s === "done") return "#16a34a";
  if (s === "running") return "#d97706";
  if (s === "red" || s === "fail") return "#dc2626";
  return "#9ca3af";
}
function Badge({ status, label }) {
  const bg = status === "green" ? "#dcfce7" : status === "red" ? "#fef2f2" : status === "running" ? "#fef3c7" : "#f3f4f6";
  const fg = statusColor(status);
  const bd = status === "green" ? "#bbf7d0" : status === "red" ? "#fecaca" : status === "running" ? "#fde68a" : "#e5e7eb";
  return <span style={{ display:"inline-flex",alignItems:"center",gap:4,padding:"2px 8px",borderRadius:999,fontSize:11,fontWeight:700,border:`1px solid ${bd}`,background:bg,color:fg }}>{label || status?.toUpperCase()}</span>;
}
function Card({ title, children, status, subtitle }) {
  return (
    <div style={{ border:`2px solid ${statusColor(status)}`,borderRadius:12,padding:12,background:"#fff",minWidth:280,maxWidth:360,boxShadow:"0 2px 10px rgba(0,0,0,.08)" }}>
      <div style={{ display:"flex",justifyContent:"space-between",alignItems:"center",gap:8,marginBottom:6 }}>
        <div style={{ fontSize:13,fontWeight:800 }}>{title}</div>
        {status && <Badge status={status} label={status==="green"?"GREEN":status==="running"?"RUNNING":status==="red"?"RED":"PENDING"} />}
      </div>
      {subtitle && <div style={{ fontSize:11,color:"#6b7280",marginBottom:6 }}>{subtitle}</div>}
      <div style={{ fontSize:12,lineHeight:1.5 }}>{children}</div>
    </div>
  );
}

function PromptNode({ data }) {
  return (
    <Card title="① Prompt" status={data.status} subtitle="natural language → factory">
      <Handle type="source" position={Position.Right} style={{ background: statusColor(data.status) }} />
      <textarea
        value={data.prompt}
        onChange={(e) => data.onPrompt(e.target.value)}
        placeholder={PLACEHOLDER}
        style={{ width:"100%",minHeight:72,border:"1px solid #d1d5db",borderRadius:8,padding:8,fontSize:12,fontFamily:"inherit",resize:"vertical" }}
      />
      <button
        onClick={data.onRun}
        disabled={data.busy}
        style={{ marginTop:8,padding:"8px 14px",borderRadius:8,border:"1px solid #111827",background:data.busy?"#9ca3af":"#111827",color:"#fff",fontWeight:700,fontSize:12,cursor:data.busy?"default":"pointer",width:"100%" }}
      >
        {data.busy ? "Running…" : "Run Pipeline (live)"}
      </button>
      <div style={{ fontSize:10,color:"#6b7280",marginTop:6 }}>POST {API.replace("https://","")} → jobId → poll /status</div>
      {data.jobId && <div style={{ fontSize:11,marginTop:4 }}>job <code>{data.jobId}</code> · {data.progress}%</div>}
      {data.error && <div style={{ marginTop:8,background:"#fef2f2",border:"1px solid #fecaca",borderRadius:8,padding:"8px",color:"#991b1b",fontSize:11 }}>{data.error}</div>}
    </Card>
  );
}
function FactoryNode({ data }) {
  return (
    <Card title="② Factory" status={data.status} subtitle="H1 + shortDesc + dedup">
      <Handle type="target" position={Position.Left} /><Handle type="source" position={Position.Right} />
      <div><b>H1:</b> {data.h1 || "—"}</div>
      <div style={{ color:"#6b7280" }}>{data.shortDesc || "from prompt"}</div>
      <div style={{ marginTop:6 }}><Badge status={data.dedup || "pending"} label={data.dedup==="green"?"dedup ok":data.dedup||"dedup"} /></div>
      {data.detail && <div style={{ marginTop:6,color:"#6b7280",fontSize:11 }}>{data.detail}</div>}
    </Card>
  );
}
function QSNode({ data }) {
  return (
    <Card title="③ QS" status={data.status} subtitle="helm lint + make test-all">
      <Handle type="target" position={Position.Left} /><Handle type="source" position={Position.Right} />
      <div style={{ display:"flex",gap:6,flexWrap:"wrap",marginBottom:6 }}>
        <Badge status={data.helmLint} label={`helm lint ${data.helmLint||"pending"}`} />
        <Badge status={data.testAll} label={`test-all ${data.testAll||"pending"}`} />
      </div>
      <div style={{ border:"1px solid #e5e7eb",borderRadius:8,padding:6,background:"#f9fafb",textAlign:"center",fontSize:11,color:"#6b7280" }}>architecture.svg thumbnail</div>
      <div style={{ marginTop:6,wordBreak:"break-all" }}><a href={data.repo} target="_blank" rel="noreferrer" style={{ color:"#0068b5" }}>{data.repo?.replace("https://","")}</a></div>
      {data.detail && <div style={{ color:"#6b7280",fontSize:11 }}>{data.detail}</div>}
    </Card>
  );
}
function LabNode({ data }) {
  return (
    <Card title="④ Lab" status={data.status} subtitle="N=4 transcribe-cpu + extract + classification + extraction">
      <Handle type="target" position={Position.Left} /><Handle type="source" position={Position.Right} />
      <div style={{ fontSize:11 }}>chart deps · helm lint <Badge status={data.helmLint} label={data.helmLint||"pending"} /></div>
      <div style={{ marginTop:6,fontSize:11,background:"#0f172a",color:"#a7f3d0",borderRadius:8,padding:"8px",whiteSpace:"pre-wrap" }}>{data.deps || "transcribe-cpu → extract → classification → extraction"}</div>
      <div style={{ marginTop:6 }}><a href={data.repo} target="_blank" rel="noreferrer" style={{ color:"#0068b5",fontSize:11 }}>{data.repo?.replace("https://","")}</a></div>
      {data.detail && <div style={{ color:"#6b7280",fontSize:11,marginTop:4 }}>{data.detail}</div>}
    </Card>
  );
}
function OrderableNode({ data }) {
  return (
    <Card title="⑤ Orderable" status={data.status} subtitle="catalog validate + promotion 1→5→25">
      <Handle type="target" position={Position.Left} />
      <div style={{ display:"flex",gap:6 }}><Badge status={data.validate} label="validate" /><span style={{ fontSize:11 }}>{data.validate==="green"?"pass":"pending"}</span></div>
      <div style={{ fontSize:11,marginTop:6 }}>promo 1 → 5 → 25</div>
      {data.liveRoute && <div style={{ marginTop:6 }}><code style={{ fontSize:10,wordBreak:"break-all",background:"#f3f4f6",padding:"4px 6px",borderRadius:6 }}>{data.liveRoute}</code></div>}
      {data.liveRoute && <pre style={{ background:"#0f172a",color:"#e2e8f0",borderRadius:8,padding:8,fontSize:10,overflow:"auto",marginTop:6 }}>curl -k -i {data.liveRoute} {"\n"}  -H "X-Lab-Caller: alice" {"\n"}  -d '{"{\"model\":\"lab-model\"}"}'</pre>}
      <div style={{ fontSize:11,marginTop:6 }}>spend / audit · <a href={data.orderLink} target="_blank" rel="noreferrer" style={{ color:"#0068b5" }}>Launchpad</a></div>
      {data.detail && <div style={{ color:"#6b7280",fontSize:11 }}>{data.detail}</div>}
    </Card>
  );
}

const nodeTypes = { prompt: PromptNode, factory: FactoryNode, qs: QSNode, lab: LabNode, orderable: OrderableNode };

export default function App() {
  const [prompt, setPrompt] = useState(PLACEHOLDER);
  const [jobId, setJobId] = useState("");
  const [progress, setProgress] = useState(0);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [logs, setLogs] = useState([]);
  const [stages, setStages] = useState({ s1:{status:"pending"},s2:{status:"pending"},s3:{status:"pending"},s4:{status:"pending"} });
  const [meta, setMeta] = useState(EXAMPLE);
  const pollRef = useRef(null);

  // Live polling
  const applyStatus = useCallback((d) => {
    const st = d.stages || {};
    const s1 = st.stage1 || {}; const s2 = st.stage2 || {}; const s3 = st.stage3 || {}; const s4 = st.stage4 || {};
    setStages({
      s1:{status:s1.status||"pending", detail:s1.detail||s1.log||""},
      s2:{status:s2.status||"pending", detail:s2.detail||s2.log||""},
      s3:{status:s3.status||"pending", detail:s3.detail||s3.log||""},
      s4:{status:s4.status||"pending", detail:s4.detail||s4.log||""},
    });
    setProgress(d.progress ?? 0);
    if (d.logs) setLogs(d.logs);
    if (d.h1) setMeta((m)=>({
      ...m,
      h1:d.h1||m.h1, shortDesc:d.shortDesc||m.shortDesc,
      qsRepo:d.qsRepo||m.qsRepo, labRepo:d.labRepo||m.labRepo,
      liveRoute:d.liveRoute||m.liveRoute, orderLink:d.orderLink||m.orderLink,
      slug:d.slug||m.slug, orderCurlApi:d.orderCurlApi||m.orderCurlApi,
    }));
    if (d.status==="done") { setBusy(false); clearInterval(pollRef.current); pollRef.current=null; }
  }, []);

  const run = useCallback(async () => {
    setError(""); setBusy(true); setProgress(5);
    if (pollRef.current) clearInterval(pollRef.current);
    // demo fallback: if API unreachable, simulate local progress
    try {
      const r = await fetch(API,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({prompt: prompt || PLACEHOLDER})});
      const data = await r.json();
      if (!r.ok && !data.jobId && !data.id) throw new Error(data.error||`API ${r.status}`);
      const id = data.jobId || data.id;
      if (!id) throw new Error("no jobId");
      setJobId(id);
      applyStatus({ ...data, jobId:id });
      pollRef.current = setInterval(async ()=>{
        try{
          const pr = await fetch(`${API}/${id}/status`);
          if(!pr.ok) return;
          const pj = await pr.json();
          applyStatus({ ...pj, jobId:id });
          if (pj.status==="done") { clearInterval(pollRef.current); pollRef.current=null; }
        }catch{}
      }, 1000);
      setTimeout(()=>{ if(pollRef.current) setBusy(false); }, 20000);
    } catch(e){
      // static demo mode: simulate drift-canary progress 25→100%
      setError(`API offline — demo mode (VPN to rhgaudi for live). ${e.message}`);
      let pct = 0;
      const demoStages = ["pending","running","green"];
      let step = 0;
      pollRef.current = setInterval(()=>{
        pct += 25; if(pct>100) pct=100;
        step = Math.floor(pct/25);
        setProgress(pct);
        setStages({
          s1:{status: step>=1 ? "green":"running", detail: step>=1 ? "factory init --from-prompt done" : "scaffolding…"},
          s2:{status: step>=2 ? "green": step>=1 ? "running":"pending", detail: step>=2 ? "helm lint ✔ make test-all GREEN" : "running tests…"},
          s3:{status: step>=3 ? "green": step>=2 ? "running":"pending", detail: step>=3 ? "port-to-lab + helm lint ✔" : "chart deps…"},
          s4:{status: pct>=100 ? "green": step>=3 ? "running":"pending", detail: pct>=100 ? "catalog validate pass · live Route ready" : "validating…"},
        });
        if(pct>=100){ clearInterval(pollRef.current); pollRef.current=null; setBusy(false); setError(""); }
      }, 900);
    }
  }, [prompt, applyStatus]);

  useEffect(()=>()=>{ if(pollRef.current) clearInterval(pollRef.current); },[]);

  const nodes = useMemo(()=>[
    { id:"prompt", type:"prompt", position:{x:0,y:120}, data:{ prompt, onPrompt:setPrompt, onRun:run, busy, jobId, progress, error }, draggable:true },
    { id:"factory", type:"factory", position:{x:380,y:80}, data:{ status:stages.s1.status, h1:meta.h1, shortDesc:meta.shortDesc, dedup: stages.s1.status==="green"?"green":stages.s1.status, detail:stages.s1.detail } },
    { id:"qs", type:"qs", position:{x:760,y:40}, data:{ status:stages.s2.status, helmLint: stages.s2.status==="green"?"green":stages.s2.status, testAll: stages.s2.status==="green"?"green":stages.s2.status, repo:meta.qsRepo, detail:stages.s2.detail } },
    { id:"lab", type:"lab", position:{x:760,y:340}, data:{ status:stages.s3.status, helmLint: stages.s3.status==="green"?"green":stages.s3.status, repo:meta.labRepo, deps:"transcribe-cpu → extract → classification → extraction", detail:stages.s3.detail } },
    { id:"orderable", type:"orderable", position:{x:1140,y:180}, data:{ status:stages.s4.status, validate: stages.s4.status==="green"?"green":stages.s4.status, liveRoute:meta.liveRoute, orderLink:meta.orderLink, detail:stages.s4.detail } },
  ], [prompt, busy, jobId, progress, error, stages, meta, run]);

  const edges = useMemo(()=>[
    { id:"e1", source:"prompt", target:"factory", animated:true, style:{ stroke: statusColor(stages.s1.status) } },
    { id:"e2", source:"factory", target:"qs", animated: stages.s2.status==="running", style:{ stroke: statusColor(stages.s2.status) } },
    { id:"e3", source:"factory", target:"lab", animated: stages.s3.status==="running", style:{ stroke: statusColor(stages.s3.status) } },
    { id:"e4", source:"qs", target:"orderable", animated:true, style:{ stroke: statusColor(stages.s4.status) } },
    { id:"e5", source:"lab", target:"orderable", animated:true, style:{ stroke: statusColor(stages.s4.status) } },
  ], [stages]);

  const [nodesState, , onNodesChange] = useNodesState(nodes);
  const [edgesState, , onEdgesChange] = useEdgesState(edges);

  // keep nodes/edges in sync with state
  useEffect(()=>{ /* react-flow controlled via nodes prop */ }, [nodes, edges]);

  return (
    <div style={{ width:"100vw",height:"100vh",display:"flex",flexDirection:"column" }}>
      <div style={{ padding:"10px 14px",borderBottom:"1px solid #e5e7eb",display:"flex",justifyContent:"space-between",alignItems:"center",gap:12,background:"#fff" }}>
        <div>
          <div style={{ fontWeight:800,fontSize:15 }}>Praxis Pipeline — Prompt → QS → Lab → Orderable</div>
          <div style={{ fontSize:11,color:"#6b7280" }}>React Flow · {progress}% · {jobId ? `job ${jobId}` : "static demo (drift-canary) — live when VPN to rhgaudi"} · <a href="../pipeline/simple.html" style={{color:"#0068b5"}}>simple.html</a> · <a href="../pipeline/" style={{color:"#0068b5"}}>index.html</a></div>
        </div>
        <div style={{ display:"flex",alignItems:"center",gap:8 }}>
          <div style={{ height:8,width:120,background:"#e5e7eb",borderRadius:999,overflow:"hidden" }}><div style={{ height:"100%",width:`${progress}%`,background: busy?"#d97706":"#16a34a",transition:"width .4s" }} /></div>
          <Badge status={busy?"running":progress>=100?"green":"pending"} label={busy?"RUNNING":progress>=100?"DONE":"IDLE"} />
        </div>
      </div>
      <div style={{ flex:1 }}>
        <ReactFlow nodes={nodes} edges={edges} nodeTypes={nodeTypes} onNodesChange={onNodesChange} onEdgesChange={onEdgesChange} fitView fitViewOptions={{padding:0.2}}>
          <Background gap={16} />
          <Controls />
          <MiniMap />
        </ReactFlow>
      </div>
      {logs.length>0 && <div style={{ maxHeight:140,overflow:"auto",background:"#0f172a",color:"#a7f3d0",padding:"8px 12px",fontSize:11,whiteSpace:"pre-wrap" }}>{logs.join("\n")}</div>}
      <div style={{ padding:"6px 12px",fontSize:11,color:"#6b7280",borderTop:"1px solid #e5e7eb",background:"#f9fafb" }}>
        Local: <code>npm run dev</code> → http://localhost:5173/pipeline-react/ · Build: <code>npm run build</code> → dist/ · API: <code>{API}</code>
      </div>
    </div>
  );
}
