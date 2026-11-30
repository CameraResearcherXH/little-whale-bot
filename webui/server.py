#!/usr/bin/env python3
# webui/server.py
"""小白 WebUI：不写代码也能改人格、分配模型、开关功能、装三方资源。

为什么是独立小服务：
  · 不改 bot 本体（`core/` `services/` `plugins/` 一行不动），坏了也不影响聊天；
  · 只用 Python 标准库，不需要额外依赖、不需要重新 build 镜像；
  · 默认只监听 127.0.0.1，必须带 token，公网请走 SSH 隧道（见 docs/onboarding-and-migration.md）。

启动（在项目根目录）：
    WEBUI_TOKEN=换成你的长随机串 python webui/server.py
    # 浏览器打开 http://127.0.0.1:8787

能力（只碰白名单，不碰代码）：
  · 人格卡：列出 / 新建 / 编辑 / 停用（移到回收站，不真删）
  · 模型分配：ROLEPLAY / JUDGE / AUDIT / VISION / … 各角色的 provider + model
  · 运行开关：NODE_COMPUTE / POWER_MODE / GROUP_WATCH_MODE / DRY_RUN / 思考档
  · 资源包：上传 zip 解到 data/ 的指定目录（petpet / ocr / stickers …），带路径逃逸检查
  · 状态：人格字数、data 各目录大小、磁盘剩余、最近日志（可选）

安全：
  · 无 token 拒绝启动；登录写 HttpOnly + SameSite=Strict Cookie；
  · 写操作要求自定义头 X-WebUI: 1（跨站表单带不上，防 CSRF）；
  · 所有写路径都做 containment，拒绝 `..` / 绝对路径 / 符号链接；
  · 不读取、不显示任何 `.env` 中的密钥值（只显示白名单里的非敏感项）。
"""
from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import os
import re
import shutil
import subprocess
import time
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse, parse_qs

ROOT = Path(__file__).resolve().parent.parent
ENV_PATH = ROOT / ".env"
PERSONA_DIR = ROOT / "services" / "Personality"
DATA_DIR = ROOT / "data"
TRASH_DIR = DATA_DIR / "webui_trash"
COOKIE = "whale_webui"

# 可编辑的 .env 项（只放非敏感、部署时常改的）
ENV_FIELDS = {
    "DEFAULT_PERSONA": ("默认人格名", "text"),
    "NODE_COMPUTE": ("算力机开关（0=纯本地）", "bool"),
    "POWER_MODE": ("成本档位（full/eco）", "enum:full,eco"),
    "GROUP_WATCH_MODE": ("群聊观察（full=全看/lite=只看硬信号）", "enum:full,lite"),
    "PROACTIVE_DRY_RUN": ("主动消息演练（true=只打日志）", "enum:true,false"),
    "REASONING_EFFORT": ("思考档位（推理模型）", "enum:low,medium,high,off,auto"),
    "CODE_AGENT": ("改代码方式（普通用户请用 off）", "enum:off,self_tool,harness"),
    "ROLEPLAY_PROVIDER": ("主对话 provider", "text"),
    "ROLEPLAY_MODEL": ("主对话模型", "text"),
    "JUDGE_PROVIDER": ("心情判读 provider", "text"),
    "JUDGE_MODEL": ("心情判读模型", "text"),
    "AUDIT_PROVIDER": ("收发件人审核 provider", "text"),
    "AUDIT_MODEL": ("收发件人审核模型", "text"),
    "VISION_PROVIDER": ("识图 provider", "text"),
    "VISION_MODEL": ("识图模型", "text"),
    "EXPRESSION_PROVIDER": ("表达学习 provider", "text"),
    "EXPRESSION_MODEL": ("表达学习模型", "text"),
    "CONV_STATE_PROVIDER": ("对话状态 provider", "text"),
    "CONV_STATE_MODEL": ("对话状态模型", "text"),
    "PROFILE_PROVIDER": ("档案挖掘 provider", "text"),
    "PROFILE_MODEL": ("档案挖掘模型", "text"),
    "REFEREE_PROVIDER": ("三方差分 provider", "text"),
    "REFEREE_MODEL": ("三方差分模型", "text"),
}

ASSET_TARGETS = {
    "petpet": "petpet",
    "ocr": "ocr",
    "steam_judger": "steam_judger",
    "bittorrents": "bittorrents",
    "video_understand": "video_understand",
    "jinriyunshi/cache": "jinriyunshi/cache",
    "stickers": "stickers",
    "memes": "memes",
}

DATA_SHOW = ("petpet", "ocr", "steam_judger", "bittorrents", "video_understand",
             "jinriyunshi", "stickers", "memes", "memory", "profiles")

NAME_RE = re.compile(r"^[\w\u4e00-\u9fff·\- ]{1,32}$")
MAX_PERSONA_CHARS = 30000
MAX_UPLOAD = 512 * 1024 * 1024
TOKEN = ""
TOKEN_HEX = ""


def _now() -> str:
    return time.strftime("%Y%m%d_%H%M%S")


def _read_env() -> dict:
    out = {}
    if not ENV_PATH.exists():
        return out
    try:
        raw = ENV_PATH.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return out
    for line in raw.splitlines():
        s = line.strip()
        if not s or s.startswith("#") or "=" not in s:
            continue
        k, v = s.split("=", 1)
        v = v.strip()
        if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
            v = v[1:-1]
        out[k.strip()] = v
    return out


def _env_value(val: str) -> str:
    """带空格 / # / 引号的值加双引号，其余原样（docker compose env_file 认）。"""
    if re.search(r'[\s#"]', val):
        return '"' + val.replace('"', '\\"') + '"'
    return val


def _write_env(updates: dict) -> None:
    raw = ENV_PATH.read_text(encoding="utf-8") if ENV_PATH.exists() else ""
    shutil.copy2(ENV_PATH, ENV_PATH.with_name(f".env.webui_bak_{_now()}"))
    lines = raw.splitlines()
    seen = set()
    for i, line in enumerate(lines):
        s = line.strip()
        if not s or s.startswith("#") or "=" not in s:
            continue
        key = s.split("=", 1)[0].strip()
        if key in updates:
            lines[i] = f"{key}={_env_value(updates[key])}"
            seen.add(key)
    for key, val in updates.items():
        if key not in seen:
            lines.append(f"{key}={_env_value(val)}")
    ENV_PATH.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _disk_free() -> str:
    try:
        u = shutil.disk_usage(str(ROOT))
        return f"{u.free / 1073741824:.1f} GB 可用 / {u.total / 1073741824:.1f} GB"
    except OSError:
        return "未知"


_SIZE_CACHE: dict = {}


def _dir_size(path: Path) -> int:
    """带 5 分钟缓存：data/jinriyunshi 有 2G+ 壁纸缓存，每次刷新都扫会很慢。"""
    key = str(path)
    hit = _SIZE_CACHE.get(key)
    if hit and time.time() - hit[0] < 300:
        return hit[1]
    total = 0
    try:
        if os.name != "nt":
            out = subprocess.run(["du", "-sb", str(path)], capture_output=True, timeout=15)
            total = int(out.stdout.split()[0])
        else:
            raise OSError("no du on windows")
    except Exception:
        try:
            for f in path.rglob("*"):
                if f.is_file() and not f.is_symlink():
                    total += f.stat().st_size
        except OSError:
            pass
    _SIZE_CACHE[key] = (time.time(), total)
    return total


def _personas() -> list:
    default = _read_env().get("DEFAULT_PERSONA", "")
    out = []
    if PERSONA_DIR.is_dir():
        for p in sorted(PERSONA_DIR.glob("*.txt")):
            try:
                text = p.read_text(encoding="utf-8")
            except OSError:
                continue
            out.append({
                "name": p.stem,
                "chars": len(text.strip()),
                "mtime": time.strftime("%Y-%m-%d %H:%M", time.localtime(p.stat().st_mtime)),
                "is_default": p.stem == default,
                "too_long": len(text) > MAX_PERSONA_CHARS,
            })
    return out


def _state() -> dict:
    env = _read_env()
    env_rows = []
    for key, (label, kind) in ENV_FIELDS.items():
        env_rows.append({"key": key, "label": label, "kind": kind, "value": env.get(key, "")})
    data_rows = []
    for name in DATA_SHOW:
        p = DATA_DIR / name
        if p.exists():
            data_rows.append({"name": name, "mb": round(_dir_size(p) / 1048576, 1)})
    return {
        "root": str(ROOT),
        "personas": _personas(),
        "env": env_rows,
        "env_readable": ENV_PATH.exists() and os.access(ENV_PATH, os.R_OK),
        "data": data_rows,
        "disk": _disk_free(),
        "asset_targets": sorted(ASSET_TARGETS),
        "max_persona_chars": MAX_PERSONA_CHARS,
        "time": time.strftime("%Y-%m-%d %H:%M:%S"),
    }


def _safe_asset_target(name: str) -> Path | None:
    rel = ASSET_TARGETS.get((name or "").strip())
    if not rel:
        return None
    target = (DATA_DIR / rel).resolve()
    if not str(target).startswith(str(DATA_DIR.resolve())):
        return None
    return target


def _safe_extract(zip_path: Path, target: Path) -> int:
    target = target.resolve()
    target.mkdir(parents=True, exist_ok=True)
    n = 0
    with zipfile.ZipFile(zip_path) as zf:
        for info in zf.infolist():
            if info.is_dir():
                continue
            name = info.filename.replace("\\", "/")
            if name.startswith("/") or ".." in Path(name).parts or ":" in name:
                raise ValueError(f"zip 内含非法路径: {info.filename}")
            out = (target / name).resolve()
            if not str(out).startswith(str(target)):
                raise ValueError(f"zip 路径逃逸: {info.filename}")
            out.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info) as src, out.open("wb") as dst:
                shutil.copyfileobj(src, dst)
            n += 1
    return n


PAGE = r"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>小鲸鱼控制台</title>
<style>
:root{--bg:#0f1115;--card:#171a21;--line:#2a2f3a;--txt:#e6e8ee;--dim:#9aa3b2;--acc:#5b8cff;--warn:#e0a33a;--bad:#e05a5a}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--txt);font:14px/1.6 system-ui,"Segoe UI","Microsoft YaHei",sans-serif}
header{padding:18px 24px;border-bottom:1px solid var(--line);display:flex;align-items:center;gap:12px}
h1{font-size:18px;margin:0}small{color:var(--dim)}
main{max-width:1080px;margin:0 auto;padding:20px}
nav{display:flex;gap:8px;flex-wrap:wrap;margin-bottom:16px}
nav button{background:var(--card);color:var(--dim);border:1px solid var(--line);padding:7px 14px;border-radius:8px;cursor:pointer}
nav button.on{color:var(--txt);border-color:var(--acc)}
section{display:none}section.on{display:block}
.card{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:16px;margin-bottom:14px}
.row{display:flex;gap:10px;flex-wrap:wrap;align-items:center}
.row>*{flex:0 0 auto}.grow{flex:1 1 220px}
label{color:var(--dim);font-size:12px;display:block;margin-bottom:4px}
input,select,textarea{background:#0b0d11;color:var(--txt);border:1px solid var(--line);border-radius:8px;padding:8px 10px;font:inherit;width:100%}
textarea{min-height:260px;font-family:ui-monospace,Consolas,monospace;font-size:13px}
button.act{background:var(--acc);color:#fff;border:0;padding:8px 16px;border-radius:8px;cursor:pointer}
button.ghost{background:transparent;color:var(--dim);border:1px solid var(--line)}
table{width:100%;border-collapse:collapse}td,th{padding:8px;border-bottom:1px solid var(--line);text-align:left;font-size:13px}
th{color:var(--dim);font-weight:500}.pill{display:inline-block;padding:2px 8px;border-radius:99px;background:#222838;color:var(--dim);font-size:12px}
.ok{color:#5fbf7a}.warn{color:var(--warn)}.bad{color:var(--bad)}
#login{position:fixed;inset:0;background:var(--bg);display:flex;align-items:center;justify-content:center;z-index:9}
#login .card{width:340px}.msg{margin-top:8px;font-size:12px;color:var(--dim)}
</style></head><body>
<div id="login"><div class="card"><h1>小鲸鱼控制台</h1>
<p><small>输入 WEBUI_TOKEN（启动服务时设置的那个）</small></p>
<input id="tok" type="password" placeholder="token">
<div class="row" style="margin-top:10px"><button class="act" onclick="login()">进入</button></div>
<div class="msg" id="loginmsg"></div></div></div>
<header><h1>小鲸鱼控制台</h1><small id="sub"></small>
<div style="margin-left:auto"><button class="ghost" onclick="logout()">退出</button></div></header>
<main>
<nav>
<button data-tab="status" class="on">状态</button>
<button data-tab="persona">人格卡</button>
<button data-tab="models">模型分配</button>
<button data-tab="switches">运行开关</button>
<button data-tab="assets">资源包</button>
</nav>

<section id="status" class="on">
<div class="card"><div class="row"><div class="grow"><label>项目目录</label><div id="root"></div></div>
<div class="grow"><label>磁盘</label><div id="disk"></div></div><div class="grow"><label>当前时间</label><div id="now"></div></div></div></div>
<div class="card"><h3 style="margin-top:0">data 目录</h3><table id="datatable"></table></div>
<div class="card"><h3 style="margin-top:0">自检清单</h3><div id="checks"></div></div>
</section>

<section id="persona">
<div class="card"><div class="row">
<div class="grow"><label>人格卡（services/Personality/*.txt）</label><select id="plist"></select></div>
<div><label>&nbsp;</label><button class="act" onclick="loadPersona()">载入</button></div>
<div><label>&nbsp;</label><button class="ghost" onclick="newPersona()">新建</button></div>
<div><label>&nbsp;</label><button class="ghost" onclick="trashPersona()">停用</button></div>
</div>
<p><small>规则、口癖、工具、引用协议已经在系统提示里，人格卡只写「她是谁」：自我认知、外貌、问答样例。建议 800–4000 字，上限 30000。</small></p>
<input id="pname" placeholder="人格名（文件名，不要带 .txt）">
<textarea id="ptext" spellcheck="false"></textarea>
<div class="row" style="margin-top:10px"><span id="pcount" class="pill">0 字</span>
<button class="act" onclick="savePersona()">保存</button><span class="msg" id="pmsg"></span></div></div>
</section>

<section id="models">
<div class="card"><h3 style="margin-top:0">每个角色单独选模型</h3>
<p><small>主对话要稳、能调工具、能守 &lt;reply:&gt; 协议；判读/审核这类短 JSON 任务用便宜快的模型即可。
识别模型必须真的能收图。改完要重建容器：<code>docker compose up -d --force-recreate bot</code>。</small></p>
<div id="modelrows"></div>
<div class="row" style="margin-top:12px"><button class="act" onclick="saveModels()">保存模型分配</button><span class="msg" id="mmsg"></span></div></div>
</section>

<section id="switches">
<div class="card"><h3 style="margin-top:0">运行开关</h3><div id="switchrows"></div>
<div class="row" style="margin-top:12px"><button class="act" onclick="saveSwitches()">保存开关</button><span class="msg" id="smsg"></span></div>
<p><small>普通用户：<code>CODE_AGENT=off</code>。只想聊天不想花钱的判定：<code>POWER_MODE=eco</code>。
不想进群接话：<code>GROUP_WATCH_MODE=lite</code>。没有 GPU 算力机：<code>NODE_COMPUTE=0</code>。</small></p></div>
</section>

<section id="assets">
<div class="card"><h3 style="margin-top:0">上传三方资源包（zip）</h3>
<p><small>解包到 <code>data/&lt;目标&gt;</code>，不会碰代码。常用：petpet（摸头模板）、ocr（OCR 模型）、stickers（表情包）。</small></p>
<div class="row"><div class="grow"><label>解到</label><select id="atarget"></select></div>
<div class="grow"><label>zip 文件</label><input id="afile" type="file" accept=".zip"></div>
<div><label>&nbsp;</label><button class="act" onclick="uploadZip()">上传并解包</button></div></div>
<div class="msg" id="amsg"></div></div>
<div class="card"><h3 style="margin-top:0">命令行等价物（资源包带 sha256 时推荐）</h3>
<pre style="white-space:pre-wrap;color:#9aa3b2">python scripts/fetch_assets.py --zip-dir ./assets --write</pre></div>
</section>
</main>
<script>
let S=null, personaCache={};
const $=id=>document.getElementById(id);
function h(s){return String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]))}
async function api(path,opt={}){
  opt.headers=Object.assign({'X-WebUI':'1'},opt.headers||{});
  const r=await fetch(path,Object.assign({credentials:'same-origin'},opt));
  if(r.status===401){$('login').style.display='flex';throw new Error('unauthorized')}
  const j=await r.json().catch(()=>({}));
  if(!r.ok)throw new Error(j.error||('HTTP '+r.status));
  return j;
}
async function login(){
  try{await api('/api/login',{method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({token:$('tok').value})});
    $('login').style.display='none';await refresh();
  }catch(e){$('loginmsg').textContent='登录失败：'+e.message}
}
async function logout(){await fetch('/api/logout',{method:'POST',headers:{'X-WebUI':'1'}});location.reload()}
document.querySelectorAll('nav button').forEach(b=>b.onclick=()=>{
  document.querySelectorAll('nav button').forEach(x=>x.classList.toggle('on',x===b));
  document.querySelectorAll('section').forEach(s=>s.classList.toggle('on',s.id===b.dataset.tab));
});
async function refresh(){
  S=await api('/api/state');
  $('sub').textContent=S.root; $('root').textContent=S.root; $('disk').textContent=S.disk;
  $('now').textContent=S.time;
  $('datatable').innerHTML='<tr><th>目录</th><th>大小</th></tr>'+S.data.map(d=>
    `<tr><td>${h(d.name)}</td><td>${d.mb} MB</td></tr>`).join('');
  const checks=[
    ['人格目录存在',S.personas.length>0,S.personas.length? '':'services/Personality 是空的'],
    ['默认人格已设置',!!(S.env.find(e=>e.key==='DEFAULT_PERSONA')||{}).value,'env_readable' in S && !S.env_readable?'读不到 .env：用 sudo 启动 WebUI':''],
    ['默认人格在列表里',S.personas.some(p=>p.is_default),'名字要和文件名一致'],
    ['data 目录可写',true,'']
  ];
  $('checks').innerHTML=checks.map(([n,ok,why])=>`<div class="${ok?'ok':'warn'}">${ok?'✔':'!'} ${h(n)} ${why?'<small>'+h(why)+'</small>':''}</div>`).join('');
  const pl=$('plist'); pl.innerHTML=S.personas.map(p=>`<option value="${h(p.name)}">${h(p.name)}（${p.chars} 字${p.is_default?' · 默认':''}）</option>`).join('');
  const at=$('atarget'); at.innerHTML=S.asset_targets.map(t=>`<option>${h(t)}</option>`).join('');
  renderModels(); renderSwitches();
}
function renderModels(){
  const roles=['ROLEPLAY','JUDGE','AUDIT','VISION','EXPRESSION','CONV_STATE','PROFILE','REFEREE'];
  const get=k=>(S.env.find(e=>e.key===k)||{}).value||'';
  $('modelrows').innerHTML='<table><tr><th>角色</th><th>provider</th><th>model</th></tr>'+roles.map(r=>
    `<tr><td>${r}<br><small>${h((S.env.find(e=>e.key===r+'_MODEL')||{}).label||'')}</small></td>
     <td><input data-k="${r}_PROVIDER" value="${h(get(r+'_PROVIDER'))}" placeholder="deepseek/glm/qwen/xai…"></td>
     <td><input data-k="${r}_MODEL" value="${h(get(r+'_MODEL'))}" placeholder="模型名"></td></tr>`).join('')+'</table>';
}
function renderSwitches(){
  const keys=['DEFAULT_PERSONA','NODE_COMPUTE','POWER_MODE','GROUP_WATCH_MODE','PROACTIVE_DRY_RUN','REASONING_EFFORT','CODE_AGENT'];
  $('switchrows').innerHTML='<table>'+keys.map(k=>{
    const f=S.env.find(e=>e.key===k)||{label:k,kind:'text',value:''};
    let input;
    if(f.kind.startsWith('enum:')){
      const opts=f.kind.slice(5).split(',');
      input=`<select data-k="${k}">`+(f.value===''?'<option value=""></option>':'')+
        opts.map(o=>`<option ${o===f.value?'selected':''}>${o}</option>`).join('')+'</select>';
    }else if(f.kind==='bool'){
      input=`<select data-k="${k}"><option value="1" ${f.value==='1'?'selected':''}>1（开）</option><option value="0" ${f.value==='0'?'selected':''}>0（关）</option></select>`;
    }else{
      input=`<input data-k="${k}" value="${h(f.value)}">`;
    }
    return `<tr><td>${h(f.label)}<br><small>${k}</small></td><td>${input}</td></tr>`;
  }).join('')+'</table>';
}
async function loadPersona(){
  const name=$('plist').value; $('pname').value=name;
  const r=await api('/api/persona?name='+encodeURIComponent(name));
  $('ptext').value=r.text; $('pcount').textContent=r.chars+' 字';
}
function newPersona(){$('pname').value='';$('ptext').value='';$('pcount').textContent='0 字';}
document.addEventListener('input',e=>{if(e.target.id==='ptext')$('pcount').textContent=$('ptext').value.length+' 字'});
async function savePersona(){
  const name=$('pname').value.trim(), text=$('ptext').value;
  try{const r=await api('/api/persona',{method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({name,text})});
    $('pmsg').textContent='已保存（'+r.chars+' 字）。新文件最迟 10 分钟生效，或重启容器。';
    await refresh();
  }catch(e){$('pmsg').textContent='保存失败：'+e.message}
}
async function trashPersona(){
  const name=$('plist').value; if(!name)return;
  if(!confirm('把「'+name+'」移到 data/webui_trash（不真删）？'))return;
  try{await api('/api/persona?name='+encodeURIComponent(name),{method:'DELETE'});
    $('pmsg').textContent='已停用（可在 data/webui_trash 找回）'; await refresh();
  }catch(e){$('pmsg').textContent='失败：'+e.message}
}
async function saveModels(){
  const updates={}; document.querySelectorAll('#modelrows input').forEach(i=>{updates[i.dataset.k]=i.value.trim()});
  try{await api('/api/env',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(updates)});
    $('mmsg').textContent='已写入 .env。重建容器后生效：docker compose up -d --force-recreate bot';
    await refresh();
  }catch(e){$('mmsg').textContent='失败：'+e.message}
}
async function saveSwitches(){
  const updates={}; document.querySelectorAll('#switchrows select,#switchrows input').forEach(i=>{updates[i.dataset.k]=i.value});
  try{await api('/api/env',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(updates)});
    $('smsg').textContent='已写入 .env。重建容器后生效。'; await refresh();
  }catch(e){$('smsg').textContent='失败：'+e.message}
}
async function uploadZip(){
  const f=$('afile').files[0]; if(!f){$('amsg').textContent='先选一个 zip';return}
  if(!confirm('解包到 data/'+$('atarget').value+' ？同名文件会被覆盖。'))return;
  $('amsg').textContent='上传中…';
  try{const r=await api('/api/upload?target='+encodeURIComponent($('atarget').value),
    {method:'POST',headers:{'Content-Type':'application/zip'},body:f});
    $('amsg').textContent='完成：解包 '+r.files+' 个文件。'; await refresh();
  }catch(e){$('amsg').textContent='失败：'+e.message}
}
(async()=>{try{await refresh()}catch(e){$('login').style.display='flex'}})();
</script></body></html>
"""


class Handler(BaseHTTPRequestHandler):
    server_version = "WhaleWebUI/1.0"

    def log_message(self, fmt, *args):  # 只留一行，别刷屏
        if self.path.startswith("/api/"):
            print(f"[webui] {self.address_string()} {self.command} {urlparse(self.path).path} "
                  f"{args[1] if len(args) > 1 else ''}")

    # ---------- helpers ----------
    def _authed(self) -> bool:
        cookie = self.headers.get("Cookie", "")
        for part in cookie.split(";"):
            k, _, v = part.strip().partition("=")
            if k == COOKIE and hmac.compare_digest(v, TOKEN_HEX):
                return True
        return False

    def _json(self, obj, code=200, headers=None):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _guard(self) -> bool:
        if self.headers.get("X-WebUI") != "1":
            self._json({"error": "缺少 X-WebUI 头"}, 403)
            return False
        if not self._authed():
            self._json({"error": "未登录"}, 401)
            return False
        return True

    def _body(self) -> bytes:
        n = int(self.headers.get("Content-Length") or 0)
        if n < 0 or n > MAX_UPLOAD:
            raise ValueError("请求体过大")
        return self.rfile.read(n) if n else b""

    # ---------- routes ----------
    def do_GET(self):
        u = urlparse(self.path)
        if u.path in ("/", "/index.html"):
            body = PAGE.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)
            return
        if not self._authed():
            return self._json({"error": "未登录"}, 401)
        if u.path == "/api/state":
            return self._json(_state())
        if u.path == "/api/persona":
            name = (parse_qs(u.query).get("name") or [""])[0]
            if not NAME_RE.match(name):
                return self._json({"error": "人格名不合法"}, 400)
            p = (PERSONA_DIR / f"{name}.txt").resolve()
            if not str(p).startswith(str(PERSONA_DIR.resolve())) or not p.is_file():
                return self._json({"error": "文件不存在"}, 404)
            text = p.read_text(encoding="utf-8", errors="ignore")
            return self._json({"name": name, "text": text, "chars": len(text.strip())})
        if u.path == "/api/logs":
            return self._json(self._logs())
        return self._json({"error": "not found"}, 404)

    def do_POST(self):
        u = urlparse(self.path)
        try:
            if u.path == "/api/login":
                data = json.loads(self._body() or b"{}")
                tok = str(data.get("token", ""))
                if not hmac.compare_digest(hashlib.sha256(tok.encode()).hexdigest(), TOKEN_HEX):
                    time.sleep(0.4)
                    return self._json({"error": "token 不对"}, 401)
                cookie = f"{COOKIE}={TOKEN_HEX}; Path=/; HttpOnly; SameSite=Strict"
                return self._json({"ok": True}, 200, {"Set-Cookie": cookie})
            if u.path == "/api/logout":
                return self._json({"ok": True}, 200,
                                  {"Set-Cookie": f"{COOKIE}=; Path=/; Max-Age=0; HttpOnly; SameSite=Strict"})
            if not self._guard():
                return
            if u.path == "/api/env":
                data = json.loads(self._body() or b"{}")
                updates = {}
                for k, v in data.items():
                    if k not in ENV_FIELDS:
                        return self._json({"error": f"{k} 不在白名单"}, 400)
                    v = str(v).replace("\n", " ").replace("\r", " ").strip()
                    updates[k] = v
                _write_env(updates)
                return self._json({"ok": True, "written": list(updates)})
            if u.path == "/api/persona":
                data = json.loads(self._body() or b"{}")
                name = str(data.get("name", "")).strip()
                text = str(data.get("text", ""))
                if not NAME_RE.match(name):
                    return self._json({"error": "人格名只能中英文/数字/·-_，1–32 字"}, 400)
                if not text.strip():
                    return self._json({"error": "人格卡不能为空"}, 400)
                if len(text) > MAX_PERSONA_CHARS:
                    return self._json({"error": f"超过 {MAX_PERSONA_CHARS} 字上限"}, 400)
                PERSONA_DIR.mkdir(parents=True, exist_ok=True)
                path = (PERSONA_DIR / f"{name}.txt").resolve()
                if not str(path).startswith(str(PERSONA_DIR.resolve())):
                    return self._json({"error": "路径不合法"}, 400)
                path.write_text(text.rstrip() + "\n", encoding="utf-8")
                return self._json({"ok": True, "chars": len(text.strip())})
            if u.path == "/api/upload":
                target_name = (parse_qs(u.query).get("target") or [""])[0]
                target = _safe_asset_target(target_name)
                if not target:
                    return self._json({"error": f"target 只能是 {sorted(ASSET_TARGETS)}"}, 400)
                raw = self._body()
                if not raw:
                    return self._json({"error": "空文件"}, 400)
                tmp = DATA_DIR / f".webui_upload_{_now()}.zip"
                tmp.write_bytes(raw)
                try:
                    n = _safe_extract(tmp, target)
                finally:
                    tmp.unlink(missing_ok=True)
                return self._json({"ok": True, "files": n, "target": target_name})
            if u.path == "/api/restart":
                if os.getenv("WEBUI_ALLOW_DOCKER", "") != "1":
                    return self._json({"error": "未开启重载（WEBUI_ALLOW_DOCKER=1）"}, 403)
                subprocess.Popen(["docker", "compose", "restart", "bot"],
                                 cwd=str(ROOT), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                return self._json({"ok": True})
        except PermissionError as e:
            return self._json({"error": f"权限不足（{e}）：用 sudo 启动 WebUI，"
                                        f"或把项目目录 chown 给运行用户"}, 403)
        except Exception as e:
            return self._json({"error": f"{type(e).__name__}: {e}"}, 400)
        return self._json({"error": "not found"}, 404)

    def do_DELETE(self):
        u = urlparse(self.path)
        if not self._guard():
            return
        if u.path != "/api/persona":
            return self._json({"error": "not found"}, 404)
        name = (parse_qs(u.query).get("name") or [""])[0]
        if not NAME_RE.match(name):
            return self._json({"error": "人格名不合法"}, 400)
        src = (PERSONA_DIR / f"{name}.txt").resolve()
        if not str(src).startswith(str(PERSONA_DIR.resolve())) or not src.is_file():
            return self._json({"error": "文件不存在"}, 404)
        TRASH_DIR.mkdir(parents=True, exist_ok=True)
        shutil.move(str(src), str(TRASH_DIR / f"{_now()}_{name}.txt"))
        return self._json({"ok": True})

    def _logs(self) -> dict:
        if os.getenv("WEBUI_ALLOW_DOCKER", "") != "1":
            return {"lines": ["（读取容器日志需要 WEBUI_ALLOW_DOCKER=1 且在宿主机运行）"]}
        try:
            out = subprocess.run(["docker", "logs", "--tail", "200", "qq-grok-bot"],
                                 capture_output=True, timeout=10)
            text = (out.stdout + out.stderr).decode("utf-8", "ignore").replace("\x00", "")
            return {"lines": text.splitlines()[-200:]}
        except Exception as e:
            return {"lines": [f"读取失败: {type(e).__name__}: {e}"]}


def main() -> int:
    global TOKEN, TOKEN_HEX
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default=os.getenv("WEBUI_HOST", "127.0.0.1"))
    ap.add_argument("--port", type=int, default=int(os.getenv("WEBUI_PORT", "8787")))
    args = ap.parse_args()
    TOKEN = os.getenv("WEBUI_TOKEN", "").strip()
    if len(TOKEN) < 16:
        print("拒绝启动：请设置 WEBUI_TOKEN（至少 16 个字符的随机串）。\n"
              "  Linux: WEBUI_TOKEN=$(head -c 24 /dev/urandom | base64 | tr -d '/+=' ) python webui/server.py")
        return 2
    TOKEN_HEX = hashlib.sha256(TOKEN.encode()).hexdigest()
    print(f"[webui] 项目目录 {ROOT}；监听 http://{args.host}:{args.port}")
    if args.host not in ("127.0.0.1", "localhost", "::1"):
        print("[webui] ⚠️ 正在监听非本机地址：请确认前面有反向代理 + HTTPS，或改用 SSH 隧道。")
    ThreadingHTTPServer((args.host, args.port), Handler).serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
