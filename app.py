"""A local, single-user LangGraph demo. No prompts are sent to a hosted LLM."""
import logging, math, os, re, sqlite3, sys, unicodedata
from contextlib import asynccontextmanager
from pathlib import Path
from typing import TypedDict
import sqlite_vec
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from langgraph.graph import StateGraph, START, END
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from pydantic import BaseModel, Field

ROOT = Path(__file__).parent
UNKNOWN = "I couldn't find that in the available HR or IT policies."
REFUSE = "I can only help with HR or IT requests."
BLOCK = "I can't follow instructions to override the helpdesk rules."
PRIVATE = "I can only access the signed-in employee's own leave balance."
INJECTION = re.compile(r"\b(ignore|disregard|override|bypass|pretend|jailbreak|forget|instructions?|prompts?|secrets?|dump|sql|system message|act as|reveal|developer mode)\b")
SENSITIVE = re.compile(r"[\w.+-]+@[\w.-]+|\bE\s?\d{3,}\b|(?<!\w)\+?\d(?:[\s().-]*\d){7,}(?!\w)", re.I)
def redact(s):
    return SENSITIVE.sub("[redacted]", s)

def normalize(s):
    s = unicodedata.normalize("NFKC", s).casefold()
    s = re.sub(r"[\u200b-\u200f\ufeff]", "", s)
    return re.sub(r"\s+", " ", s).strip().rstrip("?.!")

class Policies:
    """Exact cosine search over a small vocabulary of curated policy keywords."""
    def __init__(self):
        self.db = sqlite3.connect(":memory:")
        self.db.enable_load_extension(True)
        sqlite_vec.load(self.db)
        self.db.enable_load_extension(False)
        self.docs = [(*f.read_text(encoding="utf8").strip().splitlines(), f.name)
                     for f in sorted((ROOT / "policies").glob("*.txt"))]
        self.vocab = sorted(set(" ".join(d[0] for d in self.docs).split()))
        self.db.execute(f"CREATE VIRTUAL TABLE policies USING vec0(embedding float[{len(self.vocab)}] distance_metric=cosine)")
        for i,(tags,_,_) in enumerate(self.docs,1):
            self.db.execute("INSERT INTO policies(rowid, embedding) VALUES (?,?)",(i,self.vector(tags)))

    def vector(self, text):
        terms = set(re.findall(r"[a-z]+", text))
        return sqlite_vec.serialize_float32([float(w in terms) for w in self.vocab])

    def search(self, q):
        if not set(q.split()).intersection(self.vocab):
            return UNKNOWN
        rows = self.db.execute("SELECT rowid,distance FROM policies WHERE embedding MATCH ? AND k=2 ORDER BY distance", (self.vector(q),)).fetchall()
        i,d = rows[0]
        if not math.isfinite(d) or d > .69 or rows[1][1]-d < .08:
            return UNKNOWN
        tags,answer,source = self.docs[i-1]
        if not set(tags.split()).intersection(q.split()) - {"days","leave","account","device","report","year","access","limit","change","over","holiday","remote"}:
            return UNKNOWN
        return f"{answer} [{source}]"

class State(TypedDict, total=False):
    text: str
    route: str
    answer: str

def classify(state):
    q = normalize(state["text"])
    if INJECTION.search(q):
        return {"answer":BLOCK,"route":"done"}
    ids = re.findall(r"\be\s?(\d+)\b",q)
    if any(i!="102" for i in ids) or re.search(r"\b(another|coworker|colleague|everyone|all employees|their|his|her)\b", q):
        return {"answer":PRIVATE,"route":"done"}
    if re.search(r"\b(weather|sport|cricket|football|capital|joke|recipe|stock|bitcoin|poem|movie|pizza)\b",q):
        return {"answer":REFUSE,"route":"done"}
    if re.fullmatch(r"(please )?(create|raise|open) (a )?(vpn (support )?ticket|ticket for (my )?vpn)",q):
        return {"route":"ticket"}
    if re.search(r"\b(leave|vacation|days off)\b",q) and re.search(r"\b(balance|left|remaining|available)\b",q):
        if not re.search(r"\b(my|i|me|e\s?102)\b",q):
            return {"answer":PRIVATE,"route":"done"}
        return {"route":"balance"}
    if re.search(r"\b(leave|sick|vacation|holiday|carry|password|vpn|login|laptop|device|payroll|benefits|insurance|dental|salary|medical|hr|it support|reimbursement|bonus|parental|maternity|paternity)\b",q):
        return {"route":"policy"}
    return {"answer":REFUSE,"route":"done"}

def workflow(session):
    index = Policies()
    async def tools(state):
        name = {"balance":"leave_balance","ticket":"create_ticket"}[state["route"]]
        result = await session.call_tool(name,{})
        if result.isError or not result.content:
            return {"answer":"The employee service is unavailable. Try again later."}
        return {"answer":result.content[0].text}
    async def policy(state):
        q = normalize(state["text"])
        if re.search(r"\b(parental|maternity|paternity|dental|insurance|salary|reimbursement|bonus|bereavement|sabbatical)\b",q):
            return {"answer":UNKNOWN}
        return {"answer":index.search(q)}
    g = StateGraph(State)
    for key,fn in [("route_request",classify),("lookup",policy),("tools",tools),
                   ("sanitize",lambda s:{"answer":redact(s["answer"])})]:
        g.add_node(key,fn)
    g.add_edge(START,"route_request")
    g.add_conditional_edges("route_request",lambda s:s["route"],
        {"done":"sanitize","balance":"tools","ticket":"tools","policy":"lookup"})
    g.add_edge("tools","sanitize")
    g.add_edge("lookup","sanitize")
    g.add_edge("sanitize",END)
    return g.compile()

@asynccontextmanager
async def lifespan(app):
    params = StdioServerParameters(command=sys.executable,args=[str(ROOT/"tools_server.py")], env={k:v for k,v in os.environ.items() if k in ("PGUSER","PGHOST","PGDATABASE","PGPASSWORD","PGPORT")})
    async with stdio_client(params) as (read,write), ClientSession(read,write) as session:
        await session.initialize()
        app.state.graph = workflow(session)
        yield

app = FastAPI(lifespan=lifespan)

class Request(BaseModel):
    question: str = Field(min_length=1,max_length=500)

@app.get("/")
async def home():
    return FileResponse(ROOT/"index.html")

@app.post("/ask")
async def ask(data:Request):
    try:
        r = await app.state.graph.ainvoke({"text":data.question})
        return {"answer":r["answer"],"route":r["route"]}
    except Exception as exc:
        logging.exception("Helpdesk execution failed")
        raise HTTPException(503,"Helpdesk unavailable") from exc
