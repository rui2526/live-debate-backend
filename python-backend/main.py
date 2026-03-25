from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import FastAPI, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

BASE_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = BASE_DIR.parent
LIVE_DATA_DIR = PROJECT_ROOT / "Live-main" / "data"
LOCAL_DATA_DIR = BASE_DIR / "data"
DATA_DIR = LIVE_DATA_DIR if LIVE_DATA_DIR.exists() else LOCAL_DATA_DIR
DATA_DIR.mkdir(parents=True, exist_ok=True)

def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()

def now_ts() -> int:
    return int(datetime.now(timezone.utc).timestamp() * 1000)

DEFAULT_STREAM_ID = "stream-demo-001"
DEFAULT_STREAM = {
    "id": DEFAULT_STREAM_ID,
    "name": "默认演示直播流",
    "title": "默认演示直播流",
    "url": "http://122.51.0.184:8080/demo/live.m3u8",
    "streamUrl": "http://122.51.0.184:8080/demo/live.m3u8",
    "type": "hls",
    "description": "用于演示的默认直播流",
    "enabled": True,
    "status": "idle",
    "createdAt": now_iso(),
    "updatedAt": now_iso(),
}
DEFAULT_DEBATE = {
    "title": "如果有一个能一键消除痛苦的按钮，你会按吗？",
    "description": "这是一个关于痛苦、成长与人性选择的深度辩论",
    "leftPosition": "会按",
    "rightPosition": "不会按",
    "leftSide": "会按",
    "rightSide": "不会按",
    "streamId": DEFAULT_STREAM_ID,
    "updatedAt": now_iso(),
}
DEFAULT_FILES: Dict[str, Any] = {
    "debate.json": DEFAULT_DEBATE,
    "live-schedule.json": {"scheduledStartTime": None, "scheduledEndTime": None, "streamId": DEFAULT_STREAM_ID, "debateId": "debate-demo-001", "isScheduled": False},
    "statistics.json": {"totalVotes": 0, "totalUsers": 1, "dailyStats": []},
    "streams.json": [DEFAULT_STREAM],
    "users.json": [{"id": "demo-user-001", "nickName": "演示用户", "avatarUrl": "https://dummyimage.com/120x120/409eff/ffffff&text=U", "createdAt": now_iso(), "updatedAt": now_iso(), "totalVotes": 0, "joinedDebates": 1, "status": "active"}],
    "comments.json": [],
    "ai-content.json": [],
    "live-state.json": {"isLive": False, "streamId": DEFAULT_STREAM_ID, "streamUrl": DEFAULT_STREAM["url"], "liveId": None, "startTime": None, "stopTime": None},
    "ai-state.json": {"status": "stopped", "streamId": DEFAULT_STREAM_ID, "sessionId": None, "settings": {}, "updatedAt": None},
    "user-votes.json": [],
    "judges.json": {},
    "debate-flow.json": {},
}

class JsonStore:
    def __init__(self, data_dir: Path):
        self.data_dir = data_dir
    def path(self, name: str) -> Path:
        return self.data_dir / name
    def read(self, name: str) -> Any:
        path = self.path(name)
        default_value = DEFAULT_FILES.get(name)
        if not path.exists():
            path.write_text(json.dumps(default_value, ensure_ascii=False, indent=2), encoding="utf-8")
            return default_value
        text = path.read_text(encoding="utf-8").strip()
        if not text:
            path.write_text(json.dumps(default_value, ensure_ascii=False, indent=2), encoding="utf-8")
            return default_value
        try:
            return json.loads(text)
        except Exception:
            path.write_text(json.dumps(default_value, ensure_ascii=False, indent=2), encoding="utf-8")
            return default_value
    def write(self, name: str, data: Any) -> Any:
        self.path(name).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        return data

store = JsonStore(DATA_DIR)
for filename, default_value in DEFAULT_FILES.items():
    p = DATA_DIR / filename
    if not p.exists():
        p.write_text(json.dumps(default_value, ensure_ascii=False, indent=2), encoding="utf-8")

app = FastAPI(title="Live Debate Python Backend", version="1.0.0")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_credentials=False, allow_methods=["*"], allow_headers=["*"])

def ok(data: Any = None, message: str = "success") -> Dict[str, Any]:
    return {"code": 0, "message": message, "data": {} if data is None else data}

def err(code: int, message: str, data: Any = None) -> Dict[str, Any]:
    return {"code": code, "message": message, "data": {} if data is None else data}

@app.exception_handler(HTTPException)
async def http_exception_handler(_: Request, exc: HTTPException):
    detail = exc.detail if isinstance(exc.detail, str) else "请求失败"
    return JSONResponse(status_code=exc.status_code, content=err(exc.status_code, detail))

@app.exception_handler(Exception)
async def generic_exception_handler(_: Request, exc: Exception):
    return JSONResponse(status_code=500, content=err(500, f"服务器内部错误: {str(exc)}"))

class WSManager:
    def __init__(self) -> None:
        self.clients: List[WebSocket] = []
    async def connect(self, ws: WebSocket) -> None:
        await ws.accept()
        self.clients.append(ws)
        await ws.send_json({"type": "connected", "message": "WebSocket 连接成功", "timestamp": now_ts()})
    def disconnect(self, ws: WebSocket) -> None:
        if ws in self.clients:
            self.clients.remove(ws)
    async def broadcast(self, payload: Dict[str, Any]) -> None:
        dead: List[WebSocket] = []
        for client in self.clients:
            try:
                await client.send_json(payload)
            except Exception:
                dead.append(client)
        for client in dead:
            self.disconnect(client)

ws_manager = WSManager()

def ensure_streams() -> List[Dict[str, Any]]:
    streams = store.read("streams.json")
    if not isinstance(streams, list) or len(streams) == 0:
        streams = [DEFAULT_STREAM.copy()]
        store.write("streams.json", streams)
    changed = False
    repaired = []
    for idx, stream in enumerate(streams):
        item = stream if isinstance(stream, dict) else {}
        if not item.get("id"):
            item["id"] = f"stream-{uuid.uuid4().hex[:8]}" if idx > 0 else DEFAULT_STREAM_ID
            changed = True
        if not item.get("name") and item.get("title"):
            item["name"] = item["title"]; changed = True
        if not item.get("title") and item.get("name"):
            item["title"] = item["name"]; changed = True
        if not item.get("name"):
            item["name"] = f"演示直播流{idx + 1}"; item["title"] = item["name"]; changed = True
        if not item.get("url") and item.get("streamUrl"):
            item["url"] = item["streamUrl"]; changed = True
        if not item.get("streamUrl") and item.get("url"):
            item["streamUrl"] = item["url"]; changed = True
        if not item.get("url"):
            item["url"] = DEFAULT_STREAM["url"]; item["streamUrl"] = DEFAULT_STREAM["url"]; changed = True
        if "enabled" not in item:
            item["enabled"] = True if idx == 0 else False; changed = True
        item.setdefault("type", "hls")
        item.setdefault("description", "")
        item.setdefault("status", "idle")
        item.setdefault("createdAt", now_iso())
        item["updatedAt"] = now_iso()
        repaired.append(item)
    if changed:
        store.write("streams.json", repaired)
    return repaired

def ensure_debate(stream_id: Optional[str] = None) -> Dict[str, Any]:
    debate = store.read("debate.json")
    if not isinstance(debate, dict):
        debate = DEFAULT_DEBATE.copy()
    if not debate.get("title"):
        debate["title"] = DEFAULT_DEBATE["title"]
    if not debate.get("description"):
        debate["description"] = DEFAULT_DEBATE["description"]
    if not debate.get("leftPosition"):
        debate["leftPosition"] = DEFAULT_DEBATE["leftPosition"]
    if not debate.get("rightPosition"):
        debate["rightPosition"] = DEFAULT_DEBATE["rightPosition"]
    debate["leftSide"] = debate.get("leftPosition")
    debate["rightSide"] = debate.get("rightPosition")
    debate["streamId"] = stream_id or debate.get("streamId") or DEFAULT_STREAM_ID
    store.write("debate.json", debate)
    return debate

def ensure_users() -> List[Dict[str, Any]]:
    users = store.read("users.json")
    if not isinstance(users, list) or len(users) == 0:
        users = DEFAULT_FILES["users.json"]
        store.write("users.json", users)
    return users

def ensure_live_state() -> Dict[str, Any]:
    state = store.read("live-state.json")
    active = next((s for s in ensure_streams() if s.get("enabled")), ensure_streams()[0])
    if not isinstance(state, dict):
        state = DEFAULT_FILES["live-state.json"].copy()
    state["isLive"] = bool(state.get("isLive", False))
    state["streamId"] = state.get("streamId") or active["id"]
    state["streamUrl"] = state.get("streamUrl") or active["url"]
    store.write("live-state.json", state)
    return state

def ensure_ai_state() -> Dict[str, Any]:
    state = store.read("ai-state.json")
    if not isinstance(state, dict):
        state = DEFAULT_FILES["ai-state.json"].copy()
        store.write("ai-state.json", state)
    return state

def get_stream_by_id(stream_id: str) -> Optional[Dict[str, Any]]:
    return next((s for s in ensure_streams() if s["id"] == stream_id), None)

def get_active_stream() -> Dict[str, Any]:
    streams = ensure_streams()
    return next((s for s in streams if s.get("enabled")), streams[0])

def get_user_votes() -> List[Dict[str, Any]]:
    v = store.read("user-votes.json")
    return v if isinstance(v, list) else []

def save_user_votes(items: List[Dict[str, Any]]) -> None:
    store.write("user-votes.json", items)

def get_comments() -> List[Dict[str, Any]]:
    v = store.read("comments.json")
    return v if isinstance(v, list) else []

def save_comments(items: List[Dict[str, Any]]) -> None:
    store.write("comments.json", items)

def get_ai_contents() -> List[Dict[str, Any]]:
    v = store.read("ai-content.json")
    return v if isinstance(v, list) else []

def save_ai_contents(items: List[Dict[str, Any]]) -> None:
    store.write("ai-content.json", items)

def get_statistics() -> Dict[str, Any]:
    s = store.read("statistics.json")
    if not isinstance(s, dict):
        s = DEFAULT_FILES["statistics.json"].copy()
        store.write("statistics.json", s)
    return s

def save_statistics(stats: Dict[str, Any]) -> None:
    store.write("statistics.json", stats)

def get_stream_vote_totals(stream_id: Optional[str]) -> Dict[str, int]:
    left, right = 0, 0
    for item in get_user_votes():
        if stream_id and item.get("streamId") != stream_id:
            continue
        if item.get("position") == "left":
            left += int(item.get("votes", 0))
        elif item.get("position") == "right":
            right += int(item.get("votes", 0))
    return {"leftVotes": left, "rightVotes": right}

def get_dashboard_data(stream_id: Optional[str] = None) -> Dict[str, Any]:
    users = ensure_users()
    debate = ensure_debate(stream_id)
    live_state = ensure_live_state()
    ai_state = ensure_ai_state()
    active_stream = get_stream_by_id(stream_id) if stream_id else get_active_stream()
    use_stream_id = stream_id or live_state.get("streamId") or active_stream["id"]
    totals = get_stream_vote_totals(use_stream_id)
    total_votes = totals["leftVotes"] + totals["rightVotes"]
    left_pct = round(totals["leftVotes"] * 100 / total_votes) if total_votes else 50
    right_pct = 100 - left_pct if total_votes else 50
    live_duration = 0
    if live_state.get("isLive") and live_state.get("startTime"):
        try:
            start_dt = datetime.fromisoformat(live_state["startTime"].replace("Z", "+00:00"))
            live_duration = int((datetime.now(timezone.utc) - start_dt).total_seconds())
        except Exception:
            live_duration = 0
    return {
        "totalUsers": len(users),
        "activeUsers": len(ws_manager.clients),
        "isLive": bool(live_state.get("isLive")),
        "liveStreamUrl": live_state.get("streamUrl"),
        "streamId": use_stream_id,
        "activeStreamUrl": active_stream.get("url"),
        "activeStreamId": active_stream.get("id"),
        "activeStreamName": active_stream.get("name"),
        "currentStreamId": active_stream.get("id"),
        "currentStreamName": active_stream.get("name"),
        "currentStreamUrl": active_stream.get("url"),
        "totalVotes": total_votes,
        "leftVotes": totals["leftVotes"],
        "rightVotes": totals["rightVotes"],
        "leftPercentage": left_pct,
        "rightPercentage": right_pct,
        "totalComments": len(get_comments()),
        "totalLikes": sum(int(x.get("likes", 0)) for x in get_ai_contents()),
        "aiStatus": ai_state.get("status", "stopped"),
        "debateTopic": {"title": debate.get("title"), "leftSide": debate.get("leftPosition"), "rightSide": debate.get("rightPosition"), "description": debate.get("description")},
        "liveStartTime": live_state.get("startTime"),
        "liveDuration": live_duration,
    }

def stream_play_urls(stream: Dict[str, Any]) -> Dict[str, Optional[str]]:
    url = stream.get("url", "")
    stream_name = stream.get("id", "stream")
    public_ip = "122.51.0.184"
    if stream.get("type") == "rtmp":
        return {"hls": f"http://{public_ip}:8080/live/{stream_name}.m3u8", "flv": f"http://{public_ip}:8080/live/{stream_name}.flv", "rtmp": url}
    if stream.get("type") == "flv":
        return {"hls": f"http://{public_ip}:8080/live/{stream_name}.m3u8", "flv": url, "rtmp": None}
    return {"hls": url, "flv": None, "rtmp": None}

class StreamCreate(BaseModel):
    name: str
    url: str
    type: str = Field(default="hls")
    description: str = ""
    enabled: bool = True

class StreamUpdate(BaseModel):
    name: Optional[str] = None
    url: Optional[str] = None
    type: Optional[str] = None
    description: Optional[str] = None
    enabled: Optional[bool] = None

class LiveStartRequest(BaseModel):
    streamId: str
    autoStartAI: bool = False
    notifyUsers: bool = True

class LiveStopRequest(BaseModel):
    streamId: str
    saveStatistics: bool = True
    notifyUsers: bool = True

class UpdateVotesRequest(BaseModel):
    action: str = "set"
    leftVotes: int = 0
    rightVotes: int = 0
    reason: str = ""
    notifyUsers: bool = True
    streamId: Optional[str] = None

class ResetVotesRequest(BaseModel):
    resetTo: Dict[str, int] = Field(default_factory=lambda: {"leftVotes": 0, "rightVotes": 0})
    saveBackup: bool = True
    notifyUsers: bool = True
    streamId: Optional[str] = None

class AIStartRequest(BaseModel):
    settings: Dict[str, Any] = Field(default_factory=dict)
    streamId: Optional[str] = None
    notifyUsers: bool = True

class AIStopRequest(BaseModel):
    saveHistory: bool = True
    notifyUsers: bool = True
    streamId: Optional[str] = None

class AIToggleRequest(BaseModel):
    action: str
    notifyUsers: bool = True

class UserVoteRequest(BaseModel):
    userId: Optional[str] = None
    user_id: Optional[str] = None
    streamId: Optional[str] = None
    stream_id: Optional[str] = None
    position: Optional[str] = None
    side: Optional[str] = None
    votes: int = 1
    request: Optional[Dict[str, Any]] = None

class CommentCreateRequest(BaseModel):
    userId: Optional[str] = None
    contentId: Optional[str] = None
    streamId: Optional[str] = None
    text: str

class LikeRequest(BaseModel):
    contentId: str
    userId: Optional[str] = None

class DebateUpdateRequest(BaseModel):
    title: Optional[str] = None
    description: Optional[str] = None
    leftPosition: Optional[str] = None
    rightPosition: Optional[str] = None

class JudgesSaveRequest(BaseModel):
    stream_id: str
    judges: List[Dict[str, Any]] = Field(default_factory=list)

class DebateFlowSaveRequest(BaseModel):
    stream_id: str
    config: Dict[str, Any] = Field(default_factory=dict)

class DebateFlowControlRequest(BaseModel):
    stream_id: str
    action: str

async def broadcast_live_status() -> None:
    await ws_manager.broadcast({"type": "liveStatus", "data": ensure_live_state(), "timestamp": now_ts()})

async def broadcast_votes(stream_id: Optional[str]) -> None:
    dashboard = get_dashboard_data(stream_id)
    await ws_manager.broadcast({"type": "votes-updated", "data": {"streamId": dashboard.get("streamId") or stream_id, "leftVotes": dashboard["leftVotes"], "rightVotes": dashboard["rightVotes"], "totalVotes": dashboard["totalVotes"], "leftPercentage": dashboard["leftPercentage"], "rightPercentage": dashboard["rightPercentage"]}, "timestamp": now_ts()})

async def broadcast_ai_status() -> None:
    await ws_manager.broadcast({"type": "aiStatus", "data": ensure_ai_state(), "timestamp": now_ts()})

async def broadcast_debate() -> None:
    await ws_manager.broadcast({"type": "debate-updated", "data": ensure_debate(), "timestamp": now_ts()})

@app.get("/")
def root() -> Dict[str, Any]:
    return ok({"service": "python-backend", "dataDir": str(DATA_DIR), "health": "/health", "docs": "/docs"}, "Python 后端运行中")

@app.get("/health")
def health() -> Dict[str, Any]:
    ensure_streams(); ensure_debate(); ensure_users(); ensure_live_state()
    return ok({"status": "ok", "dataDir": str(DATA_DIR)}, "服务正常")

@app.websocket("/ws")
async def websocket_endpoint(ws: WebSocket) -> None:
    await ws_manager.connect(ws)
    try:
        while True:
            await ws.receive_text()
    except WebSocketDisconnect:
        ws_manager.disconnect(ws)

@app.get("/api/admin/debate")
@app.get("/api/v1/admin/debate")
@app.get("/api/v1/admin/debates")
def get_admin_debate() -> Dict[str, Any]:
    return ok(ensure_debate())

@app.put("/api/admin/debate")
@app.put("/api/v1/admin/debate")
@app.put("/api/v1/admin/debates/current")
async def update_admin_debate(payload: DebateUpdateRequest) -> Dict[str, Any]:
    debate = ensure_debate()
    for k, v in payload.model_dump().items():
        if v is not None: debate[k] = v
    debate["leftSide"] = debate.get("leftPosition"); debate["rightSide"] = debate.get("rightPosition"); debate["updatedAt"] = now_iso()
    store.write("debate.json", debate)
    await broadcast_debate()
    return ok(debate, "辩题更新成功")

@app.get("/api/admin/streams/{stream_id}/debate")
@app.get("/api/v1/admin/streams/{stream_id}/debate")
def get_stream_debate(stream_id: str) -> Dict[str, Any]:
    if not get_stream_by_id(stream_id):
        raise HTTPException(status_code=404, detail="直播流不存在")
    debate = ensure_debate(stream_id); debate["streamId"] = stream_id
    return ok(debate, "获取辩题成功")

@app.put("/api/admin/streams/{stream_id}/debate")
@app.put("/api/v1/admin/streams/{stream_id}/debate")
async def update_stream_debate(stream_id: str, payload: DebateUpdateRequest) -> Dict[str, Any]:
    if not get_stream_by_id(stream_id):
        raise HTTPException(status_code=404, detail="直播流不存在")
    debate = ensure_debate(stream_id)
    for k, v in payload.model_dump().items():
        if v is not None: debate[k] = v
    debate["streamId"] = stream_id; debate["leftSide"] = debate.get("leftPosition"); debate["rightSide"] = debate.get("rightPosition"); debate["updatedAt"] = now_iso()
    store.write("debate.json", debate)
    await broadcast_debate()
    return ok(debate, "辩题更新成功")

@app.get("/api/debate-topic")
@app.get("/api/v1/debate-topic")
def get_debate_topic(stream_id: Optional[str] = Query(default=None)) -> Dict[str, Any]:
    debate = ensure_debate(stream_id)
    return ok({"streamId": stream_id or debate.get("streamId") or DEFAULT_STREAM_ID, "title": debate.get("title"), "description": debate.get("description"), "leftPosition": debate.get("leftPosition"), "rightPosition": debate.get("rightPosition"), "leftSide": debate.get("leftPosition"), "rightSide": debate.get("rightPosition")})

@app.get("/api/admin/dashboard")
@app.get("/api/v1/admin/dashboard")
def admin_dashboard(stream_id: Optional[str] = Query(default=None)) -> Dict[str, Any]:
    return ok(get_dashboard_data(stream_id))

@app.get("/api/admin/live/status")
def admin_live_status() -> Dict[str, Any]:
    dashboard = get_dashboard_data(ensure_live_state().get("streamId"))
    return ok({"isLive": dashboard["isLive"], "streamId": dashboard["streamId"], "streamUrl": dashboard["liveStreamUrl"] or dashboard["activeStreamUrl"], "liveStartTime": dashboard["liveStartTime"], "liveDuration": dashboard["liveDuration"], "aiStatus": dashboard["aiStatus"]})

@app.get("/api/admin/users")
@app.get("/api/v1/admin/users")
def admin_users(page: int = 1, pageSize: int = 20) -> Dict[str, Any]:
    data = [{"id": u["id"], "nickname": u.get("nickName", "微信用户"), "avatar": u.get("avatarUrl"), "status": u.get("status", "active"), "statistics": {"totalVotes": u.get("totalVotes", 0), "totalComments": 0, "totalLikes": 0, "currentPosition": "neutral"}, "joinTime": u.get("createdAt", now_iso())} for u in ensure_users()]
    start = (page - 1) * pageSize; end = start + pageSize
    return ok({"list": data[start:end], "users": data[start:end], "total": len(data), "page": page, "pageSize": pageSize})

@app.get("/api/admin/miniprogram/users")
def admin_miniprogram_users(page: int = 1, pageSize: int = 20, status: str = "all", orderBy: str = "joinTime") -> Dict[str, Any]:
    items = []
    for u in ensure_users():
        items.append({"userId": u["id"], "nickname": u.get("nickName", "微信用户"), "avatar": u.get("avatarUrl"), "status": "online" if status in ["all", "online"] else status, "lastActiveTime": u.get("updatedAt", now_iso()), "statistics": {"totalVotes": u.get("totalVotes", 0), "totalComments": 0, "totalLikes": 0, "currentPosition": "neutral"}, "joinTime": u.get("createdAt", now_iso())})
    if orderBy == "votes":
        items.sort(key=lambda x: x["statistics"]["totalVotes"], reverse=True)
    else:
        items.sort(key=lambda x: x["joinTime"], reverse=True)
    start = (page - 1) * pageSize; end = start + pageSize
    return ok({"total": len(items), "page": page, "pageSize": pageSize, "users": items[start:end], "list": items[start:end]})

@app.get("/api/admin/streams")
@app.get("/api/v1/admin/streams")
def list_streams() -> Dict[str, Any]:
    live_state = ensure_live_state()
    items = []
    for stream in ensure_streams():
        items.append({**stream, "title": stream.get("title") or stream.get("name"), "name": stream.get("name") or stream.get("title"), "streamUrl": stream.get("url"), "playUrls": stream_play_urls(stream), "liveStatus": {"isLive": live_state.get("isLive") and live_state.get("streamId") == stream["id"], "liveId": live_state.get("liveId") if live_state.get("streamId") == stream["id"] else None, "startTime": live_state.get("startTime") if live_state.get("streamId") == stream["id"] else None, "stopTime": live_state.get("stopTime") if live_state.get("streamId") == stream["id"] else None, "streamUrl": stream.get("url")}})
    current = next((x for x in items if x.get("enabled")), items[0])
    return ok({"streams": items, "list": items, "total": len(items), "currentStreamId": current["id"], "currentStream": current, "defaultStreamId": current["id"]}, "获取直播流成功")

@app.post("/api/admin/streams")
@app.post("/api/v1/admin/streams")
def create_stream(payload: StreamCreate) -> Dict[str, Any]:
    if payload.type not in {"hls", "rtmp", "flv"}:
        raise HTTPException(status_code=400, detail="type 必须是 hls / rtmp / flv")
    streams = ensure_streams()
    new_stream = {"id": f"stream-{uuid.uuid4().hex[:8]}", "name": payload.name, "title": payload.name, "url": payload.url, "streamUrl": payload.url, "type": payload.type, "description": payload.description, "enabled": payload.enabled, "status": "idle", "createdAt": now_iso(), "updatedAt": now_iso()}
    if payload.enabled:
        for s in streams: s["enabled"] = False
    streams.append(new_stream); store.write("streams.json", streams)
    return ok(new_stream, "直播流添加成功")

@app.put("/api/admin/streams/{stream_id}")
@app.put("/api/v1/admin/streams/{stream_id}")
def update_stream(stream_id: str, payload: StreamUpdate) -> Dict[str, Any]:
    streams = ensure_streams()
    for i, stream in enumerate(streams):
        if stream["id"] == stream_id:
            updates = {k: v for k, v in payload.model_dump().items() if v is not None}
            if "name" in updates: updates["title"] = updates["name"]
            if "url" in updates: updates["streamUrl"] = updates["url"]
            stream.update(updates)
            if updates.get("enabled") is True:
                for s in streams: s["enabled"] = False
                stream["enabled"] = True
            stream["updatedAt"] = now_iso(); streams[i] = stream; store.write("streams.json", streams)
            live_state = ensure_live_state()
            if live_state.get("streamId") == stream_id:
                live_state["streamUrl"] = stream.get("url"); store.write("live-state.json", live_state)
            return ok(stream, "直播流更新成功")
    raise HTTPException(status_code=404, detail="直播流不存在")

@app.delete("/api/admin/streams/{stream_id}")
@app.delete("/api/v1/admin/streams/{stream_id}")
def delete_stream(stream_id: str) -> Dict[str, Any]:
    streams = ensure_streams()
    if len(streams) <= 1:
        raise HTTPException(status_code=400, detail="至少保留一个直播流用于演示")
    stream = next((s for s in streams if s["id"] == stream_id), None)
    if not stream:
        raise HTTPException(status_code=404, detail="直播流不存在")
    streams = [s for s in streams if s["id"] != stream_id]
    if not any(s.get("enabled") for s in streams):
        streams[0]["enabled"] = True
    store.write("streams.json", streams)
    return ok({"id": stream_id, "name": stream.get("name")}, "直播流删除成功")

@app.get("/api/admin/rtmp/urls")
def get_rtmp_urls(room_name: str) -> Dict[str, Any]:
    public_ip = "122.51.0.184"
    return ok({"roomName": room_name, "rtmpUrl": f"rtmp://{public_ip}:1935/live/{room_name}", "hlsUrl": f"http://{public_ip}:8080/live/{room_name}.m3u8", "flvUrl": f"http://{public_ip}:8080/live/{room_name}.flv"})

@app.post("/api/admin/live/start")
@app.post("/api/v1/admin/live/start")
async def live_start(payload: LiveStartRequest) -> Dict[str, Any]:
    stream = get_stream_by_id(payload.streamId)
    if not stream:
        raise HTTPException(status_code=404, detail="直播流不存在")
    state = ensure_live_state()
    state.update({"isLive": True, "streamId": stream["id"], "streamUrl": stream["url"], "liveId": f"live-{uuid.uuid4().hex[:8]}", "startTime": now_iso(), "stopTime": None})
    store.write("live-state.json", state)
    if payload.autoStartAI:
        ai = ensure_ai_state()
        ai.update({"status": "running", "streamId": stream["id"], "sessionId": f"ai-{uuid.uuid4().hex[:8]}", "updatedAt": now_iso()})
        store.write("ai-state.json", ai)
        await broadcast_ai_status()
    await broadcast_live_status()
    return ok(state, "直播已开始")

@app.post("/api/admin/live/stop")
@app.post("/api/v1/admin/live/stop")
async def live_stop(payload: LiveStopRequest) -> Dict[str, Any]:
    state = ensure_live_state(); state.update({"isLive": False, "stopTime": now_iso()}); store.write("live-state.json", state)
    await broadcast_live_status()
    return ok(state, "直播已停止")

@app.post("/api/live/control")
def live_control(payload: Dict[str, Any]) -> Dict[str, Any]:
    return ok(payload, "直播控制命令已收到")

@app.post("/api/admin/live/update-votes")
@app.post("/api/v1/admin/live/update-votes")
async def live_update_votes(payload: UpdateVotesRequest) -> Dict[str, Any]:
    stream_id = payload.streamId or ensure_live_state().get("streamId") or get_active_stream()["id"]
    current = get_stream_vote_totals(stream_id)
    target_left, target_right = payload.leftVotes, payload.rightVotes
    if payload.action == "add":
        target_left += current["leftVotes"]; target_right += current["rightVotes"]
    elif payload.action == "reset":
        target_left, target_right = 0, 0
    votes = [v for v in get_user_votes() if not (v.get("streamId") == stream_id and v.get("source") == "admin-adjust")]
    votes.extend([
        {"id": f"vote-{uuid.uuid4().hex[:8]}", "userId": "admin-adjust-left", "streamId": stream_id, "position": "left", "votes": target_left, "source": "admin-adjust", "createdAt": now_iso()},
        {"id": f"vote-{uuid.uuid4().hex[:8]}", "userId": "admin-adjust-right", "streamId": stream_id, "position": "right", "votes": target_right, "source": "admin-adjust", "createdAt": now_iso()},
    ])
    save_user_votes(votes)
    stats = get_statistics(); stats["totalVotes"] = target_left + target_right; save_statistics(stats)
    await broadcast_votes(stream_id)
    return ok({"streamId": stream_id, "leftVotes": target_left, "rightVotes": target_right}, "票数更新成功")

@app.post("/api/admin/live/reset-votes")
@app.post("/api/v1/admin/live/reset-votes")
async def live_reset_votes(payload: ResetVotesRequest) -> Dict[str, Any]:
    stream_id = payload.streamId or ensure_live_state().get("streamId") or get_active_stream()["id"]
    target = payload.resetTo or {"leftVotes": 0, "rightVotes": 0}
    return await live_update_votes(UpdateVotesRequest(action="set", leftVotes=int(target.get("leftVotes", 0)), rightVotes=int(target.get("rightVotes", 0)), streamId=stream_id, reason="reset"))

@app.post("/api/admin/ai/start")
@app.post("/api/v1/admin/ai/start")
async def ai_start(payload: AIStartRequest) -> Dict[str, Any]:
    ai = ensure_ai_state()
    ai.update({"status": "running", "streamId": payload.streamId or ensure_live_state().get("streamId"), "sessionId": f"ai-{uuid.uuid4().hex[:8]}", "settings": payload.settings, "updatedAt": now_iso()})
    store.write("ai-state.json", ai)
    await broadcast_ai_status()
    return ok(ai, "AI 已启动")

@app.post("/api/admin/ai/stop")
@app.post("/api/v1/admin/ai/stop")
async def ai_stop(payload: AIStopRequest) -> Dict[str, Any]:
    ai = ensure_ai_state(); ai.update({"status": "stopped", "updatedAt": now_iso()}); store.write("ai-state.json", ai)
    await broadcast_ai_status()
    return ok(ai, "AI 已停止")

@app.post("/api/admin/ai/toggle")
@app.post("/api/v1/admin/ai/toggle")
async def ai_toggle(payload: AIToggleRequest) -> Dict[str, Any]:
    ai = ensure_ai_state(); ai["status"] = "paused" if payload.action == "pause" else "running"; ai["updatedAt"] = now_iso(); store.write("ai-state.json", ai)
    await broadcast_ai_status()
    return ok(ai, "AI 状态已更新")

@app.get("/api/ai-content")
@app.get("/api/v1/ai-content")
def list_ai_content(stream_id: Optional[str] = Query(default=None)) -> Dict[str, Any]:
    items = get_ai_contents()
    if stream_id:
        items = [x for x in items if x.get("streamId") == stream_id]
    return ok(items)

@app.get("/api/admin/ai-content")
@app.get("/api/admin/ai-content/list")
@app.get("/api/v1/admin/ai-content/list")
def admin_ai_content_list(stream_id: Optional[str] = Query(default=None), page: int = 1, pageSize: int = 20) -> Dict[str, Any]:
    items = get_ai_contents()
    if stream_id:
        items = [x for x in items if x.get("streamId") == stream_id]
    items.sort(key=lambda x: x.get("createdAt", ""), reverse=True)
    start = (page - 1) * pageSize; end = start + pageSize
    return ok({"list": items[start:end], "total": len(items), "page": page, "pageSize": pageSize})

@app.delete("/api/admin/ai/content/{content_id}")
def delete_ai_content(content_id: str) -> Dict[str, Any]:
    items = [x for x in get_ai_contents() if x.get("id") != content_id]
    save_ai_contents(items)
    return ok({"id": content_id}, "AI 内容已删除")

@app.get("/api/admin/ai-content/{content_id}/comments")
@app.get("/api/v1/admin/ai-content/{content_id}/comments")
def get_ai_comments(content_id: str) -> Dict[str, Any]:
    comments = [x for x in get_comments() if x.get("contentId") == content_id]
    return ok({"list": comments, "total": len(comments)})

@app.delete("/api/admin/ai-content/{content_id}/comments/{comment_id}")
@app.delete("/api/v1/admin/ai-content/{content_id}/comments/{comment_id}")
def delete_ai_comment(content_id: str, comment_id: str) -> Dict[str, Any]:
    comments = [x for x in get_comments() if x.get("id") != comment_id]
    save_comments(comments)
    return ok({"contentId": content_id, "commentId": comment_id}, "评论已删除")

@app.get("/api/votes")
@app.get("/api/v1/votes")
def get_votes(stream_id: Optional[str] = Query(default=None)) -> Dict[str, Any]:
    stream_id = stream_id or ensure_live_state().get("streamId") or get_active_stream()["id"]
    totals = get_stream_vote_totals(stream_id)
    return ok({"streamId": stream_id, "leftVotes": totals["leftVotes"], "rightVotes": totals["rightVotes"], "totalVotes": totals["leftVotes"] + totals["rightVotes"]})

@app.get("/api/v1/user-votes")
def get_user_vote_records(stream_id: Optional[str] = None, user_id: Optional[str] = None) -> Dict[str, Any]:
    items = get_user_votes()
    if stream_id: items = [x for x in items if x.get("streamId") == stream_id]
    if user_id: items = [x for x in items if x.get("userId") == user_id]
    return ok(items)

@app.post("/api/user-vote")
@app.post("/api/v1/user-vote")
async def user_vote(payload: UserVoteRequest) -> Dict[str, Any]:
    raw = payload.model_dump(); wrapped = raw.get("request") or {}
    user_id = raw.get("userId") or raw.get("user_id") or wrapped.get("userId") or wrapped.get("user_id") or "demo-user-001"
    stream_id = raw.get("streamId") or raw.get("stream_id") or wrapped.get("streamId") or wrapped.get("stream_id") or ensure_live_state().get("streamId") or get_active_stream()["id"]
    position = raw.get("position") or raw.get("side") or wrapped.get("position") or wrapped.get("side") or "left"
    position = "left" if position in ["left", "正方", "support"] else "right"
    votes_count = int(raw.get("votes") or wrapped.get("votes") or 1)
    votes = get_user_votes()
    votes.append({"id": f"vote-{uuid.uuid4().hex[:8]}", "userId": user_id, "streamId": stream_id, "position": position, "votes": votes_count, "source": "user", "createdAt": now_iso()})
    save_user_votes(votes)
    users = ensure_users(); found = False
    for user in users:
        if user["id"] == user_id:
            user["totalVotes"] = int(user.get("totalVotes", 0)) + votes_count; user["updatedAt"] = now_iso(); found = True; break
    if not found:
        users.append({"id": user_id, "nickName": "微信用户", "avatarUrl": "https://dummyimage.com/120x120/67c23a/ffffff&text=W", "createdAt": now_iso(), "updatedAt": now_iso(), "totalVotes": votes_count, "joinedDebates": 1, "status": "active"})
    store.write("users.json", users)
    stats = get_statistics(); stats["totalVotes"] = int(stats.get("totalVotes", 0)) + votes_count; stats["totalUsers"] = len(users); save_statistics(stats)
    await broadcast_votes(stream_id)
    return ok({"streamId": stream_id, "userId": user_id, "position": position, "votes": votes_count}, "投票成功")

@app.post("/api/comment")
def create_comment(payload: CommentCreateRequest) -> Dict[str, Any]:
    comments = get_comments()
    comment = {"id": f"comment-{uuid.uuid4().hex[:8]}", "userId": payload.userId or "demo-user-001", "contentId": payload.contentId, "streamId": payload.streamId, "text": payload.text, "createdAt": now_iso()}
    comments.append(comment); save_comments(comments)
    return ok(comment, "评论成功")

@app.delete("/api/comment/{comment_id}")
def remove_comment(comment_id: str) -> Dict[str, Any]:
    comments = [x for x in get_comments() if x.get("id") != comment_id]
    save_comments(comments)
    return ok({"commentId": comment_id}, "评论已删除")

@app.post("/api/like")
def like_content(payload: LikeRequest) -> Dict[str, Any]:
    items = get_ai_contents()
    target = next((x for x in items if x.get("id") == payload.contentId), None)
    if not target:
        target = {"id": payload.contentId, "content": "演示 AI 内容", "streamId": ensure_live_state().get("streamId"), "likes": 0, "createdAt": now_iso()}
        items.append(target)
    target["likes"] = int(target.get("likes", 0)) + 1
    save_ai_contents(items)
    return ok({"contentId": payload.contentId, "likes": target["likes"]}, "点赞成功")

@app.get("/api/admin/live/viewers")
@app.get("/api/v1/admin/live/viewers")
def get_admin_live_viewers(stream_id: Optional[str] = Query(default=None)) -> Dict[str, Any]:
    stream_id = stream_id or ensure_live_state().get("streamId") or get_active_stream()["id"]
    viewers = [{"id": user.get("id", f"viewer-{i:03d}"), "nickname": user.get("nickName", f"观众{i}"), "avatar": user.get("avatarUrl", ""), "online": True, "watchDuration": 300 + i * 120, "joinTime": user.get("createdAt", now_iso()), "lastActiveTime": user.get("updatedAt", now_iso()), "streamId": stream_id} for i, user in enumerate(ensure_users(), start=1)]
    return ok({"streamId": stream_id, "total": len(viewers), "online": len(viewers), "viewers": viewers, "list": viewers}, "获取观众数据成功")

@app.get("/api/admin/votes")
def admin_votes(stream_id: Optional[str] = Query(default=None)) -> Dict[str, Any]:
    stream_id = stream_id or ensure_live_state().get("streamId") or get_active_stream()["id"]
    totals = get_stream_vote_totals(stream_id); total = totals["leftVotes"] + totals["rightVotes"]; left_pct = round(totals["leftVotes"] * 100 / total) if total else 50
    return ok({"streamId": stream_id, "leftVotes": totals["leftVotes"], "rightVotes": totals["rightVotes"], "totalVotes": total, "leftPercentage": left_pct, "rightPercentage": 100 - left_pct if total else 50})

@app.get("/api/admin/votes/statistics")
@app.get("/api/v1/admin/votes/statistics")
def votes_statistics(timeRange: str = "1h", stream_id: Optional[str] = Query(default=None)) -> Dict[str, Any]:
    stream_id = stream_id or ensure_live_state().get("streamId") or get_active_stream()["id"]
    totals = get_stream_vote_totals(stream_id); total = totals["leftVotes"] + totals["rightVotes"]
    timeline = [{"timestamp": now_iso(), "leftVotes": round(totals["leftVotes"] * (i + 1) / 10), "rightVotes": round(totals["rightVotes"] * (i + 1) / 10), "totalVotes": round(total * (i + 1) / 10), "activeUsers": len(ws_manager.clients)} for i in range(10)]
    left_pct = round(totals["leftVotes"] * 100 / total) if total else 50
    return ok({"summary": {"totalVotes": total, "leftVotes": totals["leftVotes"], "rightVotes": totals["rightVotes"], "leftPercentage": left_pct, "rightPercentage": 100 - left_pct if total else 50, "growthRate": 5.2, "timeRange": timeRange}, "timeline": timeline, "topVoters": []})

def default_judges() -> List[Dict[str, Any]]:
    return [{"id": "judge-001", "name": "桂花同学", "title": "演示评委", "avatar": "/assets/images/judges/osmanthus.jpg", "score": 0}]

@app.get("/api/admin/judges")
@app.get("/api/v1/admin/judges")
def get_judges(stream_id: str) -> Dict[str, Any]:
    data = store.read("judges.json")
    data = data if isinstance(data, dict) else {}
    judges = data.get(stream_id) or default_judges()
    return ok({"streamId": stream_id, "judges": judges})

@app.post("/api/admin/judges")
@app.post("/api/v1/admin/judges")
def save_judges(payload: JudgesSaveRequest) -> Dict[str, Any]:
    data = store.read("judges.json"); data = data if isinstance(data, dict) else {}
    data[payload.stream_id] = payload.judges; store.write("judges.json", data)
    return ok({"streamId": payload.stream_id, "judges": payload.judges}, "评委配置已保存")

@app.get("/api/admin/debate-flow")
def get_debate_flow(stream_id: str) -> Dict[str, Any]:
    data = store.read("debate-flow.json"); data = data if isinstance(data, dict) else {}
    config = data.get(stream_id) or {"rounds": [{"name": "立论", "duration": 180}, {"name": "攻辩", "duration": 240}, {"name": "自由辩论", "duration": 300}, {"name": "总结陈词", "duration": 180}], "currentRound": 0, "status": "idle"}
    return ok({"streamId": stream_id, **config})

@app.post("/api/admin/debate-flow")
def save_debate_flow(payload: DebateFlowSaveRequest) -> Dict[str, Any]:
    data = store.read("debate-flow.json"); data = data if isinstance(data, dict) else {}
    data[payload.stream_id] = payload.config; store.write("debate-flow.json", data)
    return ok({"streamId": payload.stream_id, "config": payload.config}, "辩论流程已保存")

@app.post("/api/admin/debate-flow/control")
async def control_debate_flow(payload: DebateFlowControlRequest) -> Dict[str, Any]:
    data = store.read("debate-flow.json"); data = data if isinstance(data, dict) else {}
    config = data.get(payload.stream_id) or {"rounds": [], "currentRound": 0, "status": "idle"}
    action_map = {"start": "running", "pause": "paused", "resume": "running", "reset": "idle", "next": "running", "prev": "running"}
    config["status"] = action_map.get(payload.action, config.get("status", "idle"))
    if payload.action == "next": config["currentRound"] = int(config.get("currentRound", 0)) + 1
    if payload.action == "prev": config["currentRound"] = max(0, int(config.get("currentRound", 0)) - 1)
    data[payload.stream_id] = config; store.write("debate-flow.json", data)
    await ws_manager.broadcast({"type": "debate-flow-updated", "data": {"streamId": payload.stream_id, "action": payload.action, **config}, "timestamp": now_ts()})
    return ok({"streamId": payload.stream_id, "action": payload.action, **config}, "流程控制成功")
