"""Local raw episode player; HTML refers to JPEGs in the original episode folder."""
import json
import os
from pathlib import Path
from urllib.parse import quote
from m20_dataset import CAMERAS, PERIOD, inside


PAGE = """<!doctype html><html lang="zh"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>M20 示范回看</title><style>
body{background:#101820;color:#ededed;font:16px system-ui,sans-serif;margin:2rem auto;padding:0 1rem;max-width:1200px}
h1{font-size:1.5rem} img{width:100%;height:32vh;object-fit:contain;background:#000} .views{display:grid;grid-template-columns:1fr 1fr;gap:12px}
figure{margin:0} figcaption,small{color:#b7c8d4} button,input,select{font:inherit;margin:4px} input[type=range]{width:70%}
canvas{width:100%;height:125px;background:#192832} pre{white-space:pre-wrap;max-height:16rem;overflow:auto} button{padding:.4rem .9rem}
</style><h1 id="title"></h1><small id="summary"></small><div class="views"><figure><img id="head"><figcaption>狗头 RGB</figcaption></figure><figure><img id="wrist"><figcaption>腕部 RGB</figcaption></figure></div>
<p><button id="play">播放</button><input type="range" id="t" min="0" step="1" value="0"><output id="clock"></output></p>
<label>曲线 <select id="signal"></select></label><output id="value"></output><canvas id="plot" width="1100" height="125"></canvas>
<h2>切换与异常记录</h2><pre id="events"></pre>
<script type="application/json" id="payload">PAYLOAD</script>
<script>
const data=JSON.parse(document.getElementById("payload").textContent), rows=data.rows, $=id=>document.getElementById(id);
$("title").textContent=data.task; $("summary").textContent=data.id+" · "+data.result+" · "+rows.length+" 帧（20 Hz）";
$("t").max=Math.max(0,rows.length-1); const signals=data.names;
signals.forEach((name,i)=>{let op=document.createElement("option");op.value=i;op.textContent=name;$("signal").append(op)});
$("events").textContent=data.events.map(e=>e[0].toFixed(2)+" s   "+e[1]).join("\\n");
let timer=null;
function show(){
 let idx=Number($("t").value), key=Number($("signal").value), r=rows[idx];if(!r)return;
 ["head","wrist"].forEach((k,i)=>{if(r[1][i])$(k).src=r[1][i];else $(k).removeAttribute("src")});
 $("clock").textContent=(idx/20).toFixed(2)+" s · "+r[0]+(r[3]?"":" · 训练样本无效"); $("value").textContent=r[2][key]===null?"无有效样本":r[2][key].toFixed(4);
 let ctx=$("plot").getContext("2d"),{width:w,height:h}=$("plot"); ctx.clearRect(0,0,w,h);
 let lo=Infinity,hi=-Infinity;rows.forEach(row=>{let v=row[2][key];if(v!==null){lo=Math.min(lo,v);hi=Math.max(hi,v)}});
 ctx.strokeStyle="#67decb";ctx.lineWidth=1;ctx.beginPath();let prev=false;
 rows.forEach((row,i)=>{let v=row[2][key];if(v===null){prev=false;return}let x=w*i/Math.max(1,rows.length-1),y=h-8-(h-16)*(v-lo)/(hi-lo||1);
 if(prev)ctx.lineTo(x,y);else ctx.moveTo(x,y);prev=true});ctx.stroke();ctx.strokeStyle="orange";ctx.beginPath();
 const x=w*idx/Math.max(1,rows.length-1);ctx.moveTo(x,0);ctx.lineTo(x,h);ctx.stroke();
}
$("play").onclick=()=>{if(timer){clearInterval(timer);timer=null;$("play").textContent="播放";return}if(Number($("t").value)>=rows.length-1)$("t").value=0;
 $("play").textContent="暂停";let start=performance.now(), first=Number($("t").value);
 timer=setInterval(()=>{let idx=first+Math.floor((performance.now()-start)/50);$("t").value=Math.min(idx,rows.length-1);show();if(idx>=rows.length-1)$("play").click()},50)};
$("t").oninput=show;$("signal").onchange=show;show();
</script></html>"""


def replay(ep, out):
    from m20_dataset import ACTION, JOINTS
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    rows = []
    for r in ep.rows(replay=True):
        pictures = []
        for k in CAMERAS:
            img = r["images"][k]
            pictures.append(quote(os.path.relpath(inside(ep.folder,img["path"]),out.parent)) if img else None)
        action = [round(float(v), 6) if ok else None
                  for v,ok in zip(r["action"][3:],r["action_valid"][3:])]
        q = [round(float(v), 6) if ok else None for v,ok in zip(r["state"][7:13],r["state_valid"][7:13])]
        rows.append([r["mode"], pictures, action+q, r["trainable"]])
    changes = []
    last_mode = None
    for e in ep.events.rows:
        kind,d = e["kind"],e["data"]
        if kind=="mode":
            value=(d.get("mode"),d.get("active"),d.get("pending"),d.get("epoch"))
            if value == last_mode:
                continue
            last_mode=value
            text=f"{value[0]} · {'已开启' if value[1] else '待命'} · {d.get('reason','')}"
        elif (kind.endswith("_failed") or kind in ("boundary","arm_stop","posture_sent","dog_rejected","request_result",
                                                    "gripper_sent","calibration_changed")):
            text=f"{kind} · {d.get('action','')} {d.get('reason','')}"
        else:
            continue
        changes.append([(e["t_ns"]-ep.start)/1e9,text])
    if ep.manifest.get("reason"):
        changes.append([(ep.end-ep.start)/1e9, str(ep.manifest["reason"])])
    payload=dict(rows=rows, names=ACTION[3:]+JOINTS, events=changes,
                 task=ep.manifest["task"], id=ep.manifest["id"], result=ep.manifest["result"])
    raw = json.dumps(payload, ensure_ascii=False, allow_nan=False).replace("<", "\\u003c")
    with out.open("x", encoding="utf-8") as f:
        f.write(PAGE.replace("PAYLOAD",raw))
    return dict(html=str(out.resolve()), frames=len(rows), fps=int(1e9/PERIOD))
