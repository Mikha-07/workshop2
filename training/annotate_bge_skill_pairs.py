#!/usr/bin/env python3
"""Local-only browser UI for reviewing directional BGE skill pairs.

Input must be bge_pairs_needing_review.jsonl from prepare_dataset.py.
The UI never changes the source queue and writes decisions to a separate JSONL.
"""
from __future__ import annotations

import argparse
import json
import os
import threading
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse


HTML = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>LI-Match BGE Pair Annotator</title>
<style>
:root{font-family:system-ui,-apple-system,Segoe UI,sans-serif;color:#172033;background:#f4f6fa}
body{margin:0}.wrap{max-width:920px;margin:28px auto;padding:0 18px}
header,.panel{background:white;border:1px solid #dce2ec;border-radius:14px;padding:20px;margin-bottom:16px}
h1{font-size:1.45rem;margin:0 0 6px}h2{font-size:1.05rem;margin:0 0 12px}
.muted{color:#596579;font-size:.92rem}.bar{height:9px;background:#e8edf5;border-radius:20px;overflow:hidden;margin:12px 0}
#progress{height:100%;width:0;background:#2563eb;transition:width .2s}
.row{display:flex;gap:12px;align-items:center;flex-wrap:wrap}.spread{justify-content:space-between}
.pill{background:#edf2ff;color:#2448a4;border-radius:20px;padding:4px 10px;font-size:.82rem}
.skill{background:#f8fafc;border:1px solid #e2e8f0;padding:16px;border-radius:10px;flex:1;min-width:240px}
.skill strong{display:block;font-size:1.08rem;margin-bottom:8px}
.skill p{white-space:pre-wrap;line-height:1.55;margin:0}
label{display:block;margin:12px 0 6px;font-weight:600}
textarea,button{font:inherit;border-radius:9px;padding:10px;border:1px solid #cbd5e1}
textarea{width:100%;box-sizing:border-box;min-height:72px;background:white}
button{cursor:pointer;background:white}button.primary{background:#1d4ed8;color:white;border-color:#1d4ed8}
button.positive{background:#e8f7ee;border-color:#86c99e}button.negative{background:#fff0ef;border-color:#e5a29d}
button:disabled{opacity:.45;cursor:not-allowed}#status{min-height:24px;margin-top:10px;font-size:.9rem}
.small{font-size:.82rem;color:#64748b}
@media(max-width:600px){.wrap{margin:12px auto}.panel,header{padding:15px}}
</style></head><body><main class="wrap">
<header>
 <div class="row spread"><div><h1>BGE skill-pair review</h1><div class="muted">Local-only · Directional transfer judgement · Unlabelled catalogue pairs</div></div><span class="pill">REVIEW</span></div>
 <div class="bar"><div id="progress"></div></div>
 <div class="row spread"><span id="counts" class="muted">Loading…</span><span id="position" class="muted"></span></div>
</header>
<section class="panel">
 <h2>Can the student's skill satisfy the vacancy's skill?</h2>
 <p class="muted">Left = vacancy wants this skill. Right = student has this skill. Judge practical transfer, not just whether the topics are related. Each unordered pair appears in both directions; label each direction independently.</p>
 <div class="row">
  <div class="skill"><strong id="wanted">Loading…</strong><p id="wantedText"></p></div>
  <div class="skill"><strong id="held">Loading…</strong><p id="heldText"></p></div>
 </div>
 <div class="small" id="pairid" style="margin-top:10px"></div>
 <label>Decision</label>
 <div class="row">
  <button class="positive" id="yes">Yes — transferable (1)</button>
  <button class="negative" id="no">No — not transferable (0)</button>
  <button id="clear">Clear decision</button>
 </div>
 <label for="note">Reviewer note (optional)</label>
 <textarea id="note" maxlength="1000" placeholder="Explain borderline decisions. Do not enter personal information."></textarea>
 <div class="small">Each decision saves immediately. Use Next to skip a pair without labelling it.</div>
 <div class="row spread" style="margin-top:16px">
  <button id="prev">← Previous</button>
  <div class="row"><button id="next">Skip / Next →</button></div>
 </div>
 <div id="status" role="status"></div>
</section></main>
<script>
let tasks=[],annotations={},index=0,selected=null;
const $=id=>document.getElementById(id);
function render(){
 if(!tasks.length){$('wanted').textContent='No pairs found';$('status').textContent='Check the input JSONL file.';return}
 const t=tasks[index],a=annotations[t.task_id]||{};
 selected=Object.prototype.hasOwnProperty.call(a,'label')?a.label:null;
 $('wanted').textContent=t.skill1;$('wantedText').textContent=t.sentence1||t.skill1;
 $('held').textContent=t.skill2;$('heldText').textContent=t.sentence2||t.skill2;
 $('pairid').textContent='Pair '+t.task_id+' · IDs '+t.skill1_id+' → '+t.skill2_id;
 $('note').value=a.note||'';
 $('yes').style.outline=selected===1?'3px solid #166534':'none';
 $('no').style.outline=selected===0?'3px solid #991b1b':'none';
 $('position').textContent=(index+1)+' / '+tasks.length;
 const done=Object.keys(annotations).length;
 $('counts').textContent=done+' of '+tasks.length+' reviewed · '+(tasks.length-done)+' remaining';
 $('progress').style.width=(done/tasks.length*100)+'%';
 $('prev').disabled=index===0;$('next').disabled=index===tasks.length-1;
 $('status').textContent=selected===null?'Not yet labelled':'Saved decision: '+(selected===1?'transferable':'not transferable')+' · revise if needed';
}
async function load(){const r=await fetch('/api/state');if(!r.ok)throw new Error(await r.text());const d=await r.json();tasks=d.tasks;annotations=d.annotations;render()}
async function save(label){
 const t=tasks[index],note=$('note').value;$('yes').disabled=$('no').disabled=$('clear').disabled=true;
 try{
  const r=await fetch('/api/annotation',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({task_id:t.task_id,label,note})});
  const d=await r.json();if(!r.ok)throw new Error(d.error||'Save failed');
  if(label===null)delete annotations[t.task_id];else annotations[t.task_id]=d.annotation;
  render();$('status').textContent=label===null?'Decision cleared.':'Saved locally at '+d.annotation.reviewed_at_utc;
 }catch(e){$('status').textContent='Could not save: '+e.message}
 finally{$('yes').disabled=$('no').disabled=$('clear').disabled=false}
}
$('yes').addEventListener('click',()=>save(1));$('no').addEventListener('click',()=>save(0));$('clear').addEventListener('click',()=>save(null));
$('prev').addEventListener('click',()=>{index=Math.max(0,index-1);render()});
$('next').addEventListener('click',()=>{index=Math.min(tasks.length-1,index+1);render()});
load().catch(e=>$('status').textContent='Could not load pairs: '+e.message);
</script></body></html>"""


def load_tasks(path: Path) -> list[dict]:
    """Load the queue and ensure both transfer directions are reviewed.

    A catalogue export contains each unordered pair once. Transferability is
    directional, so the reverse task swaps vacancy/student roles and must get
    its own independent human label.
    """
    tasks, seen = [], set()
    with path.open(encoding="utf-8") as handle:
        for line_no, line in enumerate(handle, 1):
            if not line.strip():
                continue
            row = json.loads(line)
            if not isinstance(row, dict):
                raise ValueError(f"Expected JSON object at line {line_no}")
            if row.get("label") is not None:
                raise ValueError(f"Expected null label at line {line_no}")
            for field in ("skill1_id", "skill2_id", "skill1", "skill2"):
                if row.get(field) is None or str(row[field]).strip() == "":
                    raise ValueError(f"Missing {field} at line {line_no}")
            if type(row["skill1_id"]) is not int or type(row["skill2_id"]) is not int:
                raise ValueError(f"Skill IDs must be integers at line {line_no}")
            if row["skill1_id"] == row["skill2_id"]:
                raise ValueError(f"Self-pair at line {line_no}")
            task_id = f'{row["skill1_id"]}:{row["skill2_id"]}'
            if task_id in seen:
                raise ValueError(f"Duplicate directed pair at line {line_no}")
            seen.add(task_id)
            row["task_id"] = task_id
            tasks.append(row)

    # Add the opposite direction only when the source queue does not already
    # contain it. Swap names and sentence text so the UI presents the correct
    # vacancy-wanted versus student-held interpretation.
    expanded = []
    for row in tasks:
        expanded.append(row)
        reverse_id = f'{row["skill2_id"]}:{row["skill1_id"]}'
        if reverse_id in seen:
            continue
        reverse = dict(row)
        reverse["skill1_id"], reverse["skill2_id"] = row["skill2_id"], row["skill1_id"]
        reverse["skill1"], reverse["skill2"] = row["skill2"], row["skill1"]
        reverse["sentence1"], reverse["sentence2"] = (
            row.get("sentence2", row["skill2"]),
            row.get("sentence1", row["skill1"]),
        )
        reverse["task_id"] = reverse_id
        reverse["generated_reverse_direction"] = True
        seen.add(reverse_id)
        expanded.append(reverse)
    return expanded


def load_annotations(path: Path, task_ids: set[str]) -> dict[str, dict]:
    result = {}
    if not path.exists():
        return result
    with path.open(encoding="utf-8") as handle:
        for line_no, line in enumerate(handle, 1):
            if not line.strip():
                continue
            row = json.loads(line)
            task_id, label = row.get("task_id"), row.get("label")
            if task_id not in task_ids or type(label) is not int or label not in (0, 1):
                raise ValueError(f"Invalid annotation at line {line_no}")
            if task_id in result:
                raise ValueError(f"Duplicate annotation at line {line_no}")
            result[task_id] = row
    return result


def annotation_for_task(task: dict, label: int, note: str, reviewed_at_utc: str) -> dict:
    """Persist the exact catalogue text shown to the reviewer for fine-tuning."""
    return {
        "task_id": task["task_id"],
        "skill1_id": task["skill1_id"],
        "skill2_id": task["skill2_id"],
        "skill1": task["skill1"],
        "skill2": task["skill2"],
        "sentence1": task.get("sentence1") or task["skill1"],
        "sentence2": task.get("sentence2") or task["skill2"],
        "label": label,
        "note": note,
        "reviewed_at_utc": reviewed_at_utc,
    }


def enrich_existing_annotations(annotations: dict[str, dict], tasks: list[dict]) -> bool:
    """Backfill exact sentence text into annotations created by older UI versions."""
    changed = False
    task_by_id = {task["task_id"]: task for task in tasks}
    for task_id, annotation in annotations.items():
        task = task_by_id[task_id]
        for field, fallback in (
            ("sentence1", task.get("sentence1") or task["skill1"]),
            ("sentence2", task.get("sentence2") or task["skill2"]),
        ):
            if not annotation.get(field):
                annotation[field] = fallback
                changed = True
    return changed


def save_annotations(path: Path, annotations: dict[str, dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + ".tmp")
    with temp.open("w", encoding="utf-8", newline="\n") as handle:
        for task_id in sorted(annotations):
            handle.write(json.dumps(annotations[task_id], ensure_ascii=False, sort_keys=True) + "\n")
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temp, path)


def make_handler(tasks: list[dict], output: Path):
    task_by_id = {row["task_id"]: row for row in tasks}
    annotations = load_annotations(output, set(task_by_id))
    if enrich_existing_annotations(annotations, tasks):
        # Preserve existing human labels while upgrading their training text.
        save_annotations(output, annotations)
    lock = threading.Lock()

    class Handler(BaseHTTPRequestHandler):
        def _json(self, status: int, payload: dict):
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            route = urlparse(self.path).path
            if route == "/":
                data = HTML.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(data)
            elif route == "/api/state":
                with lock:
                    snapshot = dict(annotations)
                self._json(200, {"tasks": tasks, "annotations": snapshot})
            else:
                self._json(404, {"error": "Not found"})

        def do_POST(self):
            if urlparse(self.path).path != "/api/annotation":
                self._json(404, {"error": "Not found"})
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if length < 1 or length > 10000:
                    raise ValueError("Invalid request size")
                payload = json.loads(self.rfile.read(length))
                task_id = str(payload.get("task_id", ""))
                label, note = payload.get("label"), str(payload.get("note", "")).strip()
                if task_id not in task_by_id:
                    raise ValueError("Pair is not in the input review queue")
                if label is not None and (type(label) is not int or label not in (0, 1)):
                    raise ValueError("Label must be 1, 0, or null to clear")
                if len(note) > 1000:
                    raise ValueError("Reviewer note is too long")
                with lock:
                    if label is None:
                        annotations.pop(task_id, None)
                        save_annotations(output, annotations)
                        self._json(200, {"cleared": True})
                        return
                    task = task_by_id[task_id]
                    annotation = annotation_for_task(
                        task, label, note, datetime.now(timezone.utc).isoformat()
                    )
                    annotations[task_id] = annotation
                    save_annotations(output, annotations)
                self._json(200, {"annotation": annotation})
            except (ValueError, TypeError, json.JSONDecodeError) as exc:
                self._json(400, {"error": str(exc)})

        def log_message(self, fmt, *args):
            return

    return Handler


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pairs", type=Path, help="path to bge_pairs_needing_review.jsonl")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--port", type=int, default=8766)
    args = parser.parse_args(argv)
    source = args.pairs.resolve()
    output = (args.output or source.with_name("bge_pair_annotations.jsonl")).resolve()
    if source == output:
        parser.error("Output must be separate from the source review queue")
    tasks = load_tasks(source)
    if not tasks:
        parser.error("No unlabelled catalogue pairs found")
    try:
        load_annotations(output, {row["task_id"] for row in tasks})
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        parser.error(f"Could not load existing annotations: {exc}")
    server = ThreadingHTTPServer(("127.0.0.1", args.port), make_handler(tasks, output))
    print(f"Loaded {len(tasks)} unlabelled directed skill pairs.")
    print(f"Annotations will be saved to: {output}")
    print(f"Open http://127.0.0.1:{args.port} in your browser.")
    print("Local-only server; press Ctrl+C to stop.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nAnnotation server stopped.")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
